from .buffer import Buffer
from .cache import Cache, Line
from .destage import buffer_commit, buffer_drain, drain, persist, reserve
from .effects import Effects
from .medium import Medium, Version
from .recovery import power_cut, protected_cut


class Device:
    def __init__(self, recording, settings):
        self.medium = Medium(recording.initial)
        self.cache = Cache(settings.slots)
        self.mode = settings.mode
        self.epoch = 0
        self.buffer = Buffer(settings.slots) if settings.mode == 'persist' else None

    @property
    def persistent(self):
        return self.mode == 'persist'

    def execute(self, command, order):
        result = Effects()
        if command.op == 'read':
            self.read(command.block, result)
        elif command.op in ('write', 'fua'):
            self.write(command, order, result)
        elif command.op in ('flush', 'drain'):
            if self.persistent:
                buffer_drain(self.buffer, self.cache, self.medium, result, command.budget)
            else:
                drain(self.cache, self.medium, result, command.budget)
        elif command.op == 'cut':
            if self.persistent:
                protected_cut(self.buffer, self.cache, result)
            else:
                power_cut(self.cache, self.medium, result)
            self.epoch += 1
        return result

    def read(self, address, effects):
        if self.persistent:
            self.protected_read(address, effects)
        else:
            self.volatile_read(address, effects)

    def volatile_read(self, address, effects):
        line = self.cache.access(address)
        source = 'cache' if line else 'medium'
        if line is None:
            reserve(self.cache, self.medium, address, effects)
            line = Line(self.medium.read(address), False)
            self.cache.insert(address, line)
        effects.read = {'block': address, **line.version.document(), 'source': source}

    def protected_read(self, address, effects):
        # 同址读优先返回仍受保护的较新版本；其次是易失读缓存；最后才是介质。
        entry = self.buffer.peek(address)
        if entry is not None:
            effects.read = {'block': address, **entry.version.document(), 'source': 'buffer'}
            return
        line = self.cache.access(address)
        if line is not None:
            effects.read = {'block': address, **line.version.document(), 'source': 'cache'}
            return
        # 读缺失：读缓存按完整 LRU 准入，淘汰的都是干净行，不产生介质写。
        reserve(self.cache, self.medium, address, effects)
        version = self.medium.read(address)
        self.cache.insert(address, Line(version, False))
        effects.read = {'block': address, **version.document(), 'source': 'medium'}

    def write(self, command, order, effects):
        address = command.block
        version = Version(command.data, command.id, order)
        if self.persistent:
            self.protected_write(command, address, version, effects)
            return
        if command.op == 'fua' or self.mode == 'through':
            persist(self.medium, address, version, effects, command.op if command.op == 'fua' else 'through')
            if self.cache.peek(address) is not None:
                self.cache.insert(address, Line(version, False))
        else:
            reserve(self.cache, self.medium, address, effects)
            self.cache.insert(address, Line(version, True))

    def protected_write(self, command, address, version, effects):
        if command.op == 'fua':
            # 强制写：先把同址在途版本移出缓冲，保证被取代版本永不再回写，
            # 再出缓冲、作废旧读缓存、落稳介质，确认边界即介质落稳点。
            buffer_commit(self.buffer, self.cache, self.medium, address, version, effects, 'fua')
            return
        # 普通写确认在受保护缓冲内；同址覆盖只保留最新版本且不新增容量。
        victim = self.buffer.insert(address, version)
        if victim is not None:
            victim_address, victim_entry = victim
            # 新地址进入满缓冲：先按写入顺序把一个在途版本落到介质并给出原因。
            buffer_commit(self.buffer, self.cache, self.medium, victim_address,
                          victim_entry.version, effects, 'spill')

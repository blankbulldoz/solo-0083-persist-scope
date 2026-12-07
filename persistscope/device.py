from .admission import ReadAdmission
from .cache import Cache, Line
from .destage import drain, persist, reserve
from .effects import Effects
from .medium import Medium, Version
from .recovery import power_cut


class Device:
    def __init__(self, recording, settings):
        self.medium = Medium(recording.initial)
        self.cache = Cache(settings.slots)
        self.mode = settings.mode
        self.admission = ReadAdmission(settings.admission, recording.blocks)
        self.epoch = 0

    def execute(self, command, order):
        result = Effects()
        if command.op == 'read':
            self.read(command.block, order, result)
        elif command.op in ('write', 'fua'):
            self.write(command, order, result)
        elif command.op in ('flush', 'drain'):
            drain(self.cache, self.medium, result, command.budget)
        elif command.op == 'cut':
            power_cut(self.cache, self.medium, result, self.admission)
            self.epoch += 1
        return result

    def read(self, address, order, effects):
        line = self.cache.access(address)
        if line is None:
            line, trace = self.admission.miss(
                self.cache, self.medium, address, order, effects)
            source = 'medium'
        else:
            trace = self.admission.hit_trace(address, order)
            source = 'cache'
        effects.read = {'block': address, **line.version.document(), 'source': source,
                        'admission': trace}

    def write(self, command, order, effects):
        address = command.block
        version = Version(command.data, command.id, order)
        if command.op == 'fua' or self.mode == 'through':
            persist(self.medium, address, version, effects, command.op if command.op == 'fua' else 'through')
            if self.cache.peek(address) is not None:
                self.cache.insert(address, Line(version, False))
        else:
            reserve(self.cache, self.medium, address, effects)
            self.cache.insert(address, Line(version, True))

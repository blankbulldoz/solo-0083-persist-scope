from .cache import Cache, Line
from .destage import drain, persist, reserve
from .effects import Effects
from .medium import Medium, Version
from .recovery import power_cut
from .settings import CostModel


class Device:
    def __init__(self, recording, settings):
        self.medium = Medium(recording.initial)
        self.cache = Cache(settings.slots)
        self.mode = settings.mode
        self.cost = settings.cost or CostModel(0, False)
        self.epoch = 0

    def execute(self, command, order):
        result = Effects()
        if command.op == 'read':
            self.read(command.block, result)
        elif command.op in ('write', 'fua'):
            self.write(command, order, result)
        elif command.op in ('flush', 'drain'):
            drain(self.cache, self.medium, result, command.budget, self.cost)
        elif command.op == 'cut':
            power_cut(self.cache, self.medium, result)
            self.epoch += 1
        return result

    def read(self, address, effects):
        line = self.cache.access(address)
        source = 'cache' if line else 'medium'
        if line is None:
            reserve(self.cache, self.medium, address, effects)
            line = Line(self.medium.read(address), False)
            self.cache.insert(address, line)
        effects.read = {'block': address, **line.version.document(), 'source': source}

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

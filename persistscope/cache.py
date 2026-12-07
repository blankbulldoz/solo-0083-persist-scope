from collections import OrderedDict
from dataclasses import dataclass

from .medium import Version


@dataclass(frozen=True)
class Line:
    version: Version
    dirty: bool


class Cache:
    def __init__(self, slots):
        self.slots = slots
        self.lines = OrderedDict()

    def peek(self, address):
        return self.lines.get(address)

    def access(self, address):
        line = self.peek(address)
        if line:
            self.lines.move_to_end(address)
        return line

    def insert(self, address, line):
        if address not in self.lines and len(self.lines) >= self.slots:
            raise RuntimeError('缓存准入前必须腾出位置。')
        self.lines[address] = line
        self.lines.move_to_end(address)

    def make_room(self, address):
        if address not in self.lines and len(self.lines) >= self.slots:
            return self.lines.popitem(last=False)
        return None

    def dirty(self):
        return sorted(((address, line) for address, line in self.lines.items() if line.dirty),
                      key=lambda item: item[1].version.order)

    def clean(self, address):
        self.lines[address] = Line(self.lines[address].version, False)

    def clear(self):
        self.lines.clear()

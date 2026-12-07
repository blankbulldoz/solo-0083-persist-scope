from collections import OrderedDict
from dataclasses import dataclass

from .medium import Version


@dataclass(frozen=True)
class Protected:
    """受保护但尚未落到介质的已确认写版本。"""
    version: Version


class Buffer:
    """掉电可保留的有界受保护缓冲。

    容量按尚未落稳的地址计：同一地址的后继写只保留最新受保护版本，
    不额外占用容量。淘汰按最早进入缓冲的地址决定（写入顺序）。
    """

    def __init__(self, slots):
        self.slots = slots
        self.entries = OrderedDict()

    def peek(self, address):
        return self.entries.get(address)

    def insert(self, address, version):
        """覆盖同址时只替换版本，保留该地址在队列中的原有次序。"""
        if address in self.entries:
            self.entries[address] = Protected(version)
            return None
        victim = None
        if len(self.entries) >= self.slots:
            victim = self.entries.popitem(last=False)
        self.entries[address] = Protected(version)
        self.entries.move_to_end(address)
        return victim

    def remove(self, address):
        return self.entries.pop(address, None)

    def ordered(self):
        return [(address, entry.version) for address, entry in self.entries.items()]

    def __len__(self):
        return len(self.entries)

from dataclasses import dataclass

from .binary import ZERO


@dataclass(frozen=True)
class Version:
    data: bytes
    write: str | None = None
    order: int = 0

    def document(self):
        return {'data': self.data.hex(), 'write': self.write}


class Medium:
    def __init__(self, initial):
        self._blocks = {address: Version(data) for address, data in initial}

    def read(self, address):
        return self._blocks.get(address, Version(ZERO))

    def commit(self, address, version):
        self._blocks[address] = version

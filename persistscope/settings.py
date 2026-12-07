from dataclasses import asdict, dataclass

from .errors import InputError
from .validation import bounded, fields


@dataclass(frozen=True)
class Settings:
    mode: str
    slots: int

    def document(self):
        return asdict(self)


def parse_settings(value):
    fields(value, ('mode', 'slots'))
    if value['mode'] not in ('back', 'through', 'persist'):
        raise InputError('bad_mode', '策略须为回写、直写或持久受保护。')
    return Settings(value['mode'], bounded(value['slots'], 1, 32, '缓存槽'))

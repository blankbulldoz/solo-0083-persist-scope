from dataclasses import asdict, dataclass

from .errors import InputError
from .validation import bounded

WRITE_MODES = ('back', 'through')
#: 读准入策略：``lru`` 为基线（缺失读一律完整准入共享 LRU）；
#: ``reuse`` 为历史感知的重访确认准入（首次冷读只记历史，再次实际重访才占数据槽）。
READ_ADMISSIONS = ('lru', 'reuse')


@dataclass(frozen=True)
class Settings:
    mode: str
    slots: int
    admission: str = 'lru'

    def document(self):
        return asdict(self)


def parse_settings(value):
    if not isinstance(value, dict):
        raise InputError('bad_fields', '策略须为对象。')
    if 'mode' not in value or 'slots' not in value:
        raise InputError('bad_fields', '字段必须包含 mode 与 slots。')
    extra = set(value) - {'mode', 'slots', 'admission'}
    if extra:
        raise InputError('bad_fields', '策略含未知字段：' + '、'.join(sorted(extra)))
    if value['mode'] not in WRITE_MODES:
        raise InputError('bad_mode', '策略须为回写或直写。')
    admission = value.get('admission', 'lru')
    if admission not in READ_ADMISSIONS:
        raise InputError('bad_admission', '读准入策略须为 lru 或 reuse。')
    return Settings(value['mode'], bounded(value['slots'], 1, 32, '缓存槽'), admission)

from dataclasses import dataclass

from .errors import InputError
from .validation import bounded, fields


@dataclass(frozen=True)
class CostModel:
    startup: int
    merge: bool

    def document(self):
        return {'startup': self.startup, 'merge': self.merge}


@dataclass(frozen=True)
class Settings:
    mode: str
    slots: int
    cost: CostModel | None = None

    def document(self):
        result = {'mode': self.mode, 'slots': self.slots}
        if self.cost is not None:
            result['cost'] = self.cost.document()
        return result


def parse_settings(value):
    if not isinstance(value, dict) or not {'mode', 'slots'} <= value.keys() <= {'mode', 'slots', 'cost'}:
        raise InputError('bad_fields', '字段必须为：mode、slots，可选 cost。')
    if value['mode'] not in ('back', 'through'):
        raise InputError('bad_mode', '策略须为回写或直写。')
    slots = bounded(value['slots'], 1, 32, '缓存槽')
    cost = None
    if 'cost' in value:
        raw = value['cost']
        fields(raw, ('startup', 'merge'))
        if type(raw['merge']) is not bool:
            raise InputError('bad_merge', '连续段合并开关须为布尔值。')
        cost = CostModel(bounded(raw['startup'], 0, 31, '段启动费'), raw['merge'])
    return Settings(value['mode'], slots, cost)

"""逐条推进、保留策略与延迟查询的输入解码。"""

from .errors import InputError
from .evidence import Retention
from .validation import fields


def parse_retention(value, label='保留策略'):
    """``all`` 保留全部，``none`` 只向前消费，``last`` 保留最近若干帧。"""
    if not isinstance(value, dict) or value.get('mode') not in ('all', 'none', 'last'):
        raise InputError('bad_keep', f'{label}须为 all、none 或 last。')
    if value['mode'] == 'last':
        fields(value, ('mode', 'frames'))
        if type(value['frames']) is not int or not 1 <= value['frames'] <= 256:
            raise InputError('bad_keep', '保留帧数须为 1 至 256。')
        return Retention.last(value['frames'])
    fields(value, ('mode',))
    return Retention.all() if value['mode'] == 'all' else Retention.none()


def parse_index(value):
    if type(value) is not int or not 1 <= value <= 256:
        raise InputError('bad_index', '事件序号须为 1 至 256。')
    return value

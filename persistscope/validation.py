import re

from .errors import InputError


def fields(value, required):
    if not isinstance(value, dict) or value.keys() != set(required):
        raise InputError('bad_fields', '字段必须为：' + '、'.join(required))
    return value


def optional_fields(value, required, optional):
    if not isinstance(value, dict):
        raise InputError('bad_fields', '请求须为 JSON 对象。')
    missing = set(required) - value.keys()
    extra = value.keys() - set(required) - set(optional)
    if missing or extra:
        raise InputError('bad_fields',
                         '字段必须为：' + '、'.join((*required, '可选 ' + '、'.join(optional))))
    return {key: value[key] for key in optional if key in value}


def bounded(value, lo, hi, label):
    if type(value) is not int or not lo <= value <= hi:
        raise InputError('bad_number', f'{label}必须是 {lo} 至 {hi} 的整数。')
    return value


def identifier(value):
    if not isinstance(value, str) or re.fullmatch(r'[A-Za-z0-9_-]{1,40}', value) is None:
        raise InputError('bad_identifier', '请求标识须为 1 至 40 位字母、数字、下划线或连字符。')
    return value


def digest_value(value):
    if not isinstance(value, str) or re.fullmatch(r'[a-f0-9]{64}', value) is None:
        raise InputError('bad_digest', '摘要应为 64 位小写十六进制字符串。')
    return value

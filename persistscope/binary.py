import re

from .errors import InputError

BLOCK_BYTES = 16
ZERO = bytes(BLOCK_BYTES)


def block_bytes(value):
    if not isinstance(value, str) or re.fullmatch(r'[\da-fA-F]{32}', value, re.ASCII) is None:
        raise InputError('bad_data', '块数据须为 32 位十六进制字符串。')
    return bytes.fromhex(value)

from dataclasses import dataclass

from .binary import block_bytes
from .errors import InputError
from .validation import bounded, fields, identifier

COMMAND_ARGS = {
    'write': ('block', 'data'), 'fua': ('block', 'data'), 'read': ('block',),
    'flush': (), 'drain': ('budget',), 'cut': (),
}


@dataclass(frozen=True)
class Command:
    id: str
    op: str
    block: int | None = None
    data: bytes | None = None
    budget: int | None = None

    def document(self):
        result = {'id': self.id, 'op': self.op}
        for key in COMMAND_ARGS[self.op]:
            value = getattr(self, key)
            result[key] = value.hex() if key == 'data' else value
        return result


def parse_command(raw, blocks):
    op = raw.get('op') if isinstance(raw, dict) else None
    if not isinstance(op, str) or op not in COMMAND_ARGS:
        raise InputError('bad_command', '命令必须为 read、write、fua、flush、drain 或 cut。')
    fields(raw, ('id', 'op', *COMMAND_ARGS[op]))
    return Command(
        identifier(raw['id']), op,
        bounded(raw['block'], 0, blocks - 1, '块地址') if 'block' in raw else None,
        block_bytes(raw['data']) if 'data' in raw else None,
        bounded(raw['budget'], 1, 32, '写回预算') if 'budget' in raw else None,
    )

from dataclasses import dataclass

from .binary import block_bytes
from .commands import Command, parse_command
from .contracts import Contract, parse_contracts
from .errors import InputError
from .validation import bounded, fields

BASE_FIELDS = ('format', 'name', 'blocks', 'initial', 'commands')


@dataclass(frozen=True)
class Recording:
    name: str
    blocks: int
    initial: tuple[tuple[int, bytes], ...]
    commands: tuple[Command, ...]
    contracts: tuple[Contract, ...] = ()

    def document(self):
        result = {'format': 1, 'name': self.name, 'blocks': self.blocks,
                  'initial': [{'block': address, 'data': data.hex()} for address, data in self.initial],
                  'commands': [command.document() for command in self.commands]}
        if self.contracts:
            result['contracts'] = [contract.document() for contract in self.contracts]
        return result


def parse_recording(value):
    declared = isinstance(value, dict) and 'contracts' in value
    fields(value, (*BASE_FIELDS, 'contracts') if declared else BASE_FIELDS)
    bounded(value['format'], 1, 1, '录制版本')
    name = value['name']
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
        raise InputError('bad_name', '录制名称须为 1 至 80 个字符。')
    name = name.strip()
    if any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in name):
        raise InputError('bad_name', '录制名称含无效字符。')
    blocks = bounded(value['blocks'], 2, 128, '块数量')
    initial, commands = value['initial'], value['commands']
    if not isinstance(initial, list) or len(initial) > blocks:
        raise InputError('bad_initial', '初始映像须为有效块数组。')
    if not isinstance(commands, list) or not 1 <= len(commands) <= 256:
        raise InputError('bad_commands', '录制须包含 1 至 256 条命令。')
    seen = {}
    for row in initial:
        fields(row, ('block', 'data'))
        address = bounded(row['block'], 0, blocks - 1, '初始块地址')
        if address in seen:
            raise InputError('duplicate_block', f'初始映像地址 {address} 重复。')
        seen[address] = block_bytes(row['data'])
    parsed = tuple(parse_command(row, blocks) for row in commands)
    if len({command.id for command in parsed}) != len(parsed):
        raise InputError('duplicate_command', '请求标识重复。')
    contracts = parse_contracts(value['contracts'], parsed) if declared else ()
    return Recording(name, blocks, tuple(sorted(seen.items())), parsed, contracts)

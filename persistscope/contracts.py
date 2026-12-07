"""提交契约：标记写承诺一组数据写，在落稳、掉电与重读时逐事件核对。"""

from dataclasses import dataclass

from .errors import InputError
from .validation import fields, identifier

MAX_CONTRACTS = 32
MAX_EXPECTS = 64


@dataclass(frozen=True)
class Contract:
    marker: str
    expects: tuple[str, ...]

    def document(self):
        return {'marker': self.marker, 'expects': list(self.expects)}


def parse_contracts(raw, commands):
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_CONTRACTS:
        raise InputError('bad_contracts', f'提交契约须为 1 至 {MAX_CONTRACTS} 条声明。')
    writes = {}
    for order, command in enumerate(commands, 1):
        if command.op in ('write', 'fua'):
            writes[command.id] = (order, command.block)
    markers = set()
    contracts = []
    for item in raw:
        fields(item, ('marker', 'expects'))
        marker = identifier(item['marker'])
        if marker not in writes:
            raise InputError('bad_contract_marker', '契约标记须为录制中的写命令。')
        if marker in markers:
            raise InputError('duplicate_marker', '多个契约不能共用同一标记写。')
        markers.add(marker)
        expects = item['expects']
        if not isinstance(expects, list) or not 1 <= len(expects) <= MAX_EXPECTS:
            raise InputError('bad_contract_expects', f'契约承诺须为 1 至 {MAX_EXPECTS} 个写标识。')
        promised = tuple(identifier(entry) for entry in expects)
        if len(set(promised)) != len(promised):
            raise InputError('duplicate_expect', '同一契约的承诺写标识重复。')
        marker_order, marker_block = writes[marker]
        blocks = []
        for entry in promised:
            if entry not in writes:
                raise InputError('bad_contract_expects', '契约承诺须为录制中的写命令。')
            order, block = writes[entry]
            if order >= marker_order:
                raise InputError('bad_contract_order', '承诺写必须先于标记写出现。')
            blocks.append(block)
        if marker_block in blocks:
            raise InputError('bad_contract_block', '标记块不能同时是承诺数据块。')
        if len(set(blocks)) != len(blocks):
            raise InputError('bad_contract_block', '同一契约的承诺写地址须互不相同。')
        contracts.append(Contract(marker, promised))
    return tuple(contracts)


class ContractTracker:
    """逐事件判定契约：标记落稳判当时，掉电按恢复介质重判，重读记录观察到的一代。"""

    def __init__(self, recording):
        commands = {command.id: (order, command.block)
                    for order, command in enumerate(recording.commands, 1)}
        self.contracts = []
        for declared in recording.contracts:
            expects = tuple({'write': entry, 'block': commands[entry][1], 'order': commands[entry][0]}
                            for entry in declared.expects)
            self.contracts.append({'marker': declared.marker, 'block': commands[declared.marker][1],
                                   'expects': expects, 'declared': list(declared.expects),
                                   'status': 'pending', 'stable': False, 'judgments': []})
        self.by_block = {}
        for contract in self.contracts:
            self.by_block.setdefault(contract['block'], []).append(contract)

    @staticmethod
    def promise(contract, medium):
        violations = []
        for expected in contract['expects']:
            stable = medium.read(expected['block'])
            if stable.write != expected['write']:
                kind = 'replaced' if stable.order > expected['order'] else 'pending'
                violations.append({'write': expected['write'], 'block': expected['block'],
                                   'kind': kind, 'stable': stable.document()})
        return violations

    def record(self, contract, medium, index, command, trigger, observed):
        if trigger == 'supersede':
            verdict, violations = 'superseded', []
        elif medium.read(contract['block']).write == contract['marker']:
            violations = self.promise(contract, medium)
            verdict = 'breached' if violations else 'honored'
        else:
            verdict, violations = 'absent', []
        contract['judgments'].append({'event': index, 'command': command.id, 'trigger': trigger,
                                      'verdict': verdict, 'observed': observed, 'violations': violations})
        if trigger != 'read':
            contract['status'] = verdict

    def observe(self, medium, index, command, read):
        for contract in self.contracts:
            stable = medium.read(contract['block']).write == contract['marker']
            if stable and not contract['stable']:
                contract['stable'] = True
                self.record(contract, medium, index, command, 'commit', contract['marker'])
            elif not stable and contract['stable']:
                contract['stable'] = False
                self.record(contract, medium, index, command, 'supersede',
                            medium.read(contract['block']).write)
        if command.op == 'cut':
            for contract in self.contracts:
                self.record(contract, medium, index, command, 'cut',
                            medium.read(contract['block']).write)
        elif command.op == 'read' and command.block in self.by_block:
            for contract in self.by_block[command.block]:
                self.record(contract, medium, index, command, 'read', read['write'])

    def document(self):
        return [{'marker': contract['marker'], 'block': contract['block'],
                 'expects': contract['declared'], 'status': contract['status'],
                 'judgments': contract['judgments']} for contract in self.contracts]

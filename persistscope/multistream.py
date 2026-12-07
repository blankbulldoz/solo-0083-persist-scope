"""跨采集流的掉电演练输入：流内顺序、明确先后与完成时间区间。

几条采集流各自按顺序录制同一次掉电演练。流内顺序完全已知；流与流之间只有保守的
完成时间区间 [最低完成, 最高完成]（闭区间，整数刻度）和少量明确的先后关系。合法
顺序必须同时满足三者；完成区间互不重叠的两条命令，保留时间上较早的那条必须先行。

本模块只负责严格解码和把三类约束放进同一张命令图，并指出互相矛盾的输入。
"""

from dataclasses import dataclass

from .binary import block_bytes
from .commands import COMMAND_ARGS, Command, parse_command
from .errors import InputError
from .settings import Settings, parse_settings
from .validation import bounded, fields, identifier

TICK = 1 << 20
MAX_STREAMS = 8
MAX_COMMANDS = 256
MAX_INTERVAL = TICK


@dataclass(frozen=True)
class Occurrence:
    command: Command
    stream: str
    lo: int
    hi: int
    position: int

    @property
    def id(self):
        return self.command.id


@dataclass(frozen=True)
class Stream:
    id: str
    lo: int
    hi: int
    commands: tuple[Occurrence, ...]


@dataclass(frozen=True)
class Multistream:
    name: str
    blocks: int
    initial: tuple[tuple[int, bytes], ...]
    settings: Settings
    streams: tuple[Stream, ...]
    occurrences: tuple[Occurrence, ...]
    precedence: tuple[tuple[str, str], ...]
    target_stream: str
    target: str
    cut: str

    def by_id(self):
        return {occurrence.id: occurrence for occurrence in self.occurrences}

    def stream_index(self):
        return {stream.id: index for index, stream in enumerate(self.streams)}

    def position(self):
        return {occurrence.id: index for index, occurrence in enumerate(self.occurrences)}

    def document(self):
        return {'format': 1, 'name': self.name, 'blocks': self.blocks,
                'initial': [{'block': address, 'data': data.hex()} for address, data in self.initial],
                'settings': self.settings.document(),
                'streams': [{'id': stream.id, 'interval': [stream.lo, stream.hi],
                             'commands': [occurrence_document(item) for item in stream.commands]}
                            for stream in self.streams],
                'orders': [{'before': before, 'after': after} for before, after in self.precedence],
                'target': {'stream': self.target_stream, 'id': self.target},
                'cut': {'stream': self.stream_for(self.cut), 'id': self.cut}}

    def stream_for(self, occurrence_id):
        for stream in self.streams:
            if any(item.id == occurrence_id for item in stream.commands):
                return stream.id
        return None


def occurrence_document(occurrence):
    result = occurrence.command.document()
    result['interval'] = [occurrence.lo, occurrence.hi]
    return result


def parse_interval(value, label):
    if not isinstance(value, list) or len(value) != 2:
        raise InputError('bad_interval', f'{label}须为两个整数刻度 [最低完成, 最高完成]。')
    lo = bounded(value[0], 0, MAX_INTERVAL, label + '下界')
    hi = bounded(value[1], 0, MAX_INTERVAL, label + '上界')
    if lo > hi:
        raise InputError('contradictory_interval', f'{label}的最低完成晚于最高完成。')
    return lo, hi


def parse_initial(value, blocks):
    if not isinstance(value, list) or len(value) > blocks:
        raise InputError('bad_initial', '初始映像须为有效块数组。')
    seen = {}
    for row in value:
        fields(row, ('block', 'data'))
        address = bounded(row['block'], 0, blocks - 1, '初始块地址')
        if address in seen:
            raise InputError('duplicate_block', f'初始映像地址 {address} 重复。')
        seen[address] = block_bytes(row['data'])
    return tuple(sorted(seen.items()))


def parse_multistream(value):
    fields(value, ('format', 'name', 'blocks', 'initial', 'settings', 'streams',
                   'orders', 'target', 'cut'))
    bounded(value['format'], 1, 1, '跨流版本')
    name = value['name']
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
        raise InputError('bad_name', '演练名称须为 1 至 80 个字符。')
    name = name.strip()
    if any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in name):
        raise InputError('bad_name', '演练名称含无效字符。')
    blocks = bounded(value['blocks'], 2, 128, '块数量')
    initial = parse_initial(value['initial'], blocks)
    settings = parse_settings(value['settings'])
    rows = value['streams']
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_STREAMS:
        raise InputError('bad_streams', f'采集流须为 1 至 {MAX_STREAMS} 条。')
    streams, occurrences, seen_streams = [], [], set()
    for row in rows:
        fields(row, ('id', 'interval', 'commands'))
        stream_id = identifier(row['id'])
        if stream_id in seen_streams:
            raise InputError('duplicate_stream', f'采集流标识 {stream_id} 重复。')
        seen_streams.add(stream_id)
        lo, hi = parse_interval(row['interval'], f'采集流 {stream_id} 区间')
        raw_commands = row['commands']
        if not isinstance(raw_commands, list) or not 1 <= len(raw_commands) <= MAX_COMMANDS:
            raise InputError('bad_stream_commands',
                             f'采集流 {stream_id} 须包含 1 至 {MAX_COMMANDS} 条命令。')
        kept, previous_lo = [], None
        for position, raw in enumerate(raw_commands, 1):
            op = raw.get('op') if isinstance(raw, dict) else None
            if op not in COMMAND_ARGS:
                raise InputError('bad_command', '命令必须为 read、write、fua、flush、drain 或 cut。')
            if op == 'read':
                raise InputError('bad_command',
                                 f'采集流 {stream_id} 的命令 {raw.get("id")} 是 read；读会引入额外的落稳路径，'
                                 '跨流演练只接受 write、fua、flush、drain 或 cut。')
            fields(raw, ('id', 'op', *COMMAND_ARGS[op], 'interval'))
            command = parse_command({key: raw[key] for key in ('id', 'op', *COMMAND_ARGS[op])}, blocks)
            command_lo, command_hi = parse_interval(raw['interval'],
                                                    f'采集流 {stream_id} 的命令 {command.id} 区间')
            if not lo <= command_lo <= command_hi <= hi:
                raise InputError('contradictory_interval',
                                 f'采集流 {stream_id} 的区间 [{lo}, {hi}] 不包含命令 {command.id} 的区间 '
                                 f'[{command_lo}, {command_hi}]。')
            if previous_lo is not None and command_hi < previous_lo:
                raise InputError('contradictory_interval',
                                 f'采集流 {stream_id} 的命令 {command.id} 最晚在 {command_hi} 完成，'
                                 f'但流内它必须晚于前一条命令（前一条最早在 {previous_lo} 完成）。')
            kept.append(Occurrence(command, stream_id, command_lo, command_hi, position))
            previous_lo = command_lo
        streams.append(Stream(stream_id, lo, hi, tuple(kept)))
        occurrences.extend(kept)
    if len({item.id for item in occurrences}) != len(occurrences):
        raise InputError('duplicate_command', '请求标识在全部采集流中重复。')
    if len(occurrences) > MAX_COMMANDS:
        raise InputError('bad_commands', f'合计命令不得超过 {MAX_COMMANDS} 条。')
    by_id = {item.id: item for item in occurrences}
    raw_orders = value['orders']
    if not isinstance(raw_orders, list) or len(raw_orders) > MAX_COMMANDS:
        raise InputError('bad_orders', f'明确先后关系须为至多 {MAX_COMMANDS} 条数组。')
    precedence, seen_orders = [], set()
    for order in raw_orders:
        fields(order, ('before', 'after'))
        before, after = identifier(order['before']), identifier(order['after'])
        for token in (before, after):
            if token not in by_id:
                raise InputError('unknown_reference', f'先后关系引用了不存在的命令 {token}。', 404)
        if before == after:
            raise InputError('bad_orders', f'先后关系不能自我引用：{before}。')
        if (before, after) in seen_orders:
            raise InputError('duplicate_order', f'先后关系 {before}→{after} 重复。')
        seen_orders.add((before, after))
        precedence.append((before, after))
    stream_ids = {stream.id for stream in streams}
    target = value['target']
    fields(target, ('stream', 'id'))
    target_stream, target_id = identifier(target['stream']), identifier(target['id'])
    cut = value['cut']
    fields(cut, ('stream', 'id'))
    cut_stream, cut_id = identifier(cut['stream']), identifier(cut['id'])
    for stream_id, command_id, label in ((target_stream, target_id, '写身份'),
                                         (cut_stream, cut_id, '掉电命令')):
        if stream_id not in stream_ids:
            raise InputError('unknown_reference', f'找不到采集流 {stream_id}。', 404)
        if command_id not in by_id:
            raise InputError('unknown_reference', f'找不到{label} {command_id}。', 404)
        if by_id[command_id].stream != stream_id:
            raise InputError('unknown_reference',
                             f'{label} {command_id} 属于采集流 {by_id[command_id].stream}，'
                             f'与声明的 {stream_id} 不符。', 404)
    if by_id[target_id].command.op not in ('write', 'fua'):
        raise InputError('bad_target', f'写身份 {target_id} 不是普通写或强制写。')
    if by_id[cut_id].command.op != 'cut':
        raise InputError('bad_cut', f'指定命令 {cut_id} 不是掉电命令。')
    return Multistream(name, blocks, initial, settings, tuple(streams), tuple(occurrences),
                       tuple(precedence), target_stream, target_id, cut_id)


class Constraints:
    """命令图；每条边是一条必须满足的先后约束。"""

    def __init__(self, ids):
        self.nodes = tuple(ids)
        self.succ = {node: {} for node in self.nodes}

    def add(self, before, after, reason):
        if before not in self.succ or after not in self.succ:
            raise KeyError((before, after))
        self.succ[before].setdefault(after, reason)

    def copy(self):
        other = Constraints(self.nodes)
        other.succ = {node: dict(rows) for node, rows in self.succ.items()}
        return other

    def edges(self):
        return [(before, after, reason) for before, rows in self.succ.items()
                for after, reason in rows.items()]

    def reachable(self, source, goal):
        seen, stack = set(), [source]
        while stack:
            node = stack.pop()
            if node == goal:
                return True
            if node in seen:
                continue
            seen.add(node)
            stack.extend(self.succ[node])
        return False

    def cycle(self):
        colour, path, position = {node: 0 for node in self.nodes}, [], {}

        def visit(node):
            colour[node] = 1
            position[node] = len(path)
            path.append(node)
            for after in self.succ[node]:
                if colour[after] == 1:
                    loop = path[position[after]:] + [after]
                    return tuple((loop[index], loop[index + 1])
                                 for index in range(len(loop) - 1))
                if colour[after] == 0:
                    found = visit(after)
                    if found is not None:
                        return found
            path.pop()
            position.pop(node)
            colour[node] = 2
            return None

        for node in self.nodes:
            if colour[node] == 0:
                found = visit(node)
                if found is not None:
                    return tuple(found)
        return ()


def constraint_graph(document):
    """建立三类约束并拒绝矛盾输入。"""
    graph = Constraints([item.id for item in document.occurrences])
    by_id = document.by_id()
    for stream in document.streams:
        for first, second in zip(stream.commands, stream.commands[1:]):
            graph.add(first.id, second.id, f'流内顺序 {first.id}→{second.id}')
    for before, after in document.precedence:
        graph.add(before, after, f'明确先后 {before}→{after}')
    items = document.occurrences
    for index, first in enumerate(items):
        for second in items[index + 1:]:
            if first.hi < second.lo:
                graph.add(first.id, second.id,
                          f'区间不重叠：{first.id} 最晚 {first.hi} 完成，{second.id} 最早 {second.lo} 开始')
            elif second.hi < first.lo:
                graph.add(second.id, first.id,
                          f'区间不重叠：{second.id} 最晚 {second.hi} 完成，{first.id} 最早 {first.lo} 开始')
    cycle = graph.cycle()
    if cycle:
        detail = '；'.join(f'{before}→{after}（{graph.succ[before][after]}）'
                          for before, after in cycle)
        raise InputError('contradictory_order',
                         f'流内顺序、明确先后与完成时间区间互相矛盾：{detail}。', 422)
    if by_id[document.target].command.op == 'cut':  # 仅为防御性检查，解析时已挡住。
        raise InputError('bad_target', '写身份不能是掉电命令。')
    return graph

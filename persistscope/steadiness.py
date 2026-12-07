"""跨采集流掉电演练的判定：合法顺序枚举、写身份落稳与见证。

输入由 :mod:`persistscope.multistream` 严格解码，并已通过三类约束的环检测。本模块
在命令图的线性扩展上搜索，把每条顺序实际执行到指定掉电命令，然后核对选中的写身份
是否已在稳定介质上。每条被检查的顺序都能抽成一条单流录制，交给既有复演复核。

判定语言：

- ``always``：所有合法顺序里目标都落稳（需要枚举穷尽）。
- ``never``：所有合法顺序里目标都没落稳（需要枚举穷尽）。
- ``some``：找到落稳与未落稳两条见证，二者都合法。
- ``undecided``：搜索预算内还没覆盖全部合法顺序，结论分开陈述：见证已证明的
  部分，以及预算内仍待定的部分。

多个顺序落到相同介质状态时按状态合并计数，避免把同一条设备状态重复归因。
"""

from dataclasses import dataclass
from types import SimpleNamespace

from .device import Device
from .errors import InputError
from .medium import Version
from .multistream import (Constraints, Multistream, constraint_graph, parse_multistream)
from .recordings import Recording
from .replay import replay
from .settings import Settings
from .validation import bounded, identifier

DEFAULT_BUDGET = 256
MAX_BUDGET = 4096
SYNC_CAUSES = ('flush', 'drain')


def _shim(document):
    return SimpleNamespace(initial=document.initial, blocks=document.blocks)


def _target_version(occurrence):
    return Version(occurrence.command.data, occurrence.command.id, 0)


def simulate_order(document, settings, ids):
    """执行 ids 中掉电命令之前的全部命令，再执行掉电命令，返回介质与证据。"""
    by_id = document.by_id()
    if document.cut not in ids:
        raise InputError('bad_order', '顺序中缺少指定掉电命令。')
    cut_at = ids.index(document.cut)
    device = Device(_shim(document), settings)
    commits = []
    for step, occurrence_id in enumerate(ids[:cut_at], 1):
        occurrence = by_id[occurrence_id]
        if occurrence.command.op == 'cut':
            device.execute(occurrence.command, step)
            continue
        effects = device.execute(occurrence.command, step)
        commits.extend(effects.commits)
    device.execute(by_id[document.cut].command, cut_at + 1)
    medium = tuple((address, version.data.hex(), version.write)
                   for address, version in device.medium.versions())
    target = by_id[document.target]
    current = device.medium.read(target.command.block)
    stable = current.write == document.target
    found = [{'block': commit['block'], 'write': commit['write'], 'cause': commit['cause']}
             for commit in commits]
    last = {}
    for commit in commits:
        last[commit['block']] = commit
    persisted = [{'block': address, 'write': write, 'data': data,
                  'cause': last.get(address, {}).get('cause')}
                 for address, data, write in medium if write is not None]
    return {'stable': stable, 'medium': medium, 'commits': found,
            'persisted': persisted, 'last_commit': last,
            'target_block': {'data': current.data.hex(), 'write': current.write},
            'signature': medium}


def _closure(graph):
    """传递闭包：把经由任意命令的先后传递都算作合法顺序约束。"""
    nodes = list(graph.nodes)
    index = {node: position for position, node in enumerate(nodes)}
    reach = [0] * len(nodes)
    for before, rows in graph.succ.items():
        mask = 0
        for after in rows:
            mask |= 1 << index[after]
        reach[index[before]] |= mask
    for pivot in range(len(nodes)):
        bit = 1 << pivot
        for source in range(len(nodes)):
            if reach[source] & bit:
                reach[source] |= reach[pivot]
    predecessors = [0] * len(nodes)
    for source in range(len(nodes)):
        mask = reach[source]
        for target in range(len(nodes)):
            if mask & (1 << target):
                predecessors[target] |= 1 << source
    reachable = {nodes[source]: set() for source in range(len(nodes))}
    for source in range(len(nodes)):
        mask = reach[source]
        for target in range(len(nodes)):
            if mask & (1 << target):
                reachable[nodes[source]].add(nodes[target])
    return nodes, predecessors, reachable


def _priority(document, nodes):
    by_id = document.by_id()
    stream_index = document.stream_index()
    return tuple(sorted(range(len(nodes)),
                        key=lambda i: (by_id[nodes[i]].lo, by_id[nodes[i]].hi,
                                       stream_index[by_id[nodes[i]].stream],
                                       by_id[nodes[i]].position)))


def _linear_extensions(document, graph, budget):
    """按固定优先级枚举至多 budget 条线性扩展。

    ``more`` 表示确实存在第 budget+1 条合法顺序：枚举时一旦越界就立刻停下，不会
    为了确认「还有剩余」而把全部顺序走一遍。
    """
    nodes, predecessors, _ = _closure(graph)
    priority = _priority(document, nodes)
    total = len(nodes)
    full = (1 << total) - 1
    extensions = []

    def walk(prefix, executed):
        if executed == full:
            if len(extensions) >= budget:
                raise StopIteration
            extensions.append(prefix)
            return
        for node in priority:
            if executed & (1 << node):
                continue
            if predecessors[node] & ~executed:
                continue
            walk(prefix + (node,), executed | (1 << node))

    try:
        walk((), 0)
        more = False
    except StopIteration:
        more = True
    return nodes, extensions, more, full, predecessors, priority


def _evaluate(document, settings, nodes, extensions):
    by_id = document.by_id()
    target = by_id[document.target]
    states, stable_witness, unstable_witness = {}, None, None
    evaluated = 0
    stopped = False
    for prefix in extensions:
        order = tuple(nodes[node] for node in prefix)
        result = simulate_order(document, settings, order)
        evaluated += 1
        signature = result['signature']
        group = states.get(signature)
        if group is None:
            states[signature] = {'stable': result['stable'], 'orders': 1,
                                 'target_block': result['target_block']}
        else:
            group['orders'] += 1
        if result['stable'] and stable_witness is None:
            stable_witness = order
        elif not result['stable'] and unstable_witness is None:
            unstable_witness = order
        if stable_witness is not None and unstable_witness is not None:
            stopped = True
            break
    return {'evaluated': evaluated, 'states': states, 'stable_witness': stable_witness,
            'unstable_witness': unstable_witness, 'stopped_early': stopped}


def _witness(document, settings, ids, label, satisfied_expected=True):
    by_id = document.by_id()
    cut_at = ids.index(document.cut)
    commands = tuple([by_id[item].command for item in ids[:cut_at]]
                     + [by_id[document.cut].command])
    name = f'{document.name}｜{label}'[:80]
    recording = Recording(name, document.blocks, document.initial, commands)
    evidence = replay(recording, settings)
    cut_event = evidence['events'][-1]
    target = by_id[document.target]
    stable = cut_event['blocks'][target.command.block]['stable']
    found = stable['write'] == document.target
    checked = found == satisfied_expected

    commits = [commit for event in evidence['events'][:-1]
               for commit in event['effects']['commits']]
    last = {}
    for commit in commits:
        last[commit['block']] = commit
    persisted = []
    for row in cut_event['blocks']:
        if row['stable']['write'] is not None:
            persisted.append({'block': row['block'], 'write': row['stable']['write'],
                              'data': row['stable']['data'],
                              'cause': last.get(row['block'], {}).get('cause')})
    covered = [{'block': commit['block'], 'write': commit['write'], 'cause': commit['cause']}
               for commit in commits if commit['cause'] in SYNC_CAUSES]
    forced = [{'block': commit['block'], 'write': commit['write'], 'cause': commit['cause']}
              for commit in commits if commit['cause'] == 'fua']
    direct = [{'block': commit['block'], 'write': commit['write'], 'cause': commit['cause']}
              for commit in commits if commit['cause'] == 'through']
    return {'label': label, 'recording': recording.document(),
            'verified': checked,
            'target': {'write': document.target, 'block': target.command.block,
                       'found_on_medium': stable['write'],
                       'covered_by_sync': any(item['write'] == document.target for item in covered)},
            'persisted': persisted, 'sync_covered': covered,
            'force_covered': forced, 'direct_covered': direct,
            'loss': cut_event['effects']['lost'],
            'commands': len(commands)}


def _order_section(document, graph, ids):
    by_id = document.by_id()
    if not isinstance(ids, list) or len(ids) != len(document.occurrences):
        raise InputError('bad_order', '显式顺序须列出全部命令标识，每条恰好一次。')
    cleaned = []
    for token in ids:
        cleaned.append(identifier(token))
    if len(set(cleaned)) != len(cleaned) or set(cleaned) != set(by_id):
        raise InputError('bad_order', '显式顺序必须恰好包含全部命令标识各一次。')
    position = {token: index for index, token in enumerate(cleaned)}
    violations = []
    for before, after, reason in graph.edges():
        if position[before] > position[after]:
            violations.append({'before': before, 'after': after, 'reason': reason})
    legal = not violations
    result = {'legal': legal, 'violations': violations[:8]}
    if legal:
        outcome = simulate_order(document, document.settings, tuple(cleaned))
        result['target'] = {'stable': outcome['stable'],
                            'found_on_medium': outcome['target_block']['write']}
        result['witness'] = _witness(document, document.settings, tuple(cleaned), '显式顺序')
    return result


def analyze(value):
    """入口：校验输入、枚举合法顺序并返回判定与见证。"""
    if not isinstance(value, dict):
        raise InputError('bad_fields', '演练输入须为对象。')
    budget = value.get('budget', DEFAULT_BUDGET)
    if not isinstance(budget, int) or isinstance(budget, bool) or not 1 <= budget <= MAX_BUDGET:
        raise InputError('bad_number', f'搜索预算必须是 1 至 {MAX_BUDGET} 的整数。')
    document = parse_multistream({key: item for key, item in value.items()
                                  if key not in ('budget', 'order')})
    graph = constraint_graph(document)
    closure = _closure(graph)
    nodes = closure[0]
    target_after_cut = document.target in closure[2].get(document.cut, set())
    if target_after_cut:
        # 掉电是所有合法顺序中目标写的前驱：目标不可能在掉电前落稳。
        prefixes = _linear_extensions(document, graph, 1)[1]
        search = _evaluate(document, document.settings, nodes, prefixes[:1])
        verdict, more = 'never', False
    else:
        _, extensions, more, _, _, _ = _linear_extensions(document, graph, budget)
        search = _evaluate(document, document.settings, nodes, extensions)
    exhausted = not more
    stable_seen = search['stable_witness'] is not None
    unstable_seen = search['unstable_witness'] is not None
    evaluated = search['evaluated']
    if search['stopped_early']:
        exhausted = False
    if stable_seen and unstable_seen:
        verdict = 'some'
    elif target_after_cut:
        verdict = 'never'
    elif exhausted:
        verdict = 'always' if stable_seen else 'never'
    else:
        verdict = 'undecided'
    states = [{'stable': group['stable'], 'orders': group['orders'],
               'target_block': group['target_block']}
              for group in list(search['states'].values())[:24]]
    witnesses = {}
    if search['stable_witness'] is not None:
        witnesses['stable'] = _witness(document, document.settings, search['stable_witness'],
                                       '落稳见证', True)
    if search['unstable_witness'] is not None:
        witnesses['unstable'] = _witness(document, document.settings,
                                         search['unstable_witness'], '未落稳见证', False)
    remaining = not exhausted and not search['stopped_early']
    result = {
        'name': document.name, 'blocks': document.blocks,
        'settings': document.settings.document(), 'verdict': verdict,
        'target': {'stream': document.target_stream, 'write': document.target,
                   'block': target_block(document),
                   'op': document.by_id()[document.target].command.op},
        'cut': {'stream': document.stream_for(document.cut), 'command': document.cut,
                'at': [document.by_id()[document.cut].lo, document.by_id()[document.cut].hi]},
        'search': {'budget': budget, 'evaluated': evaluated, 'exhausted': exhausted,
                   'stopped_early': search['stopped_early'],
                   'distinct_states': len(search['states']), 'states': states},
        'proven': {'stable_order': stable_seen, 'unstable_order': unstable_seen},
        'undecided': {'remaining': remaining,
                      'any_stable_order': remaining and not stable_seen,
                      'any_unstable_order': remaining and not unstable_seen,
                      'all_orders_stable': remaining and stable_seen and not unstable_seen,
                      'all_orders_unstable': remaining and unstable_seen and not stable_seen},
        'witnesses': witnesses,
    }
    if 'order' in value:
        result['order'] = _order_section(document, graph, value['order'])
    return result


def target_block(document):
    return document.by_id()[document.target].command.block

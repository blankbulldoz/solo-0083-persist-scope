"""把生产复演结果投影为语义核对视图，并定位首个分歧。

``normalize_production`` 只做形状投影（不做任何预期判定）；预期值始终来自
:mod:`persistscope.semverify.oracle`。``first_divergence`` 对两份同构迹线做
位置化深比较，返回第一个不一致的路径与两侧叶子值。
"""

import json
from pathlib import Path

from .oracle import run_reference

BUNDLE_KIND = 'persistscope-semverify-failure/1'


def version_view(version):
    return {'data': version['data'], 'write': version['write']}


def block_row(row):
    return {
        'block': row['block'],
        'stable': version_view(row['stable']),
        'visible': version_view(row['visible']),
        'residency': row['residency'],
    }


def normalize_production(result):
    """将 ``persistscope.replay.replay`` 的文档投影为 oracle 同构视图。"""
    initial = [block_row(row) for row in result['initial']]
    events = []
    for event in result['events']:
        effects = event['effects']
        read = effects['read']
        events.append({
            'index': event['index'],
            'command_id': event['command']['id'],
            'op': event['command']['op'],
            'epoch': event['epoch'],
            'dirty': event['dirty'],
            'read': None if read is None else {
                'block': read['block'],
                'data': read['data'],
                'write': read['write'],
                'source': read['source'],
            },
            'commits': [
                {'block': c['block'], 'data': c['data'],
                 'write': c['write'], 'cause': c['cause']}
                for c in effects['commits']
            ],
            'evictions': [
                {'block': v['block'], 'dirty': v['dirty'], 'write': v['write']}
                for v in effects['evictions']
            ],
            'lost': [
                {'block': item['block'],
                 'acknowledged': version_view(item['acknowledged']),
                 'recovered': version_view(item['recovered'])}
                for item in effects['lost']
            ],
            'blocks': [block_row(row) for row in event['blocks']],
        })
    return {'initial': initial, 'events': events}


def compare_case(recording, settings, production_result):
    """运行独立 oracle 并与生产迹线逐步骤比较。

    返回 ``(reference_view, actual_view, divergence)``；``divergence`` 为
    ``None`` 表示完全一致，否则是 :func:`first_divergence` 的结果。
    """
    reference = run_reference(recording, settings)
    actual = normalize_production(production_result)
    divergence = first_divergence(reference, actual)
    return reference, actual, divergence


def first_divergence(expected, actual, path=()):
    """返回首个分歧 ``{'path': [...], 'path_text': ..., 'expected':..., 'actual':...}``。"""
    if type(expected) is not type(actual) and not (
            isinstance(expected, (list, dict)) and isinstance(actual, (list, dict))):
        return _divergence(path, expected, actual)
    if isinstance(expected, dict):
        if set(expected) != set(actual):
            missing = sorted(set(expected) - set(actual))
            extra = sorted(set(actual) - set(expected))
            return _divergence(path + ('<keys>',),
                               {'missing': missing}, {'extra': extra})
        for key in expected:  # 按插入顺序；双方 schema 键序一致
            found = first_divergence(expected[key], actual[key], path + (key,))
            if found:
                return found
        return None
    if isinstance(expected, list):
        if len(expected) != len(actual):
            return _divergence(path + ('<length>',), len(expected), len(actual))
        for index, (left, right) in enumerate(zip(expected, actual)):
            found = first_divergence(left, right, path + (index,))
            if found:
                return found
        return None
    if expected != actual:
        return _divergence(path, expected, actual)
    return None


def _divergence(path, expected, actual):
    return {'path': list(path), 'path_text': render_path(path),
            'expected': expected, 'actual': actual}


_FIELD_NAMES = {
    'initial': '初始快照', 'events': '逐事件迹线', 'read': '读事实',
    'commits': '介质写记录', 'evictions': '淘汰见证', 'lost': '掉电遗失对照',
    'blocks': '逐块快照', 'stable': '介质值', 'visible': '主机可见值',
    'acknowledged': '已确认写身份', 'recovered': '恢复介质值',
    'data': '字节', 'write': '真实写身份', 'cause': '落稳原因',
    'source': '读来源', 'residency': '驻留状态', 'dirty': '脏标记/脏槽数',
    'block': '地址', 'epoch': '上电代次', 'index': '步骤序号',
    'command_id': '命令 ID', 'op': '命令', '<length>': '集合长度',
    '<keys>': '字段集合',
}


def render_path(path):
    """把位置路径渲染成可读的定位串（列表下标为 0 基）。"""
    text = 'trace'
    for token in path:
        if isinstance(token, int):
            text += f'[{token}]'
        else:
            text += '.' + _FIELD_NAMES.get(token, str(token))
    return text


def write_failure_bundle(directory, case_id, tier, recording, settings,
                         reference, actual, divergence, transport='inprocess'):
    """把“可单独复演的输入 + 两侧完整迹线 + 首个分歧”写成失败包。"""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    safe = ''.join(ch if ch.isalnum() or ch in '._-' else '_' for ch in case_id)
    path = directory / f'{safe}.json'
    bundle = {
        'bundle': BUNDLE_KIND,
        'case_id': case_id,
        'tier': tier,
        'transport': transport,
        'recording': recording,
        'settings': settings,
        'first_divergence': divergence,
        'oracle_trace': reference,
        'production_trace': actual,
        'replay': {
            'cli': f'python3 -m persistscope.semverify case "{path}"',
            'http': 'POST /api/steadiness/recordings 后 POST /api/steadiness/replay，'
                    '请求体 {"digest": <返回摘要>, "settings": <bundle.settings>}',
        },
    }
    path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=False),
                     encoding='utf-8')
    return path


def load_bundle(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))

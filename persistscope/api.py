"""本机同源资源及请求入口。

整段复演、逐条会话与延迟查询在这里汇合：``/replay`` 一次走完录制，
``POST /sessions`` 另起一份可暂停的独立复演，随后每次前进返回同一执行边界
产出的冻结帧，``GET /sessions/{id}/events/{index}`` 晚些时候再取回旧帧。
"""

import json
import re
from pathlib import Path

from .comparison import compare
from .errors import InputError
from .handoff import export_recording, import_recording
from .recordings import parse_recording
from .replay import replay
from .retention import parse_index, parse_retention
from .session import outcome
from .settings import parse_settings
from .validation import digest_value, fields

PREFIX = '/api/steadiness'
ROOT = Path(__file__).resolve().parents[1]
EVENT_INDEX = re.compile(r'\d{1,3}', re.ASCII)


def get(catalog, sessions, route):
    if route == '/example':
        return json.loads((ROOT / 'examples/nameplate.json').read_text(encoding='utf-8'))
    if route == '/recordings':
        return catalog.list()
    if route.startswith('/recordings/'):
        return catalog.get(digest_value(route.removeprefix('/recordings/'))).document()
    if route == '/sessions':
        return {'sessions': [{'session': identifier, **state}
                             for identifier, state in sessions.states()]}
    parts = route.removeprefix('/').split('/')
    if len(parts) == 2 and parts[0] == 'sessions':
        session = sessions.get(parts[1])
        return {**session.document(), 'state': session.state()}
    if len(parts) == 4 and parts[0] == 'sessions' and parts[2] == 'events':
        if EVENT_INDEX.fullmatch(parts[3]) is None:
            raise InputError('bad_index', '事件序号须为 1 至 256。')
        return sessions.get(parts[1]).recall(parse_index(int(parts[3])))
    raise InputError('missing_route', '没有此接口。', 404)


def post(catalog, sessions, route, value):
    if route == '/recordings':
        return catalog.save(parse_recording(value))
    if route == '/import':
        return import_recording(value, catalog)
    if route == '/compare':
        fields(value, ('digest', 'left', 'right'))
        recording = catalog.get(digest_value(value['digest']))
        return compare(recording, parse_settings(value['left']), parse_settings(value['right']))
    if route == '/sessions':
        fields(value, ('digest', 'settings', 'keep'))
        recording = catalog.get(digest_value(value['digest']))
        settings = parse_settings(value['settings'])
        identifier = sessions.open(recording, settings, parse_retention(value['keep']))
        session = sessions.get(identifier)
        return {'session': identifier, **session.document(), 'initial': session.initial.document(),
                'state': session.state()}
    parts = route.removeprefix('/').split('/')
    if len(parts) == 3 and parts[0] == 'sessions' and parts[2] == 'step':
        fields(value, ('steps',))
        steps = value['steps']
        if type(steps) is not int or not 0 <= steps <= 256:
            raise InputError('bad_steps', '前进步数须为 0 至 256。')
        session = sessions.get(parts[1])
        produced = session.advance(steps)
        return {'session': parts[1], 'steps': [frame.document() for frame in produced],
                'summary': session.metrics.document(), 'state': session.state(),
                'retained': session.retained_indices()}
    if len(parts) == 3 and parts[0] == 'sessions' and parts[2] == 'close':
        if value != {}:
            raise InputError('bad_fields', '关闭会话只接受空对象。')
        return sessions.close(parts[1]).state()
    if route == '/export':
        fields(value, ('digest', 'settings'))
        return export_recording(catalog.get(digest_value(value['digest'])),
                                parse_settings(value['settings']))
    if route == '/replay':
        if not isinstance(value, dict) or value.keys() not in ({'digest', 'settings'},
                                                               {'digest', 'settings', 'keep'}):
            raise InputError('bad_fields', '字段必须为：digest、settings，可选 keep')
        keep = value.get('keep', 'all')
        if keep not in ('all', 'none'):
            raise InputError('bad_keep', 'keep 须为 all 或 none。')
        recording = catalog.get(digest_value(value['digest']))
        settings = parse_settings(value['settings'])
        return outcome(recording, settings) if keep == 'none' else replay(recording, settings)
    raise InputError('missing_route', '没有此接口。', 404)
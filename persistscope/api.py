import json
from pathlib import Path

from .comparison import compare
from .errors import InputError
from .handoff import export_recording, import_recording
from .recordings import parse_recording
from .reduce import DEFAULT_BUDGET, MAX_BUDGET, MIN_BUDGET, reduce_recording
from .replay import replay
from .settings import parse_settings
from .validation import bounded, digest_value, fields, identifier

PREFIX = '/api/steadiness'
ROOT = Path(__file__).resolve().parents[1]


def get(catalog, route):
    if route == '/example':
        return json.loads((ROOT / 'examples/nameplate.json').read_text(encoding='utf-8'))
    if route == '/recordings':
        return catalog.list()
    if route.startswith('/recordings/'):
        return catalog.get(digest_value(route.removeprefix('/recordings/'))).document()
    raise InputError('missing_route', '没有此接口。', 404)


def post(catalog, route, value):
    if route == '/recordings':
        return catalog.save(parse_recording(value))
    if route == '/import':
        return import_recording(value, catalog)
    if route == '/reduce':
        if not isinstance(value, dict):
            raise InputError('bad_fields', '约简请求须为 JSON 对象。')
        for key in ('digest', 'settings', 'cut_id', 'block'):
            if key not in value:
                raise InputError('bad_fields', f'约简请求缺少字段：{key}')
        recording = catalog.get(digest_value(value['digest']))
        settings = parse_settings(value['settings'])
        cut_id = identifier(value['cut_id'])
        block = bounded(value['block'], 0, recording.blocks - 1, '块地址')
        budget = value.get('budget', DEFAULT_BUDGET)
        budget = bounded(budget, MIN_BUDGET, MAX_BUDGET, '检查预算')
        group_sweep = value.get('group_sweep', True)
        if not isinstance(group_sweep, bool):
            raise InputError('bad_group_sweep', 'group_sweep 须为布尔值。')
        return reduce_recording(recording, settings, cut_id, block,
                                budget=budget, group_sweep=group_sweep)
    if route == '/compare':
        fields(value, ('digest', 'left', 'right'))
        recording = catalog.get(digest_value(value['digest']))
        return compare(recording, parse_settings(value['left']), parse_settings(value['right']))
    if route in ('/export', '/replay'):
        fields(value, ('digest', 'settings'))
        recording = catalog.get(digest_value(value['digest']))
        settings = parse_settings(value['settings'])
        return export_recording(recording, settings) if route == '/export' else replay(recording, settings)
    raise InputError('missing_route', '没有此接口。', 404)

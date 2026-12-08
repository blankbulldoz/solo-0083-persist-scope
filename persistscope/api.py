import json
from pathlib import Path

from .comparison import compare
from .errors import InputError
from .handoff import export_recording, import_recording
from .lineage import trace
from .recordings import parse_recording
from .replay import replay
from .settings import parse_settings
from .validation import bounded, digest_value, fields, optional_fields

PREFIX = '/api/steadiness'
ROOT = Path(__file__).resolve().parents[1]
SCOPES = ('recording', 'block')


def trace_request(recording, settings, value):
    block = value.get('block')
    if block is None:
        if value.get('scope') == 'block':
            raise InputError('missing_block', '按地址追查须提供 block。')
        return trace(recording, settings)
    if value.get('scope') == 'recording':
        raise InputError('bad_fields', '整段追查不接受 block。')
    return trace(recording, settings, bounded(block, 0, recording.blocks - 1, '追查地址'))


def handoff_scope(value):
    scope = value.get('scope', 'recording')
    if scope not in SCOPES:
        raise InputError('bad_scope', '交接范围须为 recording 或 block。')
    if scope == 'block':
        if 'block' not in value:
            raise InputError('missing_block', '按地址交接须提供 block。')
        return scope, value['block']
    return scope, None


def get(catalog, route):
    if route in ('/example', '/lineage-example'):
        name = 'nameplate.json' if route == '/example' else 'lineage.json'
        return json.loads((ROOT / 'examples' / name).read_text(encoding='utf-8'))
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
    if route == '/compare':
        fields(value, ('digest', 'left', 'right'))
        recording = catalog.get(digest_value(value['digest']))
        return compare(recording, parse_settings(value['left']), parse_settings(value['right']))
    if route in ('/export', '/replay', '/trace'):
        provided = optional_fields(value, ('digest', 'settings'), ('scope', 'block'))
        recording = catalog.get(digest_value(value['digest']))
        settings = parse_settings(value['settings'])
        if route == '/replay':
            if 'scope' in provided or 'block' in provided:
                raise InputError('bad_fields', '复演不接受 scope 或 block；追查请用 /trace。')
            return replay(recording, settings)
        if route == '/export':
            return export_recording(recording, settings, *handoff_scope(provided))
        return trace_request(recording, settings, provided)
    raise InputError('missing_route', '没有此接口。', 404)

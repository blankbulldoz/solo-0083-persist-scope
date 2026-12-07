import json
from pathlib import Path

from .comparison import compare
from .errors import InputError
from .handoff import export_recording, import_recording
from .recordings import parse_recording
from .replay import replay
from .scenarios import SCENARIOS, load_document
from .settings import parse_settings
from .validation import digest_value, fields

PREFIX = '/api/steadiness'
ROOT = Path(__file__).resolve().parents[1]


def get(catalog, route):
    if route == '/example':
        return json.loads((ROOT / 'examples/nameplate.json').read_text(encoding='utf-8'))
    if route == '/examples':
        return [{'key': key, 'name': load_document(key)['name'], 'description': meta['description'],
                 'slots': meta['slots']} for key, meta in SCENARIOS.items()]
    if route.startswith('/examples/'):
        key = route.removeprefix('/examples/')
        if key not in SCENARIOS:
            raise InputError('missing_example', '没有此内置场景。', 404)
        return load_document(key)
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
    if route in ('/export', '/replay'):
        fields(value, ('digest', 'settings'))
        recording = catalog.get(digest_value(value['digest']))
        settings = parse_settings(value['settings'])
        return export_recording(recording, settings) if route == '/export' else replay(recording, settings)
    raise InputError('missing_route', '没有此接口。', 404)

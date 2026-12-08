from .canonical import fingerprint
from .errors import InputError
from .lineage import trace
from .recordings import parse_recording
from .replay import MODEL_VERSION, replay
from .settings import parse_settings
from .validation import bounded, digest_value, optional_fields

BASE_KEYS = ('format', 'model', 'recording', 'recording_digest', 'settings', 'evidence_digest')
SCOPED_KEYS = (*BASE_KEYS, 'scope', 'block', 'lineage_digest')


def export_recording(recording, settings, scope='recording', block=None):
    """封包录制、策略、模型与复演摘要；按地址交接时另带该地址的身份链。"""
    package = {'format': 1, 'model': MODEL_VERSION, 'recording': recording.document(),
               'recording_digest': fingerprint(recording.document()), 'settings': settings.document(),
               'evidence_digest': fingerprint(replay(recording, settings))}
    if scope == 'recording':
        return package
    if scope != 'block':
        raise InputError('bad_scope', '交接范围须为 recording 或 block。')
    if block is None:
        raise InputError('missing_block', '按地址交接须提供 block。')
    traced = trace(recording, settings, bounded(block, 0, recording.blocks - 1, '交接地址'))
    package['scope'] = scope
    package['block'] = traced['block']
    package['lineage_digest'] = fingerprint(traced)
    return package


def import_recording(value, catalog):
    scoped = value.get('scope') == 'block' if isinstance(value, dict) else False
    optional = ('scope', 'block') if scoped else ()
    optional_fields(value, SCOPED_KEYS if scoped else BASE_KEYS, optional)
    if not scoped and value.get('scope') not in (None, 'recording'):
        raise InputError('bad_scope', '交接范围须为 recording 或 block。')
    bounded(value['format'], 1, 1, '交接版本')
    bounded(value['model'], MODEL_VERSION, MODEL_VERSION, '模型版本')
    recording = parse_recording(value['recording'])
    settings = parse_settings(value['settings'])
    expected = export_recording(recording, settings, 'block' if scoped else 'recording',
                                value.get('block'))
    for key in ('recording_digest', 'evidence_digest', 'lineage_digest'):
        if key in expected and digest_value(value[key]) != expected[key]:
            raise InputError('evidence_mismatch', '交接件与重新计算的证据不符。', 422)
    if scoped and value['block'] != expected['block']:
        raise InputError('evidence_mismatch', '交接件与重新计算的地址不符。', 422)
    return {**catalog.save(recording), 'settings': settings.document()}

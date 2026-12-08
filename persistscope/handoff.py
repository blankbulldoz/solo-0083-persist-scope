"""交接封装、核验、入册边界。

导出时先完整走完一份独立复演，再对这份冻结结果取摘要；入册时在接收端重新
走同一个执行边界，只有规范化录制、策略和结果摘要同时吻合才保存。
"""

from .canonical import fingerprint
from .errors import InputError
from .recordings import parse_recording
from .replay import MODEL_VERSION, replay
from .settings import parse_settings
from .validation import bounded, digest_value, fields


def export_recording(recording, settings):
    evidence = replay(recording, settings)
    return {'format': 1, 'model': MODEL_VERSION, 'recording': recording.document(),
            'recording_digest': fingerprint(recording.document()), 'settings': settings.document(),
            'evidence_digest': fingerprint(evidence)}


def import_recording(value, catalog):
    fields(value, ('format', 'model', 'recording', 'recording_digest', 'settings', 'evidence_digest'))
    bounded(value['format'], 1, 1, '交接版本')
    bounded(value['model'], MODEL_VERSION, MODEL_VERSION, '模型版本')
    recording = parse_recording(value['recording'])
    settings = parse_settings(value['settings'])
    expected = export_recording(recording, settings)
    for key in ('recording_digest', 'evidence_digest'):
        if digest_value(value[key]) != expected[key]:
            raise InputError('evidence_mismatch', '交接件与重新计算的证据不符。', 422)
    return {**catalog.save(recording), 'settings': settings.document()}

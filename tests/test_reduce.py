"""掉电见证约简引擎的离线回归测试（标准库 unittest）。

运行：``python3 -m unittest discover -s tests -v``
这些测试直接调用生产模块，不启动 HTTP 服务；HTTP 边界由
``python3 -m persistscope.verify reduce`` 覆盖。
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from persistscope.canonical import fingerprint  # noqa: E402
from persistscope.catalog import Catalog  # noqa: E402
from persistscope.errors import InputError  # noqa: E402
from persistscope.handoff import import_recording  # noqa: E402
from persistscope.recordings import parse_recording  # noqa: E402
from persistscope.replay import replay  # noqa: E402
from persistscope.reduce import (compact_trace, explain_certificate,  # noqa: E402
                                extract_witness, list_witnesses,
                                reduce_recording, subrecording)
from persistscope.settings import parse_settings  # noqa: E402

FIXTURE = ROOT / 'examples' / 'reduce_witness.json'
NAMEPLATE = ROOT / 'examples' / 'nameplate.json'
PATTERN = 'c0de' * 8


def load(path):
    return parse_recording(json.loads(path.read_text(encoding='utf-8')))


class ReduceWitnessTests(unittest.TestCase):
    def setUp(self):
        self.recording = load(FIXTURE)
        self.settings = parse_settings({'mode': 'back', 'slots': 3})

    def test_fixture_carries_same_byte_distinct_identity_witness(self):
        choices = list_witnesses(self.recording, self.settings)
        target = next(item for item in choices if item['cut_id'] == 'cut-field' and item['block'] == 0)
        self.assertEqual(target['lost_write'], 'w-lost')
        self.assertEqual(target['recovered_write'], 'w-stable')
        self.assertEqual(target['lost_data'], target['recovered_data'], PATTERN)
        self.assertTrue(target['same_bytes'])

    def test_reduction_keeps_causal_core_and_certificate(self):
        report = reduce_recording(self.recording, self.settings, 'cut-field', 0, budget=1000)
        reduction = report['reduction']
        self.assertEqual(reduction['original_commands'], 30)
        self.assertEqual(reduction['kept_ids'], [
            'w-stable', 'chain-fill-2', 'chain-order-touch',
            'rd-evict-stable', 'w-lost', 'cut-field',
        ])
        self.assertEqual(reduction['reduced_commands'], 6)
        self.assertTrue(report['witness_preserved'])
        recomputed = report['witness_recomputed']
        self.assertEqual((recomputed['lost_write'], recomputed['recovered_write']),
                         ('w-lost', 'w-stable'))
        self.assertTrue(report['identity_note']['same_bytes_lost_vs_recovered'])

        cert = report['certification']
        self.assertTrue(cert['single_deletion_minimal'])
        self.assertEqual(cert['certificate_items'], 5)
        self.assertEqual(cert['unchecked_items'], [])
        self.assertTrue(all(
            row['checked'] and row['deletion_preserves_witness'] is False
            for row in report['certificate']))
        trigger = next(row for row in report['certificate'] if row['id'] == 'rd-evict-stable')
        self.assertIn('rd-evict-stable', trigger['explanation'])
        self.assertIn('淘汰', trigger['explanation'])
        self.assertEqual(report['lineage']['recovered_source']['event_id'], 'rd-evict-stable')
        self.assertEqual(report['lineage']['recovered_source']['cause'], 'evict')

        # 报告必须整体可 JSON 序列化，且约简录制本身通过严格校验。
        json.dumps(report, ensure_ascii=False)
        reduced = parse_recording(report['reduced_recording'])
        self.assertEqual([command.id for command in reduced.commands], reduction['kept_ids'])
        self.assertEqual(report['reduced_digest'], fingerprint(reduced.document()))

    def test_reduced_handoff_recomputes_in_fresh_catalog(self):
        report = reduce_recording(self.recording, self.settings, 'cut-field', 0, budget=1000)
        with tempfile.TemporaryDirectory() as temp:
            catalog = Catalog(Path(temp) / 'receiver.sqlite3')
            receipt = import_recording(report['handoff'], catalog)
            self.assertEqual(receipt['digest'], report['reduced_digest'])
            reopened = catalog.get(receipt['digest'])
            self.assertEqual([command.id for command in reopened.commands],
                             report['reduction']['kept_ids'])

    def test_budget_starvation_reports_uncertainty_but_keeps_witness(self):
        report = reduce_recording(self.recording, self.settings, 'cut-field', 0, budget=12)
        self.assertTrue(report['budget']['exhausted'])
        self.assertFalse(report['certification']['single_deletion_minimal'])
        self.assertTrue(report['uncertainty'])
        self.assertTrue(report['witness_preserved'])
        self.assertLess(len(report['reduction']['kept_ids']), 30)
        self.assertTrue(all(row['checked'] is False for row in report['certificate']))

    def test_unknown_cut_and_missing_block_are_rejected(self):
        with self.assertRaises(InputError) as missing_cut:
            reduce_recording(self.recording, self.settings, 'does-not-exist', 0, budget=100)
        self.assertEqual(missing_cut.exception.code, 'cut_not_found')
        with self.assertRaises(InputError) as no_witness:
            reduce_recording(self.recording, self.settings, 'cut-field', 1, budget=100)
        self.assertEqual(no_witness.exception.code, 'witness_not_found')

    def test_nameplate_read_eviction_recording_still_reduces(self):
        nameplate = load(NAMEPLATE)
        settings = parse_settings({'mode': 'back', 'slots': 2})
        report = reduce_recording(nameplate, settings, 'power-a', 0, budget=400)
        self.assertEqual(report['witness_original']['lost_write'], 'plate')
        self.assertIsNone(report['witness_original']['recovered_write'])
        self.assertEqual(report['reduction']['kept_ids'], ['plate', 'power-a'])
        self.assertTrue(report['certification']['single_deletion_minimal'])

    def test_read_removal_swaps_dirty_eviction_victim_explanation(self):
        # 铭牌式保护读：有 r-protect 时 r-evict 淘汰块 1 的 victim-w；
        # 删掉 r-protect 后，r-evict 的淘汰受害者换成块 0 的 w-target，
        # 于是目标遗失写被提前落稳、切点见证消失。解释必须指出这次对象替换。
        doc = {'format': 1, 'name': '淘汰对象替换', 'blocks': 4,
               'initial': [{'block': 0, 'data': '11' * 16}],
               'commands': [
                   {'id': 'w-target', 'op': 'write', 'block': 0, 'data': 'aa' * 16},
                   {'id': 'w-victim', 'op': 'write', 'block': 1, 'data': 'bb' * 16},
                   {'id': 'r-protect', 'op': 'read', 'block': 0},
                   {'id': 'r-evict', 'op': 'read', 'block': 2},
                   {'id': 'cut', 'op': 'cut'},
               ]}
        rec = parse_recording(doc)
        settings = parse_settings({'mode': 'back', 'slots': 2})
        full = replay(rec, settings)
        target = extract_witness(full, 'cut', 0)
        self.assertEqual(target['lost_write'], 'w-target')
        self.assertIsNone(target['recovered_write'])

        counter = subrecording(rec, [c.id for c in rec.commands if c.id != 'r-protect'])
        counter_result = replay(counter, settings)
        counter_trace = compact_trace(counter_result, 'cut', 0)
        self.assertTrue(any(e['event_id'] == 'r-evict' and e['write'] == 'w-target'
                            for e in counter_trace['block_evictions']))
        final_trace = compact_trace(full, 'cut', 0)
        command = next(c for c in rec.commands if c.id == 'r-protect')
        trial = {'preserves_witness': False, 'witness_after': None,
                 'change': {'missing': True}, 'trace': counter_trace}
        text = explain_certificate(command, trial, final_trace, target)
        self.assertIn('换掉先前的脏淘汰对象', text)
        self.assertIn('r-evict', text)
        self.assertIn('w-target', text)

    def test_original_fixture_file_is_not_modified_by_reduction(self):
        before = FIXTURE.read_bytes()
        reduce_recording(self.recording, self.settings, 'cut-field', 0, budget=1000)
        self.assertEqual(FIXTURE.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()

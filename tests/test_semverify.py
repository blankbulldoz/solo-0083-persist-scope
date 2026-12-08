"""独立语义验证套件的 unittest 冒烟入口（无第三方依赖）。

运行：``python3 -m unittest discover -s tests -v``

这里跑的是默认套件的快速子集（E 层 L=2 全量 + 全部 W 见证 + 自检），
完整 L=3 穷举与真实 HTTP 层由 ``python3 -m persistscope.semverify`` 执行。
"""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from persistscope.semverify import space  # noqa: E402
from persistscope.semverify.diff import first_divergence  # noqa: E402
from persistscope.semverify.runner import evaluate, run  # noqa: E402


class SemanticSpaceTests(unittest.TestCase):
    def test_space_bounds_are_published_and_counted(self):
        self.assertEqual(space.ALPHABET_SIZE, 19)
        self.assertEqual(space.BLOCK_COUNT, 3)
        self.assertEqual(len(space.VALUES), 2)
        self.assertEqual({g['slots'] for g in space.SETTINGS_GRID}, {1, 2})
        self.assertEqual(space.sequence_count(2), 19 + 19 ** 2)
        self.assertEqual(space.sequence_count(3), 7239)
        self.assertEqual(space.case_run_count(3), 28956)
        self.assertGreaterEqual(len(space.WITNESSES), 30)

    def test_oracle_source_has_no_production_dependency(self):
        source = (ROOT / 'persistscope' / 'semverify' / 'oracle.py').read_text(encoding='utf-8')
        for forbidden in ('from persistscope', 'import persistscope',
                          'from .device', 'from .cache', 'from .destage',
                          'from .recovery', 'from .replay'):
            self.assertNotIn(forbidden, source, f'oracle 不得依赖生产模块: {forbidden}')


class OracleAgainstProductionTests(unittest.TestCase):
    def _eval_witness(self, wid, setting_label):
        witness = space.WITNESS_BY_ID[wid]
        settings = dict(space.SETTINGS_BY_LABEL[setting_label])
        reference, actual, divergence, error = evaluate(witness['recording'], settings)
        self.assertIsNone(error, f'{wid} 生产复演异常: {error}')
        self.assertIsNone(divergence,
                          f'{wid}@{setting_label} 分歧: '
                          f'{divergence and divergence["path_text"]}')
        return reference, actual

    def test_read_eviction_changes_recovery_chain(self):
        ref11, _ = self._eval_witness('W11', 'back-slots1')
        ref12, _ = self._eval_witness('W12', 'back-slots1')
        cut11 = next(e for e in ref11['events'] if e['command_id'] == 'power')
        rec11 = next(e for e in ref11['events'] if e['command_id'] == 'recover-a')
        cut12 = next(e for e in ref12['events'] if e['command_id'] == 'power')
        rec12 = next(e for e in ref12['events'] if e['command_id'] == 'recover-a')
        self.assertEqual(cut11['lost'], [])
        self.assertEqual(rec11['read']['data'], space.VALUE_X)
        self.assertEqual(rec11['read']['write'], 'put-a')
        self.assertEqual(len(cut12['lost']), 1)
        self.assertEqual(cut12['lost'][0]['acknowledged']['write'], 'put-a')
        self.assertEqual(rec12['read']['data'], space.INITIAL_SEED_HEX)
        self.assertIsNone(rec12['read']['write'])

    def test_same_value_new_identity_and_fua_path(self):
        self._eval_witness('W07', 'back-slots2')
        self._eval_witness('W08', 'back-slots2')
        self._eval_witness('W09', 'back-slots2')
        self._eval_witness('W10', 'back-slots2')
        self._eval_witness('W20', 'back-slots2')
        for slots in (3, 32):
            witness = space.WITNESS_BY_ID['W34']
            reference, actual, divergence, error = evaluate(
                witness['recording'], {'mode': 'back', 'slots': slots})
            self.assertIsNone(error)
            self.assertIsNone(divergence, f'W34 slots={slots}: {divergence and divergence["path_text"]}')

    def test_tampered_trace_is_detected_at_first_divergence(self):
        witness = space.WITNESS_BY_ID['W13']
        settings = dict(space.SETTINGS_BY_LABEL['back-slots2'])
        reference, actual, _, _ = evaluate(witness['recording'], settings)
        tampered = copy.deepcopy(actual)
        # 突变：把两槽 LRU 淘汰目标的落稳原因改错。
        tampered['events'][3]['commits'][0]['cause'] = 'flush'
        divergence = first_divergence(reference, tampered)
        self.assertIsNotNone(divergence)
        self.assertEqual(divergence['path'],
                         ['events', 3, 'commits', 0, 'cause'])


class RunnerSmokeTests(unittest.TestCase):
    def test_runner_quick_tier_is_all_green(self):
        with tempfile.TemporaryDirectory(prefix='semverify-unittest-') as temp:
            report = run(out_dir=temp, max_len=2, include_http=False,
                         run_selftest_flag=True, with_coverage=False, progress=False)
            self.assertTrue(report['ok'], msg=json.dumps(
                report['first_divergence'], ensure_ascii=False))
            self.assertEqual(report['divergence_count'], 0)
            self.assertEqual(report['tiers']['exhaustive']['case_runs'],
                             space.case_run_count(2))
            self.assertTrue(all(f['pass'] for f in report['theme_findings']))
            self.assertTrue(all(c['ok'] for c in report['selftest']))
            self.assertTrue((Path(temp) / 'report.json').exists())
            self.assertTrue((Path(temp) / 'report.md').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)

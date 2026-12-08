"""语义验证总控：穷举层 + 见证层 + HTTP 层 + 自检，产出报告与失败包。

执行原则：
* 预期值只由 :mod:`persistscope.semverify.oracle` 计算；
* 生产 ``persistscope.replay`` 与真实 HTTP 服务只提供“实际值”；
* 任一不一致都记录首个分歧，并把“可单独复演输入 + 首个分歧 + 两侧迹线”
  写入 ``<out>/failures/``；
* 每次运行写出机器可读 ``report.json`` 与人读 ``report.md``，公布子空间
  长度界、精确计数与实际覆盖范围。
"""

import copy
import json
import platform
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import space
from .coverage import CoverageMatrix, LineCoverage, tags_for_trace
from .diff import (first_divergence, load_bundle,
                   normalize_production, write_failure_bundle)
from .httpcheck import run_http_tier
from .oracle import run_reference

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_ROOT.parent
SUITE_VERSION = '1.0.0'
MAX_FAILURE_BUNDLES = 10


def _now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')


def evaluate(recording, settings):
    """对一个输入同时取 oracle 预期与生产实际，返回四元组。

    生产侧抛异常也视为分歧（SUT 崩溃），不会中断整轮验证。
    """
    reference = run_reference(recording, settings)
    try:
        # 延迟导入生产模块：行覆盖追踪在 run() 入口已启用，这样导入期语句也能被计数。
        from persistscope.recordings import parse_recording
        from persistscope.replay import replay as production_replay
        from persistscope.settings import parse_settings

        parsed_recording = parse_recording(recording)
        parsed_settings = parse_settings(settings)
        result = production_replay(parsed_recording, parsed_settings)
        actual = normalize_production(result)
        divergence = first_divergence(reference, actual)
        return reference, actual, divergence, None
    except Exception as exc:  # noqa: BLE001 - 验证器需要兜住 SUT 任何异常
        divergence = {
            'path': ['<production-raised>'],
            'path_text': '生产复演抛出异常',
            'expected': '正常语义迹线',
            'actual': f'{type(exc).__name__}: {exc}',
        }
        return reference, None, divergence, f'{type(exc).__name__}: {exc}'


def _setting_entries(witness):
    """把 witness 的 settings 声明解析为 ``(case_setting_key, settings_doc)`` 列表。"""
    declared = witness['settings']
    if not declared:
        return [(item['label'], {'mode': item['mode'], 'slots': item['slots']})
                for item in space.SETTINGS_GRID]
    entries = []
    for item in declared:
        if isinstance(item, str):
            entries.append((item, dict(space.SETTINGS_BY_LABEL[item])))
        else:
            key = f"{item['mode']}-slots{item['slots']}"
            entries.append((key, {'mode': item['mode'], 'slots': item['slots']}))
    return entries


def run_selftest(out_dir):
    """验证比对/失败管线本身有效，且 oracle 源码不依赖生产模块。"""
    checks = []
    oracle_source = (Path(__file__).parent / 'oracle.py').read_text(encoding='utf-8')
    forbidden = ['from persistscope', 'import persistscope', 'from ..', 'from .']
    leaked = [token for token in forbidden if token in oracle_source]
    checks.append({
        'name': 'oracle-independence',
        'ok': not leaked,
        'detail': 'oracle.py 仅用标准库，未导入生产包' if not leaked
        else f'oracle 出现生产依赖标记: {leaked}',
    })

    recording = space.WITNESS_BY_ID['W01']['recording']
    settings = dict(space.SETTINGS_BY_LABEL['back-slots2'])
    reference, actual, divergence, error = evaluate(recording, settings)
    checks.append({
        'name': 'oracle-vs-production-smoke',
        'ok': divergence is None and error is None,
        'detail': 'W01 在 back/slots2 下 oracle 与生产一致'
        if divergence is None else f'意外分歧: {divergence["path_text"]}',
    })

    tampered = copy.deepcopy(actual)
    tampered['events'][0]['blocks'][0]['stable']['write'] = 'MUTANT-IDENTITY'
    detected = first_divergence(reference, tampered)
    expected_path = ['events', 0, 'blocks', 0, 'stable', 'write']
    ok_detect = bool(detected and detected['path'] == expected_path
                     and detected['expected'] is None
                     and detected['actual'] == 'MUTANT-IDENTITY')
    checks.append({
        'name': 'first-divergence-detector',
        'ok': ok_detect,
        'detail': f'注入身份篡改后定位到 {detected["path_text"]}' if detected
        else '篡改未被发现',
    })

    bundle_dir = Path(out_dir) / 'selftest'
    bundle_path = write_failure_bundle(
        bundle_dir, 'selftest-synthetic-divergence', 'selftest',
        recording, settings, reference, tampered, detected, transport='synthetic')
    loaded = load_bundle(bundle_path)
    bundle_ok = (
        bundle_path.exists()
        and loaded['recording'] == recording
        and loaded['settings'] == settings
        and loaded['first_divergence'] == detected
        and loaded['oracle_trace'] is not None
        and loaded['production_trace'] == tampered
    )
    checks.append({
        'name': 'failure-bundle-roundtrip',
        'ok': bundle_ok,
        'detail': f'失败包已写入 {bundle_path}',
    })
    return checks


def theme_findings(view_store):
    """对题目特别点名的两组“同末态不同路径 / 读淘汰改变恢复”做独立结论核对。"""
    findings = []

    # 组 1：同一末态字节 X，经由 flush / FUA / drain 三条确认落稳路径。
    fork_rows = []
    fork_ok = True
    for wid in ('W08', 'W09', 'W10'):
        reference, actual, divergence = view_store[(wid, 'back-slots2')]
        last_row = reference['events'][-1]['blocks'][0]
        commits = [c for event in reference['events'] for c in event['commits']
                   if c['block'] == 0]
        row = {
            'witness': wid,
            'final_bytes': last_row['stable']['data'],
            'final_identity': last_row['stable']['write'],
            'last_cause': commits[-1]['cause'] if commits else None,
            'causes': sorted({c['cause'] for c in commits}),
            'oracle_matches_production': divergence is None,
        }
        fork_rows.append(row)
        fork_ok = fork_ok and divergence is None
    same_bytes = len({row['final_bytes'] for row in fork_rows}) == 1
    lineage_diverse = len({(row['final_identity'], row['last_cause'])
                           for row in fork_rows}) >= 2
    findings.append({
        'id': 'same-endstate-different-paths',
        'title': '同样末态字节可来自不同确认写身份与落稳路径',
        'cases': fork_rows,
        'same_final_bytes': same_bytes,
        'distinct_lineages': lineage_diverse,
        'pass': fork_ok and same_bytes and lineage_diverse,
    })

    # 组 2：一次读通过脏淘汰改变掉电后恢复值（W11 与无淘汰对照 W12）。
    def cut_and_recover(key, cut_id, read_id):
        reference, actual, divergence = view_store[key]
        cut_event = next(e for e in reference['events'] if e['command_id'] == cut_id)
        read_event = next(e for e in reference['events'] if e['command_id'] == read_id)
        return {
            'cut_lost': cut_event['lost'],
            'post_read_block0': read_event['read'],
            'oracle_matches_production': divergence is None,
        }

    evicted = cut_and_recover(('W11', 'back-slots1'), 'power', 'recover-a')
    control = cut_and_recover(('W12', 'back-slots1'), 'power', 'recover-a')
    contrast_ok = (
        len(evicted['cut_lost']) == 0
        and evicted['post_read_block0']['data'] == space.VALUE_X
        and evicted['post_read_block0']['write'] == 'put-a'
        and len(control['cut_lost']) == 1
        and control['cut_lost'][0]['acknowledged']['write'] == 'put-a'
        and control['cut_lost'][0]['recovered']['data'] == space.INITIAL_SEED_HEX
        and control['post_read_block0']['data'] == space.INITIAL_SEED_HEX
        and control['post_read_block0']['write'] is None
        and evicted['oracle_matches_production']
        and control['oracle_matches_production']
    )
    findings.append({
        'id': 'read-eviction-changes-recovery',
        'title': '读缺失触发脏淘汰，使后续掉电恢复值不同于无淘汰对照',
        'with_eviction_read': evicted,
        'without_eviction_control': control,
        'pass': contrast_ok,
    })
    return findings


def run(out_dir='semverify-out', max_len=space.DEFAULT_MAX_LEN,
        include_http=True, run_selftest_flag=True, with_coverage=True,
        progress=True):
    started = time.time()
    out = Path(out_dir)
    failures_dir = out / 'failures'
    cases_dir = out / 'cases'
    failures_dir.mkdir(parents=True, exist_ok=True)
    cases_dir.mkdir(parents=True, exist_ok=True)

    report = {
        'suite': 'persistscope.semverify',
        'suite_version': SUITE_VERSION,
        'started_at': _now(),
        'cwd': str(Path.cwd()),
        'python': sys.version.split()[0],
        'platform': platform.platform(),
        'subspace': space.subspace_manifest(max_len),
        'tiers': {},
        'divergence_count': 0,
        'failure_bundles': [],
        'first_divergence': None,
        'coverage_matrix': {},
        'line_coverage': [],
        'theme_findings': [],
        'selftest': [],
        'http_checks': [],
        'ok': False,
        'duration_seconds': None,
    }
    matrix = CoverageMatrix()
    divergences = []
    bundles_written = 0
    view_store = {}

    coverage = LineCoverage(PACKAGE_ROOT) if with_coverage else None
    if coverage is not None:
        coverage.__enter__()
        threading.settrace(coverage._trace)  # 让 HTTP 服务线程也被行覆盖追踪

    def record_case(case_id, tier, recording, settings, reference, actual,
                    divergence, transport='inprocess'):
        nonlocal bundles_written
        clean_settings = ({k: settings[k] for k in ('mode', 'slots')
                           if isinstance(settings, dict) and k in settings}
                          or dict(settings))
        tags = tags_for_trace(actual if actual is not None else reference,
                              recording,
                              settings.get('label') if isinstance(settings, dict)
                              and 'label' in settings else case_id.split('@')[-1])
        matrix.add(tags, case_id)
        if divergence is not None:
            divergences.append({'case_id': case_id, 'tier': tier,
                                 'path_text': divergence.get('path_text'),
                                 'divergence': divergence})
            report['divergence_count'] += 1
            if report['first_divergence'] is None:
                report['first_divergence'] = {
                    'case_id': case_id, 'tier': tier, **divergence}
            if bundles_written < MAX_FAILURE_BUNDLES and actual is not None:
                path = write_failure_bundle(
                    failures_dir, case_id, tier, recording, clean_settings,
                    reference, actual, divergence, transport=transport)
                bundles_written += 1
                report['failure_bundles'].append(str(path))

    try:
        # ---- E 层：声明子空间内的全量穷举 -------------------------------
        e_started = time.time()
        e_cases = 0
        e_runs = 0
        total_runs = space.case_run_count(max_len)
        for length, ordinal, recording in space.iter_exhaustive(max_len):
            for setting in space.SETTINGS_GRID:
                settings_doc = {'mode': setting['mode'], 'slots': setting['slots']}
                case_id = space.exhaustive_case_id(length, ordinal, setting['label'])
                reference, actual, divergence, error = evaluate(recording, settings_doc)
                e_runs += 1
                record_case(case_id, 'exhaustive', recording, setting,
                            reference, actual, divergence)
                if progress and e_runs % 50000 == 0:
                    rate = e_runs / (time.time() - e_started + 1e-9)
                    print(f'  [E] {e_runs}/{total_runs} 例次 '
                          f'({rate:.0f} 例次/秒)', file=sys.stderr, flush=True)
            e_cases += 1
        report['tiers']['exhaustive'] = {
            'sequences': space.sequence_count(max_len),
            'case_runs': e_runs,
            'length_bound': max_len,
            'alphabet_size': space.ALPHABET_SIZE,
            'duration_seconds': round(time.time() - e_started, 2),
            'policy': '声明字母表与长度界内全量枚举，无等价归并',
        }
        if progress:
            print(f'[E] 穷举层完成：{e_cases} 条序列 × 4 设置 = {e_runs} 例次，'
                  f'分歧 {report["divergence_count"]}', flush=True)

        # ---- W 层：具名见证长链（每条在声明的设置上全量比对） ------------
        w_started = time.time()
        w_runs = 0
        for witness in space.WITNESSES:
            for key, settings_doc in _setting_entries(witness):
                case_id = f'{witness["id"]}@{key}'
                reference, actual, divergence, error = evaluate(
                    witness['recording'], settings_doc)
                w_runs += 1
                view_store[(witness['id'], key)] = (reference, actual, divergence)
                record_case(case_id, 'witness', witness['recording'],
                            {**settings_doc, 'label': key}, reference, actual,
                            divergence)
                # 每个见证-设置组合都落一份可单独复演的输入。
                case_file = cases_dir / f'{case_id.replace("/", "_")}.json'
                case_file.write_text(json.dumps(
                    {'case_id': case_id, 'recording': witness['recording'],
                     'settings': settings_doc}, ensure_ascii=False, indent=2),
                    encoding='utf-8')
        report['tiers']['witness'] = {
            'witnesses': len(space.WITNESSES), 'case_runs': w_runs,
            'duration_seconds': round(time.time() - w_started, 2),
            'policy': '长链/边界具名见证，逐条 oracle 比对并写出可复演输入',
        }
        if progress:
            print(f'[W] 见证层完成：{len(space.WITNESSES)} 条序列 / {w_runs} 设置例次，'
                  f'累计分歧 {report["divergence_count"]}', flush=True)

        # ---- 主题结论（同末态异路径、读淘汰改变恢复） --------------------
        report['theme_findings'] = theme_findings(view_store)

        # ---- HTTP 层：真实现有入口核对代表边界 ---------------------------
        if include_http:
            h_started = time.time()
            http_checks = run_http_tier()
            for check in http_checks:
                report['http_checks'].append({
                    'id': check['id'], 'title': check['title'], 'ok': check['ok'],
                    'detail': check['detail']})
                if (check.get('reference') is not None and check.get('actual') is not None
                        and 'events' in check['actual']):
                    cid = check['case_id'] or check['id']
                    tags = tags_for_trace(check['actual'], check['recording'],
                                          cid.split('@')[-1] if '@' in cid else 'http')
                    matrix.add(tags, f'HTTP:{cid}')
                if not check['ok']:
                    report['divergence_count'] += 1
                    divergence = check.get('divergence') or {
                        'path': ['<http-check>'], 'path_text': check['title'],
                        'expected': '检查通过', 'actual': check['detail']}
                    if report['first_divergence'] is None:
                        report['first_divergence'] = {
                            'case_id': check['id'], 'tier': 'http', **divergence}
                    if bundles_written < MAX_FAILURE_BUNDLES and check.get('recording'):
                        raw_settings = check.get('settings') or {}
                        clean_settings = {k: raw_settings[k] for k in ('mode', 'slots')
                                          if k in raw_settings}
                        path = write_failure_bundle(
                            failures_dir, check['id'], 'http',
                            check['recording'], clean_settings,
                            check.get('reference'), check.get('actual'),
                            divergence, transport='http')
                        bundles_written += 1
                        report['failure_bundles'].append(str(path))
            report['tiers']['http'] = {
                'checks': len(http_checks),
                'passed': sum(1 for c in http_checks if c['ok']),
                'duration_seconds': round(time.time() - h_started, 2),
                'policy': '真实 HTTP 服务 + 临时 SQLite，代表边界、/compare 与交接闭环',
            }
            if progress:
                passed = sum(1 for c in http_checks if c['ok'])
                print(f'[H] HTTP 层完成：{passed}/{len(http_checks)} 项通过', flush=True)

        # ---- 自检：比对管线与失败包机制 ----------------------------------
        if run_selftest_flag:
            report['selftest'] = run_selftest(out)
            if progress:
                print(f'[S] 自检完成：'
                      f'{sum(1 for c in report["selftest"] if c["ok"])}/'
                      f'{len(report["selftest"])} 通过', flush=True)
    finally:
        if coverage is not None:
            coverage.__exit__(None, None, None)
            threading.settrace(None)

    # ---- 覆盖计量与结论 --------------------------------------------------
    report['coverage_matrix'] = matrix.document()
    if coverage is not None:
        report['line_coverage'] = coverage.report()

    theme_ok = all(item['pass'] for item in report['theme_findings'])
    selftest_ok = all(item['ok'] for item in report['selftest'])
    http_ok = all(item['ok'] for item in report['http_checks']) if include_http else True
    report['ok'] = (report['divergence_count'] == 0 and theme_ok
                    and selftest_ok and http_ok)
    report['duration_seconds'] = round(time.time() - started, 2)
    report['finished_at'] = _now()

    (out / 'report.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    (out / 'report.md').write_text(render_markdown(report), encoding='utf-8')
    return report


def render_markdown(report):
    s = report['subspace']
    lines = []
    add = lines.append
    add('# 稳界 PersistScope · 独立语义验证报告')
    add('')
    add(f"- 套件版本：{report['suite_version']}；运行时间：{report['started_at']} → "
        f"{report.get('finished_at')}；耗时 {report['duration_seconds']}s")
    add(f"- Python {report['python']}；平台 {report['platform']}")
    add(f"- 结论：**{'✅ 全部通过' if report['ok'] else '❌ 发现分歧'}**；"
        f"分歧数 {report['divergence_count']}")
    add('')
    add('## 1. 公布的有限子空间与长度界')
    add('')
    add(f"- 地址：{s['addresses']}（块数 blocks={s['block_count']}；题目下限为 2，"
        '取 3 以使两槽下的第三地址淘汰可达）')
    add(f"- 写值：{', '.join(v['label'] + '=`' + v['hex'] + '`' for v in s['write_values'])}"
        '（两种 16 字节写值）')
    add(f"- 初始映像：{json.dumps(s['initial_image'], ensure_ascii=False)}；"
        f"地址 1/2 隐式零 `{s['implicit_zero_hex']}`，初始版本无用户写身份")
    add('- 设置网格（模式 × 槽数）：' + '、'.join(
        f"`{g['label']}`" for g in s['settings_grid']))
    add(f"- 命令字母表大小 |A| = {s['alphabet_size']}："
        + '；'.join(f"{a['tag']}" for a in s['alphabet']))
    add(f"- 穷举长度界 L = {s['exhaustive_max_len']}；各长度序列数："
        + ', '.join(f'长度{k}={v}' for k, v in s['sequence_counts_by_length'].items()))
    add(f"- 序列总数 Σ|A|^k = **{s['total_sequences']}**；× {len(s['settings_grid'])} "
        f"个设置 = **{s['total_exhaustive_case_runs']}** 个穷举例次（全部实跑）")
    add(f"- 具名见证 W 层：{s['witness_count']} 条长链/边界序列；"
        f"HTTP 代表边界：{', '.join(s['http_witness_ids'])} + 随包示例与交接闭环")
    add('')
    add('### 等价归并边界（预算外区域）')
    for boundary in s['equivalence_boundaries']:
        add(f'- {boundary}')
    add('')
    add('## 2. 执行统计')
    add('')
    add('| 层 | 规模 | 策略 | 耗时(s) |')
    add('| --- | --- | --- | --- |')
    for name, title in (('exhaustive', 'E 穷举层'), ('witness', 'W 见证层'),
                        ('http', 'H HTTP 层')):
        tier = report['tiers'].get(name)
        if tier:
            scale = tier.get('case_runs') or f"{tier.get('checks')} 项检查"
            add(f"| {title} | {scale} | {tier['policy']} | {tier['duration_seconds']} |")
    add('')
    if report['first_divergence']:
        d = report['first_divergence']
        add('## 3. 首个分歧')
        add('')
        add(f"- 用例：`{d['case_id']}`（层：{d['tier']}）")
        add(f"- 路径：`{d.get('path_text')}`")
        add(f"- 预期（独立 oracle）：`{json.dumps(d.get('expected'), ensure_ascii=False)[:500]}`")
        add(f"- 实际（生产）：`{json.dumps(d.get('actual'), ensure_ascii=False)[:500]}`")
        add('- 可单独复演的完整输入与两侧迹线见失败包：')
        for path in report['failure_bundles']:
            add(f'  - `{path}` → `python3 -m persistscope.semverify case "{path}"`')
        add('')
    else:
        add('## 3. 首个分歧')
        add('')
        add('无：全部穷举例次、见证链与 HTTP 边界均与独立 oracle 逐步骤一致。')
        add('')
    add('## 4. 特别主题核对')
    add('')
    for finding in report['theme_findings']:
        add(f"### {'✅' if finding['pass'] else '❌'} {finding['title']}（{finding['id']}）")
        if finding['id'] == 'same-endstate-different-paths':
            add('')
            add('| 路径 | 末态字节 | 真实写身份 | 末次落稳原因 | 全部原因 | oracle=生产 |')
            add('| --- | --- | --- | --- | --- | --- |')
            for row in finding['cases']:
                add(f"| {row['witness']} | `{row['final_bytes'][:16]}…` | "
                    f"`{row['final_identity']}` | `{row['last_cause']}` | "
                    f"{','.join(row['causes'])} | {row['oracle_matches_production']} |")
            add('')
            add(f"同一末态字节：{finding['same_final_bytes']}；"
                f"不同身份/路径谱系：{finding['distinct_lineages']}")
        else:
            e = finding['with_eviction_read']
            c = finding['without_eviction_control']
            add('')
            add(f"- 有淘汰读（W11）：掉电遗失 {len(e['cut_lost'])} 块；"
                f"掉电后读地址 0 = `{e['post_read_block0']['data'][:16]}…` "
                f"身份 `{e['post_read_block0']['write']}` 来源 "
                f"`{e['post_read_block0']['source']}`")
            add(f"- 无淘汰对照（W12）：掉电遗失 {len(c['cut_lost'])} 块 "
                f"（ack=`{c['cut_lost'][0]['acknowledged']['write']}`，"
                f"recovered=`{c['cut_lost'][0]['recovered']['data'][:16]}…`）；"
                f"掉电后读地址 0 = `{c['post_read_block0']['data'][:16]}…` "
                f"身份 `{c['post_read_block0']['write']}`")
        add('')
    add('## 5. HTTP 入口代表边界')
    add('')
    add('| 结果 | 检查 | 说明 |')
    add('| --- | --- | --- |')
    for check in report['http_checks']:
        add(f"| {'✅' if check['ok'] else '❌'} | {check['id']} {check['title']} | "
            f"{check['detail']} |")
    add('')
    add('## 6. 实际覆盖标签矩阵（按触达例次排序）')
    add('')
    add('| 规则标签 | 触达例次数 | 样例用例 |')
    add('| --- | --- | --- |')
    matrix = report['coverage_matrix']
    for tag, info in sorted(matrix.items(), key=lambda kv: -kv[1]['count']):
        examples = ', '.join(f'`{e}`' for e in info['examples'][:4])
        add(f"| `{tag}` | {info['count']} | {examples} |")
    add('')
    add('## 7. 生产模块行覆盖（sys.settrace 实测）')
    add('')
    add('追踪覆盖 E/W 进程内复演与 HTTP 服务线程；下表只列被本套件调用的生产模块。'
        '`persistscope.__main__`（服务启动 CLI）、`persistscope.verify`（既有核对器）'
        '不在本套件进程内调用，分别由 README 启动方式与 `python3 -m persistscope.verify all` 覆盖；'
        '`persistscope.__init__` 仅含包文档串。')
    add('')
    add('| 模块 | 语句行 | 命中语句行 | 语句覆盖率 | 未命中语句行 |')
    add('| --- | --- | --- | --- | --- |')
    excluded = {'persistscope.__init__', 'persistscope.__main__', 'persistscope.verify'}
    for row in report['line_coverage']:
        if row['module'] in excluded:
            continue
        unhit = ','.join(str(n) for n in row['unhit_statement_lines'][:12]) or '—'
        coverage_pct = (row['statement_coverage'] * 100
                         if row['statement_coverage'] is not None else 100.0)
        add(f"| `{row['module']}` | {row['statement_lines']} | "
            f"{row['hit_statement_lines']} | {coverage_pct:.1f}% | {unhit} |")
    add('')
    add('## 8. 自检与复跑方式')
    add('')
    for check in report['selftest']:
        add(f"- {'✅' if check['ok'] else '❌'} `{check['name']}`：{check['detail']}")
    add('')
    add('```sh')
    add('python3 -m persistscope.semverify                 # 默认：E 层 L=3 全量 + W + HTTP')
    add('python3 -m persistscope.semverify --deep        # E 层 L=4（550,240 例次）')
    add('python3 -m persistscope.semverify case semverify-out/failures/<bundle>.json')
    add('python3 -m unittest discover -s tests -v        # 标准库 unittest 冒烟')
    add('```')
    add('')
    return '\n'.join(lines) + '\n'


def run_case_bundle(path_or_id, http_url=None):
    """复演一个失败包文件或空间用例 ID，打印首个分歧并返回退出码。"""
    bundle_path = Path(path_or_id)
    if bundle_path.exists() and bundle_path.is_file():
        bundle = load_bundle(bundle_path)
        recording = bundle['recording']
        raw_settings = bundle['settings'] or {}
        # 失败包只承诺可复演的 mode/slots；剔除可能混入的报告标签等附加键。
        settings = {k: raw_settings[k] for k in ('mode', 'slots') if k in raw_settings}
        source = str(bundle_path)
        stored = bundle.get('first_divergence')
    else:
        parsed = space.parse_exhaustive_case_id(path_or_id)
        if parsed is not None:
            length, ordinal, settings, label = parsed
            recording = space.materialize_exhaustive_by_ordinal(length, ordinal)
            source = f'space:{path_or_id}'
            stored = None
        else:
            # 形如 W11@back-slots1 的见证用例。
            wid, _, key = path_or_id.partition('@')
            witness = space.WITNESS_BY_ID.get(wid)
            if witness is None:
                print(f'无法识别的用例输入: {path_or_id}', file=sys.stderr)
                return 2
            entries = dict(_setting_entries(witness))
            if key not in entries:
                print(f'用例 {wid} 没有设置 {key}；可用: {list(entries)}',
                      file=sys.stderr)
                return 2
            recording, settings = witness['recording'], entries[key]
            source = f'witness:{path_or_id}'
            stored = None

    print(f'复演输入来源：{source}')
    print(f"设置：mode={settings['mode']} slots={settings['slots']}；"
          f"命令数 {len(recording['commands'])}")

    if http_url:
        from .httpcheck import request
        code, receipt = request(http_url, '/recordings', recording)
        if code != 200:
            print(f'HTTP 录制入库失败：{code} {receipt}', file=sys.stderr)
            return 2
        code, result = request(http_url, '/replay',
                               {'digest': receipt['digest'], 'settings': settings})
        if code != 200:
            print(f'HTTP 复演失败：{code} {result}', file=sys.stderr)
            return 2
        reference = run_reference(recording, settings)
        actual = normalize_production(result)
        divergence = first_divergence(reference, actual)
        transport = f'HTTP {http_url}'
    else:
        reference, actual, divergence, error = evaluate(recording, settings)
        transport = 'in-process'
        if error:
            print(f'生产复演异常：{error}', file=sys.stderr)

    if stored is not None:
        print('包内记录的首个分歧：')
        print(json.dumps(stored, ensure_ascii=False, indent=2))
    if divergence is None:
        print(f'结果：当前代码（{transport}）与独立 oracle 完全一致，无分歧。')
        return 0
    print('当前复演的首个分歧：')
    print(json.dumps(divergence, ensure_ascii=False, indent=2))
    return 1

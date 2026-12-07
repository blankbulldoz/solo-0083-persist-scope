"""两条对照录制的装载、同容量双策略复演与证据报告。

场景键：

* ``scan-hotspot`` —— 两条跨地址顺序冷扫穿插，中间夹热点重读与少量写；
  同 4 槽比较 lru/reuse 的热点命中、读诱发脏落稳与掉电恢复版本，
  并给出某个缺失读被旁路的逐事件准入理由。
* ``revisit-loop`` —— 长顺序扫收缩为短区间循环、原热点逐渐消失；
  展示 reuse 对多次实际重访的适应、确认延迟与历史空间代价，
  以及掉电后历史的清除与再学习。

可直接运行 ``python3 -m persistscope.scenarios`` 打印文字报告，
``--json`` 输出结构化证据。
"""

import argparse
import json
from pathlib import Path

from .recordings import parse_recording
from .replay import replay
from .settings import parse_settings

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_DIR = ROOT / 'examples'

SLOTS = 4

SCENARIOS = {
    'scan-hotspot': {
        'file': 'scan-hotspot.json',
        'slots': SLOTS,
        'title': '双扫夹热：热点命中 / 读诱发脏落稳 / 掉电恢复版本',
        'description': '两条跨地址顺序冷扫逐条穿插，夹住块 0 热点重读与三块少量写，末尾掉电并恢复读。',
    },
    'revisit-loop': {
        'file': 'revisit-loop.json',
        'slots': SLOTS,
        'title': '扫缩成环：短区间循环的重访适应与代价',
        'description': '长顺序扫后访问收缩到 4 块短环（含扫描子区间与全新窗口），原热点淡出，末尾掉电后再环读。',
    },
}

HOTSPOT_REREADS = ['hot-reread-1', 'hot-reread-2', 'hot-reread-3', 'hot-reread-4']
SCAN_HOTSPOT_REJECT = 'l1'


def load_document(key):
    if key not in SCENARIOS:
        raise KeyError(key)
    return json.loads((EXAMPLE_DIR / SCENARIOS[key]['file']).read_text(encoding='utf-8'))


def load_recording(key):
    return parse_recording(load_document(key))


def _event_index(result):
    return {event['command']['id']: event for event in result['events']}


def _read_row(event):
    read = event['effects']['read']
    if read is None:
        return None
    admission = read['admission']
    return {'index': event['index'], 'id': event['command']['id'], 'block': read['block'],
            'source': read['source'], 'data': read['data'], 'write': read['write'],
            'decision': admission['decision'], 'reason': admission['reason'],
            'prior_reads': admission.get('prior_reads'),
            'history_entries': admission.get('history_entries'),
            'history_capacity': admission.get('history_capacity')}


def _read_dirty_destages(result):
    rows = []
    for event in result['events']:
        if event['effects']['read'] is None:
            continue
        for commit in event['effects']['commits']:
            if commit['cause'] == 'evict':
                rows.append({'event_index': event['index'], 'command': event['command']['id'],
                             'block': commit['block'], 'write': commit['write'],
                             'cause': commit['cause']})
    return rows


def _cut_evidence(result, cut_id):
    event = _event_index(result)[cut_id]
    return {'id': cut_id, 'epoch': event['epoch'],
            'lost': event['effects']['lost'],
            'history_reset': event['effects']['history_reset']}


def scan_hotspot_report(slots=SLOTS):
    recording = load_recording('scan-hotspot')
    runs = {adm: replay(recording, parse_settings({'mode': 'back', 'slots': slots,
                                                   'admission': adm}))
            for adm in ('lru', 'reuse')}
    out = {'key': 'scan-hotspot', 'slots': slots, 'mode': 'back', 'runs': {}}
    for adm, result in runs.items():
        events = _event_index(result)
        hotspot = [_read_row(events[cid]) for cid in ['hot-seed', *HOTSPOT_REREADS]]
        recovery = [_read_row(events[cid]) for cid in ('recover-hot', 'recover-l', 'recover-r')]
        reject = _read_row(events[SCAN_HOTSPOT_REJECT])
        reject_event = events[SCAN_HOTSPOT_REJECT]
        out['runs'][adm] = {
            'summary': result['summary'],
            'admission_meta': result['admission'],
            'hotspot_reads': hotspot,
            'hotspot_reread_hits': sum(1 for row in hotspot[1:] if row['source'] == 'cache'),
            'read_induced_dirty_destages': _read_dirty_destages(result),
            'cut': _cut_evidence(result, 'cut-main'),
            'recovery_reads': recovery,
            'rejected_miss_example': {
                'row': reject,
                'commits_in_event': reject_event['effects']['commits'],
                'evictions_in_event': reject_event['effects']['evictions'],
                'explanation': _reject_explanation(reject),
            },
        }
    out['comparison'] = _scan_comparison(out['runs'])
    return out


def _reject_explanation(row):
    if row['decision'] == 'bypass':
        return (f"读缺失 #{row['block']} 时历史中该地址此前被读 {row['prior_reads']} 次"
                f"（首次遭遇），reuse 策略只登记重访历史（当前 {row['history_entries']}/"
                f"{row['history_capacity']} 条），不调用腾位、不插入数据槽，故本次缺失读"
                '未被纳入缓存；主机字节直接来自稳定介质，本事件也没有淘汰或落稳。')
    return '该缺失读按 lru 基线直接准入共享 LRU。'


def _scan_comparison(runs):
    lru, reuse = runs['lru'], runs['reuse']
    return {
        'hotspot_reread_hits': {'lru': lru['hotspot_reread_hits'], 'reuse': reuse['hotspot_reread_hits'],
                                'total_rereads': len(HOTSPOT_REREADS)},
        'read_induced_dirty_destages': {'lru': len(lru['read_induced_dirty_destages']),
                                        'reuse': len(reuse['read_induced_dirty_destages'])},
        'cut_lost_writes': {'lru': len(lru['cut']['lost']), 'reuse': len(reuse['cut']['lost'])},
        'recovery_versions': {
            row['block']:
                {'lru': _recovery_version(lru, row['block']), 'reuse': _recovery_version(reuse, row['block'])}
            for row in lru['recovery_reads']
        },
        'history_bound': {'capacity': reuse['admission_meta']['history_capacity'],
                          'peak_cleared_at_cut': reuse['cut']['history_reset']['cleared_entries']},
    }


def _recovery_version(run, block):
    row = next(row for row in run['recovery_reads'] if row['block'] == block)
    return {'data': row['data'], 'write': row['write']}


def revisit_loop_report(slots=SLOTS):
    recording = load_recording('revisit-loop')
    runs = {adm: replay(recording, parse_settings({'mode': 'back', 'slots': slots,
                                                   'admission': adm}))
            for adm in ('lru', 'reuse')}
    phase_ids = {
        'old_hotspot': ['oh-r1', 'oh-r2', 'oh-r3', 'fade-r1', 'fade-r2'],
        'long_scan': [f'scan-{i}' for i in range(1, 13)],
        'loop_a_round1': [f'a1-{b}' for b in (4, 5, 6, 7)],
        'loop_a_round2': [f'a2-{b}' for b in (4, 5, 6, 7)],
        'loop_a_round3': [f'a3-{b}' for b in (4, 5, 6, 7)],
        'loop_b_round1_fresh': [f'b1-{b}' for b in (16, 17, 18, 19)],
        'loop_b_round2': [f'b2-{b}' for b in (16, 17, 18, 19)],
        'loop_b_round3': [f'b3-{b}' for b in (16, 17, 18, 19)],
        'post_cut_round1': [f'post-r1-{b}' for b in (16, 17, 18, 19)],
        'post_cut_round2': [f'post-r2-{b}' for b in (16, 17, 18, 19)],
    }
    out = {'key': 'revisit-loop', 'slots': slots, 'mode': 'back', 'phase_ids': phase_ids,
           'runs': {}}
    for adm, result in runs.items():
        events = _event_index(result)
        phases = {name: [_read_row(events[cid]) for cid in ids] for name, ids in phase_ids.items()}
        trace = [_read_row(event) for event in result['events'] if event['effects']['read']]
        peak_history = max((row['history_entries'] or 0) for row in trace)
        bypasses = [row for row in trace if row['decision'] == 'bypass']
        out['runs'][adm] = {
            'summary': result['summary'],
            'admission_meta': result['admission'],
            'phases': phases,
            'trace': trace,
            'peak_history_entries': peak_history,
            'bypass_events': [{'id': row['id'], 'block': row['block'], 'reason': row['reason']}
                               for row in bypasses],
            'read_induced_dirty_destages': _read_dirty_destages(result),
            'cut': _cut_evidence(result, 'cut-end'),
            'final_history': result['admission']['history'],
        }
    out['comparison'] = _loop_comparison(out['runs'])
    return out


def _loop_comparison(runs):
    lru, reuse = runs['lru'], runs['reuse']

    def round_decisions(run, phase):
        return [row['decision'] for row in run['phases'][phase]]

    def round_hits(run, phase):
        return sum(1 for row in run['phases'][phase] if row['source'] == 'cache')

    loop_a_phases = ['loop_a_round1', 'loop_a_round2', 'loop_a_round3']
    loop_b_phases = ['loop_b_round1_fresh', 'loop_b_round2', 'loop_b_round3']
    return {
        'summary': {'lru': lru['summary'], 'reuse': reuse['summary']},
        'loop_a': {
            'decisions': {'lru': [round_decisions(lru, phase) for phase in loop_a_phases],
                          'reuse': [round_decisions(reuse, phase) for phase in loop_a_phases]},
            'cache_hits_per_round': {'lru': [round_hits(lru, phase) for phase in loop_a_phases],
                                     'reuse': [round_hits(reuse, phase) for phase in loop_a_phases]},
        },
        'loop_b_fresh_window': {
            'decisions': {'lru': [round_decisions(lru, phase) for phase in loop_b_phases],
                          'reuse': [round_decisions(reuse, phase) for phase in loop_b_phases]},
            'cache_hits_per_round': {'lru': [round_hits(lru, phase) for phase in loop_b_phases],
                                     'reuse': [round_hits(reuse, phase) for phase in loop_b_phases]},
            'confirmation_bypass_round': 'loop_b_round1_fresh' if any(
                d == 'bypass' for d in round_decisions(reuse, 'loop_b_round1_fresh')) else None,
        },
        'old_hotspot': {
            'lru_decisions': [row['decision'] for row in lru['phases']['old_hotspot']],
            'reuse_decisions': [row['decision'] for row in reuse['phases']['old_hotspot']],
            'lru_read_induced_destages': [d for d in lru['read_induced_dirty_destages']
                                          if d['block'] == 0],
            'reuse_read_induced_destages': [d for d in reuse['read_induced_dirty_destages']
                                            if d['block'] == 0],
        },
        'history_space': {'capacity': reuse['admission_meta']['history_capacity'],
                          'peak_entries': reuse['peak_history_entries'],
                          'cleared_at_cut': reuse['cut']['history_reset']['cleared_entries'],
                          'post_cut_final_entries': len(reuse['final_history'])},
        'post_cut_relearn': {
            'reuse_round1': [row['decision'] for row in reuse['phases']['post_cut_round1']],
            'reuse_round2': [row['decision'] for row in reuse['phases']['post_cut_round2']],
            'lru_round1': [row['decision'] for row in lru['phases']['post_cut_round1']],
            'lru_round2': [row['decision'] for row in lru['phases']['post_cut_round2']],
        },
    }


def build_report(key, slots=SLOTS):
    if key == 'scan-hotspot':
        return scan_hotspot_report(slots)
    if key == 'revisit-loop':
        return revisit_loop_report(slots)
    raise KeyError(key)


# ----------------------------------------------------------------------
# 文字报告
# ----------------------------------------------------------------------

def _bar(value, total):
    return f'{value}/{total}'


def format_scan_report(report):
    lines = []
    lines.append('场景一 · 双扫夹热（mode=back，同一数据槽上限 '
                 f"{report['slots']} 槽）")
    lines.append('=' * 72)
    cmp_ = report['comparison']
    lines.append('对照轴 1 · 热点块 0 的 4 次重读命中（hot-reread-1..4）')
    lines.append(f"  lru 基线 ：{_bar(cmp_['hotspot_reread_hits']['lru'], 4)} 次缓存命中")
    lines.append(f"  reuse 新策：{_bar(cmp_['hotspot_reread_hits']['reuse'], 4)} 次缓存命中")
    for adm in ('lru', 'reuse'):
        rows = report['runs'][adm]['hotspot_reads'][1:]
        lines.append('    ' + adm + '：' + '，'.join(
            f"{r['id']}={r['source']}/{r['decision']}" for r in rows))
    lines.append('对照轴 2 · 读缺失路径诱发的脏淘汰落稳（cause=evict，发生在读事件内）')
    for adm in ('lru', 'reuse'):
        rows = report['runs'][adm]['read_induced_dirty_destages']
        if rows:
            detail = '；'.join(f"第{d['event_index']}步 {d['command']} 读 #{d['block']} "
                               f"挤落脏写 {d['write']}" for d in rows)
            lines.append(f'  {adm:5}：{len(rows)} 次 —— {detail}')
        else:
            lines.append(f'  {adm:5}：0 次（读路径不腾位，脏写不被读诱发落稳）')
    lines.append('对照轴 3 · cut-main 掉电与随后恢复到的版本')
    for adm in ('lru', 'reuse'):
        cut = report['runs'][adm]['cut']
        lost = '，'.join(f"#{l['block']}={l['acknowledged']['write']}" for l in cut['lost']) or '无'
        hr = cut['history_reset']
        lines.append(f"  {adm:5}：掉电遗失 {len(cut['lost'])} 份最新写身份（{lost}）；"
                     f"读历史清除 {hr['cleared_entries']}/{hr['capacity']} 条")
    lines.append('  掉电后恢复读：')
    for row in report['runs']['lru']['recovery_reads']:
        rv_lru = next(r for r in report['runs']['lru']['recovery_reads'] if r['block'] == row['block'])
        rv_reuse = next(r for r in report['runs']['reuse']['recovery_reads'] if r['block'] == row['block'])
        lines.append(f"    块 #{row['block']}：lru 恢复 {rv_lru['data'][:16]}… 身份="
                     f"{rv_lru['write']}；reuse 恢复 {rv_reuse['data'][:16]}… 身份="
                     f"{rv_reuse['write'] or '初始映像'}")
    lines.append('逐事件证据 · 缺失读 l1（读块 1）为何没有被 reuse 纳入缓存')
    ex = report['runs']['reuse']['rejected_miss_example']
    r = ex['row']
    lines.append(f"  第 {r['index']} 步 {r['id']}：source={r['source']}，"
                 f"admission={r['decision']}/{r['reason']}，prior_reads={r['prior_reads']}，"
                 f"历史占用 {r['history_entries']}/{r['history_capacity']}")
    lines.append('  解释：' + ex['explanation'])
    lines.append(f"  该事件 effects：commits={ex['commits_in_event']}，"
                 f"evictions={ex['evictions_in_event']}")
    lines.append('空间上界 · reuse 附加历史为按地址的定长记录（block, reads, last），'
                 f'硬上界 = 录制块数 {cmp_["history_bound"]["capacity"]} 条；'
                 f'本录制 cut 时峰值清除 {cmp_["history_bound"]["peak_cleared_at_cut"]} 条。')
    return '\n'.join(lines)


def format_loop_report(report):
    lines = []
    lines.append('场景二 · 扫缩成环（mode=back，同一数据槽上限 '
                 f"{report['slots']} 槽）")
    lines.append('=' * 72)
    cmp_ = report['comparison']
    lines.append('阶段 1 · 原热点时代与淡出（块 0 的 oh-r1..r3、fade-r1..r2 共 5 次读，'
                 '其间 oh-write 落了脏写）')
    lines.append('  lru   决策序列：' + '→'.join(cmp_['old_hotspot']['lru_decisions']))
    lines.append('  reuse 决策序列：' + '→'.join(cmp_['old_hotspot']['reuse_decisions']))
    for adm in ('lru', 'reuse'):
        dest = cmp_['old_hotspot'][f'{adm}_read_induced_destages']
        if dest:
            d = dest[0]
            lines.append(f"  {adm}：原热点脏写在第 {d['event_index']} 步 {d['command']} "
                         f"的读准入淘汰中落稳（{d['write']}）")
        else:
            lines.append(f'  {adm}：原热点写未被读路径挤落')
    lines.append('阶段 2 · 长顺序扫块 1-12 各一遍（共 12 次冷读）')
    for adm in ('lru', 'reuse'):
        decisions = [row['decision'] for row in report['runs'][adm]['phases']['long_scan']]
        lines.append(f'  {adm:5} 决策序列：' + '→'.join(decisions)
                     + f"（旁路 {decisions.count('bypass')}、准入 {decisions.count('admit')}）")
    lines.append('阶段 3 · 访问收缩到扫描子区间短环 A（块 4-7，已被 scan-4..7 首次观察）×3 轮')
    for adm in ('lru', 'reuse'):
        dec = cmp_['loop_a']['decisions'][adm]
        hits = cmp_['loop_a']['cache_hits_per_round'][adm]
        lines.append(f'  {adm:5} 每轮决策：' + ' | '.join(
            f'R{i+1}:' + ','.join(round_dec) for i, round_dec in enumerate(dec))
            + f'；每轮缓存命中 {hits}')
    lines.append('阶段 4 · 迁移到长扫未覆盖的全新短环 B（块 16-19）×3 轮 —— 代价所在')
    for adm in ('lru', 'reuse'):
        dec = cmp_['loop_b_fresh_window']['decisions'][adm]
        hits = cmp_['loop_b_fresh_window']['cache_hits_per_round'][adm]
        lines.append(f'  {adm:5} 每轮决策：' + ' | '.join(
            f'R{i+1}:' + ','.join(round_dec) for i, round_dec in enumerate(dec))
            + f'；每轮缓存命中 {hits}')
    lines.append('  代价定位：reuse 对全新窗口的第 1 轮全部 bypass（只记历史不占槽），'
                 '缓存收益晚一轮出现；第 2 轮凭 prior_reads=1 全部 admit，第 3 轮全命中。')
    h = cmp_['history_space']
    lines.append(f"  历史空间上界：容量 {h['capacity']} 条地址记录（O(块数)，与 {report['slots']} 槽无关）；"
                 f"本录制峰值占用 {h['peak_entries']} 条；cut-end 清除 {h['cleared_at_cut']} 条；"
                 f"掉电后最终只剩再学习的 {h['post_cut_final_entries']} 条。")
    p = cmp_['post_cut_relearn']
    lines.append('掉电后再环读块 16-19（历史与数据槽均已清空）：')
    lines.append('  reuse R1：' + ','.join(p['reuse_round1']) + ' → R2：' + ','.join(p['reuse_round2']))
    lines.append('  lru   R1：' + ','.join(p['lru_round1']) + ' → R2：' + ','.join(p['lru_round2']))
    lines.append('汇总计数：')
    for adm in ('lru', 'reuse'):
        s = report['runs'][adm]['summary']
        lines.append(f"  {adm:5} 命中 {s['read_hits']} · 介质读缺失 {s['read_misses']} · "
                     f"准入决策 {json.dumps(s['admission_decisions'], ensure_ascii=False)} · "
                     f"读诱发脏落稳 {s['read_induced_evict_commits']} · 掉电遗失 {s['lost_writes']}")
    return '\n'.join(lines)


def format_report(report):
    if report['key'] == 'scan-hotspot':
        return format_scan_report(report)
    return format_loop_report(report)


def main(argv=None):
    parser = argparse.ArgumentParser(description='稳界读准入对照场景证据报告')
    parser.add_argument('key', nargs='?', choices=tuple(SCENARIOS), default=None,
                        help='场景键；省略则输出全部场景')
    parser.add_argument('--slots', type=int, default=SLOTS, help='同一数据槽上限（1-32）')
    parser.add_argument('--json', action='store_true', help='输出结构化 JSON 证据')
    args = parser.parse_args(argv)
    keys = (args.key,) if args.key else tuple(SCENARIOS)
    reports = [build_report(key, args.slots) for key in keys]
    if args.json:
        print(json.dumps(reports[0] if len(reports) == 1 else reports,
                         ensure_ascii=False, indent=2))
        return
    for index, report in enumerate(reports):
        if index:
            print('\n\n')
        print(format_report(report))


if __name__ == '__main__':
    main()

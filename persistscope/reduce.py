"""掉电见证录制约简（delta shrink）。

操作者指定一个 ``cut`` 掉电事件（按请求 ID 锚定）和一个块地址。约简只删除命令、
保持命令原 ID 与顺序，并用与生产复演完全相同的 :func:`persistscope.replay.replay`
反复核验见证三元组：

* 切点处该块被丢弃的最新写身份（``effects.lost[].acknowledged.write``）；
* 掉电后稳定介质恢复的版本身份（``effects.lost[].recovered.write``）；
* 两个版本的字节。

同字节但不同写身份一律按身份区分。搜索在显式检查预算内进行：贪心逐条删除到
单条不可删，再做有界成组删除（覆盖彼此抵消的成对干扰），最后对保留项逐条出具
删除反证证书。预算不足时返回当前最优约简与明确的未核对不确定性。

本模块只读取输入录制、产出新的约简录制与报告，不修改原始录制。
"""

import argparse
import json
import sys
from itertools import combinations
from pathlib import Path

from .canonical import fingerprint
from .errors import InputError
from .handoff import export_recording
from .recordings import Recording, parse_recording
from .replay import replay
from .settings import parse_settings
from .validation import bounded, identifier

REPORT_SCHEMA = 'persistscope-reduce-report/1'
DEFAULT_BUDGET = 512
MIN_BUDGET = 8
MAX_BUDGET = 4096

WITNESS_FIELDS = (
    ('lost_write', '遗失写身份'),
    ('recovered_write', '恢复稳定身份'),
    ('lost_data', '遗失字节'),
    ('recovered_data', '恢复字节'),
)


# ---------------------------------------------------------------------------
# 见证提取与比较
# ---------------------------------------------------------------------------

def find_cut_event(result, cut_id):
    return next((event for event in result['events']
                 if event['command']['id'] == cut_id and event['command']['op'] == 'cut'), None)


def extract_witness(result, cut_id, block):
    """从一次完整复演中取出 ``(cut_id, block)`` 的掉电见证。"""
    event = find_cut_event(result, cut_id)
    if event is None:
        available = [item['command']['id'] for item in result['events']
                     if item['command']['op'] == 'cut']
        raise InputError('cut_not_found',
                         f'录制中找不到掉电命令 {cut_id}；可用掉电事件：{", ".join(available) or "无"}。', 422)
    row = next((item for item in event['effects']['lost'] if item['block'] == block), None)
    if row is None:
        choices = sorted({item['block'] for item in event['effects']['lost']})
        raise InputError('witness_not_found',
                         f'掉电事件 {cut_id} 处块 {block} 没有被丢弃的脏写；'
                         f'该切点有遗失见证的块：{choices or "无"}。', 422)
    return {
        'cut_id': cut_id,
        'cut_index': event['index'],
        'epoch': event['epoch'],
        'block': block,
        'lost_write': row['acknowledged']['write'],
        'lost_data': row['acknowledged']['data'],
        'lost_source_order': None,
        'recovered_write': row['recovered']['write'],
        'recovered_data': row['recovered']['data'],
    }


def list_witnesses(recording, settings):
    """列出录制中所有 cut×block 遗失见证，供操作者选择。"""
    result = replay(recording, settings)
    choices = []
    for event in result['events']:
        if event['command']['op'] != 'cut':
            continue
        for row in event['effects']['lost']:
            choices.append({
                'cut_id': event['command']['id'],
                'cut_index': event['index'],
                'block': row['block'],
                'lost_write': row['acknowledged']['write'],
                'lost_data': row['acknowledged']['data'],
                'recovered_write': row['recovered']['write'],
                'recovered_data': row['recovered']['data'],
                'same_bytes': row['acknowledged']['data'] == row['recovered']['data'],
            })
    return choices


def witness_matches(after, target):
    if after is None:
        return False
    return all(after[key] == target[key] for key in
               ('cut_id', 'block', 'lost_write', 'lost_data', 'recovered_write', 'recovered_data'))


def witness_diff(after, target):
    if after is None:
        return {'missing': True}
    change = {}
    for key, _label in WITNESS_FIELDS:
        if after.get(key) != target.get(key):
            change[key] = [target.get(key), after.get(key)]
    if after.get('cut_id') != target['cut_id']:
        change['cut_id'] = [target['cut_id'], after.get('cut_id')]
    return change


def subrecording(recording, kept_ids, name=None):
    """按给定 ID 集合、保持原顺序构造子录制（命令对象复用，ID 不变）。"""
    wanted = set(kept_ids)
    commands = tuple(command for command in recording.commands if command.id in wanted)
    if not commands:
        raise InputError('empty_reduction', '约简录制至少保留一条命令。')
    return Recording(name or recording.name, recording.blocks, recording.initial, commands)


def compact_trace(result, cut_id, block):
    """抽取目标块在切点前的落稳/淘汰链与切点遗失行，供反事实解释使用。"""
    cut_event = find_cut_event(result, cut_id)
    cut_index = cut_event['index'] if cut_event else None
    commits, evictions = [], []
    for event in result['events']:
        if cut_index is not None and event['index'] > cut_index:
            break
        for commit in event['effects']['commits']:
            if commit['block'] == block:
                commits.append({'event_id': event['command']['id'], 'index': event['index'],
                                'write': commit['write'], 'data': commit['data'],
                                'cause': commit['cause']})
        for eviction in event['effects']['evictions']:
            if eviction['block'] == block:
                evictions.append({'event_id': event['command']['id'], 'index': event['index'],
                                  'write': eviction['write'], 'dirty': eviction['dirty']})
    lost = None
    if cut_event is not None:
        row = next((item for item in cut_event['effects']['lost'] if item['block'] == block), None)
        if row is not None:
            lost = {'acknowledged': row['acknowledged'], 'recovered': row['recovered']}
    return {'cut_present': cut_event is not None, 'block_commits': commits,
            'block_evictions': evictions, 'lost': lost}


# ---------------------------------------------------------------------------
# 解释生成
# ---------------------------------------------------------------------------

OP_LABEL = {'read': '读取', 'write': '写入', 'fua': '强制写', 'flush': '同步',
            'drain': '预算回写', 'cut': '掉电'}
CAUSE_LABEL = {'evict': '淘汰', 'through': '直写', 'fua': '强制', 'flush': '同步', 'drain': '预算'}


def _identity(value):
    return '初始映像' if value is None else f'`{value}`'


def explain_certificate(command, trial, final_trace, target):
    """根据单条删除的反事实复演，生成为什么该步影响见证的中文说明。"""
    cid, op, block = command.id, command.op, command.block
    after = trial.get('witness_after')
    change = trial.get('change') or {}
    counter = trial.get('trace') or {}
    if trial.get('preserves_witness'):
        return '单独删除后见证仍成立，不属于最终不可删核心。'
    head = f'单独删除 {cid}（{OP_LABEL.get(op, op)}块{block if block is not None else "—"}）后，同一掉电见证无法保持：'
    if after is None or change.get('missing'):
        text = head + f'切点 {target["cut_id"]} 的块 {target["block"]} 遗失行消失（切点或该块脏版本不再存在）。'
    else:
        clauses = []
        for key, label in WITNESS_FIELDS:
            if key in change:
                old, new = change[key]
                clauses.append(f'{label} {_identity(old)} → {_identity(new)}')
        text = head + '；'.join(clauses) + '。'

    # 用目标块落稳链的前后差异指出具体的淘汰/落稳对象替换（无论见证行是否消失）。
    final_commits = final_trace['block_commits']
    counter_commits = counter.get('block_commits', [])
    final_sig = [(c['event_id'], c['write'], c['cause']) for c in final_commits]
    counter_sig = [(c['event_id'], c['write'], c['cause']) for c in counter_commits]
    if final_sig != counter_sig:
        missing_chain = [item for item in final_sig if item not in counter_sig]
        added_chain = [item for item in counter_sig if item not in final_sig]
        details = []
        for event_id, write, cause in missing_chain[:3]:
            details.append(f'约简版中由 {event_id} 以{CAUSE_LABEL.get(cause, cause)}把 {_identity(write)} 落稳的链段消失')
        for event_id, write, cause in added_chain[:3]:
            details.append(f'反事实中改由 {event_id} 以{CAUSE_LABEL.get(cause, cause)}把 {_identity(write)} 落稳')
        if details:
            text += ' 落稳链差异：' + '；'.join(details) + '。'

    final_ev = {(e['event_id'], e['write']) for e in final_trace['block_evictions']}
    for ev in counter.get('block_evictions', []):
        if (ev['event_id'], ev['write']) not in final_ev and ev['write'] == target['lost_write']:
            text += (f' 关键替换：反事实里块 {block} 的遗失身份 {_identity(target["lost_write"])} '
                     f'在切点前被 {ev["event_id"]} 的缓存压力当作脏淘汰对象提前落稳，'
                     '于是它不再是切点遗失的写——去掉该步会换掉先前的脏淘汰对象。')
            break
    return text


def classify_role(command, final_event, lineage, target, cert_trial):
    tags = []
    if command.id == target['cut_id']:
        tags.append('anchor-cut')
    if command.id == target['lost_write']:
        tags.append('lost-version-write')
    if target.get('recovered_write') and command.id == target['recovered_write']:
        tags.append('recovered-version-write')
    source = lineage.get('recovered_source')
    if source and command.id == source['event_id']:
        tags.append('recovered-version-source')
        if source.get('cause') == 'evict':
            tags.append('read-or-write-eviction-trigger')
    if command.op == 'read' and command.block == target['block']:
        tags.append('target-block-read')
    effects = final_event['effects'] if final_event else None
    if effects:
        if any(item['block'] == target['block'] for item in effects.get('evictions', [])):
            tags.append('target-block-eviction')
        if command.op == 'read' and effects.get('evictions'):
            tags.append('read-triggered-eviction')
        if command.op in ('write', 'fua') and effects.get('evictions'):
            tags.append('write-triggered-eviction')
        if command.op in ('flush', 'drain') and effects.get('commits'):
            tags.append('sync-scope')
    if not tags:
        tags.append('lru-pressure-or-resident')
    return tags


ROLE_LABEL = {
    'anchor-cut': '掉电锚点',
    'lost-version-write': '遗失写身份来源',
    'recovered-version-write': '恢复版本写身份来源',
    'recovered-version-source': '恢复版本落稳触发',
    'read-or-write-eviction-trigger': '淘汰触发者',
    'target-block-read': '目标块读',
    'target-block-eviction': '目标块被淘汰',
    'read-triggered-eviction': '读触发淘汰',
    'write-triggered-eviction': '写触发淘汰',
    'sync-scope': '同步作用域',
    'lru-pressure-or-resident': 'LRU/槽位压力',
}


def observed_effect(command, event):
    """该保留步骤在约简复演中实际产生的可见足迹（用于交班核对）。"""
    if not event:
        return ''
    effects = event['effects']
    parts = []
    if command.op in ('write', 'fua'):
        own_commit = next((commit for commit in effects.get('commits', [])
                           if commit['write'] == command.id), None)
        if own_commit is not None:
            parts.append(f"写入块 {command.block} 身份 {_identity(command.id)}，"
                         f"确认时已落稳（{CAUSE_LABEL.get(own_commit['cause'], own_commit['cause'])}）")
        else:
            parts.append(f"写入块 {command.block} 身份 {_identity(command.id)}，"
                         '回写确认后作为脏版本驻留缓存')
    if command.op == 'read' and effects.get('read'):
        read = effects['read']
        source = '缓存命中' if read['source'] == 'cache' else '介质缺失读'
        parts.append(f"读块 {command.block}：{source}，读时身份 {_identity(read['write'])}")
    for commit in effects.get('commits', []):
        if command.op in ('write', 'fua') and commit['write'] == command.id:
            continue
        parts.append(f"连带落稳块 {commit['block']} 身份 {_identity(commit['write'])}"
                     f"（{CAUSE_LABEL.get(commit['cause'], commit['cause'])}）")
    for eviction in effects.get('evictions', []):
        parts.append(f"淘汰块 {eviction['block']}"
                     f"（{'脏版本' if eviction['dirty'] else '干净行'}，身份 {_identity(eviction['write'])}）")
    if command.op in ('flush', 'drain') and not effects.get('commits'):
        parts.append('同步/预算回写：当前没有符合范围的脏版本落稳')
    for lost in effects.get('lost', []):
        parts.append(f"本切点遗失块 {lost['block']} 身份 {_identity(lost['acknowledged']['write'])}")
    return '；'.join(parts)


def build_lineage(target, final_result, trace=None):
    trace = trace or compact_trace(final_result, target['cut_id'], target['block'])
    lost_origin = next((event for event in final_result['events']
                        if event['command']['id'] == target['lost_write']), None)
    recovered_source = None
    if target['recovered_write'] is not None:
        matching = [c for c in trace['block_commits'] if c['write'] == target['recovered_write']]
        if matching:
            recovered_source = matching[-1]
    else:
        initial = next((item for item in final_result['initial']
                        if item['block'] == target['block']), None)
        if initial is not None and initial['stable']['write'] is None:
            recovered_source = {'event_id': None, 'index': None, 'write': None,
                                'data': target['recovered_data'], 'cause': 'initial-image'}
        else:
            recovered_source = {'event_id': None, 'index': None, 'write': None,
                               'data': target['recovered_data'], 'cause': 'zero-fill'}
    return {
        'lost_origin': ({'id': lost_origin['command']['id'], 'op': lost_origin['command']['op'],
                         'reduced_index': lost_origin['index']} if lost_origin else None),
        'recovered_source': recovered_source,
        'block_commits_before_cut': trace['block_commits'],
        'block_evictions_before_cut': trace['block_evictions'],
    }


# ---------------------------------------------------------------------------
# 约简搜索
# ---------------------------------------------------------------------------

class _Search:
    def __init__(self, recording, settings, target, budget, group_sweep):
        self.recording = recording
        self.settings = settings
        self.target = target
        self.budget = budget
        self.group_sweep = group_sweep
        self.checks = 0
        self.audit = []
        self.deleted = []          # 按提交删除顺序
        self.certificate = []      # 最终逐条反证（终轮扫描）
        self.certificate_pass = None
        self.budget_exhausted = False
        self.stopped_phase = 'baseline'
        self.group_status = 'skipped'
        self.group_remaining_pairs = 0

    def evaluate(self, kept, phase, targets, pass_no=None, capture_trace=True):
        """执行一次候选复演并记账；预算外返回 None。"""
        if self.checks >= self.budget:
            self.budget_exhausted = True
            return None
        self.checks += 1
        sub = subrecording(self.recording, kept)
        result = replay(sub, self.settings)
        after = None
        try:
            after = extract_witness(result, self.target['cut_id'], self.target['block'])
        except InputError:
            after = None
        ok = witness_matches(after, self.target)
        trial = {
            'seq': self.checks,
            'phase': phase,
            'pass': pass_no,
            'targets': list(targets),
            'candidate_size': len(kept),
            'preserves_witness': ok,
            'witness_after': after,
            'change': witness_diff(after, self.target),
        }
        if capture_trace:
            trial['trace'] = compact_trace(result, self.target['cut_id'], self.target['block'])
        self.audit.append(trial)
        return trial

    def commit_deletion(self, cids, trial_seq, mode):
        for cid in cids:
            self.deleted.append({'id': cid, 'mode': mode, 'trial_seq': trial_seq})

    def greedy(self, kept, start_pass):
        """反复逐条扫描，直到整轮无删除（单条不可删）或预算耗尽。

        返回 ``(kept, next_pass, minimal)``；minimal=True 时 self.certificate
        记录本终轮的逐条反证。每次进入都清空旧证书，避免成组删除后引用过期反证。
        """
        self.certificate = []
        pass_no = start_pass
        while True:
            scan_ids = [cid for cid in kept if cid != self.target['cut_id']]
            scan_trials = []
            removed = []
            for cid in scan_ids:
                if self.checks >= self.budget:
                    self.budget_exhausted = True
                    self.stopped_phase = f'greedy-pass-{pass_no}'
                    return kept, pass_no, False
                candidate = tuple(x for x in kept if x != cid)
                trial = self.evaluate(candidate, 'scan', [cid], pass_no)
                if trial is None:
                    self.stopped_phase = f'greedy-pass-{pass_no}'
                    return kept, pass_no, False
                scan_trials.append(trial)
                if trial['preserves_witness']:
                    kept = candidate
                    removed.append(cid)
                    self.commit_deletion([cid], trial['seq'], 'single')
            if not removed:
                self.certificate = scan_trials
                self.certificate_pass = pass_no
                return kept, pass_no, True
            pass_no += 1

    def group_sweep_phase(self, kept):
        """有界成组删除：先全部两两组合，再试连续 3/4 步窗口。

        任一组成立即提交并回到贪心扫描以利用连锁缩短；预算耗尽时如实记录剩余
        未核对组合数。
        """
        items = [cid for cid in kept if cid != self.target['cut_id']]
        pair_total = len(items) * (len(items) - 1) // 2
        tried_pairs = 0
        while True:
            pair_hit = False
            for a, b in combinations(items, 2):
                if self.checks >= self.budget:
                    self.budget_exhausted = True
                    self.stopped_phase = 'group-pairs'
                    self.group_status = 'incomplete'
                    self.group_remaining_pairs = pair_total - tried_pairs
                    return kept
                candidate = tuple(x for x in kept if x not in (a, b))
                trial = self.evaluate(candidate, 'group-pair', [a, b])
                tried_pairs += 1
                if trial['preserves_witness']:
                    kept = candidate
                    self.commit_deletion([a, b], trial['seq'], 'pair')
                    pair_hit = True
                    break
            if self.budget_exhausted:
                return kept
            if pair_hit:
                return kept  # 外层重新贪心后再进入本组扫

            # 两两均不可删：尝试连续小窗口（覆盖彼此抵消的三/四步干扰组）。
            for width in (3, 4):
                if len(items) < width:
                    continue
                for start in range(0, len(items) - width + 1):
                    group = items[start:start + width]
                    if self.checks >= self.budget:
                        self.budget_exhausted = True
                        self.stopped_phase = f'group-chunks-w{width}'
                        self.group_status = 'incomplete'
                        self.group_remaining_pairs = -1
                        return kept
                    candidate = tuple(x for x in kept if x not in set(group))
                    trial = self.evaluate(candidate, f'group-chunk-{width}', group)
                    if trial['preserves_witness']:
                        kept = candidate
                        self.commit_deletion(list(group), trial['seq'], f'chunk-{width}')
                        self.group_status = 'changed-restart'
                        return kept
            self.group_status = 'complete'
            self.group_remaining_pairs = 0
            return kept


def reduce_recording(recording, settings, cut_id, block, budget=DEFAULT_BUDGET, group_sweep=True):
    """把录制约简为保留指定掉电见证的最小（预算内）子录制，返回可序列化报告。"""
    budget = bounded(budget, MIN_BUDGET, MAX_BUDGET, '检查预算')
    cut_id = identifier(cut_id)
    block = bounded(block, 0, recording.blocks - 1, '块地址')

    full_result = replay(recording, settings)
    target = extract_witness(full_result, cut_id, block)

    search = _Search(recording, settings, target, budget, group_sweep)
    all_ids = tuple(command.id for command in recording.commands)
    baseline = {
        'seq': 1, 'phase': 'original', 'pass': None, 'targets': [],
        'candidate_size': len(all_ids), 'preserves_witness': True,
        'witness_after': target, 'change': {},
        'trace': compact_trace(full_result, cut_id, block),
    }
    search.checks = 1
    search.audit.append(baseline)

    kept = all_ids
    kept, pass_no, minimal = search.greedy(kept, 1)

    group_rounds = 0
    if minimal and group_sweep and not search.budget_exhausted:
        while True:
            group_rounds += 1
            before = len(kept)
            kept = search.group_sweep_phase(kept)
            if search.budget_exhausted:
                break
            if search.group_status == 'complete':
                break
            # 成组删除成功：重新贪心取得新的单条证书。
            kept, pass_no, minimal = search.greedy(kept, pass_no + 1)
            if search.budget_exhausted or not minimal:
                break
            if len(kept) == before and search.group_status != 'changed-restart':
                break
            if group_rounds >= 8:  # 确定性保护性上限（预算本身是主约束）
                search.group_status = 'round-capped'
                break

    # 预算耗尽但贪心尚未到终轮时，certificate 只覆盖已扫描项。
    cert_rows = []
    cert_by_id = {}
    for trial in search.certificate:
        cid = trial['targets'][0]
        cert_by_id[cid] = trial
        cert_rows.append(trial)

    # 最终约简录制的强制复算（不计入搜索预算），并据此封交接件。
    reduced_name = f'{recording.name}·约简{cut_id}@b{block}'[:80].strip()
    reduced = subrecording(recording, kept, name=reduced_name)
    final_result = replay(reduced, settings)
    final_witness = extract_witness(final_result, cut_id, block)
    if not witness_matches(final_witness, target):
        raise RuntimeError('约简结果复算未保持见证（搜索记账错误）。')
    reduced_digest = fingerprint(reduced.document())
    evidence_digest = fingerprint(final_result)
    handoff = export_recording(reduced, settings)

    original_digest = fingerprint(recording.document())
    original_index = {command.id: index for index, command in enumerate(recording.commands, 1)}
    reduced_index = {command.id: index for index, command in enumerate(reduced.commands, 1)}
    final_event_by_id = {event['command']['id']: event for event in final_result['events']}
    final_trace = compact_trace(final_result, cut_id, block)
    lineage = build_lineage(final_witness, final_result, final_trace)

    deletion_trial_by_id = {item['id']: item for item in search.deleted}
    deleted_steps = []
    for command in recording.commands:
        if command.id in kept:
            continue
        log = deletion_trial_by_id.get(command.id, {})
        deleted_steps.append({
            'id': command.id, 'op': command.op, 'block': command.block,
            'original_index': original_index[command.id],
            'removed_mode': log.get('mode', 'single'),
            'trial_seq': log.get('trial_seq'),
        })

    anchor_text = (f'掉电切点 {cut_id}：见证事件本身，按操作者选择锚定保留；'
                  '删除它则所选掉电事件与见证行都不存在。')
    kept_steps = []
    for command in reduced.commands:
        trial = cert_by_id.get(command.id)
        final_event = final_event_by_id.get(command.id)
        tags = classify_role(command, final_event, lineage, final_witness, trial)
        if command.id == cut_id:
            why = anchor_text
        elif trial is not None:
            why = explain_certificate(command, trial, final_trace, final_witness)
        else:
            why = '预算耗尽前未轮到该步的逐条删除核对；其作用只能由完整复演与落稳链推断。'
        kept_steps.append({
            'id': command.id, 'op': command.op, 'block': command.block,
            'original_index': original_index[command.id],
            'reduced_index': reduced_index[command.id],
            'role_tags': tags,
            'role_labels': [ROLE_LABEL.get(tag, tag) for tag in tags],
            'observed_effect': observed_effect(command, final_event),
            'why_it_matters': why,
            'single_deletion_checked': trial is not None,
            'single_deletion_preserves_witness': trial['preserves_witness'] if trial else None,
            'counterfactual_change': trial['change'] if trial else None,
        })

    certificate_table = []
    for command in reduced.commands:
        if command.id == cut_id:
            continue
        trial = cert_by_id.get(command.id)
        if trial is None:
            certificate_table.append({
                'id': command.id, 'op': command.op, 'block': command.block,
                'checked': False, 'deletion_preserves_witness': None,
                'explanation': '预算不足，未完成该项的逐条反证。',
            })
            continue
        certificate_table.append({
            'id': command.id, 'op': command.op, 'block': command.block,
            'checked': True, 'trial_seq': trial['seq'], 'pass': trial['pass'],
            'deletion_preserves_witness': trial['preserves_witness'],
            'witness_after': trial['witness_after'],
            'change': trial['change'],
            'explanation': explain_certificate(command, trial, final_trace, final_witness),
        })

    certified_single = minimal and not search.budget_exhausted and all(
        row['checked'] and row['deletion_preserves_witness'] is False
        for row in certificate_table)
    unchecked = [row['id'] for row in certificate_table if not row['checked']]

    uncertainty = []
    if search.budget_exhausted:
        uncertainty.append(
            f'检查预算 {budget} 已用尽（搜索复演 {search.checks} 次），搜索停在 {search.stopped_phase}；'
            f'当前 {len(kept)} 条的约简结果仍经完整复算保持见证，但缩短过程未跑到自然终点。')
    if unchecked:
        uncertainty.append('以下保留项尚未完成单独删除核对：' + '、'.join(unchecked) + '。')
    if search.group_status == 'incomplete':
        if search.group_remaining_pairs > 0:
            uncertainty.append(
                f'成组删除核对未完成：尚有约 {search.group_remaining_pairs} 个命令对未试；'
                '可能存在需成对（或成组）删除才能继续缩短的抵消干扰组。')
        else:
            uncertainty.append('成组删除（连续小窗口）核对因预算中断，联合可删组的存在性未完全排除。')
    if not search.budget_exhausted and search.group_status == 'complete':
        uncertainty.append('已在预算内完成贪心逐条终轮证书与全部两两/连续 3–4 步成组核对；'
                           '未尝试任意更大的子集组合，故不声明数学上的全局最小，只承诺单条不可删且已查成组均不可删。')
    elif not uncertainty:
        uncertainty.append('未达到完整成组核对条件；逐条证书已覆盖全部保留项。')

    ratio = round(1 - len(reduced.commands) / len(recording.commands), 4)
    report = {
        'schema': REPORT_SCHEMA,
        'target': {'cut_id': cut_id, 'block': block},
        'settings': settings.document(),
        'witness_original': target,
        'witness_recomputed': final_witness,
        'witness_preserved': witness_matches(final_witness, target),
        'identity_note': {
            'same_bytes_lost_vs_recovered': target['lost_data'] == target['recovered_data'],
            'lost_identity': target['lost_write'],
            'recovered_identity': target['recovered_write'],
            'note': '字节相同也按写身份（请求 ID）区分：遗失的是最新脏版本身份，恢复的是介质上先前落稳的版本身份。',
        },
        'original_recording': {'digest': original_digest, 'name': recording.name,
                              'blocks': recording.blocks, 'commands': len(recording.commands)},
        'reduced_recording': reduced.document(),
        'reduced_digest': reduced_digest,
        'recomputed_summary': final_result['summary'],
        'evidence_digest': evidence_digest,
        'handoff': handoff,
        'budget': {'limit': budget, 'search_checks_used': search.checks,
                   'baseline_checks': 1, 'final_recompute_checks': 1,
                   'exhausted': search.budget_exhausted, 'stopped_phase': search.stopped_phase},
        'reduction': {
            'original_commands': len(recording.commands),
            'reduced_commands': len(reduced.commands),
            'deleted_count': len(recording.commands) - len(reduced.commands),
            'kept_count': len(reduced.commands),
            'reduction_ratio': ratio,
            'kept_ids': [command.id for command in reduced.commands],
            'deleted_ids': [step['id'] for step in deleted_steps],
            'deleted_steps': deleted_steps,
        },
        'certification': {
            'single_deletion_minimal': certified_single,
            'certificate_pass': search.certificate_pass,
            'certificate_items': len(certificate_table),
            'all_single_deletions_break_witness': certified_single,
            'group_sweep': search.group_status,
            'group_rounds': group_rounds,
            'unchecked_items': unchecked,
        },
        'lineage': lineage,
        'kept_steps': kept_steps,
        'certificate': certificate_table,
        'audit': search.audit,
        'uncertainty': uncertainty,
        'commitment': _commitment_text(len(recording.commands), len(reduced.commands), ratio,
                                      certified_single, search, unchecked),
    }
    return report


def _commitment_text(n_old, n_new, ratio, certified, search, unchecked):
    lines = [f'在 {search.budget} 次检查预算内，录制由 {n_old} 条缩至 {n_new} 条'
             f'（删除 {n_old - n_new} 条，约简 {ratio * 100:.1f}%），约简版复算保持同一遗失写身份与同一恢复稳定身份。']
    if certified:
        lines.append('终轮逐条删除证书成立：每个保留项单独删除都会破坏见证，已可逐项核对（见 certificate）。')
    else:
        lines.append('尚未取得完整单条不可删证书；当前程度为预算内最优已验证约简，剩余不确定性见 uncertainty。')
    if search.group_status == 'complete':
        lines.append('全部两两删除与连续 3–4 步成组删除均已试且不能再缩。')
    elif search.group_status == 'incomplete':
        lines.append('成组核对被预算截断，可能仍有可联合删除的干扰组。')
    if unchecked:
        lines.append('未逐条核对项：' + '、'.join(unchecked) + '。')
    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# 命令行入口
# ---------------------------------------------------------------------------

def _print_witnesses(recording, settings):
    choices = list_witnesses(recording, settings)
    if not choices:
        print('该录制在当前策略下没有任何掉电遗失见证。')
        return
    print(f'{"cut":<16}{"#":>4} {"block":>6} {"遗失身份":<16}{"恢复身份":<16}同字节')
    for item in choices:
        print(f'{item["cut_id"]:<16}{item["cut_index"]:>4} {item["block"]:>6} '
              f'{str(item["lost_write"]):<16}{str(item["recovered_write"]):<16}'
              f'{"是" if item["same_bytes"] else ""}')


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog='python3 -m persistscope.reduce',
        description='把长掉电录制约简为保留同一写身份见证的交班小录制。')
    parser.add_argument('--recording', type=Path, required=True, help='原始录制 JSON 路径（不会被修改）')
    parser.add_argument('--cut', help='锚定的掉电命令 ID')
    parser.add_argument('--block', type=int, help='锚定的块地址')
    parser.add_argument('--mode', choices=('back', 'through'), default='back')
    parser.add_argument('--slots', type=int, default=3)
    parser.add_argument('--budget', type=int, default=DEFAULT_BUDGET,
                        help=f'搜索复演检查预算（{MIN_BUDGET}–{MAX_BUDGET}，默认 {DEFAULT_BUDGET}）')
    parser.add_argument('--no-group-sweep', action='store_true', help='只做逐条贪心，不做成组删除')
    parser.add_argument('--out', type=Path, default=Path('reductions'), help='产物目录（默认 ./reductions）')
    parser.add_argument('--list-witnesses', action='store_true', help='列出可选的 cut×块 见证后退出')
    args = parser.parse_args(argv)

    try:
        document = json.loads(args.recording.read_text(encoding='utf-8'))
        recording = parse_recording(document)
        settings = parse_settings({'mode': args.mode, 'slots': args.slots})
        if args.list_witnesses:
            _print_witnesses(recording, settings)
            return 0
        if not args.cut or args.block is None:
            raise InputError('bad_arguments', '约简需要 --cut 与 --block；或先用 --list-witnesses 查看。')
        report = reduce_recording(recording, settings, args.cut, args.block,
                                  budget=args.budget, group_sweep=not args.no_group_sweep)
    except InputError as error:
        print(f'错误 [{error.code}] {error}', file=sys.stderr)
        return 2

    args.out.mkdir(parents=True, exist_ok=True)
    stem = args.recording.stem
    reduced_path = args.out / f'{stem}.reduced.json'
    report_path = args.out / f'{stem}.report.json'
    handoff_path = args.out / f'{stem}.handoff.json'
    reduced_path.write_text(json.dumps(report['reduced_recording'], ensure_ascii=False, indent=2) + '\n',
                            encoding='utf-8')
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    handoff_path.write_text(json.dumps(report['handoff'], ensure_ascii=False, indent=2) + '\n',
                            encoding='utf-8')

    w = report['witness_recomputed']
    r = report['reduction']
    print('=' * 72)
    print(f'约简完成：{r["original_commands"]} → {r["reduced_commands"]} 条 '
          f'（删除 {r["deleted_count"]}，约简 {r["reduction_ratio"] * 100:.1f}%）')
    print(f'见证：cut={w["cut_id"]} block={w["block"]}')
    print(f'  遗失写身份：{w["lost_write"]}  字节 {w["lost_data"]}')
    print(f'  恢复稳定身份：{w["recovered_write"]}  字节 {w["recovered_data"]}')
    print(f'  两版本同字节：{"是（仍按写身份区分）" if report["identity_note"]["same_bytes_lost_vs_recovered"] else "否"}')
    print(f'检查预算：{report["budget"]["search_checks_used"]}/{report["budget"]["limit"]}'
          f'{"（已用尽）" if report["budget"]["exhausted"] else ""}；'
          f'单条不可删证书：{"成立" if report["certification"]["single_deletion_minimal"] else "未完成"}；'
          f'成组核对：{report["certification"]["group_sweep"]}')
    print('实际删除步骤：')
    for step in r['deleted_steps']:
        print(f'  - #{step["original_index"]:>2} {step["id"]:<18} {step["op"]:<8} '
              f'block={step["block"]} [{step["removed_mode"]}]')
    print('产物：')
    print(f'  约简录制：{reduced_path}')
    print(f'  完整报告：{report_path}')
    print(f'  复算交接件：{handoff_path}')
    if report['uncertainty']:
        print('不确定性：')
        for item in report['uncertainty']:
            print('  ! ' + item)
    print('原始录制保持不动：', args.recording)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

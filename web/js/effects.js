import {byId, el} from './dom.js';
import {admissionName, causeName, decisionName, opName, reasonName, versionName} from './words.js';

function admissionChip(read) {
  const admission = read.admission;
  if (!admission) return null;
  const label = decisionName[admission.decision] ?? admission.decision;
  const reason = reasonName[admission.reason] ?? admission.reason;
  const detail = [];
  if (admission.prior_reads !== null && admission.prior_reads !== undefined) {
    detail.push(`此前读 ${admission.prior_reads} 次`);
  }
  if (admission.history_capacity) {
    detail.push(`历史 ${admission.history_entries}/${admission.history_capacity}`);
  }
  const chip = el('span', `准入 · ${label}（${reason}${detail.length ? '；' + detail.join('，') : ''}）`,
    `effect admission ${admission.decision}`);
  chip.title = `策略 ${admissionName[admission.policy] ?? admission.policy}：${reason}`;
  return chip;
}

export function showEffects(event) {
  byId('selection').textContent = event ? `${event.index} · ${opName[event.command.op]} · ${event.command.id}` : '初始块映像';
  const children = [];
  if (event) {
    const {read, commits, evictions, lost, history_reset: historyReset} = event.effects;
    if (read) {
      children.push(el('span', `读 #${read.block} · ${read.source === 'cache' ? '缓存命中' : '介质读取'} · ${read.data}`, 'effect'));
      const chip = admissionChip(read);
      if (chip) children.push(chip);
    }
    for (const item of commits) children.push(el('span', `#${item.block} 落稳 · ${item.write} · ${causeName[item.cause]}`, 'effect'));
    for (const item of evictions) children.push(el('span', `#${item.block} 淘汰${item.dirty ? '脏块' : '干净块'}`, 'effect eviction'));
    for (const item of lost) children.push(el('span', `#${item.block} 遗失 ${item.acknowledged.write}，恢复 ${versionName(item.recovered)}`, 'effect loss'));
    if (historyReset) {
      const text = historyReset.cleared_entries > 0
        ? `读准入历史随掉电清空 ${historyReset.cleared_entries}/${historyReset.capacity} 条（介质与写身份保留）`
        : (historyReset.policy === 'reuse' ? '读准入历史清空 0 条' : '基线策略无附加读历史');
      children.push(el('span', text, 'effect history-reset'));
    }
    if (!children.length) children.push(el('span', '本次无新落稳、淘汰或遗失记录。'));
    const readTrace = event.effects.read?.admission;
    const historyNote = readTrace?.history_capacity
      ? ` · 读历史 ${readTrace.history_entries}/${readTrace.history_capacity}` : '';
    children.push(el('span', `上电代次 ${event.epoch} · 脏槽 ${event.dirty}${historyNote}`));
  } else {
    children.push(el('span', '缓存为空，读取由初始介质提供。'));
  }
  byId('effects').replaceChildren(...children);
}

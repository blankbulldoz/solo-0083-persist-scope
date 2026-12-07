import {request} from './api.js';
import {byId, el, table} from './dom.js';
import {modeName} from './words.js';

const effectNames = {read: '读取', commits: '落稳', evictions: '淘汰', lost: '遗失', drain: '预算明细'};

export function resetComparison(settings) {
  const cost = settings.cost
    ? ` · 段启动费 ${settings.cost.startup}${settings.cost.merge ? ' · 合并连续段' : ' · 逐块分段'}`
    : ' · 块数预算';
  byId('left-settings').textContent = `当前：${modeName[settings.mode]} · ${settings.slots} 槽${cost}`;
  byId('compare-results').replaceChildren(el('p', '选择候选策略查看按请求对齐的差异。', 'empty'));
}

export async function comparePolicies(digest, left, right) {
  const result = await request('/compare', {digest, left, right});
  const summary = el('p', `介质写入 ${result.left.stable_writes} / ${result.right.stable_writes} 块次 · 掉电遗失 ${result.left.lost_writes} / ${result.right.lost_writes} 次 · ${result.differences.length} 条请求有差异`, 'empty');
  const target = byId('compare-results');
  target.replaceChildren(summary);
  if (!result.differences.length) return;
  const addresses = values => values.length ? values.map(value => '#' + value).join('、') : '—';
  const rows = result.differences.map(item => [item.index, item.id, addresses(item.stable), addresses(item.visible),
    item.effects.map(name => effectNames[name]).join('、') || '—']);
  target.append(table(['序号', '请求', '稳定版本有异', '可见版本有异', '事件证据有异'], rows));
}

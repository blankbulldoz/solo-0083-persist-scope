import {byId, el, table} from './dom.js';
import {admissionName, modeName} from './words.js';

const effectNames = {read: '读取/准入', commits: '落稳', evictions: '淘汰', lost: '遗失',
                     history_reset: '历史清除'};

function settingsLabel(settings) {
  return `${modeName[settings.mode] ?? settings.mode} · ${admissionName[settings.admission ?? 'lru'] ?? settings.admission} · ${settings.slots} 槽`;
}

export function resetComparison(settings) {
  byId('left-settings').textContent = `当前：${settingsLabel(settings)}`;
  byId('compare-results').replaceChildren(el('p', '选择候选确认与读准入策略查看按请求对齐的差异。', 'empty'));
}

function decisionText(summary) {
  const d = summary.admission_decisions ?? {};
  const parts = [];
  if (d.hit) parts.push(`命中 ${d.hit}`);
  if (d.admit) parts.push(`准入 ${d.admit}`);
  if (d.bypass) parts.push(`旁路 ${d.bypass}`);
  return parts.join(' · ');
}

export async function comparePolicies(digest, left, right) {
  const result = await request('/compare', {digest, left, right});
  const summary = el('p',
    `左 ${settingsLabel(left)}：介质写入 ${result.left.stable_writes} 块次，掉电遗失 ${result.left.lost_writes}，${decisionText(result.left)}；`
    + `右 ${settingsLabel(right)}：介质写入 ${result.right.stable_writes} 块次，掉电遗失 ${result.right.lost_writes}，${decisionText(result.right)}；`
    + `${result.differences.length} 条请求有差异。`, 'empty');
  const target = byId('compare-results');
  target.replaceChildren(summary);
  if (!result.differences.length) return;
  const addresses = values => values.length ? values.map(value => '#' + value).join('、') : '—';
  const rows = result.differences.map(item => [item.index, item.id, addresses(item.stable), addresses(item.visible),
    item.effects.map(name => effectNames[name] ?? name).join('、') || '—']);
  target.append(table(['序号', '请求', '稳定版本有异', '可见版本有异', '事件证据有异'], rows));
}

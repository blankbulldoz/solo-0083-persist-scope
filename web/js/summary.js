import {byId, el} from './dom.js';

export function showSummary(summary) {
  const totalReads = summary.read_hits + summary.read_misses;
  const decisions = summary.admission_decisions ?? {};
  const rows = [
    ['介质写入', summary.stable_writes, '块次'],
    ['读命中', summary.read_hits, `共 ${totalReads} 次读取`],
    ['准入采纳', decisions.admit ?? 0, '缺失读进入数据槽'],
    ['冷读旁路', decisions.bypass ?? 0, '未占槽 · 只记历史'],
    ['读诱发脏落稳', summary.read_induced_evict_commits ?? 0, '读事件内淘汰落稳'],
    ['峰值脏缓存', summary.peak_dirty, '槽'],
    ['掉电遗失', summary.lost_writes, '最新写入身份', 'loss'],
  ];
  byId('summary').replaceChildren(...rows.map(([label, value, unit, style]) => {
    const card = el('div', undefined, style);
    card.append(el('small', label), el('strong', value), el('small', unit));
    return card;
  }));
}

import {byId, el} from './dom.js';

export function showSummary(summary, contracts) {
  const totalReads = summary.read_hits + summary.read_misses;
  const rows = [
    ['介质写入', summary.stable_writes, '块次'], ['读命中', summary.read_hits, `共 ${totalReads} 次读取`],
    ['峰值脏缓存', summary.peak_dirty, '槽'], ['掉电遗失', summary.lost_writes, '最新写入身份', 'loss'],
  ];
  if (contracts?.length) {
    const breached = contracts.filter(contract => contract.status === 'breached').length;
    rows.push(['契约违约', breached, `共 ${contracts.length} 条提交契约`, breached ? 'loss' : undefined]);
  }
  byId('summary').replaceChildren(...rows.map(([label, value, unit, style]) => {
    const card = el('div', undefined, style);
    card.append(el('small', label), el('strong', value), el('small', unit));
    return card;
  }));
}

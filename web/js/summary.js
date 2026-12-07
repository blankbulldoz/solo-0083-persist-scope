import {byId, el} from './dom.js';

export function showSummary(summary) {
  const totalReads = summary.read_hits + summary.read_misses + (summary.buffer_reads ?? 0);
  const rows = [
    ['介质写入', summary.stable_writes, '块次'],
    ['读命中', summary.read_hits + (summary.buffer_reads ?? 0), `共 ${totalReads} 次读取`],
    summary.peak_buffered !== undefined
      ? ['缓冲峰值', summary.peak_buffered, '受保护槽']
      : ['峰值脏缓存', summary.peak_dirty, '槽'],
    summary.spill_writes !== undefined
      ? ['缓冲腾位写', summary.spill_writes, '块次', 'spill']
      : ['掉电遗失', summary.lost_writes, '最新写入身份', 'loss'],
  ];
  byId('summary').replaceChildren(...rows.map(([label, value, unit, style]) => {
    const card = el('div', undefined, style);
    card.append(el('small', label), el('strong', value), el('small', unit));
    return card;
  }));
}

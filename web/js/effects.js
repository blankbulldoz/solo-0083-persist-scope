import {byId, el} from './dom.js';
import {causeName, opName, versionName} from './words.js';

export function showEffects(event) {
  byId('selection').textContent = event ? `${event.index} · ${opName[event.command.op]} · ${event.command.id}` : '初始块映像';
  const children = [];
  if (event) {
    const {read, commits, evictions, lost} = event.effects;
    if (read) children.push(el('span', `读 #${read.block} · ${read.source === 'cache' ? '缓存命中' : '介质读取'} · ${read.data}`, 'effect'));
    for (const item of commits) children.push(el('span', `#${item.block} 落稳 · ${item.write} · ${causeName[item.cause]}`, 'effect'));
    for (const item of evictions) children.push(el('span', `#${item.block} 淘汰${item.dirty ? '脏块' : '干净块'}`, 'effect eviction'));
    for (const item of lost) children.push(el('span', `#${item.block} 遗失 ${item.acknowledged.write}，恢复 ${versionName(item.recovered)}`, 'effect loss'));
    if (!children.length) children.push(el('span', '本次无新落稳、淘汰或遗失记录。'));
    children.push(el('span', `上电代次 ${event.epoch} · 脏槽 ${event.dirty}`));
  } else {
    children.push(el('span', '缓存为空，读取由初始介质提供。'));
  }
  byId('effects').replaceChildren(...children);
}

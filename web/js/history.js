import {byId, el} from './dom.js';
import {causeName, decisionName, versionName} from './words.js';

export function showHistory(result, address, selected) {
  const container = byId('address-history');
  container.hidden = address === null;
  if (address === null) return;
  const before = result.initial[address];
  const list = el('ul');
  list.append(el('li', `初始 · ${before.stable.data}`));
  for (const event of result.events.slice(0, selected)) {
    const {read, lost, commits} = event.effects;
    for (const commit of commits.filter(item => item.block === address)) {
      list.append(el('li', `${event.index} · ${commit.write} 落稳 · ${causeName[commit.cause]}`));
    }
    if (event.command.op === 'write' && event.command.block === address && event.blocks[address].residency === 'dirty') {
      list.append(el('li', `${event.index} · ${event.command.id} 已确认，仍在易失缓存`));
    }
    if (read?.block === address) {
      const admission = read.admission;
      const verdict = admission ? ` · 准入${decisionName[admission.decision] ?? admission.decision}` : '';
      list.append(el('li', `${event.index} · 读到 ${versionName(read)} · ${read.data}${verdict}`));
    }
    const loss = lost.find(item => item.block === address);
    if (loss) list.append(el('li', `${event.index} · 掉电遗失 ${loss.acknowledged.write}，恢复 ${versionName(loss.recovered)}`));
  }
  container.replaceChildren(el('h3', `地址 #${address} · 截至第 ${selected} 步`), list);
}

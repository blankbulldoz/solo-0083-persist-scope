import {byId, el} from './dom.js';
import {causeName, versionName} from './words.js';

export function showHistory(result, address, selected) {
  const container = byId('address-history');
  container.hidden = address === null;
  if (address === null) return;
  const guarded = result.settings.mode === 'persist';
  const before = result.initial[address];
  const list = el('ul');
  list.append(el('li', `初始 · ${before.stable.data}`));
  for (const event of result.events.slice(0, selected)) {
    const {read, lost, commits} = event.effects;
    for (const commit of commits.filter(item => item.block === address)) {
      list.append(el('li', `${event.index} · ${commit.write} 落稳${guarded ? '出缓冲' : ''} · ${causeName[commit.cause]}`));
    }
    if (!guarded && event.command.op === 'write' && event.command.block === address
        && event.blocks[address].residency === 'dirty') {
      list.append(el('li', `${event.index} · ${event.command.id} 已确认，仍在易失缓存`));
    }
    if (guarded && event.command.op === 'write' && event.command.block === address
        && event.blocks[address].residency === 'protected') {
      list.append(el('li', `${event.index} · ${event.command.id} 已确认，受保护未落介质`));
    }
    if (read?.block === address) {
      list.append(el('li', `${event.index} · 读到 ${versionName(read)} · ${read.data} · ${read.source}`));
    }
    const loss = lost.find(item => item.block === address);
    if (loss) list.append(el('li', `${event.index} · 掉电遗失 ${loss.acknowledged.write}，恢复 ${versionName(loss.recovered)}`));
  }
  container.replaceChildren(el('h3', `地址 #${address} · 截至第 ${selected} 步`), list);
}

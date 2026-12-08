import {byId, el} from './dom.js';
import {causeName, classLabel, confirmationName, versionName} from './words.js';

function point(at, extra) {
  if (!at) return '';
  const label = `第 ${at.index} 步`;
  return extra ? `${label} · ${extra}` : label;
}

function writeRows(result, chain) {
  return chain.map(record => {
    const cells = [
      el('span', `${record.ordinal} · ${record.write}`, 'code'),
      record.data,
      confirmationName[record.confirmation],
      classLabel[record.classification] ?? record.classification,
    ];
    const settled = record.first_stable
      ? `首次落稳 ${point(record.first_stable, causeName[record.first_stable.cause])}`
      : '从未落稳';
    cells.push(settled);
    cells.push(record.host_superseded.length
      ? point(record.host_superseded[0], `被 ${record.host_superseded[0].by} 取代`)
      : '仍为最新');
    cells.push(record.medium_superseded.length
      ? point(record.medium_superseded[0], `被 ${record.medium_superseded[0].by} 取代`)
      : record.first_stable ? '仍在介质' : '从未进入介质');
    cells.push(record.lost_at
      ? point(record.lost_at, `恢复 ${versionName(record.lost_at.recovered)}`)
      : '未遗失');
    return cells;
  });
}

function cutRows(cuts) {
  const rows = [];
  for (const cut of cuts) {
    if (!cut.lost.length) rows.push([cut.index, cut.epoch, '无遗失写', '—']);
    for (const loss of cut.lost) {
      rows.push([cut.index, cut.epoch, `${loss.write} 遗失`, versionName(loss.recovered)]);
    }
    for (const read of cut.recovery_reads) {
      rows.push([cut.index, cut.epoch, `恢复读 #${read.block}`,
        `${read.read ?? '无写入身份'}${read.match ? ' · 指回介质写' : ' · 与介质不符'}`]);
    }
  }
  return rows;
}

export function drawLineage(result, showBlocks) {
  const target = byId('lineage-view');
  const {reconciliation: rec, classification_counts: counts} = result;
  const scope = result.block === null ? '整段录制' : `地址 #${result.block}`;
  const summary = el('p', `${scope} · 确认写 ${result.writes.length} 次 · 掉电 ${result.epochs} 次 · ` +
    `${Object.entries(counts).map(([name, value]) => `${classLabel[name] ?? name} ${value}`).join(' · ')}`, 'secondary');
  const reconciled = rec.losses_in_scope === rec.accounted_losses && rec.complete;
  const account = el('p', `本范围内遗失 ${rec.losses_in_scope} 条，全部计入掉电清单 ${rec.accounted_losses} 条` +
    `（另有 ${rec.losses_elsewhere} 条在范围外，录制共 ${rec.recording_losses} 条）` +
    (reconciled ? ' · 对账吻合' : ' · 对账不符'), 'secondary' + (!reconciled ? ' error' : ''));
  const parts = [summary, account];
  const buttons = [];
  if (result.block === null && result.writes.length) {
    const addresses = [...new Set(result.writes.map(record => record.block))];
    const row = el('div', undefined, 'lineage-jumps');
    row.append(el('span', '跳到地址：'));
    for (const address of addresses.slice(0, 24)) {
      const link = el('button', `#${address}`, 'block-link');
      link.addEventListener('click', () => showBlocks(address));
      row.append(link);
    }
    buttons.push(row);
  }
  if (result.writes.length) {
    parts.push(el('h3', '确认写身份链'));
    parts.push(tableOf(['序', '写身份', '字节', '确认', '分类', '首次落稳', '主机视图取代', '介质视图取代', '掉电遗失'],
      writeRows(result, result.writes)));
  } else parts.push(el('p', '该地址没有确认写；下列掉电账目按录制总数核对。', 'empty'));
  if (result.epochs) {
    parts.push(el('h3', '掉电清单与恢复读'));
    parts.push(tableOf(['掉电步', '后上电代次', '事实', '介质写'], cutRows(result.cuts)));
  }
  parts.push(...buttons);
  target.replaceChildren(...parts);
  target.hidden = false;
}

function tableOf(headings, rows) {
  const node = el('table');
  const head = node.createTHead().insertRow();
  for (const label of headings) head.append(el('th', label));
  const body = node.createTBody();
  for (const cells of rows) {
    const row = body.insertRow();
    for (const value of cells) {
      const cell = row.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value;
    }
  }
  return node;
}

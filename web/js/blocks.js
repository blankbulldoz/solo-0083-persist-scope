import {byId, el, table} from './dom.js';
import {placeName, versionName} from './words.js';

function versionCell(version) {
  const cell = el('div', version.data, 'code');
  cell.append(el('span', versionName(version), 'src'));
  return cell;
}

function emptyCell() {
  return el('span', '—', 'secondary');
}

export function showBlocks(blocks, inspect, guarded) {
  const rows = blocks.map(row => {
    const link = el('button', `#${row.block}`, 'block-link');
    link.setAttribute('aria-label', `追查地址 ${row.block}`);
    link.addEventListener('click', () => inspect(row.block));
    if (guarded) {
      return [link, placeName[row.residency], versionCell(row.visible),
        row.protected ? versionCell(row.protected) : emptyCell(), versionCell(row.stable)];
    }
    return [link, placeName[row.residency], versionCell(row.visible), versionCell(row.stable)];
  });
  const headings = guarded
    ? ['块地址', '驻留', '主机已确认字节 / 写入', '受保护在途字节 / 写入', '介质当前字节 / 写入']
    : ['块地址', '驻留', '主机可见字节 / 写入', '稳定介质字节 / 写入'];
  const result = table(headings, rows);
  blocks.forEach((block, index) => {
    const cells = result.tBodies[0].rows[index].cells;
    if (block.residency === 'dirty') cells[2].className = 'dirty';
    if (block.residency === 'protected') cells[3].className = 'protected';
    cells[cells.length - 1].className = 'stable';
  });
  byId('block-view').replaceChildren(result);
}

import {byId, el, table} from './dom.js';
import {placeName, versionName} from './words.js';

function versionCell(version) {
  const cell = el('div', version.data, 'code');
  cell.append(el('span', versionName(version), 'src'));
  return cell;
}

export function showBlocks(blocks, inspect) {
  const rows = blocks.map(row => {
    const link = el('button', `#${row.block}`, 'block-link');
    link.setAttribute('aria-label', `追查地址 ${row.block}`);
    link.addEventListener('click', () => inspect(row.block));
    return [link, placeName[row.residency], versionCell(row.visible), versionCell(row.stable)];
  });
  const result = table(['块地址', '驻留', '主机可见字节 / 写入', '稳定介质字节 / 写入'], rows);
  blocks.forEach((block, index) => {
    const cells = result.tBodies[0].rows[index].cells;
    if (block.residency === 'dirty') cells[2].className = 'dirty';
    cells[3].className = 'stable';
  });
  byId('block-view').replaceChildren(result);
}

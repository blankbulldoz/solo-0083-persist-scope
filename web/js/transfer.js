import {request} from './api.js';

export async function loadFile(file) {
  if (file.size > 256 * 1024) throw new Error('录制或交接件超出 256 KiB。');
  let raw;
  try { raw = JSON.parse(await file.text()); } catch { throw new Error('无法读取 JSON。'); }
  return request(raw?.evidence_digest ? '/import' : '/recordings', raw);
}

export async function saveHandoff(digest, settings) {
  const value = await request('/export', {digest, settings});
  const blob = new Blob([JSON.stringify(value, null, 2)], {type: 'application/json'});
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `persistscope-${digest.slice(0, 12)}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

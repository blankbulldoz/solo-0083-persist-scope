import {request} from './api.js';
import {showBlocks} from './blocks.js';
import {comparePolicies, resetComparison} from './comparison.js';
import {byId, el} from './dom.js';
import {showEffects} from './effects.js';
import {showHistory} from './history.js';
import {drawLineage} from './lineage.js';
import {showSummary} from './summary.js';
import {bindTabs} from './tabs.js';
import {mountTrack} from './track.js';
import {loadFile, saveHandoff} from './transfer.js';

let active;
let busy = false;
let current = null;
let selectedAddress = null;

function status(message, error = false) {
  const region = byId('status');
  region.textContent = message;
  region.classList.toggle('error', error);
}

async function run(action) {
  if (busy) return;
  busy = true;
  const controls = document.querySelectorAll('.controls input, .controls select, form button, #export, #upload, #compare-form input, #compare-form select');
  controls.forEach(control => { control.disabled = true; });
  status('正在处理…');
  try { await action(); status(''); } catch (error) {
    if (active) {
      byId('recordings').value = active.digest;
      byId('mode').value = active.settings.mode;
      byId('slots').value = active.settings.slots;
    }
    status(error.message, true);
  } finally {
    controls.forEach(control => { control.disabled = false; });
    byId('export').disabled = !active;
    busy = false;
  }
}

function getSettings(prefix = '') {
  return {mode: byId(prefix + 'mode').value, slots: byId(prefix + 'slots').valueAsNumber};
}

async function list(selected) {
  const entries = await request('/recordings');
  if (!entries.some(item => item.digest === selected)) {
    const item = await request(`/recordings/${selected}`);
    entries.push({digest: selected, name: item.name});
  }
  const options = entries.map(item => {
    const option = el('option', item.name);
    option.value = item.digest;
    return option;
  });
  byId('recordings').replaceChildren(...options);
  byId('recordings').value = selected;
}

async function traceAddress(address = null) {
  if (!active) return;
  const body = {digest: active.digest, settings: active.settings};
  if (address !== null) body.block = address;
  const result = await request('/trace', body);
  const jump = block => {
    if (!active) return;
    selectedAddress = block;
    byId('lineage-scope').value = 'block';
    showHistory(current.result, block, current.index);
    run(() => traceAddress(block));
  };
  drawLineage(result, jump);
  return result;
}

async function render(digest, settings, refresh = false) {
  const result = await request('/replay', {digest, settings});
  if (refresh) await list(digest);
  active = {digest, settings};
  byId('mode').value = settings.mode;
  byId('slots').value = settings.slots;
  byId('record-meta').textContent = `${result.initial.length} 块 · ${digest.slice(0, 12)}`;
  showSummary(result.summary);
  resetComparison(settings);
  selectedAddress = null;
  byId('lineage-view').hidden = true;
  byId('lineage-view').replaceChildren();
  let shownAddress = null;
  const draw = index => {
    const event = result.events[index - 1];
    setPressed(index);
    showEffects(event);
    current = {result, index};
    showBlocks(event?.blocks ?? result.initial, selected => {
      selectedAddress = selected;
      shownAddress = selected;
      showHistory(result, selectedAddress, index);
      byId('lineage-scope').value = 'block';
      run(() => traceAddress(selectedAddress));
    });
    if (shownAddress !== null) selectedAddress = shownAddress;
    showHistory(result, selectedAddress, index);
    byId('lineage-scope').value = selectedAddress === null ? 'recording' : 'block';
    run(() => traceAddress(selectedAddress));
  };
  const setPressed = mountTrack(result.events, draw);
  const cut = result.events.find(event => event.command.op === 'cut');
  draw(cut?.index ?? result.events.length);
  await traceAddress(null);
  byId('workspace').hidden = false;
}

bindTabs();
byId('recordings').addEventListener('change', () => run(() => render(byId('recordings').value, getSettings(), true)));
byId('run-form').addEventListener('submit', event => {
  event.preventDefault();
  run(() => render(byId('recordings').value, getSettings(), true));
});
byId('compare-form').addEventListener('submit', event => {
  event.preventDefault();
  run(() => comparePolicies(active.digest, active.settings, getSettings('compare-')));
});
byId('upload').addEventListener('change', () => run(async () => {
  const input = byId('upload');
  const file = input.files[0];
  input.value = '';
  if (!file) return;
  const receipt = await loadFile(file);
  await render(receipt.digest, receipt.settings ?? getSettings(), true);
}));
byId('lineage-scope').addEventListener('change', () => {
  const scope = byId('lineage-scope').value;
  if (!active || !current) return;
  run(() => traceAddress(scope === 'block' ? selectedAddress : null));
});
byId('export').addEventListener('click', () => run(() => saveHandoff(active.digest, active.settings)));
run(async () => {
  const {digest} = await request('/recordings', await request('/example'));
  await render(digest, getSettings(), true);
});

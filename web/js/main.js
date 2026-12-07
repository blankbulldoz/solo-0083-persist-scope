import {request} from './api.js';
import {showBlocks} from './blocks.js';
import {comparePolicies, resetComparison} from './comparison.js';
import {byId, el} from './dom.js';
import {showEffects} from './effects.js';
import {showHistory} from './history.js';
import {showSummary} from './summary.js';
import {bindTabs} from './tabs.js';
import {loadFile, saveHandoff} from './transfer.js';

let active;
let busy = false;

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
      byId('admission').value = active.settings.admission ?? 'lru';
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
  return {
    mode: byId(prefix + 'mode').value,
    slots: byId(prefix + 'slots').valueAsNumber,
    admission: byId(prefix + 'admission').value,
  };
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

async function loadScenarios() {
  const scenarios = await request('/examples');
  const picker = byId('scenario-pick');
  for (const item of scenarios) {
    const option = el('option', `${item.name}（建议 ${item.slots} 槽）`);
    option.value = item.key;
    option.title = item.description;
    option.dataset.slots = String(item.slots);
    picker.append(option);
  }
}

function applyScenarioPreset(key) {
  const option = byId('scenario-pick').selectedOptions[0];
  const slots = Number(option?.dataset.slots) || byId('slots').valueAsNumber;
  // 主视图先落到与录制配套的基线（lru）同容量；对照页候选预填 reuse 同容量，
  // 便于一键得到任务要求的同容量准入对照。
  byId('slots').value = slots;
  byId('admission').value = 'lru';
  byId('compare-mode').value = 'back';
  byId('compare-admission').value = 'reuse';
  byId('compare-slots').value = slots;
  return slots;
}

async function render(digest, settings, refresh = false) {
  const result = await request('/replay', {digest, settings});
  if (refresh) await list(digest);
  active = {digest, settings};
  byId('mode').value = settings.mode;
  byId('admission').value = settings.admission ?? 'lru';
  byId('slots').value = settings.slots;
  byId('record-meta').textContent = `${result.initial.length} 块 · ${digest.slice(0, 12)}`;
  showSummary(result.summary);
  resetComparison(settings);
  let address = null;
  const draw = index => {
    const event = result.events[index - 1];
    setPressed(index);
    showEffects(event);
    showBlocks(event?.blocks ?? result.initial, selected => {
      address = selected;
      showHistory(result, address, index);
    });
    showHistory(result, address, index);
  };
  const setPressed = mountTrack(result.events, draw);
  const cut = result.events.find(event => event.command.op === 'cut');
  draw(cut?.index ?? result.events.length);
  byId('workspace').hidden = false;
}

bindTabs();
byId('recordings').addEventListener('change', () => run(() => render(byId('recordings').value, getSettings())));
byId('run-form').addEventListener('submit', event => {
  event.preventDefault();
  run(() => render(byId('recordings').value, getSettings()));
});
byId('compare-form').addEventListener('submit', event => {
  event.preventDefault();
  run(() => comparePolicies(active.digest, active.settings, getSettings('compare-')));
});
byId('scenario-pick').addEventListener('change', event => {
  const key = event.target.value;
  if (!key) return;
  run(async () => {
    applyScenarioPreset(key);
    const document = await request(`/examples/${key}`);
    const receipt = await request('/recordings', document);
    await render(receipt.digest, getSettings(), true);
    event.target.value = '';
  });
});
byId('upload').addEventListener('change', () => run(async () => {
  const input = byId('upload');
  const file = input.files[0];
  input.value = '';
  if (!file) return;
  const receipt = await loadFile(file);
  await render(receipt.digest, receipt.settings ?? getSettings(), true);
}));
byId('export').addEventListener('click', () => run(() => saveHandoff(active.digest, active.settings)));
run(async () => {
  await loadScenarios();
  const {digest} = await request('/recordings', await request('/example'));
  await render(digest, getSettings(), true);
});

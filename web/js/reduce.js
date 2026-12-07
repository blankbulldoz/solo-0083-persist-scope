import {request} from './api.js';
import {byId, el} from './dom.js';
import {causeName, modeName, opName} from './words.js';

let lastResult = null;
let currentCuts = [];

function identityText(value) {
  return value ?? '初始映像';
}

function downloadJson(filename, value) {
  const blob = new Blob([JSON.stringify(value, null, 2)], {type: 'application/json'});
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function makeTable(headings, rows, wrapIndexes = []) {
  const node = el('table', null, 'reduce-table');
  const head = node.createTHead().insertRow();
  headings.forEach(label => {
    const cell = document.createElement('th');
    cell.textContent = label;
    head.appendChild(cell);
  });
  const body = node.createTBody();
  for (const cells of rows) {
    const row = body.insertRow();
    cells.forEach((value, index) => {
      const cell = row.insertCell();
      if (wrapIndexes.includes(index)) cell.classList.add('wrap');
      if (value instanceof Node) cell.appendChild(value);
      else cell.textContent = value ?? '';
    });
  }
  return node;
}

function tag(text, kind = '') {
  return el('span', text, 'reduce-tag ' + kind);
}

function witnessCard(title, witness, tone) {
  const card = el('div', null, 'witness-card ' + tone);
  card.append(el('h4', title));
  const idLine = el('div', null, 'witness-id');
  idLine.append(el('span', '写身份', 'secondary'), el('code', identityText(witness.write)));
  const dataLine = el('div', null, 'witness-data');
  dataLine.append(el('span', '字节', 'secondary'), el('code', witness.data ?? ''));
  card.append(idLine, dataLine);
  return card;
}

function fillBlockOptions() {
  const cutSelect = byId('reduce-cut');
  const blockSelect = byId('reduce-block');
  const cut = currentCuts.find(event => event.command.id === cutSelect.value);
  blockSelect.replaceChildren();
  if (!cut || !cut.effects.lost.length) {
    blockSelect.add(new Option('该切点没有被丢弃的脏写', ''));
    blockSelect.disabled = true;
    return;
  }
  cut.effects.lost.forEach(row => {
    const same = row.acknowledged.data === row.recovered.data;
    const label = `块 ${row.block}｜遗失 ${identityText(row.acknowledged.write)} → 恢复 ${identityText(row.recovered.write)}`
      + (same ? '（字节相同·按身份区分）' : '');
    blockSelect.add(new Option(label, String(row.block)));
  });
  blockSelect.disabled = false;
}

byId('reduce-cut').addEventListener('change', fillBlockOptions);

export function populateReduceTargets(result, settings) {
  lastResult = result;
  currentCuts = result.events.filter(event => event.command.op === 'cut');
  const cutSelect = byId('reduce-cut');
  const blockSelect = byId('reduce-block');
  cutSelect.replaceChildren();
  blockSelect.replaceChildren();
  if (!currentCuts.length) {
    cutSelect.add(new Option('录制中没有掉电事件', ''));
    cutSelect.disabled = true;
    blockSelect.add(new Option('—', ''));
    blockSelect.disabled = true;
    byId('reduce-settings').textContent = '';
    return;
  }
  currentCuts.forEach(event => {
    cutSelect.add(new Option(`#${String(event.index).padStart(2, '0')} ${event.command.id}（遗失 ${event.effects.lost.length} 块）`,
      event.command.id));
  });
  cutSelect.disabled = false;
  byId('reduce-settings').textContent = `将使用顶部策略：${modeName[settings.mode]} · ${settings.slots} 槽`;
  const preferred = currentCuts.find(event => event.effects.lost.length) ?? currentCuts[0];
  cutSelect.value = preferred.command.id;
  fillBlockOptions();
}

function renderReport(report) {
  const host = byId('reduce-result');
  host.replaceChildren();
  const w = report.witness_recomputed;
  const note = report.identity_note;
  const cert = report.certification;
  const budget = report.budget;
  const reduction = report.reduction;

  // —— 承诺与状态 ——
  const hero = el('div', null, 'reduce-hero');
  const badge = cert.single_deletion_minimal
    ? tag('✓ 单条不可删证书成立', 'ok')
    : tag('! 预算受限 · 未完成逐项证书', 'warn');
  const budgetBadge = budget.exhausted
    ? tag(`检查预算用尽 ${budget.search_checks_used}/${budget.limit}`, 'warn')
    : tag(`检查 ${budget.search_checks_used}/${budget.limit}`, 'ok');
  hero.append(el('div', report.commitment, 'reduce-commitment'));
  const badges = el('div', null, 'reduce-badges');
  badges.append(badge, budgetBadge, tag(`成组核对：${cert.group_sweep}`));
  hero.append(badges);
  host.append(hero);

  for (const message of report.uncertainty) {
    host.append(el('div', '⚠ ' + message, 'reduce-uncertainty'));
  }

  // —— 复算后的见证 ——
  const witnessSection = el('section', null, 'reduce-section');
  witnessSection.append(el('h3', '复算后的见证（与原始事件同一写身份）'));
  const cards = el('div', null, 'witness-cards');
  cards.append(
    witnessCard('本次掉电被丢弃的已确认写', {write: w.lost_write, data: w.lost_data}, 'lost'),
    witnessCard('重新上线恢复的稳定版本', {write: w.recovered_write, data: w.recovered_data}, 'stable'),
  );
  witnessSection.append(cards);
  const noteLine = el('p', null, 'reduce-note');
  noteLine.textContent = note.note;
  if (note.same_bytes_lost_vs_recovered) {
    noteLine.append(' ');
    noteLine.append(tag('两个版本字节完全相同，仍以请求 ID 区分：' + note.lost_identity + ' ≠ ' + note.recovered_identity, 'warn'));
  }
  witnessSection.append(noteLine);

  const lineage = report.lineage;
  const chainRows = [];
  chainRows.push(['遗失写来源', lineage.lost_origin
    ? `${lineage.lost_origin.id}（${opName[lineage.lost_origin.op]}，约简序 #${lineage.lost_origin.reduced_index}）`
    : '—']);
  const src = lineage.recovered_source;
  chainRows.push(['恢复版本落稳来源', src
    ? `${identityText(src.write)}｜${src.cause === 'initial-image' || src.cause === 'zero-fill'
      ? src.cause === 'initial-image' ? '初始映像' : '全零填充'
      : `${src.event_id} 的${causeName[src.cause] ?? src.cause}（约简序 #${src.index}）`}`
    : '—']);
  witnessSection.append(makeTable(['见证链环节', '归因'], chainRows));
  host.append(witnessSection);

  // —— 操作按钮 ——
  const actions = el('div', null, 'reduce-actions');
  const openBtn = el('button', '在时间轨复演约简版 →');
  openBtn.type = 'button';
  openBtn.addEventListener('click', () => {
    window.dispatchEvent(new CustomEvent('persistscope:open-reduced', {detail: report}));
  });
  const handoffBtn = el('button', '下载复算交接件 ↓', 'reduce-ghost');
  handoffBtn.type = 'button';
  handoffBtn.addEventListener('click', () =>
    downloadJson(`persistscope-reduced-${report.reduced_digest.slice(0, 12)}.handoff.json`, report.handoff));
  const recBtn = el('button', '下载约简录制 JSON ↓', 'reduce-ghost');
  recBtn.type = 'button';
  recBtn.addEventListener('click', () =>
    downloadJson(`reduce-witness-${report.reduced_digest.slice(0, 12)}.json`, report.reduced_recording));
  const reportBtn = el('button', '下载完整核对报告 ↓', 'reduce-ghost');
  reportBtn.type = 'button';
  reportBtn.addEventListener('click', () =>
    downloadJson(`reduce-report-${report.reduced_digest.slice(0, 12)}.json`, report));
  actions.append(openBtn, handoffBtn, recBtn, reportBtn);
  host.append(actions);

  // —— 统计 ——
  const stats = el('div', null, 'reduce-stats');
  const tiles = [
    [`${reduction.original_commands} → ${reduction.reduced_commands}`, '命令条数'],
    [`${reduction.deleted_count}（${(reduction.reduction_ratio * 100).toFixed(1)}%）`, '实际删除/约简率'],
    [`${budget.search_checks_used}`, '搜索复演检查'],
    [`${cert.certificate_items}`, '逐项反证项'],
  ];
  for (const [value, label] of tiles) {
    const tile = el('div', null, 'reduce-tile');
    tile.append(el('strong', value), el('small', label));
    stats.append(tile);
  }
  host.append(stats);

  // —— 实际删除步骤 ——
  const deletedSection = el('section', null, 'reduce-section');
  deletedSection.append(el('h3', `实际删除的 ${reduction.deleted_count} 个步骤（删除均经复演确认见证仍成立）`));
  const deletedRows = reduction.deleted_steps.map(step => [
    String(step.original_index).padStart(2, '0'),
    el('code', step.id),
    opName[step.op] ?? step.op,
    step.block ?? '—',
    step.removed_mode === 'single' ? '逐条删除' : `成组 ${step.removed_mode}`,
    step.trial_seq ?? '—',
  ]);
  const deletedScroll = el('div', null, 'table-scroll reduce-scroll');
  deletedScroll.append(makeTable(['原序', '原请求 ID（保留于报告）', '操作', '块', '删除方式', '检查序号'],
    deletedRows, [1]));
  deletedSection.append(deletedScroll);
  host.append(deletedSection);

  // —— 保留步骤与影响 ——
  const keptSection = el('section', null, 'reduce-section');
  keptSection.append(el('h3', `留下的 ${reduction.kept_count} 个步骤为何影响见证`));
  const keptRows = report.kept_steps.map(step => {
    const roleCell = el('div', null, 'role-tags');
    for (const label of step.role_labels) roleCell.append(tag(label));
    const why = el('div', null, 'wrap');
    why.append(el('div', null, 'observed'), step.observed_effect || '—');
    why.append(el('div', null, 'why-text'), step.why_it_matters);
    return [
      `#${step.reduced_index} / 原#${step.original_index}`,
      el('code', step.id),
      opName[step.op] ?? step.op,
      step.block ?? '—',
      roleCell,
      why,
    ];
  });
  const keptScroll = el('div', null, 'table-scroll reduce-scroll');
  keptScroll.append(makeTable(['约简序/原序', '请求 ID', '操作', '块', '角色', '实际足迹与反事实影响'],
    keptRows, [5]));
  keptSection.append(keptScroll);
  host.append(keptSection);

  // —— 逐项证书 ——
  const certSection = el('section', null, 'reduce-section');
  certSection.append(el('h3', '逐条删除核对证书（在最终约简录制上逐项反证）'));
  const certRows = report.certificate.map(row => {
    let conclusion;
    if (!row.checked) conclusion = tag('未核对', 'warn');
    else if (row.deletion_preserves_witness) conclusion = tag('删除后仍成立', 'warn');
    else conclusion = tag('删除即破坏见证', 'ok');
    let after = '—';
    if (row.checked) {
      after = row.witness_after
        ? `遗失 ${identityText(row.witness_after.lost_write)} / 恢复 ${identityText(row.witness_after.recovered_write)}`
        : '见证行消失';
    }
    const explanation = el('div', null, 'wrap');
    explanation.textContent = row.explanation;
    return [el('code', row.id), opName[row.op] ?? row.op, row.block ?? '—', after, conclusion, explanation];
  });
  const certScroll = el('div', null, 'table-scroll reduce-scroll');
  certScroll.append(makeTable(['保留项', '操作', '块', '单独删除后的见证', '结论', '逐项核对说明'],
    certRows, [3, 5]));
  certSection.append(certScroll);
  host.append(certSection);

  // —— 审计 ——
  const auditDetails = el('details', null, 'reduce-section reduce-audit');
  auditDetails.append(el('summary', `搜索审计：${report.audit.length} 次复演检查（含每次删除尝试与见证差异）`));
  const auditRows = report.audit.map(trial => [
    trial.seq,
    trial.phase,
    trial.pass ?? '—',
    trial.targets.length ? trial.targets.join(' + ') : '（基线）',
    trial.candidate_size,
    trial.preserves_witness ? '保持' : '破坏',
    Object.keys(trial.change).length ? JSON.stringify(trial.change) : '—',
  ]);
  const auditScroll = el('div', null, 'table-scroll reduce-scroll');
  auditScroll.append(makeTable(['#', '阶段', '轮', '删除目标', '候选条数', '见证', '差异'], auditRows, [6]));
  auditDetails.append(auditScroll);
  host.append(auditDetails);
}

export async function runReduction(active) {
  const cutId = byId('reduce-cut').value;
  const blockValue = byId('reduce-block').value;
  if (!cutId || blockValue === '') {
    throw new Error('请选择有效的掉电事件和块地址。');
  }
  const body = {
    digest: active.digest,
    settings: active.settings,
    cut_id: cutId,
    block: Number(blockValue),
    budget: byId('reduce-budget').valueAsNumber,
    group_sweep: byId('reduce-groups').checked,
  };
  const report = await request('/reduce', body);
  renderReport(report);
  return report;
}

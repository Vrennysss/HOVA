/* Ход операций: кольцо общего прогресса, шаги, сплошная полоса сеансов с проверкой, график скорости с сеткой.
   Данные берутся из задания (progress + events), сервер не менялся. Подключается после app.js. */
const OP = {sel: null, hx: null};
const OP_KINDS = ['write', 'verify', 'restore', 'restore_test', 'catalog_copy', 'catalog_recover'];
const OP_CIRC = 276.46;
const opT = s => { s = Math.max(0, Math.round(s)); return s >= 3600 ? Math.floor(s / 3600) + ':' + pad(Math.floor(s % 3600 / 60)) + ':' + pad(s % 60) : pad(Math.floor(s / 60)) + ':' + pad(s % 60); };
const opClamp = x => Math.max(0, Math.min(1, x || 0));
function opPct(p) {
  const t = (Math.floor(Math.max(0, Math.min(100, p)) * 100) / 100).toFixed(2).split('.');
  return `<span class="i" ${t[0].length > 2 ? 'style="font-size:24px"' : ''}>${t[0]}</span><span class="d">,${t[1]}</span><small>%</small>`;
}

function opModel(j) {
  const p = j.progress || {}, ev = S.events || [], run = isRunning(j), fin = j.state === 'done';
  const t0 = j.started ? Date.parse(j.started) : Date.now(), t1 = !run && j.finished ? Date.parse(j.finished) : Date.now();
  const m = {kind: j.kind, state: j.state, run, elapsed: Math.max(0, (t1 - t0) / 1000), speed: run ? (p.speed || 0) : 0, segs: [], hasB: false,
    stages: [], idx: 0, unit: 'сеанс', la: 'запись', lb: 'проверка', h1: 'Запись', h2: 'Проверка', title: KIND[j.kind] || j.kind, sub: ''};
  if (j.kind === 'write') {
    const starts = ev.filter(e => e.t === 'session_start'), dEv = {}; ev.filter(e => e.t === 'session_done').forEach(e => { dEv[e.session_id] = e; });
    const vs = ev.filter(e => e.t === 'verify_session'), vst = ev.find(e => e.t === 'verify_start');
    const ser = seriesByName(p.series || (j.params || {}).series);
    m.hasB = !!vst || (!(j.params || {}).no_verify && !(ser && ser.verify === false));
    m.title = 'Запись на ' + (p.label || 'кассету'); m.sub = 'Серия ' + (p.series || (j.params || {}).series || '');
    m.segs = starts.map(e => {
      const a = dEv[e.session_id] ? 1 : e.n === p.session ? opClamp((p.session_done || 0) / (e.bytes || 1)) : 0;
      let b = 0; const v = vs.find(x => x.session_id === e.session_id);
      if (v) b = p.stage === 'verify' ? (v.index < (p.verify_index || 0) ? 1 : v.index === p.verify_index ? opClamp((p.done - (p.verify_base || 0)) / (v.bytes || 1)) : 0) : 1;
      if (fin && m.hasB && a === 1) b = 1;
      const d = dEv[e.session_id];
      return {n: e.n, size: e.bytes, files: e.files, a, b, secs: d ? d.seconds : 0, name: ''};
    });
    if (run) {
      const plan = S.wr.plan && S.wr.plan.series === p.series ? S.wr.plan.bytes : 0, sg = ((j.params || {}).session_gb || 100) * GIB;
      let rest = Math.max(0, plan - m.segs.reduce((x, s) => x + s.size, 0)), n = m.segs.length;
      while (rest > 0 && n < 60) { const z = Math.min(sg, rest); m.segs.push({n: ++n, size: z, files: 0, a: 0, b: 0, est: true}); rest -= z; }
    }
    m.stages = ['Сканирование', 'Запись', 'Копия каталога'].concat(m.hasB ? ['Проверка'] : []);
    m.idx = fin ? m.stages.length : ({scan: 0, estimate: 0, write: 1, catalog_copy: 2, verify: 3}[p.stage] ?? (starts.length ? 1 : 0));
    const cur = starts.length && p.session ? p.session : 0;
    m.cnt = cur ? cur + ' из ' + Math.max(cur, m.segs.length) : '—';
    m.cap = (p.stage === 'scan') ? 'просмотрено ' + nf.format(p.scan_files || 0) + ' файлов' : '';
  } else if (j.kind === 'verify') {
    const vst = ev.find(e => e.t === 'verify_start'), vs = ev.filter(e => e.t === 'verify_session'), of = (vst && vst.sessions) || p.verify_of || vs.length;
    m.la = 'чтение и сверка'; m.h1 = 'Чтение'; m.title = 'Проверка кассеты'; m.sub = 'Чтение сеансов и сверка SHA-256';
    m.segs = vs.map(v => ({n: v.index, size: v.bytes, files: 0, a: fin || v.index < (p.verify_index || 0) ? 1 : v.index === p.verify_index ? opClamp((p.done - (p.verify_base || 0)) / (v.bytes || 1)) : 0, b: 0}));
    const known = m.segs.reduce((x, s) => x + s.size, 0), left = of - m.segs.length;
    if (left > 0 && vst) { const z = Math.max(1, (vst.bytes - known) / left); for (let i = 0; i < left && m.segs.length < 80; i++) m.segs.push({n: m.segs.length + 1, size: z, files: 0, a: 0, b: 0, est: true}); }
    if (!vst) m.segs = [];
    m.stages = ['Подготовка', 'Чтение и сверка', 'Итог']; m.idx = fin ? 3 : vst ? 1 : 0;
    m.cnt = p.verify_index ? p.verify_index + ' из ' + (p.verify_of || of) : '—';
  } else {
    m.unit = 'файл'; m.la = 'ход'; m.sub = p.name ? p.name : '';
    const z = p.total || 1;
    m.segs = p.total ? [{n: 1, size: z, files: p.files || 0, a: fin ? 1 : opClamp((p.done || 0) / z), b: 0, name: p.name ? split(p.name)[1] || p.name : ''}] : [];
    m.stages = ['Подготовка', 'Выполнение', 'Готово']; m.idx = fin ? 3 : p.total ? 1 : 0;
    m.cnt = p.files ? nf.format(p.files) + ' ' + plural(p.files, 'файл', 'файла', 'файлов') : '—';
  }
  if (j.state === 'failed') m.err = true;
  const tot = m.segs.reduce((x, s) => x + s.size, 0), mult = m.hasB ? 2 : 1;
  const wd = m.segs.reduce((x, s) => x + s.a * s.size, 0), vd = m.segs.reduce((x, s) => x + s.b * s.size, 0);
  m.pct = fin ? 100 : tot ? Math.min(99.99, (wd + vd) / (tot * mult) * 100) : (run && p.percent ? p.percent : 0);
  if (j.kind === 'write' && m.idx >= 2 && !m.hasB && !fin) m.pct = Math.min(99.99, Math.max(m.pct, 99));
  const rate = (m.speed > 0 ? m.speed : 140) * MIB;
  m.eta = run && tot ? Math.max(0, (tot * mult - wd - vd) / rate) : null;
  m.tot = tot;
  return m;
}

function opTopHTML(m) {
  const stg = m.stages.map((s, i) => {
    const c = i < m.idx ? 'done' : i === m.idx && m.run ? 'act' : i === m.idx && m.err ? 'err' : '';
    return `<span class="op-stg ${c}"><i>${c === 'done' ? '✓' : c === 'err' ? '!' : ''}</i>${esc(s)}</span>`;
  }).join('');
  return `<div class="op-card"><div class="op-head">
    <div class="op-ring"><svg width="116" height="116" viewBox="0 0 104 104"><circle cx="52" cy="52" r="44" fill="none" stroke="var(--sunk)" stroke-width="10"/><circle cx="52" cy="52" r="44" fill="none" stroke="var(--accent)" stroke-width="10" stroke-linecap="round" stroke-dasharray="${OP_CIRC}" stroke-dashoffset="${(OP_CIRC * (1 - m.pct / 100)).toFixed(2)}"/></svg><b>${opPct(m.pct)}</b></div>
    <div class="op-id"><div class="op-ttl">${esc(m.title)}</div><div class="op-sub">${esc(m.sub)}${m.cap ? ' · ' + esc(m.cap) : ''}</div><div class="op-stages">${stg}</div></div>
    <div class="op-kpis"><div><span>Прошло</span><b>${opT(m.elapsed)}</b></div><div><span>Осталось</span><b>${m.run && m.eta != null && m.tot ? '≈ ' + opT(m.eta) : m.run ? '—' : ''}</b></div>
      <div><span>Скорость</span><b class="acc">${m.speed ? Math.round(m.speed) + ' МиБ/с' : '—'}</b></div><div><span>${m.unit === 'сеанс' ? 'Сеанс' : 'Файлов'}</span><b>${esc(m.cnt || '—')}</b></div></div></div></div>`;
}

function opSegsHTML(m) {
  if (!m.segs.length) return '';
  const tot = m.tot || 1; let c0 = 0;
  const sel = OP.sel != null && OP.sel < m.segs.length ? OP.sel : Math.max(0, m.segs.findIndex(s => s.a < 1 && !s.est));
  const act = m.run ? m.segs.findIndex(s => s.a > 0 && s.a < 1) : -1;
  const bar = m.segs.map((s, i) => {
    const o = c0 / tot; c0 += s.size;
    const dn = s.a >= 0.9999, lab = s.name || fmtBytes(s.size);
    return `<div class="op-s ${dn ? 'done' : ''} ${act === i ? 'act' : ''} ${sel === i ? 'sel' : ''}" data-act="opSel" data-i="${i}" style="flex:${s.size} 1 0" title="${m.unit === 'сеанс' ? 'Сеанс ' : ''}${s.n} · ${fmtBytes(s.size)}${s.est ? ' (оценка)' : ''}">
      <div class="op-m"><div class="op-f" style="width:${(s.a * 100).toFixed(2)}%;--o:${o.toFixed(5)}"></div><span class="op-n">${dn ? '✓ ' : ''}${s.n}</span></div>
      ${m.hasB ? `<div class="op-v"><i style="width:${(s.b * 100).toFixed(2)}%;--o:${o.toFixed(5)}"></i></div>` : ''}<div class="op-t">${esc(lab)}</div></div>`;
  }).join('');
  const rows = m.segs.map((s, i) => {
    const st = s.b >= 0.9999 && m.hasB ? ['ok', 'проверен'] : s.a >= 0.9999 ? (m.hasB ? ['run', s.b > 0 ? 'проверка' : 'ждёт проверки'] : ['ok', 'готово']) : s.a > 0 ? ['run', Math.floor(s.a * 100) + ' %'] : ['', s.est ? 'в плане' : 'в очереди'];
    return `<tr data-act="opSel" data-i="${i}" class="${sel === i ? 'sel' : ''}"><td>${s.n}</td><td>${fmtBytes(s.size)}</td><td>${s.files ? nf.format(s.files) : '—'}</td><td><div class="op-mb"><i style="width:${(s.a * 100).toFixed(1)}%"></i></div></td>${m.hasB ? `<td><div class="op-mb g"><i style="width:${(s.b * 100).toFixed(1)}%"></i></div></td>` : ''}<td><span class="op-chip ${st[0]}">${st[1]}</span></td></tr>`;
  }).join('');
  const s = m.segs[sel] || m.segs[0];
  return `<div class="op-card"><div class="op-sec"><h3>${m.unit === 'сеанс' ? 'Сеансы на ленте' : 'Ход'}</h3><span>${m.segs.length} ${m.unit === 'сеанс' ? plural(m.segs.length, 'сеанс', 'сеанса', 'сеансов') : ''} · ${fmtBytes(m.tot)}</span>
    <div class="op-leg"><span><i style="background:var(--accent)"></i>${m.la}</span>${m.hasB ? `<span><i style="background:var(--ok)"></i>${m.lb}</span>` : ''}</div></div>
    <div class="op-bar" data-w>${bar}</div><div class="op-hint">Ширина сегмента пропорциональна размеру сеанса${m.segs.some(x => x.est) ? '; серые подписи — оценка по плану' : ''}. Клик по сегменту показывает подробности.</div>
    ${m.segs.length > 1 || m.hasB ? `<table class="op-tb"><thead><tr><th>№</th><th>Размер</th><th>Файлов</th><th>${m.h1}</th>${m.hasB ? `<th>${m.h2}</th>` : ''}<th>Состояние</th></tr></thead><tbody>${rows}</tbody></table>` : ''}
    <dl class="op-dl"><dt>${m.unit === 'сеанс' ? 'Сеанс ' + s.n : 'Выбрано'}</dt><dd>${fmtBytes(s.size)}${s.files ? ' · ' + nf.format(s.files) + ' ' + plural(s.files, 'файл', 'файла', 'файлов') : ''}</dd>
    <dt>${m.h1}</dt><dd>${Math.floor(s.a * 100)} %</dd>${m.hasB ? `<dt>${m.h2}</dt><dd>${Math.floor(s.b * 100)} %</dd>` : ''}${s.secs ? `<dt>Время записи</dt><dd>${opT(s.secs)} · ${Math.round(s.size / s.secs / MIB)} МиБ/с</dd>` : ''}</dl></div>`;
}

function opChartHTML() {
  const v = S.speeds || [], T = S.speedT || [];
  if (v.length < 2 || T.length !== v.length) return '';
  const H = 132, top = Math.max(160, Math.ceil(Math.max(...v) / 40) * 40), t0 = T[0], t1 = T[T.length - 1], span = Math.max(1, (t1 - t0) / 1000);
  const yy = x => H - x / top * H, xx = t => (t - t0) / (t1 - t0 || 1) * 100;
  let g = '';
  for (let x = 0; x <= top; x += 40) g += `<div class="op-gl ${x ? '' : 'z'}" style="top:${yy(x)}px"><span>${x}</span></div>`;
  for (let k = 0; k <= 4; k++) g += `<div class="op-gv" style="left:${k * 25}%"><span style="${k === 4 ? 'transform:translateX(-100%)' : k === 0 ? 'transform:none' : ''}">${k === 4 ? 'сейчас' : '−' + opT(span * (4 - k) / 4)}</span></div>`;
  const nz = v.filter(x => x > 5), av = nz.length ? nz.reduce((x, y) => x + y, 0) / nz.length : 0;
  if (av) g += `<div class="op-avg" style="top:${yy(av)}px"><span>среднее ${Math.round(av)}</span></div>`;
  const pts = v.map((x, i) => [xx(T[i]), yy(Math.min(x, top))]);
  const line = pts.map((q, i) => (i ? 'L' : 'M') + q[0].toFixed(2) + ' ' + q[1].toFixed(1)).join(' ');
  const sv = `<svg viewBox="0 0 100 ${H}" preserveAspectRatio="none"><path d="M0 ${H} ${line.replace(/^M/, 'L')} L100 ${H}Z" fill="var(--accent)" opacity=".16"/><path d="${line}" fill="none" stroke="var(--accent)" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>`;
  let hv = '';
  if (OP.hx != null) {
    let bi = 0, bd = 1e9; pts.forEach((q, i) => { const d = Math.abs(q[0] - OP.hx * 100); if (d < bd) { bd = d; bi = i; } });
    hv = `<div class="op-hv ${OP.hx > .7 ? 'r' : ''}" style="left:${pts[bi][0]}%"><b>${Math.round(v[bi])} МиБ/с · −${opT((t1 - T[bi]) / 1000)}</b></div>`;
  }
  return `<div class="op-card"><div class="op-sec"><h3>Скорость</h3><span>${Math.round(v[v.length - 1])} МиБ/с</span><span class="op-note">Ниже 55 МиБ/с лента начинает простаивать</span></div><div class="op-cbox">${g}${sv}${hv}</div></div>`;
}

function opFill(ids) {
  const j = S.job; if (!j) return;
  const m = opModel(j);
  if (ids.top) ids.top.innerHTML = opTopHTML(m);
  if (ids.segs) ids.segs.innerHTML = opSegsHTML(m);
  if (ids.chart) ids.chart.innerHTML = opChartHTML();
  const bar = ids.segs && ids.segs.querySelector('.op-bar'); if (bar) bar.style.setProperty('--B', bar.clientWidth + 'px');
  return m;
}

/* Отдельный экран для операций кроме записи (проверка, восстановление, тест) */
RENDER.run = () => {
  const j = S.job, root = $('#v-run');
  if (!j || !OP_KINDS.includes(j.kind)) { root.innerHTML = '<div class="empty-state">Сейчас нет операций. Здесь виден ход записи, проверки и восстановления.</div>'; return; }
  root.innerHTML = `<div class="op-wrap"><div id="op-top"></div><div id="op-banner"></div><div id="op-segs"></div><div id="op-chart"></div><div class="row-actions" id="op-act"></div></div>`;
  OP.jobShown = j.id + j.state; updateOpView();
};
function updateOpView() {
  const j = S.job; if (!j || !OP_KINDS.includes(j.kind)) return;
  if (OP.jobShown !== j.id + j.state) { RENDER.run(); return; }
  const m = opFill({top: $('#op-top'), segs: $('#op-segs'), chart: $('#op-chart')});
  const b = $('#op-banner'), a = $('#op-act');
  if (!b) return;
  const lines = (S.events || []).filter(e => e.t === 'log').slice(-6).map(e => e.line).join('\n');
  b.innerHTML = j.state === 'done' ? `<div class="note ok">${ICON_OK}<div><b>${esc(m.title)}: готово.</b> Затрачено ${opT(m.elapsed)}.</div></div>`
    : j.state === 'failed' ? `<div class="note bad">${ICON_WARN}<div><b>${esc(m.title)}: ошибка.</b> ${esc(j.message || '')}</div></div>`
    : j.state === 'stopped' ? `<div class="note warn">${ICON_WARN}<div><b>Остановлено.</b> ${esc(j.message || '')}</div></div>`
    : j.state === 'needs_tape' ? `<div class="note warn">${ICON_WARN}<div><b>Нужна другая кассета.</b> ${esc(j.message || '')}</div></div>` : '';
  const k = j.kind === 'verify' ? 'tapes' : j.kind === 'restore' ? 'restore' : 'tapes';
  const act = (m.run && j.kind === 'verify' ? `<button class="btn" data-act="cancelJob" id="cancelbtn" ${S.stopAsked === j.id ? 'disabled' : ''}>Остановить после сеанса</button>` : '') + (!m.run ? `<button class="btn primary" data-act="go" data-v="${k}">Назад</button><button class="btn" data-act="go" data-v="log">Открыть журнал</button>` : '');
  if (a.dataset.k !== act) { a.innerHTML = act; a.dataset.k = act; }
  void lines;
}

ACT.opSel = d => { OP.sel = +d.i; if (S.view === 'run') updateOpView(); else if (S.view === 'write') updateRun(); };
document.addEventListener('mousemove', e => {
  const c = e.target.closest && e.target.closest('.op-cbox');
  if (!c) { if (OP.hx != null) { OP.hx = null; } return; }
  const r = c.getBoundingClientRect(); OP.hx = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
});

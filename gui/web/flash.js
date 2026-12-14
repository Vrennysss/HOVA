'use strict';
/* Мастер «Копии каталога»: две флешки A и B как два ключа.
   Отдельный файл, подключается ДО app.js; функции и константы app.js (GET, POST, esc, ic, S, ACT...) берутся в момент вызова. */

const FL = {built: false, st: null, run: null, since: 0, events: [], mode: 'idle', keys: {A: {}, B: {}}, arm: null, cancelled: false, msg: '',
  pollT: null, runT: null, deep: false, prev: {}, history: [], busy: false, gp: undefined};
const FL_SLOTS = ['A', 'B'];
const FL_COUNT_S = 3;      // секунд обратного отсчёта после того, как узнаны обе флешки
const flReduced = () => !!(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches);
const FL_ACT = {};

const FL_ICON = {
  pending: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="5.5" class="c-pend"/></svg>',
  run: '<span class="fl-spin"></span>',
  ok: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" class="c-ring"/><path class="chk" d="m8 12.5 3 3 5-6"/></svg>',
  warn: '<svg viewBox="0 0 24 24"><path class="c-ring" d="M12 3.5 2.5 20h19z"/><path class="chk" d="M12 10v5M12 17.5h.01"/></svg>',
  bad: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" class="c-ring"/><path class="chk" d="m8.5 8.5 7 7m0-7-7 7"/></svg>',
  skip: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" class="c-pend"/><path class="c-pend" d="M8 12h8"/></svg>'
};
const FL_VERDICT = {ok: 'в порядке', warn: 'с замечаниями', bad: 'не пройдена', new: 'ещё не проверялась'};

/* ---------- Каркас: слева сведения и реестр, справа шлюз флешек ---------- */
const FL_FLASH = `<svg viewBox="0 0 64 150" aria-hidden="true"><rect class="plug" x="16" y="0" width="32" height="46" rx="3"/><rect class="pin" x="22" y="10" width="7" height="12"/><rect class="pin" x="35" y="10" width="7" height="12"/><rect class="body" x="6" y="44" width="52" height="102" rx="11"/><rect class="band" x="6" y="100" width="52" height="14"/><circle class="hole" cx="32" cy="130" r="5"/></svg>`;
function flDockHTML(s) {
  return `<div class="fl-dock" id="fld-${s}" data-s="out" data-w=""><div class="port"><i class="led"></i></div><div class="scan"></div><div class="fsvg">${FL_FLASH}</div><div class="who"><b>Ключ ${s}</b><span class="ds" id="fl-ds-${s}"></span></div></div>`;
}
function flBuild() {
  $('#v-flash').innerHTML = `<div class="flgrid"><div class="flmain">
      <div class="cmdbar"><button class="btn" data-act="flRefresh">${ic('refresh')}Обновить</button>
        <label class="check fl-deep" title="Прочитать и сверить хеши всех копий на обеих флешках. Обычная проверка читает только самую новую"><input type="checkbox" id="fl-deep"><span>Полная проверка всех копий<small>дольше; сама включается раз в 90 дней</small></span></label>
        <span class="grow"></span><span class="small muted" id="fl-hint"></span></div>
      <div class="fl-banner" id="fl-banner"></div>
      <div id="fl-report"></div>
      <div id="fl-lower"></div></div>
    <aside class="flgate" id="fl-gate" aria-live="polite">
      <h3>Копии каталога на флешки</h3><p class="sub" id="fl-sub"></p>
      <div class="fl-docks">${flDockHTML('A')}${flDockHTML('B')}</div>
      <div class="fl-bindbox" id="fl-bindbox" hidden></div>
      <div class="fl-arm" id="fl-arm"></div>
      <ul class="fl-gsteps" id="fl-gsteps"></ul>
      <div class="fl-two"><div hidden><h5>Ключ A</h5><ul class="fl-steps" id="fl-steps-A"></ul></div><div hidden><h5>Ключ B</h5><ul class="fl-steps" id="fl-steps-B"></ul></div></div>
      <div class="fl-msg" id="fl-msg"></div>
    </aside></div>`;
  FL.built = true;
  $('#fl-deep').onchange = e => { FL.deep = e.target.checked; };
}

/* ---------- Данные и опрос ---------- */
async function flLoad() {
  try {
    FL.st = await GET('/flash');
    FL.err = null;
  } catch (e) { FL.err = e.message; }
}
function flPollLoop() {
  clearTimeout(FL.pollT);
  if (S.view !== 'flash') { FL.pollT = null; return; }
  (async () => {
    if (FL.mode !== 'run') { await flLoad(); flDetect(); flPatch(); flAutoStart(); }
    FL.pollT = setTimeout(flPollLoop, 1500);
  })();
}
async function flRunLoop() {
  clearTimeout(FL.runT);
  if (S.view !== 'flash') { FL.runT = setTimeout(flRunLoop, 1500); return; }     // вернёмся на экран - продолжим показ
  try {
    const r = await GET('/flash/run?since=' + FL.since);
    if (r.state && r.state !== 'idle') {
      FL.since = r.next || FL.since;
      FL.events.push(...(r.events || []));
      FL.run = r;
      flPatch();
      if (r.state === 'running') { FL.runT = setTimeout(flRunLoop, 450); return; }
      await flRunFinished(r);
      return;
    }
  } catch (e) { /* повторим */ }
  FL.runT = setTimeout(flRunLoop, 900);
}
async function flRunFinished(r) {
  FL.mode = 'done';
  await flLoad();
  try { FL.history = (await GET('/flash/history?limit=10')).runs; } catch (e) { /* не критично */ }
  flPatch();
  if (typeof tick === 'function') tick();
}

/* Определить подключение и извлечение флешек: подключение — это и есть «ключ». */
function flDetect() {
  if (!FL.st) return;
  FL_SLOTS.forEach(s => {
    const v = FL.st.slots[s], now = !!(v && v.bound && v.present && v.volume && v.volume.kind === 'known');
    const was = FL.prev[s];
    if (was !== undefined && now !== was) {
      FL.cancelled = false;
      if (now) { FL.keys[s].justIn = Date.now(); setTimeout(() => { flPatch(); flAutoStart(); }, 1250); }
      else if (FL.arm) flResetKeys('Флешка ключа ' + s + ' извлечена: запуск отменён.');
      else if (FL.mode === 'idle') FL.msg = '';
    }
    FL.prev[s] = now;
  });
}

/* ---------- Подключение = разрешение: отсчёт, отмена, запуск ---------- */
function flSlotState(s) {
  const v = FL.st && FL.st.slots[s];
  if (!v || !v.bound) return 'unbound';
  if (!v.present) return 'absent';
  if (v.volume && v.volume.kind === 'duplicate') return 'bad';
  return FL.keys[s].justIn && Date.now() - FL.keys[s].justIn < 1200 ? 'seen' : 'ok';
}
const flTapeBusy = () => !!(S.st && S.st.job && (S.st.job.state === 'running' || S.st.job.state === 'queued'));
const flBothOk = () => FL_SLOTS.every(s => flSlotState(s) === 'ok');
function flResetKeys(msg) {
  if (FL.arm) clearInterval(FL.arm.t);
  FL.arm = null; FL.cancelled = false; FL.msg = msg || '';
  if (msg) toast(msg);
  flPatch();
}
function flStartCountdown() {
  if (FL.arm || FL.mode !== 'idle' || !flBothOk() || flTapeBusy()) return;
  FL.cancelled = false; FL.msg = '';
  FL.arm = {n: FL_COUNT_S, t: null};
  FL.arm.t = setInterval(() => {
    if (!FL.arm) return;
    FL.arm.n -= 1;
    if (FL.arm.n <= 0) { clearInterval(FL.arm.t); FL.arm = null; flLaunch(); return; }
    flPatch();
  }, flReduced() ? 400 : 1000);
  flPatch();
}
/* Когда на экране мастера обе флешки узнаны, а копии не актуальны, отсчёт начинается сам; отменить его можно до нуля. */
function flAutoStart() {
  if (FL.mode !== 'idle' || FL.arm || FL.cancelled || S.view !== 'flash' || !FL.st) return;
  if ((FL.st.reminder || {}).due) flStartCountdown();
}
async function flLaunch() {
  try {
    const r = await POST('/flash/run', {deep: FL.deep ? true : null, slots: FL_SLOTS});
    FL.run = r; FL.events = r.events || []; FL.since = r.next || 0; FL.mode = 'run'; FL.msg = '';
    store('hova-flash-dismissed', null);
    FL_SLOTS.forEach(s => { const m = $('#fl-steps-' + s); if (m) m.innerHTML = ''; });
    $('#fl-report').innerHTML = '';
    flPatch();
    flRunLoop();
  } catch (e) {
    toast(e.message, 'bad');
    FL.cancelled = true; FL.msg = e.message; flPatch();
  }
}
/* Всплывающее сообщение с кнопкой (подключение флешки на любом экране). */
function flToast(title, text, act) {
  let box = $('#toasts');
  if (!box) { box = document.createElement('div'); box.id = 'toasts'; box.className = 'toasts'; document.body.appendChild(box); }
  const d = document.createElement('div');
  d.className = 'vtoast';
  d.innerHTML = `<b>${esc(title)}</b><small>${esc(text)}</small>${act ? `<div class="a"><button class="btn sm primary" type="button">${esc(act[0])}</button></div>` : ''}`;
  d.onclick = e => { if (e.target.closest('button') && act) act[1](); d.remove(); };
  box.appendChild(d);
  setTimeout(() => d.remove(), 9000);
}

/* ---------- Отрисовка ---------- */
function flPatchSteps(ul, steps) {
  if (!ul) return;
  if (ul.children.length !== steps.length) ul.innerHTML = steps.map(st =>
    `<li class="fst" data-id="${st.id}" data-s="pending"><span class="si">${FL_ICON.pending}</span><div class="sb"><b>${esc(st.title)}</b><span class="sd"></span><i class="sbar"><u style="width:0"></u></i></div></li>`).join('');
  steps.forEach(st => {
    const li = ul.querySelector(`[data-id="${st.id}"]`);
    if (!li) return;
    if (li.dataset.s !== st.status) {
      li.dataset.s = st.status;
      li.querySelector('.si').innerHTML = FL_ICON[st.status] || FL_ICON.pending;
      li.classList.remove('just'); void li.offsetWidth; li.classList.add('just');
    }
    const sd = li.querySelector('.sd');
    if (sd.textContent !== (st.detail || '')) sd.textContent = st.detail || '';
    const w = st.status === 'run' ? st.pct : st.status === 'pending' ? 0 : 100;
    li.querySelector('.sbar u').style.width = w + '%';
  });
}

function flBindHTML() {
  const free = (FL.st.volumes || []).filter(v => v.kind === 'blank' || v.kind === 'foreign' || v.kind === 'retired');
  const slots = FL_SLOTS.filter(s => !FL.st.slots[s].bound);
  if (!free.length) return '';
  if (!slots.length) return `<div class="fl-empty">Подключена ещё одна флешка. Оба ключа заняты: чтобы заменить флешку, выведите прежнюю из эксплуатации.</div>`;
  return free.map(v => `<div class="fl-cand"><div><b>${esc(v.model || v.label || 'Флешка')}</b> <span class="muted">${esc(v.letter)}: · ${fmtBytes(v.total)} · ${esc(v.fs)}</span><br>
    <span class="small ${v.kind === 'foreign' ? 'warn-t' : 'muted'}">${v.kind === 'foreign' ? 'есть данные HOVA от другого каталога' : v.kind === 'retired' ? 'уже была в реестре, выведена из эксплуатации' : 'новая, без данных HOVA'}</span></div>
    <div class="fl-cbtn">${slots.map(s => `<button class="btn sm primary" data-act="flBind" data-slot="${s}" data-root="${esc(v.root)}" data-kind="${v.kind}" data-name="${esc((v.model || v.label || '') + ' ' + v.letter + ':')}">${v.kind === 'retired' ? 'Вернуть как ' : 'Ключ '}${s}</button>`).join('')}</div></div>`).join('');
}

function flPatch() {
  if (!FL.built || !FL.st) return;
  const st = FL.st, run = FL.run, running = FL.mode === 'run', done = FL.mode === 'done', rem = st.reminder || {};
  const states = {};
  FL_SLOTS.forEach(s => {
    const v = st.slots[s], ks = states[s] = flSlotState(s), sv = run && run.slots && run.slots[s] ? run.slots[s] : null;
    const inRun = running && !!sv, inDone = done && !!sv, dock = $('#fld-' + s);
    dock.dataset.s = ks === 'seen' ? 'seen' : (ks === 'ok' || inRun || inDone) ? 'ok' : 'out';
    dock.dataset.w = inRun ? 'work' : inDone ? (sv.verdict || '') : (ks === 'bad' ? 'bad' : '');
    $('#fl-ds-' + s).textContent = ks === 'unbound' ? 'Не привязан' : ks === 'absent' ? 'Подключите флешку' : ks === 'bad' ? 'Две флешки с одним ID' : ks === 'seen' ? 'Распознаю…' :
      ((v.volume.model || v.volume.label || 'Флешка') + ' · ' + v.volume.letter + ':');
    const ul = $('#fl-steps-' + s), box = ul.parentElement;
    box.hidden = !(inRun || inDone);
    if (sv) flPatchSteps(ul, sv.steps);
  });
  const n = FL_SLOTS.filter(s => states[s] === 'ok').length, seen = FL_SLOTS.filter(s => states[s] === 'seen').length, bothBound = FL_SLOTS.every(s => st.slots[s].bound);
  /* подпись под заголовком */
  $('#fl-sub').textContent = running ? 'Не вынимайте флешки до сообщения «можно извлекать».' : done ? 'Копии записаны, прочитаны обратно и сверены.' :
    FL.arm ? 'Обе флешки узнаны. Копирование начнётся автоматически: до старта можно отменить.' :
    !bothBound ? 'Привяжите две флешки как ключи A и B: это делается один раз.' :
    n === 2 ? (rem.due ? 'Обе флешки узнаны.' : 'Обе флешки узнаны. Копии актуальны.') : 'Подключите обе флешки: программа узнает их сама и начнёт копирование.';
  /* привязка новых флешек */
  const bb = $('#fl-bindbox'), bh = (running || done) ? '' : flBindHTML();
  bb.hidden = !bh; if (bb.dataset.h !== bh) { bb.dataset.h = bh; bb.innerHTML = bh; }
  /* центральная панель */
  const arm = $('#fl-arm'); let ah = '';
  if (running && run) {
    const lab = {prep: 'Подготовка каталога', slots: 'Запись и проверка', cross: 'Сверка ключей', done: 'Завершение'}[run.phase] || 'Работа';
    ah = `<div class="st">${lab}</div><div class="fl-pbar"><i style="width:${run.percent}%"></i></div><div class="pc">${Math.round(run.percent)}% · обе флешки параллельно</div><div class="acts"><button class="btn sm danger" data-act="flCancel">Остановить</button></div>`;
  } else if (done && run) {
    const cls = run.report ? run.report.overall : run.state === 'cancelled' ? 'warn' : 'bad';
    ah = `<div class="done-mark ${cls}">${cls === 'ok' ? '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>' : cls === 'warn' ? '!' : '✕'}</div>
      <div class="st">${run.state === 'cancelled' ? 'Остановлено' : cls === 'ok' ? 'Копии обновлены' : cls === 'warn' ? 'Готово с замечаниями' : 'Есть ошибки'}</div><div class="pc">${cls === 'bad' ? 'Надёжной копии нет на всех ключах.' : 'Флешки можно извлекать.'}</div><div class="acts"><button class="btn sm" data-act="flCloseReport">Закрыть отчёт</button></div>`;
  } else if (FL.arm) {
    ah = `<div class="big pop" data-n="${FL.arm.n}">${FL.arm.n}</div><div class="pc">старт копирования</div><div class="acts"><button class="btn sm" data-act="flAbortArm">Отмена</button></div>`;
  } else if (!bothBound) ah = `<div class="st">Нужны два ключа</div><div class="pc">Привяжите флешки A и B</div>`;
  else if (n < 2) ah = `<div class="st">${seen ? 'Распознаю флешку…' : n === 0 ? 'Ждём флешки' : 'Ждём вторую флешку'}</div><div class="pc">Узнано ${n} из 2</div>`;
  else if (flTapeBusy()) ah = `<div class="st">Идёт операция с лентой</div><div class="pc">Копирование начнётся после неё</div>`;
  else if (rem.due) ah = `<div class="st">${FL.cancelled ? 'Запуск отменён' : 'Всё готово'}</div><div class="acts"><button class="btn primary" data-act="flGo">Запустить</button></div>`;
  else ah = `<div class="st">Копии актуальны</div><div class="pc">Каталог не менялся с последней копии.</div><div class="acts"><button class="btn sm" data-act="flGo">Проверить всё равно</button></div>`;
  if (arm.dataset.h !== ah) { arm.dataset.h = ah; arm.innerHTML = ah; }
  $('#fl-msg').textContent = FL.msg || '';
  flPatchSteps($('#fl-gsteps'), (run && run.global && (running || done)) ? run.global : []);
  $('#fl-gsteps').hidden = !(running || done);
  /* баннер напоминания */
  const ban = $('#fl-banner');
  if (running) ban.innerHTML = `<div class="note"><span>${ic('info')}</span><div><b>Идёт работа мастера.</b> Не вынимайте флешки до сообщения «можно извлекать». Операции с лентой на это время недоступны.</div></div>`;
  else if (done) ban.innerHTML = '';
  else if (rem.due) ban.innerHTML = `<div class="note ${rem.level === 'bad' ? 'bad' : rem.level === 'warn' ? 'warn' : ''}"><span>${rem.level === 'info' ? ic('info') : ICON_WARN}</span><div><b>${rem.level === 'bad' ? 'Нужно внимание.' : 'Копии каталога не актуальны.'}</b> ${rem.reasons.map(r => esc(r.text)).join(' ')}</div></div>`;
  else ban.innerHTML = `<div class="note ok"><span>${ICON_OK}</span><div><b>Копии актуальны.</b> Последняя запись архива уже отражена на обеих флешках.</div></div>`;
  $('#fl-hint').textContent = running ? '' : `Установщик HOVA: ${st.installer && st.installer.version ? st.installer.version : 'не найден'}${st.installer && st.installer.version && st.installer.version !== st.installer.program ? ' (программа ' + st.installer.program + ')' : ''}`;
  $('#fl-deep').disabled = running;
  /* отчёт и нижняя часть */
  const rep = $('#fl-report');
  if (done && run) { const h = flReportHTML(run); if (rep.dataset.h !== h) { rep.dataset.h = h; rep.innerHTML = h; } }
  else if (!done && rep.innerHTML) { rep.innerHTML = ''; rep.dataset.h = ''; }
  flLower();
}

function flLower() {
  const el = $('#fl-lower'), st = FL.st;
  if (FL.mode === 'run') { el.innerHTML = ''; return; }
  const copies = FL_SLOTS.map(s => {
    const v = st.slots[s];
    if (!v.bound) return '';
    const rows = (v.copies || []).map(c => `<tr><td>${esc(c.name)}</td><td class="r">${fmtBytes(c.size)}</td><td>${c.created_at ? fmtDate(c.created_at) : '—'}</td>
      <td>${c.verified_ok === 1 ? '<span class="chip ok">прочитана</span>' : c.verified_ok === 0 ? '<span class="chip bad">испорчена</span>' : '<span class="chip">не проверена</span>'} <span class="muted small">${c.verified_at ? fmtDate(c.verified_at) : ''}</span></td></tr>`).join('');
    return `<div class="fl-card"><header><b>Ключ ${s}</b><span class="muted small">${esc(v.model || v.label || '')}</span><span class="grow"></span>
      ${v.present ? `<button class="btn sm" data-act="flEject" data-slot="${s}">Безопасно извлечь</button><button class="btn sm" data-act="flSurface" data-slot="${s}">Полный тест поверхности…</button>` : ''}
      <button class="btn sm" data-act="flDrive" data-guid="${v.guid}">Сведения</button><button class="btn sm danger" data-act="flUnbind" data-slot="${s}">Вывести из эксплуатации</button></header>
      ${rows ? `<table><thead><tr><th>Файл</th><th class="r">Размер</th><th>Записан</th><th>Проверка</th></tr></thead><tbody>${rows}</tbody></table>` : '<div class="fl-empty">Копий на этой флешке ещё нет.</div>'}</div>`;
  }).join('');
  const hist = (FL.history || []).map(r => {
    const rep = r.report || {}, sl = rep.slots || {};
    return `<tr><td class="nowrap">${fmtDate(r.finished || r.started)}</td><td>${r.mode === 'surface' ? 'Тест поверхности' : rep.deep ? 'Полная проверка' : 'Быстрая проверка'}</td>
      <td>${Object.keys(sl).map(k => `<span class="chip ${sl[k].verdict}">${k}</span>`).join(' ')}</td><td class="r"><span class="chip ${r.ok ? 'ok' : 'bad'}">${r.ok ? 'готово' : 'сбой'}</span></td></tr>`;
  }).join('');
  const h = `<div class="sec"><header><h3>Реестр флешек</h3><span class="muted small">все флешки, когда-либо привязанные к каталогу</span></header>${flRegistryHTML()}</div>
    <div class="sec"><header><h3>Что лежит на флешках</h3></header><div class="fl-cards">${copies || '<div class="fl-empty">Привяжите флешки, чтобы увидеть копии.</div>'}</div></div>
    <div class="sec"><header><h3>История запусков</h3></header>${hist ? `<table><thead><tr><th>Когда</th><th>Что</th><th>Ключи</th><th class="r">Итог</th></tr></thead><tbody>${hist}</tbody></table>` : '<div class="fl-empty">Запусков ещё не было.</div>'}</div>`;
  if (el.dataset.h !== h) { el.dataset.h = h; el.innerHTML = h; }
}

/* ---------- Реестр флешек ---------- */
function flSpark(tr, key, w = 110, h = 26) {
  const v = (tr || []).map(p => p[key]).filter(x => x != null);
  if (v.length < 2) return `<span class="muted small">${v.length ? Math.round(v[0]) + ' МиБ/с' : '—'}</span>`;
  const mx = Math.max(...v), mn = Math.min(...v), span = mx - mn || 1;
  const pts = v.map((y, i) => [2 + i * (w - 4) / (v.length - 1), h - 3 - (y - mn) * (h - 6) / span]);
  const last = pts[pts.length - 1], prev = v.slice(0, -1).sort((a, b) => a - b), med = prev[Math.floor(prev.length / 2)];
  const drop = med && v[v.length - 1] < med * 0.5;
  return `<svg class="fl-spark ${drop ? 'drop' : ''}" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}"><polyline points="${pts.map(p => p.map(n => n.toFixed(1)).join(',')).join(' ')}"/><circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="2.6"/></svg>`;
}
const flSlotName = r => r.slot ? `<b class="fl-key">${r.slot}</b>` : `<span class="muted">${r.last_slot ? 'был ' + r.last_slot : '—'}</span>`;
function flRegistryHTML() {
  const reg = (FL.st && FL.st.registry) || [];
  if (!reg.length) return '<div class="fl-empty">Флешек в реестре ещё нет: привяжите ключи A и B.</div>';
  const rows = reg.map(r => {
    const retired = r.status === 'retired', stCls = {ok: 'ok', warn: 'warn', bad: 'bad'}[r.status] || '';
    const st = retired ? '<span class="chip">выведена</span>' : `<span class="chip ${stCls}">${FL_VERDICT[r.status] || r.status}</span>`;
    return `<tr class="${retired ? 'fl-retired' : ''}" data-act="flDrive" data-guid="${r.guid}" tabindex="0">
      <td>${flSlotName(r)}</td>
      <td><b>${esc(r.model || r.label || '—')}</b><br><span class="muted small">${esc(r.label || '')}${r.present ? ' · сейчас ' + esc(r.letter) + ':' : ''}</span></td>
      <td class="mono small">${esc(r.volume_serial || '—')}${r.hw_serial ? '<br><span class="muted">' + esc(r.hw_serial) + '</span>' : ''}</td>
      <td>${fmtBytes(r.capacity)}<br><span class="muted small">${esc(r.fs || '')}</span></td>
      <td class="nowrap">${fmtDate(r.bound_at).slice(0, 10)}<br><span class="muted small">${r.age_days != null ? Math.floor(r.age_days) + ' дн.' : ''}</span></td>
      <td class="nowrap">${r.last_ok ? fmtDate(r.last_ok) : '—'}</td>
      <td class="r">${r.writes || 0} / <span class="${(r.fails || 0) ? 'bad-t' : ''}">${r.fails || 0}</span></td>
      <td>${flSpark(r.trend, 'read')}</td>
      <td>${r.location ? esc(r.location) : '<span class="muted">—</span>'}</td>
      <td>${st}</td></tr>`;
  }).join('');
  return `<div class="fl-regwrap"><table class="fl-reg"><thead><tr><th>Ключ</th><th>Флешка</th><th>Серийник</th><th>Объём</th><th>Привязана</th><th>Последняя копия</th><th class="r" title="записей / сбоев">Зап. / сбоев</th><th title="скорость чтения по запускам">Чтение</th><th>Где лежит</th><th>Статус</th></tr></thead><tbody>${rows}</tbody></table></div>
    <div class="small muted">Нажмите строку: сведения, график скорости, журнал событий, место хранения и заметка.</div>`;
}
function flChart(tr) {
  const pts = (tr || []).filter(p => p.read != null);
  if (pts.length < 2) return '<div class="fl-empty">График появится после двух запусков мастера.</div>';
  const W = 460, H = 120, vals = pts.flatMap(p => [p.read, p.write || 0]), mx = Math.max(...vals) * 1.1 || 1;
  const x = i => 30 + i * (W - 40) / (pts.length - 1), y = v => H - 18 - v * (H - 32) / mx;
  const line = key => pts.map((p, i) => p[key] != null ? `${x(i).toFixed(1)},${y(p[key]).toFixed(1)}` : null).filter(Boolean).join(' ');
  const dots = pts.map((p, i) => `<circle cx="${x(i).toFixed(1)}" cy="${y(p.read).toFixed(1)}" r="3.4" class="lv-${p.level || 'ok'}"/>`).join('');
  return `<svg class="fl-chart" viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Скорость чтения и записи по запускам">
    <line x1="30" y1="${H - 18}" x2="${W - 8}" y2="${H - 18}" class="ax"/><line x1="30" y1="6" x2="30" y2="${H - 18}" class="ax"/>
    <text x="2" y="14" class="ay">${Math.round(mx)}</text><text x="8" y="${H - 20}" class="ay">0</text>
    <polyline class="lw" points="${line('write')}"/><polyline class="lr" points="${line('read')}"/>${dots}
    <text x="34" y="${H - 4}" class="ay">${fmtDate(pts[0].ts).slice(0, 10)}</text><text x="${W - 8}" y="${H - 4}" class="ay" text-anchor="end">${fmtDate(pts[pts.length - 1].ts).slice(0, 10)}</text></svg>
    <div class="small muted"><span class="lg lr"></span> чтение, МиБ/с &nbsp; <span class="lg lw"></span> запись, МиБ/с (точки: цвет — итог запуска)</div>`;
}
/* Закрыть открытое окно и дать его событию close отработать, иначе оно погасит следующее окно. */
function flCloseDlg() {
  const d = $('#dlg');
  if (!d.open) return Promise.resolve();
  return new Promise(res => { const prev = d.onclose; d.onclose = () => { if (prev) prev.call(d); res(); }; d.close(); });   // ждём событие close: иначе оно погасит следующее окно
}
async function flDriveDialog(guid) {
  let d;
  try { d = await GET('/flash/drive/' + guid); } catch (e) { toast(e.message, 'bad'); return; }
  const retired = d.status === 'retired';
  const ev = d.events.map(e => `<li class="lv-${e.level}"><span class="muted small nowrap">${fmtDate(e.ts)}</span> <span>${esc(e.text)}${e.read_mibs ? ` <span class="muted">· чтение ${Math.round(e.read_mibs)}${e.write_mibs ? ', запись ' + Math.round(e.write_mibs) : ''} МиБ/с</span>` : ''}</span></li>`).join('');
  const html = `<div class="fl-form">
    <dl class="fl-dl"><dt>Серийник тома</dt><dd class="mono">${esc(d.volume_serial || '—')}</dd><dt>Серийник устройства</dt><dd class="mono">${esc(d.hw_serial || '—')}</dd>
    <dt>Идентификатор HOVA</dt><dd class="mono small">${esc(d.guid)}</dd><dt>Объём, ФС</dt><dd>${fmtBytes(d.capacity)} · ${esc(d.fs || '—')}</dd>
    <dt>Привязана</dt><dd>${fmtDate(d.bound_at)} (${Math.floor(d.age_days || 0)} дн.)${d.slot ? ' · ключ ' + d.slot : retired ? ' · выведена ' + fmtDate(d.retired_at) + (d.retired_reason ? ': ' + esc(d.retired_reason) : '') : ''}</dd>
    <dt>Износ</dt><dd>записей ${d.writes || 0}, сбоев ${d.fails || 0}, файлов на флешке ${d.copies_count}${d.bad_copies ? ', испорченных ' + d.bad_copies : ''}</dd>
    <dt>Тест поверхности</dt><dd>${d.last_surface ? fmtDate(d.last_surface) : 'не делали'}</dd><dt>Полная проверка</dt><dd>${d.last_deep ? fmtDate(d.last_deep) : 'не делали'}</dd></dl>
    ${flChart(d.trend)}
    <label class="field"><span class="small muted">Где лежит</span><input type="text" name="location" value="${esc(d.location || '')}" placeholder="например: сейф, 2 полка" maxlength="200"></label>
    <label class="field"><span class="small muted">Куплена</span><input type="text" name="bought" value="${esc(d.bought || '')}" placeholder="дата или магазин" maxlength="200"></label>
    <label class="field"><span class="small muted">Заметка</span><textarea name="notes" rows="2" maxlength="500">${esc(d.notes || '')}</textarea></label>
    <h4>Журнал</h4><ul class="fl-events">${ev || '<li class="muted">Событий нет</li>'}</ul>
    <div class="fl-dact">${retired ? `<button type="button" class="btn sm danger" data-act="flDriveDel" data-guid="${d.guid}">Удалить из реестра</button>` : d.slot ? `<button type="button" class="btn sm danger" data-act="flUnbind" data-slot="${d.slot}">Вывести из эксплуатации</button>` : ''}</div></div>`;
  const out = await modal({wide: true, title: 'Флешка: ' + (d.model || d.label || d.guid.slice(0, 8)), html, ok: 'Сохранить', cancel: 'Закрыть'});
  if (!out) return;
  try { await PUT('/flash/drive/' + guid, {location: out.location, bought: out.bought, notes: out.notes}); await flLoad(); flPatch(); toast('Сведения о флешке сохранены'); } catch (e) { toast(e.message, 'bad'); }
}

/* ---------- Отчёт ---------- */
function flReportText(run) {
  const r = run.report || {}, L = [];
  L.push('HOVA: копии каталога на флешки');
  L.push('Когда: ' + fmtDate(run.finished || run.started) + ' · ' + (r.deep ? 'полная проверка' : 'быстрая проверка') + ' · версия программы ' + (r.program || ''));
  L.push('Итог: ' + ({ok: 'всё в порядке', warn: 'есть замечания', bad: 'есть ошибки'}[r.overall] || run.state));
  if (r.catalog_sha256) L.push('Каталог: ' + fmtBytes(r.catalog_size) + ', ревизия ' + r.rev + ', SHA-256 ' + r.catalog_sha256);
  if (r.counts) L.push('Записей: кассет ' + r.counts.tapes + ', сеансов ' + r.counts.sessions + ', файлов (макс. id) ' + r.counts.files + '; строк в таблице ' + r.csv_rows);
  FL_SLOTS.forEach(s => {
    const x = (r.slots || {})[s];
    if (!x) return;
    L.push('');
    L.push('Ключ ' + s + ' - ' + (FL_VERDICT[x.verdict] || x.verdict) + ' · ' + (x.model || x.label || '') + ' ' + (x.letter || '') + ': · ' + fmtBytes(x.total) + ', свободно ' + fmtBytes(x.free));
    if (x.copy_name) L.push('  копия: ' + x.copy_name + ' (' + fmtBytes(x.size) + ')' + (x.wrote ? ', записана' : ', уже была актуальна'));
    if (x.sha256) L.push('  SHA-256: ' + x.sha256);
    L.push('  скорость: запись ' + (x.write_mibs ? Math.round(x.write_mibs) + ' МиБ/с' : '—') + ', чтение ' + (x.read_mibs ? Math.round(x.read_mibs) + ' МиБ/с' : '—') + '; копий на флешке: ' + (x.copies || 0) + '; установщик: ' + (x.installer_version || 'нет'));
    (x.warnings || []).forEach(w => L.push('  ! ' + w));
  });
  return L.join('\r\n');
}
function flReportHTML(run) {
  if (run.mode === 'surface') {
    const x = ((run.report || {}).slots || {})[Object.keys(run.slots)[0]] || {};
    return `<div class="fl-rep"><h3>Тест поверхности: ${run.state === 'done' ? 'пройден' : 'не пройден'}</h3><p class="muted">Проверено ${fmtBytes(x.bytes)} · запись ${Math.round(x.write_mibs || 0)} МиБ/с · чтение ${Math.round(x.read_mibs || 0)} МиБ/с${(x.errors || []).length ? ' · расхождений: ' + x.errors.length : ''}.</p>
      <div class="acts"><button class="btn" data-act="flCloseReport">Закрыть</button></div></div>`;
  }
  const r = run.report;
  if (!r) return `<div class="fl-rep"><h3>${run.state === 'cancelled' ? 'Остановлено' : 'Мастер не выполнен'}</h3><p class="muted">${esc(run.message || 'Готовые копии на флешках не пострадали.')}</p><div class="acts"><button class="btn" data-act="flCloseReport">Закрыть отчёт</button></div></div>`;
  const head = {ok: 'Готово: копии каталога обновлены и проверены', warn: 'Готово с замечаниями', bad: 'Надёжной копии нет на всех ключах'}[r.overall];
  const cols = FL_SLOTS.filter(s => r.slots[s]).map(s => {
    const x = r.slots[s];
    return `<div class="fl-repcol"><h4>Ключ ${s} <span class="chip ${x.verdict}">${FL_VERDICT[x.verdict]}</span></h4>
      <dl><dt>Флешка</dt><dd>${esc(x.model || x.label || '—')} ${esc(x.letter || '')}:</dd>
      <dt>Копия</dt><dd>${esc(x.copy_name || '—')}<br><span class="muted small">${fmtBytes(x.size)} · ${x.wrote ? 'записана' : 'уже была актуальна'}</span></dd>
      <dt>SHA-256</dt><dd class="mono">${x.sha256 ? esc(x.sha256.slice(0, 16)) + '…' : '—'} ${x.sha256 ? `<button class="link" data-act="flCopyHash" data-h="${x.sha256}">копировать</button>` : ''}</dd>
      <dt>Скорость</dt><dd>запись ${x.write_mibs ? Math.round(x.write_mibs) : '—'} · чтение ${x.read_mibs ? Math.round(x.read_mibs) : '—'} МиБ/с</dd>
      <dt>Копий на флешке</dt><dd>${x.copies || 0}</dd>
      <dt>Установщик</dt><dd>${esc(x.installer_version || 'не записан')}</dd>
      <dt>Свободно</dt><dd>${fmtBytes(x.free)} из ${fmtBytes(x.total)}</dd></dl>
      ${(x.warnings || []).length ? `<ul class="fl-warns">${x.warnings.map(w => `<li>${esc(w)}</li>`).join('')}</ul>` : ''}
      <button class="btn sm" data-act="flEject" data-slot="${s}">Безопасно извлечь ${s}</button></div>`;
  }).join('');
  return `<div class="fl-rep ${r.overall}"><h3>${head}</h3>
    <p class="muted">Каталог ${fmtBytes(r.catalog_size)} · ревизия ${esc(r.rev.slice(0, 8))} · таблица файлов ${nf.format(r.csv_rows)} строк · ${r.deep ? 'полная' : 'быстрая'} проверка · установщик ${esc(r.installer || 'не найден')}</p>
    <div class="fl-repcols">${cols}</div>
    <div class="acts"><button class="btn" data-act="flCopyReport">${ic('copy')}Скопировать отчёт</button><button class="btn" data-act="flSaveReport">${ic('download')}Скачать отчёт</button><button class="btn primary" data-act="flCloseReport">Готово</button></div></div>`;
}

/* ---------- Действия ---------- */
Object.assign(FL_ACT, {
  flRefresh: async () => { await flLoad(); flDetect(); flPatch(); toast('Список флешек обновлён'); },
  flAbortArm: () => { if (FL.arm) clearInterval(FL.arm.t); FL.arm = null; FL.cancelled = true; FL.msg = 'Запуск отменён. Нажмите «Запустить», чтобы продолжить.'; flPatch(); },
  flGo: () => { FL.cancelled = false; flStartCountdown(); },
  flCancel: async () => { try { await POST('/flash/cancel'); } catch (e) { toast(e.message, 'bad'); } },
  flCloseReport: () => { if (FL.run) store('hova-flash-dismissed', FL.run.id); FL.mode = 'idle'; FL.run = null; flResetKeys(); flLoad().then(flPatch); },
  flCopyReport: () => { navigator.clipboard.writeText(flReportText(FL.run)).then(() => toast('Отчёт скопирован'), () => toast('Не удалось скопировать', 'bad')); },
  flSaveReport: () => download('hova-flash-report.txt', flReportText(FL.run)),
  flCopyHash: d => { navigator.clipboard.writeText(d.h).then(() => toast('SHA-256 скопирован')); },
  flBind: async d => {
    const foreign = d.kind === 'foreign', retired = d.kind === 'retired';
    const ok = await modal({title: (retired ? 'Вернуть в строй как ключ ' : 'Назначить флешку ключом ') + d.slot,
      html: retired ? `<p class="muted">${esc(d.name)} уже была в реестре и была выведена из эксплуатации. Она вернётся в строй со всей историей (события, скорости, заметки).</p>` : `<p class="muted">${esc(d.name)}. На флешке будет создана папка <b>HOVA-catalog</b> с файлом-меткой. Остальные файлы не затрагиваются, форматирование не выполняется.</p>${foreign ? '<p class="note warn" style="margin-top:10px"><span>' + ICON_WARN + '</span><span>На этой флешке уже есть метка HOVA от другого каталога. Принимайте её, только если это ваша флешка (например, после переустановки).</span></p>' : ''}`,
      ok: retired ? 'Вернуть как ' + d.slot : 'Назначить ключом ' + d.slot});
    if (!ok) return;
    const send = async extra => POST('/flash/bind', Object.assign({root: d.root, slot: d.slot, adopt: foreign}, extra || {}));
    try { FL.st = await send(); }
    catch (e) {
      if (/подтвердите замену/.test(e.message) && await confirmDlg('Заменить флешку?', 'Ключ ' + d.slot + ' уже занят другой флешкой. Её привязка будет снята (файлы на ней останутся).', 'Заменить', true)) FL.st = await send({replace: true});
      else { toast(e.message, 'bad'); return; }
    }
    toast('Ключ ' + d.slot + ' привязан'); FL.cancelled = true; FL.msg = 'Флешка привязана. Когда обе флешки будут готовы, нажмите «Запустить».'; flDetect(); flPatch(); if (typeof tick === 'function') tick();
  },
  flUnbind: async d => {
    await flCloseDlg();
    const out = await modal({title: 'Вывести ключ ' + d.slot + ' из эксплуатации?',
      html: `<p class="muted">Файлы на флешке останутся, а в реестре сохранятся её история, скорости и заметка. Ключ ${d.slot} освободится для другой флешки; эту же флешку можно потом вернуть в строй.</p><label class="field"><span class="small muted">Причина (необязательно)</span><input type="text" name="reason" placeholder="например: сбои проверки, потеряна, заменена на новую" maxlength="200"></label>`,
      ok: 'Вывести', danger: true});
    if (!out) return;
    try { FL.st = await POST('/flash/unbind', {slot: d.slot, reason: out.reason || ''}); flResetKeys(); flPatch(); toast('Ключ ' + d.slot + ': флешка выведена из эксплуатации'); } catch (e) { toast(e.message, 'bad'); }
  },
  flDrive: d => flDriveDialog(d.guid),
  flDriveDel: async d => {
    await flCloseDlg();
    if (!await confirmDlg('Удалить флешку из реестра?', 'Будут удалены её история и записи о файлах на ней. Сами файлы на флешке не затрагиваются. Это нельзя отменить.', 'Удалить', true)) return;
    try { FL.st = await api('DELETE', '/flash/drive/' + d.guid); flPatch(); toast('Флешка удалена из реестра'); } catch (e) { toast(e.message, 'bad'); }
  },
  flEject: async d => {
    try { const r = await POST('/flash/eject', {slot: d.slot}); toast(r.text, r.ok ? undefined : 'bad'); } catch (e) { toast(e.message, 'bad'); }
  },
  flSurface: async d => {
    const v = FL.st.slots[d.slot], free = v.volume ? v.volume.free : 0;
    if (!await confirmDlg('Полный тест поверхности: ключ ' + d.slot, 'На флешку будет записано около ' + fmtBytes(Math.max(0, free - 64 * MIB)) + ' случайных данных, затем всё прочитано обратно и сверено, тестовые файлы удалятся. Так находят флешки с завышенной ёмкостью и сбойной памятью. Займёт от 10 минут до часа. Ваши файлы и копии каталога не затрагиваются.', 'Начать тест')) return;
    try {
      const r = await POST('/flash/surface', {slot: d.slot});
      FL.run = r; FL.events = r.events || []; FL.since = r.next || 0; FL.mode = 'run';
      FL_SLOTS.forEach(s => { const m = $('#fl-steps-' + s); if (m) m.innerHTML = ''; });
      flPatch(); flRunLoop();
    } catch (e) { toast(e.message, 'bad'); }
  }
});

document.addEventListener('keydown', e => {
  const tr = e.target.closest && e.target.closest('tr[data-act=flDrive]');
  if (tr && e.target === tr && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); tr.click(); }
});

/* ---------- Подключение к app.js ---------- */
function flRender() {
  const root = $('#v-flash');
  if (!FL.built || !root.firstElementChild) FL.built = false;
  if (!FL.built) flBuild();
  (async () => {
    await flLoad();
    if (FL.err && !FL.st) { root.innerHTML = `<div class="empty-state">${esc(FL.err)}</div>`; FL.built = false; return; }
    try { FL.history = (await GET('/flash/history?limit=10')).runs; } catch (e) { /* не критично */ }
    /* вернулись на экран во время/после запуска */
    const r = FL.st.run;
    if (r && r.state === 'running' && FL.mode !== 'run') { FL.run = r; FL.events = []; FL.since = 0; FL.mode = 'run'; flRunLoop(); }
    else if (r && r.state !== 'running' && r.state !== 'idle' && FL.mode === 'idle' && store('hova-flash-dismissed') !== r.id) { FL.run = r; FL.mode = 'done'; }
    flDetect(); flPatch(); flPollLoop();
  })();
}

/* Напоминание на «Фонде» и значок в меню. */
function flAttention() {
  const f = S.st && S.st.flash;
  if (!f || !f.due) return [];
  return [{lv: f.level === 'info' ? 'info' : f.level === 'bad' ? 'bad' : 'warn', title: f.level === 'info' ? 'Копии каталога на флешки не настроены.' : 'Нужна копия каталога на флешки.',
    text: f.reasons.map(r => r.text).join(' '), btn: ['Мастер копий', 'go', {v: 'flash'}]}];
}
function flOnTick() {
  const f = S.st && S.st.flash, b = document.querySelector('#nav button[data-v="flash"] .badge');
  if (b) { const on = !!(f && f.due && f.level !== 'info'); b.hidden = !on; b.textContent = on ? '!' : ''; }
  const pr = f && f.present;
  if (!pr) return;
  const nA = !!pr.A, nB = !!pr.B;
  const ia = $('#sb-ua'), ib = $('#sb-ub');
  if (ia) { ia.className = nA ? 'on' : pr.new ? 'new' : ''; ib.className = nB ? 'on' : (pr.new && nA) ? 'new' : ''; }
  const tx = $('#sb-usbtxt');
  if (tx) tx.textContent = f.running ? 'Копирование на флешки…' : nA && nB ? 'Обе флешки подключены' : nA || nB ? 'Подключена 1 из 2 флешек' : pr.new ? 'Новая флешка: привяжите её' : 'Флешки не подключены';
  /* появление флешки: всплывающее сообщение на любом экране, кроме самого мастера */
  const was = FL.gp;
  FL.gp = {A: nA, B: nB, new: pr.new};
  if (!was || S.view === 'flash') return;
  const ml = x => (pr[x].model || 'флешка') + ' ' + pr[x].letter + ':';
  if (nA && nB && !(was.A && was.B) && f.due) flToast('Обе флешки подключены', 'Каталог не актуален. Откройте мастер: копирование начнётся после отсчёта, его можно отменить.', ['Открыть мастер', () => go('flash')]);
  else if (nA && !was.A) flToast('Подключена флешка · ключ A', ml('A'), ['Открыть мастер', () => go('flash')]);
  else if (nB && !was.B) flToast('Подключена флешка · ключ B', ml('B'), ['Открыть мастер', () => go('flash')]);
  else if (pr.new > (was.new || 0)) flToast('Подключена новая флешка', 'Её можно привязать как ключ A или B в разделе «Копии каталога».', ['Открыть', () => go('flash')]);
}
function flSettingsValues() {
  const g = id => document.getElementById(id);
  if (!g('set-fkeep')) return {};
  return {flash_remind: g('set-fremind').checked, flash_keep: Math.max(2, +g('set-fkeep').value || 5), flash_stale_days: Math.max(0, +g('set-fstale').value || 0),
    flash_deep_days: Math.max(0, +g('set-fdeep').value || 0), flash_installer: g('set-finst').value.trim(), flash_csv: g('set-fcsv').checked};
}
function flSettingsHTML(s) {
  return `<h4>Копии каталога на флешки</h4>
      <div class="row"><div class="cap">Мастер «Копии каталога»<small>Две флешки (ключи A и B) хранят копию каталога, таблицу файлов и установщик HOVA. Раздел «Копии каталога» в меню</small></div><div class="val"><button class="btn" data-act="go" data-v="flash">Открыть мастер</button></div></div>
      <div class="row"><div class="cap">Напоминать<small>После записи на ленту и когда флешки давно не подключали</small></div><div class="val"><label class="check"><input type="checkbox" id="set-fremind" ${s.flash_remind ? 'checked' : ''}><span>Показывать напоминание на «Фонде»</span></label></div></div>
      <div class="row"><div class="cap">Копий на каждой флешке<small>Старые копии удаляются только после проверки новой. От 2 до 30</small></div><div class="val"><input type="number" id="set-fkeep" min="2" max="30" value="${s.flash_keep}" style="width:90px"></div></div>
      <div class="row"><div class="cap">Не подключали дольше<small>Данные во флеш-памяти без питания со временем портятся. 0 — не напоминать</small></div><div class="val"><input type="number" id="set-fstale" min="0" value="${s.flash_stale_days}" style="width:90px"> дн.</div></div>
      <div class="row"><div class="cap">Полная проверка всех копий<small>Раз в сколько дней мастер сам читает и сверяет все копии, а не только новейшую. 0 — только по галке</small></div><div class="val"><input type="number" id="set-fdeep" min="0" value="${s.flash_deep_days}" style="width:90px"> дн.</div></div>
      <div class="row"><div class="cap">Установщик HOVA<small>Файл HOVA-Setup-X.Y.Z.exe или папка с ним. Пусто — искать в папке данных (туда его кладёт установщик) и в dist\\installer</small></div><div class="val"><input type="text" id="set-finst" value="${esc(s.flash_installer || '')}" placeholder="автоматически" style="width:100%;max-width:520px"></div></div>
      <div class="row"><div class="cap">Таблица файлов<small>files.csv.gz открывается в Excel и DuckDB без HOVA</small></div><div class="val"><label class="check"><input type="checkbox" id="set-fcsv" ${s.flash_csv ? 'checked' : ''}><span>Класть на флешку</span></label></div></div>`;
}

'use strict';
/* HOVA: интерфейс поверх локального API (tapebk/server.py). Без сборки и зависимостей. */

/* ===== Базовое ===== */
const TOKEN = (document.querySelector('meta[name="hova-token"]') || {}).content || '';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

async function api(method, path, body) {
  const r = await fetch('/api' + path, {method, headers: {'X-HOVA-Token': TOKEN, 'Content-Type': 'application/json'},
    body: body === undefined ? undefined : JSON.stringify(body)});
  let data = null;
  try { data = await r.json(); } catch (e) { /* пустое тело */ }
  if (!r.ok) throw new Error((data && data.error) || ('Ошибка ' + r.status));
  return data;
}
const GET = p => api('GET', p);
const POST = (p, b) => api('POST', p, b === undefined ? {} : b);
const PUT = (p, b) => api('PUT', p, b);
const DEL = p => api('DELETE', p);
const store = (k, v) => {
  try {
    if (v === undefined) { const x = localStorage.getItem(k); return x == null ? null : JSON.parse(x); }
    localStorage.setItem(k, JSON.stringify(v));
  } catch (e) { return null; }
};

const TIB = 2 ** 40, GIB = 2 ** 30, MIB = 2 ** 20, CAP_DEFAULT = 2.5e12, CLEAN = [20, 21, 22, 23];
const nf = new Intl.NumberFormat('ru-RU');
const dec = (x, n) => x.toFixed(n).replace('.', ',');
const pad = n => String(n).padStart(2, '0');
function fmtBytes(n) {
  if (n == null) return '—';
  if (n >= TIB) return dec(n / TIB, 2) + ' ТиБ';
  if (n >= GIB) return dec(n / GIB, 1) + ' ГиБ';
  if (n >= MIB) return Math.round(n / MIB) + ' МиБ';
  if (n >= 1024) return Math.round(n / 1024) + ' КиБ';
  return n + ' Б';
}
const fmtD = d => isNaN(d) ? '—' : pad(d.getDate()) + '.' + pad(d.getMonth() + 1) + '.' + d.getFullYear() + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
const fmtDate = iso => iso ? fmtD(new Date(iso)) : '—';
const fmtUnix = t => fmtD(new Date(t * 1000));
const daysAgo = iso => iso ? Math.floor((Date.now() - new Date(iso).getTime()) / 864e5) : null;
const plural = (n, a, b, c) => { const m = n % 100, k = n % 10; return (m > 10 && m < 20) ? c : k === 1 ? a : (k >= 2 && k <= 4) ? b : c; };
const KIND = {readprofile: 'Подбор потоков чтения', init: 'Инициализация', write: 'Запись', verify: 'Проверка', restore: 'Восстановление', plan: 'Сканирование',
  drive: 'Опрос привода', eject: 'Извлечение', bench: 'Замер скорости', catalog_copy: 'Копия каталога', probe: 'Диагностика', flash: 'Копии на флешки'};
const isRunning = j => j && (j.state === 'queued' || j.state === 'running');
const split = p => { const i = p.lastIndexOf('/'); return [p.slice(0, i + 1), p.slice(i + 1)]; };
const capOf = t => t.capacity_bytes || CAP_DEFAULT;

const ICONS = {
  fund: '<path d="M3 20h18M5 20V9l7-5 7 5v11M9 20v-6h6v6"/>', write: '<path d="M12 3v11m0 0-4-4m4 4 4-4M4 17v3h16v-3"/>',
  catalog: '<circle cx="10.5" cy="10.5" r="6"/><path d="m15 15 5 5"/>', restore: '<path d="M12 15V4m0 0-4 4m4-4 4 4M4 17v3h16v-3"/>',
  tapes: '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="13" r="2"/><circle cx="15" cy="13" r="2"/><path d="M7 8.5h10"/>',
  drive: '<rect x="3" y="8" width="18" height="8" rx="1.5"/><path d="M7 12h6M17 12h.01"/>', log: '<path d="M6 3h12v18H6zM9 8h6M9 12h6M9 16h4"/>',
  settings: '<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>',
  series: '<path d="m12 3 9 5-9 5-9-5z"/><path d="m3 13 9 5 9-5"/>',
  flash: '<rect x="8" y="2.500" width="8" height="6" rx="1"/><path d="M10.500 5h.01M13.500 5h.01M7.500 8.500h9V19a2 2 0 0 1-2 2h-5a2 2 0 0 1-2-2z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>', trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
  save: '<path d="M5 3h11l3 3v15H5zM8 3v5h7V3M8 21v-7h8v7"/>', copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h8"/>',
  shield: '<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z"/><path d="m8.5 12 2.5 2.5 4.5-5"/>',
  download: '<path d="M12 4v11m0 0-4-4m4 4 4-4M4 19h16"/>', refresh: '<path d="M20 11a8 8 0 0 0-14-4L4 9M4 4v5h5M4 13a8 8 0 0 0 14 4l2-2M20 20v-5h-5"/>',
  gauge: '<path d="M4 17a8 8 0 1 1 16 0"/><path d="m12 17 4-6"/><circle cx="12" cy="17" r="1"/>',
  power: '<path d="M12 3v8M6.5 6.5a8 8 0 1 0 11 0"/>', eject: '<path d="M5 15h14L12 5zM5 19h14"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>', bolt: '<path d="M13 3 5 14h6l-1 7 8-11h-6z"/>',
  scan: '<path d="M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3M4 12h16"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>', check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  thermo: '<path d="M10 14V5a2 2 0 0 1 4 0v9a4 4 0 1 1-4 0z"/>', pie: '<path d="M12 3a9 9 0 1 0 9 9h-9z"/><path d="M15 3.5A9 9 0 0 1 20.5 9H15z"/>',
  pin: '<path d="M12 21s7-6.2 7-11.5a7 7 0 0 0-14 0C5 14.800 12 21 12 21z"/><circle cx="12" cy="9.500" r="2.500"/>',
  bell: '<path d="M6 17V11a6 6 0 0 1 12 0v6l2 2H4zM10 21h4"/>', clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.500h.01"/>',
  bell: '<path d="M6 17V11a6 6 0 0 1 12 0v6l2 2H4zM10 21h4"/>',
  eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  tape: '<rect x="3" y="5" width="18" height="14" rx="3"/><circle cx="9" cy="12" r="2.500"/><circle cx="15" cy="12" r="2.500"/>',
  files: '<path d="M7 3h7l4 4v14H7zM14 3v4h4"/>', folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  folderopen: '<path d="M3 18V7a2 2 0 0 1 2-2h4l2 2h7a2 2 0 0 1 2 2v2M3 18l2.500-7H22l-2.500 7a2 2 0 0 1-2 1.500H5a2 2 0 0 1-2-1.500z"/>',
  chev: '<path d="m9 6 6 6-6 6"/>', file: '<path d="M7 3h7l4 4v14H7zM14 3v4h4"/>', clockback: '<path d="M4 12a8 8 0 1 0 3-6.200M4 4v4h4M12 8v4l3 2"/>'
};
const ic = n => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n]}</svg>`;
const ICON_WARN = '<svg class="ic" viewBox="0 0 24 24"><path d="M12 3 2 20h20zM12 10v5M12 18h.01"/></svg>';
const ICON_OK = '<svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="m8 12.5 3 3 5-6"/></svg>';
const ICON_INFO = '<svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5h.01"/></svg>';
/* ===== Частые исключения (наборы масок) ===== */
const EXCL_PRESETS = [
  {id: 'tmp', name: 'Временные файлы', masks: ['*.tmp', '*.temp', '~$*', '*.swp', '.~lock.*']},
  {id: 'win', name: 'Системные файлы Windows', masks: ['Thumbs.db', 'desktop.ini', 'pagefile.sys', 'hiberfil.sys', 'swapfile.sys', '*/$RECYCLE.BIN/*', '*/System Volume Information/*']},
  {id: 'nas', name: 'Служебное NAS и macOS', masks: ['.DS_Store', '._*', '*/@eaDir/*', '*/#recycle/*', '*/.zfs/*', '*/.Trashes/*']},
  {id: 'dev', name: 'Код и зависимости', masks: ['*/.git/*', '*/node_modules/*', '*/__pycache__/*', '*/.venv/*', '*/.idea/*', '*.pyc']},
  {id: 'dl', name: 'Незавершённые загрузки', masks: ['*.crdownload', '*.part', '*.partial']},
  {id: 'lock', name: 'Блокировки и автосохранения', masks: ['*.lock', '*.lck', '*.qgs~', '*.qgz~']},
  {id: 'cache', name: 'Кэш и миниатюры', masks: ['*/.cache/*', '*/Cache/*', '*/.thumbnails/*']}
];
const presetOn = (list, p) => p.masks.every(m => list.includes(m));
function presetsHTML(list) {
  return `<div class="presets"><div class="small muted">Частые исключения: нажмите, чтобы добавить или убрать весь набор</div><div class="pchips">${EXCL_PRESETS.map(p =>
    `<button type="button" class="pchip" data-act="exclPreset" data-id="${p.id}" aria-pressed="${presetOn(list, p)}" title="${esc(p.masks.join('\n'))}">${esc(p.name)}<span class="pn">${p.masks.length}</span></button>`).join('')}</div>
    <div class="small muted">Маска сравнивается с именем и с полным путём: <b>*.tmp</b> — по имени, <b>*/node_modules/*</b> — папка целиком с вложенным.</div></div>`;
}

/* ===== Пиктограммы на кнопках и в шапке ===== */
const BTN_ICON = {
  about: 'info', readprofile: 'gauge', applyThreads: 'check', restoreTest: 'shield', passport: 'file', notifyTest: 'bell', displayCheck: 'drive', labelPrint: 'file', labelCheck: 'drive', labelTest: 'file', goneShow: 'catalog', aboutCopy: 'copy', aboutLog: 'log', aboutClose: 'x',
  newSeries: 'plus', wrNew: 'plus', serAdd: 'plus', wrAddSrc: 'plus', addQueue: 'plus', moreFiles: 'plus',
  serRm: 'trash', wrRmSrc: 'trash', serDel: 'trash', rmQueue: 'trash', clearQueue: 'trash',
  init: 'tapes', plan: 'scan', wrContinue: 'write', startWrite: 'write', serWrite: 'write',
  verifyTape: 'shield', sampleVerify: 'shield', settingsSave: 'save', serSave: 'save', saveClean: 'save', logSave: 'save',
  serCopy: 'copy', catCopy: 'copy', backupNow: 'copy', restoreGo: 'restore', report: 'download', diagDownload: 'download',
  recoverCatalog: 'refresh', pollDrive: 'refresh', readtest: 'gauge', benchGo: 'gauge', layerGo: 'gauge', probe: 'bolt',
  quit: 'power', ejectNow: 'eject', cancelJob: 'stop', serGo: 'write', serEditGo: 'settings', serDel: 'trash', treeCollapse: 'chev'
};
const FACT_ICON = ['files', 'download', 'series', 'clockback'];
const TELEM_ICON = ['drive', 'tape', 'pie', 'thermo', 'gauge', 'pin', 'bell', 'clock'];
function decorate(root) {
  root = root || document;
  root.querySelectorAll('.btn:not([data-ic])').forEach(b => {
    b.dataset.ic = '1';
    if (b.querySelector(':scope>svg')) return;
    let n = BTN_ICON[b.dataset.act];
    if (b.dataset.act === 'go' && ICONS[b.dataset.v]) n = b.dataset.v;
    if (b.id === 'dlgok') n = b.classList.contains('danger') ? 'trash' : 'check';
    else if (b.value === 'cancel') n = 'x';
    if (n) b.insertAdjacentHTML('afterbegin', ic(n));
  });
  root.querySelectorAll('.facts:not([data-ic])').forEach(f => {
    f.dataset.ic = '1';
    [...f.children].forEach((d, i) => FACT_ICON[i] && d.insertAdjacentHTML('afterbegin', `<span class="fi">${ic(FACT_ICON[i])}</span>`));
  });
  root.querySelectorAll('.telem>div:not([data-ic])').forEach((d, i) => {
    d.dataset.ic = '1';
    const sm = d.querySelector('small');
    if (sm && TELEM_ICON[i]) sm.insertAdjacentHTML('afterbegin', ic(TELEM_ICON[i]));
  });
}
new MutationObserver(() => { if (decorate.t) return; decorate.t = setTimeout(() => { decorate.t = 0; decorate(); }, 0); })
  .observe(document.body, {childList: true, subtree: true});
decorate();

const VIEWS = [['fund', 'Фонд'], ['write', 'Запись'], ['catalog', 'Каталог'], ['restore', 'Восстановление'], '-',
  ['series', 'Серии'], ['tapes', 'Кассеты'], ['drive', 'Привод'], ['flash', 'Копии каталога'], '-', ['log', 'Журнал'], ['settings', 'Настройки'], ['run', 'Ход операции', 'hidden']];

/* ===== Состояние ===== */
const S = {
  view: 'fund', st: null, series: [], tapes: [], loaded: false, offline: false,
  job: null, events: [], jobSince: 0, firstTick: true, seen: {},
  hist: {t: [], s: []}, speeds: [], speedT: [],
  cat: {q: '', series: '', tape: '', multi: false, files: [], total: 0, sel: null, versions: null, busy: false},
  queue: store('hova-queue') || [], restore: null,
  serSel: null, serEdit: null, tapeSel: null, tapeInfo: null,
  drive: {tab: 'state', journal: [], cleanings: [], env: null, bench: store('hova-bench')},
  log: {level: '', q: '', rows: []}, settings: null,
  wr: {series: null, plan: null, planning: false, override: false, sources: [], dismissed: 0, mode: '', jobId: 0, params: {}}
};
const T = () => (S.st && S.st.telemetry) || {state: 'unknown'};
const cart = () => T().cartridge || null;
const seriesByName = n => S.series.find(s => s.name === n);
const tapeBySerial = sn => S.tapes.find(t => t.serial === sn);

/* ===== Окна, уведомления ===== */
function toast(msg, level) {
  const el = $('#toast');
  el.textContent = msg; el.className = 'toast' + (level === 'bad' ? ' bad' : ''); el.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => el.hidden = true, level === 'bad' ? 6000 : 3500);
}
function modal({title, html, ok = 'Готово', danger = false, cancel = 'Отмена', check, onChange, wide = false}) {
  return new Promise(res => {
    const d = $('#dlg'); d.classList.toggle('wide', !!wide);
    d.innerHTML = `<form method="dialog"><h3>${esc(title)}</h3>${html || ''}<div class="acts"><button class="btn" value="cancel" formnovalidate>${esc(cancel)}</button><button class="btn ${danger ? 'danger' : 'primary'}" id="dlgok" value="ok">${esc(ok)}</button></div></form>`;
    const form = $('form', d), okb = $('#dlgok', d);
    const sync = () => { if (check) okb.disabled = !check(Object.fromEntries(new FormData(form))); };
    const sync2 = () => { if (onChange) onChange(form); sync(); };
    form.addEventListener('input', sync2); form.addEventListener('change', sync2); sync2();
    let out = null;
    d.onclose = () => { d.onclose = null; res(d.returnValue === 'ok' ? out : null); };
    okb.addEventListener('click', () => { out = Object.fromEntries(new FormData(form)); });
    d.showModal();
    const first = $('input:not([type=checkbox]),select', d); if (first) first.focus();
  });
}
const confirmDlg = (title, text, ok, danger) => modal({title, html: `<p class="muted">${esc(text)}</p>`, ok, danger});

/* ===== Темы ===== */
function setTheme(t) {
  const r = document.documentElement;
  if (t === 'auto') r.removeAttribute('data-theme'); else r.dataset.theme = t;
  store('hova-theme', t);
  if (typeof applyAccent === 'function') applyAccent();
}
/* ===== Цвет темы и фон ===== */
const ACCENTS = [['#D6006F', 'Малиновый'], ['#E5484D', 'Красный'], ['#F08A24', 'Янтарный'], ['#2FB36A', 'Зелёный'], ['#12A7B5', 'Бирюзовый'], ['#3E7BFA', 'Синий'], ['#8B5CF6', 'Фиолетовый']];
const BGS = [['glow', 'Свечение'], ['grid', 'Сетка'], ['dots', 'Точки'], ['plain', 'Без фона']];
function hexHsl(h) {
  const n = parseInt(h.slice(1), 16), r = (n >> 16 & 255) / 255, g = (n >> 8 & 255) / 255, b = (n & 255) / 255;
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2, d = mx - mn;
  let hh = 0, ss = 0;
  if (d) {
    ss = d / (1 - Math.abs(2 * l - 1));
    hh = mx === r ? ((g - b) / d + 6) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  }
  return [hh * 60, ss, l];
}
function applyAccent() {
  const r = document.documentElement, st = r.style, c = store('hova-accent');
  const props = ['--accent', '--accent-hi', '--on-accent', '--accent-soft', '--tel-acc', '--tape'];
  if (!c || !/^#[0-9a-f]{6}$/i.test(c) || c.toUpperCase() === '#D6006F') { props.forEach(p => st.removeProperty(p)); return; }
  const dark = (r.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')) === 'dark';
  const [h, s0] = hexHsl(c), s = Math.max(55, Math.min(95, s0 * 100));
  const hsl = (l) => `hsl(${h.toFixed(0)} ${s.toFixed(0)}% ${l}%)`;
  const acc = hsl(dark ? 62 : 40), hi = hsl(dark ? 70 : 32);
  st.setProperty('--accent', acc); st.setProperty('--accent-hi', hi);
  st.setProperty('--on-accent', dark ? hsl(10) : '#FFFFFF');
  st.setProperty('--accent-soft', `color-mix(in srgb, ${acc} ${dark ? 15 : 14}%, ${dark ? 'transparent' : '#fff'})`);
  st.setProperty('--tel-acc', hsl(62)); st.setProperty('--tape', acc);
}
function setAccent(c) { if (c) store('hova-accent', c); else store('hova-accent', ''); applyAccent(); }
function setBg(b) { const r = document.documentElement; if (b === 'glow') r.removeAttribute('data-bg'); else r.dataset.bg = b; store('hova-bg', b); }
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', applyAccent);
document.addEventListener('input', e => { if (e.target.id === 'set-accent') setAccent(e.target.value); });
setBg(store('hova-bg') || 'glow');
setTheme(store('hova-theme') || 'auto');
$('#theme').onclick = () => {
  const dark = matchMedia('(prefers-color-scheme: dark)').matches;
  const cur = document.documentElement.dataset.theme || (dark ? 'dark' : 'light');
  setTheme(cur === 'dark' ? 'light' : 'dark');
  if (S.view === 'settings') renderSettings();
};

/* ===== Навигация ===== */
const nav = $('#nav');
VIEWS.forEach(v => {
  if (v === '-') { nav.insertAdjacentHTML('beforeend', '<hr>'); return; }
  if (v[2] === 'hidden') return;
  const b = document.createElement('button');
  b.dataset.v = v[0]; b.innerHTML = ic(v[0]) + '<span>' + v[1] + '</span><span class="badge" hidden></span>';
  b.onclick = () => go(v[0]);
  nav.append(b);
});
const RENDER = {};
function go(v) {
  if (!VIEWS.some(x => x[0] === v)) v = 'fund';
  S.view = v;
  $$('.view').forEach(x => x.hidden = x.id !== 'v-' + v);
  $$('#nav button').forEach(b => b.dataset.v === v ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current'));
  $('#title').textContent = VIEWS.find(x => x[0] === v)[1];
  try { history.replaceState(null, '', '#' + v); } catch (e) { /* file:// и т.п. */ }
  window.scrollTo(0, 0);
  render();
}
function render() { if (RENDER[S.view]) RENDER[S.view](); }

/* ===== Данные ===== */
async function loadSeries() {
  const r = await GET('/series');
  S.series = r.series;
  S.tapes = r.series.flatMap(s => s.tapes);
  S.loaded = true;
  const need = S.series.filter(s => !s.tapes.some(t => !t.full)).length;
  const badge = $('#nav button[data-v="tapes"] .badge');
  badge.hidden = !need; badge.textContent = need || '';
}
async function startJob(type, params) {
  try {
    const j = await POST('/jobs', {type, params});
    S.job = j; S.events = j.events || []; S.jobSince = j.next; S.speeds = []; S.speedT = []; S.stopAsked = null;
    S.seen[j.id] = 'running';
    renderJobbar(); if (['verify', 'restore_test'].includes(type)) go('run'); else render();
    schedule(400);
    return j;
  } catch (e) { toast(e.message, 'bad'); return null; }
}

/* ===== Опрос ===== */
let timer = null;
function schedule(ms) { if (S.quit) return; clearTimeout(timer); timer = setTimeout(tick, ms); }
async function tick() {
  let next = 3000;
  try {
    S.st = await GET('/state');
    S.offline = false;
    if (S.st.job) {
      if (!S.job || S.job.id !== S.st.job.id) { S.events = []; S.jobSince = 0; }
      const j = await GET('/jobs/current?since=' + S.jobSince);
      if (j && j.id) {
        S.events.push(...(j.events || [])); S.jobSince = j.next; S.job = j;
        if (isRunning(j)) {
          next = 700; S.speeds.push(j.progress.speed || 0); S.speedT.push(Date.now()); if (S.speeds.length > 300) { S.speeds.shift(); S.speedT.shift(); }
        }
        const was = S.seen[j.id];
        if (S.firstTick && !isRunning(j)) S.wr.dismissed = j.id;
        if (was === 'running' && !isRunning(j)) await onJobFinished(j);
        S.seen[j.id] = isRunning(j) ? 'running' : 'finished';
      }
    }
    S.firstTick = false;
    const sn = (cart() || {}).serial || null;
    if (sn !== S.lastSerial) {
      const first = S.lastSerial === undefined;
      S.lastSerial = sn;
      await loadSeries();
      if (!first && ['fund', 'tapes', 'series', 'restore'].includes(S.view)) render();
    }
    const t = T();
    if (typeof t.temperature === 'number') { S.hist.t.push(t.temperature); if (S.hist.t.length > 30) S.hist.t.shift(); }
    S.hist.s.push(t.speed || 0); if (S.hist.s.length > 30) S.hist.s.shift();
    $('#foot-cat').textContent = 'каталог: ' + (S.st.catalog || '').split(/[\\/]/).pop();
    $('#foot-ver').textContent = 'версия ' + S.st.version;
    renderTelem(); renderJobbar(); onTick(); flOnTick();
  } catch (e) {
    S.offline = true;
    $('#t-state').textContent = 'Нет связи с программой'; $('#t-dot').className = 'dot bad';
  }
  schedule(next);
}
async function offerLabel() {
  try {
    if ((await GET('/settings')).label_after_init === false) return;
    if (!(await GET('/labels/printer')).connected) return;
    const t = (S.series || []).flatMap(s => s.tapes || []).filter(x => x.initialized_at).sort((a, b) => a.initialized_at < b.initialized_at ? 1 : -1)[0];
    if (t) labelDialog(t.serial);
  } catch (e) { /* без принтера молча пропускаем */ }
}
async function onJobFinished(j) {
  await loadSeries();
  const title = KIND[j.kind] || j.kind;
  if (j.state === 'done') toast(title + ': готово');
  else if (j.state === 'stopped') toast(title + ': остановлено');
  else if (j.state === 'needs_tape') toast('Кассета заполнена: нужна следующая', 'bad');
  else toast(title + ': ' + (j.message || 'ошибка'), 'bad');
  if (j.kind === 'plan') { S.wr.planning = false; if (j.state === 'done') S.wr.plan = j.result; }
  if (j.kind === 'readprofile' && j.state === 'done') { S.wr.profile = j.result; updateWrite(); }
  if (j.kind === 'readtest') S.wr.readtest = S.events.filter(e => e.t === 'log').map(e => e.line);
  if (j.kind === 'init' && j.state === 'done') offerLabel();
  if (j.kind === 'restore') onRestoreDone(j);
  if (j.kind === 'bench') onBenchDone(j);
  if (j.kind === 'catalog_recover') {
    const lines = S.events.filter(e => e.t === 'log').map(e => e.line);
    if (j.state === 'done') { await loadSeries(); modal({title: 'Каталог с кассеты', ok: 'Закрыть', cancel: 'Скрыть', html: `<div class="loglines">${esc(lines.join('\n'))}</div>`}); }
  }
  if (j.kind === 'benchwrite') { S.drive.layers = S.events.filter(e => e.t === 'log').map(e => e.line); if (S.view === 'drive' && S.drive.tab === 'bench') drawBench(); }
  render();
}
function onTick() {
  const v = S.view;
  if (v === 'write') updateWrite();
  else if (v === 'run') updateOpView();
  else if (v === 'drive' && S.drive.tab === 'state') updateDriveState();
  else if (v === 'fund' && !isRunning(S.job)) renderFundIfChanged();
}

/* ===== Шапка: телеметрия и полоса задания ===== */
const STATE_TXT = {ready: 'Готов', no_cartridge: 'Нет кассеты', loading: 'Кассета загружается', offline: 'Нет связи с приводом', error: 'Ошибка привода', unknown: 'Опрос…'};
function spark(el, a, max) {
  if (a.length < 2) { el.innerHTML = ''; return; }
  const lo = max ? 0 : Math.min(...a), hi = max || Math.max(...a, lo + 1);
  el.innerHTML = '<path d="M' + a.map((v, i) => (i * 70 / (a.length - 1)).toFixed(1) + ' ' + (15 - (v - lo) / (hi - lo || 1) * 14).toFixed(1)).join(' L') + '"/>';
}
function renderTelem() {
  const t = T(), busy = t.state === 'busy', c = t.cartridge, d = t.drive || {};
  $('#t-state').textContent = busy ? (KIND[t.busy] || 'Занят') : (STATE_TXT[t.state] || t.state);
  const dot = $('#t-dot');
  dot.className = 'dot' + (t.state === 'ready' || busy ? '' : (t.state === 'no_cartridge' || t.state === 'loading' || t.state === 'unknown') ? ' warn' : ' bad');
  dot.style.background = busy ? 'var(--tel-acc)' : '';
  $('#t-drive').textContent = d.product ? ((d.vendor || '') + ' ' + d.product).trim() : (t.error ? t.error : '\u00a0');
  $('#t-drive').title = t.error || '';
  $('#t-cart').textContent = c ? (c.label || c.serial || '—') : (t.state === 'no_cartridge' ? 'Не вставлена' : '—');
  $('#t-cartser').textContent = c ? (c.serial || ' ') : ' ';
  $('#t-possub').textContent = isRunning(S.job) && S.job.progress && S.job.progress.total ? Math.round(S.job.progress.percent || 0) + ' % сеанса' : 'объект';
  $('#t-cartsub').title = c ? (c.serial || '') + (c.series ? ' · серия ' + c.series : '') : '';
  $('#t-cartsub').textContent = c ? ((c.series ? 'серия ' + c.series : (c.serial && !c.registered ? 'не инициализирована' : ' '))) : (t.state === 'no_cartridge' ? 'кассеты нет' : t.state === 'loading' ? 'загружается…' : '\u00a0');
  if (c && c.free_bytes != null) {
    const cap = c.capacity_bytes || CAP_DEFAULT, used = Math.max(0, Math.min(100, Math.round((1 - c.free_bytes / cap) * 100)));
    $('#t-free').textContent = fmtBytes(c.free_bytes);
    $('#t-freesub').innerHTML = `<span class="meter"><i style="width:${used}%"></i></span>${used} % занято`;
  } else { $('#t-free').textContent = '—'; $('#t-freesub').innerHTML = '\u00a0'; }
  const tt = $('#t-temp'); tt.textContent = typeof t.temperature === 'number' ? t.temperature + ' °C' : '—';
  tt.className = t.temperature >= 50 ? 'hot' : '';
  const sp = $('#t-speed'); sp.textContent = Math.round(t.speed || 0) + ' МиБ/с'; sp.className = busy ? 'live' : '';
  $('#t-pos').textContent = t.position != null ? nf.format(t.position) : '—';
  const flags = t.tapealert || [], al = $('#t-alert');
  al.textContent = flags.length ? flags.join(', ') : (t.state === 'ready' || busy ? 'Нет' : '—');
  al.className = flags.length ? 'hot' : (t.state === 'ready' ? 'good' : '');
  $('#t-alertsub').textContent = flags.some(f => CLEAN.includes(f)) ? 'нужна чистка' : flags.length ? 'см. раздел «Привод»' : 'флаги 20–23 чисты';
  const st = t.stats || {};
  $('#t-hours').textContent = st.power_on_hours != null ? nf.format(st.power_on_hours) + ' ч' : '—';
  $('#t-hourssub').textContent = st.loads != null ? st.loads + ' загр. · ' + (st.cleaning_ops != null ? st.cleaning_ops : '?') + ' чисток' : '\u00a0';
  spark($('#t-tsp'), S.hist.t); spark($('#t-ssp'), S.hist.s, 160);
  $('#eject').disabled = busy || t.state !== 'ready';
}
function renderJobbar() {
  const j = S.job, bar = $('#jobbar');
  bar.hidden = !isRunning(j);
  if (!isRunning(j)) return;
  const p = j.progress || {};
  const stop = $('#jobstop');
  stop.hidden = j.kind !== 'write';
  stop.disabled = !!S.stopAsked;
  stop.textContent = S.stopAsked ? 'Остановка запрошена' : 'Остановить после сеанса';
  $('#jobname').textContent = (KIND[j.kind] || j.kind) + ' идёт';
  $('#jobfill').style.width = (p.percent || 0) + '%';
  $('#jobtxt').textContent = p.stage === 'readprofile' ? (p.rp_phase === 'list' ? 'ищу мелкие файлы: ' + nf.format(p.rp_listed || 0) : 'этап ' + (p.rp_step || 1) + ' из ' + (p.rp_steps || '?') + ', потоков: ' + (p.rp_threads || 1)) : p.stage === 'scan' ? 'просмотрено ' + nf.format(p.scan_files || 0) + ' файлов, к записи ' + nf.format(p.scan_todo || 0) : p.total && ['write', 'verify', 'restore'].includes(j.kind)
    ? Math.round(p.percent) + ' % · ' + Math.round(p.speed || 0) + ' МиБ/с' + (p.stage === 'verify' ? ' · сеанс ' + (p.verify_index || 1) + ' из ' + (p.verify_of || 1) : '') : (p.stage === 'verify' ? 'проверка ' + (p.verify_index || 1) + ' из ' + (p.verify_of || 1) : '');
}
$('#jobstop').onclick = () => ACT.cancelJob();
$('#quit').onclick = () => ACT.quit();
$('#jobopen').onclick = () => go(S.job && S.job.kind === 'write' ? 'write' : S.job && typeof OP_KINDS !== 'undefined' && OP_KINDS.includes(S.job.kind) ? 'run' : 'drive');
$('#eject').onclick = async () => {
  if (await confirmDlg('Извлечь кассету', 'Кассета ' + ((cart() || {}).label || (cart() || {}).serial || '') + ' будет выгружена из привода.', 'Извлечь')) startJob('eject', {});
};
async function loadEnv() {
  try {
    const e = await GET('/env'); S.drive.env = e;
    const bad = e.checks.filter(c => !c.ok);
    const bar = $('#envbar');
    bar.hidden = !bad.length; bar.className = 'banner' + (bad.some(c => c.level === 'bad') ? ' bad' : '');
    bar.innerHTML = bad.length ? '<b>Проверьте окружение:</b> ' + bad.map(c => esc(c.text)).join('; ') + ' <button class="link" data-act="go" data-v="drive">Подробнее</button>' : '';
  } catch (e) { /* сервер ещё поднимается */ }
}

/* ===== Фонд ===== */
function attention() {
  const out = [], t = T(), rem = (S.st && S.st.reminders) || {verify_days: 45, restore_test_days: 0, wear_warn_uses: 0};
  if (t.state === 'offline' || t.state === 'error')
    out.push({lv: 'bad', title: 'Привод не отвечает.', text: t.error || 'Проверьте драйвер, соединение и права администратора.', btn: ['Привод', 'go', {v: 'drive'}]});
  const fl = (t.tapealert || []).filter(f => CLEAN.includes(f));
  if (fl.length) out.push({lv: 'bad', title: 'Привод просит чистку.', text: 'Флаги TapeAlert: ' + fl.join(', ') + '. После чистки запишите её в журнал.', btn: ['Чистки', 'driveTab', {t: 'clean'}]});
  for (const s of S.series) {
    const open = s.tapes.filter(x => !x.full);
    if (!s.tapes.length) out.push({lv: 'warn', title: `В серии ${s.name} нет кассет.`, text: 'Вставьте чистую кассету и инициализируйте её для этой серии.', btn: ['Инициализировать', 'init', {series: s.name}]});
    else if (!open.length) out.push({lv: 'warn', title: `Серии ${s.name} нужна новая кассета.`, text: 'Все кассеты серии заполнены.', btn: ['Инициализировать', 'init', {series: s.name}]});
    else {
      const cur = open[open.length - 1], free = capOf(cur) - cur.bytes_written;
      if (free < capOf(cur) * 0.15) out.push({lv: 'info', title: `На ${cur.label} осталось около ${fmtBytes(Math.max(0, free))}.`, text: 'Скоро понадобится следующая кассета серии ' + s.name + '.', btn: ['Инициализировать', 'init', {series: s.name}]});
    }
  }
  for (const x of S.tapes) {
    if (!x.has_data) continue;
    const d = daysAgo(x.last_verified), vd = rem.verify_days;
    if (vd > 0 && (d == null || d > vd)) out.push({lv: 'info', title: `${x.label} ${d == null ? 'ещё не проверялась' : 'не проверялась ' + d + ' ' + plural(d, 'день', 'дня', 'дней')}.`, text: 'Проверка перечитывает записанные сеансы и сверяет хеши.', btn: ['Кассеты', 'go', {v: 'tapes'}]});
  }
  for (const x of S.tapes) {
    if (!x.has_data) continue;
    const rt = x.last_restore_test, dr = rt ? daysAgo(rt.ts) : null;
    if (rt && !rt.ok) out.push({lv: 'bad', title: `${x.label}: проверка восстановлением не пройдена.`, text: 'Хотя бы один файл не восстановился или не совпал по хешу. Подробности в журнале; проверьте кассету целиком.', btn: ['Кассеты', 'selTape', {serial: x.serial}]});
    else if (rem.restore_test_days > 0 && (dr == null || dr > rem.restore_test_days)) out.push({lv: 'info', title: `${x.label} ${dr == null ? 'ещё не проверялась восстановлением' : 'не проверялась восстановлением ' + dr + ' ' + plural(dr, 'день', 'дня', 'дней')}.`, text: 'Вставьте кассету в привод и нажмите «Проверить восстановлением»: несколько случайных файлов будут прочитаны с ленты и сверены, затем удалены.', btn: ['Открыть кассету', 'selTape', {serial: x.serial}]});
    if (x.health && (x.health.level === 'bad' || x.health.level === 'warn')) out.push({lv: x.health.level === 'bad' ? 'bad' : 'warn', title: `${x.label}: здоровье кассеты — ${HEALTH_NAME[x.health.level]}.`, text: (x.health.reasons || []).join('; ') + (x.health.level === 'bad' ? '. Скопируйте данные на новую кассету и не используйте эту для единственной копии.' : '. Следите за кассетой при следующих записях и проверках.'), btn: ['Открыть кассету', 'selTape', {serial: x.serial}]});
    if (rem.wear_warn_uses > 0 && (x.passes || 0) >= rem.wear_warn_uses) out.push({lv: 'warn', title: `${x.label} использовалась ${x.passes} раз.`, text: 'У ленты ограниченный ресурс. Подумайте о копии данных на новую кассету.', btn: ['Открыть кассету', 'selTape', {serial: x.serial}]});
  }
  for (const s of S.series) {
    if (s.gone > 0) out.push({lv: 'info', title: `В серии ${s.name} удалено в источнике файлов: ${s.gone}.`, text: 'На лентах они остаются. Если удаление было случайным, найдите их в каталоге и восстановите.', btn: ['Показать', 'goneShow', {series: s.name}]});
  }
  out.push(...flAttention());
  if (!out.length) out.push({lv: 'ok', title: 'Всё в порядке.', text: 'Привод не просит чистку, непроверенных кассет нет.', btn: ['Привод', 'go', {v: 'drive'}]});
  return out;
}
let fundKey = '';
function renderFundIfChanged() {
  const k = JSON.stringify([S.st && S.st.counts, S.series.length, T().state, (T().tapealert || []).join(), S.st && S.st.flash && S.st.flash.due, S.st && S.st.flash && S.st.flash.level]);
  if (k !== fundKey) renderFund();
}
RENDER.fund = renderFund;
RENDER.flash = () => flRender();
async function renderFund() {
  const root = $('#v-fund');
  if (!S.loaded || !S.st) { root.innerHTML = '<div class="empty-state"><span class="spin"></span> Загрузка…</div>'; return; }
  fundKey = JSON.stringify([S.st && S.st.counts, S.series.length, T().state, (T().tapealert || []).join(), S.st && S.st.flash && S.st.flash.due, S.st && S.st.flash && S.st.flash.level]);
  const c = (S.st && S.st.counts) || {versions: 0, bytes: 0, tapes: 0, series: 0};
  if (!S.series.length) {
    root.innerHTML = `<div class="cmdbar"><button class="btn primary" data-act="newSeries">Создать серию</button></div>
      <div class="status"><h2>Начнём с первой серии</h2>
      <p>Серия — набор папок со своими кассетами, например «Геоданные» или «Дампы базы». Создайте серию, вставьте чистую кассету и инициализируйте её, после этого можно записывать.</p></div>`;
    return;
  }
  const items = attention(), bad = items.filter(i => i.lv === 'bad' || i.lv === 'warn').length;
  const full = S.tapes.filter(t => t.full).length;
  if (!S.tapeSel || !tapeBySerial(S.tapeSel)) S.tapeSel = ((S.tapes.find(x => x.in_drive) || S.tapes[S.tapes.length - 1]) || {}).serial || null;
  root.innerHTML = `<div class="fundgrid"><div class="fundmain"><div class="cmdbar"><button class="btn primary" data-act="go" data-v="write">Записать новое</button>
      <button class="btn" data-act="go" data-v="catalog">Найти файл</button><span class="sep"></span>
      <button class="btn" data-act="newSeries">Новая серия</button></div>
    <div class="status"><h2>${bad ? 'Есть что проверить' : 'Фонд в порядке'}</h2>
    <p>${c.versions ? 'В фонде ' + nf.format(c.versions) + ' ' + plural(c.versions, 'версия', 'версии', 'версий') + ' файлов на ' + S.tapes.length + ' ' + plural(S.tapes.length, 'кассете', 'кассетах', 'кассетах') + '. Серии пишутся независимо друг от друга.' : 'Пока ничего не записано. Выберите серию и запустите первую запись.'}</p>
    <div class="facts">
      <div><b>${nf.format(c.versions)}</b><span>версий файлов</span></div>
      <div><b>${fmtBytes(c.bytes)}</b><span>записано</span></div>
      <div><b>${S.series.length} ${plural(S.series.length, 'серия', 'серии', 'серий')}</b><span>${S.tapes.length} ${plural(S.tapes.length, 'кассета', 'кассеты', 'кассет')}${full ? ', заполнено ' + full : ''}</span></div>
      <div><b>${S.st.last_write ? fmtDate(S.st.last_write).slice(0, 5).replace(/^(\d+)\.(\d+)$/, (m, d, mo) => d + '.' + mo) : '—'}</b><span>${S.st.last_write ? 'последняя запись, ' + fmtDate(S.st.last_write).slice(11) : 'записей ещё не было'}</span></div>
    </div>
    </div>
    <div class="sec"><header><h3>Серии и кассеты</h3></header>
      ${S.series.map(s => seriesBlock(s, false, S.tapeSel)).join('')}</div>
    <div class="cols even sec"><div><header style="display:flex;margin-bottom:10px"><h3 style="font-size:21px">Требует внимания</h3></header>
      <ul class="attn">${items.map(i => `<li><svg class="ic ${i.lv === 'ok' ? 'okc' : i.lv === 'info' ? 'infoc' : 'warn'}" viewBox="0 0 24 24">${i.lv === 'ok' ? '<circle cx="12" cy="12" r="9"/><path d="m8 12.5 3 3 5-6"/>' : i.lv === 'info' ? '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5h.01"/>' : '<path d="M12 3 2 20h20zM12 10v5M12 18h.01"/>'}</svg>
        <div><b>${esc(i.title)}</b><br><span class="muted">${esc(i.text)}</span></div>
        <button class="btn sm" data-act="${i.btn[1]}" ${Object.entries(i.btn[2]).map(([k, v]) => `data-${k}="${esc(v)}"`).join(' ')}>${esc(i.btn[0])}</button></li>`).join('')}</ul></div>
      <div><header style="display:flex;margin-bottom:10px"><h3 style="font-size:21px">Последние операции</h3></header>
      <table><thead><tr><th>Когда</th><th>Что</th><th class="r">Итог</th></tr></thead><tbody id="recent"><tr><td colspan="3" class="muted">Загрузка…</td></tr></tbody></table></div></div></div><aside class="fundinsp" id="fundinsp" aria-label="Сведения о кассете"></aside></div>`;
  drawFundInsp();
  try {
    const l = await GET('/log?limit=8');
    $('#recent').innerHTML = l.log.length ? l.log.map(r => `<tr><td class="nowrap">${fmtDate(r.ts)}</td><td>${esc(r.op)}: ${esc(r.msg.length > 70 ? r.msg.slice(0, 70) + '…' : r.msg)}</td><td class="r"><span class="chip ${r.level === 'ok' ? 'ok' : r.level}">${LV[r.level]}</span></td></tr>`).join('')
      : '<tr><td colspan="3" class="muted">Операций ещё не было</td></tr>';
  } catch (e) { /* журнал не обязателен */ }
}
const LV = {ok: 'готово', warn: 'внимание', bad: 'ошибка'};
function markFundSel() { $$('#v-fund .cass[data-serial]').forEach(b => b.setAttribute('aria-pressed', b.dataset.serial === S.tapeSel)); }
async function drawFundInsp() {
  const el = $('#fundinsp'); if (!el) return;
  const sn = S.tapeSel && tapeBySerial(S.tapeSel) ? S.tapeSel : null;
  if (!sn) { el.innerHTML = '<div class="empty-state">Выберите кассету на полке,<br>чтобы увидеть сведения.</div>'; return; }
  let t;
  try { t = await GET('/tapes/' + encodeURIComponent(sn)); } catch (e) { el.innerHTML = ''; return; }
  if ($('#fundinsp') !== el || S.tapeSel !== sn) return;
  S.tapeInfo = t;
  const pct = Math.round(t.bytes_written / capOf(t) * 100), d = daysAgo(t.last_verified), rt = t.last_restore_test;
  const sess = t.sessions.filter(x => x.kind === 'data').slice(-5).reverse();
  el.innerHTML = `<div class="insp-head">${shelfHTML([t], null, null)}<div><h3>${esc(t.label)}</h3><div class="muted">серия ${esc(t.series)}</div><div style="margin-top:6px">${t.full ? '<span class="chip warn">заполнена</span>' : t.in_drive ? '<span class="chip info">в приводе</span>' : '<span class="chip">на полке</span>'}</div></div></div>
    <dl class="insp-kv"><dt>Серийник</dt><dd class="ser">${esc(t.serial)}</dd><dt>Заполнение</dt><dd>${fmtBytes(t.bytes_written)} из ${fmtBytes(capOf(t))} (${pct} %)</dd>
      <dt>Файлов</dt><dd>${nf.format(t.files)}</dd><dt>Использований</dt><dd>${t.passes || 0}</dd>
      <dt>Здоровье</dt><dd>${healthChip(t.health)}</dd>
      <dt>Проверка</dt><dd>${t.last_verified ? fmtDate(t.last_verified) + (d > ((S.st && S.st.reminders) || {}).verify_days ? ' <span class="chip warn">давно</span>' : '') : 'ещё не проводилась'}</dd>
      <dt>Восстановлением</dt><dd>${rt ? fmtDate(rt.ts) + ' <span class="chip ' + (rt.ok ? 'ok' : 'bad') + '">' + (rt.ok ? 'пройдена' : 'не пройдена') + '</span>' : 'ещё не проводилась'}</dd></dl>
    <div class="insp-btns"><button class="btn primary" data-act="openTape" data-serial="${esc(t.serial)}">Открыть кассету</button><button class="btn" data-act="passport">Паспорт</button></div>
    <h4>Последние сеансы</h4>${sess.length ? `<table class="mini"><thead><tr><th>№</th><th class="r">Размер</th><th>Статус</th></tr></thead><tbody>${sess.map(x => `<tr><td>${x.id}</td><td class="r">${fmtBytes(x.nbytes)}</td><td><span class="chip ${x.status === 'verified' ? 'ok' : x.status === 'failed' ? 'bad' : x.status === 'erased' ? '' : 'info'}">${{verified: 'проверен', done: 'записан', failed: 'ошибка', erased: 'стёрт', open: 'не завершён'}[x.status] || x.status}</span></td></tr>`).join('')}</tbody></table>` : '<div class="muted">Данных ещё нет.</div>'}`;
}
const HEALTH_NAME = {ok: 'в порядке', warn: 'внимание', bad: 'плохо', unknown: 'нет данных'};
function healthChip(h) {
  if (!h) return '<span class="muted">показателей ещё нет</span>';
  return `<span class="chip ${h.level === 'ok' ? 'ok' : h.level === 'bad' ? 'bad' : h.level === 'warn' ? 'warn' : ''}">${HEALTH_NAME[h.level] || h.level}</span>`;
}
const pctFmt = x => x == null ? '—' : (x * 100).toFixed(x < 0.001 && x > 0 ? 3 : 2) + ' %';
function healthBlock(t) {
  const hist = t.health_history || [], last = hist[hist.length - 1], v = (last && last.volume) || {};
  const row = (k, val, hint) => `<div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">${k}${hint ? '<small>' + hint + '</small>' : ''}</div><div class="val">${val}</div></div>`;
  if (!last) return `<h3 style="font-size:21px;margin:18px 0 8px">Здоровье кассеты</h3><div class="blank">${row('Состояние', '<span class="muted">показателей ещё нет</span>', 'Снимаются после записи и проверки; кассета должна быть в приводе')}</div>`;
  const num = x => x == null ? '—' : nf.format(x);
  const trs = hist.slice(-8).reverse().map(h => `<tr><td class="nowrap">${fmtDate(h.ts)}</td><td>${{write: 'запись', verify: 'проверка', drive: 'опрос'}[h.op] || h.op || ''}</td><td class="r">${pctFmt(h.retry_write)}</td><td class="r">${pctFmt(h.retry_read)}</td><td class="r">${num(h.volume && ((h.volume.write_unrecovered || 0) + (h.volume.read_unrecovered || 0)))}</td><td>${healthChip(h)}</td></tr>`).join('');
  return `<h3 style="font-size:21px;margin:18px 0 8px">Здоровье кассеты</h3><div class="blank">
    ${row('Состояние', healthChip(last) + (last.reasons.length ? ' <span class="small muted">' + esc(last.reasons.join('; ')) + '</span>' : ''), 'на ' + fmtDate(last.ts))}
    ${row('Монтирований', num(v.mounts), 'Сколько раз привод загружал эту кассету')}
    ${row('Повторы записи', pctFmt(last.retry_write) + (v.write_retries != null ? ' <span class="muted small">(' + num(v.write_retries) + ' из ' + num(v.datasets_written) + ')</span>' : ''), 'Доля наборов данных, записанных со второй попытки')}
    ${row('Повторы чтения', pctFmt(last.retry_read) + (v.read_retries != null ? ' <span class="muted small">(' + num(v.read_retries) + ' из ' + num(v.datasets_read) + ')</span>' : ''), 'Доля наборов данных, прочитанных повторно')}
    ${row('Неисправимые ошибки', 'запись ' + num(v.write_unrecovered) + ', чтение ' + num(v.read_unrecovered), 'Любое значение выше нуля — повод скопировать данные на новую кассету')}
    ${row('За жизнь', 'записано ' + (v.life_mib_written != null ? fmtBytes(v.life_mib_written * 1048576) : '—') + ', прочитано ' + (v.life_mib_read != null ? fmtBytes(v.life_mib_read * 1048576) : '—'), 'По счётчикам привода')}</div>
    <table class="mini" style="margin-top:8px"><thead><tr><th>Когда</th><th>После</th><th class="r">Повт. записи</th><th class="r">Повт. чтения</th><th class="r">Неиспр.</th><th>Оценка</th></tr></thead><tbody>${trs}</tbody></table>
    <div class="small muted" style="margin-top:6px">Пороги оценки ориентировочные: внимание от 0,5 % повторов, плохо от 3 % или при любой неисправимой ошибке и флагах TapeAlert 4–8. Следите прежде всего за ростом от снимка к снимку.</div>`;
}
function shelfHTML(tapes, sel, addSeries) {
  return tapes.map(t => {
    const used = Math.min(100, Math.round(t.bytes_written / capOf(t) * 100));
    return `<button class="cass${t.in_drive ? ' drive' : ''}${t.full ? ' full' : ''}" data-act="selTape" data-serial="${esc(t.serial)}" aria-pressed="${t.serial === sel}">
      ${t.full ? '<span class="flag">заполнена</span>' : ''}${t.in_drive ? '<span class="flag drive">в приводе</span>' : ''}
      <div class="lab" title="${esc((t.label || '—') + ' · ' + t.serial)}"><b class="${(t.label || '').length > 14 ? 'l3' : (t.label || '').length > 9 ? 'l2' : ''}">${esc(t.label || '—')}</b><small class="ser">${esc(t.serial)}</small></div><div class="win"></div>
      <div class="st"><span>${fmtBytes(t.bytes_written)}</span><span>из ${fmtBytes(capOf(t))}</span></div><div class="lvl"><i style="width:${used}%"></i></div></button>`;
  }).join('') + (addSeries ? `<button class="cass empty" data-act="init" data-series="${esc(addSeries)}"><span><b>+ Кассета</b><br><span class="small">в серию ${esc(addSeries)}</span></span></button>` : '');
}
function seriesBlock(s, withAdd, sel) {
  const open = s.tapes.filter(t => !t.full), cur = open[open.length - 1];
  const status = !s.tapes.length ? ['warn', 'нет кассет'] : !cur ? ['warn', 'нужна новая кассета'] : [cur.in_drive ? 'ok' : 'info', 'пишется на ' + cur.label];
  return `<div class="serie${s.tapes.some(t => t.in_drive) ? ' live' : ''}"><div class="serhead"><h4>${esc(s.name)}</h4><span class="muted">${esc(s.description || '')}</span><span class="chip ${status[0]}">${esc(status[1])}</span>
    <span class="stat">${s.tapes.length} ${plural(s.tapes.length, 'кассета', 'кассеты', 'кассет')} · ${fmtBytes(s.bytes_written)} · ${s.last_write ? 'запись ' + fmtDate(s.last_write) : 'записей нет'}</span>
    ${withAdd ? '' : `<span class="seract"><button class="btn sm" data-act="serGo" data-name="${esc(s.name)}">Записать</button><button class="btn sm" data-act="init" data-series="${esc(s.name)}">Новая кассета</button><button class="btn sm" data-act="serEditGo" data-name="${esc(s.name)}">Настроить</button></span>`}</div>
    <div class="shelf">${shelfHTML(s.tapes, sel, withAdd ? s.name : null) || '<span class="muted" style="padding:14px 0 18px">Кассет в серии пока нет</span>'}</div></div>`;
}

/* ===== Запись ===== */
function curSeries() { return seriesByName(S.wr.series) || S.series[0] || null; }
function insertedOk(s) {
  const c = cart();
  if (T().state !== 'ready' && T().state !== 'busy') return {ok: false, level: 'bad', text: T().state === 'no_cartridge' ? 'В приводе нет кассеты. Вставьте кассету серии ' + s.name + '.' : 'Привод недоступен: ' + (T().error || 'нет ответа') };
  if (!c || !c.registered) return {ok: false, level: 'bad', text: 'Кассета ' + (c ? c.serial : '') + ' не инициализирована. Инициализируйте её для серии ' + s.name + '.', init: true};
  if (c.series !== s.name) return {ok: false, level: 'bad', text: `В приводе ${c.label}, она принадлежит серии ${c.series}, а выбрана серия ${s.name}. Вставьте кассету серии ${s.name} или выберите серию ${c.series}.`};
  if (c.full) return {ok: false, level: 'warn', text: c.label + ' заполнена. Вставьте и инициализируйте новую кассету серии ' + s.name + '.', init: true};
  return {ok: true, level: 'ok', text: `В приводе ${c.label}, она принадлежит серии ${s.name}. Можно писать.`};
}
const isOnce = s => !!s && s.mode === 'once';                 // серия разовой записи: источники выбираются при каждой записи
const useSrc = () => S.wr.override || isOnce(curSeries());     // пути из S.wr.sources, а не из серии
function writeParams() {
  const s = curSeries(), p = S.wr.params, def = store('hova-defaults') || {};
  return {series: s.name, sources: useSrc() ? S.wr.sources : [], session_gb: p.session_gb || s.session_gb || def.session_gb || 100,
    buffer_mb: p.buffer_mb || def.buffer_mb || 256, read_threads: p.read_threads || (store('hova-rthreads') || {})[s.name] || def.read_threads || 4,
    no_verify: p.no_verify != null ? p.no_verify : !s.verify, eject_when_full: !!p.eject_when_full,
    vss: isOnce(s) ? false : p.vss != null ? p.vss : !!s.vss};
}
function writeMode() {
  const j = S.job;
  if (j && j.kind === 'write') {
    if (isRunning(j)) return 'run';
    if (S.wr.dismissed !== j.id) return j.state === 'needs_tape' ? 'full' : j.state === 'failed' ? 'failed' : 'done';
  }
  return 'prep';
}
RENDER.write = () => {
  const root = $('#v-write');
  if (!S.loaded) { root.innerHTML = '<div class="empty-state"><span class="spin"></span> Загрузка…</div>'; return; }
  if (!S.series.length) { root.innerHTML = '<div class="empty-state">Серий ещё нет. <button class="link" data-act="newSeries">Создать серию</button></div>'; return; }
  if (!S.wr.series || !seriesByName(S.wr.series)) S.wr.series = cart() && cart().series && seriesByName(cart().series) ? cart().series : S.series[0].name;
  const mode = writeMode();
  S.wr.mode = mode; S.wr.jobId = S.job ? S.job.id : 0;
  ({prep: renderPrep, run: renderRun, full: renderFull, done: renderDone, failed: renderFailed})[mode]();
  updateWrite();
};
function renderPrep() {
  const s = curSeries(), P = writeParams();
  const once = isOnce(s), src = useSrc() ? S.wr.sources : s.sources;
  const whatRow = once ? `<div class="row"><div class="cap">Что записать<small>Разовая запись: выберите файлы или папки</small></div><div class="val col">
      ${src.length ? `<ul class="srclist">${src.map((p, i) => `<li><span title="${esc(p)}">${esc(p)}</span><button class="xbtn" data-act="wrRmSrc" data-i="${i}" aria-label="Убрать">✕</button></li>`).join('')}</ul>` : '<p class="muted">Добавьте путь к файлу или папке. Папка записывается целиком вместе с вложенными.</p>'}
      <div style="display:flex;gap:8px"><input type="text" id="wsrcnew" placeholder="Путь к файлу или папке, например D:\\Кино\\Сериал" style="flex:1"><button class="btn sm" data-act="wrAddSrc">Добавить</button></div>
      <small class="muted">Каждый файл записывается один раз: то, что уже лежит на лентах серии (то же имя, размер и дата), пропускается. Одноимённый другой файл получит номер: «имя (2).расширение».</small></div></div>`
    : `<div class="row"><div class="cap">Что копировать<small>${S.wr.override ? 'Только на этот запуск' : 'Заданы в серии'}</small></div><div class="val col">
      ${src.length ? `<ul class="srclist">${src.map((p, i) => `<li><span title="${esc(p)}">${esc(p)}</span>${S.wr.override ? `<button class="xbtn" data-act="wrRmSrc" data-i="${i}" aria-label="Убрать">✕</button>` : ''}</li>`).join('')}</ul>` : '<p class="muted">У серии нет источников. Добавьте их в разделе «Серии» или задайте на один запуск.</p>'}
      <label class="check"><input type="checkbox" data-bind="woverride" ${S.wr.override ? 'checked' : ''}><span>Задать другие источники только на этот запуск<small>В самой серии ничего не меняется</small></span></label>
      ${S.wr.override ? `<div style="display:flex;gap:8px"><input type="text" id="wsrcnew" placeholder="Путь, например D:\\Данные или \\\\nas\\папка" style="flex:1"><button class="btn sm" data-act="wrAddSrc">Добавить</button></div>` : `<button class="link small" data-act="go" data-v="series" style="text-align:left">Изменить в серии</button>`}</div></div>`;
  $('#v-write').innerHTML = `<p class="pagehead">${once ? 'Разовая запись: выбранные файлы пишутся на ленту один раз, без сравнения с источником. Уже записанные в этой серии файлы пропускаются.' : 'Копируются только новые и изменённые файлы: программа сравнивает путь, размер и время изменения с тем, что уже лежит на лентах серии.'}</p>
  <div class="cols"><div><div class="blank">
    <div class="row"><div class="cap">Серия<small>Источники и параметры берутся из серии</small></div><div class="val col">
      <select data-bind="wseries" style="max-width:300px" aria-label="Серия">${S.series.map(x => `<option value="${esc(x.name)}" ${x.name === s.name ? 'selected' : ''}>${esc(x.name)}${x.description ? ' — ' + esc(x.description) : ''}</option>`).join('')}</select><div id="wCheck"></div></div></div>
    ${whatRow}
    <div class="row"><div class="cap">${once ? 'Не записывать' : 'Не копировать'}<small>Исключения серии</small></div><div class="val"><div class="tags">${s.excludes.length ? s.excludes.map(e => `<span class="tag" style="padding-right:10px">${esc(e)}</span>`).join('') : '<span class="muted">нет исключений</span>'}</div></div></div>
    <div class="row"><div class="cap">План записи<small>Сканирование ничего не пишет на ленту</small></div><div class="val col" id="wplan"></div></div>
    <div class="row"><div class="cap">Параметры</div><div class="val col"><div style="display:flex;gap:18px;flex-wrap:wrap">
      <label>Размер сеанса, ГиБ<br><input type="number" min="0.05" step="any" data-bind="wp" data-k="session_gb" value="${P.session_gb}" style="width:110px"><br><small class="muted" id="sesshint"></small></label>
      <label>Буфер чтения, МиБ<br><input type="number" min="16" data-bind="wp" data-k="buffer_mb" value="${P.buffer_mb}" style="width:110px"></label>
      <label>Потоки для мелких файлов<br><input type="number" min="1" max="64" data-bind="wp" data-k="read_threads" value="${P.read_threads}" style="width:110px"></label></div>
      <label class="check"><input type="checkbox" data-bind="wpc" data-k="verify" ${P.no_verify ? '' : 'checked'}><span>Проверить записанное после записи<small>Лента перечитывается, хеши сравниваются с каталогом</small></span></label>
      <label class="check"><input type="checkbox" data-bind="wpc" data-k="eject_when_full" ${P.eject_when_full ? 'checked' : ''}><span>Извлечь кассету, когда она заполнится</span></label>
      ${once ? '' : `<label class="check"><input type="checkbox" data-bind="wpc" data-k="vss" ${P.vss ? 'checked' : ''}><span>Читать через теневую копию тома<small>Для файлов, открытых другими программами. Только локальные диски</small></span></label>`}
      <label class="check"><input type="checkbox" checked disabled><span>Записать копию каталога на ленту<small>Всегда после каждого запуска</small></span></label></div></div>
  </div></div><aside class="sticky"><div class="summary" id="wsum"></div></aside></div>`;
}
function readBlock() {
  const w = S.wr, running = S.job && S.job.kind === 'readtest' && isRunning(S.job);
  return `<div class="small" style="display:flex;gap:18px;flex-wrap:wrap;align-items:center"><button class="link small" data-act="readtest" ${isRunning(S.job) ? 'disabled' : ''}>Проверить скорость чтения источника</button>
    <button class="link small" data-act="readprofile" ${isRunning(S.job) ? 'disabled' : ''} title="Поэтапно проверяет 1, 2, 4, 8… потоков на мелких файлах и находит, где эффективность перестаёт расти">Подобрать число потоков для мелких файлов</button>
    ${running ? '<span class="spin"></span> идёт замер, около 30 секунд…' : ''}</div>${w.readtest ? `<div class="loglines">${esc(w.readtest.join('\n'))}</div>` : ''}<div id="rp"></div>`;
}
function profileHTML() {
  const j = S.job, run = j && j.kind === 'readprofile' && isRunning(j), s = curSeries();
  const r = run ? null : (S.wr.profile && s && S.wr.profile.series === s.name ? S.wr.profile : null);
  if (!run && !r) return '';
  const p = run ? (j.progress || {}) : {}, steps = run ? (p.rp_done || []) : r.steps, avg = run ? 0 : r.avg_size;
  const peak = Math.max(1, ...steps.map(x => x.mib_s));
  const rows = steps.map(x => `<tr class="${!run && x.threads === r.recommended ? 'rec' : ''}"><td><b>${x.threads}</b> ${x.threads === 1 ? 'поток' : x.threads < 5 ? 'потока' : 'потоков'}${!run && x.threads === r.recommended ? ' <span class="chip ok">оптимум</span>' : ''}</td>
    <td style="width:34%"><div class="meter"><i style="width:${Math.round(x.mib_s / peak * 100)}%"></i></div></td><td class="r nowrap">${x.mib_s.toFixed(1).replace('.', ',')}</td><td class="r nowrap">${nf.format(Math.round(x.files_s))}</td>
    <td class="r nowrap">${x.speedup != null ? '×' + String(x.speedup).replace('.', ',') : ''}</td><td class="r nowrap">${x.efficiency != null ? x.efficiency + ' %' : ''}</td></tr>`).join('');
  let head, foot = '';
  if (run) {
    head = p.rp_phase === 'list' ? `<span class="spin"></span> Ищу мелкие файлы для замера… найдено ${nf.format(p.rp_listed || 0)}`
      : `<span class="spin"></span> Этап ${p.rp_step || 1} из ${p.rp_steps || '?'}: ${p.rp_threads || 1} ${(p.rp_threads || 1) === 1 ? 'поток' : 'потока(ов)'} · прочитано ${nf.format(p.rp_files || 0)} файлов${p.rp_elapsed ? ', сейчас ≈ ' + nf.format(Math.round((p.rp_files || 0) / p.rp_elapsed)) + ' файлов/с' : ''}`;
  } else {
    head = r.recommended ? `<b>Рекомендуется ${r.recommended} ${r.recommended === 1 ? 'поток' : r.recommended < 5 ? 'потока' : 'потоков'} для мелких файлов</b><span class="muted small" style="margin-left:auto">мелких файлов в замере: ${nf.format(r.files_listed)}, средний размер ${fmtBytes(r.avg_size)}</span>` : '<b>Подбор не удался</b>';
    foot = `<div class="small">${esc(r.verdict)}</div>${(r.notes || []).map(n => `<div class="small muted">${esc(n)}</div>`).join('')}
      ${r.recommended ? `<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><button class="btn sm primary" data-act="applyThreads" data-n="${r.recommended}">Применить ${r.recommended} ${r.recommended === 1 ? 'поток' : r.recommended < 5 ? 'потока' : 'потоков'} к записи этой серии</button><span class="small muted">Остановка этапов: ${esc(r.stopped)}.</span></div>` : ''}`;
  }
  return `<div class="comp rprof"><div class="comp-head">${head}</div>${rows ? `<table class="comp-t"><thead><tr><th>Потоков</th><th></th><th class="r">МиБ/с</th><th class="r">Файлов/с</th><th class="r">Ускорение</th><th class="r" title="Какая доля скорости одного потока приходится на каждый поток. Падение показывает, где потоки перестают помогать">На поток</th></tr></thead><tbody>${rows}</tbody></table>` : ''}${foot}</div>`;
}
function updateProfile() { const el = $('#rp'); if (el) el.innerHTML = profileHTML(); }
function compressBlock(p) {
  const c = p.compress; if (!c) return '';
  const lvl = c.ratio >= 1.5 ? 'ok' : c.ratio >= 1.1 ? 'info' : 'warn', word = c.ratio >= 1.5 ? 'хорошо сжимаются' : c.ratio >= 1.1 ? 'сжимаются умеренно' : 'почти не сжимаются';
  const s = seriesByName(p.series), mode = s ? s.compression : '';
  const tip = c.ratio < 1.1 ? 'Выигрыша от аппаратного сжатия почти не будет: данные уже сжаты (zip, JPEG, дампы pg_dump -Fc, GeoTIFF с LZW). Скорость записи при этом не страдает, а сжатие можно оставить как есть.'
    : c.ratio < 1.5 ? 'Часть данных сожмётся, часть нет. Оставьте сжатие как у привода.' : 'Сжатие даст заметный выигрыш: оставьте его включённым (по умолчанию).';
  return `<div class="comp"><div class="comp-head"><b>Сжатие на ленте: ≈ ${String(c.ratio).replace('.', ',')} : 1</b><span class="chip ${lvl}">${word}</span>
      <span class="muted small" style="margin-left:auto">запишется ≈ ${fmtBytes(c.est_bytes)} вместо ${fmtBytes(c.bytes)}</span></div>
    <table class="comp-t"><thead><tr><th>Тип файлов</th><th class="r">Объём</th><th class="r">Файлов</th><th class="r">Сжатие</th></tr></thead><tbody>${c.by_ext.map(r => `<tr><td>${esc(r.ext)}</td><td class="r nowrap">${fmtBytes(r.bytes)}</td><td class="r">${nf.format(r.files)}</td><td class="r nowrap">${r.ratio > 1.05 ? '≈ ' + String(r.ratio).replace('.', ',') + ' : 1' : '<span class="muted">нет</span>'}${r.sampled ? '' : ' <span class="muted small" title="типа не было в выборке: взято среднее">*</span>'}</td></tr>`).join('')}</tbody></table>
    <div class="small muted">${tip} Оценка сделана по выборке ${fmtBytes(c.sampled_bytes)} из ${nf.format(c.sampled_files)} файлов${c.partial ? ' (выборка ограничена по времени)' : ''}, привод сжимает чуть иначе: ждите отклонения на 10–30 %. Режим сжатия в серии: ${mode === 'on' ? 'включено' : mode === 'off' ? 'выключено' : 'как у привода'}.</div></div>`;
}
function planBlock() {
  const w = S.wr, s = curSeries();
  if (w.planning) return `<div class="scan"><div class="scan-head"><span class="spin"></span><b id="scan-title">Сканирую источники</b><span class="muted small" id="scan-time"></span></div>
    <div class="scan-stats"><div><b id="scan-files">0</b><span>файлов просмотрено</span></div><div><b id="scan-bytes">0 Б</b><span>объём</span></div><div><b id="scan-todo">0</b><span>к записи</span></div><div><b id="scan-skip">0</b><span>без изменений</span></div></div>
    <div class="scan-dir small muted" id="scan-dir"></div><div class="small muted">Для больших папок по сети это может занять несколько минут. Остановить сканирование нельзя, но запись оно не начинает.</div></div>`;
  const p = w.plan;
  if (!p || p.series !== s.name) return `<p class="muted">${isOnce(s) ? 'Сканирование покажет, сколько файлов будет записано и сколько уже лежит на лентах серии.' : 'Сканирование покажет, сколько файлов изменилось с прошлой записи.'}</p><div style="display:flex;gap:14px;align-items:center;flex-wrap:wrap"><button class="btn sm" data-act="plan">Сканировать</button><label class="check"><input type="checkbox" data-bind="westimate" ${S.wr.estimate !== false ? 'checked' : ''}><span>Оценить сжимаемость<small>Читает выборку файлов (до 25 секунд) и прикидывает эффект аппаратного сжатия</small></span></label></div>${readBlock()}`;
  const once = isOnce(s);
  return `<div class="plan"><div><b>${nf.format(once ? p.files : p.new)}</b><span>${once ? 'к записи' : 'новых'}</span></div>${once ? '' : `<div><b>${nf.format(p.changed)}</b><span>изменённых</span></div>`}
    <div><b>${nf.format(p.unchanged)}</b><span>${once ? 'уже на ленте' : 'без изменений'}</span></div><div><b style="color:var(--warn)">${nf.format(p.unreadable)}</b><span>недоступны</span></div></div>
    <div class="small muted">Объём к записи — ${fmtBytes(p.bytes)}.${p.unreadable ? ' Недоступные файлы будут пропущены: ' + esc((p.errors[0] || '')) : ''} ${once ? '' : 'Файлы, которые меняются во время чтения, будут записаны ещё раз при следующем запуске.'}</div>
    ${p.gone ? `<div class="note warn" style="margin-top:8px">${ICON_WARN}<div>Удалено в источнике: ${nf.format(p.gone)} ${plural(p.gone, 'файл', 'файла', 'файлов')}. На лентах они остаются; найти их можно в каталоге с галкой «Удалённые в источнике».</div></div>` : ''}
    ${p.largest && p.largest.length ? `<details><summary class="small">Самые большие файлы</summary><ul class="small muted" style="margin:6px 0 0 18px;padding:0">${p.largest.slice(0, 5).map(f => `<li>${esc(f.path)} — ${fmtBytes(f.size)}</li>`).join('')}</ul></details>` : ''}
    ${compressBlock(p)}
    <div style="display:flex;gap:14px;align-items:center;flex-wrap:wrap"><button class="btn sm" data-act="plan">Сканировать заново</button><label class="check"><input type="checkbox" data-bind="westimate" ${S.wr.estimate !== false ? 'checked' : ''}><span>Оценить сжимаемость</span></label></div>${readBlock()}`;
}
function summaryBlock() {
  const s = curSeries(), p = S.wr.plan && S.wr.plan.series === s.name ? S.wr.plan : null, chk = insertedOk(s), c = cart(), P = writeParams();
  const free = c && c.free_bytes != null ? c.free_bytes : null, cap = c && c.capacity_bytes ? c.capacity_bytes : CAP_DEFAULT;
  const reserve = Math.max(GIB, cap * 0.005);
  let fit = '';
  if (p && free != null) {
    const left = free - reserve - p.bytes;
    fit = left >= 0 ? `<div class="note" style="padding:10px 12px">${ICON_INFO}<span class="small">Всё поместится на одну кассету.</span></div>`
      : `<div class="note warn" style="padding:10px 12px">${ICON_WARN}<span class="small">На кассете не хватит ${fmtBytes(-left)}: когда она заполнится, программа остановится и попросит следующую.</span></div>`;
  }
  const sessions = p ? Math.max(1, Math.ceil(p.bytes / (P.session_gb * GIB))) : null;
  const can = !!p && p.files > 0 && chk.ok && !isRunning(S.job);
  return `<h3>Итог</h3><div class="big">${p ? fmtBytes(p.bytes) : '—'}</div><dl class="kv">
    <dt>Серия</dt><dd>${esc(s.name)}</dd><dt>Файлов</dt><dd>${p ? nf.format(p.files) : '—'}</dd><dt>Сеансов</dt><dd>${sessions || '—'}</dd>
    <dt>Кассета</dt><dd class="ser">${c && c.label ? esc(c.label) : '—'}</dd><dt>Свободно</dt><dd>${fmtBytes(free)}</dd>
    <dt>Запас на каталог</dt><dd>${fmtBytes(reserve)}</dd><dt>Останется</dt><dd>${p && free != null ? fmtBytes(Math.max(0, free - reserve - p.bytes)) : '—'}</dd>
    <dt>Время при 108 МиБ/с</dt><dd>${p ? '≈ ' + durText(p.bytes / (108 * MIB)) : '—'}</dd></dl><hr>${fit}
    <div style="display:grid;gap:8px;margin-top:16px"><button class="btn primary" data-act="startWrite" style="justify-content:center" ${can ? '' : 'disabled'}>${chk.ok ? 'Записать на ' + esc(c.label) : 'Нужна кассета серии ' + esc(s.name)}</button>
    ${p && p.files === 0 ? '<p class="small muted">Новых и изменённых файлов нет: записывать нечего.</p>' : (!p ? '<p class="small muted">Сначала выполните сканирование.</p>' : '')}</div>`;
}
function durText(sec) {
  const m = Math.round(sec / 60);
  return m < 1 ? 'меньше минуты' : m < 60 ? m + ' мин' : Math.floor(m / 60) + ' ч ' + pad(m % 60) + ' мин';
}
function updateWrite() {
  const mode = writeMode();
  if (mode !== S.wr.mode || (S.job ? S.job.id : 0) !== S.wr.jobId) { RENDER.write(); return; }
  if (mode === 'prep') {
    const s = curSeries(); if (!s) return;
    const chk = insertedOk(s), w = $('#wCheck');
    if (w) w.innerHTML = `<div class="note ${chk.ok ? 'ok' : chk.level}">${chk.ok ? ICON_OK : ICON_WARN}<div class="small">${esc(chk.text)}${chk.init ? ` <button class="link small" data-act="init" data-series="${esc(s.name)}">Инициализировать кассету</button>` : ''}</div></div>`;
    const pl = $('#wplan'), key = JSON.stringify([S.wr.plan && S.wr.plan.series, S.wr.planning, S.wr.plan && S.wr.plan.files, S.wr.readtest && S.wr.readtest.length, !!(S.job && S.job.kind === 'readtest' && isRunning(S.job)), !!(S.job && S.job.kind === 'readprofile' && isRunning(S.job)), S.wr.profile && S.wr.profile.series]);
    if (pl && pl.dataset.key !== key) { pl.innerHTML = planBlock(); pl.dataset.key = key; }
    if (S.wr.planning) updateScan();
    updateProfile();
    const sm = $('#wsum'); if (sm) sm.innerHTML = summaryBlock();
    const hint = $('#sesshint'), g = writeParams().session_gb;
    if (hint) hint.textContent = g < 10 ? 'Мало: после каждого сеанса лента сбрасывает буфер (5–11 с), скорость заметно падает. Для тестов можно, для архива лучше 50–100 ГиБ' : 'Остановка работает после сеанса: ' + g + ' ГиБ ≈ ' + durText(g * 1024 / 140) + ' записи';
  } else if (mode === 'run') updateRun();
  else if (mode === 'full') { const b = $('#wcontinue'); if (b) b.disabled = !continueOk(); }
}
function renderRun() {
  const j = S.job;
  $('#v-write').innerHTML = `<div class="cols"><div class="live">
    <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><button class="btn" data-act="cancelJob" id="cancelbtn" ${S.stopAsked === j.id ? 'disabled' : ''}>Остановить после сеанса</button><span class="small muted" id="cancelnote">${S.stopAsked === j.id ? 'Остановка запрошена: запись завершится после текущего сеанса' : 'Запись остановится, когда закончится текущий сеанс: записанное сохранится, остальное допишется при следующем запуске'}</span></div>
    <div id="op-top"></div><div id="op-segs"></div><div id="op-chart"></div>
    <div class="op-card"><div style="display:flex;justify-content:space-between"><b>Буфер чтения</b><span id="btxt"></span></div><div class="meter ok" style="margin:6px 0 4px"><i id="bfill" style="width:0"></i></div><div class="small muted" id="bufnote"></div></div>
    </div>
    <aside class="sticky"><div class="summary" id="runsum"></div></aside></div>`;
}
function updateScan() {
  const j = S.job; if (!j || j.kind !== 'plan' || !$('#scan-files')) return;
  const p = j.progress || {}, t0 = j.started ? Date.parse(j.started) : 0, sec = t0 ? Math.max(0, Math.round((Date.now() - t0) / 1000)) : 0;
  $('#scan-files').textContent = nf.format(p.scan_files || 0);
  $('#scan-bytes').textContent = fmtBytes(p.scan_bytes || 0);
  $('#scan-todo').textContent = nf.format(p.scan_todo || 0);
  $('#scan-skip').textContent = nf.format(p.scan_skipped || 0);
  $('#scan-dir').textContent = p.scan_dir ? 'Сейчас: ' + p.scan_dir : '';
  $('#scan-time').textContent = sec ? sec + ' с' : '';
  $('#scan-title').textContent = p.stage === 'estimate' ? 'Оцениваю сжимаемость файлов (читаю выборку)' : 'Сканирую источники';
}
function updateRun() {
  const j = S.job; if (!j || !$('#op-top')) return;
  const p = j.progress || {};
  opFill({top: $('#op-top'), segs: $('#op-segs'), chart: $('#op-chart')});
  const bufMax = (j.params && j.params.buffer_mb ? j.params.buffer_mb : 256) * MIB, bf = p.buffer || 0;
  $('#btxt').textContent = Math.round(bf / MIB) + ' МиБ из ' + Math.round(bufMax / MIB);
  $('#bfill').style.width = Math.min(100, bf / bufMax * 100) + '%';
  const bn = $('#bufnote');
  if (bn && p.stage === 'write' && p.session) bn.textContent = bf < bufMax * 0.08 ? 'Буфер почти пуст: лента ждёт данные, узкое место — чтение источника (диск или сеть)' : bf > bufMax * 0.6 ? 'Буфер заполнен: данных хватает, скорость определяет лента' : 'Буфер наполовину: источник и лента идут вровень';
  const planned = S.wr.plan && S.wr.plan.bytes ? Math.max(S.events.filter(e => e.t === 'session_start').length, Math.ceil(S.wr.plan.bytes / ((j.params.session_gb || 100) * GIB))) : 0;
  const warns = S.events.filter(e => e.t === 'log' && e.line.trim().startsWith('!')).length;
  $('#runsum').innerHTML = `<h3>Сейчас</h3><dl class="kv"><dt>Серия</dt><dd>${esc(p.series || '')}</dd><dt>Кассета</dt><dd class="ser">${esc(p.label || '')}</dd>
    <dt>Сеанс</dt><dd>${p.session || '—'}${planned ? ' из ' + planned : ''}</dd><dt>Позиция</dt><dd>${p.position != null ? nf.format(p.position) : '—'}</dd><dt>Замечания</dt><dd>${warns || 'нет'}</dd></dl><hr>
    <p class="small muted">Экран можно закрыть: запись продолжится, ход виден в полосе вверху.</p>`;
}
function resultSummary() {
  const dones = S.events.filter(e => e.t === 'session_done'), bytes = dones.reduce((a, e) => a + e.bytes, 0), secs = dones.reduce((a, e) => a + e.seconds, 0);
  const warns = S.events.filter(e => e.t === 'log' && e.line.trim().startsWith('!')).map(e => e.line.trim());
  return {n: dones.length, bytes, speed: secs ? bytes / secs / MIB : 0, warns};
}
function logTail(n) { return S.events.filter(e => e.t === 'log').slice(-n).map(e => e.line).join('\n'); }
function renderDone() {
  const j = S.job, r = resultSummary();
  const stopped = j.state === 'stopped';
  $('#v-write').innerHTML = `<div class="note ${stopped ? 'warn' : 'ok'}">${stopped ? ICON_WARN : ICON_OK}<div><b>${stopped ? 'Запись остановлена после сеанса.' : 'Запись завершена.'}</b> ${r.n ? fmtBytes(r.bytes) + ' в ' + r.n + ' ' + plural(r.n, 'сеансе', 'сеансах', 'сеансах') + (r.speed ? ', средняя скорость ' + Math.round(r.speed) + ' МиБ/с' : '') + '.' : 'Новых файлов не было.'} ${stopped ? 'Чтобы продолжить, запустите запись ещё раз: записанное пропускается.' : ''}</div></div>
    <div class="blank" style="margin-top:20px"><div class="row"><div class="cap">Серия, кассета</div><div class="val">${esc((j.progress || {}).series || '')} · ${esc((j.progress || {}).label || '')}</div></div>
    <div class="row"><div class="cap">Замечания</div><div class="val col">${r.warns.length ? `<div class="loglines">${esc(r.warns.join('\n'))}</div>` : 'Нет'}</div></div>
    <div class="row"><div class="cap">Подробности</div><div class="val col"><details><summary>Журнал задания</summary><div class="loglines">${esc(logTail(40))}</div></details></div></div></div>
    <div class="row-actions"><button class="btn primary" data-act="wrNew">Новая запись</button><button class="btn" data-act="go" data-v="log">Открыть журнал</button></div>`;
}
function renderFailed() {
  const j = S.job;
  $('#v-write').innerHTML = `<div class="note bad">${ICON_WARN}<div><b>Запись не выполнена.</b> ${esc(j.message || 'Неизвестная ошибка')}</div></div>
    <div class="blank" style="margin-top:20px"><div class="row"><div class="cap">Подробности</div><div class="val col"><div class="loglines">${esc(logTail(25))}</div></div></div></div>
    <div class="row-actions"><button class="btn primary" data-act="wrNew">Назад к записи</button><button class="btn" data-act="go" data-v="log">Открыть журнал</button></div>`;
}
function continueOk() {
  const j = S.job, c = cart(), sname = j && j.params ? j.params.series : null;
  return !!c && c.registered && c.series === sname && !c.full && T().state === 'ready';
}
function renderFull() {
  const j = S.job, r = resultSummary(), sname = (j.params || {}).series;
  $('#v-write').innerHTML = `<div class="note warn">${ICON_WARN}<div><b>Кассета ${esc((j.progress || {}).label || '')} заполнена.</b> Записано ${fmtBytes(r.bytes)}. ${esc((j.message || '').replace(/^.*?Не записано/, 'Не записано').split('. Смените')[0])}. Остальное останется в плане и допишется на следующую кассету. Копия каталога уже на ленте.</div></div>
    <ol class="steps" style="margin-top:8px">
      <li><div><b>Извлеките кассету</b><div class="muted">Подпишите её и уберите в хранение.</div><div style="margin-top:8px"><button class="btn sm" data-act="ejectNow">Извлечь кассету</button></div></div></li>
      <li><div><b>Вставьте новую кассету</b><div class="muted">Привод определит её серийный номер сам.</div></div></li>
      <li><div><b>Подготовьте её</b><div class="muted">Метка записывается на ленту и в каталог.</div><div style="margin-top:8px"><button class="btn sm" data-act="init" data-series="${esc(sname)}">Инициализировать кассету…</button></div></div></li>
      <li><div><b>Продолжите запись</b><div class="muted">Уже записанное пропускается, пишется только остаток.</div><div style="margin-top:8px"><button class="btn primary" id="wcontinue" data-act="wrContinue" ${continueOk() ? '' : 'disabled'}>Продолжить запись</button></div></div></li></ol>
    <div class="row-actions"><button class="btn" data-act="wrNew">Закрыть</button></div>`;
}

/* ===== Каталог ===== */
RENDER.catalog = () => {
  const c = S.cat, root = $('#v-catalog');
  c.kids = {}; c.tapesInfo = null;
  root.innerHTML = `<p class="pagehead">Все версии файлов на всех кассетах, включая те, что сейчас не в приводе. Раскройте кассету, чтобы увидеть папки и файлы на ней, или введите часть имени для поиска.</p>
  <div class="toolbar"><div class="grow">${ic('catalog')}<input type="text" id="q" value="${esc(c.q)}" placeholder="Поиск: имя файла или часть пути" aria-label="Поиск по каталогу"></div>
    <select data-bind="cseries" aria-label="Серия"><option value="">Все серии</option>${S.series.map(s => `<option ${c.series === s.name ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select>
    <select data-bind="ctape" aria-label="Кассета"><option value="">Все кассеты</option>${S.tapes.map(t => `<option ${c.tape === t.label ? 'selected' : ''}>${esc(t.label)}</option>`).join('')}</select>
    <label class="check"><input type="checkbox" data-bind="cmulti" ${c.multi ? 'checked' : ''}><span>Только с несколькими версиями</span></label>
    <label class="check"><input type="checkbox" data-bind="cgone" ${c.gone ? 'checked' : ''}><span>Удалённые в источнике</span></label>
    <span id="tbtools"></span></div>
  <div id="cbody"></div>`;
  catRefresh(true);
};
let fileTimer = null;
function loadFilesSoon() { clearTimeout(fileTimer); fileTimer = setTimeout(catRefresh, 250); }
function catRefresh(keepKids) {
  const c = S.cat, body = $('#cbody'); if (!body) return;
  c.mode = (c.q || c.multi || c.gone) ? 'list' : 'tree';
  if (c.mode === 'list') {
    body.innerHTML = `<table class="flat"><thead><tr><th>Файл</th><th class="r">Размер</th><th class="r">Версий</th><th>Серия</th><th>Кассета</th></tr></thead><tbody id="ftable"></tbody></table><div id="fmore"></div>`;
    $('#tbtools').innerHTML = '';
    loadFiles(true);
  } else {
    body.innerHTML = '<div class="tree" id="ftree" role="tree" aria-label="Файлы по кассетам"></div>';
    $('#tbtools').innerHTML = `<button class="btn sm" data-act="treeCollapse">${ic('chev')}Свернуть всё</button>`;
    loadTree();
  }
}
async function loadTree() {
  const c = S.cat;
  try {
    c.tapesInfo = (await GET('/tree?' + new URLSearchParams({series: c.series}))).tapes;
    if (c.tape) c.tapesInfo = c.tapesInfo.filter(t => t.label === c.tape);
    if (!c.open) c.open = new Set();
    if (c.tapesInfo.length === 1 && !c.autoOpened) { c.autoOpened = true; c.open.add(c.tapesInfo[0].serial + '|'); }
    if (c.autoOpened === true && c.tapesInfo.length === 1) { await loadKids(c.tapesInfo[0].serial, '', true); await autoDescend(c.tapesInfo[0].serial, ''); c.autoOpened = 2; }
    await Promise.all([...c.open].map(k => { const [sn, pre] = [k.slice(0, k.indexOf('|')), k.slice(k.indexOf('|') + 1)]; return c.tapesInfo.some(t => t.serial === sn) ? loadKids(sn, pre, true) : null; }));
  } catch (e) { toast(e.message, 'bad'); c.tapesInfo = c.tapesInfo || []; }
  drawTree();
}
async function loadKids(sn, pre, quiet) {
  const c = S.cat, k = sn + '|' + pre;
  if (c.kids[k] && !c.kids[k].err) return;
  c.kids[k] = {loading: true};
  try { const r = await GET('/tree?' + new URLSearchParams({tape: sn, path: pre})); c.kids[k] = {items: r.items, more: r.more};
    r.items.forEach(it => { if (!it.dir && it.gone) goneSet.set(pre + it.name, it.gone); }); }
  catch (e) { c.kids[k] = {err: e.message}; if (!quiet) toast(e.message, 'bad'); }
}
const tapeBySn = sn => S.tapes.find(t => t.serial === sn) || {};
const THEAD = `<div class="trow thead"><span class="c-n">Название</span><span class="c-s r">Размер</span><span class="c-f r">Файлов</span><span class="c-v r">Версий</span><span class="c-m">Изменён</span><span class="c-a"></span></div>`;
const nfiles = n => nf.format(n);
const goneChip = (g, n) => `<span class="chip warn gone" title="${n ? 'Файлов, удалённых из источника: ' + n : 'Удалён из источника ' + fmtDate(g) + ', на ленте остаётся'}">${n ? 'удалено ' + n : 'удалён'}</span>`;
function drawTree() {
  const c = S.cat, el = $('#ftree'); if (!el) return;
  if (!c.tapesInfo) { el.innerHTML = '<div class="empty-state"><span class="spin"></span> Загрузка…</div>'; return; }
  const withData = c.tapesInfo.filter(t => t.files);
  if (!withData.length) { el.innerHTML = `<div class="empty-state">${S.st && S.st.counts.versions ? 'В выбранной серии или кассете файлов нет.' : 'Каталог пока пуст: после первой записи здесь появятся файлы.'}</div>`; return; }
  const ins = (cart() || {}).serial, bySer = {};
  withData.forEach(t => (bySer[t.series] = bySer[t.series] || []).push(t));
  el.innerHTML = THEAD + Object.keys(bySer).sort().map(sn => {
    const ts = bySer[sn], fs = ts.reduce((a, t) => a + t.files, 0), by = ts.reduce((a, t) => a + t.bytes, 0);
    return `<div class="tgroup" role="group"><div class="tgh"><span class="sech">${ic('series')}<b>${esc(sn)}</b></span><span class="muted small">${ts.length} ${plural(ts.length, 'кассета', 'кассеты', 'кассет')} · ${nfiles(fs)} ${plural(fs, 'файл', 'файла', 'файлов')} · ${fmtBytes(by)}</span></div>
      ${ts.map(t => {
        const k = t.serial + '|', open = c.open.has(k);
        return `<div class="tnode tape" role="treeitem" aria-expanded="${open}">
          <div class="trow tapehead" tabindex="0" data-act="tnode" data-kind="tape" data-sn="${esc(t.serial)}" data-pre="">
            <span class="c-n"><span class="chev ${open ? 'open' : ''}">${ic('chev')}</span><span class="ticon tp">${ic('tape')}</span><b class="tname">${esc(t.label)}</b>${t.gone_n ? goneChip(null, t.gone_n) : ''}${t.serial === ins ? '<span class="chip ok">в приводе</span>' : ''}${t.full ? '<span class="chip warn">заполнена</span>' : ''}</span>
            <span class="c-s r">${fmtBytes(t.bytes)}</span><span class="c-f r">${nfiles(t.files)}</span><span class="c-v r"></span><span class="c-m"></span>
            <span class="c-a r"><button class="btn sm tq" data-act="treeQueue" data-sn="${esc(t.serial)}" data-pre="" title="Добавить всю кассету в очередь восстановления">${ic('restore')}<span>В очередь</span></button></span></div>
          ${open ? treeKids(t.serial, '', 1) : ''}</div>`;
      }).join('')}</div>`;
  }).join('');
}
function treeKids(sn, pre, depth) {
  const c = S.cat, kd = c.kids[sn + '|' + pre];
  if (!kd || kd.loading) return `<div class="tkids" role="group"><div class="trow tload" style="--d:${depth}"><span class="c-n"><span class="spin"></span> Загрузка…</span></div></div>`;
  if (kd.err) return `<div class="tkids" role="group"><div class="trow tload err" style="--d:${depth}"><span class="c-n">${esc(kd.err)}</span></div></div>`;
  return `<div class="tkids" role="group">${kd.items.map(it => {
    if (it.dir) {
      const np = pre + it.name + '/', open = c.open.has(sn + '|' + np);
      return `<div class="tnode" role="treeitem" aria-expanded="${open}"><div class="trow" tabindex="0" style="--d:${depth}" data-act="tnode" data-kind="dir" data-sn="${esc(sn)}" data-pre="${esc(np)}">
        <span class="c-n"><span class="chev ${open ? 'open' : ''}">${ic('chev')}</span><span class="ticon dir">${ic(open ? 'folderopen' : 'folder')}</span><span class="tname" title="${esc(it.name)}">${esc(it.name)}</span>${it.gone_n ? goneChip(null, it.gone_n) : ''}</span>
        <span class="c-s r">${fmtBytes(it.size)}</span><span class="c-f r">${nfiles(it.files)}</span><span class="c-v r"></span><span class="c-m">${it.mtime ? fmtUnix(it.mtime) : ''}</span>
        <span class="c-a r"><button class="btn sm tq" data-act="treeQueue" data-sn="${esc(sn)}" data-pre="${esc(np)}" title="Добавить папку в очередь восстановления">${ic('restore')}<span>В очередь</span></button></span></div>${open ? treeKids(sn, np, depth + 1) : ''}</div>`;
    }
    const path = pre + it.name, sel = c.sel === path && c.selTape === sn;
    return `<div class="tnode" role="treeitem" aria-selected="${sel}"><div class="trow file ${sel ? 'sel' : ''}" tabindex="0" style="--d:${depth}" data-act="tnode" data-kind="file" data-sn="${esc(sn)}" data-path="${esc(path)}">
      <span class="c-n"><span class="chev"></span><span class="ticon file">${ic('file')}</span><span class="tname" title="${esc(it.name)}">${esc(it.name)}</span>${it.gone ? goneChip(it.gone) : ''}</span>
      <span class="c-s r">${fmtBytes(it.size)}</span><span class="c-f r"></span><span class="c-v r">${it.versions > 1 ? `<span class="chip info">${it.versions}</span>` : '1'}</span><span class="c-m">${fmtUnix(it.mtime)}</span>
      <span class="c-a r"><button class="btn sm tq" data-act="tnode" data-kind="file" data-sn="${esc(sn)}" data-path="${esc(path)}" title="Показать версии">${ic('files')}<span>Версии</span></button></span></div></div>`;
  }).join('')}${kd.more ? `<div class="trow tload muted small" style="--d:${depth}"><span class="c-n">Показаны первые элементы. Сузьте поиск, чтобы увидеть остальные.</span></div>` : ''}</div>`;
}
async function treeToggle(sn, pre) {
  const c = S.cat, k = sn + '|' + pre;
  if (c.open.has(k)) { c.open.delete(k); drawTree(); return; }
  c.open.add(k);
  if (!c.kids[k]) { drawTree(); await loadKids(sn, pre); }
  await autoDescend(sn, pre);
  drawTree();
}
/* цепочку папок с единственной вложенной папкой раскрываем сразу (C / Users / ...) */
async function autoDescend(sn, pre) {
  const c = S.cat;
  for (let i = 0; i < 12; i++) {
    const kd = c.kids[sn + '|' + pre];
    if (!kd || !kd.items || kd.items.length !== 1 || !kd.items[0].dir) return;
    pre += kd.items[0].name + '/';
    c.open.add(sn + '|' + pre);
    await loadKids(sn, pre, true);
  }
}
async function loadFiles(reset) {
  const c = S.cat;
  if (reset) { c.files = []; c.total = 0; }
  const qs = new URLSearchParams({q: c.q, series: c.series, tape: c.tape, multi: c.multi ? '1' : '', gone: c.gone ? '1' : '', limit: 100, offset: c.files.length});
  try {
    const r = await GET('/files?' + qs);
    c.files = c.files.concat(r.files); c.total = r.total;
    r.files.forEach(f => { if (f.gone) goneSet.set(f.path, f.gone); });
  } catch (e) { toast(e.message, 'bad'); }
  drawFiles();
}
function drawFiles() {
  const c = S.cat, tb = $('#ftable'); if (!tb) return;
  tb.innerHTML = c.files.length ? c.files.map(f => { const [d, n] = split(f.path);
    return `<tr data-act="fileSel" data-path="${esc(f.path)}" data-i="1" aria-selected="${f.path === c.sel}"><td><b>${esc(n)}</b>${f.gone ? ' ' + goneChip(f.gone) : ''}<div class="dir small">${esc(d)}</div></td><td class="r nowrap">${fmtBytes(f.size)}</td><td class="r">${f.versions}</td><td>${esc(f.series)}</td><td>${esc(f.tape_label)}</td></tr>`; }).join('')
    : `<tr><td colspan="5"><div class="empty-state">${S.st && S.st.counts.versions ? 'Ничего не найдено. Измените запрос или снимите фильтры.' : 'Каталог пока пуст: после первой записи здесь появятся файлы.'}</div></td></tr>`;
  $('#fmore').innerHTML = c.files.length < c.total ? `<div style="padding:12px 0"><button class="btn sm" data-act="moreFiles">Показать ещё (${c.total - c.files.length})</button></div>` : (c.total ? `<p class="small muted" style="padding:10px 12px">Найдено файлов: ${nf.format(c.total)}</p>` : '');
  drawCard();
}
const goneSet = new Map();
function drawCard() {
  const c = S.cat, el = $('#vdlg'); if (!el) return;
  if (!c.sel) { el.innerHTML = ''; return; }
  const [d, n] = split(c.sel), vs = c.versions;
  el.innerHTML = `<div class="card vcard"><button class="iconbtn vclose" data-act="closeCard" aria-label="Закрыть">${ic('x')}</button>
    <h3>${esc(n)}</h3><div class="path">${esc(d)}</div>
    ${vs ? `<div style="margin:-8px 0 14px"><span class="chip info">серия ${esc(vs[0] ? vs[0].series : '')}</span>${c.sel && goneSet.has(c.sel) ? ' ' + goneChip(goneSet.get(c.sel)) : ''}</div>
    <b>Версии (${vs.length})</b><ul class="vers">${vs.map((v, k) => `<li><label><input type="radio" name="ver" value="${v.index}" ${k === 0 ? 'checked' : ''}><span><span class="l1"><span>Версия ${v.number}${k === 0 ? ' · последняя' : ''}</span><span>${fmtBytes(v.size)}</span></span>
      <span class="muted small">${fmtUnix(v.mtime)} · ${esc(v.tape_label)}, сеанс ${v.session_id}</span><br><span class="muted small ser">SHA-256 ${esc(v.sha256.slice(0, 16))}…</span></span></label></li>`).join('')}</ul>
    <div style="display:flex;gap:10px;flex-wrap:wrap"><button class="btn primary" data-act="addQueue">В очередь восстановления</button><button class="btn" data-act="closeCard">Закрыть</button></div>`
    : '<div class="empty-state"><span class="spin"></span> Загрузка версий…</div>'}</div>`;
}
async function openCard(path, sn) {
  const c = S.cat;
  c.sel = path; c.selTape = sn || null; c.versions = null; drawCard();
  const dl = $('#vdlg'); if (dl && !dl.open) dl.showModal();
  if (c.mode === 'tree') drawTree(); else drawFiles();
  try { c.versions = (await GET('/versions?path=' + encodeURIComponent(path))).versions; } catch (e) { toast(e.message, 'bad'); }
  drawCard();
}

/* ===== Восстановление ===== */
function queueSave() { store('hova-queue', S.queue); }
RENDER.restore = () => {
  const root = $('#v-restore'), ins = (cart() || {}).serial;
  const tapes = [...new Set(S.queue.map(x => x.tape_serial))].sort((a, b) => (b === ins) - (a === ins));
  const dest = store('hova-dest') || (S.st ? S.st.data_dir + '\\restored' : 'restored');
  const inDrive = S.queue.filter(x => x.tape_serial === ins);
  const r = S.restore;
  root.innerHTML = `<p class="pagehead">Файлы собраны по кассетам, чтобы менять кассеты как можно реже. Добавляйте файлы в очередь из каталога.</p>
  ${r ? `<div class="note ${r.failed.length ? 'bad' : 'ok'}" style="margin-bottom:18px">${r.failed.length ? ICON_WARN : ICON_OK}<div><b>${r.failed.length ? 'Восстановлено не всё.' : 'Восстановлено.'}</b> Файлов: ${r.restored.length}, папка ${esc(r.dest)}.${r.failed.length ? ' Не удалось: ' + esc(r.failed.join(', ')) + '. Подробности в журнале.' : ''}</div></div>` : ''}
  <div class="cols"><div>${S.queue.length ? tapes.map(sn => { const g = S.queue.filter(x => x.tape_serial === sn), t = tapeBySerial(sn);
    return `<div class="group"><h4>${esc(g[0].tape_label)} <span class="chip">серия ${esc(g[0].series)}</span> ${sn === ins ? '<span class="chip ok">в приводе</span>' : '<span class="chip warn">вставьте кассету</span>'}</h4>
      <table><tbody>${g.map(x => `<tr><td><b>${esc(split(x.path)[1])}</b><div class="dir small">${esc(split(x.path)[0])}</div></td><td class="nowrap">версия ${x.number}</td><td class="r nowrap">${fmtBytes(x.size)}</td><td class="r"><button class="xbtn" data-act="rmQueue" data-path="${esc(x.path)}" data-n="${x.number}" aria-label="Убрать из очереди">✕</button></td></tr>`).join('')}</tbody></table></div>`; }).join('')
    : `<div class="empty-state">Очередь пуста. Найдите файл в каталоге и нажмите «В очередь восстановления».<br><br><button class="btn" data-act="go" data-v="catalog">Открыть каталог</button></div>`}</div>
  <aside class="sticky"><div class="summary"><h3>Куда восстановить</h3><input type="text" data-bind="rdest" value="${esc(dest)}" style="width:100%" aria-label="Папка назначения">
    <p class="small muted" style="margin-top:8px">Структура папок сохраняется, хеш SHA-256 сверяется при чтении.</p><hr>
    <dl class="kv"><dt>Файлов</dt><dd>${S.queue.length}</dd><dt>Кассет</dt><dd>${tapes.length}</dd><dt>Сейчас доступно</dt><dd>${inDrive.length}</dd></dl>
    <div style="display:grid;gap:8px;margin-top:16px"><button class="btn primary" data-act="restoreGo" style="justify-content:center" ${inDrive.length && !isRunning(S.job) ? '' : 'disabled'}>${inDrive.length ? 'Восстановить с ' + esc(inDrive[0].tape_label) : 'Вставьте нужную кассету'}</button>
    ${S.queue.length ? '<button class="btn" data-act="clearQueue" style="justify-content:center">Очистить очередь</button>' : ''}</div></div></aside></div>`;
};
async function restoreStart() {
  const ins = (cart() || {}).serial, items = S.queue.filter(x => x.tape_serial === ins);
  if (!items.length) return;
  const dest = store('hova-dest') || (S.st.data_dir + '\\restored'), out = [];
  for (const it of items) {
    try {
      const v = (await GET('/versions?path=' + encodeURIComponent(it.path))).versions;
      const f = v.find(x => x.number === it.number);
      if (!f) throw new Error('версия не найдена');
      out.push({path: it.path, index: f.index});
    } catch (e) { toast(it.path + ': ' + e.message, 'bad'); return; }
  }
  S.restore = null;
  await startJob('restore', {items: out, dest});
}
function onRestoreDone(j) {
  const res = j.result || {restored: [], failed: []};
  S.queue = S.queue.filter(x => !res.restored.includes(x.path) || x.tape_serial !== (cart() || {}).serial);
  queueSave(); S.restore = res;
}

/* ===== Серии ===== */
function serEditFrom(s) { return {name: s.name, prefix: s.prefix, description: s.description || '', sources: [...s.sources], excludes: [...s.excludes], session_gb: s.session_gb, verify: s.verify, vss: !!s.vss, before_cmd: s.before_cmd || '', after_cmd: s.after_cmd || '', compression: s.compression || ''}; }
RENDER.series = () => {
  const root = $('#v-series');
  if (!S.loaded) { root.innerHTML = '<div class="empty-state"><span class="spin"></span> Загрузка…</div>'; return; }
  if (!S.serSel || !seriesByName(S.serSel)) S.serSel = S.series[0] ? S.series[0].name : null;
  if (S.serSel && (!S.serEdit || S.serEdit.name !== S.serSel)) S.serEdit = serEditFrom(seriesByName(S.serSel));
  const e = S.serEdit, s = e ? seriesByName(e.name) : null, once = !!s && s.mode === 'once';
  root.innerHTML = `<div class="cmdbar"><button class="btn primary" data-act="newSeries">Новая серия…</button></div>
  <p class="pagehead">Серия — набор источников со своими кассетами. Кассета принадлежит одной серии, поэтому серии пишутся и заполняются независимо друг от друга.</p>
  <div class="cols ser"><table><thead><tr><th>Серия</th><th class="r">Кассет</th><th class="r">Записано</th><th>Последняя запись</th></tr></thead><tbody>
    ${S.series.length ? S.series.map(x => `<tr data-act="selSeries" data-name="${esc(x.name)}" data-i="1" aria-selected="${x.name === S.serSel}"><td><b>${esc(x.name)}</b>${x.mode === 'once' ? ' <span class="chip">разовая запись</span>' : ''}<br><span class="muted small">${esc(x.description || '')}</span></td><td class="r">${x.tapes.length}</td><td class="r nowrap">${fmtBytes(x.bytes_written)}</td><td class="nowrap">${x.last_write ? fmtDate(x.last_write) : '—'}</td></tr>`).join('')
      : '<tr><td colspan="4"><div class="empty-state">Серий пока нет. Создайте первую.</div></td></tr>'}</tbody></table>
  <div>${e ? `<div class="card"><h3>${esc(e.name)}</h3>
    <div class="blank" style="margin-top:12px">
      <div class="row" style="grid-template-columns:150px minmax(0,1fr)"><div class="cap">Описание</div><div class="val"><input type="text" data-bind="sed" data-k="description" value="${esc(e.description)}" style="width:100%"></div></div>
      <div class="row" style="grid-template-columns:150px minmax(0,1fr)"><div class="cap">Префикс меток<small>Метки нумеруются сами</small></div><div class="val"><input type="text" data-bind="sed" data-k="prefix" value="${esc(e.prefix)}" style="width:130px"> <span class="muted">${esc(e.prefix)}-001, ${esc(e.prefix)}-002…</span></div></div>
      ${once ? `<div class="row" style="grid-template-columns:150px minmax(0,1fr)"><div class="cap">Режим</div><div class="val col"><span><span class="chip">разовая запись</span></span><div class="small muted">Источников у серии нет: файлы и папки выбираются при каждой записи на экране «Запись». Каждый файл пишется один раз, повторно та же копия файла не записывается. Режим задаётся при создании и не меняется.</div></div></div>` : `<div class="row" style="grid-template-columns:150px minmax(0,1fr)"><div class="cap">Источники</div><div class="val col">${e.sources.length ? `<ul class="srclist">${e.sources.map((p, i) => `<li><span title="${esc(p)}">${esc(p)}</span><button class="xbtn" data-act="serRm" data-kind="sources" data-i="${i}" aria-label="Убрать">✕</button></li>`).join('')}</ul>` : '<p class="muted">Источников нет</p>'}
        <div style="display:flex;gap:8px"><input type="text" id="srcnew" placeholder="Путь, например D:\\Данные или \\\\nas\\папка" style="flex:1"><button class="btn sm" data-act="serAdd" data-kind="sources" data-input="srcnew">Добавить</button></div></div></div>`}
      <div class="row" style="grid-template-columns:150px minmax(0,1fr)"><div class="cap">Исключения<small>Маски имён и папок</small></div><div class="val col"><div class="tags">${e.excludes.map((x, i) => `<span class="tag">${esc(x)}<button class="xbtn" data-act="serRm" data-kind="excludes" data-i="${i}" aria-label="Убрать">✕</button></span>`).join('') || '<span class="muted">нет</span>'}</div>
        <div style="display:flex;gap:8px"><input type="text" id="exclnew" placeholder="Своя маска, например *.bak" style="width:220px"><button class="btn sm" data-act="serAdd" data-kind="excludes" data-input="exclnew">Добавить</button></div></div></div>
        ${presetsHTML(e.excludes)}
      <div class="row" style="grid-template-columns:150px minmax(0,1fr)"><div class="cap">Размер сеанса</div><div class="val"><input type="number" min="0.05" step="any" data-bind="sed" data-k="session_gb" value="${e.session_gb}" style="width:100px"> ГиБ</div></div>
      <div class="row" style="grid-template-columns:150px minmax(0,1fr)"><div class="cap">Проверка</div><div class="val"><label class="check"><input type="checkbox" data-bind="sedc" ${e.verify ? 'checked' : ''}><span>После записи</span></label></div></div>
      ${once ? '' : `<div class="row" style="grid-template-columns:150px minmax(0,1fr)"><div class="cap">Открытые файлы<small>Только локальные диски</small></div><div class="val"><label class="check"><input type="checkbox" data-bind="sedv" ${e.vss ? 'checked' : ''}><span>Читать через теневую копию тома<small>Файлы, которые держит другая программа (базы, проекты), попадут в копию. Нужны права администратора</small></span></label></div></div>
      <div class="row" style="grid-template-columns:150px minmax(0,1fr)"><div class="cap">Команды<small>До и после записи</small></div><div class="val col">
        <label class="field"><span class="small muted">Перед записью</span><input type="text" data-bind="sed" data-k="before_cmd" value="${esc(e.before_cmd)}" placeholder="например: pg_dump -h nas -U gis -Fc -f D:\\Dumps\\gis.dump gis" autocomplete="off"></label>
        <label class="field"><span class="small muted">После успешной записи</span><input type="text" data-bind="sed" data-k="after_cmd" value="${esc(e.after_cmd)}" placeholder="например: del D:\\Dumps\\gis.dump" autocomplete="off"></label>
        <div class="small muted">Команда выполняется через cmd и видит переменные HOVA_SERIES, HOVA_SOURCES, HOVA_PHASE (before или after). Если команда «перед записью» завершится с ошибкой, запись не начнётся. Дольше 30 минут команда не работает.</div></div></div>`}
      <div class="row" style="grid-template-columns:150px minmax(0,1fr)"><div class="cap">Сжатие на приводе<small>Аппаратное сжатие ленты</small></div><div class="val col">
        <select data-bind="sed" data-k="compression">${[['', 'Как у привода (рекомендуется)'], ['on', 'Включить'], ['off', 'Выключить']].map(([k, n]) => `<option value="${k}" ${e.compression === k ? 'selected' : ''}>${n}</option>`).join('')}</select>
        <div class="small muted">Привод сжимает данные на лету. Для текстов, баз и дампов это выгодно. Для уже сжатых файлов (zip, JPEG, GeoTIFF с LZW) выигрыша нет, сжатие можно выключить. Действует с начала записи.</div></div></div>
      <div class="row" style="grid-template-columns:150px minmax(0,1fr)"><div class="cap">Кассеты</div><div class="val"><div class="pills">${s.tapes.map(t => `<span class="chip ${t.full ? 'warn' : t.in_drive ? 'ok' : ''}">${esc(t.label)}</span>`).join('') || '<span class="muted">нет</span>'}</div></div></div></div>
    <p class="small muted" style="margin-top:12px">Копия серии — отдельная серия с теми же источниками. У неё свой комплект кассет, и пишется она независимо. Так появляется вторая копия архива.</p>
    <div class="pfoot"><button class="btn danger" data-act="serDel" ${s.tapes.length ? 'disabled title="В серии есть кассеты: сначала их нужно списать"' : ''}>Удалить серию</button><span class="grow"></span>
      <button class="btn" data-act="serCopy">Создать копию</button><button class="btn" data-act="serWrite">Записать серию</button><button class="btn primary" data-act="serSave">Сохранить</button></div></div>` : ''}</div></div>`;
};
async function newSeriesDlg() {
  const def = store('hova-defaults') || {};
  const r = await modal({title: 'Новая серия', ok: 'Создать', onChange: f => { const sf = $('#srcfield'); if (sf) sf.style.display = f.elements.smode.value === 'once' ? 'none' : ''; }, check: f => /^[A-Za-z0-9][A-Za-z0-9_-]*$/.test(f.name || ''), html: `
    <label class="field">Имя серии<input type="text" name="name" placeholder="GEO" autocomplete="off"><small>Латиница, цифры, - и _. Станет префиксом меток: GEO-001.</small></label>
    <label class="field">Описание<input type="text" name="description" placeholder="Геоданные: ортофото, кадастр" autocomplete="off"></label>
    <div class="field">Режим серии<small>Задаётся при создании и потом не меняется.</small>
      <label class="check"><input type="radio" name="smode" value="sync" checked><span>Копия источников<small>Папки-источники заданы в серии; каждый запуск записывает только новые и изменённые файлы</small></span></label>
      <label class="check"><input type="radio" name="smode" value="once"><span>Разовая запись<small>Без источников: файлы и папки выбираются при каждой записи, каждый пишется один раз. Для серии, куда сливаются разнотипные файлы (фильмы, сериалы, архивы)</small></span></label></div>
    <label class="field" id="srcfield">Первый источник<input type="text" name="source" placeholder="D:\\Данные или \\\\nas\\папка" autocomplete="off"><small>Можно добавить позже. Для разовой записи не нужен.</small></label>`});
  if (!r) return;
  try {
    const once = r.smode === 'once';
    const s = await POST('/series', {name: r.name, description: r.description, mode: once ? 'once' : 'sync', sources: !once && r.source ? [r.source] : [], session_gb: def.session_gb || 100});
    await loadSeries(); S.serSel = s.name; S.serEdit = null; toast('Серия ' + s.name + ' создана'); go('series');
  } catch (e) { toast(e.message, 'bad'); }
}
async function serSave() {
  const e = S.serEdit;
  try {
    await PUT('/series/' + encodeURIComponent(e.name), {prefix: e.prefix, description: e.description, sources: e.sources, excludes: e.excludes, session_gb: Number(e.session_gb), verify: e.verify, vss: !!e.vss, before_cmd: e.before_cmd.trim(), after_cmd: e.after_cmd.trim(), compression: e.compression});
    await loadSeries(); S.serEdit = null; toast('Серия ' + e.name + ' сохранена'); render();
  } catch (err) { toast(err.message, 'bad'); }
}

/* ===== Паспорт кассеты ===== */
const C39 = {'0': 'nnnwwnwnn', '1': 'wnnwnnnnw', '2': 'nnwwnnnnw', '3': 'wnwwnnnnn', '4': 'nnnwwnnnw', '5': 'wnnwwnnnn', '6': 'nnwwwnnnn', '7': 'nnnwnnwnw',
  '8': 'wnnwnnwnn', '9': 'nnwwnnwnn', A: 'wnnnnwnnw', B: 'nnwnnwnnw', C: 'wnwnnwnnn', D: 'nnnnwwnnw', E: 'wnnnwwnnn', F: 'nnwnwwnnn', G: 'nnnnnwwnw',
  H: 'wnnnnwwnn', I: 'nnwnnwwnn', J: 'nnnnwwwnn', K: 'wnnnnnnww', L: 'nnwnnnnww', M: 'wnwnnnnwn', N: 'nnnnwnnww', O: 'wnnnwnnwn', P: 'nnwnwnnwn',
  Q: 'nnnnnnwww', R: 'wnnnnnwwn', S: 'nnwnnnwwn', T: 'nnnnwnwwn', U: 'wwnnnnnnw', V: 'nwwnnnnnw', W: 'wwwnnnnnn', X: 'nwnnwnnnw', Y: 'wwnnwnnnn',
  Z: 'nwwnwnnnn', '-': 'nwnnnnwnw', '.': 'wwnnnnwnn', ' ': 'nwwnnnwnn', '*': 'nwnnwnwnn'};
function barcode39(text, h = 56) {
  const t = '*' + String(text).toUpperCase().replace(/[^0-9A-Z.\- ]/g, '-') + '*', N = 2, W = 5;
  let x = 0, bars = '';
  for (const ch of t) {
    const pat = C39[ch]; if (!pat) continue;
    for (let i = 0; i < 9; i++) {
      const w = pat[i] === 'w' ? W : N;
      if (i % 2 === 0) bars += `<rect x="${x}" y="0" width="${w}" height="${h}"/>`;
      x += w;
    }
    x += N;
  }
  return `<svg class="bar39" viewBox="0 0 ${x} ${h}" height="${h}" role="img" aria-label="Штрихкод ${esc(text)}" preserveAspectRatio="xMinYMid meet" fill="currentColor">${bars}</svg>`;
}
async function labelDialog(serial) {
  let pv;
  try { pv = await GET('/labels/preview?' + new URLSearchParams({tape: serial})); } catch (e) { toast(e.message, 'bad'); return; }
  const pm = modal({title: 'Печать этикетки', ok: 'Напечатать', check: f => +f.copies >= 1 && +f.copies <= 10, html: `
    <div style="background:#fff;padding:10px;border:1px solid #bbb;text-align:center"><img alt="Предпросмотр этикетки" src="data:image/png;base64,${pv.png}" style="width:100%;max-width:420px;image-rendering:pixelated"></div>
    <p class="small muted" style="margin:8px 0">${pv.width} × ${pv.height} точек. Чёрно-белая печать, штрихкод Code 39 содержит метку кассеты.</p>
    <label>Копий <input type="number" name="copies" min="1" max="10" value="1" style="width:80px"></label>
    <div class="small muted" id="lbl-st" style="margin-top:8px">Проверяем принтер…</div>`});
  GET('/labels/printer').then(p => { const el = $('#lbl-st'); if (!el) return; const i = p.info || {};
    el.textContent = p.connected ? 'Принтер ' + (i.model || 'Niimbot') + ' (' + p.port + ') готов, заряд ' + (i.battery != null ? i.battery + ' %' : '?') : (p.error || 'Принтер не отвечает'); }).catch(() => {});
  const r = await pm;
  if (!r) return;
  try { await POST('/labels/print', {tape: serial, copies: +r.copies}); toast('Этикетка напечатана'); } catch (e) { toast(e.message, 'bad'); }
}
async function openPassport() {
  const t = S.tapeInfo, dl = $('#pass'); if (!t || !dl) return;
  let fold = {prefix: '', items: []};
  try {
    let pre = '', items = [];
    for (let i = 0; i < 12; i++) {
      const r = await GET('/tree?' + new URLSearchParams({tape: t.serial, path: pre}));
      items = r.items;
      if (items.length === 1 && items[0].dir) pre += items[0].name + '/'; else break;
    }
    fold = {prefix: pre, items};
  } catch (e) { /* без списка папок тоже годится */ }
  const pct = Math.round(t.bytes_written / capOf(t) * 100), rt = t.last_restore_test, data = t.sessions.filter(x => x.kind === 'data' && x.status !== 'failed' && x.status !== 'erased');
  const kv = (k, v) => `<dt>${k}</dt><dd>${v}</dd>`;
  dl.innerHTML = `<div class="pass">
    <button class="iconbtn vclose noprint" data-act="passportClose" aria-label="Закрыть">${ic('x')}</button>
    <div class="pass-sheet">
      <div class="pass-head"><div><div class="pass-kind">Паспорт кассеты</div><div class="pass-label">${esc(t.label)}</div><div class="pass-serial">${esc(t.serial)}</div></div>
        <div class="pass-code">${barcode39(t.label)}<div class="small">${esc(t.label)}</div></div></div>
      <dl class="kv pass-kv">
        ${kv('Серия', esc(t.series))}${kv('Состояние', t.full ? 'заполнена' : t.in_drive ? 'в приводе' : 'на полке')}${kv('Инициализирована', fmtDate(t.initialized_at))}
        ${kv('Записано', fmtBytes(t.bytes_written) + ' из ' + fmtBytes(capOf(t)) + ' (' + pct + ' %)')}${kv('Файлов', nf.format(t.files))}${kv('Сеансов с данными', String(data.length))}
        ${kv('Здоровье', t.health ? (HEALTH_NAME[t.health.level] || t.health.level) + ' на ' + fmtDate(t.health.ts) : 'показателей нет')}${kv('Использований', String(t.passes || 0))}${kv('Проверена', t.last_verified ? fmtDate(t.last_verified) : 'ещё не проверялась')}
        ${kv('Восстановлением', rt ? fmtDate(rt.ts) + (rt.ok ? ', пройдена' : ', НЕ пройдена') : 'ещё не проверялась')}
      </dl>
      <div class="pass-sec"><b>Что внутри</b>${fold.prefix ? `<div class="small muted">Корень: ${esc(fold.prefix)}</div>` : ''}
        <ul class="pass-list">${fold.items.slice(0, 14).map(i => `<li><span>${i.dir ? esc(i.name) + '/' : esc(i.name)}</span><span class="muted">${nf.format(i.files)} ${plural(i.files, 'файл', 'файла', 'файлов')} · ${fmtBytes(i.size)}</span></li>`).join('') || '<li class="muted">данных нет</li>'}</ul>
        ${fold.items.length > 14 ? `<div class="small muted">и ещё ${fold.items.length - 14}</div>` : ''}</div>
      <div class="pass-foot small muted">Фонд сохранения информации · HOVA ${esc(S.st ? S.st.version : '')} · напечатано ${fmtDate(new Date().toISOString())}</div>
    </div>
    <div class="pfoot noprint"><button class="btn" data-act="passportClose">Закрыть</button><span class="grow"></span><button class="btn" data-act="labelPrint" data-serial="${esc(t.serial)}">Этикетка Niimbot</button><button class="btn primary" data-act="passportPrint">${ic('download')}Печать</button></div>
  </div>`;
  if (!dl.open) dl.showModal();
}

/* ===== Кассеты ===== */
RENDER.tapes = async () => {
  const root = $('#v-tapes');
  if (!S.loaded) { root.innerHTML = '<div class="empty-state"><span class="spin"></span> Загрузка…</div>'; return; }
  if (!S.tapeSel || !tapeBySerial(S.tapeSel)) S.tapeSel = S.tapes.length ? S.tapes[S.tapes.length - 1].serial : null;
  const c = cart(), unassigned = c && c.serial && !c.registered ? c : null;
  root.innerHTML = `<div class="cmdbar" id="tapebar"><span class="muted">Выберите кассету на полке</span></div>${S.series.map(s => seriesBlock(s, true, S.tapeSel)).join('') || '<div class="empty-state">Серий ещё нет. <button class="link" data-act="newSeries">Создать серию</button></div>'}
    ${unassigned ? `<div class="note warn" style="margin-bottom:20px">${ICON_WARN}<div>В приводе кассета ${esc(unassigned.serial)} без метки HOVA. <button class="link" data-act="init" data-series="">Инициализировать</button></div></div>` : ''}
    <div class="sec" id="tapedetail"></div>`;
  await drawTape();
};
async function drawTape() {
  const el = $('#tapedetail'); if (!el) return;
  if (!S.tapeSel) { el.innerHTML = ''; return; }
  let t;
  try { t = await GET('/tapes/' + encodeURIComponent(S.tapeSel)); } catch (e) { el.innerHTML = ''; return; }
  S.tapeInfo = t;
  const pct = Math.round(t.bytes_written / capOf(t) * 100), busy = isRunning(S.job), drv = t.in_drive && !busy;
  const d = daysAgo(t.last_verified), rm = (S.st && S.st.reminders) || {};
  const rt = t.last_restore_test, rtDays = rt ? daysAgo(rt.ts) : null, rtLimit = rm.restore_test_days || 0, wearWarn = rm.wear_warn_uses || 0;
  const bar = $('#tapebar');
  if (bar) bar.innerHTML = `<span class="cmdtitle"><b>${esc(t.label)}</b> <span class="muted">${t.in_drive ? 'в приводе' : 'на полке'}</span></span><span class="sep"></span><button class="btn primary" data-act="verifyTape" ${drv ? '' : 'disabled title="Кассеты нет в приводе"'}>Проверить кассету</button>
      <button class="btn" data-act="sampleVerify" ${drv ? '' : 'disabled'} title="Читает 3 случайных сеанса: быстро проверить старую ленту">Выборочно</button>
      <button class="btn" data-act="restoreTest" ${drv ? '' : 'disabled'} title="Восстановить несколько случайных файлов во временную папку и сверить хеши">Тест восстановления</button>
      <button class="btn" data-act="catCopy" ${drv ? '' : 'disabled'}>Копия каталога</button>
      <button class="btn" data-act="pollDrive" ${drv ? '' : 'disabled'} title="Снять показатели здоровья кассеты и привода сейчас">Снять показатели</button>
      <button class="btn" data-act="passport" title="Лист с данными кассеты для печати и штрихкод метки">Паспорт</button>
      <span class="grow"></span><button class="btn danger" data-act="init" data-series="${esc(t.series)}" data-force="1" ${drv ? '' : 'disabled'}>Инициализировать заново…</button>`;
  el.innerHTML = `<div class="cols tape"><div><h3 style="font-size:26px;margin-bottom:6px">${esc(t.label)} <span class="muted ser" style="font:400 15px var(--sans)">${esc(t.serial)}</span></h3>
    <div style="margin:6px 0 14px"><span class="chip info">серия ${esc(t.series)}</span> ${t.full ? '<span class="chip warn">заполнена</span>' : t.in_drive ? '<span class="chip ok">в приводе</span>' : '<span class="chip">на полке</span>'}</div>
    <div class="blank"><div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">Заполнение</div><div class="val col"><div class="meter ${t.full ? 'warn' : ''}"><i style="width:${Math.min(100, pct)}%"></i></div><span>${fmtBytes(t.bytes_written)} из ${fmtBytes(capOf(t))} · ${pct} %</span></div></div>
      <div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">Инициализирована</div><div class="val">${fmtDate(t.initialized_at)}</div></div>
      <div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">Файлов</div><div class="val">${nf.format(t.files)}</div></div>
      <div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">Ошибки</div><div class="val">${t.errors || 'нет'}</div></div>
      <div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">Использований<small>Сколько раз кассету загружали для записи, проверки и чтения</small></div><div class="val">${t.passes || 0}${wearWarn > 0 && (t.passes || 0) >= wearWarn ? ' <span class="chip warn">много</span>' : ''}</div></div>
      <div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">Проверка восстановлением</div><div class="val">${rt ? fmtDate(rt.ts) + ' <span class="chip ' + (rt.ok ? 'ok' : 'bad') + '">' + (rt.ok ? 'пройдена' : 'не пройдена') + '</span>' : 'ещё не проводилась'}${rtDays != null && rtLimit > 0 && rtDays > rtLimit ? ' <span class="chip warn">давно</span>' : ''}</div></div>
      <div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">Последняя проверка</div><div class="val">${t.last_verified ? fmtDate(t.last_verified) + (rm.verify_days > 0 && d > rm.verify_days ? ' <span class="chip warn">давно</span>' : '') : 'ещё не проверялась'}</div></div></div>
    ${healthBlock(t)}
  </div>
    <div><h3 style="font-size:21px;margin-bottom:8px">Сеансы на ленте</h3><table><thead><tr><th>№</th><th>Тип</th><th class="r">Объект</th><th class="r">Размер</th><th>Статус</th><th>Когда</th></tr></thead><tbody>
    ${t.sessions.map(x => `<tr><td>${x.id}</td><td>${{label: 'метка', data: 'данные', catalog: 'каталог'}[x.kind] || x.kind}</td><td class="r">${nf.format(x.start_obj)}</td><td class="r">${fmtBytes(x.nbytes)}</td><td><span class="chip ${x.status === 'verified' ? 'ok' : x.status === 'failed' ? 'bad' : x.status === 'erased' ? '' : 'info'}">${{verified: 'проверен', done: 'записан', failed: 'ошибка', erased: 'стёрт', open: 'не завершён'}[x.status] || x.status}</span></td><td class="nowrap">${fmtDate(x.finished_at || x.started_at)}</td></tr>`).join('')}</tbody></table></div></div>`;
}
async function initDlg(series, force) {
  if (T().state !== 'ready') { toast('В приводе нет кассеты или привод недоступен', 'bad'); return; }
  const c = cart() || {};
  const sel = series || (S.series[0] || {}).name;
  if (!sel) { toast('Сначала создайте серию', 'bad'); return; }
  const r = await modal({title: 'Инициализировать кассету', ok: 'Инициализировать', danger: !!force, check: f => !f.force || (f.confirm || '').trim().toUpperCase() === 'СТЕРЕТЬ',
    onChange: f => { const w = f.querySelector('#initconf'); if (w) w.hidden = !f.elements.force.checked; },
    html: `<p class="muted">Метка записывается на ленту и в каталог. Кассета ${esc(c.serial || '')} в приводе навсегда закрепляется за выбранной серией.</p>
    <label class="field">Серия<select name="series">${S.series.map(s => `<option ${s.name === sel ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select></label>
    <label class="field">Метка кассеты<input type="text" name="label" placeholder="подставится автоматически" autocomplete="off"><small>Например GEO-003. Если оставить пустой, номер подставится сам.</small></label>
    <label class="check"><input type="checkbox" name="force" ${force ? 'checked' : ''}><span>На кассете есть данные — стереть их<small>Данные будут потеряны. Если кассета уже есть в каталоге, её записи станут стёртыми.</small></span></label>
    <label class="field" id="initconf"><span>Для стирания введите слово СТЕРЕТЬ</span><input type="text" name="confirm" autocomplete="off"></label>`});
  if (!r) return;
  await startJob('init', {series: r.series, label: (r.label || '').trim() || undefined, force: !!r.force});
}

/* ===== Привод ===== */
RENDER.drive = () => {
  const root = $('#v-drive'), tab = S.drive.tab;
  root.innerHTML = `<div class="tabs" role="tablist">${[['state', 'Состояние'], ['clean', 'Чистки'], ['bench', 'Замер скорости']].map(([k, n]) => `<button role="tab" aria-selected="${tab === k}" data-act="driveTab" data-t="${k}">${n}</button>`).join('')}</div><div id="drivebody"></div>`;
  if (tab === 'state') loadDriveState(); else if (tab === 'clean') loadClean(); else drawBench();
};
async function loadDriveState() {
  try { const r = await GET('/drive'); S.drive.journal = r.journal; } catch (e) { /* журнал не обязателен */ }
  await loadEnv();
  drawDriveState();
}
let driveKey = '';
const driveSig = () => JSON.stringify(Object.assign({}, T(), {ts: 0}));
function updateDriveState() { if (driveSig() !== driveKey) drawDriveState(); }
function drawDriveState() {
  const body = $('#drivebody'); if (!body) return;
  const t = T(), d = t.drive || {}, c = t.cartridge || {}, st = t.stats || {}, flags = t.tapealert || [];
  driveKey = driveSig();
  const row = (k, v, small) => `<div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">${k}${small ? `<small>${small}</small>` : ''}</div><div class="val">${v}</div></div>`;
  body.innerHTML = `<div class="cols even"><div class="blank"><h4 style="padding-top:0;border-bottom:1px solid var(--line)">Привод</h4>
    ${row('Состояние', esc(STATE_TXT[t.state] || t.state) + (t.error ? ` <span class="muted small">${esc(t.error)}</span>` : ''))}
    ${row('Модель', esc(((d.vendor || '') + ' ' + (d.product || '')).trim() || '—'))}${row('Серийный номер', `<span class="ser">${esc(d.serial || '—')}</span>`)}
    ${row('Прошивка', esc(d.revision || '—'))}
    ${row('Кассета', c.serial ? `<b class="ser">${esc(c.label || '—')}</b> <span class="muted ser">${esc(c.serial)}</span>` : 'нет')}
    ${row('Температура', typeof t.temperature === 'number' ? t.temperature + ' °C' : '—')}
    ${row('Остаток на кассете', c.free_bytes != null ? fmtBytes(c.free_bytes) + ' из ' + fmtBytes(c.capacity_bytes || CAP_DEFAULT) : '—', 'По данным MAM')}
    <div class="row-actions"><button class="btn" data-act="pollDrive" ${isRunning(S.job) ? 'disabled' : ''}>Опросить привод и записать в журнал</button><button class="btn" data-act="probe" ${isRunning(S.job) ? 'disabled' : ''}>Диагностика чтения</button></div></div>
    <div><h3 style="font-size:21px;margin-bottom:10px">Счётчики привода</h3><table><tbody>
      <tr><td>Загрузок кассет</td><td class="r"><b>${st.loads != null ? nf.format(st.loads) : '—'}</b></td></tr><tr><td>Чисток</td><td class="r"><b>${st.cleaning_ops != null ? st.cleaning_ops : '—'}</b></td></tr>
      <tr><td>Часов под питанием</td><td class="r"><b>${st.power_on_hours != null ? nf.format(st.power_on_hours) : '—'}</b></td></tr><tr><td>Часов движения ленты</td><td class="r"><b>${st.motion_hours != null ? nf.format(st.motion_hours) : '—'}</b></td></tr></tbody></table>
      <h3 style="font-size:21px;margin:26px 0 10px">Сигналы TapeAlert</h3>
      <div class="note ${flags.length ? 'bad' : 'ok'}">${flags.length ? ICON_WARN : ICON_OK}<div>${flags.length ? 'Активные флаги: ' + flags.join(', ') + (flags.some(f => CLEAN.includes(f)) ? '. Нужна чистка привода.' : '.') : 'Активных сигналов нет. Флаги чистки 20–23 не подняты.'}</div></div>
      ${S.drive.env ? `<h3 style="font-size:21px;margin:26px 0 10px">Проверка окружения</h3><ul class="attn">${S.drive.env.checks.map(x => `<li><svg class="ic ${x.level === 'ok' ? 'okc' : x.level === 'warn' ? 'warn' : 'warn'}" viewBox="0 0 24 24">${x.ok ? '<circle cx="12" cy="12" r="9"/><path d="m8 12.5 3 3 5-6"/>' : '<path d="M12 3 2 20h20zM12 10v5M12 18h.01"/>'}</svg><div>${esc(x.text)}</div><span></span></li>`).join('')}</ul>` : ''}</div></div>
    <div class="sec"><header><h3>Журнал привода</h3><span class="muted small">Строка добавляется после каждой записи и по кнопке выше</span></header>
    <table><thead><tr><th>Когда</th><th>Сигналы</th><th class="r">Часов</th><th class="r">Загрузок</th><th class="r">Чисток</th></tr></thead><tbody>
    ${S.drive.journal.map(r => `<tr><td class="nowrap">${fmtDate(r.ts)}</td><td>${r.tapealert.length ? `<span class="chip warn">${r.tapealert.join(', ')}</span>` : '<span class="muted">нет</span>'}</td><td class="r">${r.power_on_hours != null ? nf.format(r.power_on_hours) : '—'}</td><td class="r">${r.load_count != null ? r.load_count : '—'}</td><td class="r">${r.cleaning_ops != null ? r.cleaning_ops : '—'}</td></tr>`).join('') || '<tr><td colspan="5" class="muted">Записей пока нет</td></tr>'}</tbody></table></div>`;
}
async function loadClean() {
  try { S.drive.cleanings = (await GET('/cleanings')).cleanings; } catch (e) { /* пусто */ }
  const body = $('#drivebody'); if (!body) return;
  const last = S.drive.cleanings[0];
  body.innerHTML = `<div class="cols even"><div><h3 style="font-size:21px;margin-bottom:10px">История чисток</h3><table><thead><tr><th>Когда</th><th>Кассета</th><th class="r">Осталось циклов</th><th>Как замечена</th></tr></thead><tbody>
    ${S.drive.cleanings.map(c => `<tr><td class="nowrap">${fmtDate(c.ts)}</td><td class="ser">${esc(c.cartridge_serial || '—')}</td><td class="r">${c.remaining_cycles != null ? c.remaining_cycles : '—'}</td><td>${esc(c.notes || 'вручную')}</td></tr>`).join('') || '<tr><td colspan="4" class="muted">Чисток пока не записано</td></tr>'}</tbody></table></div>
    <div class="summary"><h3>Записать чистку</h3><p class="muted small" style="margin-bottom:12px">Привод сам не называет серийник чистящей кассеты, поэтому его вводят вручную. Чистку по счётчику программа заметит сама и добавит строку.</p>
    <div style="display:grid;gap:12px"><label>Серийный номер чистящей кассеты<br><input type="text" id="cl-ser" value="${esc(last && last.cartridge_serial || '')}" style="width:100%"></label>
    <label>Осталось циклов<br><input type="number" id="cl-rem" min="0" style="width:120px"></label><label>Заметка<br><input type="text" id="cl-note" placeholder="Необязательно" style="width:100%"></label>
    <button class="btn primary" data-act="saveClean" style="justify-self:start">Записать чистку</button></div></div></div>`;
}
const BENCH_RE = /Блок\s+(.+?):\s+запись\s+(\d+)\s+МиБ\/с.*?чтение\s+(\d+)\s+МиБ\/с/;
function drawBench() {
  const body = $('#drivebody'); if (!body) return;
  const b = S.drive.bench, running = S.job && S.job.kind === 'bench' && isRunning(S.job);
  body.innerHTML = `<div class="note bad">${ICON_WARN}<div><b>Замер стирает кассету.</b> Вставьте пустую или ненужную кассету. Данные на ней будут потеряны, а после замера кассету нужно инициализировать заново.</div></div>
  <div class="cols bench sec" style="margin-top:22px"><div class="blank">
    <div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">Размеры блока</div><div class="val" style="gap:16px">${[['256k', '256 КиБ', 1], ['512k', '512 КиБ', 1], ['1m', '1 МиБ', 0], ['2m', '2 МиБ', 0]].map(([v, n, on]) => `<label class="check"><input type="checkbox" name="bs" value="${v}" ${on ? 'checked' : ''}>${n}</label>`).join('')}</div></div>
    <div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">Объём на размер</div><div class="val"><input type="number" id="bench-mb" value="4096" min="64" style="width:110px"> МиБ</div></div>
    <div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">Данные<small>Нули сжимаются приводом и завышают скорость</small></div><div class="val"><select id="bench-data"><option value="random">Случайные</option><option value="zeros">Нули</option></select></div></div>
    <div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">Подтверждение<small>Введите слово СТЕРЕТЬ</small></div><div class="val"><input type="text" id="benchconfirm" style="width:140px" autocomplete="off" aria-label="Подтверждение"><button class="btn danger" data-act="benchGo" id="benchgo" disabled>Начать замер</button></div></div>
    <div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">Послойный замер записи<small>Показывает, где теряется скорость: лента, поток записи, tar и хеш, чтение папки. Тоже стирает кассету</small></div><div class="val col"><label>Папка для последнего слоя (серия)<br><select id="layer-series"><option value="">без чтения папки</option>${S.series.map(s => `<option>${esc(s.name)}</option>`).join('')}</select></label><div><button class="btn danger" data-act="layerGo" id="layergo" disabled>Запустить послойный замер</button></div></div></div>${S.drive.layers ? `<div class="row" style="grid-template-columns:170px minmax(0,1fr)"><div class="cap">Результат послойного замера</div><div class="val col"><div class="loglines">${esc(S.drive.layers.join('\n'))}</div></div></div>` : ''}</div>
  <div><h3 style="font-size:21px;margin-bottom:4px">Последний замер</h3><div class="small muted" style="margin-bottom:12px">${running ? '<span class="spin"></span> Идёт замер…' : b ? fmtDate(b.ts) : 'Замеров ещё не было'}</div>
    ${b ? b.rows.map(r => r.w ? `<div class="bar2"><b>${esc(r.bs)}</b><div><div class="meter"><i style="width:${Math.min(100, r.w / 1.9)}%"></i></div><div class="meter ok" style="margin-top:4px"><i style="width:${Math.min(100, r.r / 1.9)}%"></i></div></div><span class="small">${r.w} / ${r.r}</span></div>` : `<div class="bar2"><b>${esc(r.bs)}</b><span class="small muted" style="grid-column:2/4">недоступен</span></div>`).join('') + '<div class="small muted" style="margin-top:6px">Первая полоса — запись, вторая — чтение, МиБ/с</div>' : ''}</div></div>`;
}
function onBenchDone(j) {
  const rows = [];
  for (const e of S.events) {
    if (e.t !== 'log') continue;
    const m = BENCH_RE.exec(e.line), f = /Блок\s+(.+?):\s+не работает/.exec(e.line);
    if (m) rows.push({bs: m[1].trim(), w: +m[2], r: +m[3]}); else if (f) rows.push({bs: f[1].trim(), w: 0, r: 0});
  }
  S.drive.bench = {ts: new Date().toISOString(), rows}; store('hova-bench', S.drive.bench);
}

/* ===== Журнал ===== */
RENDER.log = () => {
  const l = S.log;
  $('#v-log').innerHTML = `<div class="toolbar"><div class="seg">${[['', 'Все'], ['warn', 'Предупреждения'], ['bad', 'Ошибки']].map(([k, n]) => `<button aria-pressed="${l.level === k}" data-act="logLevel" data-l="${k}">${n}</button>`).join('')}</div>
    <div class="grow">${ic('catalog')}<input type="text" id="logq" value="${esc(l.q)}" placeholder="Поиск по журналу" aria-label="Поиск по журналу"></div>
    <button class="btn" data-act="logSave">Сохранить журнал</button><button class="btn" data-act="report">Отчёт по фонду</button></div>
    <table><thead><tr><th>Время</th><th>Уровень</th><th>Операция</th><th>Сообщение</th></tr></thead><tbody id="logt"></tbody></table>`;
  loadLog();
};
async function loadLog() {
  const l = S.log;
  try { l.rows = (await GET('/log?' + new URLSearchParams({level: l.level, q: l.q, limit: 500}))).log; } catch (e) { toast(e.message, 'bad'); }
  const tb = $('#logt'); if (!tb) return;
  tb.innerHTML = l.rows.map(r => `<tr><td class="nowrap">${fmtDate(r.ts)}</td><td><span class="chip ${r.level === 'ok' ? 'ok' : r.level}">${LV[r.level]}</span></td><td>${esc(r.op)}</td><td>${esc(r.msg)}</td></tr>`).join('') || '<tr><td colspan="4"><div class="empty-state">Записей нет.</div></td></tr>';
}
function download(name, text, type) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['\ufeff' + text], {type: type || 'text/plain;charset=utf-8'}));
  a.download = name; document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
function report() {
  const out = ['HOVA: отчёт по фонду, ' + fmtD(new Date()), ''];
  for (const s of S.series) {
    out.push(`Серия ${s.name}${s.description ? ' (' + s.description + ')' : ''}: кассет ${s.tapes.length}, записано ${fmtBytes(s.bytes_written)}, файлов ${nf.format(s.files)}`);
    out.push('  Источники: ' + (s.sources.join('; ') || 'не заданы'));
    for (const t of s.tapes) out.push(`  ${t.label}  ${t.serial}  ${fmtBytes(t.bytes_written)} из ${fmtBytes(capOf(t))}${t.full ? '  [ЗАПОЛНЕНА]' : ''}  проверка: ${t.last_verified ? fmtDate(t.last_verified) : 'нет'}`);
    out.push('');
  }
  download('hova-report-' + new Date().toISOString().slice(0, 10) + '.txt', out.join('\r\n'));
}

/* ===== Настройки ===== */
RENDER.settings = async () => {
  const root = $('#v-settings');
  try { S.settings = await GET('/settings'); S.backups = (await GET('/backups')); } catch (e) { toast(e.message, 'bad'); return; }
  const s = S.settings, def = store('hova-defaults') || {session_gb: 100, buffer_mb: 256, read_threads: 4}, th = store('hova-theme') || 'auto';
  const sec = S.setSec || 'drive';
  root.innerHTML = `<div class="setgrid"><nav class="setnav" aria-label="Разделы настроек"><button data-act="setSec" data-s="drive" aria-current="${sec === 'drive' ? 'true' : 'false'}">${ic('drive')}<span>Привод</span></button><button data-act="setSec" data-s="write" aria-current="${sec === 'write' ? 'true' : 'false'}">${ic('write')}<span>Запись</span></button><button data-act="setSec" data-s="notify" aria-current="${sec === 'notify' ? 'true' : 'false'}">${ic('bell')}<span>Напоминания</span></button><button data-act="setSec" data-s="catalog" aria-current="${sec === 'catalog' ? 'true' : 'false'}">${ic('files')}<span>Каталог и копии</span></button><button data-act="setSec" data-s="look" aria-current="${sec === 'look' ? 'true' : 'false'}">${ic('eye')}<span>Оформление</span></button><button data-act="setSec" data-s="app" aria-current="${sec === 'app' ? 'true' : 'false'}">${ic('power')}<span>Программа</span></button><button data-act="setSec" data-s="dev" aria-current="${sec === 'dev' ? 'true' : 'false'}">${ic('bolt')}<span>Проверка и диагностика</span></button></nav><div class="setbody"><section class="setsec" data-sec="drive" ${sec === 'drive' ? '' : 'hidden'}><div class="sethead"><h3>Привод</h3><p class="muted">Ленточное устройство и как часто программа его опрашивает.</p></div><div class="blank">
    <div class="row"><div class="cap">Устройство<small>Путь ленточного привода в Windows</small></div><div class="val"><input type="text" id="set-device" value="${esc(s.device)}" style="width:220px"></div></div>
    <div class="row"><div class="cap">Размер блока<small>Ограничен адаптером и драйвером</small></div><div class="val">${Math.round(s.block_size / 1024)} КиБ <span class="chip">зафиксирован</span></div></div>
    <div class="row"><div class="cap">Опрос привода<small>Как часто обновлять шапку, когда нет заданий</small></div><div class="val"><input type="number" id="set-poll" min="2" value="${s.poll_seconds}" style="width:90px"> с</div></div>
    <div class="row"><div class="cap">Монитор на ESP32<small>Круглый экран с ходом записи, подключается по USB (COM-порт). Прошивка: папка firmware/hova_display</small></div><div class="val col"><label class="check"><input type="checkbox" id="set-dsp" ${s.display_enabled ? 'checked' : ''}><span>Выводить состояние на монитор</span></label><div><input type="text" id="set-dspport" value="${esc(s.display_port || 'auto')}" style="width:110px" placeholder="auto"> <span class="small muted">auto или COM5</span> <button class="btn sm" data-act="displayCheck">Проверить связь</button></div><div><select id="set-dspth">${['Кольцо', 'Бобины', 'Радар', 'График скорости', 'Ёмкость', 'По кругу (каждые 12 с)'].map((n, i) => `<option value="${i}" ${(+s.display_theme || 0) === i ? 'selected' : ''}>${n}</option>`).join('')}</select> <span class="small muted">шаблон экрана</span></div></div></div>
    <div class="row"><div class="cap">Принтер этикеток<small>Термопринтер Niimbot B1 Pro по USB: этикетки кассет</small></div><div class="val col"><div><input type="text" id="set-lblport" value="${esc(s.label_port || 'auto')}" style="width:110px" placeholder="auto"> <span class="small muted">auto или COM5</span> <button class="btn sm" data-act="labelCheck">Проверить принтер</button> <button class="btn sm" data-act="labelTest">Пробная печать</button></div><div>Плотность <input type="number" id="set-lbldens" min="1" max="5" value="${s.label_density || 3}" style="width:70px"> <span class="small muted">1-5</span> &nbsp; Этикетка <input type="number" id="set-lblw" min="20" max="50" value="${s.label_width_mm || 50}" style="width:70px"> × <input type="number" id="set-lblh" min="20" max="50" value="${s.label_height_mm || 30}" style="width:70px"> <span class="small muted">мм</span></div><label class="check"><input type="checkbox" id="set-lblinit" ${s.label_after_init !== false ? 'checked' : ''}><span>Предлагать напечатать этикетку после инициализации кассеты</span></label></div></div>
    </div></section><section class="setsec" data-sec="write" ${sec === 'write' ? '' : 'hidden'}><div class="sethead"><h3>Запись</h3><p class="muted">Значения по умолчанию для новых серий. У каждой серии их можно изменить отдельно.</p></div><div class="blank">
    <div class="row"><div class="cap">Сеанс, ГиБ</div><div class="val"><input type="number" id="def-sess" min="1" value="${def.session_gb}" style="width:110px"></div></div>
    <div class="row"><div class="cap">Буфер чтения, МиБ</div><div class="val"><input type="number" id="def-buf" min="16" value="${def.buffer_mb}" style="width:110px"></div></div>
    <div class="row"><div class="cap">Потоки для мелких файлов</div><div class="val"><input type="number" id="def-thr" min="1" max="16" value="${def.read_threads}" style="width:110px"></div></div>
    </div></section><section class="setsec" data-sec="notify" ${sec === 'notify' ? '' : 'hidden'}><div class="sethead"><h3>Напоминания и уведомления</h3><p class="muted">Когда программа напомнит о проверках и как сообщит, что долгая операция закончилась.</p></div><div class="blank">
      <h4 style="padding-top:0">Напоминания на «Фонде»</h4>
      <div class="row"><div class="cap">Проверка кассеты<small>Через сколько дней предложить перечитать сеансы и сверить хеши. 0 — не напоминать</small></div><div class="val"><input type="number" id="set-vdays" min="0" value="${s.verify_days}" style="width:90px"> дн.</div></div>
      <div class="row"><div class="cap">Проверка восстановлением<small>Через сколько дней предложить восстановить несколько случайных файлов. 0 — не напоминать</small></div><div class="val"><input type="number" id="set-rdays" min="0" value="${s.restore_test_days}" style="width:90px"> дн.</div></div>
      <div class="row"><div class="cap">Износ кассеты<small>Предупредить, когда кассету использовали столько раз. 0 — не предупреждать</small></div><div class="val"><input type="number" id="set-wear" min="0" value="${s.wear_warn_uses}" style="width:90px"> раз</div></div>
      <h4>Уведомления о завершении</h4>
      <div class="row"><div class="cap">О чём сообщать<small>Короткие операции (меньше 20 секунд) не сообщаются</small></div><div class="val col">
        ${[['done', 'Операция завершена'], ['failed', 'Ошибка'], ['needs_tape', 'Нужна новая кассета']].map(([k, n]) => `<label class="check"><input type="checkbox" id="nev-${k}" ${(s.notify_events || []).includes(k) ? 'checked' : ''}><span>${n}</span></label>`).join('')}</div></div>
      <div class="row"><div class="cap">Окно Windows<small>Всплывающее уведомление на этом компьютере. По RDP его видно в сеансе, где запущена программа</small></div><div class="val"><label class="check"><input type="checkbox" id="set-nwin" ${s.notify_windows ? 'checked' : ''}><span>Показывать уведомления</span></label></div></div>
      <div class="row"><div class="cap">Telegram<small>Сообщения приходят в чат с вашим ботом. Токен хранится только в настройках на этом компьютере. В сообщении нет имён файлов</small></div><div class="val col">
        <label class="field"><span class="small muted">Токен бота (от @BotFather)</span><input type="text" id="set-ntoken" value="${esc(s.notify_telegram_token || '')}" autocomplete="off" placeholder="123456:ABC…"></label>
        <label class="field"><span class="small muted">Номер чата</span><input type="text" id="set-nchat" value="${esc(s.notify_telegram_chat || '')}" autocomplete="off" placeholder="например 123456789"></label>
        <div class="small muted">Пусто — Telegram не используется. Сообщения уходят на api.telegram.org.</div></div></div>
      <div class="row"><div class="cap">Проверка<small>Сначала сохраните настройки</small></div><div class="val"><button class="btn" data-act="notifyTest">Отправить тестовое уведомление</button></div></div>
    </div></section><section class="setsec" data-sec="catalog" ${sec === 'catalog' ? '' : 'hidden'}><div class="sethead"><h3>Каталог и копии</h3><p class="muted">Где лежит каталог, как он копируется и как его вернуть, если он потерян.</p></div><div class="blank"><h4 style="padding-top:0">Каталог</h4><div class="row"><div class="cap">Файл каталога<small>Меняйте только если переносите каталог</small></div><div class="val"><input type="text" id="set-catalog" value="${esc(s.catalog)}" style="width:100%;max-width:520px"></div></div>
    <div class="row"><div class="cap">Копия на ленте<small>Пишется после каждого запуска записи</small></div><div class="val"><span class="chip ok">включена</span></div></div>
    <h4>Копии и восстановление</h4>
    <div class="row"><div class="cap">Копии на этом компьютере<small>Делаются после записи и раз в сутки, хранятся 7 последних</small></div><div class="val col">
      ${(S.backups && S.backups.backups.length) ? `<ul class="srclist">${S.backups.backups.slice(0, 5).map(b => `<li><span>${esc(b.name)}</span><span class="muted small">${fmtDate(b.ts)} · ${fmtBytes(b.size)}</span></li>`).join('')}</ul>` : '<span class="muted">пока нет</span>'}
      <div class="small muted">${S.backups ? esc(S.backups.dir) : ''}</div>
      <div><button class="btn sm" data-act="backupNow">Сделать копию сейчас</button></div></div></div>
    <div class="row"><div class="cap">Каталог потерян?<small>Копия каталога пишется на каждую кассету после записи</small></div><div class="val col"><div><button class="btn" data-act="recoverCatalog">Достать каталог с кассеты…</button></div></div></div>
    ${flSettingsHTML(s)}
    </div></section><section class="setsec" data-sec="look" ${sec === 'look' ? '' : 'hidden'}><div class="sethead"><h3>Оформление</h3><p class="muted">Внешний вид окна.</p></div><div class="blank"><div class="row"><div class="cap">Тема</div><div class="val"><div class="seg">${[['light', 'Светлая'], ['dark', 'Тёмная'], ['auto', 'Как в системе']].map(([k, n]) => `<button aria-pressed="${th === k}" data-act="themeSet" data-th="${k}">${n}</button>`).join('')}</div></div></div>
      <div class="row"><div class="cap">Цвет темы<small>Основной цвет кнопок, меню и подсветки; сам подбирается под светлую и тёмную тему</small></div><div class="val"><div class="swatches">${ACCENTS.map(([c, n]) => `<button class="sw" style="--c:${c}" title="${n}" aria-label="${n}" aria-pressed="${(store('hova-accent') || '#D6006F').toUpperCase() === c}" data-act="accentSet" data-c="${c}"></button>`).join('')}<input type="color" id="set-accent" title="Свой цвет" value="${store('hova-accent') || '#D6006F'}"></div></div></div>
      <div class="row"><div class="cap">Фон<small>Узор за панелями окна</small></div><div class="val"><div class="seg">${BGS.map(([k, n]) => `<button aria-pressed="${(store('hova-bg') || 'glow') === k}" data-act="bgSet" data-b="${k}">${n}</button>`).join('')}</div></div></div>
    </div></section><section class="setsec" data-sec="app" ${sec === 'app' ? '' : 'hidden'}><div class="sethead"><h3>Программа</h3><p class="muted">Работа программы и выход.</p></div><div class="blank"><h4 style="padding-top:0">Работа программы</h4>
    <div class="row"><div class="cap">Закрытие окна<small>Закрытие окна не завершает программу: HOVA остаётся значком в трее (справа внизу, у часов). Открыть окно снова: двойной щелчок по значку. Завершить: «Выйти» в окне или в меню значка</small></div><div class="val"><span class="muted">Работает в трее</span></div></div>
    <h4>О программе</h4><div class="row"><div class="cap">Версия и сведения<small>HOVA ${esc(S.st ? S.st.version : '')}. Описание, версии, пути и привод в одном окне</small></div><div class="val"><button class="btn" data-act="about">О программе…</button></div></div>
    <div class="row"><div class="cap">Выход<small>Закрытие окна не останавливает программу: она завершится сама через время автовыхода</small></div><div class="val"><button class="btn" data-act="quit">Выйти из программы</button></div></div></div></section><section class="setsec" data-sec="dev" ${sec === 'dev' ? '' : 'hidden'}><div class="sethead"><h3>Проверка и диагностика</h3><p class="muted">Инструменты для проверки без риска и для разбора проблем. В обычной работе не нужны.</p></div><div class="blank"><h4 style="padding-top:0">Проверка смены кассеты</h4>
    <div class="row"><div class="cap">Тестовый предел кассеты, ГиБ<small>Программа будет считать кассету заполненной после этого объёма. Так смена кассеты проверяется за минуты, а не за часы. Для рабочей записи оставьте пустым</small></div><div class="val"><input type="number" id="set-limit" min="0.1" step="any" value="${s.limit_gb == null ? '' : s.limit_gb}" placeholder="выключен" style="width:110px"></div></div>
    <h4>Проверка без привода</h4><div class="row"><div class="cap">Эмулятор ленты<small>Образ ленты в файле вместо привода — для проверки настроек</small></div><div class="val"><input type="text" id="set-emu" value="${esc(s.emulator || '')}" placeholder="пусто — реальный привод" style="width:100%;max-width:520px"></div></div>
    <h4>Диагностика</h4>
    <div class="row"><div class="cap">Архив для разбора проблем<small>Версия, настройки, состояние привода, журнал и счётчики каталога. Имён и путей файлов нет</small></div><div class="val"><button class="btn" data-act="diagDownload">Собрать диагностику</button></div></div>
    </div></section></div></div>
    <div class="savebar"><span class="small muted">Изменения вступают в силу после сохранения</span><span class="grow"></span><button class="btn primary" data-act="settingsSave">Сохранить настройки</button></div>`;
};

/* ===== Действия ===== */
const ACT = {
  go: d => go(d.v),
  newSeries: () => newSeriesDlg(),
  selSeries: d => { S.serSel = d.name; S.serEdit = null; render(); },
  serAdd: d => { const inp = $('#' + d.input), v = inp.value.trim(); if (!v) return; S.serEdit[d.kind].push(v); render(); },
  serRm: d => { S.serEdit[d.kind].splice(+d.i, 1); render(); },
  serSave: () => serSave(),
  about: async () => {
    const dl = $('#about'); if (!dl) return;
    let a;
    try { a = await GET('/about'); } catch (e) { toast(e.message, 'bad'); return; }
    S.aboutInfo = a;
    const dv = a.drive || {}, drive = [dv.vendor, dv.product, dv.revision].filter(Boolean).join(' ') + (dv.serial ? ' · ' + dv.serial : '');
    const row = (k, v, cls) => `<dt>${k}</dt><dd class="${cls || ''}">${esc(v)}</dd>`;
    dl.innerHTML = `<div class="abt">
      <button class="iconbtn vclose" data-act="aboutClose" aria-label="Закрыть">${ic('x')}</button>
      <div class="abt-head">
        <svg viewBox="0 0 48 48" role="img" aria-label="HOVA" fill="none"><circle cx="24" cy="24" r="19.5" stroke="currentColor" stroke-width="3.4"/><circle cx="24" cy="24" r="10.5" stroke="currentColor" stroke-width="5"/><circle cx="24" cy="24" r="3.4" style="fill:var(--accent)"/><path d="M24 19.6V17.6M27.8 26.2l1.7 1M20.2 26.2l-1.7 1" style="stroke:var(--accent)" stroke-width="2" stroke-linecap="round"/></svg>
        <div><div class="abt-name">${esc(a.name)}</div><div class="abt-tag">${esc(a.tagline)}</div>
          <div class="abt-full">${esc(a.full_name)}</div></div>
        <span class="chip info abt-ver">Версия ${esc(a.version)}</span>
      </div>
      <p class="abt-text">Программа для ручного инкрементального архивирования на ленту LTO. HOVA сама управляет приводом, записывает файлы на ленту обычным архивом tar и ведёт каталог: какие версии каких файлов лежат на какой кассете. Данные разных наборов папок хранятся в отдельных сериях кассет.</p>
      <h4>Версии</h4>
      <dl class="kv abt-kv">${row('Программа', 'HOVA ' + a.version)}${row('Схема каталога', String(a.schema_version))}${row('Формат метки на ленте', a.label_format)}
        ${row('Раскладка на ленте', 'архивы tar (PAX), блок ' + Math.round(a.block_size / 1024) + ' КиБ')}${row('Сборка', a.frozen ? 'установленная программа' : 'запуск из исходников, Python ' + a.python)}${row('Система', a.system)}</dl>
      <h4>Привод</h4>
      <dl class="kv abt-kv">${row('Устройство', drive || (a.emulator ? 'эмулятор ленты' : 'нет ответа'))}${a.emulator ? row('Образ эмулятора', a.emulator, 'path') : ''}</dl>
      <h4>Где лежат данные</h4>
      <dl class="kv abt-kv">${row('Папка данных', a.data_dir, 'path')}${row('Каталог', a.catalog, 'path')}${row('Журнал операций', a.log, 'path')}</dl>
      <h4>Как прочитать ленту без HOVA</h4>
      <p class="abt-text">Каждый сеанс на ленте — обычный tar-архив, а в начале каждой кассеты записан файл README.txt с инструкцией. Если программы нет, ленту можно прочитать стандартными средствами (tar, dd), а каталог восстановить из копии на ленте.</p>
      <div class="pfoot"><button class="btn" data-act="aboutCopy">Скопировать сведения</button><button class="btn" data-act="aboutLog">Открыть журнал</button><span class="grow"></span><button class="btn primary" data-act="aboutClose">Закрыть</button></div>
    </div>`;
    if (!dl.open) dl.showModal();
  },
  aboutClose: () => { const dl = $('#about'); if (dl && dl.open) dl.close(); },
  aboutLog: () => { ACT.aboutClose(); go('log'); },
  aboutCopy: async () => {
    const a = S.aboutInfo; if (!a) return;
    const dv = a.drive || {};
    const text = ['HOVA ' + a.version + ' (' + a.full_name + ')', 'Схема каталога: ' + a.schema_version, 'Формат метки: ' + a.label_format,
      'Блок: ' + Math.round(a.block_size / 1024) + ' КиБ', 'Python: ' + a.python + (a.frozen ? ' (сборка)' : ''), 'Система: ' + a.system,
      'Привод: ' + ([dv.vendor, dv.product, dv.revision, dv.serial].filter(Boolean).join(' ') || (a.emulator ? 'эмулятор' : 'нет ответа')),
      'Папка данных: ' + a.data_dir, 'Каталог: ' + a.catalog].join('\n');
    try { await navigator.clipboard.writeText(text); toast('Сведения скопированы'); } catch (e) { toast('Не удалось скопировать: выделите текст вручную', 'bad'); }
  },
  setSec: d => {
    S.setSec = d.s;
    $$('.setsec').forEach(x => x.hidden = x.dataset.sec !== d.s);
    $$('.setnav button').forEach(x => x.setAttribute('aria-current', x.dataset.s === d.s ? 'true' : 'false'));
    const c = $('.content'); if (c) c.scrollTop = 0;
  },
  exclPreset: d => {
    const e = S.serEdit, p = EXCL_PRESETS.find(x => x.id === d.id); if (!e || !p) return;
    if (presetOn(e.excludes, p)) e.excludes = e.excludes.filter(m => !p.masks.includes(m));
    else p.masks.forEach(m => { if (!e.excludes.includes(m)) e.excludes.push(m); });
    render();
  },
  goneShow: d => { S.cat.gone = true; S.cat.series = d.series; S.cat.q = ''; S.cat.multi = false; go('catalog'); },
  restoreTest: async () => {
    if (await confirmDlg('Проверка восстановлением', 'Программа прочитает с ленты несколько случайных файлов из разных сеансов, восстановит их во временную папку, сверит хеши SHA-256 и удалит. Кассета должна быть в приводе.', 'Проверить')) startJob('restore_test', {files: 3});
  },
  displayCheck: async () => {
    try {
      const d = await GET('/display'), st = d.status, ports = d.ports.map(p => p.port + (p.chip ? ' (' + p.chip + ')' : '')).join(', ') || 'COM-портов нет';
      toast(st.connected ? 'Монитор подключён: ' + st.port : (st.enabled ? 'Нет связи: ' + (st.error || '?') : 'Монитор выключен') + '. Порты: ' + ports, st.connected ? undefined : 'warn');
    } catch (e) { toast(e.message, 'bad'); }
  },
  labelPrint: d => labelDialog(d.serial),
  labelCheck: async () => {
    try {
      const p = await GET('/labels/printer'), i = p.info || {};
      if (p.connected) toast('Принтер ' + (i.model || 'Niimbot') + ' на ' + p.port + ': прошивка ' + (i.soft_version || '?') + ', заряд ' + (i.battery != null ? i.battery + ' %' : '?') + (i.roll_detected ? ', рулон виден' : ', рулон не определён'));
      else toast((p.error || 'Принтер не отвечает') + (p.ports.length ? '' : '. COM-портов Niimbot нет'), 'warn');
    } catch (e) { toast(e.message, 'bad'); }
  },
  labelTest: async () => {
    if (!await confirmDlg('Пробная печать', 'Принтер напечатает одну пробную этикетку (метка GEO-001, штрихкод, дата). Будет израсходована одна этикетка рулона.', 'Напечатать')) return;
    try { await POST('/labels/print', {test: true}); toast('Пробная этикетка напечатана'); } catch (e) { toast(e.message, 'bad'); }
  },
  notifyTest: async () => {
    try {
      const r = await POST('/notify/test');
      const bad = Object.entries(r.results).filter(([, v]) => !v.ok);
      if (bad.length) toast(bad.map(([k, v]) => (k === 'windows' ? 'Windows' : 'Telegram') + ': ' + v.error).join('; '), 'bad');
      else toast('Тестовое уведомление отправлено: ' + Object.keys(r.results).map(k => k === 'windows' ? 'Windows' : 'Telegram').join(', '));
    } catch (e) { toast(e.message, 'bad'); }
  },
  passport: d => openPassport(),
  passportPrint: () => window.print(),
  passportClose: () => { const dl = $('#pass'); if (dl && dl.open) dl.close(); },
  serGo: d => { S.wr.series = d.name; S.wr.plan = null; S.wr.override = false; go('write'); },
  serEditGo: d => { S.serSel = d.name; S.serEdit = null; go('series'); },
  serWrite: () => { S.wr.series = S.serSel; S.wr.plan = null; S.wr.override = false; go('write'); },
  serCopy: async () => {
    const e = S.serEdit, name = e.name + '-COPY';
    try { await POST('/series', {name, prefix: name, description: 'Копия серии ' + e.name, mode: e.mode || (seriesByName(e.name) || {}).mode || 'sync', sources: e.sources, excludes: e.excludes, session_gb: Number(e.session_gb), verify: e.verify, vss: !!e.vss});
      await loadSeries(); S.serSel = name; S.serEdit = null; toast('Создана серия ' + name + ' с теми же источниками'); render(); } catch (err) { toast(err.message, 'bad'); }
  },
  serDel: async () => {
    if (!await confirmDlg('Удалить серию', 'Серия ' + S.serSel + ' будет удалена из каталога. Источники на дисках не затрагиваются.', 'Удалить', true)) return;
    try { await DEL('/series/' + encodeURIComponent(S.serSel)); S.serSel = null; S.serEdit = null; await loadSeries(); render(); } catch (err) { toast(err.message, 'bad'); }
  },
  selTape: d => { S.tapeSel = d.serial; if (S.view === 'fund') { markFundSel(); drawFundInsp(); } else if (S.view === 'tapes') RENDER.tapes(); else go('tapes'); },
  openTape: d => { S.tapeSel = d.serial; go('tapes'); },
  init: d => initDlg(d.series || null, !!d.force),
  verifyTape: async () => { if (await confirmDlg('Проверить кассету', 'Все записанные сеансы будут прочитаны с ленты, хеши сверены с каталогом. Это может занять несколько часов.', 'Проверить')) startJob('verify', {}); },
  quit: async () => {
    if (!await confirmDlg('Выйти из программы', 'HOVA будет остановлена. Пока идёт операция, выйти нельзя.', 'Выйти')) return;
    try {
      await POST('/shutdown');
      S.quit = true; clearTimeout(timer);
      document.body.innerHTML = '<div style="padding:90px 32px;font:700 28px var(--serif)">HOVA остановлена.<div style="font:400 15px var(--sans);margin-top:10px;color:var(--ink2)">Это окно можно закрыть.</div></div>';
      setTimeout(() => window.close(), 400);
    } catch (e) { toast(e.message, 'bad'); }
  },
  catCopy: () => startJob('catalog_copy', {}),
  sampleVerify: async () => { if (await confirmDlg('Выборочная проверка', 'Будут прочитаны 3 случайных сеанса кассеты и сверены хеши. Так можно быстро проверить старую ленту.', 'Проверить')) startJob('verify', {sample: 3}); },
  backupNow: async () => { try { await POST('/backups'); toast('Копия каталога сохранена'); RENDER.settings(); } catch (e) { toast(e.message, 'bad'); } },
  diagDownload: async () => {
    try {
      const r = await fetch('/api/diagnostics', {headers: {'X-HOVA-Token': TOKEN}});
      if (!r.ok) throw new Error('Ошибка ' + r.status);
      const a = document.createElement('a');
      a.href = URL.createObjectURL(await r.blob()); a.download = 'hova-diagnostics-' + new Date().toISOString().slice(0, 10) + '.zip';
      document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 3000);
    } catch (e) { toast(e.message, 'bad'); }
  },
  recoverCatalog: async () => {
    if (T().state !== 'ready') { toast('Вставьте кассету с копией каталога', 'bad'); return; }
    const r = await modal({title: 'Достать каталог с кассеты', ok: 'Достать', html: `<p class="muted">Программа найдёт на кассете в приводе последнюю копию каталога. Самая свежая кассета серии содержит каталог всех серий на момент последней записи.</p>
      <label class="check"><input type="radio" name="mode" value="save" checked><span>Сохранить файл рядом с каталогом<small>Безопасно: рабочий каталог не меняется</small></span></label>
      <label class="check"><input type="radio" name="mode" value="replace"><span>Заменить рабочий каталог<small>Прежний сохранится рядом (.bak). Нужно, если каталог потерян</small></span></label>`});
    if (r) startJob('catalog_recover', {replace: r.mode === 'replace'});
  },
  ejectNow: async () => { if (await confirmDlg('Извлечь кассету', 'Кассета будет выгружена из привода.', 'Извлечь')) startJob('eject', {}); },
  readprofile: () => {
    const s = curSeries(); if (!s) return;
    if (useSrc() && !S.wr.sources.length) { toast('Добавьте хотя бы один путь', 'bad'); return; }
    S.wr.profile = null;
    startJob('readprofile', {series: s.name, sources: useSrc() ? S.wr.sources : []}).then(() => updateWrite());
  },
  applyThreads: d => {
    const s = curSeries(), n = +d.n; if (!s || !n) return;
    const m = store('hova-rthreads') || {}; m[s.name] = n; store('hova-rthreads', m);
    S.wr.params.read_threads = n; RENDER.write();
    toast('Для серии ' + s.name + ' будет использоваться ' + n + ' ' + (n === 1 ? 'поток' : n < 5 ? 'потока' : 'потоков') + ' чтения мелких файлов');
  },
  readtest: () => {
    const s = curSeries(); if (!s) return;
    if (useSrc() && !S.wr.sources.length) { toast('Добавьте хотя бы один путь', 'bad'); return; }
    S.wr.readtest = null;
    startJob('readtest', {series: s.name, sources: useSrc() ? S.wr.sources : []});
  },
  plan: () => {
    const s = curSeries(); if (!s) return;
    if (useSrc() && !S.wr.sources.length) { toast('Добавьте хотя бы один путь', 'bad'); return; }
    S.wr.planning = true; S.wr.plan = null; updateWrite();
    startJob('plan', {series: s.name, sources: useSrc() ? S.wr.sources : [], estimate: S.wr.estimate !== false}).then(j => { if (!j) { S.wr.planning = false; updateWrite(); } });
  },
  startWrite: async () => {
    const s = curSeries(), p = S.wr.plan, P = writeParams(), c = cart();
    if (!await confirmDlg('Записать на ленту', `Серия ${s.name}, кассета ${c.label}: ${nf.format(p.files)} ${plural(p.files, 'файл', 'файла', 'файлов')}, ${fmtBytes(p.bytes)}. Лента будет изменена.`, 'Записать')) return;
    S.wr.dismissed = 0; startJob('write', P);
  },
  cancelJob: async () => {
    if (!S.job || !isRunning(S.job)) return;
    try {
      await POST('/jobs/' + S.job.id + '/cancel'); S.stopAsked = S.job.id;
      const b = $('#cancelbtn'); if (b) b.disabled = true;
      const n = $('#cancelnote'); if (n) n.textContent = 'Остановка запрошена: запись завершится после текущего сеанса';
      toast('Остановка запрошена: запись завершится после текущего сеанса'); renderJobbar();
    } catch (e) { toast(e.message, 'bad'); }
  },
  wrNew: () => { S.wr.dismissed = S.job ? S.job.id : 0; S.wr.plan = null; if (isOnce(curSeries())) S.wr.sources = []; RENDER.write(); },
  wrContinue: () => { const P = S.job.params; S.wr.dismissed = 0; startJob('write', P); },
  wrAddSrc: () => { const v = $('#wsrcnew').value.trim(); if (v) { S.wr.sources.push(v); S.wr.plan = null; RENDER.write(); } },
  wrRmSrc: d => { S.wr.sources.splice(+d.i, 1); S.wr.plan = null; RENDER.write(); },
  fileSel: d => openCard(d.path, null),
  closeCard: () => { const dl = $('#vdlg'); if (dl && dl.open) dl.close(); },
  moreFiles: () => loadFiles(false),
  tnode: async (d, e) => {
    if (d.kind === 'file') { e.stopPropagation(); await openCard(d.path, d.sn); return; }
    await treeToggle(d.sn, d.pre);
  },
  treeCollapse: () => { S.cat.open = new Set(); drawTree(); },
  treeQueue: async d => {
    let r;
    try { r = await GET('/tree?' + new URLSearchParams({tape: d.sn, path: d.pre, flat: '1'})); } catch (e) { toast(e.message, 'bad'); return; }
    const lab = tapeBySn(d.sn).label; let add = 0;
    r.files.forEach(f => {
      if (!S.queue.some(x => x.path === f.path && x.number === f.number)) { S.queue.push({path: f.path, number: f.number, size: f.size, tape_serial: f.tape_serial, tape_label: lab, series: f.series}); add++; }
    });
    queueSave();
    toast('В очередь добавлено файлов: ' + nf.format(add) + (r.more ? ' (взяты первые ' + nf.format(r.files.length) + ', остальное добавьте отдельно)' : '') + '. Всего в очереди: ' + S.queue.length);
  },
  addQueue: () => {
    const v = S.cat.versions.find(x => x.index === +($('input[name=ver]:checked') || {}).value); if (!v) return;
    if (!S.queue.some(x => x.path === S.cat.sel && x.number === v.number))
      S.queue.push({path: S.cat.sel, number: v.number, size: v.size, tape_serial: v.tape_serial, tape_label: v.tape_label, series: v.series});
    queueSave(); ACT.closeCard(); toast('Добавлено в очередь: ' + split(S.cat.sel)[1] + ', версия ' + v.number + ' (' + S.queue.length + ')');
  },
  rmQueue: d => { S.queue = S.queue.filter(x => !(x.path === d.path && String(x.number) === d.n)); queueSave(); render(); },
  clearQueue: () => { S.queue = []; S.restore = null; queueSave(); render(); },
  restoreGo: () => restoreStart(),
  driveTab: d => { S.drive.tab = d.t; RENDER.drive(); },
  pollDrive: () => startJob('drive', {}),
  probe: () => startJob('probe', {}),
  saveClean: async () => {
    const cartridge = $('#cl-ser').value.trim(); if (!cartridge) { toast('Введите серийник чистящей кассеты', 'bad'); return; }
    const rem = $('#cl-rem').value;
    try { await POST('/cleanings', {cartridge, remaining: rem === '' ? null : +rem, notes: $('#cl-note').value.trim() || null}); toast('Чистка записана'); loadClean(); } catch (e) { toast(e.message, 'bad'); }
  },
  benchGo: async () => {
    const sizes = $$('input[name=bs]:checked').map(x => x.value).join(',');
    if (!sizes) { toast('Выберите размер блока', 'bad'); return; }
    if (!await confirmDlg('Замер скорости', 'Кассета в приводе будет полностью перезаписана. Продолжить?', 'Начать замер', true)) return;
    S.events = []; await startJob('bench', {sizes, size_mb: +$('#bench-mb').value || 4096, data: $('#bench-data').value}); drawBench();
  },
  layerGo: async () => {
    if (!await confirmDlg('Послойный замер записи', 'Кассета в приводе будет полностью перезаписана, после замера её нужно инициализировать заново. Продолжить?', 'Начать замер', true)) return;
    S.drive.layers = null; S.events = [];
    await startJob('benchwrite', {size_mb: 1024, series: $('#layer-series').value || undefined}); drawBench();
  },
  logLevel: d => { S.log.level = d.l; RENDER.log(); },
  logSave: () => download('hova-log.tsv', S.log.rows.map(r => [r.ts, r.level, r.op, r.msg].join('\t')).join('\r\n')),
  report: () => report(),
  themeSet: d => { setTheme(d.th); renderSettings(); },
  accentSet: d => { setAccent(d.c); renderSettings(); },
  bgSet: d => { setBg(d.b); renderSettings(); },
  settingsSave: async () => {
    store('hova-defaults', {session_gb: +$('#def-sess').value || 100, buffer_mb: +$('#def-buf').value || 256, read_threads: +$('#def-thr').value || 4});
    try {
      const lim = $('#set-limit').value.trim();
      await PUT('/settings', {device: $('#set-device').value.trim(), poll_seconds: +$('#set-poll').value || 10, catalog: $('#set-catalog').value.trim(), emulator: $('#set-emu').value.trim() || null,
        limit_gb: lim === '' ? null : +lim,
        verify_days: Math.max(0, +$('#set-vdays').value || 0), restore_test_days: Math.max(0, +$('#set-rdays').value || 0), wear_warn_uses: Math.max(0, +$('#set-wear').value || 0),
        display_enabled: $('#set-dsp').checked, display_port: $('#set-dspport').value.trim() || 'auto', display_theme: +$('#set-dspth').value || 0,
        label_port: $('#set-lblport').value.trim() || 'auto', label_after_init: $('#set-lblinit').checked, label_density: Math.min(5, Math.max(1, +$('#set-lbldens').value || 3)), label_width_mm: +$('#set-lblw').value || 50, label_height_mm: +$('#set-lblh').value || 30,
        notify_windows: $('#set-nwin').checked, notify_telegram_token: $('#set-ntoken').value.trim(), notify_telegram_chat: $('#set-nchat').value.trim(),
        notify_events: ['done', 'failed', 'needs_tape'].filter(k => $('#nev-' + k).checked), ...flSettingsValues()});
      toast('Настройки сохранены'); await loadSeries(); loadEnv(); tick();
    } catch (e) { toast(e.message, 'bad'); }
  }
};
const renderSettings = RENDER.settings;
document.addEventListener('click', e => { if (e.target.id === 'vdlg') ACT.closeCard(); if (e.target.id === 'about') ACT.aboutClose(); if (e.target.id === 'pass') ACT.passportClose(); });
document.addEventListener('dblclick', e => { const c = e.target.closest('#v-fund .cass[data-serial]'); if (c) ACT.openTape({serial: c.dataset.serial}); });
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act]');
  if (!b || b.disabled) return;
  const f = ACT[b.dataset.act] || FL_ACT[b.dataset.act];
  if (f) { e.preventDefault(); f(b.dataset, e); }
});

/* поля ввода */
const BIND = {
  wseries: el => { S.wr.series = el.value; S.wr.plan = null; S.wr.params = {}; RENDER.write(); },
  woverride: el => { S.wr.override = el.checked; S.wr.plan = null; if (el.checked && !S.wr.sources.length) S.wr.sources = [...curSeries().sources]; RENDER.write(); },
  wp: el => { S.wr.params[el.dataset.k] = Number(el.value); const sm = $('#wsum'); if (sm) sm.innerHTML = summaryBlock(); },
  wpc: el => { if (el.dataset.k === 'verify') S.wr.params.no_verify = !el.checked; else S.wr.params[el.dataset.k] = el.checked; },
  cseries: el => { S.cat.series = el.value; catRefresh(); },
  ctape: el => { S.cat.tape = el.value; catRefresh(); },
  cmulti: el => { S.cat.multi = el.checked; catRefresh(); },
  cgone: el => { S.cat.gone = el.checked; catRefresh(); },
  westimate: el => { S.wr.estimate = el.checked; },
  rdest: el => store('hova-dest', el.value),
  sed: el => { S.serEdit[el.dataset.k] = el.value; },
  sedc: el => { S.serEdit.verify = el.checked; },
  sedv: el => { S.serEdit.vss = el.checked; }
};
document.addEventListener('change', e => { const k = e.target.dataset && e.target.dataset.bind; if (k && BIND[k]) BIND[k](e.target); });
document.addEventListener('input', e => {
  const t = e.target;
  if (t.id === 'q') { S.cat.q = t.value; loadFilesSoon(); }
  else if (t.id === 'logq') { S.log.q = t.value; clearTimeout(loadLog.t); loadLog.t = setTimeout(loadLog, 250); }
  else if (t.id === 'benchconfirm') { const ok = t.value.trim().toUpperCase() === 'СТЕРЕТЬ'; ['#benchgo', '#layergo'].forEach(s => { const b = $(s); if (b) b.disabled = !ok; }); }
  else if (t.dataset && (t.dataset.bind === 'wp' || t.dataset.bind === 'sed' || t.dataset.bind === 'rdest')) BIND[t.dataset.bind](t);
});
document.addEventListener('keydown', e => {
  const row = e.target.closest && e.target.closest('.trow[data-act=tnode]');
  if (row && e.target === row) {
    const rows = [...document.querySelectorAll('#ftree .trow[tabindex]')], i = rows.indexOf(row), isDir = row.dataset.kind !== 'file';
    const open = isDir && row.querySelector('.chev.open');
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); row.click(); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); if (rows[i + 1]) rows[i + 1].focus(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); if (rows[i - 1]) rows[i - 1].focus(); }
    else if (e.key === 'ArrowRight' && isDir && !open) { e.preventDefault(); row.click(); }
    else if (e.key === 'ArrowLeft' && open) { e.preventDefault(); row.click(); }
    return;
  }
  if (e.key === 'Enter' && e.target.id === 'wsrcnew') ACT.wrAddSrc();
  if (e.key === 'Enter' && (e.target.id === 'srcnew' || e.target.id === 'exclnew')) { const b = e.target.parentElement.querySelector('[data-act=serAdd]'); if (b) b.click(); }
});

/* ===== Старт ===== */
(async function boot() {
  const h = (location.hash || '#fund').slice(1).replace(/[^a-z]/g, '');
  try { await loadSeries(); } catch (e) { /* покажет tick */ }
  go(h || 'fund');
  loadEnv();
  tick();
})();

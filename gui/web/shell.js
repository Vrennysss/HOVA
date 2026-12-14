'use strict';
/* Оболочка настольного приложения: строка меню, сочетания клавиш, поиск по фонду. Подключается после app.js. */

const MENUS = {
  file: [['Записать новое…', 'Ctrl+2', () => go('write')], ['Восстановить файлы…', 'Ctrl+4', () => go('restore')], '-',
    ['Копии каталога на флешки…', 'Ctrl+5', () => go('flash')], ['Достать каталог с кассеты…', '', () => ACT.recoverCatalog()], '-', ['Выйти из программы', '', () => ACT.quit()]],
  view: [['Фонд', 'Ctrl+1', () => go('fund')], ['Каталог', 'Ctrl+3', () => go('catalog')], ['Журнал', '', () => go('log')], ['Настройки', 'Ctrl+,', () => go('settings')], '-',
    ['Светлая тема', '', () => setTheme('light')], ['Тёмная тема', '', () => setTheme('dark')], ['Как в системе', '', () => setTheme('auto')]],
  drive: [['Опросить привод', 'F5', () => tick()], ['Извлечь кассету', '', () => $('#eject').click()], '-', ['Состояние привода', '', () => { S.drive.tab = 'state'; go('drive'); }],
    ['Журнал чисток', '', () => { S.drive.tab = 'clean'; go('drive'); }], ['Замер скорости…', '', () => { S.drive.tab = 'bench'; go('drive'); }]],
  tape: [['Кассеты', '', () => go('tapes')], ['Серии', '', () => go('series')], '-', ['Новая серия…', '', () => ACT.newSeries()], ['Инициализировать кассету…', '', () => ACT.init({series: ''})]],
  help: [['О программе', 'F1', () => ACT.about()], ['Собрать диагностику…', '', () => ACT.diagDownload()], ['Открыть журнал', '', () => go('log')]]
};
let shDD = null;
function shCloseMenu() { if (shDD) shDD.remove(); shDD = null; $$('#menubar .mb').forEach(b => b.classList.remove('open')); }
$('#menubar').addEventListener('click', e => {
  const b = e.target.closest('button.mb');
  if (!b) { const it = e.target.closest('.dd button'); if (it) { const fn = it._fn; shCloseMenu(); if (fn) fn(); } return; }
  const same = b.classList.contains('open');
  shCloseMenu();
  if (same) return;
  b.classList.add('open');
  shDD = document.createElement('div'); shDD.className = 'dd'; shDD.style.left = b.offsetLeft + 'px';
  MENUS[b.dataset.m].forEach(i => {
    if (i === '-') { shDD.appendChild(document.createElement('hr')); return; }
    const x = document.createElement('button'); x.type = 'button'; x._fn = i[2];
    x.innerHTML = `<span>${esc(i[0])}</span><kbd>${esc(i[1])}</kbd>`;
    shDD.appendChild(x);
  });
  $('#menubar').appendChild(shDD);
});
document.addEventListener('click', e => { if (!e.target.closest('#menubar')) shCloseMenu(); });
/* при открытом меню наведение на соседний пункт переключает меню, как в системных программах */
$('#menubar').addEventListener('mouseover', e => { const b = e.target.closest('button.mb'); if (b && shDD && !b.classList.contains('open')) b.click(); });

const SH_KEYS = {'1': 'fund', '2': 'write', '3': 'catalog', '4': 'restore', '5': 'flash', ',': 'settings'};
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') shCloseMenu();
  if (e.key === 'F5' && !e.ctrlKey) { e.preventDefault(); tick(); }
  if (e.key === 'F1') { e.preventDefault(); ACT.about(); }
  if (!e.ctrlKey || e.altKey || e.shiftKey) return;
  if (e.key.toLowerCase() === 'k') { e.preventDefault(); $('#msearch').focus(); $('#msearch').select(); return; }
  if (SH_KEYS[e.key]) { e.preventDefault(); go(SH_KEYS[e.key]); }
});

/* поиск по фонду: Enter открывает «Каталог» с этим запросом */
$('#msearch').addEventListener('keydown', e => {
  if (e.key === 'Escape') { e.target.blur(); return; }
  if (e.key !== 'Enter') return;
  const q = e.target.value.trim(); if (!q) return;
  S.cat.q = q; S.cat.series = ''; S.cat.tape = ''; S.cat.multi = false; S.cat.gone = false;
  go('catalog'); e.target.blur();
});

/* индикатор флешек в строке состояния: клик открывает мастер */
$('#sb-usb').onclick = () => go('flash');

/* безрамочное окно (pywebview): кнопки окна, двойной щелчок по пустому месту строки меню */
window.addEventListener('pywebviewready', () => {
  const api = window.pywebview && window.pywebview.api; if (!api) return;
  document.documentElement.classList.add('native');
  $('#winctl').hidden = false;
  const max = $('#winctl [data-w="max"]');
  const mark = m => { max.classList.toggle('restored', !!m); max.title = m ? 'Восстановить' : 'Развернуть'; };
  api.is_maximized().then(mark).catch(() => {});
  $('#winctl').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.w === 'min') api.minimize();
    else if (b.dataset.w === 'max') api.toggle_maximize().then(mark);
    else if (b.dataset.w === 'close') api.close();
  });
  $('#mdrag').addEventListener('dblclick', () => api.toggle_maximize().then(mark));
});

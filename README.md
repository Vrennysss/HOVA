<div align="center">

<img src="assets/hova-logo.svg" alt="HOVA" width="88" height="88">

# HOVA

**`find, collect, save` — Фонд сохранения информации**

Автономная система ручного инкрементального резервного копирования на магнитную ленту **LTO-6** с каталогом версий, контролем здоровья кассет, резервированием базы на USB-ключи и локальным настольным интерфейсом.

![Version](https://img.shields.io/badge/version-0.10.0-FF2D8A?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.13%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Windows-x64-0078D6?style=flat-square&logo=windows&logoColor=white)
![Storage](https://img.shields.io/badge/LTO--6-SCSI%20SPTI-1E293B?style=flat-square)
![Format](https://img.shields.io/badge/format-PAX%20tar-4FD6A0?style=flat-square)
![Tests](https://img.shields.io/badge/tests-178%20passed-16A34A?style=flat-square)
![Repo](https://img.shields.io/badge/visibility-Private-334155?style=flat-square)

[Возможности](#возможности) · [Интерфейс](#интерфейс) · [Архитектура и формат](#архитектура-и-формат-на-ленте) · [Оборудование и скорость](#оборудование-и-производительность) · [Быстрый старт](#быстрый-старт) · [Структура](#структура-репозитория) · [Документация](#документация)

</div>

---

<p align="center">
  <img src="docs/screenshots/01-fund-dark.png" alt="Главный экран «Фонд» в тёмной теме «Хранилище»" width="100%">
</p>

## Зачем создан проект

**HOVA** закрывает задачу долгосрочного архивирования крупных массивов данных (геоданные, ортофотопланы, дампы PostgreSQL/PostGIS, проектные материалы) на одиночный привод **HPE StoreEver LTO-6** под Windows:

- **Без серверного комбайна.** Bareos Director/Storage Daemon не поддерживаются нативно на Windows, а LTFS не решает задачу единого версионного каталога по всем кассетам на полке.
- **Полная читаемость без нашего ПО.** На ленту пишутся стандартные потоки **PAX `tar`** фиксированными блоками (512 КиБ), а в первом сеансе каждой кассеты лежит `README.txt` с точными командами `mt`/`dd`/`tar` для аварийного чтения на любой системе.
- **Единый каталог (SQLite).** Все серии, кассеты, сеансы, версии файлов и их хеши SHA-256 учитываются локально, дублируются на саму ленту после записи и резервируются на пару физических USB-флешек.

---

## Возможности

| Направление | Что умеет HOVA |
|---|---|
| **Серии и инкременты** | Независимые серии в двух режимах: `sync` (инкрементальная копия папок-источников, сравнение по `path + size + mtime`, отслеживание удалённых в источнике) и `once` (разовая запись без привязки к источникам для разнородных архивов). Жёсткое закрепление кассет за серией и автонумерация меток (`GEO-001`, `PG-002`). |
| **Запись и верификация** | Потоковый конвейер `Prefetcher` (параллельное чтение, расчёт SHA-256 и очередь на 64 блока в отдельный поток записи), планирование по остатку места MAM `0x0000` (first-fit), продолжение на следующей кассете при заполнении, проверка хешей сеансов (`verify`, `--sample N`) и выборочный тест восстановления (`restore-test`). |
| **Восстановление** | Поиск по дереву или всем версиям файла, очередь восстановления с группировкой по кассетам, быстрое извлечение `restore_many` за один проход (`LOCATE(10)` к нужному блоку) и сверка SHA-256. |
| **Здоровье кассет (SMART)** | Снятие показателей носителя по `LOG SENSE 0x17` (Volume Statistics), `0x02/0x03` и флагам `TapeAlert 0x2E` после операций с лентой, расчёт доли повторов, отслеживание деградации по снимкам и оценка `в порядке / внимание / плохо`. |
| **Мастер «Копии каталога»** | Резервирование каталога `SQLite`, таблицы `files.csv.gz` и установщика `HOVA-Setup` сразу на два USB-ключа (**A** и **B**): распознавание по GUID-маркеру, автоотсчёт при подключении обоих ключей, чтение мимо кэша ОС (`FILE_FLAG_NO_BUFFERING`), ротация и полный тест поверхности флешки. |
| **Этикетки и паспорт кассеты** | Печать паспорта кассеты со штрихкодом **Code 39** и прямая термопечать этикеток **50×30 мм (300 dpi)** на принтер **Niimbot B1 Pro** по USB/COM-порту (в т.ч. сразу после `init`). |
| **Настольный GUI и периферия** | Безрамочное окно на базе **WebView2** (`pywebview`, запасной вариант — `Edge --app`), светлая и тёмная темы «Хранилище», настраиваемые акценты и фоны, значок в системном трее, toast-уведомления Windows и Telegram, теневое копирование открытых файлов (**VSS**), pre/post-команды (hooks) и опциональный USB-монитор на **ESP32 + GC9A01**. |

---

## Интерфейс

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/02-fund-light.png" alt="Фонд в светлой теме">
      <br><sub><b>Фонд (светлая тема)</b> — полки кассет по сериям, инспектор и живая телеметрия привода</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/03-catalog.png" alt="Каталог и панель версий">
      <br><sub><b>Каталог и версии</b> — табличное дерево по кассетам и история версий со SHA-256</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/04-tapes-health.png" alt="Кассеты, сеансы и здоровье SMART">
      <br><sub><b>Кассеты и здоровье</b> — сеансы на ленте и SMART-диагностика носителя</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/05-passport.png" alt="Паспорт кассеты со штрихкодом">
      <br><sub><b>Паспорт кассеты</b> — карточка для печати со штрихкодом Code 39 и печатью на Niimbot</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/06-flash-wizard.png" alt="Мастер копий каталога на флешки">
      <br><sub><b>Копии каталога (ключи A и B)</b> — док-слоты USB-ключей, реестр и графики скорости</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/07-drive.png" alt="Состояние привода и окружение">
      <br><sub><b>Привод</b> — счётчики наработки, флаги TapeAlert, журнал и проверка окружения</sub>
    </td>
  </tr>
</table>

---

## Архитектура и формат на ленте

### Компоненты системы

```mermaid
flowchart LR
    UI["Настольный GUI<br/>(WebView2 / Edge --app)<br/>gui/web/"] <-->|"HTTP 127.0.0.1<br/>JSON + X-HOVA-Token"| SRV["Локальный сервер<br/>tapebk/server.py"]
    CLI["Точка входа CLI<br/>tapecli.py"] --> CORE["Бизнес-логика<br/>tapebk/cli.py"]
    SRV -->|"Задания (1 привод)"| CORE
    SRV -->|"Монитор и периферия"| PER["tray · notify · display (ESP32)<br/>label · niimbot · flash (A/B)"]
    CORE --> CNT["Конвейер сеансов<br/>tapebk/container.py<br/>(Prefetcher + PAX tar)"]
    CORE --> CAT["Каталог SQLite v7<br/>tapebk/catalog.py"]
    CORE --> HLTH["Здоровье кассеты<br/>tapebk/tapehealth.py"]
    CNT --> DEV["TapeDevice<br/>tapebk/device.py"]
    DEV -->|"Железо (Windows)"| SPTI["SptiTape (SCSI pass-through)<br/>tapebk/spti.py"]
    DEV -->|"Без железа / тесты"| EMU["FileTape / LimitedTape<br/>(*.tape)"]
```

- **GUI — тонкий слой над CLI:** все операции запускаются через единый `tapebk/cli.py`, поэтому поведение в графическом интерфейсе и командной строке полностью совпадает.
- **Взаимоисключение:** сервер слушает только `127.0.0.1`, защищён токеном `X-HOVA-Token` и мьютексами Windows (`HOVA_Running`, `HOVA_JobRunning`), а задания ленты и мастер флешек взаимно блокируются (`HTTP 409`), чтобы не делить пропускную способность и не мешать потоковой записи на ленту.

### Раскладка данных на ленте (`tapebk/1`)

Данные пишутся фиксированными блоками по **512 КиБ** (524 288 байт — максимум для драйвера QLogic QLE2560; 1 МиБ вызывает ошибку `DeviceIoControl 87`):

```text
BOT ─▶ [Сеанс 0: LABEL.json + README.txt] ─▶ [FM] ─▶ [Сеанс 1 (PAX tar)] ─▶ [FM] ─▶ ... ─▶ [CATALOG-*.sqlite] ─▶ [FM] ─▶ EOD
```

1. **Сеанс 0** содержит JSON-метку (`format: "tapebk/1"`, `serial`, `label`, `series`) и текстовую инструкцию `README.txt`.
2. **Сеансы данных** — стандартные потоки `tar` (формат PAX), дополненные нулями до кратности блока и закрытые файловой меткой (`FM`). Имена файлов начинаются с имени папки-источника (`D:\Archive\GIS\a.tif` → `GIS/a.tif`).
3. **Копия каталога** дописывается в конец после прогона (и восстанавливается командой `catalog-recover` с конца ленты через отрицательный `SPACE`).

<details>
<summary>Как прочитать любую кассету без HOVA (например, на Linux)</summary>

```bash
mt -f /dev/nst0 rewind
dd if=/dev/nst0 of=session0.tar bs=524288   # чтение до первой файловой метки
tar -tvf session0.tar                       # внутри LABEL.json и README.txt

# Следующий вызов dd читает сеанс 1 и далее; пропуск N сеансов:
mt -f /dev/nst0 fsf 1
```

</details>

---

## Оборудование и производительность

### Проверенная конфигурация

| Узел | Модель / параметры | Статус |
|---|---|---|
| **Стример** | HPE StoreEver Ultrium 6250 FC (`HP Ultrium 6-SCSI`, прошивка `25LS`, 8 Гбит/с FC) | Проверен на железе |
| **FC-адаптер** | QLogic QLE2560 (8 Гбит/с, предел передачи SPTI — **512 КиБ**) | Проверен на железе |
| **Носители** | Картриджи IBM LTO-6 (846 м, ~2,5 ТБ / ~2 499 053 МиБ; ключ в БД — серийник MAM `0x0401`) | Проверен на железе |
| **Принтер этикеток** | Niimbot B1 Pro (300 dpi, лента 50×30 мм, USB-C → COM, прошивка `2.18`) | Проверен опрос и печать |
| **Внешний монитор** | ESP32 DevKit + круглый дисплей GC9A01 240×240 (115200 бод JSON; `firmware/hova_display`) | Собрано, ждёт проверки на железе |

### Результаты замеров на реальном приводе

| Сценарий | Размер блока | Скорость | Примечание |
|---|---|---|---|
| **Запись 18,1 ГиБ одним сеансом** | 512 КиБ | **146 МиБ/с** | Близко к паспортной скорости LTO-6 без сжатия (160 МБ/с) |
| **Запись мелкими сеансами по 1 ГиБ** | 512 КиБ | ~72 МиБ/с | Сброс буфера при записи файловой метки занимает ~5–11 с (рекомендуемый сеанс: **50–100 ГиБ**) |
| **Проверка (чтение с ленты + SHA-256)** | 512 КиБ | **150–165 МиБ/с** | + время позиционирования на начало ленты |
| **Bench на нулях (сжатие привода)** | 512 КиБ | **209 / 418 МиБ/с** | Запись / чтение с аппаратным сжатием |
| **Замер случайных данных (`bench`)** | 256 КиБ / 512 КиБ | 86–100 / 108–149 МиБ/с | Блок 1 МиБ не поддерживается адаптером (код 87) |

---

## Быстрый старт

### 1. Запуск в режиме разработки (на эмуляторе, привод не нужен)

```powershell
# Установка зависимостей
pip install -r requirements.txt

# Запуск GUI поверх файла-эмулятора ленты
python tapecli.py serve --emulator demo.tape
```

Сервер поднимется на `127.0.0.1` со случайным портом и откроет окно приложения (в фоне или браузере). Для имитации флешек мастера копий каталога без реальных USB-накопителей можно задать переменную `HOVA_FLASH_FAKE=A=путь_A;B=путь_B`.

### 2. Основные команды CLI

```powershell
# Создать серию и инициализировать кассету (на реальном приводе убрать --emulator)
python tapecli.py series add GEO --source D:\Archive\GIS --prefix GEO --session-gb 100
python tapecli.py init --series GEO --emulator demo.tape --yes

# План записи с оценкой сжимаемости и инкрементальная запись
python tapecli.py plan --series GEO --estimate
python tapecli.py write --series GEO --emulator demo.tape --yes

# Проверка хешей, восстановление версии файла и оценка здоровья
python tapecli.py verify --emulator demo.tape
python tapecli.py restore D:\Archive\GIS\project.qgz --list
python tapecli.py restore D:\Archive\GIS\project.qgz --version 1 --dest D:\Restored --emulator demo.tape
python tapecli.py health
```

<details>
<summary>Полный перечень команд CLI и коды возврата</summary>

- **Серии и лента:** `series add|edit|list|remove`, `init [--force]`, `plan [--estimate]`, `write [--vss] [--no-hooks] [--eject-when-full] [--limit-gb N]`, `verify [--sample N]`, `restore [--list] [--version N] [--arcname]`, `restore-test [--files N]`, `eject`.
- **Каталог и диагностика:** `catalog-copy`, `catalog-recover [--output] [--replace]`, `health [--tape] [--history N]`, `drive`, `clean --cartridge СЕР --remaining N`, `report`, `probe`, `readtest`, `readprofile`, `bench`, `benchwrite`, `serve`.
- **Коды выхода:** `0` — успех, `1` — ошибка, **`3` — кассета заполнена, требуется смена кассеты**.

</details>

### 3. Запуск автотестов

Все 178 юнит-тестов выполняются на эмуляторе `FileTape` и заглушках (занимает ~60 с):

```powershell
python -W ignore -m unittest discover -s tests
```

### 4. Сборка дистрибутива и установщика (Windows)

```powershell
# Дополнительно: pyinstaller и Inno Setup 6 (ISCC.exe)
pip install -r requirements-build.txt

# 1. Один раз скачать офлайн-шрифты для GUI (нужен доступ к fonts.googleapis.com)
powershell -ExecutionPolicy Bypass -File tools\fetch_fonts.ps1

# 2. Прогнать тесты → собрать HOVA.exe (onedir) и tape_diag.exe → собрать Inno Setup + SHA-256
powershell -ExecutionPolicy Bypass -File build.ps1
```

Готовый установщик `dist\installer\HOVA-Setup-X.Y.Z.exe` раскладывает программу в `Program Files\HOVA`, а рабочие данные (каталог, настройки, журналы, копии установщика для флешек) — отдельно в `C:\ProgramData\HOVA`, сохраняя их при обновлении. Опциональные драйверы QLogic / HPE для установщика кладутся перед сборкой согласно [`installer/drivers/README.txt`](installer/drivers/README.txt).

---

## Структура репозитория

```text
HOVA/
├─ tapecli.py                     Точка входа (без аргументов — GUI, с аргументами — CLI)
├─ tape_diag.py                   Read-only SCSI-диагностика привода → tape_report.json
├─ build.ps1                      Сборка: тесты → PyInstaller → tape_diag → Inno Setup → SHA-256
├─ requirements.txt               Зависимости запуска (pyserial, Pillow, pywebview)
├─ requirements-build.txt         Зависимости сборки (PyInstaller)
├─ CHANGELOG.md                   Хронология версий (0.4.0 – 0.10.0)
├─ CLAUDE.md                      Проектные заметки, история решений и замеров на железе
│
├─ tapebk/                        Ядро, SCSI-слой и локальный HTTP-сервер
│  ├─ version.py                  Версия приложения (semver)
│  ├─ device.py                   Абстракция TapeDevice, эмулятор FileTape, LimitedTape
│  ├─ spti.py                     SCSI pass-through под Windows (IOCTL_SCSI_PASS_THROUGH_DIRECT)
│  ├─ container.py                Блочные сеансы PAX tar, Prefetcher, LOCATE-чтение
│  ├─ catalog.py                  Каталог SQLite (схема v7), миграции с .bak, бэкапы
│  ├─ cli.py                      Команды CLI и бизнес-логика планирования/записи/восстановления
│  ├─ server.py                   HTTP-сервер 127.0.0.1, JSON API, задания, телеметрия, диагностика
│  ├─ window.py                   Безрамочное окно WebView2 (pywebview) и fallback в Edge
│  ├─ driveinfo.py                Разбор INQUIRY, TapeAlert (0x2E), счётчиков (0x14), MAM
│  ├─ tapehealth.py               SMART-оценка здоровья кассеты (LOG SENSE 0x17/0x02/0x03)
│  ├─ flash.py                    Мастер копий каталога на USB-ключи A/B и тест поверхности
│  ├─ label.py / niimbot.py       Рендер этикеток (Code 39) и протокол принтера Niimbot B1 Pro
│  ├─ display.py                  Мост к внешнему монитору на ESP32 по COM-порту
│  ├─ vss.py                      Теневые копии тома (VSS) для открытых файлов
│  └─ tray.py / notify.py         Системный трей Windows и уведомления (Toast / Telegram)
│
├─ gui/web/                       Веб-интерфейс без сборки (index.html, app.js, shell.js, ops.js, flash.js, vault.css)
├─ firmware/hova_display/         Прошивка ESP32 + GC9A01 (PlatformIO, схема подключения в README.txt)
├─ installer/                     Скрипт Inno Setup (hova.iss) и инструкции по драйверам (drivers/)
├─ tools/                         Скрипты: fetch_fonts.ps1, make_icon.py, niimbot_probe.py, niimbot_print_test.py
├─ assets/                        Значок приложения (hova.ico) и векторный логотип (hova-logo.svg)
├─ tests/                         12 тестовых модулей unittest (178 тестов)
└─ docs/
   ├─ HANDOFF.md                  Подробная документация передачи проекта и матрица проверок
   ├─ screenshots/                Скриншоты интерфейса (7 экранов)
   └─ hardware-reports/           Первичные JSON-отчёты диагностики реального привода HPE LTO-6
```

---

## Документация

- **[`docs/HANDOFF.md`](docs/HANDOFF.md)** — полная техническая карта проекта: формат ленты, схема базы v7, API, правила разработки и список проверок на реальном железе.
- **[`CHANGELOG.md`](CHANGELOG.md)** — детальный журнал изменений по версиям (`0.4.0` — `0.10.0`).
- **[`firmware/hova_display/README.txt`](firmware/hova_display/README.txt)** — распиновка ESP32 + GC9A01, прошивка и формат JSON-телеметрии.
- **[`installer/drivers/README.txt`](installer/drivers/README.txt)** — подготовка драйверов QLogic QLE2560 и HPE StoreEver для включения в установщик.
- **[`docs/hardware-reports/`](docs/hardware-reports/)** — сохранённые отчёты `tape_diag` с реального привода HPE Ultrium 6-SCSI.

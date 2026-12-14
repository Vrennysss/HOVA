# -*- coding: utf-8 -*-
"""CLI: init / plan / write / verify / restore / report.

Любая команда, пишущая на ленту (init, write), просит ввести YES (или флаг --yes).
Для проверок без железа: --emulator образ.tape [--emu-serial СЕРИЙНИК].
"""
import argparse
import fnmatch
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

from .catalog import Catalog, DEFAULT_SERIES
from .container import write_session, read_member, read_member_bytes, read_all, find_last_catalog
from .device import FileTape, LimitedTape, EOD, TapeEOM, TapeError, TapeFull, BLOCK_SIZE

LABEL_FORMAT = "tapebk/1"

TAPE_README = """HOVA tape / Кассета HOVA (find, collect, save)
=============================================
Эта кассета записана программой HOVA. Метка: {label}, серия: {series}, серийник кассеты: {serial}.
This cartridge was written by HOVA. Label: {label}, series: {series}, cartridge serial: {serial}.

Как устроена лента / Layout
  Данные лежат фиксированными блоками по {block_size} байт. Последовательность:
  [сеанс-метка][FM][сеанс 1][FM][сеанс 2][FM] ... ; FM - файловая метка ленты.
  Каждый сеанс - обычный tar-поток (формат PAX), добитый нулями до целого блока.
  Первый сеанс - этот (LABEL.json, README.txt). Дальше сеансы с данными; после записи пишется сеанс
  CATALOG-<время>.sqlite - копия каталога (SQLite) со списком всех файлов, версий и контрольных сумм SHA-256.

Как прочитать без HOVA / Reading without HOVA
  1. Перемотайте ленту в начало и прочитайте до первой файловой метки (блоки по {block_size} байт), например на Linux:
       mt -f /dev/nst0 rewind
       dd if=/dev/nst0 of=session0.tar bs={block_size}     (читает до файловой метки)
       tar -tvf session0.tar
     Следующая команда dd читает следующий сеанс и так далее; mt -f /dev/nst0 fsf N пропускает N сеансов.
  2. Копия каталога - последний сеанс CATALOG-*.sqlite: откройте её любой SQLite-программой. Таблица files:
     путь, размер, время изменения, SHA-256 и смещение файла внутри сеанса; sessions - начало сеанса на ленте.
  3. Путь внутри tar начинается с имени папки-источника: источник D:\\Data\\GIS, файл ortho\\a.tif записан как GIS/ortho/a.tif.
"""
DEFAULT_CATALOG = "tapebk_catalog.sqlite"


class CliError(Exception):
    code = 1
    title = "Ошибка"


class NeedNewTape(CliError):
    """Кассета заполнена, остались незаписанные файлы: сменить кассету и повторить команду."""
    code = 3
    title = "Остановка"


HOOK_TIMEOUT = 1800     # секунд на команду до/после записи
RESERVE_MIN = 1024 ** 3     # запас на копию каталога и ранний конец ленты

# Связь с GUI-сервером: HOOK(kind, данные) получает события хода работы, STOP просит остановиться
# после текущего сеанса. В обычном CLI оба пустые.
HOOK = None
STOP = threading.Event()


def emit(kind, **kw):
    h = HOOK
    if h:
        try:
            h(kind, kw)
        except Exception:
            pass


def arcname(path):
    """Путь источника -> имя в архиве/каталоге: 'D:\\a\\b.txt' -> 'D/a/b.txt', '\\\\nas\\s\\f' -> 'nas/s/f'."""
    p = os.path.abspath(path)
    drive, rest = os.path.splitdrive(p)
    drive = drive.replace(":", "").replace("\\", "/").strip("/")
    parts = [x for x in (drive + "/" + rest.replace("\\", "/")).split("/") if x]
    return "/".join(parts)


def source_labels(sources):
    """Имя корня для каждого источника: последняя папка пути (D:/Data/GIS -> GIS), для корня диска - буква диска,
    для сетевого корня - сервер_ресурс. Одинаковые имена различаются суффиксом -2, -3 (по порядку источников)."""
    out, used = [], {}
    for src in sources:
        p = os.path.abspath(src)
        drive, rest = os.path.splitdrive(p)
        parts = [x for x in rest.replace("\\", "/").split("/") if x]
        if parts:
            label = parts[-1]
        else:
            label = drive.replace(":", "").strip("\\/").replace("\\", "_").replace("/", "_") or "root"
        key = label.lower()
        used[key] = used.get(key, 0) + 1
        out.append(label if used[key] == 1 else "%s-%d" % (label, used[key]))
    return out


def catalog_name(path, root, label):
    """Имя файла в каталоге: корень - папка, заданная в программе (источник), под своим именем."""
    if os.path.isfile(root):
        return label
    rel = os.path.relpath(os.path.abspath(path), os.path.abspath(root))
    return "/".join([label] + [x for x in rel.replace("\\", "/").split("/") if x and x != "."])


def names_for_path(cat, path):
    """Возможные имена файла в каталоге по его реальному пути (по источникам всех серий; старый формат - запасным)."""
    out = []
    for s in cat.list_series():
        srcs = list(s["sources"])
        for src, label in zip(srcs, source_labels(srcs)):
            a, b = os.path.abspath(src), os.path.abspath(path)
            if os.path.normcase(b) == os.path.normcase(a) or os.path.normcase(b).startswith(os.path.normcase(a).rstrip("\\/") + os.sep):
                out.append(catalog_name(b, a, label))
    parts = arcname(path).split("/")
    out += ["/".join(parts[i:]) for i in range(len(parts))]       # запасной вариант: от полного пути к одному имени
    return out


def fmt_size(n):
    for u in ("Б", "КиБ", "МиБ", "ГиБ", "ТиБ"):
        if n < 1024 or u == "ТиБ":
            return "%.1f %s" % (n, u) if u != "Б" else "%d Б" % n
        n /= 1024.0


def rate(nbytes, seconds):
    return "%.0f МиБ/с" % (nbytes / 1048576.0 / seconds) if seconds > 0 else "-"


class Tee:
    """Дублирует вывод в журнал (UTF-8), чтобы не зависеть от кодировки консоли."""

    def __init__(self, console, f):
        self.console, self.f = console, f

    def write(self, s):
        self.console.write(s)
        self.f.write(s)
        self.f.flush()

    def flush(self):
        self.console.flush()


def confirm(a, what):
    if a.yes:
        return
    print(what)
    if input("Для продолжения введите YES: ").strip() != "YES":
        raise CliError("отменено")


# --- открытие ленты / проверка метки ---------------------------------------------------------
def open_tape(a):
    if a.emulator:
        t = FileTape.load(a.emulator) if os.path.exists(a.emulator) else FileTape(block_size=a.block_size)
        t.serial = a.emu_serial
        t.capacity_blocks = a.emu_capacity_blocks
        t.hard_blocks = a.emu_hard_blocks
        t.report_free = not a.emu_hide_free
        t._emu_path = a.emulator
    else:
        from .spti import SptiTape
        t = SptiTape(a.device, a.block_size, require_media=getattr(a, "require_media", True))
    limit = getattr(a, "limit_gb", None)
    if limit:
        t = LimitedTape(t, limit * 1024 ** 3)     # тестовый режим: кассета «заполняется» после limit ГиБ
    return t


def close_tape(t):
    path = getattr(t, "_emu_path", None)
    if path:
        t.save(path)
    t.close()


def read_label(tape):
    tape.rewind()
    try:
        return json.loads(read_member_bytes(tape, 0, 0).decode("utf-8"))
    except (TapeError, ValueError, OSError):
        return None


def ensure_registered(tape, cat, for_write=False, series=None):
    """Проверить метку и каталог. series: серия, которой должна принадлежать кассета (для записи)."""
    serial = tape.cartridge_serial()
    label = read_label(tape)
    if not label or label.get("format") != LABEL_FORMAT:
        raise CliError("кассета %s не инициализирована (нет метки tapebk). Команда: init" % serial)
    if label["serial"] != serial:
        raise CliError("серийник в метке (%s) не совпадает с MAM (%s)" % (label["serial"], serial))
    if label["block_size"] != tape.block_size:
        raise CliError("размер блока ленты %d, а в приводе %d (--block-size)"
                       % (label["block_size"], tape.block_size))
    row = cat.db.execute("SELECT notes, series, label FROM tapes WHERE serial=?", (serial,)).fetchone()
    if not row:
        raise CliError("кассеты %s нет в каталоге %s" % (serial, cat.db.execute("PRAGMA database_list").fetchone()[2]))
    # в метках, записанных до введения серий, поля series нет: тогда верен каталог
    if label.get("series") and label["series"] != row["series"]:
        raise CliError("метка на ленте (серия %s) и каталог (серия %s) расходятся"
                       % (label["series"], row["series"]))
    if series is not None and row["series"] != series:
        raise CliError("кассета %s (%s) принадлежит серии %s, а выбрана серия %s. "
                       "Вставьте кассету серии %s или выберите серию %s."
                       % (serial, row["label"], row["series"], series, series, row["series"]))
    if for_write and row["notes"] == "full":
        raise CliError("кассета %s заполнена. Вставьте другую (init) или переинициализируйте эту (init --force)" % serial)
    cat.db.execute("UPDATE tapes SET passes=COALESCE(passes,0)+1 WHERE serial=?", (serial,))     # счётчик использований
    cat.db.commit()
    return serial, label


def get_series_or_fail(cat, name):
    s = cat.get_series(name)
    if s:
        return s
    if name == DEFAULT_SERIES:
        cat.ensure_default_series()
        return cat.get_series(name)
    raise CliError("серии %s нет. Создайте её: tapebk series add %s --source ПУТЬ" % (name, name))


# --- команды ---------------------------------------------------------------------------------
def cmd_init(a, cat):
    ser = get_series_or_fail(cat, a.series)
    tape = open_tape(a)
    try:
        serial = tape.cartridge_serial()
        tape.rewind()
        try:
            blank = tape.read_block() is EOD
        except TapeError as e:
            # чужой формат (другая длина блока и т.п.): читать нечего, значит лента не пуста
            print("Чтение начала ленты не удалось (%s): считаю, что на ленте чужие данные." % e)
            blank = False
        if not blank and not a.force:
            raise CliError("лента %s не пуста. Данные будут потеряны; если это точно нужно: --force" % serial)
        name = a.label or cat.next_label(ser["name"])
        other = cat.db.execute("SELECT serial FROM tapes WHERE label=? AND serial<>?", (name, serial)).fetchone()
        if other:
            raise CliError("метка %r уже занята кассетой %s" % (name, other["serial"]))
        confirm(a, "ИНИЦИАЛИЗАЦИЯ кассеты %s (метка %r, серия %s): перезапись начала ленты!"
                % (serial, name, ser["name"]))
        label = {"format": LABEL_FORMAT, "serial": serial, "label": name, "series": ser["name"],
                 "block_size": tape.block_size, "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
        tape.rewind()
        readme = TAPE_README.format(label=name, series=ser["name"], serial=serial, block_size=tape.block_size)
        res = write_session(tape, [("LABEL.json", json.dumps(label, ensure_ascii=False).encode("utf-8")),
                                   ("README.txt", readme.encode("utf-8"))])
        cat.add_tape(serial, name, series=ser["name"])
        # прежнее содержимое кассеты стёрто: его версии больше нельзя восстановить
        cat.db.execute("UPDATE sessions SET status='erased' WHERE tape_serial=?", (serial,))
        cat.db.execute("UPDATE tapes SET label=?, series=?, notes=NULL, bytes_written=0 WHERE serial=?",
                       (name, ser["name"], serial))
        cat.db.commit()
        sid = cat.begin_session(serial, res["start"], tape.block_size, kind="label")
        res["files"] = []                       # служебные LABEL.json и README.txt в список файлов не попадают
        cat.finish_session(sid, res)
        print("Кассета %s инициализирована, метка %r, серия %s." % (serial, name, ser["name"]))
    finally:
        close_tape(tape)


def parse_size(s):
    s = s.strip().lower()
    mult = {"k": 1024, "m": 1024 ** 2}
    return int(s[:-1]) * mult[s[-1]] if s[-1] in mult else int(s)


def cmd_bench(a, cat):
    """Замер скорости: запись и чтение синтетических блоков. СТИРАЕТ ленту с начала."""
    sizes = [parse_size(x) for x in a.sizes.split(",")]
    tape = open_tape(a)
    try:
        serial = tape.cartridge_serial()
        if not a.force:
            raise CliError("bench стирает ленту %s с начала; нужен --force (потом заново init)" % serial)
        confirm(a, "BENCH: кассета %s будет ПЕРЕЗАПИСАНА с начала (%s МиБ на каждый размер блока)." % (serial, a.size_mb))
        pool_len = 64 * 1024 * 1024
        pool = os.urandom(pool_len) if a.data == "random" else bytes(pool_len)
        total = a.size_mb * 1024 * 1024
        print("Данные: %s. Привод и хост: запись/чтение одной командой на блок." % a.data)
        for bs in sizes:
            tape.set_block_size(bs)
            n = max(1, total // bs)

            def block(i):
                o = (i * bs) % (pool_len - bs)
                return pool[o:o + bs]

            try:
                tape.rewind()
                t0 = time.time()
                for i in range(n):
                    tape.write_block(block(i))
                tape.write_filemark()
                tw = time.time() - t0
            except TapeError as e:
                print("Блок %7s: не работает (%s), пропускаю" % (fmt_size(bs), e))
                continue
            h = hashlib.sha256()
            for i in range(n):
                h.update(block(i))
            tape.rewind()
            hr = hashlib.sha256()
            t0 = time.time()
            cnt = 0
            while True:
                b = tape.read_block()
                if not isinstance(b, bytes):
                    break
                hr.update(b)
                cnt += 1
            tr = time.time() - t0
            nbytes = n * bs
            ok = "хеш совпал" if (cnt == n and hr.digest() == h.digest()) else "ОШИБКА: данные не совпали (%d из %d блоков)" % (cnt, n)
            print("Блок %7s: запись %s (%.1f с), чтение %s (%.1f с), %s"
                  % (fmt_size(bs), rate(nbytes, tw), tw, rate(nbytes, tr), tr, ok))
        print("Лента стёрта замером: перед работой выполните init (--force).")
    finally:
        close_tape(tape)


def record_health(cat, st, op=None, quiet=False):
    """Сохранить снимок здоровья кассеты из состояния привода. Не роняет основную работу."""
    from . import tapehealth
    try:
        serial = ((st or {}).get("cartridge") or {}).get("serial")
        if not serial or not cat.db.execute("SELECT 1 FROM tapes WHERE serial=?", (serial,)).fetchone():
            return None
        a = cat.log_health(serial, st.get("health"), op)
    except Exception as e:
        print("Здоровье кассеты: не записано (%s)" % e)
        return None
    if not quiet or a["level"] in ("warn", "bad"):
        for line in tapehealth.format_health(st.get("health"), a):
            print(("! " if a["level"] in ("warn", "bad") else "") + line)
    return a


def record_drive(cat, tape, quiet=False, op=None):
    """Снять состояние привода, записать в журнал, заметить новую чистку. Не роняет основную работу."""
    from .driveinfo import format_status, alerts
    try:
        st = tape.drive_status()
    except (TapeError, OSError, NotImplementedError) as e:
        print("Журнал привода: состояние не прочитано (%s)" % e)
        return None
    prev = cat.last_drive()
    cat.log_drive(st)
    now_c = st["stats"].get("cleaning_ops")
    if prev is not None and now_c is not None and prev["cleaning_ops"] is not None and now_c > prev["cleaning_ops"]:
        cat.log_cleaning(None, None, "обнаружена по счётчику привода: %d -> %d" % (prev["cleaning_ops"], now_c))
        print("Журнал чисток: привод выполнил чистку (счётчик %d -> %d). "
              "Серийник и остаток циклов кассеты внесите: tapebk clean --cartridge СЕРИЙНИК --remaining N"
              % (prev["cleaning_ops"], now_c))
    if not quiet:
        for line in format_status(st):
            print(line)
    else:
        for w in alerts(st):
            print("! " + w)
    record_health(cat, st, op or "drive", quiet)
    return st


def cmd_drive(a, cat):
    a.require_media = False          # состояние привода читается и без кассеты
    tape = open_tape(a)
    try:
        record_drive(cat, tape)
    finally:
        close_tape(tape)


def cmd_health(a, cat):
    names = {"ok": "в порядке", "warn": "внимание", "bad": "ПЛОХО", "unknown": "нет данных"}
    rows = cat.db.execute("SELECT serial, label FROM tapes ORDER BY label").fetchall()
    if a.tape:
        rows = [r for r in rows if a.tape in (r["serial"], r["label"])]
        if not rows:
            print("Кассеты %s нет в каталоге." % a.tape)
            return 1
    for r in rows:
        hist = cat.health_history(r["serial"], a.history if a.tape else 1)
        if not hist:
            print("%s (%s): снимков здоровья ещё нет" % (r["label"], r["serial"]))
            continue
        for h in hist:
            v = (h["health"] or {}).get("volume") or {}
            print("%s (%s) %s [%s]: %s; монтирований %s, повторов записи %s, неисправимых %s/%s%s"
                  % (r["label"], r["serial"], h["ts"], h["op"] or "-", names.get(h["level"], h["level"]),
                     v.get("mounts"), v.get("write_retries"), v.get("write_unrecovered"), v.get("read_unrecovered"),
                     ("; " + "; ".join(h["assess"]["reasons"])) if h["assess"] and h["assess"]["reasons"] else ""))


def cmd_clean(a, cat):
    cat.log_cleaning(a.cartridge, a.remaining, a.notes)
    print("Чистка записана: кассета %s, остаток циклов %s." % (a.cartridge, a.remaining))


def cmd_probe(a, cat):
    """Только чтение: серийник, позиция, что отдаёт чтение с начала ленты. Ничего не пишет."""
    tape = open_tape(a)
    try:
        print("Серийник кассеты (MAM): %s" % tape.cartridge_serial())
        tape.rewind()
        print("Позиция после перемотки: %s" % tape.position())
        for i in range(a.blocks):
            try:
                r = tape.read_block()
            except TapeError as e:
                print("Чтение объекта %d: ОШИБКА %s" % (i, e))
                break
            if isinstance(r, bytes):
                print("Чтение объекта %d: блок %d байт, начало %r" % (i, len(r), r[:32]))
            else:
                print("Чтение объекта %d: %r" % (i, r))
                if r is EOD:
                    break
        tape.rewind()
    finally:
        close_tape(tape)


def resolve_series(a, cat):
    """Серия команды и ее источники/исключения. Пути из командной строки заменяют источники серии
    на один запуск (в самой серии ничего не меняется); исключения серии действуют всегда."""
    s = get_series_or_fail(cat, a.series)
    if s["mode"] == "once":
        sources = list(a.sources)
        if not sources:
            raise CliError("серия %s - разовая запись: у неё нет источников, укажите файлы или папки в команде: "
                           "tapebk write ПУТЬ.. --series %s" % (s["name"], s["name"]))
        return s, sources, list(s["excludes"]) + list(a.exclude)
    sources = list(a.sources) or list(s["sources"])
    if not sources:
        raise CliError("у серии %s нет источников: укажите пути в команде или добавьте их: "
                       "tapebk series edit %s --source ПУТЬ" % (s["name"], s["name"]))
    return s, sources, list(s["excludes"]) + list(a.exclude)


def once_labels(sources):
    """Корни имён для разовой записи: у папки - её имя (повтор получает -2, -3), у файла - имя файла без суффиксов
    (одноимённые разные файлы различает once_name)."""
    return [os.path.basename(os.path.abspath(src)) if os.path.isfile(src) else lab
            for src, lab in zip(sources, source_labels(sources))]


def once_name(cat, series, name, size, mtime, taken):
    """Имя файла разовой записи -> (имя, уже_записан). Тот же файл (имя, размер, mtime) в серии не пишется второй раз;
    другой файл с тем же именем получает суффикс ' (2)', ' (3)' перед расширением, чтобы не стать «версией» чужого."""
    base, ext = os.path.splitext(name)
    n = 1
    while True:
        cand = name if n == 1 else "%s (%d)%s" % (base, n, ext)
        v = cat.latest(cand, series)
        if v is not None and v["size"] == size and v["mtime"] == mtime:
            return cand, True
        if v is None and cand not in taken:
            return cand, False
        n += 1


def build_plan(sources, exclude, cat, series, mapper=None, once=False):
    """Сканирование + сравнение с каталогом серии. Возвращает (к записи, пропущено, ошибки).

    mapper(путь) -> путь для чтения (теневая копия VSS); в каталог файл попадает под обычным именем.
    once - серия разовой записи: источники - выбранные файлы и папки, записанное ранее пропускается как дубль."""
    todo, skipped, errors = [], 0, []
    scanned, sbytes, last_emit = 0, 0, 0.0
    taken = set()
    for root_arg, label in zip(sources, once_labels(sources) if once else source_labels(sources)):
        if os.path.isfile(root_arg):
            walk = [(os.path.dirname(os.path.abspath(root_arg)), [], [os.path.basename(root_arg)])]
        else:
            walk = os.walk(root_arg, onerror=lambda e: errors.append(str(e)))
        for d, dirs, names in walk:
            if time.monotonic() - last_emit > 0.25:           # ход сканирования для интерфейса: ограничено по частоте
                last_emit = time.monotonic()
                emit("scan", files=scanned, bytes=sbytes, todo=len(todo), skipped=skipped, errors=len(errors), dir=d, source=label)
            if exclude:      # исключённые папки не обходим вовсе (node_modules, .git, @eaDir...)
                dirs[:] = [x for x in dirs if not any(fnmatch.fnmatch(os.path.join(d, x, "x"), pat) for pat in exclude)]
            for n in names:
                p = os.path.join(d, n)
                if any(fnmatch.fnmatch(p, pat) or fnmatch.fnmatch(n, pat) for pat in exclude):
                    continue
                try:
                    if os.path.islink(p) or not os.path.isfile(p):
                        continue
                    st = os.stat(p)
                except OSError as e:
                    errors.append("%s: %s" % (p, e))
                    continue
                name = catalog_name(p, root_arg, label)
                scanned += 1
                sbytes += st.st_size
                if once:
                    name, dup = once_name(cat, series, name, st.st_size, int(st.st_mtime), taken)
                    if dup:
                        skipped += 1
                    else:
                        taken.add(name)
                        todo.append((name, mapper(p) if mapper else p, st.st_size))
                elif cat.is_unchanged(name, st.st_size, int(st.st_mtime), series):
                    skipped += 1
                else:
                    todo.append((name, mapper(p) if mapper else p, st.st_size))
    emit("scan", files=scanned, bytes=sbytes, todo=len(todo), skipped=skipped, errors=len(errors), dir="", source="", final=True)
    return todo, skipped, errors


def estimate_compression(todo, budget_bytes=96 * 1024 ** 2, budget_s=25.0, chunk=256 * 1024):
    """Оценка аппаратного сжатия по выборке: из случайных файлов читаются куски (начало, середина, конец), каждый сжимается
    отдельно с маленьким окном (1 КиБ, как у привода LTO), по расширениям считается доля сжатия и переносится на весь объём.
    Это оценка порядка величины (реальный результат отличается на 10-30%), не гарантия. -> dict или None."""
    import random
    import zlib
    files = [t for t in todo if t[2] > 0]
    total = sum(t[2] for t in files)
    if not files:
        return None
    emit("estimate", files=len(files))
    t0 = time.time()
    random.Random(7).shuffle(files)               # воспроизводимая выборка
    stats, sampled, nfiles, partial = {}, 0, 0, False
    for name, path, size in files:
        if sampled >= budget_bytes or time.time() - t0 > budget_s:
            partial = True
            break
        ext = os.path.splitext(name)[1].lower() or "(без расширения)"
        offs = [0] if size <= 2 * chunk else sorted({0, (size // 2) // chunk * chunk, max(0, size - chunk)})
        try:
            with open(path, "rb") as f:
                for off in offs:
                    f.seek(off)
                    data = f.read(min(chunk, size - off))
                    if not data:
                        continue
                    c = zlib.compressobj(6, zlib.DEFLATED, 10)
                    out = len(c.compress(data)) + len(c.flush())
                    st = stats.setdefault(ext, [0, 0])
                    st[0] += len(data)
                    st[1] += min(out, len(data))          # привод не раздувает несжимаемое: такие блоки идут как есть
                    sampled += len(data)
        except OSError:
            continue
        nfiles += 1
    if not sampled:
        return None
    overall = sum(v[1] for v in stats.values()) / sum(v[0] for v in stats.values())
    by_ext = {}
    for name, _, size in todo:
        e = os.path.splitext(name)[1].lower() or "(без расширения)"
        row = by_ext.setdefault(e, [0, 0])
        row[0] += size
        row[1] += 1
    est, rows = 0.0, []
    for e, (b, n) in by_ext.items():
        s = stats.get(e)
        share = (s[1] / s[0]) if s and s[0] else overall      # доля места после сжатия
        est += b * share
        rows.append({"ext": e, "bytes": b, "files": n, "ratio": round(1 / share, 2) if share > 0 else 1.0,
                     "sampled": bool(s and s[0])})
    rows.sort(key=lambda r: -r["bytes"])
    return {"ratio": round(total / est, 2) if est > 0 else 1.0, "bytes": total, "est_bytes": int(est),
            "sampled_bytes": sampled, "sampled_files": nfiles, "seconds": round(time.time() - t0, 1),
            "partial": partial, "by_ext": rows[:8]}


def compression_verdict(ratio):
    return "хорошо сжимаются" if ratio >= 1.5 else "сжимаются умеренно" if ratio >= 1.1 else "почти не сжимаются"


def print_plan(todo, skipped, errors):
    total = sum(s for _, _, s in todo)
    print("К записи: %d файлов, %s. Без изменений (пропущено): %d. Ошибок чтения: %d."
          % (len(todo), fmt_size(total), skipped, len(errors)))
    for e in errors[:10]:
        print("  ! " + e)


def _real_path(src, label, name):
    """Реальный путь файла по имени в каталоге (label/относительный путь)."""
    if name == label:
        return src
    return os.path.join(src, *name[len(label) + 1:].split("/"))


def find_deleted(cat, series, sources):
    """Файлы серии, записанные на ленту, но исчезнувшие из источников. -> (новые_имена, вернувшиеся_имена, подозрительно).

    Источник, который не открывается (нет диска, NAS выключен), пропускается. Если «исчезло» больше половины
    файлов источника (от 20 штук), считаем, что источник пуст из-за сбоя (не примонтирован): ничего не помечаем."""
    gone_now, back, suspicious = [], [], False
    known_gone = cat.gone_names(series)
    for src, label in zip(sources, source_labels(sources)):
        if not os.path.exists(src):
            continue
        if os.path.isdir(src):
            try:
                os.listdir(src)
            except OSError:
                continue
        like = label.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"
        names = [r[0] for r in cat.db.execute(
            "SELECT DISTINCT f.path FROM files f JOIN sessions s ON s.id=f.session_id JOIN tapes t ON t.serial=s.tape_serial "
            "WHERE t.series=? AND s.kind='data' AND s.status IN ('done','verified') AND (f.path=? OR f.path LIKE ? ESCAPE '\\')",
            (series, label, like))]
        missing = [n for n in names if not os.path.lexists(_real_path(src, label, n))]
        if len(names) >= 20 and len(missing) > len(names) / 2:
            suspicious = True
            continue
        gone_now += [n for n in missing if n not in known_gone]
        back += [n for n in names if n in known_gone and n not in missing]
    return gone_now, back, suspicious


def record_deleted(cat, series, sources):
    """Обновить в каталоге пометки «удалён в источнике» и рассказать об этом. -> число помеченных файлов серии."""
    try:
        new, back, suspicious = find_deleted(cat, series, sources)
    except sqlite3.Error as e:
        print("! удалённые файлы не проверены: %s" % e)
        return 0
    if suspicious:
        print("! Похоже, источник пуст или недоступен (исчезла большая часть файлов): пометки об удалении не обновлены.")
    if new:
        cat.mark_gone(series, new)
    if back:
        cat.clear_gone(series, back)
    total = len(cat.gone_names(series))
    if total:
        print("Удалено в источнике: %d %s (на лентах остаются, найти их можно в каталоге)%s."
              % (total, "файл" if total == 1 else "файлов", ", из них новых %d" % len(new) if new else ""))
    return total


def _decode_out(b):
    for enc in ("utf-8", "cp866"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "replace")


def run_hook(kind, cmd, s, sources, result=None):
    """Команда серии до/после записи. True - завершилась кодом 0. Вывод попадает в журнал."""
    cmd = (cmd or "").strip()
    if not cmd:
        return True
    env = dict(os.environ, HOVA_SERIES=s["name"], HOVA_PHASE=kind, HOVA_SOURCES=os.pathsep.join(sources))
    if result:
        env["HOVA_RESULT"] = result
    print("Команда %s записи: %s" % ("перед" if kind == "before" else "после", cmd))
    try:
        p = subprocess.run(cmd, shell=True, env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=HOOK_TIMEOUT,
                           creationflags=0x08000000 if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        print("! команда не уложилась в %d мин и остановлена" % (HOOK_TIMEOUT // 60))
        return False
    except OSError as e:
        print("! команду не удалось запустить: %s" % e)
        return False
    lines = (_decode_out(p.stdout) + _decode_out(p.stderr)).strip().splitlines()
    for ln in lines[-40:]:
        print("  | " + ln)
    if p.returncode != 0:
        print("! команда завершилась с кодом %d" % p.returncode)
        return False
    print("Команда выполнена.")
    return True


def apply_compression(tape, mode):
    """Применить настройку сжатия серии ('' - не трогать). Ошибка настройки не прерывает запись."""
    try:
        if mode in ("on", "off"):
            before = tape.compression_state()
            now = tape.set_compression(mode == "on")
            if now is None:
                print("Аппаратное сжатие: этот привод не позволяет управлять им.")
            else:
                print("Аппаратное сжатие: %s (было: %s)." % ("включено" if now else "выключено",
                                                            {True: "включено", False: "выключено", None: "неизвестно"}[before]))
        else:
            st = tape.compression_state()
            if st is not None:
                print("Аппаратное сжатие привода: %s (настройка серии: как у привода)." % ("включено" if st else "выключено"))
    except TapeError as e:
        print("! аппаратное сжатие не настроено: %s" % e)


def cmd_plan(a, cat):
    s, sources, excludes = resolve_series(a, cat)
    print("Серия %s: источники %s" % (s["name"], ", ".join(sources)))
    once = s["mode"] == "once"
    todo, skipped, errors = build_plan(sources, excludes, cat, s["name"], once=once)
    print_plan(todo, skipped, errors)
    if not once:
        record_deleted(cat, s["name"], sources)
    if getattr(a, "estimate", False):
        est = estimate_compression(todo)
        if est:
            print("Ожидаемое сжатие на приводе: около %.2f:1 (%s): запишется порядка %s вместо %s. Оценка по выборке %s, "
                  "реальный результат может отличаться." % (est["ratio"], compression_verdict(est["ratio"]), fmt_size(est["est_bytes"]),
                                                            fmt_size(est["bytes"]), fmt_size(est["sampled_bytes"])))
    for name, _, size in todo[:a.show]:
        print("  + %s (%s)" % (name, fmt_size(size)))
    if len(todo) > a.show:
        print("  ... и ещё %d" % (len(todo) - a.show))


def take(pending, session_limit, tape_limit):
    """Файлы из очереди, укладывающиеся в размер сеанса и в остаток ленты. -> (часть, остаток).

    Файл, который не влезает в остаток ленты, пропускается (остаётся в очереди), а дальше берутся более мелкие:
    хвост кассеты не пропадает зря. Порядок остальных файлов сохраняется."""
    part, rest, size = [], [], 0
    for i, item in enumerate(pending):
        fits_tape = tape_limit is None or size + item[2] <= tape_limit
        if not fits_tape:
            rest.append(item)
            continue
        if part and size + item[2] > session_limit:
            rest.extend(pending[i:])            # сеанс заполнен
            return part, rest
        part.append(item)
        size += item[2]
    return part, rest


def check_session(tape, cat, srow, progress=None):
    """Прочитать сеанс с ленты и сверить с каталогом. Возвращает список расхождений."""
    want = {r["path"]: (r["size"], r["sha256"]) for r in
            cat.db.execute("SELECT path,size,sha256 FROM files WHERE session_id=?", (srow["id"],))}
    got = {n: (s, h) for n, s, h in read_all(tape, srow["start_obj"], progress)}
    bad = ["нет на ленте: " + p for p in want if p not in got]
    bad += ["не совпадает: " + p for p in want if p in got and got[p] != want[p]]
    return bad


def write_catalog_copy(tape, cat):
    fd, snap = tempfile.mkstemp(suffix=".sqlite")
    os.close(fd)
    try:
        dst = sqlite3.connect(snap)
        cat.db.backup(dst)
        dst.close()
        emit("catalog_copy")
        tape.space_to_eod()
        write_session(tape, [("CATALOG-%s.sqlite" % time.strftime("%Y%m%d-%H%M%S"), snap)])
        print("Копия каталога записана на ленту.")
    finally:
        os.remove(snap)


def open_shadow(sources):
    """Теневые копии томов для локальных источников. Если для тома не вышло - читаем его напрямую."""
    from .vss import ShadowSet, VssError
    sh = ShadowSet()
    for src in sources:
        try:
            before = len(sh.vols)
            sh.add_path(src)
            if len(sh.vols) > before:
                print("Теневая копия тома %s создана: файлы, открытые другими программами, читаются из неё." %
                      os.path.splitdrive(os.path.abspath(src))[0])
        except VssError as e:
            print("! теневая копия для %s не создана (%s): файлы читаются напрямую, занятые будут пропущены" % (src, e))
    return sh


def cmd_write(a, cat):
    s, sources, excludes = resolve_series(a, cat)
    once = s["mode"] == "once"
    hooks = not getattr(a, "no_hooks", False) and not once
    if hooks and not run_hook("before", s.get("before_cmd"), s, sources):
        raise CliError("команда перед записью завершилась с ошибкой: запись не начата (отключить команды: --no-hooks)")
    shadow = open_shadow(sources) if (not once and (s.get("vss") or getattr(a, "vss", False))) else None
    try:
        res = _cmd_write(a, cat, s, sources, excludes, shadow.map if shadow else None)
    finally:
        if shadow:
            shadow.close()
    if hooks:
        run_hook("after", s.get("after_cmd"), s, sources, result="ok")
    return res


def _cmd_write(a, cat, s, sources, excludes, mapper):
    print("Серия %s: источники %s" % (s["name"], ", ".join(sources)))
    once = s["mode"] == "once"
    todo, skipped, errors = build_plan(sources, excludes, cat, s["name"], mapper, once=once)
    print_plan(todo, skipped, errors)
    if not once:
        record_deleted(cat, s["name"], sources)
    if not todo:
        return
    session_gb = a.session_gb if a.session_gb is not None else s["session_gb"]
    verify = s["verify"] and not a.no_verify
    tape = open_tape(a)
    try:
        serial, label = ensure_registered(tape, cat, for_write=True, series=s["name"])
        apply_compression(tape, s.get("compression", ""))
        cap = tape.capacity_bytes()
        # запас: 0.5% ёмкости, но не меньше 1 ГиБ (на эмуляторе с крошечной лентой - 10% ёмкости)
        reserve = max(min(RESERVE_MIN, cap // 10), int(cap * 0.005)) if cap else RESERVE_MIN
        if cap:
            too_big = [t for t in todo if t[2] > cap - reserve]
            for name, _, size in too_big:
                print("  ! файл не помещается даже на пустую кассету (%s), пропущен: %s" % (fmt_size(size), name))
            todo = [t for t in todo if t[2] <= cap - reserve]
        total = sum(s for _, _, s in todo)
        confirm(a, "ЗАПИСЬ серии %s на кассету %s (%s): %d файлов, %s."
                % (s["name"], serial, label.get("label"), len(todo), fmt_size(total)))

        emit("write_start", series=s["name"], tape=serial, label=label.get("label"),
             files=len(todo), bytes=total)
        pending, new_sessions, tape_full, overflow = list(todo), [], False, False
        while pending and not tape_full and not STOP.is_set():
            free = tape.free_bytes()
            part, rest = take(pending, int(session_gb * 1024 ** 3), None if free is None else free - reserve)
            if not part:
                tape_full = True
                break
            tape.space_to_eod()
            sid = cat.begin_session(serial, tape.position(), tape.block_size)
            t0 = time.time()
            emit("session_start", session_id=sid, n=len(new_sessions) + 1, files=len(part),
                 bytes=sum(x[2] for x in part), start_obj=tape.position(), block_size=tape.block_size)
            try:
                res = write_session(tape, [(n, p) for n, p, _ in part],
                                    buffer_mb=a.buffer_mb, threads=a.read_threads,
                                    progress=lambda tot, nm, buf: emit("bytes", total=tot, name=nm, buffer=buf))
            except TapeFull:
                cat.set_status(sid, "failed")
                print("Конец ленты во время сеанса %d: его файлы в каталог не внесены, "
                      "они будут записаны на следующую кассету." % sid)
                tape_full = overflow = True
                break
            except Exception:
                cat.set_status(sid, "failed")
                raise
            cat.finish_session(sid, res)
            new_sessions.append(sid)
            pending = rest
            for name, err in res["skipped"]:
                print("  ! пропущен (не прочитался): %s: %s" % (name, err))
            for name in res["changed"]:
                print("  ! изменился во время чтения, будет записан заново при следующем запуске: " + name)
            dt = time.time() - t0
            emit("session_done", session_id=sid, bytes=res["bytes"], files=len(part), seconds=dt)
            print("Сеанс %d: %d файлов, %s, %.1f с, %s (чтение источника + запись; ожидание: источник %.0f с, лента %.0f с; файловая метка %.1f с)"
                  % (sid, len(part), fmt_size(res["bytes"]), dt, rate(res["bytes"], dt),
                     res.get("wait_source", 0), res.get("wait_tape", 0), res.get("fm_time", 0)))
            if res["eom"]:
                tape_full = True
        stopped = bool(pending) and not tape_full and STOP.is_set()
        if stopped:
            print("Остановлено по запросу после сеанса. Не записано: %d файлов; повторите write, чтобы продолжить."
                  % len(pending))
        if tape_full:
            cat.db.execute("UPDATE tapes SET notes='full' WHERE serial=?", (serial,))
            cat.db.commit()

        if not overflow:
            try:
                write_catalog_copy(tape, cat)
            except TapeError as e:
                print("Копию каталога на эту ленту записать не удалось: %s" % e)
        try:
            if new_sessions and verify:
                verify_ids(tape, cat, new_sessions)
        finally:
            record_drive(cat, tape, quiet=True, op="write")

        if pending and not stopped:
            left = sum(s for _, _, s in pending)
            if a.eject_when_full:
                try:
                    tape.unload()
                except TapeError as e:
                    print("Кассету выгрузить не удалось: %s" % e)
            raise NeedNewTape(
                "кассета %s заполнена. Не записано: %d файлов, %s. Смените кассету, выполните "
                "'tapebk init --series %s' (для кассеты с чужими данными добавьте --force) и повторите ту же "
                "команду write: запись продолжится с места остановки (записанное пропускается)."
                % (serial, len(pending), fmt_size(left), s["name"]))
    finally:
        close_tape(tape)


def cmd_eject(a, cat):
    tape = open_tape(a)
    try:
        tape.unload()
        print("Кассета выгружена.")
    finally:
        close_tape(tape)


def verify_ids(tape, cat, ids):
    failed = 0
    sizes = {sid: cat.db.execute("SELECT nbytes FROM sessions WHERE id=?", (sid,)).fetchone()[0] for sid in ids}
    emit("verify_start", bytes=sum(sizes.values()), sessions=len(ids))
    base = 0
    for i, sid in enumerate(ids):
        srow = cat.db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        emit("verify_session", session_id=sid, index=i + 1, of=len(ids), bytes=srow["nbytes"], base=base)
        base += srow["nbytes"]
        t0 = time.time()
        tape.locate(srow["start_obj"])          # перемотка к сеансу считается отдельно: на ленте это десятки секунд
        t_loc = time.time() - t0
        t1 = time.time()
        bad = check_session(tape, cat, srow, progress=lambda n: emit("verify_bytes", done=n))
        dt = time.time() - t1
        print("Сеанс %d: позиционирование %.1f с, чтение %.1f с, %s" % (sid, t_loc, dt, rate(srow["nbytes"], dt)))
        cat.set_status(sid, "failed" if bad else "verified")
        if bad:
            failed += 1
            print("Сеанс %d: ОШИБКИ (%d):" % (sid, len(bad)))
            for b in bad[:10]:
                print("   " + b)
        else:
            print("Сеанс %d: проверен, ошибок нет." % sid)
    if failed:
        raise CliError("проверка нашла ошибки в %d сеансах" % failed)


def cmd_verify(a, cat):
    tape = open_tape(a)
    try:
        serial, _ = ensure_registered(tape, cat)
        ids = [r["id"] for r in cat.db.execute(
            "SELECT id FROM sessions WHERE tape_serial=? AND kind='data' AND status IN ('done','verified') ORDER BY id",
            (serial,))]
        if a.session:
            ids = [i for i in ids if i == a.session]
        if a.sample and len(ids) > a.sample:
            import random
            ids = sorted(random.sample(ids, a.sample))       # выборочная проверка: N случайных сеансов
            print("Выборочная проверка: сеансы %s из доступных." % ", ".join(str(i) for i in ids))
        if not ids:
            print("Нет сеансов для проверки.")
            return
        try:
            verify_ids(tape, cat, ids)
        finally:
            record_drive(cat, tape, quiet=True, op="verify")
    finally:
        close_tape(tape)


def cmd_restore_test(a, cat):
    """Проверка восстановлением: несколько случайных файлов из разных сеансов кассеты в приводе читаются с ленты во
    временную папку, хеши сверяются, файлы удаляются. Результат попадает в историю проверок кассеты."""
    import random
    tape = open_tape(a)
    try:
        serial = tape.cartridge_serial()
    finally:
        close_tape(tape)
    row = cat.db.execute("SELECT label FROM tapes WHERE serial=?", (serial,)).fetchone()
    if not row:
        raise CliError("кассеты %s нет в каталоге" % serial)
    sessions = [r["id"] for r in cat.db.execute(
        "SELECT id FROM sessions WHERE tape_serial=? AND kind='data' AND status IN ('done','verified') ORDER BY id", (serial,))]
    if not sessions:
        raise CliError("на кассете %s нет записанных данных" % row["label"])
    pick = random.sample(sessions, min(a.files, len(sessions)))
    items, info = [], []
    for sid in sorted(pick):
        files = cat.db.execute("SELECT id, path, size FROM files WHERE session_id=?", (sid,)).fetchall()
        if not files:
            continue
        small = [f for f in files if f["size"] <= 512 * 1024 ** 2] or [min(files, key=lambda f: f["size"])]
        f = random.choice(small)
        vs = cat.versions(f["path"])
        idx = next((i for i, v in enumerate(vs) if v["id"] == f["id"]), None)
        if idx is not None:
            items.append((f["path"], idx))
            info.append({"path": f["path"], "size": f["size"], "session": sid})
    if not items:
        raise CliError("не нашлось файлов для проверки")
    print("Проверка восстановлением кассеты %s: %d файлов из %d сеансов." % (row["label"], len(items), len(pick)))
    tmp = tempfile.mkdtemp(prefix="hova-restore-test-")
    try:
        done, failed = restore_many(a, cat, items, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    nbytes = sum(i["size"] for i in info if i["path"] in done)
    cat.add_restore_test(serial, len(items), not failed, nbytes, {"files": info, "failed": failed})
    if failed:
        raise CliError("проверка восстановлением не пройдена: не восстановлено %d из %d файлов" % (len(failed), len(items)))
    print("Проверка восстановлением пройдена: %d из %d файлов восстановлены, хеши SHA-256 совпали." % (len(done), len(items)))


def cmd_catalog_recover(a, cat):
    """Достать с кассеты в приводе копию каталога. Ищет последний сеанс CATALOG-*.sqlite с конца ленты.
    Без --replace кладёт файл рядом с каталогом; с --replace заменяет им текущий каталог (старый - в .bak)."""
    tape = open_tape(a)
    try:
        print("Ищу копию каталога на ленте (с конца)…")
        found = find_last_catalog(tape, a.max_sessions)
        if not found:
            raise CliError("на кассете не найдено копии каталога в последних %d сеансах" % a.max_sessions)
        start, name = found
        out = a.output or os.path.join(os.path.dirname(os.path.abspath(a.catalog)),
                                       "catalog-recovered-%s.sqlite" % time.strftime("%Y%m%d-%H%M%S"))
        if os.path.exists(out):
            raise CliError("файл %s уже есть: укажите другой --output" % out)
        t0 = time.time()
        h, size = read_member(tape, start, 0, out)
        print("Прочитано %s (%s) за %.1f с." % (name, fmt_size(size), time.time() - t0))
    finally:
        close_tape(tape)
    try:
        db = sqlite3.connect(out)
        have = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"tapes", "sessions", "files"} <= have:
            raise sqlite3.DatabaseError("нет таблиц каталога")
        n_t, n_s, n_f = (db.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in ("tapes", "sessions", "files"))
        db.close()
    except sqlite3.DatabaseError as e:
        raise CliError("прочитанный файл не похож на каталог (%s): %s" % (e, out))
    print("Каталог на ленте: кассет %d, сеансов %d, записей файлов %d (копия %s). Файл: %s"
          % (n_t, n_s, n_f, name[len("CATALOG-"):-len(".sqlite")], out))
    if a.replace:
        cat.close()
        if os.path.exists(a.catalog) and os.path.getsize(a.catalog) > 0:
            bak = a.catalog + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
            shutil.copy2(a.catalog, bak)
            print("Прежний каталог сохранён: %s" % bak)
        shutil.copy2(out, a.catalog)
        print("Каталог заменён. Статусы сеансов в копии записаны на момент копирования: выполните проверку кассет.")
    else:
        print("Текущий каталог не тронут. Чтобы заменить им рабочий, повторите с --replace.")


def cmd_catalog_copy(a, cat):
    """Записать копию каталога на кассету в приводе (она уже умеет писаться после каждого write)."""
    tape = open_tape(a)
    try:
        ensure_registered(tape, cat, for_write=True)
        write_catalog_copy(tape, cat)
    finally:
        close_tape(tape)


def cmd_serve(a, cat):
    from .server import serve_main
    return serve_main(a)


def restore_many(a, cat, items, dest):
    """Восстановить несколько файлов с кассеты в приводе за одно открытие ленты.

    items: [(имя_в_каталоге, индекс_версии)]. Файлы читаются в порядке расположения на ленте, чтобы не мотать её
    туда-сюда; метка кассеты проверяется один раз. Возвращает (восстановлено, не_удалось) - списки имён.
    """
    plan, failed = [], []
    for name, idx in items:
        vs = cat.versions(name, getattr(a, "series", None))
        if idx < 0 or idx >= len(vs):
            print("Ошибка: в каталоге нет такой версии файла %s" % name)
            failed.append(name)
        else:
            plan.append((name, vs[idx]))
    if not plan:
        return [], failed
    plan.sort(key=lambda p: (p[1]["start_obj"], p[1]["offset"]))
    done, base = [], 0
    emit("restore_start", bytes=sum(v["size"] for _, v in plan), files=len(plan))
    tape = open_tape(a)
    try:
        serial, _ = ensure_registered(tape, cat)
        for name, v in plan:
            if v["tape_serial"] != serial:
                print("Ошибка: %s лежит на кассете %s, а в приводе %s" % (name, v["tape_serial"], serial))
                failed.append(name)
                continue
            target = os.path.join(dest, *name.split("/"))
            t0 = time.time()
            try:
                h, size = read_member(tape, v["start_obj"], v["offset"], target,
                                      progress=lambda n, b=base, nm=name: emit("restore_bytes", done=b + min(n, v["size"]), name=nm))
            except (TapeError, OSError) as e:
                print("Ошибка: не удалось прочитать %s: %s" % (name, e))
                failed.append(name)
                continue
            dt = time.time() - t0
            if h != v["sha256"]:
                print("ОШИБКА: хеш не совпал для %s (файл записан в %s)" % (name, target))
                failed.append(name)
                continue
            print("Восстановлено: %s (%s, %s), SHA-256 совпал." % (target, fmt_size(size), rate(size, dt)))
            done.append(name)
            base += v["size"]
            emit("restore_bytes", done=base, name=name)
    finally:
        close_tape(tape)
    return done, failed


def cmd_restore(a, cat):
    names = [a.path] if a.arcname else names_for_path(cat, a.path)
    name, versions = names[0], []
    for name in names:
        versions = cat.versions(name, a.series)
        if versions:
            break
    if not versions:
        raise CliError("в каталоге нет файла %s%s" % (name, " (серия %s)" % a.series if a.series else ""))
    if a.list:
        for i, v in enumerate(versions):
            print("[%d] %s  %s  лента %s (серия %s) сеанс %d" % (
                i, time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v["mtime"])),
                fmt_size(v["size"]), v["tape_serial"], v["series"], v["session_id"]))
        return
    v = versions[a.version]
    tape = open_tape(a)
    try:
        serial, _ = ensure_registered(tape, cat)
        if serial != v["tape_serial"]:
            raise CliError("нужна кассета %s, а в приводе %s" % (v["tape_serial"], serial))
        dest = os.path.join(a.dest, *name.split("/"))
        t0 = time.time()
        h, size = read_member(tape, v["start_obj"], v["offset"], dest)
        dt = time.time() - t0
        print("Прочитано за %.1f с (%s, с позиционированием)" % (dt, rate(size, dt)))
        if h != v["sha256"]:
            raise CliError("ХЕШ НЕ СОВПАЛ для %s (файл записан в %s)" % (name, dest))
        print("Восстановлено: %s (%s), SHA-256 совпал." % (dest, fmt_size(size)))
    finally:
        close_tape(tape)


def cmd_report(a, cat):
    rows = cat.tape_summary()
    if not rows:
        print("Каталог пуст.")
        return
    print("Серии:")
    for s in cat.list_series():
        mine = [r for r in rows if r["series"] == s["name"]]
        if not mine and s["name"] == DEFAULT_SERIES:
            continue
        print("  %-12s кассет %d (заполнено %d), записано %s" % (
            s["name"], len(mine), sum(1 for r in mine if r["notes"] == "full"),
            fmt_size(sum(r["bytes_written"] for r in mine))))
    print()
    print("%-10s %-12s %-14s %-12s %-8s %s" % ("Серия", "Кассета", "Метка", "Записано", "Сеансов", "Файлов"))
    for r in sorted(rows, key=lambda r: (r["series"] or "", r["label"] or "")):
        n = cat.db.execute(
            "SELECT COUNT(*) FROM files f JOIN sessions s ON s.id=f.session_id "
            "WHERE s.tape_serial=? AND s.kind='data'", (r["serial"],)).fetchone()[0]
        print("%-10s %-12s %-14s %-12s %-8d %d%s" % (r["series"], r["serial"], r["label"] or "",
                                                    fmt_size(r["bytes_written"]), r["sessions"], n,
                                                    "  [ЗАПОЛНЕНА]" if r["notes"] == "full" else ""))
    bad = cat.db.execute("SELECT id,tape_serial FROM sessions WHERE status IN ('failed','open')").fetchall()
    for b in bad:
        print("! сеанс %d (кассета %s) не завершён или с ошибкой" % (b["id"], b["tape_serial"]))
    d = cat.last_drive()
    if d:
        flags = json.loads(d["tapealert"] or "[]")
        print("Привод %s на %s: часов работы %s, загрузок %s, чисток %s, TapeAlert %s" % (
            d["drive_serial"], d["ts"], d["power_on_hours"], d["load_count"], d["cleaning_ops"],
            flags or "нет"))
        if set(flags) & {20, 21, 22, 23}:
            print("! ТРЕБУЕТСЯ ЧИСТКА / проблема с чистящей кассетой (флаги %s)" % sorted(set(flags) & {20, 21, 22, 23}))
    for c in cat.cleanings(3):
        print("Чистка %s: кассета %s, остаток циклов %s %s" % (
            c["ts"], c["cartridge_serial"] or "?", c["remaining_cycles"] if c["remaining_cycles"] is not None else "?",
            ("(" + c["notes"] + ")") if c["notes"] else ""))


def cmd_benchwrite(a, cat):
    """Послойный замер записи: где теряется скорость между «голой» лентой и реальной записью папки.
    СТИРАЕТ ленту с начала. Каждый слой пишет по --size-mb МиБ:
      А - блоки прямо из одного потока (как bench);  Б - то же через отдельный поток записи (BlockWriter);
      В - полный путь write_session из памяти (tar + SHA-256 + потоки, без диска);
      Г - полный путь с вашей папки (если указана серия или пути)."""
    from .container import BlockWriter
    tape = open_tape(a)
    try:
        serial = tape.cartridge_serial()
        if not a.force:
            raise CliError("benchwrite стирает ленту %s с начала; нужен --force (потом заново init)" % serial)
        confirm(a, "BENCHWRITE: кассета %s будет ПЕРЕЗАПИСАНА с начала (%d МиБ на каждый слой)." % (serial, a.size_mb))
        bs, size = tape.block_size, a.size_mb * 1024 * 1024
        pool = os.urandom(64 * 1024 * 1024)

        def block(i):
            o = (i * bs) % (len(pool) - bs)
            return pool[o:o + bs]

        print("Блок %s, на слой по %d МиБ случайных данных." % (fmt_size(bs), a.size_mb))
        tape.rewind()
        t0 = time.time()
        for i in range(size // bs):
            tape.write_block(block(i))
        t_data = time.time() - t0
        tf0 = time.time()
        tape.write_filemark()
        t_fm = time.time() - tf0
        print("А. Блоки из одного потока (как bench): %s без метки, %s с меткой (метка заняла %.1f с)"
              % (rate(size, t_data), rate(size, t_data + t_fm), t_fm))

        tape.rewind()
        bw = BlockWriter(tape)
        t0 = time.time()
        mv, ch = memoryview(pool), 4 * 1024 * 1024
        try:
            for o in range(0, size, ch):
                off = o % (len(pool) - ch)
                bw.write(mv[off:off + ch])
            bw.finish()
        except BaseException:
            bw.abort()
            raise
        print("Б. Через отдельный поток записи: %s (ожидание ленты %.1f с, метка %.1f с)"
              % (rate(size, time.time() - t0), bw.wait_put, bw.fm_time))

        tape.rewind()
        items = [("bench/mem%d.bin" % i, pool) for i in range(max(1, size // len(pool)))]
        t0 = time.time()
        r = write_session(tape, items, buffer_mb=a.buffer_mb, threads=a.read_threads)
        print("В. Полный путь из памяти (tar + SHA-256 + потоки): %s (ожидание: источник %.1f с, лента %.1f с; метка %.1f с)"
              % (rate(r["bytes"], time.time() - t0), r["wait_source"], r["wait_tape"], r["fm_time"]))

        if a.series or a.sources:
            s, sources, excludes = resolve_series(a, cat)
            picked, total = [], 0
            for root in sources:
                for d, _, names in os.walk(root):
                    for n in sorted(names):
                        p = os.path.join(d, n)
                        if any(fnmatch.fnmatch(p, pat) or fnmatch.fnmatch(n, pat) for pat in excludes):
                            continue
                        try:
                            if os.path.isfile(p) and not os.path.islink(p):
                                picked.append((arcname(p), p))
                                total += os.path.getsize(p)
                        except OSError:
                            pass
                        if total >= size:
                            break
                    if total >= size:
                        break
                if total >= size:
                    break
            if picked:
                tape.rewind()
                t0 = time.time()
                r = write_session(tape, picked, buffer_mb=a.buffer_mb, threads=a.read_threads)
                print("Г. С вашей папки (%d файлов): %s (ожидание: источник %.1f с, лента %.1f с; метка %.1f с)"
                      % (len(picked), rate(r["bytes"], time.time() - t0), r["wait_source"], r["wait_tape"], r["fm_time"]))
            else:
                print("Г. В источниках нет файлов для замера.")
        print("Если метка занимает несколько секунд, на сеансах по 1 ГиБ она заметно режет скорость; "
              "на сеансах по 100 ГиБ (рабочий режим) это доли процента.")
        print("Как читать: если Б заметно ниже А - теряется в потоке записи; если В ниже Б - в tar и хешировании; "
              "если Г ниже В - в чтении папки. Лента стёрта: перед работой выполните init (--force).")
    finally:
        close_tape(tape)


def cmd_readtest(a, cat):
    """Скорость чтения источника без ленты: показывает, не упирается ли запись в диск или сеть, и сколько
    потоков чтения помогает. Файлы, прочитанные в одном замере, во втором не повторяются (кэш диска не мешает)."""
    from concurrent.futures import ThreadPoolExecutor
    s, sources, excludes = resolve_series(a, cat)
    files, errors = [], []
    for root in sources:
        for d, _, names in os.walk(root, onerror=lambda e: errors.append(str(e))):
            for n in names:
                p = os.path.join(d, n)
                if any(fnmatch.fnmatch(p, pat) or fnmatch.fnmatch(n, pat) for pat in excludes):
                    continue
                try:
                    if os.path.isfile(p) and not os.path.islink(p):
                        files.append(p)
                except OSError:
                    pass
            if len(files) >= 20000:
                break
    if not files:
        raise CliError("в источниках серии %s нет файлов для чтения" % s["name"])
    print("Серия %s: найдено файлов для замера: %d%s" % (s["name"], len(files), "+" if len(files) >= 20000 else ""))
    state = {"pos": 0}
    lock = threading.Lock()
    CH = 4 * 1024 * 1024
    for streams in [int(x) for x in a.streams.split(",")]:
        deadline = time.monotonic() + a.seconds
        total = [0]

        def worker():
            got = 0
            while time.monotonic() < deadline:
                with lock:
                    if state["pos"] >= len(files):
                        break
                    p = files[state["pos"]]
                    state["pos"] += 1
                try:
                    with open(p, "rb") as f:
                        while time.monotonic() < deadline:
                            d = f.read(CH)
                            if not d:
                                break
                            got += len(d)
                except OSError:
                    continue
            with lock:
                total[0] += got

        t0 = time.monotonic()
        with ThreadPoolExecutor(streams) as ex:
            for fut in [ex.submit(worker) for _ in range(streams)]:
                fut.result()
        dt = time.monotonic() - t0
        print("Чтение источника, %d %s: %s (%s за %.0f с)" % (
            streams, "поток" if streams == 1 else "потока" if streams < 5 else "потоков",
            rate(total[0], dt), fmt_size(total[0]), dt))
    blob = os.urandom(64 * 1024 * 1024)
    h = hashlib.sha256()
    t0 = time.monotonic()
    for _ in range(2):
        h.update(blob)
    print("SHA-256 на этом компьютере: %s" % rate(2 * len(blob), time.monotonic() - t0))
    print("Запись на ленту не может быть быстрее чтения источника. Если запись идёт заметно медленнее этих цифр, "
          "причина не в источнике.")


def list_small_files(sources, excludes, max_files=60000, list_seconds=25.0):
    """Мелкие файлы источников (до SMALL байт, как читает запись: целиком в пуле потоков) в порядке обхода. -> (список, неполно)."""
    from .container import SMALL
    files, partial, t0, last = [], False, time.monotonic(), 0.0
    for root in sources:
        stack = [root]
        while stack:
            d = stack.pop()
            try:
                with os.scandir(d) as it:
                    entries = list(it)
            except OSError:
                continue
            for e in entries:
                p = e.path
                try:
                    if e.is_symlink():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if not any(fnmatch.fnmatch(os.path.join(p, "x"), pat) for pat in excludes):
                            stack.append(p)
                        continue
                    if any(fnmatch.fnmatch(p, pat) or fnmatch.fnmatch(e.name, pat) for pat in excludes):
                        continue
                    sz = e.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
                if 0 < sz <= SMALL:
                    files.append((p, sz))
            now = time.monotonic()
            if now - last > 0.4:
                last = now
                emit("readprofile", phase="list", files=len(files))
            if len(files) >= max_files or now - t0 > list_seconds:
                return files, True
    return files, partial


def read_profile(sources, excludes, seconds=6.0, max_threads=32, max_files=60000):
    """Поэтапный подбор числа потоков чтения мелких файлов: 1, 2, 4, 8... потоков, каждый этап на НОВЫХ файлах (кэш диска
    не завышает результат). Читается и хешируется целиком, как при записи. Останавливается, когда прирост меньше 10 %.
    -> словарь с шагами, рекомендацией и выводом."""
    from concurrent.futures import ThreadPoolExecutor
    files, listing_partial = list_small_files(sources, excludes, max_files)
    notes = []
    if listing_partial:
        notes.append("Список файлов для замера неполный (достигнут предел %d файлов или время обхода)." % max_files)
    res = {"files_listed": len(files), "avg_size": int(sum(s for _, s in files) / len(files)) if files else 0, "steps": [],
           "recommended": None, "stopped": "", "verdict": "", "notes": notes, "peak_mib_s": 0.0, "seconds": seconds}
    if len(files) < 60:
        res["stopped"] = "мало мелких файлов"
        res["verdict"] = ("В источниках найдено мелких файлов: %d. Для подбора нужно хотя бы 60: замер на таком объёме не показателен. "
                          "Крупные файлы читаются одним потоком, число потоков на них не влияет." % len(files))
        return res
    avg = res["avg_size"]
    levels = [n for n in (1, 2, 4, 8, 16, 32, 64) if n <= max_threads]
    step_cap = max(60, len(files) // max(1, min(len(levels), 6)))          # на каждый этап - своя доля файлов, чтобы хватило на все
    state = {"pos": 0, "claimed": 0}
    lock = threading.Lock()

    def metric(st):                                    # что считать «скоростью»: МиБ/с для крупных, файлов/с для совсем мелких
        return st["mib_s"] if avg >= 262144 else st["files_s"]

    best = 0.0
    for i, n in enumerate(levels):
        fresh = len(files) - state["pos"]
        if fresh < 40:
            res["stopped"] = "закончились новые файлы"
            notes.append("Для дальнейших этапов не хватило новых файлов: повторное чтение шло бы из кэша и завышало бы результат.")
            break
        cnt = {"files": 0, "bytes": 0}
        deadline = time.monotonic() + seconds
        state["claimed"] = 0

        def worker():
            while time.monotonic() < deadline:
                with lock:
                    if state["pos"] >= len(files) or state["claimed"] >= step_cap:
                        return
                    p, sz = files[state["pos"]]
                    state["pos"] += 1
                    state["claimed"] += 1
                try:
                    with open(p, "rb") as f:
                        d = f.read(sz + 1)
                    hashlib.sha256(d).digest()
                except OSError:
                    continue
                with lock:
                    cnt["files"] += 1
                    cnt["bytes"] += len(d)

        emit("readprofile", phase="step", step=i + 1, steps=len(levels), threads=n, files=0, bytes=0, elapsed=0.0)
        t0 = time.monotonic()
        with ThreadPoolExecutor(n) as ex:
            futs = [ex.submit(worker) for _ in range(n)]
            while not all(f.done() for f in futs):
                time.sleep(0.4)
                emit("readprofile", phase="tick", step=i + 1, steps=len(levels), threads=n, files=cnt["files"],
                     bytes=cnt["bytes"], elapsed=time.monotonic() - t0)
            for f in futs:
                f.result()
        dt = max(time.monotonic() - t0, 1e-6)
        st = {"threads": n, "files": cnt["files"], "bytes": cnt["bytes"], "seconds": round(dt, 2),
              "mib_s": round(cnt["bytes"] / dt / 1048576, 1), "files_s": round(cnt["files"] / dt, 1)}
        res["steps"].append(st)
        emit("readprofile", phase="done_step", step=i + 1, steps=len(levels), threads=n, stat=st)
        m = metric(st)
        if i >= 2 and m < best * 1.10:
            res["stopped"] = "прирост меньше 10 %" if m >= best * 0.9 else "скорость начала падать"
            best = max(best, m)
            break
        best = max(best, m)
    steps = res["steps"]
    if not steps:
        return res
    base = metric(steps[0]) or 1e-9
    peak = max(metric(s) for s in steps)
    for s in steps:
        s["speedup"] = round(metric(s) / base, 2)
        s["efficiency"] = round(metric(s) / base / s["threads"] * 100)
    rec = next(s for s in steps if metric(s) >= 0.9 * peak)
    res["recommended"] = rec["threads"]
    res["peak_mib_s"] = max(s["mib_s"] for s in steps)
    if not res["stopped"]:
        res["stopped"] = "достигнут предел %d потоков" % levels[-1]
    why = res["stopped"]
    notes.append("Файлы, которые недавно читались (сканированием, прошлым замером, записью), система отдаёт из кэша: на них потоки "
                 "кажутся бесполезными. Для честного результата запускайте подбор на файлах, к которым давно не обращались.")
    if rec["threads"] == 1:
        res["verdict"] = ("Параллельное чтение мелких файлов не ускоряет: лучший результат даёт один поток. Это типично для одного "
                          "жёсткого диска. Оставьте 1-2 потока.")
    elif why.startswith("прирост") or why.startswith("скорость"):
        res["verdict"] = ("Оптимум: %d потоков, чтение быстрее в %.1f раза, чем одним потоком. Дальше прирост меньше 10 %%: "
                          "на поток приходится уже %d %% от скорости одного потока, больше потоков только нагружает источник."
                          % (rec["threads"], rec["speedup"], rec["efficiency"]))
    else:
        res["verdict"] = ("Лучший из проверенных: %d потоков (в %.1f раза быстрее одного, эффективность на поток %d %%). "
                          "Увидеть, где прирост заканчивается, не удалось: %s. Для точного результата нужно больше мелких файлов."
                          % (rec["threads"], rec["speedup"], rec["efficiency"], why))
    tape_mib = 140.0
    if avg and avg < 262144:                       # для совсем мелких файлов важна не скорость в МиБ/с, а число файлов в секунду
        need = tape_mib * 1048576 / avg
        peak_fs = max(s["files_s"] for s in steps)
        if peak_fs >= need:
            notes.append("Чтобы держать ленту (около 140 МиБ/с) при среднем размере файла %s, нужно около %d файлов/с; источник отдаёт до %d: хватает." % (fmt_size(avg), need, peak_fs))
        else:
            notes.append("Чтобы держать ленту (около 140 МиБ/с) при среднем размере файла %s, нужно около %d файлов/с, а источник отдаёт до %d: запись будет ограничена чтением мелких файлов. Помогут архивы или пачки файлов покрупнее." % (fmt_size(avg), need, peak_fs))
    elif res["peak_mib_s"] < tape_mib:
        notes.append("Пиковая скорость чтения %.0f МиБ/с ниже скорости ленты (около 140 МиБ/с): запись будет ограничена источником." % res["peak_mib_s"])
    return res


def cmd_readprofile(a, cat):
    s, sources, excludes = resolve_series(a, cat)
    print("Серия %s: подбор числа потоков чтения мелких файлов (до %d потоков, по %g с на этап)." % (s["name"], a.max_threads, a.seconds))
    r = read_profile(sources, excludes, a.seconds, a.max_threads)
    print("Мелких файлов для замера: %d, средний размер %s." % (r["files_listed"], fmt_size(r["avg_size"])))
    for st in r["steps"]:
        print("  %2d %s: %6.1f МиБ/с, %7.1f файлов/с (в %.2f раза быстрее одного потока, эффективность на поток %d %%)" % (
            st["threads"], "поток " if st["threads"] == 1 else "потока" if st["threads"] < 5 else "потоков",
            st["mib_s"], st["files_s"], st["speedup"], st["efficiency"]))
    for n in r["notes"]:
        print("! " + n)
    print(r["verdict"])
    if r["recommended"]:
        print("Рекомендуется: --read-threads %d" % r["recommended"])


def cmd_series(a, cat):
    try:
        if a.scmd == "add":
            s = cat.add_series(a.name, a.prefix, a.desc or "", a.source, a.exclude,
                               a.session_gb if a.session_gb is not None else 100.0, not a.no_verify, a.vss,
                               a.before or "", a.after or "", a.compression or "", a.mode)
            print("Серия %s создана%s. Метки кассет: %s-001, %s-002 ..." % (
                s["name"], " (разовая запись)" if s["mode"] == "once" else "", s["prefix"], s["prefix"]))
        elif a.scmd == "edit":
            verify = False if a.no_verify else (True if a.verify else None)
            excludes = [] if a.clear_excludes else (a.exclude or None)
            cat.update_series(a.name, prefix=a.prefix, description=a.desc, sources=a.source or None,
                              excludes=excludes, session_gb=a.session_gb, verify=verify, vss=True if a.vss else (False if a.no_vss else None),
                              before_cmd=a.before, after_cmd=a.after, compression=a.compression)
            print("Серия %s обновлена." % a.name)
        elif a.scmd == "remove":
            cat.remove_series(a.name)
            print("Серия %s удалена." % a.name)
        else:
            rows = cat.list_series()
            if not rows:
                print("Серий нет. Создайте: tapebk series add ИМЯ --source ПУТЬ")
            for s in rows:
                tapes = cat.series_tapes(s["name"])
                print("%s%s" % (s["name"], " - " + s["description"] if s["description"] else ""))
                print("  метки: %s-NNN, кассет: %d (заполнено %d), записано %s" % (
                    s["prefix"], len(tapes), sum(1 for t in tapes if t["notes"] == "full"),
                    fmt_size(sum(t["bytes_written"] for t in tapes))))
                if s["mode"] == "once":
                    print("  режим: разовая запись (файлы указываются при каждой записи, дубли пропускаются)")
                else:
                    print("  источники: %s" % (", ".join(s["sources"]) or "не заданы"))
                print("  исключения: %s; сеанс %g ГиБ; проверка после записи: %s; теневая копия: %s" % (
                    ", ".join(s["excludes"]) or "нет", s["session_gb"], "да" if s["verify"] else "нет",
                    "да" if s["vss"] else "нет"))
    except ValueError as e:
        raise CliError(str(e))


# --- разбор аргументов -----------------------------------------------------------------------
def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--catalog", default=DEFAULT_CATALOG)
    common.add_argument("--device", default=r"\\.\Tape0")
    common.add_argument("--block-size", type=int, default=BLOCK_SIZE)
    common.add_argument("--emulator", help="образ эмулятора ленты вместо реального привода")
    common.add_argument("--emu-serial", default="EMU0000001")
    common.add_argument("--emu-capacity-blocks", type=int, help=argparse.SUPPRESS)   # только для тестов
    common.add_argument("--emu-hard-blocks", type=int, help=argparse.SUPPRESS)
    common.add_argument("--emu-hide-free", action="store_true", help=argparse.SUPPRESS)
    common.add_argument("--yes", action="store_true", help="не спрашивать подтверждение")
    common.add_argument("--limit-gb", type=float, help="ТЕСТ: считать кассету вмещающей только N ГиБ (проверка смены кассеты)")
    common.add_argument("--log", help="дублировать вывод в файл (UTF-8, дописывается)")

    ap = argparse.ArgumentParser(prog="tapebk", description="Учёт и запись бэкапов на ленту LTO")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", parents=[common], help="инициализировать чистую кассету и закрепить её за серией")
    p.add_argument("label", nargs="?", help="метка кассеты (по умолчанию: префикс серии и следующий номер)")
    p.add_argument("--series", default=DEFAULT_SERIES, help="серия, за которой закрепляется кассета")
    p.add_argument("--force", action="store_true", help="перезаписать непустую ленту")
    p.set_defaults(fn=cmd_init)

    for name, fn, h in (("plan", cmd_plan, "что будет записано (без записи)"),
                        ("write", cmd_write, "записать новые и изменённые файлы серии")):
        p = sub.add_parser(name, parents=[common], help=h)
        p.add_argument("sources", nargs="*", help="пути; без них берутся источники серии")
        p.add_argument("--series", default=DEFAULT_SERIES)
        p.add_argument("--exclude", action="append", default=[], help="маска (fnmatch), можно несколько")
        if name == "plan":
            p.add_argument("--show", type=int, default=20)
            p.add_argument("--estimate", action="store_true", help="оценить, как файлы сожмутся аппаратным сжатием (по выборке)")
        else:
            p.add_argument("--session-gb", type=float, default=None, help="макс. размер сеанса (по умолчанию из серии)")
            p.add_argument("--no-verify", action="store_true")
            p.add_argument("--buffer-mb", type=int, default=256, help="буфер чтения наперёд (МиБ)")
            p.add_argument("--read-threads", type=int, default=4, help="потоков чтения мелких файлов")
            p.add_argument("--eject-when-full", action="store_true", help="выгрузить кассету, когда она заполнена")
            p.add_argument("--vss", action="store_true", help="читать через теневую копию тома (открытые файлы)")
            p.add_argument("--no-hooks", action="store_true", help="не выполнять команды серии до и после записи")
        p.set_defaults(fn=fn)

    p = sub.add_parser("verify", parents=[common], help="прочитать сеансы с ленты и сверить хеши")
    p.add_argument("--session", type=int)
    p.add_argument("--sample", type=int, help="проверить только N случайных сеансов (выборочная проверка старой ленты)")
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("restore-test", parents=[common], help="проверка восстановлением: случайные файлы кассеты во временную папку")
    p.add_argument("--files", type=int, default=3, help="сколько файлов проверить (из разных сеансов)")
    p.set_defaults(fn=cmd_restore_test)

    p = sub.add_parser("restore", parents=[common], help="восстановить файл")
    p.add_argument("path", help="исходный путь файла")
    p.add_argument("--dest", default="restored")
    p.add_argument("--version", type=int, default=0, help="номер версии из --list (0 - последняя)")
    p.add_argument("--list", action="store_true", help="показать версии и выйти")
    p.add_argument("--series", help="искать только в этой серии (по умолчанию во всех)")
    p.add_argument("--arcname", action="store_true", help="путь задан как имя в каталоге (так его показывает GUI)")
    p.set_defaults(fn=cmd_restore)

    p = sub.add_parser("catalog-copy", parents=[common], help="записать копию каталога на кассету в приводе")
    p.set_defaults(fn=cmd_catalog_copy)

    p = sub.add_parser("catalog-recover", parents=[common], help="достать копию каталога с кассеты в приводе")
    p.add_argument("--output", help="куда положить файл (по умолчанию рядом с каталогом)")
    p.add_argument("--replace", action="store_true", help="заменить рабочий каталог (старый сохранится в .bak)")
    p.add_argument("--max-sessions", type=int, default=60, help="сколько сеансов с конца просмотреть")
    p.set_defaults(fn=cmd_catalog_recover)

    p = sub.add_parser("serve", help="запустить GUI (локальный сервер на 127.0.0.1)")
    p.add_argument("--data-dir", help="папка данных (по умолчанию %%ProgramData%%\\HOVA или HOVA_DATA)")
    p.add_argument("--port", type=int, default=0, help="порт (0 - свободный)")
    p.add_argument("--no-browser", action="store_true", help="не открывать окно")
    p.add_argument("--no-tray", action="store_true", help="без значка в трее (закрытие окна завершит программу по автовыходу)")
    p.add_argument("--hide-console", action="store_true", help="спрятать окно консоли (двойной щелчок по exe)")
    p.add_argument("--catalog", help="файл каталога (по умолчанию <папка данных>\\catalog.sqlite)")
    p.add_argument("--device")
    p.add_argument("--block-size", type=int)
    p.add_argument("--emulator", help="образ эмулятора ленты вместо реального привода")
    p.add_argument("--emu-serial")
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("benchwrite", parents=[common], help="послойный замер записи (стирает ленту!)")
    p.add_argument("sources", nargs="*", help="пути для слоя Г (по умолчанию источники серии)")
    p.add_argument("--series", help="серия, чьи источники использовать для слоя Г")
    p.add_argument("--exclude", action="append", default=[])
    p.add_argument("--size-mb", type=int, default=1024, help="сколько МиБ писать на каждый слой")
    p.add_argument("--buffer-mb", type=int, default=256)
    p.add_argument("--read-threads", type=int, default=4)
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_benchwrite)

    p = sub.add_parser("readtest", parents=[common], help="скорость чтения источника без ленты")
    p.add_argument("sources", nargs="*", help="пути; без них берутся источники серии")
    p.add_argument("--series", default=DEFAULT_SERIES)
    p.add_argument("--exclude", action="append", default=[])
    p.add_argument("--seconds", type=float, default=12.0, help="длительность каждого замера")
    p.add_argument("--streams", default="1,4", help="числа параллельных потоков через запятую")
    p.set_defaults(fn=cmd_readtest)

    p = sub.add_parser("readprofile", parents=[common], help="подбор числа потоков чтения мелких файлов (поэтапно, без ленты)")
    p.add_argument("--series", default=DEFAULT_SERIES)
    p.add_argument("sources", nargs="*", help="пути; без них берутся источники серии")
    p.add_argument("--exclude", action="append", default=[])
    p.add_argument("--seconds", type=float, default=6.0, help="длительность этапа")
    p.add_argument("--max-threads", type=int, default=32)
    p.set_defaults(fn=cmd_readprofile)

    p = sub.add_parser("series", help="серии: наборы источников со своими кассетами")
    ss = p.add_subparsers(dest="scmd", required=True)
    for sname, h in (("add", "создать серию"), ("edit", "изменить серию (списки заменяются целиком)")):
        sp = ss.add_parser(sname, parents=[common], help=h)
        sp.add_argument("name", help="имя серии: латиница, цифры, - и _")
        sp.add_argument("--prefix", help="префикс меток кассет (по умолчанию имя серии)")
        sp.add_argument("--desc", help="описание")
        sp.add_argument("--source", action="append", default=[], help="путь источника, можно несколько")
        sp.add_argument("--exclude", action="append", default=[], help="маска исключения, можно несколько")
        sp.add_argument("--session-gb", type=float, default=None, help="размер сеанса, ГиБ")
        sp.add_argument("--no-verify", action="store_true", help="не проверять запись автоматически")
        sp.add_argument("--vss", action="store_true", help="читать через теневую копию тома (открытые файлы)")
        sp.add_argument("--before", help="команда перед записью (например pg_dump ...)")
        sp.add_argument("--after", help="команда после успешной записи")
        sp.add_argument("--compression", choices=["", "on", "off"], help="аппаратное сжатие: пусто - как у привода")
        if sname == "add":
            sp.add_argument("--mode", choices=["sync", "once"], default="sync",
                            help="sync - копия источников (по умолчанию); once - разовая запись: файлы выбираются при "
                                 "каждой записи, каждый пишется один раз. Режим задаётся при создании")
        if sname == "edit":
            sp.add_argument("--verify", action="store_true", help="включить проверку после записи")
            sp.add_argument("--clear-excludes", action="store_true", help="убрать все исключения")
            sp.add_argument("--no-vss", action="store_true", help="выключить чтение через теневую копию")
        sp.set_defaults(fn=cmd_series)
    sp = ss.add_parser("list", parents=[common], help="показать серии")
    sp.set_defaults(fn=cmd_series)
    sp = ss.add_parser("remove", parents=[common], help="удалить серию без кассет")
    sp.add_argument("name")
    sp.set_defaults(fn=cmd_series)

    p = sub.add_parser("eject", parents=[common], help="выгрузить кассету")
    p.set_defaults(fn=cmd_eject)

    p = sub.add_parser("drive", parents=[common], help="состояние привода (TapeAlert, счётчики, MAM) + запись в журнал")
    p.set_defaults(fn=cmd_drive)

    p = sub.add_parser("health", parents=[common], help="здоровье кассет по журналу (привод не нужен)")
    p.add_argument("--tape", help="серийник или метка; без него - последняя оценка каждой кассеты")
    p.add_argument("--history", type=int, default=10, help="сколько снимков показать для --tape")
    p.set_defaults(fn=cmd_health)

    p = sub.add_parser("clean", parents=[common], help="записать в журнал чистку вручную")
    p.add_argument("--cartridge", required=True, help="серийник чистящей кассеты")
    p.add_argument("--remaining", type=int, help="остаток циклов чистки")
    p.add_argument("--notes")
    p.set_defaults(fn=cmd_clean)

    p = sub.add_parser("bench", parents=[common], help="замер скорости записи/чтения (стирает ленту!)")
    p.add_argument("--size-mb", type=int, default=4096, help="сколько МиБ писать на каждый размер блока")
    p.add_argument("--sizes", default="256k,512k,1m,2m", help="размеры блока через запятую")
    p.add_argument("--data", choices=["random", "zeros"], default="random")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_bench)

    p = sub.add_parser("probe", parents=[common], help="диагностика чтения с начала ленты (ничего не пишет)")
    p.add_argument("--blocks", type=int, default=3)
    p.set_defaults(fn=cmd_probe)

    p = sub.add_parser("report", parents=[common], help="сводка по лентам")
    p.set_defaults(fn=cmd_report)
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    cat = None if a.cmd == "serve" else Catalog(a.catalog)
    real_stdout = sys.stdout
    log = getattr(a, "log", None)
    if log:
        sys.stdout = Tee(real_stdout, open(log, "a", encoding="utf-8"))
        print("===== %s  tapebk %s =====" % (time.strftime("%Y-%m-%d %H:%M:%S"), a.cmd))
    try:
        rc = a.fn(a, cat)
        return rc if isinstance(rc, int) else 0
    except CliError as e:
        print("%s: %s" % (e.title, e))
        return e.code
    except TapeError as e:
        print("Ошибка ленты:", e)
        return 1
    finally:
        if cat:
            cat.close()
        if log:
            sys.stdout.f.close()
            sys.stdout = real_stdout


if __name__ == "__main__":
    sys.exit(main())

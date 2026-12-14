# -*- coding: utf-8 -*-
"""Мастер копий каталога на две флешки (ключи A и B).

Идея: после архивной записи каталог изменился, а единственные его копии лежат на самой машине с приводом
и на кассетах. Мастер раскладывает снимок каталога по двум привязанным флешкам, проверяет уже лежащие там
копии и обновляет установщик HOVA, чтобы с этими двумя флешками и кассетой можно было восстановиться
на чистой машине.

Безопасность:
  * флешка опознаётся по GUID в файле-маркере (папка HOVA-catalog), а не по букве диска; программа пишет
    только внутри HOVA-catalog и трогает только свои файлы;
  * запись идёт во временный файл, затем fsync и переименование; старые копии удаляются только после того,
    как новая записана и прочитана обратно (чтение мимо кэша ОС, SHA-256);
  * рабочий каталог перед копированием проверяется (quick_check), с повреждённого снимка копий не делается;
  * приёмниками считаются только съёмные тома/USB, не системный диск и не диск с данными программы.
"""
import csv
import ctypes
import glob
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import struct
import tempfile
import threading
import time
import uuid
from ctypes import wintypes
from pathlib import Path

from .catalog import Catalog
from .version import VERSION

MIB = 1024 * 1024
GIB = 1024 ** 3
CHUNK = 4 * MIB
FOLDER = "HOVA-catalog"
MARKER = ".hova-flash.json"
MARKER_FORMAT = "hova-flash/1"
INSTALL_DIR = "INSTALL"
SLOTS = ("A", "B")
CATALOG_GLOB = "catalog-*.sqlite"
CSV_NAME = "files.csv.gz"
MIN_FLASH_BYTES = 1 * GIB
OLD_FLASH_DAYS = 3 * 365
INSTALLER_RE = re.compile(r"^HOVA-Setup-(\d+)\.(\d+)\.(\d+)\.exe$", re.I)

SLOT_STEPS = [("ident", "Распознавание", 1), ("fs", "Файловая система и место", 1), ("probe", "Проверка записи", 1),
              ("old", "Сохранённые копии", 3), ("catalog", "Запись каталога", 6), ("csv", "Таблица файлов", 2),
              ("installer", "Установщик HOVA", 2), ("docs", "README и манифест", 1), ("verify", "Проверка записанного", 4),
              ("rotate", "Очистка старых копий", 1)]
GLOBAL_STEPS = [("pre", "Каталог: целостность и снимок", 4), ("cross", "Сверка ключей A и B", 1)]

class FlashError(Exception):
    """Понятная пользователю причина отказа (попадает в ответ API)."""
    def __init__(self, msg, status=400):
        Exception.__init__(self, msg)
        self.status = status


class Cancelled(Exception):
    pass


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def fmt_b(n):
    if n is None:
        return "—"
    for unit, k in (("ТиБ", 1024 ** 4), ("ГиБ", GIB), ("МиБ", MIB)):
        if n >= k:
            return ("%.1f" % (n / k)).replace(".", ",") + " " + unit
    return "%d КиБ" % max(0, round(n / 1024)) if n >= 1024 else "%d Б" % n


def days_since(iso):
    try:
        return (time.time() - time.mktime(time.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S"))) / 86400
    except (TypeError, ValueError):
        return None


# --- тома Windows ----------------------------------------------------------------------------
_K32 = None
INVALID = ctypes.c_void_p(-1).value


def _k32():
    global _K32
    if _K32 is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = ctypes.c_void_p
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                  wintypes.DWORD, ctypes.c_void_p]
        k.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        k.VirtualAlloc.restype = ctypes.c_void_p
        k.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
        k.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD]
        k.DeviceIoControl.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                      wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        _K32 = k
    return _K32


BUS_NAMES = {7: "USB", 12: "SD", 13: "MMC", 11: "SATA", 3: "ATA", 8: "RAID", 10: "SAS", 17: "NVMe", 1: "SCSI"}


def _ascii_at(raw, off):
    if not off or off >= len(raw):
        return ""
    end = raw.find(b"\x00", off)
    return raw[off:end if end >= 0 else len(raw)].decode("ascii", "replace").strip()


def _storage_props(letter):
    """Шина, модель и серийник устройства по букве диска (IOCTL_STORAGE_QUERY_PROPERTY). Пусто, если не вышло."""
    k = _k32()
    h = k.CreateFileW("\\\\.\\%s:" % letter, 0, 3, None, 3, 0, None)
    if h in (None, INVALID):
        return {}
    try:
        q = (ctypes.c_ubyte * 12)()
        out = ctypes.create_string_buffer(1024)
        ret = wintypes.DWORD()
        if not k.DeviceIoControl(h, 0x2D1400, q, 12, out, 1024, ctypes.byref(ret), None) or ret.value < 36:
            return {}
        raw = out.raw[:ret.value]
        vend, prod, _rev, ser = struct.unpack_from("<IIII", raw, 12)
        bus = struct.unpack_from("<I", raw, 28)[0]
        model = " ".join(x for x in (_ascii_at(raw, vend), _ascii_at(raw, prod)) if x)
        return {"bus": BUS_NAMES.get(bus, str(bus)), "model": model, "hw_serial": _ascii_at(raw, ser), "removable_flag": bool(raw[10])}
    finally:
        k.CloseHandle(h)


def volume_dirty(letter):
    """Флаг «том не был корректно извлечён» (FSCTL_IS_VOLUME_DIRTY). None, если узнать не удалось."""
    try:
        k = _k32()
        h = k.CreateFileW("\\\\.\\%s:" % letter, 0x80000000, 3, None, 3, 0, None)
        if h in (None, INVALID):
            return None
        try:
            out = wintypes.DWORD()
            ret = wintypes.DWORD()
            if not k.DeviceIoControl(h, 0x90078, None, 0, ctypes.byref(out), 4, ctypes.byref(ret), None):
                return None
            return bool(out.value & 1)
        finally:
            k.CloseHandle(h)
    except Exception:
        return None


def eject_volume(letter):
    """Размонтировать том и дать команду извлечения (как «Безопасное извлечение»). -> (ok, текст)."""
    if os.name != "nt":
        return False, "извлечение поддерживается только в Windows"
    try:
        k = _k32()
        h = k.CreateFileW("\\\\.\\%s:" % letter, 0xC0000000, 3, None, 3, 0, None)
        if h in (None, INVALID):
            return False, "не удалось открыть том %s: (нужны права администратора)" % letter
        try:
            ret = wintypes.DWORD()
            locked = False
            for _ in range(10):                                     # том может быть занят проводником: пробуем несколько раз
                if k.DeviceIoControl(h, 0x90018, None, 0, None, 0, ctypes.byref(ret), None):
                    locked = True
                    break
                time.sleep(0.5)
            if not locked:
                return False, "том %s: занят другой программой; закройте окна с флешкой и повторите" % letter
            k.DeviceIoControl(h, 0x90020, None, 0, None, 0, ctypes.byref(ret), None)         # DISMOUNT
            prevent = (ctypes.c_ubyte * 1)(0)
            k.DeviceIoControl(h, 0x2D4804, prevent, 1, None, 0, ctypes.byref(ret), None)      # разрешить извлечение
            if not k.DeviceIoControl(h, 0x2D4808, None, 0, None, 0, ctypes.byref(ret), None):
                return True, "том размонтирован; флешку можно вынимать"
            return True, "флешку можно вынимать"
        finally:
            k.CloseHandle(h)
    except Exception as e:
        return False, "не удалось: %s" % e


class Volumes:
    """Источник списка томов. Подмена в тестах и в режиме проверки без флешек."""
    def list(self):
        return []


class WinVolumes(Volumes):
    def list(self):
        if os.name != "nt":
            return []
        k = _k32()
        k.SetErrorMode(1)                                            # без окон «вставьте диск» для пустых картридеров
        sysdrive = (os.environ.get("SystemDrive") or "C:").upper().rstrip(":\\")
        mask = k.GetLogicalDrives()
        out = []
        for i in range(26):
            if not mask & (1 << i):
                continue
            letter = chr(65 + i)
            root = letter + ":\\"
            dtype = ctypes.windll.kernel32.GetDriveTypeW(root)
            if dtype not in (2, 3):                                  # съёмный или фиксированный (USB-SSD бывает «фиксированным»)
                continue
            label, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
            serial = wintypes.DWORD()
            if not ctypes.windll.kernel32.GetVolumeInformationW(root, label, 261, ctypes.byref(serial), None, None, fs, 261):
                continue                                             # нет носителя
            total, free = ctypes.c_ulonglong(), ctypes.c_ulonglong()
            if not ctypes.windll.kernel32.GetDiskFreeSpaceExW(root, None, ctypes.byref(total), ctypes.byref(free)):
                continue
            props = _storage_props(letter) if dtype in (2, 3) else {}
            bus = props.get("bus") or ("USB" if dtype == 2 else "")
            out.append({"root": root, "letter": letter, "label": label.value, "fs": fs.value,
                        "serial": "%04X-%04X" % (serial.value >> 16, serial.value & 0xFFFF), "total": total.value, "free": free.value,
                        "bus": bus, "model": props.get("model", ""), "hw_serial": props.get("hw_serial", ""),
                        "removable": dtype == 2, "system": letter == sysdrive})
        return out


class StaticVolumes(Volumes):
    """Папки как «флешки»: для тестов и проверки интерфейса без флешек (переменная HOVA_FLASH_FAKE=A=путь;B=путь)."""
    def __init__(self, items):
        self.items = items

    def list(self):
        items = self.items() if callable(self.items) else self.items
        out = []
        for it in items:
            v = dict(it)
            if not os.path.isdir(v["root"]):
                continue
            du = shutil.disk_usage(v["root"])
            v.setdefault("letter", v.get("label", "?")[:1])
            v.setdefault("label", "FLASH")
            v.setdefault("fs", "exFAT")
            v.setdefault("serial", "0000-0000")
            v.setdefault("bus", "USB")
            v.setdefault("model", "Fake USB Flash")
            v.setdefault("hw_serial", "")
            v.setdefault("removable", True)
            v.setdefault("system", False)
            v["total"], v["free"] = du.total, du.free
            out.append(v)
        return out

    @classmethod
    def from_env(cls, spec):
        items = []
        for i, part in enumerate(p for p in (spec or "").split(";") if p.strip()):
            name, _, path = part.partition("=")
            items.append({"root": path.strip(), "label": name.strip() or "FLASH%d" % i, "letter": (name.strip() or "F")[:1],
                          "serial": "FAKE-%04d" % (i + 1)})
        return cls(items) if items else None


# --- чтение мимо кэша ОС, хеши ---------------------------------------------------------------
def read_uncached(path, chunk=CHUNK, stop=None):
    """Чтение файла кусками мимо файлового кэша Windows (FILE_FLAG_NO_BUFFERING): данные идут с самой флешки.
    Не Windows или не вышло открыть: обычное чтение."""
    handle = None
    if os.name == "nt":
        try:
            k = _k32()
            h = k.CreateFileW(os.path.abspath(path), 0x80000000, 3, None, 3, 0x20000000 | 0x08000000, None)
            if h not in (None, INVALID):
                handle = h
        except Exception:
            handle = None
    if handle is None:
        with open(path, "rb") as f:
            while True:
                if stop and stop.is_set():
                    raise Cancelled()
                b = f.read(chunk)
                if not b:
                    return
                yield b
    k = _k32()
    buf = k.VirtualAlloc(None, chunk, 0x3000, 4)
    if not buf:
        k.CloseHandle(handle)
        raise OSError("VirtualAlloc")
    got = wintypes.DWORD()
    try:
        while True:
            if stop and stop.is_set():
                raise Cancelled()
            if not k.ReadFile(handle, buf, chunk, ctypes.byref(got), None):
                raise OSError("ошибка чтения %s (код %d)" % (path, ctypes.get_last_error()))
            if got.value == 0:
                return
            yield ctypes.string_at(buf, got.value)
    finally:
        k.VirtualFree(buf, 0, 0x8000)
        k.CloseHandle(handle)


def hash_file(path, progress=None, stop=None, uncached=True):
    """-> (sha256, байт, МиБ/с)."""
    h = hashlib.sha256()
    size = os.path.getsize(path)
    done, t0 = 0, time.time()
    it = read_uncached(path, stop=stop) if uncached else _read_plain(path, stop)
    for b in it:
        h.update(b)
        done += len(b)
        if progress:
            progress(done, size)
    return h.hexdigest(), done, (done / MIB) / max(time.time() - t0, 1e-6)


def _read_plain(path, stop):
    with open(path, "rb") as f:
        while True:
            if stop and stop.is_set():
                raise Cancelled()
            b = f.read(CHUNK)
            if not b:
                return
            yield b


def copy_atomic(src, dst_dir, name, progress=None, stop=None):
    """Копия src -> dst_dir/name через .tmp, fsync и переименование. -> (sha256, байт, МиБ/с записи)."""
    tmp, final = os.path.join(dst_dir, name + ".tmp"), os.path.join(dst_dir, name)
    h = hashlib.sha256()
    size = os.path.getsize(src)
    done, t0 = 0, time.time()
    try:
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            while True:
                if stop and stop.is_set():
                    raise Cancelled()
                b = fi.read(CHUNK)
                if not b:
                    break
                fo.write(b)
                h.update(b)
                done += len(b)
                if progress:
                    progress(done, size)
            fo.flush()
            os.fsync(fo.fileno())
        os.replace(tmp, final)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return h.hexdigest(), size, (size / MIB) / max(time.time() - t0, 1e-6)


def write_text_atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# --- каталог: ревизия, снимок, проверка ---------------------------------------------------------
def catalog_rev(db):
    """Короткий отпечаток «архивного» состояния каталога: меняется при новых сеансах, файлах, кассетах, сериях.
    Счётчики использований и журнал привода в него не входят. Дёшево: на больших таблицах только MAX(id)."""
    q = lambda sql: db.execute(sql).fetchone()[0]
    parts = [q("SELECT COALESCE(MAX(id),0) FROM sessions"), q("SELECT COUNT(*) FROM sessions"),
             q("SELECT COALESCE(MAX(finished_at),'') FROM sessions"), q("SELECT COALESCE(MAX(id),0) FROM files"),
             q("SELECT COUNT(*) FROM tapes"), q("SELECT COALESCE(SUM(bytes_written),0) FROM tapes"),
             q("SELECT COUNT(*) FROM series"), q("SELECT COUNT(*) FROM gone"),
             q("SELECT COALESCE(MAX(id),0) FROM restore_tests"), q("SELECT COUNT(*) FROM sessions WHERE status='erased'")]
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def catalog_counts(db):
    return {"tapes": db.execute("SELECT COUNT(*) FROM tapes").fetchone()[0],
            "sessions": db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
            "files": db.execute("SELECT COALESCE(MAX(id),0) FROM files").fetchone()[0]}


def sqlite_check(path):
    """Открыть файл SQLite только для чтения, quick_check и счётчики. -> {ok, text, counts}."""
    uri = Path(path).resolve().as_uri() + "?mode=ro&immutable=1"
    try:
        c = sqlite3.connect(uri, uri=True)
        try:
            res = c.execute("PRAGMA quick_check").fetchall()
            ok = len(res) == 1 and res[0][0] == "ok"
            counts = catalog_counts(c) if ok else None
            return {"ok": ok, "text": "ok" if ok else "; ".join(str(r[0]) for r in res[:3]), "counts": counts}
        finally:
            c.close()
    except sqlite3.Error as e:
        return {"ok": False, "text": str(e), "counts": None}


def snapshot_catalog(catalog_path, dest):
    """Консистентный снимок каталога (sqlite backup) во временный файл."""
    src = sqlite3.connect(catalog_path, timeout=30)
    try:
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def export_csv_gz(snapshot_path, out_path, stop=None):
    """Таблица всех файлов каталога: путь; размер; mtime; SHA-256; кассета; серия; сеанс. Разделитель «;», UTF-8 с BOM (Excel)."""
    c = sqlite3.connect(snapshot_path)
    rows = 0
    try:
        with gzip.open(out_path, "wt", encoding="utf-8-sig", newline="", compresslevel=6) as gz:
            w = csv.writer(gz, delimiter=";")
            w.writerow(["path", "size", "mtime", "sha256", "tape_label", "tape_serial", "series", "session_id", "written_at"])
            cur = c.execute(
                "SELECT f.path, f.size, f.mtime, f.sha256, t.label, t.serial, t.series, s.id, s.finished_at FROM files f "
                "JOIN sessions s ON s.id=f.session_id JOIN tapes t ON t.serial=s.tape_serial "
                "WHERE s.kind='data' AND s.status IN ('done','verified') ORDER BY f.path, s.id")
            for r in cur:
                if stop and stop.is_set() and rows % 50000 == 0:
                    raise Cancelled()
                w.writerow(r)
                rows += 1
    finally:
        c.close()
    return rows


# --- установщик ---------------------------------------------------------------------------------
def installer_version(name):
    m = INSTALLER_RE.match(name or "")
    return tuple(int(x) for x in m.groups()) if m else None


def find_installer(configured, data_dir):
    """Самый новый HOVA-Setup-X.Y.Z.exe: из настройки (файл или папка), из ProgramData\\HOVA\\installer (туда кладёт себя
    установщик), из dist\\installer рядом с исходниками. -> путь или None."""
    dirs = []
    if configured:
        if os.path.isfile(configured):
            return configured if installer_version(os.path.basename(configured)) else None
        dirs.append(configured)
    dirs.append(os.path.join(data_dir, "installer"))
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dirs.append(os.path.join(here, "dist", "installer"))
    best = None
    for d in dirs:
        for p in glob.glob(os.path.join(d, "HOVA-Setup-*.exe")):
            v = installer_version(os.path.basename(p))
            if v and (best is None or v > best[0]):
                best = (v, p)
    return best[1] if best else None


README = """HOVA - копия каталога / catalog copy
====================================
Эту папку создала программа HOVA (find, collect, save), Фонд сохранения информации.
Это копия каталога архива на ленте LTO: какие файлы и версии лежат на какой кассете.
This folder was created by HOVA. It holds copies of the tape archive catalog.

Состав / Contents
  catalog-ГГГГММДД-ЧЧММСС.sqlite  - полная копия каталога (SQLite). Чем новее имя, тем новее копия.
  files.csv.gz                    - таблица всех файлов (разделитель ";", UTF-8). Распакуйте 7-Zip, откройте в Excel/DuckDB.
                                    Excel вмещает около миллиона строк; для большего берите SQLite-копию.
  INSTALL\\HOVA-Setup-X.Y.Z.exe    - установщик программы HOVA (запускать от администратора; подписи нет, SmartScreen
                                    предупредит - это ожидаемо). Рядом файл .sha256.
  manifest.json                   - список файлов этой папки с контрольными суммами SHA-256.

Как восстановиться на чистой машине / Recovery on a clean machine
  1. Установите HOVA из INSTALL\\HOVA-Setup-*.exe (или соберите из исходников с кассеты: сеанс «Капсула времени»).
  2. Закройте HOVA и скопируйте самую новую catalog-*.sqlite в C:\\ProgramData\\HOVA\\catalog.sqlite
     (старый файл переименуйте). Либо задайте путь каталога в Настройки -> Каталог и копии.
  3. Вставьте нужную кассету: каталог покажет, на какой кассете лежит файл, и восстановит его.
  4. Без HOVA: файлы на ленте - обычный tar (PAX). Чтение: см. README.txt в первом сеансе кассеты.

Проверка целостности / Integrity
  certutil -hashfile catalog-....sqlite SHA256   - сравните с manifest.json.
  Не удаляйте и не меняйте файлы в этой папке вручную: HOVA сама ведёт ротацию копий.
"""


# --- работа с таблицами флешек (схема в catalog.py) -----------------------------------------------
def drives_by_slot(db):
    """Действующие флешки (ключи A/B). Выведенные из эксплуатации (slot NULL) остаются в реестре."""
    return {r["slot"]: dict(r) for r in db.execute("SELECT * FROM flash_drives WHERE slot IS NOT NULL")}


def log_event(db, guid, kind, level, text, read=None, write=None):
    """Запись в журнал флешки (привязка, запуск со скоростями, тест, вывод из эксплуатации)."""
    db.execute("INSERT INTO flash_events(guid,ts,kind,level,text,read_mibs,write_mibs) VALUES(?,?,?,?,?,?,?)",
               (guid, now_iso(), kind, level, text, read, write))
    db.execute("DELETE FROM flash_events WHERE guid=? AND id NOT IN (SELECT id FROM flash_events WHERE guid=? ORDER BY id DESC LIMIT 300)", (guid, guid))
    db.commit()


def copies_of(db, guid):
    return [dict(r) for r in db.execute("SELECT * FROM flash_copies WHERE guid=? ORDER BY name DESC", (guid,))]


def marker_dir(root):
    return os.path.join(root, FOLDER)


def read_marker(root):
    try:
        with open(os.path.join(marker_dir(root), MARKER), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get("format") == MARKER_FORMAT and d.get("guid") else None
    except (OSError, ValueError):
        return None


def write_marker(root, d):
    os.makedirs(marker_dir(root), exist_ok=True)
    tmp = os.path.join(marker_dir(root), MARKER + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, os.path.join(marker_dir(root), MARKER))


def _cfg(cfg, k, d):
    try:
        v = getattr(cfg, k)
    except AttributeError:
        return d
    return d if v is None else v


# --- менеджер -----------------------------------------------------------------------------------
class FlashManager:
    def __init__(self, cfg, data_dir, catalog_path, provider=None, log=None):
        self.cfg, self.data_dir, self.catalog_path = cfg, data_dir, catalog_path
        self.provider = provider or WinVolumes()
        self.log_fn = log or (lambda level, text: None)
        self.lock = threading.Lock()
        self.run = None
        self.stop = threading.Event()
        self.thread = None
        self.next_id = 1
        self._rem_cache = (0, None)
        self._pres_cache = (0, None)

    # --- общее ---
    def log(self, level, text):
        try:
            self.log_fn(level, text)
        except Exception:
            pass

    def catalog(self):
        return Catalog(self.catalog_path)

    @property
    def running(self):
        return bool(self.run and self.run["state"] == "running")

    def data_letter(self):
        d = os.path.splitdrive(os.path.abspath(self.data_dir))[0]
        return d[:1].upper() if d else ""

    # --- тома ---
    def volumes(self, db=None):
        """Подходящие тома с признаком: known (наша привязанная), blank (чистая), foreign (маркер другого каталога), duplicate."""
        own = db is None
        cat = self.catalog() if own else None
        db = db or cat.db
        try:
            known = {r["guid"]: dict(r) for r in db.execute("SELECT * FROM flash_drives")}      # и выведенные из эксплуатации
            vols = []
            fake = isinstance(self.provider, StaticVolumes)
            for v in self.provider.list():
                if v.get("system") or (not fake and v["letter"].upper() == self.data_letter()):
                    continue                      # системный диск и диск с данными HOVA в приёмники не годятся
                if not (v.get("removable") or v.get("bus") in ("USB", "SD", "MMC")):
                    continue
                v = dict(v)
                mk = read_marker(v["root"])
                v["guid"] = mk["guid"] if mk else None
                v["marker_slot"] = mk.get("slot") if mk else None
                if mk and mk["guid"] in known and known[mk["guid"]]["slot"] is None:
                    v["kind"], v["slot"] = "retired", None            # когда-то была нашей, выведена: можно вернуть в строй
                elif mk and mk["guid"] in known:
                    v["kind"], v["slot"] = "known", known[mk["guid"]]["slot"]
                elif mk:
                    v["kind"], v["slot"] = "foreign", None
                else:
                    v["kind"], v["slot"] = "blank", None
                vols.append(v)
            seen = {}
            for v in vols:
                if v["guid"]:
                    seen.setdefault(v["guid"], []).append(v)
            for lst in seen.values():
                if len(lst) > 1:
                    for v in lst:
                        v["kind"] = "duplicate"
            return vols
        finally:
            if cat:
                cat.close()

    def presence(self, max_age=2.0):
        """Что подключено прямо сейчас: ключи A/B (с буквой и моделью) и число новых флешек, которые можно привязать.
        Дёшево и кэшируется на пару секунд: нужно для уведомления «подключена флешка» на любом экране."""
        t, val = self._pres_cache
        if val is not None and time.time() - t < max_age:
            return val
        out = {"A": None, "B": None, "new": 0}
        cat = self.catalog()
        try:
            for v in self.volumes(cat.db):
                if v["kind"] == "known" and v["slot"] in SLOTS:
                    out[v["slot"]] = {"letter": v["letter"], "model": v.get("model") or v.get("label") or "", "total": v["total"]}
                elif v["kind"] in ("blank", "foreign", "retired"):
                    out["new"] += 1
        except Exception:
            pass
        finally:
            cat.close()
        self._pres_cache = (time.time(), out)
        return out

    def status(self, with_volumes=True):
        cat = self.catalog()
        try:
            drives = drives_by_slot(cat.db)
            vols = self.volumes(cat.db) if with_volumes else []
            by_guid = {v["guid"]: v for v in vols if v["guid"] and v["kind"] == "known"}
            slots = {}
            for s in SLOTS:
                d = drives.get(s)
                if not d:
                    slots[s] = {"slot": s, "bound": False}
                    continue
                v = by_guid.get(d["guid"])
                d = dict(d)
                d.update(bound=True, present=bool(v), volume=v, copies=copies_of(cat.db, d["guid"]), age_days=days_since(d["bound_at"]))
                slots[s] = d
            inst = find_installer(_cfg(self.cfg, "flash_installer", ""), self.data_dir)
            return {"slots": slots, "volumes": vols, "registry": self.registry(cat.db, vols), "reminder": self.reminder(cat.db), "rev": catalog_rev(cat.db),
                    "installer": {"path": inst, "version": ".".join(map(str, installer_version(os.path.basename(inst)))) if inst else None,
                                  "program": VERSION},
                    "run": self.view(0) if self.run else None, "keep": int(_cfg(self.cfg, "flash_keep", 5))}
        finally:
            cat.close()

    # --- привязка ---
    def bind(self, root, slot, adopt=False, replace=False):
        if slot not in SLOTS:
            raise FlashError("слот: A или B")
        cat = self.catalog()
        try:
            vol = next((v for v in self.volumes(cat.db) if os.path.normcase(v["root"]) == os.path.normcase(root)), None)
            if not vol:
                raise FlashError("этот том не подходит: нужна съёмная флешка (не системный диск и не диск с данными HOVA)")
            if vol["kind"] == "duplicate":
                raise FlashError("на двух томах одинаковый идентификатор HOVA: одна из флешек скопирована целиком. Переформатируйте одну из них")
            if vol["total"] < MIN_FLASH_BYTES:
                raise FlashError("флешка слишком маленькая (%s): нужна не менее 1 ГиБ" % fmt_b(vol["total"]))
            drives = drives_by_slot(cat.db)
            if vol["kind"] == "known":
                if vol["slot"] == slot:
                    return drives[slot]
                raise FlashError("эта флешка уже привязана как ключ %s" % vol["slot"])
            if vol["kind"] == "foreign" and not adopt:
                raise FlashError("на флешке есть данные HOVA от другого каталога. Если это ваша флешка (например, после переустановки), "
                                 "подтвердите принятие", status=409)
            if slot in drives and not replace:
                raise FlashError("ключ %s уже занят другой флешкой; подтвердите замену" % slot, status=409)
            if slot in drives:
                self._retire(cat.db, drives[slot]["guid"], "заменена другой флешкой")
            if vol["kind"] == "retired":                                # возврат в строй: история сохраняется
                guid = vol["guid"]
                cat.db.execute("UPDATE flash_drives SET slot=?, retired_at=NULL, retired_reason=NULL, status='new', last_seen=?, label=?, "
                               "volume_serial=?, hw_serial=?, model=?, fs=?, capacity=? WHERE guid=?",
                               (slot, now_iso(), vol["label"], vol["serial"], vol.get("hw_serial"), vol.get("model"), vol["fs"], vol["total"], guid))
                write_marker(vol["root"], {"format": MARKER_FORMAT, "guid": guid, "slot": slot, "bound_at": now_iso(), "program": VERSION,
                                           "note": "Папка HOVA-catalog принадлежит программе HOVA (копии каталога). Не меняйте файлы вручную."})
                log_event(cat.db, guid, "bind", "ok", "возвращена в строй как ключ %s" % slot)
                cat.db.commit()
                self.log("ok", "Флешка %s возвращена в строй как ключ %s" % (vol["letter"] + ":", slot))
                return drives_by_slot(cat.db)[slot]
            mk = read_marker(vol["root"]) if vol["kind"] == "foreign" else None
            guid = mk["guid"] if mk else str(uuid.uuid4())
            write_marker(vol["root"], {"format": MARKER_FORMAT, "guid": guid, "slot": slot, "bound_at": now_iso(), "program": VERSION,
                                       "note": "Папка HOVA-catalog принадлежит программе HOVA (копии каталога). Не меняйте файлы вручную."})
            cat.db.execute("INSERT INTO flash_drives(guid,slot,label,volume_serial,hw_serial,model,fs,capacity,bound_at,last_seen,status,last_slot) "
                           "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (guid, slot, vol["label"], vol["serial"], vol.get("hw_serial"), vol.get("model"), vol["fs"], vol["total"],
                            now_iso(), now_iso(), "new", slot))
            log_event(cat.db, guid, "bind", "ok", "привязана как ключ %s (%s, %s, %s)" % (
                slot, vol.get("model") or vol["label"], fmt_b(vol["total"]), vol["fs"]))
            cat.db.commit()
            self.log("ok", "Флешка %s привязана как ключ %s (%s, %s)" % (vol["letter"] + ":", slot, vol.get("model") or vol["label"], fmt_b(vol["total"])))
            return drives_by_slot(cat.db)[slot]
        finally:
            cat.close()

    @staticmethod
    def _retire(db, guid, reason):
        """Вывести флешку из эксплуатации: ключ освобождается, а запись, файлы и журнал остаются в реестре."""
        row = db.execute("SELECT slot FROM flash_drives WHERE guid=?", (guid,)).fetchone()
        db.execute("UPDATE flash_drives SET last_slot=COALESCE(slot,last_slot), slot=NULL, status='retired', retired_at=?, retired_reason=? WHERE guid=?",
                   (now_iso(), reason or "", guid))
        log_event(db, guid, "retire", "warn", "выведена из эксплуатации%s%s" % (" (был ключ %s)" % row["slot"] if row and row["slot"] else "", ": " + reason if reason else ""))
        db.commit()

    def unbind(self, slot, reason=""):
        """Вывести флешку ключа из эксплуатации (файлы на ней и записи в реестре остаются)."""
        if self.running:
            raise FlashError("идёт работа мастера", 409)
        cat = self.catalog()
        try:
            d = drives_by_slot(cat.db).get(slot)
            if not d:
                raise FlashError("ключ %s не привязан" % slot)
            self._retire(cat.db, d["guid"], (reason or "").strip()[:200])
            self.log("warn", "Ключ %s: флешка выведена из эксплуатации (файлы на ней не тронуты)" % slot)
        finally:
            cat.close()

    # --- реестр ---
    def registry(self, db, vols=None):
        """Все флешки, когда-либо привязанные: действующие, затем выведенные. Для каждой: сводка, число файлов, точки скорости."""
        present = {v["guid"]: v for v in (vols or []) if v.get("guid")}
        out = []
        for r in db.execute("SELECT * FROM flash_drives ORDER BY (slot IS NULL), COALESCE(slot, last_slot), bound_at"):
            d = dict(r)
            d["present"] = d["guid"] in present
            d["letter"] = present[d["guid"]]["letter"] if d["present"] else None
            d["age_days"] = days_since(d["bound_at"])
            d["copies_count"] = db.execute("SELECT COUNT(*) FROM flash_copies WHERE guid=?", (d["guid"],)).fetchone()[0]
            d["bad_copies"] = db.execute("SELECT COUNT(*) FROM flash_copies WHERE guid=? AND verified_ok=0", (d["guid"],)).fetchone()[0]
            d["trend"] = [{"ts": e["ts"], "read": e["read_mibs"], "write": e["write_mibs"], "level": e["level"]} for e in db.execute(
                "SELECT ts, read_mibs, write_mibs, level FROM flash_events WHERE guid=? AND kind IN ('run','surface') AND read_mibs IS NOT NULL "
                "ORDER BY id DESC LIMIT 30", (d["guid"],))][::-1]
            out.append(d)
        return out

    def drive_detail(self, guid):
        cat = self.catalog()
        try:
            d = next((x for x in self.registry(cat.db, self.volumes(cat.db)) if x["guid"] == guid), None)
            if not d:
                raise FlashError("такой флешки нет в реестре", 404)
            d["events"] = [dict(e) for e in cat.db.execute("SELECT * FROM flash_events WHERE guid=? ORDER BY id DESC LIMIT 100", (guid,))]
            d["copies"] = copies_of(cat.db, guid)
            return d
        finally:
            cat.close()

    def update_drive(self, guid, location=None, notes=None, bought=None):
        cat = self.catalog()
        try:
            if not cat.db.execute("SELECT 1 FROM flash_drives WHERE guid=?", (guid,)).fetchone():
                raise FlashError("такой флешки нет в реестре", 404)
            sets, vals = [], []
            for k, v in (("location", location), ("notes", notes), ("bought", bought)):
                if v is not None:
                    sets.append("%s=?" % k)
                    vals.append(str(v).strip()[:500])
            if sets:
                cat.db.execute("UPDATE flash_drives SET %s WHERE guid=?" % ",".join(sets), vals + [guid])
                log_event(cat.db, guid, "note", "ok", "обновлены сведения (место хранения, заметка, дата покупки)")
            return self.drive_detail(guid)
        finally:
            cat.close()

    def delete_drive(self, guid):
        """Удалить из реестра можно только выведенную из эксплуатации флешку."""
        cat = self.catalog()
        try:
            d = cat.db.execute("SELECT slot FROM flash_drives WHERE guid=?", (guid,)).fetchone()
            if not d:
                raise FlashError("такой флешки нет в реестре", 404)
            if d["slot"] is not None:
                raise FlashError("флешка сейчас работает как ключ %s: сначала выведите её из эксплуатации" % d["slot"], 409)
            for t in ("flash_copies", "flash_events", "flash_drives"):
                cat.db.execute("DELETE FROM %s WHERE guid=?" % t, (guid,))
            cat.db.commit()
        finally:
            cat.close()

    # --- напоминание ---
    def reminder(self, db):
        if not _cfg(self.cfg, "flash_remind", True):
            return {"due": False, "level": "ok", "reasons": [], "enabled": False}
        has_data = db.execute("SELECT 1 FROM sessions WHERE kind='data' AND status IN ('done','verified') LIMIT 1").fetchone()
        rev = catalog_rev(db)
        drives = drives_by_slot(db)
        reasons, level = [], "ok"

        def add(lv, text, slot=None):
            nonlocal level
            reasons.append({"level": lv, "text": text, "slot": slot})
            order = {"ok": 0, "info": 1, "warn": 2, "bad": 3}
            if order[lv] > order[level]:
                level = lv
        if not has_data:
            return {"due": False, "level": "ok", "reasons": [], "enabled": True, "rev": rev}
        if not drives:
            add("info", "Копии каталога на флешки не настроены: привяжите два ключа (A и B).")
        stale = int(_cfg(self.cfg, "flash_stale_days", 30))
        for s in SLOTS:
            d = drives.get(s)
            if not d:
                if drives:
                    add("warn", "Ключ %s не привязан: нужны две флешки." % s, s)
                continue
            age = days_since(d["last_ok"])
            if d["status"] == "bad":
                add("bad", "Ключ %s: последняя проверка не пройдена. Запустите мастер или замените флешку." % s, s)
            elif not d["last_ok"]:
                add("warn", "На ключ %s ещё не делали копию каталога." % s, s)
            elif d["last_rev"] != rev:
                add("warn", "Каталог изменился после последней копии на ключ %s (%s)." % (s, (d["last_ok"] or "")[:10]), s)
            elif stale and age is not None and age > stale:
                add("info", "Ключ %s не проверяли %d дн.: подключите флешку, данные во флеш-памяти без питания со временем портятся." % (s, age), s)
        db_last = db.execute("SELECT MAX(finished_at) FROM sessions WHERE kind='data'").fetchone()[0]
        return {"due": level != "ok", "level": level, "reasons": reasons, "enabled": True, "rev": rev, "last_write": db_last}

    def reminder_cached(self, max_age=30):
        t, val = self._rem_cache
        if val is not None and time.time() - t < max_age:
            return val
        cat = self.catalog()
        try:
            val = self.reminder(cat.db)
        finally:
            cat.close()
        self._rem_cache = (time.time(), val)
        return val

    # --- запуск ---
    def start(self, deep=None, slots=None):
        """deep=None - решает программа: полная проверка всех копий, если давно не делали (flash_deep_days)."""
        slots = [s for s in (slots or SLOTS) if s in SLOTS]
        with self.lock:
            if self.running:
                raise FlashError("мастер уже работает", 409)
            cat = self.catalog()
            try:
                drives = drives_by_slot(cat.db)
                if not all(s in drives for s in slots) or not slots:
                    raise FlashError("сначала привяжите флешки (ключи A и B)")
                vols = {v["slot"]: v for v in self.volumes(cat.db) if v["kind"] == "known"}
                missing = [s for s in slots if s not in vols]
                if missing:
                    raise FlashError("не подключена флешка: ключ %s" % ", ".join(missing))
                if deep is None:
                    dd = int(_cfg(self.cfg, "flash_deep_days", 90))
                    deep = bool(dd) and any((days_since(drives[s].get("last_deep")) or 1e9) > dd for s in slots)
            finally:
                cat.close()
            self.stop.clear()
            run = self._new_run("sync", slots, deep=deep)
            self.run = run
        self.thread = threading.Thread(target=self._guard, args=(self._run_sync, run, slots, deep), daemon=True, name="flash-wizard")
        self.thread.start()
        return self.view(0)

    def start_surface(self, slot, limit_bytes=None):
        with self.lock:
            if self.running:
                raise FlashError("мастер уже работает", 409)
            cat = self.catalog()
            try:
                d = drives_by_slot(cat.db).get(slot)
                if not d:
                    raise FlashError("ключ %s не привязан" % slot)
                v = next((v for v in self.volumes(cat.db) if v["kind"] == "known" and v["slot"] == slot), None)
                if not v:
                    raise FlashError("не подключена флешка: ключ %s" % slot)
            finally:
                cat.close()
            self.stop.clear()
            run = self._new_run("surface", [slot])
            self.run = run
        self.thread = threading.Thread(target=self._guard, args=(self._run_surface, run, slot, limit_bytes), daemon=True, name="flash-surface")
        self.thread.start()
        return self.view(0)

    def cancel(self):
        if not self.running:
            raise FlashError("сейчас ничего не выполняется", 409)
        self.stop.set()
        self._event("warn", "Запрошена остановка: временные файлы будут удалены, готовые копии не пострадают")

    def eject(self, slot):
        if self.running:
            raise FlashError("идёт работа мастера", 409)
        cat = self.catalog()
        try:
            v = next((v for v in self.volumes(cat.db) if v["kind"] == "known" and v["slot"] == slot), None)
        finally:
            cat.close()
        if not v:
            raise FlashError("флешка ключа %s не подключена" % slot)
        if getattr(self.provider, "fake", False) or isinstance(self.provider, StaticVolumes):
            return {"ok": True, "text": "проверочный режим: извлекать нечего"}
        ok, text = eject_volume(v["letter"])
        return {"ok": ok, "text": text}

    # --- состояние прогона ---
    def _new_run(self, mode, slots, deep=False):
        run = {"id": self.next_id, "mode": mode, "state": "running", "started": now_iso(), "finished": None, "deep": deep,
               "phase": "prep", "percent": 0.0, "events": [], "n": 0, "report": None, "message": None,
               "global": [], "slots": {}}
        self.next_id += 1
        if mode == "sync":
            run["global"] = [{"id": i, "title": t, "w": w, "status": "pending", "detail": "", "pct": 0} for i, t, w in GLOBAL_STEPS]
            for s in slots:
                run["slots"][s] = {"steps": [{"id": i, "title": t, "w": w, "status": "pending", "detail": "", "pct": 0} for i, t, w in SLOT_STEPS],
                                   "verdict": None, "summary": {}}
        else:
            steps = [("ident", "Распознавание", 1), ("space", "Свободное место", 1), ("write", "Запись по всей поверхности", 10),
                     ("read", "Чтение и сверка", 10), ("clean", "Уборка", 1)]
            for s in slots:
                run["slots"][s] = {"steps": [{"id": i, "title": t, "w": w, "status": "pending", "detail": "", "pct": 0} for i, t, w in steps],
                                   "verdict": None, "summary": {}}
        return run

    def _event(self, level, text):
        with self.lock:
            if not self.run:
                return
            self.run["n"] += 1
            self.run["events"].append({"n": self.run["n"], "ts": now_iso(), "level": level, "text": text})
        self.log(level, text)

    def _find(self, slot, sid):
        steps = self.run["global"] if slot is None else self.run["slots"][slot]["steps"]
        return next(s for s in steps if s["id"] == sid)

    def _set(self, slot, sid, status=None, detail=None, pct=None):
        with self.lock:
            st = self._find(slot, sid)
            if status:
                st["status"] = status
                if status in ("ok", "warn", "bad", "skip"):
                    st["pct"] = 100
            if detail is not None:
                st["detail"] = detail
            if pct is not None:
                st["pct"] = pct
            self.run["percent"] = self._percent()

    def _percent(self):
        tot = done = 0.0
        steps = list(self.run["global"]) + [s for sl in self.run["slots"].values() for s in sl["steps"]]
        for s in steps:
            tot += s["w"]
            done += s["w"] * (1.0 if s["status"] in ("ok", "warn", "bad", "skip") else s["pct"] / 100.0 if s["status"] == "run" else 0)
        return round(100.0 * done / tot, 1) if tot else 0.0

    def view(self, since=0):
        with self.lock:
            r = self.run
            if not r:
                return None
            out = {k: v for k, v in r.items() if k != "events"}
            out["events"] = [e for e in r["events"] if e["n"] > since]
            out["next"] = r["n"]
            return json.loads(json.dumps(out, ensure_ascii=False))

    def _guard(self, fn, run, *args):
        try:
            fn(run, *args)
        except Cancelled:
            with self.lock:
                run["state"], run["finished"] = "cancelled", now_iso()
            self._event("warn", "Остановлено пользователем")
        except Exception as e:
            with self.lock:
                run["state"], run["finished"], run["message"] = "failed", now_iso(), str(e)
            self._event("bad", "Ошибка мастера: %s" % e)
        finally:
            self._rem_cache = (0, None)
            self._save_run(run)

    def _save_run(self, run):
        try:
            cat = self.catalog()
            try:
                cat.db.execute("INSERT INTO flash_runs(started_at,finished_at,mode,ok,report) VALUES(?,?,?,?,?)",
                               (run["started"], run["finished"], run["mode"], 1 if run["state"] == "done" else 0,
                                json.dumps(run.get("report"), ensure_ascii=False)))
                cat.db.execute("DELETE FROM flash_runs WHERE id NOT IN (SELECT id FROM flash_runs ORDER BY id DESC LIMIT 100)")
                cat.db.commit()
            finally:
                cat.close()
        except Exception:
            pass

    def history(self, limit=10):
        cat = self.catalog()
        try:
            out = []
            for r in cat.db.execute("SELECT * FROM flash_runs ORDER BY id DESC LIMIT ?", (limit,)):
                try:
                    rep = json.loads(r["report"]) if r["report"] else None
                except ValueError:
                    rep = None
                out.append({"id": r["id"], "started": r["started_at"], "finished": r["finished_at"], "mode": r["mode"], "ok": bool(r["ok"]),
                            "report": rep})
            return out
        finally:
            cat.close()

    # --- основной прогон ---
    def _run_sync(self, run, slots, deep):
        tmp = tempfile.mkdtemp(prefix="hova-flash-")
        try:
            snap = os.path.join(tmp, "catalog.sqlite")
            ctx = self._prepare(run, slots, snap, tmp)
            if ctx is None:
                with self.lock:
                    run["state"], run["finished"] = "failed", now_iso()
                    run["message"] = self._find(None, "pre")["detail"]
                return
            with self.lock:
                run["phase"] = "slots"
            cat = self.catalog()
            try:
                vols = {v["slot"]: v for v in self.volumes(cat.db) if v["kind"] == "known"}
                drives = drives_by_slot(cat.db)
            finally:
                cat.close()
            threads = []
            for s in slots:
                t = threading.Thread(target=self._slot_worker, args=(run, s, vols.get(s), drives[s], ctx, deep), daemon=True, name="flash-" + s)
                t.start()
                threads.append(t)
            for t in threads:
                t.join()
            if self.stop.is_set():
                raise Cancelled()
            self._cross(run, slots, ctx)
            self._finish(run, slots, ctx)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _prepare(self, run, slots, snap, tmp):
        stop = self.stop
        self._set(None, "pre", "run", "снимок каталога…", 5)
        self._event("ok", "Мастер: подготовка каталога")
        try:
            snapshot_catalog(self.catalog_path, snap)
        except Exception as e:
            self._set(None, "pre", "bad", "не удалось снять снимок: %s" % e)
            self._event("bad", "Снимок каталога не получен: %s" % e)
            return None
        self._set(None, "pre", pct=30, detail="проверка целостности…")
        chk = sqlite_check(snap)
        if not chk["ok"]:
            self._set(None, "pre", "bad", "рабочий каталог повреждён: %s. Копии не делаются, чтобы не затереть хорошие" % chk["text"])
            self._event("bad", "Рабочий каталог не прошёл проверку (%s): копирование остановлено" % chk["text"])
            return None
        db = sqlite3.connect(snap)
        try:
            rev = catalog_rev(db)
        finally:
            db.close()
        self._set(None, "pre", pct=55, detail="таблица файлов…")
        csv_path, rows = None, 0
        if _cfg(self.cfg, "flash_csv", True):
            csv_path = os.path.join(tmp, CSV_NAME)
            rows = export_csv_gz(snap, csv_path, stop)
        sha, size, _ = hash_file(snap, uncached=False, stop=stop)
        csv_sha = hash_file(csv_path, uncached=False, stop=stop)[0] if csv_path else None
        inst = find_installer(_cfg(self.cfg, "flash_installer", ""), self.data_dir)
        inst_info = None
        if inst:
            inst_info = {"path": inst, "name": os.path.basename(inst), "size": os.path.getsize(inst),
                         "sha256": hash_file(inst, uncached=False, stop=stop)[0],
                         "version": ".".join(map(str, installer_version(os.path.basename(inst))))}
        ctx = {"snap": snap, "rev": rev, "sha": sha, "size": size, "counts": chk["counts"], "csv": csv_path, "csv_sha": csv_sha,
               "csv_rows": rows, "csv_size": os.path.getsize(csv_path) if csv_path else 0, "installer": inst_info, "tmp": tmp}
        self._set(None, "pre", "ok", "%s · %d файл. записей в таблице · ревизия %s" % (fmt_b(size), rows, rev[:8]))
        self._event("ok", "Снимок каталога готов: %s, проверка целостности пройдена" % fmt_b(size))
        return ctx

    def _throttled(self, slot, sid, label, every=0.2):
        last = [0.0]

        def cb(done, total):
            t = time.time()
            if t - last[0] < every and done < total:
                return
            last[0] = t
            self._set(slot, sid, pct=100.0 * done / total if total else 100, detail="%s %s из %s" % (label, fmt_b(done), fmt_b(total)))
        return cb

    def _slot_worker(self, run, slot, vol, drive, ctx, deep):
        stop = self.stop
        cat = self.catalog()
        db = cat.db
        res = {"warnings": [], "copy_name": None, "sha256": None, "size": None, "write_mibs": None, "read_mibs": None, "copies": 0,
               "installer_version": None, "wrote": False, "verified": False, "written": []}
        fatal = False
        folder = marker_dir(vol["root"]) if vol else None
        guid = drive["guid"]

        def S(sid, status, detail="", pct=None):
            self._set(slot, sid, status, detail, pct)
            if status in ("warn", "bad"):
                res["warnings"].append("%s: %s" % (next(t for i, t, _ in SLOT_STEPS if i == sid), detail))

        def skip_rest(from_id, why):
            seen = False
            for i, _t, _w in SLOT_STEPS:
                if i == from_id:
                    seen = True
                if seen and self._find(slot, i)["status"] == "pending":
                    self._set(slot, i, "skip", why)
        try:
            # --- 1. распознавание ---
            self._set(slot, "ident", "run", "чтение маркера…")
            if not vol:
                S("ident", "bad", "флешка не найдена (вынута?)")
                skip_rest("fs", "флешка не найдена")
                return
            mk = read_marker(vol["root"])
            if not mk or mk["guid"] != guid:
                S("ident", "bad", "маркер HOVA на флешке не совпадает с привязкой")
                fatal = True
            else:
                notes = []
                if vol["serial"] != drive.get("volume_serial"):
                    notes.append("серийник тома изменился (флешку форматировали?)")
                    S("ident", "warn", "; ".join(notes))
                else:
                    S("ident", "ok", "%s · %s · том %s:" % (vol.get("model") or vol["label"], fmt_b(vol["total"]), vol["letter"]))
                self._event("ok", "Ключ %s распознан: %s" % (slot, vol.get("model") or vol["label"]))
            if fatal:
                skip_rest("fs", "флешка не распознана")
                return
            os.makedirs(folder, exist_ok=True)
            # --- 2. файловая система и место ---
            self._set(slot, "fs", "run", "проверка тома…")
            fs = (vol["fs"] or "").upper()
            free = shutil.disk_usage(vol["root"]).free
            need = ctx["size"] + ctx["csv_size"] + (ctx["installer"]["size"] if ctx["installer"] else 0) + 8 * MIB
            msgs, lvl = ["%s · свободно %s" % (vol["fs"] or "?", fmt_b(free))], "ok"
            if fs in ("FAT32", "FAT") and ctx["size"] >= 4 * GIB - 1:
                S("fs", "bad", "FAT32 не хранит файл больше 4 ГиБ, а каталог %s. Переформатируйте флешку в exFAT или NTFS" % fmt_b(ctx["size"]))
                skip_rest("probe", "ограничение файловой системы")
                return
            if fs in ("FAT32", "FAT"):
                msgs.append("FAT32: файлы до 4 ГиБ — лучше exFAT или NTFS")
                lvl = "warn"
            if fs and fs not in ("EXFAT", "NTFS", "FAT32", "FAT", "REFS"):
                msgs.append("необычная файловая система")
                lvl = "warn"
            if volume_dirty(vol["letter"]) is True and os.name == "nt":
                msgs.append("том помечен «грязным» (прежде флешку вынули без извлечения): проверьте её в Windows")
                lvl = "warn"
            want_total = ctx["size"] * (int(_cfg(self.cfg, "flash_keep", 5)) + 1) * 1.2
            if vol["total"] < want_total:
                msgs.append("мала для %d копий каталога" % int(_cfg(self.cfg, "flash_keep", 5)))
                lvl = "warn"
            age = days_since(drive.get("bound_at"))
            if age is not None and age > OLD_FLASH_DAYS:
                msgs.append("флешке больше 3 лет: подумайте о замене")
                lvl = "warn"
            if (drive.get("fails") or 0) >= 2:
                msgs.append("прежде были сбои проверки (%d)" % drive["fails"])
                lvl = "warn"
            S("fs", lvl, "; ".join(msgs))
            # --- 3. проверка записи ---
            self._set(slot, "probe", "run", "пробная запись…")
            for tmpf in glob.glob(os.path.join(folder, "*.tmp")) + glob.glob(os.path.join(folder, ".probe-*")):
                try:
                    os.remove(tmpf)
                except OSError:
                    pass
            probe = os.path.join(folder, ".probe-%s" % uuid.uuid4().hex[:8])
            data = os.urandom(64 * 1024)
            try:
                t0 = time.time()
                with open(probe, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                back = b"".join(read_uncached(probe))
                os.remove(probe)
                if back != data:
                    S("probe", "bad", "прочитано не то, что записано: флешка ненадёжна")
                    skip_rest("old", "проверка записи не пройдена")
                    return
                S("probe", "ok", "запись и чтение без кэша совпали (%d мс)" % int((time.time() - t0) * 1000))
            except OSError as e:
                S("probe", "bad", "запись невозможна (защита от записи или ошибка): %s" % e)
                skip_rest("old", "запись невозможна")
                return
            if free < need:
                self._free_space(db, guid, folder, need, S, res)
                free = shutil.disk_usage(vol["root"]).free
                if free < need:
                    S("fs", "bad", "не хватает места: нужно %s, свободно %s" % (fmt_b(need), fmt_b(free)))
                    skip_rest("old", "нет места")
                    return
            # --- 4. сохранённые копии ---
            self._check_old(db, guid, folder, deep, drive, S, res, slot)
            # --- 5. каталог ---
            self._write_catalog(db, guid, folder, ctx, drive, S, res, slot)
            # --- 6. csv ---
            self._write_csv(db, guid, folder, ctx, S, res, slot)
            # --- 7. установщик ---
            self._write_installer(db, guid, folder, vol["root"], ctx, S, res, slot, deep)
            # --- 8. README и манифест ---
            self._write_docs(db, guid, folder, drive, ctx, S, res, slot)
            # --- 9. проверка записанного ---
            self._verify_new(db, guid, folder, vol["root"], ctx, S, res, slot)
            # --- 10. ротация ---
            self._rotate(db, guid, folder, S, res, slot)
        except Cancelled:
            return
        except Exception as e:
            self._event("bad", "Ключ %s: ошибка: %s" % (slot, e))
            for st in run["slots"][slot]["steps"]:
                if st["status"] == "run":
                    self._set(slot, st["id"], "bad", str(e))
            res["warnings"].append(str(e))
        finally:
            try:
                self._slot_final(run, slot, db, drive, vol, ctx, res, deep)
            finally:
                cat.close()

    # --- шаги ---
    def _free_space(self, db, guid, folder, need, S, res):
        """Мало места: удаляем самые старые копии, оставляя не менее двух проверенных."""
        rows = [r for r in copies_of(db, guid) if r["kind"] == "catalog"]
        good = [r for r in rows if r["verified_ok"] != 0]
        while shutil.disk_usage(folder).free < need and len(good) > 2:
            old = good.pop()                                           # самая старая
            try:
                os.remove(os.path.join(folder, old["name"]))
            except OSError:
                pass
            db.execute("DELETE FROM flash_copies WHERE id=?", (old["id"],))
            db.commit()
            self._event("warn", "Освобождено место: удалена старая копия %s" % old["name"])

    def _check_old(self, db, guid, folder, deep, drive, S, res, slot):
        self._set(slot, "old", "run", "поиск копий…")
        files = sorted(glob.glob(os.path.join(folder, CATALOG_GLOB)), reverse=True)
        rows = {r["name"]: r for r in copies_of(db, guid)}
        res["copies"] = len(files)
        if not files:
            S("old", "ok", "копий ещё нет — это первая запись")
            return
        total = sum(os.path.getsize(f) for f in (files if deep else files[:1])) or 1
        done_before = 0
        bad, unknown, speeds = [], [], []
        for i, f in enumerate(files):
            name = os.path.basename(f)
            row = rows.get(name)
            size = os.path.getsize(f)
            if row and row["size"] != size:
                bad.append("%s: размер %s вместо %s" % (name, fmt_b(size), fmt_b(row["size"])))
                db.execute("UPDATE flash_copies SET verified_ok=0, verified_at=? WHERE id=?", (now_iso(), row["id"]))
                db.commit()
                continue
            if i > 0 and not deep:
                continue                                                # быстрая проверка: хеш только у самой новой
            base = done_before
            cb = self._throttled(slot, "old", "чтение %s:" % name[8:23], 0.25)
            sha, n, mibs = hash_file(f, progress=lambda d, t, b=base: cb(b + d, total), stop=self.stop)
            done_before += n
            speeds.append(mibs)
            if row and row["sha256"]:
                ok = sha == row["sha256"]
                db.execute("UPDATE flash_copies SET verified_ok=?, verified_at=?, read_mibs=? WHERE id=?", (1 if ok else 0, now_iso(), mibs, row["id"]))
                db.commit()
                if not ok:
                    bad.append("%s: контрольная сумма не совпала (повреждение данных)" % name)
            else:
                unknown.append(name)
                db.execute("INSERT INTO flash_copies(guid,name,kind,size,sha256,created_at,verified_at,read_mibs) VALUES(?,?,?,?,?,?,?,?)",
                           (guid, name, "catalog", size, sha, time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(os.path.getmtime(f))), now_iso(), mibs))
                db.commit()
        if speeds:
            res["read_mibs"] = round(sum(speeds) / len(speeds), 1)
        prev = drive.get("read_mibs")
        msg = "%d %s, проверено %s%s" % (len(files), "копия" if len(files) == 1 else "копий", "все" if deep else "самая новая",
                                          " · чтение %.0f МиБ/с" % res["read_mibs"] if res["read_mibs"] else "")
        if bad:
            res["rot"] = True                                           # старая копия повреждена: новая будет записана, но флешка на подозрении
            S("old", "warn", "ПОВРЕЖДЕНО: " + "; ".join(bad) + " · новая копия будет записана заново")
            self._event("bad", "Ключ %s: найдены испорченные копии: %s" % (slot, "; ".join(bad)))
        elif prev and res["read_mibs"] and res["read_mibs"] < prev * 0.5:
            S("old", "warn", msg + " · скорость чтения упала вдвое (было %.0f): возможен износ" % prev)
        elif unknown:
            S("old", "warn", msg + " · файл не из учёта этой программы взят на учёт: %s" % ", ".join(unknown))
        else:
            S("old", "ok", msg)

    def _write_catalog(self, db, guid, folder, ctx, drive, S, res, slot):
        newest = next(iter(sorted(glob.glob(os.path.join(folder, CATALOG_GLOB)), reverse=True)), None)
        rows = {r["name"]: r for r in copies_of(db, guid)}
        row = rows.get(os.path.basename(newest)) if newest else None
        # «актуально» = ревизия каталога та же, что в последней копии, и копия не помечена испорченной.
        # По хешу снимка судить нельзя: в снимке лежат таблицы самого мастера, он меняется при каждом запуске.
        if row and row["rev"] == ctx["rev"] and row["verified_ok"] != 0 and drive.get("last_rev") == ctx["rev"]:
            res.update(copy_name=row["name"], sha256=row["sha256"], size=row["size"], rev=row["rev"])
            S("catalog", "ok", "актуальная копия уже есть (%s) — запись не нужна" % row["name"])
            return
        name = "catalog-%s.sqlite" % time.strftime("%Y%m%d-%H%M%S")
        n = 1
        while os.path.exists(os.path.join(folder, name)):
            n += 1
            name = "catalog-%s-%d.sqlite" % (time.strftime("%Y%m%d-%H%M%S"), n)
        self._set(slot, "catalog", "run", "запись %s…" % name)
        cb = self._throttled(slot, "catalog", "записано")
        sha, size, mibs = copy_atomic(ctx["snap"], folder, name, cb, self.stop)
        db.execute("INSERT INTO flash_copies(guid,name,kind,size,sha256,rev,created_at,program_version) VALUES(?,?,?,?,?,?,?,?)",
                   (guid, name, "catalog", size, sha, ctx["rev"], now_iso(), VERSION))
        db.commit()
        res.update(copy_name=name, sha256=sha, size=size, write_mibs=round(mibs, 1), wrote=True, rev=ctx["rev"])
        res["written"].append((name, sha, "catalog"))
        S("catalog", "ok", "%s · %s · запись %.0f МиБ/с" % (name, fmt_b(size), mibs))
        self._event("ok", "Ключ %s: каталог записан (%s, %.0f МиБ/с)" % (slot, fmt_b(size), mibs))

    def _write_csv(self, db, guid, folder, ctx, S, res, slot):
        if not ctx["csv"]:
            S("csv", "skip", "выключено в настройках")
            return
        cur = os.path.join(folder, CSV_NAME)
        row = next((r for r in copies_of(db, guid) if r["name"] == CSV_NAME), None)
        if os.path.isfile(cur) and row and row["sha256"] == ctx["csv_sha"] and row["verified_ok"] != 0 and os.path.getsize(cur) == ctx["csv_size"]:
            S("csv", "ok", "таблица актуальна (%d строк)" % ctx["csv_rows"])
            return
        self._set(slot, "csv", "run", "запись таблицы…")
        sha, size, mibs = copy_atomic(ctx["csv"], folder, CSV_NAME, self._throttled(slot, "csv", "записано"), self.stop)
        db.execute("DELETE FROM flash_copies WHERE guid=? AND name=?", (guid, CSV_NAME))
        db.execute("INSERT INTO flash_copies(guid,name,kind,size,sha256,rev,created_at,program_version) VALUES(?,?,?,?,?,?,?,?)",
                   (guid, CSV_NAME, "csv", size, sha, ctx["rev"], now_iso(), VERSION))
        db.commit()
        res["written"].append((CSV_NAME, sha, "csv"))
        S("csv", "ok", "%d строк · %s" % (ctx["csv_rows"], fmt_b(size)))

    def _write_installer(self, db, guid, folder, root, ctx, S, res, slot, deep):
        inst = ctx["installer"]
        if not inst:
            S("installer", "warn", "установщик не найден: положите HOVA-Setup-X.Y.Z.exe в %s или укажите путь в настройках" % os.path.join(self.data_dir, "installer"))
            return
        d = os.path.join(root, FOLDER, INSTALL_DIR)
        os.makedirs(d, exist_ok=True)
        res["installer_version"] = inst["version"]
        dst = os.path.join(d, inst["name"])
        row = next((r for r in copies_of(db, guid) if r["name"] == inst["name"] and r["kind"] == "installer"), None)
        have = os.path.isfile(dst) and row and row["sha256"] == inst["sha256"] and os.path.getsize(dst) == inst["size"] and row["verified_ok"] != 0
        if have and deep:
            have = hash_file(dst, stop=self.stop)[0] == inst["sha256"]
        warn = ""
        if installer_version(inst["name"]) < tuple(int(x) for x in VERSION.split(".")):
            warn = " · старше программы %s: пересоберите установщик" % VERSION
        if have:
            S("installer", "warn" if warn else "ok", "%s уже на флешке%s" % (inst["name"], warn))
        else:
            self._set(slot, "installer", "run", "запись %s…" % inst["name"])
            sha, size, mibs = copy_atomic(inst["path"], d, inst["name"], self._throttled(slot, "installer", "записано"), self.stop)
            write_text_atomic(dst + ".sha256", "%s *%s\n" % (sha, inst["name"]))
            db.execute("DELETE FROM flash_copies WHERE guid=? AND name=?", (guid, inst["name"]))
            db.execute("INSERT INTO flash_copies(guid,name,kind,size,sha256,rev,created_at,program_version) VALUES(?,?,?,?,?,?,?,?)",
                       (guid, inst["name"], "installer", size, sha, None, now_iso(), VERSION))
            db.commit()
            res["written"].append((INSTALL_DIR + "/" + inst["name"], sha, "installer"))
            S("installer", "warn" if warn else "ok", "%s записан (%s)%s" % (inst["name"], fmt_b(size), warn))
            self._event("ok", "Ключ %s: установщик %s обновлён" % (slot, inst["version"]))
        # оставляем новейший и один предыдущий
        olds = sorted((p for p in glob.glob(os.path.join(d, "HOVA-Setup-*.exe")) if installer_version(os.path.basename(p))),
                      key=lambda p: installer_version(os.path.basename(p)), reverse=True)
        for p in olds[2:]:
            for x in (p, p + ".sha256"):
                try:
                    os.remove(x)
                except OSError:
                    pass
            db.execute("DELETE FROM flash_copies WHERE guid=? AND name=?", (guid, os.path.basename(p)))
        db.commit()

    def _write_docs(self, db, guid, folder, drive, ctx, S, res, slot):
        self._set(slot, "docs", "run", "README и манифест…")
        write_text_atomic(os.path.join(folder, "README.txt"), README)
        files = []
        for r in copies_of(db, guid):
            files.append({"name": (INSTALL_DIR + "/" + r["name"]) if r["kind"] == "installer" else r["name"], "kind": r["kind"],
                          "size": r["size"], "sha256": r["sha256"], "created": r["created_at"]})
        man = {"format": "hova-flash-manifest/1", "program": VERSION, "guid": guid, "slot": drive["slot"], "written": now_iso(),
               "catalog_rev": ctx["rev"], "files": files}
        write_text_atomic(os.path.join(folder, "manifest.json"), json.dumps(man, ensure_ascii=False, indent=2))
        S("docs", "ok", "README.txt и manifest.json (%d файл.)" % len(files))

    def _verify_new(self, db, guid, folder, root, ctx, S, res, slot):
        written = res["written"]
        if not written:
            S("verify", "ok", "в этот раз ничего нового не писалось: актуальная копия проверена на этапе «Сохранённые копии»")
            res["verified"] = True
            return
        self._set(slot, "verify", "run", "чтение с флешки мимо кэша…")
        problems, speeds = [], []
        paths = [(rel, os.path.join(folder, *rel.split("/")), want, kind) for rel, want, kind in written]
        total = sum(os.path.getsize(p) for _, p, _, _ in paths if os.path.isfile(p)) or 1
        done = 0
        for rel, p, want, kind in paths:
            base = done
            cb = self._throttled(slot, "verify", "чтение %s:" % rel[:22])
            try:
                sha, n, mibs = hash_file(p, progress=lambda d, t, b=base: cb(b + d, total), stop=self.stop)
            except OSError as e:
                problems.append("%s: не читается (%s)" % (rel, e))
                continue
            done += n
            speeds.append(mibs)
            ok = sha == want
            db.execute("UPDATE flash_copies SET verified_ok=?, verified_at=?, read_mibs=? WHERE guid=? AND name=?",
                       (1 if ok else 0, now_iso(), mibs, guid, rel.split("/")[-1]))
            if not ok:
                problems.append("%s: хеш после записи не совпал" % rel)
        db.commit()
        if not problems and res.get("wrote"):
            chk = sqlite_check(os.path.join(folder, res["copy_name"]))
            if not chk["ok"]:
                problems.append("копия не открывается как база SQLite: %s" % chk["text"])
            elif chk["counts"] != ctx["counts"]:
                problems.append("число записей в копии (%s) не совпадает со снимком (%s)" % (chk["counts"], ctx["counts"]))
        if speeds:
            res["read_mibs"] = round(sum(speeds) / len(speeds), 1)
        if problems:
            S("verify", "bad", "; ".join(problems))
            self._event("bad", "Ключ %s: проверка записанного не пройдена: %s" % (slot, "; ".join(problems)))
        else:
            res["verified"] = True
            S("verify", "ok", "перечитано %d %s, хеши совпали%s" % (len(paths), "файл" if len(paths) == 1 else "файла",
                                                                    ", база открывается" if res.get("wrote") else ""))
            self._event("ok", "Ключ %s: записанное прочитано обратно и совпало" % slot)

    def _rotate(self, db, guid, folder, S, res, slot):
        keep = max(2, int(_cfg(self.cfg, "flash_keep", 5)))
        if not res.get("verified"):
            S("rotate", "skip", "старые копии не трогаем: новая не подтверждена")
            return
        rows = [r for r in copies_of(db, guid) if r["kind"] == "catalog"]
        removed = [r for r in rows if r["verified_ok"] == 0 and r["name"] != res["copy_name"]]
        good = [r for r in rows if r not in removed]
        removed += good[keep:]
        for r in removed:
            try:
                os.remove(os.path.join(folder, r["name"]))
            except OSError:
                pass
            db.execute("DELETE FROM flash_copies WHERE id=?", (r["id"],))
        db.commit()
        res["copies"] = len(rows) - len(removed)
        S("rotate", "ok", "копий на флешке: %d%s" % (res["copies"], " · удалено старых: %d" % len(removed) if removed else ""))

    def _slot_final(self, run, slot, db, drive, vol, ctx, res, deep):
        steps = run["slots"][slot]["steps"]
        for st in steps:
            if st["status"] == "run":
                self._set(slot, st["id"], "bad" if not self.stop.is_set() else "skip", "прервано")
        verdict = "bad" if any(s["status"] == "bad" for s in steps) else "warn" if any(s["status"] == "warn" for s in steps) else "ok"
        if self.stop.is_set():
            verdict = "warn"
        summary = dict(res, label=vol["label"] if vol else None, model=vol.get("model") if vol else None, fs=vol["fs"] if vol else None,
                       total=vol["total"] if vol else None, free=shutil.disk_usage(vol["root"]).free if vol else None,
                       letter=vol["letter"] if vol else None)
        with self.lock:
            run["slots"][slot]["verdict"] = verdict
            run["slots"][slot]["summary"] = summary
        try:
            ok_copy = res.get("verified") and verdict != "bad"
            sets = {"last_seen": now_iso(), "status": verdict, "read_mibs": res.get("read_mibs") or drive.get("read_mibs")}
            if vol:
                sets.update(volume_serial=vol["serial"], label=vol["label"], fs=vol["fs"], capacity=vol["total"])
            if ok_copy and not self.stop.is_set():
                sets.update(last_ok=now_iso(), last_rev=ctx["rev"])
                if deep:
                    sets["last_deep"] = now_iso()
            q = ",".join("%s=?" % k for k in sets)
            db.execute("UPDATE flash_drives SET %s, fails=fails+?, writes=writes+? WHERE guid=?" % q,
                       list(sets.values()) + [1 if (verdict == "bad" or res.get("rot")) else 0, 1 if res.get("wrote") else 0, drive["guid"]])
            db.commit()
            what = ("записана копия %s" % res["copy_name"]) if res.get("wrote") else "копия уже была актуальна"
            if self.stop.is_set():
                what = "остановлено"
            log_event(db, drive["guid"], "run", verdict, "%s%s%s" % ("полная проверка: " if deep else "", what, ("; " + "; ".join(res["warnings"][:3])) if res["warnings"] else ""),
                      res.get("read_mibs"), res.get("write_mibs"))
        except Exception as e:
            self._event("warn", "Состояние ключа %s не сохранено: %s" % (slot, e))

    def _cross(self, run, slots, ctx):
        self._set(None, "cross", "run", "сравнение копий…")
        with self.lock:
            run["phase"] = "cross"
        sm = {s: run["slots"][s]["summary"] for s in slots}
        verdicts = {s: run["slots"][s]["verdict"] for s in slots}
        if any(v == "bad" for v in verdicts.values()):
            bad = [s for s, v in verdicts.items() if v == "bad"]
            self._set(None, "cross", "bad", "ключ %s не прошёл проверку: надёжной копии на нём нет" % ", ".join(bad))
        elif len(slots) < 2:
            self._set(None, "cross", "skip", "подключён один ключ: сверять не с чем")
        elif all(sm[s].get("rev") == ctx["rev"] for s in slots):
            same = len({sm[s].get("sha256") for s in slots}) == 1
            self._set(None, "cross", "ok", "оба ключа хранят копию текущего состояния каталога (ревизия %s)%s" % (
                ctx["rev"][:8], ", файлы побайтно одинаковы (SHA-256 %s…)" % sm[slots[0]]["sha256"][:12] if same and sm[slots[0]].get("sha256") else ""))
        else:
            self._set(None, "cross", "warn", "копии на ключах относятся к разным состояниям каталога: %s" % ", ".join(
                "%s=%s" % (s, (sm[s].get("rev") or "—")[:8]) for s in slots))

    def _finish(self, run, slots, ctx):
        verdicts = {s: run["slots"][s]["verdict"] for s in slots}
        overall = "bad" if "bad" in verdicts.values() else "warn" if "warn" in verdicts.values() else "ok"
        report = {"overall": overall, "rev": ctx["rev"], "catalog_size": ctx["size"], "catalog_sha256": ctx["sha"], "counts": ctx["counts"],
                  "csv_rows": ctx["csv_rows"], "program": VERSION, "deep": run["deep"],
                  "installer": ctx["installer"]["version"] if ctx["installer"] else None,
                  "slots": {s: dict(run["slots"][s]["summary"], verdict=verdicts[s]) for s in slots}}
        with self.lock:
            run["report"] = report
            run["phase"] = "done"
            run["state"] = "done" if overall != "bad" else "failed"
            run["finished"] = now_iso()
            run["percent"] = 100.0
        self._event({"ok": "ok", "warn": "warn", "bad": "bad"}[overall],
                    {"ok": "Готово: копии каталога обновлены и проверены", "warn": "Готово с замечаниями: см. отчёт",
                     "bad": "Есть ошибки: надёжной копии на всех ключах нет"}[overall])

    # --- тест поверхности ---
    def _run_surface(self, run, slot, limit_bytes):
        cat = self.catalog()
        vol = None
        try:
            drive = drives_by_slot(cat.db)[slot]
            vol = next(v for v in self.volumes(cat.db) if v["kind"] == "known" and v["slot"] == slot)
            self._set(slot, "ident", "ok", "%s · %s · том %s:" % (vol.get("model") or vol["label"], fmt_b(vol["total"]), vol["letter"]))
            run["phase"] = "slots"
            folder = os.path.join(marker_dir(vol["root"]), ".hova-surface")
            os.makedirs(folder, exist_ok=True)
            free = shutil.disk_usage(vol["root"]).free
            target = max(0, free - 64 * MIB)
            if limit_bytes:
                target = min(target, limit_bytes)
            target -= target % CHUNK
            if target < CHUNK:
                self._set(slot, "space", "bad", "свободного места слишком мало для теста")
                raise FlashError("мало свободного места")
            self._set(slot, "space", "ok", "будет проверено %s из %s свободных" % (fmt_b(target), fmt_b(free)))
            res = surface_test(folder, target, self.stop,
                               lambda ph, done, total, extra="": self._set(slot, ph, "run", "%s из %s %s" % (fmt_b(done), fmt_b(total), extra), 100.0 * done / total))
            self._set(slot, "write", "ok", "записано %s · %.0f МиБ/с" % (fmt_b(res["bytes"]), res["write_mibs"]))
            if res["errors"]:
                self._set(slot, "read", "bad", "расхождения: %d (первое около %s). Ёмкость завышена или память повреждена" % (len(res["errors"]), fmt_b(res["errors"][0])))
            else:
                self._set(slot, "read", "ok", "все блоки совпали · чтение %.0f МиБ/с" % res["read_mibs"])
            self._set(slot, "clean", "ok", "тестовые файлы удалены")
            verdict = "bad" if res["errors"] else "ok"
            run["slots"][slot].update(verdict=verdict, summary=dict(res, label=vol["label"], model=vol.get("model"), total=vol["total"]))
            cat.db.execute("UPDATE flash_drives SET last_surface=?, status=?, fails=fails+?, read_mibs=? WHERE guid=?",
                           (now_iso(), verdict if verdict == "bad" else drive["status"], 1 if res["errors"] else 0, res["read_mibs"], drive["guid"]))
            log_event(cat.db, drive["guid"], "surface", "ok" if verdict == "ok" else "bad",
                      "тест поверхности %s: %s%s" % (fmt_b(res["bytes"]), "пройден" if verdict == "ok" else "НЕ пройден",
                                                    ", расхождений %d" % len(res["errors"]) if res["errors"] else ""), res["read_mibs"], res["write_mibs"])
            cat.db.commit()
            with self.lock:
                run["report"] = {"overall": verdict, "mode": "surface", "slots": {slot: run["slots"][slot]["summary"]}}
                run["state"] = "done" if verdict == "ok" else "failed"
                run["finished"], run["percent"], run["phase"] = now_iso(), 100.0, "done"
            self._event("ok" if verdict == "ok" else "bad",
                        "Тест поверхности ключа %s: %s" % (slot, "пройден" if verdict == "ok" else "НЕ пройден"))
        finally:
            cat.close()
            if vol:
                shutil.rmtree(os.path.join(marker_dir(vol["root"]), ".hova-surface"), ignore_errors=True)


def surface_test(folder, target, stop, progress):
    """Записать псевдослучайные блоки по всей свободной области, прочитать мимо кэша, сверить. Каждый блок несёт свой номер,
    поэтому «заворот» адресов у поддельных флешек обнаруживается. -> {bytes, write_mibs, read_mibs, errors[смещения]}."""
    import random
    base = random.Random(0xC0FFEE).randbytes(CHUNK)
    nblocks = target // CHUNK
    per_file = 256

    def block(i):
        off = (i * 4099) % (CHUNK - 16)
        return struct.pack("<QQ", i, 0x484F5641) + (base[off:] + base[:off])[:CHUNK - 16]

    files, errors = [], []
    t0 = time.time()
    try:
        i = 0
        while i < nblocks:
            path = os.path.join(folder, "s%05d.bin" % (i // per_file))
            files.append((path, i, min(per_file, nblocks - i)))
            with open(path, "wb") as f:
                for j in range(files[-1][2]):
                    if stop.is_set():
                        raise Cancelled()
                    f.write(block(i + j))
                    if (i + j) % 8 == 0:
                        progress("write", (i + j + 1) * CHUNK, target)
                f.flush()
                os.fsync(f.fileno())
            i += files[-1][2]
        wsec = max(time.time() - t0, 1e-6)
        t1 = time.time()
        for path, first, n in files:
            k = 0
            for b in read_uncached(path, stop=stop):
                for q in range(0, len(b), CHUNK):
                    idx = first + k
                    if b[q:q + CHUNK] != block(idx) and len(errors) < 1000:
                        errors.append(idx * CHUNK)
                    k += 1
                    if idx % 8 == 0:
                        progress("read", (idx + 1) * CHUNK, target)
        rsec = max(time.time() - t1, 1e-6)
    finally:
        for path, _f, _n in files:
            try:
                os.remove(path)
            except OSError:
                pass
    return {"bytes": nblocks * CHUNK, "write_mibs": (nblocks * CHUNK / MIB) / wsec, "read_mibs": (nblocks * CHUNK / MIB) / rsec, "errors": errors}

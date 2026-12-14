# -*- coding: utf-8 -*-
"""Каталог на SQLite: ленты, сеансы, файлы, журнал привода, журнал очисток."""
import glob
import json
import os
import re
import shutil
import sqlite3
import time

SCHEMA_VERSION = 7          # 1 - до серий, 2 - серии, 3 - series.vss, 4 - команды и сжатие серии, таблицы gone и restore_tests,
                            # 5 - копии каталога на флешки (flash_drives, flash_copies, flash_runs),
                            # 6 - здоровье кассеты (tape_health),
                            # 7 - series.mode (sync | once: разовая запись)
DEFAULT_SERIES = "default"
COMPRESSION = ("", "on", "off")
MODES = ("sync", "once")      # режим серии: задаётся при создании и не меняется
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tapes (
    serial        TEXT PRIMARY KEY,      -- серийник кассеты из MAM 0x0401
    label         TEXT,                  -- наша метка / штрихкод
    initialized_at TEXT,
    passes        INTEGER DEFAULT 0,     -- число загрузок/проходов по MAM
    bytes_written INTEGER DEFAULT 0,
    errors        INTEGER DEFAULT 0,
    capacity_bytes INTEGER,
    notes         TEXT,
    series        TEXT                   -- серия, за которой кассета закреплена навсегда
);
CREATE TABLE IF NOT EXISTS series (
    name        TEXT PRIMARY KEY,
    prefix      TEXT NOT NULL,           -- префикс меток кассет: GEO-001, GEO-002...
    description TEXT DEFAULT '',
    sources     TEXT DEFAULT '[]',       -- JSON: пути источников
    excludes    TEXT DEFAULT '[]',       -- JSON: маски исключений
    session_gb  REAL DEFAULT 100,
    verify      INTEGER DEFAULT 1,
    created_at  TEXT,
    vss         INTEGER DEFAULT 0,       -- читать через теневую копию тома (файлы, открытые другими программами)
    before_cmd  TEXT DEFAULT '',         -- команда перед записью (например pg_dump)
    after_cmd   TEXT DEFAULT '',         -- команда после успешной записи
    compression TEXT DEFAULT '',         -- аппаратное сжатие: '' как у привода, on, off
    mode        TEXT DEFAULT 'sync'      -- sync: инкрементальная копия источников; once: разовая запись (файлы по одному разу)
);
CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY,
    tape_serial TEXT NOT NULL REFERENCES tapes(serial),
    start_obj   INTEGER NOT NULL,        -- логический объект ленты, где начинается сеанс
    block_size  INTEGER NOT NULL,
    started_at  TEXT,
    finished_at TEXT,
    nbytes      INTEGER DEFAULT 0,
    kind        TEXT DEFAULT 'data',     -- label | data | catalog
    status      TEXT DEFAULT 'open'      -- open | done | verified | failed
);
CREATE TABLE IF NOT EXISTS files (
    id         INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    path       TEXT NOT NULL,            -- путь источника (arcname)
    size       INTEGER NOT NULL,
    mtime      INTEGER NOT NULL,
    sha256     TEXT NOT NULL,
    offset     INTEGER NOT NULL          -- смещение tar-заголовка в потоке сеанса
);
CREATE INDEX IF NOT EXISTS files_path ON files(path);
CREATE TABLE IF NOT EXISTS drive_log (
    id INTEGER PRIMARY KEY, ts TEXT, drive_serial TEXT, tapealert TEXT,
    power_on_hours INTEGER, load_count INTEGER, cleaning_ops INTEGER, details TEXT
);
CREATE TABLE IF NOT EXISTS gone (
    series TEXT NOT NULL, path TEXT NOT NULL, detected_at TEXT,   -- файл записан на ленту, но исчез из источника
    PRIMARY KEY (series, path)
);
CREATE TABLE IF NOT EXISTS restore_tests (
    id INTEGER PRIMARY KEY, ts TEXT, tape_serial TEXT, files INTEGER, ok INTEGER, nbytes INTEGER, details TEXT
);
CREATE TABLE IF NOT EXISTS flash_drives (            -- реестр флешек (мастер копий, tapebk/flash.py); slot NULL = выведена из эксплуатации
    guid TEXT PRIMARY KEY, slot TEXT UNIQUE, label TEXT, volume_serial TEXT, hw_serial TEXT, model TEXT, fs TEXT,
    capacity INTEGER, bound_at TEXT, last_seen TEXT, last_ok TEXT, last_rev TEXT, last_deep TEXT, last_surface TEXT,
    fails INTEGER DEFAULT 0, writes INTEGER DEFAULT 0, read_mibs REAL, status TEXT DEFAULT 'new', notes TEXT,
    location TEXT, bought TEXT, last_slot TEXT, retired_at TEXT, retired_reason TEXT
);
CREATE TABLE IF NOT EXISTS flash_copies (            -- файлы, записанные на флешку: имя, SHA-256, результат последней проверки
    id INTEGER PRIMARY KEY, guid TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL, size INTEGER, sha256 TEXT, rev TEXT,
    created_at TEXT, verified_at TEXT, verified_ok INTEGER, read_mibs REAL, program_version TEXT
);
CREATE INDEX IF NOT EXISTS flash_copies_guid ON flash_copies(guid);
CREATE TABLE IF NOT EXISTS flash_events (            -- журнал событий по каждой флешке: привязка, запуски (скорости), тесты, вывод из эксплуатации
    id INTEGER PRIMARY KEY, guid TEXT NOT NULL, ts TEXT, kind TEXT, level TEXT, text TEXT, read_mibs REAL, write_mibs REAL
);
CREATE INDEX IF NOT EXISTS flash_events_guid ON flash_events(guid, id);
CREATE TABLE IF NOT EXISTS flash_runs (              -- история запусков мастера
    id INTEGER PRIMARY KEY, started_at TEXT, finished_at TEXT, mode TEXT, ok INTEGER, report TEXT
);
CREATE TABLE IF NOT EXISTS tape_health (             -- снимки показателей кассеты (tapebk/tapehealth.py) после операций с лентой
    id INTEGER PRIMARY KEY, tape_serial TEXT NOT NULL, ts TEXT, op TEXT, level TEXT, passes INTEGER, details TEXT
);
CREATE INDEX IF NOT EXISTS tape_health_tape ON tape_health(tape_serial, id);
CREATE TABLE IF NOT EXISTS cleanings (
    id INTEGER PRIMARY KEY, ts TEXT, cartridge_serial TEXT, remaining_cycles INTEGER, notes TEXT
);
"""


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def backup_catalog(path, dest_dir, keep=7):
    """Консистентная копия каталога (sqlite backup API) в dest_dir; хранятся последние keep копий. -> путь копии."""
    os.makedirs(dest_dir, exist_ok=True)
    t = time.time()
    dest = os.path.join(dest_dir, "catalog-%s-%03d.sqlite" % (time.strftime("%Y%m%d-%H%M%S", time.localtime(t)), int(t * 1000) % 1000))
    src = sqlite3.connect(path)
    try:
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    for old in sorted(glob.glob(os.path.join(dest_dir, "catalog-*.sqlite")))[:-keep]:
        try:
            os.remove(old)
        except OSError:
            pass
    return dest


def list_backups(dest_dir):
    out = []
    for p in sorted(glob.glob(os.path.join(dest_dir, "catalog-*.sqlite")), reverse=True):
        st = os.stat(p)
        out.append({"name": os.path.basename(p), "size": st.st_size,
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(st.st_mtime))})
    return out


class Catalog:
    def __init__(self, path):
        self._backup_before_migration(path)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self._migrate()
        if self.db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            self.db.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)
            self.db.commit()

    @staticmethod
    def _backup_before_migration(path):
        """Каталог более старой версии схемы перед обновлением копируется рядом (catalog.sqlite.bak-vN-время)."""
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            return
        try:
            c = sqlite3.connect(path)
            try:
                ver = c.execute("PRAGMA user_version").fetchone()[0]
                has_tables = c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0] > 0
            finally:
                c.close()
        except sqlite3.DatabaseError:
            return
        if has_tables and ver < SCHEMA_VERSION:
            shutil.copy2(path, "%s.bak-v%d-%s" % (path, ver, time.strftime("%Y%m%d-%H%M%S")))

    def _migrate(self):
        """Каталоги, созданные до введения серий: кассеты уходят в серию 'default'."""
        cols = [r[1] for r in self.db.execute("PRAGMA table_info(tapes)")]
        if "series" not in cols:
            self.db.execute("ALTER TABLE tapes ADD COLUMN series TEXT")
        scols = [r[1] for r in self.db.execute("PRAGMA table_info(series)")]
        if "vss" not in scols:
            self.db.execute("ALTER TABLE series ADD COLUMN vss INTEGER DEFAULT 0")
        for col in ("before_cmd", "after_cmd", "compression"):
            if col not in scols:
                self.db.execute("ALTER TABLE series ADD COLUMN %s TEXT DEFAULT ''" % col)
        if "mode" not in scols:
            self.db.execute("ALTER TABLE series ADD COLUMN mode TEXT DEFAULT 'sync'")
        fcols = [r[1] for r in self.db.execute("PRAGMA table_info(flash_drives)")]
        for col in ("location", "bought", "last_slot", "retired_at", "retired_reason"):
            if fcols and col not in fcols:
                self.db.execute("ALTER TABLE flash_drives ADD COLUMN %s TEXT" % col)
        if self.db.execute("SELECT 1 FROM tapes WHERE series IS NULL").fetchone():
            self.ensure_default_series()
            self.db.execute("UPDATE tapes SET series=? WHERE series IS NULL", (DEFAULT_SERIES,))
        self.db.commit()

    def close(self):
        self.db.close()

    # --- серии ---
    def ensure_default_series(self):
        self.db.execute(
            "INSERT OR IGNORE INTO series(name,prefix,description,created_at) VALUES(?,?,?,?)",
            (DEFAULT_SERIES, "TAPE", "Серия по умолчанию", now()))
        self.db.commit()

    @staticmethod
    def _series(row):
        if row is None:
            return None
        d = dict(row)
        d["sources"] = json.loads(d["sources"] or "[]")
        d["excludes"] = json.loads(d["excludes"] or "[]")
        d["verify"] = bool(d["verify"])
        d["vss"] = bool(d.get("vss"))
        d["mode"] = d.get("mode") or "sync"
        return d

    def add_series(self, name, prefix=None, description="", sources=(), excludes=(), session_gb=100.0, verify=True,
                   vss=False, before_cmd="", after_cmd="", compression="", mode="sync"):
        if compression not in COMPRESSION:
            raise ValueError("сжатие: '', on или off")
        if mode not in MODES:
            raise ValueError("режим серии: sync или once")
        if mode == "once":
            sources, vss, before_cmd, after_cmd = (), False, "", ""      # разовая запись: файлы выбираются при каждой записи
        if not NAME_RE.match(name or ""):
            raise ValueError("имя серии: латиница, цифры, - и _ (например GEO): %r" % name)
        if self.get_series(name):
            raise ValueError("серия %s уже есть" % name)
        prefix = prefix or name.upper()
        if not NAME_RE.match(prefix):
            raise ValueError("префикс меток: латиница, цифры, - и _: %r" % prefix)
        self.db.execute(
            "INSERT INTO series(name,prefix,description,sources,excludes,session_gb,verify,created_at,vss,before_cmd,after_cmd,compression,mode) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (name, prefix, description, json.dumps(list(sources), ensure_ascii=False),
             json.dumps(list(excludes), ensure_ascii=False), session_gb, 1 if verify else 0, now(), 1 if vss else 0,
             before_cmd or "", after_cmd or "", compression, mode))
        self.db.commit()
        return self.get_series(name)

    def get_series(self, name):
        return self._series(self.db.execute("SELECT * FROM series WHERE name=?", (name,)).fetchone())

    def list_series(self):
        return [self._series(r) for r in self.db.execute("SELECT * FROM series ORDER BY name")]

    def update_series(self, name, **fields):
        cur = self.get_series(name)
        if not cur:
            raise ValueError("серии %s нет" % name)
        if cur["mode"] == "once":
            if fields.get("sources"):
                raise ValueError("у серии разовой записи нет источников: файлы выбираются при каждой записи")
            if fields.get("vss") or fields.get("before_cmd") or fields.get("after_cmd"):
                raise ValueError("теневая копия и команды до/после не применяются в режиме разовой записи")
        sets, vals = [], []
        for k, v in fields.items():
            if v is None:
                continue
            if k in ("sources", "excludes"):
                v = json.dumps(list(v), ensure_ascii=False)
            elif k in ("verify", "vss"):
                v = 1 if v else 0
            elif k == "prefix":
                if not NAME_RE.match(v):
                    raise ValueError("префикс меток: латиница, цифры, - и _: %r" % v)
            elif k == "compression":
                if v not in COMPRESSION:
                    raise ValueError("сжатие: '', on или off")
            elif k not in ("description", "session_gb", "before_cmd", "after_cmd"):
                raise ValueError("неизвестное поле серии: %s" % k)
            sets.append("%s=?" % k)
            vals.append(v)
        if sets:
            self.db.execute("UPDATE series SET %s WHERE name=?" % ",".join(sets), vals + [name])
            self.db.commit()
        return self.get_series(name)

    # --- удалённые в источнике файлы ---
    def gone_names(self, series):
        return {r[0]: r[1] for r in self.db.execute("SELECT path, detected_at FROM gone WHERE series=?", (series,))}

    def mark_gone(self, series, names):
        self.db.executemany("INSERT OR IGNORE INTO gone(series,path,detected_at) VALUES(?,?,?)",
                            [(series, n, now()) for n in names])
        self.db.commit()

    def clear_gone(self, series, names):
        self.db.executemany("DELETE FROM gone WHERE series=? AND path=?", [(series, n) for n in names])
        self.db.commit()

    # --- проверки восстановлением ---
    def add_restore_test(self, tape_serial, files, ok, nbytes, details):
        self.db.execute("INSERT INTO restore_tests(ts,tape_serial,files,ok,nbytes,details) VALUES(?,?,?,?,?,?)",
                        (now(), tape_serial, files, 1 if ok else 0, nbytes, json.dumps(details, ensure_ascii=False)))
        self.db.commit()

    def last_restore_test(self, tape_serial):
        return self.db.execute("SELECT * FROM restore_tests WHERE tape_serial=? ORDER BY id DESC LIMIT 1",
                               (tape_serial,)).fetchone()

    def remove_series(self, name):
        if self.series_tapes(name):
            raise ValueError("в серии %s есть кассеты: сначала их нужно списать" % name)
        self.db.execute("DELETE FROM series WHERE name=?", (name,))
        self.db.commit()

    def series_tapes(self, name):
        return self.db.execute("SELECT * FROM tapes WHERE series=? ORDER BY initialized_at, serial", (name,)).fetchall()

    def next_label(self, name):
        """Следующая метка кассеты серии: префикс + порядковый номер (GEO-003)."""
        s = self.get_series(name)
        if not s:
            raise ValueError("серии %s нет" % name)
        n = len(self.series_tapes(name)) + 1
        while self.db.execute("SELECT 1 FROM tapes WHERE label=?", ("%s-%03d" % (s["prefix"], n),)).fetchone():
            n += 1
        return "%s-%03d" % (s["prefix"], n)

    def add_tape(self, serial, label=None, capacity_bytes=None, series=DEFAULT_SERIES):
        self.db.execute(
            "INSERT OR IGNORE INTO tapes(serial,label,initialized_at,capacity_bytes,series) VALUES(?,?,?,?,?)",
            (serial, label, now(), capacity_bytes, series))
        self.db.commit()

    def begin_session(self, serial, start_obj, block_size, kind="data"):
        cur = self.db.execute(
            "INSERT INTO sessions(tape_serial,start_obj,block_size,started_at,kind) VALUES(?,?,?,?,?)",
            (serial, start_obj, block_size, now(), kind))
        self.db.commit()
        return cur.lastrowid

    def finish_session(self, session_id, result, status="done"):
        """result - словарь, который вернул container.write_session."""
        self.db.executemany(
            "INSERT INTO files(session_id,path,size,mtime,sha256,offset) VALUES(?,?,?,?,?,?)",
            [(session_id, f["arcname"], f["size"], f["mtime"], f["sha256"], f["offset"])
             for f in result["files"]])
        self.db.execute(
            "UPDATE sessions SET finished_at=?, nbytes=?, status=? WHERE id=?",
            (now(), result["bytes"], status, session_id))
        row = self.db.execute("SELECT tape_serial FROM sessions WHERE id=?", (session_id,)).fetchone()
        self.db.execute("UPDATE tapes SET bytes_written = bytes_written + ? WHERE serial=?",
                        (result["bytes"], row["tape_serial"]))
        self.db.commit()

    def set_status(self, session_id, status):
        self.db.execute("UPDATE sessions SET status=? WHERE id=?", (status, session_id))
        self.db.commit()

    def versions(self, path, series=None):
        """Все версии файла на лентах, новые сверху (при series - только в этой серии)."""
        sql = """SELECT f.*, s.tape_serial, s.start_obj, s.block_size, t.series AS series
                 FROM files f JOIN sessions s ON s.id=f.session_id JOIN tapes t ON t.serial=s.tape_serial
                 WHERE f.path=? AND s.status IN ('done','verified')"""
        args = [path]
        if series is not None:
            sql += " AND t.series=?"
            args.append(series)
        return self.db.execute(sql + " ORDER BY f.mtime DESC, f.id DESC", args).fetchall()

    def latest(self, path, series=None):
        r = self.versions(path, series)
        return r[0] if r else None

    def is_unchanged(self, path, size, mtime, series=None):
        """Для инкрементальной копии: последняя записанная версия (в серии) совпадает по размеру и mtime."""
        v = self.latest(path, series)
        return bool(v and v["size"] == size and v["mtime"] == mtime)

    def tape_summary(self):
        return self.db.execute(
            """SELECT t.serial, t.label, t.bytes_written, t.capacity_bytes, t.notes, t.series,
                      (SELECT COUNT(*) FROM sessions s WHERE s.tape_serial=t.serial) AS sessions
               FROM tapes t ORDER BY t.serial""").fetchall()

    def log_drive(self, st):
        s = st["stats"]
        self.db.execute(
            "INSERT INTO drive_log(ts,drive_serial,tapealert,power_on_hours,load_count,cleaning_ops,details)"
            " VALUES(?,?,?,?,?,?,?)",
            (st["ts"], st["drive"].get("serial"), json.dumps([f["flag"] for f in st["tapealert"]]),
             s.get("power_on_hours"), s.get("loads"), s.get("cleaning_ops"),
             json.dumps(st, ensure_ascii=False)))
        self.db.commit()

    def log_health(self, serial, health, op=None):
        """Сохранить снимок здоровья кассеты; возвращает оценку (tapehealth.assess)."""
        from . import tapehealth
        t = self.db.execute("SELECT passes FROM tapes WHERE serial=?", (serial,)).fetchone()
        passes = (t["passes"] if t else 0) or 0
        prev = self.last_health(serial)
        a = tapehealth.assess(health, passes, prev["health"] if prev else None)
        self.db.execute("INSERT INTO tape_health(tape_serial,ts,op,level,passes,details) VALUES(?,?,?,?,?,?)",
                        (serial, now(), op, a["level"], passes,
                         json.dumps({"health": health, "assess": a}, ensure_ascii=False)))
        self.db.commit()
        return a

    @staticmethod
    def _health_row(r):
        d = json.loads(r["details"] or "{}")
        return {"id": r["id"], "ts": r["ts"], "op": r["op"], "level": r["level"], "passes": r["passes"],
                "health": d.get("health"), "assess": d.get("assess")}

    def last_health(self, serial):
        r = self.db.execute("SELECT * FROM tape_health WHERE tape_serial=? ORDER BY id DESC LIMIT 1", (serial,)).fetchone()
        return self._health_row(r) if r else None

    def health_history(self, serial, limit=60):
        rows = self.db.execute("SELECT * FROM tape_health WHERE tape_serial=? ORDER BY id DESC LIMIT ?", (serial, limit)).fetchall()
        return [self._health_row(r) for r in reversed(rows)]

    def last_drive(self):
        return self.db.execute("SELECT * FROM drive_log ORDER BY id DESC LIMIT 1").fetchone()

    def cleanings(self, limit=5):
        return self.db.execute("SELECT * FROM cleanings ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def log_cleaning(self, cartridge_serial, remaining_cycles=None, notes=None):
        self.db.execute("INSERT INTO cleanings(ts,cartridge_serial,remaining_cycles,notes) VALUES(?,?,?,?)",
                        (now(), cartridge_serial, remaining_cycles, notes))
        self.db.commit()

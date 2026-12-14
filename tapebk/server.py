# -*- coding: utf-8 -*-
"""Локальный сервер HOVA: JSON API поверх tapebk и страницы GUI.

Безопасность: слушает только 127.0.0.1; все /api/* требуют токен (X-HOVA-Token), который сервер
вкладывает в главную страницу; проверяются заголовки Host и Origin (защита от чужих страниц в браузере).
Привод открывает один процесс: длинные операции идут заданиями, одновременно выполняется одно.
"""
import argparse
import collections
import csv
import hmac
import io
import zipfile
import json
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

from . import cli, notify
from . import flash as flashmod
from .catalog import Catalog, DEFAULT_SERIES, backup_catalog, list_backups
from .device import TapeError
from .version import VERSION

MIB = 1024 * 1024
LOG_MAX = 5 * MIB            # размер operations.jsonl, после которого он ротируется
LOG_KEEP = 5                 # сколько старых файлов журнала хранить
KIND_NAMES = {"init": "Инициализация", "write": "Запись", "verify": "Проверка", "restore": "Восстановление",
              "plan": "План", "drive": "Привод", "eject": "Извлечение", "bench": "Замер скорости",
              "catalog_copy": "Копия каталога", "probe": "Диагностика",
              "readtest": "Скорость источника", "benchwrite": "Послойный замер записи",
              "catalog_recover": "Восстановление каталога", "restore_test": "Проверка восстановлением", "readprofile": "Подбор потоков чтения"}
NOTIFY_KINDS = {"write", "verify", "restore", "restore_test", "catalog_recover", "catalog_copy"}
SECRET_MASK = "\u2022\u2022\u2022\u2022\u2022\u2022"
NEEDS_DRIVE = {"init", "write", "verify", "restore", "restore_test", "drive", "eject", "bench", "catalog_copy", "probe", "benchwrite", "catalog_recover"}


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def default_data_dir():
    if os.environ.get("HOVA_DATA"):
        return os.environ["HOVA_DATA"]
    if os.name == "nt":
        return os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "HOVA")
    return os.path.join(os.path.expanduser("~"), ".hova")


def find_web_dir():
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.environ.get("HOVA_WEB"), os.path.join(getattr(sys, "_MEIPASS", ""), "gui", "web"),
             os.path.join(os.path.dirname(here), "gui", "web"), os.path.join(os.path.dirname(here), "gui", "mockup")]
    for c in cands:
        if c and os.path.isfile(os.path.join(c, "index.html")):
            return c
    return None


def is_admin():
    if os.name != "nt":
        return os.geteuid() == 0 if hasattr(os, "geteuid") else False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def edge_path():
    if os.name != "nt":
        return None
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if base:
            p = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
            if os.path.isfile(p):
                return p
    return None


# --- настройки -------------------------------------------------------------------------------
class Config:
    DEFAULTS = {"device": r"\\.\Tape0", "block_size": 512 * 1024, "catalog": None, "emulator": None,
                "emu_serial": "EMU0000001", "poll_seconds": 10, "limit_gb": None,
                "idle_exit_minutes": 15, "verify_days": 45, "restore_test_days": 180, "wear_warn_uses": 150,
                "notify_windows": True, "notify_telegram_token": "", "notify_telegram_chat": "",
                "notify_events": ["done", "failed", "needs_tape"],
                "display_enabled": False, "display_port": "auto", "display_baud": 115200, "display_theme": 0,
                "flash_remind": True, "flash_keep": 5, "flash_stale_days": 30, "flash_deep_days": 90, "flash_installer": "", "flash_csv": True, "window_native": True,
                "label_port": "auto", "label_density": 3, "label_width_mm": 50, "label_height_mm": 30,
                "label_after_init": True}
    TYPES = {"device": str, "block_size": int, "catalog": str, "emulator": (str, type(None)),
             "emu_serial": str, "poll_seconds": int, "limit_gb": (int, float, type(None)),
             "idle_exit_minutes": int, "verify_days": int, "restore_test_days": int, "wear_warn_uses": int,
             "notify_windows": bool, "notify_telegram_token": str, "notify_telegram_chat": str, "notify_events": list,
             "display_enabled": bool, "display_port": str, "display_baud": int, "display_theme": int,
             "flash_remind": bool, "flash_keep": int, "flash_stale_days": int, "flash_deep_days": int, "flash_installer": str, "flash_csv": bool, "window_native": bool,
             "label_port": str, "label_density": int, "label_width_mm": (int, float), "label_height_mm": (int, float), "label_after_init": bool}

    def __init__(self, data_dir):
        self.path = os.path.join(data_dir, "settings.json")
        self.data = dict(self.DEFAULTS)
        try:
            with open(self.path, encoding="utf-8") as f:
                self.data.update({k: v for k, v in json.load(f).items() if k in self.DEFAULTS})
        except (OSError, ValueError):
            pass
        if not self.data["catalog"]:
            self.data["catalog"] = os.path.join(data_dir, "catalog.sqlite")

    def __getattr__(self, k):
        try:
            return self.__dict__["data"][k]
        except KeyError:
            raise AttributeError(k)

    def update(self, new):
        for k, v in new.items():
            if k not in self.DEFAULTS:
                raise ApiError(400, "неизвестная настройка: %s" % k)
            if k == "notify_telegram_token" and v == SECRET_MASK:
                continue                                  # токен не менялся (в интерфейс он не отдаётся)
            if not isinstance(v, self.TYPES[k]) or (isinstance(v, bool) and self.TYPES[k] is not bool):
                raise ApiError(400, "настройка %s: неверный тип" % k)
            if k in ("verify_days", "restore_test_days", "wear_warn_uses") and v < 0:
                raise ApiError(400, "настройка %s: число дней или раз (0 - выключено)" % k)
            if k == "notify_events" and not all(x in ("done", "failed", "needs_tape") for x in v):
                raise ApiError(400, "уведомления: допустимы done, failed, needs_tape")
            if k == "block_size" and (v < 4096 or v > 512 * 1024 or v % 4096):
                raise ApiError(400, "размер блока: кратно 4096, не больше 512 КиБ (предел драйвера)")
            if k == "poll_seconds" and v < 2:
                raise ApiError(400, "опрос привода не чаще раза в 2 секунды")
            if k == "display_baud" and v not in (9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600):
                raise ApiError(400, "скорость порта монитора: стандартное значение (по умолчанию 115200)")
            if k == "display_theme" and not 0 <= v <= 5:
                raise ApiError(400, "шаблон монитора: 0-4 или 5 (по кругу)")
            if k == "display_port" and v != "auto" and v and not re.fullmatch(r"COM\d{1,3}", v, re.I):
                raise ApiError(400, "порт монитора: auto или COM3, COM5...")
            if k == "label_port" and v != "auto" and v and not re.fullmatch(r"COM\d{1,3}", v, re.I):
                raise ApiError(400, "порт принтера этикеток: auto или COM5...")
            if k == "label_density" and not 1 <= v <= 5:
                raise ApiError(400, "плотность печати этикеток: от 1 до 5")
            if k in ("label_width_mm", "label_height_mm") and not 20 <= v <= 50:
                raise ApiError(400, "размер этикетки: от 20 до 50 мм")
            if k == "flash_keep" and not 2 <= v <= 30:
                raise ApiError(400, "копий на флешке: от 2 до 30")
            if k in ("flash_stale_days", "flash_deep_days") and not 0 <= v <= 3650:
                raise ApiError(400, "настройка %s: число дней (0 - выключено)" % k)
            if k == "flash_installer" and v and not os.path.exists(v):
                raise ApiError(400, "установщик: путь не найден (%s)" % v)
            if k == "idle_exit_minutes" and v < 0:
                raise ApiError(400, "автовыход: число минут (0 - не выходить)")
            if k == "limit_gb" and v is not None and v <= 0:
                raise ApiError(400, "тестовый предел кассеты: положительное число ГиБ или пусто")
            self.data[k] = v
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)

    def common_argv(self):
        a = ["--catalog", self.catalog, "--block-size", str(self.block_size), "--yes"]
        if self.limit_gb:
            a += ["--limit-gb", str(self.limit_gb)]
        if self.emulator:
            return a + ["--emulator", self.emulator, "--emu-serial", self.emu_serial]
        return a + ["--device", self.device]

    def device_ns(self):
        return argparse.Namespace(device=self.device, block_size=self.block_size, emulator=self.emulator,
                                  emu_serial=self.emu_serial, emu_capacity_blocks=None, emu_hard_blocks=None,
                                  emu_hide_free=False, limit_gb=self.limit_gb)


# --- задания ---------------------------------------------------------------------------------
def infer_level(line):
    s = line.strip()
    if s.startswith(("Ошибка", "ОШИБКА", "Остановка")) or "ОШИБК" in s[:40]:
        return "bad"
    if s.startswith("!") or s.startswith("Конец ленты") or "не помещается" in s:
        return "warn"
    return "ok"


class Job:
    def __init__(self, jid, kind, params):
        self.id, self.kind, self.params = jid, kind, params
        self.state = "queued"        # queued running done failed needs_tape stopped
        self.events, self.progress, self.result = [], {}, None
        self.rc, self.message = None, ""
        self.started = self.finished = None
        self.created = now_iso()
        self.lock = threading.Lock()
        self.done_prev = 0
        self.samples = collections.deque(maxlen=24)

    def add(self, t, **kw):
        with self.lock:
            e = {"n": len(self.events), "ts": now_iso(), "t": t}
            e.update(kw)
            self.events.append(e)

    def on_event(self, kind, kw):
        p = self.progress
        if kind == "write_start":
            p.update(stage="write", total=kw["bytes"], files=kw["files"], done=0, percent=0, series=kw["series"],
                     tape=kw["tape"], label=kw["label"], session=0, speed=0.0)
        elif kind == "session_start":
            p.update(session=kw["n"], session_bytes=kw["bytes"], session_files=kw["files"], session_done=0,
                     start_obj=kw["start_obj"], block_size=kw["block_size"], position=kw["start_obj"])
        elif kind == "bytes":
            done = self.done_prev + kw["total"]
            self.samples.append((time.monotonic(), done))
            speed = 0.0
            if len(self.samples) >= 2:
                (t0, d0), (t1, d1) = self.samples[0], self.samples[-1]
                speed = (d1 - d0) / (t1 - t0) / MIB if t1 > t0 else 0.0
            total = p.get("total") or 0
            p.update(done=done, session_done=kw["total"], name=kw["name"], buffer=kw["buffer"], speed=round(speed, 1),
                     percent=min(100, round(done * 100 / total, 1)) if total else 0,
                     position=p.get("start_obj", 0) + kw["total"] // max(1, p.get("block_size", 1)))
            return
        elif kind == "session_done":
            self.done_prev += kw["bytes"]
        elif kind == "verify_start":
            self.samples.clear()
            p.update(stage="verify", total=kw["bytes"], done=0, percent=0, verify_of=kw["sessions"], verify_index=0, speed=0.0)
        elif kind == "verify_session":
            p.update(stage="verify", verify_index=kw["index"], verify_of=kw["of"], verify_base=kw.get("base", 0),
                     session_bytes=kw["bytes"])
        elif kind in ("verify_bytes", "restore_bytes"):
            base = p.get("verify_base", 0) if kind == "verify_bytes" else 0
            total = p.get("total") or 0
            done = min(total, base + kw["done"]) if kind == "verify_bytes" else kw["done"]
            self.samples.append((time.monotonic(), done))
            speed = 0.0
            if len(self.samples) >= 2:
                (t0, d0), (t1, d1) = self.samples[0], self.samples[-1]
                speed = (d1 - d0) / (t1 - t0) / MIB if t1 > t0 else 0.0
            p.update(done=done, speed=round(speed, 1), percent=min(100, round(done * 100 / total, 1)) if total else 0)
            if kind == "restore_bytes" and kw.get("name"):
                p["name"] = kw["name"]
            return
        elif kind == "restore_start":
            self.samples.clear()
            p.update(stage="restore", total=kw["bytes"], files=kw["files"], done=0, percent=0, speed=0.0)
        elif kind == "scan":
            p.update(stage="scan", scan_files=kw["files"], scan_bytes=kw["bytes"], scan_todo=kw["todo"], scan_skipped=kw["skipped"],
                     scan_errors=kw["errors"], scan_dir=kw["dir"], scan_source=kw["source"])
            return                                        # частые события в журнал заданий не пишем
        elif kind == "readprofile":
            ph = kw.get("phase")
            if ph == "list":
                p.update(stage="readprofile", rp_phase="list", rp_listed=kw["files"])
            elif ph in ("step", "tick"):
                p.update(stage="readprofile", rp_phase="read", rp_step=kw["step"], rp_steps=kw["steps"], rp_threads=kw["threads"],
                         rp_files=kw["files"], rp_bytes=kw["bytes"], rp_elapsed=round(kw["elapsed"], 1))
            elif ph == "done_step":
                p.setdefault("rp_done", []).append(kw["stat"])
            return
        elif kind == "estimate":
            p.update(stage="estimate", estimate_files=kw["files"])
            return
        elif kind == "catalog_copy":
            p.update(stage="catalog_copy")
        self.add(kind, **kw)

    def summary(self, since=None):
        with self.lock:
            d = {"id": self.id, "kind": self.kind, "title": KIND_NAMES.get(self.kind, self.kind), "state": self.state,
                 "created": self.created, "started": self.started, "finished": self.finished, "rc": self.rc,
                 "message": self.message, "progress": dict(self.progress), "result": self.result,
                 "params": self.params, "next": len(self.events)}
            if since is not None:
                d["events"] = self.events[since:]
        return d


class JobStdout:
    """Построчно забирает print() выполняющегося задания в события и в журнал операций."""

    def __init__(self, job, app):
        self.job, self.app, self.buf = job, app, ""

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.strip():
                self.job.add("log", line=line.rstrip())
                self.app.log_line(infer_level(line), KIND_NAMES.get(self.job.kind, self.job.kind), line.strip())
        return len(s)

    def flush(self):
        pass


class Raw:
    """Ответ API не в JSON (файл для скачивания)."""

    def __init__(self, data, ctype, filename=None):
        self.data, self.ctype, self.filename = data, ctype, filename


class NamedMutex:
    """Именованный мьютекс Windows: по нему установщик видит, что программа запущена или идёт операция с лентой."""

    def __init__(self, name):
        self.name, self.h = name, None

    def acquire(self):
        if os.name == "nt" and not self.h:
            try:
                import ctypes
                k = ctypes.windll.kernel32
                k.CreateMutexW.restype = ctypes.c_void_p
                self.h = k.CreateMutexW(None, False, self.name)
            except Exception:
                self.h = None

    def release(self):
        if self.h:
            try:
                import ctypes
                ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self.h))
            except Exception:
                pass
            self.h = None


class Busy(Exception):
    pass


class ApiError(Exception):
    def __init__(self, status, msg):
        Exception.__init__(self, msg)
        self.status = status


def _argv_init(p):
    return ["init"] + ([p["label"]] if p.get("label") else []) + ["--series", p.get("series") or DEFAULT_SERIES] \
        + (["--force"] if p.get("force") else [])


def _argv_write(p):
    a = ["write"] + list(p.get("sources") or []) + ["--series", p.get("series") or DEFAULT_SERIES]
    for e in p.get("exclude") or []:
        a += ["--exclude", e]
    for key, flag in (("session_gb", "--session-gb"), ("buffer_mb", "--buffer-mb"), ("read_threads", "--read-threads")):
        if p.get(key) is not None:
            a += [flag, str(p[key])]
    if p.get("no_verify"):
        a.append("--no-verify")
    if p.get("eject_when_full"):
        a.append("--eject-when-full")
    if p.get("vss"):
        a.append("--vss")
    return a


def _argv_bench(p):
    a = ["bench", "--force", "--size-mb", str(p.get("size_mb", 4096)), "--sizes", p.get("sizes", "256k,512k"),
         "--data", p.get("data", "random")]
    return a


def run_cli_job(argv_fn):
    def runner(app, job):
        argv = argv_fn(job.params) + app.cfg.common_argv()
        try:
            return cli.main(argv)
        except SystemExit:
            print("Ошибка: неверные параметры задания")
            return 2
    return runner


def run_restore(app, job):
    p = job.params
    dest = p.get("dest") or os.path.join(app.data_dir, "restored")
    items = [(it["path"], int(it.get("index", 0))) for it in p.get("items") or []]
    a = cli.build_parser().parse_args(["restore", "x", "--arcname"] + app.cfg.common_argv())
    cat = app.catalog()
    try:
        try:
            done, failed = cli.restore_many(a, cat, items, dest)      # лента открывается один раз
        except (cli.CliError, TapeError) as e:
            print("Ошибка: %s" % e)
            done, failed = [], [n for n, _ in items]
    finally:
        cat.close()
    job.result = {"dest": dest, "restored": done, "failed": failed}
    return 0 if not failed else 1


def run_plan(app, job):
    p = job.params
    ns = argparse.Namespace(series=p.get("series") or DEFAULT_SERIES, sources=list(p.get("sources") or []),
                            exclude=list(p.get("exclude") or []))
    cat = app.catalog()
    try:
        try:
            s, sources, excludes = cli.resolve_series(ns, cat)
        except cli.CliError as e:
            print("Ошибка: %s" % e)
            return 1
        once = s["mode"] == "once"
        todo, skipped, errors = cli.build_plan(sources, excludes, cat, s["name"], once=once)
        gone = 0 if once else cli.record_deleted(cat, s["name"], sources)
        comp = cli.estimate_compression(todo) if p.get("estimate", True) else None
        new = sum(1 for n, _, _ in todo if cat.latest(n, s["name"]) is None)
        total = sum(sz for _, _, sz in todo)
        largest = sorted(todo, key=lambda t: -t[2])[:10]
        job.result = {"series": s["name"], "sources": sources, "files": len(todo), "bytes": total, "new": new,
                      "changed": len(todo) - new, "unchanged": skipped, "unreadable": len(errors),
                      "errors": errors[:50], "gone": gone, "compress": comp, "largest": [{"path": n, "size": sz} for n, _, sz in largest],
                      "session_gb": s["session_gb"]}
        return 0
    finally:
        cat.close()


def run_readprofile(app, job):
    p = job.params
    ns = argparse.Namespace(series=p.get("series") or DEFAULT_SERIES, sources=list(p.get("sources") or []),
                            exclude=list(p.get("exclude") or []))
    cat = app.catalog()
    try:
        try:
            s, sources, excludes = cli.resolve_series(ns, cat)
        except cli.CliError as e:
            print("Ошибка: %s" % e)
            return 1
    finally:
        cat.close()
    print("Подбор числа потоков чтения мелких файлов, серия %s" % s["name"])
    job.result = cli.read_profile(sources, excludes, float(p.get("seconds") or 6.0), int(p.get("max_threads") or 32))
    job.result["series"] = s["name"]
    return 0


RUNNERS = {
    "init": run_cli_job(_argv_init),
    "write": run_cli_job(_argv_write),
    "verify": run_cli_job(lambda p: ["verify"] + (["--session", str(p["session"])] if p.get("session") else []) +
                          (["--sample", str(p["sample"])] if p.get("sample") else [])),
    "drive": run_cli_job(lambda p: ["drive"]),
    "eject": run_cli_job(lambda p: ["eject"]),
    "bench": run_cli_job(_argv_bench),
    "catalog_copy": run_cli_job(lambda p: ["catalog-copy"]),
    "probe": run_cli_job(lambda p: ["probe"]),
    "catalog_recover": run_cli_job(lambda p: ["catalog-recover"] + (["--replace"] if p.get("replace") else []) +
                                   (["--output", p["output"]] if p.get("output") else [])),
    "benchwrite": run_cli_job(lambda p: ["benchwrite", "--force", "--size-mb", str(p.get("size_mb", 1024))] +
                              (["--series", p["series"]] if p.get("series") else [])),
    "readtest": run_cli_job(lambda p: ["readtest"] + list(p.get("sources") or []) +
                            ["--series", p.get("series") or DEFAULT_SERIES, "--seconds", str(p.get("seconds", 12))]),
    "restore": run_restore,
    "readprofile": run_readprofile,
    "restore_test": run_cli_job(lambda p: ["restore-test", "--files", str(int(p.get("files") or 3))]),
    "plan": run_plan,
}


# --- состояние приложения --------------------------------------------------------------------
class App:
    def __init__(self, cfg, data_dir, web_dir=None):
        self.cfg, self.data_dir, self.web_dir = cfg, data_dir, web_dir
        self.token = secrets.token_urlsafe(24)
        self.port = 0
        self.lock = threading.Lock()
        self.drive_lock = threading.Lock()
        self.current = None
        self.history = collections.deque(maxlen=30)
        self.next_id = 1
        self.telemetry = {"state": "unknown", "ts": None}
        self.runners = dict(RUNNERS)
        self.stop_monitor = threading.Event()
        self.log_path = os.path.join(data_dir, "operations.jsonl")
        self.log = collections.deque(maxlen=2000)
        self.shutdown_cb = None
        self.display = None                   # мост к монитору ESP32 (display.py), если запущен
        self.tray = None                    # значок в области уведомлений (Windows), если запущен
        self.last_gui = time.time()           # когда интерфейс последний раз обращался к API
        self.run_mutex = NamedMutex("HOVA_Running")        # программа запущена (установщик предложит закрыть)
        self.busy_mutex = NamedMutex("HOVA_JobRunning")    # идёт операция с лентой (установщик откажется работать)
        try:
            with open(self.log_path, encoding="utf-8") as f:
                for line in f.readlines()[-2000:]:
                    try:
                        self.log.append(json.loads(line))
                    except ValueError:
                        pass
        except OSError:
            pass

    def catalog(self):
        return Catalog(self.cfg.catalog)

    def flash(self):
        """Мастер копий каталога на флешки (создаётся при первом обращении; при смене каталога - заново)."""
        m = getattr(self, "_flash", None)
        if m is None or m.catalog_path != self.cfg.catalog:
            prov = flashmod.StaticVolumes.from_env(os.environ.get("HOVA_FLASH_FAKE")) or flashmod.WinVolumes()
            m = self._flash = flashmod.FlashManager(self.cfg, self.data_dir, self.cfg.catalog, prov,
                                                    lambda lv, tx: self.log_line(lv, "Копия на флешки", tx))
        return m

    def flash_running(self):
        m = getattr(self, "_flash", None)
        return bool(m and m.running)

    def flash_after_job(self, job):
        """После записи на ленту каталог изменился: напомнить про копию на флешки (один раз на состояние каталога)."""
        try:
            if job.kind != "write" or job.rc not in (0, 3):
                return
            r = self.flash().reminder_cached(0)
            if r.get("due") and r.get("rev") != getattr(self, "_flash_notified", None):
                self._flash_notified = r.get("rev")
                self.log_line("warn", "Копия на флешки", "Каталог изменился: подключите обе флешки и запустите мастер «Копии каталога»")
                if "done" in self.cfg.notify_events:
                    notify.send(self.cfg, "HOVA: обновите копии каталога", "Запись завершена. Подключите обе флешки и запустите мастер «Копии каталога».")
        except Exception as e:
            self.log_line("warn", "Копия на флешки", "Напоминание не отправлено: %s" % e)

    # журнал операций
    def log_line(self, level, op, msg):
        rec = {"ts": now_iso(), "level": level, "op": op, "msg": msg}
        with self.lock:
            self.log.append(rec)
            self._log_n = getattr(self, "_log_n", 0) + 1
            try:
                if self._log_n % 100 == 0 and os.path.getsize(self.log_path) > LOG_MAX:
                    self._rotate_log()
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def _rotate_log(self):
        """operations.jsonl -> .1 -> .2 ... (хранятся LOG_KEEP старых файлов)."""
        for i in range(LOG_KEEP, 0, -1):
            src = self.log_path + (".%d" % (i - 1) if i > 1 else "")
            dst = self.log_path + ".%d" % i
            if os.path.exists(src):
                try:
                    os.replace(src, dst)
                except OSError:
                    pass

    @property
    def backup_dir(self):
        return os.path.join(self.data_dir, "backups")

    def backup(self, reason=""):
        """Копия каталога в папку backups (последние 7). Не роняет вызывающего."""
        try:
            if os.path.isfile(self.cfg.catalog) and os.path.getsize(self.cfg.catalog) > 0:
                p = backup_catalog(self.cfg.catalog, self.backup_dir)
                self.log_line("ok", "Копия каталога", "Сохранена копия каталога%s: %s" % (" (%s)" % reason if reason else "", os.path.basename(p)))
                return p
        except Exception as e:
            self.log_line("warn", "Копия каталога", "Копию каталога сделать не удалось: %s" % e)
        return None

    # задания
    def start_job(self, kind, params):
        if kind not in self.runners:
            raise ApiError(400, "неизвестное задание: %s" % kind)
        if kind in NEEDS_DRIVE and self.flash_running():
            raise ApiError(409, "идёт копирование каталога на флешки: дождитесь завершения мастера")
        with self.lock:
            if self.current and self.current.state in ("queued", "running"):
                raise Busy()
            job = Job(self.next_id, kind, params or {})
            self.next_id += 1
            self.current = job
            self.history.appendleft(job)
        threading.Thread(target=self._run, args=(job,), daemon=True, name="job-%d" % job.id).start()
        return job

    def _run(self, job):
        lock = self.drive_lock if job.kind in NEEDS_DRIVE else None
        if lock:
            lock.acquire()
        old = sys.stdout
        rc = 1
        if job.kind in NEEDS_DRIVE:
            self.busy_mutex.acquire()
        try:
            job.state, job.started = "running", now_iso()
            cli.HOOK = job.on_event
            cli.STOP.clear()
            sys.stdout = JobStdout(job, self)
            rc = self.runners[job.kind](self, job)
        except Exception as e:
            job.add("log", line="Ошибка: %s" % e)
            self.log_line("bad", KIND_NAMES.get(job.kind, job.kind), "Ошибка: %s" % e)
            job.add("trace", text=traceback.format_exc())
            rc = 1
        finally:
            sys.stdout = old
            cli.HOOK = None
            self.busy_mutex.release()
            if lock:
                lock.release()
        stopped = cli.STOP.is_set() and job.kind == "write" and rc == 0
        cli.STOP.clear()
        job.rc = rc
        job.finished = now_iso()
        if job.kind in ("write", "init", "catalog_recover") and not (job.kind == "write" and rc not in (0, 3)):
            self.backup(KIND_NAMES.get(job.kind, job.kind))
        job.state = "stopped" if stopped else "done" if rc == 0 else "needs_tape" if rc == 3 else "failed"
        lines = [e["line"] for e in job.events if e["t"] == "log"]
        if job.state in ("failed", "needs_tape") and lines:
            job.message = lines[-1]
        elif job.state == "stopped" and lines:
            job.message = lines[-1]
        job.progress["percent"] = 100 if job.state == "done" and job.progress.get("total") else job.progress.get("percent", 0)
        # состояние привода после операции обновит монитор
        self.telemetry["ts"] = None
        self.notify_job(job)
        self.flash_after_job(job)

    def notify_job(self, job):
        """Сообщить о завершении долгой операции (окно Windows / Telegram), если это включено в настройках."""
        try:
            ev = {"done": "done", "stopped": "done", "failed": "failed", "needs_tape": "needs_tape"}.get(job.state)
            if job.kind not in NOTIFY_KINDS or not ev or ev not in self.cfg.notify_events:
                return
            started = job.started and time.mktime(time.strptime(job.started[:19], "%Y-%m-%dT%H:%M:%S"))
            secs = time.time() - started if started else 0
            if ev == "done" and secs < 20:
                return                                    # быстрые операции пользователь видит сам
            name = KIND_NAMES.get(job.kind, job.kind)
            title = {"done": "HOVA: %s завершена" % name, "failed": "HOVA: ошибка, %s" % name.lower(),
                     "needs_tape": "HOVA: нужна новая кассета"}[ev]
            p = job.progress
            bits = []
            if p.get("series"):
                bits.append("серия %s" % p["series"])
            if p.get("label"):
                bits.append("кассета %s" % p["label"])
            if secs:
                bits.append("%d мин" % max(1, round(secs / 60)) if secs >= 90 else "%d с" % secs)
            text = (job.message or "") if ev != "done" else ""
            text = ((text + " ") if text else "") + ", ".join(bits)
            notify.send(self.cfg, title, text.strip() or name)
        except Exception as e:                            # уведомление не должно мешать заданию
            self.log_line("warn", "Уведомления", "Не удалось отправить: %s" % e)

    def find_job(self, jid):
        for j in self.history:
            if j.id == jid:
                return j
        return None

    # телеметрия
    def start_monitor(self):
        threading.Thread(target=self._monitor, daemon=True, name="monitor").start()

    def idle_exit_due(self):
        """Окно закрыто (интерфейс давно не обращался к серверу), заданий нет: пора завершаться."""
        if self.tray:                                  # значок в трее: окно закрыто, программа остаётся, выход только по кнопке
            return False
        m = self.cfg.idle_exit_minutes
        busy = self.current and self.current.state in ("queued", "running")
        return bool(m) and not busy and time.time() - self.last_gui > m * 60

    def tray_tip(self):
        j = self.current
        if j and j.state in ("queued", "running"):
            p = j.progress or {}
            pct = p.get("percent")
            return "HOVA: %s%s" % (KIND_NAMES.get(j.kind, j.kind), (", %d %%" % round(pct)) if pct else "")
        return "HOVA %s" % VERSION

    def _monitor(self):
        while not self.stop_monitor.is_set():
            if self.idle_exit_due() and self.shutdown_cb:
                self.log_line("ok", "Программа", "Окно закрыто %s мин назад: программа завершается" % self.cfg.idle_exit_minutes)
                threading.Thread(target=self.shutdown_cb, daemon=True).start()
                return
            if self.tray:
                self.tray.set_tip(self.tray_tip())
            try:
                names = list_backups(self.backup_dir)
                if os.path.isfile(self.cfg.catalog) and (not names or time.time() - time.mktime(time.strptime(names[0]["ts"], "%Y-%m-%dT%H:%M:%S")) > 86400):
                    self.backup("ежедневная")
            except Exception:
                pass
            if not (self.current and self.current.state in ("queued", "running")):
                if self.drive_lock.acquire(blocking=False):
                    try:
                        self.telemetry = snapshot(self)
                    except Exception as e:
                        self.telemetry = {"state": "error", "error": str(e), "ts": now_iso()}
                    finally:
                        self.drive_lock.release()
            self.stop_monitor.wait(max(2, self.cfg.poll_seconds))

    def telemetry_view(self):
        t = dict(self.telemetry)
        job = self.current
        if job and job.state in ("queued", "running") and job.kind in NEEDS_DRIVE:
            p = job.progress
            t.update(state="busy", busy=job.kind, speed=p.get("speed", 0.0), position=p.get("position", t.get("position")))
        return t


def snapshot(app):
    """Опросить привод (между заданиями). Состояние, журналы и температура читаются и без кассеты."""
    ts = now_iso()
    ns = app.cfg.device_ns()
    ns.require_media = False
    try:
        tape = cli.open_tape(ns)
    except (TapeError, OSError) as e:
        return dict(app.telemetry, state="offline", error=str(e), ts=ts)
    try:
        media = getattr(tape, "media", True)
        st = tape.drive_status()
        out = {"state": "ready" if media else "no_cartridge" if media is False else "loading", "ts": ts, "error": None,
               "drive": st.get("drive"), "temperature": st.get("temperature"),
               "tapealert": [f["flag"] for f in st.get("tapealert") or []], "stats": st.get("stats"),
               "position": None, "speed": 0.0, "cartridge": None}
        if not media:
            return out
        try:
            serial = tape.cartridge_serial()
        except TapeError:
            serial = None
        cart = st.get("cartridge") or {}
        free = cart.get("mib_remaining")
        mx = cart.get("mib_max")
        out["cartridge"] = {"serial": serial, "label": None, "series": None, "full": False, "registered": False,
                            "free_bytes": free * MIB if free is not None else None,
                            "capacity_bytes": mx * MIB if mx is not None else None}
        try:
            fb = tape.free_bytes()
            if getattr(tape, "limit", None):             # тестовый предел кассеты вместо MAM
                out["cartridge"]["free_bytes"], out["cartridge"]["capacity_bytes"] = fb, tape.capacity_bytes()
                out["limit_gb"] = round(tape.limit / 1024 ** 3, 2)
            elif out["cartridge"]["free_bytes"] is None and fb is not None:
                out["cartridge"]["free_bytes"] = fb
                out["cartridge"]["capacity_bytes"] = tape.capacity_bytes()
        except Exception:
            pass
        if serial:
            cat = app.catalog()
            try:
                row = cat.db.execute("SELECT label, series, notes FROM tapes WHERE serial=?", (serial,)).fetchone()
            finally:
                cat.close()
            if row:
                out["cartridge"].update(label=row["label"], series=row["series"], full=row["notes"] == "full",
                                        registered=True)
        return out
    except TapeError as e:
        return dict(app.telemetry, state="error", error=str(e), ts=ts)
    finally:
        tape.close()


# --- маршруты --------------------------------------------------------------------------------
ROUTES = []


def route(method, pattern):
    def deco(fn):
        ROUTES.append((method, re.compile(pattern + r"\Z"), fn))
        return fn
    return deco


class Req:
    def __init__(self, handler, query, groups):
        self.h, self.q, self.m = handler, query, groups

    def body(self):
        n = int(self.h.headers.get("Content-Length") or 0)
        if n > 1024 * 1024:
            raise ApiError(413, "слишком большой запрос")
        if not n:
            return {}
        try:
            data = json.loads(self.h.rfile.read(n).decode("utf-8"))
        except ValueError:
            raise ApiError(400, "тело запроса не JSON")
        if not isinstance(data, dict):
            raise ApiError(400, "ожидался JSON-объект")
        return data


def series_view(cat, s, in_drive_serial=None):
    tapes = cat.series_tapes(s["name"])
    last = cat.db.execute(
        "SELECT MAX(s.finished_at) FROM sessions s JOIN tapes t ON t.serial=s.tape_serial "
        "WHERE t.series=? AND s.kind='data'", (s["name"],)).fetchone()[0]
    files = cat.db.execute(
        "SELECT COUNT(DISTINCT f.path) FROM files f JOIN sessions s ON s.id=f.session_id JOIN tapes t ON t.serial=s.tape_serial "
        "WHERE t.series=? AND s.kind='data' AND s.status IN ('done','verified')", (s["name"],)).fetchone()[0]
    d = dict(s)
    d.update(tapes=[tape_row(t, in_drive_serial, cat) for t in tapes], bytes_written=sum(t["bytes_written"] for t in tapes),
             last_write=last, files=files, gone=len(cat.gone_names(s["name"])))
    return d


def tape_row(t, in_drive_serial=None, cat=None):
    d = {"serial": t["serial"], "label": t["label"], "series": t["series"], "bytes_written": t["bytes_written"],
         "capacity_bytes": t["capacity_bytes"], "passes": t["passes"], "errors": t["errors"],
         "full": t["notes"] == "full", "initialized_at": t["initialized_at"], "in_drive": t["serial"] == in_drive_serial}
    if cat is not None:
        d["last_verified"] = cat.db.execute(
            "SELECT MAX(finished_at) FROM sessions WHERE tape_serial=? AND status='verified'", (t["serial"],)).fetchone()[0]
        d["has_data"] = bool(cat.db.execute(
            "SELECT 1 FROM sessions WHERE tape_serial=? AND kind='data' AND status IN ('done','verified')",
            (t["serial"],)).fetchone())
        rt = cat.last_restore_test(t["serial"])
        d["last_restore_test"] = {"ts": rt["ts"], "ok": bool(rt["ok"]), "files": rt["files"]} if rt else None
        h = cat.last_health(t["serial"])
        d["health"] = ({"ts": h["ts"], "op": h["op"], "level": h["level"], "reasons": (h["assess"] or {}).get("reasons", [])}
                       if h else None)
    return d


def drive_serial(app):
    return ((app.telemetry or {}).get("cartridge") or {}).get("serial")


def _flash_reminder(app):
    try:
        m = app.flash()
        r = dict(m.reminder_cached())
        r["running"] = app.flash_running()
        r["present"] = m.presence()
        return r
    except Exception:
        return {"due": False, "level": "ok", "reasons": [], "running": False}


@route("GET", r"/api/state")
def api_state(app, req):
    cat = app.catalog()
    try:
        counts = {"series": len(cat.list_series()), "tapes": cat.db.execute("SELECT COUNT(*) FROM tapes").fetchone()[0],
                  "versions": cat.db.execute("SELECT COUNT(*) FROM files").fetchone()[0],
                  "files": cat.db.execute("SELECT COUNT(DISTINCT path) FROM files").fetchone()[0],
                  "bytes": cat.db.execute("SELECT COALESCE(SUM(bytes_written),0) FROM tapes").fetchone()[0]}
        last = cat.db.execute("SELECT MAX(finished_at) FROM sessions WHERE kind='data'").fetchone()[0]
    finally:
        cat.close()
    job = app.current.summary() if app.current else None
    return {"version": VERSION, "telemetry": app.telemetry_view(), "job": job, "counts": counts, "last_write": last,
            "catalog": app.cfg.catalog, "data_dir": app.data_dir,
            "reminders": {"verify_days": app.cfg.verify_days, "restore_test_days": app.cfg.restore_test_days,
                          "wear_warn_uses": app.cfg.wear_warn_uses},
            "flash": _flash_reminder(app)}


@route("GET", r"/api/display")
def api_display(app, req):
    """Монитор ESP32: состояние связи, список COM-портов, последний кадр."""
    from . import display
    d = app.display
    return {"status": dict(d.status) if d else {"enabled": False, "connected": False},
            "ports": display.list_ports(), "frame": d.frame() if d else None}


@route("GET", r"/api/about")
def api_about(app, req):
    """Сведения о программе: версии, пути, привод (для окна «О программе» и для обращения за помощью)."""
    import platform
    cat = app.catalog()
    try:
        schema = cat.db.execute("PRAGMA user_version").fetchone()[0]
    finally:
        cat.close()
    t = app.telemetry_view()
    return {"name": "HOVA", "tagline": "find, collect, save", "full_name": "Фонд сохранения информации",
            "version": VERSION, "schema_version": schema, "label_format": cli.LABEL_FORMAT, "block_size": app.cfg.block_size,
            "python": platform.python_version(), "system": platform.platform(), "frozen": bool(getattr(sys, "frozen", False)),
            "catalog": app.cfg.catalog, "data_dir": app.data_dir, "log": app.log_path,
            "emulator": app.cfg.emulator or "", "drive": t.get("drive") or {}}


@route("GET", r"/api/env")
def api_env(app, req):
    checks = []

    def add(key, ok, text, level=None):
        checks.append({"key": key, "ok": ok, "level": level or ("ok" if ok else "bad"), "text": text})

    emu = bool(app.cfg.emulator)
    adm = is_admin()
    add("admin", adm or emu or os.name != "nt",
        "Права администратора есть" if adm else
        "Права администратора не нужны в режиме эмулятора" if emu else
        "Нужен запуск от администратора (иначе привод не откроется)")
    add("data_dir", os.access(app.data_dir, os.W_OK), "Папка данных доступна для записи: %s" % app.data_dir)
    try:
        app.catalog().close()
        add("catalog", True, "Каталог открывается: %s" % app.cfg.catalog)
    except Exception as e:
        add("catalog", False, "Каталог не открылся: %s" % e)
    t = app.telemetry
    if emu:
        add("device", True, "Режим эмулятора: %s" % app.cfg.emulator, "warn")
    elif t.get("state") == "ready":
        add("device", True, "Привод отвечает: %s" % (t.get("drive") or {}).get("product", ""))
    elif t.get("state") == "no_cartridge":
        add("device", True, "Привод найден, кассеты нет", "warn")
    else:
        add("device", False, "Привод не найден (%s): %s" % (app.cfg.device, t.get("error") or "нет ответа"))
    if app.cfg.limit_gb:
        add("limit", True, "Включён ТЕСТОВЫЙ предел кассеты: %s ГиБ (только для проверки смены кассеты)" % app.cfg.limit_gb, "warn")
    add("web", bool(app.web_dir), "Страницы интерфейса найдены" if app.web_dir else "Не найдены файлы интерфейса")
    add("edge", bool(edge_path()) or os.name != "nt", "Microsoft Edge найден" if edge_path() else
        "Edge не найден: окно откроется в браузере по умолчанию", None if edge_path() else "warn")
    return {"version": VERSION, "checks": checks, "ok": all(c["ok"] for c in checks), "platform": sys.platform,
            "frozen": bool(getattr(sys, "frozen", False)), "admin": is_admin()}


@route("GET", r"/api/settings")
def api_settings(app, req):
    return _settings_view(app)


def _settings_view(app):
    d = dict(app.cfg.data)
    d["notify_telegram_token"] = SECRET_MASK if d.get("notify_telegram_token") else ""
    return d


@route("PUT", r"/api/settings")
def api_settings_put(app, req):
    if app.current and app.current.state in ("queued", "running"):
        raise ApiError(409, "идёт задание: настройки менять нельзя")
    app.cfg.update(req.body())
    if not app.flash_running():
        app._flash = None
    return _settings_view(app)


@route("POST", r"/api/notify/test")
def api_notify_test(app, req):
    res = notify.send(app.cfg, "HOVA: проверка уведомлений", "Если вы видите это сообщение, уведомления работают.", wait=True)
    if not res:
        raise ApiError(400, "ни один канал не включён: включите окно Windows или задайте токен и чат Telegram")
    return {"results": {k: {"ok": ok, "error": err} for k, (ok, err) in res.items()}}


def _label_image(app, tape_serial, test=False):
    """Картинка этикетки для кассеты из каталога (или пробная)."""
    from . import label
    c = app.cfg
    if test:
        args = ("GEO-001", "Y151211307", "GEO", time.strftime("%Y-%m-%d"))
    else:
        cat = app.catalog()
        try:
            t = cat.db.execute("SELECT * FROM tapes WHERE serial=?", (tape_serial,)).fetchone()
        finally:
            cat.close()
        if not t:
            raise ApiError(404, "кассеты нет в каталоге")
        args = (t["label"], t["serial"], t["series"] or "", t["initialized_at"] or "")
    try:
        return label.render_label(*args, width_mm=c.label_width_mm, height_mm=c.label_height_mm)
    except ImportError:
        raise ApiError(500, "не установлена библиотека Pillow (нужна для этикеток)")
    except ValueError as e:
        raise ApiError(400, str(e))


@route("GET", r"/api/labels/printer")
def api_label_printer(app, req):
    """Состояние принтера этикеток: найденные порты и (если ответил) модель, прошивка, заряд."""
    from . import niimbot
    ports = niimbot.list_ports()
    out = {"ports": ports, "setting": app.cfg.label_port, "connected": False, "info": None, "error": None}
    if not niimbot.LOCK.acquire(timeout=5):
        out["error"] = "принтер занят печатью"
        return out
    try:
        port = niimbot.find_port(app.cfg.label_port)
        with niimbot.Printer(port) as pr:
            out["info"], out["connected"], out["port"] = pr.info(), True, port
    except niimbot.NiimbotError as e:
        out["error"] = str(e)
    finally:
        niimbot.LOCK.release()
    return out


@route("GET", r"/api/labels/preview")
def api_label_preview(app, req):
    """Предпросмотр этикетки: PNG в base64 (tape=серийник или test=1)."""
    import base64
    im = _label_image(app, req.q.get("tape", ""), test=req.q.get("test") in ("1", "true"))
    buf = io.BytesIO()
    im.convert("L").save(buf, "PNG")
    return {"png": base64.b64encode(buf.getvalue()).decode("ascii"), "width": im.width, "height": im.height}


@route("POST", r"/api/labels/print")
def api_label_print(app, req):
    """Печать этикетки кассеты на Niimbot. Ленту не трогает, подтверждение записи не нужно."""
    from . import niimbot
    b = req.body()
    test = bool(b.get("test"))
    copies = b.get("copies", 1)
    if not isinstance(copies, int) or isinstance(copies, bool) or not 1 <= copies <= 10:
        raise ApiError(400, "копий: от 1 до 10")
    im = _label_image(app, b.get("tape", ""), test=test)
    name = "пробная" if test else str(b.get("tape"))
    if not niimbot.LOCK.acquire(timeout=3):
        raise ApiError(409, "принтер занят печатью")
    try:
        with niimbot.Printer(niimbot.find_port(app.cfg.label_port)) as pr:
            pr.print_image(im, density=app.cfg.label_density, copies=copies)
    except niimbot.NiimbotError as e:
        app.log_line("bad", "Этикетка", "Печать не удалась (%s): %s" % (name, e))
        raise ApiError(502, str(e))
    finally:
        niimbot.LOCK.release()
    app.log_line("ok", "Этикетка", "Напечатана этикетка (%s), копий: %d" % (name, copies))
    return {"ok": True, "copies": copies}


@route("GET", r"/api/series")
def api_series(app, req):
    cat = app.catalog()
    try:
        ds = drive_serial(app)
        return {"series": [series_view(cat, s, ds) for s in cat.list_series()]}
    finally:
        cat.close()


def _series_fields(b):
    out = {}
    for k in ("prefix", "description", "sources", "excludes", "session_gb", "verify", "vss", "before_cmd", "after_cmd",
              "compression"):
        if k in b:
            out[k] = b[k]
    for k in ("before_cmd", "after_cmd"):
        if k in out and (not isinstance(out[k], str) or len(out[k]) > 2000):
            raise ApiError(400, "%s: строка до 2000 символов" % k)
    for k in ("sources", "excludes"):
        if k in out and not (isinstance(out[k], list) and all(isinstance(x, str) for x in out[k])):
            raise ApiError(400, "%s: ожидался список строк" % k)
    if "session_gb" in out and (not isinstance(out["session_gb"], (int, float)) or out["session_gb"] <= 0):
        raise ApiError(400, "session_gb: положительное число")
    return out


@route("POST", r"/api/series")
def api_series_add(app, req):
    b = req.body()
    cat = app.catalog()
    try:
        f = _series_fields(b)
        s = cat.add_series(b.get("name", ""), f.get("prefix"), f.get("description", ""), f.get("sources", []),
                           f.get("excludes", []), f.get("session_gb", 100.0), f.get("verify", True), f.get("vss", False),
                           f.get("before_cmd", ""), f.get("after_cmd", ""), f.get("compression", ""),
                           b.get("mode") or "sync")       # режим задаётся только при создании
        app.log_line("ok", "Серии", "Серия %s создана" % s["name"])
        return series_view(cat, s)
    except ValueError as e:
        raise ApiError(400, str(e))
    finally:
        cat.close()


@route("PUT", r"/api/series/(?P<name>[^/]+)")
def api_series_put(app, req):
    cat = app.catalog()
    try:
        s = cat.update_series(unquote(req.m["name"]), **_series_fields(req.body()))
        app.log_line("ok", "Серии", "Серия %s сохранена" % s["name"])
        return series_view(cat, s)
    except ValueError as e:
        raise ApiError(400, str(e))
    finally:
        cat.close()


@route("DELETE", r"/api/series/(?P<name>[^/]+)")
def api_series_del(app, req):
    cat = app.catalog()
    try:
        cat.remove_series(unquote(req.m["name"]))
        app.log_line("ok", "Серии", "Серия %s удалена" % req.m["name"])
        return {"ok": True}
    except ValueError as e:
        raise ApiError(409, str(e))
    finally:
        cat.close()


@route("GET", r"/api/tapes")
def api_tapes(app, req):
    cat = app.catalog()
    try:
        ds = drive_serial(app)
        return {"tapes": [tape_row(t, ds, cat) for t in cat.db.execute("SELECT * FROM tapes ORDER BY series, label")]}
    finally:
        cat.close()


@route("GET", r"/api/tapes/(?P<serial>[^/]+)")
def api_tape(app, req):
    cat = app.catalog()
    try:
        t = cat.db.execute("SELECT * FROM tapes WHERE serial=?", (unquote(req.m["serial"]),)).fetchone()
        if not t:
            raise ApiError(404, "кассеты нет в каталоге")
        d = tape_row(t, drive_serial(app), cat)
        d["sessions"] = [dict(r) for r in cat.db.execute(
            "SELECT id, start_obj, block_size, started_at, finished_at, nbytes, kind, status FROM sessions "
            "WHERE tape_serial=? ORDER BY id", (t["serial"],))]
        d["files"] = cat.db.execute(
            "SELECT COUNT(*) FROM files f JOIN sessions s ON s.id=f.session_id WHERE s.tape_serial=? AND s.kind='data'",
            (t["serial"],)).fetchone()[0]
        last = cat.db.execute("SELECT MAX(finished_at) FROM sessions WHERE tape_serial=? AND status='verified'",
                              (t["serial"],)).fetchone()[0]
        d["last_verified"] = last
        hist = cat.health_history(t["serial"], 60)
        d["health_history"] = [{"ts": h["ts"], "op": h["op"], "level": h["level"],
                                "volume": (h["health"] or {}).get("volume"),
                                "write_err": (h["health"] or {}).get("write_err"),
                                "read_err": (h["health"] or {}).get("read_err"),
                                "media_flags": (h["health"] or {}).get("media_flags", []),
                                "retry_write": (h["assess"] or {}).get("retry_write"),
                                "retry_read": (h["assess"] or {}).get("retry_read"),
                                "reasons": (h["assess"] or {}).get("reasons", [])} for h in hist]
        return d
    finally:
        cat.close()


@route("GET", r"/api/files")
def api_files(app, req):
    q, series, tape = req.q.get("q", ""), req.q.get("series", ""), req.q.get("tape", "")
    multi = req.q.get("multi") in ("1", "true")
    limit = max(1, min(int(req.q.get("limit", 200)), 1000))
    offset = max(0, int(req.q.get("offset", 0)))
    where, args = ["s.kind='data'", "s.status IN ('done','verified')"], []
    if q:
        where.append("f.path LIKE ? ESCAPE '\\'")
        args.append("%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    if series:
        where.append("t.series=?")
        args.append(series)
    if tape:
        where.append("(t.label=? OR t.serial=?)")
        args += [tape, tape]
    if req.q.get("gone") in ("1", "true"):
        where.append("EXISTS (SELECT 1 FROM gone g WHERE g.path=f.path AND g.series=t.series)")
    base = ("FROM files f JOIN sessions s ON s.id=f.session_id JOIN tapes t ON t.serial=s.tape_serial WHERE "
            + " AND ".join(where) + " GROUP BY f.path" + (" HAVING COUNT(*)>1" if multi else ""))
    cat = app.catalog()
    try:
        total = cat.db.execute("SELECT COUNT(*) FROM (SELECT f.path " + base + ")", args).fetchone()[0]
        rows = cat.db.execute("SELECT f.path, COUNT(*) AS versions, MAX(f.id) AS last_id " + base +
                              " ORDER BY f.path LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
        out = []
        for r in rows:
            d = cat.db.execute(
                "SELECT f.size, f.mtime, s.tape_serial, t.label, t.series FROM files f JOIN sessions s ON s.id=f.session_id "
                "JOIN tapes t ON t.serial=s.tape_serial WHERE f.id=?", (r["last_id"],)).fetchone()
            g = cat.db.execute("SELECT detected_at FROM gone WHERE series=? AND path=?", (d["series"], r["path"])).fetchone()
            out.append({"path": r["path"], "versions": r["versions"], "size": d["size"], "mtime": d["mtime"],
                        "tape_serial": d["tape_serial"], "tape_label": d["label"], "series": d["series"],
                        "gone": g[0] if g else None})
        return {"files": out, "total": total, "limit": limit, "offset": offset}
    finally:
        cat.close()


def _like_prefix(prefix):
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


@route("GET", r"/api/tree")
def api_tree(app, req):
    """Дерево каталога по кассетам. Без tape - кассеты со счётчиками; с tape и path - содержимое папки;
    flat=1 - все файлы под папкой (последние версии на этой кассете, для очереди восстановления)."""
    tape, series = req.q.get("tape", ""), req.q.get("series", "")
    prefix = req.q.get("path", "")
    if prefix and not prefix.endswith("/"):
        prefix += "/"
    ok = "s.kind='data' AND s.status IN ('done','verified')"
    cat = app.catalog()
    try:
        if not tape:
            args = [series] if series else []
            rows = cat.db.execute(
                "SELECT t.serial, t.label, t.series, t.notes, COUNT(DISTINCT f.path) AS files, COALESCE(SUM(f.size),0) AS bytes, "
                "COUNT(DISTINCT CASE WHEN EXISTS (SELECT 1 FROM gone g WHERE g.series=t.series AND g.path=f.path) THEN f.path END) AS gone_n "
                "FROM tapes t LEFT JOIN sessions s ON s.tape_serial=t.serial AND " + ok +
                " LEFT JOIN files f ON f.session_id=s.id" + (" WHERE t.series=?" if series else "") +
                " GROUP BY t.serial ORDER BY t.series, t.label", args).fetchall()
            return {"tapes": [{"serial": r["serial"], "label": r["label"], "series": r["series"], "full": r["notes"] == "full",
                               "files": r["files"], "bytes": r["bytes"], "gone_n": r["gone_n"]} for r in rows]}
        t = cat.db.execute("SELECT serial, series FROM tapes WHERE serial=? OR label=?", (tape, tape)).fetchone()
        if not t:
            raise ApiError(404, "нет такой кассеты")
        cur = ("WITH cur AS (SELECT f.path AS path, COUNT(*) AS v, MAX(f.id) AS lid FROM files f JOIN sessions s ON s.id=f.session_id "
               "WHERE s.tape_serial=? AND " + ok + " AND f.path LIKE ? ESCAPE '\\' GROUP BY f.path) ")
        a = [t["serial"], _like_prefix(prefix)]
        tser = t["series"]
        if req.q.get("flat") in ("1", "true"):
            limit = max(1, min(int(req.q.get("limit", 5000)), 20000))
            rows = cat.db.execute(cur + "SELECT cur.path, cur.v, cur.lid, f.size FROM cur JOIN files f ON f.id=cur.lid "
                                  "ORDER BY cur.path LIMIT ?", a + [limit + 1]).fetchall()
            out = []
            for r in rows[:limit]:
                vs = cat.versions(r["path"])
                i = next((k for k, v in enumerate(vs) if v["id"] == r["lid"]), 0)
                out.append({"path": r["path"], "number": len(vs) - i, "size": r["size"],
                            "tape_serial": t["serial"], "series": vs[i]["series"] if vs else ""})
            return {"files": out, "more": len(rows) > limit}
        limit = max(1, min(int(req.q.get("limit", 500)), 2000))
        rows = cat.db.execute(
            cur + "SELECT CASE WHEN instr(rest,'/')>0 THEN substr(rest,1,instr(rest,'/')-1) ELSE rest END AS name, "
            "instr(rest,'/')>0 AS isdir, COUNT(*) AS n, COALESCE(SUM(size),0) AS size, MAX(v) AS versions, MAX(mtime) AS mtime, "
            "COUNT(gone) AS gone_n, MAX(gone) AS gone FROM "
            "(SELECT substr(cur.path, ?) AS rest, cur.v AS v, f.size AS size, f.mtime AS mtime, "
            "(SELECT g.detected_at FROM gone g WHERE g.series=? AND g.path=cur.path) AS gone FROM cur JOIN files f ON f.id=cur.lid) "
            "WHERE rest<>'' GROUP BY name, isdir ORDER BY isdir DESC, name LIMIT ?", a + [len(prefix) + 1, tser, limit + 1]).fetchall()
        return {"path": prefix, "more": len(rows) > limit, "items": [
            {"name": r["name"], "dir": bool(r["isdir"]), "files": r["n"], "size": r["size"],
             "versions": r["versions"], "mtime": r["mtime"], "gone_n": r["gone_n"], "gone": r["gone"]} for r in rows[:limit]]}
    finally:
        cat.close()


@route("GET", r"/api/versions")
def api_versions(app, req):
    path = req.q.get("path", "")
    cat = app.catalog()
    try:
        vs = cat.versions(path, req.q.get("series") or None)
        labels = {r["serial"]: r["label"] for r in cat.db.execute("SELECT serial, label FROM tapes")}
        return {"path": path, "versions": [
            {"index": i, "number": len(vs) - i, "mtime": v["mtime"], "size": v["size"], "sha256": v["sha256"],
             "tape_serial": v["tape_serial"], "tape_label": labels.get(v["tape_serial"]), "series": v["series"],
             "session_id": v["session_id"], "start_obj": v["start_obj"], "offset": v["offset"]}
            for i, v in enumerate(vs)]}
    finally:
        cat.close()


@route("POST", r"/api/restore/plan")
def api_restore_plan(app, req):
    items = req.body().get("items") or []
    cat = app.catalog()
    try:
        groups, ds = {}, drive_serial(app)
        for it in items:
            vs = cat.versions(it.get("path", ""))
            i = int(it.get("index", 0))
            if i >= len(vs):
                raise ApiError(404, "нет такой версии: %s" % it.get("path"))
            v = vs[i]
            g = groups.setdefault(v["tape_serial"], {"tape_serial": v["tape_serial"], "series": v["series"],
                                                    "in_drive": v["tape_serial"] == ds, "items": [], "bytes": 0})
            g["items"].append({"path": it["path"], "index": i, "size": v["size"]})
            g["bytes"] += v["size"]
        lab = {r["serial"]: r["label"] for r in cat.db.execute("SELECT serial, label FROM tapes")}
        for g in groups.values():
            g["tape_label"] = lab.get(g["tape_serial"])
        return {"groups": sorted(groups.values(), key=lambda g: (not g["in_drive"], g["tape_label"] or ""))}
    finally:
        cat.close()


@route("GET", r"/api/drive")
def api_drive(app, req):
    cat = app.catalog()
    try:
        rows = [{"ts": r["ts"], "tapealert": json.loads(r["tapealert"] or "[]"), "power_on_hours": r["power_on_hours"],
                 "load_count": r["load_count"], "cleaning_ops": r["cleaning_ops"]}
                for r in cat.db.execute("SELECT * FROM drive_log ORDER BY id DESC LIMIT 30")]
    finally:
        cat.close()
    return {"telemetry": app.telemetry_view(), "journal": rows}


@route("GET", r"/api/cleanings")
def api_cleanings(app, req):
    cat = app.catalog()
    try:
        return {"cleanings": [dict(r) for r in cat.cleanings(50)]}
    finally:
        cat.close()


@route("POST", r"/api/cleanings")
def api_cleanings_add(app, req):
    b = req.body()
    if not b.get("cartridge"):
        raise ApiError(400, "нужен серийник чистящей кассеты")
    cat = app.catalog()
    try:
        cat.log_cleaning(b["cartridge"], b.get("remaining"), b.get("notes"))
    finally:
        cat.close()
    app.log_line("ok", "Привод", "Чистка записана: %s, осталось циклов %s" % (b["cartridge"], b.get("remaining")))
    return {"ok": True}


@route("GET", r"/api/log")
def api_log(app, req):
    level, q = req.q.get("level", ""), req.q.get("q", "").lower()
    limit = max(1, min(int(req.q.get("limit", 300)), 2000))
    with app.lock:
        rows = [r for r in reversed(app.log) if (not level or r["level"] == level) and (not q or q in r["msg"].lower())]
    return {"log": rows[:limit]}


@route("POST", r"/api/jobs")
def api_job_start(app, req):
    b = req.body()
    try:
        job = app.start_job(b.get("type", ""), b.get("params") or {})
    except Busy:
        raise ApiError(409, "уже выполняется другое задание")
    return job.summary(since=0)


@route("GET", r"/api/jobs")
def api_jobs(app, req):
    return {"jobs": [j.summary() for j in app.history]}


@route("GET", r"/api/jobs/current")
def api_job_current(app, req):
    if not app.current:
        return {"job": None}
    return app.current.summary(since=int(req.q.get("since", 0)))


@route("GET", r"/api/jobs/(?P<id>\d+)")
def api_job(app, req):
    j = app.find_job(int(req.m["id"]))
    if not j:
        raise ApiError(404, "задание не найдено")
    return j.summary(since=int(req.q.get("since", 0)))


@route("POST", r"/api/jobs/(?P<id>\d+)/cancel")
def api_job_cancel(app, req):
    j = app.find_job(int(req.m["id"]))
    if not j:
        raise ApiError(404, "задание не найдено")
    if j.state not in ("queued", "running"):
        raise ApiError(409, "задание уже завершено")
    cli.STOP.set()
    j.add("log", line="Запрошена остановка: задание завершится после текущего сеанса")
    return {"ok": True}


# --- копии каталога на флешки (мастер) -----------------------------------------------------------
def _fl(fn):
    """FlashError -> ApiError с тем же кодом."""
    try:
        return fn()
    except flashmod.FlashError as e:
        raise ApiError(e.status, str(e))


@route("GET", r"/api/flash")
def api_flash(app, req):
    return _fl(lambda: app.flash().status(with_volumes=req.q.get("volumes", "1") != "0"))


@route("POST", r"/api/flash/bind")
def api_flash_bind(app, req):
    b = req.body()
    _fl(lambda: app.flash().bind(b.get("root", ""), b.get("slot", ""), adopt=bool(b.get("adopt")), replace=bool(b.get("replace"))))
    return app.flash().status()


@route("POST", r"/api/flash/unbind")
def api_flash_unbind(app, req):
    b = req.body()
    _fl(lambda: app.flash().unbind(b.get("slot", ""), b.get("reason", "")))
    return app.flash().status()


@route("GET", r"/api/flash/drive/(?P<guid>[0-9A-Za-z-]+)")
def api_flash_drive(app, req):
    return _fl(lambda: app.flash().drive_detail(req.m["guid"]))


@route("PUT", r"/api/flash/drive/(?P<guid>[0-9A-Za-z-]+)")
def api_flash_drive_put(app, req):
    b = req.body()
    return _fl(lambda: app.flash().update_drive(req.m["guid"], b.get("location"), b.get("notes"), b.get("bought")))


@route("DELETE", r"/api/flash/drive/(?P<guid>[0-9A-Za-z-]+)")
def api_flash_drive_del(app, req):
    _fl(lambda: app.flash().delete_drive(req.m["guid"]))
    return app.flash().status()


@route("POST", r"/api/flash/run")
def api_flash_run(app, req):
    b = req.body()
    if app.current and app.current.state in ("queued", "running"):
        raise ApiError(409, "идёт операция с лентой: дождитесь её окончания, чтобы не замедлять запись")
    return _fl(lambda: app.flash().start(deep=b.get("deep"), slots=b.get("slots")))


@route("GET", r"/api/flash/run")
def api_flash_run_state(app, req):
    v = app.flash().view(int(req.q.get("since", 0)))
    return v or {"state": "idle"}


@route("POST", r"/api/flash/cancel")
def api_flash_cancel(app, req):
    _fl(lambda: app.flash().cancel())
    return {"ok": True}


@route("POST", r"/api/flash/eject")
def api_flash_eject(app, req):
    return _fl(lambda: app.flash().eject(req.body().get("slot", "")))


@route("POST", r"/api/flash/surface")
def api_flash_surface(app, req):
    b = req.body()
    if app.current and app.current.state in ("queued", "running"):
        raise ApiError(409, "идёт операция с лентой")
    lim = b.get("limit_mb")
    return _fl(lambda: app.flash().start_surface(b.get("slot", ""), int(lim * 1024 * 1024) if lim else None))


@route("GET", r"/api/flash/history")
def api_flash_history(app, req):
    return {"runs": app.flash().history(int(req.q.get("limit", 10)))}


@route("GET", r"/api/backups")
def api_backups(app, req):
    return {"dir": app.backup_dir, "backups": list_backups(app.backup_dir)}


@route("POST", r"/api/backups")
def api_backup_now(app, req):
    p = app.backup("по запросу")
    if not p:
        raise ApiError(500, "копию каталога сделать не удалось (см. журнал)")
    return {"name": os.path.basename(p), "dir": app.backup_dir, "backups": list_backups(app.backup_dir)}


@route("GET", r"/api/diagnostics")
def api_diagnostics(app, req):
    """Архив для разбора проблем: версия, настройки, окружение, телеметрия, журнал, состояние каталога
    (счётчики и список серий/кассет, без путей файлов)."""
    buf = io.BytesIO()
    z = zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED)

    def put(name, obj):
        z.writestr(name, obj if isinstance(obj, (str, bytes)) else json.dumps(obj, ensure_ascii=False, indent=2, default=str))

    put("info.json", {"version": VERSION, "time": now_iso(), "platform": sys.platform, "python": sys.version,
                      "frozen": bool(getattr(sys, "frozen", False)), "admin": is_admin(),
                      "data_dir": app.data_dir, "catalog": app.cfg.catalog})
    put("settings.json", dict(app.cfg.data))
    try:
        put("env.json", api_env(app, None))
    except Exception as e:
        put("env.json", {"error": str(e)})
    put("telemetry.json", app.telemetry_view())
    put("jobs.json", [j.summary() for j in list(app.history)[:15]])
    lines = []
    for p in (app.log_path + ".1", app.log_path):
        try:
            with open(p, encoding="utf-8") as f:
                lines += f.readlines()
        except OSError:
            pass
    put("operations.jsonl", "".join(lines[-3000:]))
    cat = None
    try:
        cat = app.catalog()
        put("catalog_stats.json", {
            "schema": cat.db.execute("PRAGMA user_version").fetchone()[0],
            "counts": {t: cat.db.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
                       for t in ("series", "tapes", "sessions", "files", "drive_log", "cleanings")},
            "series": [{k: s[k] for k in ("name", "prefix", "session_gb", "verify")} | {"sources": len(s["sources"])}
                       for s in cat.list_series()],
            "tapes": [dict(r) for r in cat.db.execute(
                "SELECT serial, label, series, bytes_written, errors, notes, initialized_at FROM tapes")],
            "sessions_by_status": [dict(r) for r in cat.db.execute(
                "SELECT status, kind, COUNT(*) AS n FROM sessions GROUP BY status, kind")]})
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["ts", "tapealert", "power_on_hours", "load_count", "cleaning_ops"])
        for r in cat.db.execute("SELECT ts, tapealert, power_on_hours, load_count, cleaning_ops FROM drive_log "
                                "ORDER BY id DESC LIMIT 200"):
            w.writerow(list(r))
        put("drive_log.csv", out.getvalue())
    except Exception as e:
        put("catalog_stats.json", {"error": str(e)})
    finally:
        if cat:
            cat.close()
    put("README.txt", "Диагностика HOVA %s от %s. В архиве нет путей и имён ваших файлов и самих данных: версия, настройки, "
        "состояние привода, журнал операций и счётчики каталога." % (VERSION, now_iso()))
    z.close()
    return Raw(buf.getvalue(), "application/zip", "hova-diagnostics-%s.zip" % time.strftime("%Y%m%d-%H%M%S"))


@route("POST", r"/api/shutdown")
def api_shutdown(app, req):
    if app.current and app.current.state in ("queued", "running"):
        raise ApiError(409, "идёт задание: сначала дождитесь его завершения")
    if app.shutdown_cb:
        threading.Thread(target=app.shutdown_cb, daemon=True).start()
    return {"ok": True}


# --- HTTP ------------------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = "HOVA"
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    @property
    def app(self):
        return self.server.app

    def _send(self, status, body, ctype, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if filename:
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % filename)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                         "font-src 'self' https://fonts.gstatic.com; script-src 'self' 'unsafe-inline'; img-src 'self' data:")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, obj):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _allowed_hosts(self):
        p = self.app.port
        return {"127.0.0.1:%d" % p, "localhost:%d" % p}

    def _handle(self, method):
        try:
            if self.headers.get("Host", "") not in self._allowed_hosts():
                return self._json(403, {"error": "запрещённый Host"})
            u = urlparse(self.path)
            path = unquote(u.path)
            if path.startswith("/api/"):
                return self._api(method, path, {k: v[0] for k, v in parse_qs(u.query).items()})
            if method != "GET":
                return self._json(405, {"error": "метод не поддерживается"})
            return self._static(path)
        except ApiError as e:
            self._json(e.status, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self._json(500, {"error": "внутренняя ошибка: %s" % e})

    def _api(self, method, path, query):
        if not hmac.compare_digest(self.headers.get("X-HOVA-Token", ""), self.app.token):
            return self._json(401, {"error": "нужен токен"})
        self.app.last_gui = time.time()
        origin = self.headers.get("Origin")
        if origin and method != "GET" and origin not in {"http://" + h for h in self._allowed_hosts()}:
            return self._json(403, {"error": "запрещённый Origin"})
        for m, rx, fn in ROUTES:
            g = rx.match(path)
            if g and m == method:
                try:
                    res = fn(self.app, Req(self, query, g.groupdict()))
                except ValueError as e:
                    raise ApiError(400, str(e))
                if isinstance(res, Raw):
                    return self._send(200, res.data, res.ctype, res.filename)
                return self._json(200, res)
        if any(rx.match(path) for _, rx, _ in ROUTES):
            return self._json(405, {"error": "метод не поддерживается"})
        return self._json(404, {"error": "нет такого запроса"})

    def _static(self, path):
        root = self.app.web_dir
        if not root:
            return self._json(404, {"error": "файлы интерфейса не найдены"})
        rel = "index.html" if path in ("", "/") else path.lstrip("/")
        full = os.path.normpath(os.path.join(root, rel))
        if os.path.commonpath([os.path.abspath(root), os.path.abspath(full)]) != os.path.abspath(root) or not os.path.isfile(full):
            return self._json(404, {"error": "не найдено"})
        with open(full, "rb") as f:
            data = f.read()
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if rel == "index.html":
            meta = '<meta name="hova-token" content="%s">' % self.app.token
            data = data.replace(b"</head>", meta.encode() + b"</head>", 1)
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self._send(200, data, ctype)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)     # обрыв соединения клиентом - не ошибка


def make_server(app, port=0):
    srv = Server(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    srv.app = app
    app.port = srv.server_address[1]
    app.shutdown_cb = srv.shutdown
    return srv


# --- запуск ----------------------------------------------------------------------------------
class InstanceLock:
    """Один сервер на папку данных: привод открывает один процесс."""

    def __init__(self, data_dir):
        self.path = os.path.join(data_dir, "hova.lock")
        self.f = None

    def acquire(self):
        self.f = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.f.close()
            self.f = None
            return False

    def release(self):
        if self.f:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.f.seek(0)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self.f.close()


def hide_own_console():
    """Спрятать окно консоли, если оно создано только для этой программы (двойной щелчок по exe)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        procs = (ctypes.c_uint * 8)()
        if hwnd and ctypes.windll.kernel32.GetConsoleProcessList(procs, 8) <= 1:
            ctypes.windll.user32.ShowWindow(hwnd, 0)
    except Exception:
        pass


def open_window(url):
    from . import window as winmod
    if winmod.signal_show():                              # уже работает безрамочное окно: показать его
        return
    edge = edge_path()
    if edge:
        try:
            subprocess.Popen([edge, "--app=" + url, "--window-size=1440,900"])
            return
        except OSError:
            pass
    webbrowser.open(url)


def serve_main(a):
    data_dir = a.data_dir or default_data_dir()
    os.makedirs(data_dir, exist_ok=True)
    info_path = os.path.join(data_dir, "server.json")
    lock = InstanceLock(data_dir)
    if not lock.acquire():
        try:
            with open(info_path, encoding="utf-8") as f:
                port = json.load(f)["port"]
            print("HOVA уже запущен: http://127.0.0.1:%d/" % port)
            if not a.no_browser:
                open_window("http://127.0.0.1:%d/" % port)
        except (OSError, ValueError, KeyError):
            print("HOVA уже запущен (папка данных %s занята другим процессом)." % data_dir)
        return 0
    cfg = Config(data_dir)
    over = {k: v for k, v in (("device", a.device), ("block_size", a.block_size), ("catalog", a.catalog),
                              ("emulator", a.emulator), ("emu_serial", a.emu_serial)) if v}
    cfg.data.update(over)
    app = App(cfg, data_dir, find_web_dir())
    try:
        srv = make_server(app, a.port)
        url = "http://127.0.0.1:%d/" % app.port
        with open(info_path, "w", encoding="utf-8") as f:
            json.dump({"port": app.port, "pid": os.getpid(), "version": VERSION}, f)
        app.start_monitor()
        from .display import DisplayBridge
        app.display = DisplayBridge(app)
        app.display.start()
        app.run_mutex.acquire()
        print("HOVA %s: %s (папка данных %s)" % (VERSION, url, data_dir))
        if getattr(a, "hide_console", False):
            hide_own_console()
        def busy():
            return bool(app.current and app.current.state in ("queued", "running")) or app.flash_running()

        native = None
        if not a.no_browser and cfg.window_native:
            from . import window as winmod
            if winmod.available():
                native = winmod.NativeWindow(url, app, keep_alive=lambda: bool(app.tray) or busy(), on_closed=lambda: None)
        tray = None
        if not a.no_browser and not getattr(a, "no_tray", False) and os.name == "nt":
            from .tray import Tray

            def quit_app():
                if (app.current and app.current.state in ("queued", "running")) or app.flash_running():
                    return False                       # идёт операция с лентой или копирование на флешки: не выходим
                threading.Thread(target=srv.shutdown, daemon=True).start()
                if native:
                    native.quit()
                return True
            tray = Tray("HOVA %s" % VERSION, lambda: native.show() if native else open_window(url), quit_app)
            if tray.start():
                app.tray = tray
        try:
            if native:
                th = threading.Thread(target=srv.serve_forever, daemon=True, name="http")
                th.start()
                if native.run():                           # окно закрыто по-настоящему (не спрятано в трей)
                    srv.shutdown()
                    th.join(5)
                else:                                      # WebView2 не запустился: прежнее окно Edge
                    open_window(url)
                    while th.is_alive():
                        th.join(1)
            else:
                if not a.no_browser:
                    open_window(url)
                srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if tray:
                tray.stop()
            app.stop_monitor.set()
            app.display.close()
            app.run_mutex.release()
            srv.server_close()
    finally:
        try:
            os.remove(info_path)
        except OSError:
            pass
        lock.release()
    return 0

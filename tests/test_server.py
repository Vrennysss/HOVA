# -*- coding: utf-8 -*-
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tapebk import cli
from tapebk.server import App, Config, make_server, snapshot


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.data = os.path.join(self.d, "data")
        self.web = os.path.join(self.d, "web")
        os.makedirs(self.data)
        os.makedirs(self.web)
        with open(os.path.join(self.web, "index.html"), "w", encoding="utf-8") as f:
            f.write("<html><head><title>t</title></head><body>hi</body></html>")
        with open(os.path.join(self.d, "secret.txt"), "w") as f:
            f.write("secret")
        self.src = os.path.join(self.d, "src")
        os.makedirs(self.src)
        for n, size in (("a.tif", 30000), ("b.gpkg", 20000)):
            with open(os.path.join(self.src, n), "wb") as f:
                f.write(os.urandom(size))
        cfg = Config(self.data)
        cfg.data.update(emulator=os.path.join(self.d, "t.tape"), emu_serial="SRV1", block_size=4096)
        self.app = App(cfg, self.data, self.web)
        self.srv = make_server(self.app, 0)
        self.port = self.app.port
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.d, ignore_errors=True)

    def call(self, method, path, body=None, token=True, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": host or "127.0.0.1:%d" % self.port}
        if token:
            h["X-HOVA-Token"] = self.app.token
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            h["Content-Type"] = "application/json"
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        try:
            return r.status, json.loads(raw.decode("utf-8"))
        except ValueError:
            return r.status, raw

    def wait_job(self, jid, timeout=30):
        t0 = time.time()
        while time.time() - t0 < timeout:
            st, j = self.call("GET", "/api/jobs/%d" % jid)
            self.assertEqual(st, 200)
            if j["state"] not in ("queued", "running"):
                return j
            time.sleep(0.05)
        self.fail("задание не завершилось")

    def run_job(self, kind, params=None, expect="done"):
        st, j = self.call("POST", "/api/jobs", {"type": kind, "params": params or {}})
        self.assertEqual(st, 200, j)
        j = self.wait_job(j["id"])
        self.assertEqual(j["state"], expect, j)
        return j


class Security(ServerCase):
    def test_token_host_and_static(self):
        self.assertEqual(self.call("GET", "/api/state", token=False)[0], 401)
        self.assertEqual(self.call("GET", "/api/state", host="evil.example:80")[0], 403)
        self.assertEqual(self.call("GET", "/api/state")[0], 200)
        st, page = self.call("GET", "/", token=False)
        self.assertEqual(st, 200)
        self.assertIn(self.app.token.encode(), page)                  # токен вложен в главную страницу
        self.assertEqual(self.call("GET", "/%2e%2e/secret.txt", token=False)[0], 404)
        self.assertEqual(self.call("GET", "/nope.js", token=False)[0], 404)

    def test_about(self):
        st, a = self.call("GET", "/api/about")
        self.assertEqual(st, 200)
        self.assertEqual((a["name"], a["tagline"], a["label_format"]), ("HOVA", "find, collect, save", "tapebk/1"))
        self.assertTrue(a["version"] and a["python"] and a["data_dir"] and a["schema_version"] >= 3)
        self.assertEqual(self.call("GET", "/api/about", token=False)[0], 401)

    def test_origin_checked_on_writes(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port)
        c.request("POST", "/api/series", body=b'{"name":"X"}',
                  headers={"Host": "127.0.0.1:%d" % self.port, "X-HOVA-Token": self.app.token,
                           "Origin": "http://evil.example", "Content-Type": "application/json"})
        self.assertEqual(c.getresponse().status, 403)

    def test_settings_validation(self):
        self.assertEqual(self.call("PUT", "/api/settings", {"block_size": 1 << 20})[0], 400)
        self.assertEqual(self.call("PUT", "/api/settings", {"nope": 1})[0], 400)
        st, s = self.call("PUT", "/api/settings", {"device": r"\\.\Tape1"})
        self.assertEqual((st, s["device"]), (200, r"\\.\Tape1"))
        self.assertEqual(Config(self.data).device, r"\\.\Tape1")      # сохранено на диск


class NoCartridge(ServerCase):
    def test_drive_info_without_cassette(self):
        """Привод без кассеты: модель, температура, TapeAlert и счётчики всё равно видны."""
        from tapebk.device import FileTape
        seen = {}

        def fake_open(ns):
            seen["require_media"] = getattr(ns, "require_media", True)
            t = FileTape(block_size=4096)
            t.media = False
            t.status = {"temperature": 33, "tapealert": [{"flag": 20, "name": "CLEAN NOW"}], "cartridge": None}
            return t

        orig, cli.open_tape = cli.open_tape, fake_open
        try:
            t = snapshot(self.app)
        finally:
            cli.open_tape = orig
        self.assertFalse(seen["require_media"])
        self.assertEqual((t["state"], t["temperature"], t["tapealert"], t["cartridge"]), ("no_cartridge", 33, [20], None))
        self.assertEqual(t["drive"]["product"], "FileTape")
        self.assertEqual(t["stats"]["loads"], 1)


class Maintenance(ServerCase):
    def test_backups_after_write_and_on_demand(self):
        self.call("POST", "/api/series", {"name": "GEO", "sources": [self.src]})
        self.run_job("init", {"series": "GEO"})
        self.run_job("write", {"series": "GEO"})
        st, b = self.call("GET", "/api/backups")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(len(b["backups"]), 2)                    # после init и после write
        n = len(b["backups"])
        st, b2 = self.call("POST", "/api/backups")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(len(b2["backups"]), n)
        from tapebk.catalog import Catalog
        c = Catalog(os.path.join(b2["dir"], b2["name"]))                 # копия открывается и содержит данные
        try:
            self.assertGreater(c.db.execute("SELECT COUNT(*) FROM files").fetchone()[0], 0)
        finally:
            c.close()

    def test_diagnostics_zip_has_no_file_paths(self):
        import zipfile, io
        self.call("POST", "/api/series", {"name": "GEO", "sources": [self.src]})
        self.run_job("init", {"series": "GEO"})
        self.run_job("write", {"series": "GEO"})
        c = http.client.HTTPConnection("127.0.0.1", self.port)
        c.request("GET", "/api/diagnostics", headers={"Host": "127.0.0.1:%d" % self.port, "X-HOVA-Token": self.app.token})
        r = c.getresponse()
        data = r.read()
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "application/zip"))
        self.assertIn("attachment", r.getheader("Content-Disposition"))
        z = zipfile.ZipFile(io.BytesIO(data))
        names = set(z.namelist())
        self.assertTrue({"info.json", "settings.json", "env.json", "telemetry.json", "operations.jsonl",
                         "catalog_stats.json", "drive_log.csv", "README.txt"} <= names)
        stats = json.loads(z.read("catalog_stats.json").decode("utf-8"))
        self.assertGreater(stats["counts"]["files"], 0)
        self.assertNotIn("a.tif", z.read("catalog_stats.json").decode("utf-8"))      # имён файлов нет

    def test_idle_exit_only_without_gui_and_jobs(self):
        self.app.cfg.data["idle_exit_minutes"] = 1
        self.app.last_gui = time.time()
        self.assertFalse(self.app.idle_exit_due())                      # окно недавно обращалось
        self.app.last_gui = time.time() - 120
        self.assertTrue(self.app.idle_exit_due())                       # окно закрыто, заданий нет
        gate = threading.Event()
        self.app.runners["slow"] = lambda app, job: (gate.wait(5), 0)[1]
        self.call("POST", "/api/jobs", {"type": "slow"})
        self.app.last_gui = time.time() - 120
        self.assertFalse(self.app.idle_exit_due())                      # идёт задание: не выходим
        gate.set()
        self.app.cfg.data["idle_exit_minutes"] = 0
        self.assertFalse(self.app.idle_exit_due())                      # автовыход выключен

    def test_settings_new_fields(self):
        st, s = self.call("PUT", "/api/settings", {"limit_gb": 20, "idle_exit_minutes": 5})
        self.assertEqual((st, s["limit_gb"], s["idle_exit_minutes"]), (200, 20, 5))
        self.assertEqual(self.call("PUT", "/api/settings", {"limit_gb": -1})[0], 400)
        self.assertEqual(self.call("PUT", "/api/settings", {"idle_exit_minutes": -3})[0], 400)
        st, s = self.call("PUT", "/api/settings", {"limit_gb": None})
        self.assertIsNone(s["limit_gb"])

    def test_log_rotation(self):
        from tapebk import server
        old = server.LOG_MAX
        server.LOG_MAX = 2000
        try:
            for i in range(450):
                self.app.log_line("ok", "t", "строка %d " % i + "x" * 40)
        finally:
            server.LOG_MAX = old
        self.assertTrue(os.path.exists(self.app.log_path + ".1"))
        self.assertLess(os.path.getsize(self.app.log_path), 40000)

    def test_migration_backup_and_user_version(self):
        import sqlite3
        from tapebk.catalog import Catalog, SCHEMA_VERSION
        p = os.path.join(self.d, "old.sqlite")
        db = sqlite3.connect(p)
        db.execute("CREATE TABLE tapes (serial TEXT PRIMARY KEY, label TEXT, initialized_at TEXT, passes INTEGER DEFAULT 0, "
                   "bytes_written INTEGER DEFAULT 0, errors INTEGER DEFAULT 0, capacity_bytes INTEGER, notes TEXT)")
        db.commit()
        db.close()
        c = Catalog(p)
        self.assertEqual(c.db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
        c.close()
        self.assertEqual(len([n for n in os.listdir(self.d) if n.startswith("old.sqlite.bak-v0-")]), 1)
        Catalog(p).close()                                                  # повторное открытие копий не плодит
        self.assertEqual(len([n for n in os.listdir(self.d) if n.startswith("old.sqlite.bak-")]), 1)


class Flow(ServerCase):
    def test_series_init_write_restore(self):
        st, s = self.call("POST", "/api/series", {"name": "GEO", "sources": [self.src], "excludes": ["*.tmp"]})
        self.assertEqual((st, s["prefix"]), (200, "GEO"))
        self.assertEqual(self.call("POST", "/api/series", {"name": "bad name"})[0], 400)

        self.run_job("init", {"series": "GEO"})
        self.app.telemetry = snapshot(self.app)
        t = self.app.telemetry
        self.assertEqual((t["state"], t["cartridge"]["serial"], t["cartridge"]["label"], t["cartridge"]["series"]),
                         ("ready", "SRV1", "GEO-001", "GEO"))

        st, plan = self.call("POST", "/api/jobs", {"type": "plan", "params": {"series": "GEO"}})
        plan = self.wait_job(plan["id"])
        self.assertEqual((plan["state"], plan["result"]["files"], plan["result"]["new"]), ("done", 2, 2))

        j = self.run_job("write", {"series": "GEO"})
        self.assertEqual(j["progress"]["percent"], 100)
        self.assertTrue(any(e["t"] == "session_done" for e in self.call("GET", "/api/jobs/%d?since=0" % j["id"])[1]["events"]))

        st, tapes = self.call("GET", "/api/tapes")
        self.assertEqual([(x["label"], x["series"]) for x in tapes["tapes"]], [("GEO-001", "GEO")])
        st, ser = self.call("GET", "/api/series")
        self.assertEqual((ser["series"][0]["files"], len(ser["series"][0]["tapes"])), (2, 1))
        st, tape = self.call("GET", "/api/tapes/SRV1")
        self.assertEqual(tape["files"], 2)
        self.assertTrue(any(x["kind"] == "catalog" or x["kind"] == "data" for x in tape["sessions"]))

        st, files = self.call("GET", "/api/files?q=tif&series=GEO")
        self.assertEqual((files["total"], files[ "files"][0]["path"].endswith("a.tif")), (1, True))
        path = files["files"][0]["path"]
        st, v = self.call("GET", "/api/versions?path=" + path.replace("/", "%2F"))
        self.assertEqual((len(v["versions"]), v["versions"][0]["number"], v["versions"][0]["index"]), (1, 1, 0))

        # изменили файл: появляется вторая версия
        with open(os.path.join(self.src, "a.tif"), "wb") as f:
            f.write(b"new content")
        os.utime(os.path.join(self.src, "a.tif"), (1_900_000_000, 1_900_000_000))
        self.run_job("write", {"series": "GEO"})
        st, v = self.call("GET", "/api/versions?path=" + path.replace("/", "%2F"))
        self.assertEqual([x["number"] for x in v["versions"]], [2, 1])
        st, files = self.call("GET", "/api/files?multi=1")
        self.assertEqual(files["total"], 1)

        # дерево: кассеты -> папки -> файлы
        st, tr = self.call("GET", "/api/tree")
        self.assertEqual([(x["label"], x["files"]) for x in tr["tapes"]], [("GEO-001", 2)])
        self.assertEqual(self.call("GET", "/api/tree?series=NOPE")[1]["tapes"], [])
        folder = path.rsplit("/", 1)[0]
        parts, node, prefix = folder.split("/"), None, ""
        while True:        # спускаемся по папкам до файлов
            st, node = self.call("GET", "/api/tree?tape=GEO-001&path=" + prefix.replace("/", "%2F"))
            self.assertEqual(st, 200)
            dirs = [i for i in node["items"] if i["dir"]]
            if not dirs:
                break
            prefix += dirs[0]["name"] + "/"
        self.assertTrue(any(not i["dir"] and i["name"] == "a.tif" for i in node["items"]))
        self.assertEqual(self.call("GET", "/api/tree?tape=NOPE")[0], 404)
        st, fl = self.call("GET", "/api/tree?tape=GEO-001&flat=1")
        self.assertEqual((len(fl["files"]), fl["more"]), (2, False))
        self.assertEqual({f["number"] for f in fl["files"] if f["path"] == path}, {2})

        # восстановление первой версии (индекс 1)
        st, rp = self.call("POST", "/api/restore/plan", {"items": [{"path": path, "index": 1}]})
        self.assertEqual([g["tape_label"] for g in rp["groups"]], ["GEO-001"])
        out = os.path.join(self.d, "restored")
        j = self.run_job("restore", {"items": [{"path": path, "index": 0}], "dest": out})
        self.assertEqual(j["result"]["failed"], [])
        with open(os.path.join(out, *path.split("/")), "rb") as f:
            self.assertEqual(f.read(), b"new content")

        self.run_job("verify")
        st, log = self.call("GET", "/api/log?limit=500")
        self.assertTrue(any("Сеанс" in r["msg"] for r in log["log"]))
        self.assertEqual(self.call("GET", "/api/log?level=bad")[1]["log"], [])
        st, state = self.call("GET", "/api/state")
        self.assertEqual((state["counts"]["series"], state["counts"]["tapes"]), (1, 1))

    def test_restore_many_files_in_tape_order_one_open(self):
        self.call("POST", "/api/series", {"name": "GEO", "sources": [self.src]})
        self.run_job("init", {"series": "GEO"})
        self.run_job("write", {"series": "GEO", "session_gb": 0.00002})       # несколько сеансов
        st, files = self.call("GET", "/api/files")
        paths = [f["path"] for f in files["files"]]
        self.assertEqual(len(paths), 2)
        opens = []
        orig = cli.open_tape

        def counting(ns):
            opens.append(1)
            return orig(ns)

        cli.open_tape = counting
        try:
            out = os.path.join(self.d, "many")
            j = self.run_job("restore", {"items": [{"path": p, "index": 0} for p in reversed(paths)] +
                                                   [{"path": "no/such/file", "index": 0}], "dest": out}, expect="failed")
        finally:
            cli.open_tape = orig
        self.assertEqual(sorted(j["result"]["restored"]), sorted(paths))
        self.assertEqual(j["result"]["failed"], ["no/such/file"])
        self.assertEqual(len(opens), 1)                                      # лента открыта один раз
        for p in paths:
            self.assertTrue(os.path.isfile(os.path.join(out, *p.split("/"))))

    def test_verify_progress_and_sample(self):
        self.call("POST", "/api/series", {"name": "GEO", "sources": [self.src]})
        self.run_job("init", {"series": "GEO"})
        self.run_job("write", {"series": "GEO", "session_gb": 0.00002, "no_verify": True})   # 2 файла -> 2 сеанса
        j = self.run_job("verify", {"sample": 1})
        self.assertEqual((j["progress"]["stage"], j["progress"]["percent"]), ("verify", 100))
        self.assertGreater(j["progress"]["total"], 0)
        text = "\n".join(e["line"] for e in self.call("GET", "/api/jobs/%d?since=0" % j["id"])[1]["events"] if e["t"] == "log")
        self.assertIn("Выборочная проверка", text)
        self.assertIn("позиционирование", text)

    def test_readtest_job_reports_source_speed_without_tape(self):
        self.call("POST", "/api/series", {"name": "GEO", "sources": [self.src]})
        st, j = self.call("POST", "/api/jobs", {"type": "readtest", "params": {"series": "GEO", "seconds": 0.3}})
        self.assertEqual(st, 200, j)
        j = self.wait_job(j["id"])
        self.assertEqual(j["state"], "done", j)
        lines = [e["line"] for e in self.call("GET", "/api/jobs/%d?since=0" % j["id"])[1]["events"] if e["t"] == "log"]
        text = "\n".join(lines)
        self.assertIn("Чтение источника, 1 поток", text)
        self.assertIn("Чтение источника, 4 потока", text)
        self.assertIn("SHA-256 на этом компьютере", text)

    def test_benchwrite_layers(self):
        self.call("POST", "/api/series", {"name": "GEO", "sources": [self.src]})
        st, j = self.call("POST", "/api/jobs", {"type": "benchwrite", "params": {"size_mb": 4, "series": "GEO"}})
        self.assertEqual(st, 200, j)
        j = self.wait_job(j["id"])
        self.assertEqual(j["state"], "done", j)
        text = "\n".join(e["line"] for e in self.call("GET", "/api/jobs/%d?since=0" % j["id"])[1]["events"] if e["t"] == "log")
        for layer in ("А. ", "Б. ", "В. ", "Г. "):
            self.assertIn(layer, text)

    def test_write_reports_wait_times(self):
        self.call("POST", "/api/series", {"name": "GEO", "sources": [self.src]})
        self.run_job("init", {"series": "GEO"})
        j = self.run_job("write", {"series": "GEO"})
        lines = [e["line"] for e in self.call("GET", "/api/jobs/%d?since=0" % j["id"])[1]["events"] if e["t"] == "log"]
        self.assertTrue(any("ожидание: источник" in l and "лента" in l for l in lines), lines)

    def test_drive_job_works_without_cassette(self):
        from tapebk.device import FileTape
        seen = {}

        def fake_open(a):
            seen["require_media"] = getattr(a, "require_media", True)
            t = FileTape(block_size=4096)
            t.media = False
            return t

        orig, cli.open_tape = cli.open_tape, fake_open
        try:
            j = self.run_job("drive")
        finally:
            cli.open_tape = orig
        self.assertFalse(seen["require_media"])
        self.assertEqual(j["state"], "done")

    def test_wrong_series_cassette_fails_job(self):
        self.call("POST", "/api/series", {"name": "GEO", "sources": [self.src]})
        self.call("POST", "/api/series", {"name": "DOCS", "sources": [self.src]})
        self.run_job("init", {"series": "GEO"})
        j = self.run_job("write", {"series": "DOCS"}, expect="failed")
        self.assertIn("принадлежит серии GEO", j["message"])
        st, log = self.call("GET", "/api/log?level=bad")
        self.assertTrue(log["log"])

    def test_series_delete_blocked_by_tapes(self):
        self.call("POST", "/api/series", {"name": "GEO", "sources": [self.src]})
        self.run_job("init", {"series": "GEO"})
        self.assertEqual(self.call("DELETE", "/api/series/GEO")[0], 409)
        self.call("POST", "/api/series", {"name": "EMPTY"})
        self.assertEqual(self.call("DELETE", "/api/series/EMPTY")[0], 200)

    def test_busy_and_cancel(self):
        gate = threading.Event()

        def slow(app, job):
            while not cli.STOP.is_set() and not gate.is_set():
                time.sleep(0.02)
            return 0

        self.app.runners["slow"] = slow
        st, j = self.call("POST", "/api/jobs", {"type": "slow"})
        self.assertEqual(st, 200)
        self.assertEqual(self.call("POST", "/api/jobs", {"type": "plan"})[0], 409)       # занято
        self.assertEqual(self.call("PUT", "/api/settings", {"poll_seconds": 5})[0], 409)
        self.assertEqual(self.call("POST", "/api/shutdown")[0], 409)
        self.assertEqual(self.call("POST", "/api/jobs/%d/cancel" % j["id"])[0], 200)
        self.wait_job(j["id"])
        self.assertEqual(self.call("POST", "/api/jobs/%d/cancel" % j["id"])[0], 409)    # уже завершено
        self.assertEqual(self.call("POST", "/api/jobs", {"type": "nope"})[0], 400)

    def test_telemetry_busy_overlay_and_env(self):
        gate = threading.Event()
        self.app.runners["slow"] = lambda app, job: (gate.wait(5), 0)[1]
        self.app.telemetry = snapshot(self.app)
        self.call("POST", "/api/jobs", {"type": "slow"})
        st, state = self.call("GET", "/api/state")
        self.assertEqual(state["telemetry"]["state"], "ready")      # slow не пользуется приводом
        gate.set()
        st, env = self.call("GET", "/api/env")
        self.assertEqual(st, 200)
        self.assertIn("checks", env)
        st, drive = self.call("GET", "/api/drive")
        self.assertEqual(st, 200)



class NewFeatures(ServerCase):
    def test_settings_notifications_and_secret_mask(self):
        st, s = self.call("PUT", "/api/settings", {"notify_telegram_token": "123:ABC", "notify_telegram_chat": "42",
                                                   "notify_events": ["done", "needs_tape"], "verify_days": 30})
        self.assertEqual(st, 200)
        self.assertNotIn("123:ABC", json.dumps(s))                                  # токен не отдаётся
        self.assertEqual(s["notify_telegram_token"], "•" * 6)
        self.assertEqual(self.app.cfg.notify_telegram_token, "123:ABC")
        st, _ = self.call("PUT", "/api/settings", {"notify_telegram_token": s["notify_telegram_token"]})
        self.assertEqual(self.app.cfg.notify_telegram_token, "123:ABC")             # маска не затирает токен
        self.assertEqual(self.call("PUT", "/api/settings", {"notify_events": ["boom"]})[0], 400)
        self.assertEqual(self.call("PUT", "/api/settings", {"verify_days": -1})[0], 400)
        self.assertEqual(self.call("PUT", "/api/settings", {"notify_windows": False})[0], 200)
        st, state = self.call("GET", "/api/state")
        self.assertEqual(state["reminders"]["verify_days"], 30)

    def test_notify_test_needs_a_channel(self):
        self.call("PUT", "/api/settings", {"notify_windows": False})
        st, r = self.call("POST", "/api/notify/test")
        self.assertEqual(st, 400)

    def test_series_commands_and_compression_roundtrip(self):
        st, s = self.call("POST", "/api/series", {"name": "GEO", "sources": [self.src], "before_cmd": "echo a",
                                                  "after_cmd": "echo b", "compression": "off"})
        self.assertEqual((st, s["before_cmd"], s["after_cmd"], s["compression"]), (200, "echo a", "echo b", "off"))
        st, s = self.call("PUT", "/api/series/GEO", {"compression": ""})
        self.assertEqual(s["compression"], "")
        self.assertEqual(self.call("PUT", "/api/series/GEO", {"compression": "maybe"})[0], 400)

    def test_deleted_files_in_files_tree_and_plan(self):
        self.call("POST", "/api/series", {"name": "GEO", "sources": [self.src]})
        self.run_job("init", {"series": "GEO"})
        self.run_job("write", {"series": "GEO"})
        os.remove(os.path.join(self.src, "b.gpkg"))
        j = self.run_job("plan", {"series": "GEO"})
        self.assertEqual(j["result"]["gone"], 1)
        self.assertIsNone(j["result"]["compress"])                                   # писать нечего: оценивать нечего
        with open(os.path.join(self.src, "new.txt"), "wb") as f:
            f.write(b"text text text " * 5000)
        j2 = self.run_job("plan", {"series": "GEO"})
        self.assertGreater(j2["result"]["compress"]["ratio"], 2)
        j3 = self.run_job("plan", {"series": "GEO", "estimate": False})
        self.assertIsNone(j3["result"]["compress"])
        st, f = self.call("GET", "/api/files?gone=1")
        self.assertEqual([x["path"].endswith("b.gpkg") and bool(x["gone"]) for x in f["files"]], [True])
        st, f = self.call("GET", "/api/files")
        self.assertEqual(sorted(bool(x["gone"]) for x in f["files"]), [False, True])
        st, t = self.call("GET", "/api/tree")
        self.assertEqual(t["tapes"][0]["gone_n"], 1)
        st, kids = self.call("GET", "/api/tree?tape=SRV1")
        self.assertEqual(kids["items"][0]["gone_n"], 1)
        st, kids = self.call("GET", "/api/tree?tape=SRV1&path=src")
        gone = {i["name"]: i["gone"] for i in kids["items"]}
        self.assertTrue(gone["b.gpkg"] and not gone["a.tif"])
        st, ser = self.call("GET", "/api/series")
        self.assertEqual(ser["series"][0]["gone"], 1)

    def test_readprofile_job_returns_steps_and_progress(self):
        many = os.path.join(self.d, "many")
        os.makedirs(many)
        for i in range(400):
            with open(os.path.join(many, "f%03d.bin" % i), "wb") as f:
                f.write(os.urandom(1500))
        self.call("POST", "/api/series", {"name": "MANY", "sources": [many]})
        j = self.run_job("readprofile", {"series": "MANY", "seconds": 0.3, "max_threads": 4})
        r = j["result"]
        self.assertEqual((r["series"], r["files_listed"]), ("MANY", 400))
        self.assertTrue(r["steps"] and r["recommended"] in [x["threads"] for x in r["steps"]])
        self.assertTrue(j["progress"].get("rp_done"))                                 # этапы видны и в ходе задания
        self.assertEqual(self.call("POST", "/api/jobs", {"type": "readprofile", "params": {"series": "NOPE"}})[0], 200)

    def test_restore_test_job_and_tape_info(self):
        self.call("POST", "/api/series", {"name": "GEO", "sources": [self.src]})
        self.run_job("init", {"series": "GEO"})
        self.run_job("write", {"series": "GEO"})
        self.run_job("restore_test", {"files": 2})
        st, t = self.call("GET", "/api/tapes/SRV1")
        self.assertEqual((t["last_restore_test"]["ok"], t["passes"] >= 2), (True, True))
        st, lst = self.call("GET", "/api/tapes")
        self.assertTrue(lst["tapes"][0]["last_restore_test"]["ok"])

if __name__ == "__main__":
    unittest.main()

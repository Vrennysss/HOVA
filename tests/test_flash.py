# -*- coding: utf-8 -*-
"""Мастер копий каталога на флешки A/B: привязка, прогон, проверки, ротация, отказ при повреждении, тест поверхности."""
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tapebk import flash
from tapebk.catalog import Catalog
from tapebk.flash import FlashManager, FlashError, StaticVolumes, FOLDER, INSTALL_DIR
from tapebk.version import VERSION


def add_archive(path, n=1, serial="SER1"):
    """Положить в каталог кассету и сеанс с файлами, как после архивной записи."""
    c = Catalog(path)
    try:
        c.ensure_default_series()
        if not c.db.execute("SELECT 1 FROM tapes WHERE serial=?", (serial,)).fetchone():
            c.add_tape(serial, "TAPE-001", series="default")
        sid = c.begin_session(serial, 10 * n, 4096)
        files = [{"arcname": "GIS/f%d_%d.tif" % (n, i), "size": 100 + i, "mtime": 1000 + i, "sha256": hashlib.sha256(b"%d%d" % (n, i)).hexdigest(),
                  "offset": 512 * i} for i in range(3)]
        c.finish_session(sid, {"files": files, "bytes": 4096 * 3})
    finally:
        c.close()


class FlashBase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.data = os.path.join(self.d, "data")
        os.makedirs(self.data)
        os.makedirs(os.path.join(self.data, "installer"))
        self.inst = os.path.join(self.data, "installer", "HOVA-Setup-%s.exe" % VERSION)
        with open(self.inst, "wb") as f:
            f.write(os.urandom(150000))
        self.fa, self.fb = os.path.join(self.d, "flashA"), os.path.join(self.d, "flashB")
        os.makedirs(self.fa)
        os.makedirs(self.fb)
        self.cat = os.path.join(self.data, "catalog.sqlite")
        add_archive(self.cat, 1)
        self.cfg = SimpleNamespace(flash_remind=True, flash_keep=3, flash_stale_days=30, flash_csv=True, flash_installer="")
        self.vols = [{"root": self.fa, "label": "KEY-A", "letter": "X", "serial": "AAAA-0001", "model": "Test Flash A"},
                     {"root": self.fb, "label": "KEY-B", "letter": "Y", "serial": "BBBB-0002", "model": "Test Flash B"}]
        self.logs = []
        self.mgr = FlashManager(self.cfg, self.data, self.cat, provider=StaticVolumes(lambda: self.vols), log=lambda l, t: self.logs.append((l, t)))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def bind_both(self):
        self.mgr.bind(self.fa, "A")
        self.mgr.bind(self.fb, "B")

    def wait(self, timeout=60):
        t0 = time.time()
        while self.mgr.running and time.time() - t0 < timeout:
            time.sleep(0.05)
        if self.mgr.thread:
            self.mgr.thread.join(10)
        return self.mgr.view(0)

    def run_wizard(self, **kw):
        self.mgr.start(**kw)
        return self.wait()

    def catalog_files(self, root):
        return sorted(f for f in os.listdir(os.path.join(root, FOLDER)) if f.startswith("catalog-") and f.endswith(".sqlite"))


class BindingTests(FlashBase):
    def test_bind_creates_marker_and_recognises(self):
        self.bind_both()
        st = self.mgr.status()
        self.assertTrue(st["slots"]["A"]["present"] and st["slots"]["B"]["present"])
        mk = flash.read_marker(self.fa)
        self.assertEqual(mk["slot"], "A")
        self.assertEqual({v["kind"] for v in st["volumes"]}, {"known"})
        # остальные файлы на флешке не затронуты
        self.assertEqual(os.listdir(self.fa), [FOLDER])

    def test_same_flash_cannot_take_second_slot(self):
        self.mgr.bind(self.fa, "A")
        with self.assertRaises(FlashError):
            self.mgr.bind(self.fa, "B")

    def test_occupied_slot_needs_confirmation(self):
        self.mgr.bind(self.fa, "A")
        with self.assertRaises(FlashError) as e:
            self.mgr.bind(self.fb, "A")
        self.assertEqual(e.exception.status, 409)
        self.mgr.bind(self.fb, "A", replace=True)
        self.assertEqual(self.mgr.status()["slots"]["A"]["volume"]["root"], self.fb)

    def test_foreign_marker_needs_adopt(self):
        flash.write_marker(self.fa, {"format": flash.MARKER_FORMAT, "guid": "foreign-guid", "slot": "B"})
        st = self.mgr.status()
        self.assertEqual([v["kind"] for v in st["volumes"] if v["root"] == self.fa], ["foreign"])
        with self.assertRaises(FlashError) as e:
            self.mgr.bind(self.fa, "A")
        self.assertEqual(e.exception.status, 409)
        self.mgr.bind(self.fa, "A", adopt=True)
        self.assertEqual(flash.read_marker(self.fa)["guid"], "foreign-guid")

    def test_cloned_flash_is_duplicate(self):
        self.mgr.bind(self.fa, "A")
        shutil.copytree(os.path.join(self.fa, FOLDER), os.path.join(self.fb, FOLDER))
        kinds = {v["root"]: v["kind"] for v in self.mgr.status()["volumes"]}
        self.assertEqual(set(kinds.values()), {"duplicate"})
        with self.assertRaises(FlashError):
            self.mgr.bind(self.fb, "B")

    def test_system_drive_is_never_a_target(self):
        self.vols[0]["system"] = True
        self.assertEqual([v["root"] for v in self.mgr.volumes()], [self.fb])
        with self.assertRaises(FlashError):
            self.mgr.bind(self.fa, "A")

    def test_non_removable_non_usb_is_hidden(self):
        self.vols[0].update(removable=False, bus="SATA")
        self.assertEqual([v["root"] for v in self.mgr.volumes()], [self.fb])

    def test_unbind_keeps_files(self):
        self.bind_both()
        self.mgr.unbind("A")
        self.assertFalse(self.mgr.status()["slots"]["A"]["bound"])
        self.assertTrue(os.path.isdir(os.path.join(self.fa, FOLDER)))

    def test_start_requires_both_present(self):
        self.bind_both()
        self.vols.pop()
        with self.assertRaises(FlashError):
            self.mgr.start()


class RunTests(FlashBase):
    def test_full_run_writes_and_verifies_everything(self):
        self.bind_both()
        run = self.run_wizard()
        self.assertEqual(run["state"], "done", run.get("message") or run["events"][-3:])
        self.assertEqual(run["report"]["overall"], "ok", [s for sl in run["slots"].values() for s in sl["steps"] if s["status"] != "ok"])
        for root in (self.fa, self.fb):
            names = self.catalog_files(root)
            self.assertEqual(len(names), 1)
            copy = os.path.join(root, FOLDER, names[0])
            self.assertEqual(hashlib.sha256(open(copy, "rb").read()).hexdigest(), run["report"]["catalog_sha256"])
            self.assertTrue(flash.sqlite_check(copy)["ok"])
            for f in ("files.csv.gz", "README.txt", "manifest.json", os.path.join(INSTALL_DIR, os.path.basename(self.inst)),
                      os.path.join(INSTALL_DIR, os.path.basename(self.inst) + ".sha256")):
                self.assertTrue(os.path.isfile(os.path.join(root, FOLDER, f)), f)
            self.assertFalse([f for f in os.listdir(os.path.join(root, FOLDER)) if f.endswith(".tmp") or f.startswith(".probe")])
            man = json.load(open(os.path.join(root, FOLDER, "manifest.json"), encoding="utf-8"))
            self.assertEqual({f["kind"] for f in man["files"]}, {"catalog", "csv", "installer"})
            for f in man["files"]:
                p = os.path.join(root, FOLDER, *f["name"].split("/"))
                self.assertEqual(hashlib.sha256(open(p, "rb").read()).hexdigest(), f["sha256"])
        st = self.mgr.status()
        self.assertFalse(st["reminder"]["due"], st["reminder"])
        self.assertEqual(st["slots"]["A"]["status"], "ok")
        self.assertEqual(st["slots"]["A"]["last_rev"], run["report"]["rev"])

    def test_csv_lists_files_with_tape(self):
        self.bind_both()
        self.run_wizard()
        with gzip.open(os.path.join(self.fa, FOLDER, "files.csv.gz"), "rt", encoding="utf-8-sig") as f:
            rows = [l.rstrip("\n").split(";") for l in f]
        self.assertEqual(rows[0][:4], ["path", "size", "mtime", "sha256"])
        self.assertEqual(len(rows) - 1, 3)
        self.assertEqual(rows[1][4], "TAPE-001")

    def test_second_run_without_changes_writes_nothing_new(self):
        self.bind_both()
        self.run_wizard()
        before = self.catalog_files(self.fa)
        run = self.run_wizard()
        self.assertEqual(run["state"], "done")
        self.assertEqual(self.catalog_files(self.fa), before)
        steps = {s["id"]: s for s in run["slots"]["A"]["steps"]}
        self.assertIn("актуальная", steps["catalog"]["detail"])

    def test_change_triggers_reminder_and_new_copy_and_rotation(self):
        self.bind_both()
        self.run_wizard()
        names = []
        for n in range(2, 6):
            add_archive(self.cat, n)
            self.assertTrue(self.mgr.reminder_cached(0)["due"])
            time.sleep(1.1)                                              # имя копии содержит секунды
            run = self.run_wizard()
            self.assertEqual(run["state"], "done")
            names = self.catalog_files(self.fa)
        self.assertEqual(len(names), 3)                                  # flash_keep = 3
        db = sqlite3.connect(self.cat)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM flash_copies WHERE kind='catalog'").fetchone()[0], 6)
        db.close()

    def test_corrupted_copy_is_detected_replaced_and_counted(self):
        self.bind_both()
        self.run_wizard()
        copy = os.path.join(self.fa, FOLDER, self.catalog_files(self.fa)[0])
        with open(copy, "r+b") as f:
            f.seek(2048)
            b = f.read(1)
            f.seek(2048)
            f.write(bytes([b[0] ^ 0xFF]))
        time.sleep(1.1)
        run = self.run_wizard()
        steps = {s["id"]: s for s in run["slots"]["A"]["steps"]}
        self.assertEqual(steps["old"]["status"], "warn")
        self.assertIn("ПОВРЕЖДЕНО", steps["old"]["detail"])
        self.assertEqual(run["slots"]["B"]["verdict"], "ok")
        names = self.catalog_files(self.fa)
        self.assertEqual(len(names), 1)                                  # испорченная удалена, новая записана
        self.assertTrue(flash.sqlite_check(os.path.join(self.fa, FOLDER, names[0]))["ok"])
        self.assertEqual(self.mgr.status()["slots"]["A"]["fails"], 1)

    def test_quick_check_hashes_only_newest_deep_checks_all(self):
        self.bind_both()
        self.run_wizard()
        add_archive(self.cat, 2)
        time.sleep(1.1)
        self.run_wizard()
        oldest = os.path.join(self.fa, FOLDER, self.catalog_files(self.fa)[0])
        with open(oldest, "r+b") as f:
            f.seek(2048)
            b = f.read(1)
            f.seek(2048)
            f.write(bytes([b[0] ^ 0xFF]))
        run = self.run_wizard()                                           # быстрая: старую не читает
        self.assertEqual({s["id"]: s for s in run["slots"]["A"]["steps"]}["old"]["status"], "ok")
        run = self.run_wizard(deep=True)                                  # полная: находит
        self.assertEqual({s["id"]: s for s in run["slots"]["A"]["steps"]}["old"]["status"], "warn")

    def test_damaged_working_catalog_blocks_copying(self):
        self.bind_both()
        self.run_wizard()
        good = self.catalog_files(self.fa)
        real = flash.sqlite_check
        flash.sqlite_check = lambda p: {"ok": False, "text": "database disk image is malformed", "counts": None}
        try:
            run = self.run_wizard()
        finally:
            flash.sqlite_check = real
        self.assertEqual(run["state"], "failed")
        self.assertIn("повреждён", run["message"])
        self.assertEqual(self.catalog_files(self.fa), good)               # хорошие копии на месте

    def test_missing_installer_is_warning_not_failure(self):
        os.remove(self.inst)
        real = flash.find_installer
        flash.find_installer = lambda configured, data_dir: None        # без отката на dist\installer рядом с исходниками
        try:
            self.bind_both()
            run = self.run_wizard()
        finally:
            flash.find_installer = real
        self.assertEqual(run["state"], "done")
        self.assertEqual(run["report"]["overall"], "warn")
        self.assertEqual({s["id"]: s for s in run["slots"]["A"]["steps"]}["installer"]["status"], "warn")

    def test_write_failure_on_one_flash_does_not_touch_the_other(self):
        self.bind_both()
        real = flash.copy_atomic
        calls = []

        def broken(src, dst_dir, name, progress=None, stop=None):
            if dst_dir.startswith(self.fb) and name.startswith("catalog-"):
                calls.append(name)
                raise OSError("устройство не готово")
            return real(src, dst_dir, name, progress, stop)
        flash.copy_atomic = broken
        try:
            run = self.run_wizard()
        finally:
            flash.copy_atomic = real
        self.assertTrue(calls)
        self.assertEqual(run["slots"]["A"]["verdict"], "ok")
        self.assertEqual(run["slots"]["B"]["verdict"], "bad")
        self.assertEqual(run["state"], "failed")
        self.assertEqual(self.catalog_files(self.fb), [])
        self.assertTrue(self.mgr.reminder_cached(0)["due"])

    def test_cancel_removes_temp_files_and_leaves_old_copies(self):
        self.bind_both()
        self.run_wizard()
        add_archive(self.cat, 2)
        before = self.catalog_files(self.fa)
        real = flash.copy_atomic

        def cancelling(src, dst_dir, name, progress=None, stop=None):
            self.mgr.cancel()
            return real(src, dst_dir, name, progress, stop)
        flash.copy_atomic = cancelling
        time.sleep(1.1)
        try:
            run = self.run_wizard()
        finally:
            flash.copy_atomic = real
        self.assertEqual(run["state"], "cancelled")
        self.assertEqual(self.catalog_files(self.fa), before)
        for root in (self.fa, self.fb):
            self.assertFalse([f for f in os.listdir(os.path.join(root, FOLDER)) if f.endswith(".tmp")])

    def test_cannot_start_twice(self):
        self.bind_both()
        real = flash.copy_atomic

        def slow(src, dst_dir, name, progress=None, stop=None):
            time.sleep(0.6)
            return real(src, dst_dir, name, progress, stop)
        flash.copy_atomic = slow
        try:
            self.mgr.start()
            with self.assertRaises(FlashError) as e:
                self.mgr.start()
            self.assertEqual(e.exception.status, 409)
            self.wait()
        finally:
            flash.copy_atomic = real

    def test_progress_events_and_percent(self):
        self.bind_both()
        run = self.run_wizard()
        self.assertEqual(run["percent"], 100.0)
        self.assertTrue(any("Снимок каталога готов" in e["text"] for e in run["events"]))
        part = self.mgr.view(run["next"] - 2)
        self.assertEqual(len(part["events"]), 2)

    def test_history_saved(self):
        self.bind_both()
        self.run_wizard()
        h = self.mgr.history()
        self.assertEqual(len(h), 1)
        self.assertTrue(h[0]["ok"])
        self.assertEqual(h[0]["report"]["overall"], "ok")


class RegistryTests(FlashBase):
    def reg(self):
        c = Catalog(self.cat)
        try:
            return self.mgr.registry(c.db, self.mgr.volumes(c.db))
        finally:
            c.close()

    def test_retire_keeps_drive_files_and_history(self):
        self.bind_both()
        self.run_wizard()
        guid = flash.read_marker(self.fa)["guid"]
        self.mgr.unbind("A", "глючит при записи")
        st = self.mgr.status()
        self.assertFalse(st["slots"]["A"]["bound"])
        row = next(r for r in st["registry"] if r["guid"] == guid)
        self.assertIsNone(row["slot"])
        self.assertEqual(row["status"], "retired")
        self.assertEqual(row["last_slot"], "A")
        self.assertEqual(row["retired_reason"], "глючит при записи")
        self.assertGreaterEqual(row["copies_count"], 3)                 # записи о файлах на ней не потеряны
        d = self.mgr.drive_detail(guid)
        self.assertEqual({e["kind"] for e in d["events"]}, {"bind", "run", "retire"})
        self.assertTrue(os.path.isdir(os.path.join(self.fa, FOLDER)))

    def test_retired_flash_is_recognised_and_can_return(self):
        self.bind_both()
        self.run_wizard()
        guid = flash.read_marker(self.fa)["guid"]
        self.mgr.unbind("A")
        kinds = {v["root"]: v["kind"] for v in self.mgr.status()["volumes"]}
        self.assertEqual(kinds[self.fa], "retired")
        with self.assertRaises(FlashError):
            self.mgr.start()                                             # без ключа A мастер не стартует
        self.mgr.bind(self.fa, "A")
        d = self.mgr.drive_detail(guid)
        self.assertEqual(d["slot"], "A")
        self.assertIsNone(d["retired_at"])
        self.assertIn("возвращена в строй", " ".join(e["text"] for e in d["events"]))
        self.assertEqual(len(self.reg()), 2)                              # не дубль, а та же запись

    def test_replace_retires_the_old_flash(self):
        self.mgr.bind(self.fa, "A")
        old = flash.read_marker(self.fa)["guid"]
        self.mgr.bind(self.fb, "A", replace=True)
        reg = {r["guid"]: r for r in self.reg()}
        self.assertEqual(reg[old]["status"], "retired")
        self.assertIn("заменена", reg[old]["retired_reason"])
        self.assertEqual(self.mgr.status()["slots"]["A"]["volume"]["root"], self.fb)

    def test_notes_location_and_bought_saved(self):
        self.bind_both()
        guid = flash.read_marker(self.fb)["guid"]
        d = self.mgr.update_drive(guid, location="сейф, 2 полка", notes="вторая, для офиса", bought="2026-10-01")
        self.assertEqual((d["location"], d["notes"], d["bought"]), ("сейф, 2 полка", "вторая, для офиса", "2026-10-01"))
        self.assertEqual(self.mgr.update_drive(guid, notes="")["notes"], "")
        self.assertEqual(self.mgr.drive_detail(guid)["location"], "сейф, 2 полка")
        with self.assertRaises(FlashError):
            self.mgr.update_drive("no-such-guid", notes="x")

    def test_runs_leave_speed_trend_and_events(self):
        self.bind_both()
        self.run_wizard()
        add_archive(self.cat, 2)
        time.sleep(1.1)
        self.run_wizard()
        r = next(x for x in self.reg() if x["slot"] == "A")
        self.assertEqual(len(r["trend"]), 2)
        self.assertTrue(all(p["read"] for p in r["trend"]))
        self.assertTrue(r["trend"][0]["write"])                          # при первой записи есть скорость записи
        d = self.mgr.drive_detail(r["guid"])
        self.assertEqual([e["kind"] for e in d["events"]].count("run"), 2)

    def test_delete_only_retired(self):
        self.bind_both()
        self.run_wizard()
        guid = flash.read_marker(self.fa)["guid"]
        with self.assertRaises(FlashError) as e:
            self.mgr.delete_drive(guid)
        self.assertEqual(e.exception.status, 409)
        self.mgr.unbind("A")
        self.mgr.delete_drive(guid)
        self.assertEqual([r["guid"] for r in self.reg()], [flash.read_marker(self.fb)["guid"]])
        c = Catalog(self.cat)
        self.assertEqual(c.db.execute("SELECT COUNT(*) FROM flash_copies WHERE guid=?", (guid,)).fetchone()[0], 0)
        self.assertEqual(c.db.execute("SELECT COUNT(*) FROM flash_events WHERE guid=?", (guid,)).fetchone()[0], 0)
        c.close()

    def test_serials_are_stored(self):
        self.vols[0]["hw_serial"] = "HW-12345"
        self.mgr.bind(self.fa, "A")
        r = self.reg()[0]
        self.assertEqual((r["volume_serial"], r["hw_serial"], r["model"]), ("AAAA-0001", "HW-12345", "Test Flash A"))

    def test_surface_test_is_logged(self):
        self.bind_both()
        self.mgr.start_surface("A", limit_bytes=2 * flash.CHUNK)
        self.wait()
        d = self.mgr.drive_detail(flash.read_marker(self.fa)["guid"])
        self.assertIn("surface", [e["kind"] for e in d["events"]])


class PresenceTests(FlashBase):
    def test_presence_reports_known_and_new(self):
        pr = self.mgr.presence(0)
        self.assertEqual((pr["A"], pr["B"], pr["new"]), (None, None, 2))      # две чистые флешки, ничего не привязано
        self.mgr.bind(self.fa, "A")
        pr = self.mgr.presence(0)
        self.assertEqual(pr["A"]["letter"], "X")
        self.assertEqual(pr["new"], 1)
        self.vols.pop(0)                                                    # флешку вынули
        self.assertIsNone(self.mgr.presence(0)["A"])

    def test_presence_is_cached_briefly(self):
        self.mgr.bind(self.fa, "A")
        self.assertIsNotNone(self.mgr.presence(0)["A"])
        self.vols.pop(0)
        self.assertIsNotNone(self.mgr.presence(60)["A"])                    # из кэша
        self.assertIsNone(self.mgr.presence(0)["A"])


class ReminderTests(FlashBase):
    def test_no_reminder_for_empty_archive(self):
        os.remove(self.cat)
        self.assertFalse(self.mgr.reminder_cached(0)["due"])

    def test_unbound_flashes_remind_softly(self):
        r = self.mgr.reminder_cached(0)
        self.assertTrue(r["due"])
        self.assertEqual(r["level"], "info")

    def test_never_copied_is_warning_and_can_be_disabled(self):
        self.bind_both()
        self.assertEqual(self.mgr.reminder_cached(0)["level"], "warn")
        self.cfg.flash_remind = False
        self.assertFalse(self.mgr.reminder_cached(0)["due"])

    def test_stale_flash_is_reminded(self):
        self.bind_both()
        self.run_wizard()
        db = sqlite3.connect(self.cat)
        db.execute("UPDATE flash_drives SET last_ok='2020-01-01T00:00:00' WHERE slot='A'")
        db.commit()
        db.close()
        r = self.mgr.reminder_cached(0)
        self.assertTrue(r["due"])
        self.assertIn("не проверяли", r["reasons"][0]["text"])

    def test_rev_ignores_pass_counters(self):
        db = sqlite3.connect(self.cat)
        db.row_factory = sqlite3.Row
        a = flash.catalog_rev(db)
        db.execute("UPDATE tapes SET passes=passes+5")
        db.commit()
        self.assertEqual(flash.catalog_rev(db), a)
        db.close()
        add_archive(self.cat, 9)
        db = sqlite3.connect(self.cat)
        self.assertNotEqual(flash.catalog_rev(db), a)
        db.close()


class HelperTests(FlashBase):
    def test_uncached_read_matches_normal(self):
        p = os.path.join(self.d, "blob.bin")
        data = os.urandom(5 * 1024 * 1024 + 123)
        open(p, "wb").write(data)
        self.assertEqual(b"".join(flash.read_uncached(p)), data)
        self.assertEqual(flash.hash_file(p)[0], hashlib.sha256(data).hexdigest())

    def test_sqlite_check_rejects_garbage(self):
        p = os.path.join(self.d, "bad.sqlite")
        open(p, "wb").write(os.urandom(8192))
        self.assertFalse(flash.sqlite_check(p)["ok"])
        self.assertTrue(flash.sqlite_check(self.cat)["ok"])

    def test_find_installer_picks_newest(self):
        # 0.20.0 новее 0.9.5 по числам (по строкам было бы наоборот) и новее текущей версии программы
        for v in ("0.1.0", "0.20.0", "0.9.5"):
            open(os.path.join(self.data, "installer", "HOVA-Setup-%s.exe" % v), "wb").write(b"x")
        self.assertTrue(flash.find_installer("", self.data).endswith("HOVA-Setup-0.20.0.exe"))
        os.remove(self.inst)
        self.assertTrue(flash.find_installer("", self.data).endswith("HOVA-Setup-0.20.0.exe"))

    def test_atomic_copy_removes_tmp_on_cancel(self):
        import threading
        src = os.path.join(self.d, "src.bin")
        open(src, "wb").write(os.urandom(9 * 1024 * 1024))
        ev = threading.Event()
        ev.set()
        with self.assertRaises(flash.Cancelled):
            flash.copy_atomic(src, self.d, "dst.bin", stop=ev)
        self.assertEqual([f for f in os.listdir(self.d) if f.startswith("dst")], [])

    def test_surface_test_clean_and_detects_wraparound(self):
        import threading
        folder = os.path.join(self.d, "surf")
        os.makedirs(folder)
        ev = threading.Event()
        ph = []
        res = flash.surface_test(folder, 3 * flash.CHUNK, ev, lambda *a: ph.append(a[0]))
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["bytes"], 3 * flash.CHUNK)
        self.assertIn("write", ph)
        self.assertIn("read", ph)
        self.assertEqual(os.listdir(folder), [])
        real = flash.read_uncached

        def fake_read(path, chunk=flash.CHUNK, stop=None):          # «заворот» адресов: второй блок содержит данные первого
            for i, b in enumerate(real(path, chunk, stop)):
                yield b if i != 1 else next(real(path, chunk, stop))
        flash.read_uncached = fake_read
        try:
            res = flash.surface_test(folder, 3 * flash.CHUNK, ev, lambda *a: None)
        finally:
            flash.read_uncached = real
        self.assertEqual(res["errors"], [flash.CHUNK])
        self.assertEqual(os.listdir(folder), [])

    def test_surface_run_via_manager(self):
        self.bind_both()
        self.mgr.start_surface("A", limit_bytes=2 * flash.CHUNK)
        run = self.wait()
        self.assertEqual(run["state"], "done", run.get("message"))
        self.assertEqual(run["slots"]["A"]["verdict"], "ok")
        self.assertFalse(os.path.exists(os.path.join(self.fa, FOLDER, ".hova-surface")))
        self.assertIsNotNone(self.mgr.status()["slots"]["A"]["last_surface"])


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
"""Удалённые в источнике файлы, команды до/после записи, аппаратное сжатие, проверка восстановлением, миграция схемы."""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tapebk.cli import main
from tapebk.catalog import Catalog, SCHEMA_VERSION
from tapebk.device import TapeError


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.src = os.path.join(self.d, "geo")
        os.makedirs(self.src)
        for n in ("a.tif", "b.gpkg", "c.txt"):
            self.put(os.path.join(self.src, n), os.urandom(5000))
        self.cat = os.path.join(self.d, "c.sqlite")

    def tearDown(self):
        shutil.rmtree(self.d)

    @staticmethod
    def put(p, data):
        with open(p, "wb") as f:
            f.write(data)

    def run_cli(self, *args, tape=True):
        a = list(args) + ["--catalog", self.cat, "--block-size", "4096", "--yes"]
        if tape:
            a += ["--emulator", os.path.join(self.d, "t.tape"), "--emu-serial", "EMU1"]
        return main(a)

    def with_cat(self, fn):
        c = Catalog(self.cat)
        try:
            return fn(c)
        finally:
            c.close()

    def start(self, *extra):
        self.assertEqual(self.run_cli("series", "add", "GEO", "--source", self.src, *extra, tape=False), 0)
        self.assertEqual(self.run_cli("init", "--series", "GEO"), 0)
        self.assertEqual(self.run_cli("write", "--series", "GEO"), 0)


class DeletedFiles(Base):
    def test_deleted_marked_and_cleared_when_back(self):
        self.start()
        self.assertEqual(self.with_cat(lambda c: c.gone_names("GEO")), {})
        os.remove(os.path.join(self.src, "b.gpkg"))
        self.assertEqual(self.run_cli("plan", "--series", "GEO"), 0)
        self.assertEqual(list(self.with_cat(lambda c: c.gone_names("GEO"))), ["geo/b.gpkg"])
        self.put(os.path.join(self.src, "b.gpkg"), b"back again")             # файл вернулся
        self.assertEqual(self.run_cli("write", "--series", "GEO"), 0)
        self.assertEqual(self.with_cat(lambda c: c.gone_names("GEO")), {})

    def test_unavailable_source_marks_nothing(self):
        self.start()
        moved = self.src + "-offline"
        os.rename(self.src, moved)                                              # источник пропал целиком (диск не подключён)
        self.assertEqual(self.run_cli("plan", "--series", "GEO"), 0)
        self.assertEqual(self.with_cat(lambda c: c.gone_names("GEO")), {})

    def test_empty_mounted_source_is_suspicious(self):
        for i in range(25):
            self.put(os.path.join(self.src, "f%02d.bin" % i), os.urandom(500))
        self.start()
        for n in os.listdir(self.src):                                          # папка есть, но пуста (например, не примонтирован NAS)
            os.remove(os.path.join(self.src, n))
        self.assertEqual(self.run_cli("plan", "--series", "GEO"), 0)
        self.assertEqual(self.with_cat(lambda c: c.gone_names("GEO")), {})


class Hooks(Base):
    def test_before_after_commands(self):
        marker = os.path.join(self.d, "marker.txt")
        before = '"%s" -c "open(r\'%s\', \'w\').write(\'before\')"' % (sys.executable, marker)
        after = '"%s" -c "import os; open(r\'%s\', \'a\').write(\'+after \' + os.environ[\'HOVA_SERIES\'] + os.environ[\'HOVA_RESULT\'])"' % (sys.executable, marker)
        self.start("--before", before, "--after", after)
        with open(marker) as f:
            self.assertEqual(f.read(), "before+after GEOok")

    def test_failing_before_command_stops_write(self):
        fail = '"%s" -c "import sys; sys.exit(3)"' % sys.executable
        self.assertEqual(self.run_cli("series", "add", "GEO", "--source", self.src, "--before", fail, tape=False), 0)
        self.assertEqual(self.run_cli("init", "--series", "GEO"), 0)
        self.assertEqual(self.run_cli("write", "--series", "GEO"), 1)
        self.assertEqual(self.with_cat(lambda c: c.db.execute("SELECT COUNT(*) FROM files").fetchone()[0]), 0)
        self.assertEqual(self.run_cli("write", "--series", "GEO", "--no-hooks"), 0)         # с --no-hooks пишет
        self.assertEqual(self.with_cat(lambda c: c.db.execute("SELECT COUNT(*) FROM files").fetchone()[0]), 3)


class RestoreTest(Base):
    def test_restore_test_records_result_and_cleans_up(self):
        self.start()
        tmp_before = set(os.listdir(tempfile.gettempdir()))
        self.assertEqual(self.run_cli("restore-test", "--files", "2"), 0)
        row = self.with_cat(lambda c: c.last_restore_test("EMU1"))
        self.assertEqual((row["ok"], row["files"] > 0), (1, True))
        self.assertFalse([n for n in set(os.listdir(tempfile.gettempdir())) - tmp_before if n.startswith("hova-restore-test-")])

    def test_restore_test_fails_on_corruption(self):
        self.start()
        c = Catalog(self.cat)
        c.db.execute("UPDATE files SET sha256='00'*1")                           # каталог не совпадает с лентой
        c.db.commit()
        c.close()
        self.assertEqual(self.run_cli("restore-test", "--files", "1"), 1)
        row = self.with_cat(lambda c: c.last_restore_test("EMU1"))
        self.assertEqual(row["ok"], 0)


class Compression(unittest.TestCase):
    def make(self, page):
        from tapebk import spti
        t = spti.SptiTape.__new__(spti.SptiTape)
        t.sent = []
        state = {"page": bytearray(page)}

        def fake(cdb, data=None, direction=None, data_len=0, timeout=0):
            if cdb[0] == 0x1A:
                return 0, bytes([len(state["page"]) + 3, 0, 0x10, 0]) + bytes(state["page"]), None, 0
            if cdb[0] == 0x15:
                t.sent.append(bytes(data))
                state["page"] = bytearray(data[4:])
                return 0, b"", None, 0
            raise AssertionError(cdb)
        t._scsi = fake
        return t

    def page(self, dce):
        return [0x0F, 0x0E, 0x80 if dce else 0x00, 0x80] + [0] * 12

    def test_turn_off_and_on(self):
        t = self.make(self.page(True))
        self.assertIs(t.compression_state(), True)
        self.assertIs(t.set_compression(False), False)
        sent = t.sent[-1]
        self.assertEqual((sent[:4], sent[4], sent[6] & 0x80), (bytes([0, 0, 0x10, 0]), 0x0F, 0))
        self.assertIs(t.set_compression(True), True)
        self.assertEqual(t.sent[-1][6] & 0x80, 0x80)

    def test_missing_page_raises(self):
        t = self.make([0x01, 0x0A] + [0] * 10)
        self.assertIsNone(t.compression_state())
        with self.assertRaises(TapeError):
            t.set_compression(True)

    def test_series_setting_is_stored(self):
        d = tempfile.mkdtemp()
        try:
            c = Catalog(os.path.join(d, "c.sqlite"))
            c.add_series("X", compression="off", before_cmd="a", after_cmd="b")
            s = c.get_series("X")
            self.assertEqual((s["compression"], s["before_cmd"], s["after_cmd"]), ("off", "a", "b"))
            with self.assertRaises(ValueError):
                c.update_series("X", compression="maybe")
            c.close()
        finally:
            shutil.rmtree(d)


class CompressionEstimate(unittest.TestCase):
    def test_estimate_by_extension(self):
        from tapebk.cli import estimate_compression, compression_verdict
        d = tempfile.mkdtemp()
        try:
            items = []
            for i in range(4):
                p = os.path.join(d, "t%d.txt" % i)
                with open(p, "wb") as f:
                    f.write(b"hello tape archive line %d. " % i * 20000)             # хорошо сжимается
                items.append(("src/t%d.txt" % i, p, os.path.getsize(p)))
                q = os.path.join(d, "r%d.jpg" % i)
                with open(q, "wb") as f:
                    f.write(os.urandom(300000))                                       # не сжимается
                items.append(("src/r%d.jpg" % i, q, 300000))
            est = estimate_compression(items)
            rows = {r["ext"]: r for r in est["by_ext"]}
            self.assertGreater(rows[".txt"]["ratio"], 5)
            self.assertLess(rows[".jpg"]["ratio"], 1.05)
            self.assertTrue(1.1 < est["ratio"] < rows[".txt"]["ratio"])
            self.assertEqual(est["bytes"], sum(t[2] for t in items))
            self.assertEqual(compression_verdict(1.01), "почти не сжимаются")
            self.assertEqual(compression_verdict(3.0), "хорошо сжимаются")
            self.assertIsNone(estimate_compression([]))
        finally:
            shutil.rmtree(d)

    def test_unsampled_extension_uses_average_and_budget_stops(self):
        from tapebk.cli import estimate_compression
        d = tempfile.mkdtemp()
        try:
            a = os.path.join(d, "a.txt")
            with open(a, "wb") as f:
                f.write(b"abc" * 100000)
            ghost = ("x/ghost.bin", os.path.join(d, "missing.bin"), 5000)         # файл не читается: пропускается
            est = estimate_compression([("x/a.txt", a, 300000), ghost], budget_bytes=1)
            self.assertTrue(est["partial"] or est["sampled_files"] >= 1)
            self.assertTrue(any(r["ext"] == ".bin" and not r["sampled"] for r in est["by_ext"]))
        finally:
            shutil.rmtree(d)


class ReadProfile(unittest.TestCase):
    def make_files(self, d, n, size=2000):
        for i in range(n):
            sub = os.path.join(d, "s%d" % (i % 5))
            os.makedirs(sub, exist_ok=True)
            with open(os.path.join(sub, "f%04d.bin" % i), "wb") as f:
                f.write(os.urandom(size))

    def test_profile_steps_recommendation_and_fresh_files(self):
        from tapebk.cli import read_profile
        d = tempfile.mkdtemp()
        try:
            self.make_files(d, 600)
            r = read_profile([d], ["*.tmp"], seconds=0.4, max_threads=8)
            self.assertEqual(r["files_listed"], 600)
            self.assertGreaterEqual(len(r["steps"]), 1)
            self.assertEqual([s["threads"] for s in r["steps"]][:3], [1, 2, 4][:len(r["steps"])])
            self.assertIn(r["recommended"], [s["threads"] for s in r["steps"]])
            self.assertEqual(r["steps"][0]["speedup"], 1.0)
            used = sum(s["files"] for s in r["steps"])
            self.assertLessEqual(used, 600)                                   # каждый этап читает новые файлы: повторов нет
            self.assertTrue(r["verdict"] and r["stopped"])
        finally:
            shutil.rmtree(d)

    def test_too_few_files_and_excludes_and_big_files_ignored(self):
        from tapebk.cli import read_profile, list_small_files
        d = tempfile.mkdtemp()
        try:
            self.make_files(d, 10)
            r = read_profile([d], [], seconds=0.2)
            self.assertEqual((r["steps"], r["recommended"], r["stopped"]), ([], None, "мало мелких файлов"))
            self.make_files(os.path.join(d, "skip"), 30)
            with open(os.path.join(d, "huge.bin"), "wb") as f:
                f.write(b"x" * (5 * 1024 * 1024))                              # крупный файл в замер не берётся
            files, partial = list_small_files([d], ["*/skip/*"])
            self.assertEqual((len(files), partial), (10, False))
            self.assertTrue(all("skip" not in p and "huge" not in p for p, _ in files))
        finally:
            shutil.rmtree(d)


class Migration(unittest.TestCase):
    def test_v3_catalog_is_migrated_with_backup(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "c.sqlite")
            db = sqlite3.connect(p)
            db.executescript("""CREATE TABLE tapes(serial TEXT PRIMARY KEY, label TEXT, initialized_at TEXT, passes INTEGER DEFAULT 0,
                bytes_written INTEGER DEFAULT 0, errors INTEGER DEFAULT 0, capacity_bytes INTEGER, notes TEXT, series TEXT);
                CREATE TABLE series(name TEXT PRIMARY KEY, prefix TEXT NOT NULL, description TEXT DEFAULT '', sources TEXT DEFAULT '[]',
                excludes TEXT DEFAULT '[]', session_gb REAL DEFAULT 100, verify INTEGER DEFAULT 1, created_at TEXT, vss INTEGER DEFAULT 0);
                INSERT INTO series(name,prefix) VALUES('OLD','OLD');
                PRAGMA user_version=3;""")
            db.commit()
            db.close()
            c = Catalog(p)
            s = c.get_series("OLD")
            self.assertEqual((s["before_cmd"], s["after_cmd"], s["compression"]), ("", "", ""))
            self.assertEqual(c.db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            c.close()
            self.assertTrue([n for n in os.listdir(d) if ".bak-v3-" in n])
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tapebk.cli import main, arcname, catalog_name, source_labels


def cname(root, path):
    return catalog_name(path, root, source_labels([root])[0])
from tapebk.catalog import Catalog


class SeriesFlow(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.geo = os.path.join(self.d, "geo")
        self.docs = os.path.join(self.d, "docs")
        for p in (self.geo, self.docs):
            os.makedirs(p)
        self.put(os.path.join(self.geo, "a.tif"), os.urandom(40000))
        self.put(os.path.join(self.geo, "b.gpkg"), os.urandom(20000))
        self.put(os.path.join(self.docs, "plan.pdf"), os.urandom(10000))
        self.cat = os.path.join(self.d, "c.sqlite")

    def tearDown(self):
        shutil.rmtree(self.d)

    @staticmethod
    def put(p, data):
        with open(p, "wb") as f:
            f.write(data)

    def run_cli(self, *args, tape=None, serial="EMU1"):
        a = list(args) + ["--catalog", self.cat, "--block-size", "4096", "--yes"]
        if tape:
            a += ["--emulator", os.path.join(self.d, tape), "--emu-serial", serial]
        return main(a)

    def q(self, sql, *args):
        c = Catalog(self.cat)
        try:
            return c.db.execute(sql, args).fetchone()[0]
        finally:
            c.close()

    def make_series(self):
        self.assertEqual(self.run_cli("series", "add", "GEO", "--source", self.geo, "--exclude", "*.tmp"), 0)
        self.assertEqual(self.run_cli("series", "add", "DOCS", "--source", self.docs, "--session-gb", "50"), 0)

    def test_independent_series_and_auto_labels(self):
        self.make_series()
        self.assertEqual(self.run_cli("init", "--series", "GEO", tape="g1.tape", serial="G1"), 0)
        self.assertEqual(self.run_cli("init", "--series", "DOCS", tape="d1.tape", serial="D1"), 0)
        self.assertEqual(self.run_cli("init", "--series", "GEO", tape="g2.tape", serial="G2"), 0)
        self.assertEqual(self.q("SELECT label FROM tapes WHERE serial='G1'"), "GEO-001")
        self.assertEqual(self.q("SELECT label FROM tapes WHERE serial='G2'"), "GEO-002")
        self.assertEqual(self.q("SELECT label FROM tapes WHERE serial='D1'"), "DOCS-001")

        # источники берутся из серии, пути в команде не нужны
        self.assertEqual(self.run_cli("write", "--series", "GEO", tape="g1.tape", serial="G1"), 0)
        self.assertEqual(self.run_cli("write", "--series", "DOCS", tape="d1.tape", serial="D1"), 0)
        self.assertEqual(self.q("SELECT COUNT(*) FROM files f JOIN sessions s ON s.id=f.session_id "
                                "JOIN tapes t ON t.serial=s.tape_serial WHERE t.series='GEO' AND s.kind='data'"), 2)
        self.assertEqual(self.q("SELECT COUNT(*) FROM files f JOIN sessions s ON s.id=f.session_id "
                                "JOIN tapes t ON t.serial=s.tape_serial WHERE t.series='DOCS' AND s.kind='data'"), 1)
        # повторная запись серии ничего не пишет
        self.assertEqual(self.run_cli("write", "--series", "GEO", tape="g1.tape", serial="G1"), 0)
        self.assertEqual(self.q("SELECT COUNT(*) FROM sessions s JOIN tapes t ON t.serial=s.tape_serial "
                                "WHERE t.series='GEO' AND s.kind='data'"), 1)
        self.assertEqual(self.run_cli("report"), 0)
        self.assertEqual(self.run_cli("series", "list"), 0)

    def test_once_series(self):
        """Разовая запись: без источников, пути в команде, дубли пропускаются, одноимённый другой файл получает номер."""
        self.assertEqual(self.run_cli("series", "add", "TV", "--mode", "once"), 0)
        self.assertEqual(self.run_cli("series", "add", "BAD", "--mode", "once", "--vss"), 0)       # vss молча отбрасывается
        c = Catalog(self.cat)
        try:
            self.assertEqual(c.get_series("TV")["mode"], "once")
            self.assertEqual(c.get_series("GEO"), None)
            self.assertFalse(c.get_series("BAD")["vss"])
            with self.assertRaises(ValueError):
                c.update_series("TV", sources=["x"])
            with self.assertRaises(ValueError):
                c.add_series("Z", mode="weird")
        finally:
            c.close()
        self.assertEqual(self.run_cli("init", "--series", "TV", tape="t1.tape", serial="T1"), 0)
        # без путей запись отклоняется
        self.assertEqual(self.run_cli("write", "--series", "TV", tape="t1.tape", serial="T1"), 1)
        show = os.path.join(self.d, "Show")
        os.makedirs(show)
        self.put(os.path.join(show, "e01.mkv"), os.urandom(30000))
        self.put(os.path.join(show, "e02.mkv"), os.urandom(30000))
        film = os.path.join(self.d, "film.mkv")
        self.put(film, os.urandom(20000))
        self.assertEqual(self.run_cli("write", show, film, "--series", "TV", tape="t1.tape", serial="T1"), 0)
        def names():
            c = Catalog(self.cat)
            try:
                return sorted(r[0] for r in c.db.execute("SELECT path FROM files WHERE path NOT LIKE 'LABEL%' AND path NOT LIKE 'README%'"))
            finally:
                c.close()
        self.assertEqual(names(), ["Show/e01.mkv", "Show/e02.mkv", "film.mkv"])
        # повтор тех же файлов ничего не пишет
        sessions = self.q("SELECT COUNT(*) FROM sessions")
        self.assertEqual(self.run_cli("write", show, film, "--series", "TV", tape="t1.tape", serial="T1"), 0)
        self.assertEqual(self.q("SELECT COUNT(*) FROM sessions"), sessions)
        # другой файл с тем же именем не становится версией прежнего
        other = os.path.join(self.d, "other")
        os.makedirs(other)
        self.put(os.path.join(other, "film.mkv"), os.urandom(15000))
        self.assertEqual(self.run_cli("write", os.path.join(other, "film.mkv"), "--series", "TV", tape="t1.tape", serial="T1"), 0)
        self.assertIn("film (2).mkv", names())
        self.assertEqual(self.run_cli("verify", tape="t1.tape", serial="T1"), 0)

    def test_wrong_series_cassette_refused(self):
        self.make_series()
        self.assertEqual(self.run_cli("init", "--series", "GEO", tape="g1.tape", serial="G1"), 0)
        before = self.q("SELECT COUNT(*) FROM sessions")
        self.assertEqual(self.run_cli("write", "--series", "DOCS", tape="g1.tape", serial="G1"), 1)
        self.assertEqual(self.q("SELECT COUNT(*) FROM sessions"), before)

    def test_missing_series_and_unknown_files(self):
        self.assertEqual(self.run_cli("init", "--series", "NOPE", tape="x.tape"), 1)
        self.assertEqual(self.run_cli("series", "add", "BAD NAME"), 1)
        self.make_series()
        self.assertEqual(self.run_cli("series", "add", "GEO"), 1)            # дубль
        self.assertEqual(self.run_cli("series", "add", "EMPTY"), 0)
        self.assertEqual(self.run_cli("plan", "--series", "EMPTY"), 1)       # нет источников

    def test_copy_series_is_independent(self):
        """Вторая серия с теми же источниками пишет все файлы заново: это вторая копия архива."""
        self.make_series()
        self.assertEqual(self.run_cli("series", "add", "GEO-COPY", "--source", self.geo), 0)
        self.run_cli("init", "--series", "GEO", tape="g1.tape", serial="G1")
        self.run_cli("init", "--series", "GEO-COPY", tape="c1.tape", serial="C1")
        self.assertEqual(self.run_cli("write", "--series", "GEO", tape="g1.tape", serial="G1"), 0)
        self.assertEqual(self.run_cli("write", "--series", "GEO-COPY", tape="c1.tape", serial="C1"), 0)
        path = cname(self.geo, os.path.join(self.geo, "a.tif"))
        self.assertEqual(self.q("SELECT COUNT(*) FROM files WHERE path=?", path), 2)
        out = os.path.join(self.d, "out")
        self.assertEqual(self.run_cli("restore", os.path.join(self.geo, "a.tif"), "--series", "GEO-COPY",
                                      "--dest", out, tape="c1.tape", serial="C1"), 0)
        # в серии GEO кассета C1 не подходит для восстановления версии из GEO
        self.assertEqual(self.run_cli("restore", os.path.join(self.geo, "a.tif"), "--series", "GEO",
                                      "--dest", out, tape="c1.tape", serial="C1"), 1)

    def test_override_sources_for_one_run(self):
        self.make_series()
        self.run_cli("init", "--series", "DOCS", tape="d1.tape", serial="D1")
        extra = os.path.join(self.d, "extra")
        os.makedirs(extra)
        self.put(os.path.join(extra, "e.txt"), b"extra")
        self.assertEqual(self.run_cli("write", extra, "--series", "DOCS", tape="d1.tape", serial="D1"), 0)
        self.assertEqual(self.q("SELECT COUNT(*) FROM files WHERE path LIKE '%e.txt'"), 1)
        self.assertEqual(self.q("SELECT COUNT(*) FROM files WHERE path LIKE '%plan.pdf'"), 0)
        s = Catalog(self.cat)
        try:
            self.assertEqual(s.get_series("DOCS")["sources"], [self.docs])      # серия не изменилась
        finally:
            s.close()

    def test_series_options_used(self):
        self.make_series()
        self.put(os.path.join(self.geo, "skip.tmp"), b"x" * 100)               # исключение серии GEO
        self.run_cli("init", "--series", "GEO", tape="g1.tape", serial="G1")
        self.assertEqual(self.run_cli("write", "--series", "GEO", tape="g1.tape", serial="G1"), 0)
        self.assertEqual(self.q("SELECT COUNT(*) FROM files WHERE path LIKE '%skip.tmp'"), 0)
        self.assertEqual(self.run_cli("series", "edit", "GEO", "--clear-excludes", "--no-verify"), 0)
        c = Catalog(self.cat)
        try:
            s = c.get_series("GEO")
            self.assertEqual((s["excludes"], s["verify"]), ([], False))
        finally:
            c.close()
        self.assertEqual(self.run_cli("write", "--series", "GEO", tape="g1.tape", serial="G1"), 0)
        self.assertEqual(self.q("SELECT COUNT(*) FROM files WHERE path LIKE '%skip.tmp'"), 1)
        self.assertEqual(self.q("SELECT COUNT(*) FROM sessions WHERE status='done' AND kind='data'"), 1)   # без проверки

    def test_remove_series_needs_no_tapes(self):
        self.make_series()
        self.run_cli("init", "--series", "GEO", tape="g1.tape", serial="G1")
        self.assertEqual(self.run_cli("series", "remove", "GEO"), 1)
        self.assertEqual(self.run_cli("series", "remove", "DOCS"), 0)

    def test_reinit_moves_cassette_to_other_series(self):
        self.make_series()
        self.run_cli("init", "--series", "GEO", tape="t.tape", serial="T1")
        self.run_cli("write", "--series", "GEO", tape="t.tape", serial="T1")
        self.assertEqual(self.run_cli("init", "--series", "DOCS", tape="t.tape", serial="T1"), 1)    # лента не пуста
        self.assertEqual(self.run_cli("init", "--series", "DOCS", "--force", tape="t.tape", serial="T1"), 0)
        self.assertEqual(self.q("SELECT series FROM tapes WHERE serial='T1'"), "DOCS")
        self.assertEqual(self.q("SELECT COUNT(*) FROM sessions WHERE status='erased'"), 2)           # метка + данные
        self.assertEqual(self.run_cli("write", "--series", "GEO", tape="t.tape", serial="T1"), 1)


class CatalogRecovery(SeriesFlow):
    def test_recover_catalog_from_tape_and_restore_file(self):
        self.make_series()
        self.run_cli("init", "--series", "GEO", tape="g1.tape", serial="G1")
        self.assertEqual(self.run_cli("write", "--series", "GEO", "--session-gb", "0.00004", tape="g1.tape", serial="G1"), 0)
        self.assertEqual(self.run_cli("write", "--series", "GEO", tape="g1.tape", serial="G1"), 0)   # ничего нового: копии не будет
        files_before = self.q("SELECT COUNT(*) FROM files f JOIN sessions s ON s.id=f.session_id WHERE s.kind='data'")
        os.remove(self.cat)                                                         # потеряли каталог
        out = os.path.join(self.d, "rec.sqlite")
        self.assertEqual(self.run_cli("catalog-recover", "--output", out, tape="g1.tape", serial="G1"), 0)
        self.assertEqual(self.run_cli("catalog-recover", "--output", out, tape="g1.tape", serial="G1"), 1)   # файл уже есть
        c = Catalog(out)
        try:
            self.assertEqual(c.db.execute("SELECT COUNT(*) FROM files f JOIN sessions s ON s.id=f.session_id "
                                          "WHERE s.kind='data'").fetchone()[0], files_before)
            self.assertEqual([s["name"] for s in c.list_series() if s["name"] == "GEO"], ["GEO"])
        finally:
            c.close()
        # заменяем рабочий каталог и восстанавливаем файл с ленты
        self.assertEqual(self.run_cli("catalog-recover", "--replace", "--output", os.path.join(self.d, "rec2.sqlite"),
                                      tape="g1.tape", serial="G1"), 0)
        dest = os.path.join(self.d, "back")
        self.assertEqual(self.run_cli("restore", os.path.join(self.geo, "a.tif"), "--dest", dest,
                                      tape="g1.tape", serial="G1"), 0)
        with open(os.path.join(dest, *cname(self.geo, os.path.join(self.geo, "a.tif")).split("/")), "rb") as f, \
                open(os.path.join(self.geo, "a.tif"), "rb") as g:
            self.assertEqual(f.read(), g.read())

    def test_blank_tape_has_no_catalog(self):
        self.assertEqual(self.run_cli("catalog-recover", "--output", os.path.join(self.d, "x.sqlite"),
                                      tape="empty.tape", serial="E1"), 1)

    def test_readme_is_second_member_of_label_session(self):
        self.make_series()
        self.run_cli("init", "--series", "GEO", tape="g1.tape", serial="G1")
        from tapebk.device import FileTape
        from tapebk.container import read_all
        t = FileTape.load(os.path.join(self.d, "g1.tape"))
        names = [n for n, _, _ in read_all(t, 0)]
        self.assertEqual(names, ["LABEL.json", "README.txt"])


class CatalogApi(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.path = os.path.join(self.d, "c.sqlite")

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_migration_from_catalog_without_series(self):
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE tapes (serial TEXT PRIMARY KEY, label TEXT, initialized_at TEXT, "
                   "passes INTEGER DEFAULT 0, bytes_written INTEGER DEFAULT 0, errors INTEGER DEFAULT 0, "
                   "capacity_bytes INTEGER, notes TEXT)")
        db.execute("INSERT INTO tapes(serial,label) VALUES('OLD1','A')")
        db.commit()
        db.close()
        c = Catalog(self.path)
        try:
            self.assertEqual(c.db.execute("SELECT series FROM tapes WHERE serial='OLD1'").fetchone()[0], "default")
            self.assertIsNotNone(c.get_series("default"))
        finally:
            c.close()
        c = Catalog(self.path)                      # повторное открытие ничего не ломает
        c.close()

    def test_series_api(self):
        c = Catalog(self.path)
        try:
            s = c.add_series("GEO", description="гео", sources=["/a"], excludes=["*.tmp"])
            self.assertEqual((s["prefix"], s["sources"], s["verify"], s["session_gb"]), ("GEO", ["/a"], True, 100.0))
            self.assertEqual(c.next_label("GEO"), "GEO-001")
            c.add_tape("S1", "GEO-001", series="GEO")
            self.assertEqual(c.next_label("GEO"), "GEO-002")
            c.update_series("GEO", prefix="G", session_gb=50)
            self.assertEqual(c.next_label("GEO"), "G-002")
            with self.assertRaises(ValueError):
                c.update_series("GEO", color="red")
            with self.assertRaises(ValueError):
                c.add_series("-bad")
            with self.assertRaises(ValueError):
                c.remove_series("GEO")
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tapebk.cli import main, arcname, catalog_name, source_labels


def cname(root, path):
    return catalog_name(path, root, source_labels([root])[0])
from tapebk.catalog import Catalog


class CliFlow(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.src = os.path.join(self.d, "src")
        os.makedirs(os.path.join(self.src, "sub"))
        self.a = os.path.join(self.src, "a.txt")
        self.b = os.path.join(self.src, "sub", "b.bin")
        self.write(self.a, b"hello")
        self.write(self.b, os.urandom(30000))
        self.base = ["--catalog", os.path.join(self.d, "c.sqlite"),
                     "--emulator", os.path.join(self.d, "t.tape"),
                     "--block-size", "4096", "--yes"]

    def tearDown(self):
        shutil.rmtree(self.d)

    @staticmethod
    def write(p, data):
        with open(p, "wb") as f:
            f.write(data)

    def run_cli(self, *args):
        return main(list(args) + self.base)

    def count(self, sql):
        c = Catalog(os.path.join(self.d, "c.sqlite"))
        try:
            return c.db.execute(sql).fetchone()[0]
        finally:
            c.close()

    def test_full_flow(self):
        self.assertEqual(self.run_cli("init", "TAPE-A"), 0)
        self.assertEqual(self.run_cli("write", self.src), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM files WHERE path NOT LIKE 'LABEL%'"), 2)

        # без изменений - ничего не пишется
        self.assertEqual(self.run_cli("write", self.src), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM sessions WHERE kind='data'"), 1)

        # изменили один файл -> новая версия только его
        self.write(self.a, b"hello world")
        os.utime(self.a, (1_900_000_000, 1_900_000_000))
        self.assertEqual(self.run_cli("write", self.src), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM files WHERE path LIKE '%a.txt'"), 2)
        self.assertEqual(self.count("SELECT COUNT(*) FROM files WHERE path LIKE '%b.bin'"), 1)
        self.assertEqual(self.count("SELECT COUNT(*) FROM sessions WHERE status='verified'"), 2)

        self.assertEqual(self.run_cli("verify"), 0)

        out = os.path.join(self.d, "out")
        self.assertEqual(self.run_cli("restore", self.a, "--dest", out), 0)
        with open(os.path.join(out, *cname(self.src, self.a).split("/")), "rb") as f:
            self.assertEqual(f.read(), b"hello world")
        self.assertEqual(self.run_cli("restore", self.a, "--dest", out, "--version", "1"), 0)
        with open(os.path.join(out, *cname(self.src, self.a).split("/")), "rb") as f:
            self.assertEqual(f.read(), b"hello")
        self.assertEqual(self.run_cli("report"), 0)

    def test_refuses_nonempty_and_unregistered(self):
        self.assertEqual(self.run_cli("init", "A"), 0)
        self.assertEqual(self.run_cli("init", "A"), 1)          # лента не пуста
        self.assertEqual(self.run_cli("init", "A", "--force"), 0)
        # другая кассета без метки
        self.assertEqual(main(["write", self.src, "--catalog", os.path.join(self.d, "c.sqlite"),
                               "--emulator", os.path.join(self.d, "new.tape"),
                               "--block-size", "4096", "--yes"]), 1)

    def test_detects_corruption(self):
        self.run_cli("init", "A")
        self.run_cli("write", self.src, "--no-verify")
        from tapebk.device import FileTape
        t = FileTape.load(os.path.join(self.d, "t.tape"))
        for i in range(len(t.items)):               # портим один блок данных
            if isinstance(t.items[i], bytes) and i > 2:
                t.items[i] = bytes(len(t.items[i]))
                break
        t.save(os.path.join(self.d, "t.tape"))
        self.assertEqual(self.run_cli("verify"), 1)

    def test_bench_and_log(self):
        log = os.path.join(self.d, "b.log")
        self.assertEqual(self.run_cli("bench", "--size-mb", "2", "--sizes", "64k,128k", "--force", "--log", log), 0)
        self.assertEqual(self.run_cli("bench", "--size-mb", "2", "--sizes", "64k"), 1)   # без --force
        with open(log, encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("хеш совпал", txt)
        self.assertEqual(txt.count("хеш совпал"), 2)
        self.assertIn("МиБ/с", txt)

    def test_drive_journal_and_cleaning(self):
        from tapebk import device
        stat = {"stats": {"loads": 5, "cleaning_ops": 2, "power_on_hours": 10, "motion_hours": 1, "meters": 5}}
        orig = device.FileTape.drive_status
        try:
            device.FileTape.drive_status = lambda self: dict(orig(self), **stat)
            self.assertEqual(self.run_cli("drive"), 0)
            stat["stats"] = dict(stat["stats"], cleaning_ops=3)
            stat["tapealert"] = [{"flag": 20, "name": "CLEAN NOW"}]
            self.assertEqual(self.run_cli("drive"), 0)
        finally:
            device.FileTape.drive_status = orig
        self.assertEqual(self.count("SELECT COUNT(*) FROM drive_log"), 2)
        self.assertEqual(self.count("SELECT COUNT(*) FROM cleanings"), 1)      # замечена по счётчику
        self.assertEqual(self.run_cli("clean", "--cartridge", "CLN001", "--remaining", "41"), 0)
        self.assertEqual(self.count("SELECT remaining_cycles FROM cleanings ORDER BY id DESC LIMIT 1"), 41)
        self.assertEqual(self.count("SELECT COUNT(*) FROM drive_log WHERE tapealert LIKE '%20%'"), 1)
        self.assertEqual(self.run_cli("report"), 0)

    def _two_tapes(self, extra, serial_args=()):
        """Файлы больше одной эмулируемой кассеты (100 блоков по 4 КиБ, запас идёт в резерв)."""
        for i in range(4):
            self.write(os.path.join(self.src, "big%d.bin" % i), os.urandom(120 * 1024))
        cat = os.path.join(self.d, "c.sqlite")
        t1 = ["--catalog", cat, "--emulator", os.path.join(self.d, "t1.tape"), "--emu-serial", "TAPE1",
              "--block-size", "4096", "--yes"] + extra
        t2 = ["--catalog", cat, "--emulator", os.path.join(self.d, "t2.tape"), "--emu-serial", "TAPE2",
              "--block-size", "4096", "--yes"] + extra
        return t1, t2

    def _check_two_tapes(self, t1, t2):
        self.assertEqual(main(["init", "A"] + t1), 0)
        self.assertEqual(main(["write", self.src, "--session-gb", "0.0002"] + t1), 3)           # кассета кончилась, файлы остались
        self.assertEqual(self.count("SELECT COUNT(*) FROM tapes WHERE notes='full'"), 1)
        self.assertEqual(main(["write", self.src, "--session-gb", "0.0002"] + t1), 1)           # на заполненную писать нельзя
        self.assertEqual(main(["init", "B"] + t2), 0)
        self.assertEqual(main(["write", self.src, "--session-gb", "0.0002"] + t2), 0)           # продолжение: дописался остаток
        self.assertEqual(main(["write", self.src, "--session-gb", "0.0002"] + t2), 0)           # теперь всё записано, ничего нового
        self.assertEqual(self.count("SELECT COUNT(DISTINCT path) FROM files WHERE path LIKE '%big%'"), 4)
        self.assertEqual(self.count("SELECT COUNT(DISTINCT s.tape_serial) FROM files f JOIN sessions s "
                                    "ON s.id=f.session_id WHERE f.path LIKE '%big%'"), 2)
        # восстановление с обеих кассет
        out = os.path.join(self.d, "out")
        for i in range(4):
            pth = os.path.join(self.src, "big%d.bin" % i)
            c = Catalog(os.path.join(self.d, "c.sqlite"))
            v = c.latest(cname(self.src, pth))
            c.close()
            t = t1 if v["tape_serial"] == "TAPE1" else t2
            self.assertEqual(main(["restore", pth, "--dest", out] + t), 0)

    def test_continue_on_second_tape_known_free(self):
        t1, t2 = self._two_tapes(["--emu-capacity-blocks", "120"])
        self._check_two_tapes(t1, t2)

    def test_continue_on_second_tape_early_warning_only(self):
        # остаток неизвестен: узнаём о конце по ранней метке, физический конец чуть дальше
        t1, t2 = self._two_tapes(["--emu-capacity-blocks", "90", "--emu-hard-blocks", "130",
                                  "--emu-hide-free"])
        self._check_two_tapes(t1, t2)

    def test_stop_after_session_then_continue(self):
        """Остановка по запросу: текущий сеанс дописывается, остальное остаётся и допишется следующим запуском."""
        for i in range(3):
            self.write(os.path.join(self.src, "part%d.bin" % i), os.urandom(60000))
        self.run_cli("init", "TAPE-S")
        from tapebk import cli

        def hook(kind, kw):
            if kind == "session_done":
                cli.STOP.set()

        cli.HOOK = hook
        try:
            self.assertEqual(self.run_cli("write", self.src, "--session-gb", "0.00007"), 0)
        finally:
            cli.HOOK = None
            cli.STOP.clear()
        sessions = self.count("SELECT COUNT(*) FROM sessions WHERE kind='data'")
        self.assertEqual(sessions, 1)                                   # остановились после первого сеанса
        self.assertEqual(self.count("SELECT COUNT(*) FROM files WHERE path LIKE '%part%'") < 3, True)
        self.assertEqual(self.run_cli("write", self.src, "--session-gb", "0.00007"), 0)   # продолжение
        self.assertEqual(self.count("SELECT COUNT(DISTINCT path) FROM files WHERE path LIKE '%part%'"), 3)

    def test_take_first_fit_skips_file_that_does_not_fit_tape(self):
        from tapebk.cli import take
        items = [("a", "a", 50), ("b", "b", 900), ("c", "c", 40), ("d", "d", 30)]
        part, rest = take(items, 10 ** 9, 100)
        self.assertEqual([x[0] for x in part], ["a", "c"])            # b не влезает, c помещается после него
        self.assertEqual([x[0] for x in rest], ["b", "d"])
        part, rest = take(items, 60, None)                            # граница сеанса: хвост целиком остаётся
        self.assertEqual(([x[0] for x in part], [x[0] for x in rest]), (["a"], ["b", "c", "d"]))
        self.assertEqual(take([("x", "x", 500)], 10 ** 9, 100), ([], [("x", "x", 500)]))

    def test_limit_gb_simulates_full_cassette_and_continuation(self):
        for i in range(4):
            self.write(os.path.join(self.src, "big%d.bin" % i), os.urandom(120 * 1024))
        cat = os.path.join(self.d, "c.sqlite")

        def args(tape, serial):
            return ["--catalog", cat, "--emulator", os.path.join(self.d, tape), "--emu-serial", serial,
                    "--block-size", "4096", "--yes", "--limit-gb", "0.0004"]      # ~420 КБ

        self.assertEqual(main(["init", "L1"] + args("l1.tape", "LIM1")), 0)
        self.assertEqual(main(["write", self.src, "--session-gb", "0.0002"] + args("l1.tape", "LIM1")), 3)
        self.assertEqual(self.count("SELECT COUNT(*) FROM tapes WHERE notes='full'"), 1)
        self.assertEqual(main(["init", "L2"] + args("l2.tape", "LIM2")), 0)
        self.assertEqual(main(["write", self.src, "--session-gb", "0.0002"] + args("l2.tape", "LIM2")), 0)
        self.assertEqual(self.count("SELECT COUNT(DISTINCT path) FROM files WHERE path LIKE '%big%'"), 4)

    def test_scan_progress_events(self):
        from tapebk import cli
        from tapebk.cli import build_plan
        for i in range(30):
            self.write(os.path.join(self.src, "sub", "f%02d.bin" % i), b"x" * 10)
        ev = []
        cli.HOOK = lambda kind, kw: ev.append((kind, kw))
        cat = Catalog(os.path.join(self.d, "c.sqlite"))
        try:
            todo, _, _ = build_plan([self.src], [], cat, "default")
        finally:
            cli.HOOK = None
            cat.close()
        scans = [kw for k, kw in ev if k == "scan"]
        self.assertTrue(scans and scans[-1].get("final"))
        self.assertEqual((scans[-1]["files"], scans[-1]["todo"]), (len(todo), len(todo)))
        self.assertEqual(scans[-1]["bytes"], sum(s for _, _, s in todo))

    def test_exclude_masks_and_folders(self):
        for rel in ("node_modules/x/lib.js", ".git/config", "keep/ok.txt", "keep/Thumbs.db", "keep/~$doc.docx", "keep/a.tmp"):
            full = os.path.join(self.src, *rel.split("/"))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            self.write(full, b"x")
        from tapebk.cli import build_plan, resolve_series  # noqa
        cat = Catalog(os.path.join(self.d, "c.sqlite"))
        try:
            masks = ["*/node_modules/*", "*/.git/*", "Thumbs.db", "~$*", "*.tmp"]
            todo, _, _ = build_plan([self.src], masks, cat, "default")
            names = sorted(n for n, _, _ in todo)
            self.assertEqual(names, ["src/a.txt", "src/keep/ok.txt", "src/sub/b.bin"])
            todo, _, _ = build_plan([self.src], [], cat, "default")
            self.assertEqual(len(todo), 8)
        finally:
            cat.close()

    def test_source_folder_is_root(self):
        self.assertEqual(cname(self.src, self.a), "src/a.txt")
        self.assertEqual(cname(self.src, self.b), "src/sub/b.bin")
        self.assertEqual(source_labels([self.src, os.path.join(self.d, "x", "src"), self.a]), ["src", "src-2", "a.txt"])
        if os.name == "nt":
            self.assertEqual(source_labels(["D:\\"]), ["D"])

    def test_arcname(self):
        self.assertEqual(arcname(r"\\nas\share\f.txt"), "nas/share/f.txt")
        self.assertEqual(arcname(r"D:\data\x.txt").replace("//", "/"), "D/data/x.txt") if os.name == "nt" else None


if __name__ == "__main__":
    unittest.main()

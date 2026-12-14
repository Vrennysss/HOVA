# -*- coding: utf-8 -*-
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tapebk import vss
from tapebk.cli import main
from tapebk.catalog import Catalog


@unittest.skipUnless(os.name == "nt", "теневые копии бывают только в Windows")
class VssTests(unittest.TestCase):
    def test_shadowset_maps_paths_and_deletes(self):
        calls = []

        def runner(script):
            calls.append(script)
            return "{ABC}|\\\\?\\GLOBALROOT\\Device\\HarddiskVolumeShadowCopy7" if "Create" in script else ""

        with vss.ShadowSet(runner) as sh:
            sh.add_path(r"C:\Data\x")
            sh.add_path(r"C:\Other")                        # тот же том: вторая копия не создаётся
            self.assertEqual(sh.map(r"C:\Data\x\a.txt"), r"\\?\GLOBALROOT\Device\HarddiskVolumeShadowCopy7\Data\x\a.txt")
            self.assertEqual(sh.map(r"D:\q"), r"D:\q")        # для другого тома копии нет: путь прежний
            with self.assertRaises(vss.VssError):
                sh.add_path(r"\\nas\share\f")                # сетевые пути не поддерживаются
        self.assertEqual(sum("Create" in c for c in calls), 1)
        self.assertTrue(any("Delete" in c for c in calls))

    def test_write_with_vss_series_reads_files_and_cleans_up(self):
        d = tempfile.mkdtemp()
        try:
            src = os.path.join(d, "src")
            os.makedirs(src)
            with open(os.path.join(src, "a.bin"), "wb") as f:
                f.write(os.urandom(30000))
            drive = os.path.splitdrive(os.path.abspath(d))[0]
            calls = []

            def fake_ps(script, timeout=180):
                calls.append(script)
                return "{ID1}|" + drive if "Create" in script else ""      # «теневая копия» совпадает с диском

            orig, vss._ps = vss._ps, fake_ps
            try:
                base = ["--catalog", os.path.join(d, "c.sqlite"), "--emulator", os.path.join(d, "t.tape"),
                        "--block-size", "4096", "--yes"]
                self.assertEqual(main(["series", "add", "V", "--source", src, "--vss"] + base), 0)
                self.assertEqual(main(["init", "--series", "V"] + base), 0)
                self.assertEqual(main(["write", "--series", "V"] + base), 0)
            finally:
                vss._ps = orig
            c = Catalog(os.path.join(d, "c.sqlite"))
            try:
                self.assertTrue(c.get_series("V")["vss"])
                self.assertEqual(c.db.execute("SELECT COUNT(*) FROM files WHERE path LIKE '%a.bin'").fetchone()[0], 1)
            finally:
                c.close()
            self.assertEqual(sum("Create" in x for x in calls), 1)
            self.assertTrue(any("Delete" in x for x in calls))             # копия удалена после записи
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_vss_failure_falls_back_to_direct_read(self):
        d = tempfile.mkdtemp()
        try:
            src = os.path.join(d, "src")
            os.makedirs(src)
            with open(os.path.join(src, "a.bin"), "wb") as f:
                f.write(b"x" * 5000)

            def broken(script, timeout=180):
                raise vss.VssError("нет прав")

            orig, vss._ps = vss._ps, broken
            try:
                base = ["--catalog", os.path.join(d, "c.sqlite"), "--emulator", os.path.join(d, "t.tape"),
                        "--block-size", "4096", "--yes"]
                self.assertEqual(main(["series", "add", "V", "--source", src] + base), 0)
                self.assertEqual(main(["init", "--series", "V"] + base), 0)
                self.assertEqual(main(["write", "--series", "V", "--vss"] + base), 0)
            finally:
                vss._ps = orig
            c = Catalog(os.path.join(d, "c.sqlite"))
            try:
                self.assertEqual(c.db.execute("SELECT COUNT(*) FROM files WHERE path LIKE '%a.bin'").fetchone()[0], 1)
            finally:
                c.close()
        finally:
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(os.name == "nt", "именованные мьютексы Windows")
class MutexTests(unittest.TestCase):
    def test_named_mutex_visible_while_held(self):
        import ctypes
        from tapebk.server import NamedMutex
        name = "HOVA_Test_Mutex_%d" % os.getpid()
        k = ctypes.windll.kernel32
        k.OpenMutexW.restype = ctypes.c_void_p
        SYNC = 0x00100000

        def visible():
            h = k.OpenMutexW(SYNC, False, name)
            if h:
                k.CloseHandle(ctypes.c_void_p(h))
            return bool(h)

        m = NamedMutex(name)
        self.assertFalse(visible())
        m.acquire()
        self.assertTrue(visible())              # установщик (CheckForMutexes) увидит занятость
        m.release()
        self.assertFalse(visible())


if __name__ == "__main__":
    unittest.main()

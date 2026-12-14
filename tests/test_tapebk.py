# -*- coding: utf-8 -*-
import hashlib
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tapebk.catalog import Catalog
from tapebk.container import write_session, read_member, read_all
from tapebk.device import FileTape, FILEMARK, EOD, TapeEOM


def sha(b):
    return hashlib.sha256(b).hexdigest()


class RoundTrip(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.tape = FileTape(block_size=4096)
        self.files = {}
        for name, size in [("a.txt", 10), ("big.bin", 50000), ("zero.dat", 0), ("edge.bin", 4096 * 3 + 1)]:
            data = os.urandom(size)
            p = os.path.join(self.d, name)
            open(p, "wb").write(data)
            self.files[name] = (p, data)

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_two_sessions_and_restore(self):
        t = self.tape
        t.rewind()
        lab = write_session(t, [("LABEL.json", b'{"serial":"X"}')])
        t.space_to_eod()
        s1 = write_session(t, [(n, p) for n, (p, _) in self.files.items()])
        t.space_to_eod()
        extra = os.urandom(9000)
        s2 = write_session(t, [("later.bin", extra)])
        self.assertLess(lab["start"], s1["start"])
        self.assertLess(s1["start"], s2["start"])

        # восстановление каждого файла по смещению из каталога (в произвольном порядке)
        for f in reversed(s1["files"]):
            dst = os.path.join(self.d, "out", f["arcname"])
            h, size = read_member(t, s1["start"], f["offset"], dst)
            self.assertEqual(h, f["sha256"])
            self.assertEqual(open(dst, "rb").read(), self.files[f["arcname"]][1])
        h, _ = read_member(t, s2["start"], s2["files"][0]["offset"], os.path.join(self.d, "o2"))
        self.assertEqual(h, sha(extra))

        # полная проверка сеанса
        got = {n: (s, h) for n, s, h in read_all(t, s1["start"])}
        for f in s1["files"]:
            self.assertEqual(got[f["arcname"]], (f["size"], f["sha256"]))

    def test_append_after_eod_and_layout(self):
        t = self.tape
        write_session(t, [("one", b"1" * 100)])
        t.space_to_eod()
        write_session(t, [("two", b"2" * 100)])
        t.rewind()
        # каждый сеанс заканчивается ровно одной файловой меткой
        marks = 0
        while True:
            b = t.read_block()
            if b is EOD:
                break
            marks += b is FILEMARK
        self.assertEqual(marks, 2)

    def test_early_warning(self):
        t = FileTape(block_size=4096, capacity_blocks=3)
        res = write_session(t, [("x", b"0" * 100000)])     # сеанс дописывается до конца
        self.assertTrue(res["eom"])
        self.assertEqual(len(res["files"]), 1)

    def test_prefetch_missing_short_and_grown(self):
        from tapebk.container import Prefetcher, _QueueReader
        p = self.files["a.txt"][0]                       # 10 байт
        pf = Prefetcher([(os.path.join(self.d, "nope"), 5), (p, 20), (p, 4), (b"xyz", 3)],
                        buffer_mb=8, threads=2)
        self.assertEqual(pf.q.get()[1], "err")           # не открылся
        r = _QueueReader(pf, 1, 20)                      # короче, чем думали: добивается нулями
        self.assertEqual(pf.q.get()[1], "open")
        got = b""
        while len(got) < 20:
            got += r.read(100)
        self.assertEqual(got, self.files["a.txt"][1] + bytes(10))
        r.finish()
        self.assertEqual(r.short, 10)
        pf.q.get()                                       # open
        r = _QueueReader(pf, 2, 4)                       # файл вырос
        self.assertEqual(r.read(100), self.files["a.txt"][1][:4])
        r.finish()
        self.assertTrue(r.grew)
        pf.q.get()
        r = _QueueReader(pf, 3, 3)
        self.assertEqual(r.read(3), b"xyz")
        r.finish()
        pf.close()

    def test_many_small_files_and_skipped(self):
        items = []
        for i in range(200):
            p = os.path.join(self.d, "s%03d" % i)
            open(p, "wb").write(os.urandom(i * 7))
            items.append(("s%03d" % i, p))
        items.append(("missing", os.path.join(self.d, "missing")))
        res = write_session(self.tape, items, threads=4)
        self.assertEqual(len(res["files"]), 200)
        self.assertEqual([n for n, _ in res["skipped"]], ["missing"])
        got = {n: (s, h) for n, s, h in read_all(self.tape, res["start"])}
        for f in res["files"]:
            self.assertEqual(got[f["arcname"]], (f["size"], f["sha256"]))

    def test_catalog_incremental(self):
        t = self.tape
        cat = Catalog(":memory:")
        cat.add_tape("TAPE1", "A")
        p, data = self.files["a.txt"]
        st = os.stat(p)
        sid = cat.begin_session("TAPE1", t.position(), t.block_size)
        res = write_session(t, [("a.txt", p)])
        cat.finish_session(sid, res)
        self.assertTrue(cat.is_unchanged("a.txt", st.st_size, int(st.st_mtime)))
        self.assertFalse(cat.is_unchanged("a.txt", st.st_size + 1, int(st.st_mtime)))
        v = cat.latest("a.txt")
        self.assertEqual(v["sha256"], sha(data))
        s = cat.tape_summary()[0]
        self.assertEqual(s["bytes_written"], res["bytes"])


if __name__ == "__main__":
    unittest.main()

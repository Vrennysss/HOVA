# -*- coding: utf-8 -*-
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tapebk import tapehealth
from tapebk.catalog import Catalog
from tapebk.cli import record_drive, cmd_health
from tapebk.device import FileTape


def page(page_no, params):
    """Лог-страница: params {код: значение} (4-байтовые значения)."""
    body = b""
    for code, val in params.items():
        body += code.to_bytes(2, "big") + bytes([0x60, 4]) + val.to_bytes(4, "big")
    return bytes([page_no, 0]) + len(body).to_bytes(2, "big") + body


class FakeDev:
    def __init__(self, pages):
        self.pages = pages

    def log_page(self, n):
        return self.pages.get(n)


VOL_OK = {1: 12, 2: 100000, 3: 20, 4: 0, 7: 50000, 8: 5, 9: 0, 16: 900000, 17: 400000}


class TapeHealthTest(unittest.TestCase):
    def test_collect_and_ok(self):
        h = tapehealth.collect(FakeDev({0x17: page(0x17, VOL_OK), 0x02: page(0x02, {6: 0}), 0x03: page(0x03, {6: 0})}), [])
        self.assertEqual(h["volume"]["mounts"], 12)
        self.assertEqual(h["volume"]["write_retries"], 20)
        a = tapehealth.assess(h, passes=12)
        self.assertEqual(a["level"], "ok")
        self.assertAlmostEqual(a["retry_write"], 0.0002)

    def test_nothing_returned(self):
        self.assertIsNone(tapehealth.collect(FakeDev({}), []))
        self.assertEqual(tapehealth.assess(None)["level"], "unknown")

    def test_unrecovered_is_bad(self):
        v = dict(VOL_OK)
        v[9] = 2
        a = tapehealth.assess(tapehealth.collect(FakeDev({0x17: page(0x17, v)}), []))
        self.assertEqual(a["level"], "bad")
        self.assertTrue(any("чтения" in r for r in a["reasons"]))

    def test_retry_thresholds(self):
        v = dict(VOL_OK)
        v[3] = 1000                                     # 1 % повторов записи
        self.assertEqual(tapehealth.assess(tapehealth.collect(FakeDev({0x17: page(0x17, v)}), []))["level"], "warn")
        v[3] = 4000                                     # 4 %
        self.assertEqual(tapehealth.assess(tapehealth.collect(FakeDev({0x17: page(0x17, v)}), []))["level"], "bad")

    def test_tapealert_media_and_wear(self):
        h = tapehealth.collect(FakeDev({0x17: page(0x17, VOL_OK)}), [{"flag": 4, "name": "Media"}, {"flag": 20, "name": "CLEAN NOW"}])
        self.assertEqual(h["media_flags"], [4])         # флаг чистки не относится к носителю
        self.assertEqual(tapehealth.assess(h)["level"], "bad")
        h2 = tapehealth.collect(FakeDev({0x17: page(0x17, VOL_OK)}), [{"flag": 7, "name": "Media life"}])
        self.assertEqual(tapehealth.assess(h2)["level"], "warn")
        self.assertEqual(tapehealth.assess(tapehealth.collect(FakeDev({0x17: page(0x17, VOL_OK)}), []), passes=200)["level"], "warn")

    def test_trend_warns(self):
        prev = tapehealth.collect(FakeDev({0x17: page(0x17, {**VOL_OK, 3: 10})}), [])        # 0.01 %
        cur = tapehealth.collect(FakeDev({0x17: page(0x17, {**VOL_OK, 3: 200})}), [])        # 0.2 %
        a = tapehealth.assess(cur, prev=prev)
        self.assertEqual(a["level"], "warn")
        self.assertTrue(any("растёт" in r for r in a["reasons"]))

    def test_delta_after_power_cycle(self):
        d = tapehealth.delta({"write_err": {"rewrites": 10}}, {"write_err": {"rewrites": 4}})
        self.assertEqual(d["write_err"]["rewrites"], 6)
        d = tapehealth.delta({"write_err": {"rewrites": 3}}, {"write_err": {"rewrites": 4}})
        self.assertEqual(d["write_err"]["rewrites"], 3)


class CatalogHealthTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.cat = Catalog(os.path.join(self.d, "c.sqlite"))
        self.cat.ensure_default_series()
        self.cat.db.execute("INSERT INTO tapes(serial,label,series,passes) VALUES('EMU0000001','TAPE-001','default',3)")
        self.cat.db.commit()

    def tearDown(self):
        self.cat.close()
        shutil.rmtree(self.d, ignore_errors=True)

    def test_record_drive_logs_health(self):
        t = FileTape(block_size=4096)
        t.status = {"health": tapehealth.collect(FakeDev({0x17: page(0x17, VOL_OK)}), [])}
        with contextlib.redirect_stdout(io.StringIO()):
            record_drive(self.cat, t, quiet=True, op="write")
        h = self.cat.last_health("EMU0000001")
        self.assertEqual((h["op"], h["level"]), ("write", "ok"))
        self.assertEqual(h["health"]["volume"]["mounts"], 12)
        self.assertEqual(len(self.cat.health_history("EMU0000001")), 1)

    def test_unknown_tape_not_logged(self):
        t = FileTape(block_size=4096, serial="OTHER")
        t.status = {"cartridge": {"serial": "OTHER"}, "health": tapehealth.collect(FakeDev({0x17: page(0x17, VOL_OK)}), [])}
        with contextlib.redirect_stdout(io.StringIO()):
            record_drive(self.cat, t, quiet=True)
        self.assertIsNone(self.cat.last_health("OTHER"))

    def test_bad_health_printed_even_quiet_and_cli(self):
        t = FileTape(block_size=4096)
        t.status = {"health": tapehealth.collect(FakeDev({0x17: page(0x17, {**VOL_OK, 4: 3})}), [])}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            record_drive(self.cat, t, quiet=True, op="verify")
        self.assertIn("ПЛОХО", out.getvalue())

        class A:
            tape = "TAPE-001"
            history = 5
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cmd_health(A, self.cat)
        self.assertIn("TAPE-001", out.getvalue())
        self.assertIn("ПЛОХО", out.getvalue())


if __name__ == "__main__":
    unittest.main()

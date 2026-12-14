# -*- coding: utf-8 -*-
import json
import threading
import time
import unittest
from types import SimpleNamespace

from tapebk import display

GIB = 1024 ** 3


def tel(**kw):
    t = {"state": "ready", "temperature": 43, "tapealert": [],
         "cartridge": {"serial": "Y151211307", "label": "GEO-001", "free_bytes": 800 * GIB, "capacity_bytes": 2500 * GIB}}
    t.update(kw)
    return t


class FrameTests(unittest.TestCase):
    def test_idle(self):
        f = display.build_frame(tel(), None)
        self.assertEqual(f["m"], "idle")
        self.assertEqual(f["f"], 32)
        self.assertEqual(f["t"], 43)
        self.assertEqual(f["l"], "GEO-001")
        self.assertEqual(f["p"], -1)

    def test_no_cartridge_and_offline(self):
        self.assertEqual(display.build_frame({"state": "no_cartridge"}, None)["m"], "nocart")
        self.assertEqual(display.build_frame({"state": "offline"}, None)["m"], "offline")

    def test_write_progress(self):
        job = {"state": "running", "kind": "write",
               "progress": {"percent": 42.46, "speed": 140.0, "done": 10 * GIB, "total": 20 * GIB, "session": 3, "label": "GEO-001"}}
        f = display.build_frame(tel(), job)
        self.assertEqual((f["m"], f["p"], f["s"], f["i"]), ("write", 42.5, 140, 3))
        self.assertEqual(f["d"], 10.0)
        self.assertEqual(f["e"], int(10 * GIB / (140 * 1024 ** 2)))

    def test_verify_sessions(self):
        job = {"state": "running", "kind": "verify", "progress": {"percent": 5, "verify_index": 2, "verify_of": 7}}
        f = display.build_frame(tel(), job)
        self.assertEqual((f["m"], f["i"], f["n"]), ("verify", 2, 7))

    def test_scan_stage(self):
        job = {"state": "running", "kind": "write", "progress": {"stage": "scan", "scan_files": 1200}}
        f = display.build_frame(tel(), job)
        self.assertEqual(f["m"], "scan")
        self.assertEqual(f["g"], "1200 files")

    def test_finished_job_shown_then_expires(self):
        job = {"state": "needs_tape", "kind": "write", "progress": {}, "finished_ts": 1000}
        self.assertEqual(display.build_frame(tel(), job, now=1100)["m"], "needs_tape")
        self.assertEqual(display.build_frame(tel(), job, now=2000)["m"], "idle")
        done = dict(job, state="done")
        f = display.build_frame(tel(), done, now=1100)
        self.assertEqual((f["m"], f["p"]), ("done", 100))

    def test_ascii_and_size(self):
        f = display.build_frame(tel(cartridge={"serial": "S", "label": "Фонд-001", "free_bytes": 1, "capacity_bytes": 2}), None)
        self.assertEqual(f["l"], "????-001")
        self.assertLess(len(display.encode(f)), 200)
        json.loads(display.encode(f).decode("ascii"))

    def test_alerts_counted(self):
        self.assertEqual(display.build_frame(tel(tapealert=[20, 21]), None)["a"], 2)


class FakeSerial:
    def __init__(self):
        self.data = []
        self.closed = False

    def write(self, b):
        self.data.append(b)

    def close(self):
        self.closed = True


class BridgeTests(unittest.TestCase):
    def make_app(self, **cfg):
        c = SimpleNamespace(display_enabled=True, display_port="COM9", display_baud=115200)
        c.__dict__.update(cfg)
        return SimpleNamespace(cfg=c, current=None, telemetry_view=lambda: tel())

    def test_sends_frames_and_stops(self):
        ser = FakeSerial()
        b = display.DisplayBridge(self.make_app(), opener=lambda port, baud: ser)
        b.start()
        deadline = time.time() + 3
        while not ser.data and time.time() < deadline:
            time.sleep(0.05)
        b.close()
        b.thread.join(2)
        self.assertTrue(ser.data)
        self.assertEqual(json.loads(ser.data[0])["m"], "idle")
        self.assertTrue(ser.closed)
        self.assertEqual(b.status["port"], "COM9")

    def test_open_error_reported_not_raised(self):
        def bad(port, baud):
            raise OSError("порт занят")
        b = display.DisplayBridge(self.make_app(), opener=bad)
        b.start()
        deadline = time.time() + 3
        while not b.status["error"] and time.time() < deadline:
            time.sleep(0.05)
        b.close()
        self.assertIn("занят", b.status["error"])
        self.assertFalse(b.status["connected"])

    def test_disabled_does_not_open(self):
        calls = []
        b = display.DisplayBridge(self.make_app(display_enabled=False), opener=lambda p, br: calls.append(p))
        b.start()
        time.sleep(0.3)
        b.close()
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()


class ThemeTests(unittest.TestCase):
    def test_theme_in_frame(self):
        app = SimpleNamespace(cfg=SimpleNamespace(display_theme=3), current=None, telemetry_view=lambda: tel())
        self.assertEqual(display.DisplayBridge(app).frame()["th"], 3)

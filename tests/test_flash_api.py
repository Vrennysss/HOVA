# -*- coding: utf-8 -*-
"""API мастера копий каталога на флешки: привязка, прогон, блокировка заданий ленты, напоминание в /api/state."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import test_flash as tf
import test_server as ts
from tapebk import flash
from tapebk.server import Job
from tapebk.version import VERSION


class FlashApi(ts.ServerCase):
    def setUp(self):
        super().setUp()
        self.fa, self.fb = os.path.join(self.d, "fa"), os.path.join(self.d, "fb")
        os.makedirs(self.fa)
        os.makedirs(self.fb)
        os.makedirs(os.path.join(self.data, "installer"))
        with open(os.path.join(self.data, "installer", "HOVA-Setup-%s.exe" % VERSION), "wb") as f:
            f.write(os.urandom(50000))
        tf.add_archive(self.app.cfg.catalog)
        self.vols = [{"root": self.fa, "label": "A", "letter": "X", "serial": "1111-1111"},
                     {"root": self.fb, "label": "B", "letter": "Y", "serial": "2222-2222"}]
        self.app._flash = flash.FlashManager(self.app.cfg, self.data, self.app.cfg.catalog, flash.StaticVolumes(self.vols),
                                             lambda lv, tx: self.app.log_line(lv, "Копия на флешки", tx))

    def wait_done(self, timeout=60):
        t0 = time.time()
        while time.time() - t0 < timeout:
            st, run = self.call("GET", "/api/flash/run")
            if run.get("state") not in ("running", "idle"):
                return run
            time.sleep(0.1)
        self.fail("мастер не завершился")

    def bind_both(self):
        for slot, root in (("A", self.fa), ("B", self.fb)):
            st, r = self.call("POST", "/api/flash/bind", {"root": root, "slot": slot})
            self.assertEqual(st, 200, r)
        return r

    def test_status_and_reminder_in_state(self):
        st, r = self.call("GET", "/api/flash")
        self.assertEqual(st, 200)
        self.assertFalse(r["slots"]["A"]["bound"])
        self.assertEqual(len(r["volumes"]), 2)
        st, s = self.call("GET", "/api/state")
        self.assertTrue(s["flash"]["due"])
        self.assertEqual(s["flash"]["level"], "info")

    def test_state_has_presence(self):
        st, s = self.call("GET", "/api/state")
        self.assertEqual(s["flash"]["present"]["new"], 2)
        self.bind_both()
        st, s = self.call("GET", "/api/state")
        self.app.flash()._pres_cache = (0, None)
        st, s = self.call("GET", "/api/state")
        self.assertEqual(s["flash"]["present"]["A"]["letter"], "X")
        self.assertEqual(s["flash"]["present"]["B"]["letter"], "Y")

    def test_bind_run_status(self):
        r = self.bind_both()
        self.assertTrue(r["slots"]["A"]["present"] and r["slots"]["B"]["present"])
        st, run = self.call("POST", "/api/flash/run", {})
        self.assertEqual(st, 200, run)
        run = self.wait_done()
        self.assertEqual(run["state"], "done", run.get("message"))
        self.assertEqual(run["report"]["overall"], "ok")
        st, s = self.call("GET", "/api/state")
        self.app.flash()._rem_cache = (0, None)
        st, s = self.call("GET", "/api/state")
        self.assertFalse(s["flash"]["due"], s["flash"])
        st, h = self.call("GET", "/api/flash/history")
        self.assertEqual(len(h["runs"]), 1)

    def test_errors_are_api_errors(self):
        st, r = self.call("POST", "/api/flash/run", {})
        self.assertEqual(st, 400)
        self.assertIn("привяжите", r["error"])
        st, r = self.call("POST", "/api/flash/bind", {"root": "Z:\\nowhere", "slot": "A"})
        self.assertEqual(st, 400)
        st, r = self.call("POST", "/api/flash/bind", {"root": self.fa, "slot": "Q"})
        self.assertEqual(st, 400)
        st, r = self.call("POST", "/api/flash/cancel", {})
        self.assertEqual(st, 409)

    def test_tape_job_blocked_while_wizard_runs(self):
        self.bind_both()
        real = flash.copy_atomic

        def slow(src, dst_dir, name, progress=None, stop=None):
            time.sleep(0.8)
            return real(src, dst_dir, name, progress, stop)
        flash.copy_atomic = slow
        try:
            st, _ = self.call("POST", "/api/flash/run", {})
            self.assertEqual(st, 200)
            time.sleep(0.2)
            st, r = self.call("POST", "/api/jobs", {"type": "verify", "params": {}})
            self.assertEqual(st, 409)
            self.assertIn("флешки", r["error"])
            self.wait_done()
        finally:
            flash.copy_atomic = real

    def test_wizard_blocked_while_tape_job_runs(self):
        self.bind_both()
        j = Job(99, "write", {})
        j.state = "running"
        self.app.current = j
        st, r = self.call("POST", "/api/flash/run", {})
        self.assertEqual(st, 409)
        self.assertIn("лентой", r["error"])
        self.app.current = None

    def test_settings_validation(self):
        st, r = self.call("PUT", "/api/settings", {"flash_keep": 1})
        self.assertEqual(st, 400)
        st, r = self.call("PUT", "/api/settings", {"flash_keep": 4, "flash_stale_days": 14})
        self.assertEqual(st, 200)
        self.assertEqual(r["flash_keep"], 4)
        st, r = self.call("PUT", "/api/settings", {"flash_installer": os.path.join(self.d, "nope.exe")})
        self.assertEqual(st, 400)

    def test_reminder_after_write_job_is_logged_once(self):
        self.bind_both()
        self.call("POST", "/api/flash/run", {})
        self.wait_done()
        tf.add_archive(self.app.cfg.catalog, 2)
        j = Job(5, "write", {})
        j.rc = 0
        self.app.flash_after_job(j)
        self.app.flash_after_job(j)
        msgs = [r for r in self.app.log if r["op"] == "Копия на флешки" and "Каталог изменился" in r["msg"]]
        self.assertEqual(len(msgs), 1)

    def test_registry_api_retire_note_delete(self):
        r = self.bind_both()
        self.assertEqual(len(r["registry"]), 2)
        guid = next(x["guid"] for x in r["registry"] if x["slot"] == "A")
        st, d = self.call("PUT", "/api/flash/drive/" + guid, {"location": "сейф", "notes": "основная"})
        self.assertEqual(st, 200, d)
        self.assertEqual(d["location"], "сейф")
        st, d = self.call("GET", "/api/flash/drive/" + guid)
        self.assertEqual(st, 200)
        self.assertEqual(d["events"][0]["kind"], "note")
        st, d = self.call("DELETE", "/api/flash/drive/" + guid)
        self.assertEqual(st, 409)                                         # работающую удалить нельзя
        st, r = self.call("POST", "/api/flash/unbind", {"slot": "A", "reason": "замена"})
        self.assertEqual(st, 200, r)
        row = next(x for x in r["registry"] if x["guid"] == guid)
        self.assertEqual(row["retired_reason"], "замена")
        st, r = self.call("DELETE", "/api/flash/drive/" + guid)
        self.assertEqual(st, 200, r)
        self.assertEqual(len(r["registry"]), 1)
        st, d = self.call("GET", "/api/flash/drive/" + guid)
        self.assertEqual(st, 404)

    def test_surface_via_api(self):
        self.bind_both()
        st, r = self.call("POST", "/api/flash/surface", {"slot": "B", "limit_mb": 8})
        self.assertEqual(st, 200, r)
        run = self.wait_done()
        self.assertEqual(run["mode"], "surface")
        self.assertEqual(run["state"], "done", run.get("message"))


if __name__ == "__main__":
    import unittest
    unittest.main()

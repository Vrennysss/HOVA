# -*- coding: utf-8 -*-
import base64
import io
import os
import struct
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tapebk import label, niimbot
from test_server import ServerCase


class FakeSerial:
    """Подставной порт принтера: отвечает на команды как B1 Pro."""
    def __init__(self):
        self.sent, self.out, self.status_calls = [], b"", 0

    def reset_input_buffer(self):
        self.out = b""

    def close(self):
        pass

    def read(self, n=1):
        d, self.out = self.out[:n], self.out[n:]
        return d

    @property
    def in_waiting(self):
        return len(self.out)

    def write(self, data):
        assert data[:2] == b"\x55\x55" and data[-2:] == b"\xaa\xaa"
        cmd, n = data[2], data[3]
        body = data[4:4 + n]
        x = cmd ^ n
        for b in body:
            x ^= b
        assert data[4 + n] == x, "неверная контрольная сумма"
        self.sent.append((cmd, body))
        if cmd == 0x40:
            vals = {8: b"\x10\x01", 9: b"\x02\x12", 10: b"\x28", 11: b"I130030218", 12: b"\x02\x01"}
            self.out += niimbot.packet(0x40 + body[0] % 16 + 1, vals.get(body[0], b"\x01"))
        elif cmd == 0xA3:
            self.status_calls += 1
            self.out += niimbot.packet(0xB3, struct.pack(">HB", 2 if self.status_calls > 1 else 0, 100) + b"\x00")
        elif cmd == 0x1A:
            self.out += niimbot.packet(0x1B, b"\x88\x1d")
        elif cmd in (0x21, 0x23, 0x01, 0x03, 0x13, 0x15, 0xE3, 0xF3):
            self.out += niimbot.packet({0x21: 0x31, 0x23: 0x33, 0x01: 0x02, 0x03: 0x04, 0x13: 0x14, 0x15: 0x16,
                                        0xE3: 0xE4, 0xF3: 0xF4}[cmd], b"\x01")


def fake_printer():
    pr = niimbot.Printer.__new__(niimbot.Printer)
    pr.ser, pr.port = FakeSerial(), "COM99"
    return pr


class LabelRender(unittest.TestCase):
    def test_size_and_content(self):
        im = label.render_label("GEO-001", "Y151211307", "GEO", "2026-11-22")
        self.assertEqual(im.mode, "1")
        self.assertEqual(im.size, (576, 354))
        black = sum(1 for p in im.convert("L").tobytes() if p == 0)
        self.assertGreater(black, 5000)

    def test_small_size_and_long_label(self):
        im = label.render_label("A-VERY-LONG-LABEL-NAME-12345", "S", "", "", width_mm=40, height_mm=30)
        self.assertEqual(im.size[0] % 8, 0)
        self.assertLessEqual(im.size[0], 576)
        with self.assertRaises(ValueError):
            label.render_label("X", "S", "", "", width_mm=5, height_mm=5)

    def test_code39(self):
        self.assertEqual(label.code39_text("geo-001"), "GEO-001")
        self.assertEqual(label.code39_text("a_b*c"), "A-B-C")
        bars = label.code39_bars("GEO-001", 440)
        self.assertEqual(len(bars), 9 * 5)           # 9 символов (с * по краям), по 5 чёрных полос
        self.assertAlmostEqual(bars[-1][1], 440, delta=15)


class NiimbotProtocol(unittest.TestCase):
    def test_packet(self):
        self.assertEqual(niimbot.packet(0x40, b"\x0b").hex(), "5555400" + "1" + "0b" + "4a" + "aaaa")

    def test_info(self):
        d = fake_printer().info()
        self.assertEqual(d["model"], "B1 Pro")
        self.assertEqual(d["soft_version"], "2.18")
        self.assertEqual(d["serial"], "I130030218")
        self.assertEqual(d["battery"], 40)
        self.assertTrue(d["roll_detected"])

    def test_print_image(self):
        pr = fake_printer()
        im = label.render_label("GEO-001", "Y1", "GEO", "2026-11-22")
        pr.print_image(im, density=3)
        cmds = [c for c, _ in pr.ser.sent]
        self.assertEqual(cmds[:6], [0x21, 0x23, 0x01, 0x03, 0x13, 0x15])
        self.assertIn(0xE3, cmds)
        self.assertEqual(cmds[-1], 0xF3)
        self.assertIn(0x84, cmds)                    # пустые строки отдельной командой
        rows = [b for c, b in pr.ser.sent if c == 0x85]
        self.assertTrue(rows)
        for b in rows:                               # счётчики чёрных точек совпадают с данными
            y, c1, c2, c3, rep = struct.unpack(">H3BB", b[:6])
            data = b[6:]
            self.assertEqual(len(data), 72)
            self.assertEqual(c1 + c2 + c3, sum(bin(x).count("1") for x in data))
        dim = [b for c, b in pr.ser.sent if c == 0x13][0]
        self.assertEqual(struct.unpack(">HHH", dim), (354, 576, 1))      # высота, ширина, число копий

    def test_bad_args(self):
        pr = fake_printer()
        from PIL import Image
        with self.assertRaises(niimbot.NiimbotError):
            pr.print_image(Image.new("1", (100, 50), 1))
        with self.assertRaises(niimbot.NiimbotError):
            pr.print_image(Image.new("1", (96, 50), 1), density=9)


class LabelApi(ServerCase):
    def seed_tape(self):
        from tapebk.catalog import Catalog
        cat = Catalog(self.app.cfg.catalog)
        try:
            cat.db.execute("INSERT INTO tapes(serial,label,initialized_at,capacity_bytes,series) VALUES(?,?,?,?,?)",
                           ("SER123", "GEO-001", "2026-11-22T10:00:00", 2500000000000, "default"))
            cat.db.commit()
        finally:
            cat.close()

    def test_preview(self):
        self.seed_tape()
        st, j = self.call("GET", "/api/labels/preview?tape=SER123")
        self.assertEqual(st, 200)
        self.assertEqual((j["width"], j["height"]), (576, 354))
        self.assertTrue(base64.b64decode(j["png"]).startswith(b"\x89PNG"))
        st, _ = self.call("GET", "/api/labels/preview?tape=NOPE")
        self.assertEqual(st, 404)
        st, j = self.call("GET", "/api/labels/preview?test=1")
        self.assertEqual(st, 200)

    def test_print_and_printer(self):
        self.seed_tape()
        fake = fake_printer()
        with mock.patch.object(niimbot, "find_port", return_value="COM99"), \
                mock.patch.object(niimbot, "Printer", return_value=fake):
            st, j = self.call("GET", "/api/labels/printer")
            self.assertEqual(st, 200)
            self.assertTrue(j["connected"])
            self.assertEqual(j["info"]["model"], "B1 Pro")
            st, j = self.call("POST", "/api/labels/print", {"tape": "SER123", "copies": 2})
            self.assertEqual(st, 200, j)
            self.assertEqual(j["copies"], 2)
            self.assertIn(0xE3, [c for c, _ in fake.ser.sent])
        st, _ = self.call("POST", "/api/labels/print", {"tape": "SER123", "copies": 99})
        self.assertEqual(st, 400)

    def test_no_printer(self):
        self.seed_tape()
        with mock.patch.object(niimbot, "list_ports", return_value=[]):
            st, j = self.call("GET", "/api/labels/printer")
            self.assertEqual(st, 200)
            self.assertFalse(j["connected"])
            st, j = self.call("POST", "/api/labels/print", {"tape": "SER123"})
            self.assertEqual(st, 502)

    def test_settings(self):
        st, j = self.call("PUT", "/api/settings", {"label_density": 4, "label_width_mm": 40, "label_port": "COM7"})
        self.assertEqual(st, 200, j)
        self.assertEqual(j["label_density"], 4)
        self.assertTrue(j["label_after_init"])
        st, j = self.call("PUT", "/api/settings", {"label_after_init": False})
        self.assertFalse(j["label_after_init"])
        for bad in ({"label_density": 9}, {"label_width_mm": 80}, {"label_port": "usb"}):
            st, _ = self.call("PUT", "/api/settings", bad)
            self.assertEqual(st, 400)


if __name__ == "__main__":
    unittest.main()

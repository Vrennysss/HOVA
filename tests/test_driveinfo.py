# -*- coding: utf-8 -*-
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tapebk.driveinfo import build_status, format_status, alerts


def logpage(page, params):
    body = b"".join(struct.pack(">HBB", code, 0x60, len(v)) + v for code, v in params)
    return bytes([page, 0]) + struct.pack(">H", len(body)) + body


def mam(attrs):
    body = b""
    for aid, fmt, val in attrs:
        body += struct.pack(">HBH", aid, fmt, len(val)) + val
    return struct.pack(">I", len(body)) + body


class Fake:
    def inquiry(self):
        return {"vendor": "HP", "product": "Ultrium 6-SCSI", "revision": "25LS", "serial": "HUJ6477BD8"}

    def log_page(self, n):
        if n == 0x2E:
            return logpage(0x2E, [(i, b"\x01" if i == 20 else b"\x00") for i in range(1, 41)])
        if n == 0x14:
            return logpage(0x14, [(0, struct.pack(">H", 59)), (1, b"\x02"), (2, struct.pack(">H", 214)),
                                  (3, b"\x0e"), (4, struct.pack(">I", 40893))])
        if n == 0x0D:
            return logpage(0x0D, [(0, struct.pack(">H", 44))])

    def mam_bytes(self):
        return mam([(0x0003, 0, b"\x00\x0c"), (0x0220, 0, struct.pack(">Q", 12520)),
                    (0x0400, 1, b"IBM     "), (0x0401, 1, b"ET9TUMGNR9")])


class DriveInfo(unittest.TestCase):
    def test_status(self):
        st = build_status(Fake())
        self.assertEqual(st["drive"]["serial"], "HUJ6477BD8")
        self.assertEqual(st["stats"], {"loads": 59, "cleaning_ops": 2, "power_on_hours": 214,
                                       "motion_hours": 14, "meters": 40893})
        self.assertEqual(st["temperature"], 44)
        self.assertEqual([f["flag"] for f in st["tapealert"]], [20])
        self.assertEqual(st["cartridge"]["serial"], "ET9TUMGNR9")
        self.assertEqual(st["cartridge"]["mib_written"], 12520)
        self.assertEqual(st["cartridge"]["load_count"], 12)
        self.assertIn("СЕЙЧАС", alerts(st)[0])
        self.assertTrue(any("ET9TUMGNR9" in l for l in format_status(st)))

    def test_no_cartridge(self):
        f = Fake()
        f.mam_bytes = lambda: None
        self.assertIsNone(build_status(f)["cartridge"])


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
"""Печать на термопринтере Niimbot (B1 Pro по USB, виртуальный COM-порт).

Проверено на B1 Pro (прошивка 2.18, 300 dpi): 2026-11-22. Протокол: 55 55 | cmd | len | data | xor | AA AA.
Важно для прошивки 2.x: в заголовке каждой строки изображения нужны реальные счётчики чёрных точек
(по трём сегментам строки), а пустые строки идут отдельной командой 0x84; иначе этикетка выходит пустой.
"""
import struct
import threading
import time

NIIMBOT_VID = 0x3513
LOCK = threading.Lock()             # один обмен с принтером за раз

INFO = {1: "density", 2: "label_type", 3: "auto_shutdown", 8: "device_type",
        9: "soft_version", 10: "battery", 11: "serial", 12: "hard_version"}
DEVICE_TYPES = {0x1001: "B1 Pro"}


class NiimbotError(Exception):
    pass


def packet(cmd, data=b""):
    x = cmd ^ len(data)
    for b in data:
        x ^= b
    return b"\x55\x55" + bytes([cmd, len(data)]) + bytes(data) + bytes([x]) + b"\xaa\xaa"


def list_ports():
    """COM-порты, похожие на Niimbot (по VID 0x3513); при отсутствии - все с описанием Niimbot/B1."""
    try:
        import serial.tools.list_ports as lp
    except ImportError:
        return []
    out = []
    for p in lp.comports():
        text = ("%s %s %s" % (p.description or "", p.manufacturer or "", p.serial_number or "")).upper()
        if p.vid == NIIMBOT_VID or "NIIMBOT" in text or "B1_PRO" in text:
            out.append({"port": p.device, "description": p.description or "", "serial": p.serial_number or ""})
    return out


def find_port(setting="auto"):
    if setting and setting.lower() != "auto":
        return setting.upper()
    ports = list_ports()
    if not ports:
        raise NiimbotError("принтер Niimbot не найден: подключите его по USB и включите")
    return ports[0]["port"]


class Printer:
    def __init__(self, port, timeout=0.2):
        import serial
        try:
            self.ser = serial.Serial(port, 115200, timeout=timeout, write_timeout=5)
        except Exception as e:
            raise NiimbotError("порт %s не открылся: %s" % (port, e))
        self.port = port

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def _read(self, timeout):
        end, buf = time.time() + timeout, b""
        while time.time() < end:
            buf += self.ser.read(self.ser.in_waiting or 1)
            i = buf.find(b"\x55\x55")
            if i >= 0 and len(buf) >= i + 4:
                n = buf[i + 3]
                if len(buf) >= i + 4 + n + 3:
                    return buf[i + 2], buf[i + 4:i + 4 + n]
        return None

    def ask(self, cmd, data=b"", expect=None, timeout=2.0):
        self.ser.write(packet(cmd, data))
        end = time.time() + timeout
        while time.time() < end:
            r = self._read(max(0.05, end - time.time()))
            if r is None:
                return None
            if expect is None or r[0] == expect:
                return r
        return None

    def info(self):
        """Сведения о принтере: модель, прошивка, серийник, заряд, плотность."""
        self.ser.reset_input_buffer()
        d = {}
        for key, name in INFO.items():
            r = self.ask(0x40, bytes([key]), timeout=1.5)
            if r is None:
                continue
            raw = r[1]
            if name == "serial":
                d[name] = raw.decode("ascii", "replace") if raw.isascii() else raw.hex()
            elif name in ("soft_version", "hard_version") and len(raw) == 2:
                d[name] = "%d.%d" % (raw[0], raw[1])
            else:
                d[name] = int.from_bytes(raw, "big") if raw else None
        if "device_type" in d:
            d["model"] = DEVICE_TYPES.get(d["device_type"], "Niimbot 0x%04x" % d["device_type"])
        if not d:
            raise NiimbotError("принтер на %s не отвечает" % self.port)
        r = self.ask(0x1A, b"\x01", timeout=1.5)          # RFID рулона
        d["roll_detected"] = bool(r and r[1])
        return d

    def print_image(self, im, density=3, copies=1, progress=None):
        """Напечатать PIL-картинку режима '1' (чёрный = 0). Блокирует до конца печати."""
        w, h = im.size
        if w % 8:
            raise NiimbotError("ширина картинки должна быть кратна 8 (сейчас %d)" % w)
        if not 1 <= density <= 5:
            raise NiimbotError("плотность печати: от 1 до 5")
        pix = im.convert("1")
        bpr = w // 8
        rows = []
        for y in range(h):
            row = bytearray(bpr)
            for x in range(w):
                if pix.getpixel((x, y)) == 0:
                    row[x // 8] |= 0x80 >> (x % 8)
            rows.append(bytes(row))
        self.ser.reset_input_buffer()
        for cmd, data, exp in ((0x21, bytes([density]), 0x31), (0x23, b"\x01", 0x33), (0x01, b"\x01", 0x02),
                               (0x03, b"\x01", 0x04), (0x13, struct.pack(">HHH", h, w, max(1, copies)), 0x14),
                               (0x15, struct.pack(">H", max(1, copies)), 0x16)):
            if self.ask(cmd, data, exp) is None:
                raise NiimbotError("принтер не ответил на команду 0x%02x" % cmd)
        y = 0
        while y < h:
            row, rep = rows[y], 1
            while y + rep < h and rows[y + rep] == row and rep < 255:
                rep += 1
            if not any(row):
                self.ser.write(packet(0x84, struct.pack(">HB", y, rep)))
            else:
                seg = (bpr + 2) // 3
                counts = [sum(bin(b).count("1") for b in row[i * seg:(i + 1) * seg]) for i in range(3)]
                self.ser.write(packet(0x85, struct.pack(">H3BB", y, *counts, rep) + row))
            y += rep
            time.sleep(0.002)
        if self.ask(0xE3, b"\x01", 0xE4, timeout=5) is None:
            raise NiimbotError("принтер не подтвердил конец страницы")
        done = False
        for _ in range(60):
            r = self.ask(0xA3, b"\x01", 0xB3, timeout=1)
            if r and len(r[1]) >= 3:
                page, pct = r[1][0] * 256 + r[1][1], r[1][2]
                if progress:
                    progress(page, pct)
                if page >= max(1, copies) and pct >= 100:
                    done = True
                    break
            time.sleep(0.4)
        self.ask(0xF3, b"\x01", 0xF4, timeout=3)
        if not done:
            raise NiimbotError("печать не завершилась за отведённое время (проверьте рулон и крышку)")

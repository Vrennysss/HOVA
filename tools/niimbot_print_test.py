"""Test print of one 50x30 mm cassette label on Niimbot B1 Pro (USB serial).

Usage:  python tools/niimbot_print_test.py COM5 [--preview-only] [--density N] [--png out.png]
Prints ONE label. Renders 576x354 (48 mm head width at 300 dpi, 30 mm feed).
"""
import argparse
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import serial  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from niimbot_probe import packet, read_packet  # noqa: E402

W, H = 576, 354
C39 = {'*': '010010100', '-': '010000101', '0': '000110100', '1': '100100001',
       'E': '100011000', 'G': '000001101', 'O': '100010010'}


def font(names, size):
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            pass
    return ImageFont.load_default()


def code39_bars(text, width):
    s = '*' + text + '*'
    units = sum(9 + 3 * 1.5 + 0 for _ in s) + (len(s) - 1)  # narrow=1, wide=2.5
    unit = width / units
    x, bars = 0.0, []
    for ch in s:
        for k, bit in enumerate(C39[ch]):
            w = unit * (2.5 if bit == '1' else 1)
            if k % 2 == 0:
                bars.append((x, x + w))
            x += w
        x += unit
    return bars


def render(label, serial_no, series, date):
    im = Image.new('1', (W, H), 1)
    d = ImageDraw.Draw(im)
    ar = ['arial.ttf', 'C:/Windows/Fonts/arial.ttf']
    arb = ['arialbd.ttf', 'C:/Windows/Fonts/arialbd.ttf']
    mono = ['consola.ttf', 'C:/Windows/Fonts/consola.ttf']
    d.ellipse((24, 22, 58, 56), outline=0, width=5)
    d.ellipse((36, 34, 46, 44), fill=0)
    d.text((70, 20), 'HOVA', font=font(arb, 34), fill=0)
    f = font(ar, 28)
    t = f'серия {series}'
    d.text((W - 28 - d.textlength(t, font=f), 24), t, font=f, fill=0)
    fl = font(arb, 98)
    d.text((W // 2, 150), label, font=fl, fill=0, anchor='ms')
    for x0, x1 in code39_bars(label, W - 60):
        d.rectangle((30 + x0, 168, 30 + x1 - 1, 252), fill=0)
    d.line((30, 272, W - 30, 272), fill=0, width=2)
    d.text((30, 290), serial_no, font=font(mono, 32), fill=0)
    t = f'LTO-6 · {date}'
    f = font(ar, 28)
    d.text((W - 30 - d.textlength(t, font=f), 292), t, font=f, fill=0)
    return im


def send(ser, cmd, data=b'', expect=None, timeout=2.0):
    ser.write(packet(cmd, data))
    end = time.time() + timeout
    while time.time() < end:
        r = read_packet(ser, max(0.05, end - time.time()))
        if r is None:
            return None
        if expect is None or r[0] == expect:
            return r
    return None


def print_image(ser, im, density=3, log=print):
    w, h = im.size
    log('density', send(ser, 0x21, bytes([density]), 0x31))
    log('label type', send(ser, 0x23, b'\x01', 0x33))
    log('start print', send(ser, 0x01, b'\x01', 0x02))
    log('start page', send(ser, 0x03, b'\x01', 0x04))
    log('dimension', send(ser, 0x13, struct.pack('>HH', h, w), 0x14))
    log('quantity', send(ser, 0x15, struct.pack('>H', 1), 0x16))
    pix = im.convert('1')
    bpr = (w + 7) // 8
    rows = []
    for y in range(h):
        row = bytearray(bpr)
        for x in range(w):
            if pix.getpixel((x, y)) == 0:
                row[x // 8] |= 0x80 >> (x % 8)
        rows.append(bytes(row))
    y = 0
    while y < h:
        row, rep = rows[y], 1
        while y + rep < h and rows[y + rep] == row and rep < 255:
            rep += 1
        if not any(row):
            ser.write(packet(0x84, struct.pack('>HB', y, rep)))
        else:
            seg = (bpr + 2) // 3
            counts = [sum(bin(b).count('1') for b in row[i * seg:(i + 1) * seg]) for i in range(3)]
            ser.write(packet(0x85, struct.pack('>H3BB', y, *counts, rep) + row))
        y += rep
        time.sleep(0.002)
    log('end page', send(ser, 0xE3, b'\x01', 0xE4, timeout=5))
    for _ in range(40):
        r = send(ser, 0xA3, b'\x01', 0xB3, timeout=1)
        log('status', r.__repr__() if r is None else (r[0], r[1].hex()))
        if r and len(r[1]) >= 3 and r[1][0] * 256 + r[1][1] >= 1 and r[1][2] >= 100:
            break
        time.sleep(0.4)
    log('end print', send(ser, 0xF3, b'\x01', 0xF4, timeout=3))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('port')
    ap.add_argument('--preview-only', action='store_true')
    ap.add_argument('--density', type=int, default=3)
    ap.add_argument('--png', default='label_preview.png')
    a = ap.parse_args()
    im = render('GEO-001', 'Y151211307', 'GEO', '2026-11-22')
    im.save(a.png)
    print('preview saved:', os.path.abspath(a.png))
    if a.preview_only:
        return
    with serial.Serial(a.port, 115200, timeout=0.2, write_timeout=5) as ser:
        print_image(ser, im, a.density)


if __name__ == '__main__':
    main()

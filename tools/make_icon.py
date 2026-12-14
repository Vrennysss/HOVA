# -*- coding: utf-8 -*-
"""Рисует значок HOVA (катушка: два кольца и малиновая втулка) -> assets/hova.ico. Запуск: python tools/make_icon.py"""
import os
from PIL import Image, ImageDraw

S = 1024
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.22), fill=(58, 48, 66, 255))
c = S / 2
def ring(r, w, col):
    d.ellipse((c - r, c - r, c + r, c + r), outline=col, width=w)
ring(S * 0.38, int(S * 0.07), (251, 246, 248, 255))
ring(S * 0.21, int(S * 0.10), (251, 246, 248, 255))
r = S * 0.07
d.ellipse((c - r, c - r, c + r, c + r), fill=(245, 155, 193, 255))
for dx, dy in ((0, -0.125), (0.11, 0.08), (-0.11, 0.08)):      # зубцы втулки
    x, y = c + dx * S, c + dy * S
    d.ellipse((x - S * 0.022, y - S * 0.022, x + S * 0.022, y + S * 0.022), fill=(245, 155, 193, 255))
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "hova.ico")
os.makedirs(os.path.dirname(out), exist_ok=True)
img.resize((256, 256), Image.LANCZOS).save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("ok", os.path.getsize(out), "байт")

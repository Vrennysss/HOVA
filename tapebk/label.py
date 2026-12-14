# -*- coding: utf-8 -*-
"""Этикетка кассеты: рендер в чёрно-белый растр для термопринтера (Pillow).

Размер этикетки и разрешение задаются настройками; по умолчанию 50x30 мм при 300 dpi
(Niimbot B1 Pro: головка 48 мм = 576 точек). Содержимое: метка, штрихкод Code 39 метки,
серийник кассеты, серия, тип ленты и дата инициализации.
"""
import os

C39 = {'0': 'nnnwwnwnn', '1': 'wnnwnnnnw', '2': 'nnwwnnnnw', '3': 'wnwwnnnnn', '4': 'nnnwwnnnw',
       '5': 'wnnwwnnnn', '6': 'nnwwwnnnn', '7': 'nnnwnnwnw', '8': 'wnnwnnwnn', '9': 'nnwwnnwnn',
       'A': 'wnnnnwnnw', 'B': 'nnwnnwnnw', 'C': 'wnwnnwnnn', 'D': 'nnnnwwnnw', 'E': 'wnnnwwnnn',
       'F': 'nnwnwwnnn', 'G': 'nnnnnwwnw', 'H': 'wnnnnwwnn', 'I': 'nnwnnwwnn', 'J': 'nnnnwwwnn',
       'K': 'wnnnnnnww', 'L': 'nnwnnnnww', 'M': 'wnwnnnnwn', 'N': 'nnnnwnnww', 'O': 'wnnnwnnwn',
       'P': 'nnwnwnnwn', 'Q': 'nnnnnnwww', 'R': 'wnnnnnwwn', 'S': 'nnwnnnwwn', 'T': 'nnnnwnwwn',
       'U': 'wwnnnnnnw', 'V': 'nwwnnnnnw', 'W': 'wwwnnnnnn', 'X': 'nwnnwnnnw', 'Y': 'wwnnwnnnn',
       'Z': 'nwwnwnnnn', '-': 'nwnnnnwnw', '.': 'wwnnnnwnn', ' ': 'nwwnnnwnn', '*': 'nwnnwnwnn'}

WIDE = 2.5          # отношение широкой полосы к узкой


def code39_text(text):
    """Привести текст к символам Code 39 (прочие заменяются на '-')."""
    return ''.join(c if c in C39 and c != '*' else '-' for c in str(text).upper())


def code39_bars(text, width):
    """Список (x0, x1) чёрных полос штрихкода, растянутых на width точек."""
    s = '*' + code39_text(text) + '*'
    units = sum(sum(WIDE if k == 'w' else 1 for k in C39[c]) for c in s) + (len(s) - 1)
    unit = width / units
    x, bars = 0.0, []
    for ch in s:
        for i, k in enumerate(C39[ch]):
            w = unit * (WIDE if k == 'w' else 1)
            if i % 2 == 0:
                bars.append((x, x + w))
            x += w
        x += unit
    return bars


def mm_to_px(mm, dpi):
    return int(round(mm * dpi / 25.4))


def _font(kind, size):
    from PIL import ImageFont
    win = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')
    names = {'reg': ('arial.ttf', 'DejaVuSans.ttf'), 'bold': ('arialbd.ttf', 'DejaVuSans-Bold.ttf'),
             'mono': ('consola.ttf', 'DejaVuSansMono.ttf')}[kind]
    for n in names:
        for p in (os.path.join(win, n), n):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                pass
    return ImageFont.load_default()


def render_label(label, serial, series, date="", media="LTO-6", width_mm=50.0, height_mm=30.0, dpi=300, head_px=576):
    """Нарисовать этикетку. Возвращает PIL.Image режима '1' (чёрный = 0).

    Ширина картинки - поперёк головки (не больше head_px, кратна 8), высота - вдоль подачи.
    """
    from PIL import Image, ImageDraw
    W = min(mm_to_px(width_mm, dpi), head_px) // 8 * 8
    H = mm_to_px(height_mm, dpi)
    if W < 160 or H < 120:
        raise ValueError("этикетка слишком мала: %.0fx%.0f мм" % (width_mm, height_mm))
    im = Image.new('1', (W, H), 1)
    d = ImageDraw.Draw(im)
    k = W / 576.0                    # масштаб относительно базовой раскладки 576x354
    m = int(30 * k)                  # поля
    top = int(20 * k)
    # шапка: катушка, HOVA, серия
    r = int(17 * k)
    cx, cy = m - int(6 * k) + r, top + int(18 * k)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=0, width=max(2, int(5 * k)))
    rr = max(2, int(5 * k))
    d.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=0)
    d.text((cx + r + int(12 * k), cy), 'HOVA', font=_font('bold', int(34 * k)), fill=0, anchor='lm')
    ft = _font('reg', int(28 * k))
    ser = ('серия ' + series) if series else ''
    if ser:
        d.text((W - m, cy), ser, font=ft, fill=0, anchor='rm')
    # метка: крупно, шрифт подбирается под ширину
    size = int(98 * k)
    fl = _font('bold', size)
    while size > 20 and d.textlength(label, font=fl) > W - 2 * m:
        size -= 4
        fl = _font('bold', size)
    base = cy + int(50 * k) + int(size * 0.75)
    d.text((W // 2, base), label, font=fl, fill=0, anchor='ms')
    # штрихкод: от метки до линии внизу
    by0 = base + int(16 * k)
    foot = H - int(82 * k)
    for x0, x1 in code39_bars(label, W - 2 * m):
        d.rectangle((m + x0, by0, m + max(x1 - 1, x0), foot - int(18 * k)), fill=0)
    d.line((m, foot, W - m, foot), fill=0, width=max(1, int(2 * k)))
    fs = _font('mono', int(32 * k))
    d.text((m, H - int(40 * k)), serial or '', font=fs, fill=0, anchor='lm')
    right = ' · '.join(x for x in (media, date[:10]) if x)
    if right:
        d.text((W - m, H - int(40 * k)), right, font=ft, fill=0, anchor='rm')
    return im

# -*- coding: utf-8 -*-
"""Состояние привода: INQUIRY, TapeAlert, статистика (log page 0x14), температура, MAM кассеты.

Разбор байтов общий с tape_diag.py. Источник сырых данных - объект с методами
inquiry(), log_page(n) -> bytes|None, mam_bytes() -> bytes|None (реализует SptiTape).
"""
import time

import tape_diag as td

CLEAN_FLAGS = {20: "нужна чистка СЕЙЧАС", 21: "пора чистить (периодически)",
               22: "чистящая кассета израсходована", 23: "недопустимая чистящая кассета"}

# страница 0x14 (SSC device statistics), коды параметров подтверждены счётчиками из отчётов
STATS = {0: "loads", 1: "cleaning_ops", 2: "power_on_hours", 3: "motion_hours", 4: "meters"}

MAM_FIELDS = {"0x0401": "serial", "0x0003": "load_count", "0x0220": "mib_written", "0x0221": "mib_read",
              "0x0000": "mib_remaining", "0x0001": "mib_max", "0x0801": "app", "0x0400": "manufacturer"}


def build_status(dev):
    inq = dev.inquiry()
    st = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "drive": inq, "tapealert": [], "stats": {},
          "temperature": None, "cartridge": None}

    d = dev.log_page(0x2E)
    if d:
        st["tapealert"] = td.parse_tapealert(d)

    d = dev.log_page(0x14)
    if d:
        for p in td.parse_log_page(d)["params"]:
            if p["code"] in STATS and "value" in p:
                st["stats"][STATS[p["code"]]] = p["value"]

    d = dev.log_page(0x0D)
    if d:
        for p in td.parse_log_page(d)["params"]:
            if p["code"] == 0 and "value" in p:
                st["temperature"] = p["value"]

    d = dev.mam_bytes()
    if d:
        cart = {}
        for m in td.parse_mam(d):
            if m["id"] in MAM_FIELDS:
                cart[MAM_FIELDS[m["id"]]] = m["value"]
        st["cartridge"] = cart or None
    if st["cartridge"]:
        from . import tapehealth
        try:
            st["health"] = tapehealth.collect(dev, st["tapealert"])
        except Exception:
            st["health"] = None
    return st


def alerts(st):
    """Список понятных предупреждений по состоянию."""
    out = []
    for f in st["tapealert"]:
        out.append("TapeAlert %d: %s" % (f["flag"], CLEAN_FLAGS.get(f["flag"], f["name"])))
    return out


def format_status(st):
    d = st["drive"]
    lines = ["Привод: %s %s, прошивка %s, серийник %s" % (d.get("vendor"), d.get("product"),
                                                         d.get("revision"), d.get("serial"))]
    s = st["stats"]
    lines.append("Загрузок кассет: %s, чисток: %s, часов работы: %s, часов движения ленты: %s, температура: %s"
                 % (s.get("loads"), s.get("cleaning_ops"), s.get("power_on_hours"),
                    s.get("motion_hours"), st["temperature"]))
    lines.append("TapeAlert: " + ("; ".join(alerts(st)) if st["tapealert"] else "активных флагов нет"))
    c = st["cartridge"]
    if c:
        lines.append("Кассета %s: загрузок %s, записано за жизнь %s МиБ, прочитано %s МиБ, "
                     "свободно %s из %s МиБ, приложение %s"
                     % (c.get("serial"), c.get("load_count"), c.get("mib_written"), c.get("mib_read"),
                        c.get("mib_remaining"), c.get("mib_max"), c.get("app") or "-"))
    else:
        lines.append("Кассета: нет данных (не загружена?)")
    return lines

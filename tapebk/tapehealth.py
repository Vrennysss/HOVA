# -*- coding: utf-8 -*-
"""Здоровье кассеты (аналог SMART): разбор лог-страниц привода и оценка по ним.

Источники (всё read-only, LOG SENSE):
  0x17 Volume Statistics - счётчики привода ПО ЭТОЙ КАССЕТЕ (монтирования, повторы записи/чтения,
                           неисправимые ошибки, прошло МиБ за жизнь). Главный источник.
  0x02 / 0x03            - счётчики ошибок записи/чтения привода (ECC); у привода, не у кассеты,
                           и обнуляются при выключении, поэтому берём как разность от прошлого снимка.
  0x2E TapeAlert         - флаги носителя (4-8, 15, 18, 19, 51-54).
Коды параметров 0x17 взяты из SSC-4 (T10); у разных прошивок набор отличается, поэтому
сырые параметры сохраняются целиком (raw), а разбор берёт только известные коды.
НА ПРИВОДЕ HPE 6250 НЕ ПРОВЕРЕНО: сверить с `tape_diag` при вставленной кассете.
"""
import tape_diag as td

VOL = {1: "mounts", 2: "datasets_written", 3: "write_retries", 4: "write_unrecovered", 5: "write_suspended",
       6: "write_fatal_suspended", 7: "datasets_read", 8: "read_retries", 9: "read_unrecovered",
       10: "read_suspended", 11: "read_fatal_suspended", 12: "last_write_unrecovered", 13: "last_read_unrecovered",
       14: "last_mib_written", 15: "last_mib_read", 16: "life_mib_written", 17: "life_mib_read",
       22: "native_capacity_mib", 23: "used_capacity_mib"}
ERR = {0: "corrected_nodelay", 1: "corrected_delay", 2: "rewrites", 3: "errors_corrected", 4: "correction_runs",
       5: "bytes_processed", 6: "uncorrected"}

MEDIA_BAD = {4: "проблемы с носителем", 5: "сбой чтения", 6: "сбой записи", 8: "лента не для данных",
             14: "обрыв ленты", 15: "сбой памяти кассеты (MAM)", 18: "повреждён каталог ленты",
             52: "сбой записи системной области", 53: "сбой чтения системной области", 54: "нет начала данных"}
MEDIA_WARN = {1: "предупреждение чтения", 2: "предупреждение записи", 7: "ресурс ленты на исходе",
              13: "ленту едва не порвало", 19: "ресурс ленты почти выработан", 51: "каталог ленты недействителен"}

# пороги: доля повторов записи/чтения от числа записанных/прочитанных наборов данных
RETRY_WARN = 0.005
RETRY_BAD = 0.03
WEAR_PASSES_WARN = 150


def _params(dev, page, names):
    d = dev.log_page(page)
    if not d:
        return None
    out, raw = {}, {}
    for p in td.parse_log_page(d)["params"]:
        if "value" in p:
            raw[p["code"]] = p["value"]
            if p["code"] in names:
                out[names[p["code"]]] = p["value"]
    return {"parsed": out, "raw": raw}


def collect(dev, tapealert=None):
    """Снять показатели здоровья кассеты в приводе. -> dict (или None, если привод ничего не отдал)."""
    h = {"volume": None, "write_err": None, "read_err": None, "media_flags": [], "raw": {}}
    for key, page, names in (("volume", 0x17, VOL), ("write_err", 0x02, ERR), ("read_err", 0x03, ERR)):
        try:
            r = _params(dev, page, names)
        except Exception:
            r = None
        if r:
            h[key] = r["parsed"] or None
            h["raw"]["0x%02X" % page] = r["raw"]
    if tapealert is None:
        try:
            d = dev.log_page(0x2E)
            tapealert = td.parse_tapealert(d) if d else []
        except Exception:
            tapealert = []
    h["media_flags"] = [f["flag"] for f in tapealert if f["flag"] in MEDIA_BAD or f["flag"] in MEDIA_WARN]
    if h["volume"] is None and h["write_err"] is None and h["read_err"] is None and not h["media_flags"]:
        return None
    return h


def delta(cur, prev):
    """Прирост счётчиков 0x02/0x03 относительно прошлого снимка (после выключения привода счётчик меньше -> берём как есть)."""
    out = {}
    for k in ("write_err", "read_err"):
        c, p = (cur or {}).get(k) or {}, (prev or {}).get(k) or {}
        out[k] = {n: (v - p.get(n, 0) if v >= p.get(n, 0) else v) for n, v in c.items()}
    return out


def assess(h, passes=0, prev=None):
    """Оценка: {level: ok|warn|bad|unknown, reasons: [..], retry_write, retry_read}."""
    reasons, level = [], "ok"

    def bump(lv, text):
        nonlocal level
        reasons.append(text)
        if lv == "bad" or (lv == "warn" and level != "bad"):
            level = lv

    if not h:
        return {"level": "unknown", "reasons": ["привод не отдал показатели"], "retry_write": None, "retry_read": None}
    v = h.get("volume") or {}
    for f in h.get("media_flags", []):
        if f in MEDIA_BAD:
            bump("bad", "TapeAlert %d: %s" % (f, MEDIA_BAD[f]))
        else:
            bump("warn", "TapeAlert %d: %s" % (f, MEDIA_WARN[f]))
    if v.get("write_unrecovered"):
        bump("bad", "неисправимых ошибок записи: %d" % v["write_unrecovered"])
    if v.get("read_unrecovered"):
        bump("bad", "неисправимых ошибок чтения: %d" % v["read_unrecovered"])
    rw = rr = None
    if v.get("datasets_written"):
        rw = (v.get("write_retries") or 0) / v["datasets_written"]
        if rw >= RETRY_BAD:
            bump("bad", "повторов записи %.2f %% наборов данных" % (rw * 100))
        elif rw >= RETRY_WARN:
            bump("warn", "повторов записи %.2f %% наборов данных" % (rw * 100))
    if v.get("datasets_read"):
        rr = (v.get("read_retries") or 0) / v["datasets_read"]
        if rr >= RETRY_BAD:
            bump("bad", "повторов чтения %.2f %% наборов данных" % (rr * 100))
        elif rr >= RETRY_WARN:
            bump("warn", "повторов чтения %.2f %% наборов данных" % (rr * 100))
    # тренд: доля повторов выросла вдвое и выше порога/10
    pv = (prev or {}).get("volume") or {}
    if rw is not None and pv.get("datasets_written"):
        pw = (pv.get("write_retries") or 0) / pv["datasets_written"]
        if rw > max(2 * pw, RETRY_WARN / 5) and level == "ok":
            bump("warn", "доля повторов записи растёт (%.3f %% -> %.3f %%)" % (pw * 100, rw * 100))
    wu = (h.get("write_err") or {}).get("uncorrected") or (h.get("read_err") or {}).get("uncorrected")
    if wu:
        bump("bad", "счётчик привода: неисправленных ошибок %d" % wu)
    if passes and passes >= WEAR_PASSES_WARN:
        bump("warn", "использовано %d раз" % passes)
    if not v and level == "ok":
        reasons.append("страница Volume Statistics не получена: оценка по TapeAlert и счётчикам привода")
    return {"level": level, "reasons": reasons, "retry_write": rw, "retry_read": rr}


def format_health(h, a):
    lines = []
    v = (h or {}).get("volume") or {}
    names = {"ok": "в порядке", "warn": "внимание", "bad": "ПЛОХО", "unknown": "нет данных"}
    lines.append("Здоровье кассеты: %s%s" % (names[a["level"]], ("  (" + "; ".join(a["reasons"]) + ")") if a["reasons"] else ""))
    if v:
        lines.append("  монтирований %s, наборов записано %s (повторов %s, неисправимых %s), прочитано %s (повторов %s, неисправимых %s)"
                     % (v.get("mounts"), v.get("datasets_written"), v.get("write_retries"), v.get("write_unrecovered"),
                        v.get("datasets_read"), v.get("read_retries"), v.get("read_unrecovered")))
    return lines

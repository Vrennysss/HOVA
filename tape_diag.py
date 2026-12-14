#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tape_diag.py - диагностика ленточного привода (LTO-6, HPE Ultrium 6250 FC) на Windows.

ТОЛЬКО ЧТЕНИЕ: используются команды INQUIRY, TEST UNIT READY, LOG SENSE, READ ATTRIBUTE.
Ничего не пишется на ленту, лента не перематывается и не выгружается.

Запуск (от имени администратора, пока привод не занят другим ПО):
    python tape_diag.py
    python tape_diag.py --device \\\\.\\Tape0 --out tape_report.json
    python tape_diag.py --list        # только показать найденные привода

Результат: tape_report.json (пришлите его) + краткая сводка на экране.
Нужен Python 3.8+ (ничего устанавливать через pip не требуется).
"""
import argparse
import ctypes
import datetime
import json
import os
import sys

# ----------------------------------------------------------------------------
# Справочники
# ----------------------------------------------------------------------------
TAPEALERT = {
    1: "Read warning", 2: "Write warning", 3: "Hard error", 4: "Media",
    5: "Read failure", 6: "Write failure", 7: "Media life",
    8: "Not data grade", 9: "Write protect", 10: "No removal",
    11: "Cleaning media", 12: "Unsupported format",
    13: "Recoverable snapping of tape", 14: "Unrecoverable snapping of tape",
    15: "Memory chip in cartridge failure", 16: "Forced eject",
    17: "Read only format", 18: "Tape directory corrupted",
    19: "Nearing media life", 20: "CLEAN NOW", 21: "CLEAN PERIODIC",
    22: "Expired cleaning media", 23: "Invalid cleaning tape",
    24: "Retention requested", 25: "Dual port interface error",
    26: "Cooling fan failure", 27: "Power supply failure",
    28: "Power consumption", 29: "Drive maintenance",
    30: "Hardware A", 31: "Hardware B", 32: "Interface",
    33: "Eject media", 34: "Firmware download failed",
    35: "Drive humidity", 36: "Drive temperature", 37: "Drive voltage",
    38: "Predictive failure", 39: "Diagnostics required",
    51: "Tape directory invalid at unload", 52: "Tape system area write failure",
    53: "Tape system area read failure", 54: "No start of data",
    55: "Loading failure", 56: "Unrecoverable unload failure",
    57: "Automation interface failure", 58: "Firmware failure",
    59: "WORM medium integrity check failed", 60: "WORM medium overwrite attempted",
}

LOG_PAGE_NAMES = {
    0x00: "Supported log pages", 0x02: "Write error counters",
    0x03: "Read error counters", 0x0C: "Sequential-access device",
    0x0D: "Temperature", 0x11: "DT device status", 0x12: "TapeAlert response",
    0x14: "Device statistics", 0x17: "Volume statistics",
    0x18: "Protocol specific port", 0x1B: "Data compression",
    0x2E: "TapeAlert", 0x30: "Tape usage (vendor)",
    0x31: "Tape capacity (vendor)", 0x32: "Data compression (vendor)",
}

# Страницы, которые безопасно читать и сохранять "как есть"
LOG_PAGES_TO_DUMP = [0x02, 0x03, 0x0C, 0x0D, 0x11, 0x14, 0x17, 0x18, 0x1B,
                     0x2E, 0x30, 0x31, 0x32]

MAM_NAMES = {
    0x0000: "Remaining capacity in partition (MiB)",
    0x0001: "Maximum capacity in partition (MiB)",
    0x0002: "TapeAlert flags",
    0x0003: "Load count",
    0x0004: "MAM space remaining",
    0x0005: "Assigning organization (cartridge)",
    0x0006: "Formatted density code",
    0x0007: "Initialization count",
    0x0009: "Volume change reference",
    0x020A: "Device vendor/serial at last load",
    0x020B: "Device vendor/serial at last load - 1",
    0x020C: "Device vendor/serial at last load - 2",
    0x020D: "Device vendor/serial at last load - 3",
    0x0220: "Total MiB written in medium life",
    0x0221: "Total MiB read in medium life",
    0x0222: "Total MiB written in current/last load",
    0x0223: "Total MiB read in current/last load",
    0x0224: "Logical position of first encrypted block",
    0x0225: "Logical position of first unencrypted block after first encrypted",
    0x0400: "Medium manufacturer",
    0x0401: "Medium serial number",
    0x0402: "Medium length (m)",
    0x0403: "Medium width (0.1 mm)",
    0x0404: "Assigning organization",
    0x0405: "Medium density code",
    0x0406: "Medium manufacture date",
    0x0407: "MAM capacity",
    0x0408: "Medium type",
    0x0409: "Medium type information",
    0x0800: "Application vendor",
    0x0801: "Application name",
    0x0802: "Application version",
    0x0803: "User medium text label",
    0x0804: "Date and time last written",
    0x0805: "Text localization identifier",
    0x0806: "Barcode",
    0x0807: "Owning host textual name",
    0x0808: "Media pool",
    0x080B: "Application format version",
    0x0820: "Volume coherency information",
    0x1623: "Volume lock state (vendor)",
}

# ----------------------------------------------------------------------------
# Низкоуровневый SCSI pass-through (Windows)
# ----------------------------------------------------------------------------
IOCTL_SCSI_PASS_THROUGH_DIRECT = 0x4D014
SCSI_IOCTL_DATA_OUT = 0
SCSI_IOCTL_DATA_IN = 1
SCSI_IOCTL_DATA_UNSPECIFIED = 2

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 1
FILE_SHARE_WRITE = 2
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class SPTD(ctypes.Structure):
    _fields_ = [
        ("Length", ctypes.c_ushort),
        ("ScsiStatus", ctypes.c_ubyte),
        ("PathId", ctypes.c_ubyte),
        ("TargetId", ctypes.c_ubyte),
        ("Lun", ctypes.c_ubyte),
        ("CdbLength", ctypes.c_ubyte),
        ("SenseInfoLength", ctypes.c_ubyte),
        ("DataIn", ctypes.c_ubyte),
        ("DataTransferLength", ctypes.c_ulong),
        ("TimeOutValue", ctypes.c_ulong),
        ("DataBuffer", ctypes.c_void_p),
        ("SenseInfoOffset", ctypes.c_ulong),
        ("Cdb", ctypes.c_ubyte * 16),
    ]


class SPTD_WITH_SENSE(ctypes.Structure):
    _fields_ = [
        ("sptd", SPTD),
        ("Filler", ctypes.c_ulong),
        ("Sense", ctypes.c_ubyte * 64),
    ]


def open_device(path):
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = ctypes.c_void_p
    h = k32.CreateFileW(path, GENERIC_READ | GENERIC_WRITE,
                        FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                        OPEN_EXISTING, 0, None)
    if h is None or h == INVALID_HANDLE_VALUE:
        raise OSError("не удалось открыть %s (код %d)" %
                      (path, ctypes.GetLastError()))
    return h


def close_device(h):
    ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(h))


def parse_sense(sense):
    code = sense[0] & 0x7F
    if code in (0x70, 0x71):
        return {"key": sense[2] & 0x0F, "asc": sense[12], "ascq": sense[13]}
    if code in (0x72, 0x73):
        return {"key": sense[1] & 0x0F, "asc": sense[2], "ascq": sense[3]}
    return None


def scsi(handle, cdb, data_len=0, direction=SCSI_IOCTL_DATA_IN, timeout=30):
    """Возвращает (scsi_status, data_bytes, sense_dict_or_None)."""
    k32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(max(data_len, 1))
    s = SPTD_WITH_SENSE()
    s.sptd.Length = ctypes.sizeof(SPTD)
    s.sptd.CdbLength = len(cdb)
    s.sptd.SenseInfoLength = 64
    s.sptd.DataIn = direction if data_len else SCSI_IOCTL_DATA_UNSPECIFIED
    s.sptd.DataTransferLength = data_len
    s.sptd.TimeOutValue = timeout
    s.sptd.DataBuffer = ctypes.addressof(buf) if data_len else None
    s.sptd.SenseInfoOffset = SPTD_WITH_SENSE.Sense.offset
    for i, b in enumerate(cdb):
        s.sptd.Cdb[i] = b
    returned = ctypes.c_ulong(0)
    ok = k32.DeviceIoControl(ctypes.c_void_p(handle),
                             IOCTL_SCSI_PASS_THROUGH_DIRECT,
                             ctypes.byref(s), ctypes.sizeof(s),
                             ctypes.byref(s), ctypes.sizeof(s),
                             ctypes.byref(returned), None)
    if not ok:
        raise OSError("DeviceIoControl: код ошибки %d" % ctypes.GetLastError())
    sense = None
    if s.sptd.ScsiStatus != 0:
        sense = parse_sense(bytes(s.Sense))
    return s.sptd.ScsiStatus, bytes(buf.raw[:data_len]), sense


# ----------------------------------------------------------------------------
# Разбор данных (чистые функции, не зависят от Windows)
# ----------------------------------------------------------------------------
def ascii_clean(b):
    return b.decode("ascii", errors="replace").replace("\x00", " ").strip()


def parse_inquiry(data):
    if len(data) < 36:
        return {}
    return {
        "peripheral_device_type": data[0] & 0x1F,
        "vendor": ascii_clean(data[8:16]),
        "product": ascii_clean(data[16:32]),
        "revision": ascii_clean(data[32:36]),
    }


def parse_vpd_serial(data):
    if len(data) < 4:
        return None
    ln = data[3]
    return ascii_clean(data[4:4 + ln])


def parse_log_page(data):
    """Универсальный разбор лог-страницы: список параметров."""
    if len(data) < 4:
        return {"page": None, "params": []}
    page = data[0] & 0x3F
    plen = (data[2] << 8) | data[3]
    end = min(4 + plen, len(data))
    pos = 4
    params = []
    while pos + 4 <= end:
        code = (data[pos] << 8) | data[pos + 1]
        ctrl = data[pos + 2]
        ln = data[pos + 3]
        val = data[pos + 4:pos + 4 + ln]
        item = {"code": code, "control": ctrl, "length": ln}
        if 0 < ln <= 8:
            item["value"] = int.from_bytes(val, "big")
        else:
            item["hex"] = val.hex()
        params.append(item)
        pos += 4 + ln
    return {"page": page, "params": params}


def parse_tapealert(data):
    parsed = parse_log_page(data)
    active = []
    for p in parsed["params"]:
        if p.get("value", 0) & 1 and 1 <= p["code"] <= 64:
            active.append({"flag": p["code"],
                           "name": TAPEALERT.get(p["code"], "flag %d" % p["code"])})
    return active


def parse_mam(data):
    """Разбор ответа READ ATTRIBUTE (service action 0 - attribute values)."""
    out = []
    if len(data) < 4:
        return out
    total = int.from_bytes(data[0:4], "big")
    end = min(4 + total, len(data))
    pos = 4
    while pos + 5 <= end:
        aid = (data[pos] << 8) | data[pos + 1]
        flags = data[pos + 2]
        fmt = flags & 0x03          # 0 binary, 1 ascii, 2 text
        ln = (data[pos + 3] << 8) | data[pos + 4]
        raw = data[pos + 5:pos + 5 + ln]
        item = {"id": "0x%04X" % aid, "name": MAM_NAMES.get(aid, "attribute"),
                "format": ["binary", "ascii", "text", "reserved"][fmt],
                "read_only": bool(flags & 0x80)}
        if fmt in (1, 2):
            item["value"] = ascii_clean(raw)
        elif ln <= 8:
            item["value"] = int.from_bytes(raw, "big")
        else:
            item["value"] = raw.hex()
        out.append(item)
        pos += 5 + ln
    return out


# ----------------------------------------------------------------------------
# Команды
# ----------------------------------------------------------------------------
def cmd_inquiry(h):
    st, data, sense = scsi(h, [0x12, 0, 0, 0, 96, 0], 96)
    res = parse_inquiry(data) if st == 0 else {"error": sense}
    try:
        st2, d2, _ = scsi(h, [0x12, 1, 0x80, 0, 252, 0], 252)
        if st2 == 0:
            res["serial"] = parse_vpd_serial(d2)
    except OSError:
        pass
    return res


def cmd_tur(h, tries=4):
    """TEST UNIT READY с повтором: первая команда после загрузки кассеты даёт UNIT ATTENTION (6/0x28)."""
    import time
    first = None
    for i in range(tries):
        st, _, sense = scsi(h, [0x00, 0, 0, 0, 0, 0], 0)
        if i == 0:
            first = sense
        if st == 0:
            return {"ready": True, "sense": None, "attempts": i + 1, "first_sense": first}
        time.sleep(1)
    return {"ready": False, "sense": sense, "attempts": tries, "first_sense": first}


def cmd_log_sense(h, page, alloc=0x8000):
    cdb = [0x4D, 0, 0x40 | page, 0, 0, 0, 0, (alloc >> 8) & 0xFF, alloc & 0xFF, 0]
    st, data, sense = scsi(h, cdb, alloc)
    if st != 0:
        return None, sense
    return data, None


def cmd_read_attributes(h, alloc=0x8000):
    cdb = [0x8C, 0x00, 0, 0, 0, 0, 0, 0, 0, 0,
           (alloc >> 24) & 0xFF, (alloc >> 16) & 0xFF,
           (alloc >> 8) & 0xFF, alloc & 0xFF, 0, 0]
    st, data, sense = scsi(h, cdb, alloc)
    if st != 0:
        return None, sense
    return data, None


def collect(path):
    h = open_device(path)
    try:
        rep = {"device_path": path,
               "collected_at": datetime.datetime.now().isoformat(timespec="seconds"),
               "inquiry": cmd_inquiry(h),
               "unit_ready": cmd_tur(h)}

        # Список поддерживаемых лог-страниц
        data, err = cmd_log_sense(h, 0x00)
        supported = []
        if data:
            n = (data[2] << 8) | data[3]
            supported = list(data[4:4 + n])
        rep["supported_log_pages"] = ["0x%02X" % p for p in supported]

        # TapeAlert
        rep["tapealert_active"] = []
        if 0x2E in supported or not supported:
            data, err = cmd_log_sense(h, 0x2E)
            if data:
                rep["tapealert_active"] = parse_tapealert(data)
            else:
                rep["tapealert_error"] = err

        # Прочие страницы "как есть"
        pages = {}
        for p in LOG_PAGES_TO_DUMP:
            if supported and p not in supported:
                continue
            data, err = cmd_log_sense(h, p)
            key = "0x%02X %s" % (p, LOG_PAGE_NAMES.get(p, ""))
            if data:
                pr = parse_log_page(data)
                pr["raw_hex"] = data[:4 + ((data[2] << 8) | data[3])].hex()
                pages[key.strip()] = pr
            else:
                pages[key.strip()] = {"error": err}
        rep["log_pages"] = pages

        # MAM кассеты (если лента загружена)
        data, err = cmd_read_attributes(h)
        if data:
            rep["mam"] = parse_mam(data)
        else:
            rep["mam"] = []
            rep["mam_error"] = err
        return rep
    finally:
        close_device(h)


def summary(rep):
    inq = rep.get("inquiry", {})
    print("=" * 60)
    print("Привод:   %s %s  (прошивка %s)" %
          (inq.get("vendor"), inq.get("product"), inq.get("revision")))
    print("Серийный: %s" % inq.get("serial"))
    print("Готов:    %s" % ("да" if rep["unit_ready"]["ready"] else
                            "нет (лента не загружена или привод занят) %s" %
                            rep["unit_ready"]["sense"]))
    print("Лог-страниц поддерживается: %d" % len(rep.get("supported_log_pages", [])))
    ta = rep.get("tapealert_active", [])
    if ta:
        print("TapeAlert - АКТИВНЫЕ флаги:")
        for f in ta:
            print("   [%d] %s" % (f["flag"], f["name"]))
    else:
        print("TapeAlert: активных флагов нет")
    mam = {m["id"]: m["value"] for m in rep.get("mam", [])}
    if mam:
        print("-" * 60)
        print("Кассета (MAM):")
        for aid in ("0x0401", "0x0400", "0x0806", "0x0003", "0x0220", "0x0221",
                    "0x0000", "0x0001", "0x0803", "0x0804", "0x0801", "0x0408"):
            if aid in mam:
                print("   %-42s %s" % (MAM_NAMES.get(int(aid, 16), aid), mam[aid]))
    else:
        print("MAM кассеты недоступен (лента не загружена? %s)" %
              rep.get("mam_error"))
    print("=" * 60)


def find_devices():
    found = []
    for i in range(0, 10):
        p = r"\\.\Tape%d" % i
        try:
            h = open_device(p)
            close_device(h)
            found.append(p)
        except OSError:
            pass
    return found


def main():
    ap = argparse.ArgumentParser(description="Read-only диагностика LTO привода")
    ap.add_argument("--device", help=r"путь вида \\.\Tape0 (по умолчанию - первый найденный)")
    ap.add_argument("--out", default="tape_report.json")
    ap.add_argument("--list", action="store_true", help="только список приводов")
    a = ap.parse_args()

    if os.name != "nt":
        print("Скрипт предназначен для Windows (нужен SCSI pass-through).")
        return 2
    devs = [a.device] if a.device else find_devices()
    if a.list or not devs:
        print("Найденные ленточные устройства:", devs or "нет")
        if not devs:
            print("Проверьте драйвер HPE и что привод виден в диспетчере устройств "
                  "(Ленточные накопители). Запускайте от имени администратора.")
        return 0 if devs else 1
    rep = collect(devs[0])
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)
    summary(rep)
    print("Полный отчёт сохранён:", os.path.abspath(a.out))
    return 0


if __name__ == "__main__":
    rc = main()
    if getattr(sys, "frozen", False) and len(sys.argv) == 1:
        # exe запущен двойным щелчком: не закрывать окно сразу
        input("\nГотово. Нажмите Enter для выхода...")
    sys.exit(rc)

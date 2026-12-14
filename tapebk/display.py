# -*- coding: utf-8 -*-
"""Мост к внешнему монитору на ESP32 + круглый экран GC9A01 (USB, COM-порт).

HOVA раз в полсекунды шлёт в порт одну строку JSON (кадр состояния), прошивка из `firmware/hova_display`
рисует по ней экран. Односторонний канал: от монитора ничего не нужно. Сеть не открывается,
API остаётся на 127.0.0.1.

Поля кадра (короткие имена, чтобы строка была короче 200 байт):
  v   версия протокола (1)
  m   режим: idle | nocart | write | verify | restore | scan | init | busy | needs_tape | failed | done | offline | error
  p   процент выполнения 0..100 (или -1, если нет)
  s   скорость, МиБ/с
  t   температура привода, C (или -1)
  f   свободно на кассете, % (или -1)
  l   метка кассеты (ASCII, до 12 символов)
  a   число активных флагов TapeAlert
  i,n номер сеанса и их число (запись/проверка), 0 если нет
  e   осталось секунд до конца (или -1)
  d   записано/прочитано, ГиБ
  th  шаблон экрана: 0 кольцо, 1 бобины, 2 радар, 3 график, 4 ёмкость, 5 по кругу (задаёт HOVA)
  g   (необязательно) короткий текст для экрана (ASCII)
"""
import json
import threading
import time

PROTOCOL = 1
KNOWN_VID = {0x10C4: "CP210x", 0x1A86: "CH340", 0x0403: "FTDI", 0x303A: "Espressif"}
GIB = 1024 ** 3
MIB = 1024 ** 2

JOB_MODES = {"write": "write", "verify": "verify", "restore": "restore", "restore_test": "restore", "init": "init",
             "plan": "scan", "readprofile": "scan"}


def ascii_text(s, n):
    """Экран без кириллицы: оставляем печатный ASCII, остальное заменяем на '?'."""
    out = "".join(c if 32 <= ord(c) < 127 else "?" for c in str(s or ""))
    return out[:n]


def build_frame(telemetry, job, now=None):
    """Кадр по телеметрии привода и текущему (или только что завершённому) заданию. Чистая функция."""
    t = telemetry or {}
    cart = t.get("cartridge") or {}
    free, cap = cart.get("free_bytes"), cart.get("capacity_bytes")
    fp = round(free * 100 / cap) if free is not None and cap else -1
    temp = t.get("temperature")
    alerts = len(t.get("tapealert") or [])
    f = {"v": PROTOCOL, "m": "idle", "p": -1, "s": 0, "t": round(temp) if isinstance(temp, (int, float)) else -1,
         "f": fp, "l": ascii_text(cart.get("label") or cart.get("serial"), 12), "a": alerts, "i": 0, "n": 0, "e": -1, "d": 0}
    st = t.get("state")
    if st in ("offline", "error"):
        f["m"] = st
    elif st == "no_cartridge":
        f["m"] = "nocart"
    job = job or {}
    jstate = job.get("state")
    kind = job.get("kind")
    p = job.get("progress") or {}
    if jstate in ("queued", "running"):
        f["m"] = JOB_MODES.get(kind, "busy")
        if p.get("stage") == "scan":
            f["m"] = "scan"
        pct = p.get("percent")
        f["p"] = round(pct, 1) if isinstance(pct, (int, float)) else -1
        f["s"] = round(p.get("speed") or 0)
        done, total = p.get("done") or 0, p.get("total") or 0
        f["d"] = round(done / GIB, 1)
        if p.get("speed") and total and total > done:
            f["e"] = int((total - done) / (p["speed"] * MIB))
        if kind == "write":
            f["i"], f["n"] = p.get("session") or 0, 0
        elif kind == "verify":
            f["i"], f["n"] = (p.get("verify_index") or 0), (p.get("verify_of") or 0)
        if p.get("label"):
            f["l"] = ascii_text(p["label"], 12)
        if p.get("stage") == "scan":
            f["g"] = ascii_text("%d files" % (p.get("scan_files") or 0), 16)
    elif jstate in ("failed", "needs_tape", "done", "stopped"):
        # итог держим на экране несколько минут, потом возвращаемся к простою
        fin = job.get("finished_ts")
        fresh = fin is not None and (now or time.time()) - fin < 600
        if fresh:
            f["m"] = {"failed": "failed", "needs_tape": "needs_tape", "done": "done", "stopped": "done"}[jstate]
            f["p"] = 100 if jstate == "done" else f["p"]
    return f


def encode(frame):
    return (json.dumps(frame, separators=(",", ":")) + "\n").encode("ascii")


def list_ports():
    """Доступные COM-порты: [{port, desc, chip, likely}]."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    out = []
    for p in list_ports.comports():
        chip = KNOWN_VID.get(p.vid)
        out.append({"port": p.device, "desc": p.description or "", "chip": chip or "", "likely": bool(chip)})
    out.sort(key=lambda x: (not x["likely"], x["port"]))
    return out


def find_port(wanted):
    if wanted and wanted.lower() != "auto":
        return wanted
    for p in list_ports():
        if p["likely"]:
            return p["port"]
    return None


class DisplayBridge:
    """Поток: держит порт открытым и шлёт кадры. Сам переподключается, ошибки не роняют программу."""

    def __init__(self, app, opener=None):
        self.app = app
        self.opener = opener or self._open_serial
        self.stop = threading.Event()
        self.thread = None
        self.status = {"enabled": False, "connected": False, "port": None, "error": None, "frames": 0}
        self.last_job_end = None

    @staticmethod
    def _open_serial(port, baud):
        import serial
        s = serial.Serial()
        s.port, s.baudrate, s.timeout, s.write_timeout = port, baud, 0.2, 1.0
        s.dtr = False                                 # не сбрасывать ESP32 при открытии порта
        s.rts = False
        s.open()
        return s

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop.clear()
        self.thread = threading.Thread(target=self._run, daemon=True, name="display")
        self.thread.start()

    def close(self):
        self.stop.set()

    def _job_view(self):
        j = self.app.current
        if not j:
            return None
        d = {"state": j.state, "kind": j.kind, "progress": dict(j.progress)}
        if j.finished:
            if self.last_job_end is None or self.last_job_end[0] != j.id:
                self.last_job_end = (j.id, time.time())
            d["finished_ts"] = self.last_job_end[1]
        return d

    def frame(self):
        f = build_frame(self.app.telemetry_view(), self._job_view())
        f["th"] = int(getattr(self.app.cfg, "display_theme", 0) or 0)
        return f

    def _run(self):
        ser = None
        try:
            while not self.stop.is_set():
                cfg = self.app.cfg
                if not cfg.display_enabled:
                    self.status.update(enabled=False, connected=False, error=None)
                    if ser:
                        ser.close()
                        ser = None
                    self.stop.wait(2)
                    continue
                self.status["enabled"] = True
                if ser is None:
                    port = find_port(cfg.display_port)
                    if not port:
                        self.status.update(connected=False, port=None, error="порт монитора не найден")
                        self.stop.wait(3)
                        continue
                    try:
                        ser = self.opener(port, cfg.display_baud)
                        self.status.update(connected=True, port=port, error=None)
                    except Exception as e:           # порт занят, кабель вынули, нет pyserial
                        self.status.update(connected=False, port=port, error=str(e))
                        self.stop.wait(3)
                        continue
                try:
                    ser.write(encode(self.frame()))
                    self.status["frames"] += 1
                except Exception as e:
                    self.status.update(connected=False, error="потеряна связь: %s" % e)
                    try:
                        ser.close()
                    except Exception:
                        pass
                    ser = None
                    self.stop.wait(3)
                    continue
                self.stop.wait(0.5)
        finally:
            if ser:
                try:
                    ser.close()
                except Exception:
                    pass

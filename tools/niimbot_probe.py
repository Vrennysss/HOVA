"""Read-only probe of a Niimbot printer over a serial port (USB CDC or Bluetooth COM).

Usage:  python tools/niimbot_probe.py [COMn]
Without arguments lists serial ports and tries each one that looks like a printer.
Prints nothing on paper: only INFO / heartbeat / RFID queries.
Protocol: 55 55 | cmd | len | data | xor(cmd,len,data) | AA AA
"""
import sys
import time

import serial
import serial.tools.list_ports

INFO = {1: "density", 2: "label_type", 3: "auto_shutdown", 8: "device_type",
        9: "soft_version", 10: "battery", 11: "serial", 12: "hard_version"}


def packet(cmd: int, data: bytes = b"") -> bytes:
    x = cmd ^ len(data)
    for b in data:
        x ^= b
    return b"\x55\x55" + bytes([cmd, len(data)]) + data + bytes([x]) + b"\xaa\xaa"


def read_packet(ser, timeout=1.5):
    end = time.time() + timeout
    buf = b""
    while time.time() < end:
        buf += ser.read(ser.in_waiting or 1)
        i = buf.find(b"\x55\x55")
        if i >= 0 and len(buf) >= i + 4:
            n = buf[i + 3]
            if len(buf) >= i + 4 + n + 3:
                return buf[i + 2], buf[i + 4:i + 4 + n]
    return None


def ask(ser, cmd, data=b""):
    ser.reset_input_buffer()
    ser.write(packet(cmd, data))
    return read_packet(ser)


def probe(port):
    print(f"--- {port}")
    with serial.Serial(port, 115200, timeout=0.2, write_timeout=2) as ser:
        for key, name in INFO.items():
            r = ask(ser, 0x40, bytes([key]))
            if r is None:
                print(f"  {name:14s} нет ответа")
                continue
            cmd, d = r
            if name == "serial":
                val = d.hex() if not d.isascii() else d.decode()
            elif name in ("soft_version", "hard_version") and len(d) == 2:
                val = f"{d[0]}.{d[1]}"
            else:
                val = int.from_bytes(d, "big") if d else d.hex()
            print(f"  {name:14s} {val}   (cmd=0x{cmd:02x} raw={d.hex()})")
        r = ask(ser, 0xDC, b"\x01")
        print("  heartbeat     ", "нет ответа" if r is None else f"cmd=0x{r[0]:02x} raw={r[1].hex()}")
        r = ask(ser, 0x1A, b"\x01")
        print("  rfid(этикетки)", "нет ответа" if r is None else f"cmd=0x{r[0]:02x} raw={r[1].hex()}")


def main():
    ports = list(serial.tools.list_ports.comports())
    for p in ports:
        print(f"{p.device}: {p.description} [{p.hwid}]")
    targets = sys.argv[1:] or [p.device for p in ports]
    if not targets:
        print("COM-портов нет: принтер не определился как последовательное устройство.")
    for t in targets:
        try:
            probe(t)
        except Exception as e:
            print(f"  ошибка: {e}")


if __name__ == "__main__":
    main()

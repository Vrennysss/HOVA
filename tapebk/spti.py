# -*- coding: utf-8 -*-
"""Реальный привод через Windows SCSI pass-through (IOCTL_SCSI_PASS_THROUGH_DIRECT).

ВНИМАНИЕ: этот модуль ещё не проверялся на железе. Методы записи меняют ленту.
"""
import ctypes

from .device import TapeDevice, TapeError, TapeEOM, TapeFull, FILEMARK, EOD, BLOCK_SIZE

IOCTL_SCSI_PASS_THROUGH_DIRECT = 0x4D014
DATA_OUT, DATA_IN, DATA_NONE = 0, 1, 2

GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

LONG_TIMEOUT = 900


class SPTD(ctypes.Structure):
    _fields_ = [
        ("Length", ctypes.c_ushort), ("ScsiStatus", ctypes.c_ubyte),
        ("PathId", ctypes.c_ubyte), ("TargetId", ctypes.c_ubyte), ("Lun", ctypes.c_ubyte),
        ("CdbLength", ctypes.c_ubyte), ("SenseInfoLength", ctypes.c_ubyte),
        ("DataIn", ctypes.c_ubyte), ("DataTransferLength", ctypes.c_ulong),
        ("TimeOutValue", ctypes.c_ulong), ("DataBuffer", ctypes.c_void_p),
        ("SenseInfoOffset", ctypes.c_ulong), ("Cdb", ctypes.c_ubyte * 16),
    ]


class SPTD_WITH_SENSE(ctypes.Structure):
    _fields_ = [("sptd", SPTD), ("Filler", ctypes.c_ulong), ("Sense", ctypes.c_ubyte * 64)]


class Sense:
    """Разобранный sense: key, asc, ascq, флаги FILEMARK/EOM/ILI и информационное поле."""

    def __init__(self, raw):
        self.raw = bytes(raw[:32])
        code = raw[0] & 0x7F
        self.key = self.asc = self.ascq = 0
        self.filemark = self.eom = self.ili = False
        self.info = 0
        if code in (0x70, 0x71):
            self.filemark = bool(raw[2] & 0x80)
            self.eom = bool(raw[2] & 0x40)
            self.ili = bool(raw[2] & 0x20)
            self.key = raw[2] & 0x0F
            self.info = int.from_bytes(raw[3:7], "big")
            self.asc, self.ascq = raw[12], raw[13]
        elif code in (0x72, 0x73):
            self.key, self.asc, self.ascq = raw[1] & 0x0F, raw[2], raw[3]

    def __str__(self):
        flags = "".join(n for n, f in (("FM ", self.filemark), ("EOM ", self.eom), ("ILI ", self.ili)) if f)
        return "key=%X asc=%02X ascq=%02X %sinfo=%d raw=%s" % (
            self.key, self.asc, self.ascq, flags, self.info, self.raw.hex())


class SptiTape(TapeDevice):
    def __init__(self, path=r"\\.\Tape0", block_size=BLOCK_SIZE, require_media=True):
        """require_media=False: только открыть привод (состояние, журналы, температура читаются и без кассеты);
        есть ли кассета, показывает атрибут media (True / False / None - ещё загружается)."""
        self.block_size = block_size
        k32 = ctypes.windll.kernel32
        k32.CreateFileW.restype = ctypes.c_void_p
        h = k32.CreateFileW(path, GENERIC_READ | GENERIC_WRITE, 3, None, OPEN_EXISTING, 0, None)
        if h is None or h == INVALID_HANDLE_VALUE:
            raise TapeError("не удалось открыть %s (код %d)" % (path, ctypes.GetLastError()))
        self.h = h
        if require_media:
            self.wait_ready()
            self.media = True
            self._set_fixed_block_mode()
        else:
            self.media = self.has_media()

    def has_media(self, tries=3):
        """True - кассета готова, False - кассеты нет, None - загружается/не готова."""
        import time
        for i in range(tries):
            st, _, sense, _ = self._scsi([0, 0, 0, 0, 0, 0], direction=DATA_NONE)
            if st == 0:
                return True
            if sense and sense.key == 2 and sense.asc == 0x3A:
                return False
            if i < tries - 1:
                time.sleep(1)       # UNIT ATTENTION после загрузки / становится готов
        return None

    def close(self):
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self.h))

    # --- низкий уровень ---
    def _scsi(self, cdb, data=None, data_len=0, direction=DATA_IN, timeout=120):
        """Возвращает (status, bytes_in, Sense|None, фактически передано)."""
        k32 = ctypes.windll.kernel32
        if direction == DATA_OUT and data is not None:
            buf = ctypes.create_string_buffer(bytes(data), len(data))
            data_len = len(data)
        else:
            buf = ctypes.create_string_buffer(max(data_len, 1))
        s = SPTD_WITH_SENSE()
        s.sptd.Length = ctypes.sizeof(SPTD)
        s.sptd.CdbLength = len(cdb)
        s.sptd.SenseInfoLength = 64
        s.sptd.DataIn = direction if data_len else DATA_NONE
        s.sptd.DataTransferLength = data_len
        s.sptd.TimeOutValue = timeout
        s.sptd.DataBuffer = ctypes.addressof(buf) if data_len else None
        s.sptd.SenseInfoOffset = SPTD_WITH_SENSE.Sense.offset
        for i, b in enumerate(cdb):
            s.sptd.Cdb[i] = b
        ret = ctypes.c_ulong(0)
        ok = k32.DeviceIoControl(ctypes.c_void_p(self.h), IOCTL_SCSI_PASS_THROUGH_DIRECT,
                                 ctypes.byref(s), ctypes.sizeof(s),
                                 ctypes.byref(s), ctypes.sizeof(s), ctypes.byref(ret), None)
        if not ok:
            raise TapeError("DeviceIoControl: код %d" % ctypes.GetLastError())
        sense = Sense(bytes(s.Sense)) if s.sptd.ScsiStatus != 0 else None
        return s.sptd.ScsiStatus, bytes(buf.raw[:data_len]), sense, s.sptd.DataTransferLength

    def _cmd(self, cdb, what, timeout=120):
        st, _, sense, _ = self._scsi(cdb, direction=DATA_NONE, timeout=timeout)
        if st != 0:
            raise TapeError("%s: %s" % (what, sense))

    def wait_ready(self, tries=10):
        import time
        for _ in range(tries):
            st, _, sense, _ = self._scsi([0, 0, 0, 0, 0, 0], direction=DATA_NONE)
            if st == 0:
                return
            if sense and sense.key == 2 and sense.asc == 0x3A:
                raise TapeError("в приводе нет кассеты")
            time.sleep(2)   # UNIT ATTENTION / становится готов
        raise TapeError("привод не готов: %s" % sense)

    def set_block_size(self, block_size):
        self.block_size = block_size
        self._set_fixed_block_mode()

    def _set_fixed_block_mode(self):
        # MODE SELECT(6): заголовок 4 байта + один блочный дескриптор 8 байт, буферизованная запись
        bl = self.block_size
        params = bytes([0, 0, 0x10, 8, 0, 0, 0, 0, 0, (bl >> 16) & 0xFF, (bl >> 8) & 0xFF, bl & 0xFF])
        st, _, sense, _ = self._scsi([0x15, 0x10, 0, 0, len(params), 0], data=params,
                                     direction=DATA_OUT)
        if st != 0:
            raise TapeError("MODE SELECT (размер блока): %s" % sense)

    # --- состояние привода (только чтение) ---
    def inquiry(self):
        import tape_diag as td
        st, d, sense, _ = self._scsi([0x12, 0, 0, 0, 96, 0], data_len=96)
        res = td.parse_inquiry(d) if st == 0 else {}
        st, d, sense, _ = self._scsi([0x12, 1, 0x80, 0, 252, 0], data_len=252)
        if st == 0:
            res["serial"] = td.parse_vpd_serial(d)
        return res

    def log_page(self, page):
        alloc = 0x4000
        cdb = [0x4D, 0, 0x40 | page, 0, 0, 0, 0, (alloc >> 8) & 0xFF, alloc & 0xFF, 0]
        st, d, sense, _ = self._scsi(cdb, data_len=alloc)
        if st != 0:
            return None
        return d[:4 + ((d[2] << 8) | d[3])]

    def mam_bytes(self):
        alloc = 0x8000
        cdb = [0x8C, 0x00, 0, 0, 0, 0, 0, 0, 0, 0,
               (alloc >> 24) & 0xFF, (alloc >> 16) & 0xFF, (alloc >> 8) & 0xFF, alloc & 0xFF, 0, 0]
        st, d, sense, _ = self._scsi(cdb, data_len=alloc)
        return d if st == 0 else None

    def _mam_mib(self, attr_id):
        import tape_diag as td
        d = self.mam_bytes()
        if not d:
            return None
        for m in td.parse_mam(d):
            if m["id"] == "0x%04X" % attr_id and isinstance(m["value"], int):
                return m["value"] * 1048576
        return None

    def free_bytes(self):
        return self._mam_mib(0x0000)

    def capacity_bytes(self):
        return self._mam_mib(0x0001)

    def unload(self):
        self._cmd([0x1B, 0, 0, 0, 0x00, 0], "UNLOAD", LONG_TIMEOUT)

    # --- аппаратное сжатие (страница режима 0x0F, бит DCE) ---
    def _compression_page(self):
        alloc = 64
        st, d, sense, _ = self._scsi([0x1A, 0x08, 0x0F, 0, alloc, 0], data_len=alloc)      # MODE SENSE(6), без дескрипторов
        if st != 0 or len(d) < 8:
            return None
        off = 4 + d[3]
        if len(d) < off + 4 or (d[off] & 0x3F) != 0x0F:
            return None
        return bytearray(d[off:off + 2 + d[off + 1]])

    def compression_state(self):
        page = self._compression_page()
        return None if page is None else bool(page[2] & 0x80)

    def set_compression(self, on):
        page = self._compression_page()
        if page is None:
            raise TapeError("привод не отдал страницу сжатия (MODE SENSE 0x0F)")
        page[0] &= 0x3F                                   # бит PS в запросе должен быть нулевым
        page[2] = (page[2] | 0x80) if on else (page[2] & 0x7F)
        params = bytes([0, 0, 0x10, 0]) + bytes(page)     # заголовок: буферизованная запись, без блочных дескрипторов
        st, _, sense, _ = self._scsi([0x15, 0x10, 0, 0, len(params), 0], data=params, direction=DATA_OUT)
        if st != 0:
            raise TapeError("MODE SELECT (сжатие): %s" % sense)
        return self.compression_state()

    def drive_status(self):
        from .driveinfo import build_status
        return build_status(self)

    # --- TapeDevice ---
    def cartridge_serial(self):
        alloc = 0x1000
        cdb = [0x8C, 0x00, 0, 0, 0, 0, 0, 0, 0x04, 0x01,
               (alloc >> 24) & 0xFF, (alloc >> 16) & 0xFF, (alloc >> 8) & 0xFF, alloc & 0xFF, 0, 0]
        st, d, sense, _ = self._scsi(cdb, data_len=alloc)
        if st != 0:
            raise TapeError("READ ATTRIBUTE (серийник кассеты): %s" % sense)
        total = int.from_bytes(d[0:4], "big")
        pos, end = 4, min(4 + total, len(d))
        while pos + 5 <= end:
            aid = (d[pos] << 8) | d[pos + 1]
            ln = (d[pos + 3] << 8) | d[pos + 4]
            if aid == 0x0401:
                return d[pos + 5:pos + 5 + ln].decode("ascii", "replace").replace("\x00", " ").strip()
            pos += 5 + ln
        raise TapeError("в MAM нет серийника кассеты (0x0401)")

    def rewind(self):
        self._cmd([0x01, 0, 0, 0, 0, 0], "REWIND", LONG_TIMEOUT)

    def write_block(self, data):
        if len(data) != self.block_size:
            raise TapeError("размер блока %d != %d" % (len(data), self.block_size))
        st, _, sense, _ = self._scsi([0x0A, 0x01, 0, 0, 1, 0], data=data,
                                     direction=DATA_OUT, timeout=300)
        if st == 0:
            return
        if sense.key == 0 and sense.eom:
            raise TapeEOM("ранняя метка конца ленты")
        if sense.key == 0xD or (sense.eom and sense.key != 0):   # VOLUME OVERFLOW / физический конец
            raise TapeFull("конец ленты: %s" % sense)
        raise TapeError("WRITE: %s" % sense)

    def write_filemark(self):
        st, _, sense, _ = self._scsi([0x10, 0, 0, 0, 1, 0], direction=DATA_NONE, timeout=300)
        if st != 0:
            if sense.key == 0 and sense.eom:
                raise TapeEOM("ранняя метка конца ленты")
            raise TapeError("WRITE FILEMARKS: %s" % sense)

    def read_block(self):
        st, data, sense, got = self._scsi([0x08, 0x01, 0, 0, 1, 0], data_len=self.block_size,
                                          direction=DATA_IN, timeout=300)
        if st == 0:
            return data
        if sense.filemark:
            return FILEMARK
        if sense.key == 0x8:   # BLANK CHECK: дальше пусто
            return EOD
        raise TapeError("READ: %s" % sense)

    def space_filemarks(self, count):
        c = count & 0xFFFFFF
        self._cmd([0x11, 0x01, (c >> 16) & 0xFF, (c >> 8) & 0xFF, c & 0xFF, 0],
                  "SPACE filemarks", LONG_TIMEOUT)

    def space_to_eod(self):
        self._cmd([0x11, 0x03, 0, 0, 0, 0], "SPACE to EOD", LONG_TIMEOUT)

    def position(self):
        st, d, sense, _ = self._scsi([0x34, 0, 0, 0, 0, 0, 0, 0, 0, 0], data_len=20)
        if st != 0:
            raise TapeError("READ POSITION: %s" % sense)
        return int.from_bytes(d[4:8], "big")

    def locate(self, object_id):
        cdb = [0x2B, 0, 0] + list(object_id.to_bytes(4, "big")) + [0, 0, 0, 0]
        self._cmd(cdb, "LOCATE", LONG_TIMEOUT)

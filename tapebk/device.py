# -*- coding: utf-8 -*-
"""Интерфейс ленточного привода и эмулятор для тестов без железа.

Позиция ленты - "логический объект": и блоки данных, и файловые метки (FM) считаются
объектами, как в SCSI READ POSITION / LOCATE.
"""
import struct

BLOCK_SIZE = 512 * 1024


class TapeError(Exception):
    pass


class TapeEOM(TapeError):
    """Сработала ранняя метка конца ленты (данные записаны, места осталось мало)."""


class TapeFull(TapeError):
    """Лента кончилась физически: запись не удалась."""


class _Marker:
    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return self.name


FILEMARK = _Marker("FILEMARK")
EOD = _Marker("EOD")


class TapeDevice:
    block_size = BLOCK_SIZE

    def rewind(self):
        raise NotImplementedError

    def write_block(self, data):
        """Записать ровно один блок (len(data) == block_size)."""
        raise NotImplementedError

    def write_filemark(self):
        raise NotImplementedError

    def read_block(self):
        """Вернуть bytes (один блок), FILEMARK или EOD. Позиция сдвигается на объект."""
        raise NotImplementedError

    def space_filemarks(self, count):
        """Перемотать вперёд на count файловых меток; встать сразу после последней."""
        raise NotImplementedError

    def space_to_eod(self):
        raise NotImplementedError

    def position(self):
        """Номер логического объекта, на котором стоит лента."""
        raise NotImplementedError

    def locate(self, object_id):
        raise NotImplementedError

    def cartridge_serial(self):
        """Серийник кассеты из MAM (атрибут 0x0401)."""
        raise NotImplementedError

    def drive_status(self):
        """Словарь состояния привода (см. driveinfo.build_status)."""
        raise NotImplementedError

    def free_bytes(self):
        """Оценка свободного места или None, если неизвестно."""
        return None

    def capacity_bytes(self):
        return None

    def unload(self):
        pass

    def compression_state(self):
        """Включено ли аппаратное сжатие привода (True/False) или None, если неизвестно."""
        return None

    def set_compression(self, on):
        """Включить/выключить аппаратное сжатие. Возвращает новое состояние или None, если привод не умеет."""
        return None

    def close(self):
        pass


class FileTape(TapeDevice):
    """Эмулятор ленты в памяти. Запись обрезает всё после текущей позиции, как на настоящей ленте."""

    def __init__(self, block_size=BLOCK_SIZE, capacity_blocks=None, serial="EMU0000001",
                 hard_blocks=None, report_free=True):
        self.serial = serial
        self.hard_blocks = hard_blocks      # физический конец ленты (TapeFull)
        self.report_free = report_free
        self.block_size = block_size
        self.items = []            # bytes или FILEMARK
        self.pos = 0
        self.capacity_blocks = capacity_blocks

    def rewind(self):
        self.pos = 0

    def cartridge_serial(self):
        return self.serial

    def set_block_size(self, block_size):
        self.block_size = block_size

    def drive_status(self):
        """Эмулятор: возвращает self.status, если задан (для тестов), иначе заглушку."""
        import time
        base = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "drive": {"vendor": "EMU", "product": "FileTape", "revision": "0", "serial": "EMUDRIVE"},
                "tapealert": [], "stats": {"loads": 1, "cleaning_ops": 0, "power_on_hours": 1,
                                           "motion_hours": 0, "meters": 0},
                "temperature": 30, "cartridge": {"serial": self.serial}}
        base.update(getattr(self, "status", {}))
        return base

    def free_bytes(self):
        if self.capacity_blocks is None or not self.report_free:
            return None
        return max(0, self.capacity_blocks - self.pos) * self.block_size

    def capacity_bytes(self):
        if self.capacity_blocks is None or not self.report_free:
            return None
        return self.capacity_blocks * self.block_size

    def _put(self, item):
        if self.hard_blocks is not None and self.pos >= self.hard_blocks:
            raise TapeFull("конец ленты")
        del self.items[self.pos:]
        self.items.append(item)
        self.pos += 1
        if self.capacity_blocks is not None and self.pos >= self.capacity_blocks:
            raise TapeEOM("early warning")

    def write_block(self, data):
        if len(data) != self.block_size:
            raise TapeError("размер блока %d != %d" % (len(data), self.block_size))
        self._put(bytes(data))

    def write_filemark(self):
        self._put(FILEMARK)

    def read_block(self):
        if self.pos >= len(self.items):
            return EOD
        item = self.items[self.pos]
        self.pos += 1
        return item

    def space_filemarks(self, count):
        if count < 0:
            # назад: встаём перед |count|-й меткой (как SCSI SPACE в обратную сторону)
            need, i = -count, self.pos - 1
            while i >= 0:
                if self.items[i] is FILEMARK:
                    need -= 1
                    if need == 0:
                        self.pos = i
                        return
                i -= 1
            self.pos = 0
            raise TapeError("начало ленты раньше нужной файловой метки")
        while count:
            if self.pos >= len(self.items):
                raise TapeError("конец данных до нужной файловой метки")
            if self.items[self.pos] is FILEMARK:
                count -= 1
            self.pos += 1

    def space_to_eod(self):
        self.pos = len(self.items)

    def position(self):
        return self.pos

    def locate(self, object_id):
        if object_id < 0 or object_id > len(self.items):
            raise TapeError("позиция вне ленты: %d" % object_id)
        self.pos = object_id

    # --- сохранение образа в файл (для ручных проверок) ---
    def save(self, path):
        with open(path, "wb") as f:
            f.write(struct.pack("<I", self.block_size))
            for it in self.items:
                if it is FILEMARK:
                    f.write(b"\x00")
                else:
                    f.write(b"\x01" + it)

    @classmethod
    def load(cls, path):
        with open(path, "rb") as f:
            bs = struct.unpack("<I", f.read(4))[0]
            t = cls(block_size=bs)
            while True:
                tag = f.read(1)
                if not tag:
                    break
                t.items.append(FILEMARK if tag == b"\x00" else f.read(bs))
        return t


class LimitedTape(TapeDevice):
    """Для проверок на живом приводе: притворяется, что кассета вмещает limit_bytes.

    Ранняя метка конца (TapeEOM) срабатывает на отметке limit, физический конец (TapeFull) - чуть дальше.
    Так сценарий «кассета заполнена -> сменить -> продолжить» проходит за минуты, а не за часы.
    Свободное место и ёмкость считаются по этому пределу, а не по MAM."""

    def __init__(self, tape, limit_bytes, hard_extra=64 * 1024 * 1024):
        self._t = tape
        self.limit = int(limit_bytes)
        self.hard = self.limit + hard_extra
        self._n = None                       # число объектов от начала ленты; None - узнать у привода

    @property
    def block_size(self):
        return self._t.block_size

    @block_size.setter
    def block_size(self, v):
        self._t.block_size = v

    def __getattr__(self, name):
        return getattr(self._t, name)

    def rewind(self):
        self._n = None
        self._t.rewind()

    def locate(self, object_id):
        self._n = None
        self._t.locate(object_id)

    def space_to_eod(self):
        self._n = None
        self._t.space_to_eod()

    def space_filemarks(self, count):
        self._n = None
        self._t.space_filemarks(count)

    def read_block(self):
        self._n = None
        return self._t.read_block()

    def position(self):
        return self._t.position()

    def write_block(self, data):
        bs = self._t.block_size
        if self._n is None:
            self._n = self._t.position()
        if self._n * bs >= self.hard:
            raise TapeFull("тестовый предел кассеты: конец ленты")
        self._t.write_block(data)
        self._n += 1
        if self._n * bs >= self.limit:
            raise TapeEOM("тестовый предел кассеты: ранняя метка")

    def write_filemark(self):
        self._t.write_filemark()
        if self._n is not None:
            self._n += 1

    def free_bytes(self):
        return max(0, self.limit - self._t.position() * self._t.block_size)

    def capacity_bytes(self):
        return self.limit

    def cartridge_serial(self):
        return self._t.cartridge_serial()

    def drive_status(self):
        return self._t.drive_status()

    def unload(self):
        return self._t.unload()

    def compression_state(self):
        return self._t.compression_state()

    def set_compression(self, on):
        return self._t.set_compression(on)

    def close(self):
        return self._t.close()

# -*- coding: utf-8 -*-
"""Сеансы на ленте: tar-поток, добитый нулями до целого блока, затем файловая метка."""
import hashlib
import io
import os
import queue
import tarfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .device import FILEMARK, EOD, TapeError, TapeEOM

COPY_CHUNK = 1024 * 1024


_FM = object()      # метка в очереди записи: файловая метка ленты


class BlockWriter(io.RawIOBase):
    """Файлоподобный приёмник для tarfile: режет поток на блоки ленты.

    Блоки пишет отдельный поток (вызовы SCSI не держат GIL), поэтому сборка tar и чтение источника идут
    параллельно с лентой, а не по очереди с ней. Ошибка записи всплывает при следующем обращении к писателю.
    """

    QUEUE_BLOCKS = 64        # запас блоков между сборкой tar и лентой (при 512 КиБ - 32 МиБ)

    def __init__(self, tape):
        self.tape = tape
        self.buf = bytearray()
        self.total = 0
        self.on_block = None     # on_block(total): вызывается после передачи порции в очередь записи
        self.eom = False         # сработала ранняя метка конца ленты: допишем сеанс и остановимся
        self.err = None
        self.wait_put = 0.0      # сколько секунд сборка tar ждала ленту (очередь блоков была полна)
        self.fm_time = 0.0       # сколько секунд заняла файловая метка в конце сеанса (сброс буфера привода)
        self.q = queue.Queue(maxsize=self.QUEUE_BLOCKS)
        self.t = threading.Thread(target=self._pump, daemon=True, name="tape-writer")
        self.t.start()

    def _pump(self):
        while True:
            item = self.q.get()
            if item is None:
                return
            if self.err is not None:
                continue                      # после ошибки очередь только вычитывается
            try:
                if item is _FM:
                    t0 = time.monotonic()
                    try:
                        self.tape.write_filemark()
                    finally:
                        self.fm_time = time.monotonic() - t0
                else:
                    self.tape.write_block(item)
            except TapeEOM:
                self.eom = True
            except BaseException as e:
                self.err = e

    def _put(self, item):
        if self.err is not None:
            raise self.err
        if self.q.full():
            t0 = time.monotonic()
            self.q.put(item)
            self.wait_put += time.monotonic() - t0
        else:
            self.q.put(item)

    def abort(self):
        """Остановить поток записи после ошибки (до finish)."""
        if self.t.is_alive():
            if self.err is None:
                self.err = TapeError("запись прервана")
            self.q.put(None)
            self.t.join(timeout=60)

    def writable(self):
        return True

    def tell(self):
        return self.total

    def write(self, data):
        mv = memoryview(data)
        n = len(mv)
        self.total += n
        bs = self.tape.block_size
        pos = 0
        if self.buf:
            need = bs - len(self.buf)
            if n < need:
                self.buf += mv
                return n
            self.buf += mv[:need]
            self._put(bytes(self.buf))
            self.buf.clear()
            pos = need
        while n - pos >= bs:
            self._put(bytes(mv[pos:pos + bs]))
            pos += bs
        if pos < n:
            self.buf += mv[pos:]
        if self.on_block:
            self.on_block(self.total)
        return n

    def finish(self):
        """Добить последний блок нулями, записать файловую метку и дождаться, пока всё уйдёт на ленту."""
        try:
            if self.buf:
                bs = self.tape.block_size
                self._put(bytes(self.buf) + bytes(bs - len(self.buf)))
                self.buf.clear()
            self._put(_FM)
        finally:
            self.q.put(None)
            self.t.join()
        if self.err is not None:
            raise self.err


class BlockReader(io.RawIOBase):
    """Читает блоки ленты как поток до файловой метки (после неё - EOF)."""

    def __init__(self, tape, skip=0, progress=None):
        self.tape = tape
        self.buf = b""
        self.eof = False
        self.skip = skip
        self.progress = progress      # progress(прочитано_байт): не чаще двух раз в секунду
        self.nread, self._last = 0, 0.0

    def readable(self):
        return True

    def _fill(self):
        while not self.eof and not self.buf:
            blk = self.tape.read_block()
            if blk is FILEMARK:
                self.eof = True
            elif blk is EOD:
                raise TapeError("неожиданный конец данных на ленте")
            else:
                self.nread += len(blk)
                if self.progress:
                    now = time.monotonic()
                    if now - self._last >= 0.5:
                        self._last = now
                        self.progress(self.nread)
                if self.skip:
                    blk = blk[self.skip:]
                    self.skip = 0
                self.buf = blk

    def read(self, n=-1):
        if n is None or n < 0:
            out = []
            while True:
                self._fill()
                if not self.buf:
                    break
                out.append(self.buf)
                self.buf = b""
            return b"".join(out)
        self._fill()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def readinto(self, b):
        data = self.read(len(b))
        b[:len(data)] = data
        return len(data)


CHUNK = 4 * 1024 * 1024      # размер порции чтения с источника
SMALL = CHUNK                # файлы до этого размера читаются целиком, параллельно


class Prefetcher:
    """Фоновое чтение источника наперёд, чтобы лента не ждала диск/сеть.

    entries: [(путь_или_bytes, ожидаемый_размер)] в порядке записи. В очередь кладутся события:
    (i,'open'), (i,'data',bytes)..., (i,'eof',(не_хватило_байт, файл_вырос, текст_ошибки|None, объект_sha256)),
    либо (i,'err',текст) если файл не открылся; в конце (None,'end').
    Три стадии работают параллельно: чтение источника -> SHA-256 (отдельный поток, чтобы хеш не замедлял чтение
    диска) -> очередь q, из которой берёт сборщик tar. Мелкие файлы читает и хеширует пул потоков (важно для
    SMB, где открытие файла медленное).
    """

    def __init__(self, entries, buffer_mb=256, threads=4):
        self.entries = entries
        self.q = queue.Queue(maxsize=max(2, buffer_mb * 1048576 // CHUNK))
        self.raw = queue.Queue(maxsize=8)         # выход чтения, вход хеширования
        self.stop = threading.Event()
        self.threads = threads
        self.wait_get = 0.0      # сколько секунд сборщик ждал данные источника (буфер был пуст)
        self.t = threading.Thread(target=self._run, daemon=True, name="source-reader")
        self.t.start()
        self.th = threading.Thread(target=self._hash_loop, daemon=True, name="source-hasher")
        self.th.start()

    def close(self):
        self.stop.set()

    def get(self):
        """Следующее событие для сборщика; учитывает время ожидания источника."""
        if self.q.empty():
            t0 = time.monotonic()
            ev = self.q.get()
            self.wait_get += time.monotonic() - t0
            return ev
        return self.q.get()

    @staticmethod
    def _put_to(q, item, stop):
        while not stop.is_set():
            try:
                q.put(item, timeout=0.2)
                return True
            except queue.Full:
                pass
        return False

    def _put(self, item):
        return self._put_to(self.raw, item, self.stop)

    def _hash_loop(self):
        hs = {}
        while not self.stop.is_set():
            try:
                ev = self.raw.get(timeout=0.2)
            except queue.Empty:
                continue
            i, kind = ev[0], ev[1]
            if kind == "data" and len(ev) < 4:          # 4-й элемент: уже хеширован (мелкие файлы)
                h = hs.get(i)
                if h is None:
                    h = hs[i] = hashlib.sha256()
                h.update(ev[2])
            elif kind == "eof":
                short, grew, err, h = ev[2]
                if h is None:
                    h = hs.pop(i, None) or hashlib.sha256()
                ev = (i, "eof", (short, grew, err, h))
            if not self._put_to(self.q, ev, self.stop) or kind == "end":
                return

    @staticmethod
    def _read_small(src, size):
        with open(src, "rb") as f:
            d = f.read(size)
            grew = len(d) == size and bool(f.read(1))
        h = hashlib.sha256()
        h.update(d)
        return d, grew, h

    def _send_whole(self, i, data, size, grew, h=None):
        if h is None:
            h = hashlib.sha256()
            h.update(data)
        self._put((i, "open", None))
        for o in range(0, len(data), CHUNK):
            if not self._put((i, "data", data[o:o + CHUNK], True)):
                return
        self._put((i, "eof", (size - len(data), grew, None, h)))

    def _run(self):
        n = len(self.entries)
        ex = ThreadPoolExecutor(self.threads) if self.threads > 1 else None
        futs = {}
        try:
            for i, (src, size) in enumerate(self.entries):
                if self.stop.is_set():
                    return
                if ex:
                    for j in range(i, min(n, i + 32)):
                        s2, z2 = self.entries[j]
                        if j not in futs and not isinstance(s2, (bytes, bytearray)) and z2 <= SMALL:
                            futs[j] = ex.submit(self._read_small, s2, z2)
                try:
                    if isinstance(src, (bytes, bytearray)):
                        self._send_whole(i, bytes(src), size, False)
                    elif i in futs:
                        data, grew, h = futs.pop(i).result()
                        self._send_whole(i, data, size, grew, h)
                    else:
                        self._stream(i, src, size)
                except OSError as e:
                    self._put((i, "err", str(e)))
            self._put((None, "end", None))
        finally:
            if ex:
                ex.shutdown(wait=False, cancel_futures=True)

    def _stream(self, i, src, size):
        f = open(src, "rb")
        try:
            self._put((i, "open", None))
            got, err, grew = 0, None, False
            try:
                while got < size:
                    d = f.read(min(CHUNK, size - got))
                    if not d:
                        break
                    got += len(d)
                    if not self._put((i, "data", d)):
                        return
                if got == size:
                    grew = bool(f.read(1))
            except OSError as e:
                err = str(e)
            self._put((i, "eof", (size - got, grew, err, None)))
        finally:
            f.close()


class _QueueReader:
    """Отдаёт tarfile ровно size байт файла из очереди Prefetcher; нехватку добивает нулями."""

    def __init__(self, pf, index, size):
        self.pf, self.i, self.size = pf, index, size
        self.buf, self.pos, self.delivered = b"", 0, 0
        self.eof = False
        self.short, self.grew, self.err, self.hobj = 0, False, None, None

    def _pull(self):
        ev = self.pf.get()
        if ev[1] == "data":
            self.buf, self.pos = ev[2], 0
        elif ev[1] == "eof":
            self.eof = True
            self.short, self.grew, self.err, self.hobj = ev[2]
        else:
            raise TapeError("внутренняя ошибка очереди чтения: %r" % (ev[:2],))

    def read(self, n=-1):
        left = self.size - self.delivered
        if n is None or n < 0 or n > left:
            n = left
        if n == 0:
            return b""
        while self.pos >= len(self.buf) and not self.eof:
            self._pull()
        if self.pos < len(self.buf):
            d = self.buf[self.pos:self.pos + n]
            self.pos += len(d)
        else:
            d = bytes(n)        # файл оказался короче, чем при stat
        self.delivered += len(d)
        return d

    def finish(self):
        while not self.eof:
            self._pull()

    def digest(self):
        """SHA-256 записанного (с добивкой нулями, если файл оказался короче); вызывать после finish()."""
        h = self.hobj.copy()
        if self.short:
            h.update(bytes(self.short))
        return h.hexdigest()


def write_session(tape, items, buffer_mb=256, threads=4, progress=None):
    """Дописать сеанс в конец ленты.

    items: список (arcname, источник), источник - путь к файлу или bytes.
    Возвращает {"start", "files": [{arcname,size,mtime,sha256,offset}], "bytes",
                "skipped": [(arcname, ошибка)], "changed": [arcname]}.
    Файлы, которые не открылись, пропускаются; файлы, изменившиеся при чтении, дописываются нулями/обрезаются
    до размера из stat (хеш считается по записанному) и попадают в "changed" - при следующем запуске
    они будут записаны заново, так как mtime уже другой.
    Лента должна стоять в конце данных (вызывающий делает space_to_eod).
    progress(записано_байт, имя_текущего_файла, заполнение_буфера_чтения_байт) вызывается не чаще двух раз в секунду.
    """
    start = tape.position()
    bw = BlockWriter(tape)
    pf = None
    cur, last = [""], [0.0]
    if progress:
        def on_block(total):
            now = time.monotonic()
            if now - last[0] >= 0.5:
                last[0] = now
                progress(total, cur[0], pf.q.qsize() * CHUNK if pf else 0)
        bw.on_block = on_block
    try:
        tf = tarfile.open(fileobj=bw, mode="w", format=tarfile.PAX_FORMAT, copybufsize=CHUNK)
    except TypeError:                       # Python до 3.12: порции по 16 КиБ
        tf = tarfile.open(fileobj=bw, mode="w", format=tarfile.PAX_FORMAT)
    prepared, skipped = [], []
    for arcname, src in items:
        if isinstance(src, (bytes, bytearray)):
            ti = tarfile.TarInfo(arcname)
            ti.size = len(src)
            ti.mtime = int(time.time())
        else:
            try:
                ti = tf.gettarinfo(src, arcname)
            except OSError as e:
                skipped.append((arcname, str(e)))
                continue
            if not ti.isreg():
                continue
        prepared.append((arcname, src, ti))

    pf = Prefetcher([(src, ti.size) for _, src, ti in prepared], buffer_mb, threads)
    files, changed = [], []
    ok = False
    try:
        for i, (arcname, src, ti) in enumerate(prepared):
            ev = pf.get()
            if ev[1] == "err":
                skipped.append((arcname, ev[2]))
                continue
            reader = _QueueReader(pf, i, ti.size)
            cur[0] = arcname
            offset = tf.offset
            tf.addfile(ti, reader)
            reader.finish()
            if reader.short or reader.grew or reader.err:
                changed.append(arcname)
            files.append({"arcname": arcname, "size": ti.size, "mtime": int(ti.mtime),
                          "sha256": reader.digest(), "offset": offset})
        tf.close()
        bw.finish()
        ok = True
    finally:
        pf.close()
        if not ok:
            bw.abort()
    return {"start": start, "files": files, "bytes": bw.total, "skipped": skipped, "changed": changed,
            "eom": bw.eom, "wait_source": pf.wait_get, "wait_tape": bw.wait_put, "fm_time": bw.fm_time}


def _open_at(tape, start, offset, progress=None):
    """Встать на заголовок tar-члена и вернуть tarfile в потоковом режиме."""
    bs = tape.block_size
    tape.locate(start + offset // bs)
    return tarfile.open(fileobj=BlockReader(tape, skip=offset % bs, progress=progress), mode="r|")


def read_member(tape, start, offset, dest_path, progress=None):
    """Прочитать один член сеанса в dest_path, вернуть (sha256, size)."""
    tf = _open_at(tape, start, offset, progress)
    ti = tf.next()
    if ti is None or not ti.isreg():
        raise TapeError("по смещению %d нет файла" % offset)
    src = tf.extractfile(ti)
    h = hashlib.sha256()
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    with open(dest_path, "wb") as out:
        while True:
            d = src.read(COPY_CHUNK)
            if not d:
                break
            h.update(d)
            out.write(d)
    return h.hexdigest(), ti.size


def read_member_bytes(tape, start, offset):
    """То же, что read_member, но содержимое возвращается в памяти (для небольших служебных файлов)."""
    tf = _open_at(tape, start, offset)
    ti = tf.next()
    if ti is None or not ti.isreg():
        raise TapeError("по смещению %d нет файла" % offset)
    return tf.extractfile(ti).read()


def read_all(tape, start, progress=None):
    """Прочитать сеанс целиком, вернуть список (arcname, size, sha256)."""
    tape.locate(start)
    tf = tarfile.open(fileobj=BlockReader(tape, progress=progress), mode="r|")
    res = []
    for ti in tf:
        if not ti.isreg():
            continue
        src = tf.extractfile(ti)
        h = hashlib.sha256()
        while True:
            d = src.read(COPY_CHUNK)
            if not d:
                break
            h.update(d)
        res.append((ti.name, ti.size, h.hexdigest()))
    return res


def first_member_name(tape, start):
    """Имя первого файла сеанса, начинающегося с объекта start (None, если это не tar)."""
    tape.locate(start)
    try:
        tf = tarfile.open(fileobj=BlockReader(tape), mode="r|")
        ti = tf.next()
        return ti.name if ti is not None else None
    except (tarfile.TarError, EOFError, TapeError):
        return None


def session_starts_backwards(tape, limit=60):
    """Объекты начала сеансов от конца ленты к началу (не больше limit штук).

    Из начала сеанса k два шага назад по файловым меткам и один вперёд приводят в начало сеанса k-1.
    Потребитель может двигать ленту: перед следующим шагом позиция восстанавливается."""
    tape.space_to_eod()
    n = 0
    while n < limit:
        try:
            tape.space_filemarks(-2)
            tape.space_filemarks(1)
            start = tape.position()
        except TapeError:          # упёрлись в начало ленты: остался сеанс-метка
            yield 0
            return
        yield start
        n += 1
        tape.locate(start)


def find_last_catalog(tape, limit=60):
    """(объект_начала, имя) последней копии каталога CATALOG-*.sqlite на ленте или None."""
    for start in session_starts_backwards(tape, limit):
        name = first_member_name(tape, start)
        if name and name.startswith("CATALOG-") and name.endswith(".sqlite"):
            return start, name
    return None

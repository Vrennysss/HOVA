# -*- coding: utf-8 -*-
"""Теневые копии томов Windows (VSS): чтение файлов, которые держит открытыми другая программа.

Копия создаётся через WMI (PowerShell) на время записи и удаляется после. Файлы читаются по путям вида
\\\\?\\GLOBALROOT\\Device\\HarddiskVolumeShadowCopyN\\Users\\...; в каталог они попадают под обычными именами.
Работает только для локальных дисков (не для сетевых путей) и требует прав администратора.
"""
import os
import subprocess


class VssError(Exception):
    pass


CREATE_NO_WINDOW = 0x08000000

_CREATE = '''
$ErrorActionPreference = "Stop"
$r = (Get-WmiObject -List Win32_ShadowCopy).Create("%s\\", "ClientAccessible")
if ($r.ReturnValue -ne 0) { throw ("код возврата VSS " + $r.ReturnValue) }
$sc = Get-WmiObject Win32_ShadowCopy | Where-Object { $_.ID -eq $r.ShadowID }
Write-Output ($r.ShadowID + "|" + $sc.DeviceObject)
'''
_DELETE = '''
$ErrorActionPreference = "Stop"
Get-WmiObject Win32_ShadowCopy | Where-Object { $_.ID -eq "%s" } | ForEach-Object { $_.Delete() }
'''


def _ps(script, timeout=180):
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-Command", script], capture_output=True, text=True, errors="replace", timeout=timeout,
                           creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise VssError(str(e))
    if r.returncode != 0:
        raise VssError((r.stderr or r.stdout or "powershell: код %d" % r.returncode).strip()[:300])
    return r.stdout.strip()


class ShadowSet:
    """Набор теневых копий по одной на том. Используется как контекст: копии удаляются при выходе."""

    def __init__(self, runner=None):
        self.run = runner or _ps
        self.vols = {}                      # 'C:' -> (id, устройство копии)

    def add_path(self, path):
        drive = os.path.splitdrive(os.path.abspath(path))[0].upper()
        if not drive or drive.startswith("\\\\"):
            raise VssError("теневые копии работают только для локальных дисков, не для %s" % path)
        if drive in self.vols:
            return
        out = self.run(_CREATE % drive)
        sid, _, dev = out.strip().splitlines()[-1].partition("|")
        if not sid or not dev:
            raise VssError("неожиданный ответ VSS: %r" % out[:200])
        self.vols[drive] = (sid.strip(), dev.strip())

    def map(self, path):
        """Путь к тому же файлу внутри теневой копии (или тот же путь, если для тома копии нет)."""
        drive, rest = os.path.splitdrive(os.path.abspath(path))
        v = self.vols.get(drive.upper())
        return v[1] + rest if v else path

    def close(self):
        for drive, (sid, _) in list(self.vols.items()):
            try:
                self.run(_DELETE % sid)
            except VssError:
                pass
            self.vols.pop(drive, None)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

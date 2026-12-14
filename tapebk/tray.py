# -*- coding: utf-8 -*-
"""Значок в области уведомлений Windows (трей) без внешних библиотек: ctypes + Shell_NotifyIconW.

Окно программы - отдельное окно браузера. Закрытие окна не завершает HOVA: процесс остаётся в трее, значок открывает окно
заново. Завершается программа только пунктом «Выйти» (в окне или в меню значка)."""
import ctypes
import os
import sys
import threading
from ctypes import wintypes

WM_USER = 0x0400
WM_TRAY = WM_USER + 20
WM_CLOSE, WM_DESTROY, WM_COMMAND = 0x0010, 0x0002, 0x0111
WM_LBUTTONDBLCLK, WM_LBUTTONUP, WM_RBUTTONUP, WM_CONTEXTMENU = 0x0203, 0x0202, 0x0205, 0x007B
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
MF_STRING, MF_SEPARATOR, MF_GRAYED = 0, 0x800, 1
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_BOTTOMALIGN = 2, 0x100, 0x20
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
ID_OPEN, ID_QUIT = 1001, 1002

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", ctypes.c_uint), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", ctypes.c_uint), ("uFlags", ctypes.c_uint),
                ("uCallbackMessage", ctypes.c_uint), ("hIcon", wintypes.HICON), ("szTip", ctypes.c_wchar * 128),
                ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD), ("szInfo", ctypes.c_wchar * 256),
                ("uVersion", ctypes.c_uint), ("szInfoTitle", ctypes.c_wchar * 64), ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("message", ctypes.c_uint), ("wParam", wintypes.WPARAM), ("lParam", wintypes.LPARAM),
                ("time", wintypes.DWORD), ("pt", wintypes.POINT)]


def _icon_handle():
    """Значок программы: из exe (в сборке), из assets/hova.ico (при запуске из исходников), иначе стандартный."""
    u, s = ctypes.windll.user32, ctypes.windll.shell32
    u.LoadImageW.restype = wintypes.HANDLE
    u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    if getattr(sys, "frozen", False):
        s.ExtractIconW.restype = wintypes.HICON
        s.ExtractIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, ctypes.c_uint]
        h = s.ExtractIconW(None, sys.executable, 0)
        if h and h != 1:
            return h
    else:
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "hova.ico")
        if os.path.isfile(p):
            h = u.LoadImageW(None, p, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
            if h:
                return h
    u.LoadIconW.restype = wintypes.HICON
    u.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    return u.LoadIconW(None, 32512)                      # IDI_APPLICATION


class Tray:
    """on_open() - открыть окно; on_quit() -> bool - завершить программу (False: отказ, например идёт задание)."""

    def __init__(self, tip, on_open, on_quit):
        self.tip, self.on_open, self.on_quit = tip, on_open, on_quit
        self.hwnd = None
        self.ready = threading.Event()
        self.thread = None
        self._nid = None
        self._wndproc = WNDPROC(self._proc)              # ссылка должна жить, пока жив поток

    def start(self):
        if os.name != "nt":
            return False
        self.thread = threading.Thread(target=self._run, daemon=True, name="tray")
        self.thread.start()
        self.ready.wait(5)
        return self.hwnd is not None

    def set_tip(self, text):
        text = text[:127]
        if text == self.tip or not self._nid:
            return
        self.tip = text
        try:
            self._nid.szTip = text
            self._nid.uFlags = NIF_TIP
            ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._nid))
        except Exception:
            pass

    def stop(self):
        if self.hwnd:
            ctypes.windll.user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
            if self.thread:
                self.thread.join(2)

    # --- внутреннее -------------------------------------------------------------------------
    def _add(self):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd, nid.uID, nid.uFlags = self.hwnd, 1, NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage, nid.hIcon, nid.szTip = WM_TRAY, self.icon, self.tip[:127]
        ctypes.windll.shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
        self._nid = nid

    def _menu(self):
        u = ctypes.windll.user32
        u.CreatePopupMenu.restype = wintypes.HMENU
        m = u.CreatePopupMenu()
        u.AppendMenuW(m, MF_STRING, ID_OPEN, "Открыть HOVA")
        u.AppendMenuW(m, MF_SEPARATOR, 0, None)
        u.AppendMenuW(m, MF_STRING, ID_QUIT, "Выйти")
        pt = wintypes.POINT()
        u.GetCursorPos(ctypes.byref(pt))
        u.SetForegroundWindow(self.hwnd)                 # без этого меню не закрывается кликом мимо
        cmd = u.TrackPopupMenu(m, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_BOTTOMALIGN, pt.x, pt.y, 0, self.hwnd, None)
        u.DestroyMenu(m)
        u.PostMessageW(self.hwnd, 0, 0, 0)
        if cmd == ID_OPEN:
            self._safe(self.on_open)
        elif cmd == ID_QUIT:
            if self._safe(self.on_quit) is False:
                ctypes.windll.user32.MessageBoxW(None, "Сейчас идёт операция с лентой. Дождитесь её завершения, затем выйдите.",
                                                 "HOVA", 0x40)

    @staticmethod
    def _safe(fn):
        try:
            return fn()
        except Exception:
            return None

    def _proc(self, hwnd, msg, wparam, lparam):
        u = ctypes.windll.user32
        if msg == WM_TRAY:
            if lparam in (WM_LBUTTONDBLCLK, WM_LBUTTONUP):
                self._safe(self.on_open)
            elif lparam in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._menu()
            return 0
        if msg == self.taskbar_created:                   # проводник перезапущен: вернуть значок
            self._add()
            return 0
        if msg == WM_CLOSE:
            u.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            if self._nid:
                ctypes.windll.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
            u.PostQuitMessage(0)
            return 0
        u.DefWindowProcW.restype = LRESULT
        u.DefWindowProcW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
        return u.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _run(self):
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        k.GetModuleHandleW.restype = wintypes.HINSTANCE
        hinst = k.GetModuleHandleW(None)
        u.RegisterWindowMessageW.restype = ctypes.c_uint
        self.taskbar_created = u.RegisterWindowMessageW("TaskbarCreated")
        wc = WNDCLASSW()
        wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = self._wndproc, hinst, "HOVATrayWindow"
        u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        u.RegisterClassW(ctypes.byref(wc))
        u.CreateWindowExW.restype = wintypes.HWND
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
        self.hwnd = u.CreateWindowExW(0, "HOVATrayWindow", "HOVA", 0, 0, 0, 0, 0, None, None, hinst, None)
        if not self.hwnd:
            self.ready.set()
            return
        self.icon = _icon_handle()
        self._add()
        self.ready.set()
        msg = MSG()
        u.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, ctypes.c_uint, ctypes.c_uint]
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        self.hwnd = None

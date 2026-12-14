"""Безрамочное окно HOVA на WebView2 (pywebview): строка меню и заголовок окна - один слой, как в настольных программах.

Системная рамка убирается (остаются границы для изменения размера), кнопки окна и перетаскивание рисует
страница (`gui/web/shell.js`, класс `pywebview-drag-region`). Если pywebview или WebView2 недоступны,
`serve_main` открывает прежнее окно Edge `--app`.

Второй запуск программы не может показать окно первого напрямую, поэтому используется именованное событие Windows:
`signal_show()` посылает его, поток-слушатель в первом процессе показывает окно.
"""
import ctypes
import os
import sys
import threading
from ctypes import wintypes

EVENT_NAME = "Local\\HOVA_ShowWindow"
GWL_STYLE = -16
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
SWP_FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0020          # NOSIZE | NOMOVE | NOZORDER | FRAMECHANGED
WM_SETICON = 0x0080


def available():
    if os.name != "nt" or os.environ.get("HOVA_EDGE"):
        return False
    try:
        import webview  # noqa: F401
        return True
    except Exception:
        return False


def signal_show():
    """Попросить уже запущенный процесс показать окно."""
    try:
        k = ctypes.windll.kernel32
        k.OpenEventW.restype = wintypes.HANDLE
        h = k.OpenEventW(0x0002, False, EVENT_NAME)       # EVENT_MODIFY_STATE
        if h:
            k.SetEvent(h)
            k.CloseHandle(h)
            return True
    except Exception:
        pass
    return False


class Api:
    """Методы, доступные странице как window.pywebview.api.*"""

    def __init__(self, owner):
        self._o = owner

    def minimize(self):
        self._o.win.minimize()

    def toggle_maximize(self):
        return self._o.toggle_maximize()

    def is_maximized(self):
        return self._o.maximized

    def close(self):
        if not self._o.hide_on_close():
            self._o.quit()
        return True


class NativeWindow:
    def __init__(self, url, app, keep_alive, on_closed):
        """keep_alive() -> True: закрытие окна только прячет его (есть значок в трее или идёт операция)."""
        self.url, self.app = url, app
        self.keep_alive, self.on_closed = keep_alive, on_closed
        self.win = None
        self.maximized = False
        self._hwnd = 0
        self._quitting = False

    # --- окно ---
    def _style(self):
        """Убрать заголовок, оставив рамку изменения размера."""
        try:
            u = ctypes.windll.user32
            hwnd = self._find_hwnd()
            if not hwnd:
                return
            self._hwnd = hwnd
            u.GetWindowLongW.restype = ctypes.c_long
            st = u.GetWindowLongW(hwnd, GWL_STYLE)
            st = (st & ~WS_CAPTION) | WS_THICKFRAME
            u.SetWindowLongW(hwnd, GWL_STYLE, st)
            u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FLAGS)
            self._icon(hwnd)
        except Exception:
            pass

    def _find_hwnd(self):
        try:
            return int(self.win.native.Handle.ToInt64())
        except Exception:
            pass
        try:
            return ctypes.windll.user32.FindWindowW(None, "HOVA")
        except Exception:
            return 0

    def _icon(self, hwnd):
        from .tray import _icon_handle
        h = _icon_handle()
        if h:
            u = ctypes.windll.user32
            u.SendMessageW(hwnd, WM_SETICON, 0, h)
            u.SendMessageW(hwnd, WM_SETICON, 1, h)

    def toggle_maximize(self):
        if self.maximized:
            self.win.restore()
        else:
            self.win.maximize()
        self.maximized = not self.maximized
        return self.maximized

    def hide_on_close(self):
        """True: окно спрятано (программа осталась работать), False: можно закрывать."""
        if self.keep_alive() and not self._quitting:
            if self.app.tray:
                self.win.hide()
            else:
                self.win.minimize()
            return True
        return False

    def show(self):
        try:
            self.win.show()
            self.win.restore()
            if self._hwnd:
                ctypes.windll.user32.SetForegroundWindow(self._hwnd)
        except Exception:
            pass

    def quit(self):
        self._quitting = True
        try:
            self.win.destroy()
        except Exception:
            pass

    def _listen(self):
        k = ctypes.windll.kernel32
        k.CreateEventW.restype = wintypes.HANDLE
        h = k.CreateEventW(None, False, False, EVENT_NAME)
        while not self._quitting:
            if k.WaitForSingleObject(h, 500) == 0:
                self.show()

    def run(self):
        """Блокирует основной поток до закрытия окна. Возвращает False, если окно создать не удалось."""
        try:
            import webview
        except Exception:
            return False
        api = Api(self)
        self.win = webview.create_window(
            "HOVA", self.url, width=1440, height=900, min_size=(1000, 640), js_api=api, text_select=False,
            background_color="#0B0F14", easy_drag=False)

        def closing():
            return not self.hide_on_close()               # False отменяет закрытие

        def shown():
            self._style()

        self.win.events.closing += closing
        self.win.events.shown += shown
        self.win.events.maximized += lambda: setattr(self, "maximized", True)
        self.win.events.restored += lambda: setattr(self, "maximized", False)
        threading.Thread(target=self._listen, daemon=True, name="show-listener").start()
        try:
            webview.start(gui="edgechromium", private_mode=False,
                          storage_path=os.path.join(self.app.data_dir, "webview"))
        except Exception as e:
            print("Окно WebView2 не запустилось (%s): открываю Edge" % e, file=sys.stderr)
            return False
        finally:
            self._quitting = True
        self.on_closed()
        return True

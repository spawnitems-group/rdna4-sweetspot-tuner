"""Windows sign-out, restart and shutdown while SweetSpot is running.

Windows first asks every window and then ends one process after the other, the driver client included. New
driver clients no longer start by then. The hardware owner therefore stops judging the card on the question,
notes the orderly end in its backup and leaves. The next start restores the previous values.
"""
import ctypes as c
from ctypes import wintypes as w
from contextlib import suppress
import sys

from .tray import _bind

QUERY, END = 0x0011, 0x0016  # WM_QUERYENDSESSION, WM_ENDSESSION


class _Windows:
    """Hidden top-level receiver. Tk does not pass the final message on. Never enter Tk from here."""
    WAIT = 4  # Windows shows its waiting screen after 5 seconds.

    def __init__(self, controller):
        self.controller, self.hwnd = controller, None
        user, controls = [c.WinDLL(name + ".dll", winmode=0x800) for name in ("user32", "comctl32")]
        proc = c.WINFUNCTYPE(c.c_ssize_t, w.HWND, w.UINT, c.c_size_t, c.c_ssize_t, c.c_size_t, c.c_size_t)
        self.callback = proc(self._receive)
        self.create = _bind(user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                            c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, c.c_void_p)
        self.destroy = _bind(user, "DestroyWindow", w.BOOL, w.HWND)
        self.attach = _bind(controls, "SetWindowSubclass", w.BOOL, w.HWND, proc, c.c_size_t, c.c_size_t)
        self.detach = _bind(controls, "RemoveWindowSubclass", w.BOOL, w.HWND, proc, c.c_size_t)
        self.forward = _bind(controls, "DefSubclassProc", c.c_ssize_t, w.HWND, w.UINT, c.c_size_t, c.c_ssize_t)

    def _receive(self, hwnd, message, wp, lp, subclass, data):
        if message == QUERY:
            with suppress(Exception):
                self.controller.sign_out(True)
            return 1  # Never hold up Windows.
        if message == END:
            with suppress(Exception):
                self.controller.sign_out(bool(wp))
                if wp:
                    self.controller.close()
                    self.controller.thread.join(self.WAIT)
            return 0
        return self.forward(hwnd, message, wp, lp)

    def open(self):
        self.hwnd = self.create(0, "STATIC", "SweetSpot Session", 0x80000000, 0, 0, 0, 0, None, None, None, None)
        if not self.hwnd or not self.attach(self.hwnd, self.callback, 1, 0):
            self.close()
            raise OSError("Session receiver unavailable")
        return self

    def close(self):
        if self.hwnd:
            self.detach(self.hwnd, self.callback, 1)
            self.destroy(self.hwnd)
            self.hwnd = None


def watch(controller):
    if sys.platform != "win32":
        return None
    try:
        return _Windows(controller).open()
    except (AttributeError, OSError):
        return None

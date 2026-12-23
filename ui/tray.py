"""Opt-in tray on the Tk thread. Missing or lost shell support never strands a window.

Windows uses Shell_NotifyIcon. Linux requests XEmbed docking through the local
X server. A desktop without an XEmbed tray keeps normal window minimization.
"""
from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import re
import struct
import sys
import time
from contextlib import suppress

_ASSETS = Path(__file__).resolve().parents[1] / "assets"


def _create(root, title):
    if sys.platform == "win32":
        return _Windows(title)
    if sys.platform == "linux" and root.tk.call("tk", "windowingsystem") == "x11":
        # Connect only to Tk's own local display. XIDs do not identify windows
        # across servers and a remote server may block the UI during polling.
        screen = root.winfo_screen()
        if re.fullmatch(r"(?:unix)?:[0-9]+(?:\.[0-9]+)?", screen):
            return _XEmbed(root, title, screen)
    return None


class Tray:
    """One icon only while minimized. The application owns the Tk root."""
    def __init__(self, root, title="SweetSpot Tuner", *, enabled=True):
        self.root, self.title, self.enabled = root, title, enabled
        self._icon = self._timer = None
        self._hidden = self._closed = False

    def minimize(self):
        if self._closed:
            return False
        if self._icon:
            return True
        if self.enabled:
            try:
                self._icon = _create(self.root, self.title)
                if self._icon:
                    self._icon.open()
                    self._deadline = time.monotonic() + 1.5
                    self._poll()
                    return self._icon is not None
            except Exception:
                self._remove()
        self.root.iconify()
        return False

    def _poll(self):
        self._timer = None
        if not self._icon:
            return
        try:
            if self._icon.clicked:
                self.restore()
                return
            # None = waiting for the host, False = refused or disappeared.
            ready = self._icon.ready()
            if ready is True:
                if not self._hidden:
                    self._hidden = True
                    self.root.withdraw()
                self._timer = self.root.after(200, self._poll)
                return
            if ready is None and not self._hidden and time.monotonic() < self._deadline:
                self._timer = self.root.after(80, self._poll)
                return
        except Exception:
            # Treat a shell failure exactly like a lost tray host.
            pass
        if self._hidden:
            self.restore()
        else:
            self._remove()
            self.root.iconify()

    def _cancel_timer(self):
        if self._timer is not None:
            with suppress(Exception):
                self.root.after_cancel(self._timer)
            self._timer = None

    def _remove(self):
        self._cancel_timer()
        if self._icon:
            with suppress(Exception):
                self._icon.close()
            self._icon = None

    def restore(self):
        if self._closed:
            return
        self._cancel_timer()
        try:
            self.root.deiconify()
        except Exception:
            # Keep the activation route alive until Tk can actually show the
            # window. Never drop the last icon on a transient window-manager error.
            if self._hidden:
                self._timer = self.root.after(500, self.restore)
            return
        self._hidden = False
        self._remove()
        with suppress(Exception):
            self.root.lift()

    def close(self):
        self._closed = True
        self._remove()


def _bind(lib, name, result, *arguments):
    fn = getattr(lib, name)
    fn.argtypes = arguments
    fn.restype = result
    return fn


class _NotifyIcon(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("window", w.HWND), ("id", w.UINT), ("flags", w.UINT),
        ("callback", w.UINT), ("icon", w.HICON), ("tip", w.WCHAR * 128),
        ("state", w.DWORD), ("mask", w.DWORD), ("info", w.WCHAR * 256), ("version", w.UINT),
        ("info_title", w.WCHAR * 64), ("info_flags", w.DWORD), ("guid", w.DWORD * 4),
        ("balloon", w.HICON),
    ]


class _NotifyId(c.Structure):
    _fields_ = [("size", w.DWORD), ("window", w.HWND), ("id", w.UINT), ("guid", w.DWORD * 4)]


class _Windows:
    # Hidden STATIC receiver, independent of Tk's wrapper HWND. Shell callbacks
    # only set a flag. Never re-enter Tk inside a native window procedure.
    MESSAGE = 0x8001
    ACTIVATION = {0x0202, 0x0203, 0x007B, 0x0400, 0x0401}  # mouse / context / NIN_SELECT / NIN_KEYSELECT

    def __init__(self, title):
        self.title = title
        self.clicked = self.added = self.bound = False
        self.hwnd = self.icon = None
        user, shell, controls = [c.WinDLL(name + ".dll", winmode=0x800)
                                 for name in ("user32", "shell32", "comctl32")]
        proc = c.WINFUNCTYPE(c.c_ssize_t, w.HWND, w.UINT, c.c_size_t, c.c_ssize_t, c.c_size_t, c.c_size_t)
        self.callback = proc(self._receive)
        self.create = _bind(user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                            c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, c.c_void_p)
        self.destroy = _bind(user, "DestroyWindow", w.BOOL, w.HWND)
        self.load = _bind(user, "LoadImageW", w.HANDLE, w.HINSTANCE, w.LPCWSTR, w.UINT, c.c_int, c.c_int, w.UINT)
        self.free = _bind(user, "DestroyIcon", w.BOOL, w.HICON)
        self.attach = _bind(controls, "SetWindowSubclass", w.BOOL, w.HWND, proc, c.c_size_t, c.c_size_t)
        self.detach = _bind(controls, "RemoveWindowSubclass", w.BOOL, w.HWND, proc, c.c_size_t)
        self.forward = _bind(controls, "DefSubclassProc", c.c_ssize_t, w.HWND, w.UINT, c.c_size_t, c.c_ssize_t)
        self.notify = _bind(shell, "Shell_NotifyIconW", w.BOOL, w.DWORD, c.POINTER(_NotifyIcon))
        self.location = _bind(shell, "Shell_NotifyIconGetRect", w.LONG, c.POINTER(_NotifyId), c.POINTER(w.RECT))

    def _receive(self, hwnd, message, wp, lp, subclass, data):
        if message == self.MESSAGE and (lp & 0xFFFF) in self.ACTIVATION:
            self.clicked = True
            return 0
        return self.forward(hwnd, message, wp, lp)

    def open(self):
        self.hwnd = self.create(0, "STATIC", self.title, 0x80000000, 0, 0, 0, 0, None, None, None, None)
        if not self.hwnd or not self.attach(self.hwnd, self.callback, 1, 0):
            raise OSError("Tray receiver unavailable")
        self.bound = True
        self.icon = self.load(None, str(_ASSETS / "spawnitems.ico"), 1, 16, 16, 0x10)
        if not self.icon:
            raise OSError("Tray icon missing")
        self.data = _NotifyIcon(c.sizeof(_NotifyIcon), self.hwnd, 1, 0x87, self.MESSAGE, self.icon, self.title[:63])
        self.identity = _NotifyId(c.sizeof(_NotifyId), self.hwnd, 1)
        if not self.notify(0, c.byref(self.data)):  # NIM_ADD
            raise OSError("Shell refused tray icon")
        self.added = True
        self.data.version = 4
        if not self.notify(4, c.byref(self.data)):  # NIM_SETVERSION
            raise OSError("Shell does not support v4 activation")
        self.next_check = 0

    def ready(self):
        if time.monotonic() < self.next_check:
            return True
        rect = w.RECT()
        if self.location(c.byref(self.identity), c.byref(rect)) != 0:
            return None
        if rect.right <= rect.left or rect.bottom <= rect.top:
            return None
        self.next_check = time.monotonic() + 2
        return True

    def close(self):
        if self.added:
            self.notify(2, c.byref(self.data))  # NIM_DELETE
            self.added = False
        if self.bound:
            self.detach(self.hwnd, self.callback, 1)
            self.bound = False
        if self.hwnd:
            self.destroy(self.hwnd)
            self.hwnd = None
        if self.icon:
            self.free(self.icon)
            self.icon = None


class _Xcb:
    """A separate local XCB connection. X errors stay on this connection."""
    def __init__(self, display):
        xcb = c.CDLL("libxcb.so.1")
        ptr, u32 = c.c_void_p, c.c_uint32
        self.free = _bind(c.CDLL(None), "free", None, ptr)
        self.disconnect = _bind(xcb, "xcb_disconnect", None, ptr)
        self.intern = _bind(xcb, "xcb_intern_atom", u32, ptr, c.c_uint8, c.c_uint16, c.c_char_p)
        self.owner = _bind(xcb, "xcb_get_selection_owner", u32, ptr, u32)
        self.tree = _bind(xcb, "xcb_query_tree", u32, ptr, u32)
        self.atom_reply, self.owner_reply, self.tree_reply = [
            _bind(xcb, "xcb_" + key + "_reply", c.POINTER(u32), ptr, u32, ptr)
            for key in ("intern_atom", "get_selection_owner", "query_tree")]
        self.change = _bind(xcb, "xcb_change_property", u32, ptr, c.c_uint8, u32, u32, u32, c.c_uint8, u32, ptr)
        self.send = _bind(xcb, "xcb_send_event", u32, ptr, c.c_uint8, u32, u32, c.c_char_p)
        self.flush = _bind(xcb, "xcb_flush", c.c_int, ptr)
        screen = c.c_int()
        connect = _bind(xcb, "xcb_connect", ptr, c.c_char_p, c.POINTER(c.c_int))
        self.conn = connect(display.encode("ascii"), c.byref(screen))
        self.screen = screen.value

    def _reply(self, callback, cookie, field=2):
        response = callback(self.conn, cookie, None)
        if not response:
            raise OSError("X11 tray host unavailable")
        try:
            # The first eight bytes are XCB header fields. Reply values are uint32.
            return response[field]
        finally:
            self.free(response)

    def atom(self, name):
        return self._reply(self.atom_reply, self.intern(self.conn, 0, len(name), name.encode("ascii")))

    def parent(self, window):
        return self._reply(self.tree_reply, self.tree(self.conn, window), 3)

    def host(self):
        return self._reply(self.owner_reply, self.owner(self.conn, self.selection))

    def dock(self, window, host):
        info = self.atom("_XEMBED_INFO")
        self.change(self.conn, 0, window, info, info, 32, 2, (c.c_uint32 * 2)(0, 1))
        # XCB_CLIENT_MESSAGE, format 32, CurrentTime, SYSTEM_TRAY_REQUEST_DOCK.
        event = struct.pack("=BBH7I", 33, 32, 0, host, self.atom("_NET_SYSTEM_TRAY_OPCODE"), 0, 0, window, 0, 0)
        self.send(self.conn, 0, host, 0, event)
        if self.flush(self.conn) <= 0:
            raise OSError("X11 docking failed")


class _XEmbed:
    def __init__(self, root, title, display):
        self.root, self.title = root, title
        self.display = display
        self.clicked = False
        self.x = self.window = None

    def open(self):
        self.x = _Xcb(self.display)
        if not self.x.conn:
            raise OSError("X11 unavailable")
        self.x.selection = self.x.atom(f"_NET_SYSTEM_TRAY_S{self.x.screen}")
        self.host = self.x.host()
        if not self.host:
            raise OSError("No XEmbed tray")
        import tkinter as tk
        from .spawnitems import TOKENS
        self.image = tk.PhotoImage(master=self.root, file=_ASSETS / "spawnitems_24.png")
        self.window = win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.title(self.title)
        win.geometry("24x24+30000+30000")
        tk.Label(win, image=self.image, bd=0, bg=TOKENS["dark"]["raised"]).pack(expand=True, fill="both")
        win.bind("<ButtonRelease-1>", self._activated)
        win.bind("<Return>", self._activated)
        win.bind("<space>", self._activated)
        win.update_idletasks()
        self.handle = int(str(win.wm_frame()), 0)
        self.original_parent = self.x.parent(self.handle)
        self.next_check = 0
        self.x.dock(self.handle, self.host)

    def _activated(self, _event):
        self.clicked = True

    def ready(self):
        if not self.window.winfo_exists():
            return False
        if time.monotonic() < self.next_check:
            return True
        if self.x.host() != self.host:
            return False
        if self.x.parent(self.handle) == self.original_parent or not self.window.winfo_viewable():
            return None
        # Reparenting alone does not confirm the panel moved the icon into
        # the visible area. A hidden panel or a pending proxy is insufficient.
        win = self.window
        x, y = win.winfo_rootx(), win.winfo_rooty()
        if not (0 <= x < win.winfo_screenwidth() and 0 <= y < win.winfo_screenheight()
                and win.winfo_width() > 1 and win.winfo_height() > 1):
            return None
        self.next_check = time.monotonic() + 2
        return True

    def close(self):
        if self.x and self.x.conn:
            self.x.disconnect(self.x.conn)
            self.x = None
        if self.window and self.window.winfo_exists():
            self.window.destroy()
        self.window = None

"""Per-user desktop login entries. Never run a shell or install a service.

Only replace_legacy() asks for elevation, and only to switch off the v3 startup after the user enabled v4.
"""
import csv
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


class LegacyStartup(RuntimeError):
    """The v3 startup would write its old values at the next sign-in."""


class Declined(RuntimeError):
    """The user closed the consent prompt. Nothing was changed."""


def _check_args(argv):
    if (not isinstance(argv, (tuple, list)) or not argv
            or any(not isinstance(s, str) or not s or not s.isprintable() for s in argv)):
        raise ValueError("Ungültige Zeichen im Anmeldebefehl.")


def _run(args):
    try:
        return subprocess.run(args, capture_output=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Früheren v3-Autostart nicht überprüfbar.") from exc


def _elevated(program, arguments, window=0):
    """Run one system program after the Windows consent prompt and return its exit code."""
    import ctypes
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    shell = ctypes.WinDLL("shell32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    shell.ShellExecuteExW.argtypes, shell.ShellExecuteExW.restype = [ctypes.POINTER(Info)], wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    # NOCLOSEPROCESS | NOASYNC | FLAG_NO_UI, hidden console window
    info = Info(cbSize=ctypes.sizeof(Info), fMask=0x40 | 0x100 | 0x400, hwnd=window or None, lpVerb="runas",
                lpFile=program, lpParameters=arguments, nShow=0)
    if not shell.ShellExecuteExW(ctypes.byref(info)):
        if ctypes.get_last_error() == 1223:  # ERROR_CANCELLED
            raise Declined("Abfrage abgelehnt. Der bisherige Autostart bleibt unverändert.")
        return -1
    try:
        code = wintypes.DWORD()
        if kernel.WaitForSingleObject(info.hProcess, 20000) or not kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(code)):
            return -1
        return code.value
    finally:
        kernel.CloseHandle(info.hProcess)


class Windows:
    key = r"Software\Microsoft\Windows\CurrentVersion\Run"
    name = "SpawnItems.SweetSpot.4"
    location = "HKCU\\" + key + "\\" + name
    legacy = {r"\rdna4_sweetspot_autoapply", r"\rx9070xt_sweetspot_autoapply"}
    manual_fan_login = True

    @staticmethod
    def render(argv):
        _check_args(argv)
        # REG_SZ, no variable expansion and no command interpreter.
        if any('"' in arg for arg in argv):
            raise ValueError("Anführungszeichen im Windows-Anmeldebefehl.")
        command = subprocess.list2cmdline(argv)
        if len(command.encode("utf-16-le")) // 2 > 260:
            raise ValueError("Windows-Anmeldebefehl über 260 Zeichen. Bitte Installationspfad kürzen.")
        return command

    @staticmethod
    def _scheduler():
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        size = ctypes.windll.kernel32.GetSystemDirectoryW(buf, len(buf))
        if not 0 < size < len(buf):
            raise RuntimeError("Windows-Systemverzeichnis nicht ermittelbar.")
        return str(Path(buf.value) / "schtasks.exe")

    def _enabled(self, task):
        # The task XML is not localized. A task that cannot be read counts as enabled.
        raw = _run([self._scheduler(), "/Query", "/TN", task, "/XML"])
        output = raw.stdout
        if output.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = output.decode("utf-16", "replace")
        else:
            text = output.decode("utf-16-le" if b"\0" in output[:200] else "latin-1", "replace")
        settings = re.search(r"<Settings>(.*?)</Settings>", text, re.S)
        return bool(raw.returncode or not settings
                    or not re.search(r"<Enabled>\s*(?:false|0)\s*</Enabled>", settings[1]))

    def legacy_tasks(self):
        """Full paths of the v3 logon tasks that are still switched on."""
        result = _run([self._scheduler(), "/Query", "/FO", "CSV", "/NH"])
        # Task names are ASCII. Accommodate redirected UTF-16/BOM output and tasks
        # moved under a scheduler folder, without parsing localized status strings.
        output = result.stdout
        codec = "utf-16" if output.startswith((b"\xff\xfe", b"\xfe\xff")) else "latin-1"
        try:
            lines = output.removeprefix(b"\xef\xbb\xbf").decode(codec).splitlines()
            tasks = list(dict.fromkeys(row[0] for row in csv.reader(lines) if row and row[0].startswith("\\")))
        except (UnicodeError, csv.Error) as exc:
            raise RuntimeError("Windows-Aufgabenplanung nicht überprüfbar.") from exc
        if result.returncode or not tasks:
            raise RuntimeError("Windows-Aufgabenplanung nicht überprüfbar.")
        return [task for task in tasks
                if "\\" + task.rsplit("\\", 1)[-1].casefold() in self.legacy and self._enabled(task)]

    def check_legacy(self):
        if self.legacy_tasks():
            raise LegacyStartup("Alter SweetSpot-Autostart noch aktiv. Autostart erneut aktivieren, um ihn zu ersetzen.")

    def replace_legacy(self, window=0):
        """Switch the v3 tasks off. They stay registered and can be enabled again in the Task Scheduler."""
        for task in self.legacy_tasks():
            if '"' in task or not task.isprintable():
                raise RuntimeError("Windows-Aufgabenplanung nicht überprüfbar.")
            _elevated(self._scheduler(), subprocess.list2cmdline(["/Change", "/TN", task, "/DISABLE"]), window)
        if self.legacy_tasks():
            raise RuntimeError("Alter Autostart ließ sich nicht abschalten. Bitte in der Windows-Aufgabenplanung deaktivieren.")

    def current(self):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key) as key:
                value, kind = winreg.QueryValueEx(key, self.name)
        except FileNotFoundError:
            return None
        if kind != winreg.REG_SZ:
            raise RuntimeError("Fremder Wert am Registrierungspfad. Windows-Autostart prüfen.")
        return value

    def install(self, command):
        import winreg
        old = self.current()
        if old is not None and old != command:
            raise RuntimeError("Anderer SweetSpot-Anmeldebefehl vorhanden. Zuerst deaktivieren.")
        if old is None:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self.key, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, self.name, 0, winreg.REG_SZ, command)
        if self.current() != command:
            raise RuntimeError("Windows-Anmeldebefehl nicht bestätigt.")

    def remove(self, command):
        import winreg
        old = self.current()
        if old is None:
            return
        if old != command:
            raise RuntimeError("Geänderter Windows-Anmeldebefehl bleibt unangetastet. Autostart prüfen.")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, self.name)
        if self.current() is not None:
            raise RuntimeError("Windows-Anmeldebefehl blieb registriert.")


def _xdg_arg(arg):
    # freedesktop Desktop Entry spec §7. Escape Exec quoting, then string escapes.
    quoted = "".join(("\\" if c in '"$\\`' else "") + c for c in arg)
    return '"' + quoted.replace("\\", "\\\\").replace("%", "%%") + '"'


class Linux:
    # PMFW curve points are readable, but the prior fan mode cannot be captured
    # by a new worker without an explicit user-requested factory reset.
    manual_fan_login = False

    def __init__(self):
        home = Path(os.environ.get("XDG_CONFIG_HOME", ""))
        if not home.is_absolute():
            home = Path.home() / ".config"
        self.path = home / "autostart" / "org.spawnitems.sweetspot.desktop"

    @property
    def location(self):
        return str(self.path.resolve())

    @staticmethod
    def render(argv):
        _check_args(argv)
        if "=" in argv[0]:
            raise ValueError("Ungültiger Programmpfad für XDG-Autostart.")
        command = " ".join(_xdg_arg(arg) for arg in argv)
        result = ("[Desktop Entry]\nType=Application\nName=SweetSpot Tuner\n"
                  "Comment=Monitor the validated AMD GPU profile\nTerminal=false\n"
                  f"Exec={command}\n")
        if len(result.encode("utf-8")) > 16384:
            raise ValueError("Anmeldebefehl zu lang.")
        return result

    @staticmethod
    def check_legacy():
        result = _run(["/usr/bin/systemctl", "show", "rdna4-sweetspot.service",
                       "--no-pager", "--property=LoadState,UnitFileState,ActiveState"])
        states = dict(line.split("=", 1) for line in result.stdout.decode("ascii", "replace").splitlines() if "=" in line)
        if (result.returncode or states.get("LoadState") not in {"loaded", "not-found", "masked"}
                or "ActiveState" not in states):
            raise RuntimeError("v3-Dienst rdna4-sweetspot.service nicht überprüfbar.")
        if (states["ActiveState"] != "inactive" or (states["LoadState"] == "loaded"
                and states.get("UnitFileState") not in {"disabled", "masked", "masked-runtime"})):
            raise LegacyStartup("v3-Dienst rdna4-sweetspot.service aktiv. Vor dem v4-Autostart in v3 deaktivieren.")

    @classmethod
    def replace_legacy(cls, window=0):
        """Switch the v3 service off through Polkit. The unit has no stop command, so the GPU values stay as they are."""
        try:
            cls.check_legacy()
            return
        except LegacyStartup:
            pass
        try:
            result = subprocess.run(["/usr/bin/pkexec", "/usr/bin/systemctl", "disable", "--now", "rdna4-sweetspot.service"],
                                    capture_output=True, timeout=180)
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError("v3-Dienst rdna4-sweetspot.service aktiv. Vor dem v4-Autostart in v3 deaktivieren.") from exc
        if result.returncode in (126, 127):
            raise Declined("Abfrage abgelehnt. Der bisherige Autostart bleibt unverändert.")
        cls.check_legacy()

    def current(self):
        if self.path.is_symlink():
            raise RuntimeError("Symbolischer Link am Autostartpfad. XDG-Eintrag prüfen.")
        try:
            if not self.path.is_file():
                if self.path.exists():
                    raise RuntimeError("Ungültiger Dateityp am Autostartpfad.")
                return None
            with self.path.open("rb") as handle:
                raw = handle.read(16385)
            if len(raw) > 16384:
                raise RuntimeError("XDG-Eintrag zu groß.")
            return raw.decode("utf-8")
        except FileNotFoundError:
            return None

    def install(self, command):
        old = self.current()
        if old is not None and old != command:
            raise RuntimeError("Geänderter XDG-Autostart vorhanden. Zuerst deaktivieren.")
        if old is None:
            self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            with tempfile.NamedTemporaryFile("wb", dir=self.path.parent, delete=False) as handle:
                tmp = Path(handle.name)
                try:
                    handle.write(command.encode("utf-8"))
                    handle.flush()
                    os.fsync(handle.fileno())
                    handle.close()
                    # Publish atomically and fail if another writer claimed the entry.
                    os.link(tmp, self.path)
                finally:
                    tmp.unlink(missing_ok=True)
        if self.current() != command:
            raise RuntimeError("XDG-Anmeldebefehl nicht bestätigt.")

    def remove(self, command):
        old = self.current()
        if old is None:
            return
        if old != command:
            raise RuntimeError("Geänderte XDG-Datei bleibt unangetastet. Autostart prüfen.")
        self.path.unlink()
        if self.current() is not None:
            raise RuntimeError("XDG-Autostart blieb registriert.")


def desktop():
    if sys.platform == "win32":
        return Windows()
    if sys.platform == "linux":
        return Linux()
    raise RuntimeError("Anmeldung nur unter Windows und Linux verfügbar.")

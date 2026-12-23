"""Bound, timeout-limited ADLX process calls. No shell, index fallback or write retries."""
import ctypes
from functools import lru_cache
import json
import re
import subprocess
import time

from backends import BIN, SensorDelay

BRIDGE = BIN / "rdna4_adlx_bridge.exe"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _invoke(*args: str) -> dict:
    try:
        result = subprocess.run([str(BRIDGE), *args], stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=8, creationflags=_NO_WINDOW)
        data = json.loads(result.stdout)
    except subprocess.TimeoutExpired as exc:
        raise SensorDelay("ADLX reagiert nicht. Den Treiber und die aktuellen Einstellungen prüfen.") from exc
    except PermissionError as exc:
        raise RuntimeError("Windows verweigert den Start der ADLX-Bridge. Ausführungsrechte und App-Kontrolle prüfen.") from exc
    except OSError as exc:
        raise RuntimeError(f"ADLX-Bridge nicht ausführbar. Windows-Build prüfen. {exc}") from exc
    except ValueError as exc:
        raise RuntimeError(f"Ungültige ADLX-Antwort (0x{result.returncode & 0xFFFFFFFF:08X}).") from exc
    if not isinstance(data, dict):
        raise RuntimeError("Ungültiges ADLX-Datenformat.")
    if result.returncode or data.get("status") != "ok" or "error" in data:
        if data.get("code") == 18:  # ADLX_RESET_NEEDED
            raise RuntimeError("ADLX verlangt zuerst einen Werksreset. Bestehende Einstellungen in Adrenalin prüfen.")
        raise RuntimeError(f"ADLX fehlgeschlagen ({data.get('code', result.returncode)}). {data.get('error', '')}")
    return data


def _discover():
    reply = _invoke("--list-gpus")
    if type(reply.get("hal")) is not int or reply["hal"] != 3:
        raise RuntimeError("Veraltete ADLX-Bridge. Die aktuelle rdna4_adlx_bridge.exe aus dem Windows-Build verwenden.")
    if type(reply.get("adlx_legacy_mode")) is not bool or not isinstance(reply.get("gpus"), list):
        raise RuntimeError("ADLX lieferte keine gültige GPU-Liste.")
    cards = {}
    uids, buses = set(), set()
    for item in reply["gpus"]:
        if not isinstance(item, dict):
            raise RuntimeError("ADLX lieferte einen ungültigen GPU-Eintrag.")
        if item.get("type") != "discrete":
            continue
        uid, bus, dev = item.get("unique_id"), item.get("mapped_bus"), item.get("device_id")
        if (type(uid) is not int or uid <= 0 or type(bus) is not int or not 0 <= bus <= 255
                or not isinstance(dev, str) or not re.fullmatch(r"[a-fA-F0-9]{4}", dev)
                or not isinstance(item.get("name"), str)):
            raise RuntimeError("ADLX konnte die PCI-Adresse der Grafikkarte nicht sicher zuordnen.")
        if uid in uids or bus in buses:
            raise RuntimeError("ADLX meldet eine mehrdeutige GPU-Zuordnung.")
        uids.add(uid)
        buses.add(bus)
        cards[f"adlx-{dev.lower()}-{uid}"] = item
    return cards, reply["adlx_legacy_mode"]


def list_devices() -> list[tuple[str, str]]:
    return [(uid, card["name"]) for uid, card in _discover()[0].items()]


def _exclusive(uid):
    """A non-inheritable kernel object covers other accounts and concurrent desktops."""
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    kernel.CloseHandle.restype = ctypes.c_int
    ctypes.set_last_error(0)
    handle = kernel.CreateMutexW(None, False, "Global\\SweetSpot-" + uid)
    if not handle or ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        if handle:
            kernel.CloseHandle(handle)
        raise RuntimeError("GPU ist durch eine andere SweetSpot-Sitzung belegt oder nicht exklusiv zugänglich.")
    return lambda: kernel.CloseHandle(handle)


@lru_cache(maxsize=1)
def _peek():
    peek = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800).PeekNamedPipe
    peek.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                     ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p)
    peek.restype = ctypes.c_int
    return peek


def _available(pipe):
    import msvcrt
    count = ctypes.c_uint32()
    if not _peek()(msvcrt.get_osfhandle(pipe.fileno()), None, 0, None, ctypes.byref(count), None):
        raise ctypes.WinError(ctypes.get_last_error())
    return count.value


class _Sensors:
    """One outstanding request. The HAL worker owns both pipe ends, no reader thread."""
    def __init__(self):
        self.child = None
        self.request = 0
        self.last_ms = -1

    def read(self, args):
        try:
            return self._request(args)
        except (OSError, ValueError, RuntimeError) as exc:
            self.close()
            kind = SensorDelay if isinstance(exc, SensorDelay) else RuntimeError
            raise kind(f"ADLX-Messung fehlgeschlagen. {exc}") from exc

    def _request(self, args):
        deadline = time.monotonic() + (3 if self.child is None else 1.5)
        if self.child is None:
            self.child = subprocess.Popen([str(BRIDGE), *args, "--sample-pipe"], stdin=subprocess.PIPE,
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                                          creationflags=_NO_WINDOW)
        child = self.child
        self.request = self.request % 2147483647 + 1
        command = f"{self.request}\n".encode("ascii")
        if child.stdin.write(command) != len(command):
            raise RuntimeError("Unvollständige Sensoranfrage.")
        raw = bytearray()
        while time.monotonic() < deadline:
            if child.poll() is not None:
                raise RuntimeError("ADLX-Messprozess wurde beendet.")
            size = _available(child.stdout)
            if size + len(raw) > 4096:
                raise RuntimeError("ADLX-Antwort zu groß.")
            if size:
                raw.extend(child.stdout.read(size))
                if raw.endswith(b"\n"):
                    data = json.loads(raw)
                    if (not isinstance(data, dict) or data.get("status") != "ok" or "error" in data
                            or type(data.get("request")) is not int or data["request"] != self.request
                            or type(data.get("sample_ms")) is not int or data["sample_ms"] <= self.last_ms):
                        raise RuntimeError("Veraltete oder ungültige ADLX-Antwort.")
                    self.last_ms = data["sample_ms"]
                    return data
            time.sleep(.01)
        raise SensorDelay("Zeitüberschreitung beim Sensorabruf.")

    def close(self):
        child = self.child
        if child is None:
            return
        try:
            child.stdin.close()
            try:
                child.wait(timeout=.25)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError("ADLX-Messprozess konnte nicht beendet werden.") from exc
        finally:
            child.stdout.close()
        self.child = None
        self.last_ms = -1


class Bridge:
    def __init__(self, gpu=None):
        cards, legacy = _discover()
        if gpu is None and len(cards) == 1:
            gpu = next(iter(cards))
        if gpu not in cards:
            if not cards:
                raise RuntimeError("ADLX meldet keine diskrete Radeon-Grafikkarte.")
            raise RuntimeError("GPU nicht eindeutig. Mit --gpu eine ID aus der Geräteliste auswählen.")
        self.devices = [(uid, entry["name"]) for uid, entry in cards.items()]
        card = cards[gpu]
        self.uid, self.name = gpu, card["name"]
        self.bus, self.driver_id = card["mapped_bus"], card["unique_id"]
        options = ("--adlx-legacy",) if legacy else ()
        self.args = (*options, "--gpu", f"uid:{self.driver_id}", "--bind", str(self.bus), card["device_id"])
        self._release = _exclusive(self.uid)
        self._sensors = _Sensors()

    def close(self):
        if self._release is not None:
            self._sensors.close()
            self._release()
            self._release = None

    def read(self, command):
        if not self._release:
            raise RuntimeError("ADLX-Verbindung geschlossen.")
        data = self._sensors.read(self.args) if command == "--status" else _invoke(*self.args, command)
        if (type(data.get("unique_id")) is not int or data["unique_id"] != self.driver_id
                or type(data.get("pci_bus")) is not int or data["pci_bus"] != self.bus):
            self._sensors.close()
            raise RuntimeError("ADLX antwortet für eine andere Grafikkarte.")
        return data

    def write(self, *args):
        if not self._release:
            raise RuntimeError("ADLX-Verbindung geschlossen.")
        # A tuning change invalidates every metrics object. Drain and reap
        # the old ADLX process before dispatching even the first write.
        self._sensors.close()
        return _invoke(*self.args, *args)

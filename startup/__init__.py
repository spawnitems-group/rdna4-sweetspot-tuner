"""Opt-in login profile, bound to one GPU and one successful, supervised validation."""
from contextlib import closing
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import platform
import secrets
import sys
from types import SimpleNamespace

from engine.options import Options
from profiles import Journal, atomic, identity, read
from .registration import LegacyStartup, desktop

__all__ = ["LegacyStartup", "Manager", "desktop", "safer"]

SCHEMA = "sweetspot/login/1"


def _argv(device):
    exe = Path(sys.executable).absolute()
    if not exe.is_file():
        raise RuntimeError("Startprogramm nicht gefunden.")
    args = [str(exe)]
    if not getattr(sys, "frozen", False):
        script = Path(__file__).resolve().parents[1] / "sweetspot.py"
        if not script.is_file():
            raise RuntimeError("SweetSpot-Startskript fehlt.")
        args.extend(("-E", "-s", str(script)))
    return [*args, "--gpu", device.uid, "--login"]


def _checksum(record):
    # Detect accidental edits and torn state files. This is not a trusted signature.
    data = json.dumps(record, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _read_private(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink > 1:
        raise ValueError("Anmeldedatei fehlt oder ist verknüpft. Bitte neu einrichten.")
    return read(path)


def _driver(device, info, simulated):
    if simulated and info is None:
        info = {"driver": 1, "vendor": 0x1002, "device_id": 123, "pci_bus": device.bus}
    required = ("vendor", "device_id", "pci_bus", "driver")
    if (type(info) is not dict or any(type(info.get(k)) is not int for k in required)
            or info["vendor"] != 0x1002 or info["pci_bus"] != device.bus
            or not 1 <= info["device_id"] <= 0xffff or not 1 <= info["driver"] <= 0xffffffff):
        raise RuntimeError("Vulkan-Gerät oder Treiberversion für die Anmeldung nicht eindeutig.")
    # Mesa and the kernel amdgpu module can change independently.
    return {**{k: info[k] for k in required}, "kernel": platform.release() if sys.platform == "linux" and not simulated else None,
            "limits": {k: [lim.low, lim.high, lim.step, lim.mode, lim.default] for k, lim in device.controls.items()}}


def safer(device, values):
    """Offer one conservative, untested draft. Never authorize a retry from this result."""
    result = {}
    for key, value in values.items():
        limit = device.controls.get(key)
        if not limit or not limit.accepts(value):
            continue
        if key == "uv":
            steps = (device.policy.reserve_mv + limit.step - 1) // limit.step
            value = min(0, value + steps * limit.step)
        elif key == "vram":
            # Never guess a stock frequency or convert between native MHz conventions.
            if limit.default is None:
                continue
            drop = max(1, (limit.default + 100 * limit.step - 1) // (100 * limit.step))
            if value > limit.default:
                value = max(limit.default, value - drop * limit.step)
        elif key in ("power", "clock"):
            if limit.default is None:
                continue
            value = min(value, limit.default)
        if limit.accepts(value):
            result[key] = value
    if not result or result == values:
        return {}
    try:
        device.validate(result)
    except ValueError:
        return {}
    return result


def _status(phase, message, proposal=None):
    return {"enabled": phase in ("ready", "running"), "phase": phase, "message": message,
            "proposal": proposal or {}}


def _validation(value):
    if (type(value) is not dict or set(value) != {"depth", "max_watts", "min_rate_pct", "sequence"}
            or value.get("depth") == "quick"):
        raise ValueError("Anmeldeprofil unvollständig. Bitte deaktivieren und erneut prüfen.")
    return Options(**value).validation()


class Manager:
    """One user-level login slot. The controller owns hardware and the per-device journal."""

    def __init__(self, directory, simulated=False):
        self.simulated = simulated
        self.os = None if simulated else desktop()
        self.root = Path(directory) / ("login-sim" if simulated else "login")
        self.path = self.root / "profile.state"
        self.owner = self.root / "entry.state"
        self.run_id = None
        self.checked_driver = None
        self.goal, self.safety, self.duration_pct = "balanced", "standard", 100
        self.validation = {}

    def _lock(self):
        # The hardware journal serializes one GPU. Login is shared across this user's GPUs.
        return closing(Journal(self.root, SimpleNamespace(uid="login")))

    def _command(self, device):
        if self.simulated:
            return f"simulation/{device.uid}"
        if device.uid.startswith("mock-"):
            raise RuntimeError("Simulation darf keinen echten Anmeldebefehl installieren.")
        return self.os.render(_argv(device))

    def _save(self, record):
        atomic(self.path, {"data": record, "checksum": _checksum(record)})

    def _read(self):
        raw = _read_private(self.path)
        data = raw.get("data")
        if (type(data) is not dict or raw.get("checksum") != _checksum(data) or data.get("schema") != SCHEMA
                or data.get("phase") not in ("ready", "running", "paused", "disabled")):
            raise ValueError("Anmeldedaten beschädigt. Bitte deaktivieren und erneut prüfen.")
        if data["phase"] != "disabled":
            required = {"schema", "phase", "gpu", "values", "models", "timing", "driver", "command", "goal", "safety"}
            if "duration_pct" in data:
                required.add("duration_pct")
            if "validation" in data:
                required.add("validation")
                _validation(data["validation"])
            if data["phase"] == "running":
                required.add("run_id")
                if type(data.get("run_id")) is not str or len(data["run_id"]) != 32:
                    raise ValueError("Anmeldesitzung unvollständig.")
            if (set(data) != required or type(data.get("driver")) is not dict or type(data.get("values")) is not dict
                    or type(data.get("goal")) is not str or type(data.get("safety")) is not str
                    or type(data["driver"].get("device_id")) is not int):
                raise ValueError("Anmeldeprofil unvollständig. Bitte deaktivieren und erneut prüfen.")
            Options(goal=data["goal"], safety=data["safety"], duration_pct=data.get("duration_pct", 100))
        return data

    def _entry(self, record):
        # Separate ownership proof survives profile corruption and records the exact
        # settings that were approved. Driver fingerprints can change after a retest.
        binding = {key: record[key] for key in ("gpu", "models", "values", "timing", "goal", "safety")}
        for key in ("duration_pct", "validation"):
            if key in record:
                binding[key] = record[key]
        return {"command": record["command"], "location": self.os.location if self.os else "simulation",
                "profile": _checksum(binding)}

    def _validate_values(self, device, values):
        device.validate(values)
        if self.os and "fan" in values and not self.os.manual_fan_login:
            raise RuntimeError("Linux kann den Lüftermodus bei der Anmeldung nicht auslesen. "
                               "Profil ohne eigene Lüfterkurve prüfen und freigeben.")

    def _bound(self, device, record):
        if record.get("gpu") != identity(device):
            raise RuntimeError("Anmeldeprofil gehört zu einer anderen GPU.")
        command = self._command(device)
        if (record.get("command") != command or not self.owner.is_file()
                or _read_private(self.owner) != self._entry(record)
                or (self.os and self.os.current() != command)):
            raise RuntimeError("Anmeldeeintrag oder Programmpfad geändert. Bitte neu einrichten.")
        if record.get("timing") != device.timing or record.get("models") != {k: lim.mode for k, lim in device.controls.items()}:
            raise RuntimeError("Taktmodell oder Speichertiming geändert. Profil neu prüfen.")
        self._validate_values(device, record["values"])

    def enable(self, device, values, vulkan, *, active=False, goal="balanced", safety="standard", duration_pct=100, validation=None):
        """Call only with the controller's last successful result, never with an editor draft."""
        self._validate_values(device, values)
        Options(goal=goal, safety=safety, duration_pct=duration_pct)
        driver = _driver(device, vulkan, self.simulated)
        command = self._command(device)
        record = {"schema": SCHEMA, "phase": "ready", "gpu": identity(device), "values": deepcopy(values),
                  "models": {k: lim.mode for k, lim in device.controls.items()}, "timing": device.timing,
                  "driver": driver, "command": command, "goal": goal, "safety": safety, "duration_pct": duration_pct}
        if validation is not None:
            record["validation"] = _validation(validation)
        if active:
            # The first session can crash before the first login. Arm the same
            # durable interruption latch used by begin() before reporting success.
            record.update(phase="running", run_id=secrets.token_hex(16))
        with self._lock():
            if self.path.is_file():
                old = self._read()
                if old["phase"] != "disabled" and old.get("gpu") != record["gpu"]:
                    raise RuntimeError("Eine andere GPU ist für die Anmeldung eingerichtet. Zuerst deaktivieren.")
                if old["phase"] == "running":
                    raise RuntimeError("Offene Anmeldesitzung. Zuerst zurücknehmen oder deaktivieren.")
            current = None
            if self.os:
                current = self.os.current()
                if self.owner.is_file() and _read_private(self.owner).get("location") != self.os.location:
                    raise RuntimeError("Autostartordner geändert. Den bisherigen Eintrag zuerst deaktivieren.")
                if current not in (None, command):
                    raise RuntimeError("Abweichender Autostart vorhanden. Zuerst deaktivieren.")
                self.os.check_legacy()
            # A crash while installing must leave the launch path disarmed.
            self._save({"schema": SCHEMA, "phase": "disabled"})
            atomic(self.owner, self._entry(record))
            try:
                if self.os:
                    self.os.install(command)
                self._save(record)
            except Exception:
                if self.os and current is None and self.os.current() == command:
                    self.os.remove(command)
                raise
            self.run_id = record.get("run_id")
            self.checked_driver = None
            self.goal, self.safety, self.duration_pct = goal, safety, duration_pct
            self.validation = record.get("validation", {})

    def disable(self):
        with self._lock():
            # Stop applying first. Keep independent ownership proof if removal needs retry.
            self._save({"schema": SCHEMA, "phase": "disabled"})
            self.run_id = self.checked_driver = None
            entry = _read_private(self.owner) if self.os and self.owner.is_file() else {}
            if entry and entry.get("location") != self.os.location:
                raise RuntimeError("Profil gesperrt. Den bisherigen Autostartordner zum Entfernen erneut verwenden.")
            if self.os and self.os.current() is not None:
                if not entry.get("command"):
                    raise RuntimeError("Anmeldeeintrag nicht eindeutig zuordenbar. System-Autostart prüfen.")
                self.os.remove(entry["command"])
            self.owner.unlink(missing_ok=True)

    def status(self, device):
        try:
            if not self.path.is_file():
                if self.owner.exists():
                    return _status("blocked", "Anmeldeprofil fehlt. Autostart deaktivieren und neu prüfen.")
                return _status("disabled", "Anmeldung deaktiviert.")
            record = self._read()
            phase = record["phase"]
            if phase == "disabled":
                if self.os and self.os.current() is not None:
                    return _status("blocked", "Profil gesperrt. Autostart-Eintrag noch vorhanden.")
                return _status(phase, "Anmeldung deaktiviert.")
            self._bound(device, record)
            if phase == "running" and (not self.run_id or self.run_id != record.get("run_id")):
                return _status("interrupted", "Offene Anmeldesitzung. Automatische Übernahme gesperrt.",
                               safer(device, record["values"]))
            if phase == "paused":
                return _status(phase, "Anmeldung pausiert. Profil vor erneuter Freigabe prüfen.",
                               safer(device, record["values"]))
            return _status(phase, "Überwachte Anmeldesitzung." if phase == "running" else "Anmeldung aktiviert.")
        except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
            return _status("blocked", str(exc))

    def begin(self, device):
        """Latch before starting the cold check. An interrupted attempt never retries itself."""
        with self._lock():
            if self.run_id or not self.path.is_file():
                raise RuntimeError("Anmeldung nicht freigegeben oder bereits aktiv.")
            record = self._read()
            if record["phase"] != "ready":
                raise RuntimeError("Anmeldung gesperrt. Erst Profil und Wiederherstellung prüfen.")
            self._bound(device, record)
            if self.os:
                self.os.check_legacy()
            run_id = secrets.token_hex(16)
            self._save({**record, "phase": "running", "run_id": run_id})
            self.run_id = run_id
            self.checked_driver = None
            self.goal, self.safety = record["goal"], record["safety"]
            self.duration_pct = record.get("duration_pct", 100)
            self.validation = record.get("validation", {})
            return deepcopy(record["values"])

    def _running(self):
        record = self._read()
        if not self.run_id or record["phase"] != "running" or self.run_id != record.get("run_id"):
            raise RuntimeError("Anmeldung nicht mehr freigegeben.")
        return record

    def verify(self, device, vulkan):
        """True requires full validation before updating the recorded driver via verified()."""
        self.checked_driver = None
        record = self._running()
        self._bound(device, record)
        current = _driver(device, vulkan, self.simulated)
        if current["device_id"] != record["driver"]["device_id"]:
            raise RuntimeError("Vulkan-Geräte-ID stimmt nicht mit dem Anmeldeprofil überein.")
        self.checked_driver = current
        return current != record["driver"]

    def verified(self, device, vulkan):
        with self._lock():
            record = self._running()
            self._bound(device, record)
            if not self.checked_driver or _driver(device, vulkan, self.simulated) != self.checked_driver:
                raise RuntimeError("Treiber seit der Vorprüfung geändert.")
            self._save({**record, "driver": self.checked_driver})

    def fail(self, device):
        with self._lock():
            if not self.path.is_file():
                return {}
            record = self._read()
            if record["phase"] not in ("running", "ready") or record.get("gpu") != identity(device):
                return {}
            if record["phase"] == "running":
                self._running()
            record.pop("run_id", None)
            self._save({**record, "phase": "paused"})
            self.run_id = self.checked_driver = None
            return safer(device, record["values"])

    def finish(self):
        """Only after a clean abort or verified rollback. Never clear another process's latch."""
        if not self.run_id:
            return
        with self._lock():
            record = self._running()
            record.pop("run_id")
            self._save({**record, "phase": "ready"})
            self.run_id = self.checked_driver = None

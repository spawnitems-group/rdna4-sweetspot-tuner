"""Portable profile exchange and private recovery state."""
import hashlib
import json
import os
import re
from pathlib import Path
import tempfile
from capabilities import Device


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as handle:
        temp = Path(handle.name)
        try:
            json.dump(data, handle, indent=2, allow_nan=False, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            os.replace(temp, path)
            if os.name == "posix":
                fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        finally:
            handle.close()
            temp.unlink(missing_ok=True)


def _unique(items):
    result = {}
    for key, val in items:
        if key in result:
            raise ValueError(f"Doppeltes Feld im Profil: {key}")
        result[key] = val
    return result


def read(path, maximum=65536):
    with open(path, "rb") as f:
        raw = f.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("Profil überschreitet 64 KiB.")
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    if type(data) is not dict:
        raise ValueError("Ungültiges Profilformat.")
    return data


def identity(device):
    return {"uid": device.uid, "name": device.name, "bus": device.bus, "generation": device.generation}


def _same_gpu(saved, device):
    # JSON booleans and floats compare equal to 0/1 and integers in Python.
    expected = identity(device)
    return (type(saved) is dict and saved == expected
            and all(type(saved[key]) is type(value) for key, value in expected.items()))


def export_path(path):
    dest = Path(path)
    if dest.suffix.lower() != ".json" or dest.is_symlink() or ":" in dest.name:
        raise ValueError("Für den Export bitte eine reguläre .json-Datei angeben.")
    return dest


def save_profile(path, device: Device, values):
    path = export_path(path)
    atomic(path, profile_data(device, values))


def profile_data(device, values):
    device.validate(values)
    return {"schema": "sweetspot/1", "gpu": identity(device), "timing": device.timing,
                  "models": {k: v.mode for k, v in device.controls.items()}, "values": values}


def load_profile(path, device: Device):
    return decode_profile(read(path), device)


def decode_profile(data, device):
    if "schema" in data:
        if (set(data) != {"schema", "gpu", "timing", "models", "values"} or data.get("schema") != "sweetspot/1"
                or not _same_gpu(data.get("gpu"), device)):
            raise ValueError("Profilversion oder GPU-Zuordnung passt nicht.")
        if data.get("models") != {k: v.mode for k, v in device.controls.items()} or data.get("timing") != device.timing:
            raise ValueError("Taktmodell oder Speichertiming hat sich geändert.")
        values = data.get("values")
    else:
        # Import matching v3 settings for preview only. Old startup flags never transfer.
        if (data.get("gpu_name") != device.name or type(data.get("pci_bus")) is not int
                or data["pci_bus"] != device.bus or "uv_mv" not in data or data.get("fan") is not None):
            raise ValueError("Ungültiges Altprofil oder nicht übertragbare Lüfterkurve.")
        windows = re.fullmatch(r"adlx-[0-9a-f]{4}-(\d+)", device.uid)
        if windows:
            timing = data.get("fast_timing")
            uv = device.controls.get("uv")
            if (not uv or type(data.get("gpu_id")) is not int or int(windows[1]) != data["gpu_id"]
                    or type(timing) is not int or timing not in (0, 1)
                    or device.timing != ("Standard", "Fast")[timing]
                    or data.get("legacy_abs") is not (uv.mode == "absolute")):
                raise ValueError("Altes ADLX-Profil passt nicht zu GPU, Timing oder Spannungsmodell.")
        elif not re.fullmatch(r"[a-f0-9]{4}:[a-f0-9]{2}:[a-f0-9]{2}\.\d", str(data.get("gpu"))) or (
                data["gpu"] != device.uid.split("-")[0] or "fast_timing" in data):
            raise ValueError("PCI-Adresse des alten Profils passt nicht zur GPU.")
        values = {new: data[old] for old, new in (("uv_mv", "uv"), ("vram_mhz", "vram"),
                  ("power_pct", "power"), ("clock_cap", "clock")) if data.get(old) is not None}
    device.validate(values)
    return values


def state_dir():
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "SweetSpot"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "sweetspot"


_JOURNAL = "sweetspot/recovery/2"
_INVALID = "Sicherung ungültig oder Wiederherstellung zuvor unterbrochen. Werkseinstellungen prüfen."


def _limits(device):
    # Current values and timing may have changed due to the interrupted write.
    # The Linux worker can also lose cached factory values on restart.
    return {key: [limit.mode, limit.low, limit.high, limit.step]
            for key, limit in device.controls.items()}


def _encode(data):
    return json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("ascii")


def _recovery_record(device, snapshot, phase):
    body = {"schema": _JOURNAL, "gpu": identity(device), "limits": _limits(device),
            "snapshot": snapshot, "phase": phase}
    # Detect accidental corruption, including edits that still fit the driver
    # range. A local checksum is not an authenticity or driver identity proof.
    return {**body, "checksum": hashlib.sha256(_encode(body)).hexdigest()}


def _valid_snapshot(device, snapshot):
    if type(snapshot) is not dict or type(snapshot.get("values")) is not dict:
        return False
    if "uid" in snapshot:  # ADLX
        if (set(snapshot) != {"uid", "bus", "version", "timing", "models", "zero", "values"}
                or type(snapshot["version"]) is not int or snapshot["version"] != 2
                or type(snapshot["bus"]) is not int or snapshot["bus"] != device.bus
                or snapshot["uid"] != device.uid
                or snapshot["models"] != {key: lim.mode for key, lim in device.controls.items()}):
            return False
    elif (snapshot.get("gpu") != device.uid
          or set(snapshot) - {"gpu", "values", "auto_curve"}):
        return False
    values = snapshot["values"]
    # Fan mode and raw ADLX timing are checked again by the respective backend.
    # A restarted AMDGPU worker may first learn its automatic curve from this file.
    # A HAL can retain a read-only setting in its complete snapshot. The set
    # exposed for tuning may be smaller and must not be extended by this file.
    if (not values or not device.controls.keys() <= values.keys() or (device.fan and "fan" not in values)
            or any(key not in {"uv", "power", "clock", "vram"} or type(value) is not int
                   for key, value in values.items() if key != "fan")):
        return False
    if "fan" in values:
        points = values["fan"]
        if (type(points) is not list or (device.fan and len(points) != len(device.fan))
                or any(type(p) is not list or len(p) != 2 or any(type(x) is not int for x in p) for p in points)):
            return False
    return all(limit.accepts(values[key]) for key, limit in device.controls.items())


class Journal:
    """One writer per local app account and physical device, released by the OS on death."""
    def __init__(self, directory, device):
        directory = Path(directory)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        token = hashlib.sha256(str(device.uid).encode()).hexdigest()[:20]
        self.path = directory / (token + ".pending")
        self.handle = self.path.with_suffix(".lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.close()
            raise RuntimeError("Ein anderer Tuner verwendet diese GPU bereits.") from exc

    def begin(self, device, snapshot):
        if self.path.exists() or self.path.is_symlink():
            raise RuntimeError("Offene Wiederherstellung. Bitte zuerst zurücksetzen.")
        if not _valid_snapshot(device, snapshot):
            raise RuntimeError(_INVALID)
        record = _recovery_record(device, snapshot, "active")
        # Refuse to arm a transaction we could not read back after a crash.
        if len(json.dumps(record, indent=2, ensure_ascii=False).encode("utf-8")) > 65536:
            raise RuntimeError(_INVALID)
        atomic(self.path, record)

    def _transition(self, device, sources, phase):
        if self.path.is_symlink() or not self.path.is_file() or self.path.stat().st_nlink != 1:
            raise RuntimeError(_INVALID)
        try:
            data = read(self.path)
            snapshot = data.get("snapshot")
            source = data.get("phase")
            if (source not in sources or not _same_gpu(data.get("gpu"), device)
                    or not _valid_snapshot(device, snapshot)):
                raise RuntimeError(_INVALID)
            # Only the exact v4.2 envelope lacks a checksum. The next durable
            # transition upgrades it while preserving the original values.
            if set(data) != {"gpu", "snapshot", "phase"}:
                expected = _recovery_record(device, snapshot, source)
                if _encode(data) != _encode(expected):
                    raise RuntimeError(_INVALID)
            elif source != "active":
                raise RuntimeError(_INVALID)
            marked = _recovery_record(device, snapshot, phase)
        except (ValueError, TypeError, RecursionError, OverflowError) as exc:
            raise RuntimeError(_INVALID) from exc
        atomic(self.path, marked)
        return snapshot

    def mark_restoring(self, device):
        return self._transition(device, ("active", "ended"), "restoring")

    def mark_ended(self, device):
        """The desktop session ends in order while the values are still set. The next start may restore on its own."""
        return self._transition(device, ("active",), "ended")

    def ended(self):
        try:
            return not self.path.is_symlink() and self.path.is_file() and read(self.path).get("phase") == "ended"
        except (OSError, ValueError, RecursionError):
            return False

    def clear(self):
        self.path.unlink(missing_ok=True)

    def close(self):
        self.handle.close()

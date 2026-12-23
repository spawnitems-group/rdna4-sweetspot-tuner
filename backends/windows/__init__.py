"""Windows HAL. All control values are in the same units as Device.controls."""
import math
import time

from capabilities import BY_GENERATION, Device, Limit, identify, validate_curve
from .bridge import Bridge, list_devices
from .events import check_health

__all__ = ["Backend", "list_devices"]
_TIMING = ("Standard", "Fast", "Fast 2", "Auto", "Level 1", "Level 2")
_SENSORS = ("temp_c", "hotspot_c", "memory_c", "gpu_mhz", "effective_mhz", "vram_mhz", "voltage_mv", "power_w", "fan_rpm", "vram_used_mb", "busy_pct")


def _limit(data: dict, key: str) -> Limit:
    return Limit(*(data.get(f"{key}_{field}") for field in ("min", "max", "step", "cur", "default")))


def _restorable_timing(data, timing):
    if data.get("timing_supported") is False:
        return timing is None
    available = data.get("timings")
    return (data.get("timing_supported") is True and type(timing) is int and 0 <= timing < len(_TIMING)
            and type(available) is list and all(type(t) is int for t in available) and timing in available)


def _controls(data: dict, generation: int) -> dict[str, Limit]:
    family = BY_GENERATION.get(generation)
    if not family:
        return {}
    result = {}
    voltage = _limit(data, "volt")
    if voltage.accepts(voltage.current):
        absolute = voltage.low > 0
        # The range maximum may be an overvolt. Only the ADLX factory value
        # identifies the reference on cards using absolute millivolts.
        base = voltage.default if data.get("volt_has_default") is True else None
        if not absolute and base in (None, 0):
            base = 0
        mode = "absolute" if absolute else "offset"
        if (voltage.accepts(base) and mode in family.voltage_models and voltage.current <= base
                and (absolute or base == 0) and voltage.low < base):
            result["uv"] = Limit(voltage.low - base, 0, voltage.step, voltage.current - base, 0, mode)
    memory = _limit(data, "vram")
    if memory.accepts(memory.current) and memory.low > 0 and _restorable_timing(data, data.get("timing_cur")):
        default = memory.default if memory.accepts(memory.default) else None
        result["vram"] = Limit(memory.low, memory.high, memory.step, memory.current, default)
    clock = _limit(data, "clock")
    if clock.accepts(clock.current):
        mode = "offset" if clock.low < 0 else "absolute"
        low = clock.low
        if mode == "absolute" and type(data.get("clock_floor")) is int:
            low += max(0, (data["clock_floor"] - low + clock.step - 1) // clock.step) * clock.step
        if mode in family.clock_models and low <= clock.current and (mode == "offset" or low > 0):
            default = clock.default if clock.accepts(clock.default) else None
            result["clock"] = Limit(low, clock.high, clock.step, clock.current, default if default is not None and default >= low else None, mode)
    power = _limit(data, "power")
    if power.accepts(power.current) and power.accepts(0) and power.default in (None, 0):
        result["power"] = Limit(power.low, power.high, power.step, power.current, 0, "offset")
    return result


def _curve(points, count, data):
    validate_curve(points, count)
    temp, speed = _limit(data, "fan_temp"), _limit(data, "fan_speed")
    for t, s in points:
        if not temp.accepts(t) or not speed.accepts(s):
            raise ValueError("Lüfterpunkt außerhalb des ADLX-Bereichs.")
    return tuple(tuple(pair) for pair in points)


def _device(bridge, data):
    generation = identify(bridge.name)
    controls = _controls(data, generation)
    notes = []
    for field, name in (("uv", "Spannung"), ("clock", "Maximaltakt"), ("vram", "VRAM"), ("power", "Power-Limit")):
        if field not in controls:
            notes.append(f"{name} gesperrt. ADLX liefert kein passendes Modell, Raster oder Readback.")
    fan = ()
    if (generation and isinstance(data.get("curve"), list) and type(data.get("zero_rpm")) is int
            and data["zero_rpm"] in (0, 1)):
        try:
            fan = _curve(data["curve"], len(data["curve"]), data)
        except ValueError:
            notes.append("ADLX-Lüfterkurve nicht sicher wiederherstellbar.")
    t = data.get("timing_cur")
    timing = _TIMING[t] if type(t) is int and 0 <= t < len(_TIMING) else None
    if "vram_cur" in data and not _restorable_timing(data, t):
        notes.append("ADLX kann die aktuellen Speichertimings nicht sicher wiederherstellen.")
    return Device(bridge.uid, bridge.name, bridge.bus, generation, controls, tuple(notes), fan, timing)


def _snapshot(device, data):
    values = {key: limit.current for key, limit in device.controls.items()}
    if device.fan:
        values["fan"] = [list(pair) for pair in device.fan]
    return {"version": 2, "uid": device.uid, "bus": device.bus, "values": values,
            "models": {k: v.mode for k, v in device.controls.items()},
            "timing": data.get("timing_cur"), "zero": data.get("zero_rpm") if device.fan else None}


class Backend:
    def __init__(self, gpu: str | None = None):
        self._bridge = Bridge(gpu)
        self.devices = getattr(self._bridge, "devices", ())
        self._expected = None
        self._next_read = 0

    def check_health(self, since: float) -> None:
        check_health(since)
        if self._expected is not None and time.monotonic() >= self._next_read:
            # A silent reset may not have reached the Windows logs yet.
            if self.snapshot() != self._expected:
                raise RuntimeError("ADLX-Werte haben sich unerwartet geändert. Treiber-Reset oder zweiter Tuner.")
            self._next_read = time.monotonic() + 5

    def _read(self):
        data = self._bridge.read("--get-limits")
        return _device(self._bridge, data), data

    def describe(self) -> Device:
        return self._read()[0]

    def sample(self) -> dict:
        data = self._bridge.read("--status")
        return {key: data[key] for key in _SENSORS if type(data.get(key)) in (int, float)
                and math.isfinite(data[key]) and data[key] >= 0}

    def snapshot(self) -> dict:
        device, data = self._read()
        if not device.controls:
            raise RuntimeError("Keine wiederherstellbaren ADLX-Einstellungen gefunden.")
        return _snapshot(device, data)

    def _change(self, device: Device, data: dict, target: dict) -> None:
        before = _snapshot(device, data)
        values = target["values"]
        try:
            device.validate(values)
            if "fan" in values:
                _curve(values["fan"], len(device.fan), data)
                if type(target["zero"]) is not int or target["zero"] not in (0, 1):
                    raise ValueError("Ungültiger Zero-RPM-Zustand.")
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc

        write = self._bridge.write
        timing = target["timing"]
        if timing is not None and type(timing) is not int:
            raise RuntimeError("Ungültiges Speichertiming.")
        if timing != before["timing"]:
            if "vram" not in values or not _restorable_timing(data, timing) or timing is None:
                raise RuntimeError("Speichertiming nicht wiederherstellbar.")
            write("--set-timing", str(timing))
            # Timing selection can reset MCLK, so compare to the new readback.
            updated = self.snapshot()
            if updated["timing"] != timing or updated["models"] != target["models"]:
                raise RuntimeError("ADLX-Speichertiming nicht bestätigt.")
            before = updated

        for key in ("power", "clock", "uv", "vram", "fan"):
            if key not in values:
                continue
            value = values[key]
            if value == before["values"].get(key) and (key != "fan" or target["zero"] == before["zero"]):
                continue
            if key == "uv":
                absolute = ("--legacy-abs",) if device.controls["uv"].mode == "absolute" else ()
                write("--set-uv", str(value), *absolute)
            elif key == "vram":
                write("--set-vram", str(value), "-1")  # never change memory timings during a search
            elif key == "fan":
                points = ",".join(f"{temp}:{speed}" for temp, speed in value)
                write("--set-fan", str(target["zero"]), points)
            else:
                write(f"--set-{key}", str(value))
        # Verify the full state, including unchanged controls. ADLX can accept
        # a request without actually changing the value.
        if self.snapshot() != target:
            raise RuntimeError("ADLX-Readback stimmt nicht mit den angeforderten Werten überein.")

    def apply(self, values: dict) -> None:
        device, data = self._read()
        try:
            device.validate(values)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        target = _snapshot(device, data)
        if self._expected is not None and target != self._expected:
            raise RuntimeError("Die Einstellungen wurden während der Prüfung von außen verändert.")
        target["values"].update(values)
        if "fan" in values:
            target["values"]["fan"] = [list(pair) for pair in values["fan"]]
        self._change(device, data, target)
        self._expected = target
        self._next_read = time.monotonic() + 5

    def restore(self, snapshot: dict) -> None:
        device, data = self._read()
        current = _snapshot(device, data)
        if (not isinstance(snapshot, dict) or set(snapshot) != set(current)
                or any(type(current[k]) is not type(snapshot[k]) or current[k] != snapshot[k] for k in ("version", "uid", "bus", "models"))
                or (not device.fan and snapshot["zero"] is not None)
                or not isinstance(snapshot["values"], dict) or set(snapshot["values"]) != set(current["values"])):
            raise RuntimeError("Sicherung und ADLX-Gerät oder Treiberfunktionen passen nicht zusammen.")
        self._change(device, data, snapshot)
        self._expected = None

    def reset(self) -> None:
        before, original = self._read()
        if not before.generation or not before.controls:
            raise RuntimeError("Werksreset ohne eindeutiges ADLX-Gerät gesperrt.")
        if self._bridge.write("--reset").get("at_factory") is not True:
            raise RuntimeError("ADLX konnte den Werksreset nicht bestätigen.")
        # IsAtFactory can return true on a manually tuned card.
        after, data = self._read()
        fan_failed = bool(before.fan) and (not after.fan or data.get("curve") != original.get("curve_default")
                                           or data.get("zero_rpm") != original.get("zero_default"))
        timing_failed = original.get("timing_supported") is True and data.get("timing_cur") not in (0, 3)
        if (data.get("at_factory") is not True or before.controls.keys() != after.controls.keys()
                or any(limit.default is None or after.controls[k].current != limit.default for k, limit in before.controls.items())
                or fan_failed or timing_failed):
            raise RuntimeError("ADLX-Werkswerte nach dem Reset nicht bestätigt. Bitte Adrenalin prüfen.")
        self._expected = None

    def close(self) -> None:
        self._bridge.close()

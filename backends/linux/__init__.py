"""Linux HAL for RDNA cards using amdgpu's native clock, fan and hwmon units."""
from dataclasses import replace
import os
from pathlib import Path
import time

from capabilities import BY_GENERATION, Device, identify
from . import amdgpu, ipc
from .health import check_journal


def list_devices() -> list[tuple[str, str]]:
    return [(card.uid, card.name) for card in amdgpu.discover()]


def _write(path: Path, command: str) -> None:
    data = (command + "\n").encode("ascii")
    try:
        # One sysfs command per write(2). Never create a missing node or follow a replaced file.
        fd = os.open(path, os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            if os.write(fd, data) != len(data):
                raise RuntimeError(f"Unvollständiger Schreibzugriff auf {path.name}.")
        finally:
            os.close(fd)
    except OSError as exc:
        raise RuntimeError(f"amdgpu verweigert {path.name} ({exc.strerror}). Treibergrenzen und Rechte prüfen.") from exc


class Direct:
    def __init__(self, gpu: str | None = None):
        self.card = amdgpu.select(gpu)
        self.device = self.card.device
        self.generation = identify(self.card.name)
        self.od = self.device / "pp_od_clk_voltage"
        self.curve = self.device / "gpu_od" / "fan_ctrl" / "fan_curve"
        self._factory = {}
        # FanMode (auto/linear) is write-only. Only edit once this instance has established
        # auto mode by explicit factory reset, so that automatic control can be restored.
        self._auto_curve = None
        self._closed = False

    def _verify(self) -> None:
        if self._closed:
            raise RuntimeError("Verbindung zur GPU geschlossen.")
        self.card.verify()

    def _hwmon(self) -> Path:
        candidates = [p for p in (self.device / "hwmon").glob("hwmon*") if amdgpu.read(p / "name") == "amdgpu"]
        if len(candidates) != 1:
            raise RuntimeError("AMDGPU-hwmon fehlt oder ist nicht eindeutig.")
        return candidates[0]

    def _guard(self) -> None:
        self._verify()
        if not self.generation:
            raise RuntimeError("Unbekannte GPU. Schreibzugriff deaktiviert.")
        if reason := amdgpu.mask_error():
            raise RuntimeError(reason)
        if not hasattr(os, "geteuid") or os.geteuid() != 0:
            raise RuntimeError("Für Änderungen fehlen die Schreibrechte auf amdgpu-sysfs.")

    def describe(self) -> Device:
        self._verify()
        notes = []
        controls = {}
        points = ()
        reason = amdgpu.mask_error()
        if not self.generation:
            notes.append("Modell unbekannt. AMDGPU-IDs und PCI-Gerät prüfen.")
        elif reason:
            notes.append(reason)
        else:
            text = amdgpu.read(self.od)
            controls = amdgpu.parse_od(text)
            if "clock" in controls and controls["clock"].mode not in BY_GENERATION[self.generation].clock_models:
                del controls["clock"]
                notes.append("Gemeldetes Taktmodell passt nicht zur GPU. Taktsteuerung gesperrt.")
            if not text:
                notes.append("pp_od_clk_voltage fehlt oder ist leer. Treiber und OverDrive-Unterstützung prüfen.")
            elif "uv" not in controls:
                notes.append("Der Treiber meldet keinen verifizierbaren mV-Bereich samt Istwert.")
            for key, default in self._factory.items():
                if key in controls and controls[key].accepts(default):
                    controls[key] = replace(controls[key], default=default)
            if any(limit.default is None for limit in controls.values()):
                notes.append("Absolute Takte beziehen sich bis zum Werksreset auf die Istwerte des Treibers.")
            if power := amdgpu.Power.probe(self._hwmon()):
                controls["power"] = power.limit
            else:
                notes.append("Power-Limit fehlt oder lässt sich nicht verlustfrei als Prozentwert abbilden.")
            if curve := amdgpu.Fan.parse(amdgpu.read(self.curve)):
                if self._auto_curve is None:
                    notes.append("Lüfterkurve erst nach Werksreset verfügbar. Der Treiber meldet den Ausgangsmodus nicht.")
                else:
                    points = curve.points
        return Device(self.card.uid, self.card.name, self.card.bus, self.generation, controls, tuple(notes), points)

    def sample(self) -> dict:
        self._verify()
        return amdgpu.sensors(self.device, self._hwmon())

    def check_health(self, since: float) -> None:
        self._verify()
        check_journal(since)

    @staticmethod
    def _values(device: Device) -> dict:
        values = {key: limit.current for key, limit in device.controls.items()}
        if device.fan:
            values["fan"] = [list(pair) for pair in device.fan]
        return values

    def snapshot(self) -> dict:
        self._guard()
        device = self.describe()
        values = self._values(device)
        if not values:
            raise RuntimeError("Kein auslesbarer Ausgangszustand.")
        saved = {"gpu": device.uid, "values": values}
        if "fan" in values:
            saved["auto_curve"] = self._auto_curve
        return saved

    def _verify_values(self, expected: dict) -> None:
        for attempt in range(2):
            current = self._values(self.describe())
            if current == expected:
                return
            if not attempt:
                time.sleep(0.25)
        diff = ", ".join(sorted(k for k in current.keys() | expected.keys() if current.get(k) != expected.get(k)))
        raise RuntimeError(f"AMDGPU-Rücklesen fehlgeschlagen ({diff}).")

    def _change(self, values: dict, restore: bool) -> None:
        self._guard()
        device = self.describe()
        previous = self._values(device)
        if restore and (not isinstance(values, dict) or values.keys() != previous.keys()):
            raise RuntimeError("GPU-Steuerungen stimmen nicht mit der Sicherung überein.")
        try:
            check = values
            if restore and isinstance(values, dict) and values.get("fan") == self._auto_curve:
                check = {k: v for k, v in values.items() if k != "fan"}
            if check:
                device.validate(check)
            elif not restore:
                raise ValueError("Keine Einstellungen angegeben.")
        except (ValueError, TypeError) as error:
            raise RuntimeError(str(error)) from error
        target = previous | values
        if "fan" in values:
            target["fan"] = [list(pair) for pair in values["fan"]]
            fan = amdgpu.Fan.parse(amdgpu.read(self.curve))
            if not fan or self._auto_curve is None:
                raise RuntimeError("Lüftermodus nicht sicher wiederherstellbar.")
            if target["fan"] != self._auto_curve:
                fan.validate(target["fan"])
        power = None
        if "power" in values:
            power = amdgpu.Power.probe(self._hwmon())
            if not power or power.limit != device.controls["power"]:
                raise RuntimeError("Power-Limit hat sich während der Prüfung geändert.")

        def change(key):
            return key in values and (restore or target[key] != previous[key])

        commands = []
        if change("clock"):
            prefix = "s" if device.controls["clock"].mode == "offset" else "s 1"
            commands.append(f"{prefix} {target['clock']}")
        if change("vram"):
            commands.append(f"m 1 {target['vram']}")
        if change("uv"):
            commands.append(f"vo {target['uv']}")
        # Both endpoints stage fields in the same amdgpu OverDrive table. On restore,
        # replace any partially staged clocks before committing the saved fan state.
        for cmd in commands:
            _write(self.od, cmd)
        if change("fan"):
            if target["fan"] == self._auto_curve:
                _write(self.curve, "r")
            else:
                for index, (temp, pwm) in enumerate(target["fan"]):
                    _write(self.curve, f"{index} {temp} {pwm}")
            _write(self.curve, "c")
        elif commands:
            _write(self.od, "c")
        if change("power"):
            _write(self._hwmon() / "power1_cap", str(power.cap(target["power"])))
        self._verify_values(target)

    def apply(self, values: dict) -> None:
        self._change(values, False)

    def restore(self, snapshot: dict) -> None:
        if (type(snapshot) is not dict or snapshot.get("gpu") != self.card.uid
                or type(snapshot.get("values")) is not dict or not snapshot["values"]):
            raise RuntimeError("Sicherung gehört nicht zu dieser GPU.")
        auto = self._auto_curve
        if "fan" in snapshot["values"]:
            curve = amdgpu.Fan.parse(amdgpu.read(self.curve))
            saved = snapshot.get("auto_curve")
            if (not curve or type(saved) is not list or len(saved) != len(curve.points)
                    or any(type(p) is not list or len(p) != 2 or any(type(n) is not int for n in p) for p in saved)
                    or (auto and auto != saved)):
                raise RuntimeError("Werkseinstellung der Lüfterkurve nicht rekonstruierbar.")
            self._auto_curve = saved
        try:
            self._change(snapshot["values"], True)
        except Exception:
            self._auto_curve = auto
            raise

    def reset(self) -> None:
        self._guard()
        hwmon = self._hwmon()
        controls = amdgpu.parse_od(amdgpu.read(self.od))
        if not controls:
            raise RuntimeError("Kein überprüfbarer OverDrive-Zustand.")
        default = None
        if (hwmon / "power1_cap").exists():
            lo, hi, default = (amdgpu.integer(hwmon / ("power1_cap_" + suffix)) for suffix in ("min", "max", "default"))
            if (lo is None or hi is None or not default or not 0 <= lo <= default <= hi
                    or default % amdgpu.WATT):
                raise RuntimeError("Werkswert des Power-Limits fehlt oder ist unplausibel.")
        before_fan = amdgpu.Fan.parse(amdgpu.read(self.curve))
        _write(self.od, "r")
        _write(self.od, "c")
        if default:
            _write(hwmon / "power1_cap", str(default))
            if amdgpu.integer(hwmon / "power1_cap") != default:
                raise RuntimeError("Werkseinstellung des Power-Limits nicht bestätigt.")
        text = amdgpu.read(self.od)
        actual = amdgpu.parse_od(text)
        if (not controls.keys() <= actual.keys() or not amdgpu.voltage_is_neutral(text)
                or any(lim.mode == "offset" and lim.current != 0 for lim in actual.values())
                or any(k not in actual or actual[k].current != v for k, v in self._factory.items())):
            raise RuntimeError("OverDrive-Reset nicht bestätigt.")
        fan = amdgpu.Fan.parse(amdgpu.read(self.curve))
        if (before_fan or self._auto_curve) and not fan:
            raise RuntimeError("Lüfterkurve nach Werksreset nicht lesbar.")
        if fan:
            observed = [list(pair) for pair in fan.points]
            if self._auto_curve is not None and observed != self._auto_curve:
                raise RuntimeError("Werkskurve des Lüfters nicht bestätigt.")
            self._auto_curve = observed
        self._factory = {key: limit.current for key, limit in actual.items()}

    def close(self) -> None:
        self._closed = True


class Backend(Direct):
    """Unprivileged clients read sysfs directly and delegate only guarded operations."""

    def __init__(self, gpu=None):
        super().__init__(gpu)
        self.client = ipc.Client(self.card.uid)

    @property
    def needs_setup(self):
        return not Path(ipc.SOCKET).is_socket()

    def describe(self) -> Device:
        device = super().describe()
        note = ("Änderungen werden über den lokalen Polkit-Dienst autorisiert." if Path(ipc.SOCKET).is_socket()
                else "Für Änderungen sweetspot-amdgpu.socket installieren und aktivieren.")
        return replace(device, notes=(*device.notes, note))

    def check_health(self, since: float) -> None:
        self._verify()
        epoch = self.client.epoch
        self.client.call("health", since)
        if self.client.epoch != epoch:
            # A newly started worker has no trusted evidence about a prior reset.
            self._factory.clear()
            self._auto_curve = None

    def snapshot(self) -> dict:
        self._verify()
        saved = self.client.call("snapshot")
        if saved.get("gpu") != self.card.uid or saved.get("values") != self._values(self.describe()):
            raise RuntimeError("Lokaler Zustand und Dienstsicherung stimmen nicht überein.")
        return saved

    def apply(self, values: dict) -> None:
        self._verify()
        self.client.call("apply", values)

    def _sync(self, metadata):
        self._auto_curve = metadata["auto_curve"]
        self._factory = metadata["defaults"]

    def restore(self, snapshot: dict) -> None:
        self._verify()
        self._sync(self.client.call("restore", snapshot))

    def reset(self) -> None:
        self._verify()
        self._sync(self.client.call("reset"))

    def close(self) -> None:
        self.client.close()
        super().close()

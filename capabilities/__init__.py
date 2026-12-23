"""RDNA policy. Driver-probed ranges always take precedence over search budgets."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Family:
    generation: int
    models: tuple[str, ...]
    voltage_models: tuple[str, ...]
    clock_models: tuple[str, ...]
    probe_mv: int
    reserve_mv: int
    memory_percent: int
    # Conservative software abort thresholds, not silicon ratings.
    hotspot_stop: int = 100
    memory_stop: int = 96


FAMILIES = (
    Family(2, ("6400", "6500", "6600", "6650", "6700", "6750", "6800", "6900", "6950"),
           ("absolute", "offset"), ("absolute",), 100, 16, 8),
    Family(3, ("7600", "7650", "7700", "7800", "7900"),
           ("absolute", "offset"), ("absolute",), 120, 16, 10),
    Family(4, ("9060", "9070"), ("offset",), ("offset",), 140, 16, 10),
)
BY_GENERATION = {family.generation: family for family in FAMILIES}
BY_MODEL = {model: family.generation for family in FAMILIES for model in family.models}


def identify(name: str) -> int:
    # Desktop RX only. Reject mobility, arbitrary product IDs and unknown SKUs.
    match = re.search(r"\bRX\s*([679]\d{3})(?:\s*(?:XTX|XT|GRE|XL|XTXH))?\b", name, re.I)
    if not match or re.match(r"\s*(?:M|S|MOBILE|LAPTOP)\b", name[match.end():], re.I):
        return 0
    return BY_MODEL.get(match[1], 0)


@dataclass(frozen=True)
class Limit:
    low: int
    high: int
    step: int
    current: int
    default: int | None = None
    mode: str = "absolute"

    def accepts(self, value: int) -> bool:
        return (all(type(v) is int for v in (value, self.low, self.high, self.step))
                and self.step > 0 and self.low <= value <= self.high
                and (value - self.low) % self.step == 0)


@dataclass(frozen=True)
class Device:
    uid: str
    name: str
    bus: int
    generation: int
    controls: dict[str, Limit]
    notes: tuple[str, ...] = ()
    fan: tuple[tuple[int, int], ...] = ()
    timing: str | None = None

    @property
    def policy(self) -> Family:
        family = BY_GENERATION.get(self.generation)
        if not family or not self.uid or type(self.bus) is not int or not 0 <= self.bus <= 255:
            raise ValueError("Keine eindeutig zugeordnete RDNA-GPU mit PCI-Bus.")
        return family

    def validate(self, values: dict) -> None:
        family = self.policy
        if type(values) is not dict or not values:
            raise ValueError("Keine Einstellungen angegeben.")
        for key, value in values.items():
            if key == "fan":
                validate_curve(value, len(self.fan))
                continue
            limit = self.controls.get(key)
            if (key not in {"uv", "clock", "vram", "power"} or not limit or not limit.accepts(value)
                    or not limit.accepts(limit.current)):
                raise ValueError(f"{key} ist nicht verfügbar oder außerhalb der Treibergrenzen.")
            if key == "uv" and (value > 0 or limit.mode not in family.voltage_models):
                raise ValueError("Spannungsmodell oder Offset ungültig.")
            if key == "clock" and limit.mode not in family.clock_models:
                raise ValueError("Taktmodell passt nicht zur GPU.")
            if key == "vram" and value <= 0:
                raise ValueError("Ungültiger Speichertakt.")


def validate_curve(points, length):
    if not length or not isinstance(points, (list, tuple)) or len(points) != length:
        raise ValueError("Lüfterkurve passt nicht zu den Stützpunkten des Treibers.")
    previous = (-1, 0)
    for point in points:
        if (not isinstance(point, (list, tuple)) or len(point) != 2 or any(type(x) is not int for x in point)
                or not previous[0] < point[0] <= 110 or not previous[1] <= point[1] <= 100):
            raise ValueError("Lüfterkurve muss mit der Temperatur ansteigen.")
        previous = point
    if previous[1] < 60:
        raise ValueError("Letzter Lüfterpunkt muss mindestens 60 % erreichen.")

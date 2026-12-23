"""Policy knobs that never bypass the hardware and stability checks."""
from dataclasses import dataclass

SINGLE_STAGES = ("alu", "vram", "gfx", "boost", "idlejump", "varload", "screen", "suite")
POWER_GRID = {
    "balanced": (0, -5, -10, -15),
    "quiet": (0, -5, -10, -15, -20, -25),
    "performance": (0, 5, 10),
}
RESERVES = {"stable": (12, 3), "standard": (0, 2), "aggressive": (-8, 1)}


@dataclass(frozen=True)
class Options:
    goal: str = "balanced"
    safety: str = "standard"
    voltage: bool = True
    memory: bool = True
    power: bool = True
    clock: bool | None = None
    bounds: dict | None = None
    duration_pct: int = 100
    depth: str = "standard"
    max_watts: int | None = None
    min_rate_pct: int | None = None
    sequence: tuple | list | None = None

    def __post_init__(self):
        if not isinstance(self.goal, str) or not isinstance(self.safety, str) or self.goal not in POWER_GRID or self.safety not in RESERVES:
            raise ValueError("Unbekanntes Ziel oder unbekannte Sicherheitsreserve.")
        if type(self.duration_pct) is not int or not 100 <= self.duration_pct <= 300:
            raise ValueError("Prüfdauer muss zwischen 100 und 300 Prozent liegen.")
        if self.depth not in ("quick", "standard", "extended"):
            raise ValueError("Ungültige Prüftiefe.")
        if self.max_watts is not None and (type(self.max_watts) is not int or not 1 <= self.max_watts <= 2000):
            raise ValueError("Verbrauchsziel muss zwischen 1 und 2000 Watt liegen.")
        if self.min_rate_pct is not None and (type(self.min_rate_pct) is not int or not 1 <= self.min_rate_pct <= 100):
            raise ValueError("Leistungsziel muss zwischen 1 und 100 Prozent liegen.")
        if self.sequence is not None:
            if (not isinstance(self.sequence, (tuple, list)) or len(self.sequence) > 8 or
                    any(not isinstance(item, (tuple, list)) or len(item) != 2 or item[0] not in SINGLE_STAGES
                        or type(item[1]) is not int or not 5 <= item[1] <= 600 for item in self.sequence)):
                raise ValueError("Bis zu acht Zusatztests von je 5 bis 600 Sekunden wählen.")
            object.__setattr__(self, "sequence", tuple(tuple(row) for row in self.sequence))
        if self.bounds is not None and type(self.bounds) is not dict:
            raise ValueError("Ungültige Suchgrenzen.")
        if self.clock is None:
            object.__setattr__(self, "clock", self.voltage and self.memory and self.power)
        if any(type(x) is not bool for x in (self.voltage, self.memory, self.power, self.clock)):
            raise ValueError("Ungültige Suchbereiche.")

    def selected(self, device):
        axes = {"uv": self.voltage, "vram": self.memory, "power": self.power, "clock": self.clock}
        keys = {k for k in device.controls if axes.get(k)}
        if not keys:
            raise ValueError("Bitte mindestens einen verfügbaren Suchbereich auswählen.")
        for key, pair in (self.bounds or {}).items():
            if key not in keys or type(pair) not in (tuple, list) or len(pair) != 2:
                raise ValueError("Ungültige Suchgrenzen.")
            limit = device.controls[key]
            base = limit.default if limit.default is not None else limit.current
            if (not all(limit.accepts(v) for v in pair) or not pair[0] <= base <= pair[1]
                    or (key == "uv" and pair[1] > 0)):
                raise ValueError("Suchgrenzen müssen zum Treiberraster passen und den Referenzwert einschließen.")
        return keys

    def span(self, key, limit):
        return (self.bounds or {}).get(key, (limit.low, limit.high))

    def reserve_mv(self, family):
        return max(8, family.reserve_mv + RESERVES[self.safety][0])

    @property
    def memory_steps(self):
        return RESERVES[self.safety][1]

    @property
    def grid(self):
        return POWER_GRID[self.goal]

    @property
    def floor(self):
        return max({"performance": .99, "balanced": .97, "quiet": .95}[self.goal], (self.min_rate_pct or 0) / 100)

    def score(self, speed, watts):
        if self.goal == "performance":
            return speed
        return speed ** (2 if self.goal == "balanced" else 1) / watts

    def duration(self, seconds):
        base = seconds + seconds // 2 if self.safety == "stable" else seconds
        if self.depth == "extended":
            base = (base * 3 + 1) // 2
        return (base * self.duration_pct + 99) // 100

    def validation(self):
        return dict(depth=self.depth, max_watts=self.max_watts, min_rate_pct=self.min_rate_pct, sequence=self.sequence)


DEFAULTS = Options()

"""Predeclared 4.3 comparison design. Pure metadata and software load-model contract."""
from dataclasses import dataclass
from typing import Protocol

from .scenarios import Scenario


@dataclass(frozen=True, slots=True)
class Population:
    key: str
    count: int
    development_seed: int
    holdout_seed: int

    @property
    def split(self):
        return self.count * 9 // 10

    def development(self, index):
        # The final tenth is reserved. The development entry point cannot draw it.
        if type(index) is not int or not 0 <= index < self.split:
            raise ValueError("Index außerhalb der Entwicklungsgruppe. / Index outside development group.")
        return Case(self.key, index, self.development_seed)


# Freeze populations before the first search. Each case ID denotes ONE paired
# input, regardless of how many kernels, self-checks or repetitions see it.
POPULATIONS = (
    Population("cards", 100_000, 431029, 9431029),
    Population("expert", 50_000, 432071, 9432071),
    Population("measurement", 50_000, 433013, 9433013),
)
MODELS = ("electrothermal", "coupled", "transient")
GOALS = ("balanced", "quiet", "performance")
SAFETY = ("standard", "stable", "aggressive")
MIN_RATE_PCT = {"balanced": 97, "quiet": 95, "performance": 99}
MATERIAL_GAIN_PCT = {"balanced": 2, "quiet": 2, "performance": 1}
ALTERNATIVES = 32


def plan():
    """Metadata only. No generator, workload or reserved input is evaluated here."""
    return {
        "schema": "sweetspot/paired-search-plan/1",
        "unit": "one settings-and-card pair, both versions counted once",
        "versions": ["4.2.0", "4.3.0"],
        "populations": [
            {"id_prefix": f"43-{group.key}-", "count": group.count,
             "development": {"seed": group.development_seed, "start": 0, "stop_exclusive": group.split},
             "holdout": {"seed": group.holdout_seed, "start": group.split, "stop_exclusive": group.count}}
            for group in POPULATIONS
        ],
        "models": list(MODELS),
        "min_rate_pct": MIN_RATE_PCT.copy(),
        "material_gain_pct": MATERIAL_GAIN_PCT.copy(),
        "max_independent_alternatives": ALTERNATIVES,
        "false_positive": "recommended but unsafe, outside constraints or non-positive true gain",
        "missed": "no recommendation despite at least one sampled feasible alternative above material gain",
        "metrics": ["verdict", "errors", "false_positive", "missed", "true_gain_pct",
                    "sampled_best_gain_pct", "simulated_seconds", "probe_count", "writes", "retries"],
    }


@dataclass(frozen=True, slots=True)
class Case:
    group: str
    index: int
    seed: int

    @property
    def uid(self):
        return f"43-{self.group}-{self.index:06d}"

    @property
    def generation(self):
        return 2 + self.index % 3

    @property
    def model(self):
        return MODELS[self.index // 3 % 3]

    @property
    def goal(self):
        return GOALS[self.index // 9 % 3]

    @property
    def safety(self):
        return SAFETY[self.index // 27 % 3]

    def stream(self, lane):
        """Disjoint per-case random streams. Worker order and process hashes are irrelevant."""
        if type(lane) is not int or not 0 <= lane < 256:
            raise ValueError("Invalid deterministic stream number")
        return (self.seed << 40) | (self.index << 8) | lane


@dataclass(frozen=True, slots=True)
class Response:
    """Noise-free response. Measurement faults belong to a separate instrument model."""
    gops: float
    vram_gbps: float
    power_w: float
    gpu_mhz: float
    effective_mhz: float
    hotspot_c: float
    memory_c: float
    fan_rpm: int
    stable: bool


class LoadModel(Protocol):
    card: Scenario

    def advance(self, heat: float, stage: str, seconds: int) -> float:
        """Return the thermal state after a workload, in simulated time."""
        ...

    def response(self, values: dict, stage: str, seconds: int, heat: float) -> Response:
        """Evaluate settings without changing them. Heat ranges from cold (0) to soaked (1)."""
        ...

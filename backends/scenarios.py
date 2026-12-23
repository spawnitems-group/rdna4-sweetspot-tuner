"""Seeded synthetic cards for Search and Session. Coefficients are test fixtures, not GPU specifications."""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
import random

from capabilities import Device, Limit
from .mock import Backend


SEED = 481516
KINDS = ("typical", "stretch", "cliff", "soak", "outliers", "limited", "coupled", "pre_tuned",
         "no_watts", "weak", "strong", "noisy", "unknown_default")
# Representative labels only. The generator deliberately varies the operating
# points even for cards with the same label, including native half-rate VRAM.
MODELS = {2: ("6600", "6700 XT", "6800 XT", "6900 XT", "6950 XT"),
          3: ("7600", "7700 XT", "7800 XT", "7900 GRE", "7900 XTX"),
          4: ("9060 XT", "9070", "9070 XT")}
FAULTS = ("hotspot_missing", "memory_missing", "hot", "ecc_corrected", "ecc_uncorrected", "reset",
          "hang", "drift", "write", "restore", "restore_reset", "ecc_missing", "memory_hot", "restore_drift")


@dataclass(frozen=True)
class Load:
    """Noise-free response. A positive margin indicates headroom in the toy model."""
    margin: float
    gpu_mhz: float
    effective_mhz: float
    gops: float
    vram_gbps: float
    power_w: float
    hotspot_c: float
    memory_c: float
    fan_rpm: int

    @property
    def ratio(self):
        return self.effective_mhz / self.gpu_mhz


@dataclass(frozen=True)
class Scenario:
    seed: int
    index: int
    kind: str
    device: Device
    memory: int
    boost: int
    clock: int
    watts: int
    bandwidth: int
    chip_mv: int
    ram_pct: float
    cliff_pct: float
    stretch_mv: int
    noise: float
    sensitivity: float

    def load(self, settings, *, sustained=False):
        """Couple silicon, voltage, power, clock and memory, before adding measurement noise."""
        uv = -settings.get("uv", 0)
        power = settings.get("power", 0)
        clock = settings.get("clock", self.clock) - self.clock
        ram = 100 * (settings.get("vram", self.memory) / self.memory - 1)
        # Undervolting, overclocking and a high cap tap the same stability reserve.
        demand = uv + .31 * clock + .72 * max(power, 0) + max(ram, 0) * (2.7 if self.kind == "coupled" else .85)
        if sustained:
            demand += 12 if self.kind == "coupled" else 3
        margin = min(self.chip_mv - demand, (self.ram_pct - ram) * 12)
        # A discontinuous timing/retry cliff can silently reduce bandwidth before
        # any numerical mismatch. For heat soak it appears only on a long run.
        cliff = ram > self.cliff_pct and (self.kind != "soak" or sustained)
        bw = self.bandwidth * (1 + .0087 * ram) * (.84 if cliff else 1)
        stretch = self.kind == "stretch" and uv > self.stretch_mv
        gpu = self.boost * (1 + self.sensitivity * power + uv * .00017) + .57 * clock
        effective = gpu * (.88 if stretch else .987)
        speed = 3.2 * effective * (1 + .0005 * ram)
        watts = self.watts * (1 + .006 * power - .0014 * uv + .00038 * clock + .002 * ram)
        hot = 39 + 31 * watts / self.watts + (4 if sustained else 0)
        return Load(margin, gpu, effective, speed, bw, watts, hot, 60 + .9 * ram + (5 if sustained else 0),
                    round(950 + 38 * (hot - 62)))


def generate(index, seed=SEED, *, kind=None):
    """Random access by index. No dependence on process hash, previous runs or polling frequency."""
    if type(index) is not int or type(seed) is not int or not 0 <= index < 2**32 or not 0 <= seed < 2**32:
        raise ValueError("Seed and card index must be unsigned 32-bit integers")
    if kind is None:
        kind = KINDS[index % len(KINDS)]
    if kind not in KINDS:
        raise ValueError("Unknown synthetic population")
    rng = random.Random((seed << 32) | index)
    gen = 2 + index % 3
    name = "AMD Radeon RX " + rng.choice(MODELS[gen])
    memory = rng.choice((1750, 2000, 2250) if gen == 2 else (2250, 2400, 2500, 2518)) // rng.choice((1, 2))
    boost = rng.randrange(1950, 2700, 5) + 145 * (gen - 2)
    clock = 0 if gen == 4 else boost
    mode = "offset" if gen == 4 else rng.choice(("absolute", "offset"))
    chip = rng.randint(40, 145)
    if kind == "weak":
        chip = rng.randint(12, 35)
    elif kind in ("strong", "stretch", "pre_tuned"):
        chip = rng.randint(115, 165)
    ram_pct = rng.uniform(3.2, 13)
    cliff = rng.uniform(.7, 3) if kind in ("cliff", "soak") else rng.uniform(3, 12)
    vu, vm, vc, vp = rng.choice((1, 2, 5, 10)), rng.choice((1, 2, 4, 5, 8)), rng.choice((1, 5, 10, 25)), rng.choice((1, 2, 3, 5))
    tuned = kind == "pre_tuned" or rng.randrange(6) == 0
    low = -(rng.randrange(100, 201) // vu) * vu
    initial = min(chip - 10, -low if kind == "pre_tuned" else 20) // vu * vu if tuned else 0
    controls = {
        "uv": Limit(low, 0, vu, -initial, 0, mode),
        "vram": Limit(memory - vm * 4, memory + vm * (rng.randrange(5, 19) * memory // 100 // vm),
                      vm, memory + (memory // 100 // vm * vm if tuned else 0), None if kind == "unknown_default" else memory),
        "clock": Limit(clock - 400, clock + rng.randrange(50, 301) // vc * vc, vc, clock, clock, "offset" if gen == 4 else "absolute"),
        "power": Limit(-vp * (rng.randint(10, 25) // vp), vp * (rng.randint(5, 18) // vp), vp, -2 * vp if tuned else 0, 0, "offset"),
    }
    if kind == "limited":
        for key in rng.sample(["clock", "uv", "power", "vram"], rng.randint(1, 2)):
            del controls[key]
    device = Device(f"mock-fleet-{seed}-{index}", name, rng.randint(1, 255), gen, controls,
                    ("Synthetic load model",), timing=rng.choice(("Standard", "Fast")))
    return Scenario(seed, index, kind, device, memory, boost, clock, rng.randint(135, 350), rng.randint(240, 760),
                    chip, ram_pct, cliff, rng.randint(18, 45), .013 if kind == "noisy" else rng.uniform(.0001, .003),
                    rng.uniform(.0015, .0036))


class ScenarioBackend(Backend):
    """HAL double. The probe observes the requested stage and duration without waiting."""
    def __init__(self, scenario):
        self.card = scenario
        self.device = scenario.device
        defaults = {"uv": 0, "vram": scenario.memory, "power": 0, "clock": scenario.clock}
        self.factory = {key: defaults[key] for key in self.device.controls}
        self.factory["fan"] = []
        self.values = {key: lim.current for key, lim in self.device.controls.items()}
        self.values["fan"] = []
        self.tick = self.ecc = self.uncorrected = 0
        self.seconds = self.writes = self.probes = self.restores = 0
        self.stages = Counter()
        self.events = Counter()
        self.rng = random.Random((1 << 64) | (scenario.seed << 32) | scenario.index)
        self.fault = self.trigger = None
        self.tripped = False

    def arm(self, fault, stage="suite"):
        if fault not in FAULTS:
            raise ValueError("Unknown injected fault")
        self.fault, self.trigger = fault, stage
        self.tripped = False

    def _trip(self, stage):
        if not self.fault or self.tripped or stage != self.trigger:
            return
        self.tripped = True
        if self.fault == "ecc_corrected":
            self.ecc += 1
        elif self.fault == "ecc_uncorrected":
            self.uncorrected += 1
        elif self.fault == "drift":
            key, limit = next(iter(self.device.controls.items()))
            self.values[key] = limit.low if self.values[key] != limit.low else limit.high
        elif self.fault == "hang":
            raise RuntimeError("Simulated GPU hang")

    def apply(self, values):
        self.device.validate(values)
        self.writes += 1
        self.values.update(deepcopy(values) if "fan" in values else values)
        # A partial write can leave a changed device despite a failing call.
        if self.fault == "write":
            self.tripped = True
            raise RuntimeError("Simulated write failure")

    def restore(self, snapshot):
        self.restores += 1
        if self.fault in ("restore", "restore_reset"):
            self.tripped = True
            raise RuntimeError("Simulated restore failure")
        if self.fault == "restore_drift":
            # Driver claims success but silently retains the most recent profile.
            self.tripped = True
            return
        super().restore(snapshot)

    def reset(self):
        if self.fault == "restore_reset":
            raise RuntimeError("Simulated factory reset failure")
        super().reset()

    def check_health(self, since):
        if self.tripped and self.fault == "reset":
            raise RuntimeError("Simulated GPU reset")

    def sample(self):
        self.tick += 1
        load = self.card.load(self.values)
        result = dict(temp_c=round(load.hotspot_c - 12), hotspot_c=round(load.hotspot_c), memory_c=round(load.memory_c),
                      gpu_mhz=round(load.gpu_mhz), effective_mhz=round(load.effective_mhz), fan_rpm=load.fan_rpm,
                      vram_mhz=self.values.get("vram", self.card.memory), voltage_mv=1070 + self.values.get("uv", 0),
                      ecc_corrected=self.ecc, ecc_uncorrected=self.uncorrected)
        if self.card.kind != "no_watts":
            result["power_w"] = round(load.power_w, 2)
        if self.tripped:
            if self.fault == "hotspot_missing":
                del result["hotspot_c"]
            elif self.fault == "memory_missing":
                del result["memory_c"]
            elif self.fault == "hot":
                result["hotspot_c"] = self.device.policy.hotspot_stop
            elif self.fault == "memory_hot":
                result["memory_c"] = self.device.policy.memory_stop
            elif self.fault == "ecc_missing":
                del result["ecc_corrected"]
        return result

    def probe(self, stage, seconds, watch):
        if self.probes >= 1024 or seconds <= 0:
            raise AssertionError("Invalid probe duration or excessive test budget")
        self.probes += 1
        self.seconds += seconds
        self.stages[stage] += 1
        self._trip(stage)
        watch()
        sustained = stage in ("suite", "idlejump", "varload") or (stage == "vram" and seconds >= 45)
        load = self.card.load(self.values, sustained=sustained)
        errors = int(load.margin < 0)
        if errors:
            self.events["mismatch"] += 1
        if load.ratio < .93:
            self.events["stretch"] += 1
        if load.vram_gbps < self.card.bandwidth * .99:
            self.events["bandwidth_loss"] += 1
        # Isolated spikes in otherwise low-noise populations. Separate the streams
        # from sample() so an extra UI poll cannot alter the benchmark sequence.
        spike = self.card.kind == "outliers" and stage in ("alu", "vram") and self.stages[stage] % 11 == 2
        if spike:
            self.events["outlier"] += 1
        jitter = self.card.noise
        speed = load.gops * (1 + self.rng.uniform(-jitter, jitter)) * (1.19 if spike else 1)
        bw = load.vram_gbps * (1 + self.rng.uniform(-jitter, jitter)) * (.78 if spike else 1)
        result = dict(errors=errors, gops=speed, vram_gbps=bw, seconds=seconds,
                      gpu_mhz=round(load.gpu_mhz), effective_mhz=round(load.effective_mhz),
                      hotspot_c=round(load.hotspot_c), fan_rpm=load.fan_rpm)
        if self.card.kind != "no_watts":
            result["power_w"] = load.power_w * (1 + self.rng.uniform(-jitter, jitter))
        return result

"""Per-run instrument. Both kernels start at the same temperature and receive the same noise stream."""
from collections import Counter
import random

from .sim_fleet import Case, LoadModel

MEASUREMENT = ("start_watts", "start_rate", "start_both", "drift_rate", "drift_watts",
               "delayed_power", "frozen_power", "stale_timestamp", "missing_fan", "power_dropout",
               "background", "quantized", "frozen_clock", "hidden_load", "spike", "late_bias", "bandwidth_spike")


def condition(case):
    return MEASUREMENT[case.index % len(MEASUREMENT)] if case.group == "measurement" else "default"


class Instrument:
    def __init__(self, case: Case, model: LoadModel):
        self.model = model
        self.tag = condition(case)
        self.previous_power = self.first_clock = None
        self.rng = random.Random(case.stream(3))
        self.heat = .25
        self.seconds = self.count = 0
        self.by_stage = Counter()
        self.indicators = set()

    def measure(self, values, stage, seconds):
        if type(seconds) is not int or seconds < 1 or self.count >= 1024:
            raise ValueError("Invalid probe duration or excessive test budget")
        self.count += 1
        self.seconds += seconds
        self.by_stage[stage] += 1
        self.heat = self.model.advance(self.heat, stage, seconds)
        actual = self.model.response(values, stage, seconds, self.heat)
        # Three draws at every probe, independent of axes, missing sensors and
        # measurement outcome. No information about the kernel reaches the model.
        card = self.model.card
        noise = card.noise
        speed = actual.gops * (1 + self.rng.uniform(-noise, noise))
        bandwidth = actual.vram_gbps * (1 + self.rng.uniform(-noise, noise))
        watts = actual.power_w * (1 + self.rng.uniform(-noise, noise))
        if card.kind == "outliers" and self.by_stage[stage] % 11 == 2:
            if stage == "alu":
                speed *= 1.16
            elif stage == "vram":
                bandwidth *= .85
        data = dict(errors=int(not actual.stable), seconds=seconds, gops=speed, vram_gbps=bandwidth,
                    gpu_mhz=round(actual.gpu_mhz), effective_mhz=round(actual.effective_mhz),
                    hotspot_c=round(actual.hotspot_c), fan_rpm=actual.fan_rpm)
        if card.kind != "no_watts" or self.tag != "default":
            data["power_w"] = watts
        if self.tag != "default":
            self._distort(stage, data)
        return data

    def _distort(self, stage, data):
        """Only timestamp and explicit load indications carry flags into Search.

        Drift, silent bias and plausible but stuck sensors must be discovered
        from measurements. Do not send the seeded fault identity to the solver.
        """
        tag = self.tag
        n = self.by_stage[stage]
        if tag == "missing_fan":
            data.pop("fan_rpm")
        elif tag == "quantized":
            data["power_w"] = 5 * round(data["power_w"] / 5)
            data["fan_rpm"] = 100 * round(data["fan_rpm"] / 100)
        elif tag == "bandwidth_spike" and stage == "vram" and n % 6 == 3:
            data["vram_gbps"] *= 1.09
        if stage != "alu":
            return
        if n <= 2 and tag in ("start_watts", "start_both"):
            data["power_w"] *= 1.03
        if n <= 2 and tag in ("start_rate", "start_both"):
            data["gops"] *= .99
        if tag == "drift_rate":
            data["gops"] *= 1 + .026 * min(1., self.seconds / 830)
        elif tag == "drift_watts":
            data["power_w"] *= 1 - .047 * min(1., self.seconds / 670)
        elif tag in ("delayed_power", "frozen_power"):
            measured = data["power_w"]
            if self.previous_power is not None:
                data["power_w"] = self.previous_power
            if tag == "delayed_power" or self.previous_power is None:
                self.previous_power = measured
        elif tag == "stale_timestamp" and n % 5 == 2:
            data["invalid_sensor"] = True
            self.indicators.add("invalid_sensor")
        elif tag == "power_dropout" and n % 7 in (2, 3):
            data.pop("power_w")
        elif tag in ("background", "hidden_load") and n in (2, 3, 4, 5):
            data["gops"] *= .955
            data["power_w"] *= 1.02
            if tag == "background":
                data["background_load"] = True
                self.indicators.add("background_load")
        elif tag == "frozen_clock":
            self.first_clock = self.first_clock or data["effective_mhz"]
            data["effective_mhz"] = self.first_clock
        elif tag == "spike" and n % 7 == 4:
            data["gops"] *= 1.085
        elif tag == "late_bias" and self.seconds > 370:
            data["power_w"] *= .967

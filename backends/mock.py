"""Deterministic simulator. No process, driver, privileged path or shared state."""
import math
from copy import deepcopy
from dataclasses import replace
from capabilities import Device, Limit


class Backend:
    def __init__(self, generation=4):
        model, mem, clock = {2: ("6800 XT", 2000, 2250), 3: ("7900 XTX", 2500, 2500),
                             4: ("9070 XT", 2518, 0)}[generation]
        mode = "offset" if generation == 4 else "absolute"
        self.device = Device(f"mock-{generation}", "AMD Radeon RX " + model, 47, generation, {
            "uv": Limit(-160, 0, 1, 0, 0, mode),
            "vram": Limit(mem, mem + 400, 2, mem, mem),
            "clock": Limit(clock - 500, clock + 400, 5, clock, clock, mode),
            "power": Limit(-20, 10, 1, 0, 0, "offset")
        }, ("Simulierte GPU · keine Hardwarezugriffe",), ((35, 20), (50, 30), (65, 45), (75, 60), (90, 90)), "Standard")
        self.factory = {key: limit.current for key, limit in self.device.controls.items()}
        self.factory["fan"] = [list(p) for p in self.device.fan]
        self.reset()
        self.tick = self.ecc = 0
        self.fault = None

    def describe(self):
        return replace(self.device, controls={k: replace(v, current=self.values[k]) for k, v in self.device.controls.items()},
                       fan=tuple(tuple(p) for p in self.values["fan"]))

    def apply(self, values):
        self.describe().validate(values)
        self.values.update(deepcopy(values))
        if self.fault == "write":
            raise RuntimeError("Simulierter Schreibfehler")

    def snapshot(self):
        return {"gpu": self.device.uid, "values": deepcopy(self.values)}

    def restore(self, snapshot):
        if snapshot.get("gpu") != self.device.uid or self.fault == "restore":
            raise RuntimeError("Restore fehlgeschlagen")
        self.values = deepcopy(snapshot["values"])

    def reset(self):
        self.values = deepcopy(self.factory)

    def sample(self):
        self.tick += 1
        wave = math.sin(self.tick * .44)
        change = self.values["uv"] * .6 + self.values["power"] * 2
        return dict(temp_c=56 + round(2 * wave), hotspot_c=103 if self.fault == "hot" else 71 + round(3 * wave + change/8),
                    memory_c=66, gpu_mhz=2800 + round(40 * wave), effective_mhz=2770 + round(35 * wave),
                    vram_mhz=self.values["vram"], voltage_mv=1030 + self.values["uv"] + round(8 * wave),
                    power_w=270 + self.values["uv"] * .6 + self.values["power"] * 2 + round(3 * wave),
                    fan_rpm=1250 + round(45 * wave + 2 * change), ecc_corrected=self.ecc, ecc_uncorrected=0)

    def check_health(self, since):
        if self.fault == "reset":
            raise RuntimeError("Simulierter GPU-Reset")

    def probe(self, stage, seconds, watch):
        watch()
        extra = self.values["vram"] - self.factory["vram"]
        if self.fault == "ecc":
            self.ecc += 1
        if self.fault == "hang":
            raise RuntimeError("GPU-Hang")
        bad = self.values["uv"] < -77 or extra > 192 or self.fault == "errors"
        # A demonstration workload represents one complete sensor cycle.
        # UI polling frequency cannot change its measured median.
        change = self.values["uv"] * .6 + self.values["power"] * 2
        return dict(hotspot_c=71 + round(change / 8), fan_rpm=1250 + round(2 * change), errors=int(bad), vram_gbps=600 + .23 * extra if extra <= 148 else 570,
                    gops=8500 * (1 + self.values["power"] * .0018), power_w=270 + change)

    def close(self):
        pass

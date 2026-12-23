"""Valid, reproducible expert requests. Only available driver controls can be selected."""
from dataclasses import replace
import random

from capabilities import Limit


EXPERT = ("uv_only", "ram_only", "power_only", "clock_only", "core_and_ram", "clock_and_power",
          "tight_grid", "fixed", "outside", "outside_no_watts", "extra_tests", "longer", "extended",
          "rate_target", "watt_target", "mixed_targets", "tight_watts")
AXES = {"uv": "voltage", "clock": "clock", "vram": "memory", "power": "power"}
SUBSETS = {"uv_only": ("uv",), "ram_only": ("vram",), "power_only": ("power",), "clock_only": ("clock",),
           "core_and_ram": ("uv", "vram"), "clock_and_power": ("power", "clock")}


def configure(case, model):
    rng = random.Random(case.stream(11))
    tag = EXPERT[case.index % len(EXPERT)]
    controls = model.card.device.controls
    options = {}
    if tag in SUBSETS:
        keys = set(controls).intersection(SUBSETS[tag])
        if not keys:
            # Limited boards get one genuinely available axis instead.
            keys = {rng.choice(tuple(controls))}
            tag = "limited_single"
        options.update({name: key in keys for key, name in AXES.items()})
    elif tag in ("tight_grid", "fixed"):
        bounds = {}
        for key, limit in controls.items():
            ref = limit.default if limit.default is not None else limit.current
            steps = 0 if tag == "fixed" else rng.randint(1, 12)
            bounds[key] = (max(limit.low, ref - steps * limit.step), min(limit.high, ref + steps * limit.step))
        options["bounds"] = bounds
    elif tag in ("outside", "outside_no_watts"):
        # The as-found cap is safe to read, but cannot legally be reapplied.
        power = controls.get("power", Limit(-20, 10, 1, 0, 0, "offset"))
        device = replace(model.card.device, controls={**controls, "power": replace(power, current=-power.step)})
        kind = "no_watts" if tag == "outside_no_watts" else model.card.kind
        model = replace(model, card=replace(model.card, device=device, kind=kind))
        options["bounds"] = {"power": (0, power.high)}
    elif tag == "extra_tests":
        options["sequence"] = (("gfx", 45), ("vram", 75), ("idlejump", 18))
    elif tag == "longer":
        options["duration_pct"] = rng.choice((125, 150, 200, 300))
    elif tag == "extended":
        options.update(depth="extended", sequence=(("boost", 27), ("varload", 51)))
    else:
        if tag in ("rate_target", "mixed_targets"):
            options["min_rate_pct"] = rng.choice((95, 98, 99, 100))
        if tag in ("watt_target", "mixed_targets", "tight_watts"):
            factor = .81 if tag == "tight_watts" else rng.uniform(.87, 1.01)
            options["max_watts"] = round(model.card.watts * factor)
    return model, options, tag

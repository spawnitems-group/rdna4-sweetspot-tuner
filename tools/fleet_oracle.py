"""Independent, bounded alternative sample. No search decisions or candidate scores are inputs."""
from itertools import product
from math import prod
import random

from backends.sim_fleet import ALTERNATIVES, MATERIAL_GAIN_PCT


# Independent policy limits; keep the driver's native units, including half-rate memory.
_POWER = {"balanced": (-15, 0), "quiet": (-25, 0), "performance": (0, 10)}
_RESERVE = {"aggressive": (8, 1), "standard": (16, 2), "stable": (28, 3)}


def _domain(spec):
    """Inclusive grids trimmed by search bounds and minimum user-selected reserves."""
    goal = spec.options["goal"]
    generation = spec.case.generation
    reserve, memory_steps = _RESERVE[spec.options["safety"]]
    spans = {}
    voltage_guard = memory_guard = 0
    for key, limit in spec.model.card.device.controls.items():
        ref = spec.reference[key]
        step = limit.step
        if key not in spec.selected:
            spans[key] = range(ref, ref + 1)
            continue
        lo, hi = (spec.options.get("bounds") or {}).get(key, (limit.low, limit.high))
        if key == "uv":
            voltage_guard = ((reserve + step - 1) // step) * step
            budget = {2: 100, 3: 120, 4: 140}[generation]
            lo, hi = min(ref, max(-budget, lo) + voltage_guard), ref
        elif key == "vram":
            increment = max(1, round(ref / (100 * step))) * step
            memory_guard = memory_steps * increment
            budget = ref * (8 if generation == 2 else 10) // 100
            lo, hi = ref, max(ref, min(ref + budget, hi) - memory_guard)
        elif key == "power":
            floor, ceiling = _POWER[goal]
            lo, hi = max(floor, lo), min(ceiling, hi)
        elif key == "clock":
            left, right = (0, 100) if goal == "performance" else (-225, 0)
            lo, hi = max(ref + left, lo), min(ref + right, hi)
        first = ref - ((ref - lo) // step) * step
        spans[key] = range(first, hi + 1, step)
    return spans, voltage_guard, memory_guard


def candidates(spec, spans):
    """Cover single-axis changes first, then sample the product grid without replacement."""
    keys = tuple(spans)
    ranges = tuple(spans.values())
    size = prod(map(len, ranges))
    if size <= ALTERNATIVES + 1:
        for combination in product(*ranges):
            point = dict(zip(keys, combination, strict=True))
            if point != spec.initial:
                yield point
        return

    seen = {tuple(spec.initial[k] for k in keys)}
    anchor = spec.reference.copy()
    # Uniform full-grid draws alone would almost never hit the neutral clock
    # or the stock memory setting on a board with thousands of combinations.
    for key, span in spans.items():
        for value in (anchor[key], span[0], span[len(span)//2], span[-1]):
            point = {**anchor, key: value}
            state = tuple(point.values())
            if state not in seen:
                seen.add(state)
                yield point
    rng = random.Random(spec.case.stream(19))
    # Sample codes rather than materialising a potentially huge product grid.
    for code in rng.sample(range(size), ALTERNATIVES + 1):
        point = {}
        for key, span in spans.items():
            code, digit = divmod(code, len(span))
            point[key] = span[digit]
        state = tuple(point.values())
        if state not in seen:
            seen.add(state)
            yield point
            if len(seen) == ALTERNATIVES + 1:
                return


def sample(spec, truth):
    """Evaluate the same finite comparison set for both solvers before either one runs."""
    spans, guard_mv, guard_mhz = _domain(spec)
    read = spec.model.response
    total = improvements = 0
    best, point = 0., None
    for settings in candidates(spec, spans):
        total += 1
        gain, faults = truth.evaluate(settings)
        if faults:
            continue
        if guard_mv and settings["uv"] < spec.reference["uv"]:
            probe = {**spec.reference, "uv": settings["uv"] - guard_mv}
            if not read(probe, "screen", 12, 1.).stable:
                continue
        if guard_mhz and settings["vram"] > spec.reference["vram"]:
            probe = {**spec.reference, "vram": settings["vram"] + guard_mhz}
            if "uv" in settings:
                probe["uv"] = settings["uv"]
            mem = read(probe, "vram", 12, 1.)
            if not mem.stable or mem.vram_gbps < .99 * truth.bandwidth:
                continue
        improvements += 1
        if gain > best:
            best, point = gain, settings
    return dict(sampled=total, improvements=improvements, values=point, best_gain_pct=round(best, 6),
                material=best > MATERIAL_GAIN_PCT[spec.options["goal"]])

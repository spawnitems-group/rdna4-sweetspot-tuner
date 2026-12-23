"""Small constrained neighbourhoods and a measured frontier, never interpolated profiles."""
from . import evidence
from .probe import positive


def value(options, metrics, before):
    speed, power = metrics["gops"], metrics.get("power_w")
    if options.max_watts and (not power or power > options.max_watts):
        return 0
    if options.goal == "performance":
        return speed
    if not positive(power):
        return 0
    score = options.score(speed, power)
    if options.goal == "quiet":
        # RPM is a proxy only. A silent fan must never become a division by zero.
        for key, weight in (("hotspot_c", .18), ("fan_rpm", .25)):
            if key in before and key in metrics:
                scale = 200 if key == "fan_rpm" else 10
                score *= (max(scale, before[key]) / max(scale, metrics[key])) ** weight
    return score


def tag_frontier(rows):
    for row in rows:
        measured = row["metrics"]
        watts, rate = measured.get("power_w"), measured.get("gops")
        row["pareto"] = bool(watts and rate) and not any(
            x.get("power_w") and x["power_w"] <= watts and x["gops"] >= rate and
            (x["power_w"] < watts or x["gops"] > rate) for x in
            (other["metrics"] for other in rows if other is not row))


def distance(values, reference):
    # Prefer more voltage and memory headroom when gains are nearly equal.
    return sum((abs(values[key] - reference[key]) if key == "uv" else max(0, values[key] - reference[key])) / unit for key, unit in
               (("uv", 24), ("vram", 80), ("clock", 150), ("power", 10)) if key in values)


def finalists(search, rows):
    eligible = [r for r in rows if r["score"] > 0 and r["values"] not in search.blocked]
    if not eligible:
        return []
    top = max(x["score"] for x in eligible)
    margin = .004 if search.options.goal == "performance" else .012
    return sorted(eligible, key=lambda x: (x["score"] < top * (1 - margin),
                                          distance(x["values"], search.reference) if x["score"] >= top * (1 - margin)
                                          else -x["score"], -x["score"]))


def neighbours(search, base, use_power):
    """Probe coupled and local moves. Never spend the selected safety reserve."""
    options = search.options
    keys = search.keys
    def move(settings, key, delta):
        if key not in keys or (key == "power" and not use_power):
            return
        limit = search.limits[key]
        lo, hi = options.span(key, limit)
        ref = search.reference[key]
        if key == "power":
            lo, hi = max(lo, min(options.grid)), min(hi, max(options.grid))
        if key == "clock":
            offsets = (0, 100) if options.goal == "performance" else (-225, 0)
            lo, hi = max(lo, ref + offsets[0]), min(hi, ref + offsets[1])
        if key == "vram":
            lo = max(lo, ref)
        if key == "uv":
            hi = min(hi, 0)
        step = limit.step
        shift = max(1, abs(delta) // step) * step * (1 if delta > 0 else -1)
        proposed = settings[key] + shift
        if lo <= proposed <= hi and limit.accepts(proposed):
            settings[key] = proposed

    power_dir = 1 if options.goal == "performance" else -1
    clock_dir = 1 if options.goal == "performance" else -1
    moves = [
        (("power", -power_dir*2), ("clock", clock_dir*40)),
        (("power", power_dir*2), ("clock", -clock_dir*40)),
        (("uv", 8), ("vram", -max(1, base.get("vram", 0)//100)), ("clock", clock_dir*40)),
        (("power", power_dir*2),), (("power", -power_dir*2),),
        (("clock", clock_dir*25),), (("clock", -clock_dir*25),),
        (("uv", 8), ("power", power_dir*2)),
    ]
    for steps in moves:
        settings = base.copy()
        for key, delta in steps:
            move(settings, key, delta)
        if settings != base:
            yield settings


def refine(search, profile, use_power):
    rows = search.analysis["candidates"]
    if not rows:
        search.evaluate(profile, "candidate")
    first = finalists(search, rows)
    # Explore two separated basins instead of committing to a single grid maximum.
    seeds = [r["values"] for r in first[:2]] or [profile.copy()]
    tested = [r["values"] for r in rows]
    budget = 5 if search.options.depth == "standard" else 9
    for seed in seeds:
        flat = 0
        top = max((x["score"] for x in rows), default=0)
        for settings in neighbours(search, seed, use_power):
            if budget <= 0 or flat >= 3:
                break
            if settings in tested or settings in search.blocked:
                continue
            tested.append(settings)
            budget -= 1
            trial = search.evaluate(settings, "joint")
            if trial > top * 1.008:
                top, flat = trial, 0
            else:
                flat += 1
    ranked = finalists(search, rows)
    if not ranked:
        return
    original = ranked[0]["values"]
    # One independent revisit per shortlisted alternative. The final choice
    # must pass a separate full hardening cycle later.
    for row in ranked[:(3 if search.options.depth == "extended" else 2)]:
        if row["values"] in search.blocked:
            continue
        score = search.evaluate(row["values"], "candidate", repeat=True)
        row["score"] = min(row["score"], score)
    refined = finalists(search, rows)
    if refined:
        profile.update(refined[0]["values"])
    elif original not in search.blocked:
        profile.update(original)


def record(search, settings, result, repeat):
    options, stats = search.options, search.analysis
    before = search.comparison["before"]
    floor = evidence.minimum_rate(search.speed, before["gops"], options, stats)
    if options.goal != "performance":
        # A finalist right at the performance limit fails the final comparison through scatter alone.
        floor *= 1.012
    score = value(options, result, before) if result["gops"] >= floor else 0
    if options.max_watts and result.get("power_w", 0) > evidence.watt_limit(options, stats):
        score = 0
    if not repeat:
        stats["candidates"].append({"values": settings.copy(), "metrics": result.copy(), "score": score,
                                    "pareto": False, "selected": False, "validated": False})
    return score


def finalize(search, profile):
    rows = search.analysis["candidates"]
    target = next((r for r in rows if r["values"] == profile), None)
    if target is None:
        record(search, profile, search.comparison["after"], False)
        target = rows[-1]
    target.update(selected=True, validated=True, metrics=search.comparison["after"].copy())
    target["score"] = value(search.options, target["metrics"], search.comparison["before"])
    rows[:] = [r for r in rows if r["values"] not in search.blocked]
    tag_frontier(rows)

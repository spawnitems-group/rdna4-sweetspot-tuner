"""Decide whether repeated, like-for-like measurements support a recommendation."""
from statistics import median

from .probe import positive

METRICS = ("gops", "power_w", "hotspot_c", "fan_rpm", "gpu_mhz", "effective_mhz", "vram_gbps")
TOLERANCE = {"gops": .012, "power_w": .04, "vram_gbps": .018}


def vary(stats, amount):
    """Measured scatter. The verdict weighs it against the gain. Other causes set 'unreliable' instead."""
    stats["noisy"] = True
    stats["variation"] = max(stats.get("variation", 0), amount)


def unsteady(stats):
    """Scatter up to 3 % does not call a passed calculation test into question."""
    return stats["noisy"] and (stats.get("unreliable") or not 0 < stats.get("variation", 0) <= .03)


def aggregate(fetch, fields, stats):
    """Repeat inconsistent pairs. Only discard a minority if a strict majority agrees."""
    runs = [fetch(), fetch()]
    rejected = set()

    def suspicious():
        for key in fields:
            entries = [r.get(key) for r in runs]
            if all(map(positive, entries)) and max(entries) / min(entries) > 1 + TOLERANCE[key]:
                return True
        return False

    if suspicious():
        runs.extend(fetch() for _ in range(3))
        stats["repeats"] += 3
        for key in fields:
            values = [r.get(key) for r in runs]
            if all(map(positive, values)):
                center = median(values)
                rejected.update(i for i, x in enumerate(values) if abs(x / center - 1) > TOLERANCE[key])
        if len(rejected) > 2:
            rejected.clear()
        stats["outliers"] += len(rejected)
    valid = [r for i, r in enumerate(runs) if i not in rejected]
    summary = {}
    spread = {}
    for key in METRICS:
        values = [r.get(key) for r in valid]
        if all(positive(v) or (key == "fan_rpm" and type(v) in (int, float) and v == 0) for v in values):
            summary[key] = median(values)
            if key in fields:
                spread[key] = (max(values) - min(values)) / summary[key]
                if spread[key] > TOLERANCE[key]:
                    vary(stats, spread[key])
    return summary, spread


def ratio(m):
    if positive(m.get("effective_mhz")) and positive(m.get("gpu_mhz")):
        return m["effective_mhz"] / m["gpu_mhz"]
    return None


def stretched(reference, measured):
    base, actual = ratio(reference), ratio(measured)
    return base is not None and actual is not None and base - actual > .06


def minimum_rate(reference, before, options, stats):
    """Guard against rounding just above a target. Use worst within-run spread seen so far."""
    spread = stats.get("throughput_spread", 0)
    # Even perfect agreement can be quantized. No statistical certainty is implied.
    headroom = max(.005, 1.5 * spread) if spread else .002
    return max(reference, before) * (options.floor + headroom)


def repeat_quality(batches, stats, options):
    """Require agreement both within a pair and across separate visits."""
    drift = {}
    for label, rows in batches.items():
        for key in ("gops", "power_w"):
            series = [r.get(key) for r in rows]
            if not all(map(positive, series)):
                if key == "power_w" and options.goal == "performance" and not options.max_watts:
                    continue
                if any(map(positive, series)):
                    stats["noisy"] = stats["unreliable"] = True
                continue
            delta = max(series) / min(series) - 1
            drift[label + "_" + key] = delta
            if delta > (.008 if key == "gops" else .035):
                vary(stats, delta)
    stats["drift_pct"] = max(drift.values(), default=0) * 100
    stats["drift"] = drift
    stats["pairs"] = batches
    stats["throughput_spread"] = max(stats.get("throughput_spread", 0), *[v for k, v in drift.items() if k.endswith("gops")])


def stability(comparison, stats, profile, verdict):
    before, after = comparison.get("before", {}), comparison.get("after", {})
    sensors = ("power_w", "hotspot_c", "fan_rpm", "gpu_mhz", "effective_mhz")
    available = [k for k in sensors if k in before and k in after]
    limits = stats["limits"]
    return dict(level="rejected" if verdict == "rejected" else "review" if verdict == "uncertain" else "reliable",
                checks=stats["checks"], tests=list(stats["tests"]), drift_pct=stats["drift_pct"],
                sensors=available, missing=[k for k in sensors if k not in available],
                reserve_mv=profile["uv"] - limits["uv"] if "uv" in profile and "uv" in limits else None,
                reserve_mhz=limits["vram"] - profile["vram"] if "vram" in profile and "vram" in limits else None,
                thermal_delta_c=after["hotspot_c"] - before["hotspot_c"] if "hotspot_c" in available else None,
                stretch_checked="gpu_mhz" in available and "effective_mhz" in available)


def watt_limit(options, stats):
    if options.max_watts is None:
        return None
    spread = max(stats.get("power_spread", 0), stats.get("drift", {}).get("after_power_w", 0))
    return options.max_watts / (1 + max(.01, 1.5 * spread))


def verdict(comparison, options, stats, unchanged):
    before, after = comparison["before"], comparison["after"]
    speed, watts = after["gops"], after.get("power_w")
    original, old_watts = before["gops"], before.get("power_w")
    batches = stats.get("pairs") or {"before": [before], "after": [after]}
    old, new = batches["before"], batches["after"]
    if options.max_watts is not None and any(not positive(row.get("power_w")) or
                                            row["power_w"] > watt_limit(options, stats) for row in new):
        return "uncertain", "Das Verbrauchsziel ist nicht bestätigt. Bisherige Einstellungen beibehalten."
    def metric(row):
        return options.score(row["gops"], row.get("power_w"))

    if stats["noisy"]:
        # A clear gain survives small scatter: at least 5 % and four times the largest deviation seen.
        clear = (not unsteady(stats) and all(positive(r.get("gops")) and (options.goal == "performance" or positive(r.get("power_w")))
                                             for r in old + new)
                 and min(map(metric, new)) / max(map(metric, old)) - 1 > max(.05, 4 * stats["variation"]))
        if not clear:
            return "uncertain", "Die Messungen schwanken zu stark. Bitte Hintergrundlast reduzieren und erneut prüfen."
    if options.goal != "performance" and not (positive(watts) and positive(old_watts)):
        return "uncertain", "Der Verbrauch ist nicht zuverlässig messbar. Bisherige Einstellungen beibehalten."
    if unchanged:
        return "keep", "Deine bisherigen Einstellungen entsprechen bereits dem Suchergebnis."
    if speed < original * options.floor:
        return "keep", "Deine bisherigen Einstellungen liefern für dieses Ziel mehr Leistung."
    minimum = minimum_rate(stats["reference_gops"], max(row["gops"] for row in old), options, stats)
    stats["minimum_gops"] = minimum
    if min(row['gops'] for row in new) < minimum:
        return "uncertain", "Der Abstand zur Leistungsgrenze ist zu klein. Bisherige Einstellungen beibehalten."
    score = options.score(speed, watts) / options.score(original, old_watts)
    spreads = stats["spread"]
    # Each endpoint may move in the opposite direction. Use the largest
    # throughput range from this search for both sides, even if the final
    # pair looks unusually calm. This is a guard band, not a confidence level.
    weight = 2 if options.goal == "balanced" else 1
    jitter = 2 * weight * stats.get("throughput_spread", 0)
    if options.goal != "performance":
        jitter += sum(max(spreads.get(k, {}).get("power_w", 0),
                          stats.get("drift", {}).get(k + "_power_w", 0)) for k in ("before", "after"))
    margin = max(.01 if options.goal == "performance" else .02, jitter)
    stats.update(gain=score - 1, threshold=margin)
    if score < 1 - margin:
        return "keep", "Deine bisherigen Einstellungen passen besser zu deinem Ziel."
    if score <= 1 + margin:
        return "uncertain", "Kein eindeutiger Vorteil messbar. Bisherige Einstellungen beibehalten."
    if options.goal == "quiet":
        if max(r["power_w"] for r in new) >= min(r["power_w"] for r in old) * .99:
            return "keep", "Keine eindeutige Stromeinsparung. Bisherige Einstellungen beibehalten."
        cooler = all("hotspot_c" in r for r in old + new) and (
            after["hotspot_c"] <= before["hotspot_c"] - 2
            and median(r["hotspot_c"] for r in new) <= median(r["hotspot_c"] for r in old) - 2)
        for key in ("hotspot_c", "fan_rpm"):
            if not any(key in r for r in old + new):
                continue
            if any(key not in r for r in old + new):
                return "uncertain", "Die Messungen schwanken zu stark. Bitte Hintergrundlast reduzieren und erneut prüfen."
            if key == "fan_rpm" and cooler:
                # The fan follows the hotspot with a delay of minutes. Its speed mostly shows the load before.
                continue
            if after[key] > before[key] or median(r[key] for r in new) > median(r[key] for r in old):
                return "keep", "Temperatur oder Lüfterdrehzahl gestiegen. Bisherige Einstellungen beibehalten."
    if options.goal == "balanced" and max(r["power_w"] for r in new) >= min(r["power_w"] for r in old):
        return "keep", "Keine eindeutige Stromeinsparung. Bisherige Einstellungen beibehalten."
    worst_gain = min(map(metric, new)) / max(map(metric, old)) - 1
    stats["minimum_gain"] = worst_gain
    if worst_gain <= (.01 if options.goal == "performance" else .02):
        return "uncertain", "Kein eindeutiger Vorteil messbar. Bisherige Einstellungen beibehalten."
    return "improve", "Das geprüfte Ergebnis passt besser zu deinem Ziel."

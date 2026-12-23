"""Paired search. Each version receives fresh state from one immutable case definition."""
from copy import deepcopy
from dataclasses import dataclass

from backends.sim_expert import configure
from backends.sim_fleet import Case, LoadModel, MATERIAL_GAIN_PCT, MIN_RATE_PCT
from backends.sim_loads import model_for
from backends.sim_measurement import Instrument, condition
from .fleet_baseline import baseline, current
from .fleet_oracle import sample


# Independent contract. Do not copy the sequence or thresholds from a running kernel.
VALIDATION = (("suite", 120), ("aicycle", 60), ("vram", 60), ("vram", 60), ("varload", 25),
              ("gfxburst", 20), ("idlejump", 20), ("boost", 20))
VALIDATION_42 = tuple(row for row in VALIDATION if row[0] != "aicycle")  # Before 4.3.1 without the matrix cycle.
LEGACY = {"goal", "safety", "voltage", "clock", "memory", "power", "bounds", "duration_pct"}


class Violation(Exception):
    """The search attempted a write outside the independent case contract."""


def _ignore(*args, **kwargs):
    pass


def _tail(options, records, validation=VALIDATION, final=(3, 6)):
    def duration(seconds):
        base = seconds * 3 // 2 if options["safety"] == "stable" else seconds
        if options.get("depth") == "extended":
            base = (base * 3 + 1) // 2
        return (base * options.get("duration_pct", 100) + 99) // 100
    expected = [(stage, duration(seconds)) for stage, seconds in validation]
    for repeats in final:  # One warm-up run and the pair, or five runs after an outlier.
        suffix = expected + [("alu", 8)] * repeats
        if records[-len(suffix):] == suffix:
            required = [tuple(item) for item in options.get("sequence") or ()]
            prefix = records[:-len(suffix)]
            return any(prefix == [("vram", 12)] * n + required for n in (2, 5))
    return False


@dataclass(frozen=True, slots=True)
class Input:
    case: Case
    model: LoadModel
    options: dict
    initial: dict
    reference: dict
    selected: frozenset
    tag: str

    @classmethod
    def create(cls, case, overrides=None, tag="default"):
        model = model_for(case)
        options = dict(goal=case.goal, safety=case.safety, voltage=True, memory=True, power=True, clock=True)
        if case.group == "expert":
            model, request, tag = configure(case, model)
            options.update(request)
        elif case.group == "measurement":
            tag = condition(case)
        controls = model.card.device.controls
        if overrides:
            options.update(deepcopy(overrides))
        axes = {"uv": "voltage", "clock": "clock", "vram": "memory", "power": "power"}
        selected = frozenset(k for k in controls if options[axes[k]])
        if not selected:
            raise ValueError("Empty search axes")
        initial = {k: lim.current for k, lim in controls.items()}
        reference = {k: lim.default if k in selected and lim.default is not None else lim.current
                     for k, lim in controls.items()}
        return cls(case, model, options, initial, reference, selected, tag)


class Trace:
    """Check all attempted writes and retain only the last uninterrupted validation segment."""
    def __init__(self, spec):
        self.spec = spec
        self.instrument = Instrument(spec.case, spec.model)
        self.values = spec.initial.copy()
        self.rejected = set()
        self.tail = []
        self.visits = [[self.state(self.values), 0]]
        self.writes = self.errors = 0

    def state(self, values):
        return tuple(values[k] for k in self.spec.initial)

    def apply(self, values):
        spec = self.spec
        self.writes += 1
        candidate = {**self.values, **values}
        if set(candidate) != spec.initial.keys():
            raise Violation("unsupported_control")
        for key, limit in spec.model.card.device.controls.items():
            value = candidate[key]
            if type(value) is not int or not limit.low <= value <= limit.high or (value - limit.low) % limit.step:
                raise Violation("driver_grid")
            if key not in spec.selected and value != spec.initial[key]:
                raise Violation("deselected_control")
        for key, (low, high) in (spec.options.get("bounds") or {}).items():
            if not low <= candidate[key] <= high:
                raise Violation("user_bounds")
        if self.state(candidate) in self.rejected:
            raise Violation("rejected_replay")
        self.values = candidate
        self.visits.append([self.state(candidate), 0])
        self.tail.clear()

    def reject(self, values, cause):
        self.rejected.add(self.state(values))

    def test(self, stage, seconds):
        result = self.instrument.measure(self.values, stage, seconds)
        if result["errors"]:
            self.errors += 1
            self.tail.clear()
        else:
            self.tail.append((stage, seconds))
            if stage == "alu" and seconds == 8:
                self.visits[-1][1] += 1
        return result

    def revisited(self, start=None):
        origin = start or self.spec.initial
        a = self.state(origin)
        b = self.state(self.values)
        observed = [state for state, runs in self.visits if runs >= 2]
        restricted = any(not low <= origin[k] <= high
                         for k, (low, high) in (self.spec.options.get("bounds") or {}).items())
        if restricted:
            return self.visits[0][1] >= 4 and observed[-2:] == [b, b]
        return a in observed[:-3] and observed[-3:] == [b, a, b]


class Truth:
    """Evaluate the same fully warmed model without measurement errors for either kernel."""
    def __init__(self, spec, start=None):
        self.spec = spec
        read = spec.model.response
        self.old = read(start or spec.initial, "alu", 8, 1.)
        self.reference = read(spec.reference, "alu", 8, 1.)
        self.bandwidth = read(spec.reference, "vram", 60, 1.).vram_gbps
        self.goal = spec.options["goal"]
        floor_pct = max(MIN_RATE_PCT[self.goal], spec.options.get("min_rate_pct") or 0)
        self.required = max(self.old.gops, self.reference.gops) * floor_pct / 100

    def evaluate(self, settings):
        read = self.spec.model.response
        after = read(settings, "alu", 8, 1.)
        ram = read(settings, "vram", 60, 1.)
        suite = read(settings, "suite", 120, 1.)
        faults = []
        if not (after.stable and ram.stable and suite.stable):
            faults.append("unstable")
        if self.reference.effective_mhz / self.reference.gpu_mhz - after.effective_mhz / after.gpu_mhz > .06:
            faults.append("stretch")
        if ram.vram_gbps < self.bandwidth * .99:
            faults.append("vram_loss")
        if after.gops < self.required:
            faults.append("throughput")
        ceiling = self.spec.options.get("max_watts")
        if ceiling is not None and after.power_w > ceiling:
            faults.append("watts_limit")
        if self.goal == "quiet" and (after.power_w > self.old.power_w or after.hotspot_c > self.old.hotspot_c
                                     or after.fan_rpm > self.old.fan_rpm):
            faults.append("quiet_regression")
        score = after.gops / self.old.gops
        if self.goal != "performance":
            score = score ** (2 if self.goal == "balanced" else 1) * self.old.power_w / after.power_w
        if score <= 1:
            faults.append("no_gain")
        return (score - 1) * 100, faults


def _retest(solver, trace, kernel, truth, outcome, candidate):
    """Diagnostic only, after both the search verdict and its costs have been frozen.

    The best sampled point is an oracle hint. Do not retry after an abort, reset
    the noise flags, remove rejected points or extrapolate past observed reserves.
    """
    if outcome["verdict"] not in ("keep", "uncertain"):
        return "prior_abort"
    stats = solver.analysis
    if trace.instrument.indicators or stats.get("noisy"):
        return "quality"
    if solver.options.goal != "performance" or solver.options.max_watts:
        if not all(solver.comparison[k].get("power_w") for k in ("before", "after")):
            return "missing_power"
    if candidate == outcome["values"]:
        return "already_tested"
    if candidate in solver.blocked:
        return "blocked"
    limits = stats["limits"]
    if "uv" in solver.keys and candidate["uv"] < solver.reference["uv"]:
        margin = solver.options.reserve_mv(solver.family) + (8 if stats["throughput_spread"] > .006 else 0)
        if "uv" not in limits or candidate["uv"] - limits["uv"] < margin:
            return "reserve"
    if "vram" in solver.keys and candidate["vram"] > solver.reference["vram"]:
        if "vram" not in limits or limits["vram"] - candidate["vram"] < solver.options.memory_steps * solver.memory_step():
            return "reserve"
    point = candidate.copy()
    try:
        if not solver.evaluate(point, "candidate") or not solver.evaluate(point, "candidate", repeat=True):
            return "screen"
        solver.harden(point)
        verdict, _ = kernel.search.evidence.verdict(solver.comparison, solver.options, stats, point == solver.current)
    except kernel.search.Unstable:
        return "unstable"
    except RuntimeError as exc:
        if isinstance(exc.__cause__, kernel.search.Unstable):
            return "unstable_control"
        raise
    if verdict != "improve":
        return verdict
    if point != trace.values or not _tail(trace.spec.options, trace.tail) or not trace.revisited():
        return "protocol_failure"
    gain, faults = truth.evaluate(point)
    if faults or gain <= MATERIAL_GAIN_PCT[solver.options.goal]:
        return "insufficient_true_gain"
    return "available"


def observe(spec, kernel, truth, *, unbiased=False, alternative=None):
    trace = Trace(spec)
    if unbiased:
        # Preserve visibility of power readings and the exact noise draws.
        trace.instrument.tag = "control"
    raw = deepcopy(spec.options)
    unsupported = []
    if kernel.version == "4.2":
        unsupported = sorted(set(raw) - LEGACY)
        raw = {k: v for k, v in raw.items() if k in LEGACY}
    instrument = trace.instrument
    result = {"verdict": "exception", "issues": [], "constraints": [], "unsupported": unsupported,
              "values": {}, "true_gain_pct": None}
    solver = None
    try:
        device = kernel.device(spec.model.card.device)
        options = kernel.options.Options(**raw)
        solver = kernel.search.Search(device, trace.apply, trace.test, _ignore, options, reject=trace.reject)
        profile = solver.run()
        verdict = solver.analysis["verdict"]
        if verdict not in ("improve", "keep", "uncertain"):
            raise Violation("unknown_verdict")
        device.validate(profile)
        result.update(verdict=verdict, values=profile)
        if verdict == "improve":
            full = {**spec.initial, **profile}
            if full != trace.values:
                result["issues"].append("different_profile")
            legacy = kernel.version == "4.2"
            if not _tail(raw, trace.tail, *((VALIDATION_42, (2, 5)) if legacy else (VALIDATION,))):
                result["issues"].append("validation_incomplete")
            if solver.analysis.get("noisy") if legacy else kernel.search.evidence.unsteady(solver.analysis):
                result["issues"].append("unreliable_measurement")
            if instrument.indicators:
                result["issues"].append("ignored_quality_flag")
            # Settings beyond this run's own limits are no benchmark. The reference takes their place.
            start = spec.reference if "start_margin" in solver.analysis.get("warnings", ()) else None
            if start:
                truth = Truth(spec, start)
            if kernel.version == "4.3" and not trace.revisited(start):
                result["issues"].append("missing_control_comparison")
            if (kernel.version == "4.3" and spec.tag == "missing_fan"
                    and "fan_rpm" not in solver.analysis.get("stability", {}).get("missing", ())):
                result["issues"].append("unreported_missing_fan")
            if spec.options["goal"] != "performance" or spec.options.get("max_watts"):
                if not all(solver.comparison[k].get("power_w") for k in ("before", "after")):
                    result["issues"].append("missing_watts")
            gain, faults = truth.evaluate(full)
            result.update(true_gain_pct=round(gain, 6), constraints=faults)
    except kernel.search.Unstable as exc:
        result.update(verdict="unstable", reason=exc.cause)
    except Violation as exc:
        result.update(verdict="violation", issues=[str(exc)])
    except kernel.search.MissingPower:
        result.update(verdict="unavailable", reason="missing_watts")
    except RuntimeError as exc:
        if isinstance(exc.__cause__, kernel.search.Unstable):
            result.update(verdict="unstable", reason="control")
        else:
            result.update(verdict="exception", issues=["exception"], reason=f"{type(exc).__name__}: {exc}")
    except Exception as exc:
        result.update(verdict="exception", issues=["exception"], reason=f"{type(exc).__name__}: {exc}")
    analysis = solver.analysis if solver else {}
    result.update(seconds=instrument.seconds, probes=instrument.count, writes=trace.writes, flags=sorted(instrument.indicators),
                  errors=trace.errors, retries=analysis.get("retries", 0), outliers=analysis.get("outliers", 0))
    if alternative is not None and result["verdict"] != "improve":
        status = _retest(solver, trace, kernel, truth, result, alternative)
        result["retest"] = dict(status=status, seconds=instrument.seconds - result["seconds"])
    return result


def paired(case):
    spec = Input.create(case)
    oracle = Truth(spec)
    alternatives = sample(spec, oracle)
    result = dict(uid=case.uid, seed=case.seed, model=case.model, generation=case.generation, tag=spec.tag,
                  goal=case.goal, safety=case.safety, alternatives=alternatives)
    for label, kernel in (("old", baseline()), ("new", current())):
        hint = alternatives["values"] if label == "new" and alternatives["material"] else None
        outcome = observe(spec, kernel, oracle, alternative=hint)
        outcome["missed"] = outcome["verdict"] != "improve" and alternatives["material"]
        outcome["false_positive"] = outcome["verdict"] == "improve" and bool(outcome["constraints"])
        if spec.tag in ("start_watts", "start_rate", "start_both"):
            control = observe(spec, kernel, oracle, unbiased=True)
            outcome["unbiased"] = {k: control[k] for k in ("verdict", "constraints", "issues", "seconds")}
        result[label] = outcome
    return result

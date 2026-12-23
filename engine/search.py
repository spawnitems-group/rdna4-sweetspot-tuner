"""Bounded driver-grid search. Only reproducible numerical faults may trigger retuning."""
from math import ceil
from statistics import median

from . import candidates, evidence
from .aitest import Unavailable
from .probe import positive
from .options import DEFAULTS

HARDEN = (("suite", 120), ("aicycle", 60), ("vram", 60), ("vram", 60), ("varload", 25),
          ("gfxburst", 20), ("idlejump", 20), ("boost", 20))

# Short FP16 matrix runs at the voltage edge. The mixed screen gives them too little time.
FOCUS = (("aicycle", 20), ("mat", 4), ("matjump", 4), ("gemm", 4), ("gemmfull", 4))
AI = {"reference": 8, "voltage": 25, "final": 60}
MODEL = {"reference": 12, "final": 60}
# Distance kept between the matrix tests and real AI software while the AI pack is missing.
AI_RESERVE_MV = {"standard": 24, "stable": 36, "aggressive": 12}


class MissingPower(RuntimeError):
    def __init__(self):
        super().__init__("Keine Leistungsmessung für die Power-Limit-Suche.")


class Unstable(RuntimeError):
    def __init__(self, message, cause="compute"):
        super().__init__(message)
        self.cause = cause


class Overheat(RuntimeError):
    """The hotspot stays close to the limit. A property of the cooling, not a calculation error."""


class Critical(Overheat):
    """The absolute limit. The load stops at the first reading and is never repeated at the same settings."""


class Search:
    def __init__(self, device, apply, test, progress, options=DEFAULTS, *, rejected=(), reject=None,
                 ai=None, focus=FOCUS, model=False):
        self.options = options
        self.comparison = {}
        self.device = device
        self.limits = device.controls
        self.write, self.test, self.report = apply, test, progress
        self.place = "Referenz", .03
        self.family = device.policy
        self.current = {key: limit.current for key, limit in self.limits.items()}
        self.reference = self.current.copy()
        self.blocked = list(rejected)
        self.reject = reject
        self.ai, self.focus, self.model = ai, focus, model
        self.profile = self.current.copy()
        self.analysis = dict(verdict="uncertain", reason="", limits={}, points=[], retries=0, outliers=0,
                             repeats=0, stretch=False, noisy=False, spread={}, avoided=0, corrections=[],
                             warnings=[], checks=0, candidates=[], tests=[], drift_pct=0.0)
        self.keys = set()
        self.bounds = {}
        self.automatic = False
        self.initial_repeat = None
        self.heat = []
        self.cooled = 0
        self.base = None
        self.primed = False

    def progress(self, stage, fraction, message):
        self.place = stage, fraction
        self.report(stage, fraction, message)

    def point(self, phase, ok=True, **details):
        self.analysis["points"].append({**self.profile, "phase": phase, "ok": ok, **details})

    def fault(self, cause):
        self.point(cause, False)
        if self.profile not in self.blocked:
            self.blocked.append(self.profile.copy())
            if self.reject:
                self.reject(self.profile.copy(), cause)

    def apply(self, values):
        # Apply the user's search bounds to every proposed write, including
        # corrections. Restoring the original snapshot is a separate operation.
        if any(not low <= values[key] <= high for key, (low, high) in self.bounds.items()):
            raise ValueError("Ungültige Suchgrenzen.")
        if values in self.blocked:
            self.analysis["avoided"] += 1
            raise Unstable("Diese Kombination war bereits instabil. Bitte andere Werte wählen.", "known")
        self.device.validate(values)
        self.write(values)
        self.profile = values.copy()

    def doubt(self):
        """The data itself is questionable, not only scattered."""
        self.analysis["noisy"] = self.analysis["unreliable"] = True

    def clean(self, name, seconds):
        self.primed = False
        data = self.test(name, seconds)
        self.primed = name == "alu"
        self.analysis["checks"] += 1
        for flag in ("invalid_sensor", "background_load"):
            if data.get(flag):
                self.doubt()
                if flag not in self.analysis["warnings"]:
                    self.analysis["warnings"].append(flag)
        if data["errors"]:
            # The memory test heats the core with checked graphics work. Those errors are not the memory's.
            parts = data.get("parts") or {}
            core = name not in ("vram", "aimodel") or not parts.get("vram", 1 if name == "vram" else 0) and any(parts.values())
            raise Unstable(f"{name} meldet {data['errors']} Rechenfehler.", "compute" if core else "memory")
        if name == "alu" and not positive(data.get("gops")):
            raise RuntimeError("Leistungsmessung fehlgeschlagen.")
        if name == "vram" and not positive(data.get("vram_gbps")):
            raise RuntimeError("Keine verwertbare VRAM-Bandbreite oder Speicherabdeckung.")
        return data

    def band(self):
        result, _ = evidence.aggregate(lambda: self.clean("vram", 12), ("vram_gbps",), self.analysis)
        return result["vram_gbps"]

    def measure(self, phase):
        if not self.primed:
            # The first run after another kind of load is about 1 % slower on real cards.
            self.clean("alu", 8)
        result, noise = evidence.aggregate(lambda: self.clean("alu", 8), ("gops", "power_w"), self.analysis)
        result.pop("vram_gbps", None)
        self.analysis["power_spread"] = max(self.analysis.get("power_spread", 0), noise.get("power_w", 0))
        self.analysis["throughput_spread"] = max(self.analysis.get("throughput_spread", 0), noise["gops"])
        if phase in ("before", "after"):
            self.analysis["spread"][phase] = noise
        elif phase == "reference":
            self.base_noise = noise
        self.point(phase, **result)
        return result

    def require_power_fallback(self):
        # With no usable watt reading the original cap is the only fallback.
        # It can be outside an expert's deliberately narrow search interval.
        if self.keys == {"power"}:
            raise MissingPower()
        if "power" in self.bounds:
            low, high = self.bounds["power"]
            if not low <= self.current["power"] <= high:
                raise MissingPower()

    def condition(self):
        """Prime and compare like loads. Discard these startup samples."""
        self.progress("Referenz", .03, "Grafikkarte aufwärmen und Messwerte abwarten")
        previous = self.clean("alu", 8)
        for n in range(4):
            latest = self.clean("alu", 8)
            self.analysis["warmup"] = n + 2
            def settled(key, delta, a=previous, b=latest):
                if not positive(a.get(key)) or not positive(b.get(key)):
                    return a.get(key) is None and b.get(key) is None
                return abs(a[key] - b[key]) <= delta

            if (settled("hotspot_c", 4) and settled("power_w", .04 * (latest.get("power_w") or 0))
                    and settled("gops", .012 * latest["gops"])):
                return
            previous = latest
        evidence.vary(self.analysis, evidence.TOLERANCE["gops"])
        self.analysis["warnings"].append("warmup")

    def hold(self, job, profile=None):
        """Run a job at the reference power limit. If the cooling cannot hold it, continue with a lower one."""
        while True:
            try:
                return job()
            except Overheat:
                if not self.relieve():
                    raise
                if profile is not None:
                    profile["power"] = self.reference["power"]
                self.apply(profile or self.reference)

    def relieve(self):
        """Lower the reference power limit by about 5 points. A hot card is no reason to end the search."""
        limit = self.limits.get("power")
        if limit is None or self.automatic and "power" not in self.keys:
            return False
        low = self.options.span("power", limit)[0] if self.automatic else limit.low
        value = self.reference["power"] - ceil(5 / limit.step) * limit.step
        if value < max(low, (limit.default or 0) - 30) or not limit.accepts(value):
            return False
        before = self.reference.copy()
        self.reference["power"] = value
        if self.base is None and self.current == before:
            # The present settings cannot be measured either. Compare with the nearest ones that can.
            self.current = self.reference.copy()
            if "start_heat" not in self.analysis["warnings"]:
                self.analysis["warnings"].append("start_heat")
        self.heat.append(before)
        self.point("heat", False)
        if "reference_heat" not in self.analysis["warnings"]:
            self.analysis["warnings"].append("reference_heat")
        self.progress(*self.place, f"Hotspot zu heiß. Weiter mit Power-Limit {value} %")
        return True

    def too_hot(self, settings):
        """A point got too hot before. The same or a higher power limit without more undervolt cannot be cooler."""
        if "reference_heat" in self.analysis["warnings"] and settings["power"] > self.reference["power"]:
            return True
        return any(all(settings.get(k, 0) >= hot.get(k, 0) for k in ("power", "uv", "clock")) for hot in self.heat)

    def baseline(self):
        self.progress("Referenz", .03, "Ausgangswerte sichern und Referenz prüfen")
        if self.reference == self.current:
            self.hold(self.condition)
        else:
            try:
                self.condition()
                self.comparison["before"] = self.measure("before")
                if not self.can_revisit():
                    self.initial_repeat = self.measure("initial_check")
            except Overheat:
                # The previous settings are too hot for this cooling. Compare with the reference instead.
                self.heat.append(self.current.copy())
                self.point("heat", False)
                self.comparison.clear()
                self.initial_repeat = None
                self.current = self.reference.copy()
                self.analysis["warnings"].append("start_heat")
                self.progress("Referenz", .04, "Bisherige Werte werden zu heiß. Vergleich mit den Werkseinstellungen")
            if ("power" in self.bounds and self.options.goal != "performance" and self.comparison
                    and not self.comparison["before"].get("power_w")):
                self.require_power_fallback()
        self.apply(self.reference)
        # The fan slows down during the AI and memory tests. The benchmark therefore comes last, after the long graphics load.
        if self.ai:
            try:
                self.hold(lambda: self.clean("ai", AI["reference"]))
            except Unavailable:
                self.ai = False
        if self.ai is False:
            self.analysis["warnings"].append("ai_missing")
        if self.model:
            try:
                self.clean("aimodel", MODEL["reference"])
            except (Unavailable, Unstable, Overheat):
                # Only a test that passes at the reference can judge an undervolt.
                self.model = False
                self.analysis["warnings"].append("ai_model_missing")
                self.progress("Referenz", .1, "PyTorch-Test nicht nutzbar. Der KI-Test läuft ohne ihn weiter.")
        self.bandwidth = self.hold(self.band)
        self.hold(lambda: self.clean("selfcheck", 35))
        self.anchor()

    def anchor(self):
        """Measure the reference. Graphics work right before the benchmark brings the fan up to speed."""
        self.hold(lambda: self.clean("gfx", 30))
        self.base = self.hold(lambda: self.measure("reference" if self.comparison else "before"))
        self.base_power = self.reference.get("power")
        self.comparison.setdefault("before", self.base)
        self.speed, self.watts = self.base["gops"], self.base.get("power_w")
        self.analysis["reference_gops"] = self.speed

    def voltage(self):
        limit = self.limits["uv"]
        if not limit.accepts(0):
            raise RuntimeError("Kein bestätigter neutraler Spannungsoffset.")
        low, _ = self.options.span("uv", limit)
        count = min(self.family.probe_mv, -low) // limit.step
        stride = max(1, 12 // limit.step)
        good, bad = 0, count + 1
        while good + 1 < bad:
            trial = min(count, good + stride) if bad > count else (good + bad) // 2
            offset = -trial * limit.step
            self.progress("Spannung", .12 + .2 * good / max(1, count), f"Prüfe {offset} mV")
            try:
                self.hold(lambda uv=offset: (self.apply({**self.reference, "uv": uv}), self.clean("screen", 12)))
            except Unstable as exc:
                if exc.cause != "known":
                    self.fault("voltage")
                bad = trial
            else:
                self.point("voltage")
                good = trial
                stride = min(max(1, 24 // limit.step), stride + max(1, stride // 2))
        screened = good
        good = self.edge(good, limit)
        # Three runs on one RX 9070 XT put the matrix edge between -68 and -79 mV. A calm measurement does not narrow that.
        stepped = good < screened
        self.analysis["limits"]["uv"] = -good * limit.step
        extra = 8 if stepped or self.analysis["noisy"] or self.analysis["throughput_spread"] > .006 else 0
        if self.ai is False:
            more = AI_RESERVE_MV[self.options.safety]
            self.progress("Spannung", .32, f"KI-Testpaket fehlt. Zusätzliche Reserve {more} mV")
            extra += more
        reserve = ceil((self.options.reserve_mv(self.family) + extra) / limit.step)
        self.reserve = reserve * limit.step
        return -max(0, good - reserve) * limit.step

    def edge(self, good, limit):
        """Step back from the screen's edge until every matrix test passes there."""
        back = ceil(5 / limit.step)
        stages = [*self.focus, *([("ai", AI["voltage"])] if self.ai else [])]
        while good > 0:
            offset = -good * limit.step
            self.progress("Spannung", .32, f"Matrixtests bei {offset} mV")
            def matrix(uv=offset):
                self.apply({**self.reference, "uv": uv})
                for stage, seconds in stages:
                    self.clean(stage, seconds)

            try:
                self.hold(matrix)
            except Unstable as exc:
                if exc.cause != "known":
                    self.fault("voltage")
                good = max(0, good - back)
            else:
                self.point("voltage")
                break
        return good

    def lift(self, profile):
        """A graphics error next to a memory step points to the undervolt. Give back 10 mV."""
        if "uv" not in self.keys or profile["uv"] >= self.reference["uv"]:
            return False
        step = self.limits["uv"].step
        before = profile.copy()
        profile["uv"] = min(self.reference["uv"], profile["uv"] + ceil(10 / step) * step)
        self.analysis["corrections"].append({"cause": "compute", "from": before, "to": profile.copy()})
        return True

    def memory_step(self):
        limit = self.limits["vram"]
        return max(1, round(self.reference["vram"] / 100 / limit.step)) * limit.step

    def memory(self, profile):
        base, limit = profile["vram"], self.limits["vram"]
        step = self.memory_step()
        _, high = self.options.span("vram", limit)
        top = min(high, base + base * self.family.memory_percent // 100)
        best, best_bw, flat, lifts = base, self.bandwidth, 0, 0
        queue = list(range(base + step, top + 1, step))
        while queue:
            mhz = queue[0]
            self.progress("Speicher", .35 + .16 * (mhz-base)/(top-base), f"Prüfe {mhz} MHz")
            def bandwidth(mhz=mhz, best_bw=best_bw):
                self.apply({**profile, "vram": mhz})
                bw = self.clean("vram", 12)["vram_gbps"]
                if bw < .99 * best_bw or bw > best_bw * 1.06:
                    bw = median((bw, self.clean("vram", 12)["vram_gbps"], self.clean("vram", 12)["vram_gbps"]))
                    self.analysis["repeats"] += 2
                return bw

            try:
                bw = self.hold(bandwidth, profile)
                if bw < .99 * best_bw:
                    self.progress("Speicher", .52, "Bandbreitenverlust bestätigt · Takt reduzieren")
                    raise Unstable("VRAM-Bandbreite unter Referenz. Profil verworfen.", "memory")
            except Unstable as exc:
                core = exc.cause == "compute"
                if exc.cause != "known":
                    self.fault("compute" if core else "memory")
                if core and lifts < 4 and self.lift(profile):
                    lifts += 1
                    continue
                break
            queue.pop(0)
            self.point("memory", vram_gbps=bw)
            if bw > best_bw * 1.001:
                best, best_bw, flat = mhz, bw, 0
            else:
                flat += 1
                if flat >= 2:
                    break
        self.analysis["limits"]["vram"] = best
        extra = int(self.analysis["noisy"] or self.analysis["outliers"] > 1)
        profile["vram"] = max(base, best - (self.options.memory_steps + extra) * step)

    def rebase(self):
        """Old settings beyond the limits found in this run are no benchmark. Compare with the reference instead.

        The voltage edge moves by a few millivolts between runs, so 8 mV less than the reserve is still accepted.
        """
        limits = self.analysis["limits"]
        close = ("uv" in limits and self.current["uv"] < self.reference["uv"]
                 and self.current["uv"] - limits["uv"] < self.reserve - 8)
        fast = "vram" in limits and self.current["vram"] > max(limits["vram"], self.reference["vram"])
        if not close and not fast:
            return
        self.current = self.reference.copy()
        self.comparison["before"] = self.base
        self.analysis["spread"]["before"] = self.base_noise
        self.initial_repeat = None
        self.analysis["warnings"].append("start_margin")
        self.progress("Effizienz", .53, "Bisherige Werte zu nah an der Fehlergrenze. Vergleich mit den Werkseinstellungen")

    def clock_grid(self, profile):
        limit = self.limits["clock"]
        low, high = self.options.span("clock", limit)
        center = profile["clock"]
        offsets = (50, 100) if self.options.goal == "performance" else (-75, -150, -225)
        for offset in offsets:
            steps = (abs(offset) // limit.step) * (1 if offset > 0 else -1)
            value = center + steps * limit.step
            value = min(high, max(low, value))
            if value != center and limit.accepts(value):
                yield value

    def evaluate(self, settings, phase, *, repeat=False):
        if self.too_hot(settings):
            return 0
        try:
            self.apply(settings)
            result = self.measure(phase)
            if evidence.stretched(self.base, result):
                self.analysis["stretch"] = True
                self.analysis["points"][-1]["ok"] = False
                raise Unstable("Hinweis auf Clock-Stretching. Takt und Spannung prüfen.", "stretch")
        except Unstable as exc:
            if exc.cause != "known":
                self.fault(exc.cause)
            return 0
        except Overheat:
            # The card cannot hold this point with its present fan curve. Cooler points may still be fine.
            self.heat.append(self.profile.copy())
            self.point("heat", False)
            return 0
        return candidates.record(self, settings, result, repeat)

    def optimize(self, profile):
        goals = self.options
        power = "power" in self.keys
        if power and not self.watts and goals.goal != "performance":
            self.require_power_fallback()
            profile["power"] = self.current["power"]
            self.progress("Effizienz", .54, "Keine Wattmessung verfügbar. Power-Limit bleibt unverändert.")
            power = False
        grid = []
        if power:
            limit = self.limits["power"]
            low, high = goals.span("power", limit)
            for value in goals.grid:
                steps = (abs(value) // limit.step) * (1 if value > 0 else -1)
                value = max(low, min(high, steps * limit.step))
                if value not in grid and limit.accepts(value):
                    grid.append(value)
        best, score, flat = profile.copy(), 0, 0
        for i, value in enumerate(grid):
            self.progress("Effizienz", .54 + .012 * i, f"Power-Limit {value} %")
            settings = {**profile, "power": value}
            trial = self.evaluate(settings, "power")
            if trial > score * 1.005:
                best, score, flat = settings, trial, 0
            else:
                flat += 1
            if flat >= 2 and score:
                break
        if "clock" in self.keys:
            if not grid:
                score = self.evaluate(profile, "reference_clock")
            base = best.copy()
            flat = 0
            for value in dict.fromkeys(self.clock_grid(base)):
                self.progress("Effizienz", .615, f"GPU-Takt {value} MHz")
                settings = {**base, "clock": value}
                trial = self.evaluate(settings, "clock")
                if trial > score * (1.005 if goals.goal == "performance" else 1.025):
                    best, score, flat = settings, trial, 0
                else:
                    flat += 1
                if flat >= 2:
                    break
            if best["clock"] != base["clock"] and grid:
                # The best power cap at the original clock need not be the best at the new clock.
                index = grid.index(best["power"]) if best["power"] in grid else 0
                for pos in (index-1, index+1):
                    if 0 <= pos < len(grid):
                        settings = {**best, "power": grid[pos]}
                        trial = self.evaluate(settings, "joint")
                        if trial > score * 1.01:
                            best, score = settings, trial
        if not grid and "clock" not in self.keys:
            self.progress("Effizienz", .64, "Power-Limit bleibt unverändert.")
        profile.update(best)
        self.progress("Effizienz", .635, "Beste Kombinationen nachmessen")
        candidates.refine(self, profile, power)

    def can_revisit(self):
        return self.current not in self.blocked and all(lo <= self.current[k] <= hi for k, (lo, hi) in self.bounds.items())

    def cross_check(self, profile):
        """Alternate the original settings and the finalist before the last validation."""
        pairs = {"before": [self.comparison["before"]], "after": []}
        if not self.automatic or profile == self.current:
            return pairs
        self.progress("Validierung", .65, "Vorschlag mit deinen bisherigen Werten vergleichen")
        for cycle in range(2):
            self.apply(profile)
            first = self.measure("candidate")
            pairs["after"].append(first)
            if evidence.stretched(self.base, first):
                self.analysis["stretch"] = True
                raise Unstable("Hinweis auf Clock-Stretching. Takt und Spannung prüfen.", "stretch")
            if not self.can_revisit():
                if self.initial_repeat is not None:
                    pairs["before"].append(self.initial_repeat)
                self.analysis["warnings"].append("restricted_repeat")
                if self.initial_repeat is None:
                    self.doubt()
                break
            self.apply(self.current)
            try:
                pairs["before"].append(self.measure("control"))
            except Unstable as exc:
                raise RuntimeError("Die bisherigen Einstellungen sind beim Vergleich instabil.") from exc
            except Overheat:
                # Only the comparison values got too hot. Their first measurement remains valid.
                self.analysis["warnings"].append("restricted_repeat")
                break
            a = pairs["before"][-1]
            close = abs(first["gops"] / a["gops"] - self.options.floor) < .006
            if a.get("power_w") and first.get("power_w"):
                delta = self.options.score(first["gops"], first["power_w"]) / self.options.score(a["gops"], a["power_w"]) - 1
                close |= abs(delta) < .035
            if cycle or not (close or self.options.depth == "extended"):
                break
            self.analysis["repeats"] += 4
        return pairs

    def thermal_margin(self, profile):
        """Check a high-boost finalist, then step *back* before the final test.

        Never raise a setting above the selected point to manufacture headroom.
        Only selected, reversible controls may move towards their reference.
        """
        if not self.automatic or profile == self.current:
            return
        boost = [k for k in ("clock", "power") if k in profile and profile[k] > self.reference[k]]
        joint = ("uv" in self.keys and "vram" in self.keys and profile["uv"] < self.reference["uv"]
                 and profile["vram"] > self.reference["vram"])
        if not boost and not joint:
            return
        self.progress("Validierung", .645, "Leistungsreserve unter anhaltender Last prüfen")
        self.apply(profile)
        self.clean("suite", self.options.duration(75))
        guarded = profile.copy()
        priority = ("clock", "uv", "power", "vram") if boost else ("vram",)
        for key in priority:
            if key not in self.keys or profile[key] == self.reference[key]:
                continue
            if key != "uv" and profile[key] < self.reference[key]:
                continue
            limit = self.limits[key]
            sign = 1 if key == "uv" else -1
            step = limit.step
            if key == "clock":
                step *= max(1, 10 // step)
            change = min(step, abs(profile[key] - self.reference[key]))
            guarded[key] += sign * change
            break
        if "vram" in self.keys and profile["vram"] > self.reference["vram"]:
            guarded["vram"] = profile["vram"] - self.limits["vram"].step
        if guarded != profile and guarded not in self.blocked:
            self.analysis.setdefault("thermal_reserve", []).append({"from": profile.copy(), "to": guarded.copy()})
            profile.update(guarded)
        else:
            self.doubt()

    def harden(self, profile):
        self.analysis["tests"] = []
        self.thermal_margin(profile)
        batches = self.cross_check(profile)
        self.progress("Validierung", .65, "Speicher und Rechenleistung erneut prüfen")
        self.apply(profile)
        target = self.band()
        if target < self.bandwidth * .99:
            raise Unstable("VRAM-Bandbreite unter Referenz. Profil verworfen.", "memory")
        for stage, seconds in self.options.sequence or ():
            self.progress("Validierung", .66, f"{stage} · {seconds} s")
            extra = self.clean(stage, seconds)
            self.analysis["tests"].append(stage)
            if stage == "vram" and extra["vram_gbps"] < .99 * self.bandwidth:
                raise Unstable("VRAM-Bandbreite unter Referenz. Profil verworfen.", "memory")
        if self.ai:
            duration = self.options.duration(AI["final"])
            self.progress("Validierung", .66, f"ai · {duration} s")
            self.clean("ai", duration)
            self.analysis["tests"].append("ai")
        if self.model:
            duration = self.options.duration(MODEL["final"])
            self.progress("Validierung", .66, f"aimodel · {duration} s")
            try:
                self.clean("aimodel", duration)
                self.analysis["tests"].append("aimodel")
            except Unavailable:
                self.model = False
                self.analysis["warnings"].append("ai_model_missing")
                self.progress("Validierung", .66, "PyTorch-Test nicht nutzbar. Der KI-Test läuft ohne ihn weiter.")
        for i, (stage, duration) in enumerate(HARDEN):
            duration = self.options.duration(duration)
            self.progress("Validierung", .66 + .3 * i / len(HARDEN), f"{stage} · {duration} s")
            result = self.clean(stage, duration)
            self.analysis["tests"].append(stage)
            if stage == "vram" and result["vram_gbps"] < .99 * max(target, self.bandwidth):
                raise Unstable("VRAM-Bandbreite sinkt unter Dauerlast um mehr als 1 %.", "memory")
        self.analysis["verified_bandwidth"] = max(target, self.bandwidth)
        after = self.measure("after")
        self.comparison["after"] = after
        batches["after"].append(after)
        evidence.repeat_quality(batches, self.analysis, self.options)
        if evidence.stretched(self.base, after):
            self.analysis["stretch"] = True
            raise Unstable("Hinweis auf Clock-Stretching. Takt und Spannung prüfen.", "stretch")
        if after["gops"] < self.speed * self.options.floor:
            raise Unstable("Leistungsverlust für das gewählte Ziel zu hoch.", "performance")
        return profile

    def cooler(self, profile):
        """Lower the power limit by about 5 points after a finalist became too hot. All final tests run again."""
        if "power" not in self.keys or self.cooled >= 4:
            return False
        limit = self.limits["power"]
        low, _ = self.options.span("power", limit)
        value = max(low, profile["power"] - ceil(5 / limit.step) * limit.step)
        if value >= profile["power"] or not limit.accepts(value):
            return False
        before = profile.copy()
        self.heat.append(before)
        self.cooled += 1
        self.point("heat", False)
        profile["power"] = value
        self.analysis["corrections"].append({"cause": "heat", "from": before, "to": profile.copy()})
        self.progress("Validierung", .65, "Hotspot zu heiß. Power-Limit wird gesenkt")
        return True

    def repair(self, profile, cause, early=False):
        trial = profile.copy()
        final_retry = self.analysis["retries"] >= 1
        if cause == "memory" and "vram" in self.keys:
            trial["vram"] = (self.reference["vram"] if final_retry else
                             max(self.reference["vram"], trial["vram"] - 2 * self.memory_step()))
        if cause in ("compute", "stretch", "known") and "uv" in self.keys:
            step = self.limits["uv"].step
            reserve = self.family.reserve_mv
            if cause == "stretch":
                reserve = max(reserve, -trial["uv"] // 2)
            trial["uv"] = 0 if final_retry else min(0, trial["uv"] + ceil(reserve / step) * step)
        if cause in ("stretch", "compute", "performance", "known") and "clock" in self.keys:
            trial["clock"] = self.reference["clock"]
        if cause in ("performance", "known") and "power" in self.keys and not self.cooled:
            trial["power"] = self.reference["power"]
        if trial == profile or trial in self.blocked:
            trial = self.reference.copy()
        if trial == profile or trial in self.blocked:
            return False
        self.analysis["retries"] += 1
        self.analysis["corrections"].append({"cause": cause, "from": profile.copy(), "to": trial.copy()})
        self.progress("Spannung" if early else "Validierung", .32 if early else .65,
                      "Reserve erhöhen und alle Prüfstufen wiederholen")
        profile.update(trial)
        return True

    def run(self, requested=None):
        if self.options.depth == "quick":
            raise ValueError("Die Vorprüfung kann kein Profil aktivieren.")
        self.automatic = requested is None
        start = self.current.copy()
        self.keys = self.options.selected(self.device) if requested is None else set(requested)
        self.bounds = (self.options.bounds or {}) if requested is None else {}
        for key in self.keys.intersection(self.limits):
            limit = self.limits[key]
            if limit.default is not None:
                self.reference[key] = limit.default
        self.baseline()
        if requested is None:
            uv = self.voltage() if "uv" in self.keys else None
            profile = dict(self.reference)  # Read after the voltage search, which may lower the power limit.
            if uv is None:
                self.progress("Spannung", .3, "Spannung bleibt unverändert.")
            else:
                profile["uv"] = uv

            def screen():
                self.apply(profile)
                self.clean("screen", 30)

            try:
                self.hold(screen, profile)
            except Unstable as exc:
                if exc.cause != "known":
                    self.fault(exc.cause)
                if not self.repair(profile, exc.cause, early=True):
                    raise
                self.hold(screen, profile)
            if "vram" in self.keys:
                self.memory(profile)
            else:
                self.progress("Speicher", .52, "Speichertakt bleibt unverändert.")
            if self.base_power != self.reference.get("power"):
                # A later stage was hotter than the reference run. Compare at the power limit that remains.
                self.apply(self.reference)
                self.anchor()
            if self.reference != self.current:
                self.rebase()
            self.optimize(profile)
        else:
            profile = {**self.current, **requested}
        while True:
            try:
                self.harden(profile)
                break
            except Overheat:
                if requested is not None or not self.cooler(profile):
                    raise
            except Unstable as exc:
                if exc.cause == "performance" and (self.cooled or "reference_heat" in self.analysis["warnings"]):
                    # More power would only bring back the heat.
                    raise Overheat("Bei dieser Kühlung ist das Leistungsziel nicht erreichbar. Hotspot und Lüfterkurve prüfen.") from exc
                if exc.cause not in ("known", "performance"):
                    self.fault(exc.cause)
                if requested is not None or self.analysis["retries"] >= 2 or not self.repair(profile, exc.cause):
                    raise
        candidates.finalize(self, profile)
        decision, reason = evidence.verdict(self.comparison, self.options, self.analysis, profile == self.current)
        if "start_margin" in self.analysis["warnings"]:
            # Never advise keeping settings that this run found to be too close to an error.
            self.analysis["comparison_reason"] = reason
            if decision == "improve":
                reason = "Deine bisherigen Werte lagen zu nah an der Fehlergrenze. Das Ergebnis hat mehr Abstand und ist besser als die Werkseinstellungen."
            else:
                decision = "uncertain"
                reason = "Deine bisherigen Werte liegen zu nah an der Fehlergrenze. Bitte vorerst die Werkseinstellungen verwenden."
        if "start_heat" in self.analysis["warnings"] and decision == "keep" and profile.get("power", 0) < start.get("power", 0):
            # The settings to keep are the ones that could not even be measured.
            self.analysis["comparison_reason"] = reason
            decision = "improve"
            reason = "Deine bisherigen Werte werden zu heiß. Das geprüfte Ergebnis bleibt unter der Temperaturgrenze."
        self.analysis.update(verdict=decision, reason=reason,
                             stability=evidence.stability(self.comparison, self.analysis, profile, decision))
        return profile

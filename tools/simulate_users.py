"""Reproduce the desktop's decisions with synthetic controller events only.

Run IDs 00001–09000 are development cases. The disjoint 09001–10000 range
is reserved for the final holdout. Construct a case from its own seed only.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass, replace
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backends.mock import Backend
from ui.fields import read_controls
from ui.workflow import accept_event, allowed, begin, guide_view, request_stop, search_request, stability_level, targets


SEED = 430019
DEVELOPMENT = range(1, 9001)
HOLDOUT = range(9001, 10001)
GOALS = ("balanced", "quiet", "performance")
DEPTHS = ("standard", "quick", "extended")
AXES = ("uv", "clock", "vram", "power")
MODES = ("beginner", "expert")
STAGES = ("alu", "vram", "gfx", "boost", "idlejump", "varload", "screen", "suite")
ENTRY = ("ready", "journal", "offline", "setup", "refused", "login", "switch", "single", "manual")
OUTCOME = ("adopt", "restore", "expired", "monitor", "revision", "keep", "uncertain", "review",
           "rejected", "missing", "cancel", "error", "recovery", "replace")
DISABLED = ("search", "apply", "check", "adopt", "refresh", "gpu", "single")


@dataclass(frozen=True)
class Scenario:
    number: int
    seed: int
    generation: int
    controls: tuple[str, ...]
    goal: str
    depth: str
    mode: str
    safety: str
    duration: int

    @property
    def identifier(self):
        return f"ui43-{self.number:05d}"

    def device(self):
        device = Backend(self.generation).describe()
        return replace(device, uid=self.identifier, controls={k: device.controls[k] for k in self.controls})


def scenario(number, seed=SEED):
    if type(number) is not int or not 1 <= number <= 10_000:
        raise ValueError("ID must be in 1..10000")
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("Seed must be an unsigned 32-bit integer")
    derived = (seed << 16) | number
    rng = Random(derived)
    bits = rng.randrange(16)
    controls = tuple(axis for index, axis in enumerate(AXES) if bits & 1 << index)
    return Scenario(number, derived, rng.choice((2, 3, 4)), controls, rng.choice(GOALS), rng.choice(DEPTHS),
                    rng.choice(MODES), rng.choice(("standard", "stable", "aggressive")), rng.randint(100, 300))


class EventSource:
    """A synthetic worker. The oracle decides the reply, never the UI's answer."""
    def __init__(self):
        self.sent = []
        self.stops = 0
        self.accepting = True

    def submit(self, action, **settings):
        if self.accepting:
            self.sent.append((action, deepcopy(settings)))
        return self.accepting

    def stop(self):
        self.stops += 1


@dataclass(frozen=True)
class Entry:
    """Same read-only input protocol as a Tk StringVar."""
    text: str

    def get(self):
        return self.text


class Playback:
    """Exercise production UI transitions without a Tcl interpreter or OS integration."""
    def __init__(self, case):
        self.case, self.device = case, case.device()
        self.devices = [(self.device.uid, self.device.name)]
        self.controller = EventSource()
        self.active = self.busy = self.closing = self.stopping = self.pending = False
        self.setup = self.offline = False
        self.result, self.suggestion = {}, {}
        self.action, self.tone = "refresh", "success"
        self.steps = []
        self.responses = []
        self.evidence = []
        self.checks = 0

    def check(self, key, actual, expected):
        self.checks += 1
        self.evidence.append((key, expected, actual))
        if type(actual) is not type(expected) or actual != expected:
            raise AssertionError(f"{self.case.identifier}/{key}: {actual!r} != {expected!r}")

    def view(self, expected):
        self.check("view", guide_view(self), expected)
        self.steps.append(expected)

    def gates(self, yes=(), no=()):
        for action in yes:
            self.check(action, allowed(self, action), True)
        for action in no:
            self.check(action, allowed(self, action), False)

    def click(self, action, **settings):
        if allowed(self, action) and self.controller.submit(action, **settings):
            begin(self, action, settings)
            self.steps.append(action)
            return True
        return False

    def search(self, **edits):
        case = self.case
        params = dict(goal=case.goal, depth=case.depth, expert=case.mode=="expert", reserve=case.safety,
                      duration_pct=case.duration)
        settings = search_request(self.device, **{**params, **edits})
        return self.click("search", **settings)

    def finish(self, *, code=None, applied=False, pending=False, **payload):
        event = dict(kind="error" if code else "result", action=self.action, applied=applied,
                     pending=pending, error_code=code, **payload)
        self.responses.append(event)
        accept_event(self, event)
        self.tone = "error" if code else "success"
        accept_event(self, dict(kind="busy", active=False, applied=applied, pending=pending))

    def cancellation(self):
        before = self.controller.stops
        self.check("stop once", request_stop(self), True)
        self.check("ignore repeated abort", request_stop(self), False)
        self.check("one command", self.controller.stops-before, 1)
        self.finish(code="cancel")
        self.gates(no=("adopt", "save_result"))
        self.view("welcome")

    def recovery(self):
        accept_event(self, dict(kind="busy", active=False, pending=True))
        self.view("recover")
        self.gates(yes=("restore", "history"), no=("search", "apply", "check", "adopt", "refresh", "gpu", "single"))
        self.check("start restore", self.click("restore"), True)
        self.view("running")
        self.finish(code="restore", pending=True)
        self.view("recover")
        self.gates(yes=("restore", "reset"), no=("search", "adopt"))
        self.check("retry restore", self.click("restore"), True)
        self.finish()
        self.gates(no=("restore", "adopt"))
        self.view("welcome" if self.device.controls else "unavailable")

    def recommendation(self, decision, level, values=None, comparison=None):
        values = values or {k: v.current for k, v in self.device.controls.items()}
        analysis = dict(verdict=decision, stability=dict(level=level, checks=4, tests=["screen", "vram", "suite"]))
        self.finish(values=values, analysis=analysis, comparison=comparison or {})
        for key, row in (comparison or {}).items():
            self.check("reading "+key, self.result.get(key), row)
        self.check("test assessment", stability_level(self.result),
                   "review" if decision=="preview" and level=="reliable" else level)
        self.view("preview" if decision=="preview" else "result")
        if (decision, level) == ("improve", "reliable"):
            self.gates(yes=("adopt", "save_result"))
            self.check("draft preserved", self.suggestion, values)
        else:
            self.gates(no=("adopt", "save_result"))
            self.check("no proposal", self.suggestion, {})

    def blocked(self, callback):
        try:
            callback()
        except ValueError:
            rejected = True
        else:
            rejected = False
        self.check("invalid input rejected", rejected, True)


def _session_start(sim, input_path, rng):
    """Expected view and actions are written explicitly for each user narrative."""
    if not sim.case.controls:
        sim.view("unavailable")
        sim.gates(yes=("history", "refresh"), no=("search", "adopt", "save_result"))
        sim.blocked(sim.search)
        sim.check("read-only controller", sim.controller.sent, [])
        sim.devices.append(("second", "Mock"))
        sim.gates(yes=("gpu",))
        sim.check("change GPU", sim.click("refresh", gpu="second"), True)
        sim.device = Backend(rng.choice((2, 3, 4))).describe()
        sim.finish()
    sim.view("welcome")
    sim.gates(yes=("search", "history"), no=("adopt", "save_result", "restore"))
    if input_path == "journal":
        sim.recovery()
    elif input_path in ("offline", "setup"):
        setattr(sim, input_path, True)
        sim.view("unavailable")
        sim.gates(yes=("startup_off", "refresh"), no=("search", "adopt", "apply", "single"))
        sim.check("can install", allowed(sim, "installer"), input_path == "setup")
        sim.check("retry", sim.click("refresh"), True)
        sim.view("loading")
        setattr(sim, input_path, False)
        sim.finish()
    elif input_path == "refused":
        sim.controller.accepting = False
        sent = len(sim.controller.sent)
        sim.check("worker refused", sim.search(), False)
        sim.check("worker did not start", sim.busy, False)
        sim.check("no request queued", len(sim.controller.sent), sent)
        sim.controller.accepting = True
    elif input_path == "login":
        accept_event(sim, dict(kind="busy", active=True, action="login"))
        sim.view("running")
        sim.gates(no=DISABLED)
        sim.finish(applied=True)
        sim.view("recover")
        sim.gates(yes=("restore", "startup_off"), no=DISABLED)
        sim.check("restore login", sim.click("restore"), True)
        sim.finish()
    elif input_path == "switch":
        sim.devices.append(("second", sim.device.name))
        sim.gates(yes=("gpu",))
        sim.check("explicit GPU", sim.click("refresh", gpu="second"), True)
        sim.gates(no=DISABLED)
        sim.device = Backend(rng.choice((2, 3, 4))).describe()
        sim.finish()
    elif input_path == "single":
        sim.check("single", sim.click("single", stage=rng.choice(STAGES), seconds=rng.randint(5, 600)), True)
        sim.view("running")
        sim.gates(no=DISABLED)
        if rng.randrange(2):
            sim.cancellation()
        else:
            sim.finish(measurement={"errors": 0})
    elif input_path == "manual":
        key = rng.choice(list(sim.device.controls))
        limit = sim.device.controls[key]
        fields = {k: Entry(str(v.current)) for k, v in sim.device.controls.items()}
        fields[key] = Entry(rng.choice(("NaN", "1.5", str(limit.high+1), str(limit.low-1), "", "42mV")))
        sim.blocked(lambda: read_controls(sim.device, fields))
        expected = {k: v.current for k, v in sim.device.controls.items()}
        expected[key] = rng.randrange(limit.low, limit.high+1, limit.step)
        fields[key] = Entry(str(expected[key]).replace("-", "−"))
        edited = read_controls(sim.device, fields)
        sim.check("typed settings", edited, expected)
        sim.check("manual check", sim.click("check", values=edited), True)
        sim.view("running")
        sim.finish()
        sim.check("manual check inactive", sim.active, False)
    sim.view("welcome")


def _search(sim, rng, depth):
    """Compare the complete worker command with an independently constructed contract."""
    case = sim.case
    limits = sim.device.controls
    scope = rng.sample(list(limits), rng.randint(1, len(limits)))
    stages = [[rng.choice(STAGES), rng.randint(5, 600)] for _ in range(rng.randrange(9))]
    watts, rate = rng.randint(1, 2000), rng.randint(1, 100)
    invalid = rng.choice((("0", "", []), ("", "101", []), ("", "", [["gfx", 4]]),
                          ("", "", [["alu", 601]]), ("", "", [["bad", 10]]), ("", "", [["gfx", 5]]*9)))
    if case.mode == "expert":
        sim.blocked(lambda: targets(*invalid))
    goals = targets(str(watts), str(rate), stages)
    expected_goals = {"max_watts": watts, "min_rate_pct": rate}
    if stages:
        expected_goals["sequence"] = stages
    sim.check("parsed targets", goals, expected_goals)
    bounds = {k: [lim.low, lim.high] for k, lim in limits.items()}
    edits = dict(scope={k: k in scope for k in AXES}, bounds=bounds, goals=goals, depth=depth)
    if case.mode == "expert":
        sim.blocked(lambda: sim.search(scope={}))
    sim.check("start", sim.search(**edits), True)
    eligible = set(scope) if case.mode == "expert" else set(limits)
    expected = dict(goal=case.goal, safety=case.safety if case.mode == "expert" else "standard",
                    voltage="uv" in eligible, memory="vram" in eligible,
                    power="power" in eligible, clock="clock" in eligible)
    if depth != "standard":
        expected["depth"] = depth
    if case.mode == "expert" and depth in ("standard", "extended"):
        expected.update(expected_goals, duration_pct=case.duration, bounds={k: bounds[k] for k in scope})
    sim.check("worker request", sim.controller.sent[-1], ("search", expected))
    sim.check("preview state", sim.running_quick, depth == "quick")
    sim.check("stale recommendation", sim.result, {})
    sim.view("running")
    sim.gates(no=DISABLED+("history", "save_result", "restore", "startup_off"))
    count = len(sim.controller.sent)
    sim.check("double click", sim.click("search"), False)
    sim.check("no duplicate", len(sim.controller.sent), count)
    return {k: rng.randrange(limits[k].low, limits[k].high+1, limits[k].step) for k in sorted(eligible)}


def _finish_search(sim, rng, outcome, values):
    before = dict(power_w=rng.randint(165, 345), gops=rng.randint(5100, 9000), hotspot_c=rng.randint(60, 85))
    after = {**before, "power_w": before["power_w"]-rng.randint(5, 65), "hotspot_c": before["hotspot_c"]-rng.randint(1, 8)}
    if outcome == "keep":
        after["power_w"] = before["power_w"]+rng.randrange(10)
    if outcome == "uncertain":
        del after["power_w"]
    comparison = dict(before=before, after=after)
    if outcome == "cancel":
        sim.cancellation()
    elif outcome in ("error", "recovery"):
        code = rng.choice(("temperature", "sensor", "ecc", "reset", "memory", "compute", "stretch", "load"))
        sim.finish(code=code, pending=outcome=="recovery")
        sim.check("failure category", sim.error_code, code)
        sim.gates(no=("adopt", "save_result"))
        if outcome == "recovery":
            sim.recovery()
        else:
            sim.view("welcome")
    elif outcome == "missing":
        broken = rng.choice((None, {}, {"verdict": "improve"}, {"verdict": "improve",
                             "stability": {"level": "reliable", "checks": 0, "tests": ["suite"]}}))
        sim.finish(analysis=broken, values=values)
        sim.view("result")
        sim.gates(no=("adopt", "save_result"))
        sim.check("no unproven values", sim.suggestion, {})
    elif outcome in ("keep", "uncertain", "review", "rejected"):
        verdict, level = {"keep": ("keep", "reliable"), "uncertain": ("uncertain", "review"),
                          "review": ("improve", "review"), "rejected": ("improve", "rejected")}[outcome]
        sim.recommendation(verdict, level, values, comparison)
    else:
        sim.recommendation("improve", "reliable", values, comparison)
        if outcome == "revision":
            sim.check("versions", sim.click("history"), True)
            sim.finish()
            sim.gates(yes=("adopt",))
            sim.check("load revision", sim.click("load", name="Spiel", revision=f"{rng.getrandbits(128):032x}"), True)
            sim.finish(values=values)
            sim.check("draft inactive", sim.active, False)
            sim.gates(no=("adopt", "save_result"))
        elif outcome == "replace":
            _search(sim, rng, "quick")
            sim.recommendation("preview", "review")
        else:
            sim.check("use tested proposal", sim.click("adopt"), True)
            sim.gates(no=DISABLED)
            sim.view("running")
            if outcome == "expired":
                sim.finish(code="known")
                sim.view("welcome")
                sim.gates(no=("adopt", "save_result", "restore"))
                return
            sim.finish(applied=True)
            sim.view("result")
            sim.gates(yes=("restore", "save_result", "history"), no=DISABLED)
            if outcome == "monitor":
                accept_event(sim, dict(kind="error", action="monitor", error_code="temperature", applied=False))
                sim.view("welcome")
                sim.gates(no=("adopt", "save_result", "restore"))
            elif outcome == "restore":
                sim.check("release", sim.click("restore"), True)
                sim.finish()
                sim.view("welcome")
                sim.gates(no=("adopt", "save_result", "restore"))


def _encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def run_case(case):
    sim = Playback(case)
    rng = Random(case.seed ^ 0xA3E5)
    entry, outcome = rng.choice(ENTRY), rng.choice(OUTCOME)
    record = dict(id=case.identifier, case=asdict(case), entry=entry, outcome=outcome)
    try:
        _session_start(sim, entry, rng)
        values = _search(sim, rng, case.depth)
        if case.depth == "quick":
            sim.recommendation("preview", "review", values)
            values = _search(sim, rng, "standard")
        _finish_search(sim, rng, outcome, values)
        sim.closing = True
        sim.gates(no=DISABLED+("history", "save_result", "restore", "startup_off", "reset"))
        sim.check("no abort after close", request_stop(sim), False)
        sim.check("idle on close", sim.busy, False)
    except Exception as exc:
        record["failure"] = f"{type(exc).__name__}: {exc}"
        record["last_checks"] = sim.evidence[-3:]
    record.update(checks=sim.checks, steps=sim.steps, requests=sim.controller.sent, stops=sim.controller.stops,
                  responses=sim.responses, evidence_sha256=sha256(_encoded(sim.evidence)).hexdigest())
    return record


def partition_ids(partition, start=None, count=None):
    group = {"development": DEVELOPMENT, "holdout": HOLDOUT}[partition]
    start = group.start if start is None else start
    stop = group.stop if count is None else start+count
    if start not in group or not start < stop <= group.stop:
        raise ValueError("Selected IDs must stay within one partition")
    return range(start, stop)


def replay(ids, seed, output):
    counters = {k: Counter() for k in ("entry", "outcome", "generation", "mode", "depth", "goal", "controls")}
    digest, fingerprints, failures = sha256(), set(), []
    checks = actions = 0
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.with_suffix(".jsonl").open("wb") as stream:
        for i in ids:
            record = run_case(scenario(i, seed))
            line = _encoded(record)+b"\n"
            stream.write(line)
            digest.update(line)
            fingerprints.add(sha256(_encoded([record[k] for k in ("steps", "requests", "responses", "stops")])).digest())
            checks += record["checks"]
            actions += len(record["requests"])
            if "failure" in record:
                failures.append((record["id"], record["failure"]))
            for key, counts in counters.items():
                value = record[key] if key in record else record["case"][key]
                counts["+".join(value) or "none" if key=="controls" else str(value)] += 1
    summary = dict(schema="sweetspot/ui-simulation/1", seed=seed, first=ids[0], last=ids[-1], scenarios=len(ids),
                   passed=len(ids)-len(failures), failures=failures, checks=checks, commands=actions,
                   distinct_event_traces=len(fingerprints), coverage=counters, jsonl_sha256=digest.hexdigest())
    output.with_suffix(".json").write_text(json.dumps(summary, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partition", choices=("development", "holdout"), required=True)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--start", type=int)
    parser.add_argument("--count", type=int)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    ids = partition_ids(args.partition, args.start, args.count)
    output = args.output or Path("build/qa43") / ("users-"+args.partition+
            (f"-{ids[0]}-{ids[-1]}-{args.seed}" if args.start or args.count or args.seed!=SEED else ""))
    summary = replay(ids, args.seed, output)
    print(summary["passed"], "/", summary["scenarios"], "passed,", summary["checks"], "checks.")
    return int(bool(summary["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())

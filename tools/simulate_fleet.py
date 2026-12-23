"""Exercise production Search against deterministic software cards. Emit JSON only."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backends.scenarios import FAULTS, SEED, ScenarioBackend, generate
from engine.controller import Controller
from engine.evidence import unsteady
from engine.options import Options
from engine.search import MissingPower, Search, Unstable
from engine.session import Cancelled, Session
from startup import Manager

# Independent acceptance contract. Accidentally deleting a production stage or
# lowering a target must not weaken the oracle in the same change.
VALIDATION = (("suite", 120), ("aicycle", 60), ("vram", 60), ("vram", 60), ("varload", 25),
              ("gfxburst", 20), ("idlejump", 20), ("boost", 20))
FLOORS = {"balanced": .97, "quiet": .95, "performance": .99}


def require(condition, message):
    # The runner must enforce its checks even under python -O.
    if not condition:
        raise AssertionError(message)


def options_for(index):
    # Cross all three RDNA generations with all nine goal/reserve pairs.
    return Options(goal=("balanced", "quiet", "performance")[index // 3 % 3],
                   safety=("standard", "stable", "aggressive")[index // 9 % 3], clock=True)


def _ignore(*args, **kwargs):
    pass


def _validated(options, tail):
    def duration(seconds):
        base = seconds * 3 // 2 if options.safety == "stable" else seconds
        return (base * options.duration_pct + 99) // 100

    required = [(stage, duration(seconds)) for stage, seconds in VALIDATION]
    return any(tail[-(len(required) + n):] == required + [("alu", 8)] * n for n in (3, 6))


def _check_choice(card, settings, before, baseline, options, tail):
    """Check a recommendation against sustained ground truth, without sensor noise."""
    after = card.load(settings, sustained=True)
    faults, notes = [], []
    if after.margin < 0:
        faults.append("unstable")
    if baseline.ratio - after.ratio > .06:
        faults.append("stretch")
    if after.vram_gbps < .99 * baseline.vram_gbps:
        faults.append("vram_loss")
    if not _validated(options, tail):
        faults.append("validation_incomplete")
    # Keep these discrepancies visible even if the noisy measurements were valid.
    floor_delta = after.gops / max(baseline.gops, before.gops) - FLOORS[options.goal]
    if floor_delta < 0:
        notes.append("below_true_floor")
    ratio = after.gops / before.gops
    if options.goal != "performance":
        ratio = ratio ** (2 if options.goal == "balanced" else 1) * before.power_w / after.power_w
    score_gain = ratio - 1
    if score_gain <= 0:
        notes.append("no_true_gain")
    metrics = {"floor_margin_pp": round(100 * floor_delta, 5),
               "speed_pct": round(100 * (after.gops / before.gops - 1), 4),
               "power_pct": round(100 * (after.power_w / before.power_w - 1), 4),
               "score_pct": round(100 * score_gain, 4)}
    return faults, notes, metrics


def trial(card, options=None):
    """One inexpensive, disk-free Search. No mock result is substituted for Search.run()."""
    options = options or options_for(card.index)
    hw = ScenarioBackend(card)
    device = hw.describe()
    snapshot = hw.snapshot()
    toggles = {"uv": options.voltage, "clock": options.clock, "vram": options.memory, "power": options.power}
    selected = {k for k in device.controls if toggles[k]}
    initial = {k: lim.current for k, lim in device.controls.items()}
    reference = {k: lim.default if k in selected and lim.default is not None else lim.current
                 for k, lim in device.controls.items()}
    before = card.load(initial, sustained=True)
    baseline = card.load(reference, sustained=True)
    passed, rejected = [], set()
    row = dict(index=card.index, kind=card.kind, generation=device.generation,
               goal=options.goal, safety=options.safety, faults=[], notes=[])

    def state(values):
        return tuple(values[key] for key in device.controls)

    def apply(values):
        hw.apply(values)
        passed.clear()
        require(state(hw.values) not in rejected, "A rejected operating point was written twice")
        for key, limit in device.controls.items():
            value = hw.values[key]
            require(type(value) is int and limit.low <= value <= limit.high and not (value - limit.low) % limit.step,
                    f"{key} outside driver grid")
            if key not in selected:
                require(value == initial[key], f"{key} changed despite deselection")
            if key in (options.bounds or {}):
                low, high = options.bounds[key]
                require(low <= value <= high, f"{key} outside user bounds")

    def test(name, seconds):
        data = hw.probe(name, seconds, _ignore)
        if data["errors"]:
            passed.clear()
        else:
            passed.append((name, seconds))
        return data

    search = Search(device, apply, test, _ignore, options, reject=lambda values, cause: rejected.add(state(values)))
    try:
        try:
            choice = search.run()
        except Unstable:
            row["verdict"] = "unstable"
        except RuntimeError as exc:
            row.update(verdict="aborted", reason=str(exc))
            limits = (options.bounds or {}).get("power")
            outside = limits and not limits[0] <= initial["power"] <= limits[1]
            if not (isinstance(exc, MissingPower) and card.kind == "no_watts" and options.goal != "performance"
                    and (selected == {"power"} or outside)):
                row["faults"].append("unexpected_abort")
        else:
            device.validate(choice)
            settings = {**initial, **choice}
            verdict = search.analysis["verdict"]
            require(verdict in ("improve", "keep", "uncertain"), "Unknown recommendation")
            row.update(verdict=verdict, values=choice)
            if verdict == "improve":
                require(state(hw.values) == state(settings), "Returned settings differ from validated state")
                # Settings beyond this run's own limits are no benchmark. The reference takes their place.
                start = baseline if "start_margin" in search.analysis["warnings"] else before
                faults, notes, metrics = _check_choice(card, settings, start, baseline, options, passed)
                old, new = search.comparison["before"], search.comparison["after"]
                if new["gops"] < old["gops"] * FLOORS[options.goal]:
                    faults.append("below_measured_floor")
                if options.goal != "performance" and (card.kind == "no_watts" or not all(p.get("power_w") for p in (old, new))):
                    faults.append("missing_watts")
                if unsteady(search.analysis) or settings == initial:
                    faults.append("unsupported_gain")
                row.update(faults=faults, notes=notes, **metrics)
        analysis = search.analysis
        row.update(probes=hw.probes, writes=hw.writes, seconds=hw.seconds, events=dict(hw.events),
                   retries=analysis.get("retries", 0), outliers=analysis.get("outliers", 0),
                   stretch=bool(analysis.get("stretch")))
    finally:
        hw.restore(snapshot)
        require(hw.snapshot() == snapshot, "Card state changed after trial")
        hw.close()
    return row


def campaign(count=4096, seed=SEED, start=0):
    """Stream results, bound report size, and retain indices for exact single-card replay."""
    if type(start) is not int or type(count) is not int or count < 1 or start < 0 or start + count > 2**32:
        raise ValueError("Invalid card range")
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("Seed must be an unsigned 32-bit integer")
    summary, events, failures, warnings = Counter(), Counter(), Counter(), Counter()
    by_generation, by_kind, by_goal, by_safety = (defaultdict(Counter) for _ in range(4))
    examples = defaultdict(list)
    worst = {}
    digest = hashlib.sha256()
    for index in range(start, start + count):
        card = generate(index, seed)
        try:
            row = trial(card)
        except Exception as exc:
            # Unknown exceptions are campaign failures, never counted as safe aborts.
            row = dict(index=index, kind=card.kind, generation=card.device.generation,
                       goal=options_for(index).goal, safety=options_for(index).safety,
                       verdict="exception", reason=f"{type(exc).__name__}: {exc}",
                       faults=["exception"], notes=[])
        digest.update((json.dumps(row, sort_keys=True, allow_nan=False) + "\n").encode())
        verdict = row["verdict"]
        for bucket in (summary, by_generation[str(row["generation"])], by_kind[row["kind"]], by_goal[row["goal"]], by_safety[row["safety"]]):
            bucket[verdict] += 1
        for metric in ("floor_margin_pp", "score_pct"):
            if metric in row and (metric not in worst or row[metric] < worst[metric]["value"]):
                worst[metric] = dict(index=index, value=row[metric])
        for key in ("probes", "writes", "seconds", "retries", "outliers", "stretch"):
            summary[key] += row.get(key, 0)
        events.update(row.get("events", {}).keys())
        failures.update(row["faults"])
        warnings.update(row["notes"])
        for key in [*row["faults"], *row["notes"], verdict]:
            if len(examples[key]) < 4:
                examples[key].append(index)
        if "reason" in row and len(examples["reasons"]) < 8:
            examples["reasons"].append([index, row["reason"]])
    report = dict(schema="sweetspot/fleet/1", seed=seed, start=start, count=count, digest=digest.hexdigest(),
                  totals=dict(summary), by_generation=dict(by_generation), by_kind=dict(by_kind), by_goal=dict(by_goal),
                  by_safety=dict(by_safety), minimum_among_recommendations=worst,
                  cards_with_events=dict(events), violations=dict(failures), diagnostics=dict(warnings), examples=dict(examples))
    if count == 1:
        report["card"] = row
    return report


def _fixture(index, seed):
    card = replace(generate(index, seed, kind="strong"), noise=.0001)
    hw = ScenarioBackend(card)
    hw.reset()
    return hw


def _session(hw, directory):
    return Session(hw, directory, _ignore, Event(), simulated=True)


def _fault_case(hw, directory, fault):
    hw.apply({"uv": -10})
    original = hw.snapshot()
    hw.arm(fault)
    with closing(_session(hw, directory)) as session:
        try:
            session.execute("check", {"uv": -30})
        except RuntimeError:
            require(hw.tripped, "Failure was unrelated to the injected fault")
        else:
            raise AssertionError("Injected fault was accepted")
        require(not session.active and session.receipt is None, "A failed test was authorized")
        if fault == "restore_reset":
            require(session.journal.path.exists(), "Missing recovery evidence after double failure")
            hw.fault = None
            try:
                session.recover()
            except RuntimeError:
                pass
            else:
                raise AssertionError("Automatic replay after a failed recovery")
            session.reset()
            require(hw.values == hw.factory, "Explicit reset did not restore factory state")
        elif fault in ("restore", "restore_drift"):
            require(hw.values == hw.factory, "Failed restore did not reach factory fallback")
        else:
            require(hw.snapshot() == original and session.restored, "Failure did not preserve the initial tuning")
        require(not session.journal.path.exists(), "Pending transaction after successful rollback")


def _driver_and_interruption(hw, directory):
    device = hw.describe()
    original = hw.snapshot()
    manager = Manager(directory, simulated=True)
    manager.enable(device, {"uv": -30}, {"driver": 2, "vendor": 4098, "device_id": 123, "pci_bus": device.bus})
    old = _session(hw, directory)
    try:
        old.execute("login", manager.begin(device), verify_login=manager.verify)
        require(old.active and hw.stages["suite"] > 0, "Driver change skipped the long validation")
        manager.verified(device, old.vulkan)
    finally:
        # Simulate the OS releasing the journal lock after a killed worker:
        # no Session.close, no Manager.finish, and the same virtual device survives.
        old.journal.close()
    fresh = Manager(directory, simulated=True)
    require(fresh.status(device)["phase"] == "interrupted", "Unexpected login retry")
    with closing(_session(hw, directory)) as new:
        require(new.recover() and hw.snapshot() == original, "Interrupted transaction was not recovered")
        require(not new.recover(), "Duplicate journal replay")
    require(not fresh.status(device)["enabled"], "Recovery silently rearmed login")


def _cancel(hw, directory):
    original = hw.snapshot()
    with closing(_session(hw, directory)) as session:
        probe = hw.probe

        def cancel_on_suite(stage, seconds, watch):
            if stage == "suite":
                session.stop.set()
            return probe(stage, seconds, watch)

        hw.probe = cancel_on_suite
        try:
            session.execute("apply", {"uv": -30})
        except Cancelled:
            require(hw.stages["suite"] == 1 and hw.restores == 1, "Cancellation did not interrupt a tuned device")
        else:
            raise AssertionError("Cancellation ignored")
        require(hw.snapshot() == original and not session.journal.path.exists(), "Cancellation lost the original state")
        require(not session.active and session.receipt is None, "Cancelled profile was authorized")


def _history(hw, directory):
    with closing(_session(hw, directory)) as first:
        first.execute("single", single=("alu", 10))
        require(hw.writes == 0 and not first.journal.path.exists(), "A single measurement changed the card")
        complete = {key: limit.current for key, limit in hw.device.controls.items()}
        first.archive.reject({**complete, "uv": -30}, "compute")
    with closing(_session(hw, directory)) as second:
        try:
            second.execute("apply", {"uv": -30})
        except Unstable as exc:
            require(exc.cause == "known" and hw.writes == 0, "Known bad settings reached the driver")
        else:
            raise AssertionError("Lost a rejection across worker restarts")


def _uncertain(hw, directory):
    hw.card = replace(hw.card, kind="no_watts")
    with closing(_session(hw, directory)) as session:
        initial = hw.snapshot()
        session.execute("search", options=Options(memory=False, power=False, clock=False))
        require(session.analysis["verdict"] == "uncertain" and session.receipt is None, "Missing power authorized adoption")
        count = hw.writes
        try:
            session.execute("adopt")
        except RuntimeError:
            require(hw.writes == count and hw.snapshot() == initial, "Unverified adoption reached the driver")
        else:
            raise AssertionError("An uncertain result was adopted")


def _controller(hw, directory):
    def wait_idle():
        events = []
        while True:
            event = controller.events.get(timeout=10)
            events.append(event)
            if event["kind"] == "busy" and not event["active"]:
                return events

    original = hw.snapshot()
    controller = Controller(hw.device.uid, mock=hw.device.generation, factory=lambda *_: hw)
    try:
        wait_idle()
        hw.arm("hang")
        require(controller.submit("check", values={"uv": -30}), "Controller rejected check")
        events = wait_idle()
        require(hw.tripped and any(e["kind"] == "error" for e in events), "Worker swallowed a hang")
        require(hw.snapshot() == original, "Worker failed to restore after a hang")
        hw.fault = None
        require(controller.submit("apply", values={"uv": -30}), "Worker unavailable after error")
        require(any(e["kind"] == "result" and e["applied"] for e in wait_idle()), "Worker did not recover")
    finally:
        controller.close(disconnected=True)
        controller.thread.join(10)
    require(not controller.thread.is_alive() and hw.snapshot() == original, "Disconnect left an active profile")


def transactions(seed=SEED):
    """Run the slower journal, worker and startup paths only on dedicated fault cases."""
    results = {}
    checks = {"driver_change_and_crash": _driver_and_interruption, "worker_disconnect": _controller,
              "cancel_under_load": _cancel, "history_replay": _history, "uncertain_adoption": _uncertain}
    for index, fault in enumerate((*FAULTS, *checks)):
        hw = _fixture(index, seed)
        try:
            with TemporaryDirectory(prefix="sweetspot-fleet-") as directory:
                if fault in checks:
                    checks[fault](hw, directory)
                else:
                    _fault_case(hw, directory, fault)
        except Exception as exc:
            results[fault] = f"{type(exc).__name__}: {exc}"
        else:
            results[fault] = "ok"
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description="GPU-Suche mit simulierten Karten prüfen. / " + __doc__)
    parser.add_argument("--count", type=int, default=4096, help="Anzahl Karten / card count")
    parser.add_argument("--start", type=int, default=0, help="Startindex / first index (--count 1 für Einzelfall / replay one card)")
    parser.add_argument("--seed", type=int, default=SEED, help="Startwert / random seed")
    parser.add_argument("--search-only", action="store_true", help="Nur Suchlauf / skip journal and worker checks")
    parser.add_argument("--strict-goals", action="store_true", help="Modellziel verfehlt als Fehler werten / fail on true target misses")
    args = parser.parse_args(argv)
    try:
        report = campaign(args.count, args.seed, args.start)
    except ValueError as exc:
        parser.error(str(exc))
    checks = {} if args.search_only else transactions(args.seed)
    report["transactions"] = checks
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return int(bool(report["violations"] or (args.strict_goals and report["diagnostics"])) or any(value != "ok" for value in checks.values()))


if __name__ == "__main__":
    raise SystemExit(main())

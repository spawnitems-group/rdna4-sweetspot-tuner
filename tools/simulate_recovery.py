"""Deterministic, offline recovery exercises. Never connect to a system backend.

An exercise is one independent device/incident, not an individual assertion or
retry. Development and final evaluation use disjoint case IDs. With no
arguments only the plan is printed. Run the full development campaign with
--blocks 360 --jobs 4. The separate --holdout --jobs 4 option runs only the
reserved cases. All modes write one JSON object to stdout.
"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
from queue import Queue
from random import Random
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock
from types import SimpleNamespace
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backends.mock import Backend
from engine.controller import Controller
from engine.session import Cancelled
from profiles import atomic, profile_data, read
from startup import Manager


SEED = 43002026
DEVELOPMENT = 18_000
RESERVED = 2_000
# Each family occupies exactly one row in every 50-case block. Keep order
# stable: the block number and family jointly identify a reproducible case.
FAMILIES = {
    "loss": (
        "before_snapshot", "after_snapshot", "before_begin", "after_begin",
        "before_write", "during_write", "after_write", "during_probe",
        "after_validation", "active", "before_mark", "after_mark",
        "during_restore", "after_restore", "before_clear", "after_clear",
    ),
    "watch": (
        "tdr", "hang", "hotspot", "memory_hot", "hotspot_missing",
        "memory_missing", "ecc", "sensor_exception", "readback", "cancel",
    ),
    "recovery": (
        "partial_write", "restore_failure", "readback_mismatch", "reset_failure",
        "disk_full_begin", "disk_full_mark", "disk_full_report", "clear_failure",
    ),
    "data": (
        "journal_truncated", "journal_changed", "journal_wrong_gpu", "journal_restoring",
        "profile_invalid", "profile_duplicate", "bounds_changed", "twin_gpu",
    ),
    "login": (
        "driver_changed", "program_moved", "login_interrupted", "login_corrupt",
        "owner_corrupt", "login_twin", "login_failed", "login_disconnect",
    ),
}
FAULTS = tuple(name for group in FAMILIES.values() for name in group)


@dataclass(frozen=True)
class Case:
    index: int
    fault: str
    generation: int
    bus: int
    before_uv: int
    before_vram: int
    requested_uv: int
    requested_vram: int
    power: int
    fan: int
    tick: int

    def backend(self):
        hw = FakeCard(self.generation)
        hw.device = replace(hw.device, uid=f"mock-{self.generation}-{self.bus}", bus=self.bus)
        hw.values["uv"] = self.before_uv
        hw.values["vram"] += self.before_vram
        hw.values["power"] = self.power
        hw.values["fan"][0][1] = self.fan
        hw.tick = self.tick
        hw.describe().validate(hw.values)
        return hw

    def target(self, hw):
        return {"uv": self.requested_uv, "vram": hw.factory["vram"] + self.requested_vram}


class FakeCard(Backend):
    """Track actual driver calls including unsuccessful and no-op writes."""
    def __init__(self, generation):
        self.calls = Counter()
        self.loads = []
        super().__init__(generation)
        self.calls.clear()

    def apply(self, values):
        self.calls["writes"] += 1
        super().apply(values)

    def restore(self, snapshot):
        self.calls["restores"] += 1
        super().restore(snapshot)

    def reset(self):
        self.calls["resets"] += 1
        super().reset()

    def probe(self, stage, seconds, watch):
        self.calls["probes"] += 1
        self.loads.append((stage, seconds))
        return super().probe(stage, seconds, watch)


def case(index):
    """Only development indices can be selected individually."""
    if type(index) is not int or not 0 <= index < DEVELOPMENT:
        raise ValueError("Outside the development partition")
    return _scenario(index)


def _scenario(index):
    """Derive effective settings, not just distinct seeds or synthetic serials."""
    block, lane = divmod(index, len(FAULTS))
    rng = Random(SEED + index)
    # Across 360 blocks per fault, 3 generations x 15 offsets x 8 VRAM
    # steps are distinct even before introducing the other perturbations.
    return Case(index, FAULTS[lane], 2 + block % 3, 1 + rng.randrange(240),
                -1 - block // 3 % 15, 2 * (1 + block // 45), -rng.randint(23, 55),
                2 * rng.randint(12, 57), rng.randint(-7, 5), rng.randint(10, 28), rng.randrange(100))


class IsolatedController(Controller):
    """Synchronous command dispatch with production Controller.command and Session.

    No worker thread, login registration, desktop, network, or platform fallback.
    State and advisory journal locks are confined to the exercise's temporary tree.
    """
    def __init__(self, folder, backend):
        if not isinstance(backend, Backend):
            raise TypeError("Only a simulated backend is permitted")
        self.folder = folder
        self.gpu, self.mock = backend.device.uid, backend.device.generation
        self.factory = lambda gpu, mock: backend
        self.cancel = Event()
        self.events = Queue()
        self.session = None
        self.manager = Manager(folder, simulated=True)
        self.login = self.resume = self.armed = self.closing = self.disconnected = False
        self.signout, self.signout_until = Event(), 0
        self.command("refresh", {}, folder)

    def dispatch(self, action, **args):
        return self.command(action, args, self.folder)

    def abandon(self):
        # A simulated process death must never call Session.close(), which
        # would roll back the very state the next process needs to observe.
        self.session.journal.close()


def smoke(scenario):
    """Exercise one real journal cycle and measure the observable restart state."""
    hw = scenario.backend()
    before = hw.snapshot()
    with TemporaryDirectory(prefix="sweetspot-recovery-") as folder:
        first = IsolatedController(folder, hw)
        try:
            first.session.journal.begin(first.session.device, before)
            hw.apply(scenario.target(hw))
        finally:
            first.abandon()
        second = IsolatedController(folder, hw)
        try:
            pending = second.session.journal.path.exists()
            second.dispatch("restore")
            return pending and hw.snapshot() == before and not second.session.journal.path.exists()
        finally:
            second.session.close()


def expect_block(controller, action, **args):
    try:
        controller.dispatch(action, **args)
    except (RuntimeError, ValueError):
        return
    raise AssertionError(f"Unexpected acceptance of {action}")


class _PowerCut(BaseException):
    """Stop only a simulated process. Do not execute its normal rollback."""


_CLEAN = {"before_snapshot", "after_snapshot", "before_begin", "after_clear"}
_LATCHED = {"after_mark", "during_restore", "after_restore", "before_clear"}
_CHANGED = {"during_write", "after_write", "during_probe", "after_validation",
            "active", "before_mark", "after_mark", "during_restore"}
_LOADS = ("suite", "vram", "varload", "gfxburst", "idlejump", "boost")


def _interrupt(scenario, controller, hw):
    """Run up to one real call boundary. Do not manufacture a journal state."""
    fault, target = scenario.fault, scenario.target(hw)
    session = controller.session
    journal = session.journal
    with ExitStack() as stack:
        def intercept(obj, method, callback):
            stack.enter_context(patch.object(obj, method, callback))

        def cut():
            # BaseException bypasses ordinary error handlers, but Python still
            # runs finally blocks. Suppress only the dead process's rollback.
            intercept(session, "rollback", lambda **_: False)
            raise _PowerCut

        def around(obj, method, before):
            original = getattr(obj, method)

            def intercepted(*args, **kwargs):
                if before:
                    cut()
                original(*args, **kwargs)
                cut()

            intercept(obj, method, intercepted)

        if fault.endswith("_snapshot"):
            around(hw, "snapshot", fault == "before_snapshot")
        elif fault.endswith("_begin"):
            around(journal, "begin", fault == "before_begin")
        elif fault == "during_write":
            apply = hw.apply

            def partial(values):
                changes = [k for k in values if hw.values[k] != values[k]]
                if len(changes) < 2:
                    raise AssertionError("A partial write needs two different settings")
                key = changes[scenario.tick % len(changes)]
                apply({key: values[key]})
                cut()

            intercept(hw, "apply", partial)
        elif fault.endswith("_write"):
            around(hw, "apply", fault == "before_write")
        elif fault == "during_probe":
            probe = hw.probe

            def load(stage, seconds, watch):
                if stage == _LOADS[scenario.tick % len(_LOADS)] and hw.values["uv"] == target["uv"]:
                    return probe(stage, seconds, cut)
                return probe(stage, seconds, watch)

            intercept(hw, "probe", load)
        elif fault == "after_validation":
            progress = session.progress

            def final(stage, fraction, message):
                if session.active and fraction == 1:
                    cut()
                progress(stage, fraction, message)

            intercept(session, "progress", final)
        elif fault.endswith("_mark"):
            around(journal, "mark_restoring", fault == "before_mark")
        elif fault == "during_restore":
            def interrupted_restore(snapshot):
                # Restore just one of the two modified controls.
                key = ("uv", "vram")[scenario.tick % 2]
                hw.calls["restores"] += 1
                hw.values[key] = snapshot["values"][key]
                cut()

            intercept(hw, "restore", interrupted_restore)
        elif fault == "after_restore":
            around(hw, "restore", False)
        elif fault.endswith("_clear"):
            around(journal, "clear", fault == "before_clear")

        try:
            controller.dispatch("apply", values=target)
            if not session.active:
                raise AssertionError("Target was not active")
            if fault == "active":
                controller.idle(force=True)
                cut()
            controller.dispatch("restore")
        except _PowerCut:
            return
        raise AssertionError("Requested interruption was never reached")


def process_loss(scenario, folder):
    """Verify independent process and power-loss models at 16 transaction stages."""
    fault = scenario.fault
    if fault not in FAMILIES["loss"]:
        raise ValueError("Wrong fault family")
    hw = scenario.backend()
    before = hw.snapshot()
    controller = IsolatedController(folder, hw)
    try:
        _interrupt(scenario, controller, hw)
        pending = controller.session.journal.path
        if pending.exists() != (fault not in _CLEAN):
            raise AssertionError("Unexpected pending state at interruption")
        if pending.exists() and read(pending)["phase"] != ("restoring" if fault in _LATCHED else "active"):
            raise AssertionError("Unexpected journal phase")
        if (hw.snapshot() != before) != (fault in _CHANGED):
            raise AssertionError("Wrong device state at interruption")
    finally:
        controller.abandon()

    # A power cycle loses volatile driver settings. A process loss keeps them.
    # Neither model promises a real filesystem will survive an outage.
    power_loss = scenario.index // len(FAULTS) % 2 == 1
    if power_loss:
        hw.values = deepcopy(hw.factory)
    at_restart = hw.snapshot()
    hw.calls.clear()
    fresh = IsolatedController(folder, hw)
    try:
        s = fresh.session
        notices = [event for event in fresh.events.queue if event.get("action") == "recovery"]
        if bool(notices) != (fault not in _CLEAN) or any(
                item["kind"] != "error" or not item.get("pending") for item in notices):
            raise AssertionError("Restart did not correctly report the recovery state")
        if hw.calls or s.active or s.restored or hw.snapshot() != at_restart:
            raise AssertionError("Automatic intervention after restart")
        if fault in _CLEAN:
            if pending.exists():
                raise AssertionError("Spurious pending state")
            outcome = "clean_restart"
        else:
            expect_block(fresh, "apply", values=scenario.target(hw))
            if hw.calls:
                raise AssertionError("Unexpected retry before resolving a pending recovery")
            if fault in _LATCHED:
                expect_block(fresh, "restore")
                if not pending.exists() or hw.calls or s.restored or hw.snapshot() != at_restart:
                    raise AssertionError("Repeated an interrupted rollback")
                outcome = "replay_blocked"
            else:
                fresh.dispatch("restore")
                if (pending.exists() or not s.restored or hw.snapshot() != before
                        or hw.calls != {"restores": 1}):
                    raise AssertionError("Explicit restore failed to reproduce the original state")
                outcome = "explicit_restore"
        return ("power_" if power_loss else "process_") + outcome
    finally:
        fresh.abandon()


def _worker(hw):
    worker = Controller.__new__(Controller)
    worker.gpu, worker.mock = hw.device.uid, hw.device.generation
    worker.factory = lambda gpu, mock: hw
    worker.lock, worker.cancel, worker.events = Lock(), Event(), Queue()
    worker.signout, worker.signout_until = Event(), 0
    worker.busy = worker.login = worker.resume = worker.armed = worker.closing = worker.disconnected = False
    worker.session = worker.manager = None
    return worker


def monitored_io(scenario, action):
    """Run the actual worker loop synchronously with a finite scripted queue."""
    hw = scenario.backend()
    initial = hw.snapshot()
    worker = _worker(hw)
    injected = []

    def alarm():
        injected.append(action)
        worker.session.next_check = 0
        hw.fault = "reset"

    def jobs():
        yield "refresh", {}
        yield "apply", {"values": scenario.target(hw)}
        if not worker.session.active:
            raise AssertionError("Missing monitored session")
        filename = Path(worker.folder) / "simulation.json"
        if action == "diagnose":
            def save(path, data):
                atomic(path, data)
                if path == filename:
                    alarm()

            with patch("engine.session.atomic", save):
                yield action, {"path": filename}
        elif action in ("history", "measurements"):
            archive = worker.session.archive
            records = archive.records

            def retrieve(*args, **kwargs):
                alarm()
                yield from records(*args, **kwargs)

            with patch.object(archive, "records", retrieve):
                yield action, {"path": filename}
        elif action == "disconnect":
            injected.append(action)
            worker.disconnected = True

            def no_client(*args, **kwargs):
                raise BrokenPipeError()

            worker.session.emit = no_client
        else:
            raise ValueError("Unexpected action")
        yield None

    script = jobs()
    worker.commands = SimpleNamespace(get=lambda timeout: next(script))
    try:
        worker.worker()
    finally:
        script.close()
    events = list(worker.events.queue)
    if injected != [action] or any(e.get("action") in ("worker", "close") and e["kind"] == "error" for e in events):
        raise AssertionError("Worker did not run the requested simulation")
    if action != "disconnect":
        errors = [e for e in events if e["kind"] == "error" and e["action"] == action]
        if (len(errors) != 1 or not errors[0]["restored"] or errors[0]["pending"] or errors[0]["applied"]
                or "GPU-Reset" not in errors[0]["message"]):
            raise AssertionError("The live monitor missed a reset during file access")
    if hw.calls["restores"] != 1 or hw.calls["resets"] or hw.snapshot() != initial:
        raise AssertionError("Worker did not restore the monitored profile")
    return action + "_restored"


def watch_fault(scenario, folder):
    """Require an alarm at the chosen stage and exact, verified restoration."""
    fault, tick = scenario.fault, scenario.tick
    if fault not in FAMILIES["watch"]:
        raise ValueError("Wrong fault family")
    if fault == "tdr" and tick % 5 < 3:
        return monitored_io(scenario, ("diagnose", "history", "measurements")[tick % 5])
    if fault == "sensor_exception" and tick % 5 == 0:
        return monitored_io(scenario, "disconnect")
    hw = scenario.backend()
    before = hw.snapshot()
    target = scenario.target(hw)
    controller = IsolatedController(folder, hw)
    s = controller.session
    active = fault not in ("cancel", "hang") and scenario.index // len(FAULTS) % 2 == 1
    load = _LOADS[tick % len(_LOADS)]
    triggered = []
    probe, sample = hw.probe, hw.sample

    def arm():
        triggered.append(fault)
        s.next_check = s.next_read = 0
        if fault == "tdr":
            hw.fault = "reset"
        elif fault == "readback":
            # Interference with the original cap or clock, not the requested keys.
            if tick % 2:
                hw.values["clock"] += 5
            else:
                hw.values["power"] += 1
        elif fault == "cancel":
            controller.stop()
        elif fault == "hang":
            hw.fault = "hang"

    def run(stage, seconds, watch):
        if not active and stage == load and hw.values["uv"] == target["uv"] and not triggered:
            arm()
        return probe(stage, seconds, watch)

    def read_sensor():
        data = sample()
        if triggered:
            if fault == "hotspot":
                data["hotspot_c"] = 100 + tick % 7
            elif fault == "memory_hot":
                data["memory_c"] = 96 + tick % 9
            elif fault == "hotspot_missing":
                data.pop("hotspot_c")
            elif fault == "memory_missing":
                data.pop("memory_c")
            elif fault == "ecc":
                key = "ecc_corrected" if tick % 2 else "ecc_uncorrected"
                if tick % 3:
                    data[key] += 1 + tick
                else:
                    data.pop(key)
            elif fault == "sensor_exception":
                if tick % 5 == 1:
                    raise TimeoutError("service timeout")
                if tick % 5 == 2:
                    raise ConnectionAbortedError("service terminated")
                if tick % 5 == 3:
                    data["sample_age_s"] = 3 + tick / 10
                else:
                    data["invalid_sensor"] = True
        return data

    hw.probe, hw.sample = run, read_sensor
    try:
        try:
            controller.dispatch("apply", values=target)
            if active and s.active:
                arm()
                controller.idle(force=True)
        except (RuntimeError, OSError) as exc:
            if (fault == "cancel") != isinstance(exc, Cancelled):
                raise AssertionError("Cancellation and driver error conflated") from exc
        else:
            raise AssertionError("Fault was not detected")
        if triggered != [fault] or not hw.calls["writes"]:
            raise AssertionError("Workload did not reach the selected fault")
        if (hw.calls["restores"] != 1 or hw.calls["resets"] or hw.snapshot() != before
                or s.active or not s.restored or s.journal.path.exists()):
            raise AssertionError("Watchdog failed to restore the previous settings")
        return "monitor_restored" if active else "test_restored"
    finally:
        controller.abandon()


def recovery_fault(scenario, folder):
    """Distinguish exact rollback, factory fallback and unresolved failures."""
    fault, tick = scenario.fault, scenario.tick
    if fault not in FAMILIES["recovery"]:
        raise ValueError("Wrong fault family")
    hw = scenario.backend()
    initial = hw.snapshot()
    c = IsolatedController(folder, hw)
    s = c.session
    target = scenario.target(hw)
    tripped = []

    def fail_write(values):
        diff = [k for k in values if hw.values[k] != values[k]]
        if len(diff) < 2:
            raise AssertionError("Partial write requires at least two changed keys")
        key = diff[tick % len(diff)]
        FakeCard.apply(hw, {key: values[key]})
        tripped.append(fault)
        raise ConnectionAbortedError("driver interrupted after first key")

    def restore(snapshot):
        hw.calls["restores"] += 1
        tripped.append(fault)
        if fault == "readback_mismatch":
            # A success signal from a driver that silently ignored a field.
            key = "uv" if tick % 2 else "vram"
            hw.values = deepcopy(snapshot["values"])
            hw.values[key] = target[key]
            return
        if tick % 2:
            raise TimeoutError("service timeout")
        raise ConnectionAbortedError("service terminated")

    def reset():
        hw.calls["resets"] += 1
        raise ConnectionAbortedError("service still unavailable")

    def disk_write(path, data):
        if path in (s.last_run, s.journal.path):
            tripped.append(fault)
            raise OSError(28, "disk full")
        atomic(path, data)

    def cannot_clear():
        tripped.append(fault)
        raise PermissionError("locked")

    def client(kind, **kwargs):
        if kind in ("log", "progress"):
            raise BrokenPipeError()
        c.emit(kind, **kwargs)

    def apply():
        c.dispatch("apply", values=target)

    try:
        with ExitStack() as stack:
            if fault == "disk_full_report":
                with patch("engine.session.atomic", disk_write):
                    apply()
                if not s.active or not s.journal.path.is_file() or not any(
                        event["kind"] == "log" and "Prüfbericht" in event["message"] for event in c.events.queue):
                    raise AssertionError("Lost report or active state was not disclosed")
                # Reporting failures must not stop the next live alarm.
                hw.fault = "reset"
                operation = partial(c.idle, force=True)
            elif fault == "disk_full_begin":
                stack.enter_context(patch("profiles.atomic", disk_write))
                operation = apply
            elif fault == "partial_write":
                hw.apply = fail_write
                operation = apply
            else:
                apply()
                if not s.active or not s.journal.path.is_file():
                    raise AssertionError("Recovery target was not active")
                operation = partial(c.dispatch, "restore")
                if fault == "disk_full_mark":
                    stack.enter_context(patch("profiles.atomic", disk_write))
                    if tick % 2:
                        s.emit = client
                elif fault == "clear_failure":
                    s.journal.clear = cannot_clear
                else:
                    hw.restore = restore
                    if fault == "reset_failure":
                        hw.reset = reset
            error = None
            try:
                operation()
            except (OSError, RuntimeError) as exc:
                error = exc
        if tripped != [fault] or s.active or (error is None) != (fault == "disk_full_mark"):
            raise AssertionError("Fault was missed or incorrectly acknowledged")
        if fault == "disk_full_begin":
            if s.journal.path.exists() or hw.calls or s.restored or hw.snapshot() != initial:
                raise AssertionError("Transaction started without a durable backup")
            return "begin_blocked"
        if hw.calls["restores"] != 1:
            raise AssertionError("Expected exactly one restore attempt")
        if fault in ("clear_failure", "reset_failure"):
            if read(s.journal.path)["phase"] != "restoring":
                raise AssertionError("Unresolved recovery was not latched")
            if fault == "clear_failure":
                if hw.snapshot() != initial or hw.calls["resets"]:
                    raise AssertionError("Failed cleanup changed a verified restore")
            elif hw.calls["resets"] != 1 or s.restored or hw.snapshot() == initial:
                raise AssertionError("Failed fallback incorrectly reported success")
            c.abandon()
            hw.calls.clear()
            c = IsolatedController(folder, hw)
            expect_block(c, "restore")
            expect_block(c, "apply", values=target)
            if hw.calls or not c.session.journal.path.exists():
                raise AssertionError("Restart erased or replayed a failed recovery")
            return "cleanup_blocked" if fault == "clear_failure" else "double_failure_blocked"
        if s.journal.path.exists():
            raise AssertionError("Unexpected pending transaction after verified recovery")
        if fault in ("restore_failure", "readback_mismatch"):
            if (hw.values != hw.factory or s.restored or hw.calls["resets"] != 1
                    or "Werksreset bestätigt" not in str(error)):
                raise AssertionError("Factory fallback was not accurately reported")
            return "factory_fallback"
        if hw.snapshot() != initial or not s.restored or hw.calls["resets"]:
            raise AssertionError("Incomplete restoration after interrupted transaction")
        return "exact_rollback"
    finally:
        c.abandon()


def data_fault(scenario, folder):
    """Only an explicit reset may clear an unverifiable pending transaction."""
    if scenario.fault not in FAMILIES["data"]:
        raise ValueError("Wrong fault family")
    hw = scenario.backend()
    fault, target = scenario.fault, scenario.target(hw)
    controller = IsolatedController(folder, hw)
    try:
        device = controller.session.device
        if fault.startswith("profile_"):
            path = Path(folder) / "import.json"
            doc = profile_data(device, target)
            if fault == "profile_duplicate":
                text = json.dumps(doc).replace('"uv": ' + str(target["uv"]), '"uv": -1, "uv": ' + str(target["uv"]))
                if text == json.dumps(doc):
                    raise AssertionError("Duplicate field was not injected")
                path.write_text(text, encoding="utf-8")
            else:
                doc["values"]["uv"] = (False, 1, -999, -5.5, None, "20")[scenario.tick % 6]
                atomic(path, doc)
            expect_block(controller, "import", path=path)
            outcome = "profile_blocked"
        else:
            journal = controller.session.journal
            journal.begin(device, hw.snapshot())
            hw.apply(target)
            hw.calls.clear()  # count interventions after the interruption
            if fault == "journal_restoring":
                journal.mark_restoring(device)
            controller.abandon()
            doc = read(journal.path)
            if fault == "journal_truncated":
                raw = journal.path.read_bytes()
                journal.path.write_bytes(raw[:len(raw) * scenario.tick // 100])
            elif fault == "journal_changed":
                doc["snapshot"]["values"]["uv"] -= 1  # still driver-valid
                atomic(journal.path, doc)
            elif fault == "journal_wrong_gpu":
                doc["gpu"]["uid"] += "-other"
                atomic(journal.path, doc)
            elif fault == "bounds_changed":
                old = device.controls["uv"]
                hw.device = replace(hw.device, controls={**device.controls, "uv": replace(old, low=old.low - 1)})
            elif fault == "twin_gpu":
                # Identical model and bus, distinct device ID. Simulate a misplaced file.
                hw.device = replace(hw.device, uid=device.uid + "-twin")
            controller = IsolatedController(folder, hw)
            if fault == "twin_gpu":
                controller.session.journal.path.write_bytes(journal.path.read_bytes())
            pending = controller.session.journal.path
            if not pending.is_file():
                raise AssertionError("Restart lost the pending marker")
            original = pending.read_bytes()
            expect_block(controller, "restore")
            expect_block(controller, "apply", values=target)
            if not pending.is_file() or pending.read_bytes() != original:
                raise AssertionError("Rejected transaction was consumed")
            outcome = "pending_blocked"
        if hw.calls or controller.session.active or controller.session.restored:
            raise AssertionError("Invalid input led to a hardware call or false success")
        return outcome
    finally:
        controller.abandon()


def login_fault(scenario, folder):
    """Use only the simulated Manager. No startup entry, registry or system API."""
    fault, tick = scenario.fault, scenario.tick
    if fault not in FAMILIES["login"]:
        raise ValueError("Wrong fault family")
    hw = scenario.backend()
    device = hw.describe()
    initial, target = hw.snapshot(), scenario.target(hw)
    manager = Manager(folder, simulated=True)
    driver = {"driver": 2 + tick, "vendor": 0x1002, "device_id": 123, "pci_bus": device.bus}
    extra = ("gfx", 7 + tick)
    if fault == "driver_changed":
        validation = dict(depth="extended", sequence=[list(extra)], max_watts=400, min_rate_pct=97)
        manager.enable(device, target, driver, validation=validation)
    else:
        manager.enable(device, target, None)
    if fault == "login_disconnect":
        # Exercise the actual shutdown branch with a live simulated login.
        worker = _worker(hw)
        worker.login = True
        jobs = iter((("refresh", {}), None))

        def step(timeout):
            job = next(jobs)
            if job is None:
                if not worker.armed or not worker.session.active:
                    raise AssertionError("Login never reached the active state")
                worker.disconnected = True
            return job

        worker.commands = SimpleNamespace(get=step)
        temp = SimpleNamespace(name=folder, cleanup=lambda: None)
        with patch("engine.controller.TemporaryDirectory", return_value=temp):
            worker.worker()
        if (not worker.disconnected or manager.status(device)["phase"] != "paused"
                or hw.calls["restores"] != 1 or hw.calls["resets"] or hw.snapshot() != initial
                or worker.session.journal.path.exists()):
            raise AssertionError("Login remained armed after client disconnect")
        return "login_disconnect_paused"
    if fault == "login_corrupt":
        if tick % 2:
            data = read(manager.path)
            data["data"]["values"]["uv"] += 1
            atomic(manager.path, data)
        else:
            manager.path.write_bytes(manager.path.read_bytes()[:tick+1])
    if fault == "login_interrupted":
        manager.begin(device)
    if fault == "owner_corrupt":
        if tick % 2:
            # A different simulated user has a profile copy but no local consent.
            folder = Path(folder) / "other-user"
            other = Manager(folder, simulated=True)
            atomic(other.path, read(manager.path))
        else:
            owner = read(manager.owner)
            owner["profile"] = "missing"
            atomic(manager.owner, owner)
    if fault == "login_twin":
        hw.device = replace(hw.device, uid=device.uid + "-twin", bus=device.bus + tick % 2)
    if fault == "login_failed":
        hw.fault = "hang" if tick % 2 else "write"
    c = IsolatedController(folder, hw)
    try:
        if fault == "program_moved":
            c.manager._command = lambda dev: "simulation/moved/" + dev.uid
        if fault == "driver_changed":
            c.dispatch("login")
            state = c.manager.status(device)
            if (not c.session.active or state["phase"] != "running" or ("suite", 180) not in hw.loads
                    or extra not in hw.loads or hw.loads.index(extra) > hw.loads.index(("suite", 180))
                    or c.session.options.max_watts != 400 or c.session.options.min_rate_pct != 97
                    or read(manager.path)["data"]["driver"]["driver"] != 1
                    or any(hw.values[key] != value for key, value in target.items())):
                raise AssertionError("Changed driver did not receive complete revalidation")
            c.dispatch("restore")
            if hw.snapshot() != initial or manager.status(device)["phase"] != "ready":
                raise AssertionError("Validated login did not close cleanly")
            return "driver_revalidated"
        expect_block(c, "login")
        status = c.manager.status(c.session.device)
        if status["enabled"] or c.session.active or c.session.journal.path.exists():
            raise AssertionError("Unsafe startup remained enabled")
        if fault == "login_failed":
            if (hw.calls["restores"] != 1 or not hw.calls["writes"] or hw.calls["resets"]
                    or status["phase"] != "paused" or hw.snapshot() != initial):
                raise AssertionError("Failed startup was not rolled back and paused")
            hw.calls.clear()
            expect_block(c, "login")
            outcome = "login_failed_paused"
        else:
            phase = "interrupted" if fault == "login_interrupted" else "blocked"
            if status["phase"] != phase:
                raise AssertionError("Invalid login had an incorrect status")
            outcome = "user_blocked" if fault == "owner_corrupt" and tick % 2 else "login_blocked"
        if hw.calls:
            raise AssertionError("Unapproved startup performed driver actions")
        return outcome
    finally:
        c.abandon()


RUNNERS = {"loss": process_loss, "watch": watch_fault, "recovery": recovery_fault,
           "data": data_fault, "login": login_fault}


def exercise(index):
    return _exercise(case(index))


def _exercise(scenario):
    index = scenario.index
    group = next(group for group, faults in FAMILIES.items() if scenario.fault in faults)
    try:
        with TemporaryDirectory(prefix="sweetspot-recovery-") as folder:
            return RUNNERS[group](scenario, folder), None
    except Exception as exc:
        # Never put raw operating-system messages or local paths into reports.
        reason = str(exc) if isinstance(exc, AssertionError) else type(exc).__name__
        return "failed", {"index": index, "fault": scenario.fault, "reason": reason}


def campaign(blocks, jobs=1):
    if type(blocks) is not int or not 1 <= blocks <= DEVELOPMENT // len(FAULTS):
        raise ValueError("Outside the development partition")
    return _campaign(range(blocks * len(FAULTS)), case, jobs)


def holdout(jobs=1):
    """Complete reserved partition only. No individual replay or auto-retry."""
    return _campaign(range(DEVELOPMENT, DEVELOPMENT + RESERVED), _scenario, jobs)


def _campaign(cases, generate, jobs):
    if type(jobs) is not int or not 1 <= jobs <= 8:
        raise ValueError("Use one to eight workers")
    blocks = len(cases) // len(FAULTS)
    scenarios = [generate(index) for index in cases]
    with ExitStack() as stack:
        if jobs > 1:
            pool = stack.enter_context(ProcessPoolExecutor(max_workers=jobs))
            results = pool.map(_exercise, scenarios, chunksize=10)
        else:
            results = map(_exercise, scenarios)
        outcomes, counts, generations = Counter(), Counter(), Counter()
        failures = []
        checksum = sha256()
        for scenario, (outcome, error) in zip(scenarios, results, strict=True):
            index = scenario.index
            counts[scenario.fault] += 1
            generations[scenario.generation] += 1
            outcomes[outcome] += 1
            if error:
                failures.append(error)
            checksum.update(f"{index} {scenario.fault} {outcome}\n".encode("ascii"))
    if sum(counts.values()) != len(cases) or set(counts) != set(FAULTS) or set(counts.values()) != {blocks}:
        raise AssertionError("Incomplete simulation coverage")
    return {"schema": "sweetspot/recovery-results/1", "seed": SEED, "executed": len(cases),
            "first": cases.start, "last": cases.stop - 1, "counts": dict(counts),
            "generations": dict(generations), "outcomes": dict(outcomes), "failures": failures,
            "outcome_sha256": checksum.hexdigest(), "simulated": True}


def plan():
    counts = Counter(case(i).fault for i in range(DEVELOPMENT))
    if len(FAULTS) != len(set(FAULTS)) or set(counts.values()) != {360}:
        raise AssertionError("Unequal coverage or duplicate fault name")
    return {"schema": "sweetspot/recovery-plan/1", "seed": SEED,
            "development": DEVELOPMENT, "reserved": RESERVED,
            "executed": 0, "counts": dict(counts), "groups": FAMILIES}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--blocks", type=int, help="Number of development blocks of 50 cases each")
    mode.add_argument("--holdout", action="store_true", help="Run the separate reserve of 2,000 cases")
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args(argv)
    if args.holdout:
        report = holdout(args.jobs)
    else:
        report = plan() if args.blocks is None else campaign(args.blocks, args.jobs)
    print(json.dumps(report, sort_keys=True, indent=2))
    return 1 if report.get("failures") else 0


if __name__ == "__main__":
    sys.exit(main())


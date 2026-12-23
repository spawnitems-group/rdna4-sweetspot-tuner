"""Offline assurance for search, supervision, recommendations and durable evidence."""
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from backends.mock import Backend
from engine.controller import Controller
from engine.evidence import aggregate, stretched
from engine.options import Options
from engine.search import HARDEN, Unstable
from engine.session import Session, SINGLE_STAGES
from profiles import read


class Evidence(unittest.TestCase):
    def test_outlier_excludes_the_whole_correlated_sample(self):
        rows = iter([dict(gops=g, power_w=p) for g, p in ((2000, 20), (100, 50), (100, 50), (101, 51), (100, 50))])
        stats = dict(repeats=0, outliers=0, noisy=False)
        answer, _ = aggregate(lambda: next(rows), ("gops", "power_w"), stats)
        self.assertEqual(answer, dict(gops=100, power_w=50))
        self.assertEqual(stats, dict(repeats=3, outliers=1, noisy=False))

    def test_no_clear_majority_is_noisy(self):
        rows = iter([dict(gops=g) for g in (500, 300, 400, 200, 100)])
        stats = dict(repeats=0, outliers=0, noisy=False)
        aggregate(lambda: next(rows), ("gops",), stats)
        self.assertTrue(stats["noisy"])

    def test_effective_clock_is_optional(self):
        base = dict(gpu_mhz=2000, effective_mhz=1980)
        self.assertFalse(stretched(base, dict(gpu_mhz=2500)))
        self.assertFalse(stretched(base, dict(gpu_mhz=1500, effective_mhz=1450)))
        self.assertTrue(stretched(base, dict(gpu_mhz=2500, effective_mhz=2000)))


class Tuning(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.root = Path(temp.name)
        self.addCleanup(temp.cleanup)
        self.hw = Backend()
        self.make()

    def make(self):
        self.events = []
        self.s = Session(self.hw, self.root, lambda k, **e: self.events.append(dict(kind=k, **e)), threading.Event(), True)
        self.addCleanup(self.s.close)

    def test_profile_that_is_already_better_cannot_be_adopted(self):
        # A small lead, a clear lead and an already optimized low cap.
        # Workload medians are independent of polling frequency in 4.3.
        # Starting points closer to the edge than 16 mV are no benchmark any more, see test_v433.
        for uv, cap, expected in ((-61, -9, "uncertain"), (-61, -15, "keep"), (-61, -20, "keep")):
            with self.subTest(cap=cap, uv=uv):
                self.hw.tick = 0
                self.hw.apply({"uv": uv, "power": cap})
                before = self.hw.snapshot()
                self.s.execute("search")
                evidence = self.s.analysis
                self.assertLess(evidence["gain"], 0)
                self.assertEqual(abs(evidence["gain"]) > evidence["threshold"], expected == "keep")
                self.assertEqual(evidence["verdict"], expected)
                self.assertIsNone(self.s.receipt)
                with self.assertRaises(RuntimeError):
                    self.s.execute("adopt")
                self.assertEqual(self.hw.snapshot(), before)

    def test_unreliable_measurements_not_adoptable(self):
        original = self.hw.probe

        def missing(*args):
            data = original(*args)
            data.pop("power_w", None)
            return data
        with patch.object(self.hw, "probe", missing):
            self.s.execute("search")
        self.assertEqual(self.s.analysis["verdict"], "uncertain")
        self.assertIsNone(self.s.receipt)

    def test_expert_limits_and_duration(self):
        bounds = {"uv": [-45, 0], "clock": [-50, 0], "vram": [2518, 2580], "power": [-5, 0]}
        opt = Options(bounds=bounds, duration_pct=125)
        self.s.execute("search", options=opt)
        for row in self.s.records:
            for key, value in row.get("settings", {}).items():
                low, high = bounds[key]
                self.assertTrue(low <= value <= high, row)
        self.assertEqual(next(row["requested_s"] for row in reversed(self.s.records) if row.get("stage") == "suite"), 150)
        self.assertEqual(self.s.analysis["limits"]["uv"], -45)

    def test_fallback_survives_history_rotation_and_revocation_survives_restart(self):
        target = self.s.execute("search")
        self.s.record_outcome("search", "result")
        for _ in range(13):
            self.s.execute("single", single=("alu", 10))
            self.s.record_outcome("single", "result")
        old = self.s.archive.summary(self.hw.describe())
        self.assertEqual(len(old["runs"]), 12)
        self.assertTrue(all(r["action"] == "single" for r in old["runs"]))
        self.assertEqual(old["fallback"], target)
        self.s.archive.reject(target, "monitor")
        self.s.close()
        self.make()
        self.assertFalse(self.s.archive.summary(self.hw.describe())["fallback"])
        with patch.object(self.hw, "apply") as write, self.assertRaises(Unstable):
            self.s.execute("apply", target)
        write.assert_not_called()

    def test_floor_regressions_with_measurement_noise(self):
        from tools.simulate_fleet import trial
        from backends.scenarios import generate
        for seed, indices in ((481516, (76, 374, 550, 990, 3244, 3586)), (825493, (173, 329, 396, 958))):
            for index in indices:
                with self.subTest(seed=seed, index=index):
                    result = trial(generate(index, seed))
                    self.assertFalse(result["notes"], result)
                    self.assertFalse(result["faults"], result)

    def test_wrong_driver_fingerprint_does_not_transfer_a_rejection(self):
        archive = self.s.archive
        archive.bind(self.s.device, (1, 2, 3))
        archive.reject({"uv": -60}, "voltage")
        self.assertEqual(archive.blocked, [{"uv": -60}])
        archive.bind(self.s.device, (1, 2, 4))
        self.assertFalse(archive.blocked)

    def test_bad_options_cannot_write(self):
        for key, bad in (("bounds", {"vram": [2518, 2543]}), ("bounds", {"uv": [-40, -5]}),
                         ("bounds", {"unsupported": [1, 2]}), ("duration_pct", True), ("duration_pct", 99),
                         ("duration_pct", 301), ("clock", 1)):
            with self.subTest(key=key, bad=bad), patch.object(self.hw, "apply") as write, self.assertRaises(ValueError):
                self.s.execute("search", options=Options(**{key: bad}))
            write.assert_not_called()

    def test_repair_restarts_every_stage_and_remembers_rejection(self):
        original = self.hw.probe
        failed = []

        def injected(stage, seconds, watch):
            data = original(stage, seconds, watch)
            if stage == "boost" and not failed:
                failed.append({k: self.hw.values[k] for k in self.hw.device.controls})
                data["errors"] = 1
            return data
        with patch.object(self.hw, "probe", injected):
            result = self.s.execute("search")
        self.assertGreater(result["uv"], failed[0]["uv"])
        self.assertEqual(self.s.analysis["retries"], 1)
        stages = [row["stage"] for row in self.s.records if "stage" in row]
        # The shorter thermal guard does not replace either full validation.
        suites = [row["requested_s"] for row in self.s.records if row.get("stage") == "suite"]
        self.assertEqual(suites.count(120), 2)
        self.assertGreaterEqual(suites.count(75), 1)
        self.assertEqual(stages[-len(HARDEN)-3:-3], [stage for stage, _ in HARDEN])
        self.s.close()
        self.make()
        with patch.object(self.hw, "apply", wraps=self.hw.apply) as write:
            self.s.execute("search")
        self.assertTrue(all(call.args[0] != failed[0] for call in write.call_args_list))
        self.assertGreater(self.s.analysis["avoided"], 0)

    def test_memory_fault_reduces_ram_without_pushing_voltage(self):
        original = self.hw.probe

        def injected(stage, seconds, watch):
            data = original(stage, seconds, watch)
            if stage == "vram" and seconds == 60 and self.hw.values["vram"] > 2550:
                data["errors"] = 1
            return data
        with patch.object(self.hw, "probe", injected):
            result = self.s.execute("search")
        self.assertEqual(result["uv"], -61)
        self.assertLessEqual(result["vram"], 2550)
        self.assertEqual(self.s.analysis["corrections"][0]["cause"], "memory")

    def test_manual_profile_is_not_silently_modified(self):
        with self.assertRaises(Unstable):
            self.s.execute("apply", {"uv": -90})
        self.assertFalse(self.s.active)
        self.assertEqual(self.s.analysis["retries"], 0)

    def test_reset_never_becomes_a_search_hint(self):
        original = self.hw.probe

        def injected(stage, seconds, watch):
            data = original(stage, seconds, watch)
            if stage == "suite":
                self.hw.fault = "reset"
            return data
        with patch.object(self.hw, "probe", injected), self.assertRaisesRegex(RuntimeError, "Reset"):
            self.s.execute("search")
        self.assertTrue(self.s.restored)
        self.assertEqual(self.s.analysis["retries"], 0)
        self.assertEqual(self.hw.values, self.hw.factory)

    def test_single_does_not_apply_or_restore(self):
        with patch.object(self.hw, "apply") as write, patch.object(self.hw, "restore") as restore:
            for name in SINGLE_STAGES:
                self.s.execute("single", single=(name, 30))
                self.assertEqual(self.s.measurement["stage"], name)
                self.assertFalse(self.s.journal.path.exists())
            for invalid in [("bad", 10), ("alu", 601), ("alu", 0), ("alu", False)]:
                with self.assertRaises(ValueError):
                    self.s.execute("single", single=invalid)
            write.assert_not_called()
            restore.assert_not_called()


class HistoryCase(unittest.TestCase):
    def setUp(self):
        self.hw = Backend()
        self.ctrl = Controller(mock=4, factory=lambda *_: self.hw)
        self.addCleanup(self.close)
        self.wait()

    def close(self):
        self.ctrl.close()
        self.ctrl.thread.join(10)
        self.assertFalse(self.ctrl.thread.is_alive())

    def wait(self):
        response = None
        while True:
            event = self.ctrl.events.get(timeout=10)
            if event["kind"] in ("result", "error"):
                response = event
            if event["kind"] == "busy" and not event["active"]:
                return response

    def send(self, action, error=False, **args):
        self.assertTrue(self.ctrl.submit(action, **args))
        response = self.wait()
        self.assertEqual("error" if error else "result", response["kind"], response)
        return response

    def test_profile_comparison_series_and_export(self):
        first = self.send("search")
        self.send("save", name="Spiel", values=first["values"])
        self.send("save", name="Büro", values={"uv": -10})
        self.send("single", stage="alu", seconds=10)
        history = self.send("history")["history"]
        self.assertEqual(set(history["profiles"]), {"Spiel", "Büro"})
        self.assertEqual([x["action"] for x in history["runs"]], ["single", "search"])
        self.assertTrue(history["runs"][-1]["analysis"]["points"])
        self.assertTrue(history["runs"][-1]["samples"])
        self.assertEqual(self.send("fallback")["values"], first["values"])
        self.assertEqual(self.hw.values, self.hw.factory)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "export.json"
            self.send("measurements", path=str(path))
            doc = read(path, maximum=8_000_000)
            self.assertTrue(doc["simulation"])
            self.assertEqual(doc["runs"][-1]["comparison"], first["comparison"])
            self.send("measurements", path=str(path.with_suffix(".csv")))
            with path.with_suffix(".csv").open(encoding="utf-8-sig", newline="") as handle:
                kinds = {r["kind"] for r in csv.DictReader(handle, delimiter=";")}
            self.assertTrue({"summary", "before", "after", "point", "sample", "event"} <= kinds)
            self.send("measurements", error=True, path=str(path.with_suffix(".pending")))

    def test_queued_export_does_not_suppress_monitor_alarm(self):
        self.send("search")
        self.send("adopt")
        self.hw.fault = "hot"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "measurements.csv"
            response = self.send("measurements", error=True, path=str(path))
            self.assertTrue(response["restored"])
            self.assertFalse(path.exists())
        self.hw.fault = None
        self.send("fallback", error=True)
        last = self.send("history")["history"]["runs"][0]
        self.assertEqual(last["action"], "monitor")
        self.assertEqual(last["error_code"], "temperature")

    def test_longer_validation_survives_opt_in_and_driver_change(self):
        self.send("search", duration_pct=150)
        self.send("adopt")
        self.send("startup_on")
        self.send("restore")
        manager = self.ctrl.manager
        record = manager._read()
        record["driver"]["driver"] += 1
        manager._save(record)
        self.send("login")
        suite = next(row for row in self.ctrl.session.records if row.get("stage") == "suite")
        self.assertEqual(suite["requested_s"], 180)
        self.send("restore")

    def test_failed_monitor_does_not_become_a_fallback(self):
        self.send("search")
        self.send("adopt")
        self.hw.fault = "reset"
        while True:
            event = self.ctrl.events.get(timeout=8)
            if event["kind"] == "error":
                break
        self.assertTrue(event["restored"])
        self.hw.fault = None
        self.send("fallback", error=True)

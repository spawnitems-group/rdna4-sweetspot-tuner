"""4.3 offline regressions. Use no platform drivers even when available."""
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from backends.mock import Backend
from engine.options import Options
from engine.quality import Window
from engine.session import Session


class TelemetryTests(unittest.TestCase):
    def test_sparse_delayed_and_flat_vectors(self):
        for fault in ("sparse", "frozen", "delay", "background", "normal"):
            win = Window()
            for n in range(18):
                row = dict(power_w=100, hotspot_c=71, fan_rpm=1100 if fault == "frozen" else 1100+n)
                if fault == "sparse" and n % 2:
                    del row["power_w"]
                if fault == "background" and n == 11:
                    row["background_load"] = True
                win.add(row, n * (4 if fault == "delay" else .45))
            data = win.finish({}, "alu")
            self.assertEqual(data["invalid_sensor"], fault in ("frozen", "delay"))
            self.assertEqual(data["background_load"], fault == "background")
            self.assertEqual("power_w" in data, fault != "sparse")


class RunCase(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.hw = Backend()
        self.session = Session(self.hw, self.root, lambda *a, **k: None, threading.Event(), True)
        self.addCleanup(self.session.close)

    def test_preview_has_no_authority(self):
        with patch.object(self.hw, "apply") as write, patch.object(self.hw, "restore") as restore:
            self.assertEqual(self.session.execute("search", options=Options(depth="quick")), {})
            self.assertEqual(self.session.analysis["verdict"], "preview")
            with self.assertRaises(RuntimeError):
                self.session.execute("adopt")
            with self.assertRaises(ValueError):
                self.session.execute("apply", {"uv": -40}, Options(depth="quick"))
            write.assert_not_called()
            restore.assert_not_called()

    def test_contract(self):
        for bad in (dict(depth=""), dict(max_watts=True), dict(min_rate_pct=101), dict(sequence=[["suite", 4]]),
                    dict(sequence=[["missing", 30]]), dict(sequence=[["alu", 30]] * 9), dict(sequence=[["vram", False]])):
            with self.assertRaises(ValueError):
                Options(**bad)
        self.assertEqual(Options(depth="extended").duration(120), 180)
        self.assertEqual(Options(min_rate_pct=98).floor, .98)

    def test_callback_failure_cannot_suppress_recovery(self):
        self.session.execute("apply", {"uv": -20})
        with patch.object(self.session, "emit", side_effect=BrokenPipeError):
            self.session.rollback()
        self.assertEqual(self.hw.values, self.hw.factory)

    def test_flags_invalidate_recommendations(self):
        original = self.hw.probe
        for field in ("invalid_sensor", "background_load"):
            def alarm(*args, field=field):
                return {**original(*args), field: True}
            for action in ("adopt", "search", "login", "apply", "check", "quick", "single"):
                if action == "adopt":
                    self.session.execute("search")
                    self.assertIsNotNone(self.session.receipt)
                with self.subTest(field=field, action=action), patch.object(self.hw, "probe", alarm):
                    with self.assertRaises(RuntimeError) as failed:
                        self.session.execute("search" if action == "quick" else action, {"uv": -20},
                                             Options(depth="quick" if action == "quick" else "standard"),
                                             lambda *args: False, single=("alu", 10))
                    self.session.record_outcome(action if action != "quick" else "search", "error", failed.exception)
                    self.assertIsNone(self.session.receipt)
                    self.assertFalse(self.session.active)
                    self.assertEqual(self.session.analysis["stability"]["level"], "rejected")
                    self.assertEqual(self.hw.values, self.hw.factory)
                    self.assertFalse(self.session.archive.last_good.exists())

    def test_adoption_rechecks_limits_and_bandwidth(self):
        for key, value in (("power_w", 510), ("gops", 100), ("vram_gbps", 1.0)):
            with self.subTest(key=key):
                self.session.execute("search", options=Options(max_watts=400))
                self.assertIsNotNone(self.session.receipt)
                original = self.hw.probe
                with patch.object(self.hw, "probe", lambda *a, orig=original, k=key, v=value: {**orig(*a), k: v}):
                    with self.assertRaises(RuntimeError):
                        self.session.execute("adopt")
                self.assertFalse(self.session.active)
                self.assertEqual(self.hw.values, self.hw.factory)
                self.assertIsNone(self.session.receipt)
        with self.assertRaisesRegex(RuntimeError, "Verbrauchsziel"):
            self.session.execute("login", {"uv": -20}, Options(max_watts=100), lambda *a: False)
        self.assertFalse(self.session.active)
        self.assertEqual(self.hw.values, self.hw.factory)

    def test_watch_tracks_unselected_fan_without_saving_it(self):
        self.session.execute("apply", {"uv": -20})
        self.assertNotIn("fan", self.session.expected)
        self.hw.values["fan"][-1][1] = 61
        with self.assertRaisesRegex(RuntimeError, "Treiberwerte"):
            self.session.watch(True)

    def test_quality_flags_on_short_tests(self):
        for stage in ("vram", "screen", "idlejump"):
            window = Window()
            window.add({}, 0)
            window.add({"background_load": True}, 4)
            self.assertTrue(window.finish({}, stage)["invalid_sensor"])
            self.assertTrue(window.finish({}, stage)["background_load"])

    def test_noisy_manual_profile_is_not_activated(self):
        original = self.hw.probe
        n = 0

        def alternating(stage, *args):
            nonlocal n
            row = original(stage, *args)
            if stage == "alu":
                n += 1
                row["gops"] = (1300, 1120, 950)[n % 3]
            return row

        with patch.object(self.hw, "probe", alternating), self.assertRaisesRegex(RuntimeError, "schwanken"):
            self.session.execute("apply", {"uv": -20})
        self.assertFalse(self.session.active)
        self.assertEqual(self.hw.values, self.hw.factory)

    def test_comparison_order_and_mandatory_tests(self):
        params = Options(depth="extended", sequence=[["gfx", 14], ["alu", 11]])
        self.session.execute("search", options=params)
        report = self.session.analysis
        self.assertEqual(len(report["pairs"]["before"]), 3)
        self.assertEqual(len(report["pairs"]["after"]), 3)
        self.assertEqual(report["tests"], ["gfx", "alu", "suite", "aicycle", "vram", "vram", "varload", "gfxburst", "idlejump", "boost"])
        self.assertNotIn("effective_mhz", report["stability"]["sensors"])
        self.assertEqual(self.hw.values, self.hw.factory)

    def test_independent_constraints(self):
        self.session.execute("search", options=Options(max_watts=100))
        self.assertIsNone(self.session.receipt)
        with self.assertRaises(RuntimeError):
            self.session.execute("apply", {"uv": -5}, Options(max_watts=100))
        self.assertEqual(self.hw.values, self.hw.factory)

    def test_quiet_does_not_increase_power(self):
        from engine.evidence import verdict
        base = dict(power_w=220, gops=100, hotspot_c=73, fan_rpm=1050)
        for key in ("power_w", "hotspot_c", "fan_rpm"):
            choice = dict(base, power_w=198, gops=113)
            choice[key] = base[key] * 1.05
            stats = dict(noisy=False, reference_gops=100, spread={})
            decision, _ = verdict(dict(before=base, after=choice), Options("quiet"), stats, False)
            self.assertEqual(decision, "keep")

    def test_quiet_checks_other_visits_too(self):
        from engine.evidence import verdict
        base = dict(power_w=220, gops=100, hotspot_c=73, fan_rpm=1050)
        final = dict(base, power_w=198)
        for earlier in (dict(final, fan_rpm=1130), {k: v for k, v in final.items() if k != "fan_rpm"}):
            stats = dict(noisy=False, reference_gops=100, spread={}, pairs={"before": [base], "after": [earlier, final]})
            decision, _ = verdict(dict(before=base, after=final), Options("quiet"), stats, False)
            self.assertNotEqual(decision, "improve")

    def test_replay_development_faults(self):
        from backends.sim_fleet import POPULATIONS
        from tools.fleet_pair import paired
        for group, indices in zip(POPULATIONS, ((6068, 12250, 40, 339, 17803), (405, 11709),
                                               (4123, 4718, 4934, 9253, 10199)), strict=True):
            for idx in indices:
                with self.subTest(population=group.key, case=idx):
                    row = paired(group.development(idx))
                    self.assertFalse(row["new"]["issues"] or row["new"]["constraints"], row)

    def test_frontier_and_control_measurements(self):
        self.session.execute("search")
        stats = self.session.analysis
        points = stats["candidates"]
        self.assertGreaterEqual(len(points), 3)
        self.assertTrue(any(p["pareto"] for p in points))
        self.assertEqual(sum(p["validated"] for p in points), 1)
        self.assertEqual([p["values"] for p in points if p["selected"]], [self.session.last_values])
        self.assertGreaterEqual(len(stats["pairs"]["before"]), 2)
        self.assertGreaterEqual(len(stats["pairs"]["after"]), 2)

    def test_profile_revisions_stay_drafts(self):
        from profiles.library import Library
        library = Library(self.root, self.hw.describe())
        for n in range(14):
            library.save("Alt", {"uv": -n})
        library.save("Alt", {"uv": -13})
        versions = library.versions("Alt")
        self.assertEqual(len(versions), 10)
        self.assertEqual(library.load("Alt", versions[0]["id"]), {"uv": -12})
        self.assertEqual(library.load("Alt"), {"uv": -13})
        self.assertEqual(self.hw.values, self.hw.factory)
        library.delete("Alt")
        with self.assertRaises(ValueError):
            library.load("Alt", versions[0]["id"])

    def test_html_report_contains_local_measurements_only(self):
        from profiles.report import export_html
        from dataclasses import replace
        self.hw.device = replace(self.hw.device, name="RX 9070 XT <script>demo</script>")
        self.session.close()
        self.session = Session(self.hw, self.root, lambda *a, **k: None, threading.Event(), True)
        self.addCleanup(self.session.close)
        self.session.execute("search")
        self.session.record_outcome("search", "result")
        path = self.root / "sample.html"
        export_html(self.session.archive, path, self.session.device, True, self.session.keepalive, "en")
        page = path.read_text(encoding="utf-8")
        self.assertIn("Simulation", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script", page)
        self.assertIn("<svg", page)
        self.assertIn("4.3.7", page)
        self.assertNotIn("https:", page)
        self.assertFalse(self.session.active)

    def test_initial_bias_is_not_an_efficiency_gain(self):
        original = self.hw.probe
        n = 0

        def offset(stage, *args):
            nonlocal n
            row = original(stage, *args)
            if stage == "alu":
                n += 1
                row["power_w"] = 206 if n <= 2 else 200
                row["gops"] = 990 if n <= 2 else 1000
            return row

        with patch.object(self.hw, "probe", offset):
            self.session.execute("search")
        self.assertEqual(self.session.comparison["before"]["power_w"], 200)
        self.assertEqual(self.session.comparison["before"]["gops"], 1000)
        self.assertIsNone(self.session.receipt)

"""4.3 guided workflow. No device discovery or persistent configuration."""
import gc
import queue
import unittest
from unittest.mock import patch

from backends.mock import Backend
from tools.simulate_users import DEVELOPMENT, HOLDOUT, Playback, partition_ids, run_case, scenario
from ui.workflow import DEPTHS, predicted_seconds, search_request, stability_level, targets

try:
    import tkinter as tk
except ImportError:
    tk = None
else:
    from ui.analysis import points
    from ui.dashboard import Dashboard
    from ui.history import HistoryDialog
    from ui.language import Language


class Fixture:
    mock = 4

    def __init__(self):
        self.events = queue.Queue()
        self.sent = []

    def submit(self, action, **kwargs):
        self.sent.append((action, kwargs))
        return True


class Planning(unittest.TestCase):
    def test_pilot_replay_and_reference_check(self):
        manual = scenario(19, seed=123)
        played = run_case(manual)
        self.assertEqual(played["entry"], "manual")
        self.assertNotIn("failure", played)
        self.assertEqual(run_case(manual), played)
        with self.assertRaises(ValueError):
            partition_ids("development", start=9000, count=2)

        def faulty_request(*args, **kwargs):
            return {**search_request(*args, **kwargs), "goal": "wrong"}

        with patch("tools.simulate_users.search_request", side_effect=faulty_request):
            self.assertIn("worker request", run_case(manual)["failure"])

    def test_targets_and_sequence_are_not_used_for_preflight(self):
        device = Backend(4).describe()
        tests = [["alu", 5], ["suite", 600]]
        goals = targets("150", "99", tests)
        self.assertEqual(goals, {"max_watts": 150, "min_rate_pct": 99, "sequence": tests})
        for watts, rate, seq in (("2001", "", []), ("", "101", []), ("-2", "", []), ("", "", tests*5),
                                 ("", "", [["alu", 4]]), ("", "", [["invalid", 60]])):
            with self.assertRaises(ValueError):
                targets(watts, rate, seq)
        for expert, depth in ((True, "quick"), (False, "extended")):
            request = search_request(device, expert=expert, depth=depth, goals=goals)
            self.assertFalse(set(goals) & set(request))

    def test_controller_recovery_and_cancellation(self):
        case = next(scenario(i, seed=123) for i in range(1, 16) if scenario(i, seed=123).controls)
        sim = Playback(case)
        sim.recovery()
        self.assertTrue(sim.search())
        sim.cancellation()
        for decision in ("improve", "keep", "uncertain", "preview"):
            for level in ("review", "reliable"):
                self.assertTrue(sim.search())
                sim.recommendation(decision, level)
        self.assertGreater(sim.checks, 50)

    def test_isolated_replay_and_case_partition(self):
        self.assertEqual(len(DEVELOPMENT), 9000)
        self.assertEqual(len(HOLDOUT), 1000)
        self.assertLess(DEVELOPMENT[-1], HOLDOUT[0])
        a = scenario(10, seed=123)
        self.assertNotEqual(a.identifier, scenario(11, seed=123).identifier)
        self.assertEqual(a, scenario(10, seed=123))
        self.assertEqual(a.device().uid, a.identifier)
        for invalid in (0, -1, 10001, True):
            with self.assertRaises(ValueError):
                scenario(invalid)

    def test_beginner_never_inherits_expert_parameters(self):
        for generation in (2, 3, 4):
            device = Backend(generation).describe()
            for depth in DEPTHS:
                options = search_request(device, depth=depth, reserve="aggressive", bounds={"uv": [-120, 0]},
                                         scope={"uv": True}, duration_pct=300)
                self.assertEqual(options["safety"], "standard")
                self.assertEqual(options.get("depth", "standard"), depth)
                self.assertNotIn("duration_pct", options)
                self.assertNotIn("bounds", options)
                self.assertTrue(all(options[key] for key in ("voltage", "clock", "memory", "power")))
            quick, standard, extended = (predicted_seconds(device, "balanced", key) for key in DEPTHS)
            self.assertLess(0, quick)
            self.assertLess(quick, standard)
            self.assertLess(standard, extended)


@unittest.skipIf(not tk, "No Tk available")
class Start(unittest.TestCase):
    def setUp(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.app = Dashboard(root, Fixture(), language=Language(False, code="de"))
        self.addCleanup(self.release_tk)
        self.app.dispatch(dict(kind="device", device=Backend(4).describe(), mock=True))
        root.update_idletasks()

    def release_tk(self):
        self.app.root.after_cancel(self.app.timer)
        self.app.root.destroy()
        del self.app
        gc.collect()

    def test_one_choice_and_expandable_depth(self):
        a = self.app
        self.assertEqual(set(a.guide.goals.buttons), {"performance", "balanced", "quiet"})
        self.assertIsNone(a.guide.depths)
        self.assertIn("min", a.guide.estimate["text"])
        a.toggle_mode()
        a.reserve.set("aggressive")
        a.toggle_mode()
        a.guide.more.invoke()
        a.guide.depths.buttons["quick"].invoke()
        a.guide.more.invoke()
        self.assertIsNone(a.guide.depths)
        self.assertEqual(a.buttons["search"]["text"], "Vorprüfung starten")
        a.buttons["search"].invoke()
        action, settings = a.controller.sent[-1]
        self.assertEqual(action, "search")
        self.assertEqual(settings["safety"], "standard")
        self.assertEqual(settings["depth"], "quick")
        self.assertEqual(a.guide.counter["text"], "")
        a.dispatch(dict(kind="result", action="search", values={"uv": -100}, message="Test",
                        analysis={"verdict": "preview"}))
        a.dispatch(dict(kind="busy", active=False))
        self.assertEqual(a.guide.view, "preview")
        for action in ("adopt", "save_result"):
            self.assertNotIn(action, a.buttons)
            self.assertFalse(a.enabled(action))
        self.assertFalse(a.result["values"])
        self.assertFalse(a.suggestion)
        a.buttons["search"].invoke()
        self.assertEqual(a.controller.sent[-1][1].get("depth", "standard"), "standard")
        self.assertEqual(a.controller.sent[-1][1]["safety"], "standard")

    def test_expert_menu_and_live_zoom(self):
        a = self.app
        a.toggle_mode()
        a.targets = targets("250", "98", [["vram", 22]])
        a.buttons["options"].invoke()
        win = a.root.grab_current()

        def find(parent, title):
            for child in parent.winfo_children():
                if isinstance(child, tk.Button) and child["text"] == title:
                    return child
                if button := find(child, title):
                    return button

        find(win, "Messziele & Tests").invoke()
        find(win, "Hinzufügen").invoke()
        find(win, "Fertig").invoke()
        self.assertEqual(a.targets["sequence"], [["vram", 22], ["alu", 15]])
        a.history.add({"voltage_mv": 850}, 10)
        a.history.add({"voltage_mv": 1024}, 20)
        for seconds in (5, 15, 30, 60, None):
            a.widgets["zoom"].invoke()
            self.assertEqual(a.history.window, seconds)
            self.assertEqual(len(a.history.series("voltage_mv", 20)), 1 if seconds == 5 else 2)
        a.submit("search")
        self.assertEqual(a.controller.sent[-1][1]["max_watts"], 250)

    def test_arrow_keys_and_expert_follow_up(self):
        a = self.app
        self.assertTrue(a.guide.goals.buttons["balanced"].bind("<Right>"))
        self.assertEqual(a.guide.goals.move(2), "break")
        self.assertEqual(a.goal.get(), "quiet")
        a.guide.goals.move(3)
        self.assertEqual(a.goal.get(), "performance")
        a.toggle_mode()
        a.expert_depth = "quick"
        a.targets = {"min_rate_pct": 99}
        a.buttons["search"].invoke()
        self.assertNotIn("min_rate_pct", a.controller.sent[-1][1])
        a.dispatch(dict(kind="result", action="search", values={}, message="Test", analysis={"verdict": "preview"}))
        a.dispatch(dict(kind="busy", active=False))
        self.assertEqual(a.buttons["search"]["text"], "Standardsuche starten")
        a.buttons["search"].invoke()
        settings = a.controller.sent[-1][1]
        self.assertEqual(settings.get("depth", "standard"), "standard")
        self.assertEqual(settings.get("min_rate_pct"), 99)

    def test_new_result_replaces_stale_controls_without_intermediate_busy(self):
        a = self.app
        event = dict(kind="result", action="search", values={"uv": -60}, restored=True, message="Test",
                     analysis={"verdict": "improve", "stability": {"level": "reliable", "checks": 4, "tests": ["suite"]}})
        a.dispatch(event)
        self.assertIn("adopt", a.buttons)
        a.dispatch({**event, "analysis": {"verdict": "keep"}})
        self.assertNotIn("adopt", a.buttons)
        self.assertEqual(a.buttons["discard"]["text"], "Bisherige Werte behalten")

    def test_analysis_is_read_only_and_excludes_missing_readings(self):
        a = self.app
        a.toggle_mode()
        data = {"points": [{"uv": -60, "vram": 2500, "ok": True}, {"uv": -80, "vram": 2500, "ok": False}],
                "candidates": [{"metrics": {"power_w": 210, "gops": 2000}, "values": {"uv": -60}, "pareto": True,
                                "selected": True, "validated": True}, {"metrics": {"power_w": 0, "gops": 2200}},
                               {"metrics": {"power_w": 190, "gops": 1900}, "values": {"uv": -65}, "pareto": True}],
                "pairs": {"before": [{"power_w": 240}], "after": [{"power_w": 210}]}}
        measured, _ = points(data, a.device.controls)
        self.assertEqual([row[2] for row in measured], [1, 3])
        trials, axes = points(data, a.device.controls, stability=True)
        self.assertEqual(axes, ("#", "uv"))
        self.assertEqual([row[:2] for row in trials], [(1, -60), (2, -80)])
        record = {"action": "search", "analysis": data}
        history = HistoryDialog(a, {"runs": [record]})
        for idx in (1, 2, 3, 4):
            history.chart = idx
            history.show(0)
            a.root.update_idletasks()
            if idx in (1, 2):
                history.trace.mark(1)
                self.assertEqual(history.trace.index, 1)
        history.win.destroy()
        self.assertFalse(a.controller.sent)

    def test_revision_is_loaded_as_a_draft_and_html_keeps_language(self):
        a = self.app
        a.toggle_mode()
        revision = {"id": "a"*32, "time": 1600000000, "values": {"uv": -57}}
        data = {"profiles": {"Spiel": {"uv": -50}}, "versions": {"Spiel": [revision]},
                "runs": [{"action": "check"}], "diagnostics": {"model": "Mock", "simulation": True,
                "available": ["hotspot_c"], "missing": ["effective_mhz"], "warnings": ["Test"]}}
        history = HistoryDialog(a, data, 5)
        history.show(4)
        a.root.update_idletasks()
        load = next(w for w in history.body.winfo_children() if isinstance(w, tk.Button))
        load.invoke()
        self.assertEqual(a.controller.sent, [("load", {"name": "Spiel", "revision": revision["id"]})])
        a.dispatch({"kind": "result", "action": "load", "message": "Test", "values": revision["values"]})
        a.dispatch({"kind": "busy", "active": False})
        self.assertEqual(a.fields["uv"].get(), "-57")
        self.assertFalse(a.active)
        self.assertFalse(a.enabled("adopt"))
        with patch("ui.dashboard.filedialog.asksaveasfilename", side_effect=["", "x.csv", "x.html"]):
            for _ in range(2):
                a.save_measurements("HTML")
                self.assertEqual(len(a.controller.sent), 1)
            a.language.set_code("fr")
            a.save_measurements("HTML")
        self.assertEqual(a.controller.sent[-1], ("measurements", {"path": "x.html", "language": "fr"}))

    def test_keep_or_recovery_has_no_adoption_path(self):
        a = self.app
        a.dispatch(dict(kind="result", action="search", values={"uv": -30}, message="Test", restored=True,
                        comparison={}, analysis={"verdict": "keep"}))
        self.assertEqual(a.buttons["discard"]["text"], "Bisherige Werte behalten")
        self.assertNotIn("adopt", a.buttons)
        a.dispatch(dict(kind="busy", active=False, pending=True))
        self.assertEqual(a.guide.view, "recover")
        self.assertFalse(a.enabled("search"))

    def test_stability_is_separate_and_required(self):
        a = self.app
        for level in ("review", "rejected", "reliable"):
            evidence = dict(level=level, checks=8, tests=["suite", "vram"], sensors=["power_w", "fan_rpm"],
                            missing=["effective_mhz"], reserve_mv=16, reserve_mhz=50, drift_pct=.4, thermal_delta_c=.7)
            a.dispatch(dict(kind="result", action="search", values={"uv": -57}, message="Test", restored=True,
                            analysis={"verdict": "improve", "stability": evidence}))
            self.assertEqual(stability_level(a.result), level)
            self.assertEqual(a.enabled("adopt"), level=="reliable")
            a.buttons["evidence"].invoke()
            a.root.update_idletasks()
            a.root.grab_current().destroy()
            a.buttons["discard"].invoke()

    def test_failed_restore_offers_explicit_fallback(self):
        a = self.app
        a.dispatch(dict(kind="busy", active=False, pending=True))
        self.assertNotIn("reset", a.buttons)
        a.buttons["restore"].invoke()
        a.dispatch(dict(kind="error", action="restore", error_code="restore", message="Test", pending=True))
        a.dispatch(dict(kind="busy", active=False, pending=True))
        self.assertIn("reset", a.buttons)
        self.assertEqual(a.controller.sent, [("restore", {})])

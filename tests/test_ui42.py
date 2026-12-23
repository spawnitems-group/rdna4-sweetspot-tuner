"""4.2 UI regression tests. No real device, shell icon, user profile or OS settings."""
import gc
import queue
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from backends.mock import Backend
from engine.guard import Guardian

try:
    import tkinter as tk
except ImportError:
    tk = None
else:
    from ui.dashboard import Dashboard
    from ui.history import HistoryDialog, exact_measurement, reading
    from ui.insights import annual_cost, assistance, calculator
    from ui.lab import single_result, single_test
    from ui.language import Language
    from ui.options import expert_options, read_bounds


class Fixture:
    mock = 4

    def __init__(self):
        self.events = queue.Queue()
        self.sent = []

    def submit(self, action, **kwargs):
        self.sent.append((action, kwargs))
        return True


@unittest.skipIf(not tk, "No Tk available")
class Expert(unittest.TestCase):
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

    def test_only_verified_improvement_enables_adoption(self):
        a = self.app
        for analysis in (None, {}, {"verdict": "keep"}, {"verdict": "uncertain"}, {"verdict": "?"}):
            a.dispatch(dict(kind="result", action="search", values={"uv": -50}, message="Test", restored=True,
                            analysis=analysis))
            self.assertFalse(a.enabled("adopt"))
            self.assertNotIn("adopt", a.buttons)
            self.assertNotIn("save_result", a.buttons)
            self.assertFalse(a.suggestion)
            a.buttons["discard"].invoke()
            self.assertEqual(a.guide.view, "welcome")
        self.assertFalse(a.controller.sent)

    def test_signed_cost_and_efficiency(self):
        self.assertEqual(annual_cost(100, "2", "0,25"), (73, 18.25))
        self.assertEqual(annual_cost(-100, "2", "0.25"), (-73, -18.25))
        for bad in ("NaN", "1e2", "25", "-1", "0"):
            with self.assertRaises(ValueError):
                annual_cost(100, bad, "1")
        self.assertIsNone(reading({"gops": 1234, "power_w": 0}, "efficiency"))
        self.assertEqual(reading({"gops": 1200, "power_w": 100}, "efficiency"), 12)

    def test_projection_is_bound_to_the_measured_result(self):
        a = self.app
        event = dict(kind="result", action="search", values={"uv": -50}, message="Test", restored=True,
                     analysis={"verdict": "improve", "stability": {"level": "reliable", "checks": 4, "tests": ["suite"]}},
                     comparison={"before": {"power_w": 250}, "after": {"power_w": 150}})
        a.dispatch(event)
        a.buttons["calculator"].invoke()
        win = a.root.grab_current()
        price = next(field for row in win.winfo_children() for field in row.winfo_children()
                     if isinstance(field, tk.Entry))
        done = next(widget for widget in win.winfo_children() if isinstance(widget, tk.Button))
        self.assertEqual(done["state"], "disabled")
        price.insert(0, "0,25")
        done.invoke()
        self.assertEqual(a.result["cost_inputs"], ("0,25", "2"))
        self.assertTrue(any("18,25 €" in widget["text"] for widget in a.guide.body.winfo_children()
                            if isinstance(widget, tk.Label)))
        a.buttons["discard"].invoke()
        a.dispatch(event)
        self.assertNotIn("cost_inputs", a.result)
        a.dispatch(dict(kind="device", device=Backend(3).describe(), mock=True))
        self.assertFalse(a.result)

    def test_selected_axes_and_durations(self):
        a = self.app
        a.toggle_mode()
        limit = a.device.controls["clock"]
        self.assertEqual(read_bounds("clock", limit, "-150", "0"), [-150, 0])
        for low, high in (("-150", "-20"), ("13", "20"), ("-1", "0")):
            with self.assertRaises(ValueError):
                read_bounds("clock", limit, low, high)
        a.bounds = {"clock": [-150, 0], "uv": [-100, 0]}
        a.scope["uv"].set(False)
        a.duration_pct = 200
        a.submit("search")
        settings = a.controller.sent[-1][1]
        self.assertEqual(settings["bounds"], {"clock": [-150, 0]})
        self.assertEqual(settings["duration_pct"], 200)
        self.assertTrue(settings["clock"])
        self.assertFalse(settings["voltage"])

    def test_snapshot_and_modals(self):
        a = self.app
        a.toggle_mode()
        self.assertFalse(a.tray.enabled)
        a.root.geometry("810x575")
        a.root.deiconify()
        a.root.update()
        for modal in (expert_options, single_test, lambda app: single_result(app, {"stage": "alu", "gops": 8200}),
                      lambda app: calculator(app, 22)):
            modal(a)
            a.root.update()
            dialog = a.root.grab_current()
            if modal in (expert_options, single_test):
                canvas = dialog.winfo_children()[0].winfo_children()[0]
                self.assertTrue(canvas.winfo_ismapped())
                self.assertGreater(canvas.winfo_width(), 200)
            dialog.destroy()
        rows = [{"gops": 2200, "power_w": 150, "ok": True}, {"uv": -20, "ok": False}]
        runs = [dict(action="search", outcome="result", values={"uv": -20}, comparison={"after": rows[0]},
                     analysis={"points": rows, "limits": {"uv": -20}}),
                dict(action="check", outcome="error", error="Instabil")]
        self.assertEqual(exact_measurement(runs, {"uv": -20}), rows[0])
        self.assertFalse(exact_measurement(runs, {"uv": -19}))
        history = HistoryDialog(a, dict(runs=runs, samples=rows, profiles={"A": {"uv": -20}, "B": {"uv": -30}}))
        for tab in range(4):
            history.show(tab)
            a.root.update_idletasks()
            if tab < 2:
                history.trace.draw()
                history.trace.move(1)
        history.win.destroy()
        self.assertFalse(a.controller.sent)

    def test_safety_and_offline_tray(self):
        a = self.app
        self.assertIn("abkühlen", assistance("RuntimeError", code="temperature"))
        with patch.object(a.root, "iconify") as minimize, patch("ui.tray._create") as native:
            a.tray.minimize()
            minimize.assert_called_once()
            native.assert_not_called()
        for active in (True, False):
            a.dispatch(dict(kind="busy", active=False, applied=active, pending=not active))
            for name in ("search", "single", "check", "apply", "gpu", "refresh"):
                self.assertFalse(a.enabled(name))
            self.assertTrue(a.enabled("history"))
            self.assertTrue(a.enabled("measurements"))
        a.dispatch(dict(kind="error", action="monitor", error_code="temperature", message="Test", pending=False,
                        applied=False))
        self.assertIn("abkühlen", a.guide.message["text"])
        self.assertFalse(a.controller.sent)

    def test_full_simulated_history_and_single(self):
        a = self.app
        a.toggle_mode()
        worker = a.controller = Guardian(mock=4)

        def finish():
            end = time.monotonic()+15
            while time.monotonic() < end:
                a.root.update()
                if not a.busy and not worker.busy and worker.events.empty():
                    self.assertNotEqual(a.tone, "error", a.message)
                    return
                time.sleep(.015)
            self.fail(a.message)

        try:
            finish()
            a.submit("search")
            finish()
            self.assertTrue(a.enabled("adopt"))
            expected = a.suggestion.copy()
            a.submit("save", name="Test", values=expected)
            finish()
            a.show_history(2)
            finish()
            self.assertIsNotNone(a.root.grab_current())
            a.root.grab_current().destroy()
            a.submit("single", stage="alu", seconds=5)
            finish()
            self.assertFalse(a.enabled("adopt"))
            a.root.grab_current().destroy()
            a.submit("fallback")
            finish()
            self.assertEqual(a.suggestion, expected)
            self.assertFalse(a.active)
            with tempfile.TemporaryDirectory() as folder:
                for fmt in ("CSV", "JSON"):
                    destination = Path(folder) / ("report." + fmt.lower())
                    with patch("ui.dashboard.filedialog.asksaveasfilename", return_value=str(destination)):
                        a.save_measurements(fmt)
                    finish()
                    self.assertTrue(destination.is_file())
                    self.assertIn("power_w", destination.read_text(encoding="utf-8-sig"))
        finally:
            a.close()
            worker.thread.join(5)
        self.assertFalse(worker.thread.is_alive())

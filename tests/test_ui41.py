"""Guided mode coverage. Never select a platform backend in this suite."""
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
    from ui.guide import savings, remaining, rate_change
    from ui.language import Language


class Fixture:
    mock = 4

    def __init__(self):
        self.events = queue.Queue()
        self.sent = []

    def submit(self, action, **kwargs):
        self.sent.append((action, kwargs))
        return True

    def stop(self):
        pass


@unittest.skipIf(not tk, "No Tk available")
class Guided(unittest.TestCase):
    def setUp(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.controller = Fixture()
        self.app = Dashboard(root, self.controller, language=Language(False, code="de"))
        self.addCleanup(self.release_tk)
        self.app.dispatch(dict(kind="device", device=Backend(4).describe(), mock=True))
        root.update_idletasks()

    def release_tk(self):
        self.app.root.after_cancel(self.app.timer)
        self.app.root.destroy()
        del self.app
        gc.collect()

    def test_default_one_click_then_adopt(self):
        a = self.app
        self.assertFalse(a.expert)
        self.assertEqual(a.guide.view, "welcome")
        a.buttons["search"].invoke()
        self.assertEqual(self.controller.sent, [("search", dict(goal="balanced", safety="standard",
                                                                voltage=True, memory=True, power=True, clock=True))])
        a.dispatch(dict(kind="progress", stage="Spannung", step=3, eta=120, message="Test", fraction=.32))
        self.assertEqual(a.guide.counter["text"], "Schritt 3 von 6")
        self.assertIn("2 min", a.guide.eta["text"])
        a.guide.toggle_details()
        a.guide.toggle_details()
        a.dispatch(dict(kind="result", action="search", values={"uv": -60}, restored=True, message="Test",
                        analysis={"verdict": "improve", "stability": {"level": "reliable", "checks": 4, "tests": ["suite"]}},
                        comparison={"before": {"power_w": 250}, "after": {"power_w": 200}}))
        a.dispatch(dict(kind="busy", active=False))
        self.assertEqual(a.guide.view, "result")
        a.buttons["adopt"].invoke()
        self.assertEqual(self.controller.sent[-1], ("adopt", {}))

    def test_honest_comparison(self):
        for value in (0, None, float("nan")):
            self.assertIsNone(savings({"power_w": value}, {"power_w": 220}))
        self.assertEqual(savings({"power_w": 250}, {"power_w": 275}), (-25, -10))
        self.assertEqual(rate_change({"gops": 200}, {"gops": 190}), "-5,0")
        self.assertIsNone(rate_change({"gops": 0}, {"gops": 220}))
        self.assertIn("geschätzt", remaining(None, self.app.tr))

    def test_independent_uv(self):
        a = self.app
        a.toggle_mode()
        a.scope["power"].set(False)
        a.scope["vram"].set(False)
        a.scope["clock"].set(False)
        a.goal.set("quiet")
        a.reserve.set("stable")
        a.submit("search")
        self.assertEqual(self.controller.sent[-1], ("search", dict(goal="quiet", safety="stable",
                                                                   voltage=True, memory=False, power=False,
                                                                   clock=False, duration_pct=100)))

    def test_save_uses_measured_values(self):
        a = self.app
        a.fields["uv"].set("-3")
        a.dispatch(dict(kind="result", action="search", values={"uv": -57}, message="Test", restored=True,
                        analysis={"verdict": "improve", "stability": {"level": "reliable", "checks": 4, "tests": ["suite"]}}))
        with patch("ui.library.simpledialog.askstring", return_value="Leise"):
            a.buttons["save_result"].invoke()
        self.assertEqual(self.controller.sent, [("save", {"name": "Leise", "values": {"uv": -57}})])

    def test_multiple_gpus_blocked_while_uncertain(self):
        a = self.app
        devices = [("a", "RX 9070"), ("b", "RX 9070")]
        a.dispatch(dict(kind="error", action="refresh", devices=devices, message="Auswahl fehlt"))
        self.assertEqual(a.guide.view, "unavailable")
        self.assertTrue(a.enabled("gpu"))
        a.dispatch(dict(kind="busy", active=False, pending=True))
        self.assertFalse(a.enabled("gpu"))
        self.assertFalse(a.enabled("refresh"))
        self.assertEqual(a.guide.view, "recover")

    def test_recovery_and_setup(self):
        a = self.app
        a.login = True
        a.dispatch(dict(kind="error", action="refresh", setup=True, message="Test"))
        self.assertIn("installer", a.buttons)
        a.buttons["startup_off"].invoke()
        self.assertEqual(self.controller.sent[-1], ("startup_off", {}))

    def test_consumed_result_is_never_reused(self):
        a = self.app
        a.dispatch(dict(kind="result", action="search", values={"uv": -57}, message="Test", restored=True,
                        analysis={"verdict": "improve", "stability": {"level": "reliable", "checks": 4, "tests": ["suite"]}}))
        a.submit("adopt")
        a.dispatch(dict(kind="error", action="adopt", message="Test", restored=True))
        a.dispatch(dict(kind="busy", active=False))
        self.assertEqual(a.guide.view, "welcome")
        self.assertFalse(a.enabled("adopt"))

    def test_profile_replace_requires_nfc_match(self):
        a = self.app
        a.dispatch(dict(kind="library", profiles=["Kühl"]))
        with patch("ui.library.simpledialog.askstring", return_value="  Ku\u0308hl "), \
                patch("ui.library.messagebox.askokcancel", return_value=False) as confirm:
            a.save_named({"uv": -57})
            confirm.assert_called_once()
            self.assertFalse(self.controller.sent)

    def test_safer_preview_without_login(self):
        a = self.app
        a.dispatch(dict(kind="library", proposal={"uv": -24}, startup=False, startup_phase="disabled"))
        a.switch(2)
        a.buttons["proposal"].invoke()
        self.assertEqual(a.tab, 1)
        self.assertEqual(a.fields["uv"].get(), "-24")
        self.assertFalse(self.controller.sent)

    def test_guardian_guided_then_expert(self):
        a = self.app
        worker = a.controller = Guardian(mock=4)

        def finish():
            end = time.monotonic() + 8
            while time.monotonic() < end:
                a.root.update()
                if not a.busy and not worker.busy and worker.events.empty():
                    self.assertNotEqual(a.tone, "error", a.message)
                    return
                time.sleep(.01)
            self.fail(a.message)

        try:
            finish()
            a.buttons["search"].invoke()
            finish()
            self.assertIn("gops", a.result["before"])
            self.assertIn("power_w", a.result["after"])
            with patch("ui.library.simpledialog.askstring", return_value="Demo"):
                a.buttons["save_result"].invoke()
            finish()
            self.assertIn("Demo", a.profiles_list)
            a.buttons["adopt"].invoke()
            finish()
            self.assertTrue(a.active)
            self.assertIn("startup", a.buttons)
            for action, expected in (("startup_on", True), ("startup_off", False)):
                a.submit(action)
                finish()
                self.assertEqual(a.startup, expected)
            a.buttons["discard"].invoke()
            finish()
            self.assertFalse(a.active)
            a.toggle_mode()
            a.submit("load", name="Demo")
            finish()
            self.assertEqual(a.tab, 1)
            a.submit("delete", name="Demo")
            finish()
            self.assertFalse(a.profiles_list)
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder)
                for action in ("export", "import", "diagnose"):
                    destination = path / ("report.json" if action == "diagnose" else "profile.json")
                    a.submit(action, path=str(destination))
                    finish()
                    self.assertTrue(destination.is_file())
            for action in ("check", "apply", "restore", "reset"):
                a.submit(action)
                finish()
                self.assertEqual(a.active, action == "apply")
        finally:
            a.close()
            worker.thread.join(5)
        self.assertFalse(worker.thread.is_alive())

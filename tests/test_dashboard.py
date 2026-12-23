"""Offline tests. The GUI smoke test uses only an in-process event queue."""
import gc
import queue
import threading
import time
import unittest
from dataclasses import replace
from unittest.mock import patch

from backends.mock import Backend
from capabilities import Device, Limit
from engine.controller import Controller as Worker
from engine.guard import Guardian
from ui.fields import names, read_controls

try:
    import tkinter as tk
except ImportError:
    tk = None
else:
    from ui.dashboard import Dashboard
    from ui.language import Language
    from ui.telemetry import History, bounds, display


class Field:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value


def example():
    return Device("test", "AMD Radeon RX 9070 XT", 7, 4, {
        "uv": Limit(-120, 0, 1, 0, 0, "offset"),
        "clock": Limit(-500, 500, 5, 0, 0, "offset"),
        "vram": Limit(2000, 3100, 1, 2500, 2500),
        "power": Limit(-30, 10, 1, 0, 0, "offset"),
    }, ("Testgerät",), ((30, 20), (50, 40), (80, 70)))


class Controls(unittest.TestCase):
    def test_driver_ranges_and_steps(self):
        d = example()
        fields = {k: Field(str(lim.current)) for k, lim in d.controls.items()}
        fields["uv"] = Field("−51")
        self.assertEqual(read_controls(d, fields)["uv"], -51)
        for key, invalid in (("uv", "1"), ("uv", "-121"), ("clock", "-3"), ("power", "1.0"), ("vram", "2 500")):
            with self.subTest(key=key, invalid=invalid), self.assertRaises(ValueError):
                read_controls(d, {**fields, key: Field(invalid)})

    def test_no_phantom_controls(self):
        d = Device("test", "RX 6800", 3, 2, {"clock": Limit(500, 2100, 1, 1900)})
        self.assertEqual(names(d), {"clock": "Max. GPU-Takt"})
        self.assertEqual(names(example())["clock"], "Taktversatz")


@unittest.skipIf(tk is None, "Tk unavailable")
class Telemetry(unittest.TestCase):
    def test_unknown_and_gaps_are_not_zero(self):
        for missing in (None, float("nan"), float("inf"), False, 10**500):
            self.assertEqual(display(missing), "—")
        self.assertEqual(display(0), "0")
        h = History()
        for stamp, value in ((1, 6), (50, 1), (51, 2), (52, None), (53, 5), (65, 3)):
            h.add({"voltage_mv": value}, stamp)
        self.assertEqual(h.series("voltage_mv", 65), [[(15, 1), (14, 2)], [(12, 5)], [(0, 3)]])
        self.assertEqual(h.series("unknown", 65), [])
        h.add({"voltage_mv": -8}, 70)
        self.assertEqual(h.series("voltage_mv", 126), [])
        self.assertEqual(bounds([0, 0]), (0, 10))


class Controller:
    def __init__(self):
        self.events = queue.Queue()
        self.submissions = []
        self.stops = 0

    def submit(self, action, **kwargs):
        self.submissions.append((action, kwargs))
        return True

    def stop(self):
        self.stops += 1

    def close(self):
        pass


@unittest.skipIf(tk is None, "Tk unavailable")
class DashboardSmoke(unittest.TestCase):
    def setUp(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.c = Controller()
        self.app = Dashboard(root, self.c, expert=True, language=Language(persist=False, code="de"))
        self.addCleanup(self.release_tk)
        self.app.dispatch({"kind": "device", "device": example(), "mock": True})

    def release_tk(self):
        # A later IPC receiver must never be the thread which releases a previous Tcl interpreter.
        self.app.root.after_cancel(self.app.timer)
        self.app.root.destroy()
        del self.app
        gc.collect()

    def test_tabs_and_theme_preserve_uncommitted_input(self):
        app = self.app
        app.fields["uv"].set("-61")
        for tab in range(4):
            app.render_page(tab)
            app.theme()
            app.root.update_idletasks()
        self.assertEqual(app.fields["uv"].get(), "-61")
        self.assertFalse(self.c.submissions)

    def test_import_only_changes_the_draft(self):
        self.app.dispatch({"kind": "result", "action": "import", "message": "Entwurf", "values": {"uv": -52}})
        self.assertEqual(self.app.tab, 1)
        self.assertEqual(self.app.fields["uv"].get(), "-52")
        self.assertFalse(self.c.submissions)

    def test_double_click_and_duplicate_abort(self):
        app = self.app
        app.submit("search")
        app.submit("apply")
        self.assertEqual(self.c.submissions, [("search", {"goal": "balanced", "safety": "standard",
                                                          "voltage": True, "memory": True, "power": True,
                                                          "clock": True, "duration_pct": 100})])
        app.stop()
        app.stop()
        self.assertEqual(self.c.stops, 1)
        app.dispatch({"kind": "error", "restored": True, "message": "Abgebrochen"})
        app.dispatch({"kind": "busy", "active": False})
        self.assertIn("Wiederhergestellt", app.stage)
        self.assertFalse(app.busy)

    def test_suspend_actions_while_active_or_awaiting_recovery(self):
        app = self.app
        for active in (False, True):
            app.dispatch({"kind": "busy", "active": False, "applied": active, "pending": not active})
            self.assertTrue(app.enabled("restore"))
            self.assertTrue(app.enabled("reset"))
            for name in ("search", "check", "apply"):
                app.submit(name)
            if active:
                app.submit("refresh")
            self.assertFalse(self.c.submissions)
            self.assertEqual(app.buttons["search"]["state"], "disabled")

    def test_partial_search_and_missing_sensors(self):
        app, d = self.app, example()
        for key in ("vram", "power", "clock"):
            app.dispatch({"kind": "device", "device": replace(d, controls={key: d.controls[key]}), "mock": True})
            self.assertTrue(app.enabled("search"))
            self.assertEqual(len(app.search_controls()), 1)
        app.dispatch({"kind": "sample", "data": {"gpu_mhz": 1200}})
        app.telemetry()
        self.assertEqual(app.widgets["hotspot_c"]["text"], "—")
        self.assertEqual(app.widgets["gpu_mhz"]["text"], "1200 MHz")

    def test_busy_and_refresh_preserve_draft_and_cursor(self):
        app = self.app
        app.render_page(1)
        entry = app.entries["uv"]
        app.fields["uv"].set("-43")
        entry.icursor(2)
        app.dispatch({"kind": "busy", "active": True})
        app.dispatch({"kind": "device", "device": example(), "mock": True})
        app.dispatch({"kind": "busy", "active": False})
        self.assertIs(app.entries["uv"], entry)
        self.assertEqual(entry.index("insert"), 2)
        app.dispatch({"kind": "result", "action": "search", "message": "Test", "values": {"uv": -67},
                      "analysis": {"verdict": "improve",
                                   "stability": {"level": "reliable", "checks": 4, "tests": ["suite"]}}})
        self.assertEqual(app.fields["uv"].get(), "-43")
        self.assertEqual(app.suggestion, {"uv": -67})
        with patch("ui.dashboard.messagebox.askokcancel", return_value=True):
            app.open_result()
        self.assertEqual(app.fields["uv"].get(), "-67")

    def test_bounded_history_and_live_trial_measurement(self):
        app = self.app
        app.dispatch({"kind": "busy", "active": True})
        app.dispatch({"kind": "log", "measurement": True, "message": "vram · 615,5 GB/s"})
        self.assertIn("615,5 GB/s", app.search_hint["text"])
        for i in range(1200):
            app.dispatch({"kind": "sample", "data": {"gpu_mhz": i}})
            app.dispatch({"kind": "log", "message": str(i)})
        self.assertEqual(len(app.history.samples), 600)
        self.assertEqual(len(app.log), 400)
        self.assertEqual(app.latest["gpu_mhz"], 1199)

    def test_guardian_mock_through_process_boundary(self):
        guardian = self.app.controller = Guardian(mock=2)
        try:
            for action in ("refresh", "search"):
                if action == "search":
                    self.app.submit(action)
                end = time.monotonic() + 8
                while time.monotonic() < end:
                    self.app.root.update()
                    if not self.app.busy and not guardian.busy and guardian.events.empty():
                        break
                    time.sleep(.015)
                self.assertEqual(self.app.device.generation, 2)
            self.assertTrue(self.app.suggestion)
            self.assertFalse(self.app.active)
            self.assertFalse(self.app.pending)
        finally:
            self.app.close()
            guardian.thread.join(5)
        self.assertFalse(guardian.thread.is_alive())

    def test_close_reports_rollback_failure_before_destroy(self):
        app = self.app
        app.close()
        self.c.events.put({"kind": "closed", "error": "Treiber prüfen!"})
        with patch("ui.dashboard.messagebox.showerror") as warning, patch.object(app.root, "destroy") as destroy:
            app.pump()
            warning.assert_called_once_with("Wiederherstellung prüfen", "Treiber prüfen!", parent=app.root)
            destroy.assert_called_once()

    def test_worker_on_simulator_cancels_and_restores(self):
        hw, reached = Backend(3), threading.Event()
        initial = hw.snapshot()
        app = self.app
        worker = app.controller = Worker(mock=3, factory=lambda *_: hw)

        def finish():
            end = time.monotonic() + 5
            while time.monotonic() < end:
                app.root.update()
                if not app.busy and not worker.busy and worker.events.empty():
                    return
                time.sleep(.01)
            self.fail("Kein Abschlussereignis")

        def slow_probe(stage, seconds, watch):
            reached.set()
            worker.cancel.wait(3)
            watch()

        try:
            finish()
            self.assertEqual(app.stage, "Bereit")
            self.assertEqual(app.device.generation, 3)
            with patch.object(hw, "probe", side_effect=slow_probe):
                app.submit("search")
                self.assertTrue(reached.wait(3))
                app.stop()
                finish()
            self.assertIn("Wiederhergestellt", app.stage)
            self.assertEqual(hw.snapshot(), initial)
            app.fields["uv"].set("-32")
            app.submit("check")
            finish()
            self.assertEqual(app.fields["uv"].get(), "-32")
            app.submit("apply")
            finish()
            self.assertTrue(app.active)
            self.assertEqual(hw.values["uv"], -32)
        finally:
            app.close()
            worker.thread.join(5)
        self.assertFalse(worker.thread.is_alive())
        self.assertEqual(hw.snapshot(), initial)


if __name__ == "__main__":
    unittest.main()

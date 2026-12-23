"""4.3.5 regressions: the v4 startup replaces the v3 logon task. No real scheduler, registry, Polkit or prompt."""
import csv
import io
from pathlib import Path
import queue
import subprocess
import tempfile
import time
import unittest
from dataclasses import replace
from unittest.mock import patch

import _isolate  # noqa: F401
from backends.mock import Backend
from engine.controller import Controller
from startup import Manager
from startup.registration import Declined, LegacyStartup, Linux, Windows
from ui.language import Language

try:
    import tkinter as tk
    from ui.dashboard import Dashboard
except ImportError:
    tk = None

OLD = "\\RDNA4_SweetSpot_AutoApply"
XML = ('<?xml version="1.0" encoding="UTF-16"?>\r\n<Task><Triggers><LogonTrigger><Enabled>{trigger}</Enabled></LogonTrigger></Triggers>'
       "<Settings><Hidden>false</Hidden>{enabled}</Settings></Task>")


class Scheduler:
    """The few schtasks.exe calls SweetSpot makes, with localized status text and switchable output encodings."""

    def __init__(self, *names, codec="latin-1", consent=True, effective=True):
        self.tasks = {name: True for name in ("\\Other", *names)}
        self.codec, self.consent, self.effective = codec, consent, effective
        self.prompts, self.unreadable = [], set()

    def run(self, args):
        if args[1:] == ["/Query", "/FO", "CSV", "/NH"]:
            out = io.StringIO()
            for name, enabled in self.tasks.items():
                csv.writer(out, quoting=csv.QUOTE_ALL).writerow([name, "N/A", "Bereit" if enabled else "Deaktiviert"])
            return subprocess.CompletedProcess(args, 0, out.getvalue().encode(self.codec))
        name = args[args.index("/TN") + 1]
        if args[1] != "/Query" or args[-1] != "/XML" or name in self.unreadable:
            return subprocess.CompletedProcess(args, 1, b"")
        enabled = "" if self.tasks[name] else "<Enabled>false</Enabled>"
        return subprocess.CompletedProcess(args, 0, XML.format(trigger="false", enabled=enabled).encode(self.codec))

    def elevated(self, program, arguments, window=0):
        self.prompts.append((program, arguments, window))
        if not self.consent:
            raise Declined("Abfrage abgelehnt. Der bisherige Autostart bleibt unverändert.")
        if self.effective:
            for name in self.tasks:
                if arguments == subprocess.list2cmdline(["/Change", "/TN", name, "/DISABLE"]):
                    self.tasks[name] = False
        return 0

    def installed(self):
        return patch.multiple("startup.registration", _run=self.run, _elevated=self.elevated)


class TaskTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(Windows, "_scheduler", return_value="schtasks")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_one_prompt_disables_only_the_old_task(self):
        for codec in ("latin-1", "utf-16"):
            for names in ((OLD,), ("\\Meine Tools" + OLD,), (OLD, "\\RX9070XT_SweetSpot_AutoApply")):
                with self.subTest(codec=codec, names=names):
                    scheduler = Scheduler(*names, codec=codec)
                    with scheduler.installed():
                        with self.assertRaises(LegacyStartup):
                            Windows().check_legacy()
                        Windows().replace_legacy(42)
                        Windows().check_legacy()
                        Windows().replace_legacy(42)
                    self.assertEqual(len(scheduler.prompts), len(names))
                    self.assertTrue(all(row[0] == "schtasks" and row[2] == 42 for row in scheduler.prompts))
                    self.assertTrue(scheduler.tasks["\\Other"])

    def test_no_prompt_without_an_old_task(self):
        scheduler = Scheduler()
        with scheduler.installed():
            Windows().replace_legacy()
        self.assertEqual(scheduler.prompts, [])

    def test_declined_failed_or_unreadable_is_never_reported_as_replaced(self):
        for scheduler, error in ((Scheduler(OLD, consent=False), Declined), (Scheduler(OLD, effective=False), RuntimeError)):
            with scheduler.installed(), self.assertRaises(error):
                Windows().replace_legacy()
            self.assertTrue(scheduler.tasks[OLD])
        scheduler = Scheduler(OLD)
        scheduler.tasks[OLD] = False
        scheduler.unreadable.add(OLD)
        with scheduler.installed(), self.assertRaises(LegacyStartup):
            Windows().check_legacy()

    def test_disabled_trigger_alone_does_not_count_as_switched_off(self):
        scheduler = Scheduler(OLD)
        with scheduler.installed():
            self.assertEqual(Windows().legacy_tasks(), [OLD])


class ServiceTests(unittest.TestCase):
    ACTIVE = b"LoadState=loaded\nActiveState=active\nUnitFileState=enabled"
    OFF = b"LoadState=loaded\nActiveState=inactive\nUnitFileState=disabled"

    def test_polkit_switches_the_service_off(self):
        for code, states, error in ((0, [self.ACTIVE, self.OFF], None), (126, [self.ACTIVE], Declined),
                                    (0, [self.ACTIVE, self.ACTIVE], LegacyStartup)):
            shown = [subprocess.CompletedProcess([], 0, state) for state in states]
            with patch("startup.registration._run", side_effect=shown), \
                    patch("startup.registration.subprocess.run", return_value=subprocess.CompletedProcess([], code)) as run:
                if error:
                    with self.assertRaises(error):
                        Linux.replace_legacy()
                else:
                    Linux.replace_legacy()
                self.assertEqual(run.call_args.args[0][1:], ["/usr/bin/systemctl", "disable", "--now", "rdna4-sweetspot.service"])


class ManagerTests(unittest.TestCase):
    def test_every_other_condition_is_settled_before_the_old_task_is_touched(self):
        device = replace(Backend(4).describe(), uid="test-board")
        info = {"vendor": 4098, "device_id": 123, "driver": 1, "pci_bus": device.bus}
        with tempfile.TemporaryDirectory() as folder:
            entry = Linux()
            entry.path = Path(folder) / "unit.desktop"
            with patch("startup.desktop", return_value=entry), \
                    patch.object(entry, "check_legacy", side_effect=LegacyStartup("old")):
                manager = Manager(folder)
                with self.assertRaises(LegacyStartup):
                    manager.enable(device, {"uv": -40}, info, active=True)
                self.assertFalse(manager.path.exists() or manager.owner.exists() or entry.path.exists())
                entry.path.write_text("foreign")
                with self.assertRaisesRegex(RuntimeError, "Abweichender"):
                    manager.enable(device, {"uv": -40}, info, active=True)

    def test_controller_marks_the_error(self):
        controller = Controller(mock=4)
        try:
            controller.report("error", "startup_on", LegacyStartup("old"))
            while (event := controller.events.get(timeout=5))["kind"] != "error":
                pass
            self.assertEqual(event["error_code"], "legacy_startup")
        finally:
            controller.close()
            controller.thread.join(5)


class Worker:
    mock = None

    def __init__(self):
        self.events, self.sent = queue.Queue(), []

    def submit(self, action, **kwargs):
        self.sent.append(action)
        return True

    def stop(self):
        pass


@unittest.skipIf(not tk, "No Tk available")
class WindowTests(unittest.TestCase):
    def setUp(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.worker = Worker()
        self.app = Dashboard(root, self.worker, language=Language(False, code="de"))
        self.addCleanup(self.release)
        self.app.dispatch(dict(kind="device", device=Backend(4).describe(), mock=False))
        self.app.dispatch(dict(kind="busy", active=False, applied=True))

    def release(self):
        self.app.root.after_cancel(self.app.timer)
        self.app.root.destroy()

    def refuse(self):
        self.app.dispatch(dict(kind="error", action="startup_on", error_code="legacy_startup", applied=True,
                               message="Alter SweetSpot-Autostart noch aktiv. Autostart erneut aktivieren, um ihn zu ersetzen."))
        self.app.dispatch(dict(kind="busy", active=False, applied=True))

    def settle(self, stage):
        end = time.monotonic() + 5
        while self.app.stage != stage and time.monotonic() < end:
            self.app.root.update()
            time.sleep(.01)
        self.assertEqual(self.app.stage, stage)

    def desktop(self, failure=None):
        return patch("ui.library.desktop", return_value=type("Entry", (), {
            "replace_legacy": staticmethod(lambda window: (_ for _ in ()).throw(failure) if failure else None)}))

    def test_old_startup_is_replaced_without_a_second_click(self):
        a = self.app
        a.replaced = False
        a.submit("startup_on")
        with self.desktop():
            self.refuse()
            self.settle("In Arbeit")
        self.assertEqual(self.worker.sent, ["startup_on", "startup_on"])
        # The second refusal is an error, never another prompt.
        with patch("ui.dashboard.replace_startup") as again:
            self.refuse()
            again.assert_not_called()
        self.assertEqual(a.tone, "error")

    def test_declined_prompt_changes_nothing(self):
        a = self.app
        a.submit("startup_on")
        with self.desktop(Declined("Abfrage abgelehnt. Der bisherige Autostart bleibt unverändert.")):
            self.refuse()
            end = time.monotonic() + 5
            while a.tone != "warning" and time.monotonic() < end:
                a.root.update()
                time.sleep(.01)
        self.assertIn("abgelehnt", a.message)
        self.assertEqual(self.worker.sent, ["startup_on"])
        self.assertTrue(a.active)

    def test_failure_is_reported(self):
        self.app.submit("startup_on")
        with self.desktop(RuntimeError("Alter Autostart ließ sich nicht abschalten.")):
            self.refuse()
            self.settle("Fehler")
        self.assertEqual(self.worker.sent, ["startup_on"])

    def test_simulation_never_reaches_the_system(self):
        self.app.mock = True
        self.app.submit("startup_on")
        with patch("ui.library.desktop", side_effect=AssertionError("simulation crossed the OS boundary")):
            self.refuse()
        self.assertEqual(self.app.tone, "error")


if __name__ == "__main__":
    unittest.main()

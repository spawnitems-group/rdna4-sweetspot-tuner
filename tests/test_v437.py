"""4.3.7 regressions: Windows ends the desktop session while a profile is active. No real shutdown, no driver."""
import contextlib
import json
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

import _isolate  # noqa: F401
import test_startup
from backends.mock import Backend
from engine.controller import Controller
from engine.guard import Guardian
from ui import signout


class SignOutTests(unittest.TestCase):
    base = test_startup.TestManager
    setUp, enable = base.setUp, base.enable
    wait_idle = staticmethod(base.wait_idle)

    @contextlib.contextmanager
    def controller(self, hw, **options):
        with patch("engine.controller.TemporaryDirectory") as tmp:
            tmp.return_value.name = str(self.directory)
            controller = Controller(gpu="mock-3", mock=3, factory=lambda *_: hw, **options)
            try:
                yield controller
            finally:
                controller.close()
                controller.thread.join(5)
                self.assertFalse(controller.thread.is_alive())

    def phase(self):
        return self.manager.status(self.device)["phase"]

    def backup(self):
        files = list(self.directory.glob("*.pending"))
        return json.loads(files[0].read_text(encoding="utf-8"))["phase"] if files else None

    def signed_in(self, hw):
        controller = self.controller(hw, login=True)
        login = controller.__enter__()
        self.addCleanup(controller.__exit__, None, None, None)
        events = self.wait_idle(login)
        self.assertTrue(login.session.active, events)
        return login

    def leave(self, login, **how):
        login.sign_out()
        login.close(**how)
        login.thread.join(5)
        self.assertFalse(login.thread.is_alive())

    def test_shutdown_leaves_the_card_alone_and_the_next_login_continues(self):
        self.enable()
        hw = Backend(3)
        before = dict(hw.values)
        login = self.signed_in(hw)
        tuned = dict(hw.values)
        self.assertNotEqual(tuned, before)
        with patch.object(hw, "restore", side_effect=RuntimeError("0xC0000142")), patch.object(hw, "reset") as reset:
            self.leave(login)
            reset.assert_not_called()
        self.assertEqual((self.backup(), self.phase(), hw.values), ("ended", "ready", tuned))
        self.assertFalse([e for e in list(login.events.queue) if e["kind"] == "closed" and e["error"]])
        with self.controller(hw, login=True) as again:
            events = self.wait_idle(again)
            self.assertTrue(any("bei aktivem Profil beendet" in e.get("message", "") for e in events))
            self.assertFalse([e for e in events if e["kind"] == "error"])
            self.assertTrue(again.session.active)
            self.assertEqual(hw.values, tuned)
        self.assertEqual((self.backup(), self.phase(), hw.values), (None, "ready", before))

    def test_window_may_disappear_before_its_answer(self):
        self.enable()
        self.leave(self.signed_in(Backend(3)), disconnected=True)
        self.assertEqual((self.backup(), self.phase()), ("ended", "ready"))

    def test_lost_window_without_sign_out_still_pauses(self):
        self.enable()
        login = self.signed_in(Backend(3))
        login.close(disconnected=True)
        login.thread.join(5)
        self.assertEqual((self.backup(), self.phase()), (None, "paused"))

    def test_lost_driver_client_counts_again_after_a_cancelled_shutdown(self):
        self.enable()
        hw = Backend(3)
        login = self.signed_in(hw)
        login.sign_out()
        hw.fault = "reset"
        login.idle(True)
        self.assertTrue(login.session.active)
        self.assertEqual(self.phase(), "interrupted")  # Running, seen from another manager.
        login.sign_out(False)
        deadline = time.monotonic() + 6
        while login.session.active and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertFalse(login.session.active)
        login.close()
        login.thread.join(5)
        self.assertEqual((self.backup(), self.phase()), (None, "paused"))

    def test_open_question_does_not_stop_monitoring_for_good(self):
        self.enable()
        login = self.signed_in(Backend(3))
        login.sign_out()
        login.signout_until = time.monotonic() - 1
        login.idle(True)
        self.assertFalse(login.signout.is_set())

    def test_shutdown_during_a_test_rejects_nothing(self):
        hw = Backend(3)
        before = dict(hw.values)
        started = threading.Event()
        probe = hw.probe

        def slow(*args, **kwargs):
            if hw.values != before:
                started.set()
                time.sleep(.05)
            return probe(*args, **kwargs)

        hw.probe = slow
        with self.controller(hw) as c:
            self.wait_idle(c)
            c.submit("apply", values=self.values)
            self.assertTrue(started.wait(10))
            c.sign_out()
            self.wait_idle(c)
            self.assertEqual(self.backup(), "ended")
            self.assertFalse(c.session.archive.blocked)
            c.sign_out(False)  # Another program kept Windows running.
            self.wait_idle(c)
            self.assertEqual((self.backup(), hw.values), (None, before))

    def test_only_the_window_restores_on_its_own(self):
        self.enable()
        hw = Backend(3)
        before = dict(hw.values)
        self.leave(self.signed_in(hw))
        with self.controller(hw) as console:
            events = self.wait_idle(console)
            self.assertTrue(any(e["kind"] == "error" and e["action"] == "recovery" for e in events))
            self.assertEqual(self.backup(), "ended")
            console.submit("diagnose", path=str(self.directory / "report.json"))
            self.wait_idle(console)
        with self.controller(hw, resume=True) as window:
            self.assertFalse([e for e in self.wait_idle(window) if e["kind"] == "error"])
            self.assertFalse(window.session.active)
        self.assertEqual((self.backup(), hw.values), (None, before))

    def test_changed_backup_stays_locked(self):
        self.enable()
        hw = Backend(3)
        self.leave(self.signed_in(hw))
        path = next(self.directory.glob("*.pending"))
        data = json.loads(path.read_text(encoding="utf-8"))
        for broken in ({k: data[k] for k in ("gpu", "snapshot", "phase")}, {**data, "checksum": "0" * 64}):
            path.write_text(json.dumps(broken), encoding="utf-8")
            with patch.object(hw, "restore") as restore, self.controller(hw, login=True) as again:
                self.assertTrue(any(e["kind"] == "error" and e["action"] == "recovery" for e in self.wait_idle(again)))
                self.assertFalse(again.session.active)
                restore.assert_not_called()


class ReceiverTests(unittest.TestCase):
    def receiver(self):
        shell = object.__new__(signout._Windows)
        shell.controller, shell.forward = Mock(), Mock(return_value=7)
        return shell, shell.controller

    def test_question_end_and_cancelled_shutdown(self):
        shell, controller = self.receiver()
        self.assertEqual(shell._receive(0, signout.QUERY, 0, 0, 1, 0), 1)
        controller.sign_out.assert_called_once_with(True)
        controller.close.assert_not_called()
        shell._receive(0, signout.END, 0, 0, 1, 0)
        controller.sign_out.assert_called_with(False)
        controller.close.assert_not_called()
        shell._receive(0, signout.END, 1, 0, 1, 0)
        controller.sign_out.assert_called_with(True)
        controller.close.assert_called_once_with()
        controller.thread.join.assert_called_once_with(shell.WAIT)
        self.assertEqual(shell._receive(0, 0x000F, 0, 0, 1, 0), 7)

    def test_a_failure_never_blocks_windows(self):
        shell, controller = self.receiver()
        controller.sign_out.side_effect = OSError
        self.assertEqual(shell._receive(0, signout.QUERY, 0, 0, 1, 0), 1)
        self.assertEqual(shell._receive(0, signout.END, 1, 0, 1, 0), 0)

    def test_guardian_passes_the_question_on(self):
        guardian = Guardian(mock=3)
        try:
            while guardian.events.get(timeout=30)["kind"] != "busy" or guardian.busy:
                pass
            shell, _ = self.receiver()
            shell.controller = guardian
            shell._receive(0, signout.QUERY, 0, 0, 1, 0)
            shell._receive(0, signout.END, 1, 0, 1, 0)
            self.assertFalse(guardian.thread.is_alive())
        finally:
            guardian.close()
            guardian.thread.join(10)
        self.assertEqual(guardian.process.exitcode, 0)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_real_window_messages(self):
        import ctypes
        from ctypes import wintypes
        controller = Mock()
        receiver = signout.watch(controller)
        self.assertIsNotNone(receiver)
        try:
            send = signout._bind(ctypes.WinDLL("user32.dll"), "SendMessageW", ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                 ctypes.c_size_t, ctypes.c_ssize_t)
            self.assertEqual(send(receiver.hwnd, signout.QUERY, 0, 0), 1)
            controller.sign_out.assert_called_once_with(True)
            send(receiver.hwnd, signout.END, 1, 0)
            controller.close.assert_called_once_with()
        finally:
            receiver.close()

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_hardware_owner_outlasts_the_window(self):
        code = ("import ctypes; from engine import guard; guard._outlast_window(); a, b = ctypes.c_ulong(), ctypes.c_ulong(); "
                "ctypes.windll.kernel32.GetProcessShutdownParameters(ctypes.byref(a), ctypes.byref(b)); print(a.value, b.value)")
        output = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(output.stdout.split(), ["256", "0"], output.stderr)


if __name__ == "__main__":
    unittest.main()

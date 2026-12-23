"""4.3.6 regressions: the start check after a real reboot. No real event log, driver or load."""
import re
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import _isolate  # noqa: F401
import test_startup
from backends.windows import events
from engine import precheck
from engine.search import Unstable
from engine.session import Session

OLD = [f"0f8fad5b-d9cb-469f-a165-7086772895{n:02d}" for n in range(35)]
NEW = "7c9e6679-7425-40de-944b-e07fc1f90ae7"


class Log:
    """Application log with (time, report id) rows, as Windows Error Reporting writes them."""

    def __init__(self, *rows):
        self.rows, self.scans = list(rows), 0

    def reports(self, when):
        operator, start = re.fullmatch(r"(<|>=) '(.+)'", when).groups()
        self.scans += operator == "<"
        return {name for time, name in self.rows if (time < start if operator == "<" else time >= start)}


class ReplayTests(unittest.TestCase):
    def setUp(self):
        events._known = None
        self.addCleanup(setattr, events, "_known", None)

    def check(self, log, start):
        with patch.object(events, "_reports", log.reports):
            return events._timeout(start)

    def test_reports_logged_again_after_the_boot_are_old(self):
        # 23 December: 35 pending reports appeared again 23 to 29 s after the boot.
        log = Log(*(("2026-12-22T01:17", name) for name in OLD), *(("2026-12-23T10:37:33", name) for name in OLD))
        self.assertFalse(self.check(log, "2026-12-23T10:37:16"))
        self.assertEqual(log.scans, 1)

    def test_a_new_timeout_counts_until_it_leaves_the_period(self):
        log = Log(("2026-12-22T01:17", OLD[0]), ("2026-12-23T10:37:33", OLD[0]), ("2026-12-23T10:37:40", NEW))
        self.assertTrue(self.check(log, "2026-12-23T10:37:16"))
        self.assertTrue(self.check(log, "2026-12-23T10:37:30"))
        self.assertFalse(self.check(log, "2026-12-23T10:38:16"))
        log.rows.append(("2026-12-23T11:05:00", NEW))
        self.assertFalse(self.check(log, "2026-12-23T11:04:30"))

    def test_monitoring_does_not_read_the_whole_log_again(self):
        log = Log(("2026-12-22T01:17", OLD[0]))
        for second in range(10, 40):
            self.assertFalse(self.check(log, f"2026-12-23T10:37:{second}"))
        log.rows.append(("2026-12-23T10:37:39", OLD[0]))
        self.assertFalse(self.check(log, "2026-12-23T10:37:39"))
        self.assertEqual(log.scans, 1)

    def test_report_id_comes_from_the_event_data(self):
        xml = ("<Event><System><Provider Name='Windows Error Reporting'/><EventID>1001</EventID><EventRecordID>51234</EventRecordID>"
               "<Correlation ActivityID='{11111111-2222-3333-4444-555555555555}'/></System><EventData><Data>0</Data>"
               "<Data>LiveKernelEvent</Data><Data>141</Data><Data>%s</Data></EventData></Event>")
        self.assertEqual(events._report_id(xml % NEW.upper()), NEW)
        self.assertEqual(events._report_id(xml % ("{" + NEW + "}")), NEW)
        self.assertEqual(events._report_id(xml % ""), "record 51234")


class CalmTests(unittest.TestCase):
    """Programs started after sign-in must not end the start check."""

    def wait(self, programs, busy=lambda now: 0):
        now = [1000.0]
        session = Session.__new__(Session)
        session.background, session.next_scan = programs(0), 0
        session.stop = SimpleNamespace(wait=lambda seconds: now.__setitem__(0, now[0] + seconds), is_set=threading.Event().is_set)
        session.emit = lambda *_, **__: None
        session.progress = lambda *_: None
        session.watch = lambda *_: {"busy_pct": busy(now[0] - 1000)}
        with patch("engine.session.time.monotonic", lambda: now[0]), \
                patch.object(precheck, "check", lambda emit: programs(now[0] - 1000)):
            session.calm()
        return now[0] - 1000, session

    def test_quiet_desktop_waits_twenty_seconds(self):
        self.assertAlmostEqual(self.wait(lambda now: frozenset())[0], 20, delta=2)

    def test_late_program_becomes_part_of_the_background(self):
        waited, session = self.wait(lambda now: frozenset(("ollama",)) if now >= 14 else frozenset())
        self.assertEqual(session.background, {"ollama"})
        self.assertAlmostEqual(waited, 35, delta=4)

    def test_busy_gpu_and_the_limit(self):
        self.assertAlmostEqual(self.wait(lambda now: frozenset(), lambda now: 60 if now < 40 else 3)[0], 60, delta=3)
        self.assertAlmostEqual(self.wait(lambda now: frozenset(), lambda now: 60)[0], 180, delta=2)


class LoginTests(unittest.TestCase):
    """A failed precondition keeps the approved profile, a failed test does not."""
    base = test_startup.TestManager
    setUp, enable, simulated_controller = base.setUp, base.enable, base.simulated_controller
    wait_idle = staticmethod(base.wait_idle)

    def outcome(self, target, failure):
        self.enable()
        with patch(target, side_effect=failure), self.simulated_controller(login=True) as login:
            events = self.wait_idle(login)
            self.assertTrue(any(e["kind"] == "error" and e["action"] == "login" for e in events))
            self.assertFalse(login.session.active)
            self.assertEqual(login.session.hw.values, login.session.hw.factory)
        return self.manager.status(self.device)["phase"]

    def test_precondition_keeps_the_grant(self):
        self.assertEqual(self.outcome("backends.mock.Backend.check_health", RuntimeError("GPU-Timeout")), "ready")
        self.assertEqual(self.manager.begin(self.device), self.values)

    def test_failed_test_pauses(self):
        self.assertEqual(self.outcome("backends.mock.Backend.probe", RuntimeError("GPU-Hang")), "paused")

    def test_known_unstable_values_pause(self):
        self.assertEqual(self.outcome("engine.session.Session.prepare_ai", Unstable("known", "known")), "paused")


if __name__ == "__main__":
    unittest.main()

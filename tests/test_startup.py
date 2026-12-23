"""Opt-in desktop integration tests. No real startup folder, registry or task scheduler."""
import contextlib
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backends.mock import Backend
from engine.controller import Controller
from startup import Manager, safer
from startup.registration import LegacyStartup, Linux, Windows


class Registry:
    HKEY_CURRENT_USER, KEY_SET_VALUE, REG_SZ = 10, 11, 12

    def __init__(self):
        self.items = {}

    def OpenKey(self, root, key, *_):
        if root != self.HKEY_CURRENT_USER or key != Windows.key:
            raise AssertionError("Unexpected registry location")
        return contextlib.nullcontext(key)

    CreateKeyEx = OpenKey

    def QueryValueEx(self, key, name):
        if name not in self.items:
            raise FileNotFoundError
        return self.items[name]

    def SetValueEx(self, key, name, _, kind, data):
        self.items[name] = (data, kind)

    def DeleteValue(self, key, name):
        del self.items[name]


class TestDesktop(unittest.TestCase):
    def test_windows_user_only_and_bound_removal(self):
        registry = Registry()
        with patch.dict(sys.modules, {"winreg": registry}):
            windows = Windows()
            args = [r"D:\Apps\Example User\SweetSpot.exe", "--login"]
            command = windows.render(args)
            self.assertEqual(command, r'"D:\Apps\Example User\SweetSpot.exe" --login')
            windows.install(command)
            self.assertEqual(registry.items, {Windows.name: (command, registry.REG_SZ)})
            windows.install(command)
            with self.assertRaises(RuntimeError):
                windows.remove("other")
            self.assertEqual(windows.current(), command)
            windows.remove(command)
            self.assertIsNone(windows.current())
            windows.remove(command)
            for path in ("x" * 261, "bad\narg", 'bad"arg'):
                with self.assertRaises(ValueError):
                    windows.render([path])

    def test_linux_desktop_in_temp_dir_and_special_chars(self):
        with tempfile.TemporaryDirectory() as td:
            linux = Linux()
            linux.path = Path(td) / "mock" / "entry.desktop"
            command = linux.render(["/usr/bin/python3", '/data/x y/"a$foo%u"/sweetspot.py', "--login"])
            self.assertIn(r'Exec="/usr/bin/python3" "/data/x y/\\"a\\$foo%%u\\"/sweetspot.py" "--login"', command)
            linux.install(command)
            self.assertEqual(linux.current(), command)
            with self.assertRaises(RuntimeError):
                linux.install("other")
            with self.assertRaises(RuntimeError):
                linux.remove("other")
            linux.remove(command)
            self.assertFalse(linux.path.exists())
            with self.assertRaises(ValueError):
                linux.render(["/path/injected\nExec=bad"])

    @patch("startup.registration.Windows._scheduler", return_value="mock")
    @patch("startup.registration._run")
    def test_conflicting_legacy_windows_tasks(self, run, scheduler):
        for task in Windows.legacy:
            run.return_value = subprocess.CompletedProcess([], 0, f'"{task.upper()}","state"'.encode())
            with self.assertRaises(LegacyStartup):
                Windows().check_legacy()
            run.return_value = subprocess.CompletedProcess([], 0, f'"\\Tuner{task}","state"'.encode("utf-16"))
            with self.assertRaises(LegacyStartup):
                Windows().check_legacy()
        run.return_value = subprocess.CompletedProcess([], 0, b'"\\Other","state"')
        Windows().check_legacy()
        run.return_value = subprocess.CompletedProcess([], 1, b"")
        with self.assertRaises(RuntimeError):
            Windows().check_legacy()

    @patch("startup.registration._run")
    def test_conflicting_legacy_linux_service(self, run):
        for output in (b"LoadState=loaded\nActiveState=active\nUnitFileState=disabled",
                       b"LoadState=loaded\nActiveState=inactive\nUnitFileState=enabled",
                       b"", b"LoadState=loaded\nActiveState=failed"):
            run.return_value = subprocess.CompletedProcess([], 0, output)
            with self.assertRaises(RuntimeError):
                Linux.check_legacy()
        run.return_value = subprocess.CompletedProcess([], 0, b"LoadState=not-found\nActiveState=inactive\nUnitFileState=")
        Linux.check_legacy()


class TestManager(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.device = Backend(3).describe()
        self.values = {"uv": -60, "vram": 2598, "power": -5, "clock": 2500}
        self.info = {"vendor": 4098, "device_id": 123, "driver": 1, "pci_bus": self.device.bus}
        self.manager = Manager(self.directory, simulated=True)

    def enable(self):
        self.manager.enable(self.device, self.values, self.info)

    @staticmethod
    def wait_idle(controller):
        events = []
        while True:
            event = controller.events.get(timeout=5)
            events.append(event)
            if event["kind"] == "busy" and not event["active"]:
                return events

    @contextlib.contextmanager
    def simulated_controller(self, login=False, gpu="mock-3"):
        # Keep a single private simulated app directory across two controller lifetimes.
        with patch("engine.controller.TemporaryDirectory") as tmp:
            tmp.return_value.name = str(self.directory)
            controller = Controller(gpu=gpu, mock=3, login=login)
            try:
                yield controller
            finally:
                controller.close()
                controller.thread.join(5)
                self.assertFalse(controller.thread.is_alive())

    def test_controller_first_activation_clean_close_and_disconnected_login(self):
        with self.simulated_controller() as initial:
            self.wait_idle(initial)
            self.assertTrue(initial.submit("apply", values=self.values, safety="stable", goal="quiet"))
            self.wait_idle(initial)
            self.assertTrue(initial.submit("startup_on"))
            self.wait_idle(initial)
            self.assertEqual(self.manager.status(self.device)["phase"], "interrupted")
        self.assertEqual(self.manager.status(self.device)["phase"], "ready")
        with self.simulated_controller(login=True) as login:
            events = self.wait_idle(login)
            self.assertTrue(any(e["kind"] == "result" and e["action"] == "login" and e["applied"] for e in events), events)
            self.assertEqual((login.session.options.goal, login.session.options.safety), ("quiet", "stable"))
            login.close(disconnected=True)
        self.assertEqual(self.manager.status(self.device)["phase"], "paused")

    def test_controller_changed_driver_runs_full_validation(self):
        self.manager.enable(self.device, self.values, {**self.info, "driver": 2}, safety="stable")
        with self.simulated_controller(login=True) as login:
            events = self.wait_idle(login)
            self.assertTrue(any(e["kind"] == "result" and e["action"] == "login" for e in events), events)
            self.assertTrue(any(r.get("stage") == "suite" and r["requested_s"] >= 180 for r in login.session.records))
        self.manager.begin(self.device)
        self.assertFalse(self.manager.verify(self.device, self.info))

    def test_controller_refuses_selector_alias_before_login(self):
        self.enable()
        with self.simulated_controller(login=True, gpu="bus:47") as login:
            events = self.wait_idle(login)
            self.assertTrue(any(e["kind"] == "error" and e["action"] == "login" for e in events))
            self.assertFalse(login.session.active)
            self.assertFalse(login.session.journal.path.exists())
            self.assertEqual(login.session.hw.values, login.session.hw.factory)
        self.assertEqual(self.manager.status(self.device)["phase"], "ready")

    def test_controller_failed_restore_cannot_rearm_login(self):
        self.enable()
        with self.simulated_controller(login=True) as login:
            self.wait_idle(login)
            self.assertTrue(login.session.active)
            login.session.hw.fault = "restore"
            self.assertTrue(login.submit("restore"))
            events = self.wait_idle(login)
            self.assertTrue(any(e["kind"] == "error" for e in events))
        self.assertFalse(self.manager.status(self.device)["enabled"])
        with self.assertRaises(RuntimeError):
            self.manager.begin(self.device)

    def test_controller_shutdown_rollback_failure_remains_latched(self):
        self.enable()
        with self.simulated_controller(login=True) as login:
            self.wait_idle(login)
            self.assertTrue(login.session.active)
            login.session.hw.fault = "restore"
        self.assertFalse(self.manager.status(self.device)["enabled"])
        with self.assertRaises(RuntimeError):
            self.manager.begin(self.device)

    def test_controller_shutdown_after_opt_out_keeps_registration_disabled(self):
        self.enable()
        with self.simulated_controller(login=True) as login:
            self.wait_idle(login)
            self.assertTrue(login.session.active)
            self.assertTrue(login.submit("startup_off"))
            self.wait_idle(login)
            self.assertTrue(login.session.active)
        self.assertEqual(self.manager.status(self.device)["phase"], "disabled")

    def test_nested_fan_arguments_cannot_mutate_the_approved_profile(self):
        points = [list(pair) for pair in self.device.fan]
        original = points[0][1]
        self.manager.enable(self.device, {**self.values, "fan": points}, self.info)
        points[0][1] += 1
        loaded = self.manager.begin(self.device)
        self.assertEqual(loaded["fan"][0][1], original)
        loaded["fan"][0][1] += 2
        self.manager.finish()
        self.assertEqual(self.manager.begin(self.device)["fan"][0][1], original)

    def test_linked_state_never_authorizes_a_login(self):
        self.enable()
        alias = self.directory / "another.state"
        os.link(self.manager.path, alias)
        self.assertFalse(self.manager.status(self.device)["enabled"])
        with self.assertRaises(ValueError):
            self.manager.begin(self.device)
        self.manager.disable()
        self.assertEqual(json.loads(alias.read_text())["data"]["phase"], "ready")

    def test_linux_manual_fan_login_rejected_before_registration(self):
        desktop = Linux()
        desktop.path = self.directory / "unit.desktop"
        card = replace(self.device, uid="test-board")
        with patch("startup.desktop", return_value=desktop), patch.object(desktop, "check_legacy") as check:
            manager = Manager(self.directory)
            with self.assertRaisesRegex(RuntimeError, "Lüftermodus"):
                manager.enable(card, {**self.values, "fan": card.fan}, self.info, active=True)
            check.assert_not_called()
            self.assertIsNone(desktop.current())

    def test_existing_fan_grant_is_blocked_if_fan_restore_is_no_longer_supported(self):
        desktop = Linux()
        desktop.path = self.directory / "unit.desktop"
        card = replace(self.device, uid="test-board")
        with patch("startup.desktop", return_value=desktop), patch.object(desktop, "check_legacy"):
            manager = Manager(self.directory)
            with patch.object(desktop, "manual_fan_login", True):
                manager.enable(card, {**self.values, "fan": card.fan}, self.info)
            self.assertEqual(manager.status(card)["phase"], "blocked")
            with self.assertRaisesRegex(RuntimeError, "Lüftermodus"):
                manager.begin(card)
            manager.disable()
            self.assertIsNone(desktop.current())

    @patch("startup.desktop", side_effect=AssertionError("mock crossed OS boundary"))
    def test_simulation_and_clean_login(self, _):
        manager = Manager(self.directory, simulated=True)
        self.assertFalse(manager.status(self.device)["enabled"])
        manager.enable(self.device, self.values, self.info)
        self.assertTrue(manager.status(self.device)["enabled"])
        self.assertEqual(manager.begin(self.device), self.values)
        self.assertEqual(manager.status(self.device)["phase"], "running")
        self.assertTrue(manager.status(self.device)["enabled"])
        self.assertFalse(manager.verify(self.device, self.info))
        manager.verified(self.device, self.info)
        manager.finish()
        self.assertEqual(manager.status(self.device)["phase"], "ready")
        manager.disable()
        self.assertFalse(manager.status(self.device)["enabled"])
        with self.assertRaises(RuntimeError):
            manager.begin(self.device)

    def test_crash_and_duplicate_login_blocked(self):
        self.enable()
        self.manager.begin(self.device)
        restarted = Manager(self.directory, simulated=True)
        with self.assertRaises(RuntimeError):
            restarted.begin(self.device)
        restarted.finish()
        status = restarted.status(self.device)
        self.assertFalse(status["enabled"])
        self.assertEqual(status["phase"], "interrupted")
        self.assertGreater(status["proposal"]["uv"], self.values["uv"])
        self.assertLess(status["proposal"]["vram"], self.values["vram"])
        with self.assertRaises(RuntimeError):
            restarted.enable(self.device, self.values, self.info)
        restarted.disable()
        with self.assertRaises(RuntimeError):
            self.manager.finish()

    def test_interruption_after_enabling_active_session(self):
        self.manager.enable(self.device, self.values, self.info, active=True)
        self.assertEqual(self.manager.status(self.device)["phase"], "running")
        fresh = Manager(self.directory, simulated=True)
        self.assertEqual(fresh.status(self.device)["phase"], "interrupted")
        with self.assertRaises(RuntimeError):
            fresh.begin(self.device)
        self.assertFalse(fresh.status(self.device)["enabled"])
        self.manager.fail(self.device)
        self.assertEqual(fresh.status(self.device)["phase"], "paused")

    def test_clean_first_session_and_login_preserve_goal_and_duration(self):
        self.manager.enable(self.device, self.values, self.info, active=True, goal="quiet", safety="stable")
        self.manager.finish()
        fresh = Manager(self.directory, simulated=True)
        self.assertEqual(fresh.begin(self.device), self.values)
        self.assertEqual((fresh.goal, fresh.safety), ("quiet", "stable"))
        with self.assertRaises(ValueError):
            self.manager.enable(self.device, self.values, self.info, safety="unchecked")

    def test_changed_limits_force_revalidation_and_new_check_revokes_old_result(self):
        self.enable()
        controls = dict(self.device.controls)
        controls["uv"] = replace(controls["uv"], low=-150)
        changed = replace(self.device, controls=controls)
        self.manager.begin(changed)
        self.assertTrue(self.manager.verify(changed, self.info))
        with self.assertRaises(RuntimeError):
            self.manager.verify(changed, {**self.info, "driver": -1})
        with self.assertRaises(RuntimeError):
            self.manager.verified(changed, self.info)

    def test_moved_program_and_changed_xdg_directory(self):
        desktop = Linux()
        desktop.path = self.directory / "unit.desktop"
        card = replace(self.device, uid="test-board")
        with patch("startup.desktop", return_value=desktop), patch.object(desktop, "check_legacy"):
            manager = Manager(self.directory)
            manager.enable(card, self.values, self.info)
            with patch("startup._argv", return_value=["/other/app", "--gpu", card.uid, "--login"]), self.assertRaises(RuntimeError):
                manager.begin(card)
            original = desktop.path
            desktop.path = self.directory / "other.desktop"
            desktop.path.write_bytes(original.read_bytes())
            with self.assertRaises(RuntimeError):
                manager.begin(card)
            with self.assertRaises(RuntimeError):
                manager.disable()
            self.assertTrue(desktop.path.is_file())
            desktop.path = original
            manager.disable()
            self.assertIsNone(desktop.current())

    def test_interrupted_install_leaves_no_active_foreign_registration(self):
        desktop = Linux()
        desktop.path = self.directory / "unit.desktop"
        card = replace(self.device, uid="test-board")
        original = desktop.install

        def partial(command):
            original(command)
            raise RuntimeError("partial")

        with patch("startup.desktop", return_value=desktop), patch.object(desktop, "check_legacy"), patch.object(desktop, "install", partial):
            manager = Manager(self.directory)
            with self.assertRaisesRegex(RuntimeError, "partial"):
                manager.enable(card, self.values, self.info)
            self.assertFalse(manager.status(card)["enabled"])
            self.assertIsNone(desktop.current())

    def test_replacing_values_inside_a_well_formed_state_does_not_change_the_grant(self):
        self.enable()
        data = self.manager._read()
        data["values"]["uv"] = -100
        self.manager._save(data)
        with self.assertRaises(RuntimeError):
            self.manager.begin(self.device)
        self.assertFalse(self.manager.status(self.device)["enabled"])

    def test_changed_driver_requires_retest_and_explicit_commit(self):
        self.enable()
        self.manager.begin(self.device)
        new = dict(self.info, driver=2)
        self.assertTrue(self.manager.verify(self.device, new))
        with self.assertRaises(RuntimeError):
            self.manager.verified(self.device, self.info)
        self.manager.finish()  # cancelled
        self.manager.begin(self.device)
        self.assertTrue(self.manager.verify(self.device, new))
        self.manager.verified(self.device, new)
        self.manager.finish()
        self.manager.begin(self.device)
        self.assertFalse(self.manager.verify(self.device, new))

    def test_device_substitution_or_timing_changes(self):
        self.enable()
        for device in (replace(self.device, uid="mock-other"), replace(self.device, timing="Fast"),
                       replace(self.device, generation=4), replace(self.device, bus=10)):
            self.assertFalse(self.manager.status(device)["enabled"])
            with self.assertRaises(RuntimeError):
                self.manager.begin(device)
        self.manager.begin(self.device)
        for info in (dict(self.info, device_id=999), dict(self.info, vendor=1),
                     dict(self.info, driver=True), dict(self.info, pci_bus=-1)):
            with self.assertRaises(RuntimeError):
                self.manager.verify(self.device, info)

    def test_monitor_failure_pauses_and_never_automatically_retries(self):
        for login in (False, True):
            self.enable()
            if login:
                self.manager.begin(self.device)
            proposal = self.manager.fail(self.device)
            self.device.validate(proposal)
            self.assertEqual(proposal, {"uv": -44, "vram": 2572, "power": -5, "clock": 2500})
            self.assertEqual(self.manager.status(self.device)["proposal"], proposal)
            self.manager.finish()
            self.assertEqual(self.manager.status(self.device)["phase"], "paused")
            with self.assertRaises(RuntimeError):
                self.manager.begin(self.device)

    def test_corruption_disarms_and_disable_remains_available(self):
        self.enable()
        old = json.loads(self.manager.path.read_text())
        old["data"]["values"]["uv"] = -100
        self.manager.path.write_text(json.dumps(old))
        self.assertFalse(self.manager.status(self.device)["enabled"])
        with self.assertRaises(ValueError):
            self.manager.begin(self.device)
        self.manager.disable()
        self.assertFalse(self.manager.status(self.device)["enabled"])

    def test_no_invented_ram_default(self):
        controls = dict(self.device.controls)
        controls["vram"] = replace(controls["vram"], default=None)
        self.assertNotIn("vram", safer(replace(self.device, controls=controls), self.values))

    def test_opt_in_and_explicit_removal_with_mock_desktop(self):
        # A temporary desktop file stands in for the OS. Never use a real autostart path.
        desktop = Linux()
        desktop.path = self.directory / "entry.desktop"
        card = replace(self.device, uid="test-board")
        with patch("startup.desktop", return_value=desktop), patch.object(desktop, "check_legacy") as check:
            manager = Manager(self.directory)
            self.assertIsNone(desktop.current())
            manager.enable(card, self.values, self.info)
            self.assertIn('"--gpu" "test-board" "--login"', desktop.current())
            check.side_effect = RuntimeError("v3")
            with self.assertRaisesRegex(RuntimeError, "v3"):
                manager.begin(card)
            self.assertEqual(check.call_count, 2)
            manager.path.write_text("invalid")
            manager.disable()
            self.assertIsNone(desktop.current())

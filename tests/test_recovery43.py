"""Offline recovery harness: no actual hardware or startup hooks."""
from dataclasses import replace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from profiles import Journal, atomic, decode_profile, identity, profile_data, read
from tools import simulate_recovery as recovery


class Recovery43(unittest.TestCase):
    def test_family_balance_and_variation(self):
        plan = recovery.plan()
        self.assertEqual((plan["development"], plan["reserved"]), (18_000, 2_000))
        self.assertEqual(len(plan["counts"]), 50)
        self.assertEqual(set(plan["counts"].values()), {360})
        settings = set()
        for index in range(plan["development"]):
            trial = recovery.case(index)
            settings.add((trial.fault, trial.generation, trial.before_uv, trial.before_vram))
        self.assertEqual(len(settings), 18_000)
        self.assertEqual(recovery.case(100), recovery.case(100))

    def test_development_partition(self):
        for index in (-1, 18000, 20000, True, 1.5):
            with self.assertRaises(ValueError):
                recovery.case(index)

    def test_restart_after_write(self):
        with (patch("engine.controller.platform_driver", side_effect=AssertionError),
              patch("startup.desktop", side_effect=AssertionError)):
            for block in (0, 1, 2, 359):
                index = block * len(recovery.FAULTS) + recovery.FAULTS.index("after_write")
                self.assertTrue(recovery.smoke(recovery.case(index)))

    def test_data_injections(self):
        for fault in recovery.FAMILIES["data"]:
            for block in (1, 150, 359):
                with self.subTest(fault=fault, block=block), TemporaryDirectory() as folder:
                    case = recovery.case(block * len(recovery.FAULTS) + recovery.FAULTS.index(fault))
                    self.assertEqual(recovery.data_fault(case, folder),
                                     "profile_blocked" if fault.startswith("profile_") else "pending_blocked")

    def test_interruption_boundaries_and_loss_of_volatile_settings(self):
        explicit = {"after_begin", "before_write", "during_write", "after_write", "during_probe",
                    "after_validation", "active", "before_mark"}
        latched = {"after_mark", "during_restore", "after_restore", "before_clear"}
        self.assertEqual(len(recovery.FAMILIES["loss"]), 16)
        for fault in recovery.FAMILIES["loss"]:
            for block, model in ((0, "process"), (359, "power")):
                with self.subTest(fault=fault, model=model), TemporaryDirectory() as folder:
                    case = recovery.case(block * len(recovery.FAULTS) + recovery.FAULTS.index(fault))
                    result = "explicit_restore" if fault in explicit else (
                        "replay_blocked" if fault in latched else "clean_restart")
                    self.assertEqual(recovery.process_loss(case, folder), model + "_" + result)

    def test_interruption_inside_each_hardening_load(self):
        for tick in range(6):
            with self.subTest(stage=tick), TemporaryDirectory() as folder:
                case = replace(recovery.case(recovery.FAULTS.index("during_probe")), tick=tick)
                self.assertEqual(recovery.process_loss(case, folder), "process_explicit_restore")

    def test_oracle_detects_missing_journal_before_a_partial_write(self):
        with TemporaryDirectory() as folder, patch.object(Journal, "begin", return_value=None):
            case = recovery.case(recovery.FAULTS.index("during_write"))
            with self.assertRaisesRegex(AssertionError, "pending state"):
                recovery.process_loss(case, folder)

    def test_watchdog_load_and_live_monitor(self):
        for fault in recovery.FAMILIES["watch"]:
            for block in (0, 1):
                with self.subTest(fault=fault, block=block), TemporaryDirectory() as folder:
                    case = replace(recovery.case(block * 50 + recovery.FAULTS.index(fault)), tick=8)
                    active = block and fault not in ("hang", "cancel")
                    self.assertEqual(recovery.watch_fault(case, folder),
                                     "monitor_restored" if active else "test_restored")

    def test_alarm_inside_file_access_and_client_disconnect(self):
        for action in ("diagnose", "history", "measurements", "disconnect"):
            with self.subTest(action=action), patch("startup.desktop", side_effect=AssertionError):
                case = recovery.case(recovery.FAULTS.index("tdr"))
                self.assertEqual(recovery.monitored_io(case, action), action + "_restored")

    def test_timeout_aborted_service_and_stale_sensor_are_separate_failures(self):
        case = recovery.case(50 + recovery.FAULTS.index("sensor_exception"))
        for tick in (1, 2, 3, 4):
            with self.subTest(tick=tick), TemporaryDirectory() as folder:
                self.assertEqual(recovery.watch_fault(replace(case, tick=tick), folder), "monitor_restored")

    def test_restore_failure_fallback_and_lockout(self):
        expected = {"disk_full_begin": "begin_blocked", "partial_write": "exact_rollback",
                    "readback_mismatch": "factory_fallback", "restore_failure": "factory_fallback",
                    "disk_full_report": "exact_rollback", "disk_full_mark": "exact_rollback",
                    "clear_failure": "cleanup_blocked", "reset_failure": "double_failure_blocked"}
        self.assertEqual(set(expected), set(recovery.FAMILIES["recovery"]))
        for fault, result in expected.items():
            for tick in (0, 1):
                with self.subTest(fault=fault, tick=tick), TemporaryDirectory() as folder:
                    case = replace(recovery.case(recovery.FAULTS.index(fault)), tick=tick)
                    self.assertEqual(recovery.recovery_fault(case, folder), result)

    def test_simulated_login_owner_move_change_and_revalidation(self):
        results = {"driver_changed": "driver_revalidated", "login_failed": "login_failed_paused",
                   "login_disconnect": "login_disconnect_paused"}
        with patch("startup.desktop", side_effect=AssertionError):
            for fault in recovery.FAMILIES["login"]:
                for tick in (2, 91):
                    with self.subTest(fault=fault, tick=tick), TemporaryDirectory() as folder:
                        case = replace(recovery.case(recovery.FAULTS.index(fault)), tick=tick)
                        expected = results.get(fault, "login_blocked")
                        if fault == "owner_corrupt" and tick % 2:
                            expected = "user_blocked"
                        self.assertEqual(recovery.login_fault(case, folder), expected)

    def test_campaign_refuses_outside_development_blocks(self):
        with patch.object(recovery, "_exercise", side_effect=AssertionError):
            for blocks in (0, -1, 361, True):
                with self.assertRaises(ValueError):
                    recovery.campaign(blocks)

    def test_default_and_development_commands_cannot_select_reserved_cases(self):
        with (patch.object(recovery, "holdout", side_effect=AssertionError),
              patch.object(recovery, "plan", return_value={}) as plan,
              patch.object(recovery, "campaign", return_value={}) as campaign,
              patch("builtins.print")):
            self.assertEqual(recovery.main([]), 0)
            plan.assert_called_once_with()
            campaign.assert_not_called()
            self.assertEqual(recovery.main(["--blocks", "360", "--jobs", "4"]), 0)
            campaign.assert_called_once_with(360, 4)

    def test_campaign_counts_failures_without_publishing_local_paths(self):
        with patch.object(recovery, "case", wraps=recovery.case) as cases:
            with patch.dict(recovery.RUNNERS, {key: lambda *args: "simulated" for key in recovery.RUNNERS}):
                def unavailable(*args):
                    raise OSError("private/file")

                recovery.RUNNERS["login"] = unavailable
                report = recovery.campaign(1)
            self.assertEqual(report["executed"], 50)
            self.assertEqual(report["outcomes"], {"simulated": 42, "failed": 8})
            self.assertNotIn("private", str(report))
            self.assertTrue(all(call.args[0] < 50 for call in cases.call_args_list))


class RecoveryJournal(unittest.TestCase):
    def setUp(self):
        self.hw = recovery.case(2).backend()
        self.device = replace(self.hw.describe(), bus=1)
        self.snapshot = self.hw.snapshot()
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.journal = Journal(temp.name, self.device)
        self.addCleanup(self.journal.close)
        self.path = self.journal.path

    def test_legacy_record_upgrades_without_a_second_replay(self):
        atomic(self.path, {"gpu": identity(self.device), "phase": "active", "snapshot": self.snapshot})
        self.assertEqual(self.journal.mark_restoring(self.device), self.snapshot)
        record = read(self.path)
        self.assertEqual(record["phase"], "restoring")
        self.assertIn("checksum", record)
        with self.assertRaises(RuntimeError):
            self.journal.mark_restoring(self.device)

    def test_legacy_invalid_device_or_shape_is_preserved(self):
        record = {"gpu": identity(self.device), "phase": "active", "snapshot": self.snapshot}
        for changes in ({"gpu": {**record["gpu"], "bus": True}}, {"snapshot": {**self.snapshot, "gpu": "twin"}},
                        {"phase": "restoring"}, {"checksum": ""}, {"schema": "unknown"},
                        {"snapshot": {"gpu": self.device.uid, "values": {"uv": False}}}):
            with self.subTest(changes=changes):
                atomic(self.path, {**record, **changes})
                previous = self.path.read_bytes()
                with self.assertRaises(RuntimeError):
                    self.journal.mark_restoring(self.device)
                self.assertEqual(self.path.read_bytes(), previous)

    def test_profile_bool_and_float_must_not_alias_a_pci_bus(self):
        for bus in (True, 1.0):
            profile = profile_data(self.device, {"uv": -5})
            profile["gpu"]["bus"] = bus
            with self.assertRaises(ValueError):
                decode_profile(profile, self.device)

    def test_mode_range_and_grid_block_but_live_values_and_timing_may_change(self):
        self.journal.begin(self.device, self.snapshot)
        uv = self.device.controls["uv"]
        for other in (replace(uv, low=uv.low - 1), replace(uv, step=2),
                      replace(uv, mode="absolute" if uv.mode == "offset" else "offset")):
            with self.assertRaises(RuntimeError):
                self.journal.mark_restoring(replace(self.device, controls={**self.device.controls, "uv": other}))
        updated = replace(self.device, timing="Fast", controls={**self.device.controls,
                          "uv": replace(uv, current=-50, default=None)})
        self.assertEqual(self.journal.mark_restoring(updated), self.snapshot)

    def test_legacy_windows_snapshot_and_linux_fan_metadata(self):
        win = {"version": 2, "uid": self.device.uid, "bus": 1, "values": self.snapshot["values"],
               "models": {k: lim.mode for k, lim in self.device.controls.items()}, "zero": 1, "timing": 1}
        linux = {**self.snapshot, "auto_curve": self.snapshot["values"]["fan"]}
        for saved, current in ((win, self.device), (linux, replace(self.device, fan=()))):
            atomic(self.path, {"gpu": identity(self.device), "phase": "active", "snapshot": saved})
            self.assertEqual(self.journal.mark_restoring(current), saved)

    def test_unwritable_value_in_complete_snapshot_does_not_expand_controls(self):
        limited = replace(self.device, controls={k: v for k, v in self.device.controls.items() if k != "uv"})
        self.journal.begin(limited, self.snapshot)
        self.assertNotIn("uv", read(self.path)["limits"])
        self.assertEqual(self.journal.mark_restoring(limited), self.snapshot)
        self.assertNotIn("uv", limited.controls)

    def test_torn_or_oversized_input_fails_without_exposing_a_snapshot(self):
        for contents in (b"{", b'{"a":1,"a":2}', b"x" * 65537, b"[" * 1500 + b"]" * 1500):
            self.path.write_bytes(contents)
            with self.assertRaises(RuntimeError):
                self.journal.mark_restoring(self.device)
            self.assertEqual(self.path.read_bytes(), contents)

    def test_full_disk_prevents_begin_or_durable_transition(self):
        with patch("profiles.atomic", side_effect=OSError(28, "disk full")), self.assertRaises(OSError):
            self.journal.begin(self.device, self.snapshot)
        self.assertFalse(self.path.exists())
        self.journal.begin(self.device, self.snapshot)
        with patch("profiles.atomic", side_effect=OSError(28, "disk full")), self.assertRaises(OSError):
            self.journal.mark_restoring(self.device)
        self.assertEqual(read(self.path)["phase"], "active")


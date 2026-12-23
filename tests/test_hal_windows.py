"""ADLX protocol, state and event tests. No driver, registry or hardware access."""
import json
import subprocess
import unittest
from unittest.mock import Mock, patch

from backends.windows import Backend, bridge, events, list_devices


def _card():
    return dict(name="AMD Radeon RX 9070 XT", type="discrete", unique_id=12032,
                mapped_bus=47, device_id="7550", pci_bus=255)


def _limits():
    return dict(unique_id=12032, pci_bus=47, at_factory=True,
                volt_min=-200, volt_max=0, volt_cur=-57, volt_step=1, volt_default=0, volt_has_default=True,
                power_min=-30, power_max=10, power_cur=-20, power_step=1, power_default=0,
                vram_min=2518, vram_max=3000, vram_cur=2768, vram_step=2, vram_default=2518,
                timing_cur=1, timing_supported=True, timings=[0, 1],
                clock_min=-500, clock_max=1000, clock_cur=-400, clock_step=1, clock_default=0,
                fan_temp_min=25, fan_temp_max=100, fan_temp_step=1,
                fan_speed_min=15, fan_speed_max=100, fan_speed_step=1,
                zero_rpm=1, curve=[[30, 15], [50, 32], [63, 49], [76, 66], [85, 100]],
                zero_default=1, curve_default=[[30, 15], [50, 32], [63, 49], [76, 66], [85, 100]])


class WindowsHal(unittest.TestCase):
    def setUp(self):
        self.card = _card()
        self.limits = _limits()
        self.writes = []
        self.simulate_drop = False
        self.discovery = dict(hal=3, adlx_legacy_mode=True, gpus=[self.card])
        self.telemetry = dict(unique_id=12032, pci_bus=47, memory_c=50, temp_c=42, voltage_mv=650, power_w=39)
        mock = patch.object(bridge, "_invoke", self.invoke)
        mock.start()
        self.addCleanup(mock.stop)
        exclusive = patch.object(bridge, "_exclusive")
        exclusive.start()
        self.addCleanup(exclusive.stop)
        sensors = patch.object(bridge._Sensors, "read", return_value=self.telemetry)
        sensors.start()
        self.addCleanup(sensors.stop)

    def invoke(self, *args):
        if args == ("--list-gpus",):
            return self.discovery
        self.assertEqual(args[:6], ("--adlx-legacy", "--gpu", "uid:12032", "--bind", "47", "7550"))
        command, *params = args[6:]
        if command == "--get-limits":
            return dict(self.limits)
        if command == "--status":
            return self.telemetry
        self.writes.append((command, *params))
        if self.simulate_drop:
            return {}
        if command == "--reset":
            return {"at_factory": True}
        if command == "--set-uv":
            base = self.limits["volt_default"] if "--legacy-abs" in params else 0
            self.limits["volt_cur"] = int(params[0]) + base
        elif command == "--set-fan":
            self.limits["zero_rpm"] = int(params[0])
            self.limits["curve"] = [[int(v) for v in pair.split(":")] for pair in params[1].split(",")]
        else:
            self.limits[command.removeprefix("--set-") + "_cur"] = int(params[0])
        return {}

    def test_strict_identity(self):
        self.assertEqual(list_devices(), [("adlx-7550-12032", self.card["name"])])
        self.assertEqual(Backend().describe().bus, 47)
        for selector in ("0", "idx:0", "uid:12032", "adlx-7550-0"):
            with self.assertRaises(RuntimeError):
                Backend(selector)
        self.discovery["gpus"].append({**self.card, "unique_id": 12121})
        with self.assertRaises(RuntimeError):
            Backend()

    def test_legacy_and_invalid_bridge_are_read_only(self):
        for version in (None, 0, False, 1, 2):
            self.discovery["hal"] = version
            with self.assertRaises(RuntimeError):
                Backend()
        self.discovery["hal"] = 3
        self.card.pop("mapped_bus")
        with self.assertRaises(RuntimeError):
            Backend()

    def test_mismatch_and_timing_preservation(self):
        b = Backend()
        self.assertEqual(b.describe().timing, "Fast")
        before = json.loads(json.dumps(b.snapshot()))
        b.apply({"uv": -58, "vram": 2770, "power": 0, "clock": 0})
        self.assertIn(("--set-vram", "2770", "-1"), self.writes)
        self.assertEqual(b.snapshot()["timing"], 1)
        self.limits["timing_cur"] = 0  # simulates a spontaneous reset
        b.restore(before)
        self.assertEqual(b.snapshot(), before)
        self.assertIn(("--set-timing", "1"), self.writes)
        self.limits["pci_bus"] = 19
        with self.assertRaises(RuntimeError):
            b.apply({"power": -10})

    def test_absolute_voltage_reference_and_step(self):
        self.limits.update(volt_min=800, volt_max=1250, volt_default=1170, volt_cur=1170, volt_step=5,
                           clock_min=500, clock_max=2600, clock_cur=2590, clock_default=2590)
        for name in ("Radeon RX 6800 XT", "Radeon RX 7900 XTX"):
            self.card["name"] = name
            b = Backend()
            device = b.describe()
            self.assertEqual(device.controls["uv"].low, -370)
            self.assertEqual(device.controls["clock"].mode, "absolute")
            with self.assertRaises(RuntimeError):
                b.apply({"uv": -51})
            b.apply({"uv": -50})
            self.assertEqual(self.limits["volt_cur"], 1120)
            self.assertIn(("--set-uv", "-50", "--legacy-abs"), self.writes)
        self.limits["volt_has_default"] = False
        self.assertNotIn("uv", b.describe().controls)

    def test_wrong_model_and_invalid_inputs(self):
        b = Backend()
        for values in ({"uv": 1}, {"power": True}, {"uv": -200, "vram": 2519}, {"clock": 1001},
                       {"fan": [[15, 20], [50, 32], [63, 49], [76, 66], [85, 100]]}):
            with self.assertRaises(RuntimeError):
                b.apply(values)
        self.limits.update(volt_min=800, volt_max=1250, volt_cur=1100, volt_default=1120)
        self.assertNotIn("uv", b.describe().controls)
        self.limits["power_step"] = 0
        self.assertNotIn("power", b.describe().controls)
        self.assertFalse(self.writes)

    def test_readback_independent_of_factory_flag(self):
        b = Backend()
        self.simulate_drop = True
        with self.assertRaisesRegex(RuntimeError, "Readback"):
            b.apply({"uv": -80})
        self.simulate_drop = False
        with self.assertRaisesRegex(RuntimeError, "Werkswerte"):
            b.reset()

    def test_restore_checks_gpu_and_curve_before_writes(self):
        b = Backend()
        snap = b.snapshot()
        with self.assertRaises(RuntimeError):
            b.restore({**snap, "uid": "adlx-7550-9"})
        self.assertFalse(self.writes)
        b.apply({"fan": [[30, 20], [50, 40], [63, 55], [76, 70], [85, 100]]})
        self.assertEqual(self.limits["zero_rpm"], 1)
        b.restore(snap)
        self.assertEqual(b.snapshot(), snap)

    def test_sensor_names_are_not_fabricated(self):
        self.telemetry.update(fan_rpm=0, gpu_mhz=float("nan"), vram_mhz=False)
        self.assertEqual(Backend().sample(), dict(memory_c=50, temp_c=42, voltage_mv=650, power_w=39, fan_rpm=0))

    def test_timing_declaration_and_snapshot_integrity(self):
        b = Backend()
        snap = b.snapshot()
        for timing in (True, 4, "0"):
            with self.assertRaises(RuntimeError):
                b.restore({**snap, "timing": timing})
        for field in ("version", "bus"):
            with self.assertRaises(RuntimeError):
                b.restore({**snap, field: float(snap[field])})
        self.assertFalse(self.writes)
        self.limits.pop("timing_cur")
        self.assertNotIn("vram", b.describe().controls)
        self.limits["timing_supported"] = False
        self.assertIn("vram", b.describe().controls)

    def test_tdr_after_apply_without_log_event(self):
        b = Backend()
        b.apply({"vram": 2770})
        self.limits["vram_cur"] = 2518
        b._next_read = 0
        with patch("backends.windows.check_health"), self.assertRaisesRegex(RuntimeError, "Treiber-Reset"):
            b.check_health(1)
        with self.assertRaises(RuntimeError):
            b.apply({"uv": -60})
        self.assertEqual(len(self.writes), 1)

    def test_snapshot_restore_checks_value_grid_before_any_writes(self):
        b = Backend()
        snap = b.snapshot()
        snap["values"]["vram"] += 1
        snap["timing"] = 0
        with self.assertRaises(RuntimeError):
            b.restore(snap)
        self.assertFalse(self.writes)

    def test_clock_floor_rounds_up_to_grid(self):
        self.card["name"] = "AMD Radeon RX 7900 XTX"
        self.limits.update(clock_min=500, clock_max=2600, clock_floor=1801, clock_step=5, clock_cur=2590, clock_default=2590)
        b = Backend()
        self.assertEqual(b.describe().controls["clock"].low, 1805)
        with self.assertRaises(RuntimeError):
            b.apply({"clock": 1800})
        self.assertFalse(self.writes)

    def test_verify_factory_checks_fan_and_timing(self):
        b = Backend()
        self.limits.update(volt_cur=0, power_cur=0, clock_cur=0, vram_cur=2518, timing_cur=0)
        b.reset()
        for field, value in (("zero_rpm", 0), ("timing_cur", 1), ("timing_cur", None)):
            previous = self.limits[field]
            self.limits[field] = value
            with self.assertRaises(RuntimeError):
                b.reset()
            self.limits[field] = previous

    def test_closed_backend_cannot_write(self):
        b = Backend()
        b.close()
        b.close()
        with self.assertRaises(RuntimeError):
            b.apply({"uv": -40})
        self.assertFalse(self.writes)

    def test_teardown_happens_before_write(self):
        b = Backend()
        child = b._bridge._sensors.child = Mock()
        b.apply({"uv": -60})
        child.stdin.close.assert_called_once()
        child.wait.assert_called_once()
        self.assertIsNone(b._bridge._sensors.child)
        self.assertEqual(self.writes, [("--set-uv", "-60")])


class SensorPipeTests(unittest.TestCase):
    def setUp(self):
        self.child = Mock()
        self.child.stdin.write.side_effect = len
        self.child.poll.return_value = None
        create = patch.object(bridge.subprocess, "Popen", return_value=self.child)
        self.process = create.start()
        self.addCleanup(create.stop)
        available = patch.object(bridge, "_available", return_value=99)
        self.available = available.start()
        self.addCleanup(available.stop)
        self.sensors = bridge._Sensors()
        self.addCleanup(self.sensors.close)

    def test_idle_uses_one_process_and_requires_fresh_data(self):
        self.child.stdout.read.side_effect = [
            b'{"status":"ok","request":1,"sample_ms":500}\n',
            b'{"status":"ok","request":2,"sample_ms":600}\n',
            b'{"status":"ok","request":3,"sample_ms":600}\n',
        ]
        self.assertEqual(self.sensors.read(())["sample_ms"], 500)
        self.assertEqual(self.sensors.read(())["sample_ms"], 600)
        with self.assertRaises(RuntimeError):
            self.sensors.read(())
        self.process.assert_called_once()
        self.child.wait.assert_called_once()
        self.assertIsNone(self.sensors.child)

    def test_unresponsive_reader_is_killed_and_reaped(self):
        self.child.wait.side_effect = [subprocess.TimeoutExpired("ADLX", .25), 0]
        with patch.object(bridge.time, "monotonic", side_effect=[0, 5]), self.assertRaises(RuntimeError):
            self.sensors.read(())
        self.child.kill.assert_called_once()
        self.assertEqual(self.child.wait.call_count, 2)
        self.child.stdout.close.assert_called_once()

    def test_out_of_order_reply_rejected(self):
        self.child.stdout.read.return_value = b'{"status":"ok","request":2,"sample_ms":100}\n'
        with self.assertRaises(RuntimeError):
            self.sensors.read(())
        self.child.wait.assert_called_once()


class TransportTests(unittest.TestCase):
    def test_fail_closed_on_timeout_exit_or_bad_json(self):
        for fail in (subprocess.TimeoutExpired("ADLX", 8), OSError()):
            with patch.object(bridge.subprocess, "run", side_effect=fail) as run, self.assertRaises(RuntimeError):
                bridge._invoke("--status")
            self.assertEqual(run.call_count, 1)
        for rc, data in ((1, b'{"status":"ok"}'), (0, b'{"status":"ok","error":"x"}'), (0, b"[]"), (0, b"")):
            with patch.object(bridge.subprocess, "run", return_value=subprocess.CompletedProcess([], rc, data)):
                with self.assertRaises(RuntimeError):
                    bridge._invoke("--status")

    def test_reset_or_unreadable_event_log_is_fatal(self):
        with patch.object(events, "_matches", side_effect=[False, True, True]) as check, \
                patch.object(events, "_timeout", return_value=False) as timeout:
            events.check_health(1.25)
            self.assertIn("1970-01-01T00:00:01.250000Z", check.call_args_list[0].args[1])
            self.assertIn("4101", check.call_args_list[0].args[1])
            timeout.assert_called_once_with("1970-01-01T00:00:01.250000Z")
        for outcomes, reports in (([True], False), ([False, False], False), ([False, True], True), ([False, True, False], False),
                                  ([OSError("denied")], False), ([False, True], OSError("denied"))):
            with patch.object(events, "_matches", side_effect=outcomes), self.assertRaises(RuntimeError), \
                    patch.object(events, "_timeout", side_effect=[reports]):
                events.check_health(1)

    def test_recent_tdr_window_and_time_jump(self):
        with patch.object(events.time, "time", return_value=90), patch.object(events, "_matches", return_value=True) as check:
            with self.assertRaises(RuntimeError):
                events.check_health(89)
            self.assertIn("00:00:30.000000Z", check.call_args.args[1])
            with self.assertRaisesRegex(RuntimeError, "Systemzeit"):
                events.check_health(120)

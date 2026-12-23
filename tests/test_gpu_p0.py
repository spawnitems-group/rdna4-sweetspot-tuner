"""P0 regression tests. No GPU, driver writes, user startup tasks or live services."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import _isolate  # noqa: F401
import autotuner
import autotuner_linux
import engine_voltage
import gpu_evidence as evidence
import linux_sysfs_bridge
import test_v3533


def profile():
    return dict(gpu="0000:03:00.0", pci_bus=3, gpu_id=22, gpu_name="Radeon Test", uv_mv=-50, vram_mhz=2700,
                vram_oc=True, base_vram_mhz=2500, fast_timing=0, power_pct=-10, clock_cap=-100, cold_vram_step=25,
                coldboot_pending=True, coldboot_attempts=0, coldboot_verified=None, heal_mv=10, heal_vram_mhz=15,
                driver="1", heals=0, last_apply="2026-01-01T00:00:00", fan=[0, "40:20,60:40"])


def result(name="boost", seconds=15, **fields):
    value = dict(tool="rdna4_stress", test=name, ok=True, seconds=seconds, errors=0, pcie_errors=0, checks=12,
                 hang=False, device_lost=False, info={"pci_bus": 3})
    value.update(fields)
    return value


class Fixed(unittest.TestCase):
    def check(self, configure, minutes=5):
        with tempfile.TemporaryDirectory() as td:
            e, clock = test_v3533.TestValidateTally()._engine(td)
            configure(e)
            with patch.object(engine_voltage, "time", clock):
                return e.validate(-50, 2700, -10, -100, minutes, "test"), e

    def test_refused(self):
        for method in ("smart_apply", "smart_set_power", "confirm_profile"):
            def reject(e, method=method):
                setattr(e.p, method, Mock(return_value=False))
                e.run = Mock(side_effect=AssertionError("load after failed write"))
            self.assertIsNone(self.check(reject)[0]["ok"])

    def test_all_writes(self):
        for i in range(3):
            win = autotuner.RDNA4AutoTuner(log_callback=lambda _m: None)
            win.ft = 0
            replies = [dict(status="ok", applied_uv_mv=-50), dict(status="ok", vram_mhz=2700, fast_timing=0),
                       dict(status="ok", applied_max_freq=-100)]
            replies[i] = {"error": "refused"}
            win.call_bridge = Mock(side_effect=replies)
            self.assertFalse(win.smart_apply(-50, 2700, -100))
            linux = object.__new__(autotuner_linux.RDNA4LinuxAutoTuner)
            linux.bridge = Mock()
            for fn, response in zip(("set_uv", "set_vram", "set_clock_cap"), replies, strict=True):
                getattr(linux.bridge, fn).return_value = response
            self.assertFalse(linux.smart_apply(-50, 2700, -100))
        win.call_bridge = Mock(return_value=dict(status="ok", power_limit_pct=0))
        self.assertFalse(win.smart_set_power(-10))
        linux.bridge.set_power_limit.return_value = {"error": "refused"}
        self.assertFalse(linux.smart_set_power(-10))

    def test_drift_before_next_load(self):
        def drift(e):
            e.p.confirm_profile = Mock(side_effect=[True, True, False])
            e.run = Mock(wraps=e.run)
        r, e = self.check(drift)
        self.assertIsNone(r["ok"])
        self.assertEqual(e.run.call_count, 1)
        self.assertEqual(r["coverage"], 1)

    def test_hot_short_and_optional(self):
        def hot(e):
            e.run = Mock(return_value={"verdict":"thermal", "hot_max":95})
        r, e = self.check(hot)
        self.assertIsNone(r["ok"])
        self.assertEqual((r["coverage"], e.run.call_count), (0, 2))
        r, e = self.check(lambda e: None, 2)
        self.assertIsNone(r["ok"])
        self.assertEqual((r["coverage"], r["rounds"]), (3, 0))
        # A longer screen stage leaves time for suite but only part of varload.
        def longer_screen(e):
            e.cfg = dict(e.cfg, screen_s=15)
        r, _ = self.check(longer_screen, 3)
        self.assertEqual((r["ok"], r["coverage"], r["rounds"]), (None, 4, 0))
        for duration, coverage in ((3, 5), (4, 6)):
            r, e = self.check(lambda e: None, duration)
            self.assertIsNone(r["ok"])
            self.assertEqual((r["coverage"], r["rounds"]), (coverage, 0))
        r, e = self.check(lambda e: None, 5)
        self.assertTrue(r["ok"])
        self.assertEqual(r["coverage"], 7)
        self.assertIn("skip", r["ai"])

    def test_missing_stages(self):
        for target in ("boost", "idlejump", "vram", "suite", "gfxburst", "varload", "screen"):
            for mode in ("thermal", "no_checks", "timeout"):
                def change(e, target=target, mode=mode):
                    good = e.run
                    def fake(test, *args, **kwargs):
                        r = good(test, *args, **kwargs)
                        if target == test:
                            if mode == "thermal": r["verdict"] = "thermal"
                            elif mode == "no_checks": r["checks"] = 0
                            else: r.update(verdict="unusable", note="timeout")
                        return r
                    e.run = fake
                with self.subTest(target=target, mode=mode):
                    self.assertIsNone(self.check(change)[0]["ok"])

    def test_restore_failure(self):
        win = autotuner.RDNA4AutoTuner(log_callback=lambda _m: None)
        win._load_values = lambda: None
        win.gpu_id, win.pci_bus = 22, 3
        win.call_bridge = Mock(return_value=dict(status="ok", gpu_name="RX 9070 XT", vram_default=2500,
                                                 unique_id=22, pci_bus=3, at_factory=True))
        win._restore_after_check = Mock(return_value=False)
        with patch.object(autotuner.smart_engine, "tool_path", return_value="fake"), \
                patch.object(autotuner.smart_engine.SmartEngine, "validate", return_value={"ok":True}), \
                patch.object(autotuner.check_report, "save_report"), patch.object(win, "driver_version"), patch("time.sleep"):
            self.assertIsNone(win.run_check("custom", -50, 2700, -10, 5))
        win._restore_after_check.assert_called_once_with(dict(snapshot=True, factory=True))
        self.assertIsNone(win.check_values)
        self.assertFalse(win.keep_checked_values())

    def test_snapshot_and_restoration(self):
        win = autotuner.RDNA4AutoTuner(gpu_id=22, pci_bus=3, log_callback=lambda _m: None)
        win.log = Mock()
        lim = dict(status="ok", at_factory=False, volt_cur=-50, vram_cur=2700, timing_cur=1, power_cur=-10)
        calls = []
        def bridge(args, **kw):
            calls.append(args)
            return {"--status": dict(status="ok", unique_id=22, pci_bus=3),
                    "--get-limits": lim, "--get-clock": dict(status="ok", current=-100),
                    "--get-fan": dict(status="ok", zero_rpm=0, curve=[[45, 28], [80, 65]]),
                    "--set-uv": dict(status="ok", applied_uv_mv=-50),
                    "--set-vram": dict(status="ok", vram_mhz=2700, fast_timing=1),
                    "--set-clock": dict(status="ok", applied_max_freq=-100),
                    "--set-power": dict(status="ok", power_limit_pct=-10),
                    "--set-fan": dict(status="ok", fan_points=2),
                    "--reset": dict(status="ok", at_factory=True)}[args[0]]
        win.call_bridge = bridge
        self.assertIsNone(win._capture_check_profile(dict(lim, power_cur=None)))
        previous = win._capture_check_profile(lim)
        with patch("time.sleep"):
            self.assertTrue(win._restore_after_check(previous))
            self.assertIn(["--set-vram", 2700, 1], calls)
            self.assertIn(["--set-fan", 0, "45:28,80:65"], calls)
            for key in ("power_cur", "volt_cur", "vram_cur", "timing_cur"):
                with patch.dict(lim, {key: 99}):
                    self.assertFalse(win._restore_after_check(previous))
                    self.assertEqual(calls[-1], ["--reset"])

    def test_manual_factory_reset(self):
        for case in ("success", "failed_task", "stale", "partial", "device_changed", "unknown_tasks"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp, patch.multiple(
                    autotuner, WORK_DIR=tmp, SECURE_DIR=tmp):
                state = Path(tmp, "sweetspot_values.json")
                state.write_text(json.dumps(profile()))
                marker = Path(tmp, "boot_canary.lock")
                marker.write_text("1")
                win = autotuner.RDNA4AutoTuner(gpu_id=22, pci_bus=3)
                win._call_bridge = Mock(side_effect=[
                    dict(status="ok", unique_id=23 if case=="device_changed" else 22, pci_bus=3),
                    dict(status="ok", action="reset_to_factory", at_factory=case!="partial"),
                    dict(status="ok", at_factory=case!="stale"), dict(status="ok", unique_id=22, pci_bus=3)])
                first = '"\\RDNA4_SweetSpot_AutoApply","N/A","Ready"\n'
                other = '"\\Other","N/A","Ready"\n'
                responses = [Mock(returncode=0, stdout="" if case=="unknown_tasks" else first+other),
                             Mock(returncode=int(case=="failed_task")), Mock(returncode=0, stdout=other)]
                with patch.object(subprocess, "run", side_effect=responses) as tasks:
                    if case == "success":
                        win.factory_reset_and_disable()
                        self.assertFalse(marker.exists())
                        self.assertTrue(json.loads(state.read_text())["blocked"])
                        self.assertEqual(tasks.call_args_list[1].args[0][3], "RDNA4_SweetSpot_AutoApply")
                    else:
                        with self.assertRaises(RuntimeError):
                            win.factory_reset_and_disable()
                        self.assertTrue(marker.exists())
                        if case == "device_changed":
                            tasks.assert_not_called()
                            self.assertEqual(win._call_bridge.call_count, 1)
                        else:
                            self.assertTrue(json.loads(state.read_text())["blocked"])

    def test_killed_child_reaped_before_restore(self):
        with tempfile.TemporaryDirectory() as td:
            e, _ = test_v3533.TestValidateTally()._engine(td)
            e.stopped = lambda: True
            child = Mock()
            child.poll.side_effect = [None, -1]
            child.stdout.read.return_value = ""
            with patch("subprocess.Popen", return_value=child):
                self.assertEqual(e._run("boost", 15)["verdict"], "aborted")
            child.kill.assert_called_once()
            child.wait.assert_called_once()
            child.stdout.close.assert_called_once()

    def test_unconfirmed_write_blocks_following_load(self):
        with tempfile.TemporaryDirectory() as td:
            e, _ = test_v3533.TestValidateTally()._engine(td)
            e.p.smart_apply = Mock(return_value=False)
            self.assertFalse(e.apply(-50, 2700))
            with patch("subprocess.Popen") as proc:
                self.assertEqual(type(e).run(e, "boost", 15)["verdict"], "unusable")
                proc.assert_not_called()

    def test_malformed(self):
        for data in [None, [], {}, result(ok="true"), result(hang=True), result(device_lost=True),
                     result(test="oops"), result(errors=1), result(checks=0), result(pcie_errors=4),
                     result(info={"pci_bus":4}), result(seconds=1), result(seconds=float("nan"))]:
            self.assertEqual(evidence.outcome(0, data, "boost", 15, 3), "tool_error")
        for raw in ["", "broken", "{}\\n{}", None]:
            self.assertIsNone(evidence.read_result(raw))


class LinuxBoot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.marker = self.root / "canary"
        self.notes, self.saved = [], []
        self.bridge = Mock(pci_bus=3, pci_slot=profile()["gpu"], card_name="card1")
        for name in ("set_uv", "set_vram", "set_power_limit", "reset", "set_clock_cap"):
            getattr(self.bridge, name).return_value = {"status":"ok"}
        self.bridge.power_matches.return_value = True
        self.bridge.clock_cap_info.return_value = {"current":-100}

    def boot(self, v, code=0, target="vram", change=None):
        def telemetry():
            return dict(status="ok", pci_bus=3, hotspot_c=35,
                        limits=dict(mclk_cur=self.bridge.set_vram.call_args.args[0], uv_cur=self.bridge.set_uv.call_args.args[0]))
        self.bridge.get_telemetry.side_effect = telemetry
        def fake(args, **kw):
            if args[0] == "journalctl":
                return subprocess.CompletedProcess(args, 0, stdout="")
            name, sec = args[2], int(args[4])
            rc = code if name == target else 0
            data = result(name, sec)
            if name == target:
                if code == "timeout":
                    raise subprocess.TimeoutExpired(args, 1)
                if code == 2: data.update(ok=False, errors=4)
                if code == 4: data.update(ok=False, device_lost=True)
                if change: data.update(change)
            return subprocess.CompletedProcess(args, rc, stdout=json.dumps(data))
        return evidence.linux_boot(self.bridge, v, self.marker, "fake", lambda x: self.saved.append(copy.deepcopy(x)),
                                   self.notes.append, run=fake, sleep=lambda _s: None)

    def test_four_required(self):
        v = profile()
        self.assertEqual(self.boot(v), 0)
        self.assertTrue(v["coldboot_verified"])
        self.assertFalse(self.marker.exists())
        v["uv_mv"] -= 1
        self.assertEqual(self.boot(v, 3), 2)
        self.assertIsNone(v["coldboot_verified"])
        for stage, _ in evidence.COLD_PLAN:
            for code in (1, 3, 42, "timeout", 0):
                with self.subTest(stage=stage, code=code):
                    v = profile()
                    self.assertEqual(self.boot(v, code, stage, dict(checks=0)), 2)
                    self.assertTrue(v["blocked"])
                    self.assertEqual((v["uv_mv"], v["vram_mhz"], v["coldboot_tool_errors"]), (-50, 2700, 1))
                    self.assertIsNone(v["last_apply"])
                    self.assertIsNone(v["coldboot_verified"])

    def test_real_failures(self):
        for code in (2, 4):
            v = profile()
            self.assertEqual(self.boot(v, code), 0)
            self.assertEqual((v["uv_mv"], v["vram_mhz"]), (-40, 2675))
            self.assertTrue(v["coldboot_pending"])
            self.assertIsNone(v["coldboot_verified"])
            v["coldboot_failures"] = 2
            self.bridge.reset_mock()
            self.assertEqual(self.boot(v, code), 2)
            self.assertTrue(v["blocked"])
            self.assertEqual((v["power_pct"], v["clock_cap"]), (0, None))
            self.assertEqual(self.bridge.set_power_limit.call_count, 1)
            self.assertEqual(self.bridge.set_clock_cap.call_count, 1)

    def test_rejection_and_interruption(self):
        for name in ("set_uv", "set_vram", "set_power_limit", "set_clock_cap"):
            v = profile()
            with patch.object(self.bridge, name, return_value={"error":"no"}):
                self.assertEqual(self.boot(v), 2)
            self.assertFalse(self.marker.exists())
            self.assertTrue(v["blocked"])
            self.assertIsNone(v["last_apply"])
        self.bridge.reset.return_value = {"error":"no"}
        v = profile()
        self.assertEqual(self.boot(v), 2)
        self.assertTrue(self.marker.exists())
        self.bridge.reset.return_value = {"status":"ok"}
        self.assertEqual(self.boot(v), 2)
        self.assertFalse(self.marker.exists())
        self.assertTrue(v["blocked"])

    def test_restart_after_each_write(self):
        class PowerCut(BaseException):
            pass
        for name in ("reset", "set_power_limit", "set_uv", "set_vram", "set_clock_cap"):
            with self.subTest(name=name):
                v = profile()
                with patch.object(self.bridge, name, side_effect=PowerCut), self.assertRaises(PowerCut):
                    self.boot(v)
                self.assertTrue(self.marker.exists())
                before = [fn.call_count for fn in (self.bridge.set_uv, self.bridge.set_vram,
                                                    self.bridge.set_power_limit, self.bridge.set_clock_cap)]
                self.assertEqual(self.boot(v), 2)
                self.assertTrue(v["blocked"])
                self.assertIsNone(v["last_apply"])
                self.assertFalse(self.marker.exists())
                self.assertEqual(before, [fn.call_count for fn in (self.bridge.set_uv, self.bridge.set_vram,
                                                                  self.bridge.set_power_limit, self.bridge.set_clock_cap)])

    def test_power_drift_after_four_stages(self):
        v = profile()
        self.bridge.power_matches.side_effect = [True] * 5 + [False]
        self.assertEqual(self.boot(v), 2)
        self.assertTrue(v["blocked"])
        self.assertIsNone(v["coldboot_verified"])
        self.assertIsNone(v["last_apply"])

    def test_device_mismatch(self):
        v = profile()
        v["gpu"] = "different"
        self.assertEqual(self.boot(v), 2)
        self.bridge.reset.assert_not_called()

    def test_sysfs_restore(self):
        b = object.__new__(linux_sysfs_bridge.RDNA4LinuxSysfsBridge)
        b.pci_slot, b.pci_bus = "0000:03:00.0", 3
        previous = (b.pci_slot, b.pci_bus, -10, 1259, -50, 273600123)
        for name in ("set_uv", "set_vram", "set_clock_cap", "reset", "_write_power_cap"):
            setattr(b, name, Mock(return_value={"status":"ok"}))
        b.snapshot_tuning = Mock(return_value=previous)
        self.assertTrue(evidence.accepted(b.restore_tuning(previous)))
        b._write_power_cap.assert_called_once_with(273600123)
        b.snapshot_tuning.return_value = None
        self.assertFalse(evidence.accepted(b.restore_tuning(previous)))
        self.assertEqual(b.reset.call_count, 3)
        b.pci_bus = 4
        self.assertFalse(evidence.accepted(b.restore_tuning(previous)))
        self.assertEqual(b.reset.call_count, 3)

    def test_linux_check_rollback_on_early_failure(self):
        t = object.__new__(autotuner_linux.RDNA4LinuxAutoTuner)
        t.bridge, t.pci_bus, t.log = self.bridge, 3, Mock()
        t.bridge.get_telemetry.return_value = dict(status="ok", pci_bus=3, gpu_name="Radeon")
        previous = (self.bridge.pci_slot, 3, -10, 1259, -50, 273600123)
        t.bridge.snapshot_tuning.return_value = previous
        t.bridge.reset.return_value = {"error":"partial"}
        t.bridge.restore_tuning.return_value = {"status":"ok"}
        with patch.object(os, "geteuid", create=True, return_value=0), patch.object(
                autotuner_linux.smart_engine, "tool_path", return_value="fake"), patch.object(
                autotuner_linux.check_report, "save_report", return_value=None):
            self.assertIsNone(t.run_check())
            t.bridge.restore_tuning.assert_called_once_with(previous)
            t.bridge.set_uv.assert_not_called()

    def test_generated_service(self):
        t = object.__new__(autotuner_linux.RDNA4LinuxAutoTuner)
        t.bridge, t.pci_bus, t.power_limit, t.clock_cap, t.cap_mhz = self.bridge, 3, -10, -100, -100
        t.persist, t.state, t.profile_cfg = True, {"base_vram_mhz":2500}, {"label":"test"}
        t.smart_apply = t.smart_set_power = t.confirm_profile = Mock(return_value=True)
        service, out, summary = self.root/"test.service", self.root/"persist", self.root/"summary"
        engine = self.root/"mock_stress"
        engine.write_text("test")
        with patch.multiple(autotuner_linux, PERSIST_DIR=str(out), SYSTEMD_SERVICE_PATH=str(service), SUMMARY_PATH=str(summary)), \
                patch.object(os, "chown", create=True), patch.object(os, "chmod"), \
                patch.object(autotuner_linux.smart_engine, "tool_path", return_value=str(engine)), \
                patch.object(subprocess, "run") as systemctl:
            t.install_systemd_persistence(-50, 2700, "mock")
            self.assertEqual(systemctl.call_count, 2)
            self.assertTrue(all(c.kwargs["check"] for c in systemctl.call_args_list))
            self.assertIn("TimeoutStartSec=600", service.read_text())
            self.assertTrue((out/"gpu_evidence.py").is_file())
            code = (out/"apply_sweetspot_linux.py").read_text(encoding="utf-8")
            compile(code, "<generated boot script>", "exec")
            self.assertIn("LOCK_NB", code)
            if sys.platform.startswith("linux"):
                # The worker must stop before any journal or load process is started.
                (out/"linux_sysfs_bridge.py").write_text("""
class RDNA4LinuxSysfsBridge:
    def __init__(self, gpu):
        self.pci_slot, self.pci_bus, self.card_name = gpu, 3, 'card1'
    def reset(self, **kw):
        return {"status": "ok"}
""")
                marker = out/"boot_canary_linux.lock"
                marker.write_text("1")
                with subprocess.Popen([sys.executable, "-I", "-B", str(out/"apply_sweetspot_linux.py")],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
                    _, errors = child.communicate(timeout=10)
                    self.assertEqual(child.returncode, 2, errors)
                self.assertFalse(marker.exists())
                self.assertTrue(json.loads((out/"sweetspot_values_linux.json").read_text())["blocked"])
            summary.unlink()
            systemctl.side_effect = subprocess.CalledProcessError(1, "systemctl")
            with self.assertRaises(RuntimeError):
                t.install_systemd_persistence(-50, 2700, "mock")
            self.assertFalse(summary.exists())

    def test_linux_manual_reset(self):
        service = self.root/"test.service"
        with patch.multiple(autotuner_linux, PERSIST_DIR=str(self.root/"missing"), SYSTEMD_SERVICE_PATH=str(service)):
            service.write_text("mock")
            with patch.object(subprocess, "run", side_effect=subprocess.CalledProcessError(1, "systemctl")):
                with self.assertRaisesRegex(RuntimeError, "Service removal"):
                    autotuner_linux.reset_and_disable(self.bridge)
            self.assertTrue(service.is_file())
            self.bridge.reset.assert_called_once()
            with patch.object(subprocess, "run") as call:
                autotuner_linux.reset_and_disable(self.bridge)
                self.assertEqual(call.call_count, 2)
                self.assertFalse(service.exists())
            self.bridge.reset.return_value = {"error":"partial"}
            with self.assertRaisesRegex(RuntimeError, "GPU reset"):
                autotuner_linux.reset_and_disable(self.bridge)

    def test_sysfs_power(self):
        b = object.__new__(linux_sysfs_bridge.RDNA4LinuxSysfsBridge)
        b._check = lambda **kw: None
        b.hwmon = b.device = str(self.root)
        for key, value in (("power1_cap", 95), ("power1_cap_default", 100), ("power1_cap_max", 110)):
            (self.root/key).write_text(str(value))
        self.assertTrue(evidence.accepted(b.set_power_limit(-10)))
        self.assertFalse(evidence.accepted(b.set_power_limit(25)))
        with patch.object(b, "set_power_limit", return_value={"error":"denied"}):
            self.assertFalse(evidence.accepted(b.reset()))
        self.assertTrue(evidence.accepted(b.reset()))
        self.assertEqual((self.root/"power1_cap").read_text(), "100")
        with patch.object(linux_sysfs_bridge, "get_od_ranges", return_value={"uv_cur":0, "mclk_cur":1259}), \
                patch.object(b, "clock_cap_info", return_value={"supported":True,"mode":"offset","current":0}):
            self.assertTrue(evidence.accepted(b.reset(expected_memory=1259)))
            self.assertFalse(evidence.accepted(b.reset(expected_memory=1300)))
        (self.root/"power1_cap").unlink()
        self.assertFalse(evidence.accepted(b.reset()))

# Python mock is run as a stand-alone child of the generated PowerShell script.
WORKER = r"""
import json, os, sys, time
args = sys.argv[1:]
case = os.environ.get('GPU_CASE')
if '--test' in args:
    test = args[1]
    result = dict(tool='rdna4_stress', test=test, ok=True, checks=120, seconds=int(args[3]), errors=0,
                  pcie_errors=0, device_lost=False, hang=False, info={'pci_bus':3})
    code = 0
    if test == 'idlejump':
        if case in ('1','3','11'): code = int(case)
        if case == 'timeout': time.sleep(10)
        if case == 'empty': sys.exit(0)
        if case == 'bad': print('malformed'); sys.exit(0)
        if case == 'array': print(json.dumps([result])); sys.exit(0)
        if case == 'wrong': result['test'] = 'boost'
        if case == 'zero': result['checks'] = 0
        if case == 'wrongbus': result['info']['pci_bus'] = 9
        if case == '2': result.update(ok=False, errors=4); code=2
        if case == '4': result.update(ok=False, hang=True); code=4
    print(json.dumps(result))
    sys.exit(code)
cmd = args[2]
with open(os.environ['GPU_TRACE'],'a') as f: print(cmd, file=f)
if case == cmd: print('{"error":"unavailable"}'); sys.exit(1)
if case == 'mismatch' and cmd == '--status': print('{"status":"ok","unique_id":25,"pci_bus":4}'); sys.exit(0)
with open(os.environ['GPU_TRACE']) as f: healed = f.read().count("--set-uv") >= 2
print(json.dumps(dict(status='ok', action='reset_to_factory', at_factory=True, unique_id=22, pci_bus=3, gpu_name='Radeon Test', hotspot_c=75 if case=='hot' else 35,
     applied_uv_mv=int(args[3]) if cmd=='--set-uv' else -50, vram_mhz=int(args[3]) if cmd=='--set-vram' else 2700,
     fast_timing=0, applied_max_freq=-100, current=-100, power_limit_pct=-10, fan_points=2,
     timing_cur=0, volt_cur=-40 if healed else -50, vram_cur=2675 if healed else 2700,
     power_cur=0 if case=='stale' else -10, curve=[[40,20],[60,40]], zero_rpm=0)))
"""


@unittest.skipUnless(os.name == "nt", "Windows PowerShell integration")
class WindowsBoot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="GPU ' test ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.trace = self.root / "trace.txt"
        self.state = self.root / "sweetspot_values.json"
        self.canary = self.root / "boot_canary.lock"
        self.script = self.root / "runner.ps1"
        worker = self.root / "worker.py"
        worker.write_text(WORKER, encoding="utf-8")
        with patch.multiple(autotuner, WORK_DIR=str(self.root), SECURE_DIR=str(self.root)):
            src = autotuner.logon_script_text()
        # Substitute only the workers, UI, local hardware discovery and wall-clock delays.
        src = src.replace("$psi.FileName = $exe", "$psi.FileName = '" + sys.executable.replace("'", "''") + "'")
        src = src.replace("$psi.Arguments = $params -join ' '",
                          """$psi.Arguments = '-I "WORKER" ' + ($params -join ' ')""".replace("WORKER", str(worker).replace("'", "''")))
        src = src.replace("Start-Sleep -Seconds 15", "").replace("Start-Sleep -Milliseconds 500", "$null")
        src = src.replace("($t[1] + 90)", "2")
        src = src.split("# Only show dialogs")[0]
        src = src.replace("{ return $run.data }", """{
            if ($env:GPU_CASE -eq ('cut' + $bArgs[0])) { exit 99 }
            return $run.data
        }""")
        self.script.write_text("""function Get-WinEvent { return }
function Get-CimInstance { [pscustomobject]@{Name='Radeon Test'; DriverVersion='1'} }
function Get-Counter { return }
""" + src, encoding="utf-8-sig")

    def boot(self, case, shell="powershell.exe", **fields):
        v = profile()
        v.update(fields)
        self.state.write_text(json.dumps(v))
        self.trace.write_text("")
        r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-File", str(self.script)], cwd=self.root,
                           capture_output=True, timeout=30, env=dict(os.environ, GPU_CASE=case, GPU_TRACE=str(self.trace)))
        self.assertFalse(r.stderr, r.stderr.decode(errors="replace")[:400])
        return r.returncode, json.loads(self.state.read_text(encoding="utf-8-sig"))

    def test_pass(self):
        for shell in ["powershell.exe"] + (["pwsh"] if shutil.which("pwsh") else []):
            with self.subTest(shell=shell):
                code, v = self.boot("pass", shell)
                self.assertEqual(code, 0, (self.root/"watchdog.log").read_text(errors="replace"))
                self.assertTrue(v["coldboot_verified"])
                self.assertFalse(v["coldboot_pending"])
                self.assertFalse(self.canary.exists())

    def test_bad_evidence(self):
        for case in ("3","1","11","empty","wrong","zero","wrongbus","timeout","bad","array"):
            with self.subTest(case=case):
                code, v = self.boot(case, coldboot_attempts=2)
                self.assertEqual(code, 2)
                self.assertTrue(v["blocked"])
                self.assertIsNone(v["last_apply"])
                self.assertIsNone(v["coldboot_verified"])
                self.assertEqual((v["uv_mv"], v["vram_mhz"], v["coldboot_tool_errors"]), (-50,2700,1))

    def test_checked_reset_and_identity(self):
        for case in ("mismatch","stale","--set-power","--set-uv","--set-vram","--set-clock","--set-fan","--get-limits"):
            with self.subTest(case=case):
                code, v = self.boot(case)
                self.assertEqual(code, 2)
                self.assertTrue(v["blocked"])
                self.assertIsNone(v["last_apply"])
                if case == "mismatch":
                    self.assertNotIn("--reset", self.trace.read_text())
                self.assertFalse(self.canary.exists())
        self.assertEqual(self.boot("--reset")[0], 2)
        self.assertTrue(self.canary.exists())
        code, v = self.boot("pass")
        self.assertEqual(code, 1)
        self.assertTrue(v["blocked"])
        self.assertFalse(self.canary.exists())
        self.assertNotIn("--set-uv", self.trace.read_text())

    def test_restart_after_each_write(self):
        for command in ("--reset", "--set-power", "--set-uv", "--set-vram", "--set-clock", "--set-fan"):
            with self.subTest(command=command):
                self.assertEqual(self.boot("cut" + command)[0], 99)
                self.assertTrue(self.canary.exists())
                code, v = self.boot("pass")
                self.assertEqual(code, 1)
                self.assertTrue(v["blocked"])
                self.assertIsNone(v["last_apply"])
                self.assertNotIn("--set-uv", self.trace.read_text())
                self.assertFalse(self.canary.exists())

    def test_hot_unverified_and_old_profile(self):
        code, v = self.boot("hot", coldboot_pending=False, coldboot_verified="old", coldboot_profile="other")
        self.assertEqual(code, 0)
        self.assertIsNone(v["coldboot_verified"])
        self.assertTrue(v["coldboot_pending"])
        self.assertEqual(v["coldboot_attempts"], 0)

    def test_third_failure(self):
        for case in ("2","4"):
            code, v = self.boot(case)
            self.assertEqual((code, v["uv_mv"], v["vram_mhz"]), (0,-40,2675))
            self.assertIsNone(v["coldboot_verified"])
            code, v = self.boot(case, coldboot_failures=2)
            self.assertEqual(code, 2)
            self.assertTrue(v["blocked"])
            self.assertEqual((v["power_pct"], v["fan"], v["clock_cap"]), (0,None,None))
            self.assertEqual(self.trace.read_text().splitlines()[-1], "--reset")


if __name__ == "__main__":
    unittest.main(verbosity=2)


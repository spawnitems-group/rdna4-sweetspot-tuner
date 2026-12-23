"""Tests for v3.5.34: ADLX crash-free legacy re-exec, honest apply-failure vs range-rejection handling,
matrix_pack apply guard, vram_hot_soak block count, varload + idlejump modes, clock-stretching detection,
hardened Windows logon script (Invoke-Bridge + VRAM busy guard + targeted cold-boot heal), Linux cold-boot
parity, and expanded preflight detection."""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
import tests._isolate  # noqa: F401,E402

import autotuner  # noqa: E402
import autotuner_linux  # noqa: E402
import preflight  # noqa: E402
import smart_engine  # noqa: E402
import windows_logon_script  # noqa: E402


class _FakePlatform:
    def __init__(self):
        self.logs = []
        self.applied = []
        self.resets = 0
        self.apply_ok = True
        self.last_apply_rejected = False
        self.last_apply_error = ""
        self.stop_event = None
        self.ft = 0
        self.power_limit = 0
        self.clock_cap = None
        self.cap_mhz = 0

    def log(self, m):
        self.logs.append(m)

    def smart_apply(self, uv, vram, cap):
        self.applied.append((uv, vram, cap))
        return self.apply_ok

    def smart_reset(self):
        self.resets += 1

    def smart_status(self):
        return {"power_w": 180.0, "gpu_mhz": 3100, "hotspot_c": 60.0}

    def smart_driver_reset_since(self, _t0):
        return False

    def smart_clock_cap_info(self):
        return {"supported": True, "mode": "offset", "min": -500, "max": 300, "default": 0}

    def smart_set_power(self, pct):
        self.power_limit = pct
        return True

    def smart_measure(self, _s):
        return {"ok": True, "gflops": 8000.0, "power_w": 220.0, "clock_mhz": 3100}

    def smart_ai_soak(self, _s):
        return ("skip", "not installed")

    def smart_cooldown(self, _t, _w):
        pass

    def smart_progress(self, _r, _s):
        pass


class TestV3534(unittest.TestCase):
    def _engine(self, mode="balanced"):
        p = _FakePlatform()
        td = tempfile.mkdtemp(prefix="ss_v3534_")
        eng = smart_engine.SmartEngine(p, td, mode, vram_oc=True, use_clock_cap=False, base_vram=2518, gpu_name="RX 9070 XT")
        eng.tool = "fake_tool"
        return eng, p

    def test_screen_distinguishes_range_rejection_from_bridge_crash(self):
        eng, p = self._engine()
        p.apply_ok = False
        p.last_apply_rejected = True
        p.last_apply_error = "Voltage offset below driver minimum"
        r = eng.screen(-140)
        self.assertEqual(r["verdict"], "rejected")
        self.assertEqual(p.resets, 0)

        # Transient bridge crash (not a range rejection) must reset + retry and never claim driver minimum
        p.last_apply_rejected = False
        p.last_apply_error = "ExitCode=-1073741819"
        r2 = eng.screen(-106)
        self.assertEqual(r2["verdict"], "crash")
        self.assertEqual(p.resets, 1)
        self.assertIn("driver bridge error", r2["note"])

    def test_matrix_pack_apply_failure_is_not_fake_clean(self):
        eng, p = self._engine()
        p.apply_ok = False
        bad = eng.matrix_pack(-100)
        self.assertEqual(bad, ["apply_failed"])
        self.assertEqual(p.resets, 1)

    def test_vram_hot_soak_logs_actual_block_count(self):
        eng, p = self._engine(mode="aggressive")
        calls = []
        def fake_run(test, sec, extra=None, label=None, hot=True):
            calls.append((test, sec))
            return {"verdict": "pass", "vram_gbps": 650.0, "clk_max": 2900, "pwr_avg": 150.0, "hot_avg": 70, "hot_max": 80}
        eng.run = fake_run
        out = eng.vram_hot_soak(-60, 2600)
        self.assertEqual(out, 2600)
        self.assertEqual(len(calls), 2)
        self.assertTrue(any("Hot VRAM soak: 2 x 1 min" in ln for ln in p.logs))

    def test_idlejump_exempt_from_hot_flag(self):
        eng, _p = self._engine()
        seen_cmds = []
        class _DummyProc:
            returncode = 0
            def wait(self, timeout=None): return 0
            stdout = type("S", (), {"close": lambda self: None, "read": lambda self: '{"ok":true,"errors":0}'})()
            def poll(self):
                return 0
        def fake_popen(args, **_kw):
            seen_cmds.append(list(args))
            return _DummyProc()
        with patch("subprocess.Popen", side_effect=fake_popen):
            eng._run("idlejump", 5, hot=True)
            eng._run("varload", 5, hot=True)
        self.assertNotIn("--hot", seen_cmds[0])
        self.assertIn("--hot", seen_cmds[1])

    def test_harden_runs_idlejump_after_cold_boost(self):
        eng, _p = self._engine(mode="balanced")
        eng.cfg["ai_s"] = 0
        ran = []
        def fake_run(test, sec, extra=None, label=None, hot=True):
            ran.append((test, hot))
            return {"verdict": "pass", "vram_gbps": 680.0, "clk_max": 3100, "pwr_avg": 200.0, "hot_avg": 65, "hot_max": 75}
        eng.run = fake_run
        eng.preheat = lambda _lbl: {"verdict": "pass"}
        res = eng.harden(-60, 2700)
        self.assertEqual(res, (-60, 2700))
        self.assertIn(("boost", True), ran)
        self.assertIn(("idlejump", False), ran)

    def test_validate_includes_varload_and_idlejump(self):
        eng, _p = self._engine(mode="balanced")
        ran = []
        eng.selfcheck = lambda: True
        eng.preheat = lambda _lbl: {"verdict": "pass"}
        eng.ai_probe = lambda _s: ("skip", "no ai")
        eng.p.smart_cooldown = lambda *_a: True
        eng.p.confirm_profile = lambda *_a: True
        def fake_run(test, sec, extra=None, label=None, hot=True):
            ran.append(test)
            return {"verdict": "pass", "rc": 0, "test": test, "tool": "rdna4_stress", "ok": True, "checks": 10,
                    "seconds": sec, "errors": 0, "pcie_errors": 0, "hang": False, "device_lost": False, "elapsed": sec}
        eng.run = fake_run
        now = [1000.0]
        def fake_time():
            if len(ran) >= 5:
                now[0] = 99999.0
            return now[0]
        with patch("time.time", side_effect=fake_time):
            out = eng.validate(uv=-50, vram=2700, power=0, minutes=5)
        self.assertTrue(out["ok"])
        self.assertIn("varload", ran)
        self.assertIn("idlejump", ran)

    def test_ab_compute_clock_stretching_warning_windows_and_linux(self):
        t = autotuner.RDNA4AutoTuner(log_callback=lambda _m: None)
        logs = []
        t.log = logs.append
        t.call_bridge = lambda *_a, **_kw: {"status": "ok"}
        t.cooldown_gate = lambda **_kw: None
        t.reapply_power = lambda: None
        t.power_limit = 0
        t.clock_cap = None
        t.cap_mhz = 0
        # Factory: 3250 MHz -> 8200 GFLOPS; Tuned: 3260 MHz -> 7800 GFLOPS (-4.9 % despite higher clock = clock stretching!)
        seq = [(True, 3250, 250, 8200.0), (True, 3260, 220, 7800.0)]
        t.run_gpu_validation_pass = lambda *_a, **_kw: seq.pop(0)
        t.ab_compute(-95, 2700)
        self.assertTrue(any("clock stretching" in ln.lower() for ln in logs))

    def test_windows_logon_script_hardening(self):
        tpl = windows_logon_script.TEMPLATE
        self.assertIn("function Invoke-Bridge", tpl)
        self.assertIn("idlejump", tpl)
        self.assertIn("busyMb -gt 1500", tpl)
        self.assertIn("coreOnlyFail", tpl)
        self.assertGreaterEqual(windows_logon_script.LOGON_SCRIPT_VERSION, "3.5.34")

    def test_linux_coldboot_parity(self):
        self.assertTrue(autotuner_linux.RDNA4LinuxAutoTuner._is_range_rejection("Voltage outside range"))
        self.assertFalse(autotuner_linux.RDNA4LinuxAutoTuner._is_range_rejection("sysfs timeout"))
        with open(os.path.join(ROOT, "autotuner_linux.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("coldboot_pending", src)
        self.assertIn("sys.exit(linux_boot(", src)
        from gpu_evidence import COLD_PLAN
        self.assertEqual([name for name, _ in COLD_PLAN], ["boost", "idlejump", "vram", "gfxburst"])

    def test_preflight_knows_llm_and_adlx_polling_tools(self):
        for k in ("llama-server", "fancontrol", "hwinfo64"):
            self.assertIn(k, preflight.KNOWN)

    def test_cpp_sources_v3534(self):
        with open(os.path.join(ROOT, "rdna4_adlx_bridge.cpp"), encoding="utf-8") as f:
            bridge = f.read()
        self.assertIn("ReexecLegacy", bridge)
        self.assertIn("--adlx-legacy", bridge)
        self.assertIn("ParseIntSafe", bridge)
        self.assertNotIn("g_ADLXHelp.Terminate()", bridge)

        with open(os.path.join(ROOT, "rdna4_stress.cpp"), encoding="utf-8") as f:
            stress = f.read()
        self.assertIn('"1.8.7"', stress)
        self.assertIn("static void t_varload", stress)
        self.assertIn("static void t_idlejump", stress)


if __name__ == "__main__":
    unittest.main()

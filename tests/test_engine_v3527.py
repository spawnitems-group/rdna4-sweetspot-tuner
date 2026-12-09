"""Unit tests for v3.5.27 fixes: VRAM retry-jitter guard, hardening thermal PL step-down,
full-fill collapse step-down, fan-boost reset persistence, and expanded preflight detection."""
import os
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import _isolate  # noqa: F401,E402  (v3.5.30: keep the real tuner files untouched)

import autotuner
import autotuner_linux
import linux_sysfs_bridge
import preflight
import smart_engine


class _MockPlatform:
    def __init__(self):
        self.stop_event = threading.Event()
        self.logs = []
        self.power_calls = []
        self.fan_boosts = []
        self.applied = []

    def log(self, m): self.logs.append(m)
    def smart_apply(self, uv, vram, cap): self.applied.append((uv, vram, cap)); return True
    def smart_reset(self): pass
    def smart_status(self): return {"power_w": 240, "gpu_mhz": 3200, "hotspot_c": 75}
    def smart_driver_reset_since(self, _t): return False
    def smart_clock_cap_info(self): return {"supported": True, "mode": "offset", "min": -500, "max": 500, "default": 0}
    def smart_set_power(self, pct): self.power_calls.append(pct); return pct >= -30
    def smart_measure(self, _s): return {"ok": True, "gflops": 8200, "power_w": 240, "clock_mhz": 3200}
    def smart_ai_soak(self, _s): return ("skip", "")
    def smart_cooldown(self, _t, _m): pass
    def smart_fan_boost(self, on): self.fan_boosts.append(bool(on)); return True
    def smart_progress(self, _r, _s): pass


class TestEngineV3527(unittest.TestCase):
    def test_vram_ecc_retry_jitter_stops_below_unstable_clock(self):
        """NumbaWanAndDone log: 2818 MHz dipped 699.0 -> 691.8 then bounced to 700.7 on repeat (8.9 GB/s spread)."""
        with tempfile.TemporaryDirectory() as td:
            p = _MockPlatform()
            e = smart_engine.SmartEngine(p, td, "balanced", vram_oc=True, base_vram=2518, vram_max_offset=300, gpu_name="RX 9070 XT")
            e.preheat = lambda *_a, **_kw: {"verdict": "pass"}
            e.vram_hot_soak = lambda _c, v: v
            seen_2818 = {"n": 0}

            def fake_run(test, seconds, extra=None, label=None, hot=True):
                v = e.vram
                if v == 2518:
                    return {"verdict": "pass", "vram_gbps": 631.4, "vram_gb": 8.0}
                if v < 2818:
                    bw = 631.4 + (v - 2518) * 0.245
                    return {"verdict": "pass", "vram_gbps": bw, "vram_gb": 12.8}
                # 2818 MHz: first dip 691.8, second bounce 700.7 (ECC retry jitter!)
                seen_2818["n"] += 1
                bw = 691.8 if seen_2818["n"] == 1 else 700.7
                return {"verdict": "pass", "vram_gbps": bw, "vram_gb": 8.0}

            e.run = fake_run
            final = e.search_vram(core_override=0)
            # Must NOT treat 2818 as clean edge (which gave 2793); must stop below 2818 -> <= 2788 MHz
            self.assertLess(final, 2793)
            self.assertTrue(any("bandwidth unstable on repeat" in m for m in p.logs))

    def test_vram_full_fill_collapse_steps_down_25mhz_and_saves_hang(self):
        with tempfile.TemporaryDirectory() as td:
            p = _MockPlatform()
            # v3.5.31: Standard reserve 50 MHz -> range +125 so the full-fill confirm lands on 2575 again
            e = smart_engine.SmartEngine(p, td, "balanced", vram_oc=True, base_vram=2500, vram_max_offset=125, gpu_name="RX 9070 XT")
            e.preheat = lambda *_a, **_kw: {"verdict": "pass"}
            e.vram_hot_soak = lambda _c, v: v

            def fake_run(test, seconds, extra=None, label=None, hot=True):
                fill = extra[1] if extra and len(extra) >= 2 else 50
                if fill >= 80 and e.vram >= 2575:
                    return {"verdict": "fail", "collapse": True, "errors": 500000, "parts": {"gfx": 500000}, "note": "collapse"}
                return {"verdict": "pass", "vram_gbps": 600.0 + (e.vram - 2500) * 0.25, "vram_gb": 12.0}

            e.run = fake_run
            final = e.search_vram(core_override=0)
            self.assertEqual(final, 2550)
            self.assertEqual(e.load_profile().get("hang", {}).get("vram"), 2575)

    def test_harden_thermal_steps_down_power_limit_in_auto_mode(self):
        """yaagocruuz1: Max FPS + Safest hitting 94 °C at +10%/+5% PL steps down by 5% until cooler holds it."""
        with tempfile.TemporaryDirectory() as td:
            p = _MockPlatform()
            goal = {"label": "Performance", "pl_mode": "up", "pl_max_pct": 10, "pl_floor_pct": 0, "pl_max_loss": 0.0}
            e = smart_engine.SmartEngine(p, td, "rock_solid", vram_oc=False, base_vram=2500, gpu_name="RX 9070 XT",
                                         power_mode="auto", goal_cfg=goal)
            e.power = 10
            e.cfg["ai_s"] = 0
            e.cfg["confirm_runs"] = 1
            e.preheat = lambda *_a, **_kw: {"verdict": "pass"}

            def fake_run(test, seconds, extra=None, label=None, hot=True):
                if test == "suite" and e.power > 0:
                    return {"verdict": "thermal", "note": "hotspot 95 °C, limit 94 °C"}
                return {"verdict": "pass", "vram_gbps": 650.0}

            e.run = fake_run
            res = e.harden(-50, 2500)
            self.assertEqual(res, (-50, 2500))
            self.assertEqual(e.power, 0)
            self.assertEqual(p.power_calls, [5, 0])
            self.assertTrue(e.pl_result.get("thermal_stepdown"))
            self.assertEqual(p.fan_boosts, [True, False])

    def test_fan_boost_preserved_across_bridge_reset(self):
        t = autotuner.RDNA4AutoTuner(keep_fan=True)
        t.fan_cfg = {"zero_rpm": 1, "curve": [[30, 15], [50, 32], [63, 49], [76, 66], [85, 100]]}
        calls = []

        def fake_raw(args, quiet=False):
            calls.append(list(args))
            return {"status": "ok"}

        t._call_bridge = fake_raw
        self.assertTrue(t.smart_fan_boost(True))
        calls.clear()
        t.call_bridge(["--reset"])
        self.assertEqual(calls[0], ["--reset"])
        self.assertEqual(calls[1][0], "--set-fan")
        self.assertEqual(calls[1][1], 0)
        self.assertIn("85:100", calls[1][2])
        self.assertIn("30:60", calls[1][2])  # boosted curve, NOT user's 30:15!
        t.smart_fan_boost(False)
        calls.clear()
        t.call_bridge(["--reset"])
        self.assertIn("30:15", calls[1][2])  # back to user's curve after boost off

    def test_preflight_lists_competing_tuning_tools(self):
        for tool in ("radeontuner", "moreclocktool", "corectrl", "lact", "capframex"):
            self.assertIn(tool, preflight.KNOWN)

    def test_rt_bvh_shader_uses_race_free_ping_pong(self):
        """GitLab issue #1: GLSL_RT_BVH_SHADER must use separate readonly SrcBuf + writeonly DstBuf (no in-place data[idx] write)."""
        src = autotuner.GLSL_RT_BVH_SHADER.decode("ascii")
        code_lines = "\n".join(ln for ln in src.splitlines() if not ln.strip().startswith("//"))
        self.assertIn("binding = 0) readonly buffer SrcBuf", code_lines)
        self.assertIn("binding = 1) writeonly buffer DstBuf", code_lines)
        self.assertIn("dst_data[idx] = vec4(acc, data[idx].w);", code_lines)
        self.assertNotIn("data[idx] =", code_lines.replace("dst_data[idx] =", ""))

    def test_linux_real_clock_vram_scaling(self):
        """Real Linux RX 9070 XT logs: base_vram=1259 MHz (half of Windows 2518 MHz) must scale steps/reserves by 0.5x."""
        with tempfile.TemporaryDirectory() as td:
            p = _MockPlatform()
            e_win = smart_engine.SmartEngine(p, td, "rock_solid", base_vram=2518, vram_max_offset=300, gpu_name="RX 9070 XT")
            self.assertEqual(e_win._vram_scale, 1.0)
            self.assertEqual(e_win._vstep(25), 25)
            self.assertEqual(e_win._vstep(50), 50)

            e_lin = smart_engine.SmartEngine(p, td, "rock_solid", base_vram=1259, vram_max_offset=241, gpu_name="RX 9070 XT")
            self.assertEqual(e_lin._vram_scale, 0.5)
            self.assertEqual(e_lin._vstep(25), 12)
            self.assertEqual(e_lin._vstep(50), 25)
            self.assertEqual(e_lin._vstep(15), 8)
            e_lin.preheat = lambda *_a, **_kw: {"verdict": "pass"}
            e_lin.vram_hot_soak = lambda _c, v: v

            def fake_run(test, seconds, extra=None, label=None, hot=True):
                # Edge at 1365 MHz real (like real CachyOS log); fail at >= 1367
                if e_lin.vram >= 1367:
                    return {"verdict": "fail", "errors": 5, "parts": {"vram": 5}}
                return {"verdict": "pass", "vram_gbps": 633.0 + (e_lin.vram - 1259) * 0.6, "vram_gb": 12.0}

            e_lin.run = fake_run
            final = e_lin.search_vram(core_override=0)
            # Edge ~1365 minus the scaled Stable reserve (v3.5.31: 75 MHz -> 38 real MHz, NOT 75) -> ~1327 MHz
            self.assertGreaterEqual(final, 1320)
            self.assertLessEqual(final, 1332)

    def test_linux_sysfs_fan_boost_save_restore(self):
        with tempfile.TemporaryDirectory() as td:
            hwmon = os.path.join(td, "hwmon0")
            os.makedirs(hwmon)
            en_p = os.path.join(hwmon, "pwm1_enable")
            pwm_p = os.path.join(hwmon, "pwm1")
            with open(en_p, "w") as f:
                f.write("2\n")
            with open(pwm_p, "w") as f:
                f.write("90\n")
            b = linux_sysfs_bridge.RDNA4LinuxSysfsBridge.__new__(linux_sysfs_bridge.RDNA4LinuxSysfsBridge)
            b.device = td
            b.hwmon = hwmon
            b.gpu_spec = None
            b._fan_saved = None
            b._check = lambda need_root=False: None
            self.assertEqual(b.set_fan_boost(True).get("status"), "ok")
            with open(en_p) as f:
                self.assertEqual(f.read().strip(), "1")
            with open(pwm_p) as f:
                self.assertEqual(f.read().strip(), "255")
            self.assertEqual(b.set_fan_boost(False).get("status"), "ok")
            with open(en_p) as f:
                self.assertEqual(f.read().strip(), "2")

    def test_linux_sysfs_set_vram_retries_on_silent_drop(self):
        with tempfile.TemporaryDirectory() as td:
            od_p = os.path.join(td, "pp_od_clk_voltage")
            od_tpl = "OD_MCLK:\n0: 97Mhz\n1: {cur}Mhz\nOD_RANGE:\nMCLK: 97Mhz 1500Mhz\n"
            with open(od_p, "w") as f:
                f.write(od_tpl.format(cur=1259))
            b = linux_sysfs_bridge.RDNA4LinuxSysfsBridge.__new__(linux_sysfs_bridge.RDNA4LinuxSysfsBridge)
            b.device = td
            b.hwmon = None
            b.gpu_spec = None
            b._fan_saved = None
            b._check = lambda need_root=False: None
            writes = {"n": 0}

            def fake_write_od(cmds):
                writes["n"] += 1
                # First write silently dropped by amdgpu after reset; second write takes effect
                cur = 1259 if writes["n"] == 1 else 1324
                with open(od_p, "w") as f:
                    f.write(od_tpl.format(cur=cur))
                return {"status": "ok"}

            b._write_od = fake_write_od
            old_sleep = linux_sysfs_bridge.time.sleep
            linux_sysfs_bridge.time.sleep = lambda _s: None
            try:
                res = b.set_vram(1324)
            finally:
                linux_sysfs_bridge.time.sleep = old_sleep
            self.assertEqual(res.get("status"), "ok")
            self.assertEqual(writes["n"], 2)

    def test_cooldown_requires_consecutive_cool_samples(self):
        t = autotuner_linux.RDNA4LinuxAutoTuner.__new__(autotuner_linux.RDNA4LinuxAutoTuner)
        temps = iter([60, 72, 60, 58, 57])
        seen = []

        class _B:
            def get_telemetry(self):
                val = next(temps, 55)
                seen.append(val)
                return {"hotspot_c": val}

        t.bridge = _B()
        old_sleep = autotuner_linux.time.sleep
        autotuner_linux.time.sleep = lambda _s: None
        try:
            t.smart_cooldown(65.0, 60)
        finally:
            autotuner_linux.time.sleep = old_sleep
        # Must NOT return after the first 60 (followed by spike to 72); needs 3 consecutive <= 65 samples
        self.assertEqual(seen, [60, 72, 60, 58, 57])

    def test_clock_note_power_limited_ai_no_false_low_warning(self):
        """Heavy 300+ W WMMA AI bursts are power-limited at ~2400-2700 MHz and must not trigger low-boost warning."""
        logs = []
        t = autotuner.RDNA4AutoTuner(log_callback=logs.append)
        t._max_gfx_seen = 3319
        # Power-limited at 2500 MHz / 315 W -> NOT low!
        txt_hi = t._clock_note([2400, 2500, 2550], [305, 315, 310], label="AI pack")
        self.assertNotIn("(low)", txt_hi)
        self.assertFalse(any("did not boost" in m for m in logs))
        # Genuinely idling at 1600 MHz / 55 W -> DOES warn!
        txt_lo = t._clock_note([1500, 1600, 1620], [50, 55, 52], label="AI pack")
        self.assertIn("(low)", txt_lo)
        self.assertTrue(any("did not boost" in m for m in logs))

    def test_smart_engine_short_no_trailing_colon_on_empty_note(self):
        with tempfile.TemporaryDirectory() as td:
            e = smart_engine.SmartEngine(_MockPlatform(), td, "balanced")
            self.assertEqual(e.short({"verdict": "aborted"}), "aborted")
            self.assertEqual(e.short({"verdict": "crash", "note": "driver reset"}), "crash: driver reset")

    def test_abort_during_ai_precheck_stops_before_step_1(self):
        """v3.5.29: user clicking Stop during AI pre-check must abort cleanly without entering Step 1/4 or Preheat."""
        with tempfile.TemporaryDirectory() as td:
            p = _MockPlatform()

            def aborting_ai(_s):
                p.stop_event.set()
                return ("aborted", "Aborted by user")

            p.smart_ai_soak = aborting_ai
            e = smart_engine.SmartEngine(p, td, "balanced")
            e.tool = "fake_tool"
            e.run = lambda test, secs, *a, **kw: {"verdict": "pass", "gemm": "ok", "rt": "ok", "mat": "wmma", "gfx": "ok"}
            res = e.search()
            self.assertIsNone(res)
            self.assertEqual(e.result.get("reason"), "stopped")
            self.assertFalse(any("Step 1/4" in m for m in p.logs))
            self.assertFalse(any("no hotspot sensor" in m for m in p.logs))
            self.assertFalse(any("Optional AI soak not used (aborted" in m for m in p.logs))

    def test_selfcheck_gemmsmall_disables_gemm_instead_of_factory_unstable(self):
        """v3.5.29: gemmsmall-only failure at factory must disable --no-gemm and retry instead of aborting FACTORY UNSTABLE."""
        with tempfile.TemporaryDirectory() as td:
            p = _MockPlatform()
            e = smart_engine.SmartEngine(p, td, "balanced")
            e.cfg["ai_s"] = 0
            e.tool = "fake_tool"
            calls = []

            def fake_run(test, secs, *a, **kw):
                calls.append((test, list(e.mat_args)))
                if test == "gemm":
                    return {"verdict": "pass", "gemm": "ok"}
                if "--no-gemm" not in e.mat_args:
                    return {"verdict": "fail", "errors": 3, "parts": {"gemmsmall": 3}, "mat": "wmma", "gfx": "ok"}
                return {"verdict": "pass", "rt": "ok", "mat": "wmma", "gfx": "ok"}

            e.run = fake_run
            self.assertTrue(e.selfcheck())
            self.assertIn("--no-gemm", e.mat_args)

    def test_clock_note_filters_startup_idle_and_scales_power_for_9060xt(self):
        """v3.5.29: startup idle readings (<45 W) must not drag p90 down, and 160 W RX 9060 XT uses relative power floor."""
        logs = []
        t = autotuner.RDNA4AutoTuner(log_callback=logs.append)
        t._max_gfx_seen = 3200
        t.state["baseline_power_w"] = 160
        # 5 startup idle readings + 5 active readings at 150 W / 2600 MHz
        clks = [400, 420, 450, 500, 520, 2500, 2550, 2580, 2600, 2620]
        pws = [20, 22, 25, 28, 30, 145, 150, 152, 155, 148]
        txt = t._clock_note(clks, pws, label="AI pack")
        self.assertNotIn("(low)", txt)
        self.assertFalse(any("did not boost" in m for m in logs))


if __name__ == "__main__":
    unittest.main()

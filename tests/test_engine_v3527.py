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

import autotuner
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
            e = smart_engine.SmartEngine(p, td, "balanced", vram_oc=True, base_vram=2500, vram_max_offset=100, gpu_name="RX 9070 XT")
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


if __name__ == "__main__":
    unittest.main()

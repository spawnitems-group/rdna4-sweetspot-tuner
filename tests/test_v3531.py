"""v3.5.31: no more driver crashes - final-soak reserve, cold-boot VRAM reserve, blue-screen self-healing."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import _isolate  # noqa: F401,E402
import autotuner  # noqa: E402
import smart_engine  # noqa: E402
from test_engine_v3527 import _MockPlatform  # noqa: E402


class TestV3531(unittest.TestCase):
    def test_final_soak_failure_adds_full_preset_reserve(self):
        """-62 mV fails the soak at the final values -> -62 + 12 (Standard) = -50 mV, not -57 mV."""
        with tempfile.TemporaryDirectory() as td:
            e = smart_engine.SmartEngine(_MockPlatform(), td, "balanced", base_vram=2518, gpu_name="RX 9070 XT")
            calls = []

            def soak(core, vram):
                calls.append(core)
                e._soak_fail = core < -55          # fails at -62, clean at -50
                return vram
            e.vram_hot_soak = soak
            uv, vram = e.combo_soak(-62, 2768)
            self.assertEqual(uv, -50)
            self.assertEqual(vram, 2768)
            self.assertEqual(calls, [-62, -50])

    def test_second_final_soak_failure_steps_5mv(self):
        with tempfile.TemporaryDirectory() as td:
            e = smart_engine.SmartEngine(_MockPlatform(), td, "balanced", base_vram=2518, gpu_name="RX 9070 XT")
            e.vram_hot_soak = lambda core, vram: (setattr(e, "_soak_fail", core < -46), vram)[1]
            uv, _ = e.combo_soak(-62, 2768)
            self.assertEqual(uv, -45)               # -62 -> -50 (+12) -> -45 (+5)

    def test_vram_reserves_include_cold_boot_margin(self):
        self.assertEqual(smart_engine.PRESETS["rock_solid"]["vram_guard"], 75)
        self.assertEqual(smart_engine.PRESETS["balanced"]["vram_guard"], 50)
        self.assertEqual(smart_engine.PRESETS["aggressive"]["vram_guard"], 25)

    def test_logon_heal_catches_gpu_blue_screens(self):
        src = autotuner.logon_script_text()       # v3.5.33: the script text lives in windows_logon_script.py
        self.assertIn("-in 278,279,321", src)                     # Kernel-Power 41 bugcheck 0x116 / 0x117 / 0x141
        self.assertIn("BugCheck|WER-SystemErrorReporting", src)


if __name__ == "__main__":
    unittest.main()

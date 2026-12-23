"""v3.5.33: input checks, stability report, engine split into modules, shared shaders, CI file, new UI texts in every language."""
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import _isolate  # noqa: F401,E402

import autotuner  # noqa: E402
import autotuner_linux  # noqa: E402
import check_report  # noqa: E402
import engine_voltage  # noqa: E402
import i18n  # noqa: E402
import smart_engine  # noqa: E402
import ui_checks  # noqa: E402
from test_engine_v3527 import _MockPlatform  # noqa: E402


def _read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


class TestInputChecks(unittest.TestCase):
    def test_parse_int(self):
        for text, val in (("-60", -60), (" 2700 ", 2700), ("+5", 5), ("−60", -60), ("0", 0)):
            self.assertEqual(ui_checks.parse_int(text), val, text)
        for text in ("", "x", "6o", "-", "--5", "1.5", None, "5-"):
            self.assertIsNone(ui_checks.parse_int(text), text)

    def test_minutes(self):
        self.assertEqual(ui_checks.check_minutes("10"), (10, None))
        for bad in ("0", "1", "241", "ten", ""):
            v, err = ui_checks.check_minutes(bad)
            self.assertIsNone(v)
            self.assertIn("from 2 to 240", err)

    def test_own_values(self):
        self.assertEqual(ui_checks.check_own_values("-60", "", "0"), ((-60, None, 0), None))
        self.assertEqual(ui_checks.check_own_values("", "2700", ""), ((0, 2700, 0), None))
        self.assertIn("Voltage", ui_checks.check_own_values("+60", "", "0")[1])        # positive = overvolt, a typo
        self.assertIn("Voltage", ui_checks.check_own_values("-600", "", "0")[1])
        self.assertIn("Memory", ui_checks.check_own_values("-60", "27000", "0")[1])
        self.assertIn("Power limit", ui_checks.check_own_values("-60", "", "x")[1])

    def test_message_is_translated_then_filled(self):
        _v, err = ui_checks.check_minutes("0", translate=lambda s: s.replace("Duration", "Dauer"))
        self.assertTrue(err.startswith("Dauer"))
        self.assertIn("240", err)


def _tests_tally():
    return {"mixed screen": {"runs": 3, "passed": 3, "errors": 0, "hot_max": 81, "clk_max": 3240, "pwr_max": 304,
                             "gbps_min": 0, "gbps_max": 0, "seconds": 81, "last": "pass"},
            "graphics memory (near-full)": {"runs": 3, "passed": 2, "errors": 14, "hot_max": 86, "clk_max": 3100,
                                            "pwr_max": 290, "gbps_min": 640.2, "gbps_max": 646.0, "seconds": 180,
                                            "last": "14 wrong results (vram 14)"}}


class TestStabilityReport(unittest.TestCase):
    def test_pass_report(self):
        r = {"mode": "tuned", "ok": True, "minutes": 10, "rounds": 3, "hot_max": 86, "uv": -47, "vram": 2768, "power": -10}
        t = check_report.build_report(r, {"mixed screen": _tests_tally()["mixed screen"]}, gpu="AMD Radeon RX 9070 XT",
                                      driver="32.0.31044", app_version="v3.5.33", when="2026-12-09 15:00")
        self.assertIn("Result    : STABLE", t)
        self.assertIn("voltage -47 mV | memory 2768 MHz | power limit -10 %", t)
        self.assertIn("AMD driver 32.0.31044", t)
        self.assertIn("mixed screen", t)
        self.assertIn("All required stages completed without a wrong result.", t)

    def test_fail_report_names_the_failing_test_and_the_fix(self):
        r = {"mode": "custom", "ok": False, "why": "graphics memory (near-full): 14 wrong results", "minutes": 10,
             "rounds": 3, "uv": -80, "vram": None, "power": 0}
        t = check_report.build_report(r, _tests_tally())
        self.assertIn("NOT STABLE", t)
        self.assertIn("memory factory", t)
        self.assertIn("  -> graphics memory (near-full): 14 wrong results (vram 14)", t)
        self.assertIn("640-646 GB/s", t)
        self.assertIn("10-20 mV less undervolt", t)
        self.assertNotIn("  -> mixed screen", t)

    def test_saved_without_private_paths(self):
        with tempfile.TemporaryDirectory() as td:
            path = check_report.save_report(td, check_report.build_report({"mode": "stock", "ok": None}), when="2026-12-09_1500")
            self.assertEqual(os.path.basename(path), "stability_2026-12-09_1500.txt")
            with open(path, encoding="utf-8") as f:
                txt = f.read()
            self.assertIn("NOT FINISHED", txt)
            self.assertNotIn(td, txt)
            self.assertNotIn(os.path.expanduser("~"), txt)


class _Clock:
    """Fake clock for engine_voltage: every test run advances it by its length (a 2-minute check takes no real time)."""

    def __init__(self):
        self.t = 1_000_000.0

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def strftime(self, *a):
        return "2026-12-09 15:00"


class TestValidateTally(unittest.TestCase):
    def _engine(self, td, fail_test=None):
        e = smart_engine.SmartEngine(_MockPlatform(), td, "balanced", base_vram=2518, gpu_name="RX 9070 XT")
        e.tool = "rdna4_stress"
        clock = _Clock()
        e.selfcheck = lambda: True
        e.p.smart_cooldown = lambda *_a: True
        e.p.confirm_profile = lambda *_a: True
        e.preheat = lambda *_a, **_k: {"verdict": "pass"}
        e.ai_probe = lambda _s: ("skip", "no ROCm")

        def run(test, sec, extra=None, *_a, **_k):
            clock.t += sec
            if test == fail_test:
                return {"verdict": "fail", "errors": 7, "parts": {"vram": 7}, "hot_max": 88, "elapsed": sec}
            return {"verdict": "pass", "rc": 0, "test": test, "tool": "rdna4_stress", "ok": True, "checks": 10,
                    "seconds": sec, "errors": 0, "pcie_errors": 0, "hang": False, "device_lost": False, "hot_max": 80 + len(test), "hot_avg": 70, "clk_max": 3200, "pwr_avg": 300.4,
                    "elapsed": sec, **({"vram_gbps": 641.5} if test == "vram" else {})}
        e.run = run
        return e, clock

    def test_every_test_is_counted(self):
        with tempfile.TemporaryDirectory() as td:
            e, clock = self._engine(td)
            with mock.patch.object(engine_voltage, "time", clock):
                res = e.validate(-47, 2768, -10, None, 5, "tuned values")
            self.assertTrue(res["ok"])
            t = e.check_tests
            self.assertEqual(set(t), {"mixed screen (boost, load jumps, AI cycles, RT)", "full suite (all engines)",
                                      "variable load sweep (15-100 % V/F curve)",
                                      "graphics memory (near-full)", "game load with frame-time spikes",
                                      "cold boost (idle -> light load, highest clock)",
                                      "deep idle -> load jump (Alt-Tab / menus)"})
            self.assertTrue(all(v["runs"] == v["passed"] and v["errors"] == 0 for v in t.values()))
            self.assertEqual(t["graphics memory (near-full)"]["gbps_max"], 641.5)
            self.assertEqual(t["full suite (all engines)"]["pwr_max"], 300)

    def test_failing_test_is_recorded(self):
        with tempfile.TemporaryDirectory() as td:
            e, clock = self._engine(td, fail_test="vram")
            with mock.patch.object(engine_voltage, "time", clock):
                res = e.validate(-80, None, 0, None, 5, "own values")
            self.assertFalse(res["ok"])
            vr = e.check_tests["graphics memory (near-full)"]
            self.assertEqual((vr["runs"], vr["passed"], vr["errors"]), (1, 0, 7))
            self.assertIn("7 wrong results", vr["last"])
            self.assertIn("-> graphics memory (near-full): 7 wrong results",
                          check_report.build_report({"mode": "custom", "ok": False}, e.check_tests))


class TestCodeLayout(unittest.TestCase):
    def test_engine_split_keeps_the_whole_class(self):
        for name in ("search", "search_uv", "search_vram", "vram_hot_soak", "combo_soak", "harden", "_harden_rounds",
                     "ai_probe", "search_power", "_search_power", "validate", "hang_guard", "_run", "selfcheck"):
            self.assertTrue(callable(getattr(smart_engine.SmartEngine, name, None)), name)
        for name in ("PRESETS", "MAX_HOTSPOT_C", "HARD_HOTSPOT_C", "FAN_RAMP_GRACE_S", "tool_path", "estimate_seconds",
                     "manual_vram_test", "REQUIRED_PLATFORM_METHODS"):
            self.assertTrue(hasattr(smart_engine, name), name)      # still reachable as smart_engine.<name>

    def test_no_engine_file_is_huge(self):
        for f in ("smart_engine.py", "engine_common.py", "engine_runner.py", "engine_voltage.py", "engine_vram.py",
                  "engine_harden.py", "engine_power.py"):
            self.assertLess(os.path.getsize(os.path.join(ROOT, f)), 40_000, f)

    def test_shaders_shared_by_windows_and_linux(self):
        for name in ("GLSL_INIT_SHADER", "GLSL_CORE_SHADER", "GLSL_VRAM_BW_SHADER"):
            self.assertIs(getattr(autotuner, name), getattr(autotuner_linux, name))
        self.assertNotIn('GLSL_CORE_SHADER = b"""', _read("autotuner.py") + _read("autotuner_linux.py"))

    def test_ci_runs_lint_python_matrix_and_simulation(self):
        ci = _read(".gitlab-ci.yml")
        self.assertIn("ruff check .", ci)
        self.assertIn('PY: ["3.10", "3.11", "3.12", "3.13"]', ci)
        self.assertIn("tests/run_sim.py", ci)
        self.assertRegex(ci, r'ADLX_REF: "v\d')                 # pinned SDK, not "main"
        self.assertIn('select = ["E", "F", "W", "B"]', _read("pyproject.toml"))
        self.assertIn("tests/check_ps_syntax.ps1", ci)        # the sign-in script is parsed by PowerShell on every push
        self.assertIn("Parser]::ParseFile", _read("tests/check_ps_syntax.ps1"))

    def test_publish_copies_every_module(self):
        path = os.path.join(ROOT, "Publish_GitLab.bat")
        if not os.path.exists(path):
            self.skipTest("Publish_GitLab.bat is not in the public repository")
        self.assertRegex(_read("Publish_GitLab.bat"), r"for %%f in \([^)]*\*\.py\) do")


class TestNewTextsTranslated(unittest.TestCase):
    NEW = [ui_checks.MSG_MINUTES, ui_checks.MSG_VRAM_MINUTES, ui_checks.MSG_UV, ui_checks.MSG_VRAM, ui_checks.MSG_POWER]

    def _ui_strings(self):
        src = _read("app_ui.py")
        start = src.index("def open_help(")
        block = src[start:src.index("def open_lang_popup(")]
        found = re.findall(r'_\("((?:[^"\\]|\\.)*)"(?:\s*\n?\s*"((?:[^"\\]|\\.)*)")*', block)
        texts = []
        for m in re.finditer(r'_\(((?:"(?:[^"\\]|\\.)*"\s*)+)\)', block):
            parts = re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1))
            texts.append("".join(parts).replace('\\"', '"'))
        self.assertTrue(found)
        return texts + ["Quick start in 3 steps and answers to common problems (F1).",
                        "Open the stability report (every test, errors, temperatures) …"]

    def test_all_languages_have_the_new_texts(self):
        keys = self.NEW + self._ui_strings()
        self.assertGreaterEqual(len(keys), 15)
        for code in i18n.CODES:
            if code == "en":
                continue
            t = i18n._module(code).T
            for k in keys:
                self.assertIn(k, t, f"i18n_{code}: {k}")
                self.assertEqual(re.findall(r"\{\w+\}", k), re.findall(r"\{\w+\}", t[k]), f"i18n_{code} placeholders: {k}")


if __name__ == "__main__":
    unittest.main()

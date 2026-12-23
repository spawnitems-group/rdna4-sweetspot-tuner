"""4.3.1 regressions: interrupted monitoring, matrix edge, AI test, GPU timeouts at sign-in. No real driver or load."""
from pathlib import Path
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import _isolate  # noqa: F401
import windows_logon_script
from backends import SensorDelay
from backends.mock import Backend
from backends.windows import bridge
from engine import aitest, probe
from engine.options import Options
from engine.quality import Window
from engine.search import AI_RESERVE_MV, FOCUS, HARDEN, Search, Unstable
from engine.session import Session
from ui.language import Language


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.hw = Backend(4)
        self.events = []
        self.s = Session(self.hw, Path(self.temp.name), lambda k, **e: self.events.append(dict(kind=k, **e)),
                         threading.Event(), True)
        self.addCleanup(self.s.close)
        self.original = self.hw.probe

    def stages(self):
        return [row["stage"] for row in self.s.records if "stage" in row]

    def logs(self):
        return [e["message"] for e in self.events if e["kind"] == "log"]


class GapTests(Base):
    def test_window_separates_a_gap_from_stale_or_frozen_data(self):
        def window(times, **extra):
            w = Window()
            for i, now in enumerate(times):
                w.add(dict(power_w=200 + i, hotspot_c=70, gpu_mhz=2800, **extra), now)
            return w.finish({}, "alu")
        self.assertTrue(window((0, 1, 5.1, 6))["sample_gap"])
        self.assertTrue(window((0, 1, 5.1, 6))["invalid_sensor"])
        self.assertNotIn("sample_gap", window((0, 1, 2, 3)))
        self.assertNotIn("sample_gap", window((0, 1, 5.1, 6), sample_age_s=3))
        w = Window()
        for i in range(12):
            w.add(dict(power_w=200, hotspot_c=70, gpu_mhz=2800), i * 3)
        self.assertNotIn("sample_gap", w.finish({}, "alu"))

    def flaky(self, stage, count, **extra):
        left = [count]

        def run(name, seconds, watch):
            data = self.original(name, seconds, watch)
            if name == stage and left[0]:
                left[0] -= 1
                data.update(invalid_sensor=True, sample_gap=True, **extra)
            return data
        return patch.object(self.hw, "probe", side_effect=run)

    def test_single_gap_repeats_the_stage_and_search_completes(self):
        with self.flaky("alu", 1):
            result = self.s.execute("search")
        self.assertEqual(result["uv"], -61)
        self.assertEqual(self.s.analysis["verdict"], "improve")
        self.assertFalse(self.s.analysis["noisy"])
        self.assertEqual(sum("Messlücke bei alu" in line for line in self.logs()), 1)

    def test_permanent_gaps_stop_and_restore(self):
        before = self.hw.snapshot()
        with self.flaky("alu", 99), self.assertRaisesRegex(RuntimeError, "dreimal"):
            self.s.execute("search")
        self.assertEqual(self.stages(), ["alu"] * 3)
        self.assertEqual(self.hw.snapshot(), before)

    def test_error_during_a_gap_is_an_error_and_not_repeated(self):
        with self.flaky("screen", 1, errors=2), self.assertRaises(Unstable):
            self.s.execute("single", single=("screen", 10))
        self.assertEqual(self.stages(), ["screen"])

    def test_stale_sensor_still_stops_at_once(self):
        def stale(name, seconds, watch):
            return {**self.original(name, seconds, watch), "invalid_sensor": True}
        with patch.object(self.hw, "probe", side_effect=stale), self.assertRaisesRegex(RuntimeError, "veraltet"):
            self.s.execute("search")
        self.assertEqual(self.stages(), ["alu"])

    def test_late_reading_is_requested_again_but_a_reset_still_stops(self):
        sample, left = self.hw.sample, [1]

        def late():
            if self.s.snapshot is not None and left[0]:
                left[0] -= 1
                raise SensorDelay("Zeitüberschreitung beim Sensorabruf.")
            return sample()
        with patch.object(self.hw, "sample", side_effect=late):
            self.s.execute("search")
        self.assertEqual(left, [0])

        def reset(*_):
            self.hw.fault = "reset"
            raise SensorDelay("ADLX")
        with patch.object(self.hw, "probe", side_effect=reset) as load, self.assertRaisesRegex(RuntimeError, "GPU-Reset"):
            self.s.execute("search")
        self.assertEqual(load.call_count, 1)

    def test_active_profile_survives_two_late_readings_but_not_three(self):
        self.s.execute("apply", {"uv": -40})
        with patch.object(self.hw, "sample", side_effect=SensorDelay("ADLX")):
            self.s.monitor()
            self.s.monitor()
        self.s.monitor()
        self.assertEqual((self.s.late, self.hw.values["uv"]), (0, -40))
        with patch.object(self.hw, "sample", side_effect=SensorDelay("ADLX")):
            self.s.monitor()
            self.s.monitor()
            with self.assertRaises(SensorDelay):
                self.s.monitor()
        with patch.object(self.hw, "sample", side_effect=RuntimeError("Sensor")), self.assertRaises(RuntimeError):
            self.s.monitor()

    def test_bridge_reports_only_a_timeout_as_delay(self):
        sensors = bridge._Sensors()
        for error, kind in ((SensorDelay("x"), SensorDelay), (OSError("x"), RuntimeError), (RuntimeError("x"), RuntimeError)):
            with patch.object(sensors, "_request", side_effect=error), self.assertRaises(RuntimeError) as caught:
                sensors.read([])
            self.assertIs(type(caught.exception), kind)
        import subprocess
        with patch.object(bridge.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 8)), self.assertRaises(SensorDelay):
            bridge._invoke("--status")


class EdgeTests(Base):
    def matrix_edge(self, edge, stages=("aicycle",)):
        def run(name, seconds, watch):
            data = self.original(name, seconds, watch)
            if name in stages and self.hw.values["uv"] < edge:
                data["errors"] = 1
            return data
        return patch.object(self.hw, "probe", side_effect=run)

    def test_matrix_errors_move_the_edge(self):
        with self.matrix_edge(-50):
            result = self.s.execute("search")
        self.assertEqual(self.s.analysis["limits"]["uv"], -47)
        self.assertEqual(result["uv"], -23)
        self.assertEqual(self.s.analysis["verdict"], "improve")

    def test_no_undervolt_if_the_matrix_tests_never_pass(self):
        with self.matrix_edge(0, ("gemm",)):
            result = self.s.execute("search")
        self.assertEqual(result["uv"], 0)

    def test_final_check_contains_the_matrix_cycle(self):
        self.assertIn(("aicycle", 60), HARDEN)
        with self.matrix_edge(-50), self.assertRaises(Unstable):
            self.s.execute("apply", {"uv": -60})
        self.assertEqual(self.hw.values["uv"], 0)

    def test_unsupported_matrix_stages_are_left_out(self):
        self.assertEqual(self.s.focus(), FOCUS)
        self.s.mock = False
        self.s.vulkan = {"fp16": True, "gemm": False}
        self.assertEqual([n for n, _ in self.s.focus()], ["aicycle", "mat", "matjump"])
        self.s.vulkan = {}
        self.assertEqual([n for n, _ in self.s.focus()], ["aicycle"])

    def test_graphics_error_in_memory_test_raises_voltage_not_the_memory_limit(self):
        def run(name, seconds, watch):
            data = self.original(name, seconds, watch)
            if name == "vram" and self.hw.values["vram"] > 2518 and self.hw.values["uv"] < -45:
                data.update(errors=8, parts={"vram": 0, "gfx": 8})
            return data
        with patch.object(self.hw, "probe", side_effect=run):
            result = self.s.execute("search")
        self.assertEqual(result["uv"], -41)
        self.assertGreater(result["vram"], 2518)
        self.assertEqual({c["cause"] for c in self.s.analysis["corrections"]}, {"compute"})

    def test_memory_error_or_unknown_part_stays_a_memory_error(self):
        for parts, cause in (({"vram": 3, "gfx": 1}, "memory"), ({}, "memory"), ({"vram": 0, "gfx": 1}, "compute")):
            search = Search(self.hw.describe(), None, lambda *_, p=parts: dict(errors=1, parts=p), None)
            with self.assertRaises(Unstable) as caught:
                search.clean("vram", 10)
            self.assertEqual(caught.exception.cause, cause)

    def test_matrix_commands_run_hot_and_hold_memory(self):
        seen = []

        def stop(cmd, *_):
            seen.append(cmd)
            raise InterruptedError
        with patch.object(probe, "TOOL", Path(sys.executable)), patch.object(probe, "supervise", side_effect=stop):
            for stage, fill in (("aicycle", 12), ("aicycle", None), ("gemm", None), ("boost", None)):
                with self.assertRaises(InterruptedError):
                    probe.run(3, stage, 60, None, fill)
        self.assertIn("--hold", seen[0])
        self.assertEqual(seen[0][seen[0].index("--fill-gb") + 1], "12")
        self.assertNotIn("--hold", seen[1])
        self.assertEqual(["--hot" in cmd for cmd in seen], [True, True, True, False])


class AiTests(Base):
    def search(self, ai, edge=-200, options=None):
        """Real Search on the simulated card, with an added AI stage."""
        used = []

        def test(name, seconds):
            used.append(name)
            if name != "ai":
                return self.original(name, seconds, lambda: None)
            if edge is None:
                raise aitest.Unavailable("Der KI-Test läuft auf diesem System nicht.")
            return dict(errors=int(self.hw.values["uv"] < edge))
        search = Search(self.hw.describe(), self.hw.apply, test, lambda *_: None, options or Options(), ai=ai)
        return search, used

    def test_ai_errors_limit_the_undervolt_and_final_check_includes_ai(self):
        search, used = self.search(True, -40)
        self.assertEqual(search.run()["uv"], -13)  # 16 mV and 8 mV for a matrix edge
        self.assertIn("ai", search.analysis["tests"])
        self.assertLess(len(used) - used[::-1].index("ai"), len(used) - len(HARDEN))

    def test_missing_pack_adds_a_reserve(self):
        for safety, base in (("standard", 16), ("stable", 28), ("aggressive", 8)):
            search, used = self.search(False, options=Options(safety=safety))
            self.assertEqual(search.run()["uv"], -77 + base + AI_RESERVE_MV[safety])
            self.assertNotIn("ai", used)
            self.assertIn("ai_missing", search.analysis["warnings"])

    def test_unusable_library_counts_as_missing(self):
        search, used = self.search(True, None)
        self.assertEqual(search.run()["uv"], -77 + 16 + 24)
        self.assertEqual(used.count("ai"), 1)

    def test_wrong_results_at_factory_settings_stop(self):
        search, _ = self.search(True, 1)
        with self.assertRaisesRegex(Unstable, "ai meldet 1"):
            search.run()

    def test_reply_is_checked(self):
        good = dict(ok=True, cycles=500, seconds=10.1, pci_bus=3, reason="")
        self.assertEqual(aitest.verify(0, good, 10, 3)["errors"], 0)
        self.assertEqual(aitest.verify(2, {**good, "ok": False, "reason": "wrong result in the 768"}, 10, 3)["errors"], 1)
        with self.assertRaises(aitest.Unavailable):
            aitest.verify(3, {**good, "ok": False, "pci_bus": -1}, 10, 3)
        for rc, change in ((0, dict(pci_bus=4)), (0, dict(cycles=0)), (0, dict(seconds=2)), (1, {}), (0, dict(ok=False)),
                           (2, dict(ok=False, reason="GPU error during load burst (driver reset?)"))):
            with self.subTest(change=change), self.assertRaises(RuntimeError) as caught:
                aitest.verify(rc, {**good, **change}, 10, 3)
            self.assertNotIsInstance(caught.exception, aitest.Unavailable)
        with self.assertRaises(RuntimeError):
            aitest.verify(0, None, 10, 3)

    def test_pack_is_found_only_when_complete_and_for_this_gpu(self):
        root = Path(self.temp.name) / "kit"
        (root / "ai_pack").mkdir(parents=True)
        (root / aitest.PROBE).write_bytes(b"x")
        (root / "ai_pack" / "a.dll").write_bytes(b"library")
        pack = dict(format=aitest.ai_pack.PACK_FORMAT, arch="gfx1201", files=["a.dll"],
                    sha256={"a.dll": aitest.ai_pack._sha256_b64(root / "ai_pack" / "a.dll")})
        (root / "ai_pack" / "pack.json").write_text(json.dumps(pack))
        with patch.object(aitest, "BIN", Path(self.temp.name) / "empty"):
            self.assertEqual(aitest.locate(root, "AMD Radeon RX 9070 XT"), (root / aitest.PROBE, root / "ai_pack"))
            self.assertIsNone(aitest.locate(root, "AMD Radeon RX 9060 XT"))
            self.assertIsNone(aitest.locate(root, "AMD Radeon RX 6800 XT"))
            (root / "ai_pack" / "a.dll").write_bytes(b"damaged")
            self.assertIsNone(aitest.locate(root, "AMD Radeon RX 9070 XT"))

    @unittest.skipIf(os.name == "nt", "POSIX test script")
    def test_child_process_is_monitored_and_killed_on_a_fault(self):
        script = Path(self.temp.name) / "probe"
        script.write_text("#!/bin/sh\nsleep 1.2\necho '{\"ok\": true, \"cycles\": 9, \"seconds\": 1.0, \"pci_bus\": 3}'\n")
        script.chmod(0o755)
        kit, seen = (script, Path(self.temp.name)), []
        sample = dict(power_w=200, hotspot_c=70)
        self.assertEqual(aitest.run(kit, 3, 1, lambda: seen.append(1) or sample)["errors"], 0)
        self.assertGreaterEqual(len(seen), 2)

        def hot():
            raise RuntimeError("Hotspot")
        with self.assertRaisesRegex(RuntimeError, "Hotspot"):
            aitest.run(kit, 3, 1, hot)


class TextTests(unittest.TestCase):
    def test_new_messages_are_translated(self):
        en = Language(False, code="en")
        self.assertEqual(en.tr("Messlücke bei alu. Test wird wiederholt."), "Gap in monitoring during alu. Repeating the test.")
        self.assertEqual(en.tr("Matrixtests bei -95 mV"), "Matrix tests at -95 mV")
        self.assertEqual(en.tr("KI-Testpaket fehlt. Zusätzliche Reserve 24 mV"), "AI test pack missing. Extra margin 24 mV")

    def test_sign_in_script_reads_gpu_timeouts_once(self):
        text = windows_logon_script.TEMPLATE
        self.assertIn("ProviderName='Windows Error Reporting'", text)
        for code in ("116", "117", "141", "142"):
            self.assertIn(f"$p -contains '{code}'", text)
        self.assertIn("'healed_reports'", text)
        self.assertLess(text.index("$seen -notcontains"), text.index("$ev += $wer"))


if __name__ == "__main__":
    unittest.main()

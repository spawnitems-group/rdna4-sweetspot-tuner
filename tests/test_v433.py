"""4.3.3 regressions: complete mixed test, usable results on a real card, PyTorch test. No real driver or load."""
from pathlib import Path
import json
import os
import re
import sys
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

import _isolate  # noqa: F401
from backends.mock import Backend
from engine import aitest, evidence, probe
from engine.options import Options
from engine.search import AI, HARDEN, MODEL, Overheat, Search
from engine.session import Session, error_code
from ui.language import Language

try:
    from ui.insights import ERROR_NAMES, assistance
except ImportError:  # no Tk
    ERROR_NAMES = None

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = {"boost", "transient", "vram", "gfxburst", "varload"}


def reply(parts, name="suite", seconds=75.):
    return dict(tool="rdna4_stress", protocol=2, test=name, ok=True, errors=0, pcie_errors=0, checks=9, seconds=seconds,
                hang=False, device_lost=False, parts=dict.fromkeys(parts, 0), note=r"D:\private\secret",
                info=dict(pci_bus=3, vendor=0x1002))


class RotationTests(unittest.TestCase):
    """Replay the time slices of the native suite with the constants from its source."""
    def setUp(self):
        text = (ROOT / "rdna4_stress.cpp").read_text(encoding="utf-8")
        self.code = text[text.index('t == "suite" || t == "selfcheck") {'):]
        self.code = self.code[:self.code.index("fail_init(")]
        self.steps = {}
        for line in self.code.splitlines():
            names = re.findall(r'part\("(\w+)"', line)
            for case in re.findall(r"case (\d+):", line):
                self.steps[int(case)] = names[0]

    def replay(self, seconds, overrun, guard=True):
        now, k, seen = 0., 0, set()
        while now < seconds:
            left = min(max(4., seconds / 50), seconds - now)
            if guard and k < 25:
                left = min(left, (seconds - now) / (25 - k))
            seen.add(self.steps[k % 25])
            now, k = now + left + overrun, k + 1
        return seen

    def test_every_part_runs_for_all_durations(self):
        self.assertEqual(set(self.steps), set(range(25)))
        self.assertIn("if (k < 25) left = std::min(left, (t_end - now_s()) / (25 - k));", self.code)
        for seconds in (75, 113, 120, 180, 270, 810):
            for overrun in (0, .1, .4):
                with self.subTest(seconds=seconds, overrun=overrun):
                    self.assertEqual(self.replay(seconds, overrun), set(self.steps.values()))

    def test_old_schedule_missed_the_parts_that_ended_the_real_run(self):
        self.assertEqual(REQUIRED - self.replay(75, 0, guard=False), {"gfxburst", "varload"})


@unittest.skipUnless(os.name == "nt", "Nur unter Windows")
class StartTests(unittest.TestCase):
    """The real run on 23 December used the previous build. Stubs only, nothing is compiled or started for real."""
    def start(self, built, build_ok=True):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            app = root / "dist" / "SweetSpot"
            app.mkdir(parents=True)
            (root / "engine").mkdir()
            (root / "engine" / "__init__.py").write_text('"""Doc."""\n\nVERSION = "4.3.3"\n')
            shutil.copy(ROOT / "Start_Tuner.bat", root)
            shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "hostname.exe", app / "SweetSpot.exe")
            if built:
                (app / "VERSION.txt").write_text(built + "\n")
            (root / "Build_Windows.bat").write_text("@echo off\necho BUILD-RAN\nexit /b %d\n" % (not build_ok))
            done = subprocess.run(["cmd", "/c", str(root / "Start_Tuner.bat")], stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, errors="replace", timeout=30)
            return done.returncode, "BUILD-RAN" in done.stdout, os.environ["COMPUTERNAME"].lower() in done.stdout.lower()

    def test_current_build_starts_directly(self):
        self.assertEqual(self.start("4.3.3"), (0, False, True))

    def test_old_or_unknown_build_is_rebuilt_first(self):
        self.assertEqual(self.start("4.3.2"), (0, True, True))
        self.assertEqual(self.start(None), (0, True, True))

    def test_failed_build_never_starts_the_old_version(self):
        self.assertEqual(self.start("4.3.2", build_ok=False), (1, True, False))


class EvidenceTests(unittest.TestCase):
    def test_incomplete_result_is_a_verifier_problem_without_private_text(self):
        with self.assertRaises(probe.NoEvidence) as caught:
            probe.verify(0, reply({"boost", "transient", "vram"}), "suite", 75, 3)
        self.assertEqual(caught.exception.facts["parts"], ["boost", "transient", "vram"])
        self.assertNotIn("secret", json.dumps(caught.exception.facts))
        self.assertEqual(error_code(caught.exception), "verifier")
        self.assertTrue(probe.verify(0, reply(REQUIRED), "suite", 75, 3)["ok"])
        with self.assertRaises(probe.NoEvidence):
            probe.verify(0, reply(REQUIRED, seconds=40.), "suite", 75, 3)
        with self.assertRaises(probe.NoEvidence):
            aitest.verify(0, None, 8, 3)

    def test_history_names_the_interrupted_test(self):
        with tempfile.TemporaryDirectory() as folder:
            hw = Backend(4)
            s = Session(hw, Path(folder), lambda *_, **__: None, threading.Event(), True)
            original = hw.probe

            def run(name, seconds, watch):
                if name == "suite":
                    raise probe.NoEvidence("Unvollständige Prüfabschnitte bei suite.", reply({"boost"}))
                return original(name, seconds, watch)
            before = hw.snapshot()
            with patch.object(hw, "probe", side_effect=run), self.assertRaises(probe.NoEvidence) as caught:
                s.execute("search", options=Options(goal="quiet"))
            self.assertEqual(hw.snapshot(), before)
            s.record_outcome("search", "error", caught.exception)
            last = next(s.archive.records(s.device))["run"]
            self.assertEqual(last["error_code"], "verifier")
            event = [e for e in last["events"] if "interrupted" in e][-1]
            self.assertEqual((event["interrupted"], event["parts"], event["error_code"]), ("suite", ["boost"], "verifier"))
            s.close()

    @unittest.skipUnless(ERROR_NAMES, "Tk fehlt")
    def test_all_languages_explain_it(self):
        texts = ERROR_NAMES["verifier"], assistance("Unvollständige Prüfabschnitte bei suite.", code="verifier")
        self.assertIn("Prüfprogramm", texts[1])
        for code in ("en", "fr", "es", "pt", "uk", "hi", "ja", "zh", "ar"):
            for text in texts:
                self.assertNotEqual(Language(False, code=code).tr(text), text)



class CardTests(unittest.TestCase):
    """The run of 23 December would have ended without a recommendation even with a complete mixed test."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.hw = Backend(4)
        self.s = Session(self.hw, Path(self.temp.name), lambda *_, **__: None, threading.Event(), True)
        self.addCleanup(self.s.close)
        self.original = self.hw.probe

    def search(self, start, change=None, goal="balanced"):
        self.hw.tick = 0
        self.hw.apply(start)
        before = self.hw.snapshot()
        last = [""]

        def run(name, seconds, watch):
            data = self.original(name, seconds, watch)
            if change:
                change(name, last[0], data)
            last[0] = name
            return data
        with patch.object(self.hw, "probe", side_effect=run):
            result = self.s.execute("search", options=Options(goal=goal))
        self.assertEqual(self.hw.snapshot(), before)
        return result, self.s.analysis

    def test_start_values_next_to_the_error_edge_are_no_benchmark(self):
        for start, close in (({"uv": -76}, True), ({"uv": -70}, True), ({"uv": -69}, False), ({"uv": -40}, False)):
            with self.subTest(start=start):
                result, analysis = self.search(start)
                self.assertEqual(analysis["limits"]["uv"], -77)
                self.assertEqual("start_margin" in analysis["warnings"], close)
                self.assertLessEqual(self.s.comparison["before"]["gops"], analysis["reference_gops"] if close else 1e9)
                if close:
                    self.assertGreaterEqual(result["uv"], -61)
                    self.assertEqual(analysis["verdict"], "improve")
                    self.assertIn("zu nah an der Fehlergrenze", analysis["reason"])
                    self.assertIsNotNone(self.s.receipt)

    def test_unsafe_start_values_are_never_recommended_to_keep(self):
        def slow(name, last, data):
            if name == "alu" and self.hw.values["uv"]:
                data["power_w"] = 400
        for goal in ("quiet", "balanced"):
            with self.subTest(goal=goal):
                _, analysis = self.search({"uv": -76}, slow, goal)
                self.assertEqual(analysis["verdict"], "uncertain")
                self.assertIn("Werkseinstellungen verwenden", analysis["reason"])
                self.assertIsNone(self.s.receipt)

    def test_slow_first_run_after_another_load_is_no_noise(self):
        def slow(name, last, data):
            if name == "alu" and last != "alu":
                data["gops"] *= .98
        _, analysis = self.search({"uv": 0}, slow)
        self.assertFalse(analysis["noisy"])
        self.assertLess(analysis["repeats"], 3)  # each doubtful speed measurement adds three
        self.assertEqual(analysis["verdict"], "improve")

    def test_hot_comparison_values_do_not_end_the_search(self):
        start = {"uv": -30}
        checked = []

        def hot(name, last, data):
            checked.append(name)
            if name == "alu" and "vram" in checked and self.hw.values["uv"] == -30:
                raise Overheat("Hotspot seit mindestens 3 Sekunden nahe der Abschaltgrenze.")
        _, analysis = self.search(start, hot)
        self.assertIn("restricted_repeat", analysis["warnings"])
        self.assertIn(analysis["verdict"], ("improve", "uncertain"))

    def test_finalist_keeps_distance_from_the_performance_target(self):
        for goal in ("quiet", "balanced"):
            _, analysis = self.search({"uv": 0}, goal=goal)
            self.assertGreaterEqual(self.s.comparison["after"]["gops"], analysis["reference_gops"] * Options(goal).floor * 1.01)

    def test_small_scatter_needs_a_clear_gain(self):
        def judge(watts, **extra):
            before, after = dict(gops=100., power_w=300., hotspot_c=80, fan_rpm=1500), dict(gops=99., power_w=watts, hotspot_c=70, fan_rpm=1200)
            stats = dict(noisy=False, spread={}, reference_gops=100., limits={})
            stats.update(extra)
            return evidence.verdict(dict(before=before, after=after), Options(goal="quiet"), stats, False)[0]
        self.assertEqual(judge(240.), "improve")
        self.assertEqual(judge(240., noisy=True, variation=.02), "improve")
        self.assertEqual(judge(288., noisy=True, variation=.02), "uncertain")
        self.assertEqual(judge(240., noisy=True, variation=.05), "uncertain")
        self.assertEqual(judge(240., noisy=True, variation=.02, unreliable=True), "uncertain")
        self.assertEqual(judge(240., noisy=True), "uncertain")


class ModelTests(unittest.TestCase):
    """v3 also calculated with PyTorch while 11 GB of graphics memory were in use. 4.0 to 4.3.2 left that out."""
    good = dict(ok=True, reason="", cycles=9, vram_gb=11.2, checked_gb=9., seconds=61.)

    def run_search(self, answer):
        hw = Backend(4)
        used = []

        def test(name, seconds):
            if name not in ("ai", "aimodel"):
                return hw.probe(name, seconds, lambda: None)
            used.append((name, seconds))
            return dict(errors=0) if name == "ai" else answer(hw.values, sum(n == "aimodel" for n, _ in used))
        search = Search(hw.describe(), hw.apply, test, lambda *_: None, Options(), ai=True, model=True)
        return search.run(), search.analysis, used

    def test_both_ai_tests_run_at_the_reference_and_on_the_result(self):
        profile, analysis, used = self.run_search(lambda *_: dict(errors=0, parts={"aimodel": 0}))
        self.assertEqual(used, [("ai", AI["reference"]), ("aimodel", MODEL["reference"]), ("ai", 25), ("ai", 60), ("aimodel", 60)])
        self.assertEqual(analysis["tests"][:2], ["ai", "aimodel"])
        self.assertEqual(len(analysis["tests"]), len(HARDEN) + 2)
        self.assertEqual((profile["uv"], analysis["warnings"]), (-61, []))

    def test_errors_change_the_matching_setting(self):
        plain = self.run_search(lambda *_: dict(errors=0))[0]

        def fault(part, bad):
            return lambda v, _: dict(errors=int(bad(v)), parts={part: int(bad(v))})
        core, analysis, _ = self.run_search(fault("aimodel", lambda v: v["uv"] < -50))
        self.assertGreaterEqual(core["uv"], -50)
        self.assertGreaterEqual(core["vram"], plain["vram"] - 2)  # one step per final round
        self.assertEqual(analysis["corrections"][0]["cause"], "compute")
        memory, analysis, _ = self.run_search(fault("vram", lambda v: v["vram"] >= plain["vram"]))
        self.assertLess(memory["vram"], plain["vram"])
        self.assertEqual((memory["uv"], analysis["corrections"][0]["cause"]), (plain["uv"], "memory"))

    def test_unusable_test_never_ends_the_search(self):
        def missing(call):
            def answer(_, count):
                if count == call:
                    raise aitest.Unavailable("PyTorch lieferte kein Ergebnis.")
                return dict(errors=0)
            return answer

        def hot(*_):
            raise Overheat("heiß")
        for answer, calls in ((missing(1), 1), (missing(2), 2), (hot, 1), (lambda *_: dict(errors=1), 1)):
            profile, analysis, used = self.run_search(answer)
            self.assertEqual(profile["uv"], -61)
            self.assertEqual(sum(name == "aimodel" for name, _ in used), calls)
            self.assertIn("ai_model_missing", analysis["warnings"])
            self.assertNotIn("aimodel", analysis["tests"])

    def test_reply_is_checked(self):
        self.assertEqual(aitest.verify_model(0, self.good, 60)["errors"], 0)
        bad = {**self.good, "ok": False}
        for reason, part in (("Rechenfehler (FP16-Matrix) in Zyklus 1", "aimodel"), ("Speicherfehler im VRAM-Block 3 (Zyklus 1)", "vram")):
            self.assertEqual(aitest.verify_model(2, {**bad, "reason": reason}, 60), dict(errors=1, checks=9, parts={part: 1}))
        for rc, data in ((3, bad), (2, {**bad, "reason": "Laufzeitfehler unter Last: HIP out of memory"}), (0, None), (1, self.good),
                         (0, {**self.good, "cycles": 0}), (0, {**self.good, "seconds": 20.}), (0, {**self.good, "vram_gb": 0.})):
            with self.subTest(rc=rc, data=data), self.assertRaises(aitest.Unavailable):
                aitest.verify_model(rc, data, 60)

    def test_program_call_and_folder_search(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            script = root / "ai_stress.py"
            script.write_text("import json, sys\nprint('notice')\nprint(json.dumps(dict(ok=True, reason=' '.join(sys.argv[1:]), "
                              "cycles=3, seconds=5., vram_gb=11.2)))\n", encoding="utf-8")

            def watch():
                return dict(power_w=200, hotspot_c=70, gpu_mhz=2800)
            data = aitest.run_model((Path(sys.executable), script), 3, "AMD Radeon RX 9070 XT", 5, watch)
            self.assertEqual((data["errors"], data["checks"]), (0, 3))
            with self.assertRaises(aitest.Unavailable):
                aitest.run_model((root / "missing", script), 3, "x", 5, watch)
            with patch.object(probe, "supervise", side_effect=probe.Hang("aimodel reagiert nicht mehr.")):
                self.assertEqual(aitest.run_model((Path(sys.executable), script), 3, "x", 5, watch)["errors"], 1)
            with patch.object(aitest, "BIN", root / "empty"), patch.object(aitest, "rocm_torch_version", return_value="7.1") as version:
                self.assertIsNone(aitest.locate_model(root))
                (root / "ai_python.txt").write_text(sys.executable + "\n", encoding="utf-8")
                self.assertEqual(aitest.locate_model(root), (Path(sys.executable), script))
                version.return_value = None
                self.assertIsNone(aitest.locate_model(root))

    def test_session_tolerates_gaps_and_waits_for_the_memory(self):
        with tempfile.TemporaryDirectory() as folder:
            hw = Backend(4)
            s = Session(hw, Path(folder), lambda *_, **__: None, threading.Event(), True)
            with patch.object(s, "attempt", return_value=dict(errors=0, sample_gap=True)):
                with self.assertRaises(aitest.Unavailable):
                    s.test("aimodel", 5)
                with self.assertRaisesRegex(RuntimeError, "dreimal"):
                    s.test("alu", 5)
            s.stop.wait = lambda _: None
            with patch.object(hw, "sample", side_effect=[dict(vram_used_mb=n) for n in (12000, 9000, 1400)]) as sample:
                s.release(dict(vram_used_mb=1200))
            self.assertEqual(sample.call_count, 3)
            s.close()

    @unittest.skipUnless(ERROR_NAMES, "Tk fehlt")
    def test_result_names_every_final_test(self):
        from ui.stability import TEST_NAMES
        for stage in ("ai", "aimodel", *dict(HARDEN)):
            self.assertNotEqual(TEST_NAMES.get(stage, stage), stage)
            self.assertNotEqual(Language(False, code="en").tr(TEST_NAMES[stage]), TEST_NAMES[stage] if stage != "boost" else "")

    def test_new_messages_are_translated(self):
        for code in ("en", "fr", "es", "pt", "uk", "hi", "ja", "zh", "ar"):
            for text in ("PyTorch gefunden. Der KI-Test läuft zusätzlich mit gefülltem Grafikspeicher.",
                         "PyTorch-Test nicht nutzbar. Der KI-Test läuft ohne ihn weiter.",
                         "Bisherige Werte zu nah an der Fehlergrenze. Vergleich mit den Werkseinstellungen"):
                self.assertNotEqual(Language(False, code=code).tr(text), text)


if __name__ == "__main__":
    unittest.main()

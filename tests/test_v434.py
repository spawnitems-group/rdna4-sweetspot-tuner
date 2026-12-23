"""4.3.4 regressions: heat at the factory power limit, visible AI test state, lagging fan. No real driver, load or network."""
from pathlib import Path
import json
import tempfile
import threading
import unittest
from unittest.mock import patch

import _isolate  # noqa: F401
from _card_model import Card, clock
from backends.mock import Backend
from capabilities import Limit
from engine import aitest, controller, evidence
from engine.controller import Controller
from engine.options import Options
from engine.search import Critical, Overheat, Search
from engine.session import Session
from ui.language import Language
from ui.workflow import ai_result, ai_status, allowed, predicted_seconds

try:
    import tkinter as tk
    from ui.dashboard import Dashboard
except ImportError:
    tk = None

READY = dict(pack="ready", model=True)
STATES = (READY, dict(pack="ready", model=False), dict(pack="missing", model=False), dict(pack="damaged", model=False),
          dict(pack="unsupported", model=False), dict(pack="simulation", model=False), {})


OWNER = dict(uv=-57, vram=2768, clock=-400, power=-20)
FACTORY = dict(uv=0, vram=2518, clock=0, power=0)


class ThermalModelTests(unittest.TestCase):
    """The real search and the real repeat logic on a model of the card that overheated on 23 December."""

    def search(self, start, goal, room, seed=0, **loads):
        with clock():
            card = Card(start, room, seed, loads)
            search = Search(card.device, card.apply, card.test, lambda *_: None, Options(goal=goal), ai=True, model=True)
            return card, search, search.run()

    def test_search_finishes_in_every_room(self):
        for start in (OWNER, FACTORY):
            for goal in ("quiet", "balanced", "performance"):
                for room in (35, 39, 43, 50):
                    with self.subTest(start=start, goal=goal, room=room):
                        card, search, result = self.search(start, goal, room)
                        self.assertIn("after", search.comparison)
                        self.assertLessEqual(card.peak, 101)
                        self.assertGreaterEqual(result["uv"], card.edge + 8)

    def test_same_order_as_in_the_failed_run_stays_below_the_limit(self):
        for seed in range(6):
            card, search, _ = self.search(OWNER, "quiet", 38, seed)
            first = [name for name, *_ in card.runs].index("gfx")
            self.assertEqual([name for name, *_ in card.runs[first:first + 4]], ["gfx", "alu", "alu", "alu"])
            self.assertFalse([run for run in card.runs[:first + 4] if run[2]])
            self.assertNotIn("reference_heat", search.analysis["warnings"])

    def test_too_hot_factory_limit_continues_lower(self):
        card, search, result = self.search(FACTORY, "quiet", 46)
        self.assertIn("reference_heat", search.analysis["warnings"])
        self.assertLess(search.reference["power"], 0)
        self.assertLessEqual(result["power"], search.reference["power"])
        self.assertEqual(search.analysis["verdict"], "improve")

    def test_later_stage_hotter_than_the_benchmark(self):
        card, search, result = self.search(OWNER, "quiet", 38, screen=(1, .118))
        self.assertLess(search.reference["power"], 0)
        self.assertEqual(search.base_power, search.reference["power"])
        self.assertIn("after", search.comparison)

    def test_without_power_control_the_reason_is_named(self):
        with clock():
            card = Card(FACTORY, 55, 0, {})
            search = Search(card.device, card.apply, card.test, lambda *_: None, Options(goal="performance", power=False), ai=True)
            with self.assertRaisesRegex(Overheat, "zu heiß|Abschaltgrenze"):
                search.run()


class HeatLimitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.hw = Backend(4)
        self.hw.device.controls["power"] = Limit(-30, 10, 1, 0, 0, "offset")
        self.logs = []
        self.s = Session(self.hw, Path(self.temp.name),
                         lambda k, **e: self.logs.append(e["message"]) if k == "log" else None, threading.Event(), True)
        self.addCleanup(self.s.close)
        self.original, self.runs = self.hw.probe, []

    def heat(self, kind, hot):
        def run(name, seconds, watch):
            self.runs.append((name, dict(self.hw.values)))
            if hot(name, self.hw.values):
                raise kind("Hotspot hat die Abschaltgrenze erreicht.")
            return self.original(name, seconds, watch)
        return patch.object(self.hw, "probe", side_effect=run)

    def test_absolute_limit_is_never_repeated_at_the_same_settings(self):
        with self.heat(Critical, lambda name, v: name == "alu" and v["power"] > -4):
            self.s.execute("search", options=Options(goal="quiet"))
        hot = [v for name, v in self.runs if name == "alu" and v["power"] > -4]
        self.assertEqual(len(hot), 1)
        self.assertIn("Hotspot zu heiß. Weiter mit Power-Limit -5 %", "\n".join(self.logs))

    def test_third_absolute_limit_ends_the_search(self):
        before = self.hw.snapshot()
        with self.heat(Critical, lambda *_: True), self.assertRaisesRegex(RuntimeError, "Abschaltgrenze") as stop:
            self.s.execute("search")
        self.assertNotIsInstance(stop.exception, Overheat)
        self.assertEqual(len(self.runs), 3)
        self.assertEqual(self.hw.snapshot(), before)

    def test_absolute_limit_without_load_is_a_fault(self):
        now, sample = [0.], self.hw.sample()
        with patch("engine.session.time.monotonic", side_effect=lambda: now[0]), \
                patch.object(self.s.stop, "wait", side_effect=lambda s: now.__setitem__(0, now[0] + s)), \
                patch.object(self.hw, "sample", return_value={**sample, "hotspot_c": 100}), self.assertRaises(Critical):
            self.s.cool()
        self.assertEqual(now[0], 5)

    def test_hot_benchmark_waits_for_the_fans(self):
        left = [1]

        def once(name, _):
            hot = name == "alu" and left[0]
            left[0] -= bool(hot)
            return hot
        with self.heat(Overheat, once):
            self.s.execute("search")
        self.assertEqual([name for name, _ in self.runs[:4]], ["alu", "gfx", "alu", "alu"])
        self.assertTrue(any("Die Lüfter laufen mit Grafiklast hoch" in line for line in self.logs))

    def test_manual_check_does_not_need_the_factory_power_limit(self):
        with self.heat(Overheat, lambda name, v: name == "alu" and v["power"] > -4):
            self.assertEqual(self.s.execute("apply", {"uv": -40, "power": -15})["power"], -15)

    def test_new_messages_are_translated(self):
        for code in ("en", "fr", "es", "pt", "uk", "hi", "ja", "zh", "ar"):
            for text in ("Hotspot zu heiß. Weiter mit Power-Limit -5 %", "Werkswert zu heiß für diese Kühlung",
                         "Bisherige Werte werden zu heiß. Vergleich mit den Werkseinstellungen",
                         "Deine bisherigen Werte werden zu heiß. Das geprüfte Ergebnis bleibt unter der Temperaturgrenze.",
                         "Die Lüfter laufen mit Grafiklast hoch, danach wird erneut gemessen."):
                self.assertNotEqual(Language(False, code=code).tr(text), text)


class ReadinessTests(unittest.TestCase):
    def test_states_come_from_the_local_files_only(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(aitest, "BIN", Path(folder) / "app"), \
                patch.object(aitest.ai_pack, "install", side_effect=AssertionError("network")):
            root = Path(folder)
            gpu = "AMD Radeon RX 9070 XT"
            self.assertEqual(aitest.readiness(root, "AMD Radeon RX 6800")["pack"], "unsupported")
            self.assertEqual(aitest.readiness(root, gpu), dict(pack="missing", model=False))
            pack = root / "ai_pack"
            pack.mkdir()
            (root / aitest.PROBE).write_bytes(b"x")
            (pack / "a.dll").write_bytes(b"library")
            info = dict(format=aitest.ai_pack.PACK_FORMAT, arch="gfx1201", files=["a.dll"],
                        sha256={"a.dll": aitest.ai_pack._sha256_b64(pack / "a.dll")})
            (pack / "pack.json").write_text(json.dumps(info))
            self.assertEqual(aitest.readiness(root, gpu), dict(pack="ready", model=False))
            with patch.object(aitest, "locate_model", return_value=("python", "script")):
                self.assertEqual(aitest.readiness(root, gpu), READY)
            (pack / "a.dll").write_bytes(b"changed")
            self.assertEqual(aitest.readiness(root, gpu)["pack"], "damaged")


class DownloadTests(unittest.TestCase):
    def run_install(self, states, install):
        """The real worker with a simulated card and a replaced download."""
        with tempfile.TemporaryDirectory() as folder, patch.object(controller, "state_dir", return_value=Path(folder)), \
                patch.object(aitest, "readiness", side_effect=[dict(pack=p, model=False) for p in states]), \
                patch.object(controller.ai_pack, "install", side_effect=install) as download:
            c = Controller(factory=lambda *_: Backend(4))
            events = []

            def finish():
                while True:
                    event = c.events.get(timeout=10)
                    events.append(event)
                    if event["kind"] == "busy" and not event["active"]:
                        return
            finish()
            self.assertEqual(download.call_count, 0)
            c.submit("ai_install")
            c.cancel.clear()
            install.controller = c
            finish()
            c.close()
            c.thread.join(10)
            return events

    def test_download_only_on_request_and_checked_afterwards(self):
        def install(folder, gpu, progress, log, stop):
            progress(.5, "text from the server")
            return True, ""
        events = self.run_install(["missing", "ready"], install)
        self.assertEqual([e["status"]["pack"] for e in events if e["kind"] == "ai"], ["missing", "ready"])
        self.assertEqual([e["fraction"] for e in events if e["kind"] == "progress"], [0, .5])
        self.assertEqual([e["message"] for e in events if e["kind"] == "result"], ["KI-Testpaket geladen und geprüft."])

    def test_failure_keeps_the_offer(self):
        def failed(*_, **__):
            return False, "HTTP 500"

        def broken(*_, **__):
            return True, ""
        for install, state in ((failed, "missing"), (broken, "damaged")):
            events = self.run_install(["missing", state], install)
            self.assertEqual([e["message"] for e in events if e["kind"] == "error"], ["KI-Testpaket konnte nicht geladen werden."])
            self.assertTrue(ai_status(dict(pack=state))[2])

    def test_cancel_is_no_error(self):
        def install(*_, stop, **__):
            install.controller.stop() if hasattr(install, "controller") else None
            return False, "cancelled"
        with patch.object(controller.threading.Event, "is_set", return_value=True):
            pass
        c = Controller(mock=4)
        try:
            with patch.object(c, "check_ai", return_value=dict(pack="missing")), patch.object(controller.ai_pack, "install", side_effect=install):
                while c.events.get(timeout=10)["kind"] != "device":
                    pass
                c.mock = None
                c.cancel.set()
                with tempfile.TemporaryDirectory() as folder:
                    self.assertEqual(c.install_ai(Path(folder)), "Download abgebrochen.")
        finally:
            c.mock = 4
            c.close()
            c.thread.join(10)


class TextTests(unittest.TestCase):
    def test_every_state_is_named_and_translated(self):
        texts = [part for state in STATES for part in ai_status(state)[0]]
        for tests in (["ai", "aimodel"], ["ai"], ["suite"]):
            parts, color = ai_result(dict(analysis=dict(stability=dict(tests=tests, level="reliable"))))
            self.assertEqual(color == "success", len(tests) == 2)
            texts += parts
        texts += ["KI-Test laden (rund 90 MB)", "KI-Test wird geladen: {percent} %", "Download abgebrochen."]
        for code in ("en", "fr", "es", "pt", "uk", "hi", "ja", "zh", "ar"):
            for text in texts:
                self.assertNotEqual(Language(False, code=code).tr(text), text)

    def test_only_a_missing_or_damaged_pack_offers_the_download(self):
        self.assertEqual([ai_status(s)[2] for s in STATES], [False, False, True, True, False, False, False])
        self.assertIsNone(ai_result({}))
        self.assertIsNone(ai_result(dict(analysis=dict(verdict="preview", stability=dict(tests=["screen"])))))

    def test_estimate_includes_the_ai_tests(self):
        device = Backend(4).describe()
        plain, matrix, full = (predicted_seconds(device, "quiet", "standard", s) for s in (STATES[2], STATES[1], READY))
        self.assertGreaterEqual(matrix - plain, 90)
        self.assertGreaterEqual(full - matrix, 70)
        self.assertEqual(predicted_seconds(device, "quiet", "quick", READY), predicted_seconds(device, "quiet", "quick"))


class FanTests(unittest.TestCase):
    def judge(self, hotspot, fan):
        before = dict(gops=100., power_w=300., hotspot_c=88, fan_rpm=2200)
        after = dict(gops=99., power_w=240., hotspot_c=hotspot, fan_rpm=fan)
        stats = dict(noisy=False, spread={}, reference_gops=100., limits={})
        return evidence.verdict(dict(before=before, after=after), Options(goal="quiet"), stats, False)[0]

    def test_lagging_fan_does_not_reject_a_cooler_card(self):
        self.assertEqual(self.judge(80, 3600), "improve")
        self.assertEqual(self.judge(86, 3600), "improve")
        self.assertEqual(self.judge(87, 3600), "keep")
        self.assertEqual(self.judge(90, 1800), "keep")


@unittest.skipUnless(tk, "Tk fehlt")
class StartPageTests(unittest.TestCase):
    def setUp(self):
        import queue
        from types import SimpleNamespace
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.sent = []
        worker = SimpleNamespace(mock=4, events=queue.Queue(), stop=lambda: self.sent.append("stop"),
                                 submit=lambda action, **_: self.sent.append(action) or True)
        self.app = Dashboard(root, worker, language=Language(False, code="de"))
        self.addCleanup(root.destroy)
        self.addCleanup(lambda: root.after_cancel(self.app.timer))
        self.app.dispatch(dict(kind="device", device=Backend(4).describe(), mock=True))

    def test_state_is_visible_before_the_search(self):
        a = self.app
        self.assertIn("wird geprüft", a.guide.ai_label["text"])
        a.dispatch(dict(kind="ai", status=READY))
        self.assertIn("KI-Test bereit", a.guide.ai_label["text"])
        self.assertIn("PyTorch", a.guide.ai_label["text"])
        self.assertNotIn("ai_install", a.buttons)
        a.dispatch(dict(kind="ai", status=dict(pack="missing", model=False)))
        self.assertIn("noch nicht geladen", a.guide.ai_label["text"])
        a.buttons["ai_install"].invoke()
        self.assertEqual(self.sent, ["ai_install"])
        a.dispatch(dict(kind="progress", stage="KI-Test laden", fraction=.42, message="KI-Testpaket wird von AMD geladen."))
        self.assertIn("42 %", a.guide.ai_label["text"])
        self.assertFalse(allowed(a, "search"))
        next(w for w in a.guide.ai_row.winfo_children() if isinstance(w, tk.Button)).invoke()
        self.assertEqual(self.sent[-1], "stop")

    def test_line_fits_in_every_language(self):
        for code in ("de", "en", "fr", "es", "pt", "uk", "hi", "ja", "zh", "ar"):
            self.app.set_language(code)
            for state in STATES:
                self.app.dispatch(dict(kind="ai", status=state))
                self.app.root.update_idletasks()
                with self.subTest(code=code, state=state):
                    self.assertLessEqual(self.app.guide.ai_row.winfo_reqwidth(), 760 * self.app.zoom)

    def test_result_names_the_passed_tests(self):
        a = self.app
        a.dispatch(dict(kind="ai", status=READY))
        a.dispatch(dict(kind="result", action="search", values={"uv": -45}, message="x", comparison={},
                        analysis=dict(verdict="improve", stability=dict(level="reliable", checks=9, tests=["ai", "aimodel"]))))

        def texts(widget):
            for child in widget.winfo_children():
                if isinstance(child, tk.Label):
                    yield child["text"]
                yield from texts(child)
        self.assertTrue(any("KI-Test bestanden" in t for t in texts(a.guide.body)))


if __name__ == "__main__":
    unittest.main()

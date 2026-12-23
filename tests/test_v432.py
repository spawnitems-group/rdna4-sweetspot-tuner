"""4.3.2 regressions: a hot card must not end the whole search. No real driver or load."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import _isolate  # noqa: F401
from backends.mock import Backend
from capabilities import Limit
from engine.options import Options
from engine.search import Critical, Overheat
from engine.session import Session
from ui.language import Language


class HeatTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.hw = Backend(4)
        self.hw.device.controls["power"] = Limit(-30, 10, 1, 0, 0, "offset")
        self.logs = []
        self.s = Session(self.hw, Path(self.temp.name),
                         lambda k, **e: self.logs.append(e["message"]) if k == "log" else None, threading.Event(), True)
        self.addCleanup(self.s.close)
        self.original = self.hw.probe
        self.runs = []

    def heat(self, hot):
        def run(name, seconds, watch):
            self.runs.append((name, seconds, self.hw.values["power"]))
            if hot(name, seconds, self.hw.values):
                raise Overheat("Hotspot seit mindestens 3 Sekunden nahe der Abschaltgrenze.")
            return self.original(name, seconds, watch)
        return patch.object(self.hw, "probe", side_effect=run)

    def test_hot_candidates_are_skipped_and_the_search_finishes(self):
        # The undervolted card is too hot at full power, exactly as in the run of 22 December.
        with self.heat(lambda name, _, v: name == "alu" and v["uv"] < 0 and v["power"] > -10):
            result = self.s.execute("search", options=Options(goal="quiet"))
        self.assertLessEqual(result["power"], -10)
        self.assertEqual(self.s.analysis["verdict"], "improve")
        self.assertIn("heat", {p["phase"] for p in self.s.analysis["points"]})
        self.assertFalse([b for b in self.s.archive.blocked if b["vram"] == result["vram"] and b["uv"] == result["uv"]])

    def test_one_hot_run_is_repeated_after_cooling(self):
        left = [1]

        def once(name, *_):
            hot = name == "gfx" and left[0]
            left[0] -= bool(hot)
            return hot
        with self.heat(once), patch.object(self.s, "cool", wraps=self.s.cool) as cool:
            self.s.execute("search")
        self.assertEqual(cool.call_count, 1)
        self.assertEqual([r[0] for r in self.runs].count("gfx"), 2)
        self.assertTrue(any("gfx wurde zu heiß" in line for line in self.logs))

    def test_hot_final_check_lowers_power_and_starts_again(self):
        with self.heat(lambda name, seconds, v: name == "suite" and seconds == 120 and v["power"] > 6):
            result = self.s.execute("search", options=Options(goal="performance"))
        self.assertLessEqual(result["power"], 6)
        self.assertEqual({c["cause"] for c in self.s.analysis["corrections"]}, {"heat"})
        self.assertEqual(self.runs[-4][0], "boost")

    def test_heat_and_performance_target_do_not_alternate_forever(self):
        with self.heat(lambda name, seconds, v: name == "suite" and seconds == 120 and v["power"] > -18), \
                self.assertRaisesRegex(Overheat, "Leistungsziel"):
            self.s.execute("search")
        self.assertLessEqual([r[1] for r in self.runs if r[0] == "suite"].count(120), 15)  # five profiles, three attempts each
        self.assertEqual(self.hw.values["power"], 0)

    def test_permanent_heat_stops_with_a_clear_message_and_restores(self):
        before = self.hw.snapshot()
        for hot in (lambda *_: True, lambda name, seconds, _: name == "suite" and seconds == 120):
            with self.heat(hot), self.assertRaisesRegex(Overheat, "Lüfterkurve"):
                self.s.execute("search")
            self.assertEqual(self.hw.snapshot(), before)
        with self.heat(lambda name, *_: name == "suite"), self.assertRaises(Overheat):
            self.s.execute("apply", {"uv": -40})
        self.assertEqual(self.hw.snapshot(), before)

    def test_real_limits_are_unchanged(self):
        sample = self.hw.sample()
        clock = [0.]
        with patch("engine.session.time.monotonic", side_effect=lambda: clock[0]):
            with patch.object(self.hw, "sample", return_value={**sample, "hotspot_c": 94}):
                self.s.watch()
                clock[0] = 2.9
                self.s.watch()
                clock[0] = 3.0
                with self.assertRaises(Overheat):
                    self.s.watch()
            with patch.object(self.hw, "sample", return_value={**sample, "hotspot_c": 100}), self.assertRaises(Critical):
                self.s.watch()  # The first reading is enough.

    def test_simulation_cools_to_seventy_degrees(self):
        sample, temps = self.hw.sample(), iter((93, 80, 71, 70, 60))
        with patch.object(self.hw, "sample", side_effect=lambda: {**sample, "hotspot_c": next(temps)}), \
                patch.object(self.s.stop, "wait") as wait:
            self.s.cool()
        self.assertEqual(wait.call_count, 3)

    def test_message_is_translated(self):
        self.assertEqual(Language(False, code="en").tr("alu wurde zu heiß. Die Karte kühlt ab, dann wird der Test wiederholt."),
                         "alu got too hot. The card cools down, then the test is repeated.")


if __name__ == "__main__":
    unittest.main()

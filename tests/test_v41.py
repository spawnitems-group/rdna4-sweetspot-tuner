"""Black-box and fault tests for guided search, profile adoption and cold validation."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from backends.mock import Backend
from engine.controller import Controller
from engine.options import Options
from engine.session import Session
from profiles import atomic, read
from profiles.library import Library
from startup import Manager


class Guided(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def start(self, gen=4, mock=True):
        self.events = []
        hw = Backend(gen)
        self.s = Session(hw, self.root, lambda k, **e: self.events.append(dict(kind=k, **e)), threading.Event(), mock)
        self.addCleanup(self.s.close)
        return hw

    def test_grid_of_goals_and_reserves(self):
        for gen in (2, 3, 4):
            self.start(gen)
            for goal, pl in (("performance", 10), ("quiet", -20), ("balanced", -7)):
                for safety, voltage in (("stable", -49), ("standard", -61), ("aggressive", -69)):
                    with self.subTest(generation=gen, goal=goal, safety=safety):
                        profile = self.s.execute("search", options=Options(goal, safety))
                        # Identical simulated throughput selects the less aggressive 8 mV neighbour.
                        chosen = voltage + 8 if goal == "performance" else voltage
                        self.assertEqual((profile["uv"], profile["power"]), (chosen, pl))
                        self.assertGreaterEqual(self.s.analysis["stability"]["reserve_mv"], 77 + voltage)
                        self.assertTrue(self.s.restored)
                        suites = [r for r in self.s.records if r.get("stage") == "suite"]
                        self.assertEqual(len(suites), 2)
                        self.assertTrue(self.s.analysis["thermal_reserve"])
                        self.assertEqual(suites[-1]["requested_s"], 180 if safety == "stable" else 120)

    def test_uv_only_preserves_custom_controls_and_true_baseline(self):
        hw = self.start()
        hw.apply({"uv": -16, "clock": -200, "power": -10, "vram": 2544})
        before = hw.snapshot()
        profile = self.s.execute("search", options=Options(memory=False, power=False))
        for key in ("power", "vram", "clock"):
            self.assertEqual(profile[key], before["values"][key])
            self.assertTrue(all(entry["settings"][key] == before["values"][key] for entry in self.s.records if "settings" in entry))
        self.assertEqual(before, hw.snapshot())
        self.assertAlmostEqual(self.s.comparison["before"]["gops"], 8500 * .982)
        progress = [e for e in self.events if e["kind"] == "progress"]
        self.assertEqual(set(range(1, 7)), {e["step"] for e in progress})
        self.assertEqual(progress[-1]["eta"], 0)
        self.assertTrue(all(e["eta"] > 0 for e in progress[:-1]))
        self.assertEqual(sorted(e["fraction"] for e in progress), [e["fraction"] for e in progress])

    def test_before_means_as_found_and_no_invented_sensors(self):
        hw = self.start()
        hw.apply({"power": -10})
        probe = hw.probe

        def missing(*args):
            data = probe(*args)
            for key in ("hotspot_c", "power_w", "fan_rpm"):
                del data[key]
            return data
        with patch.object(hw, "probe", missing):
            profile = self.s.execute("search")
        self.assertEqual(profile["power"], -10)
        self.assertEqual(self.s.comparison["before"], {"gops": 8500 * .982})
        self.assertEqual(self.events[0]["tuned"], ["power"])

    def test_stale_adoption_rejected_without_writing(self):
        hw = self.start()
        self.s.execute("search")
        hw.values["clock"] = -150
        with patch.object(hw, "apply") as write, self.assertRaises(RuntimeError):
            self.s.execute("adopt")
        write.assert_not_called()
        self.s.execute("search")
        self.s.receipt["until"] = 0
        with self.assertRaises(RuntimeError):
            self.s.execute("adopt")

    def test_adopt_is_single_use_and_never_uses_an_editor_draft(self):
        hw = self.start()
        profile = self.s.execute("search")
        profile["uv"] = -154
        adopted = self.s.execute("adopt", {"uv": -154})
        self.assertEqual(adopted["uv"], -61)
        self.assertTrue(self.s.active)
        self.assertEqual([x["stage"] for x in self.s.records if "stage" in x], ["screen", "vram", "idlejump", "alu", "alu", "alu"])
        self.s.rollback()
        self.assertEqual(hw.values, hw.factory)
        with self.assertRaises(RuntimeError):
            self.s.execute("adopt")

    def test_adoption_fault_restores(self):
        hw = self.start()
        self.s.execute("search")
        hw.fault = "errors"
        with self.assertRaises(RuntimeError):
            self.s.execute("adopt")
        self.assertEqual(hw.values, hw.factory)
        self.assertTrue(self.s.restored)

    def test_block_conflicting_tools_before_any_load(self):
        hw = self.start(mock=False)
        with patch("engine.precheck.running", return_value={"corectrl", "obs"}), \
                patch.object(hw, "apply") as write, patch("engine.probe.run") as load, \
                self.assertRaisesRegex(RuntimeError, "corectrl"):
            self.s.execute("search")
        write.assert_not_called()
        load.assert_not_called()

    def test_precheck_is_informative_if_scan_is_unavailable(self):
        from engine.precheck import check
        messages = []
        with patch("engine.precheck.running", side_effect=PermissionError()):
            check(lambda k, **e: messages.append(e["message"]))
        self.assertIn("Programmliste", messages[0])
        with patch("engine.precheck.running", return_value={"obs64", "unrelated"}):
            check(lambda k, **e: messages.append(e["message"]))
        self.assertIn("obs64", messages[-1])
        self.assertNotIn("unrelated", messages[-1])

    def test_invalid_controls(self):
        hw = self.start()
        for args in ({"goal": "unlimited"}, {"safety": "never"}, {"voltage": 1},
                     {"voltage": False, "memory": False, "power": False}):
            with self.assertRaises(ValueError):
                self.s.execute("search", options=Options(**args))
        self.assertEqual(hw.values, hw.factory)
        self.assertFalse(self.s.journal.path.exists())

    def test_library_normalization_and_gpu_isolation(self):
        d = Backend().describe()
        lib = Library(self.root, d)
        lib.save("Kühle Karte", {"uv": -28})
        lib.save("Spiel", {"power": -10})
        self.assertEqual(lib.names(), ["Kühle Karte", "Spiel"])
        self.assertEqual(lib.load("Ku\u0308hle Karte"), {"uv": -28})
        self.assertEqual(Library(self.root, Backend(3).describe()).names(), [])
        with self.assertRaises(ValueError):
            Library(self.root, replace(d, timing="Fast")).load("Spiel")
        for bad in ("..", "/a", "..\\a", "a\x00b", "   ", "a" * 65, "\u202eexe"):
            with self.assertRaises(ValueError):
                lib.save(bad, {"uv": -22})
        lib.delete("Spiel")
        data = read(lib.path("Kühle Karte"))
        data["profile"]["values"] = {"uv": 500}
        atomic(lib.path("Kühle Karte"), data)
        with self.assertRaises(ValueError):
            lib.load("Kühle Karte")


def drain(c):
    collected = []
    while True:
        event = c.events.get(timeout=8)
        collected.append(event)
        if event["kind"] == "busy" and not event["active"]:
            return collected


class Integration(unittest.TestCase):
    def setUp(self):
        self.hw = Backend()
        self.c = Controller(mock=4, factory=lambda *_: self.hw)
        self.addCleanup(self.close)
        drain(self.c)

    def close(self):
        self.c.close()
        self.c.thread.join(timeout=8)
        self.assertFalse(self.c.thread.is_alive())

    def submit(self, op, error=False, **kwargs):
        self.assertTrue(self.c.submit(op, **kwargs))
        events = drain(self.c)
        self.assertEqual(any(e["kind"] == "error" for e in events), error, [e for e in events if e["kind"] in ("error", "result")])
        return events

    def enable(self):
        self.submit("search", goal="quiet", safety="stable")
        self.submit("adopt")
        self.submit("startup_on", values={"uv": -150})
        self.assertEqual(self.phase(), "running")

    def phase(self):
        return self.c.manager.status(self.hw.describe())["phase"]

    def test_library_actions_and_opt_in(self):
        self.submit("startup_on", error=True, values={"uv": -10})
        self.submit("save", name="🎮", values={"uv": -10})
        self.assertEqual(self.submit("load", name="🎮")[-2]["values"], {"uv": -10})
        self.submit("delete", name="🎮")
        self.submit("load", name="🎮", error=True)
        self.assertEqual(self.hw.values, self.hw.factory)
        self.assertEqual(self.phase(), "disabled")

    def test_login_short_and_driver_retest(self):
        self.enable()
        self.submit("restore")
        self.assertEqual(self.phase(), "ready")
        self.submit("login")
        self.assertEqual(self.hw.values["uv"], -49)
        self.assertEqual(self.hw.values["power"], -20)
        self.assertTrue(self.c.session.active)
        self.assertNotIn("suite", [r.get("stage") for r in self.c.session.records])
        self.submit("restore")
        manager = self.c.manager
        record = manager._read()
        record["driver"]["driver"] += 1
        manager._save(record)
        self.submit("login")
        suite = next(r for r in self.c.session.records if r.get("stage") == "suite")
        self.assertEqual(suite["requested_s"], 180)
        self.assertEqual(manager._read()["driver"]["driver"], 1)
        self.submit("startup_off")
        self.assertTrue(self.c.session.active)
        self.assertEqual(self.phase(), "disabled")
        self.submit("restore")

    def test_fault_pauses_and_proposes_a_draft(self):
        self.enable()
        self.hw.fault = "hot"
        events = self.submit("diagnose", error=True, path=str(Path(self.c.folder) / "d.json"))
        self.assertEqual(self.phase(), "paused")
        self.assertEqual(self.hw.values, self.hw.factory)
        suggestion = next(e["proposal"] for e in events if e["kind"] == "library")
        self.assertGreater(suggestion["uv"], -49)
        with patch.object(self.hw, "apply") as write:
            self.submit("login", error=True)
            write.assert_not_called()

    def test_unstable_profile_offers_only_a_conservative_preview(self):
        events = self.submit("apply", error=True, values={"uv": -82})
        proposal = next(e["proposal"] for e in events if e["kind"] == "library")
        self.assertEqual(proposal["uv"], -66)
        self.assertEqual(self.hw.values, self.hw.factory)
        self.assertEqual(self.phase(), "disabled")

    def test_manual_profile_fan_points_never_alias_active_settings(self):
        values = {"uv": -25, "fan": self.hw.snapshot()["values"]["fan"]}
        result = self.submit("apply", values=values)[-2]
        result["values"]["fan"][0][1] = 90
        self.assertEqual(self.c.session.expected["fan"][0][1], 20)
        self.c.session.watch(True)

    def test_failed_restore_cannot_disarm_interlock(self):
        self.enable()
        self.hw.fault = "restore"
        self.submit("restore", error=True)
        self.assertEqual(self.phase(), "paused")

    def test_interruption_even_after_first_enable(self):
        self.enable()
        self.assertEqual(Manager(self.c.folder, simulated=True).status(self.hw.describe())["phase"], "interrupted")
        with self.assertRaises(RuntimeError):
            Manager(self.c.folder, simulated=True).begin(self.hw.describe())

    def test_no_card_switch_during_session_or_pending_restore(self):
        self.submit("apply", values={"uv": -25})
        self.submit("refresh", gpu="mock-2", error=True)
        self.assertTrue(self.c.session.active)
        self.submit("restore")
        self.c.session.journal.begin(self.hw.describe(), self.hw.snapshot())
        self.submit("refresh", gpu="mock-2", error=True)
        self.assertTrue(self.c.session.journal.path.exists())
        self.submit("restore")

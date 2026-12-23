"""Seeded simulation and rollback regressions. All persistent state lives in TemporaryDirectory."""
import contextlib
from dataclasses import replace
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backends.mock import Backend
from backends.scenarios import FAULTS, KINDS, ScenarioBackend, generate
from capabilities import identify
from engine.options import Options
from engine.search import HARDEN
from tools.simulate_fleet import _check_choice, campaign, main, options_for, transactions, trial


class CardTests(unittest.TestCase):
    def test_expert_combinations_respect_the_grid_without_watts(self):
        # Vary current caps, masks, and references including zero-width intervals.
        tested = blocked = 0
        for index in range(117):
            card = generate(index, 31642)
            for mask in range(1, 16):
                flags = [bool(mask & (1 << i)) for i in range(4)]
                bounds = {}
                for key, on in zip(("uv", "vram", "power", "clock"), flags, strict=True):
                    if on and key in card.device.controls:
                        limit = card.device.controls[key]
                        base = limit.default if limit.default is not None else limit.current
                        span = limit.step * (0, 5, 20, 50)[(index + mask) % 4]
                        bounds[key] = [max(base - span, limit.low), min(base + span, limit.high)]
                if not bounds:
                    continue
                options = Options(("balanced", "quiet", "performance")[(index + mask) % 3],
                                  ("stable", "standard", "aggressive")[(index // 3 + mask) % 3],
                                  *flags, bounds=bounds, duration_pct=(100, 150, 300)[(index // 9 + mask) % 3])
                row = trial(card, options)
                self.assertFalse(row["faults"] or row["notes"], (index, mask, row))
                if (index, mask) in {(34, 6), (34, 14), (86, 14)}:
                    self.assertEqual(row["verdict"], "aborted")
                    self.assertEqual(row["writes"], 0)
                    blocked += 1
                tested += 1
        self.assertEqual((tested, blocked), (1740, 3))

    def test_noisy_search_cannot_rely_on_a_quiet_final_pair(self):
        card = generate(76, 12435)
        options = Options("balanced", "stable", voltage=False, clock=True, duration_pct=150,
                          bounds={"vram": [2230, 2350], "power": [-11, 18], "clock": [2180, 2520]})
        row = trial(card, options)
        self.assertEqual(row["verdict"], "uncertain")
        self.assertFalse(row["faults"] or row["notes"])

    def test_population_crosses_all_generation_and_policy_axes(self):
        matrix = set()
        kinds = set()
        for index in range(54):
            card = generate(index)
            options = options_for(index)
            matrix.add((card.device.generation, options.goal, options.safety))
            kinds.add(card.kind)
            self.assertEqual(identify(card.device.name), card.device.generation)
            for limit in card.device.controls.values():
                for point in (limit.low, limit.high, limit.current, limit.default):
                    if point is not None:
                        self.assertTrue(limit.accepts(point))
            self.assertEqual(ScenarioBackend(card).describe(), card.device)
        self.assertEqual(len(matrix), 27)
        self.assertEqual(kinds, set(KINDS))

    def test_measurements_are_local_to_each_card_and_ignore_extra_ui_polls(self):
        a, b = ScenarioBackend(generate(4)), ScenarioBackend(generate(4))
        self.assertNotEqual(a.card, generate(4, seed=7))
        for _ in range(6):
            b.sample()
            self.assertEqual(a.probe("alu", 8, a.sample), b.probe("alu", 8, b.sample))
        self.assertEqual(a.events["outlier"], 1)
        self.assertNotEqual(a.tick, b.tick)

    def test_silent_regression_and_stretch_are_distinct_from_numeric_errors(self):
        ram = replace(generate(3, kind="soak"), memory=2000, cliff_pct=2, ram_pct=9)
        normal = ram.load({"vram": 2080})
        hot = ram.load({"vram": 2080}, sustained=True)
        self.assertGreater(hot.margin, 0)
        self.assertGreater(normal.vram_gbps, ram.bandwidth)
        self.assertLess(hot.vram_gbps, .99 * ram.bandwidth)
        board = generate(1, kind="stretch")
        stock, tuned = board.load({}), board.load({"uv": -60})
        self.assertGreater(tuned.margin, 0)
        self.assertGreater(stock.ratio - tuned.ratio, .06)
        self.assertGreater(tuned.gpu_mhz, stock.gpu_mhz)
        self.assertLess(tuned.effective_mhz, stock.effective_mhz)

    def test_joint_load_can_fail_despite_safe_individual_axes(self):
        card = replace(generate(6), chip_mv=65)
        self.assertGreater(card.load({"uv": -45}, sustained=True).margin, 0)
        self.assertGreater(card.load({"clock": card.clock + 50}, sustained=True).margin, 0)
        self.assertLess(card.load({"uv": -45, "clock": card.clock + 50}, sustained=True).margin, 0)

    def test_standard_mock_has_no_scenario_side_effects(self):
        for generation in (2, 3, 4):
            hw = Backend(generation)
            self.assertEqual(hw.describe().uid, f"mock-{generation}")
            hw.apply({"uv": -77})
            self.assertFalse(hw.probe("alu", 8, hw.sample)["errors"])
            hw.apply({"uv": -78})
            self.assertTrue(hw.probe("alu", 8, hw.sample)["errors"])


class CampaignTests(unittest.TestCase):
    def test_smoke_checks_real_search_against_sustained_truth(self):
        result = campaign(39)
        self.assertEqual(result["violations"], {}, result["examples"])
        self.assertGreater(result["totals"].get("improve", 0), 0)
        self.assertGreater(result["totals"].get("retries", 0), 0)
        for event in ("mismatch", "bandwidth_loss", "stretch", "outlier"):
            self.assertGreater(result["cards_with_events"].get(event, 0), 0)

    def test_replay_does_not_depend_on_execution_order(self):
        result = campaign(count=4, start=10)
        _ = campaign(count=4, start=27)
        self.assertEqual(result, campaign(count=4, start=10))
        self.assertEqual(campaign(count=1, start=11)["card"], trial(generate(11)))

    def test_invalid_ranges_are_rejected(self):
        for args in ((0,), (1, -2), (1, 0, -1), (2, 1, 2**32-1), (True,)):
            with self.assertRaises(ValueError):
                campaign(*args)
        with self.assertRaises(ValueError):
            generate(1, kind="imaginary")

    def test_user_grid_and_disabled_controls(self):
        card = generate(0)
        options = Options(memory=False, power=False, clock=False, bounds={"uv": [-20, 0]})
        result = trial(card, options)
        self.assertFalse(result["faults"])
        self.assertGreaterEqual(result["values"]["uv"], -20)
        for key in ("power", "clock", "vram"):
            self.assertEqual(result["values"][key], card.device.controls[key].current)

    def test_oracle_requires_every_stage_in_order_and_three_or_six_final_alu_runs(self):
        card = generate(1)
        baseline = card.load({})
        options = Options()
        for n in range(8):
            tail = list(HARDEN) + [("alu", 8)] * n
            faults, _, _ = _check_choice(card, {"uv": -60}, baseline, baseline, options, tail)
            self.assertIn("stretch", faults)
            self.assertEqual("validation_incomplete" in faults, n not in (3, 6))
        tail = list(reversed(HARDEN)) + [("alu", 8)] * 3
        faults, _, _ = _check_choice(card, {"uv": -200}, baseline, baseline, options, tail)
        self.assertIn("unstable", faults)
        self.assertIn("validation_incomplete", faults)

    def test_cli_surfaces_engine_exceptions_as_failures(self):
        output = io.StringIO()
        with patch("tools.simulate_fleet.Search.run", side_effect=ValueError("broken grid")), contextlib.redirect_stdout(output):
            self.assertEqual(main(["--count", "1", "--search-only"]), 1)
        report = json.loads(output.getvalue())
        self.assertEqual(report["violations"], {"exception": 1})
        self.assertIn("broken grid", report["card"]["reason"])

    def test_removing_a_production_validation_stage_does_not_weaken_the_oracle(self):
        with patch("engine.search.HARDEN", HARDEN[:-1]):
            result = campaign(1)
        self.assertIn("validation_incomplete", result["violations"])

    def test_strict_cli_fails_on_a_true_target_miss(self):
        with patch("tools.simulate_fleet.campaign", return_value={"violations": {}, "diagnostics": {"below_true_floor": 1}}), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--search-only"]), 0)
            self.assertEqual(main(["--strict-goals", "--search-only"]), 1)

    def test_floor_check_is_independent_of_production_score_and_uses_faster_initial_state(self):
        card = generate(0)
        reference = card.load({})
        before = replace(reference, gops=reference.gops * 1.05)
        tail = list(HARDEN) + [("alu", 8)] * 2
        with patch.object(Options, "score", side_effect=AssertionError("oracle reused objective")):
            _, notes, metrics = _check_choice(card, {}, before, reference, Options(), tail)
        self.assertIn("below_true_floor", notes)
        self.assertIn("no_true_gain", notes)
        self.assertLess(metrics["floor_margin_pp"], 0)

    def test_transaction_matrix_never_touches_drivers_desktop_or_user_state(self):
        with contextlib.ExitStack() as stack:
            for endpoint in ("engine.controller.platform_driver", "engine.controller.state_dir", "engine.probe.run",
                             "engine.precheck.check", "startup.desktop", "backends.platform_driver"):
                stack.enter_context(patch(endpoint, side_effect=AssertionError(endpoint)))
            result = transactions()
        self.assertEqual(set(result), {*FAULTS, "driver_change_and_crash", "worker_disconnect",
                                       "cancel_under_load", "history_replay", "uncertain_adoption"})
        self.assertEqual({name: status for name, status in result.items() if status != "ok"}, {})


if __name__ == "__main__":
    unittest.main()

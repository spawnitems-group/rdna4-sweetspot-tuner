"""Isolated QA for the paired fleet. No real GPU selection, driver, native workload or account."""
from dataclasses import replace
from itertools import product
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backends.scenarios import Scenario, ScenarioBackend, generate
from backends.sim_expert import EXPERT
from backends.sim_fleet import GOALS, MODELS, POPULATIONS, SAFETY
from backends.sim_loads import Coupled, Electrothermal, Transient, model_for
from backends.sim_measurement import Instrument, MEASUREMENT
from tools.fleet_baseline import SOURCE42, baseline, current, source_path, verified_source
from tools.fleet_oracle import _domain, candidates, sample
from tools.fleet_pair import Input, Trace, Truth, VALIDATION, Violation, _tail, observe, paired
from tools.simulate_fleet43 import rows, run, validate_plan


class DesignTests(unittest.TestCase):
    def test_population_and_reserved_boundaries(self):
        self.assertEqual([(group.count, group.split) for group in POPULATIONS],
                         [(100000, 90000), (50000, 45000), (50000, 45000)])
        self.assertEqual(len({s for p in POPULATIONS for s in (p.development_seed, p.holdout_seed)}), 6)
        for group in POPULATIONS:
            for index in (-1, True, group.split, group.count):
                with self.assertRaises(ValueError):
                    group.development(index)

    def test_crossed_cells_and_disjoint_streams(self):
        expected = set(product((2, 3, 4), MODELS, GOALS, SAFETY))
        ids, seeds = set(), set()
        for group in POPULATIONS:
            cases = [group.development(index) for index in range(81)]
            self.assertEqual({(c.generation, c.model, c.goal, c.safety) for c in cases}, expected)
            ids.update(c.uid for c in cases)
            seeds.update(c.stream(stream) for c in cases for stream in range(4))
        self.assertEqual(len(ids), 81 * 3)
        self.assertEqual(len(seeds), len(ids) * 4)


class LoadTests(unittest.TestCase):
    def test_models_do_not_call_legacy_equations_and_use_no_future_cases(self):
        types = set()
        with patch.object(Scenario, "load", side_effect=AssertionError("4.2 model leaked into the paired design")):
            for group in POPULATIONS:
                for index in range(81):
                    key = group.development(index)
                    model = model_for(key)
                    types.add(type(model))
                    self.assertEqual(model.card.device.generation, key.generation)
                    self.assertNotIn(key.group, model.card.device.uid)
                    self.assertNotIn(key.model, model.card.device.uid)
                    cold = model.response({}, "alu", 8, 0)
                    warm = model.response({}, "alu", 8, 1)
                    self.assertLess(cold.hotspot_c, warm.hotspot_c)
                    self.assertGreater(warm.fan_rpm, cold.fan_rpm)
                    self.assertTrue(model.response({}, "suite", 120, 1).stable)
                    self.assertNotEqual(warm.gops, model.response({}, "gfx", 8, 1).gops)
                    self.assertTrue(0 < model.advance(0., "suite", 120) <= 1)
                    self.assertTrue(0 < model.advance(1., "idlejump", 20) < 1)
                    self.assertEqual(model_for(key).response({}, "alu", 8, 1), warm)
        self.assertEqual(types, {Electrothermal, Coupled, Transient})

    def test_electrothermal_switching_loss_and_power_limit(self):
        model = Electrothermal(generate(0))
        stock = model.response({}, "alu", 8, 1)
        uv = model.response({"uv": -40}, "alu", 8, 1)
        capped = model.response({"power": -15}, "alu", 8, 1)
        self.assertLess(uv.power_w, stock.power_w)
        self.assertGreater(uv.effective_mhz, stock.effective_mhz)
        self.assertLess(capped.gops, stock.gops)
        self.assertAlmostEqual(capped.power_w, model.card.watts * .85)

    def test_coupling_and_bandwidth_cliff_without_corruption(self):
        card = replace(generate(3, kind="coupled"), chip_mv=80, ram_pct=10, cliff_pct=2)
        model = Coupled(card)
        mem = {"vram": round(card.memory * 1.07)}
        self.assertTrue(model.response({"uv": -55}, "suite", 120, 1).stable)
        ram = model.response(mem, "suite", 120, 1)
        self.assertTrue(ram.stable)
        self.assertLess(ram.vram_gbps, card.bandwidth * .99)
        self.assertFalse(model.response({**mem, "uv": -55}, "suite", 120, 1).stable)

    def test_transient_heat_exposure_and_late_errors(self):
        card = replace(generate(6, kind="soak"), chip_mv=80, cliff_pct=2, ram_pct=10)
        model = Transient(card)
        self.assertTrue(model.response({"uv": -70}, "screen", 12, .5).stable)
        self.assertFalse(model.response({"uv": -70}, "suite", 120, 1).stable)
        mem = {"vram": round(card.memory * 1.04)}
        self.assertGreater(model.response(mem, "vram", 12, 1).vram_gbps, card.bandwidth)
        self.assertLess(model.response(mem, "vram", 60, 1).vram_gbps, card.bandwidth * .99)

    def test_stretching_and_timing_modes_are_visible_in_all_three_models(self):
        card = replace(generate(1, kind="stretch"), chip_mv=120, cliff_pct=3)
        for cls in (Electrothermal, Coupled, Transient):
            model = cls(card)
            cold = model.response({}, "alu", 8, 1)
            tuned = model.response({"uv": -60}, "alu", 8, 1)
            self.assertTrue(tuned.stable)
            self.assertGreater(cold.effective_mhz / cold.gpu_mhz - tuned.effective_mhz / tuned.gpu_mhz, .06)
            mem = {"vram": round(card.memory * 1.029)}
            normal = cls(replace(card, device=replace(card.device, timing="Standard")))
            fast = cls(replace(card, device=replace(card.device, timing="Fast")))
            self.assertGreater(normal.response(mem, "vram", 60, 1).vram_gbps,
                               fast.response(mem, "vram", 60, 1).vram_gbps)


class PairedTests(unittest.TestCase):
    def test_equal_input_traces_are_independent(self):
        spec = Input.create(POPULATIONS[0].development(27))
        first, second = Trace(spec), Trace(spec)
        first.apply(spec.reference)
        self.assertEqual(second.values, spec.initial)
        second.apply(spec.reference)
        for stage, seconds in VALIDATION:
            self.assertEqual(first.test(stage, seconds), second.test(stage, seconds))
        self.assertEqual(first.instrument.seconds, sum(seconds for _, seconds in VALIDATION))
        first.reject(spec.initial, "compute")
        with self.assertRaisesRegex(Violation, "rejected_replay"):
            first.apply(spec.initial)
        second.apply(spec.initial)

    def test_bounds_and_disabled_controls_guard_every_attempt(self):
        spec = Input.create(POPULATIONS[0].development(0), {"bounds": {"uv": [-10, 0]}, "power": False})
        trace = Trace(spec)
        with self.assertRaisesRegex(Violation, "user_bounds"):
            trace.apply({"uv": -20})
        with self.assertRaisesRegex(Violation, "deselected_control"):
            trace.apply({"power": spec.model.card.device.controls["power"].low})

    def test_validation_contract_includes_the_exact_extra_sequence(self):
        options = {"safety": "standard", "sequence": (("vram", 12), ("gfx", 7))}
        visits = [("vram", 12)] * 3 + [("gfx", 7), *VALIDATION, *[("alu", 8)] * 3]
        self.assertTrue(_tail(options, visits))
        self.assertFalse(_tail(options, visits[1:]))
        self.assertFalse(_tail(options, visits[:-1]))
        self.assertFalse(_tail({**options, "duration_pct": 150}, visits))

    def test_revisit_guard_requires_separate_a_b_a_b_batches(self):
        spec = Input.create(POPULATIONS[0].development(0))
        trace = Trace(spec)
        candidate = {**spec.initial, "uv": -10}
        for values in (spec.initial, candidate, spec.initial, candidate):
            trace.apply(values)
            trace.test("alu", 8)
            self.assertFalse(trace.revisited())
            trace.test("alu", 8)
        self.assertTrue(trace.revisited())

    def test_reserved_ranges_are_rejected_before_starting_any_worker(self):
        with patch("tools.simulate_fleet43.ProcessPoolExecutor", side_effect=AssertionError("started workers")):
            for group in POPULATIONS:
                with self.assertRaises(ValueError):
                    list(rows(group, group.split-1, 2, 2))

    @unittest.skipUnless(SOURCE42.is_file(), "Local 4.2 source archive required for the paired comparison")
    def test_repeatable_pair_and_order_independence(self):
        case = POPULATIONS[0].development(0)
        canonical = paired(case)
        spec = Input.create(case)
        truth = Truth(spec)
        for label, kernel in (("new", current()), ("old", baseline())):
            standalone = observe(spec, kernel, truth)
            self.assertEqual(standalone, {k: canonical[label][k] for k in standalone})
        self.assertEqual(canonical["new"]["issues"], [])
        self.assertEqual(canonical["old"]["issues"], [])
        self.assertEqual(paired(case), canonical)

    @unittest.skipUnless(SOURCE42.is_file(), "Local 4.2 source archive required for the paired comparison")
    def test_quiet_regression_is_detected_even_with_better_efficiency(self):
        case = POPULATIONS[0].development(40)
        pair = paired(case)
        self.assertGreater(pair["old"]["true_gain_pct"], 0)
        self.assertIn("quiet_regression", pair["old"]["constraints"])
        self.assertNotIn("quiet_regression", pair["new"]["constraints"])


class ExpertAndInstrumentTests(unittest.TestCase):
    def test_expert_requests_fit_active_controls_and_grids(self):
        tags = set()
        for i in range(170):
            spec = Input.create(POPULATIONS[1].development(i))
            tags.add(spec.tag)
            device = spec.model.card.device
            self.assertEqual(current().options.Options(**spec.options).selected(device), spec.selected)
            if spec.tag.startswith("outside"):
                self.assertLess(spec.initial["power"], spec.options["bounds"]["power"][0])
        self.assertTrue(set(EXPERT) <= tags)

    def test_bias_offsets_only_affect_the_first_two_alu_runs(self):
        for i, shifts in enumerate(((1.03, 1), (1, .99), (1.03, .99))):
            spec = Input.create(POPULATIONS[2].development(i))
            first = Instrument(spec.case, spec.model)
            control = Instrument(spec.case, spec.model)
            control.tag = "control"
            for n in range(4):
                row = first.measure(spec.initial, "alu", 8)
                base = control.measure(spec.initial, "alu", 8)
                self.assertAlmostEqual(row["power_w"] / base["power_w"], shifts[0] if n < 2 else 1)
                self.assertAlmostEqual(row["gops"] / base["gops"], shifts[1] if n < 2 else 1)
                if n >= 2:
                    self.assertEqual(row, base)
            self.assertFalse(first.indicators)

    def test_only_observable_quality_flags_enter_search(self):
        for i, tag in enumerate(MEASUREMENT):
            spec = Input.create(POPULATIONS[2].development(i))
            inst = Instrument(spec.case, spec.model)
            expected = {"stale_timestamp": {"invalid_sensor"}, "background": {"background_load"}}.get(tag, set())
            for _ in range(6):
                result = inst.measure(spec.initial, "alu", 8)
                self.assertFalse({"seed", "tag", "kind", "model", "stable"} & result.keys())
                if tag == "missing_fan":
                    self.assertNotIn("fan_rpm", result)
            self.assertEqual(inst.indicators, expected)

    @unittest.skipUnless(SOURCE42.is_file(), "Local 4.2 source archive required for the paired comparison")
    def test_new_limits_checked_against_old_and_current_answers(self):
        spec = Input.create(POPULATIONS[1].development(405))
        pair = paired(spec.case)
        self.assertEqual(pair["old"]["unsupported"], ["max_watts"])
        self.assertEqual(pair["new"]["unsupported"], [])
        self.assertIn("watts_limit", pair["old"]["constraints"])


class AlternativeTests(unittest.TestCase):
    def test_stratified_sample_respects_every_active_grid(self):
        for group in POPULATIONS:
            for index in range(90):
                spec = Input.create(group.development(index))
                spans, _, _ = _domain(spec)
                points = list(candidates(spec, spans))
                self.assertLessEqual(len(points), 32)
                self.assertEqual(len({tuple(sorted(x.items())) for x in points}), len(points))
                self.assertNotIn(spec.initial, points)
                self.assertEqual(points, list(candidates(spec, spans)))
                for point in points:
                    spec.model.card.device.validate(point)
                    for key in spec.initial.keys() - spec.selected:
                        self.assertEqual(point[key], spec.initial[key])
                    for key, (low, high) in (spec.options.get("bounds") or {}).items():
                        self.assertLessEqual(low, point[key])
                        self.assertLessEqual(point[key], high)

    def test_full_small_grid_and_fixed_input(self):
        spec = Input.create(POPULATIONS[0].development(0),
                            {"memory": False, "voltage": False, "power": False, "clock": True})
        step = spec.model.card.device.controls["clock"].step
        origin = spec.reference["clock"]
        spec.options["bounds"] = {"clock": (origin - 2*step, origin)}
        spans, _, _ = _domain(spec)
        points = list(candidates(spec, spans))
        self.assertEqual({p["clock"] for p in points}, {origin - step, origin - 2*step})
        spec.options["bounds"] = {"clock": (origin, origin)}
        self.assertEqual(sample(spec, Truth(spec))["sampled"], 0)

    def test_alternatives_do_not_consult_either_solver_or_the_measurement_stream(self):
        spec = Input.create(POPULATIONS[0].development(3))
        truth = Truth(spec)
        with patch.object(current().search.Search, "run", side_effect=AssertionError("solver invoked")), \
                patch.object(Instrument, "measure", side_effect=AssertionError("instrument invoked")):
            result = sample(spec, truth)
        self.assertEqual(result["sampled"], 32)
        self.assertIsNotNone(result["values"])
        gain, violations = truth.evaluate(result["values"])
        self.assertFalse(violations)
        self.assertAlmostEqual(result["best_gain_pct"], gain, places=5)

    def test_thermal_and_watt_limit_regressions_from_development(self):
        for group, i in ((0, 6068), (0, 12250), (0, 17803), (1, 405), (1, 11709),
                         (2, 4123), (2, 4718), (2, 4934), (2, 9253), (2, 10199)):
            spec = Input.create(POPULATIONS[group].development(i))
            result = observe(spec, current(), Truth(spec))
            self.assertEqual(result["constraints"], [], (spec.case.uid, result))
            self.assertEqual(result["issues"], [], (spec.case.uid, result))


@unittest.skipUnless(SOURCE42.is_file(), "Local 4.2 source archive required for the paired comparison")
class AggregationTests(unittest.TestCase):
    def test_partition_and_summary_counts_match_despite_replays(self):
        validate_plan()
        result = run(POPULATIONS[0], 40000, 25, 1)
        self.assertEqual(len(result["repeated_ids"]), 3)
        self.assertEqual(result["count"], sum(result["paired_supported_success"].values()))
        self.assertEqual(result["totals"]["new"]["missed"], sum(result["retest"].values()))
        for key in ("by_model", "by_scenario", "by_goal", "by_safety", "by_generation"):
            for label in ("new", "old"):
                self.assertEqual(sum(r["count"] for r in result[key][label].values()), result["count"])

    def test_detect_misnumbered_and_repeated_case_before_aggregation(self):
        group = POPULATIONS[0]
        first = paired(group.development(0))
        with patch("tools.simulate_fleet43.rows", return_value=(first, first)), self.assertRaises(RuntimeError):
            run(group, 0, 2, 1)

    def test_strict_retest_never_rewrites_the_origins_of_a_miss(self):
        case = POPULATIONS[0].development(40054)
        spec = Input.create(case)
        raw = observe(spec, current(), Truth(spec))
        evaluated = paired(case)["new"]
        self.assertEqual(raw, {k: evaluated[k] for k in raw})
        self.assertTrue(evaluated["missed"])
        self.assertEqual(evaluated["retest"]["status"], "available")
        self.assertGreater(evaluated["retest"]["seconds"], 0)


class HistoricalKernelTests(unittest.TestCase):
    def test_baseline_fallback_only_when_local_copy_is_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bundled = root / "tools" / "baselines" / SOURCE42.name
            bundled.parent.mkdir(parents=True)
            bundled.write_bytes(b"bundled")
            self.assertEqual(source_path(root), bundled)
            primary = root / "dist" / SOURCE42.name
            primary.parent.mkdir()
            primary.write_bytes(b"damaged")
            self.assertEqual(source_path(root), primary)
            with self.assertRaises(ValueError):
                verified_source(source_path(root))

    def test_damaged_source_fails_before_loading(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "other.zip"
            path.write_bytes(b"not the release")
            with self.assertRaises(ValueError):
                verified_source(path)
            with self.assertRaises(ValueError):
                baseline(path)

    @unittest.skipUnless(SOURCE42.is_file(), "Local 4.2 source archive required for the paired comparison")
    def test_archived_search_and_device_are_independent(self):
        active = current()
        old = baseline()
        self.assertIsNot(old.search.Search, active.search.Search)
        self.assertIsNot(old.options.Options, active.options.Options)
        self.assertIsNot(old.capabilities.Limit, active.capabilities.Limit)
        self.assertIsNot(old.search.positive, active.search.positive)
        hw = ScenarioBackend(generate(0))
        device = old.device(hw.device)
        self.assertIsNot(type(device), type(hw.device))
        self.assertIsNot(type(device.policy), type(hw.device.policy))
        self.assertIsNot(device.controls, hw.device.controls)
        with patch.object(active.search.Search, "run", side_effect=AssertionError("Used live search")), \
                patch("engine.probe.run", side_effect=AssertionError("Used a real workload")):
            search = old.search.Search(device, hw.apply, lambda stage, seconds: hw.probe(stage, seconds, lambda: None),
                                       lambda *_: None, old.options.Options())
            self.assertEqual(search.run(), {"uv": -80, "vram": 911, "clock": 2535, "power": -15})
            self.assertEqual(search.analysis["verdict"], "improve")
            self.assertEqual(hw.probes, 43)
        self.assertIs(current().search, active.search)


if __name__ == "__main__":
    unittest.main()

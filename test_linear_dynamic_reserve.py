import json
import math
import sqlite3
import unittest

import web_server


def scenario_for_cagr(cagr, probability=1.0, current_price=100.0, name="Base"):
    target = current_price * ((1.0 + cagr / 100.0) ** 5)
    return {
        "scenario_name": name,
        "price_low": target,
        "price_high": target,
        "probability": probability,
    }


def reserve_settings(**overrides):
    settings = dict(web_server.ACTION_PLAN_DEFAULT_SETTINGS)
    settings.update({
        "action_min_cash_unallocated_target": 5.0,
        "linear_max_reserve_pct": 40.0,
        "linear_reserve_benchmark_yield_pct": 4.0,
        "linear_min_equity_excess_cagr_pct": 2.0,
        "linear_full_attractiveness_equity_excess_cagr_pct": 7.0,
        **overrides,
    })
    return settings


class LinearExpectedCagrTests(unittest.TestCase):
    def test_midpoints_and_probabilities_drive_expected_cagr(self):
        scenarios = [
            {"price_low": 90.0, "price_high": 110.0, "probability": 20.0},
            {"price_low": 140.0, "price_high": 160.0, "probability": 55.0},
            {"price_low": 220.0, "price_high": 260.0, "probability": 25.0},
        ]
        actual, diagnostic = web_server.calculate_probability_weighted_expected_cagr(scenarios, 100.0)
        expected = sum(
            probability * web_server.compute_scenario_cagr(midpoint, 100.0)
            for midpoint, probability in ((100.0, 0.20), (150.0, 0.55), (240.0, 0.25))
        )
        self.assertIsNone(diagnostic)
        self.assertAlmostEqual(actual, expected)

    def test_current_price_changes_expected_cagr_without_scenario_changes(self):
        scenarios = [{"price_low": 150.0, "price_high": 170.0, "probability": 1.0}]
        lower_price_cagr, _ = web_server.calculate_probability_weighted_expected_cagr(scenarios, 80.0)
        higher_price_cagr, _ = web_server.calculate_probability_weighted_expected_cagr(scenarios, 120.0)
        self.assertGreater(lower_price_cagr, higher_price_cagr)

    def test_missing_price_and_invalid_scenarios_are_conservative(self):
        value, diagnostic = web_server.calculate_probability_weighted_expected_cagr([], None)
        self.assertIsNone(value)
        self.assertIn("current price", diagnostic)

        invalid_sets = [
            [],
            [{"price_low": -1.0, "price_high": 100.0, "probability": 1.0}],
            [{"price_low": 110.0, "price_high": 100.0, "probability": 1.0}],
            [{"price_low": 100.0, "price_high": 110.0, "probability": -0.1}],
            [{"price_low": 100.0, "price_high": 110.0, "probability": 0.0}],
        ]
        for scenarios in invalid_sets:
            with self.subTest(scenarios=scenarios):
                value, diagnostic = web_server.calculate_probability_weighted_expected_cagr(scenarios, 100.0)
                self.assertIsNone(value)
                self.assertTrue(diagnostic)

    def test_active_external_overlay_is_the_effective_scenario_source(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE analysis_version_scenarios (
                analysis_version_id INTEGER, scenario_name TEXT, price_low REAL,
                price_high REAL, probability REAL
            );
            CREATE TABLE analysis_final_scenario_overlays (
                analysis_version_id INTEGER, final_scenarios_json TEXT, is_stale INTEGER
            );
            """
        )
        conn.execute(
            "INSERT INTO analysis_version_scenarios VALUES (1, 'Base', 120, 120, 1.0)"
        )
        overlay_scenarios = [scenario_for_cagr(15.0)]
        conn.execute(
            "INSERT INTO analysis_final_scenario_overlays VALUES (1, ?, 0)",
            (json.dumps(overlay_scenarios),),
        )
        scenarios, source = web_server.get_effective_analysis_scenarios(conn, 1)
        expected_cagr, diagnostic = web_server.calculate_probability_weighted_expected_cagr(scenarios, 100.0)
        self.assertEqual(source, "final_scenario_overlay")
        self.assertIsNone(diagnostic)
        self.assertAlmostEqual(expected_cagr, 15.0)

    def test_linear_rows_expose_dynamic_reserve_expected_cagr(self):
        settings = reserve_settings(
            action_min_cash_unallocated_target=0.0,
            linear_max_reserve_pct=0.0,
            linear_min_score_threshold=0.0,
            linear_max_single_stock_pct=100.0,
            action_min_executable_trade_amount=0.0,
        )
        candidate = {
            "symbol": "CAGR",
            "rating": "Buy",
            "expected_cagr": 99.0,
            "upside": 50.0,
            "core_confidence_diff": 2.0,
            "potential_confidence_diff": 1.5,
            "core_bullish_confidence": 8.0,
            "core_bearish_confidence": 1.0,
            "potential_bullish_confidence": 7.0,
            "potential_bearish_confidence": 1.0,
            "current_position_weight": 0.0,
            "current_position_market_value": 0.0,
            "current_price": 100.0,
            "expected_price": 150.0,
            "effective_scenarios": [
                scenario_for_cagr(10.0, probability=0.25, name="Bear"),
                scenario_for_cagr(20.0, probability=0.75, name="Bull"),
            ],
        }
        row = web_server.compute_linear_action_plan([candidate], 100_000.0, 100_000.0, settings)["rows"][0]
        self.assertIn("expected_equity_cagr", row)
        self.assertAlmostEqual(row["expected_equity_cagr"], 17.5)
        self.assertNotEqual(row["expected_equity_cagr"], row["expected_cagr"])
        self.assertEqual(row["effective_scenarios"], candidate["effective_scenarios"])

    def test_linear_rows_leave_dynamic_reserve_expected_cagr_missing_when_inputs_invalid(self):
        settings = reserve_settings(
            action_min_cash_unallocated_target=0.0,
            linear_max_reserve_pct=0.0,
            linear_min_score_threshold=0.0,
            action_min_executable_trade_amount=0.0,
        )
        base = {
            "rating": "Buy",
            "expected_cagr": 10.0,
            "upside": 50.0,
            "core_confidence_diff": 2.0,
            "potential_confidence_diff": 1.5,
            "core_bullish_confidence": 8.0,
            "core_bearish_confidence": 1.0,
            "potential_bullish_confidence": 7.0,
            "potential_bearish_confidence": 1.0,
            "current_position_weight": 0.0,
            "current_position_market_value": 0.0,
            "expected_price": 150.0,
        }
        missing_price = {**base, "symbol": "NO_PRICE", "current_price": None, "effective_scenarios": [scenario_for_cagr(10.0)]}
        missing_scenarios = {**base, "symbol": "NO_SCENARIOS", "current_price": 100.0, "effective_scenarios": []}
        rows = {
            row["symbol"]: row
            for row in web_server.compute_linear_action_plan([missing_price, missing_scenarios], 100_000.0, 100_000.0, settings)["rows"]
        }
        self.assertIsNone(rows["NO_PRICE"]["expected_equity_cagr"])
        self.assertIsNone(rows["NO_SCENARIOS"]["expected_equity_cagr"])


def linear_candidate(**overrides):
    candidate = {
        "symbol": "FRONT",
        "rating": "Buy",
        "expected_cagr": 15.0,
        "upside": 80.0,
        "core_confidence_diff": 2.0,
        "core_bullish_confidence": 8.0,
        "core_bearish_confidence": 1.0,
        "potential_confidence_diff": 1.5,
        "potential_bullish_confidence": 7.0,
        "potential_bearish_confidence": 1.0,
        "current_position_weight": 0.0,
        "current_position_market_value": 0.0,
        "current_price": 100.0,
        "expected_price": 180.0,
        "frontier_optionality_score": 0.0,
        "final_scenario_stale": False,
    }
    candidate.update(overrides)
    return candidate


def frontier_settings(**overrides):
    settings = {
        "linear_allocated_target_total_pct": 10.0,
        "linear_min_score_threshold": 0.0,
        "linear_score_allocation_power": 1.0,
        "linear_max_single_stock_pct": 100.0,
        "linear_rating_bonus_enabled": False,
        "hold_rating_penalty_enabled": False,
        "core_confidence_penalty": 0.0,
        "upside_penalty": 0.0,
        "potential_confidence_penalty": 0.0,
        "action_min_cash_unallocated_target": 0.0,
        "action_min_executable_trade_amount": 0.0,
        "linear_frontier_optionality_max_boost_pct": 10.0,
    }
    settings.update(overrides)
    return reserve_settings(**settings)


class LinearFrontierOptionalityTests(unittest.TestCase):
    def _row(self, candidate=None, settings=None):
        payload = web_server.compute_linear_action_plan(
            [candidate or linear_candidate()],
            100_000.0,
            100_000.0,
            settings or frontier_settings(),
        )
        return payload["rows"][0]

    def test_default_frontier_optionality_score_has_neutral_boost(self):
        row = self._row(linear_candidate(frontier_optionality_score=0.0))
        self.assertEqual(row["frontier_optionality_score"], 0.0)
        self.assertEqual(row["frontier_optionality_boost_factor"], 1.0)
        self.assertFalse(row["frontier_optionality_applied"])
        self.assertAlmostEqual(row["linear_score_before_frontier_boost"], row["linear_allocation_score"])

    def test_linear_score_diagnostics_track_penalty_bonus_and_threshold_sequence(self):
        row = self._row(
            linear_candidate(frontier_optionality_score=0.0),
            frontier_settings(
                core_confidence_penalty_threshold=3.0,
                core_confidence_penalty=0.20,
                upside_penalty_threshold=0.0,
                potential_confidence_penalty_threshold=-10.0,
                linear_rating_bonus_enabled=True,
                linear_buy_rating_bonus=0.05,
                linear_min_score_threshold=0.0,
            ),
        )

        self.assertEqual(row["linear_penalty_factor"], 0.80)
        self.assertEqual(row["linear_rating_bonus_factor"], 1.05)
        self.assertAlmostEqual(row["linear_score_after_penalty"], row["linear_score_before_penalty"] * 0.80)
        self.assertAlmostEqual(row["linear_score_before_min_threshold"], row["linear_score_after_penalty"] * 1.05)
        self.assertEqual(row["linear_min_score_threshold"], 0.0)
        self.assertFalse(row["linear_min_score_threshold_applied"])
        self.assertIsNone(row["linear_min_score_threshold_reason"])
        self.assertAlmostEqual(row["linear_score_before_frontier_boost"], row["linear_score_before_min_threshold"])
        self.assertAlmostEqual(row["linear_allocation_score"], row["linear_score_before_min_threshold"])

    def test_minimum_score_threshold_diagnostics_explain_zeroed_score(self):
        row = self._row(
            linear_candidate(frontier_optionality_score=5.0),
            frontier_settings(linear_min_score_threshold=2.0),
        )

        self.assertGreater(row["linear_score_before_min_threshold"], 0.0)
        self.assertLess(row["linear_score_before_min_threshold"], row["linear_min_score_threshold"])
        self.assertTrue(row["linear_min_score_threshold_applied"])
        self.assertEqual(row["linear_min_score_threshold_reason"], "Score below configured minimum threshold")
        self.assertEqual(row["linear_score_before_frontier_boost"], 0.0)
        self.assertEqual(row["linear_allocation_score"], 0.0)
        self.assertFalse(row["frontier_optionality_applied"])

    def test_frontier_optionality_factor_scales_with_score(self):
        full = self._row(linear_candidate(frontier_optionality_score=5.0, expected_cagr=10.0, upside=40.0))
        half = self._row(linear_candidate(frontier_optionality_score=2.5, expected_cagr=10.0, upside=40.0))
        self.assertAlmostEqual(full["frontier_optionality_boost_factor"], 1.10)
        self.assertAlmostEqual(half["frontier_optionality_boost_factor"], 1.05)
        self.assertAlmostEqual(full["linear_allocation_score"], full["linear_score_before_frontier_boost"] * 1.10)
        self.assertAlmostEqual(half["linear_allocation_score"], half["linear_score_before_frontier_boost"] * 1.05)
        self.assertEqual(full["linear_allocation_score"], full["final_linear_score"])

    def test_frontier_optionality_score_validation(self):
        self.assertEqual(web_server.normalize_frontier_optionality_score(""), 0.0)
        self.assertEqual(web_server.normalize_frontier_optionality_score(None), 0.0)
        with self.assertRaisesRegex(ValueError, "below 0"):
            web_server.normalize_frontier_optionality_score(-0.1)
        with self.assertRaisesRegex(ValueError, "exceed 5"):
            web_server.normalize_frontier_optionality_score(5.1)
        with self.assertRaisesRegex(ValueError, "numeric"):
            web_server.normalize_frontier_optionality_score("bad")

    def test_frontier_optionality_clamps_final_linear_score_to_one(self):
        row = self._row(
            linear_candidate(frontier_optionality_score=5.0),
            frontier_settings(linear_frontier_optionality_max_boost_pct=20.0),
        )
        self.assertGreater(row["linear_score_before_frontier_boost"], 0.9)
        self.assertAlmostEqual(row["frontier_optionality_boost_factor"], 1.20)
        self.assertAlmostEqual(row["linear_allocation_score"], 1.0)

    def test_frontier_optionality_guardrails_block_boost(self):
        cases = [
            (linear_candidate(frontier_optionality_score=5.0, rating="Sell"), "Sell rating"),
            (linear_candidate(frontier_optionality_score=5.0, rating="Strong Sell"), "Strong Sell rating"),
            (linear_candidate(frontier_optionality_score=5.0, expected_cagr=0.0), "Expected CAGR is not positive"),
            (linear_candidate(frontier_optionality_score=5.0, upside=0.0), "Upside is not positive"),
            (linear_candidate(frontier_optionality_score=5.0, final_scenario_stale=True), "Final Scenario overlay is stale"),
        ]
        for candidate, reason in cases:
            with self.subTest(reason=reason):
                row = self._row(candidate)
                self.assertEqual(row["frontier_optionality_boost_factor"], 1.0)
                self.assertFalse(row["frontier_optionality_applied"])
                self.assertEqual(row["frontier_optionality_applied_reason"], reason)
                self.assertAlmostEqual(row["linear_allocation_score"], row["linear_score_before_frontier_boost"])

        zero = self._row(
            linear_candidate(frontier_optionality_score=5.0),
            frontier_settings(linear_min_score_threshold=2.0),
        )
        self.assertEqual(zero["frontier_optionality_applied_reason"], "Linear Score before boost is zero")
        self.assertEqual(zero["linear_allocation_score"], 0.0)

        disabled = self._row(
            linear_candidate(frontier_optionality_score=5.0),
            frontier_settings(linear_frontier_optionality_max_boost_pct=0.0),
        )
        self.assertEqual(disabled["frontier_optionality_applied_reason"], "Configured max boost is zero")

    def test_frontier_optionality_does_not_override_hold_or_extension_guardrails(self):
        hold = self._row(linear_candidate(frontier_optionality_score=5.0, rating="Hold"), frontier_settings())
        self.assertEqual(hold["action"], "Watch / Rating Guardrail")
        self.assertTrue(hold["rating_guardrail_applied"])
        self.assertTrue(hold["frontier_optionality_applied"])

        extended = self._row(
            linear_candidate(frontier_optionality_score=5.0, extension_risk=4.5),
            frontier_settings(linear_high_extension_guardrail_enabled=True, linear_high_extension_risk_threshold=4.0),
        )
        self.assertEqual(extended["action"], "Watch / Extended")
        self.assertTrue(extended["extension_guardrail_applied"])
        self.assertTrue(extended["frontier_optionality_applied"])

    def test_frontier_optionality_does_not_override_caps_or_dynamic_reserve(self):
        capped = self._row(
            linear_candidate(frontier_optionality_score=5.0),
            frontier_settings(linear_max_single_stock_pct=5.0),
        )
        self.assertAlmostEqual(capped["target_weight_mid"], 5.0)
        self.assertGreater(capped["linear_cap_applied"], 0.0)

        reserved = self._row(
            linear_candidate(frontier_optionality_score=5.0),
            frontier_settings(
                linear_allocated_target_total_pct=100.0,
                action_min_cash_unallocated_target=30.0,
                linear_max_reserve_pct=30.0,
            ),
        )
        self.assertAlmostEqual(reserved["pre_reserve_target_mid"], 100.0)
        self.assertAlmostEqual(reserved["reserve_scale_factor"], 0.7)
        self.assertAlmostEqual(reserved["target_weight_mid"], 70.0)


class LinearAbsoluteOpportunityTests(unittest.TestCase):
    def test_absolute_attractiveness_interpolates_and_clamps(self):
        expected = {
            5.0: 0.0,
            6.0: 0.0,
            7.0: 0.2,
            8.5: 0.5,
            10.0: 0.8,
            11.0: 1.0,
            15.0: 1.0,
            6.125: 0.025,
        }
        for expected_cagr, attractiveness in expected.items():
            with self.subTest(expected_cagr=expected_cagr):
                actual = web_server._linear_absolute_attractiveness(expected_cagr, 4.0, 2.0, 7.0)
                self.assertAlmostEqual(actual, attractiveness)

    def test_equal_threshold_compatibility_fallback_and_invalid_order(self):
        self.assertEqual(web_server._linear_absolute_attractiveness(6.9, 4.0, 3.0, 3.0), 0.0)
        self.assertEqual(web_server._linear_absolute_attractiveness(7.0, 4.0, 3.0, 3.0), 1.0)
        self.assertEqual(web_server._linear_absolute_attractiveness(20.0, 4.0, 7.0, 2.0), 0.0)

    def test_confidence_does_not_change_absolute_attractiveness(self):
        rows = []
        for symbol, bullish, bearish in (("HIGH", 10.0, 0.0), ("LOW", 1.0, 9.0)):
            rows.append({
                "symbol": symbol,
                "current_price": 100.0,
                "effective_scenarios": [scenario_for_cagr(8.5)],
                "pre_reserve_target_mid": 10.0,
                "core_bullish_confidence": bullish,
                "core_bearish_confidence": bearish,
            })
        web_server._linear_portfolio_opportunity_score(rows, reserve_settings())
        self.assertAlmostEqual(rows[0]["absolute_attractiveness"], 0.5)
        self.assertAlmostEqual(rows[1]["absolute_attractiveness"], 0.5)

    def test_weighted_opportunity_score_respects_target_midpoints(self):
        def row(symbol, weight, attractiveness_cagr):
            return {
                "symbol": symbol,
                "current_price": 100.0,
                "effective_scenarios": [scenario_for_cagr(attractiveness_cagr)],
                "pre_reserve_target_mid": weight,
            }

        equal = [row("A", 10.0, 6.0), row("B", 10.0, 8.5), row("C", 10.0, 11.0)]
        self.assertAlmostEqual(web_server._linear_portfolio_opportunity_score(equal, reserve_settings()), 0.5)

        unequal = [row("A", 5.0, 6.0), row("B", 10.0, 8.5), row("C", 20.0, 11.0)]
        self.assertAlmostEqual(web_server._linear_portfolio_opportunity_score(unequal, reserve_settings()), 25.0 / 35.0)

    def test_zero_weight_and_missing_cagr_handling(self):
        rows = [
            {
                "symbol": "VALID",
                "current_price": 100.0,
                "effective_scenarios": [scenario_for_cagr(11.0)],
                "pre_reserve_target_mid": 10.0,
            },
            {"symbol": "MISSING", "current_price": None, "effective_scenarios": [], "pre_reserve_target_mid": 10.0},
            {
                "symbol": "ZERO",
                "current_price": 100.0,
                "effective_scenarios": [scenario_for_cagr(6.0)],
                "pre_reserve_target_mid": 0.0,
            },
        ]
        score = web_server._linear_portfolio_opportunity_score(rows, reserve_settings())
        self.assertAlmostEqual(score, 0.5)
        self.assertEqual(rows[1]["absolute_attractiveness"], 0.0)
        self.assertTrue(rows[1]["absolute_attractiveness_diagnostic"])
        self.assertEqual(rows[2]["opportunity_weight"], 0.0)
        self.assertEqual(web_server._linear_portfolio_opportunity_score([], reserve_settings()), 0.0)


class LinearReserveAndScalingTests(unittest.TestCase):
    def test_dynamic_reserve_interpolation_and_clamping(self):
        expected = {1.0: 5.0, 0.8: 12.0, 0.5: 22.5, 0.0: 40.0}
        for score, reserve in expected.items():
            with self.subTest(score=score):
                self.assertAlmostEqual(web_server._linear_dynamic_reserve(score, 5.0, 40.0), reserve)
        self.assertEqual(web_server._linear_dynamic_reserve(2.0, 5.0, 40.0), 5.0)
        self.assertEqual(web_server._linear_dynamic_reserve(-1.0, 5.0, 40.0), 40.0)
        self.assertEqual(web_server._linear_dynamic_reserve(0.5, 50.0, 40.0), 50.0)

    def test_target_bands_scale_down_together_and_never_up(self):
        rows = [{
            "current_price": 100.0,
            "effective_scenarios": [scenario_for_cagr(11.0)],
            "pre_reserve_target_low": 80.0,
            "pre_reserve_target_mid": 100.0,
            "pre_reserve_target_high": 120.0,
        }]
        details = web_server._apply_linear_dynamic_reserve(
            rows,
            reserve_settings(action_min_cash_unallocated_target=30.0, linear_max_reserve_pct=30.0),
        )
        self.assertAlmostEqual(details["reserve_scale_factor"], 0.7)
        self.assertAlmostEqual(rows[0]["final_target_low"], 56.0)
        self.assertAlmostEqual(rows[0]["final_target_mid"], 70.0)
        self.assertAlmostEqual(rows[0]["final_target_high"], 84.0)

        unscaled = [{
            "current_price": 100.0,
            "effective_scenarios": [scenario_for_cagr(6.0)],
            "pre_reserve_target_low": 56.0,
            "pre_reserve_target_mid": 70.0,
            "pre_reserve_target_high": 84.0,
        }]
        details = web_server._apply_linear_dynamic_reserve(
            unscaled,
            reserve_settings(action_min_cash_unallocated_target=10.0, linear_max_reserve_pct=10.0),
        )
        self.assertEqual(details["reserve_scale_factor"], 1.0)
        self.assertEqual(unscaled[0]["final_target_mid"], 70.0)

    def test_relative_allocations_and_company_cap_survive_global_scaling(self):
        rows = [
            {
                "symbol": "A", "current_price": 100.0, "effective_scenarios": [scenario_for_cagr(8.5)],
                "pre_reserve_target_low": 32.0, "pre_reserve_target_mid": 40.0, "pre_reserve_target_high": 52.0,
            },
            {
                "symbol": "B", "current_price": 100.0, "effective_scenarios": [scenario_for_cagr(8.5)],
                "pre_reserve_target_low": 48.0, "pre_reserve_target_mid": 60.0, "pre_reserve_target_high": 78.0,
            },
        ]
        web_server._apply_linear_dynamic_reserve(
            rows,
            reserve_settings(action_min_cash_unallocated_target=30.0, linear_max_reserve_pct=30.0),
        )
        self.assertAlmostEqual(rows[1]["final_target_mid"] / rows[0]["final_target_mid"], 1.5)

        settings = reserve_settings(
            action_min_cash_unallocated_target=96.0,
            linear_max_reserve_pct=96.0,
            linear_allocated_target_total_pct=10.0,
            linear_min_score_threshold=0.0,
            linear_score_allocation_power=1.0,
            linear_max_single_stock_pct=100.0,
            linear_rating_bonus_enabled=False,
            hold_rating_penalty_enabled=False,
            core_confidence_penalty=0.0,
            upside_penalty=0.0,
            potential_confidence_penalty=0.0,
            action_min_executable_trade_amount=0.0,
        )
        candidate = {
            "symbol": "CAPPED", "rating": "Strong Buy", "expected_cagr": 20.0, "upside": 50.0,
            "core_confidence_diff": 2.0, "potential_confidence_diff": 1.5,
            "core_bullish_confidence": 8.0, "core_bearish_confidence": 8.0,
            "potential_bullish_confidence": 7.0, "potential_bearish_confidence": 1.0,
            "current_position_weight": 0.0, "current_position_market_value": 0.0,
            "current_price": 100.0, "expected_price": 150.0,
            "effective_scenarios": [scenario_for_cagr(20.0)],
        }
        row = web_server.compute_linear_action_plan([candidate], 100_000.0, 100_000.0, settings)["rows"][0]
        self.assertAlmostEqual(row["pre_reserve_target_mid"], 5.0)
        self.assertTrue(row["bearish_cap_applied"])
        self.assertAlmostEqual(row["reserve_scale_factor"], 0.8)
        self.assertAlmostEqual(row["final_target_mid"], 4.0)
        self.assertAlmostEqual(row["position_gap_to_mid"], 4.0)
        self.assertAlmostEqual(row["target_gap_amount"], 4_000.0)

    def test_configuration_validation(self):
        with self.assertRaisesRegex(ValueError, "linear_max_reserve_pct"):
            web_server.validate_action_plan_settings(reserve_settings(
                action_min_cash_unallocated_target=50.0,
                linear_max_reserve_pct=40.0,
            ))
        with self.assertRaisesRegex(ValueError, "greater than"):
            web_server.validate_action_plan_settings(reserve_settings(
                linear_min_equity_excess_cagr_pct=7.0,
                linear_full_attractiveness_equity_excess_cagr_pct=7.0,
            ))
        with self.assertRaisesRegex(ValueError, "finite"):
            web_server.validate_action_plan_settings(reserve_settings(
                linear_reserve_benchmark_yield_pct=math.nan,
            ))


class LinearReserveFundingTests(unittest.TestCase):
    @staticmethod
    def row(action, raw_amount, price, direction, **extra):
        return {
            "symbol": extra.pop("symbol", action),
            "action": action,
            "raw_action_amount": raw_amount,
            "target_gap_amount": raw_amount,
            "action_amount": raw_amount,
            "action_amount_direction": direction,
            "current_price": price,
            "current_position_market_value": extra.pop("current_position_market_value", 30_000.0),
            "owned_share_quantity": extra.pop("owned_share_quantity", 100),
            "linear_allocation_score": extra.pop("linear_allocation_score", 0.8),
            "linear_expected_cagr_score": extra.pop("linear_expected_cagr_score", 0.8),
            "linear_core_net_score": extra.pop("linear_core_net_score", 0.8),
            **extra,
        }

    @classmethod
    def bootstrap_row(cls, symbol, target_mid, gap, price, **extra):
        action = extra.pop("action", "Add")
        direction = extra.pop("action_amount_direction", "add")
        return cls.row(
            action,
            gap,
            price,
            direction,
            symbol=symbol,
            current_position_market_value=extra.pop("current_position_market_value", 0.0),
            owned_share_quantity=extra.pop("owned_share_quantity", 0),
            current_position_weight=extra.pop("current_position_weight", 0.0),
            target_weight_low=extra.pop("target_weight_low", target_mid * 0.8),
            target_weight_mid=target_mid,
            target_weight_high=extra.pop("target_weight_high", target_mid * 1.2),
            base_linear_action="Add",
            desired_action="Add",
            rating_guardrail_applied=extra.pop("rating_guardrail_applied", False),
            extension_guardrail_applied=extra.pop("extension_guardrail_applied", False),
            expected_cagr=extra.pop("expected_cagr", 20.0),
            **extra,
        )

    def test_trim_proceeds_fill_reserve_before_whole_share_add_funding(self):
        trim = self.row("Trim", 15_550.0, 300.0, "trim", symbol="TRIM")
        add = self.row("Add", 20_000.0, 100.0, "add", symbol="ADD")
        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [trim, add],
            100_000.0,
            20_000.0,
            reserve_settings(action_min_cash_unallocated_target=5.0),
            dynamic_reserve_pct=25.0,
        )
        self.assertEqual(summary["executable_sell_trim_proceeds"], 15_300.0)
        self.assertEqual(summary["target_reserve_amount"], 25_000.0)
        self.assertEqual(summary["cash_available_for_linear_buys"], 10_300.0)
        self.assertEqual(add["suggested_share_count"], 103)
        self.assertEqual(add["executable_action_amount"], 10_300.0)
        self.assertAlmostEqual(summary["total_add_demand"], summary["funded_add_amount"] + summary["unfunded_add_demand"])

    def test_capital_constrained_bootstrap_seeds_highest_final_target_mids_and_balances_execution_demand(self):
        target_rows = (
            ("A", 9.0, 270.0, 350.0),
            ("B", 7.0, 210.0, 210.0),
            ("C", 5.0, 150.0, 90.0),
            ("D", 3.0, 90.0, 50.0),
        )
        rows = [
            self.row(
                "Add",
                gap,
                price,
                "add",
                symbol=symbol,
                current_position_market_value=0.0,
                owned_share_quantity=0,
                current_position_weight=0.0,
                target_weight_low=target_mid * 0.8,
                target_weight_mid=target_mid,
                target_weight_high=target_mid * 1.2,
                base_linear_action="Add",
                desired_action="Add",
                rating_guardrail_applied=False,
                extension_guardrail_applied=False,
                expected_cagr=20.0,
            )
            for symbol, target_mid, gap, price in target_rows
        ]

        summary = web_server._apply_linear_cash_constrained_execution_layer(
            rows,
            3_000.0,
            1_000.0,
            reserve_settings(
                action_min_cash_unallocated_target=0.0,
                action_min_executable_trade_amount=300.0,
            ),
            dynamic_reserve_pct=0.0,
        )

        by_symbol = {row["symbol"]: row for row in rows}
        self.assertTrue(summary.get("bootstrap_execution_active"))
        self.assertEqual(summary["bootstrap_candidate_count"], 4)
        self.assertEqual(summary["bootstrap_positions_funded"], 2)
        self.assertEqual(summary["bootstrap_amount_funded"], 770.0)
        self.assertEqual(
            [(symbol, by_symbol[symbol]["bootstrap_priority"]) for symbol in ("A", "B", "C", "D")],
            [("A", 1), ("B", 2), ("C", 3), ("D", 4)],
        )
        self.assertEqual(by_symbol["A"]["suggested_share_count"], 1)
        self.assertEqual(by_symbol["A"]["executable_action_amount"], 350.0)
        self.assertEqual(by_symbol["B"]["suggested_share_count"], 2)
        self.assertEqual(by_symbol["B"]["executable_action_amount"], 420.0)
        self.assertEqual(by_symbol["C"]["action"], "Watch")
        self.assertEqual(by_symbol["D"]["action"], "Watch")
        self.assertEqual(by_symbol["A"]["target_weight_mid"], 9.0)
        self.assertEqual(by_symbol["A"]["bootstrap_original_target_gap_amount"], 270.0)
        self.assertEqual(summary["total_add_demand"], 1_430.0)
        self.assertEqual(summary["unfunded_add_demand"], 660.0)
        self.assertAlmostEqual(
            summary["total_add_demand"],
            summary["funded_add_amount"] + summary["unfunded_add_demand"],
        )

    def test_bootstrap_ranking_uses_linear_score_cagr_and_symbol_as_target_mid_tie_breakers(self):
        rows = [
            self.bootstrap_row("Z_SCORE", 5.0, 100.0, 100.0, linear_allocation_score=0.9, expected_cagr=10.0),
            self.bootstrap_row("Z_CAGR", 5.0, 100.0, 100.0, linear_allocation_score=0.8, expected_cagr=30.0),
            self.bootstrap_row("B_SYMBOL", 5.0, 100.0, 100.0, linear_allocation_score=0.8, expected_cagr=20.0),
            self.bootstrap_row("A_SYMBOL", 5.0, 100.0, 100.0, linear_allocation_score=0.8, expected_cagr=20.0),
        ]

        summary = web_server._apply_linear_cash_constrained_execution_layer(
            rows,
            10_000.0,
            300.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )

        by_symbol = {row["symbol"]: row for row in rows}
        self.assertTrue(summary["bootstrap_execution_active"])
        self.assertEqual(by_symbol["Z_SCORE"]["bootstrap_priority"], 1)
        self.assertEqual(by_symbol["Z_CAGR"]["bootstrap_priority"], 2)
        self.assertEqual(by_symbol["A_SYMBOL"]["bootstrap_priority"], 3)
        self.assertEqual(by_symbol["B_SYMBOL"]["bootstrap_priority"], 4)
        self.assertTrue(by_symbol["Z_SCORE"]["bootstrap_execution_applied"])
        self.assertFalse(by_symbol["Z_CAGR"]["bootstrap_execution_applied"])

    def test_bootstrap_skips_unaffordable_higher_target_and_funds_affordable_lower_target(self):
        expensive = self.bootstrap_row("EXPENSIVE", 9.0, 270.0, 1_200.0)
        affordable = self.bootstrap_row("AFFORDABLE", 7.0, 210.0, 100.0)

        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [expensive, affordable],
            3_000.0,
            400.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )

        self.assertEqual(expensive["bootstrap_priority"], 1)
        self.assertEqual(expensive["suggested_share_count"], 0)
        self.assertEqual(affordable["bootstrap_priority"], 2)
        self.assertEqual(affordable["suggested_share_count"], 3)
        self.assertEqual(summary["bootstrap_amount_funded"], 300.0)

    def test_bootstrap_minimum_lot_uses_one_expensive_share_or_enough_lower_priced_shares(self):
        expensive = self.bootstrap_row("EXPENSIVE", 9.0, 270.0, 400.0)
        multi_share = self.bootstrap_row("MULTI", 7.0, 210.0, 80.0)

        web_server._apply_linear_cash_constrained_execution_layer(
            [expensive, multi_share],
            3_000.0,
            720.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )

        self.assertEqual(expensive["bootstrap_minimum_shares"], 1)
        self.assertEqual(expensive["bootstrap_minimum_amount"], 400.0)
        self.assertEqual(multi_share["bootstrap_minimum_shares"], 4)
        self.assertEqual(multi_share["bootstrap_minimum_amount"], 320.0)
        self.assertGreaterEqual(multi_share["bootstrap_minimum_amount"], 300.0)

    def test_bootstrap_minimum_lot_is_decimal_safe_and_defaults_to_one_share_when_minimum_is_zero(self):
        ten_share_lot = self.bootstrap_row("TEN", 9.0, 270.0, 31.08)
        one_share_lot = self.bootstrap_row("ONE", 7.0, 210.0, 250.0)

        web_server._apply_linear_cash_constrained_execution_layer(
            [ten_share_lot],
            3_000.0,
            310.8,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )
        web_server._apply_linear_cash_constrained_execution_layer(
            [one_share_lot],
            3_000.0,
            250.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=0.0),
            dynamic_reserve_pct=0.0,
        )

        self.assertEqual(ten_share_lot["bootstrap_minimum_shares"], 10)
        self.assertEqual(ten_share_lot["bootstrap_minimum_amount"], 310.8)
        self.assertEqual(one_share_lot["bootstrap_minimum_shares"], 1)
        self.assertEqual(one_share_lot["bootstrap_minimum_amount"], 250.0)

    def test_bootstrap_records_only_actual_target_high_override_without_changing_bands(self):
        override = self.bootstrap_row("OVERRIDE", 9.0, 270.0, 400.0, target_weight_high=11.7)
        within_band = self.bootstrap_row("WITHIN", 8.0, 240.0, 150.0, target_weight_high=12.0)
        original_bands = {
            row["symbol"]: (row["target_weight_low"], row["target_weight_mid"], row["target_weight_high"])
            for row in (override, within_band)
        }

        web_server._apply_linear_cash_constrained_execution_layer(
            [override, within_band],
            3_000.0,
            700.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )

        self.assertTrue(override["bootstrap_target_high_override"])
        self.assertFalse(within_band["bootstrap_target_high_override"])
        for row in (override, within_band):
            self.assertEqual(
                (row["target_weight_low"], row["target_weight_mid"], row["target_weight_high"]),
                original_bands[row["symbol"]],
            )

    def test_bootstrap_uses_only_budget_remaining_after_dynamic_reserve(self):
        first = self.bootstrap_row("FIRST", 9.0, 270.0, 350.0)
        second = self.bootstrap_row("SECOND", 7.0, 210.0, 300.0)

        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [first, second],
            3_000.0,
            1_000.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=20.0,
        )

        self.assertEqual(summary["target_reserve_amount"], 600.0)
        self.assertEqual(summary["available_buy_budget"], 400.0)
        self.assertEqual(summary["bootstrap_amount_funded"], 350.0)
        self.assertEqual(first["suggested_share_count"], 1)
        self.assertEqual(second["suggested_share_count"], 0)

    def test_bootstrap_does_not_activate_without_budget_or_for_guardrail_and_price_failures(self):
        no_budget = self.bootstrap_row("NO_BUDGET", 9.0, 270.0, 100.0)
        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [no_budget],
            3_000.0,
            600.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=20.0,
        )
        self.assertFalse(summary["bootstrap_execution_active"])

        blocked_rows = [
            self.bootstrap_row("RATING", 9.0, 270.0, 100.0, action="Watch / Rating Guardrail", action_amount_direction="none", rating_guardrail_applied=True),
            self.bootstrap_row("EXTENDED", 8.0, 240.0, 100.0, action="Watch / Extended", action_amount_direction="none", extension_guardrail_applied=True),
            self.bootstrap_row("NO_PRICE", 7.0, 210.0, None),
        ]
        summary = web_server._apply_linear_cash_constrained_execution_layer(
            blocked_rows,
            3_000.0,
            1_000.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )
        self.assertFalse(summary["bootstrap_execution_active"])
        self.assertTrue(all(row["bootstrap_priority"] is None for row in blocked_rows))

    def test_normal_linear_funding_wins_over_bootstrap_candidates(self):
        normal = self.bootstrap_row("NORMAL", 20.0, 600.0, 100.0)
        too_small = self.bootstrap_row("TOO_SMALL", 9.0, 270.0, 400.0)

        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [normal, too_small],
            3_000.0,
            1_000.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )

        self.assertFalse(summary["bootstrap_execution_active"])
        self.assertEqual(normal["suggested_share_count"], 6)
        self.assertEqual(normal["funding_status"], "Fully funded")
        self.assertEqual(too_small["bootstrap_priority"], None)

    def test_bootstrap_accounting_keeps_unaffordable_normal_demand_and_replaces_only_promoted_demand(self):
        unaffordable_normal = self.bootstrap_row("NORMAL", 20.0, 1_000.0, 1_000.0)
        promoted = self.bootstrap_row("PROMOTED", 9.0, 270.0, 100.0)

        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [unaffordable_normal, promoted],
            5_000.0,
            400.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )

        self.assertTrue(summary["bootstrap_execution_active"])
        self.assertEqual(promoted["bootstrap_original_target_gap_amount"], 270.0)
        self.assertEqual(promoted["bootstrap_minimum_amount"], 300.0)
        self.assertEqual(summary["total_add_demand"], 1_300.0)
        self.assertEqual(summary["funded_add_amount"], 300.0)
        self.assertEqual(summary["unfunded_add_demand"], 1_000.0)
        self.assertAlmostEqual(
            summary["total_add_demand"],
            summary["funded_add_amount"] + summary["unfunded_add_demand"],
        )

    def test_budget_limited_normal_sizing_is_not_reclassified_as_bootstrap_demand(self):
        budget_limited_normal = self.bootstrap_row("NORMAL", 20.0, 1_000.0, 210.0)
        promoted = self.bootstrap_row("PROMOTED", 9.0, 100.0, 100.0)

        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [budget_limited_normal, promoted],
            5_000.0,
            400.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )

        self.assertTrue(summary["bootstrap_execution_active"])
        self.assertIsNone(budget_limited_normal["bootstrap_priority"])
        self.assertEqual(budget_limited_normal["desired_whole_share_amount"], 840.0)
        self.assertEqual(promoted["bootstrap_minimum_amount"], 300.0)
        self.assertEqual(summary["total_add_demand"], 1_140.0)
        self.assertEqual(summary["funded_add_amount"], 300.0)
        self.assertEqual(summary["unfunded_add_demand"], 840.0)
        self.assertAlmostEqual(
            summary["total_add_demand"],
            summary["funded_add_amount"] + summary["unfunded_add_demand"],
        )

    def test_existing_underweight_position_can_receive_only_one_bootstrap_lot(self):
        existing = self.bootstrap_row(
            "EXISTING",
            9.0,
            170.0,
            80.0,
            current_position_market_value=100.0,
            owned_share_quantity=1,
            current_position_weight=100.0 / 3_000.0 * 100.0,
        )

        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [existing],
            3_000.0,
            1_000.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )

        self.assertTrue(summary["bootstrap_execution_active"])
        self.assertEqual(existing["bootstrap_minimum_shares"], 4)
        self.assertEqual(existing["suggested_share_count"], 4)
        self.assertEqual(existing["executable_action_amount"], 320.0)
        self.assertEqual(summary["bootstrap_positions_funded"], 1)

    def test_reserve_shortfall_blocks_adds(self):
        trim = self.row("Trim", 15_550.0, 300.0, "trim", symbol="TRIM")
        add = self.row("Add", 5_000.0, 100.0, "add", symbol="ADD")
        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [trim, add],
            100_000.0,
            5_000.0,
            reserve_settings(),
            dynamic_reserve_pct=25.0,
        )
        self.assertEqual(summary["available_buy_budget"], 0.0)
        self.assertEqual(summary["reserve_shortfall"], 4_700.0)
        self.assertEqual(add["action"], "Watch")
        self.assertEqual(add["desired_action"], "Add")
        self.assertEqual(add["executable_action"], "Watch")
        self.assertEqual(add["suggested_share_count"], 0)
        self.assertEqual(add["action_amount"], 0.0)
        self.assertEqual(add["action_amount_label"], "—")
        self.assertEqual(add["action_amount_direction"], "none")
        self.assertEqual(add["funding_status"], "Unfunded / Watch")

    def test_full_attractiveness_buy_can_draw_reserve_without_funding_weak_buy(self):
        strong = self.row("Add", 4_000.0, 100.0, "add", symbol="STRONG", rating="Buy", effective_scenarios=[scenario_for_cagr(20.0)])
        weak = self.row("Add", 4_000.0, 100.0, "add", symbol="WEAK", rating="Buy", effective_scenarios=[scenario_for_cagr(8.0)])
        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [weak, strong], 125_000.0, 3_370.0,
            reserve_settings(action_min_cash_unallocated_target=0.0), dynamic_reserve_pct=4.32,
        )
        self.assertEqual(summary["target_reserve_amount"], 5_400.0)
        self.assertEqual(summary["reserve_shortfall"], 2_030.0)
        self.assertEqual(summary["qualifying_buy_count"], 1)
        self.assertEqual(summary["opportunity_release_budget"], 3_370.0)
        self.assertEqual(summary["opportunity_release_used"], 3_300.0)
        self.assertEqual(summary["protected_cash_after_release"], 0.0)
        self.assertEqual(strong["suggested_share_count"], 33)
        self.assertEqual(weak["suggested_share_count"], 0)
        self.assertEqual(summary["funded_add_amount"], 3_300.0)

    def test_release_respects_minimum_cash_floor_and_ineligible_actions(self):
        strong = self.row("Add", 3_000.0, 100.0, "add", symbol="STRONG", rating="Strong Buy", effective_scenarios=[scenario_for_cagr(20.0)])
        blocked = self.row("Watch / Extended", 2_000.0, 100.0, "none", symbol="BLOCKED", rating="Buy", effective_scenarios=[scenario_for_cagr(20.0)])
        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [blocked, strong], 100_000.0, 6_000.0, reserve_settings(), dynamic_reserve_pct=25.0,
        )
        self.assertEqual(summary["opportunity_release_budget"], 1_000.0)
        self.assertEqual(summary["protected_cash_after_release"], 5_000.0)
        self.assertEqual(strong["suggested_share_count"], 10)
        self.assertEqual(blocked["suggested_share_count"], 0)

    def test_release_preserves_baseline_budget_for_other_buys(self):
        strong = self.row("Add", 3_000.0, 100.0, "add", symbol="STRONG", rating="Buy", effective_scenarios=[scenario_for_cagr(20.0)])
        weak = self.row("Add", 3_000.0, 100.0, "add", symbol="WEAK", rating="Buy", effective_scenarios=[scenario_for_cagr(8.0)])
        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [weak, strong], 100_000.0, 6_000.0,
            reserve_settings(action_min_cash_unallocated_target=0.0), dynamic_reserve_pct=5.0,
        )
        self.assertEqual(summary["opportunity_release_budget"], 3_000.0)
        self.assertEqual(summary["available_buy_budget"], 4_000.0)
        self.assertEqual(strong["executable_action_amount"], 3_000.0)
        self.assertEqual(weak["executable_action_amount"], 1_000.0)
        self.assertEqual(summary["opportunity_release_used"], 3_000.0)

    def test_waiting_manual_trigger_is_not_released_and_reservation_is_held_back(self):
        strong = self.row("Add", 3_000.0, 100.0, "add", symbol="STRONG", rating="Buy", effective_scenarios=[scenario_for_cagr(20.0)])
        waiting = self.row(
            "Add", 2_000.0, 100.0, "add", symbol="WAITING", rating="Strong Buy",
            effective_scenarios=[scenario_for_cagr(20.0)], manual_trigger_blocked=True,
            manual_trigger_status="waiting", requested_reservation=1_000.0,
        )
        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [waiting, strong], 100_000.0, 3_000.0,
            reserve_settings(action_min_cash_unallocated_target=0.0),
            dynamic_reserve_pct=25.0, manual_execution=True,
        )
        self.assertEqual(summary["qualifying_buy_count"], 1)
        self.assertEqual(summary["reservation_holdback"], 1_000.0)
        self.assertEqual(summary["opportunity_release_budget"], 2_000.0)
        self.assertEqual(summary["protected_cash_after_release"], 1_000.0)
        self.assertEqual(strong["executable_action_amount"], 2_000.0)
        self.assertEqual(waiting["executable_action_amount"], 0.0)

    def test_verified_execution_price_can_remove_reserve_release_eligibility(self):
        scenario = scenario_for_cagr(12.0, current_price=100.0)
        add = self.row(
            "Add", 3_000.0, 200.0, "add", symbol="PRICE_CHANGED", rating="Buy",
            absolute_attractiveness=1.0, effective_scenarios=[scenario],
        )
        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [add], 100_000.0, 3_000.0,
            reserve_settings(action_min_cash_unallocated_target=0.0), dynamic_reserve_pct=25.0,
            manual_execution=True,
        )
        self.assertEqual(summary["opportunity_release_budget"], 0.0)
        self.assertEqual(add["executable_action_amount"], 0.0)

    def test_minimum_trade_amount_blocks_final_low_budget_add_without_consuming_cash(self):
        upst = self.row("Add", 1_000.0, 31.08, "add", symbol="UPST")
        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [upst],
            10_000.0,
            31.08,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )
        self.assertEqual(upst["desired_action"], "Add")
        self.assertEqual(upst["action"], "Watch")
        self.assertEqual(upst["suggested_share_count"], 0)
        self.assertEqual(upst["executable_action_amount"], 0.0)
        self.assertEqual(upst["action_amount"], 0.0)
        self.assertEqual(upst["action_amount_label"], "—")
        self.assertEqual(upst["funding_status"], "Below minimum trade amount")
        self.assertTrue(upst["minimum_trade_size_blocked"])
        self.assertTrue(upst["minimum_trade_size_blocked_by_configured_minimum"])
        self.assertEqual(summary["funded_add_amount"], 0.0)
        self.assertEqual(summary["available_buy_budget"], 31.08)
        self.assertEqual(summary["unfunded_add_demand"], upst["desired_whole_share_amount"])

    def test_minimum_trade_amount_allows_equal_and_partially_funded_adds_above_minimum(self):
        above = self.row("Add", 500.0, 100.0, "add", symbol="ABOVE")
        equal = self.row("Add", 500.0, 100.0, "add", symbol="EQUAL")
        partial = self.row("Add", 500.0, 100.0, "add", symbol="PARTIAL")
        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [above],
            10_000.0,
            1_000.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )
        self.assertEqual(above["action"], "Add")
        self.assertEqual(above["funding_status"], "Fully funded")
        self.assertEqual(summary["funded_add_amount"], 500.0)

        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [equal],
            10_000.0,
            300.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )
        self.assertEqual(equal["action"], "Add")
        self.assertEqual(equal["suggested_share_count"], 3)
        self.assertEqual(equal["funding_status"], "Partially funded")
        self.assertEqual(summary["funded_add_amount"], 300.0)
        self.assertFalse(equal["minimum_trade_size_blocked"])

        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [partial],
            10_000.0,
            400.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )
        self.assertEqual(partial["action"], "Add")
        self.assertEqual(partial["suggested_share_count"], 4)
        self.assertEqual(partial["funding_status"], "Partially funded")
        self.assertEqual(summary["funded_add_amount"], 400.0)

    def test_minimum_trade_amount_blocks_trim_but_allows_small_full_sell_exit(self):
        trim = self.row("Trim", 200.0, 100.0, "trim", symbol="TRIM", owned_share_quantity=10)
        sell = self.row("Sell", 100.0, 100.0, "sell", symbol="SELL", owned_share_quantity=1)
        summary = web_server._apply_linear_cash_constrained_execution_layer(
            [trim, sell],
            10_000.0,
            0.0,
            reserve_settings(action_min_cash_unallocated_target=0.0, action_min_executable_trade_amount=300.0),
            dynamic_reserve_pct=0.0,
        )
        self.assertEqual(trim["action"], "Hold")
        self.assertEqual(trim["suggested_share_count"], 0)
        self.assertEqual(trim["action_amount_label"], "—")
        self.assertEqual(trim["funding_status"], "Below minimum trade amount")
        self.assertEqual(sell["action"], "Sell")
        self.assertEqual(sell["suggested_share_count"], 1)
        self.assertEqual(sell["funding_status"], "Generates proceeds")
        self.assertEqual(summary["executable_sell_trim_proceeds"], 100.0)

    def test_bucket_calculation_is_unchanged_by_linear_reserve_settings(self):
        raw_targets = {"Strong Buy": 35.0, "Buy": 30.0, "Speculative Buy": 15.0, "Hold": 10.0}
        baseline = dict(web_server.ACTION_PLAN_DEFAULT_SETTINGS)
        with_reserve = reserve_settings(linear_max_reserve_pct=75.0)
        baseline_result = web_server._compress_action_plan_bucket_targets(raw_targets, baseline)
        reserve_result = web_server._compress_action_plan_bucket_targets(raw_targets, with_reserve)
        self.assertEqual(baseline_result, reserve_result)


if __name__ == "__main__":
    unittest.main()

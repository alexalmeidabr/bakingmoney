"""Step 9.1: fictional prices, disposable SQLite and no external services."""
from copy import deepcopy
import json
import math
import sqlite3
import unittest
from unittest import mock

import test_agent_scenario_submission as fixtures
import web_server as web


def crossed_medians():
    # Every author has Bear < Base < Bull. D supplies the median Bear low,
    # E the median Bear high. Together they give 109.50, above Base 101.
    bounds = [
        ((70, 130), (100, 102)),
        ((72, 128), (99, 103)),
        ((95, 105), (98, 104)),
        ((94, 106), (99, 103)),
        ((95, 125), (100, 122)),
    ]
    runs = []
    for bear, base in bounds:
        item = fixtures.run()
        for row, (low, high) in zip(item["scenarios"], (bear, base, (120, 140))):
            row.update(price_low=low, price_high=high)
        runs.append(item)
    return runs


def points(bear, base, bull):
    item = fixtures.run()
    for row, price in zip(item["scenarios"], (bear, base, bull)):
        row.update(price_low=price, price_high=price)
    return item


class FreshOrderTests(unittest.TestCase):
    def test_fresh_supervised_rejection_preserves_the_five_originals_and_journal(self):
        import test_fresh_review
        from economic_review import review_context
        from economic_review_test_support import build_review

        fresh = test_fresh_review.Fresh()
        self.addCleanup(fresh.doCleanups)
        fresh.setUp()
        payload = fresh.payload
        payload["scenario_runs"] = crossed_medians()
        for agent, item in zip(payload["review_provenance"]["scenario_agents"], payload["scenario_runs"]):
            agent["raw_response"] = json.dumps(item)
        # Build individual models only. There is no acceptable aggregate or challenge.
        bindings = review_context(payload, [], [1, 2, 3, 4, 5])
        payload["economic_review"] = build_review(payload, context=bindings)
        fresh.begin(save=True)
        fresh.research()
        fresh.freeze()
        fresh.scenarios()
        for key in ("challenge", "context"):
            payload["economic_review"].pop(key)
        before = fresh.h.get()
        archive = fresh.h.archive.get("TEST", "run")["files"]
        rows = list(fresh.conn.iterdump())
        with self.assertRaisesRegex(web.AnalysisValidationError, "Bear < Base < Bull"):
            web.submit_agent_scenarios(fresh.conn, "TEST", payload, economic_context_only=True)
        with self.assertRaisesRegex(web.AnalysisConflictError, "Supervised full reviews require new_version"):
            web.submit_agent_scenarios(fresh.conn, "TEST", dict(
                payload, mode="add_to_existing", score_methodology=web.LEGACY_SCORE_METHODOLOGY))
        self.assertEqual(fresh.h.get(), before)
        self.assertEqual(fresh.h.archive.get("TEST", "run")["files"], archive)
        self.assertEqual(list(fresh.conn.iterdump()), rows)


class ScenarioOrderTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.AgentScenarioSubmissionTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.conn = self.fixture.conn
        self.version = self.fixture.version_id

    def submit(self, runs, mode="new_version", dry=True):
        payload = self.fixture.payload(mode)
        if mode == "add_to_existing":
            payload.update(title="External", external_weight=.3)
        payload.update(scenario_runs=runs, dry_run=dry)
        return web.submit_agent_scenarios(self.conn, "TEST", payload)

    def snapshot(self):
        return list(self.conn.iterdump())

    def test_crossed_medians_rejected_before_preview_or_either_write(self):
        original = crossed_medians()
        for author in original:
            parsed = web.validate_scenario_output(author, "TEST")
            self.assertTrue(parsed["ok"])
            mids = web.compute_scenario_midpoints(parsed["parsed"]["scenarios"])
            self.assertLess(mids["Bear"], mids["Base"])
            self.assertLess(mids["Base"], mids["Bull"])
        before = self.snapshot()
        for mode in ("new_version", "add_to_existing"):
            for dry in (True, False):
                with self.subTest(mode=mode, dry=dry):
                    runs = deepcopy(original)
                    with self.assertRaisesRegex(web.AnalysisValidationError, "Bear < Base < Bull") as caught:
                        self.submit(runs, mode, dry)
                    detail = str(caught.exception)
                    for value in ("94", "125", "109.5", "101", "1, 2, 3, 4, 5"):
                        self.assertIn(value, detail)
                    self.assertEqual(original, runs)
                    self.assertFalse(self.conn.in_transaction)
                    self.assertEqual(before, self.snapshot())

    def test_v2_context_rejects_before_challenge_or_economic_receipt(self):
        payload = self.fixture.v2_payload()
        payload.pop("economic_review")
        payload["scenario_runs"] = crossed_medians()
        for agent, item in zip(payload["review_provenance"]["scenario_agents"], payload["scenario_runs"]):
            agent["raw_response"] = json.dumps(item)
        before = self.snapshot()
        for context, dry in ((True, False), (False, True), (False, False)):
            with self.subTest(context=context, dry=dry):
                with self.assertRaisesRegex(web.AnalysisValidationError, "Bear < Base < Bull"):
                    web.submit_agent_scenarios(self.conn, "TEST", dict(payload, dry_run=dry),
                                               economic_context_only=context)
                self.assertEqual(self.snapshot(), before)

    def test_screen_never_repairs_order_by_reselecting_authors(self):
        # Excluding the last tail leaves the five crossed cases. Keeping the
        # tail instead would change the estimator and conceal the problem.
        with self.assertRaisesRegex(web.AnalysisValidationError, "excluded passes.*6"):
            self.submit(crossed_medians() + [fixtures.run(1000)])
        web.save_scenario_generation_config(self.conn, {"scenario_outlier_filter_enabled": False})
        with self.assertRaisesRegex(web.AnalysisValidationError, "filter disabled"):
            self.submit(crossed_medians())

    def test_single_retained_and_all_flagged_fallback_still_require_strict_order(self):
        for runs in ([points(1, 1, 2)], [points(1, 2, 2)],
                     [points(1, 2, 3), points(10, 10, 20), points(100, 150, 200)]):
            with self.subTest(runs=runs), self.assertRaisesRegex(web.AnalysisValidationError, "Bear < Base < Bull"):
                self.submit(runs)
        with self.assertRaisesRegex(web.AnalysisValidationError, "all flagged"):
            self.submit([points(1, 1, 2), points(2, 2, 4), points(100, 100, 200), points(200, 200, 400)])
        with self.assertLogs(web.logger, level="INFO") as logs:
            good = self.submit([fixtures.run(i) for i in (0, 1, 1000, 1001)])
        self.assertIn("flagged all 4 valid passes. Retaining all.", "\n".join(logs.output))
        self.assertEqual(good["retained_run_count"], 4)
        self.assertEqual(good["outlier_pass_indices"], [])

    def test_finite_endpoints_can_overflow_the_bull_midpoint(self):
        for mode in ("new_version", "add_to_existing"):
            for others in ([], [points(1, 2, 3)] * 2):
                with self.subTest(mode=mode, others=len(others)), self.assertRaisesRegex(
                        web.AnalysisValidationError, "Pass 1 before screening.*Bull.*midpoint inf"):
                    self.submit([points(1, 2, 1e308), *others], mode)

    def test_historical_base_with_a_newer_version_gets_the_same_validation(self):
        saved = self.submit([fixtures.run()], dry=False)
        self.assertNotEqual(saved["version_id"], self.version)
        before = self.snapshot()
        for mode in ("new_version", "add_to_existing"):
            for dry in (True, False):
                with self.subTest(mode=mode, dry=dry), self.assertRaisesRegex(
                        web.AnalysisValidationError, "Bear < Base < Bull"):
                    self.submit(crossed_medians(), mode, dry)
        self.assertEqual(before, self.snapshot())

    def test_insert_rechecks_endpoints_even_when_cached_midpoints_look_ordered(self):
        root = self.conn.execute("SELECT id FROM analysis_roots WHERE symbol='TEST'").fetchone()[0]
        rows = web.validate_scenario_output(fixtures.run(), "TEST")["parsed"]["scenarios"]
        rows[1].update(price_low=70, price_high=70)
        before = self.snapshot()
        with self.assertRaisesRegex(web.AnalysisValidationError, "Analysis version.*Bear < Base < Bull"):
            web._insert_analysis_version(
                self.conn, root, "TEST", "Test Co", 25, "Model", "Summary", "Assumptions",
                rows, web.normalize_key_variables_for_payload(fixtures.variables()), "{}", "test")
        self.assertEqual(before, self.snapshot())

    def test_committed_submission_is_rediscovered_without_publishing_a_new_result(self):
        payload = dict(self.fixture.payload(), scenario_runs=crossed_medians(), dry_run=False)
        # Simulate the old writer in the disposable database, then restore the guard.
        with mock.patch.object(web, "_require_scenario_order", return_value=None):
            old = web.submit_agent_scenarios(self.conn, "TEST", payload)
        before = self.snapshot()
        replay = web.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertTrue(replay["already_saved"])
        self.assertEqual(replay["version_id"], old["version_id"])
        with self.assertRaisesRegex(web.AnalysisValidationError, "Bear < Base < Bull"):
            web.submit_agent_scenarios(self.conn, "TEST", dict(payload, dry_run=True))
        with self.assertRaisesRegex(web.AnalysisValidationError, "Bear < Base < Bull"):
            self.submit(crossed_medians(), dry=False)
        self.assertEqual(before, self.snapshot())

    def test_even_number_of_high_endpoints_can_overflow_during_aggregation(self):
        pair = [points(1, 2, 3), points(1, 2, 3)]
        for item in pair:
            item["scenarios"][-1]["price_high"] = 1e308
        with self.assertRaisesRegex(web.AnalysisValidationError, "fewer than three valid passes.*Bull.*inf"):
            self.submit(pair)

    def test_valid_external_preview_stays_separate_from_the_effective_blend(self):
        runs = [fixtures.run(10)]
        preview = self.submit(runs, "add_to_existing")
        self.assertNotIn("final_scenario_overlay", preview)
        saved = self.submit(runs, "add_to_existing", dry=False)
        for key in ("submission_hash", "assumptions", "scenarios", "scenario_set_expected_price"):
            self.assertEqual(preview[key], saved[key])
        effective, source = web.get_effective_analysis_scenarios(self.conn, self.version)
        self.assertEqual(source, "final_scenario_overlay")
        self.assertEqual([r["price_mid"] for r in preview["scenarios"]], [25, 45, 80])
        self.assertEqual([r["price_mid"] for r in effective], [18, 38, 73])
        self.assertNotEqual(saved["scenario_set_expected_price"], saved["final_scenario_overlay"]["expected_price"])

    def test_original_filter_thresholds_and_median_method_are_unchanged(self):
        for tail, ids in ((points(50, 140, 200), []), (points(50, 140.01, 200), [3]),
                          (points(65, 130, 260), []), (points(65, 130, 260.01), [3])):
            with self.subTest(tail=tail):
                result = self.submit([points(50, 100, 200), points(50, 100, 200), tail])
                self.assertEqual(result["outlier_pass_indices"], ids)
                self.assertEqual([s["price_mid"] for s in result["scenarios"]], [50, 100, 200])
        # Moving only the Base endpoints up keeps the independent Bear
        # medians intact and ordered, even though Bear and Base overlap.
        valid = crossed_medians()
        for item in valid:
            for field in ("price_low", "price_high"):
                item["scenarios"][1][field] += 10
        result = self.submit(valid)
        self.assertEqual([r["price_mid"] for r in result["scenarios"]], [109.5, 111, 130])

    def test_shared_multi_pass_calculation_rejects_without_an_extra_call(self):
        with mock.patch.object(web, "request_ai_step_with_telemetry",
                               side_effect=[(r, {}) for r in crossed_medians()]) as request:
            with self.assertRaisesRegex(web.AnalysisValidationError, "Bear < Base < Bull"):
                web.generate_scenarios_multi_pass("TEST", [], "synthetic", 5, True, 25)
            self.assertEqual(request.call_count, 5)

    def test_manual_create_and_edit_reject_crossings_without_staling_the_overlay(self):
        saved = self.submit([fixtures.run()], "add_to_existing", dry=False)
        external_id = saved["external_scenario"]["id"]
        before = self.snapshot()
        for item in (points(11, 10, 15), points(10, 11, 11), points(1, 2, 1e308)):
            payload = dict(item, title="Manual", external_weight=.2)
            with self.subTest(item=item):
                with self.assertRaises(ValueError):
                    web.create_external_scenario(self.conn, self.version, payload)
                with self.assertRaises(ValueError):
                    web.update_external_scenario(self.conn, self.version, external_id, payload)
                self.assertEqual(self.snapshot(), before)

    def test_old_crossed_contribution_cannot_hide_in_an_ordered_blend(self):
        saved = self.submit([fixtures.run()], "add_to_existing", dry=False)
        external = saved["external_scenario"]
        # Simulate previously stored endpoints with an apparently valid cached midpoint.
        external["scenarios"][0].update(price_low=36, price_high=36)
        self.conn.execute("UPDATE analysis_external_scenarios SET scenarios_json=? WHERE id=?",
                          (json.dumps(external["scenarios"]), external["id"]))
        self.conn.commit()
        before = self.snapshot()
        with self.assertRaisesRegex(web.AnalysisValidationError, "Bear < Base < Bull"):
            web.recalculate_final_scenario_overlay(self.conn, self.version)
        for dry in (True, False):
            with self.assertRaisesRegex(web.AnalysisValidationError, "Bear < Base < Bull"):
                self.submit([fixtures.run(1)], "add_to_existing", dry=dry)
        self.assertEqual(before, self.snapshot())

    def test_malformed_stored_ranges_cannot_enter_new_blends(self):
        external = self.submit([fixtures.run()], "add_to_existing", dry=False)["external_scenario"]
        rows = external["scenarios"]
        for change in ({"price_low": 30, "price_high": 1}, {"price_high": None},
                       {"price_low": True}, {"price_low": -1}, {"scenario_name": []}, {}):
            bad = deepcopy(rows)
            if change:
                bad[0].update(change)
            else:
                del bad[0]["price_low"]
            self.conn.execute("UPDATE analysis_external_scenarios SET scenarios_json=? WHERE id=?",
                              (json.dumps(bad), external["id"]))
            self.conn.commit()
            before = self.snapshot()
            with self.subTest(change=change):
                with self.assertRaisesRegex(web.AnalysisValidationError, "External scenario set"):
                    web.recalculate_final_scenario_overlay(self.conn, self.version)
                for dry in (True, False):
                    with self.assertRaisesRegex(web.AnalysisValidationError, "External scenario set"):
                        self.submit([fixtures.run(1)], "add_to_existing", dry=dry)
                self.assertFalse(self.conn.in_transaction)
                self.assertEqual(self.snapshot(), before)

    def test_exact_external_retry_reads_a_preexisting_set_without_reblending(self):
        runs = crossed_medians()
        with mock.patch.object(web, "_require_scenario_order", return_value=None):
            saved = self.submit(runs, "add_to_existing", dry=False)
        before = self.snapshot()
        retry = self.submit(runs, "add_to_existing", dry=False)
        self.assertTrue(retry["already_saved"])
        self.assertEqual(retry["external_scenario"]["id"], saved["external_scenario"]["id"])
        self.assertEqual(retry["final_scenario_overlay"], saved["final_scenario_overlay"])
        with self.assertRaisesRegex(web.AnalysisValidationError, "Bear < Base < Bull"):
            web.recalculate_final_scenario_overlay(self.conn, self.version)
        self.assertEqual(self.snapshot(), before)

    def test_invalid_manual_numbers_and_non_numeric_pass_prices_are_validation_errors(self):
        before = self.snapshot()
        for weight, bear in ((True, 1), (10**400, 1), (.3, True)):
            with self.subTest(weight=weight, bear=bear), self.assertRaises(ValueError):
                web.create_external_scenario(self.conn, self.version,
                                             dict(points(bear, 2, 3), title="Test", external_weight=weight))
        with self.assertRaises(web.AnalysisValidationError):
            self.submit([points(True, 2, 3)], dry=False)
        self.assertEqual(self.snapshot(), before)

    def test_bad_stored_weights_and_probabilities_cannot_hide_in_a_blend(self):
        external = self.submit([fixtures.run()], "add_to_existing", dry=False)["external_scenario"]
        rows = external["scenarios"]
        invalid = [(-.1, rows), (.3, [None]), (.3, [dict(s, probability=0) for s in rows]),
                   (.3, [dict(s, probability=.2) for s in rows])]
        for value in (None, True, -.01, 1.01, math.inf, 10**400):
            invalid.append((.3, [dict(rows[0], probability=value), *rows[1:]]))
        for index, (weight, scenarios) in enumerate(invalid):
            self.conn.execute("UPDATE analysis_external_scenarios SET external_weight=?, scenarios_json=? "
                              "WHERE id=?", (weight, json.dumps(scenarios), external["id"]))
            self.conn.commit()
            before = self.snapshot()
            with self.subTest(case=index):
                with self.assertRaises(ValueError):
                    web.recalculate_final_scenario_overlay(self.conn, self.version)
                for dry in (True, False):
                    with self.assertRaises(ValueError):
                        self.submit([fixtures.run(1)], "add_to_existing", dry=dry)
                self.assertFalse(self.conn.in_transaction)
                self.assertEqual(self.snapshot(), before)

    def test_bad_saved_probability_does_not_hide_the_version_or_allow_recalculation(self):
        external = self.submit([fixtures.run()], "add_to_existing", dry=False)["external_scenario"]
        rows = external["scenarios"]
        rows[0]["probability"] = None
        self.conn.execute("UPDATE analysis_external_scenarios SET scenarios_json=? WHERE id=?",
                          (json.dumps(rows), external["id"]))
        self.conn.commit()
        before = self.snapshot()
        detail = web.get_analysis_detail(self.conn, "TEST", version_id=self.version)
        self.assertEqual(detail["version"]["id"], self.version)
        item = detail["external_scenarios"][0]
        self.assertEqual(item["scenarios"], rows)
        self.assertIn("validation_error", item)
        self.assertIsNone(item["scenario_json"])
        with self.assertRaisesRegex(web.AnalysisConflictError, "Submission already saved"):
            self.submit([fixtures.run()], "add_to_existing", dry=False)
        with self.assertRaises(ValueError):
            web.recalculate_final_scenario_overlay(self.conn, self.version)
        self.assertEqual(self.snapshot(), before)

    def test_standalone_recalculation_cannot_publish_across_a_manual_edit(self):
        item = self.submit([fixtures.run()], "add_to_existing", dry=False)["external_scenario"]
        other = web.get_db_connection()
        self.addCleanup(other.close)
        other.execute("PRAGMA busy_timeout=1")
        edit = dict(fixtures.run(100), title="Updated", external_weight=.3)
        blend = web._blend_scenario_overlay

        def try_edit(*args):
            result = blend(*args)
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                web.update_external_scenario(other, self.version, item["id"], edit)
            other.rollback()
            return result

        with mock.patch.object(web, "_blend_scenario_overlay", side_effect=try_edit) as checked:
            result = web.recalculate_final_scenario_overlay(self.conn, self.version)
        checked.assert_called_once()
        self.assertFalse(self.conn.in_transaction)
        self.assertEqual(result["scenarios"][0]["price_mid"], 15)
        web.update_external_scenario(other, self.version, item["id"], edit)
        self.assertTrue(web.get_final_scenario_overlay(self.conn, self.version)["is_stale"])
        updated = web.recalculate_final_scenario_overlay(self.conn, self.version)
        self.assertEqual(updated["scenarios"][0]["price_mid"], 45)

    def test_invalid_recalculation_respects_the_callers_transaction(self):
        before = self.snapshot()
        self.conn.execute("BEGIN IMMEDIATE")
        self.conn.execute("UPDATE analysis_versions SET company_name='Pending change'")
        with self.assertRaisesRegex(ValueError, "at least one external"):
            web.recalculate_final_scenario_overlay(self.conn, self.version, commit=False)
        self.assertTrue(self.conn.in_transaction)
        self.assertEqual(self.conn.execute("SELECT company_name FROM analysis_versions").fetchone()[0],
                         "Pending change")
        self.conn.rollback()
        self.assertEqual(before, self.snapshot())

    def set_adjacent_midpoints(self):
        near = math.nextafter(1., math.inf)
        for name, price in (("Bear", 1.), ("Base", near), ("Bull", 2.)):
            self.conn.execute("UPDATE analysis_version_scenarios SET price_low=?,price_mid=?,price_high=? "
                              "WHERE analysis_version_id=? AND scenario_name=?",
                              (price, price, price, self.version, name))
        self.conn.commit()
        return points(1., near, 2.)

    def test_preview_uses_the_same_contribution_order_as_the_saved_blend(self):
        # If the clock moves back, the new set sorts before an existing one.
        # For adjacent prices, reversing the additions can change a tie.
        run = self.set_adjacent_midpoints()
        with mock.patch.object(web, "utc_now_iso", return_value="2027-01-02T12:00:00+00:00"):
            item = web.create_external_scenario(self.conn, self.version,
                                                dict(run, title="Existing", external_weight=.11))
        with mock.patch.object(web, "utc_now_iso", return_value="2027-01-02T11:00:00+00:00"):
            payload = dict(self.fixture.payload("add_to_existing"), title="Proposed",
                           scenario_runs=[run], external_weight=.29)
            before = self.snapshot()
            for dry in (True, False):
                with self.subTest(dry=dry), self.assertRaisesRegex(web.AnalysisValidationError,
                                                                   "Final scenario overlay"):
                    web.submit_agent_scenarios(self.conn, "TEST", dict(payload, dry_run=dry))
                self.assertEqual(self.snapshot(), before)
            web.update_external_scenario(self.conn, self.version, item["id"],
                                         dict(run, title="Existing", external_weight=.29))
            payload["external_weight"] = .11
            preview = web.submit_agent_scenarios(self.conn, "TEST", dict(payload, dry_run=True))
            saved = web.submit_agent_scenarios(self.conn, "TEST", dict(payload, dry_run=False))
            self.assertEqual(preview["scenarios"], saved["scenarios"])

    def test_blending_can_round_two_strictly_ordered_inputs_to_a_tie(self):
        # With 70/30 weights, the next float above 1 rounds back to 1 after blending.
        run = self.set_adjacent_midpoints()
        before = self.snapshot()
        for dry in (True, False):
            with self.subTest(dry=dry), self.assertRaisesRegex(web.AnalysisValidationError, "Bear < Base < Bull"):
                self.submit([run], "add_to_existing", dry=dry)
            self.assertFalse(self.conn.in_transaction)
            self.assertEqual(before, self.snapshot())

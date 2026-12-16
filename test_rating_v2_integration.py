import json
import os
import tempfile
import unittest
from unittest import mock

import web_server as app
from test_rating_model_v2 import inputs


class RatingV2IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patcher = mock.patch.object(app, 'DB_PATH', os.path.join(self.temp.name, 'test.db'))
        patcher.start()
        self.addCleanup(patcher.stop)
        app.init_db()
        self.conn = app.get_db_connection()
        self.addCleanup(self.conn.close)
        now = app.utc_now_iso()
        self.root = self.conn.execute('INSERT INTO analysis_roots (symbol, created_at, updated_at) VALUES (?, ?, ?)', ('TEST', now, now)).lastrowid
        self.legacy = self.insert(app.LEGACY_SCORE_METHODOLOGY)
        self.latest = self.insert(app.FIVE_YEAR_OUTCOME_V2)
        self.conn.commit()

    def insert(self, methodology):
        variables = [
            {'variable': 'Distinct above Base operating outcome', 'type': 'Bullish', 'driver_category': 'Core Driver', 'confidence': 8, 'importance': 10},
            {'variable': 'Distinct below Base operating outcome', 'type': 'Bearish', 'driver_category': 'Core Driver', 'confidence': 5.5, 'importance': 10},
        ]
        return app._insert_analysis_version(self.conn, self.root, 'TEST', 'Test Company', 100, 'Model', 'Summary', 'Assumptions',
                                           inputs()['scenarios'], app.normalize_key_variables_for_payload(variables), '{}', 'test',
                                           score_methodology=methodology)

    def version(self):
        return app.get_analysis_detail(self.conn, 'TEST')['version']

    def test_list_and_detail_use_v2_and_preserve_null_legacy_scores(self):
        listed = app.list_analysis_symbols(self.conn)[0]
        detail = self.version()
        self.assertEqual(listed['rating'], 'Strong Buy')
        self.assertEqual(detail['rating'], 'Strong Buy')
        self.assertEqual(listed['rating_details'], detail['rating_details'])
        self.assertIsNone(listed['core_confidence_diff'])
        self.assertIsNone(detail['core_bullish_confidence'])
        self.assertIsNone(detail['support_preview']['net_support']['Potential Driver'])
        self.assertEqual(detail['rating_details']['inputs']['current_price'], 100)
        self.assertEqual(detail['effective_scenario_source'], 'internal_scenarios')

    def test_settings_change_only_v2_ratings_not_allocation_or_legacy(self):
        before_settings = app.get_general_configuration(self.conn)
        self.assertIn('rating_settings_v2', before_settings)
        before_decision = app.list_analysis_symbols(self.conn, decision_only=True)
        before_plan = app.build_action_plan(self.conn)
        before_legacy = app.get_analysis_detail(self.conn, 'TEST', self.legacy)['version']
        app.save_general_configuration(self.conn, {'rating_settings_v2': {'strong_buy_min_expected_cagr': 30, 'buy_min_expected_cagr': 25, 'speculative_buy_min_expected_cagr': 30}})
        self.assertEqual(self.version()['rating'], 'Hold')
        self.assertEqual(app.list_analysis_symbols(self.conn, decision_only=True), before_decision)
        self.assertEqual(app.build_action_plan(self.conn), before_plan)
        self.assertEqual(app.get_analysis_detail(self.conn, 'TEST', self.legacy)['version'], before_legacy)
        settings = app.get_general_configuration(self.conn)
        self.assertEqual(settings['rating_settings'], before_settings['rating_settings'])
        self.assertEqual(settings['action_plan_settings'], before_settings['action_plan_settings'])
        self.assertEqual(settings['rating_settings_v2']['buy_min_expected_cagr'], 25)

    def test_invalid_v2_settings_do_not_write_any_part_of_request(self):
        before = list(self.conn.execute('SELECT key, value FROM app_settings ORDER BY key'))
        with self.assertRaises(ValueError):
            app.save_general_configuration(self.conn, {'ib_price_wait_seconds': 11, 'rating_settings_v2': {'buy_max_bear_loss': 101}})
        self.conn.commit()
        self.assertEqual(list(self.conn.execute('SELECT key, value FROM app_settings ORDER BY key')), before)

    def test_valid_overlay_drives_expected_return_and_risk_together(self):
        scenario_set = inputs(expected=130, base=130, bear=30)['scenarios']
        now = app.utc_now_iso()
        self.conn.execute('''INSERT INTO analysis_final_scenario_overlays
            (analysis_version_id, bakingmoney_weight, external_total_weight, final_scenarios_json,
             expected_price, expected_cagr, upside, recalculated_at, is_stale, created_at, updated_at)
            VALUES (?, 1, 0, ?, 130, 5.4, 30, ?, 0, ?, ?)''', (self.latest, json.dumps(scenario_set), now, now, now))
        self.conn.commit()
        self.assertEqual(self.version()['rating'], 'Hold')
        self.assertEqual(self.version()['rating_details']['inputs']['effective_expected_price'], 130)
        self.assertEqual(self.version()['rating_details']['inputs']['bear_return_pct'], -70)
        self.assertEqual(self.version()['effective_scenario_source'], 'final_scenario_overlay')
        self.assertEqual(app.list_analysis_symbols(self.conn)[0]['rating_details'], self.version()['rating_details'])
        self.conn.execute('UPDATE analysis_final_scenario_overlays SET is_stale = 1')
        self.conn.commit()
        self.assertEqual(self.version()['rating'], 'Pending data')
        self.assertEqual(app.list_analysis_symbols(self.conn)[0]['rating'], 'Pending data')

    def test_new_v2_only_company_is_not_added_to_allocation(self):
        self.conn.execute('DELETE FROM analysis_versions WHERE id = ?', (self.legacy,))
        self.conn.commit()
        self.assertEqual(app.list_analysis_symbols(self.conn)[0]['rating'], 'Strong Buy')
        self.assertEqual(app.list_analysis_symbols(self.conn, decision_only=True), [])

    def test_invalid_saved_score_is_pending_data_at_both_read_boundaries(self):
        self.conn.execute('UPDATE analysis_version_key_variables SET confidence = 0 WHERE analysis_version_id = ?', (self.latest,))
        self.conn.commit()
        listed = app.list_analysis_symbols(self.conn)[0]
        detail = self.version()
        self.assertEqual(listed['rating'], 'Pending data')
        self.assertEqual(detail['rating'], 'Pending data')
        self.assertTrue(detail['rating_details']['missing_data'])
        self.assertTrue(any('confidence' in error.lower() for error in detail['rating_details']['missing_data']))
        # A display fallback must not weaken strict Work submission validation.
        with self.assertRaises(ValueError):
            app._version_support_preview([{'variable_type': 'Bullish', 'driver_category': 'Core Driver', 'confidence': 0, 'importance': 5}])

    def test_malformed_overlay_json_preserves_pending_data_in_detail(self):
        now = app.utc_now_iso()
        self.conn.execute('''INSERT INTO analysis_final_scenario_overlays
            (analysis_version_id, bakingmoney_weight, external_total_weight, final_scenarios_json,
             expected_price, expected_cagr, upside, recalculated_at, is_stale, created_at, updated_at)
            VALUES (?, 1, 0, ?, 130, 5.4, 30, ?, 0, ?, ?)''', (self.latest, '{bad', now, now, now))
        self.conn.commit()
        listed = app.list_analysis_symbols(self.conn)[0]
        detail = app.get_analysis_detail(self.conn, 'TEST')
        self.assertEqual(listed['rating'], 'Pending data')
        self.assertEqual(detail['version']['rating'], 'Pending data')
        self.assertTrue(detail['final_scenario_overlay']['validation_error'])
        self.assertEqual(detail['final_scenario_overlay']['scenarios'], [])


if __name__ == '__main__':
    unittest.main()

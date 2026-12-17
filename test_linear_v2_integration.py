import json
import os
import tempfile
import unittest
from copy import deepcopy
from unittest import mock

import web_server as app
from test_linear_model_v2 import candidate
from test_rating_model_v2 import inputs


class LinearV2IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patcher = mock.patch.object(app, 'DB_PATH', os.path.join(self.temp.name, 'test.db'))
        patcher.start()
        self.addCleanup(patcher.stop)
        app.init_db()
        self.conn = app.get_db_connection()
        self.addCleanup(self.conn.close)

    def create_version(self, symbol='TEST', method=app.FIVE_YEAR_OUTCOME_V2):
        now = app.utc_now_iso()
        root = self.conn.execute('INSERT OR IGNORE INTO analysis_roots (symbol, created_at, updated_at) VALUES (?, ?, ?)', (symbol, now, now))
        root_id = self.conn.execute('SELECT id FROM analysis_roots WHERE symbol = ?', (symbol,)).fetchone()[0]
        variables = [dict(variable='Above Base outcome', type='Bullish', driver_category='Core Driver', confidence=8, importance=10),
                     dict(variable='Below Base outcome', type='Bearish', driver_category='Core Driver', confidence=5.5, importance=10)]
        version = app._insert_analysis_version(self.conn, root_id, symbol, symbol, 100, 'Model', 'Summary', 'Assumptions',
                  inputs()['scenarios'], app.normalize_key_variables_for_payload(variables), '{}', 'test', score_methodology=method)
        self.conn.commit()
        return version

    def settings(self):
        s = dict(app.ACTION_PLAN_DEFAULT_SETTINGS)
        s['linear_settings_v2'] = app.get_general_configuration(self.conn).get('linear_settings_v2', {})
        s['action_min_executable_trade_amount'] = 0
        return s

    def test_shared_frontier_setting_retained_and_used_in_v2(self):
        app.save_general_configuration(self.conn, {'action_plan_settings': {'linear_frontier_optionality_max_boost_pct': 15}})
        app.init_db()
        settings = self.settings()
        settings.update(app.get_general_configuration(self.conn)['action_plan_settings'])
        data = candidate(frontier_optionality_score=2.5)
        row = app.compute_linear_action_plan([data], 100_000, 100_000, settings)['rows'][0]
        baseline = app.evaluate_linear_v2(candidate())['score']
        self.assertEqual(settings['linear_frontier_optionality_max_boost_pct'], 15)
        self.assertEqual(app.ACTION_PLAN_DEFAULT_SETTINGS['linear_frontier_optionality_max_boost_pct'], 10)
        self.assertAlmostEqual(row['linear_allocation_score'], baseline * 1.075)
        self.assertAlmostEqual(row['linear_allocation_weight'], baseline * 1.075 - .30)
        self.assertLessEqual(row['target_weight_mid'], row['linear_effective_cap'])
        detail = row['linear_score_breakdown']
        self.assertEqual(detail['frontier_optionality_score'], 2.5)
        self.assertEqual(detail['frontier_max_boost_pct'], 15)
        self.assertAlmostEqual(detail['linear_score_before_frontier_boost'], baseline)
        self.assertEqual(detail['linear_score'], row['linear_allocation_score'])

    def test_saved_frontier_action_plan_and_simulator_parity(self):
        from test_multi_account_action_plan import MultiAccountActionPlanIsolationTests
        self.create_version()
        fixture = MultiAccountActionPlanIsolationTests()
        fixture.save_state(self.conn, 'A', positions=[], portfolio_value=100000, actual_cash=100000)
        app.save_frontier_optionality(self.conn, 'TEST', 5)
        app.save_general_configuration(self.conn, {'action_plan_settings': {'linear_frontier_optionality_max_boost_pct': 15}})
        simulation = app.create_action_plan_simulation(self.conn, 'A', {'name': 'Frontier parity'})
        plan = app.build_action_plan(self.conn, account_id='A', include_manual_execution=True)
        simulated = app.build_simulation_action_plan(self.conn, 'A', simulation['id'])
        self.assertEqual(plan['linear_action_plan'], simulated['linear_action_plan'])
        for row in (plan['linear_action_plan'][0], simulated['manual_execution']['linear_action_plan'][0]):
            self.assertTrue(row['frontier_optionality_applied'])
            self.assertAlmostEqual(row['frontier_optionality_boost_factor'], 1.15)
            self.assertAlmostEqual(row['linear_allocation_score'], min(1, row['linear_score_before_frontier_boost'] * 1.15))

    def test_nbis_frontier_applies_with_all_three_allocation_blocks(self):
        item = candidate(current_price=88.78, expected_price=163.11173953274573,
                         owned_share_quantity=1, current_position_weight=.1,
                         current_position_market_value=88.78, frontier_optionality_score=5)
        item['effective_scenarios'] = [
            {'scenario_name': 'Bear', 'price_low': 6.580377630308976, 'price_high': 15.506261111521496, 'probability': .3125},
            {'scenario_name': 'Base', 'price_low': 64.3202368938898, 'price_high': 112.97395804783774, 'probability': .4875},
            {'scenario_name': 'Bull', 'price_low': 502.6379325027625, 'price_high': 661.8144896201236, 'probability': .2}]
        preview = item['support_preview']
        for category, bull, bear in [('Core Driver', .772, 8.201), ('Potential Driver', .734, 1.157)]:
            for sign, value in [('Bullish', bull), ('Bearish', bear)]:
                preview['groups'][category+' '+sign] = {'count': 1, 'support_points': value}
            preview['net_support'][category] = bull - bear
        settings = self.settings()
        settings['linear_frontier_optionality_max_boost_pct'] = 15
        result = app.compute_linear_action_plan([item], 100000, 100000, settings, manual_triggers={})
        for row in (result['rows'][0], result['manual_execution']['rows'][0]):
            detail = row['allocation_details']
            failed = {g['name'] for g in detail['gates'] if not g['passed']}
            self.assertEqual(failed, {'Base return', 'Bear midpoint loss limit', 'Score above threshold'})
            self.assertTrue(row['frontier_optionality_applied'])
            self.assertAlmostEqual(row['frontier_optionality_boost_factor'], 1.15)
            self.assertAlmostEqual(row['linear_score_before_frontier_boost'], .13940261077990188)
            self.assertAlmostEqual(row['linear_allocation_score'], .16031300239688714)
            self.assertEqual(row['linear_allocation_weight'], 0)
            self.assertEqual(row['target_weight_mid'], 0)
            self.assertFalse(detail['eligible'])

    def test_configuration_separate_namespace_and_validation_before_writes(self):
        before = app.get_general_configuration(self.conn)
        self.assertIn('linear_settings_v2', before)
        app.save_general_configuration(self.conn, {'linear_settings_v2': {'max_single_stock_pct': 8}})
        after = app.get_general_configuration(self.conn)
        self.assertEqual(after['linear_settings_v2']['max_single_stock_pct'], 8)
        self.assertEqual(after['action_plan_settings'], before['action_plan_settings'])
        self.assertEqual(after['rating_settings_v2'], before['rating_settings_v2'])
        rows = list(self.conn.execute('SELECT key,value FROM app_settings ORDER BY key'))
        with self.assertRaises(ValueError):
            app.save_general_configuration(self.conn, {'ib_price_wait_seconds': 25, 'linear_settings_v2': {'potential_full': 0}})
        self.assertEqual(list(self.conn.execute('SELECT key,value FROM app_settings ORDER BY key')), rows)

    def test_latest_v2_decision_and_ratings_are_used_and_no_research_is_modified(self):
        self.create_version(method=app.LEGACY_SCORE_METHODOLOGY)
        latest = self.create_version()
        original = self.conn.execute('SELECT * FROM analysis_versions ORDER BY id').fetchall()
        payload = app.build_action_plan(self.conn, include_manual_execution=True)
        self.assertEqual(payload['summary']['decision_basis'], 'latest_analysis_linear_v2')
        row = payload['linear_action_plan'][0]
        self.assertEqual(row['analysis_version_id'], latest)
        self.assertEqual(row['linear_model_version'], 'linear_v2_2026_12_16')
        self.assertGreater(row['linear_allocation_score'], .3)
        self.assertEqual(payload['summary']['pending_allocation_calibration_symbols'], [])
        self.assertEqual(self.conn.execute('SELECT * FROM analysis_versions ORDER BY id').fetchall(), original)
        self.assertEqual(payload['manual_execution']['linear_action_plan'][0]['target_weight_mid'], row['target_weight_mid'])

    def test_derived_rating_and_score_use_resolved_quote_not_old_analysis_price(self):
        self.create_version()
        price = app.resolve_action_plan_price(None, {'current_price': 200}, [], None)
        price['price'] = 200
        with mock.patch.object(app, 'resolve_action_plan_price', return_value=price):
            payload = app.build_action_plan(self.conn)
        rows = payload['linear_action_plan']
        self.assertTrue(not rows or all(r['rating'] != 'Strong Buy' for r in rows))

    def test_pending_owned_data_cannot_sell_or_fund_other_buys(self):
        item = candidate(owned_share_quantity=10, current_position_weight=5, current_position_market_value=5000, support_preview={})
        result = app.compute_linear_action_plan([item], 100000, 5000, self.settings(), manual_triggers={})
        row = result['rows'][0]
        self.assertEqual(row['allocation_status'], 'pending_data')
        self.assertEqual(row['action'], 'Watch / Pending Allocation')
        self.assertIsNone(row['target_weight_mid'])
        self.assertEqual(row['executable_action_amount'], 0)
        self.assertFalse(any('target is zero' in step['text'].lower() for step in row['decision_path']))
        self.assertEqual(result['summary']['executable_sell_trim_proceeds'], 0)
        self.assertEqual(result['summary']['protected_pending_exposure_pct'], 5)
        self.assertEqual(result['manual_execution']['rows'][0]['executable_action_amount'], 0)

    def test_unknown_owned_pending_exposure_blocks_all_executions(self):
        invalid = candidate('BAD', owned_share_quantity=10, current_position_weight=None,
                            current_position_market_value=None, support_preview={})
        result = app.compute_linear_action_plan([invalid, candidate('GOOD')], 100000, 50000, self.settings())
        self.assertTrue(result['summary']['allocation_account_blocked'])
        self.assertTrue(all(r['executable_action_amount'] == 0 for r in result['rows']))

    def test_reserve_scales_underfilled_capped_pool_and_reports_total_cash_separately(self):
        item = candidate()
        result = app.compute_linear_action_plan([item], 100000, 100000, self.settings())
        row = result['rows'][0]
        self.assertLess(row['target_weight_mid'], row['pre_reserve_target_mid'])
        self.assertAlmostEqual(row['target_weight_mid'], row['pre_reserve_target_mid'] * row['reserve_scale_factor'])
        self.assertGreater(result['summary']['total_unallocated_target_pct'], result['summary']['dynamic_reserve_pct'])

    def test_sell_zero_target_and_owned_hold_buy_guardrail(self):
        item = candidate(owned_share_quantity=10, current_position_weight=.1, current_position_market_value=100)
        item['current_price'] = 220 / 1.09**5
        result = app.compute_linear_action_plan([item], 100000, 100000, self.settings())
        row = result['rows'][0]
        self.assertEqual(row['rating'], 'Hold')
        self.assertGreater(row['target_weight_mid'], 0)
        self.assertEqual(row['action'], 'Watch / Rating Guardrail')
        self.assertEqual(row['executable_action_amount'], 0)

    def test_simulator_zero_cash_matches_plan_and_additional_cash_changes_nav_once(self):
        self.create_version()
        plan = app.build_action_plan(self.conn, include_manual_execution=True)
        zero = app.build_action_plan(self.conn, include_manual_execution=True, additional_cash_usd=0, manual_trigger_preferences={})
        self.assertEqual(plan['linear_action_plan'], zero['linear_action_plan'])
        extra = app.build_action_plan(self.conn, additional_cash_usd=20000)
        self.assertEqual(extra['summary']['portfolio_value_used']-plan['summary']['portfolio_value_used'], 20000)
        self.assertEqual(extra['summary']['actual_cash']-plan['summary']['actual_cash'], 20000)

    def test_owned_symbol_without_analysis_reserves_exposure_and_cannot_exit(self):
        from test_multi_account_action_plan import MultiAccountActionPlanIsolationTests, position
        self.create_version()
        fixture = MultiAccountActionPlanIsolationTests()
        fixture.save_state(self.conn, 'A', positions=[position('UNREVIEWED', 10, 1000)], portfolio_value=10000, actual_cash=9000)
        plan = app.build_action_plan(self.conn, account_id='A')
        row = next((r for r in plan['linear_action_plan'] if r['symbol']=='UNREVIEWED'), None)
        self.assertIsNotNone(row, 'Owned unreviewed exposure must be visible to allocation')
        self.assertEqual(row['action'], 'Watch / Pending Allocation')
        self.assertIsNone(row['target_weight_mid'])
        self.assertAlmostEqual(plan['summary']['linear_summary']['protected_pending_exposure_pct'], 10)

    def test_minimum_lot_does_not_override_a_v2_target(self):
        result = app.compute_linear_action_plan([candidate()], 1000, 1000, self.settings())
        row = result['rows'][0]
        self.assertLess(row['target_weight_mid']*10, 100)
        self.assertEqual(row['executable_action_amount'], 0)
        self.assertFalse(row['bootstrap_execution_applied'])

    def test_details_use_allocation_version_evidence_even_if_latest_changes(self):
        legacy = self.create_version(method=app.LEGACY_SCORE_METHODOLOGY)
        current = self.create_version()
        self.conn.execute('UPDATE analysis_version_key_variables SET variable_text = ? WHERE analysis_version_id = ?', ('Legacy evidence', legacy))
        self.conn.execute('UPDATE analysis_version_key_variables SET variable_text = ? WHERE analysis_version_id = ?', ('Pinned v2 evidence', current))
        self.conn.commit()
        plan = app.build_action_plan(self.conn, include_manual_execution=True)
        self.create_version()
        with mock.patch.object(app, 'build_action_plan', return_value=plan):
            regular = app.get_action_plan_detail(self.conn, 'TEST')
            manual = app.get_manual_action_plan_details(self.conn, 'TEST')
        with mock.patch.object(app, 'build_simulation_action_plan', return_value={**plan, 'simulation': {}}):
            simulation = app.get_simulation_action_plan_details(self.conn, 'A', 1, 'TEST')
        for row in [regular, manual['action_detail'], manual['manual_execution_detail'], simulation['action_detail'], simulation['manual_execution_detail']]:
            self.assertEqual(row['analysis_version_id'], current)
            self.assertTrue(row['action_relevant_key_variables'])
            self.assertTrue(all(v['variable_text']=='Pinned v2 evidence' for v in row['action_relevant_key_variables']))
            self.assertTrue(all(v['score_methodology']==app.FIVE_YEAR_OUTCOME_V2 for v in row['action_relevant_key_variables']))


if __name__ == '__main__':
    unittest.main()

"""Detail navigation must survive a new version becoming an unowned Hold/Sell."""
import copy
import os
import tempfile
import unittest
from unittest import mock

import web_server as app
from test_linear_model_v2 import candidate
import test_multi_account_action_plan as account_fixtures
from test_rating_model_v2 import inputs


class FilteredActionPlanDetailTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        patch = mock.patch.object(app, 'DB_PATH', os.path.join(temp.name, 'detail.db'))
        patch.start()
        self.addCleanup(patch.stop)
        app.init_db()
        self.conn = app.get_db_connection()
        self.addCleanup(self.conn.close)
        fixtures = account_fixtures.MultiAccountActionPlanIsolationTests()
        for account, positions in [('A', []), ('B', [account_fixtures.position('RDDTF', 10, 1000)])]:
            fixtures.save_state(self.conn, account, positions=positions,
                                portfolio_value=100_000, actual_cash=25_000)
        self.items = [candidate('OTHERF'), candidate('RDDTF')]
        patch = mock.patch.object(app, 'list_analysis_symbols', side_effect=lambda conn: copy.deepcopy(self.items))
        patch.start()
        self.addCleanup(patch.stop)
        self.variable = {'variable': 'Selected version fixture', 'importance': 8, 'confidence': 6}
        patch = mock.patch.object(app, 'get_analysis_detail', return_value={
            'version': {'key_variables': [self.variable]},
        })
        self.read_detail = patch.start()
        self.addCleanup(patch.stop)

    def revise(self, **overrides):
        data = inputs(**overrides)
        data['effective_scenarios'] = data.pop('scenarios')
        self.items[1].update(data, analysis_version_id=43)

    def assert_non_executable(self, row, rating):
        self.assertIsNotNone(row)
        self.assertEqual(row['rating'], rating)
        self.assertEqual(row['analysis_version_id'], 43)
        self.assertFalse(row['allocation_details']['eligible'])
        self.assertEqual(row['linear_allocation_weight'], 0)
        for key in ('target_weight_low', 'target_weight_mid', 'target_weight_high',
                    'action_amount', 'executable_action_amount', 'suggested_share_count'):
            self.assertEqual(row[key], 0, key)
        self.assertNotIn(row['action'], {'Add', 'Sell', 'Trim'})
        self.assertEqual(row['action_relevant_key_variables'], [self.variable])

    def test_new_hold_version_remains_viewable_without_changing_portfolio_targets(self):
        before = app.get_action_plan_detail(self.conn, 'RDDTF', account_id='A')
        self.assertEqual(before['rating'], 'Strong Buy')
        self.revise(expected=130, base=130)
        normal = app.build_action_plan(self.conn, account_id='A')
        equities = [r for r in normal['linear_action_plan'] if r.get('row_kind') != 'cash_management']
        self.assertEqual([r['symbol'] for r in equities], ['OTHERF'])
        with_detail = app.build_action_plan(self.conn, account_id='A', detail_symbol='rddtf')
        other = next(r for r in with_detail['linear_action_plan'] if r['symbol'] == 'OTHERF')
        self.assertEqual(other, equities[0])
        self.assertEqual([r for r in with_detail['linear_action_plan'] if r.get('row_kind') == 'cash_management'],
                         [r for r in normal['linear_action_plan'] if r.get('row_kind') == 'cash_management'])
        self.assertEqual(with_detail['summary'], normal['summary'])
        detail = app.get_action_plan_detail(self.conn, 'rddtf', account_id='A')
        self.assert_non_executable(detail, 'Hold')
        self.read_detail.assert_called_with(self.conn, 'RDDTF', version_id=43)

    def test_both_execution_modes_and_simulation_support_filtered_ratings(self):
        for changes, rating in [({'expected': 130, 'base': 130}, 'Hold'),
                                ({'expected': 95, 'base': 90, 'bear': 40}, 'Sell'),
                                ({'expected': 80, 'base': 80, 'bear': 25,
                                  'bull_support': .5, 'bear_support': 3}, 'Strong Sell')]:
            with self.subTest(rating=rating):
                self.revise(**changes)
                # Even an existing manual buy trigger cannot revive a zero-target row.
                app.save_manual_execution_trigger(self.conn, 'A', 'RDDTF', {'buy_trigger_price': 200})
                details = app.get_manual_action_plan_details(self.conn, 'RDDTF', account_id='A')
                for key in ('action_detail', 'manual_execution_detail'):
                    self.assert_non_executable(details[key], rating)
                simulation = app.create_action_plan_simulation(self.conn, 'A', {
                    'name': rating, 'additional_cash_usd': 20_000,
                })
                simulated = app.get_simulation_action_plan_details(self.conn, 'A', simulation['id'], 'RDDTF')
                for key in ('action_detail', 'manual_execution_detail'):
                    self.assert_non_executable(simulated[key], rating)
                with self.assertRaises(app.PortfolioAccountResolutionError):
                    app.get_simulation_action_plan_details(self.conn, 'B', simulation['id'], 'RDDTF')

    def test_account_with_owned_hold_keeps_its_normal_detail(self):
        self.revise(expected=130, base=130)
        normal = app.build_action_plan(self.conn, account_id='B')
        expected = next(r for r in normal['linear_action_plan'] if r['symbol'] == 'RDDTF')
        detail = app.get_action_plan_detail(self.conn, 'RDDTF', account_id='B')
        for key in ('rating', 'owned_share_quantity', 'current_position_weight',
                    'target_weight_low', 'target_weight_mid', 'target_weight_high',
                    'action', 'action_amount', 'suggested_share_count'):
            self.assertEqual(detail[key], expected[key], key)
        self.assertEqual(detail['owned_share_quantity'], 10)
        self.assertEqual(app.get_action_plan_detail(self.conn, 'RDDTF', account_id='A')['owned_share_quantity'], 0)

    def test_unknown_symbol_still_has_no_detail(self):
        self.assertIsNone(app.get_action_plan_detail(self.conn, 'MISSINGF', account_id='A'))
        details = app.get_manual_action_plan_details(self.conn, 'MISSINGF', account_id='A')
        self.assertIsNone(details['action_detail'])
        self.assertIsNone(details['manual_execution_detail'])

    def test_http_routes_return_details_for_new_hold_and_404_for_unknown_symbol(self):
        class Capture(app.BakingMoneyHandler):
            def _send_json(self, payload, status=200):
                self.payload, self.status = payload, status

        handler = Capture.__new__(Capture)

        def request(path):
            handler.path = path + ('&' if '?' in path else '?') + 'account_id=A'
            handler.do_GET()
            return handler.status, handler.payload

        self.assertEqual(request('/api/action-plan/RDDTF')[0], 200)
        self.revise(expected=130, base=130)
        simulation = app.create_action_plan_simulation(self.conn, 'A', {
            'name': 'HTTP fixture', 'additional_cash_usd': 20_000,
        })
        for base in ('/api/action-plan', f"/api/action-plan-simulations/{simulation['id']}/action-plan"):
            for suffix in ('', '?execution_modes=both'):
                with self.subTest(base=base, suffix=suffix):
                    status, payload = request(base + '/RDDTF' + suffix)
                    self.assertEqual(status, 200, payload)
                    self.assert_non_executable(payload['action_detail'], 'Hold')
                    if suffix or 'simulations' in base:
                        self.assert_non_executable(payload['manual_execution_detail'], 'Hold')
                    self.assertEqual(request(base + '/MISSINGF' + suffix)[0], 404)


if __name__ == '__main__':
    unittest.main()

import copy
import unittest
from cash_management import overlay, configured_symbols
from paper_execution import evaluate_order, TradingBlocked, DEFAULTS
from test_paper_execution import snapshot, quote, NOW, begin_execution_fixture


def stock(amount=8480.16, action='Add'):
    return dict(symbol='EQUITY', action=action, executable_action_amount=amount)


class CashManagementTests(unittest.TestCase):
    def setUp(self):
        self.settings = dict(action_treat_cash_equivalents_as_cash=True,
            action_cash_equivalent_symbols='SGOV', action_min_executable_trade_amount=300)
        self.portfolio = dict(portfolio_value_used=116712.9, actual_cash=24409.08, actual_cash_source='ibkr_actual_cash')
        self.instruments = dict(SGOV=dict(current_price=100, owned_share_quantity=0))

    def calculate(self, rows=None, summary=None):
        return overlay(rows if rows is not None else [stock()], summary or {}, self.portfolio,
                       self.settings, self.instruments)

    def test_residual_cash_does_not_change_stock_proposal_or_include_projected_sells(self):
        rows = [stock(), stock(9000, 'Trim')]
        before = copy.deepcopy(rows)
        added, summary = self.calculate(rows)
        self.assertEqual(rows, before)
        row = added[0]
        self.assertEqual((row['symbol'], row['action'], row['suggested_share_count']), ('SGOV', 'Add', 158))
        self.assertAlmostEqual(summary['buy_amount'], 15800)
        self.assertAlmostEqual(summary['raw_cash_after'], 9128.92)
        self.assertEqual(row['rating'], 'Cash equivalent')

    def test_existing_holdings_are_not_spent_or_bought_twice(self):
        self.instruments['SGOV']['owned_share_quantity'] = 300
        added, summary = self.calculate()
        self.assertEqual(summary['buy_amount'], 15800)
        self.assertEqual(added[0]['current_position_market_value'], 30000)
        self.assertGreater(added[0]['target_weight_mid'], 30)

    def test_cash_equivalent_release_funds_future_stock_buys_and_never_shorts(self):
        self.portfolio['actual_cash'] = 500
        self.instruments['SGOV']['owned_share_quantity'] = 100
        added, summary = self.calculate()
        self.assertEqual(added[0]['cash_management_action'], 'release')
        self.assertEqual(added[0]['cash_management_max_sell_shares'], 81)
        self.assertEqual(summary['buy_amount'], 0)
        self.assertEqual(summary['release_amount'], 8100)
        self.assertEqual(summary['funding_shortfall'], 0)
        self.instruments['SGOV']['owned_share_quantity'] = 2.5
        added, summary = self.calculate()
        self.assertEqual(added[0]['cash_management_max_sell_shares'], 2)
        self.assertEqual(added[0]['suggested_share_count'], 0)  # $200 is below the minimum.
        self.assertGreater(summary['funding_shortfall'], 0)

    def test_first_configured_symbol_receives_cash_with_no_sgov_hardcoding(self):
        self.settings['action_cash_equivalent_symbols'] = ' BIL,SGOV,BIL '
        self.instruments['BIL'] = dict(current_price=80, owned_share_quantity=0)
        added, summary = self.calculate()
        self.assertEqual(configured_symbols(self.settings), ['BIL', 'SGOV'])
        self.assertEqual([r['symbol'] for r in added], ['BIL'])
        self.assertEqual(summary['destination'], 'BIL')

    def test_multiple_equivalents_release_in_configuration_order(self):
        self.settings['action_cash_equivalent_symbols'] = 'BIL,SGOV'
        self.portfolio['actual_cash'] = 500
        self.instruments['BIL'] = dict(current_price=80, owned_share_quantity=10)
        self.instruments['SGOV']['owned_share_quantity'] = 100
        added, summary = self.calculate()
        self.assertEqual([r['symbol'] for r in added], ['BIL', 'SGOV'])
        self.assertEqual(summary['release_amount'], 8100)
        self.assertTrue(all(r['cash_management_action'] == 'release' for r in added))

    def test_disabled_empty_unknown_cash_pending_and_short_positions_hold(self):
        for field, value in [('action_treat_cash_equivalents_as_cash', False), ('action_cash_equivalent_symbols', '')]:
            with self.subTest(field=field):
                settings = {**self.settings, field:value}
                self.assertEqual(overlay([stock()], {}, self.portfolio, settings, self.instruments)[0], [])
        self.assertEqual(self.calculate(summary={'allocation_account_blocked':True})[0], [])
        self.portfolio['actual_cash_source'] = 'unknown'
        self.assertEqual(self.calculate()[0], [])
        self.portfolio['actual_cash_source'] = 'ibkr_actual_cash'
        self.instruments['SGOV']['owned_share_quantity'] = -1
        self.assertEqual(self.calculate()[0], [])

    def test_whole_share_minimum_reservations_and_cash_floor(self):
        self.portfolio['actual_cash'] = 8800
        added, summary = self.calculate()
        self.assertEqual(added[0]['funding_status'], 'Below minimum trade amount')
        self.assertEqual(summary['buy_amount'], 0)
        self.portfolio['actual_cash'] = 10000
        added, summary = self.calculate(summary={'fulfilled_reservations':1000})
        self.assertEqual(summary['buy_amount'], 400)
        self.settings['action_min_cash_unallocated_target'] = 10
        added, summary = self.calculate(rows=[])
        self.assertEqual(summary['buy_amount'], 0)

    def test_missing_quote_is_visible_but_not_executable(self):
        self.instruments = {}
        added, summary = self.calculate()
        self.assertEqual(added[0]['action'], 'Watch')
        self.assertEqual(added[0]['funding_status'], 'Price refresh required')
        self.assertEqual(added[0]['executable_action_amount'], 0)
        self.assertEqual(summary['buy_amount'], 0)

    def test_repeated_plan_after_park_does_not_create_another_buy(self):
        self.portfolio['actual_cash'] = 128.92
        self.instruments['SGOV']['owned_share_quantity'] = 158
        added, summary = self.calculate(rows=[])
        self.assertEqual(summary['buy_amount'], 0)

    def test_primary_symbol_is_a_normal_hold_row_when_no_funds_are_available(self):
        self.portfolio['actual_cash'] = 100
        added, summary = self.calculate(rows=[])
        self.assertEqual(len(added), 1)
        row = added[0]
        self.assertEqual((row['symbol'],row['action'],row['recommended_action']), ('SGOV','Hold','Hold'))
        self.assertEqual(row['executable_action_amount'],0)
        self.assertEqual(row['suggested_share_count'],0)
        self.assertEqual(row['current_position_market_value'],0)
        self.assertEqual(row['target_weight_mid'],0)
        self.assertEqual(summary['buy_amount'],0)
        self.assertEqual(summary['release_amount'],0)
        self.assertIsNone(summary['reason'])

    def test_hold_rows_include_existing_secondary_holdings_without_extra_orders(self):
        self.settings['action_cash_equivalent_symbols']='SGOV,BIL'
        self.portfolio['actual_cash']=100
        self.instruments['BIL']=dict(current_price=80,owned_share_quantity=10)
        added, _ = self.calculate(rows=[])
        self.assertEqual([(r['symbol'],r['action']) for r in added],[('SGOV','Hold'),('BIL','Hold')])
        self.assertEqual(added[1]['current_position_market_value'],800)
        self.assertEqual(sum(r['executable_action_amount'] for r in added),0)

    def test_missing_hold_price_is_not_invented_and_normal_trade_labels_are_used(self):
        self.portfolio['actual_cash']=100
        self.instruments={}
        added,_=self.calculate(rows=[])
        self.assertEqual(added[0]['action'],'Hold')
        self.assertIsNone(added[0].get('current_price'))
        self.assertEqual(added[0]['executable_action_amount'],0)
        self.portfolio['actual_cash']=24409.08
        self.instruments=dict(SGOV=dict(current_price=100,owned_share_quantity=0))
        self.assertTrue(self.calculate()[0][0]['action_amount_label'].startswith('Add about'))
        self.portfolio['actual_cash']=500
        self.instruments['SGOV']['owned_share_quantity']=100
        self.assertTrue(self.calculate()[0][0]['action_amount_label'].startswith('Trim about'))

    def test_owned_hold_with_missing_price_keeps_value_unknown_and_price_warning(self):
        self.portfolio['actual_cash'] = 100
        self.instruments['SGOV'] = dict(current_price=None, owned_share_quantity=10)
        added, summary = self.calculate(rows=[])
        row = added[0]
        self.assertEqual(row['action'], 'Hold')
        for field in ('current_position_market_value', 'current_position_weight',
                      'target_weight_mid', 'position_gap_to_mid'):
            self.assertIsNone(row[field], field)
        self.assertEqual(row['funding_status'], 'Price refresh required')
        self.assertIn('Price refresh required', row['reason'])
        self.assertTrue(row['allocation_execution_blocked'])
        self.assertEqual(row['executable_action_amount'], 0)
        self.assertEqual(summary['reason'], 'Price refresh required')


class CashExecutionTests(unittest.TestCase):
    setUp = CashManagementTests.setUp
    calculate = CashManagementTests.calculate
    def park_row(self):
        return self.calculate()[0][0]

    def evaluate(self, row, **kw):
        data = snapshot()
        data.update(cash=24409.08, settled_cash=24409.08, available_funds=24409.08)
        return evaluate_order(row, quote(symbol='SGOV'), data, DEFAULTS,
            reserve=0, daily_used=0, fee=1, now=NOW, **kw)

    def test_configured_cash_equivalent_can_exceed_equity_position_cap_but_not_order_limit(self):
        row = self.park_row()
        intent = self.evaluate(row, cash_equivalent_symbols=['SGOV'])
        self.assertGreater(intent['quantity'], 0)
        self.assertLessEqual(intent['quantity'] * intent['limit_price'], 11700)

    def test_unconfigured_row_cannot_bypass_equity_cap(self):
        with self.assertRaisesRegex(TradingBlocked, 'not configured'):
            self.evaluate(self.park_row())

    def test_park_has_fixed_budget_even_when_stock_buy_did_not_execute(self):
        row = self.park_row()
        row['cash_management_max_buy_amount'] = 500
        intent = self.evaluate(row, cash_equivalent_symbols=['SGOV'])
        self.assertLessEqual(intent['quantity'] * intent['limit_price'], 500)

    def test_settlement_fees_minimum_and_stale_quotes_still_block(self):
        row = self.park_row()
        data = snapshot()
        data['settled_cash'] = 100
        for q, s in [(quote(symbol='SGOV'), data), (quote(symbol='SGOV', live=False), snapshot())]:
            with self.assertRaises(TradingBlocked):
                evaluate_order(row, q, s, DEFAULTS, reserve=0, daily_used=0, fee=1, now=NOW,
                    cash_equivalent_symbols=['SGOV'])


class CashPlanIntegrationTests(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        from unittest.mock import patch
        import web_server as web
        from test_multi_account_action_plan import MultiAccountActionPlanIsolationTests
        from test_linear_v2_integration import LinearV2IntegrationTests
        self.web = web
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        changed = patch.object(web, 'DB_PATH', os.path.join(temp.name, 'isolated.db'))
        changed.start()
        self.addCleanup(changed.stop)
        web.init_db()
        self.conn = web.get_db_connection()
        self.addCleanup(self.conn.close)
        LinearV2IntegrationTests.create_version(self, 'TEST')
        fixture = MultiAccountActionPlanIsolationTests()
        for account, cash in [('A', 50000), ('B', 1000)]:
            fixture.save_state(self.conn, account, positions=[], portfolio_value=100000, actual_cash=cash)
        now = web.utc_now_iso()
        proof = dict(symbol='SGOV', price=100, bid=99.99, ask=100.01,
            price_source='live_bid_ask', acquisition_kind='streaming_live',
            contract_key='conid:42', security_type='STK', currency='USD',
            retrieved_at=now, market_observed_at=now, bid_tick_at=now, ask_tick_at=now)
        web.action_plan_prices.persist_observation(self.conn, 'A', 'SGOV', proof)
        self.conn.commit()

    def test_equity_proposals_unchanged_and_cash_row_works_in_both_modes_and_detail(self):
        web = self.web
        original = web._build_equity_action_plan(self.conn, 'A', True)
        plan = web.build_action_plan(self.conn, 'A', True)
        for base, actual in [(original['linear_action_plan'], plan['linear_action_plan']),
                (original['manual_execution']['linear_action_plan'], plan['manual_execution']['linear_action_plan'])]:
            self.assertEqual(base, [r for r in actual if r.get('row_kind') != 'cash_management'])
            cash = next(r for r in actual if r['symbol'] == 'SGOV')
            self.assertGreater(cash['executable_action_amount'], 0)
            self.assertEqual(cash['row_kind'], 'cash_management')
        detail = web.get_manual_action_plan_details(self.conn, 'SGOV', 'A')
        self.assertEqual(detail['action_detail']['row_kind'], 'cash_management')
        self.assertEqual(detail['manual_execution_detail']['rating'], 'Cash equivalent')
        self.assertNotIn('SGOV', [a['symbol'] for a in web.list_analysis_symbols(self.conn)])

    def test_quotes_remain_account_scoped_and_simulation_changes_cash_once(self):
        web = self.web
        other = web.build_action_plan(self.conn, 'B')
        cash = [r for r in other['linear_action_plan'] if r['symbol'] == 'SGOV']
        self.assertTrue(not cash or cash[0]['current_price'] is None)
        real = web.build_action_plan(self.conn, 'A', True)
        sim = web.create_action_plan_simulation(self.conn, 'A', dict(name='Additional', additional_cash_usd=10000))
        simulated = web.build_simulation_action_plan(self.conn, 'A', sim['id'])
        self.assertEqual(simulated['summary']['actual_cash'], 60000)
        self.assertEqual(web.build_action_plan(self.conn, 'A', True), real)

    def test_paper_buffer_is_inside_reserve_before_allocation_and_parking(self):
        from paper_execution import PaperStore
        from test_multi_account_action_plan import MultiAccountActionPlanIsolationTests
        MultiAccountActionPlanIsolationTests().save_state(self.conn, 'DU123', positions=[],
                                                        portfolio_value=100000, actual_cash=50000)
        self.conn.commit()
        store = PaperStore(self.web.DB_PATH)
        store.configure({'cash_buffer_usd':49000})
        plan = self.web.build_action_plan(self.conn, 'DU123', True)
        for summary in [plan['summary']['linear_summary'], plan['manual_execution']['summary']]:
            self.assertEqual(summary['cash_management']['raw_cash_floor'], 49000)
            self.assertGreaterEqual(summary['target_reserve_amount'], 49000)
            self.assertLessEqual(summary['available_buy_budget'], 1000)

    def test_reads_configured_paper_cash_buffer_without_changing_control(self):
        from paper_execution import PaperStore
        store = PaperStore(self.web.DB_PATH)
        store.configure({'cash_buffer_usd':5000})
        before = store.control()
        plan = self.web.build_action_plan(self.conn, 'A')
        summary = plan['summary']['linear_summary']['cash_management']
        # This fixture also has a 10% minimum cash floor ($10,000).
        self.assertEqual(summary['raw_cash_floor'], 15000)
        self.assertGreaterEqual(summary['raw_cash_after'], 15000)
        self.assertEqual(store.control(), before)

    def test_saving_configuration_preserves_the_selected_first_destination(self):
        self.web.save_general_configuration(self.conn, {'action_plan_settings':{
            'action_cash_equivalent_symbols':'SGOV,BIL,SGOV'}})
        plan = self.web.build_action_plan(self.conn, 'A')
        self.assertEqual(plan['settings']['action_cash_equivalent_symbols'], 'SGOV,BIL')
        self.assertEqual(plan['summary']['linear_summary']['cash_management']['destination'], 'SGOV')


class CashOrderSequencingTests(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        import tempfile
        from paper_execution import PaperEngine, PaperStore
        from test_paper_working_orders import WorkingBroker
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = PaperStore(Path(temp.name) / 'isolated.db')
        self.broker = WorkingBroker()
        self.park = dict(symbol='STK2', row_kind='cash_management', cash_management_version='cash_management_v1',
            cash_management_action='park', cash_management_max_buy_amount=30000,
            allocation_status='ready', action='Add', target_weight_mid=30, current_price=100)
        self.broker.rows = [self.park, {**self.broker.rows[0], 'symbol':'STK1'}]
        plan = self.broker.plan
        def cash_plan(data, **kw):
            return {**plan(data, **kw), 'summary': {'linear_summary': {
                'cash_management': {'symbols':['STK2']}, 'protected_cash_after_release':0}}}
        self.broker.plan = cash_plan
        self.engine = PaperEngine(self.store, self.broker, clock=lambda: self.broker.now)
        self.engine.startup()
        self.store.configure({'schedule_mode':'manual', 'daily_turnover_pct':100})

    def test_park_waits_for_stock_order_and_uses_same_execution_journal(self):
        begin_execution_fixture(self.engine)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent], ['STK1'])
        self.engine.step()
        self.assertEqual(len(self.broker.sent), 1)
        self.broker.fill_order(0)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent], ['STK1', 'STK2'])
        self.assertEqual(len(self.store.orders()), 2)

    def test_stock_order_waits_for_cash_equivalent_release(self):
        self.broker.rows[0] = dict(self.park, action='Trim', cash_management_action='release',
                                  cash_management_max_sell_shares=10)
        self.broker.data['positions'] = {'2':dict(conid=2, symbol='STK2', quantity=100)}
        begin_execution_fixture(self.engine)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent], ['STK2'])
        self.broker.fill_order(0)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent], ['STK2', 'STK1'])

    def test_parking_waits_for_deferred_spread_retry_then_for_stock_fill(self):
        from datetime import timedelta
        self.store.configure({'spread_retries':1, 'spread_retry_minutes':1})
        original = self.broker.quote
        wide = [True]
        def prices(item, data, **kw):
            value = original(item, data, **kw)
            if item['symbol'] == 'STK1' and wide[0]:
                value.update(bid=99.62, ask=100.38)
            return value
        self.broker.quote = prices
        begin_execution_fixture(self.engine)
        self.engine.step()
        self.assertFalse(self.broker.sent)
        self.assertEqual(self.engine.next_quote_due, NOW + timedelta(minutes=1))
        wide[0] = False
        self.broker.now += timedelta(minutes=1)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent], ['STK1'])
        self.broker.fill_order(0)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent], ['STK1', 'STK2'])


from test_paper_broker import BrokerFixture


class CashBrokerPlanTests(BrokerFixture):
    def test_configured_unowned_unanalysed_symbol_is_quoted_and_not_blocked_by_equity_model_gate(self):
        import paper_broker
        from unittest.mock import patch
        broker = self.broker()
        conn = self.conn()
        paper_broker.action_plan_prices.init_schema(conn)
        conn.commit()
        conn.close()
        config = self.web.get_general_configuration
        self.web.get_general_configuration = lambda conn: {**config(conn), 'action_plan_settings':{
            'action_cash_equivalent_symbols':'SGOV', 'action_treat_cash_equivalents_as_cash':True}}
        self.web.save_positions_cache = lambda *a, **k:None
        self.web.save_portfolio_summary_cache = lambda *a, **k:None
        self.web.build_action_plan = lambda *a, **k:dict(linear_action_plan=[dict(symbol='SGOV',
            row_kind='cash_management', linear_model_version=None, action='Add')], summary={},
            settings=dict(action_min_executable_trade_amount=300))
        captured = []
        async def collect(symbols, *args):
            captured.extend(symbols)
            now = paper_broker.utcnow().isoformat()
            return ({'SGOV':dict(conid=42, symbol='SGOV', sec_type='STK', currency='USD',
                                 bid=100, ask=100.1, observed_at=now)},
                    {'SGOV':dict(conid=42, sec_type='STK', currency='USD')}, {})
        with patch.object(broker, '_collect_universe', side_effect=collect):
            plan = broker.plan(broker.snapshot())
        self.assertIn('SGOV', captured)
        self.assertNotIn('execution_blocked_reason', plan['rows'][0])
        self.assertEqual(plan['rows'][0]['execution_contract']['conid'], 42)

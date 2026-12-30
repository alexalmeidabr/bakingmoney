"""Review regressions: disposable journals, synthetic prices and no broker IO."""
import copy
from datetime import timedelta
import unittest
from unittest.mock import patch

from cash_management import overlay
from paper_execution import DEFAULTS, MissingQuote, RowPreflight, SnapshotBudget
from test_paper_execution import NOW, quote, execute_preview, begin_execution_fixture
import test_cash_management as fixtures


class FundingPlanTests(unittest.TestCase):
    def test_planned_stock_sale_covers_buys_without_an_extra_sgov_liquidation(self):
        settings = dict(action_cash_equivalent_symbols='SGOV', action_treat_cash_equivalents_as_cash=True,
                        action_min_executable_trade_amount=300)
        portfolio = dict(portfolio_value_used=100000, actual_cash=1000, actual_cash_source='ibkr_actual_cash')
        rows = [dict(symbol='BUY', action='Add', executable_action_amount=6000),
                dict(symbol='SELL', action='Trim', executable_action_amount=6000)]
        before = copy.deepcopy(rows)
        instruments = {'SGOV':dict(current_price=100, owned_share_quantity=100)}
        actions, summary = overlay(rows, {}, portfolio, settings, instruments)
        self.assertEqual([(r['symbol'],r['action'],r['executable_action_amount']) for r in actions], [('SGOV','Hold',0)])
        self.assertEqual(summary['release_amount'], 0)
        self.assertEqual(summary['funding_shortfall'], 0)
        self.assertEqual(summary['raw_cash_after'], 1000)
        self.assertEqual(rows, before)
        rows[1]['executable_action_amount'] = 2500
        actions, summary = overlay(rows, {}, portfolio, settings, instruments)
        self.assertEqual(actions[0]['cash_management_max_sell_shares'], 26)
        self.assertEqual(summary['release_amount'], 2600)
        self.assertEqual(summary['raw_cash_after'], 100)
        rows[1]['action'] = 'Watch'
        actions, summary = overlay(rows, {}, portfolio, settings, instruments)
        self.assertEqual(summary['planned_stock_sale_proceeds'], 0)
        self.assertEqual(summary['release_amount'], 5100)


class ReserveAndRetryTests(unittest.TestCase):
    setUp = fixtures.CashOrderSequencingTests.setUp

    def reserve_plan(self):
        return dict(bootstrap=False, revision=self.store.control()['revision'], plan=dict(settings=DEFAULTS,
            summary=dict(cash_equivalent_positions=[dict(symbol='STK2', market_value=9000)],
                linear_summary=dict(protected_cash_after_release=5000, target_reserve_amount=5000,
                    minimum_cash_reserve_amount=0, cash_management=dict(symbols=['STK2'])))))

    def test_reserve_uses_current_quantity_and_verified_bid_instead_of_original_value(self):
        cycle, data = self.reserve_plan(), self.broker.snapshot()
        item = self.broker.rows[1]
        data['positions'] = {}
        self.assertEqual(self.engine._cash_reserve(cycle, item, data), 5000)
        data['positions'] = {'2':dict(symbol='STK2', quantity=10)}
        self.assertAlmostEqual(self.engine._cash_reserve(cycle, item, data), 4000.1)
        data['positions']['2']['quantity'] = 50
        self.assertAlmostEqual(self.engine._cash_reserve(cycle, item, data), .5)
        data['orders'] = [dict(conid=2,side='SELL',status='Submitted')]
        self.assertEqual(self.engine._cash_reserve(cycle, item, data), 5000)

    def test_unavailable_stale_or_wrong_contract_quote_cannot_reduce_reserve(self):
        cycle, data = self.reserve_plan(), self.broker.snapshot()
        data['positions'] = {'2':dict(symbol='STK2', quantity=90)}
        item = self.broker.rows[1]
        for change in [dict(live=False),dict(conid=3),dict(currency='EUR'),dict(sec_type='OPT'),
                       dict(halted=True),dict(bid=0),dict(observed_at=(NOW-timedelta(seconds=11)).isoformat()),
                       dict(observed_at=(NOW+timedelta(seconds=1)).isoformat())]:
            with self.subTest(change=change), patch.object(self.broker,'quote',return_value=quote(symbol='STK2',conid=2)|change):
                self.assertEqual(self.engine._cash_reserve(cycle,item,data),5000)
        with patch.object(self.broker,'quote',side_effect=ValueError('No valid bid/ask')):
            self.assertEqual(self.engine._cash_reserve(cycle,item,data),5000)

    def test_final_reconcile_recomputes_reserve_before_socket_dispatch(self):
        cycle = self.reserve_plan()
        before, after = self.broker.snapshot(), self.broker.snapshot()
        before['positions'] = {'2':dict(symbol='STK2',quantity=90)}
        after['positions'] = {}
        preflight = RowPreflight(before,SnapshotBudget('reserve regression'))
        intent = dict(trade_date='2026-12-16',quantity=89)
        with patch.object(self.engine,'_intent',return_value=(intent,quote(),0)), \
             patch.object(self.engine,'reconcile',return_value=after), \
             patch.object(self.engine,'_cancel_due_orders',return_value=[]):
            _, _, reserve = self.engine._preflight_row(cycle,self.broker.rows[1],preflight,0,None)
        self.assertEqual(reserve,5000)

    def test_failed_stock_sale_and_completed_sgov_sale_cannot_consume_protected_reserve(self):
        b, engine = self.broker, self.engine
        b.data.update(nav=100000,cash=100,settled_cash=100,available_funds=100,
            positions={'2':dict(conid=2,symbol='STK2',quantity=90),
                       '3':dict(conid=3,symbol='STK3',quantity=50),
                       '4':dict(conid=4,symbol='STK4',quantity=859)})
        b.rows = [dict(symbol='STK3',action='Sell',allocation_status='ready',target_weight_mid=0,current_price=100),
                  dict(self.park,action='Trim',cash_management_action='release',cash_management_max_sell_shares=90,target_weight_mid=0),
                  dict(symbol='STK1',action='Add',allocation_status='ready',target_weight_mid=9,current_price=100,linear_effective_cap=10)]
        plan = b.plan
        b.plan = lambda data,**kw:{**plan(data,**kw),'summary':self.reserve_plan()['plan']['summary']}
        original = b.quote
        def prices(item,data,**kw):
            result = original(item,data,**kw)
            if item['symbol']=='STK3':result['live']=False
            return result
        b.quote = prices
        execute_preview(engine,b.account)
        engine.step()
        self.assertEqual([o['symbol'] for o in b.sent],['STK2'])
        b.fill_order(0)
        engine.step()
        self.assertEqual([o['symbol'] for o in b.sent],['STK2','STK1'])
        b.fill_order(1)
        engine.step()
        self.assertGreaterEqual(b.data['cash'],5000)
        self.assertEqual(b.data['positions']['2']['quantity'],0)

    def funding_retry(self, kind, *, succeeds=True):
        b, engine, store = self.broker, self.engine, self.store
        b.rows[0] = dict(self.park,action='Trim',cash_management_action='release',cash_management_max_sell_shares=50)
        b.data['positions'] = {'2':dict(conid=2,symbol='STK2',quantity=100)}
        for key in ('cash','settled_cash','available_funds'):b.data[key]=100
        store.configure(dict(spread_retries=1,spread_retry_minutes=1,quote_retries=1,quote_retry_seconds=2))
        original, failing = b.quote, [True]
        def prices(item,data,**kw):
            result = original(item,data,**{k:v for k,v in kw.items() if k!='fresh'})
            if item['symbol']=='STK2' and failing[0]:
                if kind=='quote':raise MissingQuote('missing sides',2,result)
                result.update(bid=99.62,ask=100.38)
            return result
        b.quote=prices
        begin_execution_fixture(engine)
        engine.step()
        self.assertFalse(b.sent)
        self.assertEqual(store.status()['current_plan']['blocked'],[])
        failing[0] = not succeeds
        b.now += timedelta(seconds=2 if kind=='quote' else 60)
        engine.step()
        if succeeds:
            self.assertEqual([o['symbol'] for o in b.sent],['STK2'])
            b.fill_order(0)
            engine.step()
            self.assertEqual([o['symbol'] for o in b.sent],['STK2','STK1'])
        else:
            self.assertFalse(b.sent)
            self.assertFalse(store.status()['current_plan'].get('spread_retries'))
            self.assertEqual(store.status()['current_plan']['state'],'completed')

    def test_stock_buy_waits_for_release_spread_retry_and_fill(self):self.funding_retry('spread')
    def test_stock_buy_waits_for_release_quote_retry_and_fill(self):self.funding_retry('quote')
    def test_exhausted_release_retry_does_not_deadlock_or_invent_funds(self):self.funding_retry('spread',succeeds=False)


class CashTriggerTests(unittest.TestCase):
    setUp = fixtures.CashPlanIntegrationTests.setUp

    def test_new_cash_management_trigger_writes_rejected_without_erasing_old_preferences(self):
        web,conn=self.web,self.conn
        web.save_action_plan_settings(conn,{'action_treat_cash_equivalents_as_cash':False})
        old=web.save_manual_execution_trigger(conn,'A','SGOV',dict(buy_trigger_price=90))
        sim=web.create_action_plan_simulation(conn,'A',dict(name='Cash regression',additional_cash_usd=0))
        old_sim=web.save_simulation_trigger(conn,'A',sim['id'],'SGOV',dict(buy_trigger_price=90))
        web.save_action_plan_settings(conn,{'action_treat_cash_equivalents_as_cash':True})
        with self.assertRaisesRegex(ValueError,'do not support manual price triggers'):
            web.save_manual_execution_trigger(conn,'A','SGOV',dict(buy_trigger_price=80))
        with self.assertRaisesRegex(ValueError,'do not support manual price triggers'):
            web.save_simulation_trigger(conn,'A',sim['id'],'SGOV',dict(buy_trigger_price=80))
        self.assertEqual(web.get_manual_execution_trigger(conn,'A','SGOV'),old)
        self.assertEqual(web.get_simulation_trigger(conn,'A',sim['id'],'SGOV'),old_sim)
        plan=web.build_action_plan(conn,'A',True)
        cash=next(r for r in plan['manual_execution']['linear_action_plan'] if r['symbol']=='SGOV')
        self.assertFalse(cash['manual_triggers_supported'])

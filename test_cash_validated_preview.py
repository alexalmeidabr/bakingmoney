"""Combined PR169/171 protocol: synthetic broker, disposable journal only."""
import copy
from datetime import timedelta
import unittest
from unittest.mock import Mock

from paper_execution import TradingBlocked
import test_cash_management as cash_fixtures


class CashValidatedPreviewTests(unittest.TestCase):
    setUp = cash_fixtures.CashOrderSequencingTests.setUp

    def preview_then_forbid_replanning(self):
        self.broker.plan = Mock(wraps=self.broker.plan)
        identity = self.engine.command('preview')
        self.assertEqual(self.broker.plan.call_count,1)
        self.original = copy.deepcopy(self.store.cycle(identity)['plan'])
        self.broker.plan.side_effect = AssertionError('Execute must consume the SGOV preview, never rebuild allocation')
        return identity

    def execute(self, identity):
        return self.engine.command('run',account=self.broker.account,preview_id=identity,
                                   expected_revision=self.store.control()['revision'])

    def test_exact_sgov_parking_plan_is_consumed_once_after_stock_fill(self):
        identity = self.preview_then_forbid_replanning()
        self.assertEqual(self.execute(identity),identity)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent],['STK1'])
        self.broker.fill_order(0)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent],['STK1','STK2'])
        self.assertEqual(self.store.cycle(identity)['plan']['rows'],self.original['rows'])
        self.assertEqual(self.store.status()['total_cycles'],1)
        self.assertEqual(self.broker.plan.call_count,1)
        with self.assertRaises(TradingBlocked):self.execute(identity)

    def test_preview_blocked_stock_buy_can_use_reconciled_sgov_sale_funds(self):
        self.broker.rows[0] = dict(self.park,action='Trim',cash_management_action='release',cash_management_max_sell_shares=50)
        self.broker.data['positions'] = {'2':dict(conid=2,symbol='STK2',quantity=100)}
        for key in ('cash','settled_cash','available_funds'):self.broker.data[key]=100
        identity = self.preview_then_forbid_replanning()
        self.assertTrue(any(r['state']=='blocked' for r in self.original['preview_results']))
        self.execute(identity)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent],['STK2'])
        self.broker.fill_order(0)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent],['STK2','STK1'])
        self.assertEqual(self.store.cycle(identity)['plan']['preview_results'],self.original['preview_results'])
        self.assertEqual(self.broker.plan.call_count,1)

    def test_cash_management_cannot_bypass_preview_expiry(self):
        identity = self.preview_then_forbid_replanning()
        self.broker.now += timedelta(seconds=300)
        with self.assertRaisesRegex(TradingBlocked,'expired'):self.execute(identity)
        self.assertFalse(self.broker.sent)
        self.assertEqual(self.broker.plan.call_count,1)

    def sale_cycle(self, *, ordinary=False):
        b = self.broker
        b.rows[0] = (dict(b.rows[1], symbol='STK2', action='Sell') if ordinary else
                     dict(self.park, action='Trim', cash_management_action='release',
                          cash_management_max_sell_shares=4))
        b.rows[1].update(current_price=112)
        b.data.update(cash=442, settled_cash=442, available_funds=90000,
                      positions={'2':dict(conid=2,symbol='STK2',quantity=4 if ordinary else 27)})
        plan = b.plan
        def reserve(data, **options):
            result = plan(data, **options)
            result['summary']['linear_summary']['protected_cash_after_release'] = 125 if ordinary else 2425
            if ordinary:
                result['summary']['linear_summary']['cash_management']['symbols'] = []
            return result
        b.plan = reserve
        original = b.quote
        def prices(item, data, fresh=False, **options):
            result = original(item, data, **options)
            if item['symbol']=='STK1':
                result.update(bid=111.85, ask=112.03)
            return result
        b.quote = Mock(side_effect=prices)
        identity = self.preview_then_forbid_replanning()
        self.assertEqual(self.original['preview_results'][1]['funding_sales'], ['STK2'])
        self.execute(identity)
        self.engine.step()
        self.assertEqual([o['side'] for o in b.sent], ['SELL'])
        return identity

    def unsettled(self, **kw):
        identity = self.sale_cycle(**kw)
        self.broker.fill_order(0)
        self.broker.data['settled_cash'] = 441
        self.engine.step()
        self.assertEqual(len(self.broker.sent), 1)
        plan = self.store.status()['current_plan']
        self.assertEqual(plan['state'], 'active')
        self.assertFalse(plan['blocked'] or plan['spread_retries'] or plan['quote_retries'])
        wait, = plan['funding_waits']
        self.assertEqual(wait['sales'], {'STK2':400})
        self.assertEqual(wait['funding']['affordable_shares'], 1)
        self.assertIn('settled $441.00', wait['reason'])
        return identity

    def test_release_waits_for_confirmed_balance_then_submits_once(self):
        identity = self.unsettled()
        b = self.broker
        b.data['settled_cash'] = b.data['cash']
        b.now += timedelta(seconds=4)
        self.engine.step()
        self.assertEqual(len(b.sent), 1)
        b.now += timedelta(seconds=1)
        self.engine.step()
        self.engine.step()
        self.assertEqual([o['side'] for o in b.sent], ['SELL','BUY'])
        self.assertEqual(b.sent[1]['quantity'], 5)
        self.assertTrue(any(call.kwargs.get('fresh') for call in b.quote.mock_calls))
        self.assertEqual(self.store.cycle(identity)['plan']['preview_results'],self.original['preview_results'])
        self.assertFalse(self.store.status()['current_plan']['funding_waits'])
        self.assertEqual(b.plan.call_count, 1)

    def test_ordinary_sale_waits_and_unsettled_cash_has_bounded_deadline(self):
        identity = self.unsettled(ordinary=True)
        for _ in range(6):
            self.broker.now += timedelta(seconds=5)
            self.engine.step()
        self.broker.data['settled_cash'] = self.broker.data['cash']
        self.engine.step()
        cycle = self.store.cycle(identity)
        self.assertEqual(cycle['state'],'completed')
        self.assertIn('run a new preview',cycle['blocked'][0]['reason'])
        self.assertEqual(len(self.broker.sent),1)

    def test_no_late_dispatch_after_sleep_even_if_cash_appears(self):
        identity = self.unsettled()
        self.broker.now += timedelta(seconds=30)
        self.broker.data['settled_cash'] = self.broker.data['cash']
        self.engine.step()
        self.assertIn('funding window expired', self.store.cycle(identity)['blocked'][0]['reason'])
        self.assertEqual(len(self.broker.sent),1)

    def test_pause_revokes_funding_wait(self):
        identity = self.unsettled()
        self.engine.command('pause')
        self.broker.now += timedelta(seconds=5)
        self.broker.data['settled_cash'] = self.broker.data['cash']
        self.engine.step(monitor=True)
        self.assertEqual(self.store.cycle(identity)['state'],'abandoned')
        self.assertEqual(len(self.broker.sent),1)

    def test_partial_release_only_credits_verified_shares_and_rechecks_after_commission(self):
        identity = self.sale_cycle()
        b = self.broker
        b.fill_order(0, quantity=2)
        b.data['settled_cash'] = 250
        self.engine.step()
        self.assertEqual(len(b.sent),1)
        b.data['orders'][0]['status'] = 'Cancelled'
        self.engine.step()
        wait, = self.store.status()['current_plan']['funding_waits']
        self.assertEqual(wait['sales'], {'STK2':200})
        b.now += timedelta(seconds=5)
        b.data['settled_cash'] = b.data['cash']
        def withdraw_during_check(intent):
            b.data['settled_cash'] = 250
        b.before_preview = withdraw_during_check
        self.engine.step()
        self.assertEqual(len(b.sent),1)
        next_wait, = self.store.status()['current_plan']['funding_waits']
        self.assertEqual(next_wait['funding_expires_at'],wait['funding_expires_at'])
        self.assertEqual(next_wait['funding']['settled_cash'],250)
        self.assertEqual(self.store.cycle(identity)['next_index'],2)

    def test_new_spread_failure_stops_a_funded_buy(self):
        identity = self.unsettled()
        b = self.broker
        b.now += timedelta(seconds=5)
        b.data['settled_cash'] = b.data['cash']
        prices = b.quote.side_effect
        b.quote.side_effect = lambda *a, **kw: dict(prices(*a, **kw),bid=108)
        self.engine.step()
        self.assertEqual(len(b.sent),1)
        self.assertIn('spread', self.store.cycle(identity)['blocked'][0]['reason'])

    def test_cancelled_sale_without_fill_never_creates_proceeds(self):
        identity = self.sale_cycle(ordinary=True)
        self.broker.data['orders'][0]['status'] = 'Cancelled'
        self.engine.step()
        self.assertEqual(self.store.cycle(identity)['state'],'completed')
        self.assertEqual(len(self.broker.sent),1)

    def test_sgov_hold_is_display_only_and_never_enters_the_trade_cycle(self):
        self.broker.rows[0] = dict(self.park,action='Hold',cash_management_action='hold',
            cash_management_max_buy_amount=0,executable_action_amount=0,suggested_share_count=0)
        identity = self.preview_then_forbid_replanning()
        self.assertEqual([r['symbol'] for r in self.original['rows']],['STK1'])
        self.execute(identity)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent],['STK1'])

"""Combined PR169/171 protocol: synthetic broker, disposable journal only."""
import copy
from datetime import timedelta
import unittest
from unittest.mock import Mock

from paper_execution import MissingQuote, TradingBlocked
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
        def prices(item, data, **options):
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
        self.assertEqual(wait['funding']['affordable_shares'], 2)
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
        self.assertEqual(b.sent[1]['quantity'], 6)
        self.assertTrue(any(call.kwargs.get('fresh') for call in b.quote.mock_calls))
        self.assertEqual(self.store.cycle(identity)['plan']['preview_results'],self.original['preview_results'])
        self.assertFalse(self.store.status()['current_plan']['funding_waits'])
        self.assertEqual(b.plan.call_count, 1)

    def test_dashboard_preserves_allocation_on_a_cash_block_without_creating_an_order(self):
        self.broker.rows[1].update(suggested_share_count=7, executable_action_amount=784,
                                   desired_share_count=15)
        identity = self.unsettled()
        for seconds in (0, 30):
            plan = self.advance(seconds)
            row = plan['plan']['rows'][1]
            self.assertEqual(row['suggested_share_count'], 7)
            self.assertEqual(row['executable_action_amount'], 784)
            self.assertNotIn('desired_share_count', row)
            self.assertNotIn('quantity', plan['preview_results'][1])
            self.assertEqual(plan['checks']['1']['funding']['affordable_shares'], 2)
            self.assertEqual(len(plan['orders']), 1)
        self.assertEqual(self.store.cycle(identity)['state'], 'completed')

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

    def test_cash_drop_after_fee_check_is_visible_on_the_final_block(self):
        b = self.broker
        b.rows = [dict(b.rows[1], suggested_share_count=6, executable_action_amount=600)]
        identity = self.preview_then_forbid_replanning()
        self.assertEqual(self.original['preview_results'][0]['state'], 'planned')
        self.execute(identity)
        b.before_preview = lambda intent: b.data.update(settled_cash=350)
        plan = self.advance(0)
        self.assertEqual(plan['state'], 'completed')
        block, = plan['blocked']
        self.assertIn('Only $249.00 usable', block['reason'])
        self.assertEqual(block['funding']['budget'], 249)
        self.assertEqual(block['funding']['fee'], 1)
        self.assertEqual(block['funding']['affordable_shares'], 2)
        self.assertEqual(plan['preview_results'], self.original['preview_results'])
        self.assertFalse(b.sent)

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
        block, = self.advance(30)['blocked']
        self.assertEqual(block['funding'], next_wait['funding'])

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

    def ordinary_pair(self, cash):
        b = self.broker
        b.rows[0] = dict(b.rows[1], symbol='STK3', action='Sell')
        b.data.update(cash=cash, settled_cash=cash, available_funds=90000,
                      positions={'3':dict(conid=3, symbol='STK3', quantity=8)})
        self.store.configure(dict(spread_retries=1, spread_retry_minutes=2,
                                  quote_retries=3, quote_retry_seconds=2))
        identity = self.preview_then_forbid_replanning()
        self.execute(identity)
        original = b.quote
        self.misses = 0
        self.wide_sale = False
        def prices(item, data, **options):
            q = original(item, data, **options)
            if item['symbol'] == 'STK3' and self.wide_sale:
                q.update(bid=99, ask=101)
            if item['symbol'] == 'STK1' and self.misses:
                self.misses -= 1
                raise MissingQuote('missing sides', 1, q)
            return q
        b.quote = prices
        return identity

    def advance(self, seconds):
        self.broker.now += timedelta(seconds=seconds)
        self.engine.step()
        return self.store.status()['current_plan']

    def test_recovered_quote_waits_for_open_sale_and_submits_once(self):
        self.ordinary_pair(200)
        self.misses = 1
        quote_wait, = self.advance(0)['quote_retries']
        wait, = self.advance(2)['funding_waits']
        self.assertTrue(wait['awaiting_sale'])
        self.assertEqual(wait['funding_expires_at'], quote_wait['quote_expires_at'])
        self.assertEqual(wait['quote_attempts'], 1)
        self.broker.fill_order(0)
        self.advance(1)
        self.advance(5)
        self.assertEqual([o['side'] for o in self.broker.sent], ['SELL','BUY'])
        self.assertEqual(self.broker.sent[1]['quantity'], 8)

    def test_open_sale_does_not_extend_original_quote_deadline(self):
        self.ordinary_pair(200)
        self.misses = 1
        self.advance(0)
        self.advance(2)
        self.broker.fill_order(0)
        plan = self.advance(30)
        self.assertTrue(plan['blocked'])
        self.assertEqual(len(self.broker.sent), 1)

    def test_first_missing_quote_after_sale_is_bounded_by_funding_window(self):
        self.ordinary_pair(200)
        self.advance(0)
        self.broker.fill_order(0)
        self.misses = 1
        prices = self.broker.quote
        def delayed(*args, **kwargs):
            self.broker.now += timedelta(seconds=5)
            return prices(*args, **kwargs)
        self.broker.quote = delayed
        deadline = self.broker.now + timedelta(seconds=31)
        wait, = self.advance(1)['quote_retries']
        self.assertEqual(wait['quote_expires_at'], deadline.isoformat())
        self.assertTrue(self.advance(25)['blocked'])
        self.assertEqual(len(self.broker.sent), 1)

    def test_independent_buy_passes_ordinary_sale_with_wide_spread(self):
        self.ordinary_pair(15000)
        self.wide_sale = True
        plan = self.advance(0)
        self.assertEqual([o['side'] for o in self.broker.sent], ['BUY'])
        self.assertEqual(len(plan['spread_retries']), 1)
        self.assertFalse(plan['funding_waits'])

    def test_slow_claim_cannot_outlast_first_post_sale_recheck(self):
        self.ordinary_pair(200)
        self.advance(0)
        self.broker.fill_order(0)
        claim = self.store.claim
        def delayed(*args, **kwargs):
            self.broker.now += timedelta(seconds=30)
            return claim(*args, **kwargs)
        self.store.claim = delayed
        plan = self.advance(1)
        self.assertIn('funding window expired', plan['blocked'][0]['reason'])
        self.assertEqual(len(self.broker.sent), 1)

    def test_cash_short_buy_kept_while_ordinary_sale_awaits_spread(self):
        self.ordinary_pair(200)
        self.wide_sale = True
        plan = self.advance(0)
        self.assertEqual(len(plan['funding_waits']), 1)
        self.assertFalse(self.broker.sent)
        self.wide_sale = False
        self.advance(120)
        self.assertEqual([o['side'] for o in self.broker.sent], ['SELL'])
        self.broker.fill_order(0)
        self.advance(1)
        self.assertEqual([o['side'] for o in self.broker.sent], ['SELL','BUY'])

    def miss_during_funding(self, count=1):
        self.unsettled()
        b = self.broker
        prices = b.quote.side_effect
        def missing(item, data, **options):
            nonlocal count
            q = prices(item, data, **options)
            if item['symbol']=='STK1' and count:
                count -= 1
                raise MissingQuote('missing sides', 1, q)
            return q
        b.quote.side_effect = missing
        return self.store.status()['current_plan']['funding_waits'][0]['funding_expires_at']

    def test_missing_quote_during_funding_recovers_with_original_deadline(self):
        deadline = self.miss_during_funding()
        self.broker.data['settled_cash'] = self.broker.data['cash']
        wait, = self.advance(5)['quote_retries']
        self.assertEqual(wait['quote_expires_at'], deadline)
        self.assertEqual(wait['quote_attempts'], 1)
        self.advance(2)
        self.advance(1)
        self.assertEqual([o['side'] for o in self.broker.sent], ['SELL','BUY'])
        self.assertEqual(self.broker.sent[1]['quote_expires_at'], deadline)

    def test_multiple_quote_retries_do_not_extend_funding_or_reset_attempts(self):
        deadline = self.miss_during_funding(2)
        self.advance(5)
        wait, = self.advance(2)['quote_retries']
        self.assertEqual(wait['quote_expires_at'], deadline)
        wait, = self.advance(2)['funding_waits']
        self.assertEqual(wait['funding_expires_at'], deadline)
        self.assertEqual(wait['quote_attempts'], 2)
        self.broker.data['settled_cash'] = self.broker.data['cash']
        self.assertTrue(self.advance(21)['blocked'])
        self.assertEqual(len(self.broker.sent), 1)

    def test_quote_budget_is_exhausted_during_funding(self):
        self.miss_during_funding(4)
        for seconds in (5, 2, 2, 2):
            plan = self.advance(seconds)
        self.assertIn('after 3 retries', plan['blocked'][0]['reason'])
        self.assertFalse(plan['quote_retries'] or plan['funding_waits'])
        self.assertEqual(len(self.broker.sent), 1)

    def test_sgov_hold_is_display_only_and_never_enters_the_trade_cycle(self):
        self.broker.rows[0] = dict(self.park,action='Hold',cash_management_action='hold',
            cash_management_max_buy_amount=0,executable_action_amount=0,suggested_share_count=0)
        identity = self.preview_then_forbid_replanning()
        self.assertEqual([r['symbol'] for r in self.original['rows']],['STK1'])
        self.execute(identity)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent],['STK1'])

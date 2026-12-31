"""Multiple working orders with temp journals and an in-memory broker only."""
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest

from paper_execution import PaperEngine, PaperStore, DEFAULTS, TradingBlocked, settings_patch
from test_paper_execution import FakeBroker, NOW, row, quote, begin_execution_fixture


class WorkingBroker(FakeBroker):
    def __init__(self):
        super().__init__()
        self.now = NOW
        self.rows = [{**row(), 'symbol':f'STK{i}'} for i in range(1, 8)]
        self.before_preview = None
        self.after_submit = None

    def plan(self, data, *, trading_session='regular'):
        return {**super().plan(data), 'rows': self.rows}

    def snapshot(self):
        self.data['observed_at']=self.now.isoformat()
        return super().snapshot()

    def quote(self, item, data, *, trading_session='regular', fresh=False):
        return quote(conid=int(item['symbol'][3:]), symbol=item['symbol'], observed_at=self.now.isoformat())

    def preview_order(self, intent):
        if self.before_preview: self.before_preview(intent)
        return {'commission': 1}

    def submit(self, intent):
        self.sent.append(dict(intent))
        if self.fail_submit: raise TimeoutError('unknown broker outcome')
        order = dict(intent, status='Submitted', filled=0, perm_id=100+len(self.sent), order_id=len(self.sent))
        self.data['orders'].append(order)
        if self.after_submit: self.after_submit(order)
        return order

    def fill_order(self, index, quantity=None):
        order = self.data['orders'][index]
        quantity = order['quantity'] - order['filled'] if quantity is None else quantity
        order['filled'] += quantity
        order['status'] = 'Filled' if order['filled'] == order['quantity'] else 'Submitted'
        signed = quantity * (1 if order['side'] == 'BUY' else -1)
        key = str(order['conid'])
        owned = self.data['positions'].get(key, {}).get('quantity', 0)
        self.data['positions'][key] = dict(conid=order['conid'], symbol=order['symbol'], quantity=owned+signed)
        for field in ('cash', 'settled_cash', 'available_funds'):
            self.data[field] -= signed * 100 + 1
        self.data['fills'].append(dict(exec_id=f"fill-{index}-{order['filled']}", ref=order['ref'],
            account=order['account'], client_id=21, perm_id=order['perm_id'], conid=order['conid'],
            quantity=quantity, cum_qty=order['filled'], price=100, commission=1, time=self.now.isoformat()))


class WorkingOrderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'isolated.db'
        self.store = PaperStore(self.path)
        self.broker = WorkingBroker()
        self.engine = PaperEngine(self.store, self.broker, clock=lambda: self.broker.now)
        self.engine.startup()
        self.store.configure({'schedule_mode':'manual', 'daily_turnover_pct':100})

    def run_cycle(self, cap=5):
        self.store.configure({'max_working_orders':cap})
        begin_execution_fixture(self.engine)
        self.engine.step()

    def test_unfilled_first_order_does_not_block_following_distinct_trades(self):
        self.run_cycle()
        self.assertEqual(len(self.broker.sent), 5)
        self.assertTrue(all(o['filled'] == 0 for o in self.store.orders()))
        self.assertEqual(self.store.control()['state'], 'manual')
        self.assertEqual(self.store.status()['current_plan']['next_index'], 5)
        self.engine.step()
        self.assertEqual(len(self.broker.sent), 5)
        # A later order fills while the first is still waiting: reuse only its slot.
        self.broker.fill_order(2)
        self.engine.step()
        self.assertEqual(len(self.broker.sent), 6)
        self.assertEqual(len(self.store.orders(active=True)), 5)
        self.assertEqual(next(o for o in self.store.orders() if o['ref']==self.broker.sent[0]['ref'])['filled'], 0)

    def test_one_slot_preserves_wait_for_each_order_option(self):
        self.run_cycle(cap=1)
        self.assertEqual(len(self.broker.sent), 1)
        self.broker.fill_order(0)
        self.engine.step()
        self.assertEqual(len(self.broker.sent), 2)

    def test_all_rows_submitted_keeps_cycle_active_until_every_order_resolves(self):
        self.broker.rows = self.broker.rows[:3]
        self.run_cycle()
        self.assertEqual(len(self.broker.sent), 3)
        self.assertEqual(self.store.status()['current_plan']['state'], 'active')
        for i in range(3): self.broker.fill_order(i)
        self.engine.step()
        self.assertEqual(self.store.status()['current_plan']['state'], 'completed')
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertEqual(len(self.broker.sent), 3)

    def test_aggregate_buys_and_fees_respect_cash_model_reserve_and_buffer(self):
        self.broker.data.update(nav=10000, cash=3500, settled_cash=3500, available_funds=3500)
        self.run_cycle()
        committed = sum(o['quantity']*o['limit_price']+o['estimated_fee'] for o in self.broker.sent)
        self.assertGreater(len(self.broker.sent), 1)
        self.assertLessEqual(committed, 3500-1000)
        self.assertGreater(committed, 3500-1000-100)
        self.assertAlmostEqual(self.store.buy_commitments(self.broker.account), committed)
        self.assertTrue(self.store.status()['current_plan']['blocked'])

    def test_partial_fill_and_cancel_request_retain_remaining_cash_and_slot(self):
        self.run_cycle(cap=2)
        self.broker.fill_order(0, quantity=10)
        self.engine.step()
        orders=self.store.orders(active=True)
        expected=sum((o['quantity']-o['filled'])*o['limit_price']+o['estimated_fee'] for o in orders)
        self.assertAlmostEqual(self.store.buy_commitments(self.broker.account), expected)
        self.broker.now += timedelta(seconds=121)
        self.engine.step()
        self.assertEqual(len(self.broker.cancelled), 2)
        self.assertTrue(all(o['state']=='CANCEL_REQUESTED' for o in self.store.orders(active=True)))
        self.engine.step()  # A still-Submitted broker receipt must not reset cancel tracking.
        self.assertEqual(len(self.broker.cancelled), 2)
        self.assertEqual(len(self.broker.sent), 2)
        self.assertAlmostEqual(self.store.buy_commitments(self.broker.account), expected)
        self.broker.data['orders'][1]['status']='Cancelled'
        self.engine.step()
        self.assertEqual(len(self.broker.sent), 3)
        self.assertEqual(len(self.store.orders(active=True)), 2)

    def test_open_commitments_count_toward_gross_daily_turnover(self):
        self.store.configure({'daily_turnover_pct':10})
        self.run_cycle()
        gross=sum(o['quantity']*o['limit_price'] for o in self.broker.sent)
        self.assertLessEqual(gross, self.broker.data['nav']*.1)
        self.assertAlmostEqual(self.store.daily_used(NOW), gross)
        self.assertTrue(self.store.status()['current_plan']['blocked'])

    def test_slow_blocked_quote_checks_do_not_starve_earlier_order_timeouts(self):
        original=self.broker.quote
        def slow_quote(item, data, *, trading_session='regular'):
            if item['symbol']!='STK1':
                self.broker.now += timedelta(seconds=25)
                raise TradingBlocked('Fresh real-time bid/ask receipt evidence unavailable')
            return original(item, data, trading_session=trading_session)
        self.broker.quote=slow_quote
        self.run_cycle()
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(self.broker.cancelled, [self.broker.sent[0]['ref']])
        self.assertEqual(self.store.orders(active=True)[0]['state'], 'CANCEL_REQUESTED')

    def test_timeouts_are_serviced_between_slow_submission_reconciliations(self):
        self.store.configure({'order_timeout_seconds':30})
        def network_delay(order): self.broker.now += timedelta(seconds=31)
        self.broker.after_submit=network_delay
        self.run_cycle()
        self.assertEqual(len(self.broker.sent), 5)
        self.assertEqual(set(self.broker.cancelled), {o['ref'] for o in self.broker.sent})
        self.assertTrue(all(o['state']=='CANCEL_REQUESTED' for o in self.store.orders(active=True)))

    def test_pending_sell_proceeds_never_fund_buys(self):
        self.broker.rows[0] = {**row(), 'symbol':'STK1', 'action':'Sell'}
        self.broker.data['positions']={'1':dict(conid=1, symbol='STK1', quantity=50)}
        self.broker.data.update(cash=1100, settled_cash=1100, available_funds=1100)
        self.run_cycle()
        self.assertEqual([o['side'] for o in self.broker.sent], ['SELL'])
        self.assertEqual(self.store.buy_commitments(self.broker.account), 0)

    def test_pause_between_submissions_stops_dispatch_without_overwriting_reason(self):
        self.broker.after_submit = lambda order: self.store.pause('Paused by user during dispatch.')
        self.run_cycle()
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(self.store.control()['reason'], 'Paused by user during dispatch.')
        self.assertEqual(self.store.status()['current_plan']['next_index'], 1)

    def control_during_cancellation(self, name, *, queue=False, fail=False, during_dispatch=False):
        expected=[]
        original=self.broker.cancel
        def cancel(order):
            if name == 'settings': self.store.configure({'max_working_orders':3})
            else: self.engine.command(name)
            if queue:
                self.store.change(lambda v:v.update(command=dict(name='reconcile',
                    revision=v['revision'], request_id='newer-sync')))
            expected.append(self.store.control())
            if fail: raise ValueError('Broker cancellation failed after control change.')
            return original(order)
        self.broker.cancel=cancel
        if during_dispatch:
            def delay(order): self.broker.now += timedelta(seconds=121)
            self.broker.after_submit=delay
            self.run_cycle(cap=1)
        else:
            self.run_cycle(cap=1)
            self.broker.now += timedelta(seconds=121)
            self.engine.step()
        self.assertEqual(len(expected), 1)
        current=self.store.control()
        for field in ('state','reason','revision','command','cancel_requested','settings'):
            self.assertEqual(current.get(field), expected[0].get(field), field)
        self.assertEqual(current['state'], 'paused')
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(len(self.store.orders(active=True)), 1)
        self.assertEqual(self.store.status()['current_plan']['next_index'], 1)

    def test_pause_during_timeout_cancellation_retains_newer_control(self):
        self.control_during_cancellation('pause')

    def test_stop_during_timeout_cancellation_retains_newer_control(self):
        self.control_during_cancellation('stop')

    def test_stop_during_timeout_cancellation_preserves_newer_queued_sync(self):
        self.control_during_cancellation('stop', queue=True)

    def test_cancellation_failure_cannot_overwrite_newer_stop_or_queued_sync(self):
        self.control_during_cancellation('stop', queue=True, fail=True)

    def test_cancellation_failure_during_dispatch_preserves_newer_stop(self):
        self.control_during_cancellation('stop', queue=True, fail=True, during_dispatch=True)

    def test_settings_change_during_timeout_cancellation_retains_newer_control(self):
        self.control_during_cancellation('settings')

    def test_cancellation_failure_without_newer_control_still_pauses(self):
        self.run_cycle(cap=1)
        self.broker.now += timedelta(seconds=121)
        def cancel(order): raise ValueError('Broker cancellation failed.')
        self.broker.cancel=cancel
        self.engine.step()
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertEqual(self.store.control()['reason'], 'Broker cancellation failed.')
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(len(self.store.orders(active=True)), 1)

    def test_pause_during_what_if_leaves_row_not_attempted(self):
        def pause(intent):
            if len(self.broker.sent)==1: self.store.pause('User pause while checking second order.')
        self.broker.before_preview = pause
        self.run_cycle()
        self.assertEqual(len(self.broker.sent), 1)
        plan=self.store.status()['current_plan']
        self.assertEqual(plan['next_index'], 1)
        self.assertEqual(plan['blocked'], [])
        self.assertEqual(self.store.control()['reason'], 'User pause while checking second order.')

    def test_stop_cancels_all_owned_orders_without_dispatch_or_early_release(self):
        self.run_cycle()
        reserved=self.store.buy_commitments(self.broker.account)
        self.engine.command('stop')
        self.engine.step()
        self.assertEqual(len(self.broker.cancelled), 5)
        self.assertEqual(len(self.broker.sent), 5)
        self.assertEqual(self.store.buy_commitments(self.broker.account), reserved)
        self.assertTrue(self.store.control()['cancel_requested'])
        for order in self.broker.data['orders']: order['status']='Cancelled'
        self.engine.step()
        self.assertFalse(self.store.control()['cancel_requested'])
        self.assertEqual(self.store.buy_commitments(self.broker.account), 0)
        self.assertEqual(len(self.broker.sent), 5)

    def test_reconnect_recovers_slots_and_restart_pauses_without_replay(self):
        self.run_cycle(cap=2)
        self.store=PaperStore(self.path)
        self.engine=PaperEngine(self.store, self.broker, clock=lambda:self.broker.now)
        self.engine.step()
        self.assertEqual(len(self.broker.sent), 2)
        self.broker.fill_order(1)
        self.engine.step()
        self.assertEqual(len(self.broker.sent), 3)
        reserved=self.store.buy_commitments(self.broker.account)
        self.engine.startup()
        self.engine.step()
        self.assertEqual(len(self.broker.sent), 3)
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertEqual(self.store.buy_commitments(self.broker.account), reserved)

    def test_uncertain_submission_blocks_all_later_orders_and_no_restart_replay(self):
        self.broker.fail_submit=True
        self.run_cycle()
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(self.store.orders()[0]['state'], 'UNCERTAIN')
        self.assertGreater(self.store.buy_commitments(self.broker.account), 0)
        self.engine.startup()
        self.engine.step()
        self.assertEqual(len(self.broker.sent), 1)

    def test_holdings_mismatch_still_stops_new_submissions(self):
        self.broker.after_submit=lambda order:self.broker.data['positions'].update({'99':dict(conid=99, quantity=1)})
        self.run_cycle()
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertIn('holdings changed', self.store.control()['reason'])

    def test_duplicate_contract_never_has_two_working_orders(self):
        self.broker.rows[1] = self.broker.rows[0]
        self.run_cycle()
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(self.store.control()['state'], 'paused')

    def test_working_limit_validation_and_legacy_default(self):
        for value in (0, 11, 1.5, True, float('nan')):
            with self.subTest(value=value), self.assertRaises(TradingBlocked):
                settings_patch(DEFAULTS, {'max_working_orders':value})
        self.assertEqual(settings_patch({}, {})['max_working_orders'], 5)
        self.assertEqual(settings_patch({}, {'max_working_orders':1})['max_working_orders'], 1)


if __name__ == '__main__': unittest.main()

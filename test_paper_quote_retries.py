"""Disposable paper journal, simulated market data, no live socket."""
import asyncio
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from ib_insync import Stock

import paper_execution as pe
from paper_preparation import Preparation, PreparationCancelled
from paper_sessions import automatic_session
from test_paper_broker import BrokerFixture
from test_paper_performance import ConcurrentIB
from test_paper_working_orders import WorkingBroker
from test_paper_execution import NOW, quote, row, begin_execution_fixture


class QuoteRetryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = pe.PaperStore(Path(temp.name) / 'journal.db')
        self.b = WorkingBroker()
        self.b.rows = [dict(self.b.rows[0], symbol=s) for s in ('BKNG','NU')]
        self.engine = pe.PaperEngine(self.store, self.b, clock=lambda:self.b.now)
        self.engine.startup()
        self.store.configure(dict(schedule_mode='manual', daily_turnover_pct=100))
        self.failures = 1
        self.reads, self.estimates = [], []
        self.b.before_preview = lambda intent:self.estimates.append(intent['symbol'])
        self.b.quote = self.price
        self.b.pump = self.advance_clock
        self.fields = dict(trading_session='regular', session_allowed=True,
                           session_start=quote()['session_start'], session_end=quote()['session_end'])

    def advance_clock(self, seconds):
        self.b.now += timedelta(seconds=seconds)

    def price(self, item, data, *, trading_session='regular', fresh=False):
        symbol = item['symbol']
        self.reads.append((symbol, fresh))
        if symbol == 'BKNG' and self.failures:
            self.failures -= 1
            raise pe.MissingQuote('missing sides: bid,ask', 1, self.fields)
        return quote(symbol=symbol, conid=1 if symbol=='BKNG' else 2,
                     observed_at=self.b.now.isoformat(), **self.fields)

    def execute(self):
        begin_execution_fixture(self.engine)
        self.engine.step()

    def tick(self, seconds=2):
        self.advance_clock(seconds)
        self.engine.step()

    def plan(self):
        return self.store.status()['current_plan']

    def test_defaults_and_bounds(self):
        for key,default,low,high in [('quote_retries',3,0,5),('quote_retry_seconds',2,1,10),
                                     ('quote_timeout_seconds',5,1,10)]:
            self.assertEqual(pe.DEFAULTS[key], default)
            for value in (True,low-1,high+1,1.5,float('nan')):
                with self.subTest(key=key,value=value), self.assertRaises(pe.TradingBlocked):
                    pe.settings_patch(pe.DEFAULTS,{key:value})

    def test_preview_other_rows_first_and_only_one_result_per_row(self):
        self.engine.command('preview')
        self.assertEqual(self.reads, [('BKNG',False),('NU',False),('BKNG',True)])
        self.assertEqual(self.estimates, ['NU','BKNG'])
        self.assertEqual(self.b.now, NOW + timedelta(seconds=2))
        self.assertEqual([r['row_index'] for r in self.plan()['preview_results']], [0,1])
        self.assertFalse(self.plan()['blocked'])
        self.assertFalse(self.store.orders())
        self.assertFalse(self.b.sent)

    def test_execution_does_not_hold_nu_or_replay_it_when_bkng_recovers(self):
        self.execute()
        self.assertEqual([o['symbol'] for o in self.b.sent], ['NU'])
        self.assertFalse(self.plan()['spread_retries'])
        self.assertEqual(self.plan()['quote_retries'][0]['quote_attempts'], 1)
        self.b.fill_order(0)
        self.tick(1)
        self.assertEqual(len(self.reads), 2)
        self.tick(1)
        self.assertEqual(self.reads[-1], ('BKNG', True))
        self.assertEqual(self.estimates, ['NU','BKNG'])
        self.assertEqual([o['row_index'] for o in self.b.sent], [1,0])
        self.b.fill_order(1)
        self.tick()
        self.assertEqual(self.plan()['state'], 'completed')
        self.assertEqual(len(self.b.sent), 2)

    def _slow_plan(self, mode):
        self.b.rows = self.b.rows[:1] + [dict(self.b.rows[1], symbol=f'STK{i}') for i in range(2, 10)]
        self.store.configure({'max_order_pct': 1})
        def pricing(item, data, **options):
            if item['symbol'] == 'BKNG':
                return self.price(item, data, **options)
            return quote(conid=int(item['symbol'][3:]), symbol=item['symbol'], observed_at=self.b.now.isoformat())
        def estimate(intent):
            self.estimates.append(intent['symbol'])
            self.advance_clock(5)
        self.b.quote = pricing
        self.b.before_preview = estimate
        self.b.after_submit = lambda intent:self.b.fill_order(len(self.b.sent)-1)
        if mode == 'run': begin_execution_fixture(self.engine)
        else: self.engine.command(mode, account=self.b.account)
        if mode == 'run':
            self.engine.step()
        self.assertEqual(self.reads, [('BKNG',False), ('BKNG',True)])
        self.assertEqual(self.estimates[:2], ['STK2','BKNG'])
        self.assertFalse(self.plan()['blocked'])

    def test_preview_services_due_quote_between_slow_commission_checks(self):
        self._slow_plan('preview')
        self.assertEqual([r['row_index'] for r in self.plan()['preview_results']], list(range(9)))
        self.assertFalse(self.b.sent)

    def test_execution_services_due_quote_without_advancing_first_pass_cursor(self):
        self._slow_plan('run')
        self.assertEqual([o['row_index'] for o in self.b.sent], [1,0,2,3,4,5,6,7,8])

    def test_execution_exhaustion_and_no_auto_rearm(self):
        self.failures = 10
        self.b.rows = self.b.rows[:1]
        self.execute()
        for _ in range(5): self.tick()
        self.assertEqual(len(self.reads), 4)
        self.assertIn('3 retries', self.plan()['blocked'][0]['reason'])
        self.assertIn('missing sides', self.plan()['blocked'][0]['reason'])
        self.assertFalse(self.store.orders())

    def test_preview_shares_initial_acquisition_budget(self):
        self.b.rows = [dict(self.b.rows[0],quote_attempts=2)]
        self.failures = 10
        self.engine.command('preview')
        self.assertEqual(len(self.reads),2)
        self.assertEqual(len(self.plan()['preview_results']),1)
        self.assertIn('3 retries',self.plan()['blocked'][0]['reason'])
        self.assertFalse(self.b.sent)

    def test_disabled_means_no_second_request(self):
        self.store.configure({'quote_retries':0})
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.assertFalse(self.plan()['quote_retries'])
        self.assertEqual(len(self.reads),1)
        self.assertIn('missing sides',self.plan()['blocked'][0]['reason'])

    def test_pause_discards_wait(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.engine.command('pause')
        self.tick()
        self.assertFalse(self.b.sent)
        self.assertEqual(len(self.reads),1)
        self.assertEqual(self.plan()['state'],'abandoned')

    def test_preview_pause_during_wait_cannot_finish_or_submit(self):
        self.b.rows = self.b.rows[:1]
        self.b.pump = lambda seconds:self.engine.command('pause')
        with self.assertRaises(pe.PreparationSuperseded):
            self.engine.command('preview')
        self.assertEqual(self.plan()['preview_status'],'incomplete')
        self.assertFalse(self.b.sent)
        self.assertEqual(len(self.reads),1)

    def test_no_late_catch_up_after_sleep(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.assertEqual(self.engine.next_quote_due, NOW + timedelta(seconds=2))
        self.tick(32)
        self.assertEqual(len(self.reads),1)
        self.assertFalse(self.b.sent)
        self.assertIn('expired',self.plan()['blocked'][0]['reason'])

    def test_preview_long_wait_cannot_renew_expired_window(self):
        self.b.rows = self.b.rows[:1]
        self.failures = 5
        def delayed(*args, **kwargs):
            if kwargs.get('fresh'): self.advance_clock(30)
            return self.price(*args, **kwargs)
        self.b.quote = delayed
        self.engine.command('preview')
        self.assertEqual(len(self.reads),2)
        self.assertIn('expired',self.plan()['blocked'][0]['reason'])
        self.assertFalse(self.b.sent)

    def test_missing_side_inside_spread_wait_cannot_extend_deadline(self):
        self.store.configure(dict(spread_retries=2,spread_retry_minutes=1))
        self.b.rows = self.b.rows[:1]
        self.failures = 0
        self.b.quote = lambda *a,**kw:dict(self.price(*a,**kw),bid=99.5,ask=100.5)
        self.execute()
        self.b.quote = self.price
        self.failures = 1
        self.tick(119)
        self.assertFalse(self.plan()['quote_retries'])
        self.assertIn('expired',self.plan()['blocked'][0]['reason'])
        self.assertFalse(self.store.orders())

    def test_quote_then_spread_does_not_restore_quote_budget(self):
        self.store.configure(dict(quote_retries=1,spread_retries=1,spread_retry_minutes=1))
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.b.quote = lambda *a,**kw:dict(self.price(*a,**kw),bid=99.5,ask=100.5)
        self.tick()
        self.assertEqual(self.plan()['spread_retries'][0]['quote_attempts'],1)
        self.b.quote = self.price
        self.failures = 1
        self.tick(60)
        self.assertFalse(self.plan()['quote_retries'])
        self.assertIn('after 1 retry',self.plan()['blocked'][0]['reason'])
        self.assertFalse(self.b.sent)

    def test_snapshot_timeout_then_missing_quote_preserves_original_snapshot_budget(self):
        self.store.configure(dict(snapshot_retries=1))
        self.b.rows = self.b.rows[:1]
        self.failures = 0
        original = self.b.snapshot
        def timeout():
            self.b.snapshot = original
            raise TimeoutError()
        self.b.before_preview = lambda intent:setattr(self.b,'snapshot',timeout)
        self.b.reconnect_for_snapshot = Mock(side_effect=lambda:setattr(self,'failures',1))
        self.engine._wait_for_snapshot = lambda seconds,revision:self.advance_clock(seconds)
        self.execute()
        self.assertEqual(self.plan()['quote_retries'][0]['snapshot_attempts'],1)
        self.tick()
        self.b.reconnect_for_snapshot.assert_called_once()
        self.assertIn('exhausted',self.plan()['interruption_reason'])
        self.assertFalse(self.store.orders())

    def _snapshot_binding_change(self, cross_open):
        self.b.rows = self.b.rows[:1]
        if cross_open:
            self.b.now = NOW.replace(hour=14, minute=29, second=50)
        plan = self.b.plan
        self.b.plan = lambda *a,**kw:dict(plan(*a,**kw), observed_at=self.b.now.isoformat())
        def pricing(item, data, **options):
            mode, window = automatic_session('20261216:0930-20261216:1600',
                '20261216:0400-20261216:2000', 'America/New_York', self.b.now)
            fields = dict(trading_session=mode, session_start=window[0].isoformat(),
                          session_end=window[1].isoformat(), session_allowed=True)
            conid = 1 if cross_open or not self.reads else 2
            self.reads.append((conid, mode))
            if len(self.reads) == 2:
                raise pe.MissingQuote('missing sides: bid,ask', conid, fields)
            return quote(symbol='BKNG', conid=conid, observed_at=self.b.now.isoformat(),
                         regular_hours=mode=='regular', **fields)
        snapshot = self.b.snapshot
        def read():
            if len(self.reads) == 1 and not self.b.reconnect_for_snapshot.called:
                self.advance_clock(15)
                raise TimeoutError()
            return snapshot()
        self.b.quote = pricing
        self.b.snapshot = read
        self.b.reconnect_for_snapshot = Mock()
        self.engine._wait_for_snapshot = lambda seconds,revision:self.advance_clock(seconds)
        self.execute()
        self.tick()
        self.b.reconnect_for_snapshot.assert_called_once()
        self.assertFalse(self.b.sent)
        self.assertFalse(self.plan()['quote_retries'])
        self.assertIn('Contract or session changed', self.plan()['interruption_reason'])

    def test_missing_quote_after_reconnect_cannot_switch_to_regular_hours(self):
        self._snapshot_binding_change(cross_open=True)
        self.assertEqual(self.reads, [(1,'extended'), (1,'regular')])

    def test_missing_quote_after_reconnect_cannot_switch_contract(self):
        self._snapshot_binding_change(cross_open=False)
        self.assertEqual(self.reads, [(1,'regular'), (2,'regular')])

    def test_new_controls_and_restart_never_rearm(self):
        self.b.rows = self.b.rows[:1]
        for stop in (lambda:self.engine.command('stop'),self.engine.startup,
                     lambda:self.store.configure({'quote_retries':0})):
            self.failures = 1
            self.execute()
            self.assertTrue(self.plan()['quote_retries'])
            stop()
            self.tick()
            self.assertEqual(self.plan()['state'],'abandoned')
            self.assertFalse(self.b.sent)

    def test_auto_manual_extended_session_retry_keeps_extended_checks(self):
        self.b.rows = self.b.rows[:1]
        self.fields.update(trading_session='extended',regular_hours=False)
        self.execute()
        self.assertEqual(self.plan()['quote_retries'][0]['trading_session'],'extended')
        self.b.quote = lambda *a,**kw:dict(self.price(*a,**kw),bid=99.5,ask=100.5)
        self.tick()
        self.assertIn('spread',self.plan()['blocked'][0]['reason'])
        self.assertFalse(self.plan()['spread_retries'])
        self.assertFalse(self.b.sent)

    def test_changed_fingerprint_requires_a_new_plan(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.b.hash = 'changed'
        self.tick()
        self.assertEqual(self.plan()['state'],'abandoned')
        self.assertFalse(self.b.sent)

    def test_stop_during_retry_does_not_start_a_commission_request(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        def stop(*args, **kwargs):
            self.engine.command('stop')
            return self.price(*args, **kwargs)
        self.b.quote = stop
        self.tick()
        self.assertFalse(self.estimates)
        self.assertFalse(self.store.orders())
        self.assertTrue(self.store.control()['cancel_requested'])

    def test_wrong_contract_and_stale_ticks_are_blocked(self):
        self.b.rows = self.b.rows[:1]
        for change in (dict(conid=44),dict(observed_at=NOW.isoformat()),dict(halted=True),dict(live=False)):
            self.failures = 1
            self.b.quote = self.price
            self.execute()
            self.b.quote = lambda *a,**kw:dict(self.price(*a,**kw),**change)
            self.tick()
            self.assertFalse(self.b.sent)
            self.assertFalse(self.plan()['quote_retries'])
            self.assertEqual(len(self.plan()['blocked']),1)

    def test_changed_session_cannot_submit(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.fields.update(trading_session='extended')
        self.tick()
        self.assertFalse(self.estimates)
        self.assertFalse(self.b.sent)

    def test_changed_cash_rechecked_on_recovery(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.b.data.update(cash=0,settled_cash=0,available_funds=0)
        self.tick()
        self.assertFalse(self.b.sent)
        self.assertIn('minimum', self.plan()['blocked'][0]['reason'])

    def test_no_retry_of_commission_failure_or_similarly_worded_error(self):
        self.b.quote = Mock(side_effect=ValueError('Fresh real-time bid/ask receipt evidence unavailable'))
        self.execute()
        self.assertFalse(self.plan()['quote_retries'])
        self.assertEqual(len(self.plan()['blocked']),2)
        self.b.quote = self.price
        self.failures = 0
        self.b.preview_order = Mock(side_effect=ValueError('missing sides: bid'))
        self.execute()
        self.assertFalse(self.plan()['quote_retries'])
        self.assertFalse(self.b.sent)

    def test_no_retry_after_ambiguous_submission(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.b.fail_submit = True
        self.tick()
        self.tick()
        self.assertEqual(len(self.b.sent),1)
        self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')


class StreamTests(BrokerFixture):
    def setUp(self):
        super().setUp()
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.addCleanup(self.loop.close)
        self.addCleanup(asyncio.set_event_loop, None)
        self.ib = ConcurrentIB()
        with patch('ib_insync.IB', return_value=self.ib):
            self.b = self.broker()
        self.b.QUOTE_TIMEOUT_SECONDS = .06
        self.snapshot = dict(account='DU123',positions={})
        self.requests = []
        original = self.ib.reqMktData
        def request(c,*args):
            ticker = original(c,*args)
            self.requests.append(ticker)
            if c.symbol=='S00' and not any(t.contract.symbol=='S00' for t in self.requests[:-1]):
                # The first stream never produces an eligible receipt.
                self.ib.live_streams.pop(c.conId)
            return ticker
        self.ib.reqMktData = request
        self.progress = []
        self.p = Preparation(self.progress.append, quote_retries=1, quote_retry_seconds=.02)
        session = dict(trading_session='regular', session_allowed=True, regular_hours=True,
                       session_start='2000-01-01T00:00:00+00:00', session_end='2100-01-01T00:00:00+00:00')
        self.b._session_fields = Mock(return_value=session)

    def test_universe_releases_slot_and_opens_new_stream_before_allocation(self):
        self.b.PREPARATION_CONCURRENCY = 1
        with self.b.preparation(self.p):
            quotes,_,blocked = self.loop.run_until_complete(
                self.b._collect_universe(['S00','S01'],self.snapshot,{}))
        self.assertEqual(blocked,{})
        self.assertEqual(set(quotes),{'S00','S01'})
        self.assertEqual([t.contract.symbol for t in self.requests],['S00','S01','S00'])
        self.assertIsNot(self.requests[0],self.requests[2])
        self.assertEqual(self.p.quote_attempts,{'S00':1})
        self.assertTrue(any(x.get('quote_waits') for x in self.progress))
        self.assertFalse(self.ib.live_streams)
        self.assertEqual(len(self.ib.pendingTickersEvent),0)

    def test_warm_failure_is_typed_and_retry_bypasses_cached_failure(self):
        self.b._contracts[1000] = self.ib.detail(Stock('S00','SMART','USD')).contract
        item = dict(symbol='S00',execution_contract={'conid':1000})
        self.b.refresh_quotes([item],self.snapshot)
        with self.assertRaises(pe.MissingQuote):
            self.b.quote(item,self.snapshot)
        self.assertEqual(len(self.requests),1)
        self.assertTrue(self.b.quote(item,self.snapshot,fresh=True)['live'])
        self.assertEqual(len(self.requests),2)
        self.assertFalse(self.ib.live_streams)

    def test_unconsumed_miss_survives_snapshot_reconnect(self):
        self.b._contracts[1000] = self.ib.detail(Stock('S00','SMART','USD')).contract
        item = dict(symbol='S00', execution_contract={'conid':1000})
        self.b.refresh_quotes([item], self.snapshot)
        replacement = ConcurrentIB()
        with patch('ib_insync.IB', return_value=replacement):
            self.b.reconnect_for_snapshot()
        self.b.refresh_quotes([item], self.snapshot)
        with self.assertRaises(pe.MissingQuote):
            self.b.quote(item, self.snapshot)
        self.assertEqual(replacement.stream_calls, 0)

    def test_new_preparation_discards_unconsumed_misses(self):
        self.b._contracts[1000] = self.ib.detail(Stock('S00','SMART','USD')).contract
        item = dict(symbol='S00', execution_contract={'conid':1000})
        self.b.refresh_quotes([item], self.snapshot)
        with self.b.preparation(self.p):
            self.b.refresh_quotes([item], self.snapshot)
            self.assertTrue(self.b.quote(item, self.snapshot)['live'])
        self.assertEqual(len(self.requests), 2)

    def _release_only_slot(self, retries, elapsed=5):
        broker = WorkingBroker()
        broker.account = broker.data['account'] = 'DU123'
        broker.rows = []
        for symbol in ('S01','S00'):
            c = self.ib.detail(Stock(symbol,'SMART','USD')).contract
            self.b._contracts[c.conId] = c
            broker.rows.append(dict(row(), symbol=symbol, execution_contract={'conid':c.conId,'symbol':symbol}))
        broker.quote = self.b.quote
        broker.refresh_quotes = self.b.refresh_quotes
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = pe.PaperStore(Path(temp.name)/'journal.db')
        engine = pe.PaperEngine(store, broker, clock=lambda:broker.now)
        engine.startup()
        store.configure(dict(schedule_mode='manual', max_working_orders=1, quote_retries=retries,
                             quote_retry_seconds=10, daily_turnover_pct=100))
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return broker.now
        for target, value in [('test_paper_broker.datetime',Clock), ('test_paper_performance.datetime',Clock),
                              ('paper_broker.utcnow',lambda:broker.now)]:
            mock = patch(target, value)
            mock.start()
            self.addCleanup(mock.stop)
        begin_execution_fixture(engine)
        engine.step()
        self.assertEqual([o['symbol'] for o in broker.sent], ['S01'])
        self.assertEqual([t.contract.symbol for t in self.requests], ['S01','S00'])
        broker.fill_order(0)
        broker.now += timedelta(seconds=elapsed)
        engine.step()
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(len(broker.sent), 1)
        return engine, broker, store

    def test_full_slot_does_not_bypass_disabled_retries_on_next_pass(self):
        _, _, store = self._release_only_slot(0)
        plan = store.status()['current_plan']
        self.assertFalse(plan['quote_retries'])
        self.assertIn('missing sides', plan['blocked'][0]['reason'])

    def test_full_slot_preserves_retry_delay_and_attempt_count(self):
        engine, broker, store = self._release_only_slot(1)
        wait = store.status()['current_plan']['quote_retries'][0]
        self.assertEqual(pe.date(wait['retry_at']), NOW + timedelta(seconds=10))
        broker.now += timedelta(seconds=5)
        engine.step()
        self.assertEqual([t.contract.symbol for t in self.requests], ['S01','S00','S00'])
        self.assertEqual([o['symbol'] for o in broker.sent], ['S01','S00'])
        self.assertEqual(store.status()['current_plan']['checks']['1']['quote_attempts'], 1)

    def test_full_slot_cannot_restart_an_expired_retry_window(self):
        _, _, store = self._release_only_slot(1, elapsed=40)
        self.assertIn('expired', store.status()['current_plan']['blocked'][0]['reason'])

    def test_cancel_during_universe_backoff_drains_streams(self):
        self.p.quote_retry_seconds = 3
        self.p.cancelled = lambda:bool(self.p.quote_attempts)
        with self.b.preparation(self.p), self.assertRaises(PreparationCancelled):
            self.loop.run_until_complete(self.b._collect_universe(['S00'],self.snapshot,{}))
        self.assertEqual(len(self.requests),1)
        self.assertFalse(self.ib.live_streams)
        self.assertFalse(self.ib.calls.count(('place',)))

    def test_one_side_only_times_out_and_never_combines_receipts(self):
        original = self.ib.reqMktData
        def one_side(c,*args):
            ticker = original(c,*args)
            self.ib.live_streams.pop(c.conId,None)
            def deliver():
                from types import SimpleNamespace
                from paper_broker import utcnow
                ticker.halted = 0
                ticker.ticks = [SimpleNamespace(tickType=len(self.requests),price=100,size=1,time=utcnow())]
                self.ib.pendingTickersEvent.emit([ticker])
            self.loop.call_soon(deliver)
            return ticker
        self.ib.reqMktData = one_side
        with self.b.preparation(self.p):
            quotes,_,blocked = self.loop.run_until_complete(self.b._collect_universe(['S00'],self.snapshot,{}))
        self.assertFalse(quotes)
        self.assertEqual(len(self.requests),2)
        self.assertIn('missing sides: bid',blocked['S00'])
        self.assertIn('after 1 retry',blocked['S00'])
        self.assertFalse(self.ib.live_streams)

    def test_delayed_data_and_halts_do_not_schedule_retries(self):
        original = self.ib.reqMktData
        def request(c,*args):
            ticker = original(c,*args)
            self.ib.live_streams.pop(c.conId,None)
            if c.symbol=='S00': ticker.marketDataType=3
            else: ticker.halted=1
            return ticker
        self.ib.reqMktData = request
        with self.b.preparation(self.p):
            quotes,_,blocked = self.loop.run_until_complete(self.b._collect_universe(['S00','S01'],self.snapshot,{}))
        self.assertEqual(len(blocked),2)
        self.assertFalse(quotes)
        self.assertEqual(len(self.requests),2)
        self.assertFalse(self.p.quote_attempts)

    def test_timeout_setting_stays_separate_from_freshness(self):
        with self.b.preparation(Preparation(quote_timeout_seconds=8,max_quote_age_seconds=2)):
            self.assertEqual(self.b.QUOTE_TIMEOUT_SECONDS,8)
            self.assertEqual(self.b._quote_age_limit,2)

    def test_expired_quote_retry_stops_at_broker_boundary(self):
        from paper_broker import utcnow
        broker = self.broker()
        intent = dict(self.intent(),quote_expires_at=utcnow().isoformat())
        with patch.object(broker,'_permission'), patch.object(broker,'_intent',return_value=(self.ib.contract,None)):
            with self.assertRaisesRegex(pe.OrderNotSubmitted,'Live quote retry window expired'):
                broker.submit(intent)
        self.assertFalse(self.ib.calls.count(('place',)))

import asyncio
import json
import threading
from datetime import datetime, timezone
from types import SimpleNamespace as N
from unittest import mock

from ib_insync import Stock, Ticker
from test_paper_broker import BrokerFixture, FakeIB
from paper_preparation import Preparation, PreparationCancelled


class ConcurrentIB(FakeIB):
    def __init__(self):
        super().__init__()
        self.details_calls = 0
        self.rule_calls = 0
        self.stream_calls = 0
        self.live_streams = {}
        self.peak_streams = 0
        self.no_halt = set()
        self.delay = .01
        self.request_threads = []
        self.prices = {}

    def detail(self, c):
        symbol = c.symbol or f'S{c.conId - 1000:02}'
        contract = Stock(symbol, 'SMART', 'USD', conId=1000 + int(symbol[1:]))
        return N(contract=contract, validExchanges='SMART', marketRuleIds='26',
                 liquidHours='20261221:0000-20261221:2359', timeZoneId='UTC')

    def reqContractDetails(self, c):
        self.request_threads.append(threading.get_ident())
        self.details_calls += 1
        return [self.detail(c)]

    async def reqContractDetailsAsync(self, c):
        await asyncio.sleep(self.delay)
        return self.reqContractDetails(c)

    def reqMarketRule(self, rule):
        self.rule_calls += 1
        return [N(lowEdge=0, increment=.01)]

    async def reqMarketRuleAsync(self, rule):
        await asyncio.sleep(self.delay)
        return self.reqMarketRule(rule)

    def reqMktData(self, c, *args):
        self.stream_calls += 1
        ticker = Ticker(contract=c, marketDataType=1, halted=float('nan'))
        self.ticker = ticker
        self.invalid_ticks = False
        self.ticker2ReqId['mktData'][ticker] = 100 + self.stream_calls
        self.live_streams[c.conId] = ticker
        self.peak_streams = max(self.peak_streams, len(self.live_streams))
        def deliver():
            if self.live_streams.get(c.conId) is not ticker: return
            ticker.halted = float('nan') if c.symbol in self.no_halt else 0
            bid,ask=self.prices.get(c.symbol,(100,100.1))
            ticker.ticks = [N(tickType=t, price=p, size=1, time=datetime.now(timezone.utc))
                            for t,p in [(1,bid),(2,ask)]]
            self.pendingTickersEvent.emit([ticker])
        try: asyncio.get_running_loop().call_later(self.delay, deliver)
        except RuntimeError: pass
        return ticker

    def cancelMktData(self, c):
        self.live_streams.pop(c.conId, None)
        super().cancelMktData(c)

    def sleep(self, seconds):
        if hasattr(self, 'ticker') and self.ticker.contract.symbol not in self.no_halt:
            self.ticker.halted = 0
        super().sleep(seconds)


class PerformanceTests(BrokerFixture):
    def setUp(self):
        super().setUp()
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.addCleanup(self.loop.close)
        self.addCleanup(asyncio.set_event_loop, None)

    def prepared(self, cancelled=lambda:False):
        b = self.broker()
        b.ib = self.ib = ConcurrentIB()
        progress = []
        p = Preparation(progress.append, cancelled, max_quote_age_seconds=10)
        return b,p,progress

    def collect(self,b,n=12):
        return self.loop.run_until_complete(b._collect_universe([f'S{i:02}' for i in range(n)],
                           {'account':'DU123','positions':{}}, {}))

    def test_collection_overlaps_waits_with_six_stream_limit_and_one_shared_rule(self):
        b,p,progress = self.prepared()
        with b.preparation(p):
            quotes,contracts,blocked = self.collect(b)
            self.assertEqual(len(quotes),12)
            self.assertEqual(blocked,{})
            self.assertGreater(self.ib.peak_streams,1)
            self.assertLessEqual(self.ib.peak_streams,6)
            self.assertEqual(self.ib.details_calls,12)
            self.assertEqual(self.ib.rule_calls,1)
            self.assertEqual(set(self.ib.request_threads),{b._owner})
            self.assertEqual(contracts['S00']['conid'],1000)
        self.assertEqual(self.ib.live_streams,{})
        self.assertEqual(progress[-1]['completed'],12)

    def test_monitoring_keeps_concurrent_quote_collection_and_awaited_timings(self):
        import system_monitor as sm
        b,p,_=self.prepared()
        recorder=sm.Recorder()
        with mock.patch.object(sm,'recorder',recorder):
            sm.attach_broker(self.ib,'paper-execution')
            with sm.request('JOB','/api/paper-trading/preview') as trace:
                with b.preparation(p): quotes,_,blocked=self.collect(b,4)
                recorder.finish(trace,200)
            result=recorder.snapshot(1)['recent'][0]
        self.assertEqual(len(quotes),4)
        self.assertEqual(blocked,{})
        self.assertEqual(result['counters']['fresh_quotes'],4)
        self.assertEqual(len([s for s in result['spans'] if s['name']=='tws.quotes' and s['parent_id'] is None]),4)
        self.assertTrue(all(s['duration_ms'] is not None for s in result['spans']))
        self.assertGreater(self.ib.peak_streams,1)
        self.assertLessEqual(self.ib.peak_streams,6)
        self.assertEqual(self.ib.rule_calls,1)

    def test_fresh_proof_and_metadata_reused_only_within_this_preparation(self):
        b,p,_ = self.prepared()
        row={'symbol':'S00','execution_contract':{'conid':1000}}
        snap={'account':'DU123','positions':{}}
        with b.preparation(p):
            self.collect(b,1)
            b.quote(row,snap)
            self.assertEqual(self.ib.stream_calls,1)
            self.assertEqual(self.ib.details_calls,1)
            b._quote_evidence[1000]['observed_at']='2020-01-01T00:00:00+00:00'
            b.quote(row,snap)
            self.assertEqual(self.ib.stream_calls,2)
        with b.preparation(Preparation()):
            b.quote(row,snap)
            self.assertEqual(self.ib.stream_calls,3)
            self.assertEqual(self.ib.details_calls,2)

    def test_unknown_halt_remains_blocked_while_other_symbols_complete(self):
        b,p,_ = self.prepared();self.ib.no_halt={'S00'}
        with b.preparation(p), mock.patch.object(b,'QUOTE_TIMEOUT_SECONDS',.08):
            quotes,_,blocked = self.collect(b,4)
        self.assertEqual(set(quotes),{'S01','S02','S03'})
        self.assertIn('Halt status',blocked['S00'])
        self.assertEqual(self.ib.live_streams,{})

    def test_cancellation_drains_pending_tasks_and_subscriptions(self):
        cancelled=[False]
        b,p,_=self.prepared(lambda:cancelled[0]);self.ib.no_halt={f'S{i:02}' for i in range(12)}
        async def run():
            asyncio.get_running_loop().call_later(.04,lambda:cancelled.__setitem__(0,True))
            return await b._collect_universe([f'S{i:02}' for i in range(12)],{'account':'DU123','positions':{}},{})
        with b.preparation(p), self.assertRaises(PreparationCancelled): self.loop.run_until_complete(run())
        self.assertEqual(self.ib.live_streams,{})
        self.assertEqual(len(self.ib.errorEvent),0)
        self.assertEqual(len(self.ib.pendingTickersEvent),0)

    def test_failed_rule_is_not_cached_for_later_symbols(self):
        b,p,_=self.prepared();b.PREPARATION_CONCURRENCY=1
        original=self.ib.reqMarketRuleAsync;attempts=[]
        async def transient(rule):
            attempts.append(rule)
            return None if len(attempts)==1 else await original(rule)
        self.ib.reqMarketRuleAsync=transient
        with b.preparation(p): quotes,_,blocked=self.collect(b,2)
        self.assertIn('S00',blocked)
        self.assertEqual(set(quotes),{'S01'})
        self.assertEqual(len(attempts),2)

    def test_scoped_subscription_rejection_does_not_block_other_concurrent_symbols(self):
        b,p,_=self.prepared();original=self.ib.reqMktData
        def request(c,*args):
            ticker=original(c,*args)
            if c.symbol=='S00':
                req=self.ib.ticker2ReqId['mktData'][ticker]
                asyncio.get_running_loop().call_soon(self.ib.errorEvent.emit,req,2186,'API entitlement unavailable',c)
            return ticker
        self.ib.reqMktData=request
        with b.preparation(p): quotes,_,blocked=self.collect(b,6)
        self.assertEqual(set(quotes),{f'S{i:02}' for i in range(1,6)})
        self.assertIn('2186',blocked['S00'])
        self.assertEqual(self.ib.live_streams,{})

    def test_finished_timing_does_not_continue_increasing(self):
        with mock.patch('paper_preparation.time.monotonic',return_value=10) as clock:
            p=Preparation();p.begin('market_data',1)
            clock.return_value=12;p.advance();p.finish()
            clock.return_value=20
            self.assertEqual(p.summary()['elapsed_seconds'],2)
            self.assertEqual(p.summary()['timings_ms']['market_data'],2000)

    def test_rule_increment_matches_quote_after_market_rule_wait(self):
        b,p,_=self.prepared();self.ib.prices={'S00':(199.98,199.99)}
        async def rules(rule):
            ticker=self.ib.live_streams[1000]
            ticker.ticks=[N(tickType=t,price=v,size=1,time=datetime.now(timezone.utc))
                          for t,v in [(1,200.01),(2,200.02)]]
            self.ib.pendingTickersEvent.emit([ticker])
            await asyncio.sleep(0)
            return [N(lowEdge=0,increment=.01),N(lowEdge=200,increment=.05)]
        self.ib.reqMarketRuleAsync=rules
        with b.preparation(p): quotes,_,blocked=self.collect(b,1)
        self.assertEqual(blocked,{})
        self.assertEqual(quotes['S00']['ask'],200.02)
        self.assertEqual(quotes['S00']['min_tick'],.05)

    def test_side_withdrawn_during_rule_wait_cannot_reuse_an_earlier_price(self):
        b,p,_=self.prepared()
        async def rules(rule):
            ticker=self.ib.live_streams[1000]
            ticker.ticks=[N(tickType=2,price=-1,size=0,time=datetime.now(timezone.utc))]
            self.ib.pendingTickersEvent.emit([ticker])
            await asyncio.sleep(0)
            return [N(lowEdge=0,increment=.01)]
        self.ib.reqMarketRuleAsync=rules
        with b.preparation(p): quotes,_,blocked=self.collect(b,1)
        self.assertEqual(quotes,{})
        self.assertIn('bid/ask',blocked['S00'])


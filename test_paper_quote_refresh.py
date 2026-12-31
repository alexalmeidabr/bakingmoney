import asyncio
from datetime import datetime, timedelta, timezone
import itertools
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch

from ib_insync import IB, Stock
from ib_insync.decoder import Decoder
from paper_broker import PaperBroker, utcnow
from paper_execution import PaperEngine, PaperStore
from paper_ib_compat import execution_clock, install_execution_clock
from test_paper_broker import BrokerFixture
from test_paper_execution import FakeBroker, NOW, begin_execution_fixture
import test_paper_performance as performance


class NativeReceiptTests(unittest.TestCase):
    def setUp(self):
        self.loop=asyncio.new_event_loop();asyncio.set_event_loop(self.loop)
        self.addCleanup(self.loop.close);self.addCleanup(asyncio.set_event_loop,None)
        self.ib=IB();self.w=self.ib.wrapper;self.c=Stock('TEST','SMART','USD',conId=999)
        self.ids=itertools.count(100)
        self.ib.reqMarketDataType=lambda value:None
        self.ib.reqMktData=lambda c,*args:self.w.startTicker(next(self.ids),c,'mktData')
        self.ib.cancelMktData=lambda c:self.w.endTicker(self.w.tickers[id(c)],'mktData')
        self.b=PaperBroker.__new__(PaperBroker)
        self.b.ib=self.ib;self.b._preparation=None;self.b._quote_evidence={}
        self.b._refresh_cancelled=lambda:False

    def deliver(self, stream, bid=100, ask=100.1, data_type=1):
        ticker=stream.ticker;ticker.marketDataType=data_type;ticker.halted=0
        request=self.w.ticker2ReqId['mktData'][ticker]
        self.w.lastTime=utcnow()
        self.w.priceSizeTick(request,1,bid,10);self.w.priceSizeTick(request,2,ask,10)
        self.ib.pendingTickersEvent.emit([ticker])

    def test_unchanged_real_sdk_callbacks_are_receipts_on_a_repeated_subscription(self):
        prior=self.w.startTicker(99,self.c,'mktData');self.w.lastTime=utcnow()
        self.w.priceSizeTick(99,1,100,10);self.w.priceSizeTick(99,2,100.1,10)
        self.w.endTicker(prior,'mktData');prior.ticks.clear()
        with self.b._quote_stream(self.c) as stream:
            self.assertIsNot(stream.ticker,prior)
            self.deliver(stream)
            self.assertEqual(set(stream.sides),{'bid','ask'})
            self.assertLess((utcnow()-stream.sides['bid'][1]).total_seconds(),1)
            request=self.w.ticker2ReqId['mktData'][stream.ticker]
            key=id(stream.ticker.contract)
        self.assertNotIn(key,self.w.tickers)
        self.assertNotIn(request,self.w.reqId2Ticker)

    def test_cached_prices_without_new_callbacks_cannot_prove_receipts(self):
        with self.b._quote_stream(self.c) as stream:
            stream.ticker.bid=100;stream.ticker.ask=100.1;stream.ticker.marketDataType=1
            stream.ticker.halted=0
            self.ib.pendingTickersEvent.emit([stream.ticker])
            with self.assertRaisesRegex(ValueError,'missing sides: bid,ask'):
                self.b._quote_result(self.c,None,stream)

    def test_delayed_data_and_old_subscription_callbacks_do_not_become_live_evidence(self):
        with self.b._quote_stream(self.c) as old:
            self.deliver(old)
        with self.b._quote_stream(self.c) as current:
            self.ib.pendingTickersEvent.emit([old.ticker])
            self.deliver(current,data_type=3)
            self.assertFalse(current.sides)
            with self.assertRaises(ValueError):self.b._quote_result(self.c,None,current)


class WaveTests(BrokerFixture):
    def setUp(self):
        super().setUp()
        self.loop=asyncio.new_event_loop();asyncio.set_event_loop(self.loop)
        self.addCleanup(self.loop.close);self.addCleanup(asyncio.set_event_loop,None)
        self.b=self.broker();self.b.ib=self.ib=performance.ConcurrentIB()
        self.snapshot={'account':'DU123','positions':{}}
        self.rows=[]
        for i in range(6):
            detail=self.ib.detail(Stock(f'S{i:02}','SMART','USD'))
            self.b._contracts[detail.contract.conId]=detail.contract
            self.rows.append(dict(symbol=detail.contract.symbol,execution_contract={'conid':detail.contract.conId}))

    def test_wave_is_bounded_and_fresh_receipts_are_reused_without_redating(self):
        original=self.ib.reqMarketRule
        async def async_rule(rule):
            await asyncio.sleep(.01)
            return original(rule)
        # Exercise the actual SDK sync/async boundary without a socket.
        native=N(RequestTimeout=1,reqMarketRuleAsync=async_rule)
        native._run=lambda *args:IB._run(native,*args)
        self.ib.reqMarketRule=lambda rule:IB.reqMarketRule(native,rule)
        self.ib.reqMarketRuleAsync=async_rule
        self.b.refresh_quotes(self.rows,self.snapshot)
        self.assertGreater(self.ib.peak_streams,1);self.assertLessEqual(self.ib.peak_streams,6)
        self.assertEqual(self.ib.stream_calls,6)
        first=self.b._quote_evidence[1000]['observed_at']
        result=self.b.quote(self.rows[0],self.snapshot)
        self.assertEqual(result['observed_at'],first)
        self.assertEqual(self.ib.stream_calls,6)
        self.assertFalse(self.ib.live_streams)

    def test_wave_failures_are_reported_without_six_more_sequential_waits(self):
        self.ib.no_halt={r['symbol'] for r in self.rows};self.b.QUOTE_TIMEOUT_SECONDS=.1
        self.b.refresh_quotes(self.rows,self.snapshot)
        count=self.ib.stream_calls
        for row in self.rows:
            with self.assertRaisesRegex(ValueError,'Halt status'):
                self.b.quote(row,self.snapshot)
        self.assertEqual(self.ib.stream_calls,count)
        self.assertGreater(self.ib.peak_streams,1)
        self.assertFalse(self.ib.live_streams)

    def test_cancelled_wave_closes_streams_and_cannot_dispatch(self):
        self.ib.delay=.3
        checks=[]
        def cancelled():checks.append(1);return len(checks)>8
        with self.assertRaisesRegex(RuntimeError,'superseded'):
            self.b.refresh_quotes(self.rows,self.snapshot,cancelled=cancelled)
        self.assertFalse(self.ib.live_streams)
        self.assertFalse(any(c[0]=='place' for c in self.ib.calls))

    def test_lower_age_limit_does_not_reuse_an_old_quote(self):
        self.b.refresh_quotes(self.rows[:1],self.snapshot,max_quote_age_seconds=1)
        self.b._quote_evidence[1000]['observed_at']=(utcnow()-timedelta(seconds=2)).isoformat()
        self.b.quote(self.rows[0],self.snapshot)
        self.assertEqual(self.ib.stream_calls,2)

    def test_execution_wave_keeps_fresh_preview_receipts_and_refreshes_only_expired_rows(self):
        self.b.refresh_quotes(self.rows,self.snapshot)
        first = self.b._quote_evidence[1000]['observed_at']
        self.b._quote_evidence[1001]['observed_at'] = (utcnow()-timedelta(seconds=11)).isoformat()
        self.b.refresh_quotes(self.rows,self.snapshot)
        self.assertEqual(self.ib.stream_calls,7)
        self.assertEqual(self.b._quote_evidence[1000]['observed_at'],first)
        self.assertFalse(self.ib.live_streams)

    def test_execution_wave_never_reuses_future_or_delayed_or_halted_receipts(self):
        self.b.refresh_quotes(self.rows[:3],self.snapshot)
        self.b._quote_evidence[1000]['observed_at'] = (utcnow()+timedelta(seconds=1)).isoformat()
        self.b._quote_evidence[1001]['live'] = False
        self.b._quote_evidence[1002]['halted'] = True
        self.b.refresh_quotes(self.rows[:3],self.snapshot)
        self.assertEqual(self.ib.stream_calls,6)
        self.assertFalse(self.ib.live_streams)

    def test_execution_wave_refreshes_when_session_window_changes(self):
        self.b.refresh_quotes(self.rows[:1],self.snapshot)
        self.b._quote_evidence[1000]['session_end'] = (utcnow()+timedelta(minutes=1)).isoformat()
        self.b.refresh_quotes(self.rows[:1],self.snapshot)
        self.assertEqual(self.ib.stream_calls,2)


class ClockTests(unittest.TestCase):
    def fields(self,raw):
        return ['11','1','2381','4815747','NVDA','STK','','0','','','SMART','USD','NVDA','NMS',
                'TEST_EXEC',raw,'DU999','SMART','BOT','15','134.54','1','21','0','15','134.54',
                'bm-paper-test','','0','','1']

    def decode(self,raw,zone=''):
        saved=[]
        wrapper=N(ib=N(TimezoneTWS=zone),execDetails=lambda req,c,e:saved.append(e))
        decoder=Decoder(wrapper,176)
        ib=N(client=N(decoder=decoder),TimezoneTWS=zone)
        evidence=install_execution_clock(ib)
        decoder.handlers[11](self.fields(raw))
        return saved[0],evidence['TEST_EXEC']

    def test_utc_decoder_preserves_winter_and_summer_instants_and_raw_evidence(self):
        for raw in ('20261223-07:21:37','20260723-07:21:37'):
            result,evidence=self.decode(raw)
            self.assertEqual(result.time.hour,7)
            self.assertEqual(result.time.utcoffset(),timedelta(0))
            self.assertEqual(evidence['raw'],raw)
            self.assertEqual(evidence['source'],'broker_utc')
            self.assertEqual(evidence['normalized'],result.time.isoformat())

    def test_zoned_and_explicit_legacy_clocks_are_normalized(self):
        result,_=self.decode('20261223 08:21:37 Europe/Madrid')
        self.assertEqual(result.time.hour,7)

    def test_timezone_normalization_preserves_the_new_york_trading_date_boundary(self):
        from paper_sessions import broker_trade_date
        before,_=execution_clock('20261223-00:59:59')
        after,_=execution_clock('20261223-01:00:00')
        self.assertEqual(broker_trade_date(before),'2026-12-22')
        self.assertEqual(broker_trade_date(after),'2026-12-23')
        result,_=self.decode('20260723  09:21:37','Europe/Madrid')
        self.assertEqual(result.time.hour,7)

    def test_unknown_clocks_keep_execution_identity_without_inventing_a_time(self):
        for raw in ('20261223  07:21:37','invalid','20261101 01:30:00 America/New_York'):
            result,evidence=self.decode(raw)
            self.assertEqual(result.time.year,1970)
            self.assertEqual((result.execId,result.shares,result.price),('TEST_EXEC',15,134.54))
            self.assertIsNone(evidence['normalized'])
            self.assertEqual(evidence['source'],'unknown')

    def test_compatibility_is_per_client_and_does_not_patch_global_sdk(self):
        decoder=Decoder(N(ib=N(TimezoneTWS='')),176)
        original=decoder.handlers[11]
        self.decode('20261223-07:21:37')
        self.assertEqual(decoder.handlers[11],original)

    def test_evidence_is_durable_and_legacy_times_are_not_rewritten(self):
        with tempfile.TemporaryDirectory() as folder:
            store=PaperStore(Path(folder)/'paper.db')
            fields=dict(exec_id='e',ref='r',account='DU123',client_id=21,conid=1,quantity=1,
                        cum_qty=1,price=100,commission=1,time='2026-12-23T06:21:37+00:00')
            store.fill(fields)
            with store.db() as c:c.execute('ALTER TABLE paper_fills DROP COLUMN time_evidence')
            migrated=PaperStore(store.path)
            migrated.fill({**fields,'time':'2026-12-23T07:21:37+00:00','time_evidence':{'source':'broker_utc'}})
            with migrated.db() as c:old=dict(c.execute('SELECT * FROM paper_fills').fetchone())
            self.assertEqual(old['time'],fields['time']);self.assertIsNone(old['time_evidence'])
            migrated.fill({**fields,'exec_id':'new','time_evidence':{'raw':'20261223-07:21:37','source':'broker_utc'}})
            with migrated.db() as c:new=dict(c.execute("SELECT * FROM paper_fills WHERE exec_id='new'").fetchone())
            self.assertEqual(json.loads(new['time_evidence'])['source'],'broker_utc')


class ExecutionReplayTests(BrokerFixture):
    def setUp(self):
        super().setUp()
        self.loop=asyncio.new_event_loop();asyncio.set_event_loop(self.loop)
        self.addCleanup(self.loop.close);self.addCleanup(asyncio.set_event_loop,None)
        self.b=self.broker();self.native=IB();self.native.TimezoneTWS=''
        self.b._execution_time_evidence=install_execution_clock(self.native)
        self.requested=[]
        self.ib.reqExecutions=lambda *args:self.requested
        self.ib.fills=lambda:self.native.fills()

    def callback(self, raw, *, live=False, quantity='15'):
        fields=ClockTests().fields(raw)
        fields[1]='-1' if live else '900'
        fields[16]='DU123';fields[19]=quantity;fields[24]=quantity
        self.native.wrapper.lastTime=utcnow()
        if not live:self.native.wrapper.startReq(900)
        self.native.client.decoder.handlers[11](fields)
        if not live:
            self.requested=list(self.native.wrapper._results[900])
            self.native.wrapper.execDetailsEnd(900)

    def test_verified_request_time_beats_unknown_first_live_fill_and_turnover_expires(self):
        self.callback('20261223  07:21:37',live=True)
        self.callback('20261223-07:21:37')
        self.assertEqual(self.native.fills()[0].execution.time.year,1970)
        item=self.b.snapshot()['fills'][0]
        self.assertEqual(item['time'],'2026-12-23T07:21:37+00:00')
        self.assertEqual(item['time_evidence']['normalized'],item['time'])
        self.assertEqual(item['time_evidence']['source'],'broker_utc')
        store=PaperStore(Path(self.tmp.name)/'journal.db');store.fill(item)
        self.assertAlmostEqual(store.daily_used(datetime(2026,12,23,12,tzinfo=timezone.utc)),2018.1)
        self.assertEqual(store.daily_used(datetime(2026,12,24,12,tzinfo=timezone.utc)),0)

    def test_unknown_request_keeps_verified_live_clock_and_its_original_raw_evidence(self):
        self.callback('20261223-07:21:37',live=True)
        self.callback('20261223  07:21:37')
        item=self.b.snapshot()['fills'][0]
        self.assertEqual(item['time'],'2026-12-23T07:21:37+00:00')
        self.assertEqual(item['time_evidence']['raw'],'20261223-07:21:37')
        self.assertEqual(item['time_evidence']['normalized'],item['time'])

    def test_two_verified_observations_prefer_request_and_pair_its_evidence(self):
        self.callback('20261223-07:21:37',live=True)
        self.callback('20261223 09:21:37 Europe/Madrid')
        item=self.b.snapshot()['fills'][0]
        self.assertEqual(item['time'],'2026-12-23T08:21:37+00:00')
        self.assertEqual(item['time_evidence']['raw'],'20261223 09:21:37 Europe/Madrid')
        self.assertEqual(item['time_evidence']['normalized'],item['time'])

    def test_duplicate_financial_evidence_cannot_be_hidden_by_cached_fill(self):
        self.callback('20261223-07:21:37',live=True)
        self.callback('20261223-07:21:37',quantity='16')
        with self.assertRaisesRegex(ValueError,'Conflicting execution'):
            self.b.snapshot()

    def test_cached_commission_survives_verified_request_without_a_report(self):
        self.callback('20261223  07:21:37',live=True)
        report=self.native.fills()[0].commissionReport
        report.execId='TEST_EXEC';report.currency='USD';report.commission=1.25
        self.callback('20261223-07:21:37')
        item=self.b.snapshot()['fills'][0]
        self.assertEqual(item['commission'],1.25)
        self.assertEqual(item['time_evidence']['normalized'],item['time'])

    def test_two_unknown_reports_remain_unknown_and_keep_conservative_turnover(self):
        self.callback('20261223  07:21:37',live=True)
        self.callback('invalid')
        item=self.b.snapshot()['fills'][0]
        self.assertIsNone(item['time'])
        self.assertEqual(item['time_evidence']['raw'],'invalid')
        self.assertIsNone(item['time_evidence']['normalized'])
        store=PaperStore(Path(self.tmp.name)/'unknown.db');store.fill(item)
        self.assertAlmostEqual(store.daily_used(datetime(2026,12,24,12,tzinfo=timezone.utc)),2018.1)

    def test_mismatched_execution_time_and_attached_evidence_is_rejected(self):
        self.callback('20261223-07:21:37',live=True)
        self.native.fills()[0].execution._paper_time_evidence['normalized']='2026-12-23T08:21:37+00:00'
        with self.assertRaisesRegex(ValueError,'raw clock evidence'):
            self.b.snapshot()


class EngineWaveTests(unittest.TestCase):
    def test_preview_batches_only_candidate_rows_and_retains_all_individual_checks(self):
        with tempfile.TemporaryDirectory() as folder:
            store=PaperStore(Path(folder)/'paper.db');broker=FakeBroker()
            engine=PaperEngine(store,broker,clock=lambda:NOW);engine.startup()
            original=broker.plan
            broker.plan=lambda data:{**original(data),'rows':original(data)['rows']*17}
            # Keep all 17 synthetic proposals within the aggregate preview budget.
            broker.data.update(cash=200000,settled_cash=200000,available_funds=200000)
            calls=[]
            broker.refresh_quotes=lambda rows,data,**kwargs:calls.append((len(rows),kwargs))
            engine.command('preview')
            self.assertEqual([x[0] for x in calls],[6,6,5])
            for _,kwargs in calls:
                self.assertEqual(kwargs['trading_session'],'regular')
                self.assertEqual(kwargs['max_quote_age_seconds'],10)
                self.assertFalse(kwargs['cancelled']())
            results=store.status()['current_plan']['preview_results']
            self.assertEqual(len(results),17)
            self.assertTrue(all(x['state']=='planned' for x in results))
            self.assertEqual(broker.sent,[])

    def test_control_change_during_refresh_prevents_any_order_and_preserves_reason(self):
        with tempfile.TemporaryDirectory() as folder:
            store=PaperStore(Path(folder)/'paper.db');broker=FakeBroker()
            engine=PaperEngine(store,broker,clock=lambda:NOW);engine.startup()
            def refresh(rows,data,**kwargs):
                store.pause('User paused during quote wave.')
                from paper_preparation import PreparationCancelled
                if kwargs['cancelled']():raise PreparationCancelled('superseded')
            broker.refresh_quotes=refresh
            begin_execution_fixture(engine);engine.step()
            self.assertEqual(broker.sent,[])
            self.assertEqual(store.control()['reason'],'User paused during quote wave.')


if __name__=='__main__':unittest.main()

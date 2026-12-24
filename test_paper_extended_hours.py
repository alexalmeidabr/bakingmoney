from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import sqlite3
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch

from paper_execution import DEFAULTS, PaperEngine, PaperStore, TradingBlocked, evaluate_order, settings_patch, quote_session
from paper_preparation import Preparation
from test_paper_execution import FakeBroker, quote, row, snapshot
from test_paper_broker import BrokerFixture

NOW = datetime(2026, 12, 22, 7, 39, tzinfo=timezone.utc)
START = '2026-12-22T02:00:00+00:00'
END = '2026-12-23T01:00:00+00:00'


def settings(): return settings_patch(DEFAULTS, dict(schedule_mode='manual', trading_session='extended'))
def extended_quote():
    return quote(observed_at=NOW.isoformat(), regular_hours=False, trading_session='extended',
                 session_allowed=True, session_start=START, session_end=END)


class ExtendedPolicyTests(unittest.TestCase):
    def evaluate(self, q=None, config=None, now=NOW):
        return evaluate_order(row(), q or extended_quote(), snapshot(), config or settings(),
                              reserve=0, daily_used=0, fee=1, now=now)

    def test_automatic_policy_uses_verified_resolved_session(self):
        config=settings_patch(DEFAULTS,dict(schedule_mode='manual',trading_session='auto'))
        self.assertEqual(self.evaluate(config=config)['trading_session'],'extended')
        for change in ({'session_allowed':False},{'session_end':NOW.isoformat()},{'trading_session':'auto'}):
            with self.subTest(change=change),self.assertRaises(TradingBlocked):
                self.evaluate(q={**extended_quote(),**change},config=config)
        with self.assertRaises(TradingBlocked):
            self.evaluate(config={**config,'schedule_mode':'daily'})
        self.assertEqual(quote_session(config),'auto')
        for mode in ('daily','interval'):
            self.assertEqual(quote_session({**config,'schedule_mode':mode}),'regular')

    def test_explicit_manual_policy_is_required(self):
        result = self.evaluate()
        self.assertEqual(result['trading_session'], 'extended')
        self.assertEqual(result['trade_date'], '2026-12-22')
        with self.assertRaises(TradingBlocked): self.evaluate(config=DEFAULTS)
        for mode in ('daily', 'interval'):
            with self.assertRaisesRegex(TradingBlocked, 'manual'):
                settings_patch(DEFAULTS, dict(trading_session='extended', schedule_mode=mode))
        with self.assertRaises(TradingBlocked): settings_patch(DEFAULTS, dict(trading_session='always'))

    def test_missing_wrong_or_expired_session_proof_blocks_execution(self):
        for change in ({'session_allowed':False}, {'trading_session':'regular'}, {'session_end':NOW.isoformat()},
                       {'session_start':(NOW+timedelta(seconds=1)).isoformat()}, {'session_end':None}):
            with self.subTest(change=change), self.assertRaises(TradingBlocked):
                self.evaluate(q={**extended_quote(), **change})

    def test_other_market_and_sizing_checks_are_still_enforced(self):
        for change in ({'live':False}, {'halted':True}, {'ask':120}, {'observed_at':START}, {'currency':'EUR'}):
            with self.subTest(change=change), self.assertRaises(TradingBlocked):
                self.evaluate(q={**extended_quote(), **change})


class TurnoverTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.store=PaperStore(Path(folder.name)/'paper.db')

    def order(self, created, state='SUBMITTED', filled=0):
        self.store.change(lambda v:v.update(state='manual'))
        cycle=self.store.cycle(self.store.new_cycle({'rows':[]},created,False))
        order=self.store.claim(cycle,dict(account='DU123',client_id=21,conid=len(self.store.orders())+1,
            symbol='AAA',side='BUY',quantity=10,limit_price=100,estimated_fee=1,
            trading_session='extended',trade_date='2026-12-22'),datetime.fromisoformat(created))
        self.store.update_order(order['ref'],state=state,filled=filled)
        return order

    def fill(self, order, time, quantity=10):
        self.store.fill(dict(exec_id='fill-'+str(time),ref=order['ref'],account='DU123',client_id=21,
            conid=order['conid'],quantity=quantity,cum_qty=quantity,price=99,commission=1,time=time))

    def test_midnight_does_not_reset_fills_or_remaining_commitments(self):
        order=self.order('2026-12-21T21:15:00-05:00',filled=4)
        self.fill(order,'2026-12-21T22:00:00-05:00',4)
        for now in ('2026-12-21T23:59:00-05:00','2026-12-22T00:01:00-05:00'):
            self.assertEqual(self.store.daily_used(datetime.fromisoformat(now)), 996)

    def test_actual_fill_date_is_used_and_old_unresolved_commitments_are_reserved(self):
        order=self.order('2026-12-21T19:00:00-05:00',state='FILLED',filled=10)
        self.fill(order,'2026-12-21T21:01:00-05:00')
        self.assertEqual(self.store.daily_used(NOW),990)
        self.assertEqual(self.store.daily_used(NOW+timedelta(days=1)),0)
        self.order('2026-12-21T19:01:00-05:00')
        self.assertEqual(self.store.daily_used(NOW),1990)

    def test_unknown_fill_time_is_conservatively_charged(self):
        order=self.order('2026-12-21T19:00:00-05:00',state='FILLED',filled=10)
        self.fill(order,None)
        self.assertEqual(self.store.daily_used(NOW),990)

    def test_existing_database_migrates_without_changing_old_order_identity(self):
        self.store.change(lambda v:v.update(state='manual'))
        cycle=self.store.cycle(self.store.new_cycle({'rows':[]},'old',False))
        order=self.store.claim(cycle,dict(account='DU123',client_id=21,conid=1,symbol='AAA',side='BUY',
            quantity=7,limit_price=100,estimated_fee=1),NOW)
        with self.store.db() as c:
            c.execute('ALTER TABLE paper_orders DROP COLUMN trading_session')
            c.execute('ALTER TABLE paper_orders DROP COLUMN trade_date')
        self.store.change(lambda v:v['settings'].pop('trading_session',None))
        migrated=PaperStore(self.store.path)
        self.assertEqual(migrated.control()['settings']['trading_session'],'auto')
        saved=migrated.orders()[0]
        self.assertEqual((saved['ref'],saved['quantity'],saved['state']),(order['ref'],7,'SUBMITTING'))
        self.assertEqual(saved['trading_session'],'regular')
        self.assertIsNone(saved['trade_date'])


class ExtendedBrokerTests(BrokerFixture):
    def setUp(self):
        super().setUp()
        self.now=NOW
        self.clock=patch('paper_broker.utcnow',side_effect=lambda:self.now);self.clock.start();self.addCleanup(self.clock.stop)
        self.ib.details.liquidHours='20261222:0930-1600'
        self.ib.details.tradingHours='20261222:20261221:2100-20261222:2000'
        def feed(seconds):
            if hasattr(self.ib,'ticker'):
                self.ib.ticker.ticks=[N(tickType=t,price=p,size=1,time=self.now) for t,p in [(1,100),(2,100.1)]]
                self.ib.pendingTickersEvent.emit([self.ib.ticker])
        self.ib.sleep=feed
        os.environ['IB_PAPER_TRADING_ALLOWED']='true'
        self.b=self.broker();self.b._contracts[123]=self.ib.contract
        self.item=dict(symbol='ABC',execution_contract={'conid':123})
        self.snap=dict(account='DU123',positions={})

    def intent(self): return {**super().intent(), 'trading_session':'extended','trade_date':'2026-12-22'}

    def test_automatic_broker_selection_changes_at_broker_calendar_boundaries(self):
        fields=self.b._session_fields(self.ib.details,'auto')
        self.assertEqual(fields['trading_session'],'extended')
        self.assertTrue(fields['session_allowed'])
        self.now=NOW.replace(hour=15)
        self.assertEqual(self.b._session_fields(self.ib.details,'auto')['trading_session'],'regular')
        self.ib.details.liquidHours='20261222:0930-1000'
        self.assertEqual(self.b._session_fields(self.ib.details,'auto')['trading_session'],'extended')
        self.ib.details.tradingHours='20261222:CLOSED'
        with self.assertRaisesRegex(ValueError,'closed|unavailable'):
            self.b._session_fields(self.ib.details,'auto')

    def test_auto_quote_cache_is_reused_within_session_but_not_across_regular_open(self):
        self.now=NOW.replace(hour=14,minute=29,second=59)
        first=self.b.quote(self.item,self.snap,trading_session='auto')
        again=self.b.quote(self.item,self.snap,trading_session='auto')
        self.assertEqual(first,again)
        self.assertEqual(len([c for c in self.ib.calls if c[0]=='cancelMktData']),1)
        self.now+=timedelta(seconds=1)
        regular=self.b.quote(self.item,self.snap,trading_session='auto')
        self.assertEqual(regular['trading_session'],'regular')
        self.assertEqual(len([c for c in self.ib.calls if c[0]=='cancelMktData']),2)

    def test_auto_resolved_regular_intent_sets_native_regular_flag(self):
        self.now=NOW.replace(hour=15)
        evidence=self.b.quote(self.item,self.snap,trading_session='auto')
        intent={**self.intent(),'trading_session':evidence['trading_session']}
        self.b.preview_order(intent)
        self.assertFalse(self.ib.preview.outsideRth)
        self.assertFalse(self.b.submit(intent)['outside_rth'])

    def test_auto_closed_calendar_blocks_before_subscribing_for_quotes(self):
        self.ib.details.liquidHours='20261222:CLOSED'
        self.ib.details.tradingHours='20261222:CLOSED'
        with self.assertRaisesRegex(ValueError,'closed|unavailable'):
            self.b.quote(self.item,self.snap,trading_session='auto')
        self.assertFalse(any(c[0]=='cancelMktData' for c in self.ib.calls))

    def test_extended_preview_and_submission_set_the_native_flag(self):
        evidence=self.b.quote(self.item,self.snap,trading_session='extended')
        self.assertTrue(evidence['session_allowed'])
        self.assertFalse(evidence['regular_hours'])
        self.b.preview_order(self.intent())
        self.assertTrue(self.ib.preview.outsideRth)
        receipt=self.b.submit(self.intent())
        self.assertTrue(receipt['outside_rth'])
        self.assertEqual(self.ib.open[0].contract.exchange,'SMART')
        self.assertEqual(self.ib.open[0].order.tif,'DAY')

    def test_completed_native_order_keeps_its_extended_hours_receipt(self):
        self.b.quote(self.item,self.snap,trading_session='extended')
        self.b.submit(self.intent())
        completed=self.ib.open.pop()
        completed.order.permId=1234
        completed.order.clientId=0
        completed.order.orderId=0
        completed.orderStatus.status='Cancelled'
        self.ib.completed=[completed]
        receipt=self.b.snapshot()['orders'][0]
        self.assertTrue(receipt['outside_rth'])
        self.assertEqual(receipt['identity_source'],'completed')

    def test_session_close_during_preparation_prevents_dispatch(self):
        self.b.quote(self.item,self.snap,trading_session='extended')
        self.now=datetime.fromisoformat(END)
        with self.assertRaises(ValueError): self.b.submit(self.intent())
        self.assertFalse(any(c[0]=='place' for c in self.ib.calls))

    def test_quote_evidence_is_not_shared_between_session_policies(self):
        with self.b.preparation(Preparation()):
            self.b.quote(self.item,self.snap,trading_session='extended')
            self.b.quote(self.item,self.snap)
        self.assertEqual(len([c for c in self.ib.calls if c[0]=='cancelMktData']),2)

    def test_async_plan_collection_keeps_extended_session_proof(self):
        import asyncio
        loop=asyncio.new_event_loop()
        try:
            with self.b.preparation(Preparation()):
                quotes,_,blocked=loop.run_until_complete(self.b._collect_universe(['ABC'],self.snap,{},'extended'))
            self.assertEqual(blocked,{})
            self.assertEqual(quotes['ABC']['trading_session'],'extended')
            self.assertTrue(quotes['ABC']['session_allowed'])
        finally: loop.close()

    def test_execution_time_is_used_instead_of_later_receipt_time(self):
        from ib_insync import Execution, Fill, CommissionReport
        event_time=datetime(2026,12,22,0,59,59,tzinfo=timezone.utc)  # 19:59:59 ET, prior trade date.
        e=Execution(execId='late-receipt',acctNumber='DU123',clientId=21,orderRef='bm-paper-late',
                    shares=1,cumQty=1,price=100,time=event_time)
        self.ib.executions=[Fill(self.ib.contract,e,CommissionReport(),NOW)]
        self.assertEqual(self.b.snapshot()['fills'][0]['time'],event_time.isoformat())

    def test_receipt_time_does_not_replace_an_unknown_execution_time(self):
        from ib_insync import Execution, Fill, CommissionReport
        for missing in (None, datetime(1970,1,1,tzinfo=timezone.utc),datetime(2026,12,22,7,39)):
            e=Execution(execId='unknown-time',acctNumber='DU123',clientId=21,orderRef='bm-paper-unknown',
                        shares=1,cumQty=1,price=100,time=missing)
            self.ib.executions=[Fill(self.ib.contract,e,CommissionReport(),NOW)]
            self.assertIsNone(self.b.snapshot()['fills'][0]['time'])


class ExtendedFakeBroker(FakeBroker):
    def __init__(self):
        super().__init__();self.now=NOW;self.correct_session=True
        self.data['observed_at']=self.now.isoformat()
    def plan(self,data,*,trading_session='regular'):
        self.requested_session=trading_session
        return dict(account=self.account,fingerprint=self.hash,observed_at=self.now.isoformat(),rows=[row()],summary={})
    def quote(self,item,data,*,trading_session='regular'):
        if trading_session=='extended': return {**extended_quote(),'observed_at':self.now.isoformat()}
        return quote(observed_at=self.now.isoformat(),regular_hours=False)
    def submit(self,intent):
        result=super().submit(intent);result['outside_rth']=self.correct_session
        return result


class ExtendedEngineTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.store=PaperStore(Path(folder.name)/'paper.db')
        self.broker=ExtendedFakeBroker()
        self.engine=PaperEngine(self.store,self.broker,clock=lambda:self.broker.now)
        self.engine.startup();self.store.configure(dict(schedule_mode='manual',trading_session='extended'))

    def test_manual_preview_and_execution_persist_the_same_session(self):
        self.engine.command('preview')
        result=self.store.status()['current_plan']['preview_results'][0]
        self.assertEqual(result['trading_session'],'extended')
        self.assertEqual(self.broker.sent,[])
        self.engine.command('run',account=self.broker.account);self.engine.step()
        saved=self.store.orders()[0]
        self.assertEqual((saved['trading_session'],saved['trade_date'],saved['state']),('extended','2026-12-22','SUBMITTED'))
        self.assertEqual(self.broker.requested_session,'extended')

    def test_auto_policy_creates_a_resolved_extended_intent_without_manual_selection(self):
        self.store.configure(dict(trading_session='auto'))
        self.broker.quote=lambda *a,**kw:{**extended_quote(),'observed_at':self.broker.now.isoformat()}
        self.engine.command('preview')
        self.assertEqual(self.broker.requested_session,'auto')
        self.assertEqual(self.store.status()['current_plan']['preview_results'][0]['trading_session'],'extended')
        self.engine.command('run',account=self.broker.account);self.engine.step()
        self.assertEqual(len(self.broker.sent),1)
        self.assertEqual(self.store.orders()[0]['trading_session'],'extended')
        self.assertEqual(self.store.control()['settings']['trading_session'],'auto')

    def test_changed_native_session_is_uncertain_and_never_replayed(self):
        self.broker.correct_session=False
        self.engine.command('run',account=self.broker.account);self.engine.step()
        self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')
        self.engine.step()
        self.assertEqual(len(self.broker.sent),1)

    def test_extended_mode_cannot_arm_a_schedule(self):
        with self.assertRaisesRegex(TradingBlocked,'manual'):
            self.engine.command('arm',account=self.broker.account)
        self.assertEqual(self.broker.sent,[])

    def test_restart_recovers_a_completed_extended_order_without_replaying(self):
        self.engine.command('run',account=self.broker.account);self.engine.step()
        intent=self.broker.sent[0];qty=intent['quantity']
        self.broker.data['orders']=[dict(intent,status='Filled',filled=qty,outside_rth=True,
            client_id=None,order_id=None,perm_id=123,identity_source='completed')]
        self.broker.data['fills']=[dict(exec_id='restart-fill',ref=intent['ref'],account=intent['account'],
            client_id=21,perm_id=123,conid=1,quantity=qty,cum_qty=qty,price=100,commission=1,time=NOW.isoformat())]
        self.broker.data['positions']={'1':dict(conid=1,symbol='AAA',quantity=qty)}
        restarted=PaperEngine(PaperStore(self.store.path),self.broker,clock=lambda:NOW)
        restarted.startup();restarted.command('reconcile');restarted.step()
        saved=self.store.orders()[0]
        self.assertEqual((saved['state'],saved['filled'],saved['trading_session']),('FILLED',qty,'extended'))
        self.assertEqual(self.store.control()['state'],'paused')
        self.assertEqual(self.store.control()['settings']['trading_session'],'auto')
        self.assertEqual(len(self.broker.sent),1)

    def test_changed_broker_session_pauses_before_any_further_order(self):
        self.engine.command('run',account=self.broker.account);self.engine.step()
        self.broker.data['orders'][0]['outside_rth']=False
        with self.assertRaisesRegex(TradingBlocked,'trading session'):
            self.engine.reconcile()
        self.assertEqual(self.store.control()['state'],'paused')
        self.assertIn('trading session',self.store.control()['reason'])
        self.assertEqual(len(self.broker.sent),1)

    def test_session_can_expire_during_what_if_without_creating_an_order(self):
        self.broker.now=datetime.fromisoformat(END)-timedelta(seconds=1)
        self.broker.data['observed_at']=self.broker.now.isoformat()
        def delayed(intent):
            self.broker.now+=timedelta(seconds=2)
            return {'commission':1}
        self.broker.preview_order=delayed
        self.engine.command('preview')
        result=self.store.status()['current_plan']['preview_results'][0]
        self.assertEqual(result['state'],'blocked')
        self.assertIn('session',result['reason'])
        self.assertEqual(self.store.orders(),[])


if __name__ == '__main__': unittest.main()

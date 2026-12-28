"""Explicit absence review cannot act as a broker cancellation receipt."""
from datetime import timedelta
from contextlib import contextmanager
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from paper_execution import PaperEngine, PaperStore, TradingBlocked
from paper_order_recovery import prepare, resolve, RESOLVED
from test_paper_execution import FakeBroker, NOW


class OrderRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.store=PaperStore(Path(tmp.name)/'paper.db');self.broker=FakeBroker();self.now=NOW
        self.engine=PaperEngine(self.store,self.broker,clock=lambda:self.now)
        self.engine.startup();self.store.configure({'schedule_mode':'manual'})
        self.engine.command('run',account=self.broker.account);self.engine.step()
        self.original=self.store.orders()[0];self.ref=self.original['ref']
        self.engine.command('pause');self.store.update_order(self.ref,state='UNCERTAIN',reason='Missing original receipt')
        self.broker.data['orders']=[];self.now+=timedelta(seconds=700)
        self.broker.cancel=lambda order:False  # Absent orders cannot acknowledge cancellation.
        self.broker.data['observed_at']=self.now.isoformat()
        original_plan,original_quote=self.broker.plan,self.broker.quote
        def plan(*a,**kw):
            p=original_plan(*a,**kw);p['observed_at']=self.now.isoformat();return p
        def quote(*a,**kw):
            q=original_quote(*a,**kw);q['observed_at']=self.now.isoformat();return q
        self.broker.plan,self.broker.quote=plan,quote

    def proposal(self):return prepare(self.engine,self.broker.account,self.store.control()['revision'],self.ref)
    def request(self,p=None):
        p=p or self.proposal()
        return dict(account=self.broker.account,expected_revision=p['revision'],order_ref=self.ref,
            review_id=p['id'],confirm_not_executed=True,acknowledge_no_broker_receipt=True,
            reason='Reviewed TWS Orders, Trades and holdings; no execution or remaining local order.')

    def test_explicit_resolution_preserves_original_and_allows_only_a_new_paused_workflow(self):
        p=self.proposal();self.assertTrue(p['eligible']);reserved=self.store.buy_commitments(self.broker.account)
        self.assertGreater(reserved,0);r=resolve(self.engine,self.request(p));saved=PaperStore(self.store.path).orders()[0]
        self.assertEqual(saved['state'],RESOLVED);self.assertEqual(saved['ref'],self.ref)
        self.assertFalse(r['broker_terminal_receipt']);self.assertEqual(r['original_order']['state'],'UNCERTAIN')
        self.assertEqual(saved['resolution']['review_id'],p['id']);self.assertEqual(self.store.control()['state'],'paused')
        self.assertEqual(self.store.buy_commitments(self.broker.account),0);self.assertEqual(self.store.status()['activity']['pending_orders'],0)
        self.assertEqual(len(self.broker.sent),1);self.assertEqual(self.store.status()['current_plan']['state'],'abandoned')
        self.engine.command('reconcile');self.engine.command('preview')
        self.assertEqual(len(self.broker.sent),1);self.assertEqual(self.store.control()['state'],'paused')

    def test_absence_without_confirmation_never_releases_the_reservation(self):
        request=self.request();request['confirm_not_executed']=False
        with self.assertRaises(TradingBlocked):resolve(self.engine,request)
        self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')
        self.assertGreater(self.store.buy_commitments(self.broker.account),0)

    def test_exact_replay_is_idempotent_but_changed_attestation_conflicts(self):
        request=self.request();original=resolve(self.engine,request);revision=self.store.control()['revision']
        self.assertEqual(resolve(self.engine,request),original);self.assertEqual(self.store.control()['revision'],revision)
        with self.assertRaises(TradingBlocked):resolve(self.engine,dict(request,reason='Different explanation for the same review.'))
        with self.store.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM paper_order_resolutions').fetchone()[0],1)

    def test_idle_monitor_retains_the_same_review_without_acknowledging_the_missing_order(self):
        p=self.proposal();revision=self.store.control()['revision'];before=self.store.control()['last_snapshot']
        self.engine.step(monitor=True)
        self.assertEqual(self.store.control()['order_recovery']['id'],p['id'])
        self.assertEqual(self.store.control()['revision'],revision)
        self.assertEqual(self.store.control()['last_snapshot'],before)
        self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')
        resolve(self.engine,self.request(p));self.assertEqual(self.store.orders()[0]['state'],RESOLVED)

    def test_pause_settings_and_restart_invalidate_old_confirmation(self):
        for action in ('pause','settings','restart'):
            with self.subTest(action=action):
                request=self.request()
                if action=='pause':self.engine.command('pause')
                elif action=='settings':self.store.configure({'cash_buffer_usd':200})
                else:self.engine.startup()
                with self.assertRaises(TradingBlocked):resolve(self.engine,request)
                self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')

    def test_expired_review_cannot_be_confirmed(self):
        request=self.request();self.now+=timedelta(seconds=121);self.broker.data['observed_at']=self.now.isoformat()
        with self.assertRaisesRegex(TradingBlocked,'stale'):resolve(self.engine,request)

    def test_permission_revoked_after_preparation_does_not_release_the_order(self):
        request=self.request();self.broker.allowed=False
        with self.assertRaisesRegex(TradingBlocked,'permission'):resolve(self.engine,request)
        self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')

    def test_new_fill_before_confirmation_cannot_be_overridden_by_manual_attestation(self):
        request=self.request()
        self.broker.data['fills']=[dict(exec_id='late',ref=self.ref,account=self.broker.account,client_id=21,
            conid=self.original['conid'],quantity=1,cum_qty=1,price=100,perm_id=123)]
        with self.assertRaisesRegex(TradingBlocked,'evidence changed'):resolve(self.engine,request)
        self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')

    def test_pause_between_confirmation_snapshots_invalidates_the_review(self):
        request=self.request();self.broker.pump=lambda seconds:self.engine.command('pause')
        with self.assertRaises(TradingBlocked):resolve(self.engine,request)
        self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')

    def test_old_active_contract_index_is_migrated_without_changing_original_orders(self):
        with self.store.db() as c:
            c.execute('DROP INDEX paper_one_active_contract')
            c.execute("CREATE UNIQUE INDEX paper_one_active_contract ON paper_orders(account,conid) WHERE state NOT IN ('FILLED','CANCELLED','REJECTED')")
        upgraded=PaperStore(self.store.path)
        with upgraded.db() as c:
            sql=c.execute("SELECT sql FROM sqlite_master WHERE name='paper_one_active_contract'").fetchone()[0]
        self.assertIn(RESOLVED,sql);self.assertEqual(upgraded.orders()[0]['ref'],self.ref)
        self.assertEqual(upgraded.orders()[0]['state'],'UNCERTAIN')

    def test_journal_wait_cannot_commit_expired_broker_evidence(self):
        request=self.request();original_db=self.store.db;test=self
        @contextmanager
        def delayed_db():
            with original_db() as c:
                class Proxy:
                    def execute(self,sql,*args):
                        cursor=c.execute(sql,*args)
                        if sql=='BEGIN IMMEDIATE':test.now+=timedelta(seconds=16)
                        return cursor
                yield Proxy()
        with patch.object(self.store,'db',delayed_db):
            with self.assertRaisesRegex(TradingBlocked,'expired while waiting'):resolve(self.engine,request)
        self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')
        with self.store.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM paper_order_resolutions').fetchone()[0],0)

    def test_working_target_external_order_and_target_fill_are_ineligible(self):
        cases=[dict(self.original,status='Submitted',filled=0),dict(self.original,ref='external',conid=99,status='Submitted',filled=0)]
        for remote in cases:
            self.broker.data['orders']=[remote];self.assertFalse(self.proposal()['eligible'])
        self.broker.data['orders']=[];self.broker.data['fills']=[dict(exec_id='new-fill',ref=self.ref,account=self.broker.account,
            client_id=21,conid=self.original['conid'],quantity=1,cum_qty=1,price=100,perm_id=123)]
        self.assertFalse(self.proposal()['eligible'])

    def test_holdings_mismatch_and_missing_baseline_are_ineligible(self):
        self.broker.data['positions']={'1':dict(conid=1,symbol='AAA',quantity=1,currency='USD',sec_type='STK')}
        self.assertFalse(self.proposal()['eligible']);self.broker.data['positions']={}
        self.store.change(lambda c:c.update(last_snapshot={}))
        self.assertFalse(self.proposal()['eligible'])

    def test_known_other_fill_since_the_baseline_is_reconciled_without_rejecting_absent_target(self):
        order=dict(self.original,id='sofi',ref='bm-paper-sofi',row_index=1,symbol='SOFI',conid=2,
            quantity=492,limit_price=13.07,state='FILLED',filled=492,perm_id=777,order_id=5028)
        with self.store.db() as c:
            columns=','.join(order);marks=','.join('?' for _ in order)
            c.execute(f'INSERT INTO paper_orders ({columns}) VALUES ({marks})',tuple(order.values()))
        fill=dict(exec_id='sofi-fill',ref=order['ref'],account=self.broker.account,client_id=21,conid=2,
            quantity=492,cum_qty=492,price=13.05,commission=2.46,time=NOW.isoformat(),perm_id=777)
        self.store.fill(fill);self.broker.data['fills']=[fill]
        self.broker.data['orders']=[dict(order,status='Filled')]
        self.broker.data['positions']={'2':dict(conid=2,symbol='SOFI',quantity=492,currency='USD',sec_type='STK')}
        p=self.proposal();self.assertTrue(p['eligible']);self.assertEqual(p['evidence']['holdings'][0]['expected'],492)
        resolve(self.engine,self.request(p));self.engine.command('reconcile')
        self.assertEqual(self.store.control()['last_snapshot']['positions']['2']['quantity'],492)
        self.assertEqual(self.store.orders()[0]['resolution']['broker_terminal_receipt'],False)

    def test_partial_fill_and_recent_submission_are_not_manually_resolvable(self):
        self.store.update_order(self.ref,filled=1);self.assertFalse(self.proposal()['eligible'])
        self.store.update_order(self.ref,filled=0);self.now=NOW+timedelta(seconds=10)
        self.broker.data['observed_at']=self.now.isoformat();self.assertFalse(self.proposal()['eligible'])

    def test_foreign_account_and_stale_broker_snapshot_fail(self):
        with self.assertRaises(TradingBlocked):prepare(self.engine,'DU999',self.store.control()['revision'],self.ref)
        self.broker.data['observed_at']=NOW.isoformat()
        with self.assertRaises(TradingBlocked):self.proposal()

    def test_new_execution_or_changed_journal_between_prepare_and_confirm_fails(self):
        request=self.request();self.store.update_order(self.ref,filled=1)
        with self.assertRaises(TradingBlocked):resolve(self.engine,request)
        self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')

    def test_live_evidence_reappearing_after_resolution_creates_a_durable_hold(self):
        resolve(self.engine,self.request())
        self.broker.data['orders']=[dict(self.original,status='Submitted',filled=0)]
        with self.assertRaisesRegex(TradingBlocked,'manually reviewed'):self.engine.reconcile()
        self.assertTrue(self.store.control()['order_resolution_conflict']);self.assertEqual(self.store.control()['state'],'paused')
        self.broker.data['orders']=[];self.engine.startup()
        with self.assertRaisesRegex(TradingBlocked,'manually reviewed'):self.engine.reconcile()
        self.assertEqual(len(self.broker.sent),1)

    def test_execution_without_ref_after_manual_review_requires_investigation(self):
        resolve(self.engine,self.request())
        self.broker.data['fills']=[dict(exec_id='unattributed',ref='',account=self.broker.account,client_id=21,
            conid=self.original['conid'],quantity=1,cum_qty=1,price=100,perm_id=123)]
        with self.assertRaisesRegex(TradingBlocked,'manually reviewed'):self.engine.reconcile()
        self.assertEqual(self.store.control()['order_resolution_conflict']['ref'],self.ref)

    def test_unique_contract_claim_is_released_but_original_cycle_slot_is_not_replayed(self):
        resolve(self.engine,self.request());self.assertEqual(self.store.orders(active=True),[])
        with self.assertRaisesRegex(TradingBlocked,'new preview'):self.engine.command('run',account=self.broker.account)
        self.engine.command('preview')
        self.engine.command('run',account=self.broker.account);self.engine.step()
        self.assertEqual(len(self.broker.sent),2);self.assertNotEqual(self.broker.sent[-1]['ref'],self.ref)
        self.assertEqual(len(self.store.orders()),2)

    def test_first_and_second_broker_observations_must_agree(self):
        self.broker.pump=lambda seconds:self.broker.data['positions'].update({'1':dict(conid=1,symbol='AAA',quantity=1,currency='USD',sec_type='STK')})
        with self.assertRaisesRegex(TradingBlocked,'changed between'):self.proposal()

    def test_owner_thread_queues_review_and_confirmation_without_sending_orders(self):
        from paper_execution import PaperService
        original_engine=PaperEngine
        self.broker.connection_state=lambda:True
        service=PaperService(self.store,lambda:self.broker)
        def wait_until(predicate):
            end=time.monotonic()+9
            while time.monotonic()<end:
                if predicate():return
                time.sleep(.02)
            self.fail('Paper owner thread did not finish its bounded review command')
        with patch('paper_execution.PaperEngine',side_effect=lambda store,broker,**kw:original_engine(store,broker,clock=lambda:self.now,**kw)):
            try:
                service.start();self.assertTrue(service.ready.wait(2))
                wait_until(lambda:'missing from broker history' in self.store.control().get('reason',''))
                service.request('review-order',account=self.broker.account,
                    expected_revision=self.store.control()['revision'],order_ref=self.ref)
                wait_until(lambda:self.store.control().get('order_recovery') and not self.store.control().get('busy'))
                p=self.store.control()['order_recovery'];self.assertTrue(p['eligible'])
                self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')
                service.request('resolve-order',account=self.broker.account,expected_revision=p['revision'],confirmation=self.request(p))
                wait_until(lambda:self.store.orders()[0]['state']==RESOLVED)
                self.assertEqual(self.store.control()['state'],'paused')
                self.assertTrue(self.store.control()['order_resolution_requires_preview'])
                self.assertEqual(len(self.broker.sent),1)
            finally:service.close()


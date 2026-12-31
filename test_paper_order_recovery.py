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
from test_paper_execution import FakeBroker, NOW, execute_preview


class OrderRecoveryTests(unittest.TestCase):
    def test_size_limit_rejection_still_requires_explicit_review_and_new_preview(self):
        self.store.order_evidence(self.ref, 'error', {'code': 383, 'message': '719 exceeds Size Limit 500'})
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.orders()[0]['state'], 'REJECTION_PENDING')
        p = self.proposal()
        self.assertTrue(p['eligible'])
        self.assertGreater(self.store.buy_commitments(self.broker.account), 0)
        receipt = resolve(self.engine, self.request(p))
        self.assertFalse(receipt['broker_terminal_receipt'])
        self.assertEqual(self.store.orders()[0]['state'], RESOLVED)
        self.assertEqual(self.store.orders()[0]['broker_issue']['code'], 383)
        self.assertNotIn('guidance', self.store.orders()[0]['broker_issue'])
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertEqual(len(self.broker.sent), 1)
        with self.assertRaisesRegex(TradingBlocked, 'new preview'):
            self.engine.command('run', account=self.broker.account)

    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.store=PaperStore(Path(tmp.name)/'paper.db');self.broker=FakeBroker();self.now=NOW
        self.engine=PaperEngine(self.store,self.broker,clock=lambda:self.now)
        self.engine.startup();self.store.configure({'schedule_mode':'manual'})
        execute_preview(self.engine, self.broker.account);self.engine.step()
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

    def test_pending_stop_can_be_reviewed_without_clearing_it_or_releasing_the_intent(self):
        self.store.change(lambda c:c.update(cancel_requested=True))
        before=self.store.buy_commitments(self.broker.account)
        p=self.proposal();self.assertTrue(p['eligible'])
        self.engine.step(monitor=True)
        self.assertTrue(self.store.control()['cancel_requested'])
        self.assertEqual(self.store.buy_commitments(self.broker.account),before)
        self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')
        resolve(self.engine,self.request(p))
        self.assertTrue(self.store.control()['cancel_requested'])
        self.assertEqual(self.store.control()['state'],'paused')
        self.engine.step(monitor=True)
        self.assertFalse(self.store.control()['cancel_requested'])
        self.assertTrue(self.store.control()['order_resolution_requires_preview'])
        self.assertEqual(len(self.broker.sent),1)

    def test_pending_stop_does_not_allow_review_of_a_working_order(self):
        self.store.change(lambda c:c.update(cancel_requested=True))
        self.broker.data['orders']=[dict(self.original,status='Submitted')]
        p=self.proposal();self.assertFalse(p['eligible'])
        with self.assertRaises(TradingBlocked):resolve(self.engine,self.request(p))
        self.assertTrue(self.store.control()['cancel_requested'])
        self.assertGreater(self.store.buy_commitments(self.broker.account),0)

    def test_new_stop_supersedes_a_pending_stop_review(self):
        self.store.change(lambda c:c.update(cancel_requested=True))
        request=self.request();self.engine.command('stop')
        with self.assertRaises(TradingBlocked):resolve(self.engine,request)
        self.assertTrue(self.store.control()['cancel_requested'])
        self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')

    def test_stop_during_broker_check_cannot_publish_stale_evidence(self):
        self.broker.pump=lambda seconds:self.engine.command('stop')
        with self.assertRaises(TradingBlocked):self.proposal()
        self.assertTrue(self.store.control()['cancel_requested'])
        self.assertIsNone(self.store.control().get('order_recovery'))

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

    def test_changed_order_fields_cannot_bypass_the_durable_reappearance_hold(self):
        resolve(self.engine,self.request())
        self.engine.command('preview')  # The ordinary post-review gate was already satisfied.
        remote=dict(self.original,status='Submitted',limit_price=self.original['limit_price']+1)
        self.broker.data['orders']=[remote]
        with self.assertRaisesRegex(TradingBlocked,'manually reviewed'):self.engine.reconcile()
        self.assertEqual(self.store.control()['order_resolution_conflict']['ref'],self.ref)
        self.assertEqual(self.store.orders()[0]['submission'][-1]['data']['evidence'],remote)
        self.broker.data['orders']=[];self.engine.startup()
        for action in ('reconcile','preview','run'):
            with self.subTest(action=action),self.assertRaisesRegex(TradingBlocked,'manually reviewed'):
                self.engine.command(action,account=self.broker.account)
        self.assertEqual(len(self.broker.sent),1)

    def test_conflicting_execution_is_preserved_before_normal_validation(self):
        resolve(self.engine,self.request())
        remote=dict(exec_id='conflicting',ref=self.ref,account=self.broker.account,client_id=999,
            conid=self.original['conid'],quantity=1,cum_qty=1,price=100,perm_id=888)
        self.broker.data['fills']=[remote]
        with self.assertRaisesRegex(TradingBlocked,'manually reviewed'):self.engine.reconcile()
        self.assertEqual(self.store.control()['order_resolution_conflict']['ref'],self.ref)
        self.assertEqual(self.store.orders()[0]['submission'][-1]['data']['evidence'],remote)
        self.assertEqual(self.store.status()['total_fills'],0)

    def test_pause_cleanup_failure_cannot_lose_the_durable_conflict_observation(self):
        resolve(self.engine,self.request())
        remote=dict(self.original,status='Submitted',limit_price=self.original['limit_price']+1)
        self.broker.data['orders']=[remote]
        with patch.object(self.store,'change',side_effect=RuntimeError('Pause cleanup unavailable')):
            with self.assertRaisesRegex(RuntimeError,'cleanup'):self.engine.reconcile()
        reopened=PaperStore(self.store.path)
        self.assertEqual(reopened.control()['order_resolution_conflict']['ref'],self.ref)
        self.assertEqual(reopened.orders()[0]['submission'][-1]['data']['evidence'],remote)
        self.broker.data['orders']=[];self.engine.startup()
        with self.assertRaisesRegex(TradingBlocked,'manually reviewed'):self.engine.reconcile()

    def test_completed_order_without_ref_or_api_ids_matches_its_known_permanent_id(self):
        self.store.update_order(self.ref,perm_id=777);resolve(self.engine,self.request())
        remote=dict(self.original,ref='',client_id=None,order_id=None,perm_id=777,
            status='Cancelled',identity_source='completed')
        self.broker.data['orders']=[remote]
        with self.assertRaisesRegex(TradingBlocked,'manually reviewed'):self.engine.reconcile()
        self.assertEqual(self.store.control()['order_resolution_conflict']['ref'],self.ref)
        self.assertEqual(self.store.orders()[0]['submission'][-1]['data']['evidence'],remote)
        self.broker.data['orders']=[];self.engine.startup()
        with self.assertRaisesRegex(TradingBlocked,'manually reviewed'):self.engine.reconcile()

    def test_permanent_identity_conflict_is_held_even_if_client_or_contract_changed(self):
        self.store.update_order(self.ref,perm_id=777);resolve(self.engine,self.request())
        self.broker.data['orders']=[dict(self.original,ref='',client_id=999,conid=999,perm_id=777,
            status='Cancelled',identity_source='completed')]
        with self.assertRaisesRegex(TradingBlocked,'manually reviewed'):self.engine.reconcile()
        self.assertEqual(self.store.control()['order_resolution_conflict']['ref'],self.ref)

    def cached_cancel(self):
        return dict(self.original,status='Cancelled',filled=0,identity_source='local_cache',
            callback_observed=False,rejection_reported=False,
            broker_details=dict(transmit=True,what_if=False,log=[dict(message='Old cached rejection',code=201)]))

    def test_cached_zero_fill_diagnostic_can_be_explicitly_reviewed_and_not_mistaken_for_new_evidence(self):
        cached=self.cached_cancel();self.broker.data['orders']=[cached]
        self.engine.reconcile(strict=False)
        p=self.proposal();self.assertTrue(p['eligible'])
        self.assertEqual(p['evidence']['cached_diagnostics'],[cached])
        self.engine.step(monitor=True)
        self.assertEqual(self.store.control()['order_recovery']['id'],p['id'])
        self.assertGreater(self.store.buy_commitments(self.broker.account),0)
        result=resolve(self.engine,self.request(p))
        self.assertEqual(result['final_evidence']['cached_diagnostics'],[cached])
        self.engine.reconcile();self.engine.startup();self.engine.reconcile()
        self.assertFalse(self.store.control().get('order_resolution_conflict'))
        self.assertEqual(self.store.orders()[0]['state'],RESOLVED)
        self.assertEqual(self.store.buy_commitments(self.broker.account),0)
        self.assertEqual(len(self.broker.sent),1)
        # A fresh broker receipt with otherwise identical fields is new evidence.
        self.broker.data['orders']=[dict(cached,identity_source='completed')]
        with self.assertRaisesRegex(TradingBlocked,'manually reviewed'):self.engine.reconcile()

    def test_cached_diagnostic_changes_invalidate_confirmation_and_later_create_a_hold(self):
        cached=self.cached_cancel();self.broker.data['orders']=[cached];self.engine.reconcile(strict=False)
        request=self.request()
        self.broker.data['orders']=[dict(cached,broker_details=dict(cached['broker_details'],warning='New warning'))]
        with self.assertRaisesRegex(TradingBlocked,'evidence changed'):resolve(self.engine,request)
        self.broker.data['orders']=[cached];resolve(self.engine,self.request())
        self.broker.data['orders']=[dict(cached,broker_details=dict(cached['broker_details'],warning='New warning'))]
        with self.assertRaisesRegex(TradingBlocked,'manually reviewed'):self.engine.reconcile()
        self.assertEqual(self.store.control()['order_resolution_conflict']['ref'],self.ref)

    def test_cached_active_filled_untransmitted_or_conflicting_orders_cannot_be_ignored(self):
        cached=self.cached_cancel()
        for changes in (dict(status='Submitted'),dict(filled=1),dict(status='Filled'),
                dict(broker_details=dict(transmit=False,what_if=False)),
                dict(broker_details=dict(transmit=True,what_if=True)),
                dict(quantity=self.original['quantity']+1),dict(limit_price=self.original['limit_price']+1),
                dict(ref='external',conid=999,status='Submitted')):
            with self.subTest(changes=changes):
                self.broker.data['orders']=[dict(cached,**changes)]
                self.assertFalse(self.proposal()['eligible'])
        # Cache-only diagnostics cannot hide an authoritative open/completed match.
        self.broker.data['orders']=[cached,dict(cached,identity_source='api')]
        self.assertFalse(self.proposal()['eligible'])

    def test_native_broker_cache_does_not_deadlock_manual_review_or_reopen_its_resolution(self):
        from test_paper_submission import SubmissionBoundaryTests
        from ib_insync import TradeLogEntry
        native=SubmissionBoundaryTests('test_cached_rejection_is_retained_when_broker_queries_omit_it')
        native.setUp()
        try:
            broker,intent=native.recorded_broker()
            with native.session():
                broker.submit(intent);trade=native.ib.open[0]
                trade.orderStatus.status='Cancelled'
                trade.log.append(TradeLogEntry(NOW,'Cancelled','Old cached rejection',201))
                native.ib.trades=lambda:[trade]
                native.ib.reqAllOpenOrders=lambda:[]
                native.ib.reqCompletedOrders=lambda *a:[]
                engine=PaperEngine(native.store,broker);engine.startup()
                baseline=broker.snapshot();baseline['execution_totals']={}
                native.store.change(lambda c:c.update(account=broker.account,last_snapshot=baseline))
                engine.reconcile(strict=False)
                p=prepare(engine,broker.account,native.store.control()['revision'],intent['ref'])
                self.assertTrue(p['eligible']);self.assertEqual(len(p['evidence']['cached_diagnostics']),1)
                engine.step(monitor=True)
                self.assertEqual(native.store.control()['order_recovery']['id'],p['id'])
                request=dict(self.request(p),account=broker.account,order_ref=intent['ref'])
                resolve(engine,request);engine.reconcile()
                self.assertEqual(native.store.orders()[0]['state'],RESOLVED)
                self.assertFalse(native.store.control().get('order_resolution_conflict'))
                self.assertEqual(sum(call[0]=='place' for call in native.ib.calls),1)
        finally:native.tearDown()

    def test_unique_contract_claim_is_released_but_original_cycle_slot_is_not_replayed(self):
        resolve(self.engine,self.request());self.assertEqual(self.store.orders(active=True),[])
        with self.assertRaisesRegex(TradingBlocked,'new preview'):self.engine.command('run',account=self.broker.account)
        self.engine.command('preview')
        execute_preview(self.engine, self.broker.account);self.engine.step()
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
        self.store.change(lambda c:c.update(cancel_requested=True))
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
                queued=self.store.control()['operation_receipts']['review-order']
                self.assertEqual(queued['order_ref'],self.ref)
                wait_until(lambda:self.store.control().get('order_recovery') and not self.store.control().get('busy'))
                p=self.store.control()['order_recovery'];self.assertTrue(p['eligible'])
                self.assertEqual(self.store.control()['operation_receipts']['review-order']['status'],'completed')
                self.assertTrue(self.store.control()['cancel_requested'])
                self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')
                service.request('resolve-order',account=self.broker.account,expected_revision=p['revision'],confirmation=self.request(p))
                wait_until(lambda:self.store.orders()[0]['state']==RESOLVED)
                wait_until(lambda:not self.store.control().get('busy'))
                self.assertEqual(self.store.control()['operation_receipts']['resolve-order']['status'],'completed')
                self.assertEqual(self.store.control()['state'],'paused')
                self.assertTrue(self.store.control()['order_resolution_requires_preview'])
                self.assertEqual(len(self.broker.sent),1)
            finally:service.close()

    def test_failed_check_receipt_survives_background_missing_order_monitoring(self):
        from paper_execution import PaperService
        original_engine=PaperEngine
        self.broker.connection_state=lambda:True
        def pump(seconds):
            if seconds==.25:raise TradingBlocked('Dedicated broker evidence check failed')
        self.broker.pump=pump
        service=PaperService(self.store,lambda:self.broker)
        def wait_until(predicate):
            end=time.monotonic()+9
            while time.monotonic()<end:
                if predicate():return
                time.sleep(.02)
            self.fail('Paper owner thread did not publish its check outcome')
        with patch('paper_execution.PaperEngine',side_effect=lambda store,broker,**kw:original_engine(store,broker,clock=lambda:self.now,**kw)):
            try:
                service.start();self.assertTrue(service.ready.wait(2))
                wait_until(lambda:'missing from broker history' in self.store.control().get('reason',''))
                service.request('review-order',account=self.broker.account,
                    expected_revision=self.store.control()['revision'],order_ref=self.ref)
                wait_until(lambda:(self.store.control().get('operation_receipts',{}).get('review-order') or {}).get('status')=='failed')
                wait_until(lambda:'missing from broker history' in self.store.control().get('reason',''))
                result=self.store.control()['operation_receipts']['review-order']
                self.assertEqual(result['message'],'Dedicated broker evidence check failed')
                self.assertEqual(result['order_ref'],self.ref)
                self.assertIsNone(self.store.control().get('order_recovery'))
                self.assertEqual(self.store.orders()[0]['state'],'UNCERTAIN')
            finally:service.close()


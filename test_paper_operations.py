"""Durable user-visible completion for queued paper read commands."""
from pathlib import Path
import asyncio
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from paper_execution import PaperEngine,PaperService,PaperStore
from request_concurrency import ActivityGate
from test_paper_execution import FakeBroker,NOW


class OperationReceiptTests(unittest.TestCase):
    def test_order_check_receipt_is_scoped_and_survives_later_monitoring(self):
        self.store.change(lambda c:c.update(account='DU123',cancel_requested=True,order_recovery={'id':'old'}))
        revision=self.store.control()['revision']
        self.service.request('review-order',account='DU123',expected_revision=revision,order_ref='bm-paper-old')
        control=self.store.control();command=control['command']
        self.assertIsNone(control['order_recovery']);self.assertTrue(control['cancel_requested'])
        saved=control['operation_receipts']['review-order']
        self.assertEqual((saved['status'],saved['account'],saved['order_ref']),('queued','DU123','bm-paper-old'))
        self.store.record_operation(command,'failed','Broker check failed')
        self.store.pause('An order is missing from broker history.',failure=True)
        self.assertEqual(self.store.control()['operation_receipts']['review-order']['message'],'Broker check failed')
        self.service.request('review-order',account='DU123',expected_revision=self.store.control()['revision'],order_ref='bm-paper-old')
        newer=self.store.control()['operation_receipts']['review-order']
        self.assertNotEqual(newer['id'],saved['id'])
        self.store.record_operation(command,'completed','Old late callback')
        self.assertEqual(self.store.control()['operation_receipts']['review-order']['status'],'queued')

    def test_resolution_receipt_only_accepts_its_own_committed_revision_change(self):
        for change in ({},{'review_id':'other'},{'ref':'bm-paper-other'},{'account':'DU999'}):
            with self.subTest(change=change):
                revision=self.store.control()['revision']
                command=dict(name='resolve-order',request_id='req'+str(revision),account='DU123',revision=revision,
                    order_ref='bm-paper-old',confirmation={'review_id':'review'})
                self.store.change(lambda c:self.store._record_operation(c,command,'queued'))
                proof=dict(review_id='review',ref='bm-paper-old',account='DU123');proof.update(change)
                self.store.change(lambda c:c.update(account=proof['account'],revision=revision+1,
                    last_order_resolution={'review_id':proof['review_id'],'ref':proof['ref']}))
                self.store.record_operation(command,'completed','Recorded')
                self.assertEqual(self.store.control()['operation_receipts']['resolve-order']['status'],
                    'interrupted' if change else 'completed')

    def test_preview_receipt_survives_same_connection_sync_but_not_reconnection(self):
        broker=SimpleNamespace(connection_state=lambda:True)
        self.service._observe_connection(broker,preview_id='p1')
        self.service._observe_connection(broker)
        self.assertEqual(self.service.connection_status()['preview_id'],'p1')
        self.service._observe_connection(broker,sync_id='s1')
        self.assertEqual(self.service.connection_status()['preview_id'],'p1')
        self.service._observe_connection(broker,preview_id='p2')
        self.assertEqual(self.service.connection_status()['sync_id'],'s1')
        self.assertEqual(self.service.connection_status()['preview_id'],'p2')
        with patch('paper_execution.time.monotonic',return_value=100):
            self.service._observe_connection(broker)
        with patch('paper_execution.time.monotonic',return_value=116):
            self.assertIsNone(self.service.connection_status()['preview_id'])
        self.service._observe_connection(None)
        self.service._observe_connection(broker)
        self.assertIsNone(self.service.connection_status()['preview_id'])
        self.assertIsNone(PaperService(self.store,lambda:None).connection_status()['preview_id'])

    def test_replacing_connected_broker_requires_a_new_preview_receipt(self):
        original=SimpleNamespace(connection_state=lambda:True)
        replacement=SimpleNamespace(connection_state=lambda:True)
        self.service._observe_connection(original,preview_id='p1')
        self.service._observe_connection(replacement,sync_id='s2')
        self.assertIsNone(self.service.connection_status()['preview_id'])
        self.service._observe_connection(replacement)
        self.assertIsNone(self.service.connection_status()['preview_id'])
        self.service._observe_connection(replacement,preview_id='p2')
        self.assertEqual(self.service.connection_status()['preview_id'],'p2')

    def test_backup_deferral_preserves_sync_session_and_allows_heartbeat_expiry(self):
        for duration in (1,16):
            with self.subTest(maintenance_seconds=duration):
                gate=ActivityGate();broker=FakeBroker();connected=[True];ticks=[100.0]
                broker.connection_state=lambda:connected[0]
                self.service=PaperService(self.store,lambda:broker,gate)
                self.service.owns_process=True
                self.service.ready.set=lambda:self.service.request('reconcile')
                observed=[];maintenance=[None]
                def wait(_):
                    observed.append(self.service.connection_status())
                    if len(observed)==1:
                        maintenance[0]=gate.enter(exclusive=True)
                        maintenance[0].__enter__()
                        ticks[0]+=duration
                    elif len(observed)==2:
                        maintenance[0].__exit__(None,None,None)
                        maintenance[0]=None
                    elif len(observed)==3:
                        connected[0]=False
                    else:
                        self.service.stop_event.set()
                        return True
                    return False
                self.service.stop_event.wait=wait
                try:
                    with patch('paper_execution.time.monotonic',side_effect=lambda:ticks[0]), patch(
                            'paper_execution.PaperEngine',side_effect=lambda *a,**kw:PaperEngine(*a,clock=lambda:NOW,**kw)):
                        self.run_service()
                finally:
                    if maintenance[0]:maintenance[0].__exit__(None,None,None)
                self.assertEqual([o['state'] for o in observed],
                    ['connected','connected' if duration==1 else 'unknown','connected','disconnected'])
                receipt=self.store.control()['operation_receipts']['reconcile']
                self.assertEqual(observed[0]['sync_id'],receipt['id'])
                self.assertEqual(observed[2]['sync_id'],receipt['id'])
                self.assertIsNone(observed[3]['sync_id'])
                self.assertEqual(broker.sent,[])

    def test_connection_evidence_is_ephemeral_owner_observed_and_expires(self):
        self.assertEqual(self.service.connection_status()['state'], 'unknown')
        with patch('paper_execution.time.monotonic', return_value=100):
            self.service._observe_connection(SimpleNamespace(connection_state=lambda:True))
            self.assertEqual(self.service.connection_status()['state'], 'connected')
        with patch('paper_execution.time.monotonic', return_value=116):
            self.assertEqual(self.service.connection_status()['state'], 'unknown')
        self.service._observe_connection(SimpleNamespace(connection_state=lambda:False))
        self.assertEqual(self.service.connection_status()['state'], 'disconnected')
        restarted=PaperService(self.store, lambda:None)
        self.assertEqual(restarted.connection_status()['state'], 'unknown')

    def test_disconnect_invalidates_sync_evidence_without_erasing_receipt(self):
        command=self.queued()
        self.store.record_operation(command, 'completed')
        broker=SimpleNamespace(connection_state=lambda:True)
        self.service._observe_connection(broker, sync_id=command['request_id'])
        self.assertEqual(self.service.connection_status()['sync_id'], command['request_id'])
        self.service._observe_connection(SimpleNamespace(connection_state=lambda:False))
        self.service._observe_connection(broker)
        self.assertIsNone(self.service.connection_status()['sync_id'])
        self.assertEqual(self.store.control()['operation_receipts']['reconcile']['status'], 'completed')

    def test_idle_worker_observes_disconnect_on_owner_thread_without_resync(self):
        broker=FakeBroker();connected=[True];owners=[];observations=[]
        def connection_state():
            owners.append(threading.get_ident())
            return connected[0]
        broker.connection_state=connection_state
        self.service.factory=lambda:broker
        self.service.ready.set=lambda:self.service.request('reconcile')
        def wait(_):
            observations.append(self.service.connection_status())
            if connected[0]:
                connected[0]=False
                return False
            self.service.stop_event.set()
            return True
        self.service.stop_event.wait=wait
        with patch('paper_execution.PaperEngine',side_effect=lambda *a,**kw:PaperEngine(*a,clock=lambda:NOW,**kw)):
            self.run_service()
        self.assertEqual([o['state'] for o in observations], ['connected','disconnected'])
        receipt=self.store.control()['operation_receipts']['reconcile']
        self.assertEqual(observations[0]['sync_id'], receipt['id'])
        self.assertIsNone(observations[1]['sync_id'])
        self.assertNotIn(threading.get_ident(),owners)
        self.assertEqual(broker.sent,[])

    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.store=PaperStore(Path(temp.name)/'paper.db')
        self.service=PaperService(self.store,lambda:None)
        self.service.thread=SimpleNamespace(is_alive=lambda:True)
        self.service.owns_process=True

    def queued(self,name='reconcile'):
        self.service.request(name)
        return self.store.control()['command']

    def run_service(self):
        errors=[]
        def target():
            try:self.service._run()
            except BaseException as exc:errors.append(exc)
        worker=threading.Thread(target=target)
        self.service.thread=worker
        worker.start()
        try:
            worker.join(3)
            self.assertFalse(worker.is_alive(),'Synthetic worker did not finish')
        finally:
            self.service.stop_event.set()
            worker.join(3)
        if errors:raise errors[0]

    def test_queue_acceptance_is_not_completion_and_survives_reload(self):
        command=self.queued()
        receipt=PaperStore(self.store.path).control().get('operation_receipts',{}).get('reconcile')
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt['id'],command['request_id'])
        self.assertEqual(receipt['status'],'queued')
        self.assertIsNone(receipt['finished_at'])

    def test_running_then_completed_preserves_request_identity_and_server_times(self):
        command=self.queued()
        self.store.record_operation(command,'running')
        receipt=self.store.control()['operation_receipts']['reconcile']
        self.assertEqual(receipt['status'],'running')
        self.assertTrue(receipt['started_at'])
        self.assertIsNone(receipt['finished_at'])
        self.store.record_operation(command,'completed')
        receipt=self.store.control()['operation_receipts']['reconcile']
        self.assertEqual(receipt['status'],'completed')
        self.assertTrue(receipt['finished_at'])

    def test_pause_interrupts_inflight_receipt_and_late_success_cannot_replace_it(self):
        command=self.queued('preview')
        self.store.record_operation(command,'running')
        self.store.pause('Paused locally.',force=True)
        self.store.record_operation(command,'completed')
        receipt=self.store.control()['operation_receipts']['preview']
        self.assertEqual(receipt['status'],'interrupted')
        self.assertEqual(receipt['message'],'Paused locally.')

    def test_operation_failure_is_distinct_from_user_interruption(self):
        command=self.queued()
        self.store.record_operation(command,'running')
        self.store.pause('Broker evidence is missing.',failure=True)
        receipt=self.store.control()['operation_receipts']['reconcile']
        self.assertEqual(receipt['status'],'failed')
        self.assertEqual(receipt['message'],'Broker evidence is missing.')

    def test_old_completion_cannot_replace_newer_queued_receipt(self):
        old=self.queued()
        self.store.pause('Stop',force=True)
        newer=self.queued()
        self.store.record_operation(old,'completed')
        receipt=self.store.control()['operation_receipts']['reconcile']
        self.assertEqual(receipt['id'],newer['request_id'])
        self.assertEqual(receipt['status'],'queued')

    def test_repeated_same_failure_finishes_the_new_request(self):
        self.store.pause('Broker evidence is missing.',failure=True)
        command=self.queued()
        self.store.record_operation(command,'running')
        self.store.change(lambda v:v.update(command=None,busy=True,operation='reconcile'))
        self.store.pause('Broker evidence is missing.',failure=True)
        self.assertEqual(self.store.control()['operation_receipts']['reconcile']['status'],'failed')

    def run_worker_once(self,name='reconcile',factory=None):
        self.broker=FakeBroker()
        self.broker.connection_state=lambda:True
        self.seen=[]
        snapshot=self.broker.snapshot
        def observed_snapshot():
            self.seen.append(self.store.control()['operation_receipts'][name]['status'])
            return snapshot()
        self.broker.snapshot=observed_snapshot
        self.service.factory=factory or (lambda:self.broker)
        self.service.ready.set=lambda:self.service.request(name)
        def finish(_):
            self.connection_when_done=self.service.connection_status()
            self.service.stop_event.set()
            return True
        self.service.stop_event.wait=finish
        with patch('paper_execution.PaperEngine',side_effect=lambda *a,**kw:PaperEngine(*a,clock=lambda:NOW,**kw)):
            self.run_service()
        return self.store.control()['operation_receipts'][name]

    def test_worker_sync_completes_only_after_running_broker_reconciliation(self):
        receipt=self.run_worker_once()
        self.assertIn('running',self.seen)
        self.assertEqual(receipt['status'],'completed')
        self.assertTrue(receipt['started_at'])
        self.assertTrue(receipt['finished_at'])
        self.assertEqual(self.store.control()['last_snapshot']['account'],self.broker.account)
        self.assertEqual(self.broker.sent,[])

    def test_worker_preserves_the_callers_event_loop(self):
        previous=asyncio.get_event_loop_policy()
        asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())
        loop=asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            self.run_worker_once()
            self.assertIs(asyncio.get_event_loop(),loop)
            self.assertFalse(loop.is_closed())
            self.assertEqual(loop.run_until_complete(asyncio.sleep(0,result=7)),7)
        finally:
            loop.close()
            asyncio.set_event_loop_policy(previous)

    def test_worker_preview_binds_completion_to_the_prepared_cycle(self):
        receipt=self.run_worker_once('preview')
        self.assertEqual(self.connection_when_done['preview_id'],receipt['id'])
        self.assertEqual(receipt['status'],'completed')
        self.assertEqual(receipt['cycle_id'],self.store.control()['last_cycle_id'])
        self.assertEqual(self.store.cycle(receipt['cycle_id'])['plan']['preview_status'],'complete')
        self.assertEqual(self.broker.sent,[])

    def test_worker_connection_failure_finishes_queued_receipt(self):
        def unavailable():raise ConnectionError('TWS unavailable')
        receipt=self.run_worker_once(factory=unavailable)
        self.assertEqual(receipt['status'],'failed')
        self.assertIsNone(receipt['started_at'])
        self.assertIn('TWS unavailable',receipt['message'])

    def test_restart_interrupts_stored_work_without_replaying_it(self):
        self.queued('preview')
        self.service.stop_event.set()
        self.run_service()
        receipt=self.store.control()['operation_receipts']['preview']
        self.assertEqual(receipt['status'],'interrupted')
        self.assertIn('restarted',receipt['message'])
        self.assertFalse(self.store.control()['busy'])
        self.assertIsNone(self.store.control()['command'])


if __name__=='__main__':unittest.main()

"""Legacy recovery uses explicit, evidence-bound local review, never timestamps."""
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest

from paper_execution import PaperEngine, PaperStore, TradingBlocked
from test_paper_execution import FakeBroker, NOW, snapshot


class BaselineRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.prepare_legacy()

    def prepare_legacy(self, filled=7):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = PaperStore(Path(temporary.name) / 'legacy.db')
        self.broker = FakeBroker()
        self.engine = PaperEngine(self.store, self.broker, clock=lambda: NOW + timedelta(seconds=2))
        self.store.change(lambda v: v.update(state='manual'))
        cycle = self.store.cycle(self.store.new_cycle({'rows': [{}, {}]}, 'legacy', False))
        self.order = self.store.claim(cycle, dict(account=self.broker.account, client_id=21,
            conid=1, symbol='AAA', side='BUY', quantity=7, limit_price=100, estimated_fee=1), NOW)
        self.store.update_order(self.order['ref'], order_id=7, perm_id=0, filled=filled)
        self.fill = dict(exec_id='mid-download', ref=self.order['ref'], account=self.broker.account,
            client_id=21, perm_id=123, conid=1, quantity=filled, cum_qty=filled, price=100, commission=1,
            time=(NOW + timedelta(seconds=.25)).isoformat())
        self.store.fill(self.fill)
        # The previous engine can persist this state: positions arrived before
        # the fill; observed_at was stamped after the rest of the download.
        self.previous = snapshot()
        self.previous['observed_at'] = (NOW + timedelta(seconds=.5)).isoformat()
        self.store.change(lambda v: v.update(last_snapshot=self.previous))
        self.broker.data.update(positions={'1': dict(conid=1, symbol='AAA', quantity=filled)},
            orders=[dict(self.order, status='Filled' if filled == 7 else 'Cancelled', filled=filled, quantity=7,
                         identity_source='completed', client_id=None, order_id=None, perm_id=123)],
            fills=[self.fill], observed_at=(NOW + timedelta(seconds=2)).isoformat())

    def review(self):
        with self.assertRaisesRegex(TradingBlocked, 'Review broker holdings'):
            self.engine.command('reconcile')
        return self.store.control()

    def accept(self, control):
        return self.engine.command('recover', account=self.broker.account,
            expected_revision=control['revision'], recovery_id=control['baseline_recovery']['id'])

    def test_fill_during_legacy_download_recovers_after_review_without_replay(self):
        control = self.review()
        self.assertEqual(control['last_snapshot'], self.previous)
        self.assertEqual(control['baseline_recovery']['snapshot']['positions']['1']['quantity'], 7)
        self.assertEqual(control['state'], 'paused')
        self.accept(control)
        restarted = PaperEngine(PaperStore(self.store.path), self.broker, clock=self.engine.clock)
        restarted.startup()
        for _ in range(2): restarted.reconcile()
        restarted.step(monitor=True)
        result = self.store.status()
        self.assertEqual(result['control']['last_snapshot']['execution_totals'], {'1': 7})
        self.assertEqual(result['control']['last_snapshot']['positions']['1']['quantity'], 7)
        self.assertEqual(result['orders'][0]['state'], 'FILLED')
        self.assertEqual(result['total_fills'], 1)
        self.assertEqual(result['current_plan']['state'], 'abandoned')
        self.assertEqual(result['control']['state'], 'paused')
        self.assertFalse(result['activity']['working'])
        self.assertIsNone(result['control'].get('baseline_recovery'))
        self.assertEqual(self.broker.sent, [])
        with self.assertRaises(TradingBlocked): self.accept(control)

    def test_review_also_handles_a_fill_already_in_legacy_positions(self):
        self.previous['positions'] = self.broker.data['positions']
        self.store.change(lambda v: v.update(last_snapshot=self.previous))
        self.accept(self.review())
        self.engine.reconcile()
        self.assertEqual(self.store.control()['last_snapshot']['positions']['1']['quantity'], 7)

    def test_changed_holdings_cannot_be_accepted_under_an_old_review(self):
        control = self.review()
        self.broker.data['positions']['1']['quantity'] = 8
        with self.assertRaisesRegex(TradingBlocked, 'changed'):
            self.accept(control)
        self.assertEqual(self.store.control()['last_snapshot'], self.previous)

    def test_new_pause_invalidates_the_review(self):
        control = self.review()
        self.engine.command('pause')
        with self.assertRaises(TradingBlocked): self.accept(control)
        self.assertIsNone(self.store.control().get('baseline_recovery'))
        self.assertEqual(self.store.control()['last_snapshot'], self.previous)

    def test_recovery_does_not_override_an_ordinary_checkpoint_mismatch(self):
        previous = {**self.previous, 'execution_totals': {'1': 7}}
        self.store.change(lambda v: v.update(last_snapshot=previous))
        with self.assertRaisesRegex(TradingBlocked, 'holdings changed outside verified executions'):
            self.engine.reconcile()
        self.assertIsNone(self.store.control().get('baseline_recovery'))
        with self.assertRaises(TradingBlocked):
            self.engine.command('recover', account=self.broker.account,
                expected_revision=self.store.control()['revision'], recovery_id='unreviewed')
        self.assertEqual(self.store.control()['last_snapshot'], previous)

    def test_incomplete_execution_evidence_does_not_offer_recovery(self):
        self.broker.data['fills'] = []
        with self.assertRaises(TradingBlocked): self.engine.reconcile()
        self.assertIsNone(self.store.control().get('baseline_recovery'))

    def test_stop_cancels_a_live_partially_filled_legacy_order_before_review(self):
        self.prepare_legacy(filled=3)
        self.broker.data['orders'][0].update(status='Submitted', client_id=21, order_id=7)
        self.engine.command('stop')
        self.engine.step(monitor=True)
        self.assertEqual(self.broker.cancelled, [self.order['ref']])
        self.assertEqual(self.store.orders()[0]['state'], 'CANCEL_REQUESTED')
        self.assertIsNone(self.store.control().get('baseline_recovery'))
        self.broker.data['orders'][0]['status'] = 'Cancelled'
        self.engine.step(monitor=True)
        control = self.store.control()
        self.assertFalse(control['cancel_requested'])
        self.assertIsNotNone(control['baseline_recovery'])
        self.assertEqual(control['state'], 'paused')
        self.assertEqual(control['last_snapshot'], self.previous)
        self.assertEqual(self.broker.sent, [])

    def test_idle_monitoring_keeps_the_same_review_and_does_not_execute(self):
        control = self.review()
        for _ in range(2): self.engine.step(monitor=True)
        current = self.store.control()
        self.assertEqual(current['revision'], control['revision'])
        self.assertEqual(current['baseline_recovery']['id'], control['baseline_recovery']['id'])
        self.assertEqual(current['last_snapshot'], self.previous)
        self.assertEqual(current['state'], 'paused')
        self.assertEqual(self.broker.sent, [])

    def test_new_open_broker_evidence_prevents_acceptance_even_with_a_terminal_local_row(self):
        self.prepare_legacy(filled=3)
        control = self.review()
        self.broker.data['orders'][0].update(status='Submitted', client_id=21, order_id=7)
        with self.assertRaisesRegex(TradingBlocked, 'Resolve open paper orders'):
            self.accept(control)
        self.assertEqual(self.store.control()['last_snapshot'], self.previous)

    def test_new_stop_during_broker_recheck_keeps_its_controls(self):
        from paper_execution import PreparationSuperseded
        control = self.review()
        original = self.broker.snapshot
        def interrupted():
            self.engine.command('stop')
            return original()
        self.broker.snapshot = interrupted
        with self.assertRaises(PreparationSuperseded): self.accept(control)
        self.assertEqual(self.store.control()['reason'], 'Stopped locally; cancellation of owned paper orders requested.')
        self.assertTrue(self.store.control()['cancel_requested'])
        self.assertEqual(self.store.control()['last_snapshot'], self.previous)

    def test_new_stop_wins_even_when_the_old_broker_snapshot_has_errors(self):
        from paper_execution import PreparationSuperseded
        control = self.review()
        original = self.broker.snapshot
        def interrupted():
            self.engine.command('stop')
            data = original()
            data['orders'].append(dict(ref='external', account=self.broker.account, status='Submitted'))
            return data
        self.broker.snapshot = interrupted
        with self.assertRaises(PreparationSuperseded): self.accept(control)
        self.assertTrue(self.store.control()['cancel_requested'])
        self.assertEqual(self.store.control()['reason'], 'Stopped locally; cancellation of owned paper orders requested.')

    def test_new_stop_wins_when_the_old_broker_request_raises(self):
        from paper_execution import PreparationSuperseded
        control = self.review()
        def interrupted():
            self.engine.command('stop')
            raise TimeoutError('stale broker request timed out')
        self.broker.snapshot = interrupted
        with self.assertRaises(PreparationSuperseded): self.accept(control)
        self.assertEqual(self.store.control()['reason'], 'Stopped locally; cancellation of owned paper orders requested.')

    def test_monitoring_preserves_a_recovery_queued_during_snapshot_collection(self):
        from types import SimpleNamespace
        from paper_execution import PaperService
        control = self.review()
        service = PaperService(self.store, lambda:self.broker)
        service.actions = self.engine.action_lock
        service.thread = SimpleNamespace(is_alive=lambda:True)
        service.owns_process = True
        original = self.broker.snapshot
        def queued():
            service.request('recover', account=self.broker.account, expected_revision=control['revision'],
                            recovery_id=control['baseline_recovery']['id'])
            return original()
        self.broker.snapshot = queued
        self.engine.step(monitor=True)
        current = self.store.control()
        self.assertEqual(current['revision'], control['revision'])
        self.assertEqual(current['command']['name'], 'recover')
        self.assertEqual(current['command']['recovery_id'], control['baseline_recovery']['id'])
        self.assertEqual(current['baseline_recovery']['id'], control['baseline_recovery']['id'])
        self.assertEqual(current['last_snapshot'], self.previous)

    def test_new_pause_during_sync_does_not_create_a_baseline_proposal(self):
        from paper_execution import PreparationSuperseded
        original = self.broker.snapshot
        def interrupted():
            self.engine.command('pause')
            return original()
        self.broker.snapshot = interrupted
        with self.assertRaises(PreparationSuperseded): self.engine.command('reconcile')
        self.assertIsNone(self.store.control().get('baseline_recovery'))
        self.assertEqual(self.store.control()['reason'], 'Paused locally; open orders continue to be monitored.')

    def test_changed_execution_receipts_require_a_new_review(self):
        self.prepare_legacy(filled=3)
        control = self.review()
        self.broker.data['fills'].append(dict(self.fill, exec_id='late-fill', quantity=4, cum_qty=7))
        self.broker.data['positions']['1']['quantity'] = 7
        self.broker.data['orders'][0].update(status='Filled', filled=7)
        with self.assertRaisesRegex(TradingBlocked, 'changed'): self.accept(control)
        self.assertEqual(self.store.control()['last_snapshot'], self.previous)

    def test_late_commission_report_does_not_change_the_reviewed_holdings(self):
        control = self.review()
        self.broker.data['fills'][0]['commission'] = 2
        self.accept(control)
        self.assertEqual(self.store.control()['last_snapshot']['execution_totals'], {'1': 7})
        self.assertEqual(self.store.status()['fills'][0]['commission'], 2)

    def test_worker_accepts_review_without_resuming_the_interrupted_cycle(self):
        from datetime import datetime, timezone
        import threading
        from paper_execution import PaperService
        review_ready, completed = threading.Event(), threading.Event()
        original = self.broker.snapshot
        def fresh():
            result = original()
            result['observed_at'] = datetime.now(timezone.utc).isoformat()
            return result
        self.broker.snapshot = fresh
        def pump(seconds):
            control = self.store.control()
            if control.get('baseline_recovery'): review_ready.set()
            if control['last_snapshot'].get('execution_totals') is not None:
                completed.set()
        self.broker.pump = pump
        service = PaperService(self.store, lambda:self.broker)
        service.start()
        try:
            self.assertTrue(service.ready.wait(2))
            self.assertTrue(review_ready.wait(7))
            control = self.store.control()
            service.request('recover', account=self.broker.account, expected_revision=control['revision'],
                            recovery_id=control['baseline_recovery']['id'])
            self.assertTrue(completed.wait(7))
            result = self.store.status()
            self.assertEqual(result['control']['state'], 'paused')
            self.assertEqual(result['current_plan']['state'], 'abandoned')
            self.assertEqual(result['control']['last_snapshot']['execution_totals'], {'1':7})
            self.assertEqual(self.broker.sent, [])
        finally: service.close()


if __name__ == '__main__': unittest.main()

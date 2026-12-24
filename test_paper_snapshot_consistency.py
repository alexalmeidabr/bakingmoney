"""Reconcile position/execution reads that straddle a fill, without replay."""
import copy
from pathlib import Path
import tempfile
import unittest

from paper_execution import PaperEngine, PaperStore, TradingBlocked, PreparationSuperseded
from test_paper_working_orders import WorkingBroker


class SnapshotConsistencyTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store=PaperStore(Path(temp.name)/'paper.db')
        self.broker=WorkingBroker()
        self.engine=PaperEngine(self.store,self.broker,clock=lambda:self.broker.now)
        self.engine.startup()
        self.store.configure({'schedule_mode':'manual','daily_turnover_pct':100,'max_working_orders':1})
        self.engine.command('run',account=self.broker.account)
        self.engine.step()
        self.before=self.store.control()

    def interleaved_snapshot(self, first, after_first=None):
        original=self.broker.snapshot
        calls=[]
        def snapshot():
            calls.append(1)
            if len(calls)==1: return copy.deepcopy(first)
            if after_first: after_first()
            return original()
        self.broker.snapshot=snapshot
        return calls

    def test_fill_received_after_position_read_rechecks_without_abandoning_cycle(self):
        self.broker.fill_order(0)
        first=self.broker.snapshot()
        first['positions']={}
        self.interleaved_snapshot(first)
        self.engine.step()
        control=self.store.control()
        self.assertEqual(control['state'],'manual')
        self.assertEqual(control['revision'],self.before['revision'])
        self.assertEqual(control['last_snapshot']['positions']['1']['quantity'],93)
        self.assertEqual(control['last_snapshot']['execution_totals']['1'],93)
        self.assertEqual(self.store.status()['total_fills'],1)
        self.assertEqual(self.store.status()['current_plan']['state'],'active')
        self.engine.step()
        self.assertEqual(len(self.broker.sent),2)
        self.assertEqual([o['symbol'] for o in self.broker.sent],['STK1','STK2'])

    def test_positions_ahead_of_execution_reports_require_verified_fill_before_acceptance(self):
        self.broker.fill_order(0)
        first=self.broker.snapshot()
        first['fills']=[]
        self.interleaved_snapshot(first)
        self.engine.step()
        self.assertEqual(self.store.control()['state'],'manual')
        self.assertEqual(self.store.control()['revision'],self.before['revision'])
        self.assertEqual(self.store.status()['total_fills'],1)
        self.assertEqual(self.store.control()['last_snapshot']['positions']['1']['quantity'],93)

    def test_persistent_external_position_change_still_pauses_after_bounded_reads(self):
        self.broker.data['positions']={'99':dict(conid=99,symbol='EXTERNAL',quantity=1)}
        calls=[]
        original=self.broker.snapshot
        def snapshot():
            calls.append(1)
            return original()
        self.broker.snapshot=snapshot
        with self.assertRaisesRegex(TradingBlocked,'holdings changed outside verified executions'):
            self.engine.reconcile()
        self.assertEqual(len(calls),3)
        self.assertEqual(self.store.control()['state'],'paused')
        self.assertEqual(self.store.control()['last_snapshot'],self.before['last_snapshot'])
        self.assertIsNone(self.store.control()['baseline_recovery'])
        self.assertEqual(len(self.broker.sent),1)

    def test_persistently_old_positions_never_advance_the_execution_checkpoint(self):
        self.broker.fill_order(0)
        old=self.broker.snapshot()
        old['positions']={}
        original=self.broker.snapshot
        self.broker.snapshot=lambda:copy.deepcopy(old)
        with self.assertRaises(TradingBlocked):self.engine.reconcile()
        self.assertEqual(self.store.control()['last_snapshot'],self.before['last_snapshot'])
        self.assertEqual(self.store.status()['total_fills'],1)
        self.assertEqual(self.store.control()['state'],'paused')
        # A later consistent read acknowledges the already recorded execution,
        # while explicit user authorization is still required to start a new cycle.
        self.broker.snapshot=original
        self.engine.reconcile()
        self.assertEqual(self.store.control()['last_snapshot']['execution_totals']['1'],93)
        self.assertEqual(self.store.status()['total_fills'],1)
        self.assertEqual(self.store.control()['state'],'paused')
        self.assertEqual(self.store.status()['current_plan']['state'],'abandoned')

    def test_unwitnessed_fill_does_not_get_accepted_as_an_external_baseline(self):
        self.broker.fill_order(0)
        self.broker.data['fills']=[]
        with self.assertRaisesRegex(TradingBlocked,'awaits execution evidence'):
            self.engine.reconcile()
        self.assertEqual(self.store.status()['total_fills'],0)
        self.assertEqual(self.store.control()['last_snapshot'],self.before['last_snapshot'])
        self.assertEqual(self.store.control()['state'],'paused')
        self.assertIsNone(self.store.control()['baseline_recovery'])

    def test_terminal_receipt_disappearing_on_recheck_cannot_release_unwitnessed_fill(self):
        self.broker.fill_order(0)
        first=self.broker.snapshot()
        first.update(positions={},fills=[])
        later=copy.deepcopy(first)
        later['orders']=[]
        calls=[]
        def snapshot():
            calls.append(1)
            return copy.deepcopy(first if len(calls)==1 else later)
        self.broker.snapshot=snapshot
        self.engine.step()
        self.assertEqual(len(self.broker.sent),1)
        self.assertEqual(self.store.control()['state'],'paused')
        self.assertIn('awaits execution evidence',self.store.control()['reason'])
        self.assertEqual(self.store.status()['total_fills'],0)
        self.assertEqual(self.store.control()['last_snapshot'],self.before['last_snapshot'])

    def test_stop_during_recheck_keeps_its_reason_revision_and_queued_command(self):
        self.broker.fill_order(0)
        first=self.broker.snapshot()
        first['positions']={}
        stopped=[]
        def stop():
            self.engine.command('stop')
            self.store.change(lambda v:v.update(command=dict(name='reconcile',revision=v['revision'],request_id='new-sync')))
            stopped.append(self.store.control())
        calls=self.interleaved_snapshot(first,stop)
        self.assertIs(self.engine.step(),False)
        current=self.store.control()
        self.assertEqual(len(calls),2)
        for field in ('state','reason','revision','command','cancel_requested'):
            self.assertEqual(current[field],stopped[0][field])
        self.assertEqual(current['last_snapshot'],self.before['last_snapshot'])
        self.assertEqual(len(self.broker.sent),1)

    def test_external_open_order_is_not_hidden_by_a_concurrent_position_mismatch(self):
        first=self.broker.snapshot()
        first['positions']={'99':dict(conid=99,quantity=1)}
        first['orders'].append(dict(ref='manual',account=self.broker.account,status='Submitted'))
        calls=self.interleaved_snapshot(first)
        with self.assertRaisesRegex(TradingBlocked,'external or untracked'):
            self.engine.reconcile()
        self.assertEqual(len(calls),1)
        self.assertEqual(self.store.control()['state'],'paused')
        self.assertEqual(self.store.control()['last_snapshot'],self.before['last_snapshot'])

    def test_execution_identity_failure_is_never_retried_or_accepted(self):
        self.broker.fill_order(0)
        first=self.broker.snapshot()
        first['fills'][0]['client_id']=99
        calls=self.interleaved_snapshot(first)
        self.assertIs(self.engine.step(),False)
        self.assertEqual(len(calls),1)
        self.assertIn('account/client/contract mismatch',self.store.control()['reason'])
        self.assertEqual(self.store.status()['total_fills'],0)
        self.assertEqual(self.store.control()['last_snapshot'],self.before['last_snapshot'])

    def test_partial_fill_recheck_retains_remaining_cash_and_working_slot(self):
        self.broker.fill_order(0,quantity=10)
        first=self.broker.snapshot()
        first['positions']={}
        self.interleaved_snapshot(first)
        self.engine.step()
        self.assertEqual(self.store.control()['state'],'manual')
        self.assertEqual(self.store.control()['last_snapshot']['positions']['1']['quantity'],10)
        self.assertEqual(len(self.store.orders(active=True)),1)
        self.assertAlmostEqual(self.store.buy_commitments(self.broker.account),8309.3)
        self.assertEqual(len(self.broker.sent),1)


if __name__=='__main__':unittest.main()

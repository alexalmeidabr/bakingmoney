"""Isolated scheduler tests. Synthetic tool receipts never prove real recovery."""
import base64
import concurrent.futures
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import subprocess
import sys

from evaluation_archive import EvaluationArchive
from review_runs import ReviewRunStore, RunConflict, STAGES
from review_infrastructure import due_checks, identity, INTERVALS, approve_resolution


class InfrastructureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.now = 1000
        self.archive = EvaluationArchive(self.root / 'archive')
        self.store = ReviewRunStore(self.root / 'ops.db', clock=lambda: self.now, archive=self.archive)
        self.store.create('TEST', 1, {'method': 'a'*64, 'research_cutoff': 'b'*64}, run_id='run')
        self.archive.create('TEST', 'run', 1, '2026-12-28T00:00:00Z', {'method': 'a'*64, 'research_cutoff': 'b'*64})
        self.count = 0

    def upload(self, name, record):
        raw = json.dumps(record).encode()
        pin = dict(path=name, sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
        self.archive.upload('TEST', 'run', name, pin['sha256'], len(raw), 0, base64.b64encode(raw).decode())
        return pin

    def event(self, action, **kw):
        run = self.store.get('run'); self.count += 1
        return self.store.update('run', dict(action=action, event_id='event-'+str(self.count),
            expected_revision=run['revision'], **kw))

    def pause(self):
        self.error = self.upload('tool-error.json', dict(source='work_tool_error', code='environment_offline',
            environment_id='synthetic-work-host', tool_call_id='synthetic-call', bakingmoney='healthy', mcp='healthy'))
        return self.event('infrastructure_pause', reason='Synthetic confirmed executor interruption',
            observation=dict(kind='executor_unavailable', receipt=self.error))

    def task(self):
        return self.store.get('run')['infrastructure_recovery']

    def check(self, outcome, **kw):
        self.now = self.task()['next_check_at']
        return self.event('infrastructure_check', task_id=self.task()['id'], outcome=outcome,
            reason='Synthetic check: '+outcome, **kw)

    def resolve(self):
        evidence = self.upload('manual-reconnection.json', dict(synthetic=True,
            message='Synthetic operator receipt only, not a supported Work host adapter'))
        self.count += 1
        event = dict(action='infrastructure_resolve', expected_revision=self.store.get('run')['revision'],
            event_id='event-'+str(self.count), task_id=self.task()['id'],
            reason='Synthetic explicit manual reconciliation', operator='test-operator',
            manual_reconciliation=True, writes_reconciled=True, assignments_reconciled=True, evidence=[evidence])
        with self.assertRaises(RunConflict): self.store.update('run',event)
        approve_resolution(self.store,'run',event)
        return self.store.update('run',event)

    def complete_before_lead(self):
        for stage in STAGES:
            if stage == 'lead': break
            run = self.event('start', stage=stage, agent_id='test-'+stage, input_hash='c'*64)
            self.event('complete', stage=stage, lease_id=run['stages'][stage]['lease_id'],
                       artifacts=[self.upload(stage+'.json', dict(synthetic=stage))])

    def test_confirmed_disconnect_preserves_completed_stages_budget_and_checkpoint(self):
        self.complete_before_lead()
        before = self.store.get('run')
        self.pause()
        after = self.store.get('run')
        self.assertEqual(before['stages'], after['stages'])
        self.assertEqual(identity(before), identity(after))
        self.assertEqual(after['infrastructure_recovery']['earliest_unfinished'], ['lead'])
        self.assertEqual(after['presentation_status'], 'paused_infrastructure')
        self.assertEqual(self.task()['next_check_at'], 1300)
        self.assertFalse(self.task()['automatic_continuation'])
        for action in ('start', 'reserve', 'activate', 'retry', 'invalidate', 'recovery_dispatch'):
            with self.assertRaises(RunConflict): self.event(action, stage='lead')

    def test_stale_heartbeat_analytical_blocker_and_mcp_outage_do_not_confirm_work_disconnect(self):
        run = self.event('start', stage='evidence_assembler', agent_id='a', input_hash='c'*64)
        self.now += 500
        self.assertEqual(self.store.get('run')['presentation_status'], 'running_progress_warning')
        self.assertNotIn('infrastructure_recovery', self.store.get('run'))
        self.assertEqual(due_checks(self.store), [])
        self.event('block', stage='evidence_assembler', lease_id=run['stages']['evidence_assembler']['lease_id'],
                   failure_kind='analytical_validation', message='Material analytical question remains')
        self.assertEqual(due_checks(self.store), [])
        for code in ('stale_heartbeat', 'mcp_unavailable', 'approval_wait'):
            pin = self.upload(code+'.json', dict(source='work_tool_error', code=code,
                environment_id='host', tool_call_id='call'))
            with self.assertRaises(ValueError):
                self.event('infrastructure_pause', reason=code,
                    observation=dict(kind='executor_unavailable', receipt=pin))

    def test_restart_retries_backoff_exhaustion_and_notification_dedup(self):
        self.pause()
        for attempt in range(5):
            self.now = self.task()['next_check_at']
            # Reconstruct the store as an application/scheduler restart would.
            self.store = ReviewRunStore(self.root/'ops.db', clock=lambda:self.now, archive=self.archive)
            self.assertEqual(len(due_checks(self.store)), 1)
            self.assertEqual(due_checks(self.store), [])
            self.assertEqual(self.task()['attempts'], attempt+1)
            if attempt < 4: self.assertEqual(self.task()['next_check_at'], self.now+INTERVALS[attempt+1])
        self.assertEqual(self.task()['state'], 'exhausted')
        self.assertIsNone(self.task()['next_check_at'])
        self.assertEqual(len(self.task()['checks']), 5)
        self.assertEqual(len(self.task()['notifications']), 2)

    def test_reconnection_after_checks_cannot_claim_automatic_continuation(self):
        self.pause()
        self.check('executor_unavailable', evidence=[self.error])
        self.check('executor_unavailable', evidence=[self.error])
        self.check('ready_resume_unsupported', evidence=[self.error])
        self.assertEqual(self.task()['state'], 'needs_action')
        self.assertFalse(self.task()['automatic_continuation'])
        self.assertEqual(due_checks(self.store), [])
        with self.assertRaises(ValueError):
            self.event('infrastructure_control', task_id=self.task()['id'], decision='resume', reason='No adapter')

    def test_uncertain_ack_and_incomplete_writes_hold_without_reexecution(self):
        self.pause()
        self.check('uncertain', evidence=[self.error])
        self.assertEqual(self.task()['state'], 'needs_action')
        with self.assertRaises(ValueError):
            self.event('infrastructure_resolve', task_id=self.task()['id'], reason='Uncertain writes', operator='x')
        self.assertEqual(self.task()['state'], 'needs_action')

    def test_mcp_and_work_unavailable_are_recorded_without_http_dependency(self):
        self.pause(); self.check('both_unavailable', evidence=[self.error])
        self.assertEqual(self.task()['checks'][-1]['outcome'], 'both_unavailable')
        self.now = self.task()['next_check_at']
        # Default tick never calls HTTP, MCP or a model.
        self.assertEqual(due_checks(self.store)[0]['outcome'], 'adapter_unavailable')

    def test_duplicate_schedulers_commit_one_check(self):
        self.pause(); self.now = 1300
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda _: due_checks(self.store), range(2)))
        self.assertEqual(self.task()['attempts'], 1)
        self.assertEqual(len(self.task()['checks']), 1)

    def test_external_supervisor_process_restart_preserves_due_task(self):
        self.pause()
        command=[sys.executable,str(Path(__file__).parent/'tools/review_supervisor.py'),
            '--database',str(self.root/'ops.db'),'--archive-root',str(self.root/'archive')]
        first=json.loads(subprocess.check_output(command))
        second=json.loads(subprocess.check_output(command))
        self.assertEqual(first['checks'][0]['outcome'],'adapter_unavailable')
        self.assertEqual(second['checks'],[])
        self.assertFalse(first['automatic_continuation'])
        self.assertEqual(self.task()['attempts'],1)

    def test_user_pause_cancel_checks_and_run_cancellation_stop_scheduler(self):
        self.pause(); task_id=self.task()['id']
        self.event('infrastructure_control', task_id=task_id, decision='pause', reason='User pause')
        self.now=2000; self.assertEqual(due_checks(self.store), [])
        self.event('infrastructure_control', task_id=task_id, decision='resume_checks', reason='User resumes checks')
        self.assertEqual(self.task()['attempts'], 0)
        self.event('infrastructure_control', task_id=task_id, decision='cancel_checks', reason='User cancels checks')
        self.assertEqual(due_checks(self.store), [])
        self.event('cancel', reason='User cancelled review', worker_stopped=True)
        self.assertEqual(self.task()['state'], 'suspended')
        self.assertEqual(due_checks(self.store), [])

    def test_manual_reconciliation_retains_originals_and_counts_and_excludes_downtime(self):
        self.complete_before_lead()
        stages=copy.deepcopy(self.store.get('run')['stages'])
        self.now=1010; self.pause(); self.now=1610
        self.assertEqual(self.task()['infrastructure_downtime_seconds'], 600)
        self.resolve()
        self.assertEqual(self.store.get('run')['stages'], stages)
        self.assertEqual(self.task()['state'], 'resolved_manually')
        self.now=2000
        self.assertEqual(self.task()['infrastructure_downtime_seconds'], 600)
        self.assertEqual(due_checks(self.store), [])
        self.assertFalse(self.task()['automatic_continuation'])

    def test_infrastructure_time_excluded_once_even_with_recorded_running_author(self):
        self.event('start',stage='evidence_assembler',agent_id='test',input_hash='c'*64)
        self.now=1010; self.pause(); self.now=1610
        run=self.store.get('run')
        self.assertEqual(run['execution_elapsed_seconds'],10)
        self.assertEqual(run['execution_excluded_seconds'],600)
        self.assertEqual(run['infrastructure_recovery']['infrastructure_downtime_seconds'],600)
        self.assertEqual(run['stages']['evidence_assembler']['status'],'running')
        self.assertFalse(run['execution_clock_running'])
        self.resolve(); self.now=1710
        run=self.store.get('run')
        self.assertEqual(run['execution_elapsed_seconds'],110)
        self.assertEqual(run['execution_excluded_seconds'],600)

    def test_completed_work_changed_suspends_schedule(self):
        self.pause()
        # Existing author output may still arrive; its acceptance changes checkpoint.
        self.event('activity', activity=dict(id='operator',kind='coordinator',label='Manual inspection',status='running',
            agent_id='test-operator',input_hash='e'*64))
        self.now=1300
        self.assertEqual(due_checks(self.store)[0]['outcome'], 'checkpoint_changed')
        self.assertEqual(self.task()['state'], 'needs_action')

    def test_submit_guard_blocks_bound_and_unbound_saves_during_hold(self):
        from review_saved_results import check_submission
        self.pause()
        with self.store.connect() as c:
            for payload in ({'base_version_id':1},{'base_version_id':1,'work_review_run_id':'run'}):
                with self.assertRaises(RunConflict): check_submission(c,'TEST',payload)

    def test_restore_and_approval_wait_suspend_checks_without_changing_deadline(self):
        self.pause(); deadline=self.task()['next_check_at']
        with self.store.connect() as c:
            raw=json.loads(c.execute('SELECT data FROM work_review_runs').fetchone()[0])
            raw['restore_reconciliation_required']=True
            c.execute('UPDATE work_review_runs SET data=?',(json.dumps(raw),))
        self.now=2000
        self.assertEqual(due_checks(self.store),[])
        self.assertEqual(self.task()['state'],'suspended')
        with self.store.connect() as c:
            raw.pop('restore_reconciliation_required')
            raw['stages']['scenario_validation']['status']='completed'
            c.execute('UPDATE work_review_runs SET data=?',(json.dumps(raw),))
        self.assertEqual(due_checks(self.store),[])
        self.assertEqual(self.task()['state'],'suspended')
        with self.assertRaises(RunConflict):
            self.event('infrastructure_control', task_id=self.task()['id'], decision='resume_checks', reason='Approval must remain held')

    def test_explicit_uncertain_host_cannot_be_cleared_by_local_approval(self):
        self.pause()
        with self.store.connect() as c:
            raw=json.loads(c.execute('SELECT data FROM work_review_runs').fetchone()[0])
            raw['blockers']={'unknown':dict(id='unknown',status='open',category='host_uncertain',
                stage='lead',lease_id='unknown',reason='Actual host ack unavailable')}
            c.execute('UPDATE work_review_runs SET data=?',(json.dumps(raw),))
        with self.assertRaises(RunConflict): self.resolve()

    def test_missing_original_receipt_rejects_pause_without_task(self):
        pin=dict(path='missing.json',sha256='a'*64,bytes=100)
        with self.assertRaises((KeyError,ValueError,FileNotFoundError)):
            self.event('infrastructure_pause', reason='Original not transferred',
                observation=dict(kind='executor_unavailable',receipt=pin))
        self.assertNotIn('infrastructure_recovery',self.store.get('run'))

    def test_repeated_outages_preserve_prior_task_and_attempt_history(self):
        self.pause(); original=self.task()['id']; self.resolve()
        self.now+=10; self.pause()
        self.assertNotEqual(self.task()['id'],original)
        with self.store.connect() as c:
            raw=json.loads(c.execute('SELECT data FROM work_review_runs').fetchone()[0])
        self.assertEqual(raw['infrastructure_recovery_history'][0]['id'],original)
        self.assertEqual(raw['infrastructure_recovery_history'][0]['state'],'resolved_manually')

    def test_actual_meta_history_keeps_offline_and_reconnected_observations_distinct(self):
        fixture=json.loads((Path(__file__).parent/'tests/fixtures/meta_executor_interruption_20261228.json').read_text())
        events={e['revision']:e for e in fixture['events']}
        self.assertEqual(fixture['base_version_id'], 983)
        self.assertEqual(events[73]['activity']['status'], 'blocked')
        self.assertIn('last local write completion is unknown', events[73]['activity']['message'])
        self.assertIn('all three first-pass variable reviews are completed', events[73]['activity']['message'])
        self.assertEqual(events[74]['activity']['status'], 'running')
        self.assertIn('no unresolved committed recovery dispatch', events[74]['activity']['message'])
        # Replay observations with synthetic stages/receipts, never live artifacts.
        self.complete_before_lead(); self.pause()
        self.now += events[74]['at']-events[73]['at']
        self.assertAlmostEqual(self.task()['infrastructure_downtime_seconds'], 1545.122632741928)
        self.resolve()
        self.assertEqual(self.store.get('run')['stages']['lead']['attempt'], 0)


if __name__ == '__main__': unittest.main()

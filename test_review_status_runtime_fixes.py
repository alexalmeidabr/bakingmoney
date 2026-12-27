"""PR143 review regressions using isolated journals and real archive validation."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch
import uuid

import test_review_status_runtime as runtime_fixtures
import test_review_recovery as recovery_fixtures
from review_recovery import linked_execution


class RetirementRuntimeTests(unittest.TestCase):
    setUp = runtime_fixtures.StatusRuntimeTests.setUp
    event = runtime_fixtures.StatusRuntimeTests.event
    start = runtime_fixtures.StatusRuntimeTests.start
    block = runtime_fixtures.StatusRuntimeTests.block

    def test_dependency_and_handoff_retirement_cannot_keep_interrupted_execution_active(self):
        self.now = 1200
        self.start()
        parent = 'stage:evidence_assembler:' + self.run['stages']['evidence_assembler']['lease_id']
        pin = dict(path='original.json', sha256='d'*64, bytes=2)
        self.event('activity', activity=dict(id='producer', label='Dependency-bound preparation',
            kind='coordinator', agent_id='fixture-producer', input_hash='e'*64, status='running',
            depends_on=[parent], artifacts=[pin]))
        self.event('activity', activity=dict(id='consumer', label='Handoff-bound preparation',
            kind='coordinator', agent_id='fixture-consumer', input_hash='e'*64, status='running',
            inputs=[dict(node_id='producer', artifacts=[pin])]))
        self.event('activity', activity=dict(id='indirect', label='Indirect dependency',
            kind='coordinator', agent_id='fixture-indirect', input_hash='e'*64, status='running',
            depends_on=['consumer']))
        self.now = 1250
        self.event('invalidate', stage='evidence_assembler', new_input_hash='c'*64,
                   worker_stopped=True, reason='Synthetic changed inputs')
        self.now = 1300
        self.event('start', stage='evidence_assembler', agent_id='fixture-retry', input_hash='c'*64)
        self.now = 1400
        self.block()
        with self.store.connect() as c:
            before = c.execute('SELECT data FROM work_review_runs WHERE id=?', ('test',)).fetchone()[0]
        self.now = 2000
        first = self.store.get('test')
        self.now = 5600
        result = self.store.get('test')
        self.assertEqual(result['presentation_status'], 'blocked')
        self.assertEqual(result['active_work_count'], 0)
        self.assertEqual(first['execution_elapsed_seconds'], 200)
        self.assertEqual(result['execution_elapsed_seconds'], 200)
        self.assertEqual(result['execution_excluded_seconds'], 4200)
        self.assertFalse(result['execution_clock_running'])
        for id in ('producer', 'consumer', 'indirect'):
            self.assertTrue(result['activities'][id]['historical'])
            self.assertEqual(result['activities'][id]['retired_at'], 1250)
        self.assertEqual(result['activities']['producer']['artifacts'], [pin])
        with self.store.connect() as c:
            self.assertEqual(c.execute('SELECT data FROM work_review_runs WHERE id=?', ('test',)).fetchone()[0], before)


class RecoveryPresentationTests(unittest.TestCase):
    setUp = recovery_fixtures.RecoveryTests.setUp
    upload = recovery_fixtures.RecoveryTests.upload
    contract = recovery_fixtures.RecoveryTests.contract
    bundle = recovery_fixtures.RecoveryTests.bundle

    def event(self, **body):
        body.setdefault('event_id', str(uuid.uuid4()))
        return recovery_fixtures.RecoveryTests.event(self, **body)

    def outages(self):
        self.start_time = self.state['started_at']
        self.now = self.start_time + 10
        self.store.clock = lambda: self.now
        self.contract()
        self.originals, self.manifest = self.bundle()
        run = self.event(action='start', stage='omission_auditor', agent_id='fixture-other-host', input_hash='c'*64)
        other_lease = run['stages']['omission_auditor']['lease_id']
        policy = self.upload('fixture-policy.md', (Path(__file__).parent / 'docs/review-continuation.md').read_bytes())
        self.event(action='adopt_recovery_policy', policy_version='review_continuation_v1',
                   document=policy, reason='Explicit synthetic policy adoption')
        for offset, id, stage, lease in [
            (50, 'outage-a', 'evidence_assembler', self.state['lease_id']),
            (60, 'outage-b', 'omission_auditor', other_lease),
        ]:
            self.now = self.start_time + offset
            self.event(action='classify_blocker', stage=stage, lease_id=lease,
                blocker=dict(id=id, category='infrastructure_interruption', owner='fixture',
                    reason='Fixture host stopped', remediation='Restore fixture',
                    completion_criteria='Fixture host restored', evidence=[self.dep]))

    def resolve_first(self):
        self.now = self.start_time + 1000
        return self.event(action='resolve_blocker', blocker_id='outage-a',
            reason='Only A restored; B remains stopped', evidence=[self.dep])

    def test_resolution_alone_never_creates_an_execution_interval(self):
        self.outages()
        first = self.resolve_first()
        self.now = self.start_time + 2000
        result = self.store.get('run')
        self.assertEqual(result['presentation_status'], 'blocked')
        self.assertEqual(result['active_work_count'], 0)
        self.assertEqual(first['execution_elapsed_seconds'], 60)
        self.assertEqual(result['execution_elapsed_seconds'], 60)
        self.assertFalse(result['execution_clock_running'])
        self.assertEqual([b['id'] for b in result['unresolved_blockers']], ['outage-b'])

    def test_explicit_recovery_interval_ends_and_verified_resume_retains_prior_execution(self):
        self.outages()
        self.resolve_first()
        self.now = self.start_time + 1010
        self.event(action='activity', activity=dict(id='recovery', label='Timed recovery',
            kind='coordinator', agent_id='fixture-coordinator', input_hash='c'*64, status='running'))
        self.now = self.start_time + 1020
        first = self.event(action='activity', activity=dict(id='recovery', status='completed'))
        self.now = self.start_time + 2020
        result = self.store.get('run')
        self.assertEqual(first['execution_elapsed_seconds'], 70)
        self.assertEqual(result['execution_elapsed_seconds'], 70)
        self.assertFalse(result['execution_clock_running'])
        self.assertEqual(result['activities']['recovery']['status'], 'completed')
        self.assertEqual(result['blockers']['outage-b']['status'], 'open')
        self.now = self.start_time + 2100
        self.event(action='recover_output', stage='evidence_assembler', lease_id=self.state['lease_id'],
                   worker_stopped=True, reason='Exact archived originals independently verified')
        self.now = self.start_time + 2200
        result = self.store.get('run')
        self.assertEqual(result['execution_elapsed_seconds'], 170)
        self.assertEqual(result['execution_started_at'], self.start_time)
        self.assertEqual(result['stages']['evidence_assembler']['attempt'], 1)
        self.assertEqual(result['stages']['evidence_preflight']['status'], 'pending')
        self.assertEqual(result['stages']['evidence_assembler']['output_bundle']['manifest'], self.manifest)

    def later_failure(self, action, message):
        self.outages()
        self.resolve_first()
        self.now = self.start_time + 2100
        self.event(action='recover_output', stage='evidence_assembler', lease_id=self.state['lease_id'],
                   worker_stopped=True, reason='Exact archived originals independently verified')
        self.now = self.start_time + 2200
        result = self.event(action=action, stage='evidence_assembler', lease_id=self.state['lease_id'],
                            failure_kind='infrastructure_interruption', message=message)
        current = [b for b in result['unresolved_blockers'] if b['stage'] == 'evidence_assembler']
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]['category'], 'infrastructure_interruption')
        self.assertEqual(current[0]['reason'], message)
        self.assertEqual(current[0]['status'], 'failed' if action == 'fail' else 'blocked')
        self.assertEqual(result['blockers']['outage-a']['status'], 'resolved')
        with self.store.connect() as c, patch('time.time', return_value=self.now):
            before = c.execute('SELECT data FROM work_review_runs WHERE id=?', ('run',)).fetchone()[0]
            news = linked_execution(c, 'TEST', 'run')
            self.assertEqual(news['unresolved_blockers'], result['unresolved_blockers'])
            self.assertEqual(c.execute('SELECT data FROM work_review_runs WHERE id=?', ('run',)).fetchone()[0], before)

    def test_new_same_lease_block_with_identical_reason_remains_visible_in_work_and_news(self):
        self.later_failure('block', 'Fixture host stopped')

    def test_new_same_lease_failure_with_distinct_reason_remains_visible_in_work_and_news(self):
        self.later_failure('fail', 'Second distinct executor outage')

    def test_unknown_failure_timestamp_is_not_hidden_by_a_resolved_classification(self):
        self.outages()
        result = self.resolve_first()
        raw = copy.deepcopy(result)
        raw['stages']['evidence_assembler']['failure'].pop('observed_at')
        from review_presentation import presentation
        from review_runs import STAGES
        projected = presentation(raw, self.now, STAGES)
        self.assertTrue(any(b['stage'] == 'evidence_assembler' for b in projected['unresolved_blockers']))

    def test_same_clock_tick_and_reason_still_identify_a_new_failure_occurrence(self):
        self.now = self.state['started_at'] + 50
        self.store.clock = lambda: self.now
        self.contract()
        self.bundle()
        policy = self.upload('same-tick-policy.md', (Path(__file__).parent / 'docs/review-continuation.md').read_bytes())
        self.event(action='adopt_recovery_policy', policy_version='review_continuation_v1',
                   document=policy, reason='Explicit synthetic policy adoption')
        self.event(action='classify_blocker', stage='evidence_assembler', lease_id=self.state['lease_id'],
            blocker=dict(id='old-outage', category='infrastructure_interruption', owner='fixture',
                reason='Identical host outage', remediation='Restore fixture',
                completion_criteria='Fixture host restored', evidence=[self.dep]))
        self.event(action='resolve_blocker', blocker_id='old-outage', reason='Fixture restored', evidence=[self.dep])
        self.event(action='recover_output', stage='evidence_assembler', lease_id=self.state['lease_id'],
                   worker_stopped=True, reason='Exact archived originals independently verified')
        result = self.event(action='block', stage='evidence_assembler', lease_id=self.state['lease_id'],
                            failure_kind='infrastructure_interruption', message='Identical host outage')
        self.assertEqual(len(result['unresolved_blockers']), 1)
        self.assertTrue(result['unresolved_blockers'][0]['id'].startswith('stage:'))
        self.assertEqual(result['workflow']['coordinator']['status'], 'interrupted')
        with self.store.connect() as c, patch('time.time', return_value=self.now):
            self.assertEqual(linked_execution(c, 'TEST', 'run')['coordinator']['status'], 'interrupted')


class CoordinatorActivityRecoveryTests(unittest.TestCase):
    setUp = recovery_fixtures.RecoveryTests.setUp
    upload = recovery_fixtures.RecoveryTests.upload
    event = recovery_fixtures.RecoveryTests.event

    def blocked_coordinator(self, status):
        from review_recovery import binding
        self.now = self.state['started_at'] + 10
        self.store.clock = lambda: self.now
        stage, aid = 'evidence_preflight', 'coordinator-handoff'
        self.event(action='activity', activity=dict(id=aid, stage=stage, kind='coordinator',
            label='Prepare complete evidence handoff', agent_id='fixture-coordinator',
            input_hash=self.state['input_hash'], status='running'))
        outputs = [dict(path='coord-output.json', kind='output'), dict(path='coord-handoff.json', kind='handoff')]
        run = self.event(action='output_contract', stage=stage, activity_id=aid, lease_id=aid,
                         dependencies=[self.dep], outputs=outputs)
        files = [self.upload(out['path'], ('Original ' + out['path']).encode()) for out in outputs]
        manifest = dict(version='review_output_bundle_v1', binding=binding(run, stage, aid),
                        contract=run['activities'][aid]['output_contract'], files=files)
        import json
        pin = self.upload('coord-bundle.json', json.dumps(manifest).encode())
        self.event(action='output_bundle', stage=stage, activity_id=aid, lease_id=aid, manifest=pin)
        self.now += 10
        run = self.event(action='activity', failure_kind='infrastructure_interruption',
            activity=dict(id=aid, status=status, message='Synthetic coordinator host interruption'))
        return stage, aid, run['activities'][aid]['output_contract'], pin

    def recover_coordinator(self, status):
        stage, aid, contract, pin = self.blocked_coordinator(status)
        originals = {p['path']: self.archive.read('TEST', 'run', p['path'])[0]
                     for p in self.store.get('run')['activities'][aid]['output_bundle']['files']}
        self.now += 10
        run = self.event(action='recover_output', stage=stage, activity_id=aid, lease_id=aid,
                         worker_stopped=True, reason='Exact archived originals independently verified')
        summary = run['workflow']['coordinator']
        self.assertEqual(summary['status'], 'active')
        self.assertEqual(summary['active_task_count'], 1)
        self.assertEqual(summary['latest_activity']['action'], 'recover_output')
        self.assertEqual(run['activities'][aid]['status'], 'running')
        self.assertEqual(run['activities'][aid]['output_contract'], contract)
        self.assertEqual(run['activities'][aid]['output_bundle']['manifest'], pin)
        self.assertEqual(run['stages'][stage]['status'], 'pending')
        for path, raw in originals.items():
            self.assertEqual(self.archive.read('TEST', 'run', path)[0], raw)
        with self.store.connect() as c, patch('time.time', return_value=self.now):
            before = c.execute('SELECT data FROM work_review_runs WHERE id=?', ('run',)).fetchone()[0]
            self.assertEqual(linked_execution(c, 'TEST', 'run')['coordinator'], summary)
            self.assertEqual(c.execute('SELECT data FROM work_review_runs WHERE id=?', ('run',)).fetchone()[0], before)
        self.now += 400
        self.assertEqual(self.store.get('run')['workflow']['coordinator']['status'], 'active_progress_warning')

    def test_verified_blocked_coordinator_recovery_is_active_in_work_and_news(self):
        self.recover_coordinator('blocked')

    def test_verified_failed_coordinator_recovery_is_active_in_work_and_news(self):
        self.recover_coordinator('failed')

    def test_corrupt_coordinator_original_cannot_publish_recovery_or_active_status(self):
        stage, aid, _, _ = self.blocked_coordinator('blocked')
        revision = self.store.get('run')['revision']
        self.archive.path('TEST', 'run', 'coord-output.json').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.event(action='recover_output', stage=stage, activity_id=aid, lease_id=aid,
                       worker_stopped=True, reason='Must fail original verification')
        run = self.store.get('run')
        self.assertEqual(run['revision'], revision)
        self.assertEqual(run['activities'][aid]['status'], 'blocked')
        self.assertEqual(run['workflow']['coordinator']['active_task_count'], 0)
        self.assertEqual(run['stages'][stage]['status'], 'pending')


class ApprovalWaitRuntimeTests(unittest.TestCase):
    setUp = runtime_fixtures.StatusRuntimeTests.setUp
    event = runtime_fixtures.StatusRuntimeTests.event
    start = runtime_fixtures.StatusRuntimeTests.start
    complete = runtime_fixtures.StatusRuntimeTests.complete
    activity = runtime_fixtures.StatusRuntimeTests.activity

    def approval_wait(self):
        from review_runs import STAGES
        self.now = 1100
        for stage in STAGES:
            if stage == 'save':
                break
            self.start(stage)
            self.now = 1200
            self.complete(stage)
        self.assertEqual(self.run['presentation_status'], 'awaiting_approval')

    def rebuild(self, stage, **fields):
        self.approval_wait()
        self.now = 2000
        self.event('invalidate', stage=stage, reason='Synthetic changed candidate', **fields)
        self.now = 2050
        waiting = self.store.get('test')
        self.assertEqual(waiting['execution_elapsed_seconds'], 100)
        self.assertFalse(waiting['execution_clock_running'])
        target = 'evidence_assembler' if stage == 'all' else stage
        self.now = 2100
        self.start(target)
        self.now = 2150
        self.complete(target)
        self.now = 2200
        run = self.store.get('test')
        self.assertEqual(run['stages']['scenario_validation']['status'], 'pending')
        self.assertEqual(run['presentation_status'], 'running')
        self.assertTrue(run['execution_clock_running'])
        self.assertEqual(run['execution_elapsed_seconds'], 200)
        self.assertEqual(run['execution_excluded_seconds'], 900)
        with self.store.connect() as c, patch('time.time', return_value=self.now):
            news = linked_execution(c, 'TEST', 'test')
            self.assertEqual(news['execution_elapsed_seconds'], 200)
            self.assertTrue(news['execution_clock_running'])

    def test_invalidated_scenario_resumes_interstage_time_after_recorded_restart(self):
        self.rebuild('scenario_a')

    def test_global_invalidation_resumes_interstage_time_after_recorded_restart(self):
        self.rebuild('all', input_hashes={'method': 'e'*64})

    def test_save_only_invalidation_retains_valid_approval_wait(self):
        self.approval_wait()
        self.now = 2000
        self.event('invalidate', stage='save', reason='Synthetic save packaging change only')
        self.now = 2050
        run = self.store.get('test')
        self.assertEqual(run['presentation_status'], 'awaiting_approval')
        self.assertFalse(run['execution_clock_running'])
        self.assertEqual(run['execution_elapsed_seconds'], 100)

    def test_administrative_work_during_valid_approval_wait_stays_bounded(self):
        self.approval_wait()
        self.now = 1800
        self.activity('approval-audit', 'running')
        self.now = 1850
        self.activity('approval-audit', 'completed')
        self.now = 2000
        run = self.store.get('test')
        self.assertEqual(run['presentation_status'], 'awaiting_approval')
        self.assertFalse(run['execution_clock_running'])
        self.assertEqual(run['execution_elapsed_seconds'], 150)


if __name__ == '__main__':
    unittest.main()

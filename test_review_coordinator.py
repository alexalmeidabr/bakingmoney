"""Read-only coordinator graph projection with isolated journals and real events."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from review_runs import ReviewRunStore, STAGES, RunConflict

FILE = dict(path='report.md', sha256='c'*64, bytes=20)
FIXTURE = Path(__file__).parent / 'tests/fixtures/meta_review_revision87_coordinator.json'


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = 1000
        self.store = ReviewRunStore(Path(folder.name) / 'ops.db', clock=lambda: self.now)
        self.run = self.store.create('TEST', 1, {'method': 'a'*64}, run_id='test', save_required=False)

    def event(self, action, **fields):
        self.run = self.store.update(self.run['id'], dict(expected_revision=self.run['revision'], action=action, **fields))
        return self.run

    def task(self, name='prepare', status='running', **fields):
        body = dict(id=name, status=status, **fields)
        if name not in self.run.get('activities', {}):
            body.update(label='Prepare complete evidence inputs', task='Prepare inputs only', kind='coordinator',
                        agent_id='fixture-coordinator', input_hash='a'*64)
        return self.event('activity', activity=body)

    def summary(self):
        return self.store.get(self.run['id'])['workflow']['coordinator']

    def finish_stages(self, save=False):
        for stage in STAGES:
            if (not save and stage == 'save') or (save and stage == 'readback'):
                break
            self.event('start', stage=stage, agent_id='fixture-'+stage, input_hash='b'*64)
            extra = dict(saved_version_id=2, submission_hash='d'*64) if stage == 'save' else {}
            self.event('complete', stage=stage, lease_id=self.run['stages'][stage]['lease_id'], artifacts=[FILE], **extra)

    def test_completed_administrative_task_waits_and_does_not_finish_coordinator(self):
        self.task(status='completed', message='Administrative intake recorded', artifacts=[FILE])
        result = self.summary()
        self.assertEqual((result['status'], result['active_task_count']), ('waiting', 0))
        self.assertEqual(result['latest_activity']['label'], 'Prepare complete evidence inputs')
        self.assertEqual(result['latest_activity']['message'], 'Administrative intake recorded')
        self.assertEqual(self.run['execution_status'], 'prepared')
        node = next(n for n in self.run['workflow']['nodes'] if n['id'] == 'prepare')
        self.assertEqual((node['status'], node['artifacts']), ('completed', [FILE]))

    def test_active_task_and_stale_task_have_recorded_status_without_host_assertion(self):
        self.task(message='Preparing exact inputs')
        self.assertEqual(self.summary()['status'], 'active')
        self.now += 400
        result = self.summary()
        self.assertEqual(result['status'], 'active_progress_warning')
        self.assertIn('does not confirm an interruption', result['reason'])
        self.assertIn('not a live host check', result['reason'])
        self.task(status='completed', artifacts=[FILE])
        self.assertEqual(self.summary()['status'], 'waiting')

    def test_reserved_author_is_waiting_never_an_active_coordinator_or_author(self):
        self.event('reserve', event_id='reserve-fixture', stage='evidence_assembler', agent_id='fixture-host', input_hash='b'*64)
        result = self.summary()
        self.assertEqual(result['status'], 'waiting')
        self.assertIn('Evidence assembler', result['reason'])
        self.assertEqual(result['latest_activity']['label'], 'Evidence assembler: reserved')
        self.assertEqual(self.run['stages']['evidence_assembler']['status'], 'reserved')

    def test_analytical_lead_does_not_imply_operational_coordination(self):
        # Advance actual analytical gates. Completion of these stages isn't a
        # coordinator activity or a workflow closure for a save-required review.
        self.task(status='completed')
        for stage in list(STAGES)[:7]:
            self.event('start', stage=stage, agent_id='fixture-'+stage, input_hash='b'*64)
            self.event('complete', stage=stage, lease_id=self.run['stages'][stage]['lease_id'], artifacts=[FILE])
        self.event('start', stage='lead', agent_id='fixture-lead', input_hash='b'*64)
        self.assertEqual(self.summary()['status'], 'waiting')
        self.assertEqual(self.summary()['latest_activity']['action'], 'activity')

    def test_recorded_interruption_and_explicit_recovery_task_are_distinct(self):
        self.task(status='completed')
        self.event('start', stage='evidence_assembler', agent_id='fixture-host', input_hash='b'*64)
        self.event('block', stage='evidence_assembler', lease_id=self.run['stages']['evidence_assembler']['lease_id'],
                   failure_kind='infrastructure_interruption', message='Fixture executor unavailable')
        self.assertEqual(self.summary()['status'], 'interrupted')
        self.task(name='recover', status='running')
        self.assertEqual(self.summary()['status'], 'active')
        self.task(name='recover', status='completed')
        self.assertEqual(self.summary()['status'], 'interrupted')

    def test_completed_review_uses_closure_event_and_ignores_later_trace_for_status(self):
        self.task(status='completed')
        self.finish_stages()
        self.assertEqual(self.summary()['status'], 'completed')
        last = self.summary()['latest_activity']
        self.task(name='post-close-archive', status='running')
        self.assertEqual(self.summary()['status'], 'completed')
        self.assertEqual(self.summary()['latest_activity'], last)

    def test_cancellation_has_its_own_recorded_outcome(self):
        self.task()
        self.event('cancel', reason='Synthetic cancellation')
        self.assertEqual(self.summary()['status'], 'cancelled')

    def test_latest_coordination_survives_the_public_100_event_tail(self):
        self.task(status='completed', message='Original administrative completion')
        self.event('start', stage='evidence_assembler', agent_id='fixture-host', input_hash='b'*64)
        for i in range(105):
            self.event('progress', stage='evidence_assembler', lease_id=self.run['stages']['evidence_assembler']['lease_id'], message='Author progress '+str(i))
        self.assertEqual(len(self.run['events']), 100)
        self.assertEqual(self.summary()['status'], 'waiting')
        self.assertEqual(self.summary()['latest_activity']['revision'], 1)
        self.assertEqual(self.summary()['latest_activity']['message'], 'Original administrative completion')

    def test_retired_running_task_is_not_an_active_coordinator(self):
        self.task()
        self.now += 10
        self.event('invalidate', stage='all', input_hashes={'method': 'f'*64},
                   reason='Synthetic changed inputs', worker_stopped=True)
        result = self.summary()
        self.assertEqual((result['status'], result['active_task_count'], result['historical_task_count']), ('waiting', 0, 1))
        old = next(n for n in self.run['workflow']['nodes'] if n['id'] == 'prepare')
        self.assertEqual(old['recorded_status'], 'running')
        self.assertEqual(old['status'], 'superseded')

    def test_missing_or_inconsistent_history_never_infers_active_or_completed(self):
        self.task()
        self.now += 10
        self.task(status='completed')
        with self.store.connect() as c:
            c.execute('DELETE FROM work_review_events WHERE revision=1')
        self.assertEqual(self.summary()['status'], 'not_recorded')
        with self.store.connect() as c:
            data = json.loads(c.execute('SELECT data FROM work_review_events').fetchone()[0])
            data['at'] = self.now + 100
            data['revision'] = 1
            c.execute('UPDATE work_review_events SET data=?,revision=1', (json.dumps(data),))
            raw = json.loads(c.execute('SELECT data FROM work_review_runs').fetchone()[0])
            raw['revision'] = 1
            c.execute('UPDATE work_review_runs SET data=?', (json.dumps(raw),))
        self.assertEqual(self.summary()['status'], 'not_recorded')

    def test_imported_completed_review_without_events_is_explicitly_unknown(self):
        self.task(status='completed')
        with self.store.connect() as c:
            raw = json.loads(c.execute('SELECT data FROM work_review_runs').fetchone()[0])
            raw.update(status='completed', finished_at=self.now)
            c.execute('UPDATE work_review_runs SET data=?', (json.dumps(raw),))
            c.execute('DELETE FROM work_review_events')
        self.assertEqual(self.summary()['status'], 'not_recorded')

    def test_saved_historical_view_uses_its_own_captured_coordination(self):
        self.event('cancel', reason='Replace test setup with save-required fixture')
        self.run = self.store.create('TEST', 1, {'method': 'a'*64}, run_id='saved', save_required=True)
        self.task(status='completed')
        self.finish_stages(save=True)
        self.now += 50
        self.event('invalidate', stage='all', input_hashes={'method':'e'*64}, reason='New fixture review')
        self.task(name='new-coordination')
        historical = self.store.list('TEST', version_id=2, include_workflow=True)[0]
        self.assertTrue(historical['version_view']['historical'])
        self.assertEqual(historical['workflow']['coordinator']['status'], 'waiting')
        self.assertLess(historical['workflow']['coordinator']['as_of_revision'], self.run['revision'])
        self.assertEqual(self.summary()['status'], 'active')

    def test_meta_revision87_projection_is_read_only_and_preserves_analytical_gates(self):
        fixture = json.loads(FIXTURE.read_text(encoding='utf-8'))
        before = copy.deepcopy(fixture)
        raw = fixture['run']
        self.now = fixture['provenance']['observed_at']
        with self.store.connect() as c:
            c.execute('INSERT INTO work_review_runs VALUES(?,?,?,?,?)', (raw['id'], raw['symbol'], 0, raw['updated_at'], json.dumps(raw)))
            for event in fixture['events']:
                c.execute('INSERT INTO work_review_events VALUES(?,?,?,?,?)', (raw['id'], event['event_id'], 'fixture-only', event['revision'], json.dumps(event)))
        result = self.store.get(raw['id'])
        summary = result['workflow']['coordinator']
        self.assertEqual(summary['status'], 'waiting')
        self.assertEqual(summary['latest_activity']['revision'], 87)
        self.assertEqual(summary['latest_activity']['label'], 'Evidence verifier: output contract registered')
        self.assertIn('Evidence verifier', summary['reason'])
        self.assertEqual(result['stages']['evidence_verifier']['status'], 'reserved')
        admin = result['activities']['meta_replacement_prepared_20261227']
        self.assertEqual(admin['status'], 'completed')
        self.assertNotEqual(result['presentation_status'], 'completed')
        with self.store.connect() as c:
            from review_recovery import linked_execution
            with patch('time.time', return_value=self.now):
                self.assertEqual(linked_execution(c, 'META', raw['id'])['coordinator'], summary)
            stored = json.loads(c.execute('SELECT data FROM work_review_runs WHERE id=?', (raw['id'],)).fetchone()[0])
        self.assertEqual(stored, before['run'])
        self.assertEqual(json.loads(FIXTURE.read_text(encoding='utf-8')), before)
        with self.assertRaises(RunConflict):
            self.store.update(raw['id'], dict(expected_revision=87, action='start', stage='lead', agent_id='fixture-lead', input_hash='b'*64))


if __name__ == '__main__':
    unittest.main()

"""Execution clocks use synthetic journals and recorded starts, never live reviews."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from review_replacement import replace
from review_runs import ReviewRunStore, STAGES
from review_status import compact_status


class ExecutionStateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = 1000
        self.store = ReviewRunStore(Path(folder.name) / 'ops.db', clock=lambda: self.now)
        self.run = self.store.create('TEST', 1, {'method': 'a'*64}, run_id='review', save_required=False)

    def event(self, action, **fields):
        self.run = self.store.update(self.run['id'], dict(
            expected_revision=self.run['revision'], action=action, **fields))
        return self.run

    def raw(self, run_id='review'):
        with self.store.connect() as connection:
            return connection.execute('SELECT data FROM work_review_runs WHERE id=?', (run_id,)).fetchone()[0]

    def start(self):
        self.now = 1200
        return self.event('start', stage='evidence_assembler', agent_id='test-host', input_hash='b'*64)

    def test_idle_journal_is_prepared_without_changing_lifecycle_or_history(self):
        before = self.raw()
        self.now = 1600
        for result in [self.store.get('review'), self.store.list()[0],
                       self.store.list(status='active', summary=True)[0],
                       compact_status(self.store.get('review'))]:
            self.assertEqual(result.get('execution_status'), 'prepared')
            self.assertIsNone(result.get('execution_started_at'))
            self.assertEqual(result.get('execution_elapsed_seconds'), 0)
            self.assertEqual(result['status'], 'running')  # Existing lifecycle compatibility.
            self.assertEqual(result['elapsed_seconds'], 600)  # Original journal-age field.
        self.assertEqual(self.raw(), before)

    def test_completed_administrative_and_separate_challenge_intake_do_not_start_execution(self):
        self.now = 1100
        self.event('activity', activity=dict(id='intake', label='Separate DCF intake', kind='coordinator',
            agent_id='coordinator', input_hash='c'*64, status='completed',
            task='Preserve a separate challenge without launching it.'))
        before = self.raw()
        self.now = 1600
        result = self.store.get('review')
        self.assertEqual(result.get('execution_status'), 'prepared')
        self.assertEqual(result.get('execution_elapsed_seconds'), 0)
        self.assertEqual(result['activities'], self.run['activities'])
        self.assertEqual(self.raw(), before)

    def test_waiting_reservation_does_not_start_execution(self):
        self.now = 1200
        self.event('reserve', event_id='reservation', stage='evidence_assembler',
                   agent_id='waiting-host', input_hash='b'*64)
        self.now = 1500
        result = self.store.get('review')
        self.assertEqual(result.get('execution_status'), 'prepared')
        self.assertEqual(result.get('execution_elapsed_seconds'), 0)
        self.assertEqual(result['stages']['evidence_assembler']['execution_attempts'], 0)

    def test_execution_clock_excludes_idle_time_before_first_stage_start(self):
        self.start()
        self.now = 1230
        for result in [self.store.get('review'), self.store.list(summary=True)[0],
                       compact_status(self.store.get('review'))]:
            self.assertEqual(result.get('execution_status'), 'running')
            self.assertEqual(result.get('execution_started_at'), 1200)
            self.assertEqual(result.get('execution_elapsed_seconds'), 30)
            self.assertEqual(result['elapsed_seconds'], 230)

    def test_challenge_agent_activity_starts_execution_without_a_full_review_stage(self):
        self.now = 1200
        self.event('activity', activity=dict(id='impact', label='Independent impact reviewer',
            kind='agent', agent_id='challenge-host', input_hash='d'*64, status='running'))
        self.now = 1220
        result = self.store.get('review')
        self.assertEqual(result.get('execution_status'), 'running')
        self.assertEqual(result.get('execution_elapsed_seconds'), 20)
        self.assertEqual(result.get('execution_started_at'), 1200)

    def test_stage_bound_coordinator_work_starts_execution(self):
        self.now = 1200
        self.event('activity', activity=dict(id='prepare', label='Prepare full evidence inputs',
            kind='coordinator', stage='evidence_assembler', agent_id='coordinator',
            input_hash='d'*64, status='running'))
        self.now = 1220
        self.assertEqual(self.store.get('review').get('execution_elapsed_seconds'), 20)

    def test_explicit_running_coordinator_research_counts_and_retains_its_start(self):
        self.now = 1200
        self.event('activity', activity=dict(id='research', label='Current source research',
            kind='coordinator', agent_id='coordinator', input_hash='d'*64, status='running'))
        self.now = 1220
        self.assertEqual(self.store.get('review').get('execution_elapsed_seconds'), 20)
        self.now = 1250
        self.event('activity', activity=dict(id='research', status='completed'))
        self.assertEqual(self.run.get('execution_started_at'), 1200)
        self.assertEqual(self.run.get('execution_elapsed_seconds'), 50)

    def test_invalidation_preserves_first_recorded_start_and_old_attempts(self):
        self.start()
        self.now = 1250
        self.event('invalidate', stage='all', input_hashes={'method': 'c'*64},
                   worker_stopped=True, reason='Synthetic changed inputs')
        before = self.raw()
        self.now = 1300
        result = self.store.get('review')
        self.assertEqual(result.get('execution_started_at'), 1200)
        self.assertEqual(result.get('execution_elapsed_seconds'), 100)
        self.assertEqual(result['stage_history'], self.run['stage_history'])
        self.assertEqual(self.raw(), before)

    def test_closed_execution_clock_stops_before_late_archive_activity(self):
        self.start()
        self.now = 1250
        self.event('cancel', reason='Synthetic administrative closure')
        self.now = 2000
        self.event('activity', activity=dict(id='archive', label='Archive', kind='system', status='completed'))
        self.assertEqual(self.run.get('execution_elapsed_seconds'), 50)
        self.assertEqual(self.run.get('execution_status'), 'cancelled')
        self.assertEqual(self.run['elapsed_seconds'], 250)

    def test_completed_execution_uses_recorded_final_stage_end(self):
        self.now = 1200
        for stage in STAGES:
            if stage == 'save':
                break
            self.event('start', stage=stage, agent_id='synthetic-host', input_hash='b'*64)
            self.now = 1250
            self.event('complete', stage=stage, lease_id=self.run['stages'][stage]['lease_id'],
                       artifacts=[dict(path='synthetic.json', sha256='c'*64, bytes=2)])
        self.now = 2000
        result = self.store.get('review')
        self.assertEqual(result.get('execution_elapsed_seconds'), 50)
        self.assertEqual(result.get('execution_status'), 'completed')
        self.assertEqual(result.get('presentation_status'), 'awaiting_approval')

    def test_legacy_recorded_work_without_start_time_remains_unknown(self):
        raw = json.loads(self.raw())
        raw['stages']['evidence_assembler'].update(status='completed', attempt=1, finished_at=1200)
        with self.store.connect() as connection:
            connection.execute('UPDATE work_review_runs SET data=?', (json.dumps(raw),))
        before = self.raw()
        self.now = 1500
        result = self.store.get('review')
        self.assertEqual(result.get('execution_status'), 'running')
        self.assertIsNone(result.get('execution_started_at'))
        self.assertIsNone(result.get('execution_elapsed_seconds'))
        self.assertEqual(self.raw(), before)

    def test_abandoned_parent_and_separate_intake_remain_immutable_while_replacement_waits(self):
        self.event('activity', activity=dict(id='separate_dcf', label='Separate DCF intake', kind='coordinator',
            agent_id='coordinator', input_hash='c'*64, status='completed', task='Preserve only'))
        intake = copy.deepcopy(self.run['activities']['separate_dcf'])
        self.start()
        self.now = 1250
        result = replace(self.store, 'review', dict(event_id='replace', expected_revision=self.run['revision'],
            reason='Explicit synthetic replacement', acknowledge_unverified_workers=True,
            replacement=dict(run_id='replacement', symbol='TEST', base_version_id=1,
                input_hashes={'method': 'a'*64}, review_kind='full', save_required=False)))
        parent_before = self.raw()
        self.now = 2000
        parent, replacement = self.store.get('review'), self.store.get('replacement')
        self.assertEqual(parent.get('execution_status'), 'cancelled')
        self.assertEqual(parent.get('presentation_status'), 'abandoned')
        self.assertEqual(parent.get('execution_elapsed_seconds'), 50)
        self.assertEqual(parent['activities']['separate_dcf'], intake)
        self.assertEqual(parent['events'], result['abandoned']['events'])
        self.assertEqual(self.raw(), parent_before)
        self.assertEqual(replacement.get('execution_status'), 'prepared')
        self.assertEqual(replacement.get('execution_elapsed_seconds'), 0)
        self.assertEqual(replacement['parent_run_id'], 'review')
        self.assertFalse(replacement.get('activities'))

    def test_missing_closed_end_is_unknown_and_late_activity_does_not_fill_it(self):
        self.start()
        self.now = 1250
        self.event('cancel', reason='Synthetic closure')
        raw = json.loads(self.raw())
        raw.pop('finished_at')
        with self.store.connect() as connection:
            connection.execute('UPDATE work_review_runs SET data=?', (json.dumps(raw),))
        self.now = 2000
        self.assertIsNone(self.store.get('review').get('execution_elapsed_seconds'))

    def test_restore_hold_is_not_hidden_by_prepared_status(self):
        raw = json.loads(self.raw())
        raw['restore_reconciliation_required'] = True
        with self.store.connect() as connection:
            connection.execute('UPDATE work_review_runs SET data=?', (json.dumps(raw),))
        result = self.store.get('review')
        self.assertEqual(result.get('execution_status'), 'blocked')
        self.assertTrue(result['restore_reconciliation_required'])

    def test_inconsistent_start_never_uses_creation_time_as_fallback(self):
        self.start()
        raw = json.loads(self.raw())
        raw['stages']['evidence_assembler']['started_at'] = 999
        with self.store.connect() as connection:
            connection.execute('UPDATE work_review_runs SET data=?', (json.dumps(raw),))
        result = self.store.get('review')
        self.assertIsNone(result.get('execution_started_at'))
        self.assertIsNone(result.get('execution_elapsed_seconds'))

    def test_explicit_never_activation_disposition_keeps_original_start_out_of_clock(self):
        self.start()
        raw = json.loads(self.raw())
        state = copy.deepcopy(raw['stages']['evidence_assembler'])
        raw['stage_history'] = [dict(stage='evidence_assembler', state=state, retired_at=1250)]
        raw['stages']['evidence_assembler'] = dict(status='pending', attempt=1, execution_attempts=0)
        # Synthetic stored disposition: the real HTTP path requires archived
        # host proof and independent local approval; this test grants neither.
        raw['reservation_reconciliations'] = [dict(action='reconcile_reservation',
            binding=dict(stage='evidence_assembler', lease_id=state['lease_id']))]
        with self.store.connect() as connection:
            connection.execute('UPDATE work_review_runs SET data=?', (json.dumps(raw),))
        before = self.raw()
        self.now = 1500
        result = self.store.get('review')
        self.assertEqual(result.get('execution_status'), 'prepared')
        self.assertEqual(result.get('execution_elapsed_seconds'), 0)
        self.assertEqual(result['stage_history'][0]['state']['started_at'], 1200)
        self.assertEqual(self.raw(), before)

    def test_pending_agent_cancelled_without_running_stays_prepared(self):
        self.event('activity', activity=dict(id='waiting', label='Waiting author', kind='agent',
            agent_id='waiting-host', input_hash='b'*64, status='pending'))
        self.now = 1200
        self.event('activity', activity=dict(id='waiting', status='cancelled'))
        before = self.raw()
        self.now = 1500
        for result in [self.store.get('review'), self.store.list(summary=True)[0],
                       compact_status(self.store.get('review'))]:
            self.assertEqual(result['execution_status'], 'prepared')
            self.assertIsNone(result['execution_started_at'])
            self.assertEqual(result['execution_elapsed_seconds'], 0)
        self.assertEqual(self.raw(), before)
        # Preserve the producer's legacy timestamp; it is not start evidence.
        self.assertEqual(self.run['activities']['waiting']['started_at'], 1200)

    def test_completed_only_agent_does_not_invent_an_execution_start(self):
        self.now = 1200
        self.event('activity', activity=dict(id='legacy', label='Completed reviewer', kind='agent',
            agent_id='legacy-host', input_hash='b'*64, status='completed'))
        before = self.raw()
        self.now = 1500
        result = self.store.get('review')
        self.assertEqual(result['execution_status'], 'running')
        self.assertIsNone(result['execution_started_at'])
        self.assertIsNone(result['execution_elapsed_seconds'])
        self.assertEqual(self.raw(), before)

    def test_completed_only_challenge_timings_remain_unknown_after_closure(self):
        self.event('cancel', reason='Use distinct synthetic challenge')
        from recovery_test_support import existing_challenge
        self.run = existing_challenge(self.store, 'TEST', 1, {'method': 'a'*64}, run_id='challenge',
                                     review_kind='challenge', save_required=False)
        refs = [dict(path='review.json', sha256='c'*64, bytes=2)]
        for i in range(3):
            self.now = 1200 + i*100
            self.event('activity', activity=dict(id='reviewer'+str(i), label='Reviewer', kind='agent',
                agent_id='host'+str(i), input_hash='b'*64, status='completed', artifacts=refs))
        self.now = 1500
        self.event('challenge_decision', decision='no_change', reason='Synthetic no-change disposition',
                   reviewers=['reviewer0','reviewer1','reviewer2'], artifacts=refs)
        before = self.raw('challenge')
        self.assertIsNone(self.run['execution_started_at'])
        self.assertIsNone(self.run['execution_elapsed_seconds'])
        self.assertEqual(self.run['status'], 'completed')
        self.assertEqual(self.raw('challenge'), before)

    def test_stage_start_after_cancel_timestamp_reports_unknown_not_zero(self):
        self.start()
        self.now = 1100
        self.event('cancel', reason='Synthetic wall-clock rollback')
        before = self.raw()
        self.now = 1500
        for result in [self.store.get('review'), self.store.list(summary=True)[0],
                       compact_status(self.store.get('review'))]:
            self.assertEqual(result['execution_status'], 'cancelled')
            self.assertEqual(result['execution_started_at'], 1200)
            self.assertIsNone(result['execution_elapsed_seconds'])
        self.assertEqual(self.raw(), before)

    def test_original_agent_start_after_cancel_timestamp_uses_event_order(self):
        self.now = 1200
        self.event('activity', activity=dict(id='original', label='Original author', kind='agent',
            agent_id='host', input_hash='b'*64, status='running'))
        self.now = 1100
        self.event('cancel', reason='Synthetic wall-clock rollback')
        self.now = 1500
        result = self.store.get('review')
        self.assertEqual(result['execution_started_at'], 1200)
        self.assertIsNone(result['execution_elapsed_seconds'])

    def test_late_agent_cannot_start_closed_clock_even_with_backward_timestamp(self):
        self.now = 1250
        self.event('cancel', reason='Close an unstarted synthetic journal')
        self.now = 1100
        self.event('activity', activity=dict(id='late', label='Post-close archive checker', kind='agent',
            agent_id='archive-host', input_hash='b'*64, status='running'))
        self.now = 2000
        result = self.store.get('review')
        self.assertEqual(result['execution_status'], 'cancelled')
        self.assertIsNone(result['execution_started_at'])
        self.assertEqual(result['execution_elapsed_seconds'], 0)

    def test_pending_activity_started_after_closure_does_not_count_as_original_work(self):
        self.event('activity', activity=dict(id='pending', label='Pending checker', kind='agent',
            agent_id='checker', input_hash='b'*64, status='pending'))
        self.now = 1250
        self.event('cancel', reason='Synthetic closure before checking')
        self.now = 1300
        self.event('activity', activity=dict(id='pending', status='running'))
        self.assertIsNone(self.run['execution_started_at'])
        self.assertEqual(self.run['execution_elapsed_seconds'], 0)

    def test_first_explicit_running_update_replaces_an_earlier_synthetic_block_timestamp(self):
        self.now = 1100
        self.event('activity', activity=dict(id='research', label='Research', kind='coordinator',
            agent_id='coordinator', input_hash='b'*64, status='blocked'))
        self.now = 1200
        self.event('activity', activity=dict(id='research', status='running'))
        self.now = 1230
        result = self.store.get('review')
        self.assertEqual(result['activities']['research']['started_at'], 1100)
        self.assertEqual(result['execution_started_at'], 1200)
        self.assertEqual(result['execution_elapsed_seconds'], 30)

    def test_running_progress_with_a_backward_clock_does_not_replace_original_start(self):
        self.now = 1200
        self.event('activity', activity=dict(id='author', label='Author', kind='agent',
            agent_id='host', input_hash='b'*64, status='running'))
        self.now = 1100
        self.event('activity', activity=dict(id='author', message='Progress after wall-clock adjustment'))
        self.now = 1150
        self.event('cancel', reason='Synthetic closure after rollback')
        self.assertEqual(self.run['execution_started_at'], 1200)
        self.assertIsNone(self.run['execution_elapsed_seconds'])

    def test_partial_legacy_activity_history_remains_readable_with_unknown_runtime(self):
        self.event('activity', event_id='legacy-origin', activity=dict(id='legacy', label='Legacy author',
            kind='agent', agent_id='host', input_hash='b'*64, status='running'))
        self.now = 1100
        self.event('activity', activity=dict(id='legacy', message='Recorded partial update'))
        self.now = 1200
        self.event('cancel', reason='Synthetic historical closure')
        # Model an older imported journal with a missing activity-origin event.
        with self.store.connect() as connection:
            connection.execute('DELETE FROM work_review_events WHERE event_id=?', ('legacy-origin',))
        before = self.raw()
        result = self.store.get('review')
        self.assertEqual(result['execution_status'], 'cancelled')
        self.assertIsNone(result['execution_started_at'])
        self.assertIsNone(result['execution_elapsed_seconds'])
        self.assertEqual(self.raw(), before)


if __name__ == '__main__':
    unittest.main()

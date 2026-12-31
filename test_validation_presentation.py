"""Synthetic, isolated journals for the nested scenario validation projection."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from review_presentation import presentation
from review_recovery import linked_execution
from review_runs import ReviewRunStore, STAGES
from review_status import compact_status


STAGE = 'scenario_validation'
PARENT = 'stage:scenario_validation:lease'


class ValidationPresentationTests(unittest.TestCase):
    def setUp(self):
        self.parent = dict(status='running', lease_id='lease', started_at=100,
                           progress_at=100, heartbeat_at=100)
        self.child = dict(id='payload', kind='coordinator', status='running', stage=STAGE,
                          phase='payload_preparation', started_at=120, progress_at=390)
        self.run = dict(status='running', stages={STAGE: self.parent},
                        activities={'payload': self.child})

    def test_child_signals_are_independent_at_the_warning_boundary(self):
        self.parent['heartbeat_at'] = 399
        self.child['progress_at'] = 220
        fresh = presentation(self.run, 399, STAGES)
        self.assertEqual(fresh['presentation_status'], 'running')
        self.assertEqual(fresh['active_work_count'], 1)
        self.assertTrue(fresh['validation_context']['parent_progress_warning'])
        self.assertFalse(fresh['validation_context']['parent_heartbeat_only'])
        stale = presentation(self.run, 400, STAGES)
        self.assertEqual(stale['presentation_status'], 'running_progress_warning')
        self.assertEqual(stale['progress_warning_nodes'], ['payload'])
        self.parent.update(progress_at=400, heartbeat_at=400)
        stale = presentation(self.run, 400, STAGES)
        self.assertEqual(stale['progress_warning_nodes'], ['payload'])
        self.assertFalse(stale['validation_context']['parent_progress_warning'])

    def test_concurrent_phases_unrelated_work_and_holds_remain_visible(self):
        self.run['activities'].update(
            check=dict(self.child, id='check', phase='final_dry_run', progress_at=150),
            other=dict(id='other', status='running', progress_at=120),
            failed=dict(self.child, id='failed', status='failed', message='Fixture finding'))
        result = presentation(self.run, 400, STAGES)
        self.assertEqual(result['active_work_count'], 3)
        self.assertEqual(result['progress_warning_nodes'], ['check', 'other'])
        self.assertEqual(result['validation_context']['active_phases'], [
            dict(id='payload', phase='payload_preparation'), dict(id='check', phase='final_dry_run')])
        self.assertEqual([b['reason'] for b in result['unresolved_blockers']], ['Fixture finding'])
        self.run['activities']['check']['progress_at'] = 400
        self.run['activities']['other']['progress_at'] = 400
        self.assertEqual(presentation(self.run, 400, STAGES)['presentation_status'], 'running_resolving_blockers')
        self.run['infrastructure_recovery'] = dict(state='scheduled')
        self.assertEqual(presentation(self.run, 400, STAGES)['presentation_status'], 'paused_infrastructure')

    def test_heartbeat_only_warning_is_distinct_from_stale_progress(self):
        self.parent['progress_at'] = 385
        result = presentation(self.run, 400, STAGES)
        self.assertTrue(result['validation_context']['parent_heartbeat_only'])
        self.assertTrue(result['validation_context']['parent_progress_warning'])
        self.assertEqual(result['progress_warning_nodes'], [])

    def test_validation_preserves_a_pending_host_acknowledgement_without_a_typed_blocker(self):
        self.run.update(supervisor_version='work_supervisor_v1',
                        recovery_dispatches={'dispatch': dict(state='committed', binding=dict(stage=STAGE))})
        result = presentation(self.run, 400, STAGES)
        self.assertEqual(result['unresolved_blockers'], [])
        self.assertEqual(result['validation_context']['supervisor_hold'],
                         'Reconcile committed host dispatch before retiring its binding')
        self.run['recovery_dispatches']['dispatch']['state'] = 'accepted'
        self.assertNotIn('supervisor_hold', presentation(self.run, 400, STAGES)['validation_context'])

    def test_cancelled_and_replaced_reviews_preserve_last_count_and_exclude_late_phases(self):
        self.run.update(status='cancelled', finished_at=400)
        first = dict(action='activity', activity_id='payload', activity_status='running', at=120)
        for action in ('cancel', 'abandon_and_replace'):
            run = copy.deepcopy(self.run)
            if action == 'abandon_and_replace':
                run['abandonment'] = dict(worker_termination='unverified')
            events = [dict(action='start', stage=STAGE, at=100), first, dict(action=action, at=400)]
            with self.subTest(action=action):
                result = presentation(run, 400, STAGES, events)
                self.assertEqual(result['active_work_count'], 1)
                self.assertNotIn('validation_context', result)
                self.assertEqual(result['presentation_status'], 'abandoned' if action != 'cancel' else 'cancelled')
                self.assertEqual(run['activities']['payload']['status'], 'running')
                run['activities']['late'] = dict(self.child, id='late', started_at=400, progress_at=400)
                events.append(dict(first, activity_id='late', at=400))
                self.assertEqual(presentation(run, 400, STAGES, events)['validation_phase_ids'], ['payload'])

    def test_equal_timestamps_do_not_bind_a_phase_started_before_the_lease(self):
        self.child['started_at'] = 100
        phase = dict(action='activity', activity_id='payload', activity_status='running', at=100)
        start = dict(action='start', stage=STAGE, at=100)
        early = presentation(self.run, 400, STAGES, [phase, start])
        self.assertNotIn('validation_context', early)
        self.assertEqual(early['validation_phase_ids'], [])
        self.assertEqual(early['progress_warning_nodes'], [PARENT])
        current = presentation(self.run, 400, STAGES, [start, phase])
        self.assertEqual(current['validation_phase_ids'], ['payload'])
        self.assertEqual(current['active_work_count'], 1)
        self.assertEqual(current['progress_warning_nodes'], [])
        for incomplete in ([], [start], [phase], [start, dict(phase, at=102)]):
            with self.subTest(events=incomplete):
                result = presentation(self.run, 400, STAGES, incomplete)
                self.assertEqual(result['validation_phase_ids'], [])
                self.assertNotIn('validation_context', result)
                self.assertEqual(result['progress_warning_nodes'], [PARENT])

    def test_closed_stage_keeps_only_its_own_recorded_phases(self):
        self.parent.update(status='blocked', finished_at=420)
        self.child.update(status='completed', finished_at=410)
        self.run['activities'].update(
            late=dict(self.child, id='late', finished_at=430),
            unfinished=dict(self.child, id='unfinished', status='running', finished_at=None),
            retired=dict(self.child, id='retired', historical=True))
        events = [dict(action='start', stage=STAGE, at=100),
                  dict(action='activity', activity_id='payload', activity_status='running', at=120),
                  dict(action='activity', activity_id='payload', activity_status='completed', at=410),
                  dict(action='block', stage=STAGE, lease_id='lease', at=420)]
        result = presentation(self.run, 450, STAGES, events)
        self.assertEqual(result['validation_phase_ids'], ['payload'])
        self.assertNotIn('validation_context', result)
        self.assertEqual([b['stage'] for b in result['unresolved_blockers']], [STAGE])

    def test_closed_stage_requires_both_phase_boundaries_before_exact_closure(self):
        self.child.update(started_at=420, finished_at=420, status='completed')
        start = dict(action='start', stage=STAGE, at=100)
        first = dict(action='activity', activity_id='payload', activity_status='running', at=420)
        last = dict(first, activity_status='completed')
        for action, status in (('complete', 'completed'), ('block', 'blocked'),
                               ('classify_blocker', 'blocked'), ('fail', 'failed')):
            self.parent.update(status=status, finished_at=420)
            end = dict(action=action, stage=STAGE, lease_id='lease', at=420)
            with self.subTest(action=action):
                result = presentation(self.run, 450, STAGES, [start, first, last, end])
                self.assertEqual(result['validation_phase_ids'], ['payload'])
                self.assertNotIn('validation_context', result)
            for tail in ([end, first, last], [first, end, last], [first, last],
                         [first, last, dict(end, lease_id='other')], [first, last, end, end],
                         [first, end], [first, last, last, end], [first, dict(last, at=421), end]):
                with self.subTest(action=action, tail=tail):
                    result = presentation(self.run, 450, STAGES, [start, *tail])
                    self.assertEqual(result['validation_phase_ids'], [])

    def test_waiting_phase_cannot_stand_in_for_running_validation(self):
        self.run['supervisor_version'] = 'work_supervisor_v1'
        self.child.update(reservation=dict(activation=dict(id='sub-' + 'a' * 64)),
                          checkpoint={'bytes': 5}, output_bundle={'files': []})
        result = presentation(self.run, 400, STAGES)
        self.assertNotIn('validation_context', result)
        self.assertEqual(result['active_work_count'], 1)
        self.assertEqual(result['progress_warning_nodes'], [PARENT])

    def test_unbound_or_closed_phase_does_not_hide_stalled_parent(self):
        for change in (dict(stage='lead'), dict(phase=None), dict(phase='unknown'),
                       dict(historical=True), dict(started_at=None), dict(started_at=99), dict(finished_at=398),
                       dict(started_at=450), dict(phase='economic_challenge', kind='system'),
                       dict(status='completed'), dict(status='failed'), dict(status='blocked'),
                       dict(status='pending'), dict(status='cancelled')):
            with self.subTest(change=change):
                run = copy.deepcopy(self.run)
                run['activities']['payload'].update(change)
                result = presentation(run, 400, STAGES)
                self.assertNotIn('validation_context', result)
                self.assertEqual(result['progress_warning_nodes'], [PARENT])
                self.assertEqual(result['presentation_status'], 'running_progress_warning')
        self.parent['historical'] = True
        self.assertNotIn('validation_context', presentation(self.run, 400, STAGES))
        self.parent.pop('historical')
        self.parent.pop('lease_id')
        result = presentation(self.run, 400, STAGES)
        self.assertNotIn('validation_context', result)
        self.assertEqual(result['active_work_count'], 2)

    def test_snapshot_compact_list_and_news_agree_without_changing_raw_journal(self):
        with tempfile.TemporaryDirectory() as folder:
            now = 100
            store = ReviewRunStore(Path(folder) / 'ops.db', clock=lambda: now)
            run = store.create('TEST', 1, {'method': 'a' * 64}, run_id='nested', save_required=False)

            def event(action, **fields):
                nonlocal run
                run = store.update('nested', dict(expected_revision=run['revision'], action=action, **fields))

            for name in STAGES:
                event('start', stage=name, agent_id='fixture-' + name, input_hash='b' * 64)
                lease = run['stages'][name]['lease_id']
                if name == STAGE:
                    break
                event('complete', stage=name, lease_id=lease,
                      artifacts=[dict(path='fixture.json', sha256='c' * 64, bytes=2)])
            now = 395
            event('activity', activity=dict(id='review', stage=STAGE, phase='economic_challenge',
                  label='Synthetic reviewer', kind='agent', agent_id='reviewer', input_hash='d' * 64,
                  status='running'))
            now = 400
            with store.connect() as conn, patch('time.time', return_value=now):
                sql = 'SELECT data FROM work_review_runs'
                before = conn.execute(sql).fetchone()[0]
                result = store.get('nested')
                news = linked_execution(conn, 'TEST', 'nested')
                for view in (result, compact_status(result), store.list(summary=True)[0], news):
                    self.assertEqual(view['presentation_status'], 'running')
                    self.assertEqual(view['active_work_count'], 1)
                    self.assertEqual(view['progress_warning_nodes'], [])
                    self.assertEqual(view['execution_elapsed_seconds'], 300)
                    self.assertEqual(view['validation_context'], dict(parent_id='stage:' + STAGE + ':' + lease,
                        parent_progress_warning=True, parent_heartbeat_only=False,
                        active_phases=[dict(id='review', phase='economic_challenge')]))
                self.assertEqual(conn.execute(sql).fetchone()[0], before)
            self.assertEqual(result['status'], 'blocked')
            self.assertEqual(result['validation_phase_ids'], ['review'])
            self.assertEqual(result['stages'][STAGE]['status'], 'running')
            self.assertEqual(result['stages'][STAGE]['health'], 'blocked')
            self.assertEqual(result['stages'][STAGE]['heartbeat_at'], 100)
            self.assertEqual(result['stages'][STAGE]['progress_at'], 100)
            self.assertEqual(result['stages']['save']['status'], 'pending')
            self.assertEqual(result['stages']['readback']['status'], 'pending')
            event('activity', activity=dict(id='review', status='completed'))
            self.assertEqual(run['validation_phase_ids'], ['review'])
            self.assertNotIn('validation_context', run)
            self.assertEqual(run['progress_warning_nodes'], ['stage:' + STAGE + ':' + lease])
            self.assertEqual(run['active_work_count'], 1)
            event('complete', stage=STAGE, lease_id=lease,
                  artifacts=[dict(path='preview.json', sha256='d' * 64, bytes=2)])
            # Supplemental trace events may share the same timestamp as closure.
            event('activity', activity=dict(id='late', stage=STAGE, phase='final_dry_run',
                  label='Late trace', kind='system', status='running'))
            event('activity', activity=dict(id='late', status='completed'))
            self.assertEqual(run['validation_phase_ids'], ['review'])
            self.assertIn('late', run['activities'])
            self.assertEqual(run['execution_elapsed_seconds'], 300)

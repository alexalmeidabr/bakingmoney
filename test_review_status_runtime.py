"""Isolated status/runtime regressions; no live journals, models or hosts."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from review_runs import ReviewRunStore, STAGES, RunConflict
from review_recovery import linked_execution
from review_status import compact_status


FIXTURE = Path(__file__).parent / 'tests/fixtures/meta_review_revision75_presentation.json'


class StatusRuntimeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = 1000
        self.store = ReviewRunStore(Path(folder.name) / 'ops.db', clock=lambda: self.now)
        self.run = self.store.create('TEST', 1, {'method': 'a'*64}, run_id='test', save_required=True)

    def event(self, action, **fields):
        self.run = self.store.update(self.run['id'], dict(expected_revision=self.run['revision'], action=action, **fields))
        return self.run

    def start(self, stage='evidence_assembler'):
        return self.event('start', stage=stage, agent_id='fixture-host-' + stage, input_hash='b'*64)

    def block(self, stage='evidence_assembler', action='block', kind='infrastructure_interruption'):
        return self.event(action, stage=stage, lease_id=self.run['stages'][stage]['lease_id'],
                          failure_kind=kind, message='Recorded fixture interruption')

    def complete(self, stage):
        extra = dict(saved_version_id=2, submission_hash='d'*64) if stage == 'save' else {}
        return self.event('complete', stage=stage, lease_id=self.run['stages'][stage]['lease_id'],
                          artifacts=[dict(path='fixture.json', sha256='c'*64, bytes=2)], **extra)

    def activity(self, name, status):
        fields = dict(id=name, status=status)
        if name not in self.run.get('activities', {}):
            fields.update(label=name, kind='coordinator', agent_id='fixture-coordinator', input_hash='a'*64)
        return self.event('activity', activity=fields)

    def test_prepared_has_zero_execution_and_separate_total_elapsed(self):
        self.now = 2000
        result = self.store.get('test')
        self.assertEqual(result['presentation_status'], 'prepared')
        self.assertEqual(result['execution_elapsed_seconds'], 0)
        self.assertEqual(result['total_elapsed_seconds'], 1000)

    def test_stale_running_and_live_heartbeat_are_warnings_not_outages_or_pauses(self):
        self.now = 1200; self.start()
        self.now = 1590
        self.event('heartbeat', stage='evidence_assembler', lease_id=self.run['stages']['evidence_assembler']['lease_id'])
        self.now = 1600
        result = self.store.get('test')
        self.assertEqual(result['status'], 'blocked')  # Legacy gate/API retained.
        self.assertEqual(result['presentation_status'], 'running_progress_warning')
        self.assertEqual(result['unresolved_blockers'], [])
        self.assertEqual(result['execution_elapsed_seconds'], 400)
        self.assertTrue(result['execution_clock_running'])
        node = next(n for n in result['workflow']['nodes'] if n['stage'] == 'evidence_assembler')
        self.assertEqual(node['presentation_status'], 'running_progress_warning')
        self.event('progress', stage='evidence_assembler', lease_id=self.run['stages']['evidence_assembler']['lease_id'], message='Fresh actual milestone')
        self.assertEqual(self.run['presentation_status'], 'running')

    def test_parallel_work_prevents_global_pause_and_recovery_retains_accumulated_time(self):
        self.now = 1200; self.start(); self.start('omission_auditor')
        self.now = 1250; self.block()
        self.assertEqual(self.run['presentation_status'], 'running_resolving_blockers')
        self.now = 1300; self.block('omission_auditor')
        self.now = 2000
        result = self.store.get('test')
        self.assertEqual(result['presentation_status'], 'blocked')
        self.assertEqual(result['execution_elapsed_seconds'], 100)
        self.assertEqual(result['total_elapsed_seconds'], 1000)
        self.assertEqual(result['execution_time_quality'], 'estimated')
        # A real, explicitly timed recovery activity counts while authors remain
        # blocked. This does not bypass their retry/output/analytical gates.
        self.activity('recover-originals', 'running')
        self.now = 2050; self.activity('recover-originals', 'completed')
        self.now = 2100
        self.event('retry', stage='evidence_assembler', worker_stopped=True, reason='Synthetic confirmed stop')
        self.start()
        self.now = 2130
        result = self.store.get('test')
        self.assertEqual(result['id'], 'test')
        self.assertEqual(result['execution_elapsed_seconds'], 180)
        self.assertEqual(result['execution_started_at'], 1200)
        self.assertEqual(len(result['stage_history']), 1)

    def test_repeated_interruptions_use_full_history_not_last_100_events(self):
        self.now = 1200; self.activity('recovery-worker', 'running')
        for offset in range(3):
            self.now = 1300 + offset * 1000; self.activity('recovery-worker', 'blocked')
            self.now = 2100 + offset * 1000; self.activity('recovery-worker', 'running')
        for i in range(110):
            self.event('activity', activity=dict(id='recovery-worker', message='Fixture progress ' + str(i)))
        self.now = 4200
        result = self.store.get('test')
        self.assertEqual(len(result['events']), 100)
        self.assertEqual(result['execution_elapsed_seconds'], 600)
        self.assertEqual(result['execution_excluded_seconds'], 2400)
        self.assertEqual(result['total_elapsed_seconds'], 3200)

    def test_approval_wait_excluded_then_save_and_readback_resume_same_clock(self):
        self.now = 1200
        for stage in STAGES:
            if stage == 'save': break
            self.start(stage)
            self.now = 1300; self.complete(stage)
        self.now = 2000
        result = self.store.get('test')
        self.assertEqual(result['presentation_status'], 'awaiting_approval')
        self.assertEqual(result['execution_elapsed_seconds'], 100)
        self.assertEqual(result['total_elapsed_seconds'], 1000)
        self.now = 2100; self.start('save')
        self.now = 2120; self.complete('save')
        self.now = 2130; self.start('readback')
        self.now = 2150; self.complete('readback')
        self.now = 9000
        result = self.store.get('test')
        self.assertEqual(result['presentation_status'], 'completed')
        self.assertEqual(result['execution_elapsed_seconds'], 150)
        self.assertEqual(result['total_elapsed_seconds'], 1150)
        self.assertFalse(result['execution_clock_running'])

    def test_failure_freezes_both_displayed_timers_until_explicit_retry(self):
        self.now = 1200; self.start()
        self.now = 1300; self.block(action='fail')
        self.now = 1600
        result = self.store.get('test')
        self.assertEqual(result['presentation_status'], 'failed')
        self.assertEqual(result['execution_elapsed_seconds'], 100)
        self.assertEqual(result['total_elapsed_seconds'], 300)
        self.event('retry', stage='evidence_assembler', worker_stopped=True, reason='Fixture retry')
        self.now = 1700; self.start()
        self.now = 1750
        result = self.store.get('test')
        self.assertEqual(result['execution_elapsed_seconds'], 150)
        self.assertEqual(result['total_elapsed_seconds'], 750)

    def test_cancelled_clock_ignores_later_archival_events(self):
        self.now = 1200; self.start()
        self.now = 1250; self.event('cancel', reason='Synthetic closure')
        self.now = 2000; self.activity('late-archive', 'running')
        self.assertEqual(self.run['presentation_status'], 'cancelled')
        self.assertEqual(self.run['execution_elapsed_seconds'], 50)
        self.assertEqual(self.run['total_elapsed_seconds'], 250)
        node = next(n for n in self.run['workflow']['nodes'] if n.get('stage') == 'evidence_assembler')
        self.assertEqual(node['elapsed_seconds'], 50)

    def test_missing_pause_history_is_unavailable_not_invented(self):
        self.now = 1200; self.start()
        self.now = 1300; self.block()
        with self.store.connect() as c:
            c.execute('DELETE FROM work_review_events WHERE run_id=? AND revision=1', ('test',))
        self.now = 2000
        result = self.store.get('test')
        self.assertIsNone(result['execution_elapsed_seconds'])
        self.assertEqual(result['execution_time_quality'], 'unavailable')

    def test_missing_latest_lifecycle_event_is_not_mistaken_for_a_complete_history(self):
        self.now = 1200; self.start()
        self.now = 1300; self.block()
        with self.store.connect() as c:
            c.execute('DELETE FROM work_review_events WHERE run_id=? AND revision=2', ('test',))
        self.assertIsNone(self.store.get('test')['execution_elapsed_seconds'])

    def test_failed_legacy_run_freezes_total_even_when_execution_origin_is_missing(self):
        self.now = 1200; self.start()
        self.now = 1300; self.block(action='fail')
        with self.store.connect() as c:
            raw = json.loads(c.execute('SELECT data FROM work_review_runs WHERE id=?', ('test',)).fetchone()[0])
            raw['stages']['evidence_assembler'].pop('started_at')
            c.execute('UPDATE work_review_runs SET data=? WHERE id=?', (json.dumps(raw), 'test'))
        self.now = 3000
        result = self.store.get('test')
        self.assertIsNone(result['execution_elapsed_seconds'])
        self.assertEqual(result['total_elapsed_seconds'], 300)

    def install_meta(self):
        fixture = json.loads(FIXTURE.read_text(encoding='utf-8'))
        self.now = fixture['provenance']['observed_at']
        raw = fixture['run']
        with self.store.connect() as c:
            c.execute('INSERT INTO work_review_runs VALUES(?,?,?,?,?)',
                      (raw['id'], raw['symbol'], 0, raw['updated_at'], json.dumps(raw)))
            for event in fixture['events']:
                c.execute('INSERT INTO work_review_events VALUES(?,?,?,?,?)',
                          (raw['id'], event['event_id'], 'fixture-only', event['revision'], json.dumps(event)))
        return fixture

    def test_actual_meta_revision75_running_with_factual_blockers_and_pause_excluded(self):
        fixture = self.install_meta()
        before = copy.deepcopy(fixture)
        id = fixture['run']['id']
        result = self.store.get(id)
        self.assertEqual(result['revision'], 75)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['presentation_status'], 'running_resolving_blockers')
        self.assertEqual(result['active_work_count'], 2)
        self.assertEqual([b['category'] for b in result['unresolved_blockers']], ['evidence_amendment']*2)
        self.assertTrue(all('lead' in b['affected_stages'] for b in result['unresolved_blockers']))
        times = {e['revision']: e['at'] for e in fixture['events']}
        expected = times[75] - times[3] - (times[44]-times[40]) - (times[62]-times[61])
        self.assertAlmostEqual(result['execution_elapsed_seconds'], expected)
        self.assertGreater(result['execution_excluded_seconds'], 19000)
        self.assertEqual(result['execution_time_quality'], 'estimated')
        self.assertEqual(compact_status(result)['presentation_label'], 'Running – resolving blockers')
        self.assertEqual(self.store.list(symbol='META', summary=True)[0]['unresolved_blockers'], result['unresolved_blockers'])
        with self.store.connect() as c, patch('time.time', return_value=self.now):
            news = linked_execution(c, 'META', id)
            stored = json.loads(c.execute('SELECT data FROM work_review_runs WHERE id=?', (id,)).fetchone()[0])
        for key in ('presentation_status', 'unresolved_blockers', 'execution_elapsed_seconds', 'total_elapsed_seconds'):
            self.assertEqual(news[key], result[key])
        self.assertEqual(stored, before['run'])
        self.assertEqual(json.loads(FIXTURE.read_text(encoding='utf-8')), before)
        # Displaying active remediation does not grant analytical acceptance.
        with self.assertRaises(RunConflict):
            self.store.update(id, dict(expected_revision=75, action='start', stage='lead',
                                      agent_id='fixture-host', input_hash='b'*64))

    def test_actual_meta_stale_agents_stay_running_and_blocker_reasons_remain_visible(self):
        fixture = self.install_meta()
        self.now += 400
        result = self.store.get(fixture['run']['id'])
        self.assertEqual(result['presentation_status'], 'running_progress_warning')
        self.assertEqual(len(result['progress_warning_nodes']), 2)
        self.assertEqual(len(result['unresolved_blockers']), 2)
        self.assertEqual(result['active_work_count'], 2)


if __name__ == '__main__':
    unittest.main()

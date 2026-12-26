"""Status can omit transport-heavy detail without mutating its authoritative input."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from review_runs import ReviewRunStore
from review_status import compact_status
from work_review_preflight import capabilities


class CompactStatusTests(unittest.TestCase):
    def test_activity_health_uses_the_same_observation_as_full_workflow(self):
        with tempfile.TemporaryDirectory() as folder:
            now = [1000]
            store = ReviewRunStore(Path(folder) / 'ops.db', clock=lambda: now[0])
            store.create('TEST', 1, {'method': 'a'*64}, run_id='health')
            store.update('health', dict(expected_revision=0, action='activity', event_id='author',
                activity=dict(id='author', label='Independent author', kind='agent', agent_id='host',
                              input_hash='b'*64, status='running')))
            for timestamp, health in [(1100, 'ok'), (1200, 'warning'), (1400, 'blocked')]:
                with self.subTest(health=health):
                    now[0] = timestamp
                    run = store.get('health')
                    before = deepcopy(run)
                    node = next(n for n in run['workflow']['nodes'] if n['id'] == 'author')
                    activity = compact_status(run)['activities']['author']
                    self.assertEqual(activity['health'], health)
                    self.assertEqual(activity['health'], node['health'])
                    self.assertEqual(activity['status'], 'running')
                    self.assertEqual(activity['progress_at'], 1000)
                    self.assertEqual(run, before)
                    self.assertEqual(store.get('health')['revision'], 1)

    def test_retired_activities_keep_normalized_status_and_retirement_markers(self):
        with tempfile.TemporaryDirectory() as folder:
            now = [1000]
            store = ReviewRunStore(Path(folder) / 'ops.db', clock=lambda: now[0])
            run = store.create('TEST', 1, {'method': 'a'*64}, run_id='retired')
            for status in ('running', 'pending', 'completed'):
                run = store.update('retired', dict(expected_revision=run['revision'], action='activity',
                    event_id=status, activity=dict(id=status, label=status, kind='agent', agent_id='host-'+status,
                                                  input_hash='b'*64, status=status)))
            now[0] = 1400
            run = store.update('retired', dict(expected_revision=run['revision'], action='invalidate',
                event_id='changed', stage='all', input_hashes={'method': 'c'*64},
                worker_stopped=True, reason='Synthetic changed inputs'))
            before = deepcopy(run)
            activities = compact_status(run)['activities']
            for recorded_status in ('running', 'pending', 'completed'):
                activity = activities[recorded_status]
                expected = 'completed' if recorded_status == 'completed' else 'superseded'
                self.assertEqual((activity['status'], activity['health']), (expected, expected))
                self.assertTrue(activity['historical'])
                self.assertEqual(activity['retired_at'], 1400)
                if recorded_status != 'completed':
                    self.assertEqual(activity['recorded_status'], recorded_status)
            self.assertEqual(run, before)
            self.assertEqual(run['input_hashes'], {'method': 'c'*64})
            self.assertEqual(run['activities']['running']['status'], 'running')

    def test_large_contract_and_history_are_retained_in_full_original_only(self):
        with tempfile.TemporaryDirectory() as folder:
            now = [1000]
            store = ReviewRunStore(Path(folder) / 'ops.db', clock=lambda: now[0])
            run = store.create('TEST', 1, {'method': 'a'*64}, run_id='compact')
            run = store.update(run['id'], dict(expected_revision=0, event_id='start', action='start',
                stage='evidence_assembler', agent_id='original-host', input_hash='b'*64))
            now[0] += 200
            run = store.get('compact')
            run['stages']['evidence_assembler']['output_contract'] = {
                'dependencies': [dict(path=f'original-{i}.json', sha256='c'*64, bytes=1234) for i in range(500)]}
            run['events'].extend([{'message': 'Preserved full history. ' * 50} for _ in range(100)])
            original = deepcopy(run)
            compact = compact_status(run)
            self.assertEqual(run, original)
            self.assertLess(len(json.dumps(compact)), len(json.dumps(run)) // 10)
            self.assertEqual(compact['stages']['evidence_assembler']['health'], 'warning')
            self.assertEqual(compact['stages']['evidence_assembler']['no_progress_seconds'], 200)
            self.assertEqual(compact['input_hashes'], {'method': 'a'*64})
            self.assertEqual(compact['stages']['evidence_assembler']['lease_id'],
                             run['stages']['evidence_assembler']['lease_id'])
            compact['input_hashes']['method'] = 'f'*64
            self.assertEqual(run, original)
            self.assertEqual(store.get('compact')['revision'], 1)

    def test_discovery_advertises_opt_in_transports_without_requiring_new_methodology(self):
        caps = capabilities()
        self.assertEqual(caps['archive_transfer']['version'], 'evaluation_transfer_v1')
        self.assertEqual(caps['archive_transfer']['max_batch_bytes'], 1048576)
        self.assertEqual(caps['compact_status']['version'], 'review_status_v1')
        self.assertTrue(caps['compact_status']['opt_in'])
        self.assertEqual(len(caps['methodology_hashes']), 10)

    def test_activity_projection_rejects_a_snapshot_without_normalized_activity_nodes(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ReviewRunStore(Path(folder) / 'ops.db')
            store.create('TEST', 1, {'method': 'a'*64}, run_id='incomplete')
            run = store.update('incomplete', dict(expected_revision=0, action='activity', event_id='author',
                activity=dict(id='author', label='Author', kind='agent', agent_id='host',
                              input_hash='b'*64, status='running')))
            run.pop('workflow')
            before = deepcopy(run)
            with self.assertRaisesRegex(ValueError, 'normalized workflow snapshot'):
                compact_status(run)
            self.assertEqual(run, before)

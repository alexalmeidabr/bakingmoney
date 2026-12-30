"""Synthetic current journals, no live archive, valuation or host."""
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from review_baseline import execution_baseline
from review_runs import ReviewRunStore, STAGES
from review_status import compact_status
from review_workflow import stage_node_id
from tools import review_control
from tools.review_observations import observe, observe_transfer


def baseline(run):
    return execution_baseline(run, STAGES)


def journal():
    intervals = [(100, 110), (103, 114), (115, 118), (118, 120),
                 (120, 122), (121, 123), (122, 124), (124, 127), (127, 128),
                 (130, 140), (131, 135), (132, 140), (133, 142), (136, 141),
                 (143, 163), (600, 602), (603, 605)]
    stages = {name: dict(status='completed', started_at=a, finished_at=b, lease_id=name)
              for name, (a, b) in zip(STAGES, intervals)}
    return dict(id='sample', created_at=50, execution_started_at=100, stages=stages,
                revision=23, save_required=True, supervisor_version='work_supervisor_v1',
                activities={}, execution_measurements={})


def activity(phase, start, end, **extra):
    return dict(dict(phase=phase, stage='scenario_validation', kind='agent', started_at=start,
                     finished_at=end, status='completed'), **extra)


class BaselineTests(unittest.TestCase):
    def test_published_and_read_only_windows_exclude_publication_and_count_parallel_time_once(self):
        run = journal()
        expected = deepcopy(run)
        b = baseline(run)
        self.assertEqual(expected, run)
        self.assertEqual(b['through_validation_seconds'], 63)
        self.assertEqual(b['covered_stage_seconds'], 59)
        self.assertEqual(b['outside_stage_seconds'], 4)
        self.assertEqual(b['groups']['scenarios'], dict(span_seconds=12, covered_seconds=12,
                                                       start_spread_seconds=6))
        self.assertEqual(b['primary_authors']['leased'], 11)
        run.update(save_required=False)
        for name in ('save', 'readback'):
            run['stages'][name] = dict(status='pending')
        self.assertEqual(b['setup_seconds'], 50)
        self.assertEqual(b['validation_to_readback_seconds'], 442)
        self.assertEqual(baseline(run), dict(b, validation_to_readback_seconds=None))

    def test_no_inferred_phases_even_with_dry_run_preview_and_terminal_challenge(self):
        run = journal()
        run['stages']['scenario_validation']['proposal'] = {'preview': {'path': 'preview.json'}}
        run['activities'].update(
            private=activity('economic_challenge', 146, 158),
            retired=activity('payload_preparation', 143, 145, historical=True),
            failed=activity('payload_preparation', 143, 145, status='failed'),
            cancelled=activity('final_dry_run', None, 160, status='cancelled'),
            wrong=activity('final_dry_run', 161, 160),
            past=activity('final_dry_run', 111, 121))
        b = baseline(run)
        self.assertEqual(b['validation_phases']['economic_challenge']['seconds'], 12)
        self.assertIsNone(b['validation_phases']['final_dry_run']['seconds'])
        self.assertEqual(set(b['missing_phase_timings']), {'payload_preparation', 'final_dry_run'})
        run['activities'].update(assemble=activity('payload_preparation', 144, 146),
                                 dry=activity('final_dry_run', 161, 161),
                                 overlap=activity('economic_challenge', 149, 160))
        after = baseline(run)
        self.assertEqual(after['missing_phase_timings'], [])
        self.assertEqual(after['validation_phases']['final_dry_run']['seconds'], 0)
        self.assertEqual(after['validation_phases']['economic_challenge']['seconds'], 14)
        self.assertEqual(after['covered_stage_seconds'], b['covered_stage_seconds'])

    def test_partial_or_replaced_intervals_never_turn_into_gaps(self):
        for state in [dict(status='running'), dict(started_at=None), dict(finished_at=99)]:
            run = journal()
            run['stages']['scenario_d'].update(state)
            b = baseline(run)
            self.assertIsNone(b['groups']['scenarios']['span_seconds'])
            self.assertIsNone(b['outside_stage_seconds'])
        run = journal()
        run['stage_history'] = [dict(stage='scenario_c', state=run['stages']['scenario_c'])]
        self.assertIsNone(baseline(run)['covered_stage_seconds'])
        run['execution_started_at'] = 164
        self.assertIsNone(baseline(run)['through_validation_seconds'])

    def test_no_legacy_host_credit_or_private_content_in_baseline(self):
        run = journal()
        node = stage_node_id('scenario_a', run['stages']['scenario_a'])
        markers = run['execution_measurements'][node] = {
            k: dict(source='coordinator_observation', occurred_at=135) for k in ('host_started', 'host_finished')}
        self.assertEqual(baseline(run)['primary_authors']['bound_host_spans'], 0)
        for name, m in markers.items():
            m.update(host_event_id=name, source='host_receipt', artifacts=[{'path': 'private'}])
        self.assertEqual(baseline(run)['primary_authors']['bound_host_spans'], 1)
        markers['host_finished']['host_event_id'] = 'host_started'
        self.assertEqual(baseline(run)['primary_authors']['bound_host_spans'], 0)
        markers['host_finished']['host_event_id'] = 'host_finished'
        markers['host_finished']['occurred_at'] -= 1
        self.assertEqual(baseline(run)['primary_authors']['bound_host_spans'], 0)
        pin = dict(path='private', sha256='b' * 64, bytes=42)
        run['activities']['a'] = activity('economic_challenge', 148, 152)
        for s in (run['stages']['scenario_a'], run['activities']['a'], run['stages']['save']):
            s.update(output_contract=dict(dependencies=[pin], outputs=[pin]), output_bundle=dict(files=[pin]))
        b = baseline(run)
        self.assertEqual(b['volume'], dict(contracts=2, dependency_refs=2, dependency_bytes=84,
            distinct_dependency_bytes=42, declared_outputs=2, bundles=2, bundle_entries=2, bundle_bytes=84))
        self.assertNotIn('private', json.dumps(b))
        self.assertNotIn(pin['sha256'], json.dumps(b))

    def test_supervised_phase_observer_rejects_peer_duplicate_or_unsealed_challenge(self):
        from unittest.mock import Mock
        store = Mock()
        run = journal()
        store.get.return_value = run
        run.update(status='running')
        run['stages']['scenario_validation'].update(status='running')
        run['stages']['scenario_b'].update(agent_id='peer', reservation=dict(activation=dict(id='turn')))
        body = dict(id='trial', stage='scenario_validation', phase='economic_challenge',
                    status='running', kind='agent', agent_id='peer', input_hash='b'*64, label='Review')
        spec = dict(run_id='sample', expected_revision=23, event_id='record', lease_id='scenario_validation',
                    activity=body)
        with self.assertRaisesRegex(ValueError, 'independent'):
            observe(store, spec)
        body['agent_id'] = 'reviewer'
        run['activities']['old'] = dict(body, id='old', started_at=146)
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            observe(store, spec)
        with self.assertRaisesRegex(ValueError, 'Checkpoint'):
            observe(store, dict(spec, activity=dict(id='old', status='completed')))
        store.update.assert_not_called()

    def test_baseline_cli_is_a_single_read_only_request(self):
        run = journal()
        run['workflow'] = dict(execution_baseline=baseline(run))
        with patch.object(review_control, 'HTTPStore') as store, patch('sys.stdout', new=StringIO()) as out, \
                patch('sys.argv', ['review_control', 'baseline', 'sample']):
            store.return_value.get.return_value = run
            review_control.main()
            self.assertEqual(json.loads(out.getvalue())['baseline'], baseline(run))
            store.return_value.get.assert_called_once_with('sample')
            store.return_value.update.assert_not_called()


class ObservationTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.now = 100
        self.store = ReviewRunStore(Path(td.name) / 'test.db', clock=lambda: self.now)
        self.run = self.store.create('TEST', 1, {'method': 'a'*64}, run_id='test', save_required=False)

    def event(self, **body):
        self.run = self.store.update('test', dict(expected_revision=self.run['revision'], **body))

    def note(self, **body):
        spec = dict(run_id='test', expected_revision=self.run['revision'],
                    event_id='note-' + str(self.run['revision']), **body)
        result = observe(self.store, spec)
        self.run = self.store.get('test')
        self.assertEqual(self.run['revision'], result['revision'])

    def test_three_distinct_phases_never_complete_validation(self):
        for stage in STAGES:
            self.event(action='start', stage=stage, agent_id='worker-' + stage, input_hash='a'*64)
            lease = self.run['stages'][stage]['lease_id']
            if stage == 'scenario_validation':
                break
            self.now += 1
            self.event(action='complete', stage=stage, lease_id=lease,
                       artifacts=[dict(path='test.json', sha256='a'*64, bytes=3)])
        for name in ('payload_preparation', 'economic_challenge', 'final_dry_run'):
            body = dict(id=name, phase=name, kind='agent' if name == 'economic_challenge' else 'coordinator',
                        label=name, agent_id='worker-' + name, input_hash='b'*64,
                        stage=stage, status='running')
            with self.assertRaises(ValueError):
                self.note(lease_id='obsolete', activity=body)
            if name == 'economic_challenge':
                with self.assertRaises(ValueError):
                    self.note(lease_id=lease, activity=dict(body, kind='system'))
            self.note(lease_id=lease, activity=body)
            self.now += 3
            self.note(lease_id=lease, activity=dict(id=name, status='completed'))
        self.assertEqual(self.run['stages'][stage]['status'], 'running')
        b = self.run['workflow']['execution_baseline']
        self.assertFalse(b['validation_completed'])
        self.assertEqual(b['missing_phase_timings'], [])
        self.assertIsNone(b['through_validation_seconds'])
        self.assertNotIn('execution_baseline', json.dumps(compact_status(self.run)))
        self.assertNotIn('proposal', self.run['stages'][stage])

    def test_no_supplied_timestamp_fake_host_retroactive_or_duplicate_markers(self):
        stage = 'evidence_assembler'
        self.event(action='start', stage=stage, agent_id='worker', input_hash='a'*64)
        node = stage_node_id(stage, self.run['stages'][stage])
        self.now += 7
        self.note(node_id=node, milestone='delivered')
        markers = self.run['execution_measurements'][node]
        self.assertEqual(markers['delivered']['occurred_at'], self.now)
        for params in [dict(milestone='delivered'), dict(milestone='output_written', occurred_at=100),
                       dict(milestone='host_started'), dict(milestone='host_finished')]:
            with self.assertRaises(ValueError):
                self.note(node_id=node, **params)
        self.assertEqual(self.store.get('test')['revision'], self.run['revision'])

    def test_competing_update_cannot_rebase_transfer(self):
        stage = 'evidence_assembler'
        self.event(action='start', stage=stage, agent_id='worker', input_hash='a'*64)
        prior = self.run
        self.event(action='progress', message='Work observed', stage=stage,
                   lease_id=self.run['stages'][stage]['lease_id'])
        result = observe_transfer(self.store, prior, stage, 'output_written')
        self.assertEqual(result['revision'], prior['revision'])
        self.assertNotIn('execution_measurements', self.store.get('test'))

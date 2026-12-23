import tempfile
import unittest
from pathlib import Path
from review_runs import ReviewRunStore, RunConflict

PIN = dict(path='host.json', sha256='a'*64, bytes=10)

class MeasurementTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.now=1000
        self.store=ReviewRunStore(Path(self.tmp.name)/'ops.db', clock=lambda:self.now)
        self.run=self.store.create('TEST', 1, {'method':'a'*64}, run_id='measurement', save_required=False)
        self.run=self.store.update('measurement', dict(expected_revision=0, action='activity', activity=dict(
            id='author', label='Actual author', kind='agent', agent_id='host-author', input_hash='b'*64, status='running')))

    def measure(self, milestone, **extra):
        self.run=self.store.update('measurement', dict(expected_revision=self.run['revision'], action='measurement',
            node_id='author', milestone=milestone, source='coordinator_observation', **extra))
        return next(n for n in self.run['workflow']['nodes'] if n['id']=='author')

    def test_observed_queue_and_host_spans_are_separate_and_missing_data_stays_unknown(self):
        self.measure('dependencies_ready'); self.now=1003; node=self.measure('dispatch_requested')
        self.assertEqual(node['execution_timings']['ready_to_dispatch']['seconds'], 3)
        self.assertIsNone(node['execution_timings']['observed_host_span']['seconds'])
        self.assertEqual(node['execution_timings']['observed_host_span']['status'], 'not_recorded')
        self.now=1005; self.measure('host_started'); self.now=1015; node=self.measure('host_finished')
        self.assertEqual(node['execution_timings']['dispatch_to_host_start']['seconds'], 2)
        self.assertEqual(node['execution_timings']['observed_host_span']['seconds'], 10)
        self.assertEqual(self.run['stages']['scenario_validation']['status'], 'pending')

    def test_receipt_reported_times_need_artifacts_and_cannot_be_fabricated_as_observations(self):
        self.now=1020
        with self.assertRaises(ValueError): self.measure('host_started', occurred_at=1005)
        self.run=self.store.update('measurement', dict(expected_revision=self.run['revision'], action='measurement',
            node_id='author', milestone='host_started', source='host_receipt', occurred_at=1005, artifacts=[PIN]))
        node=next(n for n in self.run['workflow']['nodes'] if n['id']=='author')
        self.assertEqual(node['execution_measurements']['host_started']['observed_at'], 1020)
        self.assertEqual(node['execution_measurements']['host_started']['occurred_at'], 1005)
        with self.assertRaises(ValueError):
            self.store.update('measurement', dict(expected_revision=self.run['revision'], action='measurement',
                node_id='author', milestone='host_finished', source='host_receipt', occurred_at=1015))

    def test_measurements_are_immutable_replay_safe_and_do_not_extend_closed_runtime(self):
        self.measure('host_started'); self.now=1005; self.measure('host_finished')
        with self.assertRaises(ValueError): self.measure('host_started')
        self.run=self.store.update('measurement', dict(expected_revision=self.run['revision'], action='cancel', reason='User stopped'))
        elapsed=self.run['elapsed_seconds']; self.now=2000
        event=dict(expected_revision=self.run['revision'], event_id='late-archive', action='measurement', node_id='author',
                   milestone='archive_verified', source='coordinator_observation')
        result=self.store.update('measurement', event); replay=self.store.update('measurement', event)
        self.assertEqual(result['revision'], replay['revision']); self.assertEqual(result['elapsed_seconds'], elapsed)
        self.assertEqual(result['status'], 'cancelled')

    def test_invalid_nodes_unknown_markers_and_receipt_times_fail_without_mutation(self):
        for changes in (dict(node_id='missing'), dict(milestone='agent_read_everything'),
                        dict(source='host_receipt', occurred_at=float('nan'), artifacts=[PIN]),
                        dict(source='host_receipt', occurred_at=999, artifacts=[PIN])):
            event=dict(expected_revision=self.run['revision'], action='measurement', node_id='author',
                       milestone='host_started', source='coordinator_observation');event.update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError): self.store.update('measurement', event)
        self.assertEqual(self.store.get('measurement')['revision'], self.run['revision'])

    def test_old_nodes_have_unknown_measurements_and_clock_inconsistency_is_not_zero(self):
        node=next(n for n in self.run['workflow']['nodes'] if n['id']=='author')
        self.assertEqual(node.get('execution_timings',{}).get('observed_host_span',{}).get('status'), 'not_recorded')
        self.measure('host_started'); self.now=999; node=self.measure('host_finished')
        self.assertEqual(node['execution_timings']['observed_host_span']['status'], 'clock_inconsistent')
        self.assertIsNone(node['execution_timings']['observed_host_span']['seconds'])

    def test_measurement_does_not_refresh_worker_health_and_survives_retirement(self):
        self.measure('host_started'); self.now=1400; node=self.measure('output_written')
        self.assertEqual(node['health'], 'blocked')
        self.run=self.store.update('measurement', dict(expected_revision=self.run['revision'],action='invalidate',
            stage='all',reason='Changed input fixture',worker_stopped=True,input_hashes={'method':'c'*64}))
        old=next(n for n in self.run['workflow']['nodes'] if n['id']=='author')
        self.assertTrue(old['historical']);self.assertEqual(old['execution_measurements']['host_started']['occurred_at'],1000)
        with self.assertRaises(ValueError): self.measure('host_finished')

if __name__=='__main__': unittest.main()

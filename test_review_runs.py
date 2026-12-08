import hashlib, json, tempfile, unittest
from pathlib import Path
from review_runs import ReviewRunStore, RunConflict, STAGES

class ReviewRunsTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'runs.db'
        self.now = 1000
        self.s = ReviewRunStore(self.db, clock=lambda: self.now)
        self.r = self.s.create('NVDA', 944, {'methodology': 'a' * 64}, run_id='test-run')

    def tearDown(self):
        self.tmp.cleanup()

    def event(self, stage, action, **kw):
        if action in ('heartbeat', 'progress', 'complete', 'fail', 'block'):
            lease = self.r['stages'].get(stage, {}).get('lease_id')
            if lease:kw.setdefault('lease_id', lease)
        self.r = self.s.update('test-run', {'stage': stage, 'action': action, 'expected_revision': self.r['revision'], **kw})
        return self.r

    def complete(self, stage):
        self.event(stage, 'start', agent_id='real-agent-' + stage, input_hash='b' * 64)
        return self.event(stage, 'complete', artifacts=[{'path': stage + '.json', 'sha256': 'c' * 64, 'bytes': 20}])

    def test_stage_dependencies_and_persistence(self):
        with self.assertRaises(RunConflict):
            self.event('evidence_verifier', 'start', agent_id='x', input_hash='b' * 64)
        self.complete('evidence_assembler')
        self.complete('omission_auditor')
        self.event('evidence_verifier', 'start', agent_id='verifier', input_hash='b' * 64)
        other = ReviewRunStore(self.db, clock=lambda: self.now)
        self.assertEqual(other.get('test-run')['stages']['evidence_assembler']['status'], 'completed')
        self.assertEqual(other.get('test-run')['stages']['evidence_verifier']['attempt'], 1)

    def test_heartbeat_cannot_hide_no_progress(self):
        self.event('evidence_assembler', 'start', agent_id='a', input_hash='b' * 64)
        self.now += 181
        self.event('evidence_assembler', 'heartbeat')
        self.assertEqual(self.r['stages']['evidence_assembler']['health'], 'warning')
        self.now += 120
        self.event('evidence_assembler', 'heartbeat')
        self.assertEqual(self.r['status'], 'blocked')
        self.event('evidence_assembler', 'progress', message='Checked a new filing')
        self.assertEqual(self.r['status'], 'running')

    def test_stale_revision_and_idempotent_event(self):
        event = {'stage': 'evidence_assembler', 'action': 'start', 'agent_id': 'a', 'input_hash': 'b' * 64, 'expected_revision': 0, 'event_id': 'one'}
        first = self.s.update('test-run', event)
        again = self.s.update('test-run', event)
        self.assertEqual(first['revision'], again['revision'])
        with self.assertRaises(RunConflict):
            self.s.update('test-run', {**event, 'event_id': 'other'})
        with self.assertRaises(RunConflict):
            self.s.update('test-run', {**event, 'message': 'different'})

    def test_failed_stage_retry_does_not_erase_sibling(self):
        self.complete('omission_auditor')
        self.event('evidence_assembler', 'start', agent_id='a', input_hash='b' * 64)
        self.event('evidence_assembler', 'fail', message='File write failed')
        self.event('evidence_assembler', 'retry', reason='Use bounded file writer')
        self.event('evidence_assembler', 'start', agent_id='a-retry', input_hash='b' * 64)
        self.assertEqual(self.r['stages']['evidence_assembler']['attempt'], 2)
        self.event('evidence_assembler', 'fail', message='Still unavailable')
        with self.assertRaises(RunConflict):
            self.event('evidence_assembler', 'retry', reason='third attempt')
        self.assertEqual(self.r['stages']['omission_auditor']['status'], 'completed')

    def test_invalidate_only_downstream_and_preserve_history(self):
        self.complete('evidence_assembler')
        self.complete('omission_auditor')
        self.complete('evidence_verifier')
        self.event('evidence_assembler', 'invalidate', reason='New primary filing')
        self.assertEqual(self.r['stages']['evidence_verifier']['status'], 'pending')
        self.assertEqual(self.r['stages']['omission_auditor']['status'], 'completed')
        self.assertGreater(len(self.r['events']), 5)

    def test_inputs_are_pinned_and_active_company_is_exclusive(self):
        with self.assertRaises(RunConflict):
            self.s.create('NVDA', 944, {'methodology': 'a' * 64}, run_id='other')
        with self.assertRaises(ValueError):
            self.s.create('bad/ticker', 944, {})
        with self.assertRaises(ValueError):
            self.event('evidence_assembler', 'start', agent_id='a', input_hash='invalid')

    def test_complete_requires_artifact_and_running_worker(self):
        with self.assertRaises(RunConflict):
            self.event('evidence_assembler', 'complete', artifacts=[])
        self.event('evidence_assembler', 'start', agent_id='a', input_hash='b' * 64)
        with self.assertRaises(ValueError):
            self.event('evidence_assembler', 'complete', artifacts=[{'path': '../escape', 'sha256': 'a' * 64, 'bytes': 1}])
        with self.assertRaises(ValueError):
            self.event('evidence_assembler', 'complete', artifacts=[])
if __name__ == '__main__':
    unittest.main()

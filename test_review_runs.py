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

    def test_completed_elapsed_stops_at_validation_even_after_later_trace_writes(self):
        self.now = 1100
        for stage in STAGES:
            self.event(stage, 'start', agent_id='worker-' + stage, input_hash='b' * 64)
            extra = dict(saved_version_id=945, submission_hash='d' * 64) if stage == 'save' else {}
            self.event(stage, 'complete', artifacts=[{'path': stage + '.json', 'sha256': 'c' * 64, 'bytes': 20}], **extra)
        self.now = 1500
        self.event(None, 'activity', activity=dict(id='archive', label='Archive', kind='system', status='running'))
        self.now = 1550
        self.event(None, 'activity', activity=dict(id='archive', status='completed'))
        self.assertEqual(self.r['elapsed_seconds'], 100)
        self.assertEqual(self.s.list()[0]['elapsed_seconds'], 100)
        self.assertEqual(self.r['activities']['archive']['finished_at'], 1550)
        # Older completed journals have the final-stage timestamp but no root end timestamp.
        with self.s.connect() as conn:
            raw = json.loads(conn.execute('SELECT data FROM work_review_runs').fetchone()[0])
            raw.pop('finished_at', None)
            conn.execute('UPDATE work_review_runs SET data=?', (json.dumps(raw),))
        self.now = 2000
        self.assertEqual(self.s.get('test-run')['elapsed_seconds'], 100)

    def test_readonly_completion_uses_scenario_validation_as_elapsed_endpoint(self):
        self.event(None, 'cancel', reason='Use separate read-only journal')
        self.r = self.s.create('MU', 100, {'method': 'a' * 64}, run_id='readonly', save_required=False)
        for stage in STAGES:
            if stage == 'save': break
            self.r = self.s.update('readonly', dict(expected_revision=self.r['revision'], stage=stage,
                action='start', agent_id='worker', input_hash='b' * 64))
            self.now = 1060
            self.r = self.s.update('readonly', dict(expected_revision=self.r['revision'], stage=stage,
                action='complete', lease_id=self.r['stages'][stage]['lease_id'],
                artifacts=[dict(path='review.json',sha256='c'*64,bytes=20)]))
        self.now = 1900
        result = self.s.get('readonly')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['elapsed_seconds'], 60)
        self.assertEqual(result['stages']['save']['status'], 'pending')

    def test_cancelled_elapsed_is_not_extended_by_post_close_trace(self):
        self.now = 1040
        self.event(None, 'cancel', reason='Journal closed; external workers reconciled separately')
        self.now = 1500
        self.event(None, 'activity', activity=dict(id='archive',label='Archive',kind='system',status='completed'))
        self.assertEqual(self.r['status'], 'cancelled')
        self.assertEqual(self.r['elapsed_seconds'], 40)
if __name__ == '__main__':
    unittest.main()

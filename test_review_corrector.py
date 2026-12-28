"""Synthetic host receipts and isolated archives; no real author is launched."""
import copy
import json
import unittest
from unittest.mock import patch

import test_review_correction as fixture
from review_correction import current
from review_runs import RunConflict
from tools.review_corrector import orchestrate


class CorrectorTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.CorrectionTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.finding()
        self.host = Host()

    def request(self, path, body=None):
        if path == '/api/review-runs/run':
            return {'run': self.f.snapshot()}
        if path == '/api/review-runs/run/events':
            return {'run': self.f.store.update('run', body)}
        prefix = '/api/evaluations/TEST/run'
        if path == prefix:
            return {'evaluation': self.f.archive.get('TEST', 'run')}
        if path == prefix + '/files':
            return self.f.archive.upload('TEST', 'run', body['path'], body['sha256'], body['total_bytes'],
                body['offset'], body['content_base64'], body.get('role', 'other'))
        if path.startswith(prefix + '/files/'):
            from urllib.parse import urlparse, parse_qs
            import base64
            url = urlparse(path); q = parse_qs(url.query)
            raw, pin = self.f.archive.read('TEST', 'run', url.path.rsplit('/', 1)[1])
            offset, limit = int(q.get('offset', [0])[0]), int(q.get('limit', [1048576])[0])
            end = min(len(raw), offset + limit)
            return dict(pin, offset=offset, next_offset=end, complete=end == len(raw),
                        content_base64=base64.b64encode(raw[offset:end]).decode())
        raise AssertionError(path)

    def test_planning_does_not_change_run_or_dispatch(self):
        revision = self.f.snapshot()['revision']
        self.assertEqual(orchestrate('run', self.request)['status'], 'plan_only')
        self.assertEqual(self.f.snapshot()['revision'], revision)
        self.assertEqual(self.host.calls, [])

    def test_correction_dispatch_complete_readback_and_duplicate_prevention(self):
        result = orchestrate('run', self.request, self.host)
        self.assertEqual(result['status'], 'dispatched', result)
        assignment = self.host.calls[0][1]
        self.assertIn('original-candidate.json', assignment['originals'])
        self.assertIn('original-output.json', assignment['originals'])
        self.assertEqual(assignment['run']['input_hashes'], self.f.pins)
        orchestrate('run', self.request, self.host)
        self.assertEqual(len(self.host.calls), 1)

    def test_disconnection_after_commit_never_repeats_assignment_or_retires_binding(self):
        self.host.disconnect = True
        result = orchestrate('run', self.request, self.host)
        self.assertEqual(result['status'], 'held')
        c = current(self.f.snapshot())
        self.assertEqual(c['dispatches']['correct']['state'], 'committed')
        self.assertEqual(self.f.snapshot()['presentation_status'], 'blocked')
        orchestrate('run', self.request, self.host)
        self.assertEqual(len(self.host.calls), 1)
        for action, kw in [('cancel', dict(reason='Unsafe unknown host')), ('invalidate', dict(stage='evidence_verifier', reason='Unsafe', worker_stopped=True))]:
            with self.assertRaises(RunConflict):
                self.f.event(action, **kw)
        with self.assertRaises(RunConflict):
            self.f.propose()

    def test_lost_commit_response_causes_no_host_call_or_retry(self):
        def disconnected(path, body=None):
            result = self.request(path, body)
            if body and body.get('action') == 'correction_dispatch':
                raise TimeoutError('Lost durable commit response')
            return result
        self.assertEqual(orchestrate('run', disconnected, self.host)['status'], 'held')
        self.assertEqual(self.host.calls, [])
        orchestrate('run', self.request, self.host)
        self.assertEqual(self.host.calls, [])

    def test_independent_acceptance_automatically_selects_continuation_once(self):
        self.assertEqual(orchestrate('run', self.request, self.host)['status'], 'dispatched')
        self.f.propose(); self.f.verify()
        result = orchestrate('run', self.request, self.host)
        self.assertEqual(result['task'], 'continue', result)
        self.assertEqual(result['status'], 'dispatched', result)
        self.assertEqual(len(self.host.calls), 2)
        self.assertEqual(current(self.f.snapshot())['dispatches']['continue']['state'], 'accepted')
        orchestrate('run', self.request, self.host)
        self.assertEqual(len(self.host.calls), 2)
        self.assertEqual(self.f.snapshot()['stages']['save']['status'], 'pending')

    def test_competing_coordinators_cannot_dispatch_same_phase(self):
        from review_correction import assignment_record, dispatch_binding
        from agentic_review_provenance import canonical_hash
        r = self.f.snapshot(); c = current(r); b = dispatch_binding(r, c, 'correct')
        assignment = self.f.upload('exclusive-assignment.json', assignment_record(r, 'correct'))
        stop = self.f.upload('exclusive-stop.json', self.host.status(b))
        body = dict(action='correction_dispatch', event_id='exclusive', expected_revision=r['revision'],
                    correction_id=c['id'], task='correct', dispatch_id='correction-'+canonical_hash(b),
                    claimant_id='claimant-one', assignment=assignment, host_receipt=stop)
        first = self.f.store.update('run', body)
        self.assertEqual(self.f.store.update('run', body)['revision'], first['revision'])
        second = dict(body, event_id='competing', expected_revision=first['revision'], claimant_id='claimant-two')
        with self.assertRaises(RunConflict):
            self.f.store.update('run', second)

    def test_real_ack_identity_must_match_declared_coordinator(self):
        self.host.identity = 'different-host'
        result = orchestrate('run', self.request, self.host)
        self.assertEqual(result['status'], 'held')
        self.assertEqual(current(self.f.snapshot())['dispatches']['correct']['state'], 'committed')

    def test_bounded_watch_automatically_hands_off_after_independent_acceptance(self):
        from tools.review_corrector import drive
        advanced = []
        def finish(_):
            if not advanced:
                self.f.propose(); self.f.verify(); advanced.append(True)
        result = drive('run', self.request, self.host, max_steps=3, interval=0, wait=finish)
        self.assertEqual(result['task'], 'continue', result)
        self.assertEqual(len(self.host.calls), 2)

    def test_watch_without_finding_waits_without_dispatch_and_stops_at_observation_bound(self):
        from tools.review_corrector import drive
        with self.f.store.connect() as con:
            r = json.loads(con.execute('SELECT data FROM work_review_runs').fetchone()[0])
            r['evidence_correction']['cycles'] = []
            con.execute('UPDATE work_review_runs SET data=?', (json.dumps(r),))
        result = drive('run', self.request, self.host, max_steps=2, interval=0, wait=lambda _: None)
        self.assertEqual(result['status'], 'waiting')
        self.assertEqual(result['observations'], 2)
        self.assertEqual(self.host.calls, [])


class Host:
    def __init__(self):
        self.calls = []
        self.disconnect = False
        self.identity = 'real-coordinator'

    def status(self, binding):
        return dict(receipt_source='host_controller', binding=copy.deepcopy(binding), state='stopped', host_event_id='fixture-ready')

    def dispatch_evidence_correction(self, dispatch_id, assignment):
        self.calls.append((dispatch_id, assignment))
        if self.disconnect:
            raise TimeoutError('Synthetic disconnect after host accepted assignment')
        return dict(receipt_source='host_controller', binding=assignment['binding'], dispatch_id=dispatch_id,
                    status='accepted', host_event_id='fixture-ack', coordinator_host_id=self.identity)


if __name__ == '__main__':
    unittest.main()

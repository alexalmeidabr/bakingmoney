"""Exercise the additive policy/events through the existing guarded HTTP adapter."""
import base64
import hashlib
from pathlib import Path
import unittest

import test_review_reservations_http as fixtures
from tools.review_run import HTTPStatusError
from tools.review_recovery import register


class ContinuationHTTPTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ReservationHTTPTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)
        self.f.fixture()

    def upload(self, path, raw):
        pin=dict(path=path,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        self.f.http(self.f.prefix+'/files',dict(path=path,sha256=pin['sha256'],total_bytes=len(raw),
                    offset=0,content_base64=base64.b64encode(raw).decode(),role='audit'))
        return pin

    def adopt(self):
        pin=self.upload('policy.md',(Path(__file__).parent/'docs/review-continuation.md').read_bytes())
        return self.f.event('adopt_recovery_policy',policy_version='review_continuation_v1',document=pin,
                            reason='Explicit bounded operational supplement')

    def test_existing_http_mcp_route_adopts_without_repinning_and_keeps_cas(self):
        before=self.f.http('/api/review-runs/'+self.f.run_id)['run']
        r=self.adopt()
        self.assertEqual(r['input_hashes'],before['input_hashes'])
        self.assertEqual(r['base_version_id'],before['base_version_id'])
        self.assertEqual(r['continuation']['policy_version'],'review_continuation_v1')
        with self.assertRaises(HTTPStatusError) as error:
            self.f.http('/api/review-runs/'+self.f.run_id+'/events',dict(action='resolve_blocker',
                        expected_revision=0,event_id='stale',blocker_id='missing',reason='Stale'))
        self.assertEqual(error.exception.status_code,409)
        caps=self.f.http('/api/work-review/capabilities')
        self.assertIn('review_continuation_v1',caps['features'])
        self.assertEqual(caps['continuation']['policy_sha256'],r['continuation']['document']['sha256'])

    def test_new_authors_use_reservation_and_existing_complete_contract_after_adoption(self):
        self.adopt()
        with self.assertRaises(HTTPStatusError) as error:self.f.start()
        self.assertEqual(error.exception.status_code,409)
        from agentic_review_provenance import canonical_hash
        import json
        r=self.f.event('reserve',stage='evidence_assembler',agent_id='genuine-reserved-host',
                       input_hash=canonical_hash(json.loads(self.f.input_raw)))
        from review_recovery import binding
        plan=dict(version='review_archive_plan_v1',binding=binding(r,'evidence_assembler'),
                  dependencies=[self.f.input_pin,*self.f.method_refs],
                  outputs=[dict(path='original-new.json',kind='output'),dict(path='original-handoff.json',kind='handoff')])
        register(plan,self.f.root,self.f.http)
        r=self.f.event('activate',stage='evidence_assembler',lease_id=r['stages']['evidence_assembler']['lease_id'],
                       activation_id='complete-author-dispatch')
        self.assertEqual(r['stages']['evidence_assembler']['status'],'running')
        self.assertEqual(r['stages']['evidence_assembler']['execution_attempts'],1)

    def test_blocker_readback_and_compact_status_retain_resolution_explanation(self):
        self.f.start();self.adopt()
        r=self.f.http('/api/review-runs/'+self.f.run_id)['run']
        artifact=self.upload('finding.json',b'{"finding":"unsupported economic representation"}')
        blocker=dict(id='contract',category='unsupported_contract',owner='Lead coordinator',reason='Missing terminal asset value',
            remediation='Deploy supported contract and explicit compatibility',completion_criteria='Validated contract adoption',
            evidence=[artifact])
        r=self.f.event('classify_blocker',stage='evidence_assembler',lease_id=r['stages']['evidence_assembler']['lease_id'],blocker=blocker)
        self.assertEqual(r['status'],'blocked')
        compact=self.f.http('/api/review-runs/'+self.f.run_id+'?summary=1')['run']
        self.assertEqual(compact['continuation']['blockers']['contract']['reason'],'Missing terminal asset value')
        self.assertNotIn('evidence',compact['continuation']['blockers']['contract'])
        recovery=self.f.http('/api/review-runs/'+self.f.run_id+'/recovery')['recovery']
        self.assertEqual(recovery['continuation']['blockers']['contract']['category'],'unsupported_contract')
        with self.assertRaises(HTTPStatusError):
            self.f.event('complete',stage='evidence_assembler',lease_id=r['stages']['evidence_assembler']['lease_id'],artifacts=[artifact])

    def test_http_acknowledgement_reconciles_delivery_while_evidence_remains_blocked(self):
        import json
        from review_continuation import dispatch_identity
        from tools.review_recovery import preserve
        plan = self.f.start()
        register(plan, self.f.root, self.f.http)
        files = []
        for out in plan['outputs']:
            raw = json.dumps({'original': out['path']}).encode()
            (self.f.root / out['path']).write_bytes(raw)
            files.append(dict(path=out['path'], sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw)))
        preserve(plan, self.f.root, files, self.f.http)
        self.adopt()
        b = plan['binding']; dispatch = dispatch_identity(b)
        self.f.event('block', stage=b['stage'], lease_id=b['lease_id'],
                     failure_kind='infrastructure_interruption', message='Synthetic transport loss')
        stopped = self.upload('http-host-stop.json', json.dumps(dict(receipt_source='host_controller',
            binding=b, host_agent_id=b['agent_id'], state='stopped', host_event_id='http-stop')).encode())
        self.f.event('recovery_dispatch', stage=b['stage'], lease_id=b['lease_id'], dispatch_id=dispatch,
                     claimant_id='http-owner', host_receipt=stopped, reason='Actual byte readback and stopped fixture host')
        finding = self.upload('http-new-fact.json', b'{"finding":"amend the scope"}')
        self.f.event('classify_blocker', stage=b['stage'], lease_id=b['lease_id'], blocker=dict(
            id='new-fact', category='evidence_amendment', owner='Lead', reason='New material scope',
            remediation='Fresh full evidence review', completion_criteria='Matching preflight', evidence=[finding]))
        ack = self.upload('http-host-ack.json', json.dumps(dict(receipt_source='host_controller',
            binding=b, dispatch_id=dispatch, status='accepted', host_event_id='http-ack',
            validator_host_id='fixture-validator')).encode())
        r = self.f.event('recovery_dispatch_receipt', stage=b['stage'], lease_id=b['lease_id'],
                         dispatch_id=dispatch, host_receipt=ack)
        self.assertEqual(r['recovery_dispatches'][dispatch]['state'], 'accepted')
        self.assertEqual(r['blockers']['new-fact']['status'], 'open')
        self.assertEqual(r['stages'][b['stage']]['status'], 'blocked')
        self.assertEqual(r['stages'][b['stage']]['attempt'], 1)
        with self.assertRaises(HTTPStatusError):
            self.f.event('resolve_blocker', blocker_id='new-fact', reason='Receipt is not evidence verification',
                         evidence=[ack])

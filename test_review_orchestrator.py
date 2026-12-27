"""A real adapter boundary with synthetic controller receipts; no actual dispatch."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_review_recovery as fixture
from review_recovery import binding
from review_runs import RunConflict


class OrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.RecoveryTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.contract(); self.f.bundle()
        self.f.event(action='block', stage='evidence_assembler', lease_id=self.f.state['lease_id'],
                     failure_kind='infrastructure_interruption', message='Synthetic connection loss')
        doc = Path(__file__).parent / 'docs' / 'review-continuation.md'
        self.f.event(action='adopt_recovery_policy', event_id='adopt', policy_version='review_continuation_v1',
                     document=self.f.upload('policy.md',doc.read_bytes()), reason='Explicit adoption')
        self.host = Host(self)

    def request(self, path, body=None):
        prefix='/api/review-runs/run'
        if path==prefix: return {'run':self.f.store.get('run')}
        if path==prefix+'/recovery':
            from review_recovery import recovery_plan
            return {'recovery':recovery_plan(self.f.archive,self.f.store.get('run'))}
        if path==prefix+'/events':return {'run':self.f.store.update('run',body)}
        prefix='/api/evaluations/TEST/run'
        if path==prefix:return {'evaluation':self.f.archive.get('TEST','run')}
        if path==prefix+'/files':
            return self.f.archive.upload('TEST','run',body['path'],body['sha256'],body['total_bytes'],
                                         body['offset'],body['content_base64'],body.get('role','other'))
        if path.startswith(prefix+'/files/'):
            from urllib.parse import urlparse,parse_qs
            u=urlparse(path);q=parse_qs(u.query)
            raw,pin=self.f.archive.read('TEST','run',u.path.rsplit('/',1)[1])
            offset=int(q.get('offset',['0'])[0]);limit=int(q.get('limit',['1048576'])[0])
            import base64
            end=min(len(raw),offset+limit)
            return dict(pin,offset=offset,next_offset=end,complete=end==len(raw),
                        content_base64=base64.b64encode(raw[offset:end]).decode())
        raise AssertionError('Unexpected route: '+path)

    def run_adapter(self, **kw):
        from tools.review_orchestrator import orchestrate
        return orchestrate('run',self.request,**kw)

    def test_classifying_running_original_as_infrastructure_enables_recovery(self):
        # Simulate the newly supported classify action as the first failure event.
        with self.f.store.connect() as c:
            raw=json.loads(c.execute('SELECT data FROM work_review_runs').fetchone()[0])
            raw['stages']['evidence_assembler']['status']='running'
            raw['stages']['evidence_assembler'].pop('failure',None)
            c.execute('UPDATE work_review_runs SET data=?',(json.dumps(raw),))
        self.f.event(action='classify_blocker',event_id='direct-classification',stage='evidence_assembler',
            lease_id=self.f.state['lease_id'],blocker=dict(id='transport',category='infrastructure_interruption',
                owner='Coordinator',reason='Controller reports transport failure',remediation='Recover exact bundle',
                completion_criteria='Trusted stopped host and independently read bundle',evidence=[self.f.dep]))
        result=self.run_adapter(host=self.host)
        self.assertEqual(result['status'],'dispatched')
        self.assertEqual(len(self.host.calls),1)

    def test_plan_only_is_nonmutating_and_never_asks_host(self):
        revision=self.f.store.get('run')['revision']
        result=self.run_adapter()
        self.assertEqual(result['status'],'plan_only')
        self.assertEqual(self.f.store.get('run')['revision'],revision)
        self.assertEqual(self.host.calls,[])

    def test_recovers_exact_originals_once_without_new_author_or_completion(self):
        before=self.f.store.get('run')
        result=self.run_adapter(host=self.host)
        self.assertEqual(result['status'],'dispatched')
        self.assertEqual(len(self.host.calls),1)
        after=self.f.store.get('run');s=after['stages']['evidence_assembler']
        self.assertEqual(s['attempt'],before['stages']['evidence_assembler']['attempt'])
        self.assertEqual(s['status'],'running')
        self.assertEqual(after['stages']['evidence_verifier']['status'],'pending')
        self.assertEqual(after['input_hashes'],before['input_hashes'])
        self.assertEqual(next(iter(after['recovery_dispatches'].values()))['state'],'accepted')
        self.run_adapter(host=self.host)
        self.assertEqual(len(self.host.calls),1)

    def test_acknowledgement_after_new_finding_preserves_the_analytical_hold(self):
        original = self.host.resume_validation
        def find_before_ack(dispatch_id, assignment):
            acknowledgement = original(dispatch_id, assignment)
            self.f.event(action='classify_blocker', event_id='new-evidence-before-ack',
                stage='evidence_assembler', lease_id=self.f.state['lease_id'],
                blocker=dict(id='new-evidence', category='evidence_amendment', owner='Validation lead',
                    reason='A material fact needs correction', remediation='Amend and verify the pack',
                    completion_criteria='Fresh independent evidence preflight', evidence=[self.f.dep]))
            return acknowledgement
        self.host.resume_validation = find_before_ack
        result = self.run_adapter(host=self.host)
        self.assertEqual(result['status'], 'dispatched')
        run = self.f.store.get('run')
        self.assertEqual(next(iter(run['recovery_dispatches'].values()))['state'], 'accepted')
        self.assertEqual(run['blockers']['new-evidence']['status'], 'open')
        self.assertEqual(run['stages']['evidence_assembler']['status'], 'blocked')
        from review_continuation import check_host_certainty, check_gate
        from review_runs import STAGES
        check_host_certainty(run)
        with self.assertRaises(RunConflict): check_gate(run, 'evidence_assembler', STAGES)
        self.assertEqual(len(self.host.calls), 1)

    def test_acknowledgement_can_reconcile_terminal_and_restore_records_without_reopening(self):
        for condition in ('completed', 'restored'):
            with self.subTest(condition=condition):
                t = OrchestratorTests(); t.setUp()
                try:
                    original = t.host.resume_validation
                    def state_changes_before_ack(dispatch_id, assignment):
                        acknowledgement = original(dispatch_id, assignment)
                        # Isolated fixtures model completion/restore racing with
                        # a host response; they certify no actual analysis.
                        with t.f.store.connect() as c:
                            run = json.loads(c.execute('SELECT data FROM work_review_runs').fetchone()[0])
                            if condition == 'completed':
                                run.update(status='completed', finished_at=1234)
                            else:
                                run['restore_reconciliation_required'] = True
                            c.execute('UPDATE work_review_runs SET data=?, terminal=?',
                                      (json.dumps(run), int(condition == 'completed')))
                        return acknowledgement
                    t.host.resume_validation = state_changes_before_ack
                    result = t.run_adapter(host=t.host)
                    self.assertEqual(result['status'], 'dispatched')
                    run = t.f.store.get('run')
                    self.assertEqual(next(iter(run['recovery_dispatches'].values()))['state'], 'accepted')
                    if condition == 'completed':
                        self.assertEqual(run['status'], 'completed')
                        self.assertEqual(run['finished_at'], 1234)
                    else:
                        self.assertTrue(run['restore_reconciliation_required'])
                        self.assertEqual(run['status'], 'blocked')
                    with self.assertRaises(RunConflict):
                        t.f.event(action='retry', stage='evidence_assembler', worker_stopped=True,
                                  reason='Acknowledgement is not approval to restart')
                finally:
                    t.doCleanups()

    def test_bad_acknowledgement_is_still_rejected_under_a_new_analytical_hold(self):
        original = self.host.resume_validation
        def bad_ack(dispatch_id, assignment):
            acknowledgement = original(dispatch_id, assignment)
            self.f.event(action='classify_blocker', event_id='hold-before-bad-ack',
                stage='evidence_assembler', lease_id=self.f.state['lease_id'],
                blocker=dict(id='material', category='analytical_validation', owner='Lead',
                    reason='An identity needs correction', remediation='Reconcile the model',
                    completion_criteria='Independent validation', evidence=[self.f.dep]))
            acknowledgement['binding'] = dict(acknowledgement['binding'], agent_id='wrong-host')
            return acknowledgement
        self.host.resume_validation = bad_ack
        result = self.run_adapter(host=self.host)
        self.assertEqual(result['status'], 'held')
        run = self.f.store.get('run')
        self.assertEqual(next(iter(run['recovery_dispatches'].values()))['state'], 'committed')
        self.assertEqual(run['blockers']['material']['status'], 'open')
        self.assertEqual(len(self.host.calls), 1)

    def test_lost_host_acknowledgement_is_held_without_redispatch(self):
        self.host.lose_ack=True
        first=self.run_adapter(host=self.host)
        self.assertEqual(first['status'],'held')
        self.assertEqual(len(self.host.calls),1)
        second=self.run_adapter(host=self.host)
        self.assertEqual(second['status'],'held')
        self.assertEqual(len(self.host.calls),1)
        self.assertEqual(next(iter(self.f.store.get('run')['recovery_dispatches'].values()))['state'],'committed')

    def test_uncertain_host_stop_or_wrong_binding_does_not_change_journal(self):
        for fault in ('running','wrong-binding'):
            self.host.fault=fault
            revision=self.f.store.get('run')['revision']
            result=self.run_adapter(host=self.host)
            self.assertEqual(result['status'],'held')
            self.assertEqual(self.f.store.get('run')['revision'],revision)
            self.assertEqual(self.host.calls,[])

    def test_uncertain_dispatch_cannot_be_retired_by_retry_or_cancel(self):
        self.host.lose_ack=True
        self.run_adapter(host=self.host)
        self.f.event(action='fail',stage='evidence_assembler',lease_id=self.f.state['lease_id'],
                     failure_kind='analytical_validation',message='Validation status remains unresolved')
        with self.assertRaises((ValueError,RunConflict)):
            self.f.event(action='retry',stage='evidence_assembler',worker_stopped=True,reason='Unknown delivery')
        with self.assertRaises((ValueError,RunConflict)):
            self.f.event(action='cancel',reason='Do not strand unknown dispatch')

    def test_legacy_recovery_entrypoint_cannot_bypass_new_contract_hold(self):
        self.f.event(action='classify_blocker',event_id='legacy-hold',stage='evidence_assembler',
            lease_id=self.f.state['lease_id'],blocker=dict(id='unresolved',category='unsupported_contract',
                owner='Lead',reason='Unresolved facts',remediation='Correct evidence',
                completion_criteria='Independent verification',evidence=[self.f.dep]))
        with self.assertRaises((ValueError,RunConflict)):
            self.f.event(action='recover_output',stage='evidence_assembler',lease_id=self.f.state['lease_id'],
                         worker_stopped=True,reason='Legacy path cannot bypass blocker')

    def test_corrupt_original_or_analytical_blocker_cannot_recover(self):
        # An operational classification cannot erase an analytical failure.
        self.f.event(action='classify_blocker',event_id='finding',stage='evidence_assembler',
                     lease_id=self.f.state['lease_id'],blocker=dict(id='finding',category='analytical_validation',
                     owner='Independent lead',reason='Unresolved material claim',remediation='Correct factual support',
                     completion_criteria='Matching independent verification',evidence=[self.f.dep]))
        result=self.run_adapter(host=self.host)
        self.assertEqual(result['status'],'held');self.assertEqual(self.host.calls,[])
        self.f.archive.path('TEST','run','raw.json').write_bytes(b'changed')
        result=self.run_adapter(host=self.host)
        self.assertEqual(result['status'],'held');self.assertEqual(self.host.calls,[])

    def test_competing_helpers_cannot_both_deliver_the_same_recovery(self):
        from tools.review_orchestrator import orchestrate
        raced=[False]
        def interleave(path,body=None):
            if body and body.get('action')=='recovery_dispatch' and not raced[0]:
                raced[0]=True
                winner=self.run_adapter(host=self.host)
                self.assertEqual(winner['status'],'dispatched')
            return self.request(path,body)
        loser=orchestrate('run',interleave,host=self.host)
        self.assertEqual(loser['status'],'held')
        self.assertEqual(len(self.host.calls),1)

    def test_lost_commit_response_never_dispatches_and_limits_reject_bad_values(self):
        from tools.review_orchestrator import orchestrate
        def lose(path,body=None):
            result=self.request(path,body)
            if body and body.get('action')=='recovery_dispatch':raise TimeoutError('Lost response after commit')
            return result
        result=orchestrate('run',lose,host=self.host)
        self.assertEqual(result['status'],'held');self.assertEqual(self.host.calls,[])
        result=self.run_adapter(host=self.host)
        self.assertEqual(result['status'],'held');self.assertEqual(self.host.calls,[])
        for value in (0,4,True):
            with self.assertRaises(ValueError):self.run_adapter(host=self.host,max_dispatches=value)


class Host:
    def __init__(self,test):self.test=test;self.calls=[];self.fault=None;self.lose_ack=False
    def status(self,b):
        if self.fault=='wrong-binding':b=dict(b,agent_id='other')
        return dict(receipt_source='host_controller',binding=b,host_agent_id=b['agent_id'],
                    state='running' if self.fault=='running' else 'stopped',host_event_id='stop-original')
    def resume_validation(self,dispatch_id,assignment):
        # The complete originals and all dependency bytes must reach the host.
        for pin in assignment['contract']['dependencies']+assignment['bundle']['files']:
            raw=self.test.f.archive.read('TEST','run',pin['path'])[0]
            self.test.assertEqual(assignment['originals'][pin['path']],raw)
        self.test.assertIn(b'Explicit bounded review continuation',assignment['operational_policy'])
        self.calls.append(dispatch_id)
        if self.lose_ack:raise TimeoutError('Host accepted but response lost')
        return dict(receipt_source='host_controller',binding=assignment['binding'],dispatch_id=dispatch_id,
                    status='accepted',host_event_id='accept-validation',validator_host_id='actual-new-validator')

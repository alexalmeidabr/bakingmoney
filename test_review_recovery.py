import base64
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from evaluation_archive import EvaluationArchive
from review_runs import ReviewRunStore, RunConflict
from agentic_review_provenance import canonical_hash
import recovery_test_support as support


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.archive = EvaluationArchive(self.root / 'archive')
        self.store = ReviewRunStore(self.root / 'ops.db', archive=self.archive)
        self.methodology,self.method_refs=support.methods(self.root)
        self.store.create('TEST', 1, self.methodology, run_id='run', save_required=False)
        self.archive.create('TEST', 'run', 1, '2026-12-25T00:00:00Z', self.methodology)
        for pin in self.method_refs:self.upload(pin['path'],(self.root/pin['path']).read_bytes())
        self.event(action='start', stage='evidence_assembler', agent_id='actual-author', input_hash=canonical_hash({'full':'input'}))
        self.state = self.store.get('run')['stages']['evidence_assembler']
        self.dep = self.upload('input.json', b'{"full":"input"}')
        self.outputs = [dict(path=p, kind=k) for p,k in [('raw.json','output'),
            ('sources.json','source_receipt'), ('handoff.json','handoff')]]

    def event(self, **body):
        if body.get('action')=='output_contract':
            body['dependencies']=body.get('dependencies',[])+[p for p in self.method_refs if p['path'] not in {x['path'] for x in body.get('dependencies',[])}]
        body.setdefault('expected_revision', self.store.get('run')['revision'])
        return self.store.update('run', body)

    def upload(self, path, raw):
        pin = dict(path=path, sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
        self.archive.upload('TEST','run',path,pin['sha256'],len(raw),0,base64.b64encode(raw).decode())
        return pin

    def contract(self):
        # A registered contract alone is never a completed output or analytical gate.
        return self.event(action='output_contract',stage='evidence_assembler',
            lease_id=self.state['lease_id'], dependencies=[self.dep], outputs=self.outputs)

    def bundle(self):
        from review_recovery import binding, validate_archive_event
        run = self.store.get('run')
        files = [self.upload(x['path'], json.dumps({'original':x['path']}).encode()) for x in self.outputs]
        manifest = dict(version='review_output_bundle_v1', binding=binding(run,'evidence_assembler'),
            contract=run['stages']['evidence_assembler']['output_contract'], files=files)
        pin = self.upload('bundle.json',json.dumps(manifest).encode())
        e = dict(action='output_bundle',stage='evidence_assembler',lease_id=self.state['lease_id'],manifest=pin)
        validate_archive_event(self.archive,run,e)
        self.event(**e)
        return files,pin

    def plan(self):
        from review_recovery import recovery_plan
        return recovery_plan(self.archive,self.store.get('run'))

    def test_complete_bundle_survives_original_workspace_loss_without_dispatch_or_gate_completion(self):
        self.contract(); files,pin=self.bundle()
        self.event(action='block',stage='evidence_assembler',lease_id=self.state['lease_id'],
            failure_kind='infrastructure_interruption',message='Host disconnected; 45s recovery timed out')
        # New objects have only the durable archive and journal, no author workspace.
        self.archive=EvaluationArchive(self.root/'archive'); self.store=ReviewRunStore(self.root/'ops.db',archive=self.archive)
        p=self.plan()['stages']['evidence_assembler']
        self.assertEqual(p['output_state'],'bundle_verified')
        self.assertEqual(p['next_action'],'resume_validation')
        self.assertEqual(p['analytical_gate'],'blocked')
        self.assertEqual(p['manifest'],pin)
        self.assertEqual([self.archive.read('TEST','run',f['path'])[1]['sha256'] for f in files], [f['sha256'] for f in files])
        e=dict(action='recover_output',stage='evidence_assembler',lease_id=self.state['lease_id'],
            worker_stopped=True,reason='Fresh session verified exact archive')
        from review_recovery import validate_archive_event
        validate_archive_event(self.archive,self.store.get('run'),e)
        r=self.event(**e)
        self.assertEqual(r['stages']['evidence_assembler']['attempt'],1)
        self.assertEqual(r['stages']['evidence_assembler']['status'],'running')
        with self.assertRaises(RunConflict): self.event(**e)
        self.assertEqual(r['stages']['evidence_preflight']['status'],'pending')

    def test_same_journal_verified_bundle_recovery_excludes_outage_without_resetting_runtime(self):
        start = self.state['started_at']
        now = [start + 10]
        self.store.clock = lambda: now[0]
        self.contract(); self.bundle()
        now[0] = start + 50
        self.event(action='block', stage='evidence_assembler', lease_id=self.state['lease_id'],
            failure_kind='infrastructure_interruption', message='Fixture executor stopped')
        now[0] = start + 1000
        self.assertAlmostEqual(self.store.get('run')['execution_elapsed_seconds'], 50)
        from review_recovery import validate_archive_event
        event = dict(action='recover_output', stage='evidence_assembler', lease_id=self.state['lease_id'],
                     worker_stopped=True, reason='Exact durable originals independently verified')
        validate_archive_event(self.archive, self.store.get('run'), event)
        self.event(**event)
        now[0] = start + 1020
        result = self.store.get('run')
        self.assertEqual(result['id'], 'run')
        self.assertEqual(result['stages']['evidence_assembler']['attempt'], 1)
        self.assertAlmostEqual(result['execution_elapsed_seconds'], 70)
        self.assertAlmostEqual(result['execution_excluded_seconds'], 950)
        self.assertEqual(result['execution_started_at'], start)
        self.assertEqual(result['stages']['evidence_preflight']['status'], 'pending')

    def test_partial_and_empty_outputs_are_not_completed_bundles(self):
        self.contract()
        p=self.plan()['stages']['evidence_assembler']
        self.assertEqual(p['output_state'],'no_output')
        self.upload('raw.json',b'{}')
        p=self.plan()['stages']['evidence_assembler']
        self.assertEqual(p['output_state'],'files_preserved')
        self.assertEqual(set(p['missing_files']),{'sources.json','handoff.json'})
        with self.assertRaises((RunConflict,ValueError)):
            self.event(action='complete',stage='evidence_assembler',lease_id=self.state['lease_id'],artifacts=[self.dep])

    def test_corrupt_archive_and_changed_dependency_cannot_be_recovered(self):
        self.contract(); self.bundle()
        self.archive.path('TEST','run','raw.json').write_bytes(b'changed')
        p=self.plan()['stages']['evidence_assembler']
        self.assertEqual(p['output_state'],'unverifiable')
        self.assertIn('raw.json',p['invalid_files'])
        self.assertNotEqual(p['next_action'],'resume_validation')

    def test_inputs_cannot_be_rebound_and_old_contracts_remain_historical(self):
        self.contract(); self.bundle()
        with self.assertRaises((ValueError,RunConflict)):
            self.event(action='output_contract',stage='evidence_assembler',lease_id=self.state['lease_id'],
                dependencies=[],outputs=self.outputs)
        self.event(action='invalidate',stage='evidence_assembler',new_input_hash='c'*64,
            worker_stopped=True,reason='Actual changed complete input')
        self.assertEqual(self.plan()['stages']['evidence_assembler']['output_state'],'untracked')
        history=self.store.get('run')['stage_history']
        self.assertIn('output_contract',history[0]['state'])

    def test_duplicate_checkpoint_is_idempotent_but_conflicts_rejected(self):
        self.contract(); files,pin=self.bundle()
        before=self.store.get('run')['stages']['evidence_assembler']['output_bundle']
        self.event(action='output_bundle',stage='evidence_assembler',lease_id=self.state['lease_id'],manifest=pin)
        self.assertEqual(before,self.store.get('run')['stages']['evidence_assembler']['output_bundle'])
        with self.assertRaises((ValueError,RunConflict)):
            self.event(action='output_bundle',stage='evidence_assembler',lease_id=self.state['lease_id'],manifest=self.dep)

    def test_failure_classification_does_not_infer_stall_from_disconnect(self):
        self.contract()
        r=self.event(action='block',stage='evidence_assembler',lease_id=self.state['lease_id'],
            failure_kind='infrastructure_interruption',message='Transport disconnected')
        f=r['stages']['evidence_assembler']['failure']
        self.assertEqual(f['kind'],'infrastructure_interruption')
        self.assertEqual(f['last_progress_at'],self.state['progress_at'])
        self.assertGreaterEqual(f['elapsed_seconds'],0)
        self.assertEqual(self.plan()['stages']['evidence_assembler']['failure'],f)

    def test_interruption_during_archive_manifest_commit_can_reconcile_exact_file(self):
        self.contract()
        import evaluation_archive
        real=evaluation_archive.atomic_json
        def loss(path,data):
            if 'raw.json' in data.get('files',{}): raise OSError('synthetic host loss')
            return real(path,data)
        with patch.object(evaluation_archive,'atomic_json',side_effect=loss):
            with self.assertRaises(OSError): self.upload('raw.json',b'original')
        self.assertEqual(self.plan()['stages']['evidence_assembler']['output_state'],'no_output')
        self.upload('raw.json',b'original')
        self.assertEqual(self.plan()['stages']['evidence_assembler']['output_state'],'files_preserved')

    def test_followup_activity_originals_use_the_same_durable_gate(self):
        self.event(action='activity',activity=dict(id='followup',label='Independent follow-up',
            kind='agent',agent_id='actual-followup',input_hash=canonical_hash({'full':'input'}),stage='evidence_assembler',status='running'))
        self.event(action='output_contract',stage='evidence_assembler',activity_id='followup',lease_id='followup',
            dependencies=[self.dep],outputs=self.outputs)
        p=self.plan()['activities']['followup']
        self.assertEqual(p['output_state'],'no_output')
        with self.assertRaises((ValueError,RunConflict)):
            self.event(action='activity',activity=dict(id='followup',status='completed',artifacts=[self.dep]))
        r=self.event(action='activity',failure_kind='infrastructure_interruption',activity=dict(
            id='followup',status='blocked',message='Actual follow-up host disconnected'))
        self.assertEqual(r['activities']['followup']['failure']['kind'],'infrastructure_interruption')

    def test_retired_inputs_and_dependency_corruption_are_not_resume_candidates(self):
        self.contract();self.bundle()
        self.archive.path('TEST','run','input.json').write_bytes(b'changed')
        self.assertEqual(self.plan()['stages']['evidence_assembler']['output_state'],'unverifiable')

    def test_checksum_mismatch_never_registers_a_file(self):
        self.contract()
        with self.assertRaises(ValueError):
            self.archive.upload('TEST','run','raw.json','f'*64,2,0,base64.b64encode(b'{}').decode())
        self.assertEqual(self.plan()['stages']['evidence_assembler']['output_state'],'no_output')

    def test_output_names_are_owned_across_parallel_and_historical_invocations(self):
        self.contract()
        r=self.event(action='start',stage='omission_auditor',agent_id='other-author',input_hash=canonical_hash({'full':'input'}))
        other=r['stages']['omission_auditor']
        with self.assertRaises((ValueError,RunConflict)):
            self.event(action='output_contract',stage='omission_auditor',lease_id=other['lease_id'],dependencies=[self.dep],outputs=self.outputs)
        self.event(action='block',stage='evidence_assembler',lease_id=self.state['lease_id'],failure_kind='missing_artifacts',message='No originals')
        self.event(action='retry',stage='evidence_assembler',worker_stopped=True,reason='Confirmed old host stopped')
        r=self.event(action='start',stage='evidence_assembler',agent_id='new-host',input_hash=canonical_hash({'full':'input'}))
        with self.assertRaises((ValueError,RunConflict)):
            self.event(action='output_contract',stage='evidence_assembler',lease_id=r['stages']['evidence_assembler']['lease_id'],dependencies=[self.dep],outputs=self.outputs)

    def test_failed_infrastructure_invocation_can_resume_verified_work(self):
        self.contract();self.bundle()
        self.event(action='fail',stage='evidence_assembler',lease_id=self.state['lease_id'],failure_kind='infrastructure_interruption',message='Disconnected')
        r=self.event(action='recover_output',stage='evidence_assembler',lease_id=self.state['lease_id'],worker_stopped=True,reason='Fresh session verified')
        self.assertEqual(r['stages']['evidence_assembler']['status'],'running')

    def test_consumers_can_depend_on_owned_originals_without_invalidating_producer(self):
        self.contract();files,_=self.bundle()
        r=self.event(action='start',stage='omission_auditor',agent_id='consumer',input_hash=canonical_hash({'full':'input'}))
        self.event(action='output_contract',stage='omission_auditor',lease_id=r['stages']['omission_auditor']['lease_id'],
            dependencies=[self.dep,files[0]],outputs=[dict(path='consumer.json',kind='output'),dict(path='consumer-handoff.json',kind='handoff')])
        self.assertEqual(self.plan()['stages']['evidence_assembler']['output_state'],'bundle_verified')
        self.contract()  # Exact contract reconciliation remains legal after consumers pin it.

    def test_activity_analytical_blocker_cannot_be_reclassified_or_reset(self):
        from review_recovery import binding
        self.event(action='activity',activity=dict(id='follow',label='Follow-up',kind='agent',agent_id='real',
            input_hash=canonical_hash({'full':'input'}),stage='evidence_assembler',status='running'))
        self.event(action='output_contract',stage='evidence_assembler',activity_id='follow',lease_id='follow',dependencies=[self.dep],outputs=self.outputs)
        r=self.store.get('run'); c=r['activities']['follow']['output_contract']
        files=[self.upload(x['path'],b'{}') for x in self.outputs]
        manifest=self.upload('activity-bundle.json',json.dumps(dict(version='review_output_bundle_v1',
            binding=binding(r,'evidence_assembler','follow'),contract=c,files=files)).encode())
        self.event(action='output_bundle',stage='evidence_assembler',activity_id='follow',lease_id='follow',manifest=manifest)
        self.event(action='activity',failure_kind='analytical_validation',activity=dict(id='follow',status='blocked',message='Material economic findings'))
        for event in [dict(action='activity',failure_kind='infrastructure_interruption',activity=dict(id='follow',status='blocked',message='Host later lost')),
                dict(action='activity',activity=dict(id='follow',status='running')),
                dict(action='activity',activity=dict(id='follow',status='completed',artifacts=files)),
                dict(action='recover_output',stage='evidence_assembler',activity_id='follow',lease_id='follow',worker_stopped=True,reason='Retry')]:
            with self.assertRaises((ValueError,RunConflict)): self.event(**event)
        self.assertEqual(self.store.get('run')['activities']['follow']['failure']['kind'],'analytical_validation')

    def test_completed_gate_retained_after_other_worker_host_loss(self):
        self.contract();files,_=self.bundle()
        self.event(action='complete',stage='evidence_assembler',lease_id=self.state['lease_id'],artifacts=files)
        r=self.event(action='start',stage='omission_auditor',agent_id='other',input_hash='e'*64)
        self.event(action='block',stage='omission_auditor',lease_id=r['stages']['omission_auditor']['lease_id'],
            failure_kind='infrastructure_interruption',message='Original host unavailable')
        self.store=ReviewRunStore(self.root/'ops.db',archive=EvaluationArchive(self.root/'archive'))
        p=self.plan()['stages']['evidence_assembler']
        self.assertEqual((p['output_state'],p['analytical_gate'],p['next_action']),('bundle_verified','completed','retain_completed'))
        self.assertEqual(self.store.get('run')['stages']['evidence_assembler']['attempt'],1)

    def test_concurrent_recovery_attempts_do_not_duplicate_invocations(self):
        from concurrent.futures import ThreadPoolExecutor
        self.contract();self.bundle()
        r=self.event(action='block',stage='evidence_assembler',lease_id=self.state['lease_id'],failure_kind='infrastructure_interruption',message='Host lost')
        def resume(i):
            try:
                self.store.update('run',dict(expected_revision=r['revision'],event_id='recovery-'+str(i),action='recover_output',
                    stage='evidence_assembler',lease_id=self.state['lease_id'],worker_stopped=True,reason='Fresh session verified'))
                return 'resumed'
            except RunConflict: return 'conflict'
        with ThreadPoolExecutor(max_workers=2) as pool: outcomes=list(pool.map(resume,[1,2]))
        self.assertEqual(sorted(outcomes),['conflict','resumed'])
        s=self.store.get('run')['stages']['evidence_assembler']
        self.assertEqual(s['attempt'],1);self.assertEqual(len(s['recovery_history']),1)

    def test_chunk_interruption_remains_unusable_until_exact_upload_finishes(self):
        self.contract();raw=b'original bytes';sha=hashlib.sha256(raw).hexdigest()
        self.archive.upload('TEST','run','raw.json',sha,len(raw),0,base64.b64encode(raw[:4]).decode())
        self.assertEqual(self.plan()['stages']['evidence_assembler']['output_state'],'no_output')
        self.archive.upload('TEST','run','raw.json',sha,len(raw),0,base64.b64encode(raw).decode())
        self.assertEqual(self.plan()['stages']['evidence_assembler']['output_state'],'files_preserved')

    def test_failed_infrastructure_can_checkpoint_existing_originals_before_recovery(self):
        from review_recovery import binding
        for activity_id in (None,'finished-author'):
            with self.subTest(activity_id=activity_id):
                t=RecoveryTests();t.setUp()
                try:
                    if activity_id:
                        t.event(action='activity',activity=dict(id=activity_id,label='Finished author',kind='agent',agent_id='actual-author',
                            input_hash=canonical_hash({'full':'input'}),stage='evidence_assembler',status='running'))
                        lease=activity_id
                        t.event(action='output_contract',stage='evidence_assembler',activity_id=activity_id,lease_id=lease,
                            dependencies=[t.dep],outputs=t.outputs)
                    else:
                        t.contract();lease=t.state['lease_id']
                    r=t.store.get('run');s=r['activities'][activity_id] if activity_id else r['stages']['evidence_assembler']
                    files=[t.upload(x['path'],b'{}') for x in t.outputs]
                    manifest=t.upload('ready-bundle.json',json.dumps(dict(version='review_output_bundle_v1',
                        binding=binding(r,'evidence_assembler',activity_id),contract=s['output_contract'],files=files)).encode())
                    if activity_id:
                        t.event(action='activity',failure_kind='infrastructure_interruption',activity=dict(id=activity_id,status='failed',message='Lost host before checkpoint'))
                    else:
                        t.event(action='fail',stage='evidence_assembler',lease_id=lease,failure_kind='infrastructure_interruption',message='Lost host before checkpoint')
                    t.event(action='output_bundle',stage='evidence_assembler',activity_id=activity_id,lease_id=lease,manifest=manifest)
                    after=t.store.get('run');state=after['activities'][activity_id] if activity_id else after['stages']['evidence_assembler']
                    self.assertEqual(state['status'],'failed')
                    self.assertEqual(state['failure']['kind'],'infrastructure_interruption')
                    t.event(action='recover_output',stage='evidence_assembler',activity_id=activity_id,lease_id=lease,
                        worker_stopped=True,reason='Fresh session independently retrieved all originals')
                    r=t.store.get('run');state=r['activities'][activity_id] if activity_id else r['stages']['evidence_assembler']
                    self.assertEqual(state['status'],'running')
                    self.assertEqual(state.get('attempt',1),1)
                    self.assertEqual(r['stages']['evidence_preflight']['status'],'pending')
                finally:t.doCleanups()

    def test_failed_analytical_work_cannot_use_infrastructure_checkpoint_exception(self):
        self.contract();files,manifest=self.bundle()
        self.event(action='fail',stage='evidence_assembler',lease_id=self.state['lease_id'],failure_kind='analytical_validation',message='Unresolved facts')
        with self.assertRaises((ValueError,RunConflict)):
            self.event(action='output_bundle',stage='evidence_assembler',lease_id=self.state['lease_id'],manifest=manifest)
        with self.assertRaises((ValueError,RunConflict)):
            self.event(action='recover_output',stage='evidence_assembler',lease_id=self.state['lease_id'],worker_stopped=True,reason='No bypass')

    def test_contract_claim_waits_for_archive_publication_before_committing(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from evaluation_archive import LOCK
        self.contract()
        r=self.event(action='start',stage='omission_auditor',agent_id='second',input_hash=canonical_hash({'full':'input'}))
        lease=r['stages']['omission_auditor']['lease_id'];started=Event()
        def reserve():
            started.set()
            return self.event(action='output_contract',stage='omission_auditor',lease_id=lease,dependencies=[self.dep],
                outputs=[dict(path='late.json',kind='output'),dict(path='late-handoff.json',kind='handoff')])
        with ThreadPoolExecutor(max_workers=1) as pool:
            with LOCK:
                future=pool.submit(reserve);self.assertTrue(started.wait(1))
                self.upload('late.json',b'{"already":"published"}')
                self.assertFalse(future.done())
            with self.assertRaises(ValueError):future.result(timeout=3)
        self.assertNotIn('output_contract',self.store.get('run')['stages']['omission_auditor'])

if __name__=='__main__': unittest.main()

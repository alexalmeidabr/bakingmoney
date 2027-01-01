"""Synthetic legacy invocations only; never reads a live company database."""
import base64
import copy
import hashlib
import importlib
import importlib.util
import json
import unittest
from unittest.mock import patch

import review_preparation as prepare
from agentic_review_provenance import canonical_hash
from evaluation_archive import EvaluationArchive
from review_recovery import binding, recovery_plan
from review_runs import ReviewRunStore, RunConflict
from test_review_handoffs import _ReviewFiles


OLD_FEATURES = ('challenge_reviews_v1', 'company_review_history_v1',
                'review_preparation_v1', 'review_measurements_v1')


class LegacyHandoffTests(_ReviewFiles, unittest.TestCase):
    def historical_dispatch(self):
        requirements=json.loads((self.root/'requirements.json').read_bytes())
        capabilities=json.loads((self.root/'observed-capabilities.json').read_bytes())
        requirements['required_features']=list(OLD_FEATURES)
        capabilities['features']=list(OLD_FEATURES)
        requirements.pop('legacy_output_recovery_version',None)
        capabilities.pop('legacy_output_recovery_version',None)
        self.plan['requirements']=self.file('requirements.json',requirements)
        self.plan['capabilities']=self.file('observed-capabilities.json',capabilities)
        with (patch.object(prepare, 'FEATURES', OLD_FEATURES),
              patch.object(prepare, 'check_startup', prepare._recorded_startup)):
            saved=self.dispatch()
        return self.file('original-dispatch.json',saved)

    def test_historical_handoff_rechecks_frozen_features_without_repinning_or_allowing_new_dispatch(self):
        dispatch=self.historical_dispatch()
        originals=[self.file('scenario_a.json',{'original':1}),
                   self.file('scenario_a_financials.json',{'cash':13})]
        before={p.name:p.read_bytes() for p in self.root.iterdir()}
        try:
            result=prepare.handoff_report(self.root,dict(version='review_handoff_v1',dispatch=dispatch,outputs=originals))
        except ValueError as exc:
            self.fail('Frozen historical dispatch must remain readable after feature adoption: '+str(exc))
        self.assertEqual(result['input_hash'],canonical_hash({'symbol':'TEST','unexpected_findings':['retain this'],'base':{'cash':13}}))
        self.assertEqual(result['status'],'files_ready_for_role_validation')
        self.assertFalse(result['stage_completion_permitted'])
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.root.iterdir()})
        with self.assertRaises(ValueError): self.dispatch()
        (self.root/'full-input.json').write_text('{}')
        with self.assertRaises(ValueError):
            prepare.handoff_report(self.root,dict(version='review_handoff_v1',dispatch=dispatch,outputs=originals))


class LegacyRecoveryTests(_ReviewFiles, unittest.TestCase):
    historical_dispatch=LegacyHandoffTests.historical_dispatch
    def setUp(self):
        super().setUp()
        self.plan['role']='evidence_assembler'
        self.plan['contracts']=[self.raw_file('work-review-preflight.md',(self.repo/'docs/work-review-preflight.md').read_bytes())]
        self.plan['outputs']=[dict(path='original.json',format='json')]
        self.dispatch_pin=self.historical_dispatch()
        self.original=self.file('original.json',{'original':'independent author output'})
        self.extra=self.file('source-receipt.json',{'source':'original retrieval observation'})
        self.handoff=self.file('checked-handoff.json',prepare.handoff_report(self.root,
            dict(version='review_handoff_v1',dispatch=self.dispatch_pin,outputs=[self.original,self.extra])))
        saved=json.loads((self.root/'original-dispatch.json').read_bytes())
        self.methodology=saved['methodology_hashes']
        self.archive=EvaluationArchive(self.root/'archive')
        self.store=ReviewRunStore(self.root/'ops.db',archive=self.archive)
        self.store.create('TEST',1,self.methodology,run_id='TEST_review',save_required=False)
        self.archive.create('TEST','TEST_review',1,'2026-12-25T00:00:00Z',self.methodology)
        self.event(action='start',stage='evidence_assembler',agent_id='original-host',input_hash=saved['input_hash'])
        self.state=self.store.get('TEST_review')['stages']['evidence_assembler']
        self.event(action='progress',stage='evidence_assembler',lease_id=self.state['lease_id'],message='Original written; validation underway')
        self.event(action='block',stage='evidence_assembler',lease_id=self.state['lease_id'],message='Original executor disconnected')
        self.identity=binding(self.store.get('TEST_review'),'evidence_assembler')
        self.deps=saved['files']+[self.dispatch_pin]
        for pin in self.deps+[self.original,self.extra,self.handoff]:self.upload(pin)
        self.host=self.file('original-host-terminal.json',dict(receipt_source='host_controller',
            host_event_id='original-terminal-1',host_agent_id='original-host',state='completed',binding=self.identity))
        self.upload(self.host)
        self.manifest_data=dict(version='review_legacy_output_v1',binding=self.identity,
            dispatch=self.dispatch_pin,dependencies=self.deps,files=[self.original,self.extra,self.handoff],
            handoff=self.handoff,host_receipt=self.host)
        self.manifest=self.file('legacy-validation.json',self.manifest_data);self.upload(self.manifest)

    def event(self,**body):
        body.setdefault('expected_revision',self.store.get('TEST_review')['revision'])
        return self.store.update('TEST_review',body)

    def upload(self,pin):
        self.archive.upload('TEST','TEST_review',pin['path'],pin['sha256'],pin['bytes'],0,
            base64.b64encode((self.root/pin['path']).read_bytes()).decode())

    def module(self):
        self.assertIsNotNone(importlib.util.find_spec('legacy_review_recovery'),
                             'Explicit validation-only legacy recovery is missing')
        return importlib.import_module('legacy_review_recovery')

    def request(self,**changes):
        return dict(action='recover_legacy_output',stage='evidence_assembler',lease_id=self.state['lease_id'],
            event_id='recover-original-1',worker_stopped=True,failure_kind='infrastructure_interruption',
            reason='Independent administrator verified original terminal host evidence and complete originals',
            manifest=self.manifest,**changes)

    def approve(self,event=None):
        return self.module().approve(self.store,'TEST_review','evidence_assembler',event or self.request(),'local-review-admin')

    def test_resume_reuses_same_invocation_and_budget_then_requires_separate_full_completion(self):
        self.approve();before=self.store.get('TEST_review');old=copy.deepcopy(before['stages']['evidence_assembler'])
        e=self.request();e['expected_revision']=before['revision'];r=self.store.update('TEST_review',e)
        s=r['stages']['evidence_assembler']
        self.assertEqual(s['status'],'running')
        for k in ['attempt','lease_id','agent_id','input_hash','started_at']:
            self.assertEqual(s[k],old[k])
        self.assertEqual(r['input_hashes'],before['input_hashes'])
        self.assertNotIn('output_contract',s);self.assertNotIn('output_bundle',s)
        self.assertNotIn('reservation',s);self.assertEqual(s['attempt'],1)
        self.assertEqual(s['legacy_output_recovery']['prior_state'],{k:v for k,v in old.items() if k!='health'})
        self.assertEqual(self.store.update('TEST_review',e)['revision'],r['revision'])
        self.assertEqual(recovery_plan(self.archive,r)['stages']['evidence_assembler']['output_state'],'legacy_originals_verified')
        with self.assertRaises(ValueError):
            self.event(action='complete',stage='evidence_assembler',lease_id=s['lease_id'],artifacts=[self.original])
        done=self.event(action='complete',stage='evidence_assembler',lease_id=s['lease_id'],
                        artifacts=[self.original,self.extra,self.handoff,self.manifest],message='Separate substantive role validation completed')
        self.assertEqual(done['stages']['evidence_assembler']['status'],'completed')
        self.assertEqual(done['stages']['scenario_a']['attempt'],0)
        self.assertEqual(done['stages']['save']['status'],'pending')

    def test_uploaded_host_json_cannot_approve_itself_through_http_event(self):
        self.module();before=self.store.get('TEST_review')
        with self.assertRaises(ValueError):self.event(**self.request())
        self.assertEqual(self.store.get('TEST_review')['revision'],before['revision'])

    def test_second_interruption_resumes_same_legacy_checkpoint_without_rewriting_original_history(self):
        self.approve();self.event(**self.request())
        original=copy.deepcopy(self.store.get('TEST_review')['stages']['evidence_assembler']['legacy_output_recovery'])
        self.event(action='block',stage='evidence_assembler',lease_id=self.state['lease_id'],
                   failure_kind='infrastructure_interruption',message='Validation coordinator interrupted again')
        e=self.request();e['event_id']='recover-original-validation-2'
        try:r=self.event(**e)
        except ValueError as exc:self.fail('A complete immutable legacy checkpoint must remain recoverable: '+str(exc))
        state=r['stages']['evidence_assembler'];checkpoint=state['legacy_output_recovery']
        self.assertEqual(state['status'],'running');self.assertEqual(state['attempt'],1)
        self.assertEqual(checkpoint['prior_state'],original['prior_state'])
        self.assertEqual(checkpoint['manifest'],original['manifest'])
        self.assertEqual(len(checkpoint['validation_resumptions']),1)

    def test_unknown_wrong_or_coordinator_host_receipts_never_authorize_resume(self):
        for changes in [{'state':'not_found'},{'state':'running'},{'receipt_source':'coordinator'},
                        {'host_agent_id':'other-host'},{'binding':dict(self.identity,attempt=2)},
                        {'activation_state':'never_activated'}]:
            with self.subTest(changes=changes):
                x=json.loads((self.root/'original-host-terminal.json').read_bytes());x.update(changes)
                self.host=self.file('bad-host-'+str(len(json.dumps(changes)))+'.json',x)
                # Unique immutable names in each subtest.
                self.host['path']='bad-host-'+hashlib.sha256(json.dumps(changes).encode()).hexdigest()+'.json'
                (self.root/self.host['path']).write_bytes(json.dumps(x,ensure_ascii=False).encode());self.upload(self.host)
                m=dict(self.manifest_data,host_receipt=self.host);p=self.file('bad-manifest-'+self.host['sha256']+'.json',m);self.upload(p)
                e=self.request();e['manifest']=p
                with self.assertRaises(ValueError):self.approve(e)

    def test_tampered_binding_missing_companion_and_changed_input_are_rejected(self):
        variants=[dict(self.manifest_data,binding=dict(self.identity,lease_id='obsolete')),
                  dict(self.manifest_data,files=[self.original,self.handoff]),
                  dict(self.manifest_data,dependencies=[p for p in self.deps if p['path']!='full-input.json'])]
        for i,m in enumerate(variants):
            p=self.file('invalid-manifest-'+str(i)+'.json',m);self.upload(p);e=self.request();e['manifest']=p
            with self.subTest(i=i),self.assertRaises(ValueError):self.approve(e)

    def test_analytical_blocker_and_modern_invocations_cannot_use_legacy_recovery(self):
        self.module()
        # Test fixture changes are confined to disposable operations state.
        for extra in [{'failure':{'kind':'analytical_validation'}},{'reservation':{'phase':'activation_committed'}}]:
            with self.subTest(extra=extra):
                run=self.store.get('TEST_review');original=copy.deepcopy(run)
                run['stages']['evidence_assembler'].update(extra)
                with self.store.connect() as c:c.execute('UPDATE work_review_runs SET data=? WHERE id=?',(json.dumps(run),'TEST_review'))
                with self.assertRaises(ValueError):self.approve()
                with self.store.connect() as c:c.execute('UPDATE work_review_runs SET data=? WHERE id=?',(json.dumps(original),'TEST_review'))

    def test_approval_is_immutable_and_requires_positive_worker_stopped_confirmation(self):
        a=self.approve();self.assertEqual(a,self.approve())
        e=self.request();e['worker_stopped']=False
        with self.assertRaises(ValueError):self.event(**e)
        e=self.request();e['reason']='Changed local approval story'
        with self.assertRaises(ValueError):self.approve(e)

    def test_archive_corruption_after_local_approval_never_reopens_a_stage(self):
        self.approve();before=self.store.get('TEST_review')
        # Deliberate corruption of a disposable managed original, not live data.
        path=self.archive.root/'TEST'/'TEST_review'/'original.json'
        path.write_text('corrupt')
        with self.assertRaises(ValueError):self.event(**self.request())
        self.assertEqual(self.store.get('TEST_review')['revision'],before['revision'])
        self.assertEqual(self.store.get('TEST_review')['stages']['evidence_assembler']['status'],'blocked')

    def test_changed_context_and_stale_event_cannot_migrate_pins_or_retry(self):
        self.approve();before=self.store.get('TEST_review')
        event=self.request();event['input_hashes']=dict(self.methodology,context='f'*64)
        with self.assertRaises(ValueError):self.event(**event)
        event=self.request();event['expected_revision']=before['revision']-1
        with self.assertRaises(RunConflict):self.store.update('TEST_review',event)
        self.assertEqual(self.store.get('TEST_review')['input_hashes'],before['input_hashes'])

    def test_new_dispatch_cannot_skip_durable_contracts_and_call_it_legacy(self):
        from work_review_preflight import capabilities, FEATURES
        caps=capabilities();req={k:v for k,v in caps.items() if k.endswith('_version') or k=='methodology_hashes'}
        req['required_features']=list(FEATURES)
        plan=dict(self.plan,requirements=self.file('modern-requirements.json',req),
                  capabilities=self.file('modern-capabilities.json',caps))
        report=self.dispatch(plan);dispatch=self.file('modern-dispatch.json',report)
        handoff=self.file('modern-handoff.json',prepare.handoff_report(self.root,
            dict(version='review_handoff_v1',dispatch=dispatch,outputs=[self.original,self.extra])))
        deps=report['files']+[dispatch]
        for p in deps+[handoff]:self.upload(p)
        manifest=self.file('not-a-legacy-manifest.json',dict(self.manifest_data,
            dispatch=dispatch,dependencies=deps,files=[self.original,self.extra,handoff],handoff=handoff))
        self.upload(manifest);e=self.request();e['manifest']=manifest
        with self.assertRaises(ValueError):self.approve(e)

    def test_legacy_manifest_helper_preserves_originals_without_journal_mutation(self):
        from tools import review_recovery as helper
        self.assertTrue(callable(getattr(helper,'legacy_manifest',None)),
                        'Explicit helper for existing original-file manifests is missing')
        before=self.store.get('TEST_review')
        prefix='/api/evaluations/TEST/TEST_review'
        def request(path,body=None):
            if path=='/api/review-runs/TEST_review':return {'run':self.store.get('TEST_review')}
            if path==prefix:return {'evaluation':self.archive.get('TEST','TEST_review')}
            if path==prefix+'/files' and body is not None:
                return self.archive.upload('TEST','TEST_review',body['path'],body['sha256'],body['total_bytes'],
                                           body['offset'],body['content_base64'],body.get('role','other'))
            if path.startswith(prefix+'/files/') and body is None:
                from urllib.parse import urlsplit,parse_qs
                u=urlsplit(path);q=parse_qs(u.query);name=u.path.rsplit('/',1)[1]
                raw,pin=self.archive.read('TEST','TEST_review',name);offset=int(q['offset'][0]);limit=int(q['limit'][0]);chunk=raw[offset:offset+limit]
                return dict(pin,offset=offset,content_base64=base64.b64encode(chunk).decode(),
                            next_offset=offset+len(chunk),complete=offset+len(chunk)==len(raw))
            self.fail('Legacy preservation attempted an unrelated or journal mutation: '+path)
        plan=dict(self.manifest_data,version='review_legacy_archive_plan_v1')
        result=helper.legacy_manifest(plan,self.root,request)
        self.assertEqual(result['status'],'legacy_originals_preserved')
        self.assertEqual(self.store.get('TEST_review')['revision'],before['revision'])
        raw,_=self.archive.read('TEST','TEST_review',result['manifest']['path'])
        self.assertEqual(json.loads(raw),self.manifest_data)


if __name__=='__main__':unittest.main()

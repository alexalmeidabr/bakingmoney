"""Real validators/commits with temporary DBs and synthetic author artifacts only."""
import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import unittest

import test_agent_scenario_submission as fixtures
import web_server as web
from agentic_review_provenance import canonical_hash, blind_reviewer_input
from economic_assets_test_support import upgrade, refresh, unfunded_transfer_cycle
from economic_contract_compatibility import ACTION, FEATURE, REVALIDATE, policy_bytes, marker
from key_variable_review_preflight import review_key_variable_packet
from review_runs import ReviewRunStore, STAGES
from review_reservations import AUTHOR_STAGES
from review_recovery import binding
from work_review_preflight import capabilities


def released_methods(root):
    pins = capabilities()['methodology_hashes']
    refs = []
    for name, digest in pins.items():
        path = Path(__file__).parent / 'docs' / name
        if not path.exists():
            path = path.parent / 'methodology' / name
        raw = path.read_bytes()
        (root / name).write_bytes(raw)
        refs.append(dict(path=name, sha256=digest, bytes=len(raw)))
    return pins, refs


class CompatibleSubmissionTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.AgentScenarioSubmissionTests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.p=upgrade(self.f.v2_payload(),self.f.conn);self.p['dry_run']=True
        self.root=Path(self.f.temp.name);self.archive=web.evaluation_archive()
        self.pins,self.refs=released_methods(self.root)
        self.pins['research_cutoff']=canonical_hash('synthetic fixed cutoff')
        self.store=ReviewRunStore(web.operational_db_path(),archive=self.archive,unsaved_validator=web.validate_review_unsaved)
        self.store.create('TEST',self.f.version_id,self.pins,run_id='compatible',
            save_required=self._testMethodName!='test_read_only_completed_dry_run_cannot_save')
        self.archive.create('TEST','compatible',self.f.version_id,'2026-11-30T00:00:00Z',self.pins)
        for pin in self.refs:self.upload(pin['path'],(self.root/pin['path']).read_bytes())
        self.document=self.upload('economic-v2-policy.md',policy_bytes())
        self.manifest=self.upload('adoption.json',dict(version=FEATURE,run_id='compatible',base_version_id=self.f.version_id,
            input_hashes=self.pins,from_version='economic_review_v1',to_version='economic_review_v2',document=self.document,
            reason='Explicit synthetic adoption with unchanged pins and full gates',revalidation_stages=list(REVALIDATE)))
        run=self.event(ACTION,manifest=self.manifest)
        self.p.update(work_review_run_id='compatible',economic_contract_adoption=marker(run))
        self.p['economic_review']['methodology_hashes']={k:self.pins[k] for k in self.p['economic_review']['methodology_hashes']}
        refresh(self.p,self.f.conn)
        self.counter=0

    def upload(self,name,value,identity=None):
        raw=value if isinstance(value,bytes) else json.dumps(value,ensure_ascii=False).encode()
        pin=dict(path=name,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        for offset in range(0,len(raw),1048576):
            self.archive.upload('TEST','compatible',name,pin['sha256'],len(raw),offset,
                base64.b64encode(raw[offset:offset+1048576]).decode(),role='audit')
        original,_=self.archive.read('TEST','compatible',name);self.assertEqual(original,raw)
        return pin

    def event(self,action,**kw):
        run=self.store.get('compatible')
        return self.store.update('compatible',dict(event_id=action+'-'+str(run['revision']),expected_revision=run['revision'],action=action,**kw))

    def start(self,stage,input,agent,outputs):
        if stage in AUTHOR_STAGES:
            run=self.event('reserve',stage=stage,input_hash=canonical_hash(input),agent_id=agent)
        else:run=self.event('start',stage=stage,input_hash=canonical_hash(input),agent_id=agent)
        lease=run['stages'][stage]['lease_id'];self.counter+=1
        dependencies=[*self.refs,self.document,self.manifest,self.upload(stage+'-input-'+str(self.counter)+'.json',input)]
        run=self.event('output_contract',stage=stage,lease_id=lease,dependencies=dependencies,
            outputs=[dict(path=name,kind='handoff' if 'handoff' in name else 'output') for name in outputs])
        if stage in AUTHOR_STAGES:run=self.event('activate',stage=stage,lease_id=lease,activation_id='activate-'+stage)
        return run

    def finish(self,stage,outputs):
        run=self.store.get('compatible');state=run['stages'][stage]
        files=[self.upload(name,value) for name,value in outputs.items()]
        bundle=dict(version='review_output_bundle_v1',binding=binding(run,stage),contract=state['output_contract'],files=files)
        manifest=self.upload(stage+'-bundle.json',bundle)
        self.event('output_bundle',stage=stage,lease_id=state['lease_id'],manifest=manifest)
        return self.event('complete',stage=stage,lease_id=state['lease_id'],artifacts=files)

    def ready_models(self):
        proof=self.p['review_provenance']
        saved=self.f.conn.execute('SELECT id,variable_text,variable_type,driver_category FROM analysis_version_key_variables WHERE analysis_version_id=? ORDER BY id',(self.f.version_id,)).fetchall()
        blind=blind_reviewer_input('TEST',self.f.version_id,self.p['core_evidence_pack'],self.p['key_variable_review_packet']['base_case'],saved)
        common=dict(core_evidence_pack=self.p['core_evidence_pack'],key_variables=self.p['key_variables'],removed_variables=[],
            base_case=self.p['key_variable_review_packet']['base_case'],asset_inventory=self.p['economic_review']['asset_inventory'],economic_contract_adoption=self.p['economic_contract_adoption'])
        roles=dict(variable_evidence='evidence',variable_challenger='challenger',variable_impact='financial_impact')
        for stage in STAGES:
            if stage=='scenario_validation':break
            data={'synthetic_role':stage};input=data;agent='fixture-'+stage
            if stage in roles:
                data=next(r for r in proof['reviewers'] if r['role']==roles[stage]);input=blind;agent=data['run_id']
            elif stage=='lead':
                data=dict(final_set_hash=proof['final_set_hash'],key_variables=self.p['key_variables'],removed_variables=[])
            elif stage=='variables_preflight':
                packet=self.p['key_variable_review_packet'];input=packet
                data=dict(request=packet,response=review_key_variable_packet(packet,saved_variable_ids=[x['id'] for x in saved]))
            extra={}
            if stage.startswith('scenario_'):
                i=ord(stage[-1])-ord('a');data=self.p['scenario_runs'][i];input=common;agent=proof['scenario_agents'][i]['run_id']
                extra[stage+'-model.json']=self.p['economic_review']['scenario_models'][i]
            outputs={stage+'-output.json':data,stage+'-handoff.json':{'synthetic_complete':stage},**extra}
            self.start(stage,input,agent,outputs);self.finish(stage,outputs)

    def start_validation(self):
        self.start('scenario_validation',self.p,'fixture-final-validator',
            ['final-request.json','dry-run-receipt.json','validation-handoff.json'])

    def final_dry_run(self):
        self.ready_models()
        result=web.submit_agent_scenarios(self.f.conn,'TEST',self.p,economic_context_only=True)
        self.assertEqual(result['status'],'economic_context_only');self.assertFalse(result['save_permitted'])
        self.assertEqual(result['economic_review_context'],self.p['economic_review']['context'])
        self.start_validation()
        result=web.submit_agent_scenarios(self.f.conn,'TEST',self.p)
        self.assertTrue(result['dry_run'])
        self.finish('scenario_validation',{'final-request.json':self.p,'dry-run-receipt.json':result,'validation-handoff.json':{'complete':True}})
        return result

    def test_supervised_v2_context_accepts_the_same_nested_lineage_as_scenario_dispatch(self):
        from economic_contract_compatibility import check_submission
        from work_supervisor import VERSION
        finish = self.finish
        def nested(stage, outputs):
            if stage == 'lead':
                outputs['lead-output.json'] = dict(review_provenance=dict(lead=outputs['lead-output.json']))
            return finish(stage, outputs)
        self.finish = nested
        self.ready_models()
        run = self.store.get('compatible')
        check_submission(dict(run, supervisor_version=VERSION), self.p, self.archive, context_only=True)
        # The legacy contract still requires its original unwrapped format.
        with self.assertRaisesRegex(ValueError, 'lineage'):
            check_submission(run, self.p, self.archive, context_only=True)

    def test_supervised_v2_validation_requires_space_for_both_originals(self):
        from review_recovery import validate_archive_event
        from work_supervisor import VERSION
        self.ready_models()
        stage = 'scenario_validation'
        run = self.event('start', stage=stage, input_hash=canonical_hash(self.p), agent_id='fixture-validator')
        request = self.upload('validation-input.json', self.p)
        event = dict(action='output_contract', stage=stage, dependencies=[*self.refs, self.document,
                     self.manifest, request], outputs=[dict(path='receipt.json', kind='output'),
                     dict(path='handoff.json', kind='handoff')])
        validate_archive_event(self.archive, run, event)
        run['supervisor_version'] = VERSION
        with self.assertRaisesRegex(ValueError, 'request and preview'):
            validate_archive_event(self.archive, run, event)
        event['outputs'].append(dict(path='request.json', kind='companion'))
        validate_archive_event(self.archive, run, event)

    def test_real_v2_context_dry_run_save_readback_and_exact_retry(self):
        preview=self.final_dry_run()
        self.assertEqual(preview['economic_review_receipt']['version'],'economic_review_v2')
        saved=web.submit_agent_scenarios(self.f.conn,'TEST',dict(self.p,dry_run=False))
        row=web.get_analysis_detail(self.f.conn,'TEST',version_id=saved['version_id'])['version']
        self.assertEqual(row['economic_review'],self.p['economic_review'])
        self.assertEqual(row['economic_contract_adoption'],self.p['economic_contract_adoption'])
        self.assertEqual(row['economic_review_receipt']['terminals']['scenario-1']['Base']['nonoperating_asset_value_low'],63)
        again=web.submit_agent_scenarios(self.f.conn,'TEST',dict(self.p,dry_run=False))
        self.assertTrue(again['already_saved']);self.assertEqual(again['version_id'],saved['version_id'])
        self.assertEqual(self.f.conn.execute('SELECT count(*) FROM analysis_versions').fetchone()[0],2)

    def test_adoption_and_old_pre_adoption_stages_are_not_submission_approval(self):
        with self.assertRaisesRegex(web.AnalysisConflictError,'ordinary independent gate|current invocation'):
            web.submit_agent_scenarios(self.f.conn,'TEST',self.p,economic_context_only=True)
        self.assertEqual(self.f.conn.execute('SELECT count(*) FROM analysis_versions').fetchone()[0],1)

    def test_unfunded_transfer_cycle_is_rejected_by_final_dry_run_and_save(self):
        unfunded_transfer_cycle(self.p,self.f.conn)
        self.ready_models();self.start_validation()
        with self.assertRaisesRegex(ValueError, 'ownership available before'):
            web.submit_agent_scenarios(self.f.conn,'TEST',self.p)
        # A caller cannot turn the rejected preview into a save either.
        with self.assertRaises(web.AnalysisConflictError):
            web.submit_agent_scenarios(self.f.conn,'TEST',dict(self.p,dry_run=False))
        self.assertEqual(self.f.conn.execute('SELECT count(*) FROM analysis_versions').fetchone()[0],1)

    def test_read_only_completed_dry_run_cannot_save(self):
        self.final_dry_run()
        with self.assertRaisesRegex(web.AnalysisConflictError,'Read-only'):
            web.submit_agent_scenarios(self.f.conn,'TEST',dict(self.p,dry_run=False))
        self.assertEqual(self.f.conn.execute('SELECT count(*) FROM analysis_versions').fetchone()[0],1)

    def test_malformed_compatible_provenance_is_rejected_without_internal_errors(self):
        original=deepcopy(self.p)
        for field in ('reviewers','scenario_agents'):
            for value in (None,42,[{'role':[]}],[]):
                self.p=deepcopy(original);self.p['review_provenance'][field]=value
                with self.subTest(field=field,value=value),self.assertRaises(web.AnalysisConflictError):
                    web.submit_agent_scenarios(self.f.conn,'TEST',self.p)

    def test_actual_model_or_original_reviewer_cannot_be_edited_after_archive(self):
        self.ready_models();self.start_validation()
        original=deepcopy(self.p)
        self.p['review_provenance']['reviewers'][0]['records'][0]['reasoning']='Edited after archive'
        with self.assertRaisesRegex(web.AnalysisConflictError,'original reviewer'):
            web.submit_agent_scenarios(self.f.conn,'TEST',self.p)
        self.p=deepcopy(original);self.p['economic_review']['scenario_models'][0]['funding_notes']='Edited after author delivery'
        with self.assertRaisesRegex(web.AnalysisConflictError,'unchanged original'):
            web.submit_agent_scenarios(self.f.conn,'TEST',self.p)

    def test_save_cannot_change_validated_request_or_bypass_missing_validation(self):
        self.ready_models();self.start_validation()
        with self.assertRaisesRegex(web.AnalysisConflictError,'ordinary independent gate'):
            web.submit_agent_scenarios(self.f.conn,'TEST',dict(self.p,dry_run=False))
        receipt=web.submit_agent_scenarios(self.f.conn,'TEST',self.p)
        self.finish('scenario_validation',{'final-request.json':self.p,'dry-run-receipt.json':receipt,'validation-handoff.json':{'complete':True}})
        changed=dict(self.p,dry_run=False,current_price=26)
        with self.assertRaisesRegex(web.AnalysisConflictError,'exact validated'):
            web.submit_agent_scenarios(self.f.conn,'TEST',changed)
        self.assertEqual(self.f.conn.execute('SELECT count(*) FROM analysis_versions').fetchone()[0],1)


if __name__=='__main__':unittest.main()

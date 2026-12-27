"""Historical recovery inventories: synthetic fixtures only, no real hosts."""
import base64
import hashlib
import json
import unittest

import test_legacy_review_recovery_http as legacy_http
import test_review_recovery as recovery_fixtures
from review_recovery import binding, recovery_plan
from review_replacement import replace


class LegacyInventoryHTTPTests(unittest.TestCase):
    setUp=legacy_http.LegacyHTTPTests.setUp
    tearDown=legacy_http.LegacyHTTPTests.tearDown
    request=legacy_http.LegacyHTTPTests.request
    legacy=legacy_http.LegacyHTTPTests.legacy
    approve_cli=legacy_http.LegacyHTTPTests.approve_cli

    def test_abandoned_legacy_originals_remain_verified_and_historical_only(self):
        source,request,path,before,event=self.legacy()
        self.approve_cli(event);request(path+'/events',event)
        before=request(path)['run'];prior=request(path+'/recovery')['recovery']
        import web_server as web
        store=web.ReviewRunStore(web.operational_db_path())
        with store.connect() as c:
            original=json.loads(c.execute('SELECT data FROM work_review_runs WHERE id=?',('TEST_review',)).fetchone()[0])
        self.assertEqual(prior['stages']['evidence_assembler']['next_action'],'resume_validation_only')
        caps=request('/api/work-review/capabilities')
        body=dict(event_id='abandon-legacy-fixture',expected_revision=before['revision'],
            reason='Explicit synthetic administrative abandonment',acknowledge_unverified_workers=True,
            replacement=dict(run_id='new-legacy-replacement',symbol='NVDA',base_version_id=1,
                input_hashes=caps['methodology_hashes'],review_kind='full',save_required=False))
        code,res=self.request(path+'/replace',body);self.assertEqual(code,201,res)
        after=request(path+'/recovery')['recovery']
        self.assertEqual(after['status'],'cancelled')
        self.assertEqual(after['abandonment']['replacement_run_id'],'new-legacy-replacement')
        self.assertTrue(all(x['next_action']=='historical_only' for x in after['stages'].values()))
        a=after['stages']['evidence_assembler'];b=prior['stages']['evidence_assembler']
        self.assertEqual({k:v for k,v in a.items() if k!='next_action'},
                         {k:v for k,v in b.items() if k!='next_action'})
        self.assertEqual(a['output_state'],'legacy_originals_verified')
        with store.connect() as c:
            frozen=json.loads(c.execute('SELECT data FROM work_review_runs WHERE id=?',('TEST_review',)).fetchone()[0])
        self.assertEqual(frozen['stages'],original['stages'])
        for pin in a['preserved_files']:
            read=request('/api/evaluations/NVDA/TEST_review/files/'+pin['path'])
            raw=base64.b64decode(read['content_base64'])
            self.assertEqual((len(raw),hashlib.sha256(raw).hexdigest()),(pin['bytes'],pin['sha256']))
        code,compact=self.request('/api/review-runs/new-legacy-replacement?summary=1')
        self.assertEqual(code,200);self.assertEqual(compact['run']['replaces_run_id'],'TEST_review')


class ActivityInventoryTests(unittest.TestCase):
    def test_abandoned_activity_inventory_retains_verified_and_missing_originals(self):
        t=recovery_fixtures.RecoveryTests('runTest');t.setUp();self.addCleanup(t.doCleanups)
        for id,complete in [('preserved',True),('missing',False)]:
            t.event(action='activity',activity=dict(id=id,label='Synthetic independent follow-up',kind='agent',
                agent_id='synthetic-'+id,input_hash=t.state['input_hash'],stage='evidence_assembler',status='running'))
            outputs=[dict(path=id+'.json',kind='output'),dict(path=id+'-handoff.json',kind='handoff')]
            r=t.event(action='output_contract',stage='evidence_assembler',activity_id=id,lease_id=id,
                      dependencies=[t.dep],outputs=outputs)
            if complete:
                files=[t.upload(out['path'],json.dumps(dict(synthetic_original=out['path'])).encode()) for out in outputs]
                pin=t.upload(id+'-bundle.json',json.dumps(dict(version='review_output_bundle_v1',
                    binding=binding(r,'evidence_assembler',id),contract=r['activities'][id]['output_contract'],files=files)).encode())
                t.event(action='output_bundle',stage='evidence_assembler',activity_id=id,lease_id=id,manifest=pin)
        before=t.store.get('run');prior=recovery_plan(t.archive,before)
        body=dict(event_id='abandon-activity-fixture',expected_revision=before['revision'],reason='Explicit synthetic abandonment',
            acknowledge_unverified_workers=True,replacement=dict(run_id='new',symbol='TEST',base_version_id=1,
                input_hashes=before['input_hashes'],review_kind='full',save_required=False))
        result=replace(t.store,'run',body);after=recovery_plan(t.archive,result['abandoned'])
        for id in ['preserved','missing']:
            old=prior['activities'][id];new=after['activities'][id]
            self.assertEqual(new['next_action'],'historical_only')
            self.assertEqual({k:v for k,v in new.items() if k!='next_action'},
                             {k:v for k,v in old.items() if k!='next_action'})
        self.assertEqual(after['activities']['preserved']['output_state'],'bundle_verified')
        self.assertEqual(len(after['activities']['missing']['missing_files']),2)
        self.assertEqual(result['abandoned']['activities'],before['activities'])

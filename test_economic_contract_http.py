"""Actual threaded loopback HTTP + stdio MCP; synthetic temporary fixtures only."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

import test_review_saved_results_http as fixtures
from economic_contract_compatibility import FEATURE, REVALIDATE, policy_bytes
from work_review_preflight import check_startup


class EconomicContractHTTPTests(unittest.TestCase):
    def setUp(self):
        self.h=fixtures.SavedResultHTTPTests('runTest');self.h.setUp();self.addCleanup(self.h.doCleanups)

    def prepare(self):
        self.h.f.fixture()
        for pin in self.h.f.method_refs:self.h.upload(pin['path'],(self.h.f.root/pin['path']).read_bytes())
        document=self.h.upload('economic-v2-policy.md',policy_bytes())
        run=self.h.current()
        manifest=self.h.upload('v2-adoption.json',dict(version=FEATURE,run_id=run['id'],base_version_id=run['base_version_id'],
            input_hashes=run['input_hashes'],from_version='economic_review_v1',to_version='economic_review_v2',document=document,
            reason='Explicit synthetic adoption with unchanged evidence/history',revalidation_stages=list(REVALIDATE)))
        return manifest

    def test_named_mcp_read_only_plan_and_exact_adoption_replay(self):
        pin=self.prepare();run=self.h.current();before=copy.deepcopy(run)
        tool=next(t for t in self.h.tools if t['name']=='get_economic_contract_compatibility')
        self.assertTrue(tool['annotations']['readOnlyHint'])
        plan=self.h.tool('get_economic_contract_compatibility',run_id=run['id'])
        self.assertEqual(plan['status_code'],200);self.assertEqual(plan['data']['compatibility']['status'],'explicit_adoption_required')
        self.assertEqual(self.h.current()['revision'],before['revision'])
        event=dict(action='adopt_economic_contract',expected_revision=run['revision'],event_id='adopt-v2-once',manifest=pin)
        first=self.h.tool('record_work_review_event',run_id=run['id'],json_body=event)
        replay=self.h.tool('record_work_review_event',run_id=run['id'],json_body=event)
        self.assertEqual(first['status_code'],200,first);self.assertEqual(replay['status_code'],200,replay)
        after=self.h.current();self.assertEqual(after['revision'],before['revision']+1)
        for key in ('input_hashes','stages','save_required','base_version_id'):self.assertEqual(after[key],before[key])
        plan=self.h.tool('get_economic_contract_compatibility',run_id=run['id'])
        self.assertEqual(plan['data']['compatibility']['adoption']['event_id'],'adopt-v2-once')

    def test_capabilities_keep_v1_default_and_require_explicit_supported_v2_feature(self):
        caps=self.h.tool('get_work_review_capabilities')['data']
        self.assertEqual(caps['economic_review_version'],'economic_review_v1')
        self.assertEqual(caps['supported_economic_review_versions'],['economic_review_v1','economic_review_v2'])
        req={k:caps[k] for k in ('capabilities_version','economic_review_version','policy_version','candidate_preflight_version','methodology_hashes')}
        req.update(economic_review_version='economic_review_v2',required_features=[FEATURE])
        self.assertEqual(check_startup(caps,req)['economic_review_version'],'economic_review_v2')
        req['required_features']=[]
        with self.assertRaises(ValueError):check_startup(caps,req)

    def test_committed_result_without_journal_save_receipt_prevents_adoption(self):
        self.h.seed_valid_baseline();pin=self.prepare()
        saved=self.h.tool('submit_agent_scenarios',symbol='NVDA',json_body=self.h.valid_submission())
        self.assertEqual(saved['status_code'],201,saved)
        before=self.h.current()
        result=self.h.event('adopt_economic_contract',manifest=pin)
        self.assertEqual(result['status_code'],409,result)
        self.assertIn('Committed',result['data']['error'])
        self.assertEqual(self.h.current()['revision'],before['revision'])
        self.assertNotIn('economic_contract',self.h.current())

    def test_backup_restore_preserves_adoption_original_policy_and_restore_hold(self):
        pin=self.prepare();result=self.h.event('adopt_economic_contract',manifest=pin)
        self.assertEqual(result['status_code'],200,result)
        before=self.h.current();code,package=self.h.request('/api/backup/export?include_env=0',raw=True)
        self.assertEqual(code,200)
        from urllib.request import Request,urlopen
        with urlopen(Request(self.h.f.url+'/api/backup/import',data=package,headers={'Content-Type':'application/zip'}),timeout=10) as response:
            import json
            self.assertTrue(json.load(response)['success'])
        after=self.h.current()
        self.assertEqual(after['economic_contract'],before['economic_contract'])
        self.assertEqual(after['input_hashes'],before['input_hashes'])
        self.assertTrue(after['restore_reconciliation_required'])
        plan=self.h.tool('get_economic_contract_compatibility',run_id=after['id'])
        self.assertEqual(plan['data']['compatibility']['adoption'],before['economic_contract'])


if __name__=='__main__':unittest.main()

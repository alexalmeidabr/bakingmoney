"""Real HTTP/MCP + local approval + backup using disposable databases only."""
import copy
import json
from contextlib import closing
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_evaluation_archive_http as fixtures
import test_legacy_review_recovery as legacy_fixtures
from tools.review_run import HTTPStore
from tools.review_recovery import legacy_manifest, restore
from review_recovery import binding
from review_runs import ReviewRunStore


class LegacyHTTPTests(unittest.TestCase):
    setUp=fixtures.ArchiveHTTPTests.setUp
    tearDown=fixtures.ArchiveHTTPTests.tearDown
    request=fixtures.ArchiveHTTPTests.request

    def legacy(self):
        source=legacy_fixtures.LegacyRecoveryTests('runTest');source.setUp();self.addCleanup(source.doCleanups)
        request=HTTPStore(self.url).request;path='/api/review-runs/TEST_review'
        request('/api/review-runs',dict(symbol='NVDA',base_version_id=1,input_hashes=source.methodology,
                                      run_id='TEST_review',save_required=False))
        request('/api/evaluations/NVDA/TEST_review',dict(base_version_id=1,
            research_cutoff='2026-12-25T00:00:00Z',methodology_hashes=source.methodology))
        def event(**e):
            r=request(path)['run'];e['expected_revision']=r['revision'];return request(path+'/events',e)['run']
        r=event(action='start',stage='evidence_assembler',agent_id='original-host',input_hash=source.identity['input_hash'])
        lease=r['stages']['evidence_assembler']['lease_id']
        event(action='progress',stage='evidence_assembler',lease_id=lease,message='Original finished; validate companions')
        r=event(action='block',stage='evidence_assembler',lease_id=lease,message='Disconnected before validation')
        identity=binding(r,'evidence_assembler')
        host=source.file('http-original-host.json',dict(receipt_source='host_controller',state='completed',
            host_event_id='synthetic-terminal-http-1',host_agent_id='original-host',binding=identity))
        plan=dict(source.manifest_data,version='review_legacy_archive_plan_v1',binding=identity,host_receipt=host)
        manifest=legacy_manifest(plan,source.root,request)['manifest']
        e=dict(action='recover_legacy_output',stage='evidence_assembler',lease_id=lease,
            manifest=manifest,worker_stopped=True,failure_kind='infrastructure_interruption',
            reason='Independent local verification of original controller termination and complete originals',
            event_id='legacy-http-recovery-1',expected_revision=r['revision'])
        return source,request,path,r,e

    def approve_cli(self,event):
        import web_server as web
        file=self.root/'exact-recovery-event.json';file.write_text(json.dumps(event))
        args=[sys.executable,'tools/review_recovery.py','approve-legacy','--database',str(web.operational_db_path()),
              '--archive-root',str(web.evaluation_archive().root),'--operator','synthetic-local-verifier',
              '--run','TEST_review','--stage','evidence_assembler','--event',str(file)]
        p=subprocess.run(args,capture_output=True,text=True,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr)
        return json.loads(p.stdout)

    def test_local_cli_approval_and_named_mcp_resume_only_validation_with_exact_replay(self):
        import bakingmoney_mcp_server as mcp
        import http.client
        source,request,path,before,e=self.legacy()
        self.assertEqual(self.request(path+'/events',e)[0],400)
        self.assertEqual(self.request(path+'/approve-legacy',e)[0],404)
        approval=self.approve_cli(e);self.assertEqual(approval,self.approve_cli(e))
        connection=http.client.HTTPConnection
        with patch.object(mcp.http.client,'HTTPConnection',side_effect=lambda *a,**kw:connection('127.0.0.1',self.server.server_port,timeout=5)):
            call=dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name='record_work_review_event',
                arguments=dict(run_id='TEST_review',json_body=e)))
            result=mcp.result_for(call)['result'];replay=mcp.result_for(call)['result']
        self.assertFalse(result['isError'],result);self.assertFalse(replay['isError'],replay)
        after=request(path)['run'];old=before['stages']['evidence_assembler'];new=after['stages']['evidence_assembler']
        self.assertEqual(after['revision'],before['revision']+1)
        self.assertEqual(after['input_hashes'],before['input_hashes'])
        self.assertEqual((new['status'],new['attempt'],new['lease_id'],new['agent_id']),
                         ('running',1,old['lease_id'],'original-host'))
        self.assertNotIn('output_contract',new);self.assertNotIn('reservation',new)
        restored=restore('TEST_review','evidence_assembler',self.root/'fresh-workspace',request)
        self.assertEqual((self.root/'fresh-workspace'/'original.json').read_bytes(),(source.root/'original.json').read_bytes())
        self.assertEqual(restored['status'],'restored_for_validation')
        bad=dict(action='complete',stage='evidence_assembler',lease_id=new['lease_id'],expected_revision=after['revision'],artifacts=[source.original])
        self.assertEqual(self.request(path+'/events',bad)[0],400)
        complete=dict(bad,artifacts=[source.original,source.extra,source.handoff,e['manifest']])
        self.assertEqual(self.request(path+'/events',complete)[0],200)
        import web_server as web
        with closing(web.get_db_connection()) as c, c:self.assertEqual(c.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],1)
        self.assertEqual(request(path)['run']['stages']['scenario_a']['attempt'],0)

    def test_backup_retains_local_approval_original_binding_and_restore_hold(self):
        import web_server as web
        source,request,path,before,e=self.legacy();approval=self.approve_cli(e);request(path+'/events',e)
        code,package=self.request('/api/backup/export?include_env=0',raw=True);self.assertEqual(code,200)
        from urllib.request import Request,urlopen
        with urlopen(Request(self.url+'/api/backup/import',data=package,headers={'Content-Type':'application/zip'}),timeout=10) as response:
            self.assertTrue(json.load(response)['success'])
        r=request(path)['run'];self.assertTrue(r['restore_reconciliation_required'])
        self.assertEqual(r['stages']['evidence_assembler']['legacy_output_recovery']['binding'],binding(before,'evidence_assembler'))
        store=ReviewRunStore(web.operational_db_path(),archive=web.evaluation_archive())
        with store.connect() as c:
            saved=json.loads(c.execute('SELECT data FROM work_review_stop_approvals WHERE run_id=?',('TEST_review',)).fetchone()[0])
        self.assertEqual(saved,approval)
        e['expected_revision']=r['revision'];e['event_id']='must-not-auto-resume-after-restore'
        self.assertEqual(self.request(path+'/events',e)[0],409)
        # A separate verified restore reconciliation is still mandatory. After it,
        # explicitly revalidate the same checkpoint rather than restarting authors.
        request(path+'/events',dict(action='reconcile_restore',event_id='verified-restored-workers',
            expected_revision=r['revision'],worker_stopped=True,reason='All original fixture workers terminal; archive checked'))
        e['expected_revision']=request(path)['run']['revision'];e['event_id']='explicit-validation-resume-after-restore'
        self.assertEqual(self.request(path+'/events',e)[0],200)
        self.assertEqual(request(path)['run']['stages']['evidence_assembler']['attempt'],1)


if __name__=='__main__':unittest.main()

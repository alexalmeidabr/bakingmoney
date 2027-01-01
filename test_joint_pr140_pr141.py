"""Temporary integration fixtures only: real HTTP plus the real stdio MCP bridge.

Controller receipts and role outputs below are explicitly synthetic test inputs.
No external host, model, broker, connected app or production journal is called.
"""
import base64
import copy
import hashlib
import json
from contextlib import closing
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

import test_review_reservations_http as fixtures
from test_review_saved_results_http import read_reply
import test_review_replacement_safeguards as saved_fixtures
from agentic_review_provenance import canonical_hash
from review_continuation import dispatch_identity
from tools.review_recovery import register, preserve
import web_server as web


class JointHTTPMCPTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ReservationHTTPTests('runTest')
        # Use the deployed threaded server, rather than the older fixtures'
        # serial server, so competing HTTP handlers genuinely overlap.
        with patch.object(web,'HTTPServer',web.BakingMoneyHTTPServer):self.f.setUp()
        self.addCleanup(self.f.doCleanups);self.addCleanup(self.f.tearDown)
        # Configure the real bridge's supported API-port argument to the isolated
        # loopback server. main() still handles actual UTF-8 JSON-RPC stdin/stdout.
        code='import sys,functools;import bakingmoney_mcp_server as m;m.result_for=functools.partial(m.result_for,api_port=int(sys.argv[1]));m.main()'
        self.err=open(self.f.root/'mcp-stderr.log','w')
        self.process=subprocess.Popen([sys.executable,'-c',code,str(self.f.server.server_port)],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.err,cwd=Path(__file__).parent)
        self.addCleanup(self.stop_mcp);self.sequence=0
        self.rpc('initialize',dict(protocolVersion='2025-03-26'))
        self.tools=self.rpc('tools/list')['result']['tools']

    def stop_mcp(self):
        if self.process.poll() is None:
            self.process.stdin.close()
            try:self.process.wait(5)
            except subprocess.TimeoutExpired:self.process.terminate();self.process.wait(5)
        self.process.stdout.close();self.err.close()

    def rpc(self,method,params=None):
        self.sequence+=1
        request=dict(jsonrpc='2.0',id=self.sequence,method=method,params=params or {})
        self.process.stdin.write((json.dumps(request)+'\n').encode());self.process.stdin.flush()
        raw=read_reply(self.process.stdout);self.assertTrue(raw,'MCP bridge exited')
        response=json.loads(raw);self.assertEqual(response['id'],self.sequence)
        return response

    def tool(self,name,**arguments):
        response=self.rpc('tools/call',dict(name=name,arguments=arguments))
        result=response['result'];self.assertIn('structuredContent',result,result)
        return result['structuredContent']

    def request(self,path,body=None,**kw):return self.f.request(path,body,**kw)

    def current(self,id=None):
        code,data=self.request('/api/review-runs/'+(id or self.f.run_id));self.assertEqual(code,200)
        return data['run']

    def event(self,action,run_id=None,**kw):
        id=run_id or self.f.run_id;r=self.current(id)
        body=dict(action=action,event_id='joint-'+str(self.sequence)+'-'+action,
                  expected_revision=r['revision'],**kw)
        return self.tool('record_work_review_event',run_id=id,json_body=body)

    def upload(self,name,value,prefix=None,output_binding=None):
        raw=value if isinstance(value,bytes) else json.dumps(value).encode()
        pin=dict(path=name,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        body=dict(path=name,sha256=pin['sha256'],total_bytes=len(raw),offset=0,
                  content_base64=base64.b64encode(raw).decode(),role='audit')
        if output_binding is not None:body['output_binding']=output_binding
        code,res=self.request((prefix or self.f.prefix)+'/files',body)
        self.assertEqual(code,200,res)
        code,read=self.request((prefix or self.f.prefix)+'/files/'+name)
        self.assertEqual(code,200);self.assertEqual(base64.b64decode(read['content_base64']),raw)
        return pin

    def setup_dispatch(self):
        self.f.fixture();plan=self.f.start();register(plan,self.f.root,self.f.http)
        files=[]
        for out in plan['outputs']:
            raw=json.dumps({'fixture_original':out['path']}).encode();(self.f.root/out['path']).write_bytes(raw)
            files.append(dict(path=out['path'],sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw)))
        preserve(plan,self.f.root,files,self.f.http)
        doc=self.upload('joint-policy.md',(Path(__file__).parent/'docs/review-continuation.md').read_bytes())
        self.assertEqual(self.event('adopt_recovery_policy',policy_version='review_continuation_v1',document=doc,reason='Explicit synthetic policy adoption')['status_code'],200)
        b=plan['binding'];dispatch=dispatch_identity(b)
        self.assertEqual(self.event('block',stage=b['stage'],lease_id=b['lease_id'],failure_kind='infrastructure_interruption',message='Synthetic interrupted validation')['status_code'],200)
        stop=self.upload('joint-synthetic-stop.json',dict(receipt_source='host_controller',binding=b,host_agent_id=b['agent_id'],state='stopped',host_event_id='synthetic-stop'))
        self.assertEqual(self.event('recovery_dispatch',stage=b['stage'],lease_id=b['lease_id'],dispatch_id=dispatch,
            claimant_id='joint-synthetic-claimant',host_receipt=stop,reason='Synthetic contract test; no actual host dispatched')['status_code'],200)
        ack=self.upload('joint-synthetic-ack.json',dict(receipt_source='host_controller',binding=b,dispatch_id=dispatch,
            status='accepted',host_event_id='synthetic-ack',validator_host_id='synthetic-validation-host'))
        finding=self.upload('joint-material.json',dict(finding='Synthetic material scope correction'))
        self.assertEqual(self.event('classify_blocker',stage=b['stage'],lease_id=b['lease_id'],blocker=dict(
            id='joint-material',category='evidence_amendment',owner='Synthetic coordinator',reason='Material fixture finding',
            remediation='Fresh full evidence review',completion_criteria='Independent preflight',evidence=[finding]))['status_code'],200)
        return plan,dispatch,ack

    def replacement_body(self,new_id='joint-new'):
        old=self.current();caps=self.tool('get_work_review_capabilities')['data']
        return dict(event_id='joint-replace-'+new_id,expected_revision=old['revision'],reason='Explicit administrative fixture abandonment',
            acknowledge_unverified_workers=True,replacement=dict(run_id=new_id,symbol='NVDA',base_version_id=1,
                input_hashes=caps['methodology_hashes'],review_kind='full',save_required=False))

    def replace(self,body=None):
        return self.tool('replace_work_review_run',run_id=self.f.run_id,json_body=body or self.replacement_body())

    def test_phase_one_replacement_preserves_old_dispatch_and_starts_empty(self):
        from work_supervisor import supporting_hashes
        _, dispatch, _ = self.setup_dispatch()
        before = self.current()
        body = self.replacement_body()
        body['replacement']['supervised'] = True
        result = self.replace(body)
        self.assertEqual(result['status_code'], 201, result.get('data', {}).get('error'))
        caps = self.tool('get_work_review_capabilities')['data']['work_supervisor']
        self.assertIs(caps['read_only_replacement'], True)
        old, new = self.current(), self.current('joint-new')
        for key in ('stages', 'stage_history', 'input_hashes', 'activities', 'recovery_dispatches', 'blockers'):
            self.assertEqual(old.get(key), before.get(key))
        self.assertNotIn('supervisor_version', old)
        self.assertEqual(old['recovery_dispatches'][dispatch]['state'], 'committed')
        self.assertEqual(old['abandonment']['worker_termination'], 'unverified')
        self.assertEqual(new['parent_run_id'], old['id'])
        self.assertEqual(new['replaces_run_id'], old['id'])
        self.assertEqual(new['supervisor_version'], 'work_supervisor_v1')
        self.assertEqual(new['supporting_hashes'], supporting_hashes())
        self.assertEqual(new['input_hashes'], body['replacement']['input_hashes'])
        self.assertIs(new['save_required'], False)
        self.assertEqual(new['execution_status'], 'prepared')
        self.assertEqual(new['revision'], 0)
        self.assertEqual(new['supervision']['assignments'], [])
        self.assertEqual(new['supervision']['author_executions'], 0)
        self.assertTrue(new['supervision']['ready'])
        self.assertTrue(all(s['status'] == 'pending' and s['attempt'] == 0 for s in new['stages'].values()))
        for key in ('continuation', 'recovery_dispatches', 'stage_history', 'blockers'):
            self.assertNotIn(key, new)
        self.assertEqual(self.replace(body)['status_code'], 201)
        body['replacement'].pop('supervised')
        self.assertEqual(self.replace(body)['status_code'], 409)
        for run_id in (old['id'], new['id']):
            payload = dict(mode='new_version', base_version_id=1, work_review_run_id=run_id, dry_run=False)
            self.assertEqual(self.request('/api/analysis/NVDA/agent-scenarios', payload)[0], 409)

    def test_normal_holds_but_explicit_admin_abandonment_preserves_uncertain_dispatch(self):
        plan,dispatch,ack=self.setup_dispatch();b=plan['binding']
        before=self.current();revision=before['revision']
        attempts=[('cancel',dict(reason='Ordinary cancellation')),
                  ('retry',dict(stage=b['stage'],worker_stopped=True,reason='Ordinary retry')),
                  ('invalidate',dict(stage=b['stage'],worker_stopped=True,reason='Ordinary invalidation')),
                  ('evidence_amendment',dict(blocker_id='joint-material',worker_stopped=True,reason='Ordinary amendment',manifest=ack))]
        for action,args in attempts:
            result=self.event(action,**args);self.assertEqual(result['status_code'],409,result)
            self.assertIn('committed host dispatch',result['data']['error'])
            self.assertEqual(self.current()['revision'],revision)
        result=self.replace();self.assertEqual(result['status_code'],201,result)
        old,new=result['data']['abandoned'],result['data']['replacement']
        for key in ['stages','stage_history','activities','continuation','recovery_dispatches','blockers','input_hashes']:
            self.assertEqual(old.get(key),before.get(key),key)
        self.assertEqual(old['recovery_dispatches'][dispatch]['state'],'committed')
        self.assertEqual(old['abandonment']['worker_termination'],'unverified')
        for key in ['continuation','blockers','recovery_dispatches','stage_history']:
            self.assertNotIn(key,new)
        self.assertTrue(all(s['status']=='pending' and s['attempt']==0 for s in new['stages'].values()))
        self.assertFalse(new['save_required']);self.assertEqual(new['parent_run_id'],old['id'])
        code,data=self.request('/api/review-runs/'+new['id']+'?summary=1')
        self.assertEqual(code,200);self.assertFalse(data['run']['continuation']['adopted'])

    def test_late_old_events_ack_uploads_and_submissions_are_fenced(self):
        plan,dispatch,ack=self.setup_dispatch();b=plan['binding'];body=self.replacement_body()
        result=self.replace(body);self.assertEqual(result['status_code'],201)
        new_before=self.current('joint-new');old_before=self.current()
        actions=[('recovery_dispatch_receipt',dict(stage=b['stage'],lease_id=b['lease_id'],dispatch_id=dispatch,host_receipt=ack)),
                 ('progress',dict(stage=b['stage'],lease_id=b['lease_id'],message='Late old validation')),
                 ('complete',dict(stage=b['stage'],lease_id=b['lease_id'],artifacts=[ack])),
                 ('resolve_blocker',dict(blocker_id='joint-material',reason='Late disposition',evidence=[ack])),
                 ('recover_output',dict(stage=b['stage'],lease_id=b['lease_id'],worker_stopped=True,reason='Late recovery'))]
        for action,args in actions:self.assertEqual(self.event(action,**args)['status_code'],409)
        raw=b'Late synthetic output';upload=dict(path='joint-late.txt',sha256=hashlib.sha256(raw).hexdigest(),total_bytes=len(raw),offset=0,content_base64=base64.b64encode(raw).decode())
        self.assertEqual(self.request(self.f.prefix+'/files',upload)[0],400)
        self.assertEqual(self.request(self.f.prefix+'/files-batch',dict(files=[upload]))[0],400)
        for pin in old_before['stages'][b['stage']]['output_bundle']['files']:
            res=self.tool('read_evaluation_file',symbol='NVDA',run_id=self.f.run_id,filename=pin['path'])
            raw=base64.b64decode(res['data']['content_base64']);self.assertEqual(hashlib.sha256(raw).hexdigest(),pin['sha256'])
        for path in ['/api/analysis/NVDA/agent-scenarios','/api/analysis/NVDA/economic-review/context']:
            for binding in [self.f.run_id,None]:
                payload=dict(base_version_id=1,dry_run=True,mode='new_version')
                if binding:payload['work_review_run_id']=binding
                res=self.tool('call_bakingmoney_api',method='POST',path=path,json_body=payload)
                self.assertEqual(res['status_code'],409)
        self.assertEqual(self.current()['revision'],old_before['revision'])
        after=self.current('joint-new')
        self.assertEqual(after['stages'],new_before['stages']);self.assertEqual(after['revision'],0)
        with closing(web.get_db_connection()) as c, c:self.assertEqual(c.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],1)

    def test_lost_response_replay_and_competing_requests_create_one_replacement(self):
        self.setup_dispatch();body=self.replacement_body();before=self.current()
        # Model a lost client reply after a real endpoint commit, without retry.
        self.assertEqual(self.request('/api/review-runs/'+self.f.run_id+'/replace',body)[0],201)
        observed=self.tool('get_work_review_run',run_id=self.f.run_id)['data']['run']
        self.assertEqual(observed['abandonment']['replacement_run_id'],body['replacement']['run_id'])
        exact=self.replace(body);self.assertEqual(exact['status_code'],201)
        self.assertEqual(exact['data']['abandoned']['revision'],before['revision']+1)
        changed=copy.deepcopy(body);changed['reason']='Changed bytes after uncertain response'
        self.assertEqual(self.replace(changed)['status_code'],409)
        competing=copy.deepcopy(body);competing['event_id']='another-claim';competing['replacement']['run_id']='another-new'
        self.assertEqual(self.replace(competing)['status_code'],409)
        self.assertEqual(len(self.request('/api/review-runs?symbol=NVDA&status=active')[1]['runs']),1)

    def test_competing_http_abandonments_are_atomic(self):
        self.setup_dispatch();a=self.replacement_body('joint-a');b=copy.deepcopy(a)
        b['event_id']='joint-competing-b';b['replacement']['run_id']='joint-b'
        barrier=threading.Barrier(2);results=[]
        def send(body):
            barrier.wait();results.append(self.request('/api/review-runs/'+self.f.run_id+'/replace',body)[0])
        threads=[threading.Thread(target=send,args=(x,)) for x in [a,b]]
        for t in threads:t.start()
        for t in threads:t.join(10);self.assertFalse(t.is_alive())
        self.assertEqual(sorted(results),[201,409])

    def test_news_omission_cannot_bypass_abandonment_while_unrelated_story_survives(self):
        self.setup_dispatch();route='/api/company-news/NVDA/stories/joint-event'
        base=dict(expected_revision=0,event_id='joint-news-original',title='Synthetic factual event',news_summary='Synthetic event',decision_summary='Pending fixture review',status='blocked',development='developing',base_version_id=1,review_run_id=self.f.run_id,agents=[])
        self.assertEqual(self.request(route,base)[0],200)
        self.assertEqual(self.replace()['status_code'],201)
        late=dict(base,expected_revision=1,event_id='joint-news-late');late.pop('review_run_id')
        self.assertEqual(self.request(route,late)[0],400)
        late['review_run_id']='joint-new';self.assertEqual(self.request(route,late)[0],200)
        self.assertEqual(self.request(route,base)[1]['revision'],1)
        unrelated=dict(base,event_id='joint-unrelated');unrelated.pop('review_run_id')
        self.assertEqual(self.request('/api/company-news/NVDA/stories/other-event',unrelated)[0],200)

    def test_targeted_policy_admission_via_real_http_and_mcp(self):
        caps = self.tool('get_work_review_capabilities')['data']
        policy = caps['targeted_review']
        name = 'targeted-transport'
        spec = dict(version=policy['version'], intent='company_update', issue_id='issuer', revision=1,
                    event_id='earnings', cutoff='2026-12-30T00:00:00Z', reason='New report',
                    authorization_id='user', policy_sha256=policy['sha256'])
        body = dict(symbol='NVDA', base_version_id=1, review_kind='challenge', supervised=True,
                    save_required=False, run_id=name, input_hashes=caps['methodology_hashes'], targeted=spec)
        result = self.tool('create_work_review_run', json_body=body)
        self.assertEqual(result['status_code'], 201, result)
        prefix = '/api/evaluations/NVDA/' + name
        manifest = dict(base_version_id=1, methodology_hashes=body['input_hashes'])
        self.assertNotEqual(self.request(prefix, dict(manifest, research_cutoff='2026-12-29T00:00:00Z'))[0], 201)
        self.assertEqual(self.request(prefix, dict(manifest, research_cutoff=spec['cutoff']))[0], 201)
        for file in [*body['input_hashes'], policy['path']]:
            path = Path(__file__).parent / 'docs' / file
            if not path.exists():
                path = path.parent / 'methodology' / file
            pin = self.upload(file, path.read_bytes(), prefix)
        r = self.event('adopt_targeted_review', run_id=name, version=policy['version'], document=pin,
                       readback_sha256=pin['sha256'])
        self.assertEqual(r['status_code'], 200, r)
        compact = self.tool('get_work_review_run', run_id=name, query={'summary':'1'})['data']['run']
        self.assertEqual(compact['routing']['intent'], 'company_update')
        self.assertEqual(compact['supervision']['ready'], [])
        self.assertEqual(self.event('challenge_decision', run_id=name, decision='no_change')['status_code'], 409)

    def test_capabilities_compact_recovery_and_fresh_replacement_are_independent(self):
        self.setup_dispatch();caps=self.tool('get_work_review_capabilities')['data']
        self.assertCountEqual(caps['features'], [
            'challenge_reviews_v1', 'company_review_history_v1', 'review_preparation_v1',
            'review_measurements_v1', 'review_recovery_v1', 'review_reservations_v1',
            'review_continuation_v1', 'review_evidence_correction_v1', 'economic_contract_coverage_v1',
            'review_verifier_dispatch_v1', 'targeted_review_v1', 'fresh_review_v1'])
        from targeted_review import metadata
        self.assertEqual(caps['targeted_review'], metadata())
        self.assertTrue(caps['verifier_dispatch']['opt_in'])
        self.assertEqual(caps['verifier_dispatch']['version'], 'review_verifier_dispatch_v1')
        self.assertEqual(caps['work_supervisor'], dict(
            version='work_supervisor_v1', opt_in='supervised', host='external_work',
            automatic_dispatch=False, automatic_publication=False, read_only_replacement=True))
        self.assertEqual(len(caps['methodology_hashes']),10)
        self.assertEqual(caps['review_replacement_version'],'review_replacement_v1')
        names={t['name'] for t in self.tools}
        self.assertTrue({'replace_work_review_run','get_work_review_recovery','record_work_review_event'}<=names)
        self.assertEqual(caps['archive_transfer']['version'],'evaluation_transfer_v1')
        compact=self.tool('get_work_review_run',run_id=self.f.run_id,query={'summary':'1'})['data']['run']
        self.assertEqual(compact['view'],'review_status_v1');self.assertTrue(compact['continuation']['adopted'])
        inventory=self.tool('get_work_review_recovery',run_id=self.f.run_id)['data']['recovery']
        self.assertTrue(inventory['continuation']['adopted'])
        self.assertEqual(self.replace()['status_code'],201)
        new='joint-new';prefix='/api/evaluations/NVDA/'+new
        self.assertEqual(self.request(prefix,dict(base_version_id=1,research_cutoff='2026-12-27T00:00:00Z',methodology_hashes=caps['methodology_hashes']))[0],201)
        doc=self.upload('new-policy.md',(Path(__file__).parent/'docs/review-continuation.md').read_bytes(),prefix)
        self.assertEqual(self.event('adopt_recovery_policy',run_id=new,policy_version='review_continuation_v1',document=doc,reason='Separate explicit new-journal adoption')['status_code'],200)
        # Full contracts and exact current source bytes are still required.
        source=[]
        for name,digest in caps['methodology_hashes'].items():
            p=Path(__file__).parent/'docs'/name
            if not p.exists():p=Path(__file__).parent/'docs/methodology'/name
            pin=self.upload(name,p.read_bytes(),prefix);self.assertEqual(pin['sha256'],digest);source.append(pin)
        role_input=dict(fixture='new independent input');pin=self.upload('new-input.json',role_input,prefix)
        r=self.event('reserve',run_id=new,stage='evidence_assembler',agent_id='synthetic-new-waiting-host',input_hash=canonical_hash(role_input))
        self.assertEqual(r['status_code'],200);lease=r['data']['run']['stages']['evidence_assembler']['lease_id']
        self.assertEqual(self.event('activate',run_id=new,stage='evidence_assembler',lease_id=lease,activation_id='missing-contract')['status_code'],400)
        outputs=[dict(path='new-output.json',kind='output'),dict(path='new-handoff.json',kind='handoff')]
        self.assertEqual(self.event('output_contract',run_id=new,stage='evidence_assembler',lease_id=lease,dependencies=[pin,*source],outputs=outputs)['status_code'],200)
        self.assertEqual(self.event('activate',run_id=new,stage='evidence_assembler',lease_id=lease,activation_id='synthetic-new-activation')['status_code'],200)
        self.assertEqual(self.event('reserve',run_id=new,stage='evidence_verifier',agent_id='synthetic-premature-host',input_hash='e'*64)['status_code'],409)
        old=self.current();self.assertEqual(old['stages']['evidence_assembler']['attempt'],1)
        self.assertEqual(next(iter(old['recovery_dispatches'].values()))['state'],'committed')

    def test_ordinary_acknowledgement_resolves_delivery_without_clearing_findings(self):
        plan,dispatch,ack=self.setup_dispatch();b=plan['binding']
        res=self.event('recovery_dispatch_receipt',stage=b['stage'],lease_id=b['lease_id'],dispatch_id=dispatch,host_receipt=ack)
        self.assertEqual(res['status_code'],200,res)
        old=self.current();self.assertEqual(old['recovery_dispatches'][dispatch]['state'],'accepted')
        self.assertEqual(old['blockers']['joint-material']['status'],'open')
        self.assertEqual(old['stages'][b['stage']]['attempt'],1)
        self.assertEqual(old['stages'][b['stage']]['status'],'blocked')
        self.assertEqual(self.event('complete',stage=b['stage'],lease_id=b['lease_id'],artifacts=[ack])['status_code'],409)

    def test_already_committed_valuation_reconciliation_remains_available_with_policy(self):
        base,payload,saved,body=saved_fixtures.ReplacementSafeguardTests.saved_work(self)
        prefix='/api/evaluations/NVDA/old'
        doc=self.upload('saved-policy.md',(Path(__file__).parent/'docs/review-continuation.md').read_bytes(),prefix)
        self.assertEqual(self.event('adopt_recovery_policy',run_id='old',policy_version='review_continuation_v1',document=doc,reason='Explicit fixture policy adoption')['status_code'],200)
        body['expected_revision']=self.current('old')['revision']
        res=self.tool('replace_work_review_run',run_id='old',json_body=body);self.assertEqual(res['status_code'],409)
        replay=self.tool('submit_agent_scenarios',symbol='NVDA',json_body=payload)
        self.assertEqual(replay['status_code'],200,replay)
        self.assertEqual(replay['data']['version_id'],saved['version_id'])
        self.assertNotIn('abandonment',self.current('old'))

    def test_abandoned_recovery_response_must_be_historical_only(self):
        self.setup_dispatch();self.assertEqual(self.replace()['status_code'],201)
        from tools.review_orchestrator import orchestrate
        class NoHostCalls:
            def __getattr__(self,name):raise AssertionError('Abandoned work must not contact a host: '+name)
        self.assertEqual(orchestrate(self.f.run_id,self.f.http,host=NoHostCalls())['status'],'held')
        inventory=self.tool('get_work_review_recovery',run_id=self.f.run_id)['data']['recovery']
        actions={k:s['next_action'] for k,s in inventory['stages'].items()}
        self.assertTrue(all(a not in ['resume_validation','resume_validation_only','reconcile_legacy_output']
                            for a in actions.values()),actions)

    def test_actual_http_mcp_discovery_and_abandonment_fence(self):
        self.setup_dispatch();before=self.tool('get_work_review_capabilities')['data']
        def call(name,arguments):
            code,r=self.request('/mcp',dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name=name,arguments=arguments)))
            self.assertEqual(code,200,r);return r['result']['structuredContent']
        caps=call('get_work_review_capabilities',{})
        self.assertEqual(caps['data']['features'],before['features'])
        self.assertEqual(caps['data']['methodology_hashes'],before['methodology_hashes'])
        self.assertEqual(call('replace_work_review_run',dict(run_id=self.f.run_id,json_body=self.replacement_body()))['status_code'],201)
        late=call('record_work_review_event',dict(run_id=self.f.run_id,json_body=dict(action='cancel',
            event_id='http-mcp-late',expected_revision=self.current()['revision'],reason='Late old request')))
        self.assertEqual(late['status_code'],409)
        self.assertEqual(self.current('joint-new')['revision'],0)

    def test_lost_http_mcp_response_commits_once_then_reconciles_get_only(self):
        import http.client
        self.setup_dispatch();body=self.replacement_body();original=web.BakingMoneyHandler.send_response
        dropped=[]
        def drop(handler,*args,**kwargs):
            if handler.path=='/mcp':
                dropped.append(True);handler.close_connection=True;handler.connection.shutdown(2)
                raise ConnectionResetError('Synthetic loopback reply loss after endpoint commit')
            return original(handler,*args,**kwargs)
        payload=dict(jsonrpc='2.0',id=19,method='tools/call',params=dict(name='replace_work_review_run',
            arguments=dict(run_id=self.f.run_id,json_body=body)))
        with patch.object(web.BakingMoneyHandler,'send_response',new=drop):
            with self.assertRaises(http.client.RemoteDisconnected):self.request('/mcp',payload)
        self.assertEqual(dropped,[True])
        old=self.tool('get_work_review_run',run_id=self.f.run_id)['data']['run']
        self.assertEqual(old['abandonment']['replacement_run_id'],'joint-new')
        self.assertEqual(self.current('joint-new')['revision'],0)
        with web.ReviewRunStore(web.operational_db_path()).connect() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM work_review_events WHERE event_id=?',(body['event_id'],)).fetchone()[0],1)

    def test_archive_and_news_racing_abandonment_stay_in_the_original_namespace(self):
        self.setup_dispatch();body=self.replacement_body();route='/api/company-news/NVDA/stories/racing-event'
        story=dict(expected_revision=0,event_id='joint-race-news',title='Synthetic event',news_summary='Synthetic event',
            decision_summary='Synthetic pending assessment',status='blocked',development='developing',base_version_id=1,
            review_run_id=self.f.run_id,agents=[])
        raw=b'Synthetic racing original';upload=dict(path='joint-racing-original.txt',sha256=hashlib.sha256(raw).hexdigest(),
            total_bytes=len(raw),offset=0,content_base64=base64.b64encode(raw).decode())
        barrier=threading.Barrier(3);results={}
        def send(key,path,payload):barrier.wait();results[key]=self.request(path,payload)
        cases=[('archive',self.f.prefix+'/files',upload),('news',route,story),
               ('replace','/api/review-runs/'+self.f.run_id+'/replace',body)]
        threads=[threading.Thread(target=send,args=case) for case in cases]
        for t in threads:t.start()
        for t in threads:t.join(10);self.assertFalse(t.is_alive())
        self.assertEqual(results['replace'][0],201,results)
        self.assertIn(results['archive'][0],[200,400]);self.assertIn(results['news'][0],[200,400])
        if results['archive'][0]==200:
            code,read=self.request(self.f.prefix+'/files/'+upload['path']);self.assertEqual(code,200)
            self.assertEqual(base64.b64decode(read['content_base64']),raw)
        self.assertEqual(self.request(self.f.prefix+'/files',upload)[0],400)
        self.assertEqual(self.request(route,dict(story,event_id='late-race-news',expected_revision=1 if results['news'][0]==200 else 0))[0],400)
        self.assertEqual(self.current('joint-new')['revision'],0)

    def seed_valid_baseline(self):
        # Disposable fixture only, to use the real five-author validator and
        # valuation commit without mocking either function.
        from test_agent_scenario_submission import variables
        with closing(web.get_db_connection()) as c, c:
            c.execute('DELETE FROM analysis_versions WHERE id=1')
            c.execute("DELETE FROM sqlite_sequence WHERE name='analysis_versions'")
            id=web._insert_analysis_version(c,1,'NVDA','Synthetic Co',25,'Model','Summary','Prior assumptions',
                [dict(scenario_name=n,price_low=lo,price_high=hi,probability=p)
                 for n,lo,hi,p in [('Bear',10,20,.25),('Base',30,40,.5),('Bull',60,80,.25)]],
                web.normalize_key_variables_for_payload(variables()),'{}','test')
            c.commit();self.assertEqual(id,1)

    def valid_submission(self):
        from test_agent_scenario_submission import run
        models=[run(i) for i in range(5)]
        for model in models:model['symbol']='NVDA'
        return dict(mode='new_version',base_version_id=1,expected_latest_version_id=1,
                    scenario_runs=models,dry_run=False,work_review_run_id=self.f.run_id)

    def amendment_fixture_over_real_routes(self):
        # Reuse the PR140 synthetic historical checkpoint fixture, but route
        # every event and upload through HTTP/MCP. Its one explicit SQL seed is
        # an original verifier-contract test fixture, never a production receipt.
        from test_review_continuation import ContinuationTests
        from test_agent_scenario_submission import evidence_pack
        from review_runs import RunConflict
        from tools.review_run import HTTPStore
        import recovery_test_support
        self.f.http=HTTPStore(self.f.url).request
        self.f.methods,self.f.method_refs=recovery_test_support.methods(self.f.root)
        self.f.all_pins=dict(self.f.methods,research_cutoff=canonical_hash('synthetic-cutoff'),news_revision11=canonical_hash(11))
        self.f.run_id='run';self.f.prefix='/api/evaluations/NVDA/run'
        self.assertEqual(self.request('/api/review-runs',dict(symbol='NVDA',base_version_id=1,input_hashes=self.f.all_pins,run_id='run',save_required=False))[0],201)
        self.assertEqual(self.request(self.f.prefix,dict(base_version_id=1,research_cutoff='2026-12-27T00:00:00Z',methodology_hashes=self.f.methods))[0],201)
        for pin in self.f.method_refs:self.upload(pin['path'],(self.f.root/pin['path']).read_bytes())
        t=ContinuationTests('runTest');t.root=self.f.root;t.pins=self.f.all_pins;t.method_refs=self.f.method_refs
        t.archive=web.evaluation_archive();t.store=web.ReviewRunStore(web.operational_db_path(),archive=t.archive)
        def emit(action,**kw):
            result=self.event(action,**kw)
            if result['status_code']==409:raise RunConflict(result['data']['error'])
            if result['status_code']!=200:raise ValueError(str(result))
            return result['data']['run']
        def put(name,value):
            from review_recovery import binding
            r=self.current();identity=None
            for stage,state in r['stages'].items():
                if name in [p['path'] for p in state.get('output_contract',{}).get('outputs',[])]:identity=binding(r,stage)
            return self.upload(name,value,output_binding=identity)
        t.event=emit;t.upload=put
        old=evidence_pack();old['symbol']='NVDA'
        with patch('test_review_continuation.evidence_pack',return_value=old):t.late_fixture()
        return t

    def test_normal_http_amendment_keeps_attempts_dependencies_and_independent_gates(self):
        t=self.amendment_fixture_over_real_routes();before=self.current();manifest,new=t.amendment()
        r=t.event('evidence_amendment',blocker_id='late-fact',manifest=manifest,worker_stopped=True,reason='Synthetic bounded factual correction')
        self.assertEqual(r['input_hashes'],before['input_hashes']);self.assertEqual(r['base_version_id'],1)
        self.assertEqual(r['stages']['evidence_verifier']['attempt'],2)
        self.assertTrue(all(s['status']=='pending' for s in r['stages'].values()))
        self.assertTrue(any(h['state'].get('output_contract') for h in r['stage_history']))
        self.assertEqual(self.event('resolve_blocker',blocker_id='late-fact',reason='Premature approval',evidence=[manifest])['status_code'],409)
        r=t.finish_fresh_evidence(manifest,new)
        self.assertEqual(r['stages']['evidence_verifier']['execution_attempts'],3)
        r=t.event('start',stage='evidence_preflight',agent_id='synthetic-system',input_hash='e'*64)
        proof=self.upload('joint-fresh-preflight.json',dict(synthetic_fixture='Not factual certification'))
        t.event('complete',stage='evidence_preflight',lease_id=r['stages']['evidence_preflight']['lease_id'],artifacts=[proof])
        r=t.event('resolve_blocker',blocker_id='late-fact',reason='Synthetic exact fresh preflight',evidence=[manifest,proof])
        self.assertEqual(r['blockers']['late-fact']['status'],'resolved')
        self.assertEqual(r['blockers']['sotp']['status'],'open');self.assertEqual(r['blockers']['funding']['status'],'open')
        for stage in ['lead','scenario_a']:
            self.assertEqual(self.event('reserve',stage=stage,agent_id='synthetic-premature-'+stage,input_hash='e'*64)['status_code'],409)

    def test_committed_valuation_must_hold_amendment_before_save_receipt(self):
        self.seed_valid_baseline();t=self.amendment_fixture_over_real_routes();manifest,new=t.amendment()
        payload=self.valid_submission();saved=self.tool('submit_agent_scenarios',symbol='NVDA',json_body=payload)
        self.assertEqual(saved['status_code'],201,saved)
        before=self.current();self.assertEqual(before['stages']['save']['status'],'pending')
        result=self.event('evidence_amendment',blocker_id='late-fact',manifest=manifest,worker_stopped=True,
                          reason='Attempted factual amendment after actual committed save')
        replay=self.tool('submit_agent_scenarios',symbol='NVDA',json_body=payload)
        self.assertEqual(replay['status_code'],200,replay)
        self.assertEqual(replay['data']['version_id'],saved['data']['version_id'])
        self.assertEqual(result['status_code'],409,
            'Actual committed Work save must hold amendment for reconciliation; endpoint returned '+str(result['status_code']))
        self.assertEqual(self.current()['revision'],before['revision'])

    def test_valid_save_racing_replacement_is_serialized_by_actual_threaded_routes(self):
        self.seed_valid_baseline();self.setup_dispatch();payload=self.valid_submission();body=self.replacement_body()
        self.assertEqual(self.request('/api/analysis/NVDA/agent-scenarios',dict(payload,dry_run=True))[0],200)
        barrier=threading.Barrier(2);results={}
        def send(key,path,request):
            barrier.wait();results[key]=self.request(path,request)
        threads=[threading.Thread(target=send,args=('save','/api/analysis/NVDA/agent-scenarios',payload)),
                 threading.Thread(target=send,args=('replace','/api/review-runs/'+self.f.run_id+'/replace',body))]
        for t in threads:t.start()
        for t in threads:t.join(10);self.assertFalse(t.is_alive())
        codes=(results['save'][0],results['replace'][0]);self.assertIn(codes,[(201,409),(409,201)],results)
        with closing(web.get_db_connection()) as c, c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],2 if codes[0]==201 else 1)
        if codes[0]==201:
            self.assertNotIn('abandonment',self.current())
            self.assertEqual(self.request('/api/analysis/NVDA/agent-scenarios',payload)[0],200)
        else:self.assertEqual(self.current('joint-new')['revision'],0)

    def test_replacement_does_not_change_other_company_review(self):
        self.setup_dispatch()
        with closing(web.get_db_connection()) as c, c:
            c.execute("INSERT INTO analysis_roots(id,symbol,created_at,updated_at) VALUES(2,'OTHER','test','test')")
            c.execute("INSERT INTO analysis_versions(id,analysis_root_id,version_number,symbol,expected_price,created_at) VALUES(100,2,1,'OTHER',100,'test')")
            c.commit()
        caps=self.tool('get_work_review_capabilities')['data']
        self.assertEqual(self.request('/api/review-runs',dict(symbol='OTHER',run_id='other-review',base_version_id=100,
            input_hashes=caps['methodology_hashes'],save_required=False))[0],201)
        before=self.current('other-review');self.assertEqual(self.replace()['status_code'],201)
        after=self.current('other-review')
        for key in ['revision','stages','input_hashes','status']:self.assertEqual(after[key],before[key])
        self.assertEqual(self.event('start',run_id='other-review',stage='evidence_assembler',agent_id='synthetic-other-host',input_hash='e'*64)['status_code'],200)
        self.assertEqual(self.current('joint-new')['revision'],0)


class JointDocumentationTests(unittest.TestCase):
    def test_current_replacement_instructions_accept_the_seventh_feature(self):
        text=(Path(__file__).parent/'docs/review-replacement.md').read_text()
        self.assertNotIn('the six features',text,'Joint deployment instructions must describe seven features or be count-neutral')


if __name__=='__main__':unittest.main()

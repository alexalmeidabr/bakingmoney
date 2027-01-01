"""Synthetic temporary databases, actual threaded HTTP and stdio MCP.

No real hosts, analytical authors, broker or live BakingMoney records.
"""
import base64
import copy
import hashlib
import json
from contextlib import closing
from pathlib import Path
from concurrent.futures import Future
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

import test_review_reservations_http as fixtures
from agentic_review_provenance import canonical_hash
import web_server as web


def read_reply(stream, timeout=15):
    """Bound a complete JSON-RPC line on Windows pipes as well as Unix."""
    line = Future()

    def read():
        try:
            line.set_result(stream.readline())
        except Exception as exc:
            line.set_exception(exc)

    # A timeout fails the test. Its registered cleanup stops the child and
    # closes the pipe. There is no second request or competing reader.
    threading.Thread(target=read, daemon=True).start()
    return line.result(timeout=timeout)


class SavedResultHTTPTests(unittest.TestCase):
    def test_external_set_commit_without_journal_receipt_holds_amendment(self):
        original=self.valid_submission
        def payload():
            data=original();data.pop('expected_latest_version_id');data.update(mode='add_to_existing',title='Synthetic external set',external_weight=.1)
            return data
        self.valid_submission=payload
        self.committed_save_holds_amendment()

    def test_legacy_unbound_commit_holds_amendment(self):
        original=self.valid_submission
        def payload():
            data=original();data.pop('work_review_run_id');return data
        self.valid_submission=payload
        self.committed_save_holds_amendment()

    def test_new_version_commit_without_journal_receipt_holds_amendment(self):
        self.committed_save_holds_amendment()

    def test_missing_validator_and_database_failure_hold_without_mutation(self):
        import sqlite3
        from review_runs import RunConflict
        t=self.amendment_fixture_over_real_routes();manifest,new=t.amendment();before=self.current()
        body=dict(action='evidence_amendment',event_id='missing-checker',expected_revision=before['revision'],
                  blocker_id='late-fact',manifest=manifest,worker_stopped=True,reason='Synthetic no-validator guard')
        with self.assertRaisesRegex(RunConflict,'verification is unavailable'):
            t.store.update('run',body)
        self.assertEqual(self.current()['revision'],before['revision'])
        with patch('review_saved_results.require_unsaved',side_effect=sqlite3.OperationalError('Synthetic inaccessible DB')):
            result=self.tool('record_work_review_event',run_id='run',json_body=body)
        self.assertEqual(result['status_code'],503,result)
        after=self.current()
        for key in ['revision','stages','stage_history','continuation']:self.assertEqual(after[key],before[key])

    def test_foreign_malformed_and_missing_submission_bindings_cannot_misattribute_saves(self):
        self.seed_valid_baseline();self.f.fixture();body=self.valid_submission()
        for id in ['missing','other-review',False,'']:
            result=self.tool('submit_agent_scenarios',symbol='NVDA',json_body=dict(body,work_review_run_id=id))
            self.assertEqual(result['status_code'],409,result)
        with closing(web.get_db_connection()) as c, c:self.assertEqual(c.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],1)

    def test_save_commit_holds_writer_until_amendment_checks_actual_results(self):
        self.seed_valid_baseline();t=self.amendment_fixture_over_real_routes();manifest,new=t.amendment()
        entered=threading.Event();release=threading.Event();done=threading.Event();results={};errors=[]
        original=web._submit_agent_scenarios
        def paused(*a,**kw):
            entered.set()
            if not release.wait(5):raise AssertionError('Synthetic save barrier timed out')
            return original(*a,**kw)
        payload=self.valid_submission();before=self.current()
        amend=dict(action='evidence_amendment',event_id='racing-amendment',expected_revision=before['revision'],
            blocker_id='late-fact',manifest=manifest,worker_stopped=True,reason='Synthetic racing amendment')
        def send(key,path,body):
            try:results[key]=self.request(path,body)
            except Exception as exc:errors.append(exc)
            finally:
                if key=='amend':done.set()
        with patch.object(web,'_submit_agent_scenarios',side_effect=paused):
            a=threading.Thread(target=send,args=('save','/api/analysis/NVDA/agent-scenarios',payload));a.start()
            self.assertTrue(entered.wait(5))
            b=threading.Thread(target=send,args=('amend','/api/review-runs/run/events',amend));b.start()
            self.assertFalse(done.wait(.05));release.set()
            a.join(10);b.join(10);self.assertFalse(a.is_alive());self.assertFalse(b.is_alive())
        self.assertEqual(errors,[]);self.assertEqual(results['save'][0],201,results)
        self.assertEqual(results['amend'][0],409,results)
        after=self.current()
        for key in ['revision','stages','stage_history','continuation']:self.assertEqual(after[key],before[key])

    def test_lost_actual_save_response_preserves_reconciliation_and_holds_amendment(self):
        import http.client
        self.seed_valid_baseline();t=self.amendment_fixture_over_real_routes();manifest,new=t.amendment()
        original=web.BakingMoneyHandler.send_response;payload=self.valid_submission()
        def drop(handler,status,*a,**kw):
            if handler.path=='/api/analysis/NVDA/agent-scenarios' and status==201:
                handler.close_connection=True;handler.connection.shutdown(2)
                raise ConnectionResetError('Synthetic loopback save reply loss after commit')
            return original(handler,status,*a,**kw)
        with patch.object(web.BakingMoneyHandler,'send_response',new=drop):
            with self.assertRaises(http.client.RemoteDisconnected):self.request('/api/analysis/NVDA/agent-scenarios',payload)
        before=self.current()
        result=self.event('evidence_amendment',blocker_id='late-fact',manifest=manifest,worker_stopped=True,reason='Synthetic post-commit guard')
        self.assertEqual(result['status_code'],409,result);self.assertEqual(self.current()['revision'],before['revision'])
        replay=self.tool('submit_agent_scenarios',symbol='NVDA',json_body=payload)
        self.assertEqual(replay['status_code'],200,replay)
        with closing(web.get_db_connection()) as c, c:self.assertEqual(c.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],2)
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

    def committed_save_holds_amendment(self):
            self.seed_valid_baseline();t=self.amendment_fixture_over_real_routes();manifest,new=t.amendment()
            payload=self.valid_submission();saved=self.tool('submit_agent_scenarios',symbol='NVDA',json_body=payload)
            self.assertEqual(saved['status_code'],201,saved)
            before=self.current();self.assertEqual(before['stages']['save']['status'],'pending')
            result=self.event('evidence_amendment',blocker_id='late-fact',manifest=manifest,worker_stopped=True,
                              reason='Attempted factual amendment after actual committed save')
            replay=self.tool('submit_agent_scenarios',symbol='NVDA',json_body=payload)
            self.assertEqual(replay['status_code'],200,replay)
            self.assertEqual(replay['data'].get('version_id',replay['data'].get('external_scenario',{}).get('id')),
                         saved['data'].get('version_id',saved['data'].get('external_scenario',{}).get('id')))
            self.assertEqual(result['status_code'],409,
                'Actual committed Work save must hold amendment for reconciliation; endpoint returned '+str(result['status_code']))
            self.assertEqual(self.current()['revision'],before['revision'])

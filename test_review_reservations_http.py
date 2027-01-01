import base64
import copy
import hashlib
import json
import unittest
from unittest.mock import patch

from agentic_review_provenance import canonical_hash
from tools.review_run import HTTPStore, HTTPStatusError
from tools.review_recovery import register
import test_evaluation_archive_http as fixtures
import recovery_test_support as support


class ReservationHTTPTests(unittest.TestCase):
    setUp=fixtures.ArchiveHTTPTests.setUp
    tearDown=fixtures.ArchiveHTTPTests.tearDown
    request=fixtures.ArchiveHTTPTests.request

    def fixture(self, archive_changes=None, run_changes=None, archive_base=1, review_kind='full'):
        self.http=HTTPStore(self.url).request
        self.methods,self.method_refs=support.methods(self.root)
        self.all_pins=dict(self.methods,research_cutoff=canonical_hash('synthetic-cutoff'),news_revision11=canonical_hash(11))
        if run_changes: run_changes(self.all_pins)
        self.run_id='synthetic_uber_recovery';self.prefix='/api/evaluations/NVDA/'+self.run_id
        request = dict(symbol='NVDA',run_id=self.run_id,base_version_id=1,input_hashes=self.all_pins,
                       save_required=False,review_kind=review_kind)
        if review_kind == 'challenge':
            # Preserve the legacy waiting-reservation regression on an existing v1 journal.
            import web_server as web
            support.existing_challenge(web.ReviewRunStore(web.operational_db_path()), **request)
        self.http('/api/review-runs', request)
        if archive_base!=1:
            import web_server as web
            from contextlib import closing
            with closing(web.get_db_connection()) as db,db:
                db.execute("INSERT INTO analysis_versions(id,analysis_root_id,version_number,symbol,expected_price,created_at) VALUES(2,1,2,'NVDA',100,'test')")
        archive_pins=dict(self.methods)
        if archive_changes: archive_changes(archive_pins)
        self.http(self.prefix,dict(base_version_id=archive_base,research_cutoff='2026-12-25T00:00:00Z',methodology_hashes=archive_pins))
        self.input_raw=b'{"complete":"synthetic role input"}';(self.root/'input.json').write_bytes(self.input_raw)
        self.input_pin=dict(path='input.json',sha256=hashlib.sha256(self.input_raw).hexdigest(),bytes=len(self.input_raw))

    def event(self, action, **body):
        r=self.http('/api/review-runs/'+self.run_id)['run']
        return self.http('/api/review-runs/'+self.run_id+'/events',dict(expected_revision=r['revision'],event_id=action+'-'+str(r['revision']),action=action,**body))['run']

    def start(self):
        r=self.event('start',stage='evidence_assembler',agent_id='actual-fixture-author',input_hash=canonical_hash(json.loads(self.input_raw)))
        from review_recovery import binding
        return dict(version='review_archive_plan_v1',binding=binding(r,'evidence_assembler'),dependencies=[self.input_pin,*self.method_refs],
            outputs=[dict(path='a.json',kind='output'),dict(path='a-handoff.json',kind='handoff')])

    def test_ten_canonical_plus_two_context_registers_without_dropping_pins(self):
        self.fixture();plan=self.start()
        register(plan,self.root,self.http)
        r=self.http('/api/review-runs/'+self.run_id)['run']
        c=r['stages']['evidence_assembler']['output_contract']
        self.assertEqual(c['binding']['methodology_hashes'],self.all_pins)
        self.assertEqual(len(c['binding']['methodology_hashes']),12)
        self.assertEqual(self.http(self.prefix)['evaluation']['methodology_hashes'],self.methods)
        register(plan,self.root,self.http)

    def test_missing_or_changed_canonical_archive_pin_rejected(self):
        for change in (lambda pins:pins.pop(next(iter(pins))),lambda pins:pins.update({next(iter(pins)):'f'*64})):
            with self.subTest(change=change):
                t=ReservationHTTPTests();t.setUp()
                try:
                    t.fixture(archive_changes=change)
                    with self.assertRaises(HTTPStatusError):register(t.start(),t.root,t.http)
                finally:t.tearDown();t.doCleanups()

    def test_declared_context_pin_changes_are_rejected_through_event_entry_point(self):
        self.fixture();plan=self.start()
        support.upload_methods(self.root,self.method_refs,self.http,self.prefix)
        self.http(self.prefix+'/files',dict(path='input.json',sha256=self.input_pin['sha256'],total_bytes=len(self.input_raw),offset=0,content_base64=base64.b64encode(self.input_raw).decode()))
        for key in ('research_cutoff','news_revision11'):
            pins=dict(self.all_pins);pins[key]='e'*64
            with self.subTest(key=key),self.assertRaises(HTTPStatusError):
                self.event('output_contract',stage='evidence_assembler',lease_id=plan['binding']['lease_id'],
                    input_hashes=pins,dependencies=plan['dependencies'],outputs=plan['outputs'])

    def test_missing_run_canonical_pin_and_changed_archive_context_are_rejected(self):
        for target in ('run','context'):
            with self.subTest(target=target):
                t=ReservationHTTPTests();t.setUp()
                try:
                    if target == 'run':
                        # New admission rejects a partial set. Also exercise registration
                        # against a pre-existing journal whose canonical pin is missing.
                        import web_server as web
                        with self.assertRaises(HTTPStatusError):
                            t.fixture(run_changes=lambda pins: pins.pop(next(iter(pins))))
                        t.fixture()
                        del t.all_pins[next(iter(t.methods))]
                        with web.ReviewRunStore(web.operational_db_path()).connect() as c:
                            c.execute("UPDATE work_review_runs SET data=json_set(data,'$.input_hashes',json(?)) WHERE id=?",
                                      (json.dumps(t.all_pins), t.run_id))
                    else:t.fixture(archive_changes=lambda pins:pins.update(research_cutoff='f'*64))
                    with self.assertRaises(HTTPStatusError):register(t.start(),t.root,t.http)
                finally:t.tearDown();t.doCleanups()

    def test_wrong_archive_baseline_rejected_over_http(self):
        self.fixture(archive_base=2)
        with self.assertRaises(HTTPStatusError):register(self.start(),self.root,self.http)

    def test_wrong_archive_baseline_or_run_identity_is_rejected(self):
        import web_server as web
        self.fixture();plan=self.start()
        archive=web.evaluation_archive();original=archive.get
        for key,value in [('base_version_id',2),('run_id','wrong-run'),('symbol','OTHER')]:
            def wrong(symbol,run):
                m=original(symbol,run);m[key]=value;return m
            with self.subTest(key=key),patch.object(archive,'get',side_effect=wrong):
                # Test core server entry on the same disposable archive instance.
                from review_recovery import validate_archive_event
                r=self.http('/api/review-runs/'+self.run_id)['run']
                with self.assertRaises(ValueError):validate_archive_event(archive,r,dict(action='output_contract',stage='evidence_assembler',
                    lease_id=plan['binding']['lease_id'],dependencies=plan['dependencies'],outputs=plan['outputs']))

    def stop_proof(self, r, stage='evidence_assembler', activation_state='never_activated'):
        from review_recovery import binding
        raw_host=dict(host_agent_id=r['stages'][stage]['agent_id'],state='stopped',activation_state=activation_state,
            binding=binding(r,stage),host_event_id='synthetic-host-terminal-event',receipt_source='host_controller')
        host=self.put('host-stop-'+str(r['revision'])+'.json',json.dumps(raw_host).encode())
        proof=dict(version='review_reservation_stop_v1',binding=binding(r,stage),activation_state=activation_state,
            host_stopped=True,host_receipt=host)
        return self.put('stop-proof-'+str(r['revision'])+'.json',json.dumps(proof).encode())

    def put(self,name,raw):
        pin=dict(path=name,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        self.http(self.prefix+'/files',dict(path=name,sha256=pin['sha256'],total_bytes=len(raw),offset=0,content_base64=base64.b64encode(raw).decode()))
        return pin

    def approve(self,proof,stage='evidence_assembler'):
        import web_server as web
        from review_runs import ReviewRunStore
        from review_reservations import approve_stop
        store=ReviewRunStore(web.operational_db_path(),archive=web.evaluation_archive())
        return approve_stop(store,self.run_id,stage,dict(proof=proof,worker_stopped=True,reason='Independent fixture controller verified waiting-only stop'),'synthetic-local-administrator')

    def reserve(self, agent='reserved-host'):
        return self.event('reserve',stage='evidence_assembler',agent_id=agent,input_hash=canonical_hash(json.loads(self.input_raw)))

    def plan(self,r,stage='evidence_assembler'):
        from review_recovery import binding
        lease=r['stages'][stage]['lease_id']
        return dict(version='review_archive_plan_v1',binding=binding(r,stage),dependencies=[self.input_pin,*self.method_refs],
            outputs=[dict(path=lease+'-raw.json',kind='output'),dict(path=lease+'-handoff.json',kind='handoff')])

    def test_reservation_contract_then_activation_counts_execution_once(self):
        self.fixture();r=self.reserve();s=r['stages']['evidence_assembler']
        self.assertEqual(r.get('execution_status'),'prepared')
        self.assertEqual(r.get('execution_elapsed_seconds'),0)
        self.assertEqual((s['status'],s['execution_attempts']),('reserved',0))
        self.assertNotIn('started_at',s)
        with self.assertRaises(HTTPStatusError):self.event('activate',stage='evidence_assembler',lease_id=s['lease_id'],activation_id='dispatch-1')
        register(self.plan(r),self.root,self.http)
        r=self.event('activate',stage='evidence_assembler',lease_id=s['lease_id'],activation_id='dispatch-1')
        self.assertEqual((r['stages']['evidence_assembler']['status'],r['stages']['evidence_assembler']['execution_attempts']),('running',1))
        self.assertEqual(r.get('execution_status'),'running')
        self.assertEqual(r.get('execution_started_at'),r['stages']['evidence_assembler']['started_at'])
        self.assertGreaterEqual(r.get('execution_elapsed_seconds'),0)
        with self.assertRaises(HTTPStatusError):self.event('activate',stage='evidence_assembler',lease_id=s['lease_id'],activation_id='dispatch-2')

    def test_confirmed_never_activated_reservation_can_be_cancelled_without_execution_credit(self):
        self.fixture();r=self.reserve();before=copy.deepcopy(r['stages']['evidence_assembler']);proof=self.stop_proof(r)
        self.approve(proof)
        r=self.event('cancel_reservation',stage='evidence_assembler',lease_id=before['lease_id'],worker_stopped=True,proof=proof,reason='Host confirms waiting-only stop')
        self.assertEqual(r['stages']['evidence_assembler']['status'],'pending')
        self.assertEqual(r['stages']['evidence_assembler']['attempt'],before['attempt'])
        self.assertEqual(r['stages']['evidence_assembler']['execution_attempts'],0)
        self.assertEqual(r['stage_history'][-1]['state'],{k:v for k,v in before.items() if k not in {'health','execution_budget_used'}})
        r=self.reserve('new-host');self.assertEqual(r['stages']['evidence_assembler']['execution_attempts'],0)

    def test_uncertain_or_committed_activation_cannot_be_refunded(self):
        self.fixture();r=self.reserve();lease=r['stages']['evidence_assembler']['lease_id']
        proof=self.stop_proof(r,activation_state='unknown')
        with self.assertRaises(HTTPStatusError):self.event('cancel_reservation',stage='evidence_assembler',lease_id=lease,worker_stopped=True,proof=proof,reason='Unknown dispatch')
        register(self.plan(r),self.root,self.http)
        r=self.event('activate',stage='evidence_assembler',lease_id=lease,activation_id='possibly-delivered')
        proof=self.stop_proof(r)
        with self.assertRaises(HTTPStatusError):self.event('cancel_reservation',stage='evidence_assembler',lease_id=lease,worker_stopped=True,proof=proof,reason='Cannot refund committed dispatch')

    def test_two_real_executions_exhaust_budget_even_after_reservation_cancellations(self):
        self.fixture()
        for index in range(2):
            r=self.reserve('host-'+str(index));lease=r['stages']['evidence_assembler']['lease_id']
            register(self.plan(r),self.root,self.http)
            r=self.event('activate',stage='evidence_assembler',lease_id=lease,activation_id='dispatch-'+str(index))
            r=self.event('block',stage='evidence_assembler',lease_id=lease,failure_kind='infrastructure_interruption',message='Confirmed interrupted execution')
            if index==0:self.event('retry',stage='evidence_assembler',worker_stopped=True,reason='One bounded actual execution remains')
        self.assertEqual(r['stages']['evidence_assembler']['execution_attempts'],2)
        with self.assertRaises(HTTPStatusError):self.event('retry',stage='evidence_assembler',worker_stopped=True,reason='No third execution')
        with self.assertRaises(HTTPStatusError):self.reserve('third-host')

    def test_invalidation_cannot_release_waiting_host_or_refund_actual_execution(self):
        self.fixture();r=self.reserve()
        for stage,extra in [('evidence_assembler',{}),('all',dict(input_hashes=dict(self.all_pins,research_cutoff='f'*64)))]:
            with self.subTest(stage=stage),self.assertRaises(HTTPStatusError):
                self.event('invalidate',stage=stage,reason='Cannot orphan waiting host',worker_stopped=True,**extra)
        lease=r['stages']['evidence_assembler']['lease_id'];register(self.plan(r),self.root,self.http)
        self.event('activate',stage='evidence_assembler',lease_id=lease,activation_id='consumed')
        self.event('block',stage='evidence_assembler',lease_id=lease,failure_kind='infrastructure_interruption',message='Executed then host lost')
        r=self.event('invalidate',stage='evidence_assembler',worker_stopped=True,reason='Changed input does not refund',new_input_hash='e'*64)
        self.assertEqual(r['stages']['evidence_assembler']['execution_attempts'],1)
        r=self.event('invalidate',stage='all',reason='New global input still retains budget',input_hashes=dict(self.all_pins,research_cutoff='f'*64))
        self.assertEqual(r['stages']['evidence_assembler']['execution_attempts'],1)

    def test_uploaded_host_json_alone_cannot_authorize_refund(self):
        self.fixture();r=self.reserve();proof=self.stop_proof(r)
        with self.assertRaises(HTTPStatusError):self.event('cancel_reservation',stage='evidence_assembler',lease_id=r['stages']['evidence_assembler']['lease_id'],worker_stopped=True,reason='Client narrative is not independent approval',proof=proof)

    def test_failed_committed_dispatch_requires_stop_before_retry_or_invalidation(self):
        self.fixture();r=self.reserve();lease=r['stages']['evidence_assembler']['lease_id']
        register(self.plan(r),self.root,self.http)
        self.event('activate',stage='evidence_assembler',lease_id=lease,activation_id='uncertain-dispatch')
        r=self.event('fail',stage='evidence_assembler',lease_id=lease,failure_kind='infrastructure_interruption',message='Delivery acknowledgment lost; host status unknown')
        revision=r['revision']
        for action,stage,extra in [('retry','evidence_assembler',{}),('invalidate','evidence_assembler',{}),
                ('invalidate','all',dict(input_hashes=dict(self.all_pins,research_cutoff='f'*64)))]:
            with self.subTest(action=action,stage=stage),self.assertRaises(HTTPStatusError):
                self.event(action,stage=stage,reason='Unknown host must remain held',**extra)
        r=self.http('/api/review-runs/'+self.run_id)['run']
        self.assertEqual(r['revision'],revision)
        self.assertEqual(r['stages']['evidence_assembler']['lease_id'],lease)
        self.assertEqual(r['stages']['evidence_assembler']['execution_attempts'],1)
        self.event('retry',stage='evidence_assembler',worker_stopped=True,reason='Host terminal stop independently confirmed')
        r=self.reserve('confirmed-next-host');register(self.plan(r),self.root,self.http)
        r=self.event('activate',stage='evidence_assembler',lease_id=r['stages']['evidence_assembler']['lease_id'],activation_id='second-real-execution')
        self.assertEqual(r['stages']['evidence_assembler']['execution_attempts'],2)

    def test_terminal_challenge_decision_requires_waiting_reservation_reconciliation(self):
        for waiting_state in ('reserved','blocked','failed'):
            for decision in ('no_change','supplement_only'):
                with self.subTest(waiting_state=waiting_state,decision=decision):
                    t=ReservationHTTPTests();t.setUp()
                    try:
                        t.fixture(review_kind='challenge');r=t.reserve();lease=r['stages']['evidence_assembler']['lease_id']
                        if waiting_state!='reserved':
                            t.event('block' if waiting_state=='blocked' else 'fail',stage='evidence_assembler',lease_id=lease,failure_kind='infrastructure_interruption',message='Waiting host interrupted before activation')
                        pin=t.put('challenge-review.json',b'{"fixture":"independent original"}')
                        for i in range(3):
                            t.event('activity',activity=dict(id='review-'+str(i),label='Independent review',kind='agent',agent_id='reviewer-'+str(i),input_hash='e'*64,status='completed',artifacts=[pin]))
                        before=t.http('/api/review-runs/'+t.run_id)['run']
                        event=dict(decision=decision,reason='Reviewed original evidence',reviewers=['review-'+str(i) for i in range(3)],artifacts=[pin])
                        with t.assertRaises(HTTPStatusError):t.event('challenge_decision',**event)
                        r=t.http('/api/review-runs/'+t.run_id)['run']
                        t.assertEqual(r['revision'],before['revision'])
                        t.assertNotIn('challenge_decision',r)
                        proof=t.stop_proof(r);t.approve(proof)
                        t.event('cancel_reservation',stage='evidence_assembler',lease_id=lease,worker_stopped=True,proof=proof,reason='Genuine waiting-only host stop independently verified')
                        r=t.event('challenge_decision',**event)
                        t.assertEqual(r['status'],'completed')
                        t.assertEqual(r['stages']['evidence_assembler']['execution_attempts'],0)
                        t.assertEqual(len(r['reservation_reconciliations']),1)
                    finally:t.tearDown();t.doCleanups()

    def test_analytical_failure_cannot_be_reclassified_as_never_activated(self):
        self.fixture();self.start();r=self.http('/api/review-runs/'+self.run_id)['run'];lease=r['stages']['evidence_assembler']['lease_id']
        r=self.event('block',stage='evidence_assembler',lease_id=lease,failure_kind='analytical_validation',message='Economic gate failed')
        proof=self.stop_proof(r)
        with self.assertRaises(ValueError):self.approve(proof)
        with self.assertRaises(HTTPStatusError):self.event('reconcile_reservation',stage='evidence_assembler',lease_id=lease,worker_stopped=True,reason='Must retain economic failure',proof=proof)

    def test_legacy_attempt_two_recovery_preserves_exact_completed_c_and_history(self):
        import web_server as web
        self.fixture()
        # Synthetic analogue of UBER: A executed once, then a failed waiting
        # reservation used legacy start; C's accepted originals predate it.
        c=[self.put(name,json.dumps(dict(independent='accepted original C',companion=name)).encode()) for name in
            ('scenario_c_raw.json','scenario_c_financials.json','scenario_c_companion.json','scenario_c.md','scenario_c_handoff.json')]
        from review_runs import ReviewRunStore
        with ReviewRunStore(web.operational_db_path()).connect() as db:
            row=db.execute('SELECT data FROM work_review_runs WHERE id=?',(self.run_id,)).fetchone();r=json.loads(row[0])
            for stage in ('evidence_assembler','omission_auditor','evidence_verifier','evidence_preflight','variable_evidence','variable_challenger','variable_impact','lead','variables_preflight'):
                r['stages'][stage]=dict(status='completed',attempt=1)
            r['stages']['scenario_c']=dict(status='completed',attempt=1,agent_id='original-independent-C',lease_id='original-c-lease',input_hash=canonical_hash(json.loads(self.input_raw)),artifacts=c,started_at=1,finished_at=2)
            db.execute('UPDATE work_review_runs SET data=? WHERE id=?',(json.dumps(r),self.run_id))
        c_before=copy.deepcopy(r['stages']['scenario_c'])
        self.event('start',stage='scenario_a',agent_id='original-A',input_hash=canonical_hash(json.loads(self.input_raw)))
        r=self.http('/api/review-runs/'+self.run_id)['run']
        self.event('progress',stage='scenario_a',lease_id=r['stages']['scenario_a']['lease_id'],message='Actual first analysis')
        self.event('block',stage='scenario_a',lease_id=r['stages']['scenario_a']['lease_id'],failure_kind='infrastructure_interruption',message='First executed attempt interrupted')
        self.event('retry',stage='scenario_a',worker_stopped=True,reason='One actual execution remains')
        r=self.event('start',stage='scenario_a',agent_id='waiting-A',input_hash=canonical_hash(json.loads(self.input_raw)))
        lease=r['stages']['scenario_a']['lease_id']
        # Reproduce rejected contract pins without creating any analytical work.
        with patch('review_recovery.validate_archive_event',side_effect=ValueError('Managed archive baseline/methodology pins differ')):
            with self.assertRaises(HTTPStatusError):register(self.plan(r,'scenario_a'),self.root,self.http)
        r=self.event('block',stage='scenario_a',lease_id=lease,failure_kind='infrastructure_interruption',message='Rejected contract, host remained waiting')
        prior=copy.deepcopy(r['stages']['scenario_a']);proof=self.stop_proof(r,'scenario_a');self.approve(proof,'scenario_a')
        r=self.event('reconcile_reservation',stage='scenario_a',lease_id=lease,worker_stopped=True,proof=proof,reason='Verified never-activated legacy reservation')
        self.assertEqual(r['stages']['scenario_a']['attempt'],2)
        self.assertEqual(r['stages']['scenario_a']['execution_attempts'],1)
        self.assertEqual(r['stages']['scenario_c'],dict(c_before,health='completed'))
        self.assertEqual(r['stage_history'][-1]['state'],{k:v for k,v in prior.items() if k!='health'})
        for original in c:self.assertEqual(self.http(self.prefix+'/files/'+original['path'])['sha256'],original['sha256'])
        r=self.event('reserve',stage='scenario_a',agent_id='resumed-A',input_hash=canonical_hash(json.loads(self.input_raw)))
        register(self.plan(r,'scenario_a'),self.root,self.http)
        r=self.event('activate',stage='scenario_a',lease_id=r['stages']['scenario_a']['lease_id'],activation_id='last-real-execution')
        self.assertEqual(r['stages']['scenario_a']['execution_attempts'],2)
        self.assertEqual(r['stages']['scenario_c'],dict(c_before,health='completed'))

    def test_duplicate_lost_ack_activation_and_concurrent_reservation_requests(self):
        from concurrent.futures import ThreadPoolExecutor
        self.fixture();path='/api/review-runs/'+self.run_id+'/events'
        event=dict(action='reserve',stage='evidence_assembler',event_id='stable-reserve',expected_revision=0,agent_id='host-once',input_hash=canonical_hash(json.loads(self.input_raw)))
        with ThreadPoolExecutor(2) as pool:responses=list(pool.map(lambda _:self.http(path,event),range(2)))
        self.assertEqual(responses[0]['run']['stages']['evidence_assembler']['lease_id'],responses[1]['run']['stages']['evidence_assembler']['lease_id'])
        r=responses[0]['run'];register(self.plan(r),self.root,self.http);r=self.http('/api/review-runs/'+self.run_id)['run']
        activation=dict(action='activate',stage='evidence_assembler',event_id='stable-activation',expected_revision=r['revision'],lease_id=r['stages']['evidence_assembler']['lease_id'],activation_id='host-delivery-once')
        self.http(path,activation) # Simulate lost acknowledgement, resend identical bytes.
        r=self.http(path,activation)['run'];self.assertEqual(r['stages']['evidence_assembler']['execution_attempts'],1)
        with self.assertRaises(HTTPStatusError):self.http(path,dict(activation,event_id='new-event',expected_revision=r['revision']))
        with self.assertRaises(HTTPStatusError):self.http(path,dict(activation,activation_id='different-host-delivery'))

    def test_concurrent_and_interrupted_recovery_is_atomic_and_idempotent(self):
        from concurrent.futures import ThreadPoolExecutor
        import review_reservations
        self.fixture();r=self.reserve();proof=self.stop_proof(r);self.approve(proof)
        event=dict(action='cancel_reservation',stage='evidence_assembler',event_id='cancel-once',expected_revision=r['revision'],lease_id=r['stages']['evidence_assembler']['lease_id'],worker_stopped=True,proof=proof,reason='Verified waiting-only host stop')
        path='/api/review-runs/'+self.run_id+'/events'
        with patch.object(review_reservations,'preserve_attempts',side_effect=ValueError('Synthetic interruption inside transaction')):
            with self.assertRaises(HTTPStatusError):self.http(path,event)
        self.assertEqual(self.http('/api/review-runs/'+self.run_id)['run']['revision'],r['revision'])
        with ThreadPoolExecutor(2) as pool:list(pool.map(lambda _:self.http(path,event),range(2)))
        r=self.http('/api/review-runs/'+self.run_id)['run']
        self.assertEqual(len(r['reservation_reconciliations']),1)
        self.assertEqual(len(r['stage_history']),1)
        with self.assertRaises(HTTPStatusError):self.http(path,dict(event,event_id='conflicting-recovery'))

    def test_real_named_mcp_entry_point_replays_reservation(self):
        import bakingmoney_mcp_server as mcp
        import http.client
        self.fixture();connection=http.client.HTTPConnection
        event=dict(action='reserve',stage='evidence_assembler',event_id='mcp-reserve-once',expected_revision=0,agent_id='mcp-host',input_hash=canonical_hash(json.loads(self.input_raw)))
        request=dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name='record_work_review_event',arguments=dict(run_id=self.run_id,json_body=event)))
        with patch.object(mcp.http.client,'HTTPConnection',side_effect=lambda *a,**kw:connection('127.0.0.1',self.server.server_port,timeout=5)):
            result=mcp.result_for(request)['result'];replay=mcp.result_for(request)['result']
            def bridge(path,body=None):
                if body is not None and path.endswith('/events'):
                    name='record_work_review_event';arguments=dict(run_id=self.run_id,json_body=body)
                else:
                    from urllib.parse import urlsplit,parse_qsl
                    url=urlsplit(path)
                    name='call_bakingmoney_api';arguments=dict(method='POST' if body is not None else 'GET',path=url.path)
                    if url.query:arguments['query']=dict(parse_qsl(url.query))
                    if body is not None:arguments['json_body']=body
                response=mcp.result_for(dict(id=2,method='tools/call',params=dict(name=name,arguments=arguments)))['result']
                self.assertFalse(response['isError'],response)
                return response['structuredContent']['data']
            r=result['structuredContent']['data']['run']
            register(self.plan(r),self.root,bridge)
            r=bridge('/api/review-runs/'+self.run_id)['run']
            activated=bridge('/api/review-runs/'+self.run_id+'/events',dict(action='activate',stage='evidence_assembler',event_id='mcp-activate',expected_revision=r['revision'],lease_id=r['stages']['evidence_assembler']['lease_id'],activation_id='mcp-dispatch'))
            self.assertEqual(activated['run']['stages']['evidence_assembler']['execution_attempts'],1)
        self.assertFalse(result['isError']);self.assertFalse(replay['isError'])
        self.assertEqual(result['structuredContent']['data']['run']['stages']['evidence_assembler']['lease_id'],replay['structuredContent']['data']['run']['stages']['evidence_assembler']['lease_id'])

    def test_local_approval_cli_and_full_backup_restore_preserve_proof_and_hold(self):
        import web_server as web
        import subprocess,sys
        from tools.review_run import HTTPStore
        self.fixture();r=self.reserve();proof=self.stop_proof(r)
        event=dict(proof=proof,worker_stopped=True,reason='Original synthetic host controller independently checked')
        source=self.root/'release-event.json';source.write_text(json.dumps(event))
        command=[sys.executable,'tools/review_recovery.py','approve-stop','--database',str(web.operational_db_path()),
            '--archive-root',str(web.evaluation_archive().root),'--operator','synthetic-cli-admin','--run',self.run_id,
            '--stage','evidence_assembler','--event',str(source)]
        first=subprocess.run(command,capture_output=True,text=True,check=True)
        second=subprocess.run(command,capture_output=True,text=True,check=True)
        self.assertEqual(json.loads(first.stdout),json.loads(second.stdout))
        code,package=self.request('/api/backup/export?include_env=0',raw=True);self.assertEqual(code,200)
        from urllib.request import Request,urlopen
        with urlopen(Request(self.url+'/api/backup/import',data=package,headers={'Content-Type':'application/zip'}),timeout=10) as response:
            self.assertTrue(json.load(response)['success'])
        r=HTTPStore(self.url).request('/api/review-runs/'+self.run_id)['run']
        self.assertTrue(r['restore_reconciliation_required'])
        from review_runs import ReviewRunStore
        with ReviewRunStore(web.operational_db_path()).connect() as db:
            saved=json.loads(db.execute('SELECT data FROM work_review_stop_approvals WHERE run_id=?',(self.run_id,)).fetchone()[0])
        self.assertEqual(saved,json.loads(first.stdout))
        with self.assertRaises(HTTPStatusError):self.event('cancel_reservation',stage='evidence_assembler',lease_id=r['stages']['evidence_assembler']['lease_id'],**event)
        self.event('reconcile_restore',worker_stopped=True,reason='Exact originals and stopped workers checked')
        r=self.event('cancel_reservation',stage='evidence_assembler',lease_id=r['stages']['evidence_assembler']['lease_id'],**event)
        self.assertEqual(r['stages']['evidence_assembler']['execution_attempts'],0)

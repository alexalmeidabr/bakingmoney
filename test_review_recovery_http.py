import base64
import hashlib
import json
import unittest
from agentic_review_provenance import canonical_hash
import test_evaluation_archive_http as fixtures
import recovery_test_support as support


class RecoveryHTTPTests(unittest.TestCase):
    def setUp(self):
        fixtures.ArchiveHTTPTests.setUp(self)
        self.methodology,self.method_refs=support.methods(self.root)
    tearDown=fixtures.ArchiveHTTPTests.tearDown
    request=fixtures.ArchiveHTTPTests.request

    def parallel_writers(self):
        from tools.review_run import HTTPStore
        from tools.review_recovery import register
        from review_recovery import binding
        request=HTTPStore(self.url).request
        request('/api/review-runs',dict(symbol='NVDA',base_version_id=1,input_hashes=self.methodology,run_id='owners',save_required=False))
        request('/api/evaluations/NVDA/owners',dict(base_version_id=1,research_cutoff='2026-12-25T00:00:00Z',methodology_hashes=self.methodology))
        raw=b'{}';(self.root/'input.json').write_bytes(raw)
        dep=dict(path='input.json',sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        plans=[]
        for author,stage in [('a','evidence_assembler'),('b','omission_auditor')]:
            r=request('/api/review-runs/owners')['run']
            r=request('/api/review-runs/owners/events',dict(expected_revision=r['revision'],action='start',stage=stage,agent_id=author,input_hash=canonical_hash({})))['run']
            plan=dict(version='review_archive_plan_v1',binding=binding(r,stage),dependencies=[dep,*self.method_refs],outputs=[dict(path=author+'.json',kind='output'),dict(path=author+'-handoff.json',kind='handoff')])
            register(plan,self.root,request);plans.append(plan)
        return request,plans

    def test_preserve_rejects_foreign_additional_output_before_any_upload(self):
        from tools.review_recovery import preserve
        request,(a,b)=self.parallel_writers();files=[]
        for name in ['a.json','a-handoff.json','b.json']:
            raw=json.dumps({'author':'a','path':name}).encode();(self.root/name).write_bytes(raw)
            files.append(dict(path=name,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw)))
        with self.assertRaises(ValueError):preserve(a,self.root,files,request)
        self.assertEqual(set(request('/api/evaluations/NVDA/owners')['evaluation']['files']),{'input.json',*self.methodology})

    def test_server_rejects_foreign_or_unbound_reserved_upload_before_writing(self):
        request,(a,b)=self.parallel_writers();raw=b'{"actual":"B"}'
        prefix='/api/evaluations/NVDA/owners'
        body=dict(path='b.json',sha256=hashlib.sha256(raw).hexdigest(),total_bytes=len(raw),offset=0,content_base64=base64.b64encode(raw).decode())
        for identity in (None,a['binding']):
            candidate=dict(body)
            if identity:candidate['output_binding']=identity
            code,_=self.request(prefix+'/files',candidate)
            self.assertEqual(code,400)
            self.assertNotIn('b.json',request(prefix)['evaluation']['files'])
        self.assertEqual(self.request(prefix+'/files',dict(body,output_binding=b['binding']))[0],200)
        self.assertEqual(request(prefix)['evaluation']['files']['b.json']['sha256'],body['sha256'])

    def test_server_rechecks_a_claim_registered_after_helper_preflight(self):
        from tools.review_recovery import preserve
        from tools.review_run import HTTPStatusError
        request,(a,b)=self.parallel_writers();files=[];claimed=False
        for name in ['a.json','a-handoff.json','late.json']:
            raw=json.dumps({'author':'a','path':name}).encode();(self.root/name).write_bytes(raw)
            files.append(dict(path=name,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw)))
        def claim_during_upload(path,body=None):
            nonlocal claimed
            if body and body.get('path')=='late.json' and not claimed:
                claimed=True
                r=request('/api/review-runs/owners')['run']
                r=request('/api/review-runs/owners/events',dict(expected_revision=r['revision'],action='activity',activity=dict(
                    id='late-author',label='Late author',kind='agent',agent_id='late-host',input_hash=canonical_hash({}),stage='omission_auditor',status='running')))['run']
                request('/api/review-runs/owners/events',dict(expected_revision=r['revision'],action='output_contract',
                    stage='omission_auditor',activity_id='late-author',lease_id='late-author',dependencies=a['dependencies'],
                    outputs=[dict(path='late.json',kind='output'),dict(path='late-handoff.json',kind='handoff')]))
            return request(path,body)
        with self.assertRaises(HTTPStatusError):preserve(a,self.root,files,claim_during_upload)
        names=set(request('/api/evaluations/NVDA/owners')['evaluation']['files'])
        self.assertNotIn('late.json',names)
        self.assertTrue({'a.json','a-handoff.json'}<=names)

    def test_contract_bundle_and_recovery_use_real_archive_and_never_create_version(self):
        from review_recovery import binding
        run='durable-http'; path='/api/review-runs/'+run
        self.assertEqual(self.request('/api/review-runs',dict(symbol='NVDA',base_version_id=1,
            input_hashes=self.methodology,run_id=run,save_required=False))[0],201)
        self.assertEqual(self.request('/api/evaluations/NVDA/'+run,dict(base_version_id=1,
            research_cutoff='2026-12-25T00:00:00Z',methodology_hashes=self.methodology))[0],201)
        code,data=self.request(path+'/events',dict(expected_revision=0,action='start',stage='evidence_assembler',
            agent_id='real-host',input_hash=canonical_hash({}))); self.assertEqual(code,200)
        lease=data['run']['stages']['evidence_assembler']['lease_id']
        invalid_route=dict(expected_revision=1,action='progress',stage='evidence_assembler',lease_id=lease,message='Must not mutate recovery GET')
        self.assertEqual(self.request(path+'/recovery',invalid_route)[0],404)
        self.assertEqual(self.request(path)[1]['run']['revision'],1)
        def upload(name,raw):
            p=dict(path=name,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
            body=dict(path=name,sha256=p['sha256'],total_bytes=len(raw),offset=0,content_base64=base64.b64encode(raw).decode())
            if name in {'raw.json','handoff.json','bundle.json'}:body['output_binding']=binding(self.request(path)[1]['run'],'evidence_assembler')
            self.assertEqual(self.request('/api/evaluations/NVDA/'+run+'/files',body)[0],200)
            return p
        dep=upload('input.json',b'{}')
        for pin in self.method_refs:upload(pin['path'],(self.root/pin['path']).read_bytes())
        event=dict(expected_revision=1,action='output_contract',stage='evidence_assembler',lease_id=lease,
            dependencies=[dep,*self.method_refs],outputs=[dict(path='raw.json',kind='output'),dict(path='handoff.json',kind='handoff')])
        self.assertEqual(self.request(path+'/events',event)[0],200)
        self.assertEqual(self.request(path+'/recovery')[1]['recovery']['stages']['evidence_assembler']['output_state'],'no_output')
        event['dependencies']=[dict(dep,sha256='f'*64)]
        self.assertEqual(self.request(path+'/events',event)[0],409)
        data=self.request(path)[1]['run']; s=data['stages']['evidence_assembler']
        files=[upload('raw.json',b'{"original":1}'),upload('handoff.json',b'{"receipts":[]}')]
        manifest=upload('bundle.json',json.dumps(dict(version='review_output_bundle_v1',
            binding=binding(data,'evidence_assembler'),contract=s['output_contract'],files=files)).encode())
        self.assertEqual(self.request(path+'/events',dict(expected_revision=2,action='output_bundle',
            stage='evidence_assembler',lease_id=lease,manifest=manifest))[0],200)
        self.assertEqual(self.request(path+'/events',dict(expected_revision=3,action='block',stage='evidence_assembler',
            lease_id=lease,failure_kind='infrastructure_interruption',message='Host lost'))[0],200)
        p=self.request(path+'/recovery')[1]['recovery']['stages']['evidence_assembler']
        self.assertEqual((p['output_state'],p['analytical_gate']),('bundle_verified','blocked'))
        self.assertEqual(self.request(path+'/events',dict(expected_revision=4,action='recover_output',
            stage='evidence_assembler',lease_id=lease,worker_stopped=True,reason='Fresh session verified'))[0],200)
        # A duplicate recovery cannot reopen a running invocation or dispatch anything.
        self.assertEqual(self.request(path+'/events',dict(expected_revision=5,action='recover_output',
            stage='evidence_assembler',lease_id=lease,worker_stopped=True,reason='Again'))[0],409)
        import web_server as web
        c=web.get_db_connection()
        try: self.assertEqual(c.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],1)
        finally: c.close()

    def test_mcp_exposes_read_only_recovery_route(self):
        import bakingmoney_mcp_server as m
        self.assertTrue(any(p.fullmatch('/api/review-runs/run/recovery') for p in m.ROUTES['GET']))
        self.assertIn(('get_work_review_recovery','GET','/api/review-runs/{run_id}/recovery'),m.ENDPOINTS)

    def test_writer_preserves_first_file_when_transport_dies_and_restores_exact_originals(self):
        from tools.review_recovery import register, preserve, restore
        from tools.review_run import HTTPStore
        request=HTTPStore(self.url).request
        request('/api/review-runs',dict(symbol='NVDA',base_version_id=1,input_hashes=self.methodology,run_id='writer',save_required=False))
        request('/api/evaluations/NVDA/writer',dict(base_version_id=1,research_cutoff='2026-12-25T00:00:00Z',methodology_hashes=self.methodology))
        run=request('/api/review-runs/writer/events',dict(expected_revision=0,action='start',stage='evidence_assembler',agent_id='host',input_hash=canonical_hash({'whole':'input'})))['run']
        from review_recovery import binding
        def pin(name,raw):
            (self.root/name).write_bytes(raw)
            return dict(path=name,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        dep=pin('input.json',b'{"whole":"input"}')
        files=[pin('original.md',b'Original \r\n\xc3\xa9'),pin('handoff.json',b'{"original":"receipt"}')]
        plan=dict(version='review_archive_plan_v1',binding=binding(run,'evidence_assembler'),dependencies=[dep,*self.method_refs],
            outputs=[dict(path='original.md',kind='output'),dict(path='handoff.json',kind='handoff')])
        register(plan,self.root,request)
        # Dependencies might have been archived by the preexisting sync helper.
        register(plan,self.root,request)
        def loss(path,body=None):
            if body and body.get('path')=='handoff.json': raise OSError('synthetic transport loss')
            return request(path,body)
        with self.assertRaises(OSError): preserve(plan,self.root,files,loss)
        p=request('/api/review-runs/writer/recovery')['recovery']['stages']['evidence_assembler']
        self.assertEqual(p['output_state'],'files_preserved')
        self.assertEqual(p['missing_files'],['handoff.json'])
        preserve(plan,self.root,files,request)
        # Delete every original from the host, then recover only managed bytes.
        for f in [dep,*files]: (self.root/f['path']).unlink()
        destination=self.root/'fresh'
        restore('writer','evidence_assembler',destination,request)
        self.assertEqual((destination/'original.md').read_bytes(),b'Original \r\n\xc3\xa9')
        self.assertEqual((destination/'input.json').read_bytes(),b'{"whole":"input"}')
        self.assertEqual(request('/api/review-runs/writer')['run']['stages']['evidence_assembler']['status'],'running')
        # Identical restore is a readback; conflicting existing bytes are never overwritten.
        restore('writer','evidence_assembler',destination,request)
        (destination/'original.md').write_bytes(b'conflicting')
        with self.assertRaises(ValueError): restore('writer','evidence_assembler',destination,request)

    def test_writer_reconciles_exact_existing_roles_and_preserves_component_role(self):
        from tools.review_recovery import put_file
        from tools.review_run import HTTPStore
        request=HTTPStore(self.url).request
        prefix='/api/evaluations/NVDA/roles'
        request(prefix,dict(base_version_id=1,research_cutoff='2026-12-25T00:00:00Z'))
        raw=b'original';pin=dict(path='core.json',sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        request(prefix+'/files',dict(path=pin['path'],sha256=pin['sha256'],total_bytes=len(raw),offset=0,
            content_base64=base64.b64encode(raw).decode(),role='core_evidence'))
        put_file(prefix,pin,raw,request)
        self.assertEqual(request(prefix)['evaluation']['files'][pin['path']]['role'],'core_evidence')
        raw2=b'new';p2=dict(path='scenario.json',sha256=hashlib.sha256(raw2).hexdigest(),bytes=len(raw2))
        put_file(prefix,p2,raw2,request,role='scenarios')
        self.assertEqual(request(prefix)['evaluation']['files'][p2['path']]['role'],'scenarios')

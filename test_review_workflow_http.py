import base64
import hashlib
import json
import unittest
from contextlib import closing

import web_server as web
import test_evaluation_archive_http as fixtures


class WorkflowHTTPTests(unittest.TestCase):
    setUp = fixtures.ArchiveHTTPTests.setUp
    tearDown = fixtures.ArchiveHTTPTests.tearDown
    request = fixtures.ArchiveHTTPTests.request

    def test_receipt_reported_execution_measurement_requires_managed_archive_bytes(self):
        run='measure-http'
        self.assertEqual(self.request('/api/review-runs',dict(symbol='NVDA',base_version_id=1,
            input_hashes={'method':'a'*64},run_id=run,save_required=False))[0],201)
        base='/api/evaluations/NVDA/'+run
        self.assertEqual(self.request(base,dict(base_version_id=1,research_cutoff='2026-12-23T08:00:00Z'))[0],201)
        raw=b'{"host_receipt":"fixture"}'
        pin=dict(path='host.json',sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        self.assertEqual(self.request(base+'/files',dict(path=pin['path'],role='audit',sha256=pin['sha256'],
            total_bytes=len(raw),offset=0,content_base64=base64.b64encode(raw).decode()))[0],200)
        route='/api/review-runs/'+run+'/events'
        self.assertEqual(self.request(route,dict(expected_revision=0,action='activity',activity=dict(
            id='author',label='Author',kind='agent',agent_id='host-fixture',input_hash='b'*64,status='running')))[0],200)
        actual=self.request('/api/review-runs/'+run)[1]['run']
        event=dict(expected_revision=1,action='measurement',node_id='author',milestone='host_started',
                   source='host_receipt',occurred_at=actual['created_at'],artifacts=[dict(pin,sha256='f'*64)])
        self.assertEqual(self.request(route,event)[0],400)
        event['artifacts']=[pin]
        status,result=self.request(route,event);self.assertEqual(status,200)
        self.assertEqual(result['run']['execution_measurements']['author']['host_started']['artifacts'],[pin])
        self.assertEqual(result['run']['stages']['scenario_validation']['status'],'pending')

    def test_challenge_no_change_is_visible_in_history_and_requires_registered_artifacts(self):
        run='challenge-http'
        body = dict(symbol='NVDA', base_version_id=1, input_hashes={'method':'a'*64},
                    run_id=run, review_kind='challenge', save_required=False)
        self.assertEqual(self.request('/api/review-runs', body)[0], 409)
        # A pre-deployment journal remains replayable under its original contract.
        from recovery_test_support import existing_challenge
        existing_challenge(web.ReviewRunStore(web.operational_db_path()), **body)
        self.assertEqual(self.request('/api/review-runs', body)[0], 201)
        base='/api/evaluations/NVDA/'+run
        self.assertEqual(self.request(base,dict(base_version_id=1,research_cutoff='2026-12-22T08:00:00Z'))[0],201)
        raw=b'Independent review';pin=dict(path='review.md',sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        self.assertEqual(self.request(base+'/files',dict(path=pin['path'],role='audit',sha256=pin['sha256'],
            total_bytes=len(raw),offset=0,content_base64=base64.b64encode(raw).decode()))[0],200)
        route='/api/review-runs/'+run+'/events'
        for i in range(3):
            self.assertEqual(self.request(route,dict(expected_revision=i,action='activity',activity=dict(
                id='r'+str(i),label='Review',kind='agent',agent_id='reviewer'+str(i),input_hash='b'*64,
                status='completed',artifacts=[pin])))[0],200)
        body=dict(expected_revision=3,action='challenge_decision',decision='no_change',reason='Covered by saved model.',
                  reviewers=['r0','r1','r2'],artifacts=[dict(pin,sha256='f'*64)])
        self.assertEqual(self.request(route,body)[0],400)
        body['artifacts']=[pin]
        self.assertEqual(self.request(route,body)[0],200)
        rows=self.request('/api/review-runs?symbol=NVDA&summary=1')[1]['runs']
        self.assertEqual((rows[0]['review_kind'],rows[0]['review_outcome']),('challenge','no_change'))
        self.assertIsNone(rows[0]['saved_version_id']);self.assertNotIn('activities',rows[0])
        self.assertEqual(self.request('/api/review-runs?symbol=NVDA&version_id=1')[1]['runs'],[])
        self.assertEqual(self.request('/api/review-runs?symbol=NVDA&version_id=1&summary=1')[0],400)

    def test_activity_files_use_managed_archive_and_survive_backup(self):
        run = 'graph-http'
        self.assertEqual(self.request('/api/review-runs', dict(symbol='NVDA', base_version_id=1,
            input_hashes={'method': 'a' * 64}, run_id=run))[0], 201)
        self.assertEqual(self.request('/api/evaluations/NVDA/' + run,
            dict(base_version_id=1, research_cutoff='2026-12-18T08:00:00Z'))[0], 201)
        data = '# Result\r\nOriginal é\r\n'.encode()
        pin = dict(path='result.md', sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
        self.assertEqual(self.request('/api/evaluations/NVDA/' + run + '/files',
            dict(path=pin['path'], sha256=pin['sha256'], total_bytes=len(data), offset=0,
                 content_base64=base64.b64encode(data).decode(), role='audit'))[0], 200)
        event = dict(expected_revision=0, event_id='work-start', action='activity',
                     activity=dict(id='author', label='Evidence author', kind='agent', agent_id='/root/real',
                                   input_hash='b' * 64, status='running', artifacts=[pin]))
        route = '/api/review-runs/' + run + '/events'
        self.assertEqual(self.request(route, event)[0], 200)
        broken = dict(expected_revision=1, action='activity', activity=dict(id='author',
            status='completed', artifacts=[dict(pin, sha256='d' * 64)]))
        self.assertEqual(self.request(route, broken)[0], 400)
        self.assertEqual(self.request('/api/review-runs/' + run)[1]['run']['revision'], 1)
        self.assertEqual(self.request(route, event)[1]['run']['revision'], 1)
        summary = self.request('/api/review-runs?symbol=NVDA')[1]['runs'][0]
        self.assertNotIn('workflow', summary)
        graph = self.request('/api/review-runs?symbol=NVDA&status=active&limit=1&include_workflow=1')[1]['runs']
        self.assertEqual([r['id'] for r in graph], [run])
        self.assertIn('workflow', graph[0])
        self.assertEqual(self.request('/api/review-runs?symbol=NVDA&limit=0')[0], 400)
        package = self.request('/api/backup/export?include_env=0', raw=True)[1]
        import zipfile
        from io import BytesIO
        with zipfile.ZipFile(BytesIO(package)) as archive:
            self.assertEqual(archive.read('Evaluations/NVDA/graph-http/result.md'), data)

    def test_version_query_verifies_receipt_binding_and_never_uses_starting_base(self):
        self.assertEqual(self.request('/api/review-runs', dict(symbol='NVDA', base_version_id=1,
            input_hashes={'method': 'a' * 64}, run_id='version'))[0], 201)
        self.assertEqual(self.request('/api/review-runs?symbol=NVDA&version_id=1')[1]['runs'], [])
        store = web.ReviewRunStore(web.operational_db_path())
        with store.connect() as conn:
            run = json.loads(conn.execute('SELECT data FROM work_review_runs WHERE id=?', ('version',)).fetchone()[0])
            run['stages']['save'].update(status='completed', saved_version_id=1, submission_hash='b' * 64)
            conn.execute('UPDATE work_review_runs SET data=? WHERE id=?', (json.dumps(run), 'version'))
        response = self.request('/api/review-runs?symbol=NVDA&version_id=1')[1]
        self.assertEqual(response['runs'][0]['version_binding_status'], 'unverified')
        self.assertEqual(self.request('/api/review-runs?symbol=NVDA&version_id=bad')[0], 400)

    def test_archive_acceptance_records_system_step_after_journal_readback(self):
        store = web.ReviewRunStore(web.operational_db_path())
        run = store.create('NVDA', 1, {'method': 'a' * 64}, run_id='accepted-trace')
        with store.connect() as conn:
            run['status'] = 'completed'
            run['stages']['save'].update(status='completed', saved_version_id=2, submission_hash='b' * 64)
            conn.execute('UPDATE work_review_runs SET data=?,terminal=1 WHERE id=?', (json.dumps(run), run['id']))
        manifest = dict(symbol='NVDA', run_id=run['id'], saved_version_id=2, submission_hash='b' * 64,
                        base_version_id=1, files={'result.md':dict(path='result.md',sha256='c'*64,bytes=3)})
        web.record_archive_acceptance(manifest)
        snapshot = store.get(run['id'])
        self.assertEqual(snapshot['status'], 'completed')
        node = next(n for n in snapshot['workflow']['nodes'] if n['id'] == 'archive-acceptance')
        self.assertEqual((node['kind'],node['status']), ('system','completed'))
        web.record_archive_acceptance(manifest)
        self.assertEqual(store.get(run['id'])['revision'], snapshot['revision'])

    def test_metadata_rich_stage_receipt_supplies_canonical_handoff(self):
        run = 'rich-receipt'
        self.assertEqual(self.request('/api/review-runs', dict(symbol='NVDA', base_version_id=1,
            input_hashes={'method': 'a' * 64}, run_id=run))[0], 201)
        archive_route = '/api/evaluations/NVDA/' + run
        self.assertEqual(self.request(archive_route, dict(base_version_id=1, research_cutoff='2026-12-18T08:00:00Z'))[0], 201)
        data = b'# Original evidence\n'
        pin = dict(path='evidence.md', sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
        self.assertEqual(self.request(archive_route + '/files', dict(path=pin['path'], sha256=pin['sha256'],
            total_bytes=len(data), offset=0, content_base64=base64.b64encode(data).decode(), role='core_evidence'))[0], 200)
        published = self.request(archive_route)[1]['evaluation']['files'][pin['path']]
        self.assertEqual(published['role'], 'core_evidence')
        route = '/api/review-runs/' + run + '/events'
        status, response = self.request(route, dict(expected_revision=0, action='start', stage='evidence_assembler',
            agent_id='author', input_hash='b' * 64))
        self.assertEqual(status, 200)
        lease = response['run']['stages']['evidence_assembler']['lease_id']
        status, response = self.request(route, dict(expected_revision=1, action='complete', stage='evidence_assembler',
            lease_id=lease, artifacts=[published]))
        self.assertEqual(status, 200)
        source = next(n['id'] for n in response['run']['workflow']['nodes'] if n.get('stage') == 'evidence_assembler')
        activity = dict(id='reader', label='Read published evidence', kind='agent', agent_id='reader',
                        input_hash='d' * 64, status='running', inputs=[dict(node_id=source, artifacts=[pin])])
        for field, wrong in [('sha256', 'e' * 64), ('bytes', len(data) + 1), ('path', 'other.md')]:
            invalid = dict(activity, inputs=[dict(node_id=source, artifacts=[dict(pin, **{field: wrong})])])
            self.assertEqual(self.request(route, dict(expected_revision=2, action='activity', activity=invalid))[0], 400)
        status, response = self.request(route, dict(expected_revision=2, action='activity', activity=activity))
        self.assertEqual(status, 200)
        self.assertIn(dict(source=source, target='reader', kind='handoff', artifacts=[pin]), response['run']['workflow']['edges'])
        self.assertEqual(response['run']['stages']['evidence_assembler']['artifacts'], [published])

    def test_historical_version_binding_uses_its_receipt_without_relaxing_live_readback(self):
        from review_runs import STAGES
        store = web.ReviewRunStore(web.operational_db_path())
        run = store.create('NVDA', 1, {'method': 'a' * 64}, run_id='version-history')
        def emit(**body):
            nonlocal run
            run = store.update(run['id'], dict(expected_revision=run['revision'], **body))
        for stage in STAGES:
            if stage == 'readback':
                break
            emit(action='start', stage=stage, agent_id='original-' + stage, input_hash='b' * 64)
            emit(action='complete', stage=stage, lease_id=run['stages'][stage]['lease_id'],
                 artifacts=[dict(path=stage + '.json', sha256='c' * 64, bytes=1)],
                 **(dict(saved_version_id=2, submission_hash='d' * 64) if stage == 'save' else {}))
        original_save = run['stages']['save']['lease_id']
        with closing(web.get_db_connection()) as conn, conn:
            conn.execute("""INSERT INTO analysis_versions(id,analysis_root_id,version_number,symbol,
                expected_price,created_at,agent_submission_hash,agent_submission_preview_json)
                VALUES(2,1,2,'NVDA',120,'test',?,?)""", ('d' * 64, json.dumps({'base_version_id': 1})))
        emit(action='invalidate', stage='scenario_a', new_input_hash='e' * 64, reason='Correct original scenario')
        emit(action='start', stage='scenario_a', agent_id='replacement', input_hash='e' * 64)
        route = '/api/review-runs?symbol=NVDA&version_id=2&limit=1&include_workflow=1'
        code, result = self.request(route)
        self.assertEqual(code, 200)
        view = result['runs'][0]
        self.assertEqual(view['version_binding_status'], 'verified')
        self.assertEqual(view['status'], 'historical')
        self.assertEqual(view['stages']['save']['lease_id'], original_save)
        self.assertNotIn('replacement', [n.get('agent_id') for n in view['workflow']['nodes']])
        self.assertEqual(self.request('/api/review-runs/version-history/events', dict(
            expected_revision=run['revision'], action='complete', stage='readback',
            saved_version_id=2, artifacts=[]))[0], 400)
        self.assertEqual(store.get(run['id'])['revision'], run['revision'])
        # Older retained receipts also bind, but explicitly omit the unavailable prior graph.
        with store.connect() as conn:
            raw = json.loads(conn.execute('SELECT data FROM work_review_runs WHERE id=?', (run['id'],)).fetchone()[0])
            raw.pop('saved_version_views')
            conn.execute('UPDATE work_review_runs SET data=? WHERE id=?', (json.dumps(raw), run['id']))
        fallback = self.request(route)[1]['runs'][0]
        self.assertEqual(fallback['version_binding_status'], 'verified')
        self.assertFalse(fallback['version_view']['snapshot_available'])
        with closing(web.get_db_connection()) as conn, conn:
            conn.execute('UPDATE analysis_versions SET agent_submission_hash=? WHERE id=2', ('f' * 64,))
        self.assertEqual(self.request(route)[1]['runs'][0]['version_binding_status'], 'unverified')

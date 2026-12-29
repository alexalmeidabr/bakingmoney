import base64
import copy
from contextlib import closing
import hashlib
import json
import unittest
from unittest.mock import patch

import test_evaluation_archive_http as fixtures
import web_server as web
from work_review_preflight import capabilities


class ReplacementHTTPTests(unittest.TestCase):
    setUp=fixtures.ArchiveHTTPTests.setUp
    tearDown=fixtures.ArchiveHTTPTests.tearDown
    request=fixtures.ArchiveHTTPTests.request

    def prepare(self):
        pins=capabilities()['methodology_hashes']
        self.request('/api/review-runs',dict(symbol='NVDA',base_version_id=1,input_hashes={'old':'a'*64},run_id='old',save_required=False))
        self.request('/api/evaluations/NVDA/old',dict(base_version_id=1,research_cutoff='2026-12-26T00:00:00Z',methodology_hashes={'old':'a'*64}))
        self.raw=b'Exact old original\r\n';self.pin=dict(path='original.txt',sha256=hashlib.sha256(self.raw).hexdigest(),total_bytes=len(self.raw),offset=0,content_base64=base64.b64encode(self.raw).decode())
        self.assertEqual(self.request('/api/evaluations/NVDA/old/files',self.pin)[0],200)
        self.body=dict(event_id='replace-http-1',expected_revision=0,reason='Explicit abandonment for a fresh independent review',acknowledge_unverified_workers=True,
            replacement=dict(run_id='new',symbol='NVDA',base_version_id=1,input_hashes=pins,review_kind='full',save_required=False))

    def test_replacement_and_fences_preserve_saved_version_and_original_bytes(self):
        self.prepare();route='/api/review-runs/old/replace'
        code,res=self.request(route,self.body);self.assertEqual(code,201,res)
        self.assertEqual(res['abandoned']['abandonment']['worker_termination'],'unverified')
        for path in ['/api/review-runs/new','/api/review-runs/new?summary=1']:
            code,detail=self.request(path);self.assertEqual(code,200)
            self.assertEqual(detail['run'].get('execution_status'),'prepared')
            self.assertEqual(detail['run'].get('execution_elapsed_seconds'),0)
            self.assertIsNone(detail['run'].get('execution_started_at'))
        self.assertEqual(self.request(route,self.body)[0],201)
        self.assertEqual(self.request('/api/review-runs/old/events',dict(action='activity',event_id='late',expected_revision=1,activity={}))[0],409)
        self.assertEqual(self.request('/api/evaluations/NVDA/old/files',self.pin)[0],400)
        late=dict(self.pin,path='late.txt')
        self.assertEqual(self.request('/api/evaluations/NVDA/old/files-batch',dict(files=[late]))[0],400)
        code,read=self.request('/api/evaluations/NVDA/old/files/original.txt');self.assertEqual(code,200)
        self.assertEqual(base64.b64decode(read['content_base64']),self.raw)
        for payload in [dict(mode='new_version',base_version_id=1,dry_run=True),
                        dict(mode='new_version',base_version_id=1,dry_run=False,work_review_run_id='old')]:
            self.assertEqual(self.request('/api/analysis/NVDA/agent-scenarios',payload)[0],409)
        # A current binding reaches the ordinary validator; it does not skip it.
        code,data=self.request('/api/analysis/NVDA/agent-scenarios',dict(mode='new_version',base_version_id=1,dry_run=True,work_review_run_id='new'))
        self.assertEqual(code,400,data)
        with closing(web.get_db_connection()) as c, c:self.assertEqual(c.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],1)
        self.assertEqual(self.request('/api/review-runs/new?summary=1')[1]['run']['replaces_run_id'],'old')

    def test_new_hashes_and_baseline_must_be_current_but_replay_survives_later_change(self):
        self.prepare();bad=copy.deepcopy(self.body);bad['replacement']['input_hashes']={'old':'a'*64}
        self.assertEqual(self.request('/api/review-runs/old/replace',bad)[0],400)
        bad=copy.deepcopy(self.body);bad['replacement']['base_version_id']=100
        self.assertEqual(self.request('/api/review-runs/old/replace',bad)[0],409)
        self.assertEqual(self.request('/api/review-runs/old')[1]['run']['revision'],0)
        self.assertEqual(self.request('/api/review-runs/old/replace',self.body)[0],201)
        with closing(web.get_db_connection()) as c, c:
            c.execute("INSERT INTO analysis_versions(id,analysis_root_id,version_number,symbol,expected_price,created_at) VALUES(2,1,2,'NVDA',120,'test')")
        self.assertEqual(self.request('/api/review-runs/old/replace',self.body)[0],201)

    def test_supervised_replacement_admission_is_atomic(self):
        self.prepare()
        route = '/api/review-runs/old/replace'
        spec = self.body['replacement']
        spec['supervised'] = True
        self.assertEqual(self.request('/api/evaluations/NVDA/taken', dict(
            base_version_id=1, research_cutoff='2026-12-26T00:00:00Z', methodology_hashes={'old':'a'*64}))[0], 201)
        for change in (dict(supervised=1), dict(supervised='true'), dict(supervised=None),
                       dict(save_required=True), dict(supervisor_version='work_supervisor_v1'),
                       dict(input_hashes={'old':'a'*64}), dict(base_version_id=99),
                       dict(run_id='OLD'), dict(run_id='taken')):
            with self.subTest(change=change):
                code, _ = self.request(route, dict(self.body, replacement=dict(spec, **change)))
                self.assertIn(code, (400, 409))
                self.assertEqual(self.request('/api/review-runs/old')[1]['run']['revision'], 0)
                self.assertEqual(self.request('/api/review-runs/new')[0], 404)
        for invalid in (dict(expected_revision=1), dict(acknowledge_unverified_workers=False)):
            self.assertIn(self.request(route, dict(self.body, **invalid))[0], (400, 409))
        spec['supervised'] = False
        code, result = self.request(route, self.body)
        self.assertEqual(code, 201, result)
        self.assertNotIn('supervisor_version', result['replacement'])

    def test_backup_keeps_abandonment_link_and_restore_hold(self):
        self.prepare();self.request('/api/review-runs/old/replace',self.body)
        code,package=self.request('/api/backup/export?include_env=0',raw=True)
        self.assertEqual(code,200)
        from urllib.request import Request,urlopen
        with urlopen(Request(self.url+'/api/backup/import',data=package,headers={'Content-Type':'application/zip'}),timeout=10) as response:
            self.assertTrue(json.load(response)['success'])
        old=self.request('/api/review-runs/old')[1]['run'];new=self.request('/api/review-runs/new')[1]['run']
        self.assertEqual(old['abandonment']['replacement_run_id'],'new');self.assertEqual(old['status'],'cancelled')
        self.assertTrue(new['restore_reconciliation_required']);self.assertEqual(new['replaces_run_id'],'old')
        self.assertEqual(self.request('/api/analysis/NVDA/agent-scenarios',dict(work_review_run_id='new',base_version_id=1,dry_run=True))[0],409)

    def test_news_rechecks_abandonment_inside_its_writer_transaction(self):
        self.prepare()
        from company_news import NewsStore
        from review_runs import ReviewRunStore
        from review_replacement import replace
        store=ReviewRunStore(web.operational_db_path());news=NewsStore(web.operational_db_path())
        body=dict(expected_revision=0,title='Existing factual event',news_summary='Original event',decision_summary='Pending assessment',
                  status='blocked',development='developing',base_version_id=1,review_run_id='old',agents=[])
        def lineage(symbol,observation):
            web.validate_news_lineage(symbol,observation)
            # Reproduce replacement after the external lineage read but before
            # the News write transaction. The atomic recheck must reject it.
            replace(store,'old',self.body)
        with self.assertRaisesRegex(ValueError,'Abandoned'):
            news.record_story('NVDA','event','late-news',body,lineage)
        self.assertEqual(news.list('NVDA')['stories'],[])

    def test_inflight_submission_and_abandonment_are_serialized(self):
        self.prepare()
        import threading
        from review_runs import ReviewRunStore
        from review_replacement import replace
        entered=threading.Event();release=threading.Event();done=threading.Event();errors=[]
        def evaluate(*a,**kw):
            entered.set()
            if not release.wait(5):raise AssertionError('Submission test timed out')
            return {'dry_run':True}
        def submit():
            try:
                with closing(web.get_db_connection()) as c, c:web.submit_agent_scenarios(c,'NVDA',dict(base_version_id=1,dry_run=True))
            except Exception as e:errors.append(e)
        store=ReviewRunStore(web.operational_db_path())
        def replace_now():
            try:replace(store,'old',self.body)
            except Exception as e:errors.append(e)
            finally:done.set()
        with patch.object(web,'_submit_agent_scenarios',side_effect=evaluate):
            a=threading.Thread(target=submit);a.start();self.assertTrue(entered.wait(5))
            b=threading.Thread(target=replace_now);b.start();self.assertFalse(done.wait(.05))
            release.set();a.join(5);b.join(5)
        self.assertFalse(a.is_alive());self.assertFalse(b.is_alive());self.assertEqual(errors,[])
        self.assertTrue(done.is_set())



if __name__=='__main__':unittest.main()

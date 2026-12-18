import json
from urllib.request import Request, urlopen

import bakingmoney_mcp_server as mcp
from test_company_news import story
import test_evaluation_archive_http as fixtures


class CompanyNewsHTTPTests(fixtures.unittest.TestCase):
    setUp = fixtures.ArchiveHTTPTests.setUp
    tearDown = fixtures.ArchiveHTTPTests.tearDown
    request = fixtures.ArchiveHTTPTests.request

    def test_scoped_news_routes_and_backup_restore(self):
        route = '/api/company-news/NVDA'
        self.assertEqual(self.request(route)[1]['stories'], [])
        self.assertEqual(self.request(route+'/scan/check1', dict(checked_at='2026-12-18T08:00:00Z',status='ok'))[0],200)
        artifact_text = '# Result\r\nKept verbatim é.\r\n'
        request = dict(story(base_version_id=1,agents=[dict(id='coverage',label='Coverage reviewer',
            stage='Coverage',state='completed',artifacts=[dict(name='review.md',content=artifact_text)])]),
            event_id='observation1')
        self.assertEqual(self.request(route+'/stories/disclosure',request)[0],200)
        self.assertEqual(self.request('/api/company-news/MU/stories/disclosure',request)[0],400)
        request.update(event_id='observation2', title='New revision', expected_revision=1)
        self.assertEqual(self.request(route+'/stories/disclosure',request)[1]['revision'],2)
        self.assertEqual(self.request(route+'?status=no_change')[1]['stories'][0]['title'],'New revision')
        self.assertNotIn('content', json.dumps(self.request(route+'/stories/disclosure?revision=1')[1]['story']['agents']))
        status, package = self.request('/api/backup/export?include_env=0',raw=True)
        self.assertEqual(status,200)
        request = Request(self.url+'/api/backup/import', data=package, headers={'Content-Type':'application/zip'})
        with urlopen(request,timeout=5) as response:
            self.assertTrue(json.load(response)['restored_operations'])
        self.assertEqual(len(self.request(route+'/stories/disclosure')[1]['history']),2)
        url = route+'/stories/disclosure/artifacts/coverage/review.md'
        self.assertEqual(self.request(url)[0],400)
        self.assertEqual(self.request(url+'?revision=1')[1]['content'],artifact_text)
        update = dict(story(2,base_version_id=1,agents=[dict(id='coverage',label='Coverage reviewer',
            stage='Coverage',state='completed',artifacts=[dict(name='review.md',content='Different text')])]),
            event_id='observation3')
        self.assertEqual(self.request(route+'/stories/disclosure',update)[0],409)

    def test_exact_news_post_replays_after_selected_version_is_removed(self):
        route = '/api/company-news/NVDA/stories/event'
        request = dict(story(base_version_id=1),event_id='first')
        result = self.request(route,request)
        self.assertEqual(result[0],200)

        with fixtures.closing(fixtures.web.get_db_connection()) as conn, conn:
            conn.execute('DELETE FROM analysis_versions WHERE id=1')
        self.assertEqual(self.request(route,request),result)
        self.assertEqual(self.request(route,dict(request,event_id='new',expected_revision=1))[0],400)
        self.assertEqual(self.request(route,dict(request,title='Changed body'))[0],409)


    def test_news_mcp_tools_are_narrow(self):
        self.assertEqual(mcp.ENDPOINT_BY_NAME['record_company_news_scan'],('POST','/api/company-news/{symbol}/scan/{scan_id}'))
        self.assertEqual(mcp.ENDPOINT_BY_NAME['read_company_news_artifact'][0],'GET')
        self.assertFalse(any(p.fullmatch('/api/company-news/NVDA/stories/event') for p in mcp.ROUTES['DELETE']))

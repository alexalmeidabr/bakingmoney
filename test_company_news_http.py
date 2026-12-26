import json
from urllib.request import Request, urlopen

import bakingmoney_mcp_server as mcp
from test_company_news import story
import test_evaluation_archive_http as fixtures


class CompanyNewsHTTPTests(fixtures.unittest.TestCase):
    setUp = fixtures.ArchiveHTTPTests.setUp
    tearDown = fixtures.ArchiveHTTPTests.tearDown
    request = fixtures.ArchiveHTTPTests.request

    def test_publication_requires_reader_summaries_and_exposes_them_in_every_view(self):
        route='/api/company-news/NVDA/stories/event'
        body=dict(story(base_version_id=1),event_id='first')
        for field in ('news_summary','decision_summary'):
            missing=dict(body);missing.pop(field)
            status,error=self.request(route,missing)
            self.assertEqual(status,400)
            self.assertIn(field,error['error'])
        self.assertEqual(self.request(route,body)[0],200)
        for item in [self.request('/api/company-news')[1]['stories'][0],
                     self.request('/api/company-news/NVDA')[1]['stories'][0],
                     self.request(route)[1]['story']]:
            self.assertEqual(item['news_summary'],body['news_summary'])
            self.assertEqual(item['decision_summary'],body['decision_summary'])

    def test_followed_symbols_with_spaces_remain_visible_and_filterable(self):
        with fixtures.closing(fixtures.web.get_db_connection()) as conn, conn:
            conn.execute("INSERT INTO analysis_roots(id,symbol,created_at,updated_at) VALUES(2,'BRK B','test','test')")
        status,data=self.request('/api/company-news')
        self.assertEqual(status,200)
        company=next(c for c in data['companies'] if c['symbol']=='BRK B')
        self.assertFalse(company['news_supported'])
        self.assertEqual(self.request('/api/company-news?symbol=BRK%20B')[0],200)

    def test_global_monitor_reads_current_followed_companies_without_writes(self):
        status, empty = self.request('/api/company-news')
        self.assertEqual(status, 200)
        self.assertEqual(empty['summary']['followed_companies'], 1)
        self.assertEqual(empty['summary']['never_successfully_scanned'], 1)
        self.assertFalse((self.root/'bakingmoney.operations.db').exists())
        self.request('/api/company-news/NVDA/stories/event',dict(story(base_version_id=1),event_id='first'))
        self.request('/api/company-news/NVDA/stories/event',dict(story(1,base_version_id=1),title='Latest GPU disclosure',event_id='second'))
        with fixtures.closing(fixtures.web.get_db_connection()) as conn, conn:
            conn.execute("INSERT INTO analysis_roots(id,symbol,created_at,updated_at) VALUES(2,'MU','test','test')")
        status, data = self.request('/api/company-news?symbol=NVDA&status=no_change&development=developing&q=GPU&limit=1')
        self.assertEqual(status,200)
        self.assertEqual([c['symbol'] for c in data['companies']],['MU','NVDA'])
        self.assertEqual(data['total'],1)
        self.assertEqual(data['stories'][0]['revision'],2)
        self.assertNotIn('agents',data['stories'][0])
        for query in ('status=invalid','development=invalid','offset=-1','limit=101','limit=bad'):
            self.assertEqual(self.request('/api/company-news?'+query)[0],400)
        self.assertEqual(self.request('/api/company-news',{})[0],404)
        with fixtures.closing(fixtures.web.get_db_connection()) as conn, conn:
            conn.execute('DELETE FROM analysis_versions WHERE id=1')
            conn.execute('DELETE FROM analysis_roots WHERE id=1')
        data = self.request('/api/company-news')[1]
        self.assertEqual(data['summary']['followed_companies'],1)
        self.assertEqual(data['stories'],[])
        # Retained News records remain available through their original scoped route.
        self.assertEqual(self.request('/api/company-news/NVDA/stories/event')[1]['story']['revision'],2)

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
        restored=self.request(route+'/stories/disclosure')[1]['story']
        self.assertEqual(restored['news_summary'],story()['news_summary'])
        self.assertEqual(restored['decision_summary'],story()['decision_summary'])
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
        description=mcp.endpoint_tool('record_company_news_story',*mcp.ENDPOINT_BY_NAME['record_company_news_story'])['description']
        for required in ('news_summary','decision_summary','execution_log','concrete blocker','workflow-only'):
            self.assertIn(required,description)
        self.assertEqual(mcp.ENDPOINT_BY_NAME['get_news_monitor'],('GET','/api/company-news'))
        self.assertTrue(any(p.fullmatch('/api/company-news') for p in mcp.ROUTES['GET']))
        self.assertFalse(any(p.fullmatch('/api/company-news') for p in mcp.ROUTES['POST']))
        self.assertEqual(mcp.ENDPOINT_BY_NAME['record_company_news_scan'],('POST','/api/company-news/{symbol}/scan/{scan_id}'))
        self.assertEqual(mcp.ENDPOINT_BY_NAME['read_company_news_artifact'][0],'GET')
        self.assertFalse(any(p.fullmatch('/api/company-news/NVDA/stories/event') for p in mcp.ROUTES['DELETE']))

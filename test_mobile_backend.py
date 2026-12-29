"""Real desktop handler, disposable databases, broker/model boundaries forbidden."""
from contextlib import closing
import hashlib
from http.client import HTTPConnection
import json
import sqlite3
import unittest
import zipfile
from unittest import mock

import database_monitoring as monitoring
import test_evaluation_archive_http as fixtures
from company_news import NewsStore
from review_runs import ReviewRunStore
from test_company_news import story


class MobileBackendTests(unittest.TestCase):
    def setUp(self):
        fixtures.ArchiveHTTPTests.setUp(self)
        self.addCleanup(fixtures.ArchiveHTTPTests.tearDown, self)
        web = fixtures.web
        for name in ('get_ib_connection', 'get_tws_worker', 'get_paper_service', 'get_job_manager', 'call_openai'):
            if hasattr(web, name):
                patch = mock.patch.object(web, name, side_effect=AssertionError('Mobile must not call ' + name))
                patch.start()
                self.addCleanup(patch.stop)
        store = ReviewRunStore(web.operational_db_path())
        store.create('NVDA', 1, {'method': 'a' * 64}, run_id='synthetic_mobile')
        store.update('synthetic_mobile', dict(action='activity', event_id='start', expected_revision=0,
            activity=dict(id='author', label='Synthetic evidence author', kind='agent', agent_id='test-agent',
                          input_hash='b' * 64, status='running', artifacts=[])))
        NewsStore(web.operational_db_path()).record_story('NVDA', 'synthetic-story', 'first', story())
        with closing(web.get_db_connection()) as conn:
            web.upsert_ib_account(conn, 'TEST_MOBILE', display_name='Synthetic portfolio')
            web.save_positions_cache(conn, [dict(symbol='NVDA', position=2, price=100, avgCost=90,
                marketValue=200, unrealizedPnL=20, currency='USD')], account_id='TEST_MOBILE')
            web.save_portfolio_summary_cache(conn, dict(account_id='TEST_MOBILE', base_currency='USD',
                net_liquidation=1200, total_cash_value=1000, actual_cash=1000), account_id='TEST_MOBILE')

    def request(self, path, method='GET', mobile=True):
        conn = HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            conn.request(method, path, headers={'X-BakingMoney-Mobile-Read': '1'} if mobile else {})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), json.loads(response.read())
        finally:
            conn.close()

    def test_allowed_reads_are_database_read_only_and_desktop_is_compatible(self):
        databases = [fixtures.web.DB_PATH, fixtures.web.operational_db_path()]
        before = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in databases}
        for path in ('/api/analysis', '/api/analysis/NVDA', '/api/analysis/NVDA?version_id=1',
                     '/api/analysis/versions/1/external-scenarios', '/api/positions', '/api/ib-accounts',
                     '/api/company-news', '/api/company-news/NVDA', '/api/company-news/NVDA/stories/synthetic-story',
                     '/api/review-runs?symbol=NVDA&summary=1', '/api/review-runs/synthetic_mobile'):
            with self.subTest(path=path):
                code, headers, body = self.request(path)
                self.assertEqual(code, 200, body)
                self.assertEqual(headers.get('X-BakingMoney-Mobile-Read'), 'enforced-v1')
        after = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in databases}
        self.assertEqual(before, after)
        positions = self.request('/api/positions?account_id=TEST_MOBILE')[2]
        self.assertEqual(positions['data_source'], 'cached')
        self.assertEqual(positions['positions'][0]['position'], 2)
        self.assertEqual(self.request('/api/analysis', mobile=False)[0], 200)
        self.assertFalse(monitoring.READ_ONLY_REQUEST.get())
        # A later desktop connection retains write access on the same thread.
        with closing(fixtures.web.get_db_connection()) as conn, conn:
            conn.execute("UPDATE analysis_versions SET expected_price=123 WHERE id=1")
        self.assertEqual(self.request('/api/analysis/NVDA', mobile=False)[2]['analysis']['version']['expected_price'], 123)

    def test_backend_guard_rejects_mcp_admin_trading_and_mutations_before_dispatch(self):
        for method, path in [('GET', '/mcp'), ('GET', '/api/admin/system-monitor'),
                             ('GET', '/api/paper-trading'), ('GET', '/api/positions?refresh=1'),
                             ('GET', '/api/backup/export'), ('POST', '/api/analysis'),
                             ('POST', '/mcp'), ('DELETE', '/api/analysis/NVDA')]:
            self.assertEqual(self.request(path, method)[0], 403)

    def test_mobile_startup_probe_checks_guard_without_changing_or_creating_databases(self):
        import mobile_startup
        paths = [fixtures.web.DB_PATH, fixtures.web.operational_db_path()]
        before = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
        self.assertTrue(mobile_startup.backend_ready(self.server.server_port))
        self.assertEqual(before, {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths})
        paths[1].unlink()
        self.assertTrue(mobile_startup.backend_ready(self.server.server_port))
        self.assertFalse(paths[1].exists())

    def test_valid_dotted_news_story_remains_read_only_and_available(self):
        story_id = 'synthetic.disclosure.v2'
        NewsStore(fixtures.web.operational_db_path()).record_story('NVDA', story_id, 'first', story())
        route = '/api/company-news/NVDA/stories/' + story_id
        self.assertEqual(self.request(route, mobile=False)[0], 200)
        status, headers, body = self.request(route)
        self.assertEqual(status, 200, body)
        self.assertEqual(body['story']['id'], story_id)
        self.assertEqual(headers['X-BakingMoney-Mobile-Read'], 'enforced-v1')
        self.assertEqual(self.request(route, 'POST')[0], 403)
        self.assertEqual(self.request(route + '/artifacts/author/file.md')[0], 403)

    def test_database_enforcement_and_context_cleanup(self):
        with monitoring.read_only_scope():
            with closing(fixtures.web.get_db_connection()) as conn:
                with self.assertRaises(sqlite3.OperationalError):
                    conn.execute('DELETE FROM analysis_versions')
        self.assertFalse(monitoring.READ_ONLY_REQUEST.get())

    def test_missing_operations_database_stays_absent(self):
        path = fixtures.web.operational_db_path()
        path.unlink()
        self.assertEqual(self.request('/api/review-runs?symbol=NVDA')[2], {'runs': []})
        self.assertFalse(path.exists())
        self.assertEqual(self.request('/api/company-news/NVDA')[0], 200)
        self.assertFalse(path.exists())

    def test_ordinary_backup_excludes_mobile_private_material(self):
        import evaluation_backup
        private = self.root / 'MobileAccess'
        private.mkdir()
        for name in ('mobile.json', 'key.dpapi', 'server.pem'):
            (private / name).write_bytes(b'synthetic-private-material')
        destination = self.root / 'ordinary-backup.zip'
        evaluation_backup.build_package(destination, fixtures.web.DB_PATH, fixtures.web.operational_db_path(),
                                         self.root / 'Evaluations', {})
        with zipfile.ZipFile(destination) as package:
            self.assertFalse(any('MobileAccess' in name or name.endswith('.dpapi') for name in package.namelist()))


if __name__ == '__main__':
    unittest.main()

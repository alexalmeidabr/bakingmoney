"""Overlapping UI/MCP HTTP calls, disposable DBs and gated fake TWS/model I/O."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import http.client
import json
from pathlib import Path
import threading
import time
import unittest
from unittest import mock

import web_server as web
from background_jobs import JobConflict, JobManager
import test_agent_scenario_submission as fixtures
from tws_worker import TwsWorker, TwsCapacity


class ConcurrentHTTPTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.AgentScenarioSubmissionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.jobs = JobManager(web.operational_db_path())
        self.addCleanup(self.jobs.close)
        self.stack.enter_context(mock.patch.object(web, 'get_job_manager', return_value=self.jobs))
        self.server = web.create_http_server(('127.0.0.1', 0))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.pool = ThreadPoolExecutor(4)
        self.addCleanup(self.pool.shutdown)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=2)
        try:
            conn.request(method, path, json.dumps(body) if body is not None else None,
                         {'Content-Type': 'application/json', **(headers or {})})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_slow_tws_refresh_allows_cached_reads_preflight_and_work_save(self):
        entered, release = threading.Event(), threading.Event()
        def prices(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError('Test gate expired')
            return {'TEST': 99}, {}
        with mock.patch.object(web, 'fetch_ib_prices', web.on_tws_worker(prices)):
            future = self.pool.submit(self.request, 'POST', '/api/analysis/refresh-prices', {})
            try:
                self.assertTrue(entered.wait(2))
                for path in ('/api/health', '/api/analysis', '/api/positions', '/api/jobs', '/api/review-runs'):
                    self.assertEqual(self.request('GET', path)[0], 200, path)
                with mock.patch.object(web.BakingMoneyHandler, 'handle_core_evidence_preflight',
                                       lambda h, s: h._send_json({'validated': s})):
                    self.assertEqual(self.request('POST', '/api/analysis/TEST/core-evidence/preflight', {})[0], 200)
                payload = self.fixture.payload()
                self.assertEqual(self.request('POST', '/api/analysis/TEST/agent-scenarios',
                                              {**payload, 'dry_run': True})[0], 200)
                status, saved = self.request('POST', '/api/analysis/TEST/agent-scenarios', payload)
                self.assertEqual(status, 201, saved)
                release.set()
                status, refreshed = future.result(2)
                self.assertEqual(status, 200, refreshed)
                self.assertEqual(refreshed['updated'], 0)
                self.assertEqual(refreshed['skipped'], 1)
                status, readback = self.request('GET', '/api/analysis/TEST')
                self.assertEqual(status, 200)
                self.assertEqual(readback['analysis']['version']['id'], saved['version_id'])
                self.assertEqual(readback['analysis']['version']['current_price'], 25)
            finally:
                release.set()

    def test_other_company_work_save_during_ui_ai_job(self):
        entered, release = threading.Event(), threading.Event()
        def ai(handler, symbol):
            entered.set()
            release.wait(5)
            handler._send_json({'ok': True})
        with mock.patch.object(web.BakingMoneyHandler, 'handle_analysis_rerun_scenarios', ai):
            try:
                status, job = self.request('POST', '/api/analysis/OTHER/rerun-scenarios', {})
                self.assertEqual(status, 202, job)
                self.assertTrue(entered.wait(2))
                payload = self.fixture.payload()
                status, saved = self.request('POST', '/api/analysis/TEST/agent-scenarios', payload)
                self.assertEqual(status, 201, saved)
                self.assertEqual(self.request('POST', '/api/analysis/OTHER/agent-scenarios', payload)[0], 409)
                self.assertEqual(self.request('POST', '/api/backup/import', {})[0], 409)
                self.assertEqual(self.request('GET', '/api/analysis')[0], 200)
                self.assertEqual(self.request('GET', '/api/jobs/' + job['job']['id'])[0], 200)
            finally:
                release.set()

    def test_conflicting_save_is_409_then_exact_replay_returns_original_version(self):
        # A UI edit on a different company must also finish during a Work save.
        conn = self.fixture.conn
        root = conn.execute("INSERT INTO analysis_roots(symbol, created_at, updated_at) VALUES('OTHER', 'test', 'test')").lastrowid
        other = conn.execute("""INSERT INTO analysis_versions(analysis_root_id, version_number, symbol,
            current_price, expected_price, created_at) VALUES(?, 1, 'OTHER', 25, 50, 'test')""", (root,)).lastrowid
        conn.commit()
        entered, release = threading.Event(), threading.Event()
        original = web.submit_agent_scenarios
        def slow(*args):
            entered.set()
            release.wait(5)
            return original(*args)
        payload = self.fixture.payload()
        with mock.patch.object(web, 'submit_agent_scenarios', slow):
            future = self.pool.submit(self.request, 'POST', '/api/analysis/TEST/agent-scenarios', payload)
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.request('POST', '/api/analysis/TEST/agent-scenarios', payload)[0], 409)
                self.assertEqual(self.request('GET', '/api/analysis/TEST')[0], 200)
                self.assertEqual(self.request('POST', '/api/analysis/OTHER/price',
                                              {'price': 42, 'version_id': other})[0], 200)
                release.set()
                status, saved = future.result(2)
                self.assertEqual(status, 201, saved)
            finally:
                release.set()
        status, replay = self.request('POST', '/api/analysis/TEST/agent-scenarios', payload)
        self.assertEqual(status, 200, replay)
        self.assertEqual(replay['version_id'], saved['version_id'])
        self.assertEqual(self.fixture.conn.execute("SELECT COUNT(*) FROM analysis_versions WHERE symbol='TEST'").fetchone()[0], 2)
        different = {**payload, 'business_summary': 'Different work'}
        self.assertEqual(self.request('POST', '/api/analysis/TEST/agent-scenarios', different)[0], 409)

    def test_backup_cannot_replace_files_during_active_read(self):
        entered, release = threading.Event(), threading.Event()
        def read(handler):
            entered.set()
            release.wait(5)
            handler._send_json({'analysis': []})
        with mock.patch.object(web.BakingMoneyHandler, 'handle_analysis_get', read):
            future = self.pool.submit(self.request, 'GET', '/api/analysis')
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.request('POST', '/api/backup/import', {})[0], 409)
            finally:
                release.set()
            self.assertEqual(future.result(2)[0], 200)

    def test_backup_excludes_new_reads_until_maintenance_finishes(self):
        entered, release = threading.Event(), threading.Event()
        def backup(handler):
            entered.set()
            release.wait(5)
            handler._send_json({'restored': True})
        with mock.patch.object(web.BakingMoneyHandler, 'handle_backup_import', backup):
            future = self.pool.submit(self.request, 'POST', '/api/backup/import', {})
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.request('GET', '/api/analysis')[0], 409)
            finally:
                release.set()
            self.assertEqual(future.result(2)[0], 200)
            self.assertEqual(self.request('GET', '/api/analysis')[0], 200)

    def test_refresh_rechecks_current_price_even_without_a_new_version(self):
        conn = self.fixture.conn
        row = dict(conn.execute('''SELECT r.id AS root_id,r.symbol,r.manual_price,
            r.manual_price_updated_at,v.id AS version_id,v.current_price
            FROM analysis_roots r JOIN analysis_versions v ON v.analysis_root_id=r.id''').fetchone())
        conn.execute('UPDATE analysis_versions SET current_price=33 WHERE id=?', (row['version_id'],))
        conn.commit()
        self.assertFalse(web.apply_refreshed_analysis_price(conn, row, 99, False, 'test'))
        self.assertEqual(conn.execute('SELECT current_price FROM analysis_versions').fetchone()[0], 33)

    def test_overlapping_momentum_refresh_rejects_same_symbol_before_tws(self):
        entered, release = threading.Event(), threading.Event()
        calls = []
        def bars(symbol, duration):
            calls.append((symbol, duration))
            if symbol == 'TEST':
                entered.set()
                if not release.wait(5):
                    raise TimeoutError('Test gate expired')
            return []
        # Isolate HTTP resource admission from the separate, serialized TWS queue.
        with mock.patch.object(web, 'fetch_historical_daily_bars', bars), \
             mock.patch.object(web, 'calculate_momentum_snapshot', return_value={
                 'metrics': {}, 'components': {}}):
            first = self.pool.submit(self.request, 'POST', '/api/analysis/momentum/update',
                                     {'symbols': ['TEST'], 'duration': '1 Y'})
            try:
                self.assertTrue(entered.wait(2))
                status, result = self.request('POST', '/api/analysis/momentum/update',
                                              {'symbols': ['TEST'], 'duration': '2 Y'})
                self.assertEqual(status, 409, result)
                self.assertEqual(len([s for s, _ in calls if s == 'TEST']), 1)
                # Another company's snapshot is admitted while TEST is busy.
                status, result = self.request('POST', '/api/analysis/momentum/update',
                                              {'symbols': ['OTHER'], 'duration': '2 Y'})
                self.assertEqual(status, 200, result)
            finally:
                release.set()
                self.assertEqual(first.result(2)[0], 200)

    def test_tws_capacity_returns_http_503_for_positions_and_manual_quotes(self):
        entered, release = threading.Event(), threading.Event()
        worker = TwsWorker(lambda: None, capacity=1)
        def blocked():
            entered.set()
            release.wait(5)
        first = self.pool.submit(worker.call, blocked)
        second = None
        try:
            self.assertTrue(entered.wait(2))
            second = self.pool.submit(worker.call, lambda: None)
            deadline = time.monotonic() + 2
            while worker.queue.qsize() != 1 and time.monotonic() < deadline:
                time.sleep(.005)
            self.assertEqual(worker.queue.qsize(), 1)
            with mock.patch.object(web, 'get_tws_worker', return_value=worker):
                for method, path, body in (
                    ('GET', '/api/positions?refresh=1', None),
                    ('POST', '/api/manual-execution-quotes/refresh', {'symbols': ['TEST']}),
                ):
                    status, result = self.request(method, path, body)
                    self.assertEqual(status, 503, result)
                    self.assertIn('queue is full', result['error'])
            release.set()
            first.result(2)
            second.result(2)
            with mock.patch.object(web, 'get_tws_worker', return_value=worker):
                worker.close()
                status, result = self.request('GET', '/api/positions?refresh=1')
                self.assertEqual(status, 503, result)
                self.assertIn('stopped', result['error'])
        finally:
            release.set()
            first.result(2)
            if second:
                second.result(2)
            worker.close()


class WorkerOwnershipTests(unittest.TestCase):
    def test_tws_queue_is_bounded_and_never_replays_a_rejected_operation(self):
        entered, release = threading.Event(), threading.Event()
        calls = []
        worker = TwsWorker(lambda: None, capacity=1)
        def slow():
            entered.set()
            release.wait(5)
            calls.append('first')
        try:
            with ThreadPoolExecutor(2) as pool:
                first = pool.submit(worker.call, slow)
                self.assertTrue(entered.wait(2))
                second = pool.submit(worker.call, lambda: calls.append('second'))
                deadline = time.monotonic() + 2
                while worker.queue.qsize() != 1 and time.monotonic() < deadline:
                    time.sleep(.005)
                try:
                    self.assertEqual(worker.queue.qsize(), 1)
                    with self.assertRaises(TwsCapacity):
                        worker.call(lambda: calls.append('rejected'))
                finally:
                    release.set()
                first.result(2)
                second.result(2)
        finally:
            release.set()
            worker.close()
        self.assertEqual(calls, ['first', 'second'])

    def test_tws_sequence_reentrant_single_owner_and_exception_recovery(self):
        owners, closed = [], []
        worker = TwsWorker(lambda: closed.append(threading.get_ident()))
        try:
            def operation():
                owners.append((threading.get_ident(), id(__import__('asyncio').get_event_loop())))
                return worker.call(lambda: threading.get_ident())
            with ThreadPoolExecutor(4) as pool:
                results = list(pool.map(lambda _: worker.call(operation), range(8)))
            self.assertEqual(len(set(owners)), 1)
            self.assertEqual(len(set(results)), 1)
            self.assertNotEqual(results[0], threading.get_ident())
            with self.assertRaisesRegex(RuntimeError, 'once'):
                worker.call(lambda: (_ for _ in ()).throw(RuntimeError('once')))
            self.assertEqual(worker.call(lambda: 42), 42)
        finally:
            worker.close()
        self.assertEqual(closed, [results[0]])
        with self.assertRaises(TwsCapacity):
            worker.call(lambda: None)

    def test_http_mutation_and_ai_admission_are_atomic_in_both_directions(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            manager = JobManager(Path(td) / 'jobs.db')
            gate = threading.Event()
            try:
                with manager.mutation(('analysis:ONE',)):
                    with self.assertRaises(JobConflict):
                        manager.submit('blocked', 'test', {}, lambda: {}, resources=('analysis:ONE',))
                manager.submit('running', 'test', {},
                               lambda: (gate.wait(2), {'status_code': 200, 'data': {}})[1],
                               resources=('analysis:ONE',))
                with self.assertRaises(JobConflict), manager.mutation(('analysis:ONE',)):
                    pass
                with manager.mutation(('analysis:TWO',)):
                    pass
            finally:
                gate.set()
                manager.close()


if __name__ == '__main__':
    unittest.main()

import json, sqlite3, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
import web_server
from contextlib import closing
from background_jobs import JobManager, JobCapacity, report_progress
from test_review_reliability_api import ReliabilityAPI
from test_review_runs import ReviewRunsTest

class JournalFencing(ReviewRunsTest):

    def test_old_worker_cannot_complete_replacement_with_fresh_revision(self):
        self.event('evidence_assembler', 'start', agent_id='old', input_hash='b' * 64)
        lease = self.r['stages']['evidence_assembler'].get('lease_id')
        self.event('evidence_assembler', 'invalidate', reason='Changed input', new_input_hash='d' * 64, worker_stopped=True)
        self.event('evidence_assembler', 'start', agent_id='new', input_hash='d' * 64)
        with self.assertRaises(ValueError):
            self.event('evidence_assembler', 'complete', lease_id=lease, attempt=1, artifacts=[{'path': 'old.json', 'sha256': 'c' * 64, 'bytes': 2}])

    def test_narrow_invalidation_cannot_replace_global_methodology(self):
        self.complete('evidence_assembler')
        self.complete('omission_auditor')
        with self.assertRaises(ValueError):
            self.event('scenario_a', 'invalidate', reason='Changed method', input_hashes={'methodology': 'd' * 64})

    def test_unchanged_invalidation_preserves_attempt_budget(self):
        self.event('evidence_assembler', 'start', agent_id='a', input_hash='b' * 64)
        self.event('evidence_assembler', 'fail', message='Unavailable')
        self.event('evidence_assembler', 'invalidate', reason='Try same input again')
        self.assertEqual(self.r['stages']['evidence_assembler']['attempt'], 1)

class APIReviewFixes(ReliabilityAPI):

    def test_readback_is_bound_to_saved_receipt_hash_and_base(self):
        c = sqlite3.connect(self.db)
        c.executescript('CREATE TABLE analysis_roots(id INTEGER PRIMARY KEY,symbol TEXT); CREATE TABLE analysis_versions(id INTEGER PRIMARY KEY,analysis_root_id INTEGER,agent_submission_hash TEXT,agent_submission_preview_json TEXT);')
        c.execute("INSERT INTO analysis_roots VALUES(1,'NVDA')")
        c.execute('INSERT INTO analysis_versions VALUES(948,1,?,?)', ('e' * 64, json.dumps({'base_version_id': 944})))
        c.commit()
        c.close()
        run = {'symbol': 'NVDA', 'base_version_id': 944, 'stages': {'save': {'status': 'completed', 'saved_version_id': 948, 'submission_hash': 'e' * 64}}}
        web_server.validate_review_readback(run, 948)
        with self.assertRaises(ValueError):
            web_server.validate_review_readback(run, 943)
        run['stages']['save']['submission_hash'] = 'f' * 64
        with self.assertRaises(ValueError):
            web_server.validate_review_readback(run, 948)

    def test_bodyless_earnings_buttons_keep_working(self):
        for suffix, method in [('generate-watchpoints', 'handle_earnings_review_generate_watchpoints'), ('analyse-watchpoints', 'handle_earnings_review_analyse_watchpoints')]:
            with mock.patch.object(web_server.BakingMoneyHandler, method, lambda h, *args: h._send_json({'ok': True})):
                h = self.handler('/api/earnings-review/NVDA/1/' + suffix, None)
                h.do_POST()
                self.assertEqual(h.responses[-1][0], 202)
                job_id = h.responses[-1][1]['job']['id']
                deadline = time.monotonic() + 2
                while self.jobs.get(job_id)['status'] in ('queued', 'running') and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(self.jobs.get(job_id)['result']['data'], {'ok': True})

    def test_business_edit_and_restore_rejected_while_worker_runs(self):
        gate = threading.Event()
        started = threading.Event()
        try:
            self.jobs.submit('busy', 'analysis', {}, lambda: (started.set(), gate.wait(2), {'status_code': 200, 'data': {}})[-1])
            self.assertTrue(started.wait(1))
            for path, method in [('/api/analysis/NVDA/key-variables', 'do_POST'), ('/api/configuration/prompts', 'do_PUT'), ('/api/backup/import', 'do_POST'), ('/api/analysis/NVDA', 'do_DELETE')]:
                h = self.handler(path, {})
                getattr(h, method)()
                self.assertEqual(h.responses[-1][0], 409)
        finally:
            gate.set()

    def test_operation_database_is_separate_from_core_backup_database(self):
        self.assertNotEqual(str(web_server.operational_db_path()), str(self.db))

class WorkerReviewFixes(unittest.TestCase):

    def test_multi_company_domain_transaction_does_not_lock_progress(self):
        with tempfile.TemporaryDirectory() as td:
            core = Path(td) / 'core.db'
            ops = Path(td) / 'core.operations.db'
            manager = JobManager(ops)

            def work():
                with closing(sqlite3.connect(core)) as conn:
                    conn.execute('CREATE TABLE checks(symbol TEXT)')
                    for symbol in ('NVDA', 'ACN'):
                        conn.execute('INSERT INTO checks VALUES(?)', (symbol,))
                        report_progress('Analysing ' + symbol)
                    conn.commit()
                return {'status_code': 200, 'data': {'analysed': 2}}
            try:
                job = manager.submit('batch', 'recent-events', {}, work)
                deadline = time.monotonic() + 2
                while manager.get(job['id'])['status'] in ('queued', 'running') and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(manager.get(job['id'])['status'], 'succeeded')
                with closing(sqlite3.connect(core)) as conn:
                    self.assertEqual(conn.execute('SELECT COUNT(*) FROM checks').fetchone()[0], 2)
            finally:
                manager.close()

    def test_ai_and_http_use_the_same_dedicated_tws_owner(self):
        import sys, types
        from tws_worker import TwsWorker
        instances = []

        class FakeIB:
            def __init__(self):
                self.owner = threading.get_ident()
                self.connected = False
                self.client = None
                instances.append(self)

            def isConnected(self):
                if self.owner != threading.get_ident():
                    raise AssertionError('Cross-thread IB access')
                return self.connected

            def connect(self, *args, clientId, **kw):
                self.isConnected()
                self.client = clientId
                self.connected = True

            def reqMarketDataType(self, *args):
                self.isConnected()

            def disconnect(self):
                self.isConnected()
                self.connected = False

        with tempfile.TemporaryDirectory() as td, mock.patch.dict(sys.modules, {'ib_insync': types.SimpleNamespace(IB=FakeIB)}), mock.patch.object(web_server, '_ib', None):
            worker = TwsWorker(web_server.close_tws_connection)
            manager = JobManager(Path(td) / 'ops.db')
            try:
                with mock.patch.object(web_server, '_tws_worker', worker):
                    connection = worker.call(web_server.get_ib_connection)
                    job = manager.submit('ib', 'analysis', {}, lambda: {'status_code': 200, 'data': {'client': worker.call(lambda: web_server.get_ib_connection().client)}})
                    deadline = time.monotonic() + 2
                    while manager.get(job['id'])['status'] in ('queued', 'running') and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertEqual(manager.get(job['id'])['result']['data']['client'], web_server.IB_CLIENT_ID)
                    self.assertIs(worker.call(web_server.get_ib_connection), connection)
                    self.assertEqual(len(instances), 1)
                    with self.assertRaises(RuntimeError):
                        web_server.get_ib_connection()
            finally:
                manager.close()
                worker.close()

    def test_progress_failure_never_aborts_business_callback(self):
        from background_jobs import _progress
        token = _progress.set(lambda message: (_ for _ in ()).throw(sqlite3.OperationalError('database is locked')))
        try:
            report_progress('Second company starts')
        finally:
            _progress.reset(token)

    def test_bookkeeping_failure_stops_admission_without_replaying_callback(self):
        with tempfile.TemporaryDirectory() as td:
            manager = JobManager(Path(td) / 'jobs.db')
            called = []
            try:
                with mock.patch.object(manager, '_set', side_effect=sqlite3.OperationalError('database is locked')):
                    job = manager.submit('one', 'operation', {}, lambda: called.append(1))
                    limit = time.monotonic() + 1
                    while manager.worker.is_alive() and time.monotonic() < limit:
                        time.sleep(0.01)
                    with self.assertRaises(JobCapacity):
                        manager.submit('two', 'operation', {}, lambda: called.append(2))
                self.assertEqual(called, [])
                self.assertIn(manager.get(job['id'])['status'], ['interrupted', 'blocked'])
            finally:
                manager.close()
if __name__ == '__main__':
    unittest.main()

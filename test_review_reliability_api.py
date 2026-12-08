import json, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
import web_server
from background_jobs import JobManager
from review_runs import ReviewRunStore

class ReliabilityAPI(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'test.db'
        self.patch = mock.patch.object(web_server, 'DB_PATH', str(self.db))
        self.patch.start()
        self.jobs = JobManager(self.db)
        self.store = ReviewRunStore(self.db)
        self.jpatch = mock.patch.object(web_server, 'get_job_manager', return_value=self.jobs, create=True)
        self.jpatch.start()

    def tearDown(self):
        self.jobs.close()
        self.jpatch.stop()
        self.patch.stop()
        self.tmp.cleanup()

    def handler(self, path, payload=None, headers=None):
        h = object.__new__(web_server.BakingMoneyHandler)
        h.path = path
        h.headers = headers or {}
        h.responses = []
        h._read_json_body = lambda: payload
        h._send_json = lambda data, status=200: h.responses.append((status, data))
        return h

    def test_run_routes_and_stale_update(self):
        with mock.patch.object(web_server, 'validate_review_base', return_value=None, create=True):
            h = self.handler('/api/review-runs', {'symbol': 'NVDA', 'base_version_id': 944, 'input_hashes': {'methodology': 'a' * 64}, 'run_id': 'api-test'})
            h.do_POST()
            self.assertEqual(h.responses[-1][0], 201)
        h = self.handler('/api/review-runs/api-test/events', {'expected_revision': 0, 'stage': 'evidence_assembler', 'action': 'start', 'agent_id': 'actual', 'input_hash': 'b' * 64})
        h.do_POST()
        self.assertEqual(h.responses[-1][1]['run']['revision'], 1)
        h.do_POST()
        self.assertEqual(h.responses[-1][0], 409)
        h = self.handler('/api/review-runs?symbol=NVDA')
        h.do_GET()
        self.assertEqual(len(h.responses[-1][1]['runs']), 1)

    def test_slow_ai_handler_does_not_block_health_or_status(self):
        gate = threading.Event()
        started = threading.Event()

        def slow(h):
            started.set()
            gate.wait(2)
            h._send_json({'analysis': {'id': 12}}, 201)
        try:
            with mock.patch.object(web_server.BakingMoneyHandler, 'handle_analysis_post', slow):
                h = self.handler('/api/analysis', {'symbol': 'NVDA'}, {'X-Request-ID': 'one'})
                h.do_POST()
                self.assertEqual(h.responses[-1][0], 202)
                id = h.responses[-1][1]['job']['id']
                self.assertTrue(started.wait(1))
                health = self.handler('/api/health')
                health.do_GET()
                self.assertEqual(health.responses[-1][0], 200)
                status = self.handler('/api/jobs/' + id)
                status.do_GET()
                self.assertEqual(status.responses[-1][1]['job']['status'], 'running')
                gate.set()
                limit = time.monotonic() + 2
                while self.jobs.get(id)['status'] == 'running' and time.monotonic() < limit:
                    time.sleep(0.01)
                self.assertEqual(self.jobs.get(id)['result']['data']['analysis']['id'], 12)
        finally:
            gate.set()

    def test_work_submission_is_never_dispatched_to_ai_worker(self):
        h = self.handler('/api/analysis/NVDA/agent-scenarios', {'dry_run': True})
        with mock.patch.object(web_server.BakingMoneyHandler, 'handle_agent_scenario_submission', lambda h, s: h._send_json({'ok': True})), mock.patch.object(self.jobs, 'submit') as submit:
            h.do_POST()
            self.assertEqual(h.responses[-1][0], 200)
            submit.assert_not_called()

    def test_compact_receipt_omits_only_detail_and_preserves_default(self):
        for compact in (False, True):
            h = self.handler('/api/analysis/NVDA/agent-scenarios' + ('?compact_receipt=1' if compact else ''), {'dry_run': False})

            class Conn:

                def close(self):
                    pass
            with mock.patch.object(web_server, 'get_db_connection', return_value=Conn()), mock.patch.object(web_server, 'submit_agent_scenarios', return_value={'dry_run': False, 'version_id': 948, 'analysis': {'large': 'detail'}}):
                h.handle_agent_scenario_submission('NVDA')
            status, body = h.responses[-1]
            self.assertEqual(status, 201)
            self.assertEqual(body['version_id'], 948)
            self.assertEqual('analysis' in body, not compact)
if __name__ == '__main__':
    unittest.main()

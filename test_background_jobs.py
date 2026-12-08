import tempfile, threading, time, unittest
from pathlib import Path
from background_jobs import JobManager, JobConflict, JobCapacity, report_progress

class JobsTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'jobs.db'
        self.manager = JobManager(self.db, capacity=2)

    def tearDown(self):
        self.manager.close()
        self.tmp.cleanup()

    def wait(self, id):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            j = self.manager.get(id)
            if j['status'] not in ('queued', 'running'):
                return j
            time.sleep(0.01)
        self.fail('Worker did not finish within test deadline')

    def test_success_and_exact_replay(self):
        calls = []

        def execute():
            calls.append(1)
            report_progress('Checked scenario pass 1')
            return {'status_code': 201, 'data': {'analysis': {'id': 4}}}
        job = self.manager.submit('request-one', 'rerun', {'version_id': 2}, execute)
        done = self.wait(job['id'])
        self.assertEqual(done['status'], 'succeeded')
        self.assertEqual(done['result']['status_code'], 201)
        again = self.manager.submit('request-one', 'rerun', {'version_id': 2}, execute)
        self.assertEqual(again['id'], job['id'])
        self.assertEqual(calls, [1])
        with self.assertRaises(JobConflict):
            self.manager.submit('request-one', 'rerun', {'version_id': 3}, execute)

    def test_original_error_retained(self):
        job = self.manager.submit('bad', 'rerun', {}, lambda: {'status_code': 400, 'data': {'error': 'Invalid Base'}})
        self.assertEqual(self.wait(job['id'])['result']['data']['error'], 'Invalid Base')
        self.assertEqual(self.manager.get(job['id'])['status'], 'failed')

    def test_bound_queue_and_status_independent_of_slow_worker(self):
        gate = threading.Event()
        started = threading.Event()

        def slow():
            started.set()
            gate.wait(3)
            return {'status_code': 200, 'data': {'ok': True}}
        try:
            one = self.manager.submit('one', 'slow', {}, slow)
            self.assertTrue(started.wait(1))
            self.manager.submit('two', 'slow', {}, slow)
            with self.assertRaises(JobCapacity):
                self.manager.submit('three', 'slow', {}, slow)
            t = time.monotonic()
            self.assertEqual(self.manager.get(one['id'])['status'], 'running')
            self.assertLess(time.monotonic() - t, 0.5)
        finally:
            gate.set()

    def test_restart_marks_unfinished_job_interrupted(self):
        with self.manager.connect() as c:
            c.execute("INSERT INTO operational_jobs(id,request_key,digest,operation,state,created,updated,progress_at,message,result) VALUES('old','old','x','rerun','running',0,0,0,'waiting',NULL)")
        self.manager.close()
        self.manager = JobManager(self.db)
        self.assertEqual(self.manager.get('old')['status'], 'interrupted')

    def test_exception_is_visible_and_worker_keeps_running(self):

        def fail():
            raise RuntimeError('source unavailable')
        one = self.manager.submit('fail', 'test', {}, fail)
        self.assertEqual(self.wait(one['id'])['status'], 'failed')
        two = self.manager.submit('next', 'test', {}, lambda: {'status_code': 200, 'data': {}})
        self.assertEqual(self.wait(two['id'])['status'], 'succeeded')
if __name__ == '__main__':
    unittest.main()

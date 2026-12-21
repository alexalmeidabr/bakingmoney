"""Request attribution and passive broker diagnostics, without network or live DBs."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock

import database_monitoring as dm
import system_monitor as sm
from ib_connections import active_profile
from tws_worker import TwsWorker


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.recorder = sm.Recorder()
        self.patch = mock.patch.object(sm, 'recorder', self.recorder)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.metrics = dm.Monitor()
        self.patch2 = mock.patch.object(dm, 'monitor', self.metrics)
        self.patch2.start()
        self.addCleanup(self.patch2.stop)

    def test_database_attribution_errors_and_no_private_values(self):
        with tempfile.TemporaryDirectory() as td, sm.request('POST','/api/paper-trading/preview?token=private') as trace:
            with closing(dm.connect(Path(td)/'test.db')) as c:
                c.execute('CREATE TABLE private(value TEXT UNIQUE)')
                c.execute('INSERT INTO private VALUES (?)', ('private-account',))
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute('INSERT INTO private VALUES (?)', ('private-account',))
                current = self.recorder.snapshot(1)
                self.assertIsNotNone(current['connections'][0]['transaction_seconds'])
                c.commit()
            sm.recorder.finish(trace, 200)
        data = self.recorder.snapshot(1)
        self.assertEqual(data['connections'], [])
        self.assertEqual(data['recent'][0]['db']['main:INSERT']['count'], 2)
        self.assertEqual(data['events'][0]['category'], 'constraint')
        text = json.dumps(data)
        for value in ('private-account', 'token=private', 'CREATE TABLE', 'INSERT INTO'):
            self.assertNotIn(value, text)

    def test_worker_handoff_preserves_parent_and_profile_without_context_leak(self):
        worker = TwsWorker(lambda: None, profile='paper')
        self.addCleanup(worker.close)
        with sm.request('POST', '/api/paper-trading/preview') as trace:
            with sm.span('application.dispatch'):
                result = worker.call(lambda: (sm.current_id(), sm.profile()))
            self.assertEqual(result, (trace['id'], 'paper'))
            sm.recorder.finish(trace, 200)
        self.assertEqual(worker.call(sm.current_id), None)
        exported = self.recorder.snapshot(1)['recent'][0]
        child = next(s for s in exported['spans'] if s['name']=='tws.execute')
        parent = next(s for s in exported['spans'] if s['name']=='application.dispatch')
        self.assertEqual(child['parent_id'], parent['id'])

    def test_active_stages_failure_and_bounded_details(self):
        with sm.request('GET', '/api/analysis/SECRET') as trace:
            with sm.span('tws.quotes', 'paper-execution'):
                self.assertEqual(self.recorder.snapshot(1)['active'][0]['spans'][0]['duration_ms'], None)
            for _ in range(sm.MAX_SPANS+3):
                with sm.span('tws.quotes'): pass
            sm.count('missing_quotes', 2)
            sm.recorder.finish(trace, 200)
        result = self.recorder.snapshot(1)['recent'][0]
        self.assertEqual(result['outcome'], 'partial success')
        self.assertEqual(len(result['spans']), sm.MAX_SPANS)
        self.assertGreater(result['dropped_spans'], 0)
        self.assertNotIn('SECRET', json.dumps(result))
        def fail(): raise ValueError('private exception')
        with sm.request('JOB', '/api/jobs/preview') as trace:
            with self.assertRaises(ValueError):
                sm.timed('tws.quotes')(fail)()
            self.recorder.finish(trace, 500)
        self.assertTrue(self.recorder.snapshot(1)['recent'][0]['spans'][0]['failed'])

    def test_background_completion_is_linked_and_does_not_repeat_callback(self):
        calls=[]
        with sm.request('POST','/api/analysis/ABC/rerun-scenarios') as parent:
            callback=sm.background(lambda: calls.append(1) or {'status_code':409},'rerun-scenarios')
            self.recorder.finish(parent,202)
        thread=threading.Thread(target=callback);thread.start();thread.join(2)
        completed=self.recorder.snapshot(1)['recent'][0]
        self.assertEqual(calls,[1])
        self.assertEqual(completed['parent_id'],parent['id'])
        self.assertEqual(completed['outcome'],'conflict')
        self.assertIn('queue_wait_ms',completed['counters'])

    def test_real_paper_service_command_links_to_admission_and_preserves_no_order_behavior(self):
        from paper_execution import PaperService, PaperStore, PaperEngine
        from test_paper_execution import FakeBroker
        entered, release = threading.Event(), threading.Event()
        calls = []
        def command(engine, name, **kwargs):
            calls.append(name)
            entered.set()
            if not release.wait(5): raise TimeoutError('Test gate expired')
        with tempfile.TemporaryDirectory() as td:
            store=PaperStore(Path(td)/'test.db');broker=FakeBroker()
            service=PaperService(store,lambda:broker)
            with mock.patch.object(PaperEngine,'command',command), mock.patch.object(PaperEngine,'step',return_value=True):
                try:
                    service.start();self.assertTrue(service.ready.wait(2))
                    with sm.request('POST','/api/paper-trading/preview') as parent:
                        service.request('preview');self.recorder.finish(parent,202)
                    self.assertTrue(entered.wait(7))
                    active=self.recorder.snapshot(1)['active'][0]
                    self.assertEqual(active['parent_id'],parent['id'])
                    self.assertEqual(active['spans'][0]['profile'],'paper-execution')
                    self.assertIn('queue_wait_ms',active['counters'])
                    service.stop_event.set();release.set();service.close()
                    self.assertEqual(calls,['preview'])
                    self.assertEqual(broker.sent,[])
                    child=self.recorder.snapshot(1)['recent'][0]
                    self.assertEqual(child['status'],200)
                finally:release.set();service.close()

    def test_broker_observation_issues_no_calls_and_preserves_return_and_exception(self):
        class Fake:
            def __init__(self): self.calls=0
            def reqPositions(self): self.calls+=1;return ['value']
            def reqMktData(self): self.calls+=1;raise TimeoutError('private')
        ib=Fake();sm.attach_broker(ib,'paper');sm.attach_broker(ib,'paper')
        self.assertEqual(ib.calls,0)
        with sm.request('POST','/api/paper-trading/reconcile') as trace:
            self.assertEqual(ib.reqPositions(),['value'])
            with self.assertRaises(TimeoutError):ib.reqMktData()
            sm.recorder.broker_event('paper',100)
            sm.recorder.broker_event('paper',2104)
            self.recorder.finish(trace,500)
        self.assertEqual(ib.calls,2)
        data=self.recorder.snapshot(1)
        self.assertEqual(data['recent'][0]['counters']['outbound_requests'],2)
        self.assertEqual(data['events'][0]['category'],'connectivity restored')
        self.assertNotIn('upstream',data['broker']['paper'])

    def test_percentiles_never_exceed_actual_maximum_and_new_kinds_survive_history(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'history.json'
            monitor=dm.Monitor();monitor.start_history(path)
            monitor.record('stage','paper:tws.quotes',33194)
            monitor.close()
            restored=dm.Monitor();restored.start_history(path)
            try:
                row=restored.snapshot(24)['metrics'][0]
                self.assertLessEqual(row['p95_ms'],row['max_ms'])
                self.assertEqual(row['kind'],'stage')
            finally:restored.close()

    def test_diagnostics_scope_is_excluded_and_telemetry_failure_does_not_replace_business_result(self):
        with sm.suspend(), sm.span('application.access'):
            sm.count('contracts',1)
        self.assertEqual(self.metrics.snapshot(1)['metrics'],[])
        with mock.patch.object(dm.monitor,'record',side_effect=OSError('full')):
            self.assertEqual(sm.timed('tws.quotes')(lambda:42)(),42)


class HTTPTraceTests(unittest.TestCase):
    def test_mcp_monitor_is_read_only_and_supports_window(self):
        import bakingmoney_mcp_server as mcp
        endpoint = mcp.ENDPOINT_BY_NAME['get_system_monitor']
        self.assertEqual(endpoint, ('GET', '/api/admin/system-monitor'))
        self.assertTrue(mcp.endpoint_tool('get_system_monitor', *endpoint)['annotations']['readOnlyHint'])
        self.assertTrue(any(p.fullmatch(endpoint[1]) for p in mcp.ROUTES['GET']))
        self.assertFalse(any(p.fullmatch(endpoint[1]) for p in mcp.ROUTES['POST']))
        self.assertIn('hours', mcp.QUERY_KEYS)

    def test_read_only_snapshot_and_header(self):
        from test_http_concurrency import ConcurrentHTTPTests
        fixture=ConcurrentHTTPTests();fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        before=len(sm.recorder.snapshot(1)['recent'])
        code,data=fixture.request('GET','/api/admin/system-monitor?hours=1')
        self.assertEqual(code,200)
        self.assertIn('system',data)
        self.assertIn('tws_connections',data)
        self.assertEqual(len(sm.recorder.snapshot(1)['recent']),before)
        self.assertEqual(fixture.request('GET','/api/admin/system-monitor?hours=2')[0],400)
        import http.client
        c=http.client.HTTPConnection(*fixture.server.server_address,timeout=2)
        try:
            c.request('GET','/api/health');r=c.getresponse();r.read()
            self.assertRegex(r.getheader('X-Request-ID'),r'^[a-f0-9]{32}$')
        finally:c.close()


if __name__=='__main__':unittest.main()

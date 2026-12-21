"""Request attribution and passive broker diagnostics, without network or live DBs."""
from contextlib import closing
import json
import asyncio
import io
from pathlib import Path
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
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

    def test_async_broker_timing_covers_await_and_preserves_concurrent_results(self):
        class Fake:
            async def reqContractDetailsAsync(self, value):
                await asyncio.sleep(0)
                return value
        ib=Fake();sm.attach_broker(ib,'paper-execution')
        @sm.timed_async('tws.quotes','paper-execution')
        async def collect():
            tasks=[asyncio.create_task(ib.reqContractDetailsAsync(value)) for value in (1,2)]
            await asyncio.sleep(0)
            active=self.recorder.snapshot(1)['active'][0]
            self.assertTrue(any(s['name']=='tws.quotes' and s['duration_ms'] is None for s in active['spans']))
            return await asyncio.gather(*tasks)
        loop=asyncio.new_event_loop()
        try:
            with sm.request('JOB','/api/paper-trading/preview') as trace:
                self.assertEqual(loop.run_until_complete(collect()),[1,2])
                self.recorder.finish(trace,200)
            result=self.recorder.snapshot(1)['recent'][0]
            self.assertEqual(result['counters']['outbound_requests'],2)
            self.assertEqual(len([s for s in result['spans'] if s['name']=='tws.contracts']),2)
            self.assertTrue(all(s['duration_ms'] is not None for s in result['spans']))
        finally:loop.close()

    def test_preparation_superseded_keeps_its_exception_and_records_conflict(self):
        from paper_execution import PaperService, PaperStore, PreparationSuperseded
        with tempfile.TemporaryDirectory() as td:
            service=PaperService(PaperStore(Path(td)/'test.db'),lambda:None)
            with self.assertRaises(PreparationSuperseded):
                with service._trace_command({'name':'preview'}):
                    raise PreparationSuperseded('Newer Pause remains authoritative')
            trace=self.recorder.snapshot(1)['recent'][0]
            self.assertEqual((trace['status'],trace['outcome']),(409,'superseded'))

    def test_socket_events_use_request_ids_instead_of_connection_callback_context(self):
        from eventkit import Event
        from ib_insync.connection import Connection
        loop=asyncio.new_event_loop();asyncio.set_event_loop(loop)
        transports=[]
        class Server(asyncio.Protocol):
            def connection_made(self, transport): transports.append(transport)
        class Client:
            def getReqId(self): return 42
        server=loop.run_until_complete(loop.create_server(Server,'127.0.0.1',0))
        ib=SimpleNamespace(errorEvent=Event(),disconnectedEvent=Event(),client=Client())
        conn=Connection()
        conn.hasData += lambda data: ib.errorEvent.emit(int(data),354,'private broker message',None)
        sm.attach_broker(ib,'paper')
        try:
            with sm.request('POST','/api/paper-trading/reconcile') as first:
                loop.run_until_complete(conn.connectAsync(*server.sockets[0].getsockname()))
                self.recorder.finish(first,200)
            with sm.request('POST','/api/paper-trading/preview') as second:
                self.assertEqual(ib.client.getReqId(),42)
                transports[0].write(b'42');loop.run_until_complete(asyncio.sleep(.01))
                event=self.recorder.snapshot(1)['events'][0]
                self.assertEqual(event['trace_id'],second['id'])
                ib.errorEvent.emit(-1,1100,'private global message',None)
                self.assertIsNone(self.recorder.snapshot(1)['events'][0]['trace_id'])
                ib.errorEvent.emit(999,354,'unregistered request',None)
                self.assertIsNone(self.recorder.snapshot(1)['events'][0]['trace_id'])
                self.recorder.finish(second,200)
            other=SimpleNamespace(errorEvent=Event(),client=Client())
            sm.attach_broker(other,'live')
            other.errorEvent.emit(42,354,'another connection',None)
            self.assertIsNone(self.recorder.snapshot(1)['events'][0]['trace_id'])
            self.assertNotIn('private broker message',json.dumps(self.recorder.snapshot(1)))
        finally:
            conn.disconnect();server.close()
            loop.run_until_complete(server.wait_closed());loop.run_until_complete(asyncio.sleep(.01))
            for transport in transports: transport.close()
            loop.close();asyncio.set_event_loop(None)

    def test_failed_initial_paper_step_is_not_reported_as_success(self):
        from paper_execution import PaperService, PaperEngine
        from test_paper_execution import EngineTests, NOW
        fixture=EngineTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        fixture.broker.fail_submit=True
        service=PaperService(fixture.store,lambda:fixture.broker)
        closed=threading.Event()
        def close(): service.stop_event.set();closed.set()
        def engine(*args,**kwargs): return PaperEngine(*args,**kwargs,clock=lambda:NOW)
        with mock.patch('paper_execution.PaperEngine',side_effect=engine), mock.patch.object(fixture.broker,'close',side_effect=close):
            try:
                service.start();self.assertTrue(service.ready.wait(2))
                with sm.request('POST','/api/paper-trading/run') as parent:
                    service.request('run',account=fixture.broker.account,expected_revision=fixture.store.control()['revision'])
                    self.recorder.finish(parent,202)
                self.assertTrue(closed.wait(7));service.close()
                self.assertEqual(fixture.store.control()['state'],'paused')
                self.assertEqual(fixture.store.orders()[0]['state'],'UNCERTAIN')
                child=next(t for t in self.recorder.snapshot(1)['recent'] if t['source']=='paper command')
                self.assertEqual(child['status'],500)
                self.assertEqual(child['outcome'],'interrupted')
                self.assertEqual(child['parent_id'],parent['id'])
                self.assertEqual(len(fixture.broker.sent),1)
            finally:service.close()

    def test_explicit_broker_ids_expire_and_do_not_reuse_finished_callback_context(self):
        from eventkit import Event
        class Client:
            def reqMktData(self, reqId, contract): return reqId
            def placeOrder(self, orderId, contract, order): return orderId
        ib=SimpleNamespace(client=Client(),errorEvent=Event(),disconnectedEvent=Event())
        sm.attach_broker(ib,'paper-execution')
        with sm.request('POST','/api/paper-trading/run') as trace:
            self.assertEqual(ib.client.placeOrder(71,None,None),71)
            ib.errorEvent.emit(71,201,'private order failure',None)
            self.assertEqual(self.recorder.snapshot(1)['events'][0]['trace_id'],trace['id'])
            self.recorder.finish(trace,200)
            # A request auto-issued from a completed protocol context has no owner.
            ib.client.reqMktData(72,None)
            ib.errorEvent.emit(72,354,'unowned',None)
            self.assertIsNone(self.recorder.snapshot(1)['events'][0]['trace_id'])
            with mock.patch.object(sm.time,'monotonic',return_value=sm.time.monotonic()+sm.REQUEST_OWNER_TTL+1):
                ib.errorEvent.emit(71,201,'expired',None)
                self.assertIsNone(self.recorder.snapshot(1)['events'][0]['trace_id'])
        with sm.request('POST','/api/paper-trading/preview') as current:
            ib.client.reqMktData(73,None)
            ib.disconnectedEvent.emit()
            ib.errorEvent.emit(73,354,'previous connection',None)
            self.assertIsNone(self.recorder.snapshot(1)['events'][0]['trace_id'])
            self.recorder.finish(current,200)

    def test_simultaneous_active_and_completed_details_stay_inside_response_budget(self):
        template=[dict(id=i,parent_id=None,name='tws.contracts',profile='paper-execution',offset_ms=0,duration_ms=1,failed=False) for i in range(100)]
        for i in range(100):
            trace=self.recorder.begin('JOB','/api/paper-trading/preview')
            trace['spans']=[dict(s) for s in template]
            trace['_start']-=2
            self.recorder.finish(trace,200)
        for i in range(128):
            trace=self.recorder.begin('JOB','/api/paper-trading/preview')
            trace['spans']=[dict(s,duration_ms=None) for s in template]
        data=dict(hours=168,system=self.recorder.snapshot(168),metrics=[],trend=[])
        bounded=sm.bound_response(data)
        self.assertLessEqual(len(json.dumps(bounded).encode()),sm.MAX_RESPONSE_BYTES)
        self.assertEqual(len(bounded['system']['active']),128)
        self.assertTrue(bounded['response_coverage']['truncated'])
        self.assertGreater(bounded['response_coverage']['omitted_spans'],0)
        self.assertEqual(bounded['response_coverage']['omitted_traces'],0)

    def test_dense_response_is_deduplicated_bounded_and_accepted_by_mcp(self):
        for i in range(100):
            with sm.request('JOB','/api/paper-trading/preview') as trace:
                for j in range(100):
                    with sm.span('tws.contracts','paper-execution'):pass
                trace['_start']-=2
                self.recorder.finish(trace,200)
        data=dict(hours=168,system=self.recorder.snapshot(168),metrics=[],trend=[])
        self.assertGreater(len(json.dumps(data).encode()),3000000)
        bounded=sm.bound_response(data)
        payload=json.dumps(bounded,allow_nan=False).encode()
        self.assertLessEqual(len(payload),sm.MAX_RESPONSE_BYTES)
        self.assertEqual(len(bounded['system']['trace_details']),100)
        self.assertEqual(set(bounded['system']['recent']),set(bounded['system']['slow']))
        self.assertTrue(all(isinstance(id,str) for id in bounded['system']['recent']))
        import bakingmoney_mcp_server as mcp
        response=mock.Mock(status=200)
        response.read=io.BytesIO(payload).read
        response.getheader.return_value='application/json'
        connection=mock.Mock();connection.getresponse.return_value=response
        with mock.patch.object(mcp.http.client,'HTTPConnection',return_value=connection):
            result=mcp.call_endpoint('get_system_monitor',{})
        self.assertEqual(result['status_code'],200)

    def test_response_budget_discloses_omitted_spans_and_aggregate_samples(self):
        for i in range(10):
            with sm.request('JOB','/api/paper-trading/preview') as trace:
                for j in range(100):
                    with sm.span('tws.contracts','paper-execution'):pass
                self.recorder.finish(trace,200)
        data=dict(hours=168,system=self.recorder.snapshot(168),metrics=[],trend=[{'timestamp':i,'kind':'db','count':1,'p95_ms':1} for i in range(10000)])
        bounded=sm.bound_response(data,max_bytes=50000)
        self.assertLessEqual(len(json.dumps(bounded).encode()),50000)
        self.assertTrue(bounded['response_coverage']['truncated'])
        self.assertGreater(bounded['response_coverage']['omitted_spans'],0)
        self.assertGreater(bounded['response_coverage']['omitted_trend'],0)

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

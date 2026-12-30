import json
from contextlib import closing
from pathlib import Path
import tempfile
import http.client
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

import web_server as web
import paper_trading_api as api


class Handler:
    def __init__(self, path='/api/paper-trading', body=None, headers=None, remote='127.0.0.1'):
        self.path, self.body = path, body or {}
        self.headers = {'Host': '127.0.0.1:8080', 'Sec-Fetch-Site': 'same-origin', 'Origin': 'http://127.0.0.1:8080', **(headers or {})}
        self.client_address = (remote, 123)
        self.server = SimpleNamespace(server_address=('127.0.0.1', 8080))
        self.response = None
    def _send_json(self, value, status=200): self.response = (status, value)
    def _read_json_body(self): return self.body


class ApiTests(unittest.TestCase):
    def test_order_review_requires_local_origin_exact_account_and_typed_binding(self):
        body=dict(account='DU12345',expected_revision=0,order_ref='bm-paper-old')
        for invalid,headers,status in [(body,{},403),(dict(body,account='DU999'),{'X-Paper-Token':api.CONTROL_TOKEN},403),
                (dict(body,expected_revision=True),{'X-Paper-Token':api.CONTROL_TOKEN},400)]:
            h=Handler('/api/paper-trading/review-order',invalid,headers);api.dispatch(web,h,'POST')
            self.assertEqual(h.response[0],status)
        self.service.request.assert_not_called()
        h=Handler('/api/paper-trading/review-order',body,{'X-Paper-Token':api.CONTROL_TOKEN});api.dispatch(web,h,'POST')
        self.assertEqual(h.response[0],202);self.service.request.assert_called_once_with('review-order',**body)

    def test_order_resolution_rejects_missing_acknowledgements_and_disabled_permission(self):
        body=dict(account='DU12345',expected_revision=0,order_ref='bm-paper-old',review_id='a'*32,
            confirm_not_executed=True,acknowledge_no_broker_receipt=True,reason='Reviewed TWS Orders, Trades and Portfolio.')
        h=Handler('/api/paper-trading/resolve-order',body,{'X-Paper-Token':api.CONTROL_TOKEN});api.dispatch(web,h,'POST')
        self.assertEqual(h.response[0],403)
        with mock.patch.dict('os.environ',{'IB_PAPER_TRADING_ALLOWED':'true'}):
            for bad in (dict(body,confirm_not_executed=1),dict(body,acknowledge_no_broker_receipt=False),dict(body,reason='short')):
                h=Handler('/api/paper-trading/resolve-order',bad,{'X-Paper-Token':api.CONTROL_TOKEN});api.dispatch(web,h,'POST')
                self.assertEqual(h.response[0],400)
            self.service.request.assert_not_called()
            h=Handler('/api/paper-trading/resolve-order',body,{'X-Paper-Token':api.CONTROL_TOKEN});api.dispatch(web,h,'POST')
            self.assertEqual(h.response[0],202)
            self.service.request.assert_called_once_with('resolve-order',account=body['account'],expected_revision=0,confirmation=body)

    def test_order_resolution_writes_are_not_available_through_agent_mcp_routes(self):
        import re
        from bakingmoney_mcp_server import ROUTES
        for path in ('/api/paper-trading/review-order','/api/paper-trading/resolve-order'):
            self.assertFalse(any(re.fullmatch(pattern,path) for pattern in ROUTES['POST']))

    def test_lost_confirmation_reply_reconciles_exact_receipt_without_queuing_another_write(self):
        from paper_execution import PaperStore,digest,encode
        body=dict(account='DU12345',expected_revision=0,order_ref='bm-paper-old',review_id='a'*32,
            confirm_not_executed=True,acknowledge_no_broker_receipt=True,reason='Reviewed TWS Orders, Trades and Portfolio.')
        with PaperStore(web.DB_PATH).db() as c:
            c.execute('INSERT INTO paper_order_resolutions VALUES (?,?,?,?)',(body['review_id'],body['order_ref'],digest(body),encode({'review_id':body['review_id']})))
        with mock.patch.dict('os.environ',{'IB_PAPER_TRADING_ALLOWED':'true'}):
            h=Handler('/api/paper-trading/resolve-order',body,{'X-Paper-Token':api.CONTROL_TOKEN});api.dispatch(web,h,'POST')
            self.assertEqual(h.response[0],200);self.assertEqual(h.response[1]['resolution']['review_id'],body['review_id'])
            h=Handler('/api/paper-trading/resolve-order',dict(body,reason='A changed explanation.'),{'X-Paper-Token':api.CONTROL_TOKEN});api.dispatch(web,h,'POST')
            self.assertEqual(h.response[0],409)
        self.service.request.assert_not_called()

    def test_status_reads_connection_metadata_without_touching_broker(self):
        from paper_execution import PaperService, PaperStore
        def forbidden():raise AssertionError('Status must never connect to TWS')
        service=PaperService(PaperStore(web.DB_PATH),forbidden)
        service.thread=SimpleNamespace(is_alive=lambda:True);service.owns_process=True
        with mock.patch.object(web,'get_paper_service',return_value=service):
            h=Handler();api.dispatch(web,h,'GET')
        self.assertEqual(h.response[0],200)
        self.assertEqual(h.response[1]['broker_connection']['state'],'unknown')
        self.assertIsNone(h.response[1]['broker_connection']['sync_id'])

    def test_baseline_review_requires_exact_account_revision_and_review_identifier(self):
        body = dict(account='DU12345', expected_revision=1, recovery_id='a' * 32)
        for invalid, expected in [(dict(body, account='U12345'), 403),
                (dict(body, expected_revision=True), 400), (dict(body, recovery_id=''), 400)]:
            h = Handler('/api/paper-trading/recover', invalid, {'X-Paper-Token':api.CONTROL_TOKEN})
            api.dispatch(web, h, 'POST')
            self.assertEqual(h.response[0], expected)
        self.service.request.assert_not_called()
        h = Handler('/api/paper-trading/recover', body, {'X-Paper-Token':api.CONTROL_TOKEN})
        api.dispatch(web, h, 'POST')
        self.assertEqual(h.response[0], 202)
        self.service.request.assert_called_once_with('recover', **body)

    def test_an_old_baseline_review_cannot_queue_after_pause(self):
        from paper_execution import PaperStore, PaperService
        store = PaperStore(web.DB_PATH)
        store.change(lambda v:v.update(baseline_recovery={'id':'a' * 32}))
        revision = store.control()['revision']
        service = PaperService(store, lambda:None)
        service.thread=SimpleNamespace(is_alive=lambda:True);service.owns_process=True
        self.service_patch.stop()
        with mock.patch.object(web,'get_paper_service',return_value=service):
            service.request('pause')
            h=Handler('/api/paper-trading/recover', dict(account='DU12345', expected_revision=revision,
                recovery_id='a' * 32), {'X-Paper-Token':api.CONTROL_TOKEN})
            api.dispatch(web,h,'POST')
            self.assertEqual(h.response[0],409)
            self.assertIsNone(store.control()['command'])

    def test_repeated_stop_or_pause_revokes_a_dialog_opened_after_the_previous_stop(self):
        from paper_execution import PaperStore, PaperService
        store=PaperStore(web.DB_PATH);service=PaperService(store,lambda:None)
        service.thread=SimpleNamespace(is_alive=lambda:True);service.owns_process=True
        self.service_patch.stop()
        with mock.patch.object(web,'get_paper_service',return_value=service), mock.patch.dict('os.environ',{'IB_PAPER_TRADING_ALLOWED':'true'}):
            for action in ('stop','pause'):
                service.request(action);revision=store.control()['revision']
                service.request(action)
                h=Handler('/api/paper-trading/run',{'account':'DU12345','expected_revision':revision,'preview_id':'a'*32},{'X-Paper-Token':api.CONTROL_TOKEN})
                api.dispatch(web,h,'POST');self.assertEqual(h.response[0],409)
                self.assertIsNone(store.control()['command'])

    def test_confirmation_revision_rejects_missing_or_invalid_values(self):
        with mock.patch.dict('os.environ',{'IB_PAPER_TRADING_ALLOWED':'true'}):
            for body in ({'account':'DU12345'}, *({'account':'DU12345','expected_revision':v} for v in (None,True,-1,'0',.5))):
                h=Handler('/api/paper-trading/run',body,{'X-Paper-Token':api.CONTROL_TOKEN})
                api.dispatch(web,h,'POST');self.assertEqual(h.response[0],400)
        self.service.request.assert_not_called()

    def test_another_tab_cannot_replay_an_old_confirmation_after_pause_or_settings(self):
        from paper_execution import PaperStore, PaperService
        store = PaperStore(web.DB_PATH)
        service = PaperService(store, lambda: None)
        service.thread = SimpleNamespace(is_alive=lambda: True); service.owns_process = True
        self.service_patch.stop()
        with mock.patch.object(web, 'get_paper_service', return_value=service), mock.patch.dict('os.environ', {'IB_PAPER_TRADING_ALLOWED':'true'}):
            revision = store.control()['revision']
            store.configure({'schedule_mode':'manual'})
            for command in ('run','arm'):
                body = {'account':'DU12345','expected_revision':revision}
                if command == 'run': body['preview_id'] = 'a'*32
                h = Handler('/api/paper-trading/'+command, body, {'X-Paper-Token':api.CONTROL_TOKEN})
                api.dispatch(web,h,'POST')
                self.assertEqual(h.response[0],409)
                self.assertIsNone(store.control()['command'])

    def test_manual_run_requires_exact_confirmation_and_queues_from_paused(self):
        with mock.patch.dict('os.environ', {'IB_PAPER_TRADING_ALLOWED': 'true'}):
            for body, expected in [({}, 400), ({'account': 'U12345','expected_revision':0,'preview_id':'a'*32}, 403), ({'account': 'DU12345','expected_revision':0,'preview_id':'a'*32}, 202)]:
                h = Handler('/api/paper-trading/run', body, {'X-Paper-Token': api.CONTROL_TOKEN})
                api.dispatch(web, h, 'POST')
                self.assertEqual(h.response[0], expected)
            self.service.request.assert_called_once_with('run', account='DU12345', expected_revision=0, preview_id='a'*32)

    def test_run_requires_exact_typed_preview_identifier(self):
        with mock.patch.dict('os.environ', {'IB_PAPER_TRADING_ALLOWED':'true'}):
            for identity in (None, '', True, 'old', 'a'*31, 'g'*32):
                body = dict(account='DU12345', expected_revision=0, preview_id=identity)
                h = Handler('/api/paper-trading/run', body, {'X-Paper-Token':api.CONTROL_TOKEN})
                api.dispatch(web, h, 'POST'); self.assertEqual(h.response[0], 400)
        self.service.request.assert_not_called()

    def test_restore_guard_blocks_manual_cycle_before_any_order_is_submitted(self):
        from paper_execution import PaperStore
        store = PaperStore(web.DB_PATH)
        store.change(lambda v: v.update(state='manual'))
        self.assertTrue(web.paper_restore_blocked())

    def test_verified_dur_account_is_configured_but_not_automatically_allowed(self):
        with mock.patch.dict('os.environ', {'IB_PAPER_ACCOUNT_ID': 'DUR12345'}):
            with closing(web.get_db_connection()) as c, c:
                web.upsert_ib_account(c, 'DUR12345')
                c.execute("UPDATE ib_accounts SET connection_profile='paper' WHERE account_id='DUR12345'")
            value = api.permission(web)
            self.assertTrue(value['configured'])
            self.assertFalse(value['allowed'])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.patches = [mock.patch.object(web, 'DB_PATH', Path(self.tmp.name) / 'test.db'),
                        mock.patch.dict('os.environ', {'IB_PAPER_ENABLED': 'true', 'IB_PAPER_ACCOUNT_ID': 'DU12345', 'IB_PAPER_TRADING_ALLOWED': 'false'})]
        for p in self.patches: p.start(); self.addCleanup(p.stop)
        web.init_db()
        with closing(web.get_db_connection()) as c, c:
            web.upsert_ib_account(c, 'DU12345')
            c.execute("UPDATE ib_accounts SET connection_profile='paper' WHERE account_id='DU12345'")
        self.service = SimpleNamespace(owns_process=True, thread=SimpleNamespace(is_alive=lambda: True), request=mock.Mock(),
            connection_status=lambda:dict(state='unknown', sync_id=None, age_seconds=None))
        self.service_patch = mock.patch.object(web, 'get_paper_service', return_value=self.service)
        self.service_patch.start(); self.addCleanup(self.service_patch.stop)

    def test_status_is_paused_and_only_local_browser_receives_token(self):
        h = Handler(); api.dispatch(web, h, 'GET')
        self.assertEqual(h.response[1]['control']['state'], 'paused')
        self.assertFalse(h.response[1]['permission']['allowed'])
        self.assertEqual(h.response[1]['control']['account'], 'DU12345')
        self.assertTrue(h.response[1]['csrf_token'])
        remote = Handler(remote='10.1.1.1'); api.dispatch(web, remote, 'GET')
        self.assertNotIn('csrf_token', remote.response[1])

    def test_mutation_requires_origin_token_and_paper_permission(self):
        for headers in ({}, {'X-Paper-Token': api.CONTROL_TOKEN, 'Origin': 'https://evil.example'}):
            h = Handler('/api/paper-trading/arm', {'account': 'DU12345','expected_revision':0}, headers)
            api.dispatch(web, h, 'POST'); self.assertEqual(h.response[0], 403)
        h = Handler('/api/paper-trading/arm', {'account': 'DU12345','expected_revision':0}, {'X-Paper-Token': api.CONTROL_TOKEN})
        api.dispatch(web, h, 'POST'); self.assertEqual(h.response[0], 403)
        self.service.request.assert_not_called()

    def test_settings_validate_and_pause_and_local_preview_can_queue(self):
        h = Handler('/api/paper-trading/settings', {'settings': {'minutes_after_open': 60}}, {'X-Paper-Token': api.CONTROL_TOKEN})
        api.dispatch(web, h, 'POST')
        self.assertEqual(h.response[0], 200)
        self.assertEqual(h.response[1]['control']['settings']['minutes_after_open'], 60)
        h = Handler('/api/paper-trading/preview', {}, {'X-Paper-Token': api.CONTROL_TOKEN})
        api.dispatch(web, h, 'POST'); self.assertEqual(h.response[0], 202)
        self.service.request.assert_called_once_with('preview', account=None)

    def test_extended_hours_can_only_be_saved_with_manual_paper_mode(self):
        from paper_execution import PaperStore
        def save(settings):
            h=Handler('/api/paper-trading/settings', {'settings':settings}, {'X-Paper-Token':api.CONTROL_TOKEN})
            api.dispatch(web,h,'POST')
            return h.response
        self.assertEqual(save({'trading_session':'extended'})[0],409)
        code,data=save({'schedule_mode':'manual','trading_session':'extended'})
        self.assertEqual(code,200)
        self.assertEqual(data['control']['state'],'paused')
        self.assertEqual(data['control']['settings']['trading_session'],'extended')
        revision=data['control']['revision']
        self.assertEqual(save({'schedule_mode':'daily'})[0],409)
        self.assertEqual(PaperStore(web.DB_PATH).control()['revision'],revision)
        self.assertEqual(save({'schedule_mode':'daily','trading_session':'regular'})[0],200)
        self.service.request.assert_not_called()

    def test_no_trading_mutation_is_exposed_through_mcp(self):
        import bakingmoney_mcp_server as mcp
        self.assertFalse(any(p.fullmatch('/api/paper-trading/run') for p in mcp.ROUTES['POST']))
        self.assertFalse(any(p.fullmatch('/api/paper-trading/recover') for p in mcp.ROUTES['POST']))
        self.assertTrue(any(p.fullmatch('/api/paper-trading') for p in mcp.ROUTES['GET']))

    def test_mcp_style_read_has_no_browser_control_token(self):
        h = Handler(headers={'Sec-Fetch-Site': ''})
        api.dispatch(web, h, 'GET')
        self.assertNotIn('csrf_token', h.response[1])

    def test_forwarded_requests_do_not_receive_a_control_token(self):
        h = Handler(headers={'X-Forwarded-For': '10.1.1.1'})
        api.dispatch(web, h, 'GET')
        self.assertNotIn('csrf_token', h.response[1])

    def test_real_http_routing_and_local_controls_do_not_call_a_broker(self):
        server = web.create_http_server(('127.0.0.1', 0))
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            conn = http.client.HTTPConnection(*server.server_address, timeout=3)
            host = f'127.0.0.1:{server.server_address[1]}'
            conn.request('GET', '/api/paper-trading', headers={'Host': host, 'Sec-Fetch-Site': 'same-origin'})
            response = conn.getresponse(); data = json.loads(response.read())
            self.assertEqual(response.status, 200)
            self.assertEqual(data['control']['state'], 'paused')
            body = json.dumps({'settings': {'schedule_mode': 'interval', 'interval_minutes': 45}})
            conn.request('POST', '/api/paper-trading/settings', body,
                         {'Host': host, 'Sec-Fetch-Site': 'same-origin', 'Origin': 'http://' + host,
                          'Content-Type': 'application/json', 'X-Paper-Token': data['csrf_token']})
            response = conn.getresponse(); value = json.loads(response.read())
            self.assertEqual(response.status, 200)
            self.assertEqual(value['control']['settings']['interval_minutes'], 45)
            conn.close()
            self.service.request.assert_not_called()
        finally:
            server.shutdown(); server.server_close(); thread.join(2)

    def test_restore_guard_rejects_an_armed_executor_before_reading_backup(self):
        from paper_execution import PaperStore
        store = PaperStore(web.DB_PATH)
        store.change(lambda v: v.update(state='running'))
        handler = Handler('/api/backup/import')
        web.BakingMoneyHandler.handle_backup_import(handler)
        self.assertEqual(handler.response[0], 409)


if __name__ == '__main__': unittest.main()

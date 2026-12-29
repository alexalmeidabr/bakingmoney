"""Disposable HTTP review journal and archive, synthetic host only."""
import json
import time
import unittest
import uuid
from unittest.mock import patch

import test_work_supervisor
from tools import subscription_controller as controller


class Host:
    def __init__(self):
        self.threads = {}
        self.sent = []
        self.status = 'completed'
        self.lose_reply = False

    def open_thread(self):
        return str(uuid.uuid4()), 'synthetic'

    def start(self, thread, prompt):
        assert thread not in self.threads
        self.sent.append(thread)
        package = json.loads(prompt)
        assert package['binding']['agent_id'] == thread
        files = {item['path']: json.dumps({'author': thread}) for item in package['outputs']}
        now = time.time()
        turn = dict(id=str(uuid.uuid4()), status=self.status, startedAt=now, completedAt=now,
                    items=[dict(type='userMessage', content=[dict(type='text', text=prompt)])])
        if self.status == 'completed':
            turn['items'].append(dict(type='agentMessage', text=json.dumps(files)))
        turn.update(rootTurnId=turn['id'], itemsView='full')
        self.threads[thread] = turn
        if self.lose_reply:
            raise TimeoutError('Lost delivery acknowledgement')
        return turn['id']

    def wait(self, thread, turn):
        return self.threads[thread]['status']

    def read(self, thread):
        return self.threads[thread]


class Integration(unittest.TestCase):
    transfer_fixture = test_work_supervisor.ControlHTTPTests.transfer_fixture

    def setUp(self):
        files, self.client, self.spec = self.transfer_fixture()
        self.root = files.root
        self.run_id = self.spec['run_id']
        self.stage = self.spec['stage']
        del self.spec['agent_id']
        self.host = Host()

    def launch(self):
        return controller.launch(self.client, self.host, self.root, self.spec)

    def state(self):
        return self.client.get(self.run_id)['stages'][self.stage]

    def recover(self):
        return controller.reconcile(self.client, self.host, self.root, self.run_id, self.stage)

    def test_roundtrip(self):
        result = self.launch()
        state = self.state()
        self.assertEqual(state['execution_attempts'], 1)
        self.assertIn('output_bundle', state)
        self.assertEqual(state['status'], 'running')  # no analytical approval
        run = self.client.get(self.run_id)
        markers = run['execution_measurements']['stage:'+self.stage+':'+state['lease_id']]
        self.assertEqual(set(markers), {'host_started', 'host_finished'})
        self.assertNotEqual(markers['host_started']['host_event_id'], markers['host_finished']['host_event_id'])
        self.assertEqual(markers['host_finished']['artifacts'], [result['terminal']])
        self.assertEqual(json.loads((self.root/'a.json').read_bytes())['author'], state['agent_id'])
        self.assertRaises(ValueError, self.launch)
        self.recover()
        self.assertEqual(len(self.host.sent), 1)
        self.assertEqual(self.client.get(self.run_id)['revision'], run['revision'])

    def test_lost_reply_reconciles_exact_prompt_without_reexecution(self):
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.launch)
        self.assertRaises(ValueError, self.launch)
        turn = self.host.threads[self.state()['agent_id']]
        item = turn['items'][0]['content'][0]
        original = item['text']
        item['text'] = original + 'other input'
        self.assertRaises(ValueError, self.recover)
        item['text'] = original
        self.recover()
        self.assertIn('output_bundle', self.state())
        self.assertEqual(len(self.host.sent), 1)

    def test_unresolved_then_interrupted(self):
        self.host.status = 'inProgress'
        self.assertRaises(ValueError, self.launch)
        turn = self.host.threads[self.state()['agent_id']]
        with patch.dict(turn, id='unrelated', status='completed'):
            self.assertRaises(ValueError, self.recover)
        turn['status'] = 'interrupted'
        result = self.recover()
        from tools.review_recovery import get_file
        proof = json.loads(get_file('/api/evaluations/NVDA/'+self.run_id,
                                    result['terminal'], self.client.request))
        self.assertEqual(proof['activation_id'], self.state()['reservation']['activation']['id'])
        self.assertEqual(proof['state'], 'stopped')
        self.assertEqual(proof['host_agent_id'], self.state()['agent_id'])
        self.assertNotIn('output_bundle', self.state())
        self.assertNotIn('terminal_observation', self.state())
        import web_server as web
        from types import SimpleNamespace
        from review_proposal import verify_terminal
        run = self.client.get(self.run_id)
        self.client.update(self.run_id, dict(action='block', stage=self.stage,
            expected_revision=run['revision'], event_id='block-interrupted',
            lease_id=self.state()['lease_id'], message='Synthetic interruption'))
        run = self.client.get(self.run_id)
        store = SimpleNamespace(archive=web.evaluation_archive())
        verify_terminal(store, run, self.stage, result['terminal'])
        run['stages'][self.stage]['reservation']['activation']['id'] = 'another-activation'
        self.assertRaises(ValueError, verify_terminal, store, run, self.stage, result['terminal'])
        self.assertEqual(len(self.host.sent), 1)


    def test_overlapping_authors_have_separate_threads_and_no_peer_output(self):
        from copy import deepcopy
        from shutil import copytree
        other = deepcopy(self.spec)
        other_root = self.root / 'peer'
        copytree(self.root, other_root)
        other.update(stage='omission_auditor', event_id='request-2', report='other.json',
                     kinds={'b.json':'output', 'b-handoff.json':'handoff'})
        other['dispatch'].update(role=other['stage'], outputs=[
            dict(path=name, format='json') for name in other['kinds']])
        peer = Host()

        def during_wait(thread, turn):
            run = self.client.get(self.run_id)
            other['expected_revision'] = run['revision']
            self.assertEqual(self.state()['status'], 'running')
            with patch.object(peer, 'open_thread', return_value=(thread, 'synthetic')):
                self.assertRaises(ValueError, controller.launch, self.client, peer, other_root, other)
            self.assertEqual(peer.sent, [])
            controller.launch(self.client, peer, other_root, other)
            text = peer.threads[peer.sent[0]]['items'][0]['content'][0]['text']
            self.assertNotIn(thread, text)
            self.assertNotIn('a.json', json.loads(text)['documents'])
            return 'completed'

        with patch.object(self.host, 'wait', during_wait):
            self.launch()
        self.assertNotEqual(peer.sent, self.host.sent)
        self.assertNotIn(peer.sent[0], (self.root/'a.json').read_text())
        for key in (self.stage, other['stage']):
            self.assertIn('output_bundle', self.client.get(self.run_id)['stages'][key])

    def test_lost_activation_response_never_sends(self):
        update = self.client.update

        def lost(run_id, event):
            response = update(run_id, event)
            if event['action'] == 'activate':
                raise TimeoutError
            return response

        with patch.object(self.client, 'update', lost):
            self.assertRaises(TimeoutError, self.launch)
        self.assertRaises(ValueError, self.launch)
        self.assertEqual(self.host.sent, [])
        self.assertEqual(self.state()['execution_attempts'], 1)

    def test_missing_times_and_malformed_output_keep_original(self):
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.launch)
        thread = self.state()['agent_id']
        turn = self.host.threads[thread]
        turn.update(startedAt=None, completedAt=None)
        turn['items'][-1]['text'] = '{"../unsafe":"rejected"}'
        self.assertRaises(ValueError, self.recover)
        run = self.client.get(self.run_id)
        self.assertFalse(run.get('execution_measurements'))
        self.assertNotIn('output_bundle', self.state())
        original, = self.root.glob('sub-*-response.json')
        self.assertEqual(json.loads(original.read_text())['messages'], ['{"../unsafe":"rejected"}'])
        self.assertFalse((self.root/'a.json').exists())

    def test_cli_plan_and_wrong_scope_do_not_open_a_host(self):
        with patch('tools.subscription_host.CodexHost') as host, patch('builtins.print'):
            args = ['plan', self.run_id, self.stage, '--api', self.client.url]
            controller.main(args)
            for change in (dict(save_required=True), dict(supervisor_version=None),
                           dict(abandonment={'reason':'retired'})):
                run = dict(self.client.get(self.run_id), **change)
                with patch.object(self.client, 'get', return_value=run):
                    self.assertRaises(ValueError, self.launch)
            host.assert_not_called()
        self.assertFalse(self.host.sent)


    def test_cli_completion_then_fresh_host_read_is_idempotent(self):
        from tools.subscription_host import CodexHost, DISABLED
        filename = self.root / 'prepare.json'
        filename.write_text(json.dumps(self.spec), encoding='utf-8')
        args = [self.run_id, self.stage, '--root', str(self.root), '--api', self.client.url, '--execute']
        calls = []
        thread = str(uuid.uuid4())

        def rpc(host, method, params, notify=False):
            calls.append(method)
            if method in ('initialize', 'initialized'):
                return {}
            if method == 'account/read':
                return {'account': {'type': 'chatgpt'}}
            if method == 'config/read':
                return dict(config=dict(features=dict.fromkeys(DISABLED, False),
                            mcp_servers={}, project_doc_max_bytes=0, web_search='live'))
            if method == 'model/list':
                return dict(data=[dict(isDefault=True, hidden=False, model='synthetic')])
            if method == 'thread/start':
                self.assertEqual(params['model'], 'synthetic')
                return dict(modelProvider='openai', model='synthetic', sandbox=dict(type='readOnly',
                            networkAccess=False), approvalPolicy='never',
                            thread=dict(id=thread, turns=[], ephemeral=False))
            if method == 'turn/start':
                self.assertEqual(self.state()['reservation']['phase'], 'activation_committed')
                uid = self.host.start(params['threadId'], params['input'][0]['text'])
                host.pending = [dict(method='turn/'+name, params=dict(threadId=thread,
                                turn=dict(id=uid, status=status)))
                                for name, status in [('started','inProgress'), ('completed','completed')]]
                return dict(turn=dict(id=uid))
            if method == 'thread/read':
                return dict(thread=dict(id=thread, turns=[self.host.read(params['threadId'])]))
            raise AssertionError(method)

        with patch.object(CodexHost, 'connect'), patch.object(CodexHost, 'send', rpc), patch('builtins.print'):
            controller.main(['launch', *args, '--file', str(filename)])
            activation = self.state()['reservation']['activation']['id']
            with patch('sys.stderr'), self.assertRaises(SystemExit) as ex:
                controller.main(['reconcile', *args, '--activation', 'wrong'])
            self.assertEqual(ex.exception.code, 2)
            controller.main(['reconcile', *args, '--activation', activation])
        self.assertEqual(calls.count('turn/start'), 1)
        self.assertEqual(calls.count('thread/read'), 2)
        self.assertEqual(calls.count('model/list'), 1)
        self.assertIn('output_bundle', self.state())

    def test_failed_turn_and_coarse_clock_preserve_terminal_without_fake_time(self):
        self.host.status = 'failed'
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.launch)
        run = self.client.get(self.run_id)
        turn = self.host.threads[self.state()['agent_id']]
        turn['startedAt'] = run['created_at'] - 0.1
        self.assertEqual(self.recover()['status'], 'failed')
        markers, = self.client.get(self.run_id)['execution_measurements'].values()
        self.assertEqual(set(markers), {'host_finished'})
        self.assertNotIn('output_bundle', self.state())

    def test_stale_base_before_activation_blocks_host(self):
        import web_server as web
        from contextlib import closing
        with closing(web.get_db_connection()) as db, db:
            db.execute("INSERT INTO analysis_versions(id,analysis_root_id,version_number,symbol,expected_price,"
                       "created_at) VALUES(2,1,2,'NVDA',100,'test')")
        self.assertRaises(ValueError, self.launch)
        self.assertFalse(self.host.sent)


class TransportTests(unittest.TestCase):
    def test_wrong_profile_and_unsafe_overrides_fail_closed(self):
        from tools.subscription_host import CodexHost, check_config, DISABLED
        for account in (None, {'type':'apiKey'}):
            with patch.object(CodexHost, 'connect'), patch.object(
                    CodexHost, 'send', side_effect=[{}, None, {'account':account}]):
                with self.assertRaises(RuntimeError), CodexHost():
                    self.fail('accepted non-subscription account')
        cfg = dict(mcp_servers={'local': {'enabled':False}}, features=dict.fromkeys(DISABLED, False),
                   project_doc_max_bytes=0, web_search='live')
        check_config(cfg)
        for override in (dict(mcp_servers={'local':{}}), dict(features=dict(cfg['features'], memories=True)),
                         dict(model_provider='custom'), dict(openai_base_url='https://example.invalid')):
            self.assertRaises(RuntimeError, check_config, dict(cfg, **override))

    def test_interruption_needs_bound_terminal_notification(self):
        from tools.subscription_host import CodexHost
        host = CodexHost()
        self.addCleanup(host.close)
        host.pending = []
        completed = dict(method='turn/completed', params=dict(
            threadId='t', turn=dict(id='u', status='interrupted')))
        started = dict(method='turn/started', params=dict(threadId='t', turn=dict(id='u', status='inProgress')))
        for end in (dict(completed, params=dict(completed['params'], threadId='foreign')), completed):
            with patch.object(host, 'recv', side_effect=[started, KeyboardInterrupt, end]), \
                    patch.object(host, 'send', return_value={}) as send:
                if end == completed:
                    self.assertEqual(host.wait('t','u'), 'interrupted')
                else:
                    self.assertRaises(RuntimeError, host.wait, 't','u')
                send.assert_called_once_with('turn/interrupt', dict(threadId='t', turnId='u'))

    def test_thread_read_requires_one_exact_turn(self):
        from tools.subscription_host import CodexHost
        host = CodexHost()
        self.addCleanup(host.close)
        for record in [dict(id='other', turns=[{}]), dict(id='t', turns=[]), dict(id='t', turns=[{},{}]),
                       dict(id='t', turns=[dict(id='a', rootTurnId='b', itemsView='full')]),
                       dict(id='t', turns=[dict(id='a', rootTurnId='a', itemsView='summary')])]:
            with patch.object(host, 'send', return_value={'thread':record}):
                self.assertRaises(RuntimeError, host.read, 't')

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

    def start(self, thread, prompt, *, on_sent=None):
        assert thread not in self.threads
        self.sent.append(thread)
        if on_sent:
            on_sent()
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

    def resume_empty(self, thread, model):
        assert thread not in self.threads and model == 'synthetic'

    def started(self, thread, turn):
        value = self.threads[thread]
        assert value['id'] == turn
        return dict(id=turn, status='inProgress', startedAt=value['startedAt'])

    def wait(self, thread, turn):
        return self.threads[thread]['status']

    def read(self, thread):
        turn = self.threads[thread]
        if turn['status'] != 'inProgress':
            turn['terminal_event'] = dict(thread_id=thread, turn_id=turn['id'], status=turn['status'],
                                          started_at=turn.get('startedAt'), completed_at=turn.get('completedAt'))
        return turn


class Integration(unittest.TestCase):
    transfer_fixture = test_work_supervisor.ControlHTTPTests.transfer_fixture

    def setUp(self):
        self.files, self.client, self.spec = self.transfer_fixture()
        self.root = self.files.root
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

    def test_observed_author_boundaries_do_not_complete_or_expose_work(self):
        update = self.client.update
        attempted = []

        def lost(run_id, event):
            response = update(run_id, event)
            if event.get('milestone') in ('dispatch_requested', 'local_validated'):
                attempted.append(event['milestone'])
                raise TimeoutError('Lost observation reply')
            return response

        with patch.object(self.client, 'update', lost):
            controller.launch(self.client, self.host, self.root, self.spec, measure=True)
        self.assertEqual(attempted, ['dispatch_requested', 'local_validated'])
        self.assertEqual(len(self.host.sent), 1)
        run = self.client.get(self.run_id)
        state = run['stages'][self.stage]
        self.assertEqual(state['status'], 'running')
        self.assertEqual(state['execution_attempts'], 1)
        self.assertTrue(state['output_bundle'])
        markers, = run['execution_measurements'].values()
        self.assertEqual(set(markers), {'dependencies_ready', 'dispatch_requested', 'host_started',
            'host_finished', 'output_written', 'local_validated', 'archive_verified'})
        for name, marker in markers.items():
            if name.startswith('host_'):
                self.assertTrue(marker['host_event_id'])
            else:
                self.assertEqual(marker['source'], 'coordinator_observation')
                self.assertEqual(marker['artifacts'], [])
                self.assertEqual(marker['occurred_at'], marker['observed_at'])
        summary = run['workflow']['execution_baseline']['primary_authors']
        self.assertEqual(summary['bound_host_spans'], 1)
        self.assertEqual(summary['recorded']['delivered'], 0)
        self.assertNotIn('execution_measurements', self.host.read(self.host.sent[0])['items'][0]['content'][0]['text'])
        self.recover()
        self.assertEqual(self.client.get(self.run_id)['revision'], run['revision'])

    def test_rejected_waiting_checkpoint_leaves_lease_eligible_for_activation(self):
        from review_reservations import activation_evidence
        from tools.review_control import transfer
        files, client, spec = self.files, self.client, dict(self.spec, agent_id='test')
        stage, run_id = spec['stage'], spec['run_id']
        prepared = transfer(files.root, spec, client, measure=True)
        binding = prepared['contract']['binding']
        prior = client.get(run_id)
        handoff = dict(version='review_handoff_v1', dispatch=prepared['dispatch'],
                       outputs=[files.file('a.json', {'result': 1}), files.file('h.json', {'id': 'test'})])
        checkpoint = dict(action='checkpoint_assignment', run_id=run_id, stage=stage, event_id='premature',
                          expected_revision=prior['revision'], report='audit.json', binding=binding, handoff=handoff)
        with self.assertRaisesRegex(ValueError, 'before activation'):
            transfer(files.root, checkpoint, client, measure=True)
        self.assertFalse((files.root / checkpoint['report']).exists())
        run = client.get(run_id)
        self.assertEqual(run['revision'], prior['revision'])
        self.assertFalse(activation_evidence(run, stage, run['stages'][stage]))
        activated = client.update(run_id, dict(action='activate', stage=stage, lease_id=binding['lease_id'],
                                  activation_id='abc', expected_revision=run['revision'], event_id='activate-test'))
        self.assertEqual(activated['stages'][stage]['execution_attempts'], 1)

    def test_lost_marker_replies_and_first_reads_still_checkpoint_once(self):
        update, read = self.client.update, self.client.get
        failed_reads, requests = [], []

        def lost_reply(run_id, event):
            response = update(run_id, event)
            if event.get('milestone') in ('output_written', 'local_validated'):
                requests.append(event['milestone'])
                raise TimeoutError('Lost reply after commit')
            return response

        def unavailable(run_id):
            if len(failed_reads) < len(requests):
                failed_reads.append(requests[-1])
                raise TimeoutError('First reconciliation read unavailable')
            return read(run_id)

        with patch.object(self.client, 'update', lost_reply), patch.object(self.client, 'get', unavailable):
            controller.launch(self.client, self.host, self.root, self.spec, measure=True)
        self.assertEqual(requests, ['output_written', 'local_validated'])
        self.assertEqual(failed_reads, requests)
        self.assertEqual(len(self.host.sent), 1)
        run = read(self.run_id)
        self.assertTrue(run['stages'][self.stage]['output_bundle'])
        self.assertEqual(sum(e['action'] == 'checkpoint_assignment' for e in run['events']), 1)

    def test_no_dispatch_measurement_for_activation_without_send(self):
        with patch.object(self.host, 'start', side_effect=TimeoutError):
            self.assertRaises(TimeoutError, controller.launch, self.client, self.host,
                              self.root, self.spec, measure=True)
        run = self.client.get(self.run_id)
        markers, = run['execution_measurements'].values()
        self.assertEqual(set(markers), {'dependencies_ready'})
        self.assertEqual(run['stages'][self.stage]['reservation']['phase'], 'activation_committed')
        self.assertFalse(self.host.sent)

    def test_controller_response_cannot_be_a_peer_dependency(self):
        from copy import deepcopy
        from shutil import copytree, copy2
        from work_supervisor import check_peer_dependencies
        import web_server as web

        peer = Host()
        folder = self.root / 'peer'
        copytree(self.root, folder)
        pin = self.launch()['response']
        copy2(self.root / pin['path'], folder / pin['path'])
        raw = json.loads((folder / pin['path']).read_bytes())
        renamed = controller.write_bytes_once(folder, 'context.json', json.dumps(raw).encode())
        run = self.client.get(self.run_id)
        spec = dict(deepcopy(self.spec), stage='omission_auditor', event_id='request-2',
                    expected_revision=run['revision'], report='other.json',
                    kinds={'b.json':'output', 'b-handoff.json':'handoff'})
        spec['dispatch'].update(role=spec['stage'], outputs=[
            dict(path=name, format='json') for name in spec['kinds']])
        answer = raw['messages'][-1]
        extracted = controller.write_bytes_once(folder, 'answer.json', answer.encode())
        reformatted = controller.write_bytes_once(folder, 'context.txt',
            json.dumps(json.loads(answer), indent=2).encode())
        wrapped = controller.write_bytes_once(folder, 'attached.json',
            json.dumps({'inputs': [json.loads(answer)]}).encode())
        for receipt in [pin, renamed, extracted, reformatted, wrapped]:
            with self.subTest(path=receipt['path']), self.assertRaisesRegex(ValueError, 'peer'):
                controller.launch(self.client, peer, folder, dict(spec, additional=[receipt]))
        self.assertFalse(peer.sent)
        # Shared server check must also exclude the original after retirement.
        archive = web.evaluation_archive()
        run.setdefault('stage_history', []).append(dict(stage=self.stage, state=run['stages'][self.stage]))
        run['stages'][self.stage] = dict(status='pending')
        # The local preflight rejected these before upload. Simulate a later
        # producer adding them to the shared archive for the server-side check.
        for receipt in [extracted, wrapped]:
            controller.archive(folder, self.client, run, receipt)
        for receipt in [pin, extracted, wrapped]:
            with self.subTest(retired=receipt['path']), self.assertRaisesRegex(ValueError, 'peer'):
                check_peer_dependencies(archive, run, spec['stage'], [receipt],
                                        archive.get(run['symbol'], self.run_id)['files'], agent='other')

    def test_unsealed_peer_messages_remain_private_but_shared_research_is_allowed(self):
        from work_supervisor import check_peer_files
        from hashlib import sha256
        activation = 'sub-' + 'a' * 64
        peer = dict(reservation=dict(activation=dict(id=activation)),
                    output_contract=dict(outputs=[dict(path='a.json')]), status='running')
        raw = {}
        def put(name, data):
            raw[name] = data
            return dict(path=name, bytes=len(data), sha256=sha256(data).hexdigest())
        first = '{"author":"independent", "research":{"date":"2026-12-29"}}'
        message = json.dumps({'a.json': first})
        envelope = dict(messages=['partial answer', message, 'truncated {'])
        name = activation + '-response.json'
        files = {name: put(name, json.dumps(envelope).encode())}
        def check(data):
            check_peer_files(lambda p: raw[p['path']], [put('input.txt', data)], files, [(peer, False)])
        for data in [b'partial answer', b'truncated {', first.encode(),
                     json.dumps(dict(answer=message)).encode(), json.dumps(json.loads(first), indent=2).encode()]:
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, 'peer'):
                check(data)
        check(b'{"date":"2026-12-29"}')

    def test_inferred_interrupt_cannot_seal_a_stop_or_poison_later_delivery(self):
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.launch)
        original = self.host.read(self.host.sent[0])
        reader = Host()
        reader.threads.update(self.host.threads)
        with patch.object(reader, 'read', return_value=dict(original, status='interrupted',
                completedAt=None, items=original['items'][:1], terminal_event=None)):
            with self.assertRaises(ValueError):
                controller.reconcile(self.client, reader, self.root, self.run_id, self.stage)
        self.assertFalse(list(self.root.glob('sub-*-host_finished.json')))
        self.assertFalse(list(self.root.glob('sub-*-response.json')))
        self.assertNotIn('output_bundle', self.state())
        self.recover()
        self.assertIn('output_bundle', self.state())
        self.assertEqual(len(self.host.sent), 1)

    def test_missing_host_response_blocks_manual_checkpoint(self):
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.launch)
        with self.assertRaises(ValueError):
            self.manual_checkpoint()
        self.assertNotIn('output_bundle', self.state())

    def test_checkpoint_compares_against_archived_answer_even_without_controller(self):
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.launch)
        # Simulate the controller disconnecting after archiving the response and receipt.
        with patch.object(controller, 'transfer', side_effect=TimeoutError):
            self.assertRaises(TimeoutError, self.recover)
        with self.assertRaises(ValueError):
            self.manual_checkpoint()
        self.assertNotIn('output_bundle', self.state())

    def manual_checkpoint(self):
        run, state = self.client.get(self.run_id), self.state()
        files = [controller.write_bytes_once(self.root, name, b'{"answer":"different"}')
                 for name in self.spec['kinds']]
        handoff = dict(version='review_handoff_v1', dispatch=state['package']['dispatch'], outputs=files)
        return controller.transfer(self.root, dict(action='checkpoint_assignment', run_id=self.run_id,
            stage=self.stage, event_id='manual', expected_revision=run['revision'],
            binding=state['output_contract']['binding'], handoff=handoff,
            report=state['reservation']['activation']['id']+'-handoff.json'), self.client)

    def test_restored_conflicting_bundle_blocks_completion_and_consumption(self):
        import sqlite3
        import web_server as web
        from work_supervisor import check_completed_transfers
        from types import SimpleNamespace
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.launch)
        # Seed the old, pre-enforcement state using an ordinary legacy activation.
        def activation(value):
            db = sqlite3.connect(web.operational_db_path())
            try:
                with db:
                    run = json.loads(db.execute('SELECT data FROM work_review_runs WHERE id=?',
                                               (self.run_id,)).fetchone()[0])
                    run['stages'][self.stage]['reservation']['activation']['id'] = value
                    db.execute('UPDATE work_review_runs SET data=? WHERE id=?', (json.dumps(run), self.run_id))
            finally:
                db.close()
        original = self.state()['reservation']['activation']['id']
        activation('legacy-activation')
        self.manual_checkpoint()
        activation(original)
        before = self.state()['output_bundle']
        with self.assertRaisesRegex(ValueError, 'bundle'):
            self.recover()
        run = self.client.get(self.run_id)
        event = dict(action='complete', stage=self.stage, expected_revision=run['revision'],
                     event_id='manual-complete', lease_id=self.state()['lease_id'],
                     artifacts=before['files'], message='Synthetic completion attempt')
        with self.subTest(gate='completion'), self.assertRaises(ValueError):
            self.client.update(self.run_id, event)
        run['stages'][self.stage]['status'] = 'completed'
        with self.subTest(gate='consumption'), self.assertRaises(ValueError):
            check_completed_transfers(SimpleNamespace(archive=web.evaluation_archive()), run)
        self.assertEqual(self.state()['output_bundle'], before)
        self.assertEqual(len(self.host.sent), 1)

    def test_invalid_text_fails_before_reserving(self):
        pin = controller.write_bytes_once(self.root, 'extra.txt', b'\xff\xfeD\x00')
        self.spec['additional'] = [pin]
        self.assertRaises(ValueError, self.launch)
        self.assertEqual(self.state()['status'], 'pending')
        self.assertFalse(self.host.sent)

    def test_conflict_before_activation_can_continue_only_original_waiting_lease(self):
        update = self.client.update

        def race(run_id, event):
            if event['action'] == 'activate':
                update(run_id, dict(action='measurement', source='coordinator_observation',
                       event_id='other-event', milestone='dependencies_ready',
                       node_id='stage:'+self.stage+':'+event['lease_id'],
                       expected_revision=event['expected_revision']))
            return update(run_id, event)

        with patch.object(self.client, 'update', race):
            self.assertRaises(ValueError, self.launch)
        waiting = self.state()
        self.assertEqual(waiting['status'], 'reserved')
        self.assertEqual(waiting['execution_attempts'], 0)
        self.assertFalse(self.host.sent)
        args = [self.client, self.host, self.root, self.run_id, self.stage]
        lease = waiting['lease_id']
        self.assertRaises(ValueError, controller.continue_waiting, *args, 'wrong')
        with patch.object(self.host, 'resume_empty', side_effect=ValueError('not idle')):
            self.assertRaises(ValueError, controller.continue_waiting, *args, lease)
        self.assertFalse(self.host.sent)
        from contextlib import nullcontext
        with patch('tools.subscription_host.CodexHost', return_value=nullcontext(self.host)), patch('builtins.print'):
            controller.main(['continue-waiting', self.run_id, self.stage, '--root', str(self.root),
                             '--api', self.client.url, '--lease', lease, '--execute'])
        self.assertEqual(self.host.sent, [waiting['agent_id']])
        self.assertRaises(ValueError, controller.continue_waiting, *args, lease)
        self.assertEqual(self.state()['execution_attempts'], 1)

    def late_result(self, action, kind):
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.launch)
        self.client.update(self.run_id, dict(action=action, stage=self.stage, lease_id=self.state()['lease_id'],
            message='Synthetic hold', failure_kind=kind, event_id='hold',
            expected_revision=self.client.get(self.run_id)['revision']))

    def test_late_result_checkpoints_without_releasing_block(self):
        self.late_result('block', 'infrastructure_interruption')
        self.recover()
        self.assertIn('output_bundle', self.state())
        self.assertEqual(self.state()['status'], 'blocked')
        self.assertEqual(self.state()['failure']['kind'], 'infrastructure_interruption')
        self.assertEqual(len(self.host.sent), 1)

    def test_late_result_preserves_recoverable_failure(self):
        self.late_result('fail', 'missing_artifacts')
        self.recover()
        self.assertIn('output_bundle', self.state())
        self.assertEqual(self.state()['status'], 'failed')

    def test_analytical_block_is_not_recoverable(self):
        self.late_result('block', 'analytical_validation')
        self.assertRaises(ValueError, self.recover)
        self.assertNotIn('output_bundle', self.state())

    def test_start_journaled_while_active_then_reconciled_once(self):
        self.host.status = 'inProgress'
        with patch.object(self.host, 'wait', side_effect=TimeoutError):
            self.assertRaises(TimeoutError, self.launch)
        run = self.client.get(self.run_id)
        markers, = run['execution_measurements'].values()
        self.assertEqual(set(markers), {'host_started'})
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'await_originals')
        turn = self.host.read(self.host.sent[0])
        self.assertEqual(markers['host_started']['occurred_at'], turn['startedAt'])
        turn['status'] = 'interrupted'
        self.recover()
        after, = self.client.get(self.run_id)['execution_measurements'].values()
        self.assertEqual(after['host_started'], markers['host_started'])
        self.assertEqual(set(after), {'host_started', 'host_finished'})

    def test_lost_start_measurement_reply_does_not_interrupt_author(self):
        update = self.client.update
        starts = []

        def lost(run_id, event):
            response = update(run_id, event)
            if event.get('milestone') == 'host_started':
                starts.append(event['event_id'])
                raise TimeoutError('Lost measurement reply')
            return response

        with patch.object(self.client, 'update', lost):
            self.launch()
        self.assertIn('output_bundle', self.state())
        self.assertEqual(len(starts), 1)
        self.assertEqual(len(self.host.sent), 1)

    def test_lost_start_reply_in_progress_only_records_start(self):
        self.host.status = 'inProgress'
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.launch)
        self.assertRaises(ValueError, self.recover)
        markers, = self.client.get(self.run_id)['execution_measurements'].values()
        self.assertEqual(set(markers), {'host_started'})
        self.assertNotIn('output_bundle', self.state())
        self.assertEqual(len(self.host.sent), 1)

    def returned(self, text):
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.launch)
        self.host.threads[self.state()['agent_id']]['items'][-1]['text'] = text

    def event(self, action, **fields):
        run = self.client.get(self.run_id)
        return self.client.update(self.run_id, dict(action=action, event_id=str(uuid.uuid4()),
                                  expected_revision=run['revision'], **fields))

    def observe_stop(self):
        import web_server as web
        from review_runs import ReviewRunStore
        store = ReviewRunStore(web.operational_db_path(), archive=web.evaluation_archive())
        run = self.client.get(self.run_id)
        markers, = run['execution_measurements'].values()
        store.operator_decision(self.run_id, dict(action='observe_terminal', event_id='stop',
            expected_revision=run['revision'], stage=self.stage, operator='test',
            reason='Confirmed original host stop', proof=markers['host_finished']['artifacts'][0]))

    def assert_retirement_held(self):
        for action in ('retry', 'invalidate'):
            with self.subTest(action=action), self.assertRaises(controller.HTTPStatusError):
                self.event(action, stage=self.stage, reason='Operational reset', worker_stopped=True)

    def test_return_requires_explicit_resolution(self):
        from review_continuation import VERSION, policy_document
        self.returned('HOLD: contradictory tax note')
        self.assertRaisesRegex(controller.Hold, 'tax note', self.recover)
        self.observe_stop()
        self.assert_retirement_held()
        run = self.client.get(self.run_id)
        blocker, = run['unresolved_blockers']
        self.assertEqual('analytical_validation', blocker['category'])
        self.assertRaises(controller.HTTPStatusError, self.event, 'resolve_blocker',
                          blocker_id=blocker['id'], reason='No evidence', evidence=[])
        doc = controller.archive(self.root, self.client, run,
            controller.write_bytes_once(self.root, 'continuation.md', policy_document()))
        self.event('adopt_recovery_policy', document=doc, policy_version=VERSION, reason='Test explicit policy')
        self.assert_retirement_held()
        self.assertRaises(controller.HTTPStatusError, self.event, 'resolve_blocker',
                          blocker_id=blocker['id'], reason='No evidence', evidence=[])
        proof = controller.archive(self.root, self.client, run, controller.write_once(
            self.root, 'resolution.json', dict(detail='Independent reconciled tax schedule')))
        self.event('resolve_blocker', blocker_id=blocker['id'], evidence=[proof], reason='Verified tax bridge')
        self.assertRaisesRegex(controller.Hold, 'tax note', self.recover)
        run = self.event('retry', stage=self.stage, worker_stopped=True, reason='Resolved and authorized')
        self.assertEqual('pending', run['stages'][self.stage]['status'])
        self.assertEqual(1, run['supervision']['author_executions'])
        self.assertEqual('resolved', run['blockers'][blocker['id']]['status'])
        self.assertEqual(1, len(self.host.sent))

    def test_return_after_infrastructure_block(self):
        self.late_result('block', 'infrastructure_interruption')
        original = self.state()['failure']
        self.host.threads[self.state()['agent_id']]['items'][-1]['text'] = 'HOLD: sources disagree'
        self.assertRaisesRegex(controller.Hold, 'sources disagree', self.recover)
        run = self.client.get(self.run_id)
        self.assertEqual(original, self.state()['failure'])
        self.assertEqual({'analytical_validation', 'infrastructure_interruption'},
                         {b['category'] for b in run['unresolved_blockers']})
        self.assertEqual('resolve_finding', run['supervision']['assignments'][0]['next'])
        self.assertRaisesRegex(controller.Hold, 'sources disagree', self.recover)
        self.assertEqual(run['revision'], self.client.get(self.run_id)['revision'])
        self.observe_stop()
        self.assert_retirement_held()

    def test_return_lost_block_after_failure(self):
        self.late_result('fail', 'infrastructure_interruption')
        self.host.threads[self.state()['agent_id']]['items'][-1]['text'] = 'HOLD: disputed revenue'
        update = self.client.update
        def drop(run_id, event):
            if event['action'] == 'block':
                raise TimeoutError
            return update(run_id, event)
        with patch.object(self.client, 'update', drop):
            self.assertRaises(TimeoutError, self.recover)
        self.observe_stop()
        self.assert_retirement_held()
        self.assertRaisesRegex(controller.Hold, 'disputed revenue', self.recover)
        self.assertEqual('failed', self.state()['status'])
        self.assert_retirement_held()

    def test_return_invalid_json_direct_checkpoint(self):
        self.late_result('block', 'infrastructure_interruption')
        state = self.state()
        outputs = {name: '{' for name in self.spec['kinds']}
        self.host.threads[state['agent_id']]['items'][-1]['text'] = json.dumps(outputs)
        self.assertRaisesRegex(controller.Hold, 'Malformed', self.recover)
        run = self.client.get(self.run_id)
        pins = []
        for name, text in outputs.items():
            raw = text.encode()
            pin = controller.write_bytes_once(self.root, name, raw)
            controller.put_file(controller.prefix(run), pin, raw, self.client.request, role='audit',
                                output_binding=state['output_contract']['binding'])
            pins.append(pin)
        with self.assertRaises(controller.HTTPStatusError):
            self.event('checkpoint_assignment', stage=self.stage, lease_id=state['lease_id'], files=pins)
        self.assertNotIn('output_bundle', self.state())

        # Model a checkpoint sealed by the older filename-only server. Restore
        # validation before testing recovery and downstream consumption.
        with patch('subscription_evidence.output_texts', return_value=outputs):
            saved = self.event('checkpoint_assignment', stage=self.stage, lease_id=state['lease_id'], files=pins)
        bundle = saved['stages'][self.stage]['output_bundle']
        with self.assertRaises(controller.HTTPStatusError):
            self.event('recover_output', stage=self.stage, lease_id=state['lease_id'],
                       reason='Original host stopped', worker_stopped=True, manifest=bundle['manifest'])
        from types import SimpleNamespace
        import web_server as web
        from work_supervisor import check_completed_transfers
        saved['stages'][self.stage]['status'] = 'completed'
        with self.assertRaisesRegex(ValueError, 'bundle'):
            check_completed_transfers(SimpleNamespace(archive=web.evaluation_archive()), saved)
        self.assertEqual('blocked', self.state()['status'])

    def test_return_preserves_contracted_text(self):
        self.spec['kinds']['note.txt'] = self.spec['kinds'].pop('h.json')
        for item in self.spec['dispatch']['outputs']:
            if item['path'] == 'h.json':
                item.update(path='note.txt', format='text')
        self.returned(json.dumps({'a.json': '{"n": 1.25}', 'note.txt': '{quoted note'}))
        self.recover()
        self.assertEqual(b'{quoted note', (self.root/'note.txt').read_bytes())
        self.assertIn('output_bundle', self.state())

    def check_invalid_json(self, invalid):
        outputs = {name: '{}' for name in self.spec['kinds']}
        outputs[list(outputs)[-1]] = invalid
        self.returned(json.dumps(outputs))
        self.assertRaisesRegex(controller.Hold, 'Malformed', self.recover)
        self.assertEqual('malformed_output', self.state()['failure']['kind'])
        self.assertFalse(any((self.root/name).exists() for name in outputs))

    def test_return_overflow(self):
        self.check_invalid_json('{"value":1e999}')

    def test_return_surrogate(self):
        self.check_invalid_json(r'{"value":"\ud800"}')

    def test_explicit_hold(self):
        # Original illustrative FY2022 validation answer.
        answer = """HOLD — The [specified illustrative financial statements](https://www.grantthornton.global/globalassets/1.-member-firms/global/insights/insight-content-blocks-and-media/ifrs/example-financial-statements-2023/IFRS-Example-Consolidated-Financial-Statements-2023.pdf) contain an unresolved FY2022 profit-before-tax discrepancy.

The consolidated income statement, cash flow statement and segment reconciliation report 16,524 thousand CU. Note 29 reports 17,466 thousand CU. The difference of 942 thousand CU cannot be reconciled through Note 20’s discontinued operations.

The synthetic scope requires a HOLD on real conflicts. I cannot certify the four requested artifacts as complete without resolving this discrepancy."""
        self.returned(answer)
        self.assertRaisesRegex(controller.Hold, '942 thousand CU', self.recover)
        run = self.client.get(self.run_id)
        state = self.state()
        self.assertEqual('blocked', state['status'])
        self.assertEqual('analytical_validation', state['failure']['kind'])
        self.assertIn('Note 29', state['failure']['reason'])
        with patch('builtins.print') as output, patch('tools.subscription_host.CodexHost') as host:
            controller.main(['plan', self.run_id, self.stage, '--api', self.client.url])
            self.assertEqual(state['failure'], json.loads(output.call_args.args[0])['failure'])
            host.assert_not_called()
        self.assertEqual(0, run['active_work_count'])
        self.assertEqual('blocked', run['presentation_status'])
        self.assertEqual('resolve_finding', run['supervision']['assignments'][0]['next'])
        for key in ('output_bundle', 'checkpoint', 'terminal_observation'):
            self.assertNotIn(key, state)
        self.assertEqual(1, state['execution_attempts'])
        from tools.review_recovery import get_file
        markers, = run['execution_measurements'].values()
        receipt, = markers['host_finished']['artifacts']
        def read(pin):
            return json.loads(get_file(controller.prefix(run), pin, self.client.request))
        self.assertEqual([answer], read(read(receipt)['response'])['messages'])
        self.assertRaisesRegex(controller.Hold, '942 thousand CU', self.recover)
        self.assertEqual(run['revision'], self.client.get(self.run_id)['revision'])
        self.assertEqual(1, len(self.host.sent))

    def test_finished_before_block(self):
        self.returned('HOLD: unresolved discrepancy')
        update = self.client.update
        def disconnect(run_id, event):
            if event['action'] == 'block':
                raise TimeoutError
            return update(run_id, event)
        with patch.object(self.client, 'update', disconnect):
            self.assertRaises(TimeoutError, self.recover)
        run = self.client.get(self.run_id)
        self.assertEqual('awaiting_reconciliation', run['presentation_status'])
        self.assertEqual(0, run['active_work_count'])
        self.assertEqual('reconcile_delivery', run['supervision']['assignments'][0]['next'])
        from review_presentation import node_presentation
        node_id, markers = next(iter(run['execution_measurements'].items()))
        node = dict(self.state(), id=node_id)
        for override in (dict(host_event_id='foreign'), dict(source='coordinator'), dict(artifacts=[])):
            with patch.dict(markers['host_finished'], override):
                self.assertEqual('running', node_presentation(node, run, run['updated_at']))
        self.assertRaisesRegex(controller.Hold, 'discrepancy', self.recover)
        self.assertEqual('blocked', self.state()['status'])
        self.assertEqual(1, len(self.host.sent))

    def test_malformed(self):
        self.returned('HOLDER: partial response')
        self.assertRaisesRegex(controller.Hold, 'Malformed', self.recover)
        self.assertEqual('malformed_output', self.state()['failure']['kind'])
        self.assertEqual('blocked', self.state()['status'])
        self.assertNotIn('output_bundle', self.state())

    def test_bad_nested_json_never_writes_partial_files(self):
        self.returned('{}')
        state = self.state()
        turn = self.host.threads[state['agent_id']]
        turn['items'][-1]['text'] = json.dumps({o['path']: '{' for o in state['output_contract']['outputs']})
        self.assertRaisesRegex(controller.Hold, 'Malformed', self.recover)
        self.assertEqual('inspect_malformed_output', self.client.get(self.run_id)['supervision']['assignments'][0]['next'])
        for output in state['output_contract']['outputs']:
            self.assertFalse((self.root/output['path']).exists())

    def test_hold_detection_is_final_and_explicit(self):
        from functools import partial
        from subscription_evidence import AnalyticalHold, MalformedOutput, output_texts as validate
        outputs = [dict(path='note')]
        output_texts = partial(validate, formats=[dict(path='note', format='text')])
        files = {'note': 'HOLD is discussed in the note.'}
        self.assertEqual(files, output_texts(['HOLD', json.dumps(files)], outputs))
        for text in ['HOLD', '  HOLD\nissue', 'HOLD: objection', 'HOLD - issue', 'HOLD\u2014issue']:
            with self.subTest(text=text), self.assertRaises(AnalyticalHold):
                output_texts([text], outputs)
        for text in ['holdings', 'HOLDER', 'no HOLD', '{"note":"one","note":"two"}', '"HOLD"', '']:
            with self.subTest(text=text), self.assertRaises(MalformedOutput):
                output_texts([text], outputs)
        with self.assertRaises(AnalyticalHold) as issue:
            output_texts(['HOLD: \x1b[31m'+'x'*5000], outputs)
        self.assertNotIn('\x1b', str(issue.exception))
        self.assertLessEqual(len(str(issue.exception)), 2000)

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

    def test_exact_bundle_can_complete_after_validation(self):
        self.launch()
        state = self.state()
        run = self.client.get(self.run_id)
        self.client.update(self.run_id, dict(action='complete', stage=self.stage,
            expected_revision=run['revision'], event_id='validated', lease_id=state['lease_id'],
            artifacts=state['output_bundle']['files'], message='Synthetic validation control'))
        self.assertEqual(self.state()['status'], 'completed')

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
        self.assertEqual('blocked', self.state()['status'])
        self.assertEqual('infrastructure_interruption', self.state()['failure']['kind'])
        store = SimpleNamespace(archive=web.evaluation_archive())
        verify_terminal(store, run, self.stage, result['terminal'])
        from review_continuation import host_stop
        host_stop(proof, proof['binding'], run)
        legacy = dict(proof)
        del legacy['terminal_event']
        pin = controller.archive(self.root, self.client, run,
                                 controller.write_once(self.root, 'unconfirmed.json', legacy))
        self.assertRaises(ValueError, verify_terminal, store, run, self.stage, pin)
        self.assertRaises(ValueError, host_stop, legacy, proof['binding'], run)
        foreign = dict(proof, terminal_event=dict(proof['terminal_event'], turn_id='foreign'))
        self.assertRaises(ValueError, host_stop, foreign, proof['binding'], run)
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
        self.assertEqual(0, run['active_work_count'])
        self.assertEqual('malformed_output', self.state()['failure']['kind'])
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
                                turn=dict(id=uid, status=status, startedAt=self.host.read(thread)['startedAt'],
                                          completedAt=self.host.read(thread)['completedAt'])))
                                for name, status in [('started','inProgress'), ('completed','completed')]]
                return dict(turn=dict(id=uid))
            if method == 'thread/read':
                turn = self.host.read(params['threadId'])
                path = self.root / 'sessions' / ('rollout-test-' + thread + '.jsonl')
                path.parent.mkdir(exist_ok=True)
                records = [dict(type='session_meta', payload=dict(id=thread)),
                           dict(type='event_msg', payload=dict(type='task_started', turn_id=turn['id'],
                                                               started_at=turn['startedAt'])),
                           dict(type='event_msg', payload=dict(type='task_complete', turn_id=turn['id'],
                                                               completed_at=turn['completedAt']))]
                path.write_bytes(b''.join(json.dumps(r).encode() + b'\n' for r in records))
                return dict(thread=dict(id=thread, path=str(path), turns=[turn]))
            raise AssertionError(method)

        with patch.object(CodexHost, 'connect'), patch.object(CodexHost, 'send', rpc), \
                patch('tools.subscription_host.profile_home', return_value=self.root), patch('builtins.print'):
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
        self.assertEqual('infrastructure_interruption', self.state()['failure']['kind'])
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
    def test_sent_observation_follows_flush_and_precedes_reply(self):
        from tools.subscription_host import CodexHost
        from unittest.mock import Mock
        host = CodexHost()
        self.addCleanup(host.close)
        host.seq = 0
        events = []
        pipe = Mock()
        pipe.write.side_effect = lambda raw: events.append(json.loads(raw)['method'])
        pipe.flush.side_effect = lambda: events.append('flush')

        def lost(deadline):
            events.append('read')
            raise TimeoutError

        with patch.object(host, 'child', create=True) as child, patch.object(host, 'recv', lost):
            child.stdin = pipe
            with self.assertRaises(TimeoutError):
                host.start('worker', 'prompt', on_sent=lambda: events.append('sent'))
            self.assertEqual(events, ['turn/start', 'flush', 'sent', 'read'])
            pipe.flush.side_effect = OSError
            with self.assertRaises(OSError):
                host.start('other', 'prompt', on_sent=lambda: events.append('sent'))
            self.assertEqual(events.count('sent'), 1)

    def test_standard_service_tier_on_new_and_waiting_threads(self):
        from tools.subscription_host import CodexHost
        host = CodexHost()
        self.addCleanup(host.close)
        idle = dict(id='original', turns=[], ephemeral=False, status=dict(type='idle'))
        saved = dict(id='original', turns=[], status=dict(type='notLoaded'))
        ready = dict(sandbox=dict(type='readOnly', networkAccess=False), approvalPolicy='never',
                     modelProvider='openai', model='synthetic', thread=idle)
        with patch.object(host, 'default_model', return_value='synthetic'), \
                patch('tools.subscription_host.profile_home'):
            for tier in (None, 'default'):
                with self.subTest(tier=tier):
                    response = dict(ready, serviceTier=tier)
                    with patch.object(host, 'send', return_value=response):
                        self.assertEqual(host.open_thread(), ('original', 'synthetic'))
                    with patch.object(host, 'send', side_effect=[dict(thread=saved), response]):
                        host.resume_empty('original', 'synthetic')

    def test_nonstandard_tiers_and_unsafe_threads_remain_held(self):
        from tools.subscription_host import CodexHost
        host = CodexHost()
        self.addCleanup(host.close)
        idle = dict(id='original', turns=[], ephemeral=False, status=dict(type='idle'))
        saved = dict(id='original', turns=[], status=dict(type='notLoaded'))
        ready = dict(sandbox=dict(type='readOnly', networkAccess=False), approvalPolicy='never',
                     modelProvider='openai', model='synthetic', thread=idle, serviceTier='default')
        cases = [dict(serviceTier=t) for t in ('priority','fast','flex','',False,0)]
        cases += [dict(sandbox=dict(type='readOnly',networkAccess=True)),
                  dict(sandbox=dict(type='workspaceWrite',networkAccess=False)),
                  dict(modelProvider='custom'), dict(model='other'), dict(approvalPolicy='on-request')]
        cases += [dict(thread=dict(idle, **change)) for change in (
                  dict(ephemeral=True), dict(turns=[{}]), dict(parentThreadId='peer'),
                  dict(forkedFromId='peer'), dict(attachedToThreadId='peer'))]
        with patch.object(host, 'default_model', return_value='synthetic'), \
                patch('tools.subscription_host.profile_home'):
            for change in cases:
                with self.subTest(change=change):
                    response = dict(ready, **change)
                    with patch.object(host, 'send', return_value=response):
                        self.assertRaises(RuntimeError, host.open_thread)
                    with patch.object(host, 'send', side_effect=[dict(thread=saved), response]):
                        self.assertRaises(RuntimeError, host.resume_empty, 'original', 'synthetic')

    def test_other_process_interruption_is_not_a_terminal_event(self):
        from tools.subscription_host import CodexHost
        host = CodexHost()
        self.addCleanup(host.close)
        turn = dict(id='u', rootTurnId='u', itemsView='full', status='interrupted',
                    startedAt=12, completedAt=None, items=[])
        with patch.object(host, 'send', return_value=dict(thread=dict(id='t', turns=[turn]))):
            with self.assertRaises(RuntimeError):
                host.read('t')

    def test_restart_requires_one_matching_lifecycle_even_with_a_finish_time(self):
        from tools.subscription_host import CodexHost
        host = CodexHost()
        self.addCleanup(host.close)
        path = host.root / 'sessions' / 'rollout-test-t.jsonl'
        path.parent.mkdir()
        turn = dict(id='u', rootTurnId='u', itemsView='full', status='interrupted',
                    startedAt=12, completedAt=13, items=[])
        saved = dict(id='t', turns=[turn], path=str(path))
        meta = dict(type='session_meta', payload=dict(id='t'))
        started = dict(type='event_msg', payload=dict(type='task_started', turn_id='u', started_at=12))
        end = dict(type='event_msg', payload=dict(type='turn_aborted', turn_id='u', started_at=12,
                                                  completed_at=13, reason='interrupted'))
        def read(*records):
            path.write_bytes(b''.join(json.dumps(r).encode() + b'\n' for r in records))
            return host.read('t')
        with patch.object(host, 'send', return_value=dict(thread=saved)), \
                patch('tools.subscription_host.profile_home', return_value=host.root):
            for change in (dict(turn_id='other'), dict(completed_at=14), dict(reason='unknown'),
                           dict(type='task_complete')):
                with self.subTest(change=change), self.assertRaises(RuntimeError):
                    read(meta, started, dict(end, payload=dict(end['payload'], **change)))
            self.assertRaises(RuntimeError, read, meta, started)
            self.assertRaises(RuntimeError, read, meta, started, end, end)
            self.assertRaises(RuntimeError, read, dict(meta, payload=dict(id='other')), started, end)
            self.assertEqual(read(meta, started, end)['terminal_event']['turn_id'], 'u')

    def test_profile_instructions_stop_before_server_launch(self):
        import os
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from tools.subscription_host import mcp_overrides
        with TemporaryDirectory() as directory:
            home = Path(directory)
            env = dict(os.environ, CODEX_HOME=directory)
            self.assertEqual(mcp_overrides(env), [])
            for name in ('AGENTS.md', 'AGENTS.override.md'):
                path = home / name
                path.write_text('Unpinned author context')
                with self.subTest(name=name), self.assertRaises(RuntimeError):
                    mcp_overrides(env)
                path.unlink()
            self.assertEqual(mcp_overrides(env), [])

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
                         dict(developer_instructions='unapproved'), dict(model_instructions_file='other.md'),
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
                self.assertEqual(host.started('t','u')['status'], 'inProgress')
                if end == completed:
                    self.assertEqual(host.wait('t','u'), 'interrupted')
                else:
                    self.assertRaises(RuntimeError, host.wait, 't','u')
                send.assert_called_once_with('turn/interrupt', dict(threadId='t', turnId='u'))

    def test_resume_rechecks_empty_identity_before_and_after_attach(self):
        from tools.subscription_host import CodexHost
        host = CodexHost()
        self.addCleanup(host.close)
        saved = dict(id='original', turns=[], status=dict(type='notLoaded'))
        idle = dict(saved, ephemeral=False, status=dict(type='idle'))
        ready = dict(sandbox=dict(type='readOnly', networkAccess=False), approvalPolicy='never',
                     modelProvider='openai', model='synthetic', thread=idle)
        with patch.object(host, 'default_model', return_value='synthetic'), \
                patch('tools.subscription_host.profile_home'):
            for previous in [dict(saved, turns=[{}]), dict(saved, id='other'), idle]:
                with patch.object(host, 'send', return_value=dict(thread=previous)) as send:
                    self.assertRaises(RuntimeError, host.resume_empty, 'original', 'synthetic')
                    self.assertEqual(send.call_count, 1)
            for changed in [dict(idle, turns=[{}]), dict(idle, id='other'), dict(idle, parentThreadId='peer')]:
                with patch.object(host, 'send', side_effect=[dict(thread=saved), dict(ready, thread=changed)]):
                    self.assertRaises(RuntimeError, host.resume_empty, 'original', 'synthetic')
            with patch.object(host, 'send', side_effect=[dict(thread=saved), ready]) as send:
                host.resume_empty('original', 'synthetic')
                self.assertEqual([call.args[0] for call in send.call_args_list], ['thread/read', 'thread/resume'])

    def test_thread_read_requires_one_exact_turn(self):
        from tools.subscription_host import CodexHost
        host = CodexHost()
        self.addCleanup(host.close)
        for record in [dict(id='other', turns=[{}]), dict(id='t', turns=[]), dict(id='t', turns=[{},{}]),
                       dict(id='t', turns=[dict(id='a', rootTurnId='b', itemsView='full')]),
                       dict(id='t', turns=[dict(id='a', rootTurnId='a', itemsView='summary')])]:
            with patch.object(host, 'send', return_value={'thread':record}):
                self.assertRaises(RuntimeError, host.read, 't')

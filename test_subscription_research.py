"""Two real disposable journal/HTTP assignments. No network model or user data."""
from contextlib import nullcontext
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_subscription_controller import Host
import test_work_supervisor
from test_work_review_preflight import candidate
from tools import subscription_controller as controller
from tools import subscription_research as coordinator


class ResearchHost(Host):
    def __init__(self, value):
        super().__init__()
        self.value = value

    def start(self, thread, prompt):
        turn = super().start(thread, prompt)
        package = json.loads(prompt)
        role = package['binding']['stage']
        author = 'assembler' if role == 'evidence_assembler' else role
        record = dict(role=author, run_id=thread, input_hash=package['binding']['input_hash'],
                      independent_first_pass=True, output=self.value[author])
        files = {f['path']: json.dumps(record if f['kind'] == 'output' else
                 dict(reviewed=f['path'], period='Q3', source='q3-release')) for f in package['outputs']}
        self.threads[thread]['items'][-1]['text'] = json.dumps(files)
        return turn


class Reviewer(Host):
    def __init__(self, value):
        super().__init__()
        self.value = value
        self.change = lambda result: None

    def start(self, thread, prompt):
        package = json.loads(prompt)
        self.sent.append(thread)
        result = {k:self.value[k] for k in ('core_evidence_pack', 'claims', 'source_manifest')}
        result.update(decision='ready', pair_id=package['pair_id'],
                      findings={'omission_auditor/warrants':'Checked warrant disclosure against Q3.'},
                      companion_review='Recomputed historical cash against reported flows and found no difference.',
                      source_checks={'q3-release':'Read release and confirmed reporting dates and figures.'},
                      outstanding=[], reading_complete=True)
        self.change(result)
        turn = dict(id='review-turn', status='completed', startedAt=100, completedAt=200, items=[
            dict(type='userMessage', content=[dict(type='text', text=prompt)]),
            dict(type='webSearch'), dict(type='agentMessage', text=json.dumps(result))])
        self.threads[thread] = turn
        if self.lose_reply:
            raise TimeoutError('Lost acknowledgement')
        return turn['id']


class ResearchTests(unittest.TestCase):
    transfer_fixture = test_work_supervisor.ControlHTTPTests.transfer_fixture

    def setUp(self):
        files, self.client, self.spec = self.transfer_fixture()
        self.id = self.spec['run_id']
        self.value = candidate()
        for part in ('research_input','core_evidence_pack'):
            self.value[part]['symbol'] = 'NVDA'
        self.value['assembler']['draft_pack']['symbol'] = 'NVDA'
        self.spec['dispatch']['input'] = files.file('inventory.json', self.value['research_input'])
        del self.spec['agent_id']
        self.files = files
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.host = Reviewer(self.value)

    def prepare(self, stage):
        spec = copy.deepcopy(self.spec)
        names = {stage+'.json':'output', stage+'-note.json':'handoff'}
        if stage == 'evidence_assembler':
            names.update({'growth_trajectory.json':'companion','cash_reconciliation.json':'companion'})
        spec.update(stage=stage, expected_revision=self.run_state()['revision'], event_id=stage+'-request',
                    report=stage+'-dispatch.json', kinds=names)
        spec['dispatch'].update(role=stage, outputs=[dict(path=n,format='json') for n in names])
        return spec

    def launch(self, stage):
        return controller.launch(self.client, ResearchHost(self.value), self.files.root, self.prepare(stage))

    def run_state(self):
        return self.client.get(self.id)

    def pair(self):
        for stage in ('evidence_assembler','omission_auditor'):
            self.launch(stage)

    def execute(self, **kw):
        return coordinator.coordinate(self.client, self.host, self.root, self.id, **kw)

    def test_completion_and_replay(self):
        self.pair()
        run = self.run_state()
        self.assertEqual('awaiting_validation', run['presentation_status'])
        self.assertEqual(0,run['active_work_count'])
        self.assertFalse(run['progress_warning_nodes'])
        self.assertEqual('ready',self.execute()['status'])
        run = self.run_state()
        self.assertEqual('awaiting_verifier', run['presentation_status'])
        self.assertEqual(['evidence_verifier'],run['supervision']['ready'])
        self.assertEqual(2,run['supervision']['author_executions'])
        self.assertFalse(run['save_required'])
        self.assertEqual('completed',run['stages']['omission_auditor']['status'])
        self.assertEqual('already_completed', self.execute()['status'])
        self.assertEqual(run['revision'],self.run_state()['revision'])
        from work_supervisor import check_assignment
        with self.assertRaisesRegex(ValueError, 'Research coordinator'):
            check_assignment(run, 'evidence_verifier', self.host.sent[0], 'b' * 64)
        self.assertEqual(1,len(self.host.sent))

    def test_single_checkpoint_never_starts_review(self):
        self.launch('omission_auditor')
        self.assertRaises(ValueError,self.execute)
        self.assertFalse(self.host.sent)

    def test_lost_reply_only_reconcile(self):
        self.pair()
        self.host.lose_reply = True
        self.assertRaises(TimeoutError,self.execute)
        self.assertRaises(ValueError,self.execute)
        self.assertEqual('ready',self.execute(reconcile=True)['status'])
        self.assertEqual(1,len(self.host.sent))

    def test_unaddressed_objection_never_advances(self):
        self.pair()
        self.host.change = lambda result: result.update(findings={})
        self.assertRaises(ValueError,self.execute)
        self.assertFalse(self.run_state()['supervision']['ready'])
        self.assertRaises(ValueError,self.execute)
        self.assertEqual(1,len(self.host.sent))

    def test_cancel_during_coordination(self):
        self.pair()
        def cancel(result):
            self.client.update(self.id,dict(action='cancel',event_id='close',reason='User stopped',
                                           expected_revision=self.run_state()['revision']))
        self.host.change = cancel
        self.assertRaises(ValueError,self.execute)
        self.assertEqual('cancelled',self.run_state()['status'])
        self.assertEqual('running',self.run_state()['stages']['evidence_assembler']['status'])

    def test_second_launch_continues_without_manual_polling(self):
        self.launch('omission_auditor')
        author = ResearchHost(self.value)
        spec = self.prepare('evidence_assembler')
        filename = self.files.root / 'spec.json'
        filename.write_text(json.dumps(spec))
        with patch('tools.subscription_host.CodexHost',
                   side_effect=[nullcontext(author), nullcontext(self.host)]) as factory, patch('builtins.print'):
            controller.main(['launch', self.id, spec['stage'], '--file', str(filename),
                             '--api', self.client.url, '--root', str(self.files.root),
                             '--coordinate-research', str(self.root), '--execute'])
            self.assertEqual(coordinator.INSTRUCTIONS, factory.call_args.kwargs['instructions'])
        self.assertEqual(1, len(author.sent))
        self.assertEqual(1, len(self.host.sent))
        self.assertEqual('awaiting_verifier', self.run_state()['presentation_status'])

    def test_plan_and_changed_pair_do_not_open_host(self):
        self.pair()
        args = [self.id, '--api', self.client.url]
        with patch('tools.subscription_host.CodexHost') as factory, patch('builtins.print'):
            coordinator.main(args)
            self.assertRaises(ValueError, coordinator.main,
                              args + ['--pair', 'old', '--root', str(self.root), '--execute'])
            factory.assert_not_called()

    def test_wait_for_late_checkpoint_timeout_and_arrival(self):
        self.pair()
        run, key = coordinator.status(self.client, self.id)
        waiting = copy.deepcopy(run)
        del waiting['stages']['omission_auditor']['checkpoint']
        with patch.object(self.client, 'get', side_effect=[waiting, waiting, run]):
            self.assertRaisesRegex(ValueError, 'deadline', coordinator.wait_for_pair,
                                   self.client, self.id, key, seconds=0)
            self.assertEqual(run, coordinator.wait_for_pair(self.client, self.id, key, interval=0))
        self.assertFalse(self.host.sent)

    def test_changed_turn_and_unchecked_completion_rejected(self):
        self.pair()
        with patch.object(self.host, 'wait', side_effect=TimeoutError):
            self.assertRaises(TimeoutError, self.execute)
        run, key = coordinator.status(self.client, self.id)
        self.host.threads[self.host.sent[0]]['id'] = 'other'
        self.assertRaises(ValueError, self.execute, reconcile=True)
        with self.assertRaises(controller.HTTPStatusError):
            self.client.update(self.id, dict(expected_revision=run['revision'], event_id='unchecked',
                               action='activity', activity=dict(id=key, status='completed')))
        self.assertEqual(1, len(self.host.sent))
        self.assertFalse(self.run_state()['supervision']['ready'])

    def test_lost_commit_between_author_completions(self):
        self.pair()
        post = coordinator.post
        def disconnect(*args, **kw):
            if kw.get('stage') == 'omission_auditor':
                raise TimeoutError
            return post(*args, **kw)
        with patch.object(coordinator, 'post', disconnect):
            self.assertRaises(TimeoutError, self.execute)
        self.assertFalse(self.run_state()['supervision']['ready'])
        self.assertEqual('ready', self.execute(reconcile=True)['status'])
        self.assertEqual(1, len(self.host.sent))

    def test_coordinator_hold_preserves_originals(self):
        self.pair()
        before = self.run_state()
        self.host.change = lambda result: result.update(decision='hold', outstanding=['conflicting cash'])
        self.assertRaises(ValueError, self.execute)
        run = self.run_state()
        self.assertEqual('blocked', run['presentation_status'])
        for stage in coordinator.STAGES:
            self.assertEqual(before['stages'][stage]['output_bundle'], run['stages'][stage]['output_bundle'])
        self.assertFalse(run['supervision']['ready'])

    def test_no_web_activity_no_completion(self):
        self.pair()
        read = self.host.read
        def without_web(thread):
            turn = read(thread)
            turn['items'] = [item for item in turn['items'] if item['type'] != 'webSearch']
            return turn
        with patch.object(self.host, 'read', without_web):
            self.assertRaises(ValueError, self.execute)
        self.assertFalse(self.run_state()['supervision']['ready'])

    def test_base_change_before_commit_stops_dispatch(self):
        from review_runs import RunConflict
        self.pair()
        with patch('web_server.validate_review_base', side_effect=RunConflict('Base changed')):
            self.assertRaises(controller.HTTPStatusError, self.execute)
        self.assertFalse(self.host.sent)
        self.assertFalse(self.run_state().get('research_claims'))

    def test_lost_reply_rejects_different_private_folder(self):
        self.pair()
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.execute)
        with tempfile.TemporaryDirectory() as other:
            with self.assertRaisesRegex(ValueError, 'original coordinator folder'):
                coordinator.coordinate(self.client, self.host, Path(other), self.id, reconcile=True)
        self.assertEqual(1, len(self.host.sent))

    def test_missing_source_check_holds_both_handoffs(self):
        self.pair()
        self.host.change = lambda result: result.update(source_checks={})
        self.assertRaises(ValueError, self.execute)
        run = self.run_state()
        self.assertEqual('blocked', run['presentation_status'])
        self.assertFalse(run['supervision']['ready'])
        self.assertEqual(2, run['supervision']['author_executions'])

    def test_rejected_companion_stops_before_turn(self):
        self.pair()
        read = coordinator.get_file
        def damaged(path, pin, request):
            if pin['path'] == 'cash_reconciliation.json':
                return b'{"symbol":"OTHER"}'
            return read(path, pin, request)
        with patch.object(coordinator, 'get_file', damaged):
            self.assertRaisesRegex(ValueError, 'companion', self.execute)
        self.assertFalse(self.host.sent)

    def test_interrupted_coordinator_archives_stop_and_never_resends(self):
        self.pair()
        def interrupted(thread, turn):
            self.host.threads[thread].update(status='interrupted')
            return 'interrupted'
        with patch.object(self.host, 'wait', interrupted):
            self.assertRaises(ValueError, self.execute)
        run, key = coordinator.status(self.client, self.id)
        activity = run['activities'][key]
        self.assertEqual('blocked', activity['status'])
        self.assertEqual('infrastructure_interruption', activity['failure']['kind'])
        self.assertEqual(1, len(activity['artifacts']))
        self.assertRaises(ValueError, self.execute, reconcile=True)
        self.assertEqual(1, len(self.host.sent))

    def test_disagreeing_readback_does_not_infer_completion(self):
        self.pair()
        with patch.object(self.host, 'wait', return_value='interrupted'):
            self.assertRaisesRegex(ValueError, 'Conflicting host observations', self.execute)
        self.assertFalse(self.run_state()['supervision']['ready'])
        self.assertRaises(ValueError, self.execute)
        self.assertEqual(1, len(self.host.sent))

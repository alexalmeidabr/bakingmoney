"""Two real disposable journal/HTTP assignments. No network model or user data."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
import copy
import io
import json
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_subscription_controller import Host
import test_work_supervisor
from test_work_review_preflight import candidate
from tools import subscription_controller as controller
from tools import subscription_research as coordinator


def checked_release(raw):
    release = json.loads(raw)
    income, segments, tax, cash, capital = (release[k] for k in ('income', 'segments', 'tax_note', 'cash_flow', 'capital'))
    for i, period in enumerate(release['periods']):
        revenue = income['revenue'][i]
        operating = revenue - income['operating_costs'][i]
        profit = operating - income['finance_cost'][i]
        net = profit - income['tax'][i]
        if not (profit == income['profit_before_tax'][i] == tax['profit_before_tax'][i] == cash['profit_before_tax'][i]):
            raise ValueError(period + ' profit-before-tax discrepancy')
        if not (revenue == segments['core_revenue'][i] + segments['service_revenue'][i]
                and operating == segments['core_operating_profit'][i] + segments['service_operating_profit'][i]
                and profit * tax['rate_percent'] == income['tax'][i] * 100 == tax['tax_paid'][i] * 100
                and net == income['net_income'][i]
                and capital['basic_shares_millions'][i] + capital['warrant_underlying_millions'][i]
                == capital['maximum_shares_millions'][i]):
            raise ValueError(period + ' statement discrepancy')
        ocf = net + cash['depreciation'][i] + cash['stock_compensation'][i] + cash['working_capital_release'][i]
        free = ocf - cash['investment'][i]
        adjusted = free + cash['restructuring_addback'][i]
        if not (ocf == cash['operating_cash_flow'][i] and free == cash['unadjusted_fcf'][i]
                and adjusted == cash['adjusted_fcf'][i] and adjusted - cash['stock_compensation'][i] == cash['owner_cash'][i]
                and cash['opening_cash'][i] + free == cash['closing_cash'][i]
                and (not i or cash['opening_cash'][i] == cash['closing_cash'][i-1])):
            raise ValueError(period + ' cash discrepancy')
    return release


def companions():
    common = dict(symbol='NVDA', as_of='2026-11-30', status='complete',
                  limitations='Only two comparable quarters since restructuring.')
    source = dict(units='USD million', source_id='q3-release', location='Cash flow table')
    return {
        'growth_trajectory.json': dict(common, rows=[
            dict(source, period=period, metric='Revenue', value=value, basis='reported')
            for period, value in [('2026 Q2', 70), ('2026 Q3', 80)]]),
        'cash_reconciliation.json': dict(common, rows=[
            dict(source, period='2026 Q3', operating_cash_flow=40, investment=10, unadjusted_fcf=30,
                 adjustments=[dict(amount=2, reason='One-time restructuring payment')],
                 adjusted_fcf=32, owner_cash=29, owner_cash_basis='Deduct 3 for stock compensation')])}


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
        for name, value in companions().items():
            if name in files:
                files[name] = json.dumps(value)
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
                      findings={'omission_auditor/warrants':dict(status='addressed', discrepancies=[],
                          detail='Included warrant dilution disclosed in Q3.')},
                      companion_review=dict(status='reconciled', discrepancies=[], growth='Revenue grew from 70 to 80.',
                                            cash='40 less 10 plus 2 gives 32, owner cash 29.'),
                      source_checks={'q3-release':dict(status='supported', discrepancies=[], location='Cash flow table',
                          detail='Read release and confirmed reporting dates and figures.')},
                      outstanding=[], reading_complete=True)
        self.change(result)
        turn = dict(id='review-turn', status='completed', startedAt=100, completedAt=200, items=[
            dict(type='userMessage', content=[dict(type='text', text=prompt)]),
            dict(type='webSearch', action=dict(type='openPage', url='https://example.com/release')),
            dict(type='agentMessage', text=json.dumps(result))])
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

    def test_unrelated_stop_cannot_release_cancellation(self):
        self.pair()
        with patch.object(self.host, 'wait', side_effect=TimeoutError):
            self.assertRaises(TimeoutError, self.execute)
        run, key = coordinator.status(self.client, self.id)
        intent = run['research_claims'][key]
        turn = dict(id='unrelated-turn', status='interrupted')
        response = dict(**intent, pair_id=key, turn=turn, observations={},
                        terminal_event=coordinator.terminal_event(intent['thread'], turn))
        pin = controller.archive(self.root, self.client, run,
                                 coordinator.write_once(self.root, key+'-response.json', response))
        with self.assertRaises(controller.HTTPStatusError):
            self.update('activity', research_coordination=coordinator.VERSION, collect_only=True,
                        activity=dict(id=key, status='blocked', artifacts=[pin], message='Collect only'))
        self.assertRaises(controller.HTTPStatusError, self.update, 'cancel', reason='Unconfirmed')
        self.assertNotIn(key, self.run_state().get('research_terminals', {}))

    def test_dispatch_turn_bound_before_wait(self):
        self.pair()
        def waiting(thread, turn):
            run, key = coordinator.status(self.client, self.id)
            self.assertEqual(turn, run.get('research_turns', {}).get(key, {}).get('turn'))
            self.assertEqual(thread, run['research_turns'][key]['thread'])
            raise TimeoutError
        with patch.object(self.host, 'wait', waiting):
            self.assertRaises(TimeoutError, self.execute)
        self.assertEqual('ready', self.execute(reconcile=True)['status'])
        self.assertEqual(1, len(self.host.sent))

    def test_lost_turn_binding_ack_never_resends(self):
        self.pair()
        update = self.client.update
        def lose_ack(run_id, event):
            response = update(run_id, event)
            if 'research_turn' in event:
                raise TimeoutError
            return response
        with patch.object(self.client, 'update', lose_ack):
            self.assertRaises(TimeoutError, self.execute)
        self.assertEqual('ready', self.execute(reconcile=True)['status'])
        self.assertEqual(1, len(self.host.sent))

    def collect_after_failure(self, stage, action, kind, expected):
        self.pair()
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.execute)
        run, key = coordinator.status(self.client, self.id)
        state = run['stages'][stage]
        self.update(action, stage=stage, lease_id=state['lease_id'], attempt=state['attempt'],
                    message='Investigate original handoff', failure_kind=kind)
        original = self.run_state()['stages'][stage]
        self.assertRaises(ValueError, self.execute, reconcile=True)
        self.assertRaises(controller.HTTPStatusError, self.update, 'cancel', reason='Unconfirmed')
        self.assertEqual('collected', self.execute(reconcile=True, collect_only=True)['status'])
        final = self.run_state()
        self.assertEqual(expected, final['stages'][stage]['status'])
        for field in ('failure', 'attempt', 'lease_id', 'output_bundle', 'checkpoint'):
            self.assertEqual(original[field], final['stages'][stage][field])
        self.assertEqual('blocked', final['activities'][key]['status'])
        self.assertNotIn('evidence_verifier', final['supervision']['ready'])
        self.assertEqual(1, len(self.host.sent))
        self.update('cancel', reason='Original coordinator stop collected')
        self.assertEqual('cancelled', self.run_state()['status'])

    def test_blocked_auditor_allows_collection_only(self):
        self.collect_after_failure('omission_auditor', 'block', 'analytical_validation', 'blocked')

    def test_failed_assembler_allows_collection_only(self):
        self.collect_after_failure('evidence_assembler', 'fail', 'infrastructure_interruption', 'failed')

    def verifier_spec(self, value):
        spec = self.prepare('evidence_verifier')
        spec['agent_id'] = 'fresh-verifier'
        spec['dispatch']['input'] = self.files.file('v-input.json', value)
        return spec

    def test_verifier_rejects_replaced_candidate(self):
        from tools.review_control import transfer
        self.pair()
        self.assertEqual('ready', self.execute()['status'])
        value = copy.deepcopy(self.value)
        value['core_evidence_pack']['reporting_context']['material_facts'][0] = 'Revenue declined.'
        value['claims'][2]['text'] = 'Revenue declined.'
        value['claims'][2]['anchors'][0]['source_detail'] = 'Revenue declined.'
        with self.assertRaisesRegex((controller.HTTPStatusError, ValueError), 'reconciled candidate'):
            transfer(self.files.root, self.verifier_spec(value), self.client)
        self.assertEqual('pending', self.run_state()['stages']['evidence_verifier']['status'])

    def test_previously_reserved_substitute_cannot_activate(self):
        from tools.review_control import transfer
        self.pair()
        self.assertEqual('ready', self.execute()['status'])
        changed = copy.deepcopy(self.value)
        changed['claims'][2]['anchors'][0]['source_detail'] = 'Different passage'
        # Simulate reservation on a build that did not compare the candidate.
        with patch('work_supervisor.check_reconciled_candidate'):
            transfer(self.files.root, self.verifier_spec(changed), self.client)
        before = self.run_state()
        state = before['stages']['evidence_verifier']
        with self.assertRaisesRegex(controller.HTTPStatusError, 'reconciled candidate'):
            self.update('activate', stage='evidence_verifier', lease_id=state['lease_id'],
                        activation_id='start-v1')
        self.assertEqual(before['revision'], self.run_state()['revision'])

    def test_verifier_accepts_reconciled_candidate(self):
        from tools.review_control import transfer
        self.pair()
        self.assertEqual('ready', self.execute()['status'])
        transfer(self.files.root, self.verifier_spec(self.value), self.client)
        state = self.run_state()['stages']['evidence_verifier']
        self.update('activate', stage='evidence_verifier', lease_id=state['lease_id'],
                    activation_id='start-v1')
        self.assertEqual('running', self.run_state()['stages']['evidence_verifier']['status'])

    def test_source_refutation_cannot_advance(self):
        self.pair()
        self.host.change = lambda r: r['source_checks']['q3-release'].update(
            detail='The issuer refutes this claim. I could not verify it.')
        self.assertRaises(controller.Hold, self.execute)
        self.assertFalse(self.run_state()['supervision']['ready'])

    def test_open_discrepancy_overrides_ready_envelope(self):
        self.pair()
        self.host.change = lambda r: r['companion_review'].update(discrepancies=[
            dict(status='open', issue='Two cash totals', treatment='Check issuer data')])
        self.assertRaises(controller.Hold, self.execute)
        self.assertFalse(self.run_state()['supervision']['ready'])

    def test_reconciled_cash_negation_can_advance(self):
        self.pair()
        self.host.change = lambda r: r['companion_review'].update(
            cash='Cash flows and the reported totals reconcile. There are no unresolved discrepancies.')
        self.assertEqual('ready', self.execute()['status'])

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

    def update(self, action, **changes):
        import uuid
        return self.client.update(self.id, dict(action=action, event_id=str(uuid.uuid4()),
                                  expected_revision=self.run_state()['revision'], **changes))

    def test_cancel_during_coordination(self):
        self.pair()
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.execute)
        run, key = coordinator.status(self.client, self.id)
        with self.assertRaises(controller.HTTPStatusError):
            self.update('cancel', reason='User stopped')
        for status in ('cancelled', 'failed', 'blocked'):
            with self.assertRaises(controller.HTTPStatusError):
                self.update('activity', activity=dict(id=key, status=status))
        self.assertEqual('collected', self.execute(reconcile=True, collect_only=True)['status'])
        self.update('cancel', reason='User stopped')
        final = self.run_state()
        self.assertEqual('cancelled', final['status'])
        self.assertEqual('blocked', final['activities'][key]['status'])
        self.assertEqual('running', final['stages']['evidence_assembler']['status'])
        self.assertEqual(1, len(self.host.sent))

    def test_consistent_synthetic_release(self):
        raw = (Path(__file__).parent / 'tests/fixtures/subscription_research.json').read_bytes()
        release = checked_release(raw)
        # Recreate the prior mismatch in USD millions, with the note alone changed.
        changed = copy.deepcopy(release)
        changed['tax_note']['profit_before_tax'][0] += 0.942
        with self.assertRaisesRegex(ValueError, 'profit-before-tax'):
            checked_release(json.dumps(changed))
        self.spec['additional'] = [self.files.raw_file('synthetic-release.json', raw)]
        pack = self.value['core_evidence_pack']
        notes = release['notes']
        pack['sources'][0]['title'] = release['title']
        for field, topic in [('guidance_and_outlook', 'reporting_and_guidance'),
                             ('segment_and_operating_facts', 'operations_and_segments'),
                             ('cash_flow_and_balance_sheet', 'cash_flow_and_capex'),
                             ('capital_structure_and_dilution', 'capital_structure_and_dilution'),
                             ('material_recent_developments', 'other_material_developments')]:
            pack[field] = [notes[topic]]
        self.assertEqual(release['published_on'], pack['reporting_context']['latest_release_date'])
        self.assertEqual(release['income']['profit_before_tax'][-1], 20)
        pack['reporting_context']['material_facts'] = ['Q3 profit before tax was 20 across all statements.']
        pack['valuation_context'] = []
        claims = self.value['claims']
        claims[:] = [c for c in claims if c['path'] != '/valuation_context/0']
        for claim in claims:
            value = pack
            for key in claim['path'].split('/')[1:]:
                value = value[int(key)] if isinstance(value, list) else value[key]
            claim['text'] = value
            claim['anchors'][0].update(source_detail=value, location=next(
                ('notes.' + key for key, text in notes.items() if text == value), 'Release header and income'))
        self.value['assembler'].update(draft_pack=copy.deepcopy(pack), draft_claims=copy.deepcopy(claims))
        for row in self.value['omission_auditor']['coverage']:
            row['detail'] = notes[row['topic']]
        self.assertEqual(list(zip(release['periods'], release['income']['revenue'])),
                         [(row['period'], row['value']) for row in companions()['growth_trajectory.json']['rows']])
        bridge = companions()['cash_reconciliation.json']['rows'][0]
        for name in ('operating_cash_flow', 'investment', 'unadjusted_fcf', 'adjusted_fcf', 'owner_cash'):
            self.assertEqual(release['cash_flow'][name][-1], bridge[name])
        self.assertEqual(release['cash_flow']['restructuring_addback'][-1], bridge['adjustments'][0]['amount'])
        self.second_launch()
        result = self.run_state()
        self.assertEqual(['evidence_verifier'], result['supervision']['ready'])
        self.assertFalse(result['save_required'])
        self.assertEqual('already_completed', self.execute()['status'])
        self.assertEqual(1, len(self.host.sent))

    def test_hold_stops_watch_before_and_after_block(self):
        self.launch('omission_auditor')
        author = ResearchHost(self.value)
        author.lose_reply = True
        stage = 'evidence_assembler'
        self.assertRaises(TimeoutError, controller.launch, self.client, author, self.files.root, self.prepare(stage))
        run, key = coordinator.status(self.client, self.id)
        turn = author.threads[author.sent[0]]
        turn['items'][-1]['text'] = 'HOLD: unresolved profit discrepancy'
        update = self.client.update
        def watch():
            self.assertRaisesRegex(controller.Hold, 'profit discrepancy', coordinator.wait_for_pair,
                                   self.client, self.id, key, seconds=0)
        def before_block(run_id, event):
            if event['action'] == 'block':
                watch()
            return update(run_id, event)
        with patch.object(self.client, 'update', before_block):
            self.assertRaisesRegex(controller.Hold, 'profit discrepancy', controller.reconcile,
                                   self.client, author, self.files.root, self.id, stage)
        watch()
        self.assertRaisesRegex(controller.Hold, 'profit discrepancy', self.execute)
        with patch('tools.subscription_host.CodexHost') as host:
            self.assertRaisesRegex(controller.Hold, 'profit discrepancy', controller.main, [
                'launch', self.id, 'omission_auditor', '--api', self.client.url, '--root', str(self.files.root),
                '--coordinate-research', str(self.root), '--execute'])
            host.assert_not_called()
        self.assertFalse(self.host.sent)
        after = self.run_state()
        self.assertEqual(0, after['active_work_count'])
        self.assertEqual(2, after['supervision']['author_executions'])
        self.assertEqual(run['stages']['omission_auditor']['output_bundle'],
                         after['stages']['omission_auditor']['output_bundle'])
        self.assertNotIn('evidence_verifier', after['supervision']['ready'])

    def test_second_launch_continues_without_manual_polling(self):
        self.second_launch()

    def second_launch(self):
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
        run, key = coordinator.status(self.client, self.id)
        self.assertRaises(ValueError, coordinator.run_coordinator,
                          self.client, self.id, key, self.root, reconcile=True, collect_only=True)
        self.assertEqual(run['revision'], self.run_state()['revision'])
        self.assertEqual('ready', self.execute(reconcile=True)['status'])
        self.assertEqual(1, len(self.host.sent))

    def test_return_malformed_coordinator(self):
        self.pair()
        read = self.host.read
        def broken(thread):
            turn = read(thread)
            turn['items'][-1]['text'] = '{'
            return turn
        update = self.client.update
        def verify_kind(run_id, event):
            if event.get('failure_kind') == 'malformed_output':
                for wrong in ('infrastructure_interruption', 'analytical_validation'):
                    with self.assertRaises(controller.HTTPStatusError):
                        update(run_id, dict(event, failure_kind=wrong))
            return update(run_id, event)
        with patch.object(self.host, 'read', broken), patch.object(self.client, 'update', verify_kind):
            self.assertRaisesRegex(controller.Hold, 'Malformed', self.execute)
        run = self.run_state()
        claim, = run['activities'].values()
        self.assertEqual('malformed_output', claim['failure']['kind'])
        self.assertEqual('blocked', run['presentation_status'])
        self.assertFalse(run['supervision']['ready'])
        self.assertEqual(1, len(self.host.sent))

    def test_coordinator_hold_preserves_originals(self):
        self.pair()
        before = self.run_state()
        self.host.change = lambda result: result.update(decision='hold', reason='Conflicting cash bridge')
        self.assertRaisesRegex(controller.Hold, 'Conflicting cash bridge', self.execute)
        run = self.run_state()
        claim, = run['activities'].values()
        self.assertEqual('analytical_validation', claim['failure']['kind'])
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

    def test_list_limitations_reach_coordinator_unchanged(self):
        histories = companions()
        histories['growth_trajectory.json']['limitations'] = [
            'Only two standalone quarters.', 'No annual comparison.', 'No longer series.']
        histories['cash_reconciliation.json']['limitations'] = [
            'Short history.', 'Working capital may reverse.', 'Capex split unknown.', 'No debt schedule.']
        originals = {name: json.dumps(doc) for name, doc in histories.items()}
        with patch(__name__ + '.companions', return_value=histories):
            self.pair()
        before = self.run_state()['stages']['evidence_assembler']['output_bundle']
        self.assertEqual('ready', self.execute()['status'])
        turn = self.host.threads[self.host.sent[0]]
        documents = json.loads(turn['items'][0]['content'][0]['text'])['documents']
        for name, raw in originals.items():
            self.assertEqual(raw, documents[name])
        run = self.run_state()
        self.assertEqual(before, run['stages']['evidence_assembler']['output_bundle'])
        self.assertEqual('awaiting_verifier', run['presentation_status'])
        self.assertEqual(['evidence_verifier'], run['supervision']['ready'])
        self.assertFalse(run['save_required'])
        self.assertEqual('already_completed', self.execute()['status'])
        self.assertEqual(1, len(self.host.sent))

    def test_invalid_limitation_stops_before_coordinator_claim(self):
        histories = companions()
        histories['growth_trajectory.json']['limitations'] = ['Only two quarters.', '  ']
        with patch(__name__ + '.companions', return_value=histories):
            self.pair()
        before = self.run_state()
        with self.assertRaisesRegex(ValueError, r'growth_trajectory\.json\.limitations\[1\]'):
            self.execute()
        self.assertFalse(self.host.sent)
        after = self.run_state()
        self.assertFalse(after.get('research_claims'))
        self.assertEqual(before['revision'], after['revision'])

    def test_both_clis_report_invalid_limitation_without_disclosing_values(self):
        from review_runs import RunConflict

        def held_cli(module, args, *hosts):
            stderr = io.StringIO()
            with (patch.object(sys, 'argv', [module.__file__, *args]),
                  patch.object(sys, 'path', sys.path.copy()),
                  patch('tools.subscription_host.CodexHost', side_effect=[nullcontext(h) for h in hosts]),
                  redirect_stderr(stderr), redirect_stdout(io.StringIO()),
                  self.assertRaises(SystemExit) as exit_):
                runpy.run_path(module.__file__, run_name='__main__')
            self.assertEqual(1, exit_.exception.code)
            self.assertNotIn('private-marker', stderr.getvalue())
            return next(line for line in stderr.getvalue().splitlines() if line.startswith('HOLD'))

        self.launch('omission_auditor')
        author = ResearchHost(self.value)
        spec = self.prepare('evidence_assembler')
        filename = self.files.root / 'spec.json'
        filename.write_text(json.dumps(spec))
        histories = companions()
        histories['cash_reconciliation.json']['limitations'] = ['Short history.', {'value': 'private-marker'}]
        launch = ['launch', self.id, spec['stage'], '--file', str(filename), '--api', self.client.url,
                  '--root', str(self.files.root), '--coordinate-research', str(self.root), '--execute']
        with patch(__name__ + '.companions', return_value=histories):
            launch_error = held_cli(controller, launch, author, self.host)
        run, key = coordinator.status(self.client, self.id)
        args = [self.id, '--api', self.client.url, '--root', str(self.root), '--pair', key, '--execute']
        research_error = held_cli(coordinator, args, self.host)
        for error in (launch_error, research_error):
            self.assertIn('cash_reconciliation.json.limitations[1] must be a nonblank string', error)
        with patch('subscription_research.inputs', side_effect=RunConflict('private-marker')):
            self.assertIn('RunConflict', held_cli(coordinator, args, self.host))
        with patch.object(controller.HTTPStore, 'get', side_effect=RunConflict('private-marker')):
            self.assertIn('RunConflict', held_cli(controller, launch))
        self.assertEqual(1, len(author.sent))
        self.assertFalse(self.host.sent)
        self.assertFalse(self.run_state().get('research_claims'))
        self.assertEqual(run['revision'], self.run_state()['revision'])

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
        self.assertRaisesRegex(ValueError, 'Conflicting host observations', self.execute, reconcile=True)
        self.assertFalse(self.run_state()['supervision']['ready'])
        self.assertRaises(ValueError, self.execute)
        self.assertEqual(1, len(self.host.sent))

    def plain_completion(self, stage):
        state = self.run_state()['stages'][stage]
        return self.update('complete', stage=stage, lease_id=state['lease_id'],
                           attempt=state['attempt'], artifacts=state['output_bundle']['files'])

    def test_manual_completion_remains_available_before_opt_in(self):
        self.pair()
        for stage in coordinator.STAGES:
            self.plain_completion(stage)
        self.assertEqual(['evidence_verifier'], self.run_state()['supervision']['ready'])

    def test_both_completion_orders_protected_before_and_after_hold(self):
        self.pair()
        self.host.change = lambda value: value.update(decision='hold', outstanding=['Cash gap'])
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.execute)
        for stage in coordinator.STAGES:
            self.assertRaises(controller.HTTPStatusError, self.plain_completion, stage)
        self.assertRaises(ValueError, self.execute, reconcile=True)
        for stage in reversed(coordinator.STAGES):
            self.assertRaises(controller.HTTPStatusError, self.plain_completion, stage)
        self.assertFalse(self.run_state()['supervision']['ready'])

    def test_verifier_invalidation_cannot_retire_research_hold(self):
        self.pair()
        self.host.change = lambda value: value.update(decision='hold', outstanding=['Cash gap'])
        self.assertRaises(ValueError, self.execute)
        self.assertRaises(controller.HTTPStatusError, self.update, 'invalidate',
                          stage='evidence_verifier', reason='Different verifier input')
        self.assertRaises(controller.HTTPStatusError, self.plain_completion, 'omission_auditor')

    def test_legacy_partial_bypass_cannot_release_verifier(self):
        import work_supervisor
        self.pair()
        self.host.change = lambda answer: answer.update(outstanding=['Cash gap'])
        self.assertRaises(ValueError, self.execute)
        run = self.run_state()
        # Emulate a journal in which ordinary completion already advanced both stages.
        for stage in coordinator.STAGES:
            run['stages'][stage]['status'] = 'completed'
        with self.assertRaises(ValueError):
            work_supervisor.eligible(run, 'evidence_verifier')
        with self.assertRaises(ValueError):
            work_supervisor.check_assignment(run, 'evidence_verifier', 'fresh', 'c' * 64)

    def test_legacy_cancelled_claim_only_collects_late_evidence(self):
        import web_server as web
        from contextlib import closing
        import sqlite3
        self.pair()
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.execute)
        _, key = coordinator.status(self.client, self.id)
        # Reproduce a cancelled pre-fix journal in this disposable database only.
        with closing(sqlite3.connect(web.operational_db_path())) as db:
            data = json.loads(db.execute('SELECT data FROM work_review_runs WHERE id=?',
                                         (self.id,)).fetchone()[0])
            data.update(status='cancelled', finished_at=data['updated_at'])
            db.execute('UPDATE work_review_runs SET data=?, terminal=1 WHERE id=?',
                       (json.dumps(data), self.id))
            db.commit()
        self.assertEqual('collected', self.execute(reconcile=True)['status'])
        final = self.run_state()
        self.assertEqual('cancelled', final['status'])
        self.assertEqual('blocked', final['activities'][key]['status'])
        self.assertEqual(1, len(final['activities'][key]['artifacts']))
        self.assertFalse(final['supervision']['ready'])
        self.assertEqual(1, len(self.host.sent))

    def test_conflicting_start_survives_reconciliation(self):
        self.pair()
        started = self.host.started
        with patch.object(self.host, 'started', lambda t, i: dict(started(t, i), startedAt=777)):
            self.assertRaisesRegex(ValueError, 'Conflicting host observations', self.execute)
        self.assertRaisesRegex(ValueError, 'Conflicting host observations', self.execute, reconcile=True)
        self.assertEqual(1, len(self.host.sent))

    def test_placeholder_companions_rejected_before_review(self):
        with patch(__name__ + '.companions', return_value={
                name: dict(status='missing', reason='HOLD') for name in companions()}):
            self.pair()
        self.assertRaises(ValueError, self.execute)
        self.assertFalse(self.host.sent)

    def test_invalid_coverage_rejected_before_review(self):
        self.value['omission_auditor']['coverage'] = []
        self.pair()
        self.assertRaises(ValueError, self.execute)
        self.assertFalse(self.host.sent)
        self.assertFalse(self.run_state().get('research_claims'))

    def test_missing_finding_detail_before_review(self):
        self.value['assembler']['findings'] = [dict(id='f')]
        self.pair()
        self.assertRaises(ValueError, self.execute)
        self.assertFalse(self.host.sent)

    def test_failed_search_never_advances(self):
        self.pair()
        read = self.host.read
        def failed(thread):
            turn = read(thread)
            turn['items'][1].update(status='failed', error='unavailable')
            return turn
        with patch.object(self.host, 'read', failed):
            self.assertRaises(ValueError, self.execute)
        self.assertEqual('blocked', self.run_state()['presentation_status'])

    def test_contradictory_outcomes_never_advance(self):
        self.pair()
        def bad(answer):
            answer.update(companion_review='HOLD: unable to reconcile',
                          source_checks={'q3-release':'source unavailable'},
                          findings={'omission_auditor/warrants':'unresolved'})
        self.host.change = bad
        self.assertRaises(ValueError, self.execute)
        self.assertFalse(self.run_state()['supervision']['ready'])
    def test_collection_requires_real_bound_terminal_evidence(self):
        self.pair()
        self.host.lose_reply = True
        self.assertRaises(TimeoutError, self.execute)
        run, key = coordinator.status(self.client, self.id)
        wrong = run['stages']['omission_auditor']['output_bundle']['manifest']
        with self.assertRaises(controller.HTTPStatusError):
            self.update('activity', research_coordination=coordinator.VERSION, collect_only=True,
                        activity=dict(id=key, status='blocked', artifacts=[wrong]))
        self.assertRaises(controller.HTTPStatusError, self.update, 'cancel', reason='Unconfirmed')
        self.assertEqual('ready', self.execute(reconcile=True)['status'])

    def test_cancellation_inside_turn_and_newer_user_stop(self):
        self.pair()
        def cancel(answer):
            with self.assertRaises(controller.HTTPStatusError):
                self.update('cancel', reason='Pending live coordinator')
        self.host.change = cancel
        self.assertEqual('ready', self.execute()['status'])
        self.update('cancel', reason='Confirmed terminal')
        self.assertEqual('cancelled', self.run_state()['status'])
        self.assertFalse(self.run_state()['supervision']['ready'])

    def test_source_disposition_conflict(self):
        self.pair()
        self.host.change = lambda answer: answer['source_checks']['q3-release'].update(
            detail='Source unavailable')
        self.assertRaises(ValueError, self.execute)
        self.assertEqual('blocked', self.run_state()['presentation_status'])

    def test_cannot_use_unrelated_web_page(self):
        self.pair()
        read = self.host.read
        def unrelated(thread):
            turn = read(thread)
            turn['items'][1]['action']['url'] = 'https://example.com/other'
            return turn
        with patch.object(self.host, 'read', unrelated):
            self.assertRaises(ValueError, self.execute)
        self.assertFalse(self.run_state()['supervision']['ready'])


class ContractTests(unittest.TestCase):
    def test_history_limitations_require_nonblank_text_without_coercion(self):
        from subscription_research_checks import companion
        seed = dict(symbol='NVDA', as_of='2026-11-30')
        for name, doc in companions().items():
            for value in ('Two periods.', ['Two periods.'], ['  Short series. ', 'No annual data.']):
                with self.subTest(name=name, value=value):
                    history = dict(doc, limitations=value)
                    original = copy.deepcopy(history)
                    self.assertEqual({'q3-release'}, companion(name, history, seed))
                    self.assertEqual(original, history)
            for value in (None, '', ' \n', 1, False, {}, [], [''], ['Short.', None],
                          [True], [42], [['Nested']], [{'text': 'Short.'}], ['A', '\t', 'B']):
                with self.subTest(name=name, value=value):
                    with self.assertRaises(ValueError) as error:
                        companion(name, dict(doc, limitations=value), seed)
                    self.assertIn(name + '.limitations', str(error.exception))
            del doc['limitations']
            with self.assertRaises(ValueError) as error:
                companion(name, doc, seed)
            self.assertIn(name + '.limitations', str(error.exception))

    def test_history_rejects_bad_cash_math_wrong_units_and_placeholder_data(self):
        from subscription_research_checks import CASH, GROWTH, companion
        seed = dict(symbol='NVDA', as_of='2026-11-30')
        for name, changes in (
                (CASH, dict(unadjusted_fcf=31)), (CASH, dict(adjusted_fcf=30)),
                (CASH, dict(adjustments=[dict(amount=True, reason='Wrong numeric type')])),
                (CASH, dict(owner_cash_basis='')), (GROWTH, dict(units='')),
                (GROWTH, dict(source_id='')), (GROWTH, dict(value=float('inf'))),
                (GROWTH, dict(basis='derived'))):
            with self.subTest(name=name, changes=changes):
                doc = companions()[name]
                doc['rows'][0].update(changes)
                self.assertRaises(ValueError, companion, name, doc, seed)
        cash = companions()[CASH]
        cash['rows'][0].update(operating_cash_flow=0, investment=5,
                               unadjusted_fcf=-5, adjusted_fcf=-5, adjustments=[])
        self.assertEqual({'q3-release'}, companion(CASH, cash, seed))

    def test_audit_contract_before_and_after_discovery(self):
        from evidence_provenance import validate_audit_coverage
        audit = candidate()['omission_auditor']
        audit['coverage'][0]['source_ids'] = ['new-discovery']
        validate_audit_coverage(audit)
        self.assertRaises(ValueError, validate_audit_coverage, audit, {'q3-release'})
        validate_audit_coverage(audit, {'new-discovery', 'q3-release'})
        for change in (dict(detail=''), dict(source_ids=[]), dict(status='unknown'),
                       dict(topic=audit['coverage'][1]['topic'])):
            bad = copy.deepcopy(audit)
            bad['coverage'][0].update(change)
            self.assertRaises(ValueError, validate_audit_coverage, bad)

    def test_query_alone_or_failed_page_is_not_readback(self):
        from subscription_research_checks import opened_sources
        url = 'https://example.com/release'
        self.assertFalse(opened_sources([dict(type='webSearch', action=dict(type='search', query=url))]))
        page = dict(type='webSearch', action=dict(type='findInPage', url=url))
        self.assertEqual({url}, opened_sources([page]))
        for change in (dict(status='failed'), dict(error='No access'), dict(action=None)):
            self.assertRaises(ValueError, opened_sources, [dict(page, **change)])

    def test_explicit_discrepancies_and_treatment(self):
        from subscription_research_checks import disposition
        item = dict(issue='Earlier figures were unverified', status='resolved',
                    treatment='Rechecked cash against the amended table on page 2.')
        row = dict(status='supported', detail='No unresolved gaps.', discrepancies=[item])
        disposition(row, 'supported', 'detail')
        for change in (dict(status='open'), dict(treatment=''), dict(treatment='Could not verify'),
                       dict(status='resolved', outstanding=True)):
            with self.subTest(change=change):
                self.assertRaises(ValueError, disposition, dict(row, discrepancies=[dict(item, **change)]),
                                  'supported', 'detail')
        self.assertRaises(ValueError, disposition, dict(status='supported', detail='Checked'),
                          'supported', 'detail')

    def test_corrected_verifier_requires_the_explicit_successor(self):
        from work_supervisor import check_reconciled_candidate, canonical_hash
        prior, changed = dict(value=1), dict(value=2)
        run = dict(research_claims={'key': {}}, activities={
            'key': dict(status='completed', artifacts=['result', 'original', 'proof'])})
        def read(pin):
            return json.dumps({'original': prior, 'successor': changed}[pin]).encode()
        check_reconciled_candidate(run, prior, read)
        self.assertRaises(ValueError, check_reconciled_candidate, run, changed, read)
        cycle = dict(status='verifying', proposed_candidate='successor',
                     new_input_hash=canonical_hash(changed))
        run.update(evidence_correction=dict(cycles=[cycle]))
        check_reconciled_candidate(run, changed, read)
        self.assertRaises(ValueError, check_reconciled_candidate, run, prior, read)
        cycle['new_input_hash'] = canonical_hash(prior)
        self.assertRaises(ValueError, check_reconciled_candidate, run, changed, read)

    def test_structured_outcomes_fail_closed(self):
        from subscription_research_checks import disposition
        for row in (dict(status='hold', detail='Requires additional evidence'),
                    dict(status='addressed', detail='Unresolved'),
                    dict(status='addressed', detail='Reviewed', outstanding=['discrepancy'])):
            self.assertRaises(ValueError, disposition, row, 'addressed', 'detail')

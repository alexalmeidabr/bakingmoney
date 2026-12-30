"""Private draft diagnostics. Synthetic host traffic and disposable databases only."""
from copy import deepcopy
import io
import json
from pathlib import Path
import queue
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from review_drafts import (author_check, feedback, private_draft_report, check_scenario,
                           VARIABLE_ROLES, MAX_CHECKS)
from review_preparation import write_once
from review_presentation import resolution_route
from subscription_research_checks import disposition, OutcomeConflict
from tools.subscription_drafts import TOOL, DraftSession, read_activity
from tools.subscription_host import CodexHost
from work_supervisor import controller_answers
import test_subscription_research as research


def request(draft, index=1, **changes):
    p = dict(threadId='thread', turnId='turn', callId=f'call-{index}', namespace=None,
             tool=TOOL, arguments=dict(draft=draft))
    p.update(changes)
    return dict(method='item/tool/call', id=index, params=p)


def tool_item(session, thread, turn, text, n):
    msg = request(text, n, threadId=thread, turnId=turn)
    reply = session.reply(msg, thread, turn)['result']
    return dict(type='dynamicToolCall', id=msg['params']['callId'], tool=TOOL, namespace=None,
                arguments=msg['params']['arguments'], status='completed', **reply)


def checked_author(stage, common, value):
    body = dict(binding=dict(stage=stage, agent_id='a', input_hash='hash'),
                outputs=[dict(path='a.json', kind='output')], assignment={},
                role_input=dict(path='input'), documents=dict(input=json.dumps(common)))
    check = author_check(body, [dict(path='a.json', format='json')])
    return feedback(check, json.dumps({'a.json': json.dumps(value)}), 2)


class DraftTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_synthetic_funding_and_dilution_limitations(self):
        # Original two rejected finding explanations from the PR 173 synthetic exercise.
        for detail in (
            'Preserve closing cash, debt and their arithmetic differences. Flag unavailable restriction, '
            'maturity, refinancing, minimum liquidity and exercise information. Do not assume distributable '
            'surplus, warrant proceeds or a financed repayment schedule.',
            'Retain 10 million basic shares and 11 million maximum shares. The additional 1 million warrant '
            'shares represent 10% of basic shares and are included once. Previously issued equity service '
            'cost is a separate historical economic charge. Exercise terms, proceeds and a weighted-average '
            'diluted EPS denominator are unavailable.'):
            def invoke(text):
                disposition(dict(status='addressed', discrepancies=[], detail=text),
                            'addressed', 'detail', disclosure=True)
            invoke(detail)
            for extra in (' Source unavailable.', ' The claim is unsupported.', ' Unresolved cash.',
                          ' Hold.', ' Failed to reconcile.', ' The filing contradicts this.'):
                self.assertRaises(OutcomeConflict, invoke, detail + extra)
            self.assertRaises(OutcomeConflict, disposition, dict(status='supported', detail=detail,
                              discrepancies=[]), 'supported', 'detail')
        for text in ('Exercise terms are unavailable.', 'Funding evidence unavailable.',
                     'Proof of debt maturity is unavailable.',
                     'Debt maturities are unavailable to verify the cash bridge.'):
            self.assertRaises(OutcomeConflict, invoke, text)

    def test_bad_tool_binding_id_duplicate_and_over_budget(self):
        checks = []
        session = DraftSession(self.root, 'key', checks.append)
        for kwargs in (dict(threadId='other'), dict(turnId='other'), dict(tool='shell'),
                       dict(namespace='external'), dict(arguments=dict(path='file')), dict(callId='')):
            self.assertRaises(RuntimeError, session.reply, request('text', **kwargs), 'thread', 'turn')
        for n in range(1, MAX_CHECKS+1):
            session.reply(request('text', n), 'thread', 'turn')
        self.assertRaises(RuntimeError, session.reply, request('text'), 'thread', 'turn')
        self.assertFalse(session.reply(request('again', 4), 'thread', 'turn')['result']['success'])
        self.assertEqual(checks, ['text'] * MAX_CHECKS)

    def test_budget_exhaustion_and_objection_are_distinct(self):
        def fail(text):
            raise ValueError('Check amount')
        def hold(text):
            from subscription_evidence import AnalyticalHold
            raise AnalyticalHold('Missing support')
        self.assertEqual(feedback(fail, '{}', 0)['status'], 'exhausted')
        session = DraftSession(self.root, 'key', hold)
        call = tool_item(session, 'thread', 'turn', 'HOLD disputed evidence', 1)
        self.assertEqual(json.loads(call['contentItems'][0]['text'])['status'], 'preserve_objection')
        self.assertFalse(session.reply(request('again', 2), 'thread', 'turn')['result']['success'])

    def test_final_cannot_silently_discard_negative_draft(self):
        from subscription_evidence import AnalyticalHold, output_texts
        from subscription_research import coordinator_answer
        verdict = json.dumps({'a.json': '{"outcome":"rejected"}'})
        def hold(text):
            raise AnalyticalHold('Rejected')
        key = 'sub-' + 'a' * 64
        session = DraftSession(self.root, key, hold)
        call = tool_item(session, 'thread', 'turn', verdict, 1)
        clean, audit = read_activity(self.root, key, 'thread', dict(id='turn', items=[call]))
        self.assertTrue(clean)
        audit.update(binding=dict(agent_id='thread'), prompt_sha256=key[4:], turn_id='turn')
        opts = dict(outputs=[dict(path='a.json')], formats=[dict(path='a.json', format='json')], audit=audit)
        self.assertEqual(output_texts([verdict], **opts), json.loads(verdict))
        self.assertRaises(AnalyticalHold, output_texts, ['{"a.json":"{}"}'], **opts)
        def fail(text):
            raise ValueError('bad draft')
        session = DraftSession(self.root, 'pair', fail)
        calls = [tool_item(session, 'thread', 'turn', 'bad', n) for n in range(1, MAX_CHECKS+1)]
        clean, audit = read_activity(self.root, 'pair', 'thread', dict(id='turn', items=calls))
        self.assertTrue(clean)
        audit.update(pair_id='pair', thread='thread', turn=dict(id='turn'))
        self.assertRaisesRegex(AnalyticalHold, 'exhausted', output_texts, [verdict], outputs=opts['outputs'],
                               formats=opts['formats'], audit=audit)
        ready = dict(decision='ready', pair_id='key', reading_complete=True, outstanding=[],
                     claims=[], findings={}, companion_review={}, source_checks={}, core_evidence_pack={},
                     source_manifest=[])
        for messages in ([json.dumps(ready)], ['{'], []):
            self.assertRaisesRegex(AnalyticalHold, 'exhausted', coordinator_answer,
                                   dict(audit, clean=True, messages=messages))

    def test_refused_extra_calls_keep_the_objection_and_cannot_grant_a_check(self):
        from subscription_evidence import AnalyticalHold, draft_blocker, MalformedOutput
        def hold(draft):
            raise AnalyticalHold('Missing support')
        session = DraftSession(self.root, 'pair', hold)
        calls = [tool_item(session, 'thread', 'turn', 'HOLD', n) for n in (1, 2)]
        self.assertFalse(calls[-1]['success'])
        self.assertEqual(len(session.ids), 1)
        clean, audit = read_activity(self.root, 'pair', 'thread', dict(id='turn', items=calls))
        self.assertTrue(clean)
        audit.update(pair_id='pair', thread='thread', turn=dict(id='turn'))
        self.assertIn('Unresolved objection', draft_blocker(audit, '{}'))
        for change in (dict(turn={}), dict(thread=None), dict(binding={})):
            self.assertRaises(MalformedOutput, draft_blocker, dict(audit, **change), '{}')
        for field in ('key', 'thread', 'turn', 'version', 'content', 'arguments'):
            with self.subTest(field=field):
                other = deepcopy(audit)
                other['draft_checks'][0][field] = [] if field == 'content' else 'foreign'
                self.assertRaises(MalformedOutput, draft_blocker, other, '{}')
        for change in (dict(success=True), dict(contentItems=[]), dict(id=calls[0]['id']), dict(tool='other')):
            items = [calls[0],dict(calls[1], **change)]
            self.assertFalse(read_activity(self.root, 'pair', 'thread', dict(id='turn', items=items))[0])

    def test_unsupported_version_and_legacy_turn_cannot_invoke_checker(self):
        from tools.subscription_drafts import require_version
        self.assertRaises(ValueError, require_version, {'supervision': {'draft_checks':'unknown'}})
        host = CodexHost()
        self.addCleanup(host.close)
        host.messages = queue.Queue()
        host.pending = []
        host.messages.put(request('{}'))
        self.assertRaisesRegex(RuntimeError, 'No permissions', host.wait, 'thread', 'turn')

    def test_fresh_thread_advertises_exactly_one_private_tool_only_on_opt_in(self):
        for enabled in (False, True):
            host = CodexHost(resolve_drafts=enabled)
            self.addCleanup(host.close)
            ready = dict(sandbox=dict(type='readOnly', networkAccess=False), approvalPolicy='never',
                         modelProvider='openai', model='synthetic',
                         thread=dict(id='thread', turns=[], ephemeral=False))
            with patch.object(host, 'send', return_value=ready) as rpc, patch('tools.subscription_host.profile_home'):
                host._empty_thread('synthetic')
            params = rpc.call_args.args[1]
            self.assertEqual([r['name'] for r in params.get('dynamicTools', [])], [TOOL] if enabled else [])
            self.assertEqual(params['approvalPolicy'], 'never')
            self.assertEqual(params['sandbox'], 'read-only')

    def test_only_confirmed_page_opens_in_current_turn_count_for_hints(self):
        opened = set()
        session = DraftSession(self.root, 'key', json.loads, opened=opened)
        item = dict(type='webSearch', action=dict(type='openPage', url='https://example.com/filing'))
        params = dict(threadId='t', turnId='u', item=item)
        for override in (dict(turnId='peer'), dict(threadId='peer'), dict(item=dict(item, status='failed')),
                         dict(item=dict(item, action=dict(type='search', query='filing')))):
            session.observe(dict(params, **override), 't', 'u')
        self.assertFalse(opened)
        session.observe(params, 't', 'u')
        self.assertEqual(opened, {'https://example.com/filing'})

    def test_stdio_one_turn_and_denied_permissions(self):
        host = CodexHost(resolve_drafts=True)
        self.addCleanup(host.close)
        host.messages = queue.Queue()
        host.pending = []
        host.drafts = DraftSession(self.root, 'key', json.loads)
        stream = io.BytesIO()
        with patch.object(host, 'child', SimpleNamespace(stdin=stream), create=True):
            for msg in [request('{'), request('{}', 2),
                        dict(method='turn/completed', params=dict(threadId='thread',
                            turn=dict(status='completed', id='turn')))]:
                host.messages.put(msg)
            self.assertEqual(host.wait('thread', 'turn'), 'completed')
            replies = [json.loads(v) for v in stream.getvalue().splitlines()]
            self.assertEqual([json.loads(r['result']['contentItems'][0]['text'])['status']
                              for r in replies], ['revise', 'checked'])
            self.assertTrue(all(set(r) == {'id', 'result'} for r in replies))
            host.messages.put(dict(request('{}'), method='item/permissions/requestApproval'))
            self.assertRaises(RuntimeError, host.wait, 'thread', 'turn')

    def test_readback_and_peer_protection(self):
        session = DraftSession(self.root, 'key', json.loads)
        msg = json.dumps({'review.json':'{"old":"private"}'})
        item = tool_item(session, 'thread', 'turn', msg, 1)
        turn = dict(id='turn', items=[item])
        clean, audit = read_activity(self.root, 'key', 'thread', turn)
        self.assertTrue(clean)
        texts = list(controller_answers(json.dumps(dict(messages=['final'], **audit)).encode(),
                                        [dict(path='review.json')]))
        self.assertIn('{"old":"private"}', texts)
        from review_runs import RunConflict
        with self.assertRaises(RunConflict):
            list(controller_answers(b'{"messages":[],"draft_checks":null}', []))
        for change in (dict(id='other'), dict(tool='shell'), dict(contentItems=[]), dict(status='failed'),
                       dict(arguments=dict(draft='changed'))):
            self.assertFalse(read_activity(self.root, 'key', 'thread',
                             dict(turn, items=[dict(item, **change)]))[0])
        self.assertFalse(read_activity(self.root, 'key', 'other', turn)[0])
        self.assertFalse(read_activity(self.root, 'key', 'thread', dict(turn, items=[]))[0])
        self.assertFalse(read_activity(self.root, 'other', 'thread', turn)[0])

    def test_verifier_preserves_negative_and_checks_paths(self):
        common = dict(claims=[dict(path='/a')])
        def result(**fields):
            return checked_author('evidence_verifier', common, fields)['status']
        self.assertEqual(result(outcome='rejected'), 'preserve_objection')
        self.assertEqual(result(binding=dict(stage='foreign'), outcome='rejected'), 'preserve_objection')
        self.assertEqual(result(output=dict(remaining_evidence_sufficient=False)), 'preserve_objection')
        self.assertEqual(result(material_change=True, outcome='accepted'), 'preserve_objection')
        self.assertEqual(result(checks=[None, dict(status='uncertain')]), 'preserve_objection')
        self.assertEqual(result(checks=[dict(path='/a',status='unsupported')]), 'preserve_objection')
        self.assertEqual(result(correction_requests=[dict(path='/a')]), 'preserve_objection')
        self.assertEqual(result(checks=[]), 'revise')
        self.assertEqual(result(checks=[dict(path='/a',status='supported',detail='Source table')]), 'checked')

    def test_variable_feedback_preserves_role_and_predecessors(self):
        common = dict(variables=[dict(source_variable_id=7)])
        for stage, role in VARIABLE_ROLES.items():
            value = dict(role=role, run_id='a', input_hash='hash', blind_first_pass=True,
                         records=[dict(source_variable_id=7, reasoning='Independent', proposed_importance=7,
                                       value_bridge='Operating margin', proposed_confidence=5.1,
                                       evidence_for=[], evidence_against=[])])
            self.assertEqual(checked_author(stage, common, value)['status'], 'checked')
            value['records'][0]['source_variable_id'] = 8
            self.assertEqual(checked_author(stage, common, value)['status'], 'revise')

    def test_routes_only_from_journal_state(self):
        cycle = dict(blocker_id='b', status='queued')
        blocker = dict(id='b', category='analytical_validation')
        self.assertEqual(resolution_route({}, blocker, cycle)[0], 'upstream_correction')
        self.assertEqual(resolution_route({}, blocker, dict(cycle, status='verifying'))[0], 'revalidate')
        self.assertEqual(resolution_route({}, dict(blocker, id='other'), cycle)[0], 'adjudicate')
        self.assertEqual(resolution_route({}, dict(blocker, category='host_uncertain'), cycle)[0], 'reconcile_host')
        self.assertEqual(resolution_route(dict(evidence_correction=dict(escalation=True)),
                                          blocker, cycle)[0], 'escalate')

    def test_scenario_checks_match_submission_and_allow_distinct_financing_sources(self):
        import test_agent_scenario_submission as submission
        from agentic_review_provenance import canonical_hash
        from economic_assets_test_support import upgrade
        from web_server import validate_scenario_output
        fixture = submission.AgentScenarioSubmissionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        payload = upgrade(fixture.v2_payload(), fixture.conn)
        review = payload['economic_review']
        model = review['scenario_models'][0]
        record = payload['scenario_runs'][0]
        identity = dict(agent_id=model['run_id'], symbol='TEST')
        common = dict(asset_inventory=review['asset_inventory'])
        model['scenarios'][0]['years'][0]['asset_flows'][0]['source_ids'] = ['second-filing']
        self.assertIn('Source manifest unavailable', check_scenario(record, model, identity, common))
        common['source_manifest'] = deepcopy(payload['evidence_provenance']['source_manifest'])
        self.assertRaisesRegex(ValueError, 'accessible evidence', check_scenario, record, model, identity, common)
        common['source_manifest'].append(dict(status='accessible', source_id='second-filing'))
        check_scenario(record, model, identity, common)
        for override in (dict(probability=-1), dict(probability=900), dict(name='Unknown'),
                         dict(price_low=-1), dict(price_high=0)):
            raw = deepcopy(record)
            raw['scenarios'][0].update(override)
            validation = validate_scenario_output(raw, 'TEST')
            self.assertFalse(validation['ok'])
            self.assertRaisesRegex(ValueError, validation['reason'], check_scenario, raw,
                                   dict(model, run_hash=canonical_hash(raw)), identity, common)
        self.assertRaisesRegex(ValueError, 'symbol', check_scenario, dict(record, symbol='OTHER'),
                               model, identity, common)

    def test_lead_and_challenger_on_pinned_drafts(self):
        import test_agent_scenario_submission as submission
        fixture = submission.AgentScenarioSubmissionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        payload = fixture.v2_payload()
        review = deepcopy(payload['economic_review'])
        draft = review.pop('challenge')
        data = dict(economic_review=review, source_manifest=payload['evidence_provenance']['source_manifest'])
        plan = dict(role='economic_challenger', input=write_once(self.root, 'in.json', data),
                    draft=write_once(self.root, 'check.json', draft))
        self.assertEqual(private_draft_report(self.root, plan)['feedback']['status'], 'checked')
        draft.update(unresolved_material_count=1)
        plan['draft'] = write_once(self.root, 'issue.json', draft)
        self.assertEqual(private_draft_report(self.root, plan)['feedback']['status'], 'preserve_objection')
        lead = payload['review_provenance']['lead']
        frozen = dict(key_variables=payload['key_variables'], removed_variables=payload.get('removed_variables', []))
        plan = dict(role='lead', input=write_once(self.root, 'blind.json', dict(variables=lead['decisions'])),
                    draft=write_once(self.root, 'lead.json', dict(frozen, lead=lead)))
        self.assertEqual(private_draft_report(self.root, plan)['feedback']['status'], 'checked')
        plan['draft']['bytes'] += 1
        self.assertRaises(ValueError, private_draft_report, self.root, plan)
        for raw, model in zip(payload['scenario_runs'], review['scenario_models']):
            identity = dict(agent_id=model['run_id'])
            check_scenario(raw, model, identity, {})
            model['scenarios'][0]['years'][0]['cash_close'] += 10
            self.assertRaises(ValueError, check_scenario, raw, model, identity, {})


class Integration(unittest.TestCase):
    def test_lost_reply_and_exhausted_draft_cannot_publish_or_trigger_another_turn(self):
        fixture = research.ResearchTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        host = research.ResearchHost(fixture.value)
        host.resolve_drafts = True
        stage = 'evidence_assembler'

        def wait(thread, turn):
            items = host.threads[thread]['items']
            for n in range(1, MAX_CHECKS + 1):
                items.insert(-1, tool_item(host.drafts, thread, turn, '{}', n))
            items.insert(-1, tool_item(host.drafts, thread, turn, '{}', MAX_CHECKS + 1))
            raise TimeoutError('Lost response')

        host.wait = wait
        self.assertRaises(TimeoutError, research.controller.launch, fixture.client, host,
                          fixture.files.root, fixture.prepare(stage))
        for _ in range(2):
            self.assertRaisesRegex(ValueError, 'exhausted', research.controller.reconcile,
                                   fixture.client, host, fixture.files.root, fixture.id, stage)
        run = fixture.run_state()
        state = run['stages'][stage]
        self.assertEqual(len(host.sent), 1)
        self.assertEqual(state['execution_attempts'], 1)
        self.assertNotIn('output_bundle', state)
        self.assertEqual(state['status'], 'blocked')
        self.assertEqual(state['failure']['kind'], 'analytical_validation')

    def test_draft_repair_then_handoff_preserves_three_turns_and_verifier_gate(self):
        fixture = research.ResearchTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        for stage in ('evidence_assembler', 'omission_auditor', 'coordinator'):
            host = fixture.host if stage == 'coordinator' else research.ResearchHost(fixture.value)
            host.resolve_drafts = True

            def wait(thread, turn):
                items = host.threads[thread]['items']
                final = items[-1]['text']
                bad = json.loads(final)
                if stage == 'coordinator':
                    bad['source_checks']['q3-release']['detail'] = 'Source unavailable'
                elif stage == 'evidence_assembler':
                    cash = json.loads(bad['cash_reconciliation.json'])
                    cash['rows'][0]['adjusted_fcf'] = 1
                    bad['cash_reconciliation.json'] = json.dumps(cash)
                else:
                    bad.clear()
                for n, text in enumerate([json.dumps(bad), final], 1):
                    call = tool_item(host.drafts, thread, turn, text, n)
                    outcome = json.loads(call['contentItems'][0]['text'])
                    self.assertEqual(outcome['status'], 'revise' if n == 1 else 'checked', outcome)
                    if stage == 'coordinator' and n == 2:
                        self.assertIn('source_manifest indexes [0]', outcome['guidance'])
                    if stage != 'coordinator' and n == 1:
                        self.assertIn('Resolving identified draft issues', fixture.run_state()['stages'][stage]['message'])
                    items.insert(-1, call)
                return 'completed'

            host.wait = wait
            if stage == 'coordinator':
                self.assertEqual(fixture.execute()['status'], 'ready')
            else:
                research.controller.launch(fixture.client, host, fixture.files.root, fixture.prepare(stage))
                research.controller.reconcile(fixture.client, host, fixture.files.root, fixture.id, stage)
            self.assertEqual(len(host.sent), 1)
        run = fixture.run_state()
        self.assertEqual(run['supervision']['author_executions'], 2)
        self.assertEqual(run['presentation_status'], 'awaiting_verifier')
        self.assertEqual(run['stages']['evidence_verifier']['status'], 'pending')
        self.assertFalse(run['save_required'])

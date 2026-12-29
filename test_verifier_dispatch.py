"""Synthetic supervised journal reproducing the SPCX r31 sequence. No live data."""
import json
import unittest
from copy import deepcopy
from pathlib import Path

from review_recovery import binding


class VerifierDispatchTests(unittest.TestCase):
    def setUp(self):
        from test_work_supervisor import WorkSupervisorTests
        self.t = WorkSupervisorTests()
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()
        self.t.correct_evidence = self.flow
        self.path = '/reporting_context/material_facts/0'

    def pin(self, name, data):
        return self.t.put(name + '.json', json.dumps(data).encode())

    def policies(self):
        import review_continuation as co
        import review_correction as cr
        t = self.t
        t.apply('adopt_recovery_policy', policy_version=co.VERSION, reason='Classify finding',
                document=t.put('continuation.md', co.policy_document()))
        t.apply('adopt_evidence_correction', policy_version=cr.VERSION, coordinator_id='lead',
                reason='Bounded correction', document=t.put('correction.md', cr.policy_document()))

    def adopt(self):
        doc = Path(__file__).parent / 'docs' / 'verifier-dispatch.md'
        return self.t.apply('adopt_verifier_dispatch', policy_version='review_verifier_dispatch_v1',
                            document=self.t.put('verifier-dispatch.md', doc.read_bytes()),
                            reason='Require immutable captures and an independent reassessment')

    def start(self, name, agent, data, **extra):
        t = self.t
        t.inp = self.pin(name + '-input', data)
        event = dict(t.prepare(), agent_id=agent, outputs=[
            dict(path=name+'.json', kind='output'), dict(path=name+'-note.json', kind='handoff')], **extra)
        if 'source_captures' in extra:
            event['dependencies'].extend(extra['source_captures'])
        state = t.store.update('run', event)['stages'][t.stage]
        return binding(t.apply('activate', lease_id=state['lease_id'], activation_id=name), t.stage)

    def checkpoint(self, name, identity, report):
        files = [self.pin(name, report), self.pin(name+'-note', dict(name=name))]
        self.t.apply('checkpoint_assignment', files=files, lease_id=identity['lease_id'])
        return files

    def begin(self, candidate, verifier):
        t = self.t
        t.stage = 'evidence_verifier'
        prior = deepcopy(candidate)
        text = 'Revenue grew sequentially.'
        prior['core_evidence_pack']['reporting_context']['material_facts'][0] = text
        next(row for row in prior['claims'] if row['path'] == self.path)['text'] = text
        self.original = self.start('initial', 'first-verifier', prior)
        checks = deepcopy(verifier['output']['checks'])
        next(row for row in checks if row['path'] == self.path).update(
            status='unsupported', detail='No sequential comparison')
        report = dict(checks=checks, findings=[dict(id='V01', detail='Comparison unsupported')])
        report.update(getattr(self, 'bad_identity', {}))
        files = self.checkpoint('initial', self.original, report)
        self.policies()
        lease = self.original['lease_id']
        t.apply('classify_blocker', lease_id=lease, blocker=dict(
            id='prior', category='analytical_validation', owner='lead', reason='V01 comparison',
            remediation='Correct wording', completion_criteria='Independent review', evidence=[files[0]]))
        self.finding = dict(lease_id=lease, candidate=t.inp, report=files[0], coordinator_id='lead',
                            path=self.path, finding_id='V01')
        self.source = dict(source_id='q3-release', document_id='issuer-q3-2026',
                           url='https://example.com/release', text='Revenue grew year over year.')

    def flow(self, candidate, verifier, assessment):
        self.begin(candidate, verifier)
        t = self.t
        self.adopt()
        capture = self.pin('later', self.source)
        event = t.event('verification_finding', **self.finding, source_capture=capture, linked_blocker_id='prior')
        r = t.store.update('run', event)
        cycle, = r['evidence_correction']['cycles']
        self.assertEqual(t.store.update('run', event)['revision'], r['revision'])
        self.assertIsNone(cycle['original_report_binding'])
        self.assertEqual(cycle['original_binding'], self.original)
        self.assertEqual(r['blockers']['prior']['status'], 'open')
        manifest = self.pin('wording-change', dict(version='review_evidence_correction_candidate_v1',
            run_id=r['id'], base_version_id=1, input_hashes=r['input_hashes'], correction_id=cycle['id'],
            candidate=self.pin('corrected', candidate), mode='wording', rationale='Remove comparison',
            sources=[capture], gap=None))
        args = dict(correction_id=cycle['id'], manifest=manifest)
        with self.assertRaisesRegex(ValueError, 'assessment'):
            t.apply('resolve_blocker', blocker_id='prior', reason='Not reviewed', evidence=[capture])
        with self.assertRaisesRegex(ValueError, 'host|stop'):
            t.apply('correction_candidate', **args)
        stop = dict(receipt_source='host_controller', binding=self.original,
                    host_agent_id=self.original['agent_id'], state='stopped', host_event_id='stop-1',
                    activation_id='initial')
        for i, patch in enumerate([dict(state='running'), dict(binding=dict(self.original, attempt=True)),
                                   dict(receipt_source='coordinator_observation'), dict(activation_id='other')]):
            with self.assertRaises(ValueError):
                t.apply('correction_candidate', **args, host_stops={t.stage:self.pin('bad'+str(i),dict(stop, **patch))})
        proof = self.pin('stop', stop)
        if getattr(self, 'observed', False):
            t.store.operator_decision('run', t.event('observe_terminal', operator='fixture',
                                                      proof=proof, reason='Trusted recorded result'))
            t.apply('correction_candidate', **args)
        else:
            t.apply('correction_candidate', **args, host_stops={t.stage:proof})
        with self.assertRaises(ValueError):
            self.start('reused', 'first-verifier', candidate)
        fresh = self.start('fresh', verifier['run_id'], candidate)
        r = t.get()
        self.assertIn(capture, r['stages'][t.stage]['output_contract']['dependencies'])
        self.assertEqual(r['stages'][t.stage]['execution_attempts'], 2)
        self.assertEqual(r['stages']['evidence_assembler']['attempt'], 1)
        self.assertEqual(r['stages']['omission_auditor']['attempt'], 1)
        result = dict(version='review_evidence_correction_assessment_v1', binding=fresh,
                      correction_id=cycle['id'], input_hash=fresh['input_hash'], outcome='accepted',
                      material_change=False, contrary_evidence_removed=False,
                      remaining_evidence_sufficient=True, affected_conclusions_supported=True,
                      rationale='Checked every claim and underlying source independently',
                      checks=verifier['output']['checks'], verified_source_capture=capture)
        if assessment:
            result.update(assessment)
        files = self.checkpoint('fresh', fresh, result)
        r = t.apply('correction_verification', correction_id=cycle['id'], assessment=files[0])
        if assessment:
            return r
        self.assertEqual(r['evidence_correction']['cycles'][0]['status'], 'accepted')
        self.assertEqual(r['blockers']['prior']['status'], 'open')
        with self.assertRaisesRegex(ValueError, 'assessment'):
            t.apply('resolve_blocker', blocker_id='prior', reason='Incorrect record', evidence=[capture])
        t.apply('resolve_blocker', blocker_id='prior', reason='Independent reassessment supports corrected wording',
                evidence=[files[0]])
        verifier['output']['verified_source_capture'] = capture
        t.apply('complete', lease_id=fresh['lease_id'], artifacts=files)

    def test_flat_intake_preserves_original(self):
        def intake(candidate, verifier, assessment):
            self.begin(candidate, verifier)
            r = self.t.apply('verification_finding', **self.finding)
            cycle, = r['evidence_correction']['cycles']
            self.assertIsNone(cycle['original_report_binding'])
            self.assertEqual(cycle['original_binding'], self.original)
        self.t.correct_evidence = intake
        self.t.setup_proposal(save=False, correction=True, evidence_only=True)

    def test_read_only_repair_through_five_authors(self):
        self.t.setup_proposal(save=False, correction=True)
        self.assertFalse(self.t.get()['save_required'])
        self.assertEqual(self.t.get()['status'], 'completed')
        self.assertEqual(self.t.get()['stages']['scenario_validation']['status'], 'completed')
        self.assertEqual(self.t.get()['stages']['save']['attempt'], 0)
        for suffix in 'abcde':
            self.assertEqual(self.t.get()['stages']['scenario_'+suffix]['status'], 'completed')

    def test_unverified_supplement_remains_held(self):
        r = self.t.setup_proposal(save=False, correction=True, assessment=dict(verified_source_capture=None))
        self.assertEqual(r['evidence_correction']['cycles'][0]['status'], 'held')
        self.assertEqual(r['blockers']['prior']['status'], 'open')

    def test_host_hold_before_flat_intake_keeps_the_same_cycle(self):
        def attempt(candidate, verifier, assessment):
            self.begin(candidate, verifier)
            t = self.t
            self.adopt()
            capture = self.pin('later', self.source)
            t.apply('classify_blocker', lease_id=self.original['lease_id'], blocker=dict(
                id='host', category='host_uncertain', owner='lead', reason='Host lost',
                remediation='Reconcile', completion_criteria='Observed', evidence=[self.finding['report']]))
            held = t.apply('verification_finding', **self.finding, source_capture=capture, linked_blocker_id='prior')
            cycle, = held['evidence_correction']['cycles']
            self.assertEqual(cycle['status'], 'held')
            r = t.apply('resolve_blocker', blocker_id='host', reason='Observed terminal result',
                        evidence=[self.pin('controller', dict(binding=self.original, state='stopped',
                        host_agent_id=self.original['agent_id'], activation_id='initial',
                        host_event_id='observed', receipt_source='host_controller'))])
            resumed, = r['evidence_correction']['cycles']
            self.assertEqual((resumed['status'], resumed['id']), ('queued', cycle['id']))
            self.assertEqual(r['blockers']['prior']['status'], 'open')
            self.assertEqual(r['stages'][t.stage]['execution_attempts'], 1)
        self.t.correct_evidence = attempt
        self.t.setup_proposal(save=False, correction=True, evidence_only=True)

    def test_existing_locally_verified_terminal_record_is_rechecked(self):
        self.observed = True
        self.t.setup_proposal(save=False, correction=True, evidence_only=True)
        r = self.t.get()
        self.assertEqual(r['stages']['evidence_verifier']['status'], 'completed')
        self.assertEqual(r['supervision']['author_executions'], 4)

    def test_wrong_document_inventory_and_unlinked_blocker_are_rejected(self):
        def attempt(candidate, verifier, assessment):
            self.begin(candidate, verifier)
            t = self.t
            capture = self.pin('late', self.source)
            args = dict(self.finding, source_capture=capture, linked_blocker_id='prior')
            with self.assertRaisesRegex(ValueError, 'adoption'):
                t.apply('verification_finding', **args)
            r = self.adopt()
            invalid = [dict(document_id='other'), dict(url='https://example.com/other'),
                       dict(text='  '), dict(source_id='other'), dict(text=self.source['url']),
                       dict(text=json.dumps(candidate['research_input'])),
                       dict(text=json.dumps(candidate['core_evidence_pack']))]
            for i, patch in enumerate(invalid):
                pin = self.pin('wrong'+str(i), dict(self.source, **patch))
                with self.subTest(patch=i), self.assertRaises(ValueError):
                    t.apply('verification_finding', **dict(args, source_capture=pin))
            for change in (dict(linked_blocker_id='different'), dict(source_capture=self.finding['report']),
                           dict(report=self.finding['candidate']), dict(lease_id='other')):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    t.apply('verification_finding', **dict(args, **change))
            self.assertEqual(t.get()['revision'], r['revision'])
            self.assertEqual(t.get()['evidence_correction']['cycles'], [])
        self.t.correct_evidence = attempt
        self.t.setup_proposal(save=False, correction=True, evidence_only=True)

    def test_cannot_opt_in_blocked_save_enabled_review(self):
        def attempt(candidate, verifier, assessment):
            self.begin(candidate, verifier)
            with self.assertRaisesRegex(ValueError, 'read-only'):
                self.adopt()
        self.t.correct_evidence = attempt
        self.t.setup_proposal(save=True, correction=True, evidence_only=True)

    def test_conflicting_flat_identity_is_never_filled_in(self):
        self.bad_identity = dict(input_hash='0'*64)
        with self.assertRaisesRegex(ValueError, 'current invocation'):
            self.test_flat_intake_preserves_original()
        self.assertEqual(self.t.get()['evidence_correction']['cycles'], [])

    def test_dispatch_requires_verified_receipts_before_reservation(self):
        def prepare(candidate, verifier, assessment):
            t = self.t
            t.stage = 'evidence_verifier'
            self.policies()
            with self.assertRaisesRegex(ValueError, 'policy'):
                t.apply('adopt_verifier_dispatch', policy_version='review_verifier_dispatch_v1',
                        document=t.put('bad.md', b'not a policy'), reason='Fixture')
            r = self.adopt()
            capture = self.pin('release', dict(source_id='q3-release', document_id='issuer-q3-2026',
                url='https://example.com/release', text='Revenue grew year over year.'))
            with self.assertRaises(ValueError):
                self.start('missing', 'first', candidate)
            with self.assertRaises(ValueError):
                self.start('inventory', 'first', candidate, source_captures=[self.pin('seed',candidate['research_input'])])
            with self.assertRaisesRegex(ValueError, 'dependencies'):
                t.store.update('run', dict(t.prepare(), source_captures=[capture]))
            self.assertEqual(t.get()['revision'], r['revision'])
            self.assertEqual(t.get()['stages'][t.stage]['attempt'], 0)
            identity = self.start('good', 'first', candidate, source_captures=[capture])
            state = t.get()['stages'][t.stage]
            self.assertEqual(state['package']['source_captures'], {'q3-release':capture})
            self.assertEqual(state['output_contract']['binding'], identity)
            self.assertIn(capture, state['output_contract']['dependencies'])
        self.t.correct_evidence = prepare
        self.t.setup_proposal(save=False, correction=True, evidence_only=True)

    def test_feature_advertises_exact_supplement_without_changing_required_defaults(self):
        import hashlib
        from work_review_preflight import FEATURES, capabilities, check_startup
        caps = capabilities()
        spec = caps['verifier_dispatch']
        self.assertNotIn(spec['version'], FEATURES)
        doc = Path(__file__).parent / spec['policy_document']
        self.assertEqual(hashlib.sha256(doc.read_bytes()).hexdigest(), spec['policy_sha256'])
        req = dict(caps, required_features=[spec['version']])
        self.assertEqual(check_startup(caps, req)['status'], 'compatible')
        with self.assertRaises(ValueError):
            check_startup(dict(caps, features=list(FEATURES)), req)

    def test_local_transfer_detects_missing_source_before_upload(self):
        from unittest.mock import patch
        from test_work_supervisor import ControlHTTPTests
        from test_work_review_preflight import candidate
        from tools.review_control import transfer
        control = ControlHTTPTests()
        self.addCleanup(control.doCleanups)
        files, client, spec = control.transfer_fixture()
        run = client.get(spec['run_id'])
        run['verifier_dispatch'] = dict(version='review_verifier_dispatch_v1',
                                        document=files.file('example.json', dict(policy=1)))
        stage = 'evidence_verifier'
        for prior in ('evidence_assembler', 'omission_auditor'):
            run['stages'][prior].update(status='completed', agent_id=prior)
        run['supervision']['ready'] = [stage]
        spec['stage'] = files.plan['role'] = stage
        data = candidate()
        data['research_input']['symbol'] = data['core_evidence_pack']['symbol'] = run['symbol']
        data['assembler']['draft_pack']['symbol'] = run['symbol']
        files.plan['input'] = files.file('prepared.json', data)
        with patch.object(client, 'get', return_value=run), patch(
                'tools.review_control.preserve_files', side_effect=AssertionError('unexpected transfer')):
            with self.assertRaisesRegex(ValueError, 'receipt list'):
                transfer(files.root, spec, client)
        self.assertFalse((files.root / spec['report']).exists())

import base64
from copy import deepcopy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from evaluation_archive import EvaluationArchive
from review_runs import ReviewRunStore, RunConflict
from work_review_preflight import capabilities
from agentic_review_provenance import canonical_hash


def research_input(symbol='TEST'):
    return dict(symbol=symbol, as_of='2026-12-26', source_manifest=[
        dict(source_id='release', document_id='report', url='https://example.com/release',
             published_on='2026-12-24', checked_on='2026-12-26', status='accessible',
             source_type='earnings release', primary=True)])


class WorkSupervisorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = EvaluationArchive(self.root / 'archive')
        self.clock = 1000
        self.restart()
        self.pins = capabilities()['methodology_hashes']
        self.args = dict(symbol='TEST', run_id='run', base_version_id=1,
                         save_required=False, supervised=True,
                         input_hashes={**self.pins, 'cutoff': '1' * 64})
        self.store.create(**self.args)
        self.archive.create('TEST', 'run', 1, getattr(self, 'cutoff', '2026-12-26T00:00:00Z'), self.pins)
        for name in self.pins:
            source = Path(__file__).parent / 'docs' / name
            if not source.exists():
                source = source.parent / 'methodology' / name
            self.put(name, source.read_bytes())
        self.research = research_input()
        self.changed_research = dict(self.research, as_of='2026-12-27')
        self.inp = self.put('full.json', json.dumps(self.research).encode())
        from review_preparation import DISPATCH_ROLES
        self.contracts = {n:self.put(n, (Path(__file__).parent/'docs'/n).read_bytes())
                          for n in set(DISPATCH_ROLES.values())}
        self.stage = 'evidence_assembler'

    def restart(self):
        self.store = ReviewRunStore(self.root / 'ops.db', lambda: self.clock,
                                    self.archive, lambda r: None, lambda symbol, base: None)

    def put(self, name, raw):
        digest = hashlib.sha256(raw).hexdigest()
        self.archive.upload('TEST', 'run', name, digest, len(raw), 0,
                            base64.b64encode(raw).decode())
        return dict(path=name, sha256=digest, bytes=len(raw))

    def get(self):
        return self.store.get('run')

    def event(self, action, **args):
        r = self.get()
        return dict(action=action, stage=self.stage, expected_revision=r['revision'],
                    event_id='request-' + str(r['revision']), **args)

    def apply(self, action, **args):
        return self.store.update('run', self.event(action, **args))

    def prepare(self):
        from review_preparation import DISPATCH_ROLES
        return self.event('prepare_assignment', agent_id='worker', role_input=self.inp,
                          dependencies=[self.contracts[DISPATCH_ROLES[self.stage]]], outputs=[dict(path='answer.json', kind='output'),
                                                    dict(path='handoff.json', kind='handoff')])

    def active(self):
        self.store.update('run', self.prepare())
        s = self.get()['stages'][self.stage]
        self.apply('activate', lease_id=s['lease_id'], activation_id='only-once')
        return s

    def challenge_reviewers(self, input_hash=None):
        self.store = ReviewRunStore(self.root / 'challenge.db', lambda: self.clock,
                                    self.archive, lambda r: None, lambda symbol, base: None)
        from recovery_test_support import existing_challenge
        existing_challenge(self.store, **self.args, review_kind='challenge')
        ids = ['one', 'two', 'three']
        for agent in ids:
            report = self.put(agent+'.json', json.dumps(dict(reviewer=agent)).encode())
            self.apply('activity', activity=dict(id=agent, label='Impact', kind='agent', agent_id=agent,
                       input_hash=input_hash or '3'*64, status='completed', artifacts=[report]))
        return ids

    def test_handoff_cannot_substitute_for_a_contracted_lead_decision(self):
        from review_proposal import verify_lead
        run = self.get()
        lead = dict(final_set_hash='1'*64, unresolved_issue_count=0, decisions=[])
        payload = dict(review_provenance=dict(lead=lead), key_variables=[])
        outputs = [dict(path='decision.md', kind='output'), dict(path='notes.json', kind='handoff')]
        run['stages']['lead'].update(output_contract=dict(outputs=outputs), artifacts=[
            self.put('decision.md', b'Unresolved objections'), self.put('notes.json', json.dumps(lead).encode())])
        with self.assertRaisesRegex(RunConflict, 'lead adjudication'):
            verify_lead(run, self.archive, payload)
        outputs[1]['kind'] = 'output'
        verify_lead(run, self.archive, payload)

    def test_contracted_approval_records_require_json_outputs_at_registration(self):
        from review_recovery import validate_archive_event
        run = self.get()
        files = self.archive.get('TEST', 'run')['files']
        pins = [dict(path=name, sha256=digest, bytes=files[name]['bytes']) for name, digest in self.pins.items()]
        for stage in ('lead', 'evidence_preflight', 'variables_preflight'):
            run['stages'][stage].update(agent_id='lead', lease_id=stage, input_hash=canonical_hash(self.research))
            event = dict(action='output_contract', stage=stage,
                         dependencies=[self.inp] + pins,
                         outputs=[dict(path='decision.md', kind='output'), dict(path='notes.json', kind='handoff')])
            with self.subTest(stage=stage), self.assertRaisesRegex(ValueError, 'JSON output'):
                validate_archive_event(self.archive, run, event)
            event['outputs'][0]['path'] = 'decision.JSON'
            validate_archive_event(self.archive, run, event)

    def test_incomplete_source_metadata_cannot_spend_research_attempts(self):
        for i, source in enumerate([dict(source_id='release'),
                                    dict(self.research['source_manifest'][0], checked_on='2027-01-01')]):
            pin = self.put(f'bad-source-{i}.json', json.dumps(dict(self.research, source_manifest=[source])).encode())
            with self.subTest(source=source), self.assertRaisesRegex(RunConflict, 'research inventory'):
                self.store.update('run', dict(self.prepare(), role_input=pin))
        self.assertEqual(self.get()['revision'], 0)

    def test_verifier_requires_complete_pack_even_with_matching_claims(self):
        author = self.author
        def incomplete(stage, agent, data, prefix=''):
            if stage == 'evidence_verifier':
                data = deepcopy(data)
                del data['core_evidence_pack']['valuation_context']
                data['claims'] = [row for row in data['claims'] if not row['path'].startswith('/valuation_context/')]
            return author(stage, agent, data, prefix)
        self.author = incomplete
        with self.assertRaisesRegex(ValueError, 'valuation_context'):
            self.setup_proposal(evidence_only=True)
        self.assertEqual(self.get()['stages']['evidence_verifier']['attempt'], 0)

    def assert_ambiguous_correction_held(self, field, duplicate):
        put = self.put
        def changed(name, raw):
            if name == 'initial-output.JSON':
                report = json.loads(raw)
                report[field].append(dict(report[field][0], **duplicate))
                raw = json.dumps(report).encode()
            return put(name, raw)
        self.put = changed
        with self.assertRaisesRegex(ValueError, 'distinct'):
            self.setup_proposal(correction=True, evidence_only=True)
        run = self.get()
        self.assertEqual(run['evidence_correction']['cycles'], [])
        self.assertEqual(run['stages']['evidence_verifier']['execution_attempts'], 1)

    def test_correction_request_requires_unambiguous_finding(self):
        self.assert_ambiguous_correction_held('findings', dict(detail='A different concern'))

    def test_correction_request_requires_unambiguous_check(self):
        self.assert_ambiguous_correction_held('checks', dict(status='supported'))

    def assert_corrected_preflight_held(self, change):
        put = self.put
        def changed(name, raw):
            if name == 'evidence_preflight.json':
                doc = json.loads(raw)
                proof = doc['payload']['evidence_provenance']
                verifier = next(a for a in proof['agents'] if a['role'] == 'claim_verifier')
                change(verifier, doc['response']['evidence_provenance_receipt'])
                raw = json.dumps(doc).encode()
            return put(name, raw)
        self.put = changed
        with self.assertRaises(ValueError):
            self.setup_proposal(correction=True)
        self.assertEqual(self.get()['stages']['evidence_preflight']['status'], 'running')
        self.assertEqual(self.get()['stages']['variable_evidence']['attempt'], 0)

    def test_correction_preflight_must_preserve_verifier_reasoning(self):
        def rewrite(verifier, receipt):
            verifier['output']['checks'][0]['detail'] = 'Changed reasoning'
        self.assert_corrected_preflight_held(rewrite)

    def test_correction_preflight_must_preserve_current_verifier_identity(self):
        def replace(verifier, receipt):
            verifier['run_id'] = receipt['agent_run_ids']['claim_verifier'] = 'other-verifier'
        self.assert_corrected_preflight_held(replace)

    def test_first_pass_requires_research_for_this_company(self):
        research = research_input()
        for self.stage in ('evidence_assembler', 'omission_auditor'):
            for i, bad in enumerate([dict(research, symbol='OTHER'), dict(research, source_manifest=[]),
                                     dict(research, as_of='unknown'), dict(research, extra='unbound')]):
                pin = self.put(f'{self.stage}-{i}.json', json.dumps(bad).encode())
                with self.subTest(stage=self.stage, case=i), self.assertRaisesRegex(ValueError, 'research'):
                    self.store.update('run', dict(self.prepare(), role_input=pin))
                self.assertEqual(self.get()['revision'], 0)

    def test_research_inventory_cannot_change_a_json_type_before_verification(self):
        put = self.put
        def changed(name, raw):
            if name in ('evidence_assembler-input.json', 'omission_auditor-input.json',
                        'evidence_verifier-input.json'):
                data = json.loads(raw)
                seed = data.get('research_input', data)
                seed['source_manifest'][0]['primary'] = 1
                raw = json.dumps(data).encode()
            return put(name, raw)
        self.put = changed
        with self.assertRaisesRegex(RunConflict, 'research inventory'):
            self.setup_proposal(evidence_only=True)
        self.assertEqual(self.get()['stages']['evidence_verifier']['attempt'], 0)

    def test_standalone_preflight_cannot_hide_an_empty_verifier_finding(self):
        put = self.put
        def changed(name, raw):
            if name == 'evidence_verifier-output.json':
                raw = json.dumps(dict(json.loads(raw), findings=[dict(id='F1', detail='  ')])).encode()
            if name == 'evidence_preflight.json':
                response = json.loads(raw)['response']
                response['evidence_provenance_receipt']['finding_count'] += 1
                raw = json.dumps(response).encode()
            return put(name, raw)
        self.put = changed
        with self.assertRaisesRegex(RunConflict, '(?i)verifier'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['variable_evidence']['attempt'], 0)

    def test_standalone_preflight_cannot_undercount_required_audit_gaps(self):
        from test_agent_scenario_submission import refresh_evidence_verifier_input
        put, author = self.put, self.author
        def add_gaps(stage, agent, data, prefix=''):
            if stage == 'omission_auditor':
                proof = self.payload['evidence_provenance']
                for i, row in enumerate(agent['output']['coverage'][:2]):
                    row['status'] = 'gap'
                    proof['lead']['gaps'].append(dict(id='gap' + str(i), topic=row['topic'],
                        detail='No separate disclosure', modeling_impact='Keep uncertainty explicit'))
                refresh_evidence_verifier_input(self.payload['core_evidence_pack'], proof)
            return author(stage, agent, data, prefix)
        def changed(name, raw):
            if name == 'evidence_preflight.json':
                response = json.loads(raw)['response']
                self.assertEqual(response['evidence_provenance_receipt']['gap_count'], 2)
                response['evidence_provenance_receipt']['gap_count'] = 1
                raw = json.dumps(response).encode()
            return put(name, raw)
        self.author, self.put = add_gaps, changed
        with self.assertRaisesRegex(RunConflict, 'evidence_preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['variable_evidence']['attempt'], 0)

    def test_correction_with_incomplete_finding_cannot_resolve_original_blocker(self):
        run = self.setup_proposal(correction=True, assessment=dict(findings=[dict(id='F2', detail=' ')]))
        cycle = run['evidence_correction']['cycles'][-1]
        self.assertEqual(cycle['status'], 'held')
        self.assertEqual(run['blockers'][cycle['blocker_id']]['status'], 'open')
        self.assertIn('finding', cycle['reason'])
        self.assertIn(cycle['assessment'], run['stages']['evidence_verifier']['output_bundle']['files'])

    def test_acceptance_checks_unreferenced_original_before_freezing_archive(self):
        receipt = self.save_for_archive()
        self.finish_readback(receipt)
        refs = self.archive_components('run')
        extra = self.put('extra-notes.txt', b'Preserved original notes')
        path = self.archive.path('TEST', 'run', extra['path'])
        original = path.read_bytes()
        path.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'extra-notes'):
            self.accept_components('run', receipt, refs)
        self.assertEqual(self.archive.get('TEST', 'run')['status'], 'in_progress')
        path.write_bytes(original)
        self.web.record_archive_acceptance(self.accept_components('run', receipt, refs))
        self.assertIn(extra, self.get()['activities']['archive-acceptance']['artifacts'])

    def test_unrelated_activity_cannot_suppress_or_duplicate_archive_trace(self):
        receipt = self.save_for_archive()
        self.finish_readback(receipt)
        self.apply('activity', activity=dict(id='archive-acceptance', label='Earlier audit',
                   kind='system', status='completed', artifacts=[self.inp]))
        # The first alternate event ID can independently belong to another operation.
        log = self.event('activity', activity=dict(id='earlier', kind='system', label='Log', status='completed'))
        self.store.update('run', dict(log, event_id='archive-acceptance-r1-' + receipt['submission_hash']))
        manifest = self.accept_components('run', receipt, self.archive_components('run'))
        self.web.record_archive_acceptance(manifest)
        run = self.get()
        self.assertEqual(run['activities']['archive-acceptance']['label'], 'Earlier audit')
        traces = [node for node in run['activities'].values() if node['label'] == 'Archive acceptance']
        self.assertEqual(len(traces), 1)
        self.assertCountEqual([p['path'] for p in traces[0]['artifacts']], list(manifest['files']))
        reordered = dict(manifest, files=dict(reversed(list(manifest['files'].items()))))
        self.web.record_archive_acceptance(reordered)
        self.assertEqual(run['revision'], self.get()['revision'])

    def test_verifier_original_holds_variable_review_before_dispatch(self):
        put = self.put
        def changed(name, raw):
            if name == 'evidence_verifier-output.json':
                data = json.loads(raw)
                data['checks'][0]['status'] = 'unsupported'
                raw = json.dumps(data).encode()
            return put(name, raw)
        self.put = changed
        with self.assertRaisesRegex(RunConflict, 'verifier|Verifier'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['variable_evidence']['attempt'], 0)

    def test_standalone_preflight_must_match_verified_inventory(self):
        put = self.put
        def changed(name, raw):
            if name == 'evidence_preflight.json':
                response = json.loads(raw)['response']
                response['evidence_provenance_receipt']['source_manifest_hash'] = '0' * 64
                raw = json.dumps(response).encode()
            return put(name, raw)
        self.put = changed
        with self.assertRaisesRegex(RunConflict, 'evidence_preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['variable_evidence']['attempt'], 0)

    def test_scenario_dispatch_rechecks_live_blind_predecessors(self):
        update = self.store.update
        def checked(key, event):
            if event['stage'] == 'scenario_a' and event['action'] in ('prepare_assignment', 'activate'):
                row = self.conn.execute('SELECT id, variable_text FROM analysis_version_key_variables LIMIT 1').fetchone()
                sql = 'UPDATE analysis_version_key_variables SET variable_text=? WHERE id=?'
                with self.conn:
                    self.conn.execute(sql, ('Revised after blind review', row['id']))
                try:
                    with self.assertRaisesRegex(RunConflict, 'score-blind'):
                        update(key, event)
                    self.assertEqual(self.get()['revision'], event['expected_revision'])
                finally:
                    with self.conn:
                        self.conn.execute(sql, (row['variable_text'], row['id']))
            return update(key, event)
        self.store.update = checked
        self.setup_proposal()

    def test_acceptance_requires_preserved_originals_after_readback(self):
        receipt = self.save_for_archive()
        self.finish_readback(receipt)
        refs = self.archive_components('run')
        for name in ('readback.json', 'commit.json', 'scenario_a-companion.json', 'lead.json'):
            path = self.archive.path('TEST', 'run', name)
            original = path.read_bytes()
            try:
                path.unlink()
                with self.assertRaisesRegex(ValueError, 'archive'):
                    self.accept_components('run', receipt, refs)
                self.assertEqual(self.archive.get('TEST', 'run')['status'], 'in_progress')
            finally:
                path.write_bytes(original)
        self.assertEqual(self.accept_components('run', receipt, refs)['status'], 'accepted')

    def test_flat_verifier_cannot_attest_to_a_different_candidate(self):
        put = self.put
        def change(name, raw):
            if name == 'evidence_verifier-output.json':
                report = self.payload['evidence_provenance']['agents'][2]['output']
                report['input_hash'] = '0' * 64
                raw = json.dumps(report).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'current invocation'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['variable_evidence']['attempt'], 0)

    def test_nested_correction_verdict_must_identify_the_bound_input(self):
        put = self.put
        def change(name, raw):
            if name == 'initial-output.JSON':
                report = json.loads(raw)
                identity = report['binding']
                raw = json.dumps(dict(role='claim_verifier', run_id=identity['agent_id'],
                    input_hash=identity['input_hash'], output=dict(report, input_hash='0'*64))).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(ValueError, 'current invocation'):
            self.setup_proposal(correction=True, evidence_only=True)
        self.assertEqual(self.get()['evidence_correction']['cycles'], [])

    def test_correction_reconciles_interrupted_dependent_agent_before_retirement(self):
        from review_recovery import binding
        from review_proposal import verify_archive_originals
        apply = self.apply
        def interrupted(action, **kwargs):
            if action == 'correction_candidate':
                for status in ('failed', 'blocked'):
                    run = apply('activity', activity=dict(id=status, kind='agent', stage=self.stage,
                                label='Review', agent_id=status, input_hash='3'*64, status=status,
                                message='Disconnected'), failure_kind='infrastructure_interruption')
                    with self.subTest(status=status), self.assertRaises(ValueError):
                        apply(action, **kwargs)
                    self.assertEqual(self.get()['revision'], run['revision'])
                    stop = dict(receipt_source='host_controller', binding=binding(run, self.stage, status),
                                host_event_id='stop-'+status, state='stopped', host_agent_id=status)
                    kwargs['host_stops']['activity:'+status] = self.put(status+'.json', json.dumps(stop).encode())
            return apply(action, **kwargs)
        self.apply = interrupted
        self.setup_proposal(correction=True, evidence_only=True)
        self.restart()
        run = self.get()
        for status in ('failed', 'blocked'):
            self.assertTrue(run['activities'][status]['historical'])
            path = self.archive.path('TEST', 'run', status+'.json')
            raw = path.read_bytes()
            path.write_bytes(b'{}')
            with self.assertRaisesRegex(RunConflict, status+'.json'):
                verify_archive_originals(run, self.archive, store=self.store)
            path.write_bytes(raw)

    def test_invalidation_cannot_silently_retire_a_running_dependent_agent(self):
        self.apply('activity', activity=dict(id='prep', kind='coordinator', stage=self.stage,
                   label='Prepare', agent_id='lead', input_hash='2'*64, status='completed'))
        run = self.apply('activity', activity=dict(id='independent', kind='agent', depends_on=['prep'],
                         label='Review', agent_id='other', input_hash='3'*64, status='running'))
        with self.assertRaisesRegex(RunConflict, 'agent'):
            self.apply('invalidate', reason='Refresh research')
        self.assertEqual(self.get()['revision'], run['revision'])
        retired = self.apply('invalidate', reason='Confirmed all stopped', worker_stopped=True)
        self.assertTrue(retired['activities']['independent']['historical'])

    def test_reservation_stop_does_not_stop_an_independent_agent(self):
        from review_reservations import approve_stop
        release = dict(self.waiting_release(), event_id='release-agent')
        self.apply('activity', activity=dict(id='independent', kind='agent', stage=self.stage,
                   label='Review', agent_id='other', input_hash='3'*64, status='running'))
        approve_stop(self.store, 'run', self.stage, release, 'admin')
        with self.assertRaisesRegex(RunConflict, 'agent'):
            self.store.update('run', dict(release, expected_revision=self.get()['revision']))
        self.apply('activity', activity=dict(id='independent', status='completed', artifacts=[self.inp]))
        run = self.store.update('run', dict(release, expected_revision=self.get()['revision']))
        self.assertTrue(run['activities']['independent']['historical'])

    def test_amendment_cannot_renew_allowances_by_copying_an_existing_fact(self):
        event, manifest, candidate = self.amendment_request()
        proposed = deepcopy(candidate['core_evidence_pack'])
        facts = proposed['reporting_context']['material_facts']
        facts.append('  ' + facts[0] + '  ')
        manifest['proposed_pack'] = self.put('duplicate.json', json.dumps(proposed).encode())
        manifest['changes'][0].update(path=f'/reporting_context/material_facts/{len(facts)-1}',
                                      prior=None, new=facts[-1])
        pin = self.put('duplicate-manifest.json', json.dumps(manifest).encode())
        with self.assertRaisesRegex(ValueError, 'claim change'):
            self.store.update('run', dict(event, manifest=pin))
        self.assertEqual(self.get()['revision'], event['expected_revision'])
        self.assertEqual(self.get()['continuation']['amendments'], [])
        self.assertEqual(len(self.store.update('run', event)['continuation']['amendments']), 1)

    def test_amendment_cannot_renew_allowances_by_reordering_facts(self):
        from unittest.mock import patch
        import test_agent_scenario_submission as fixtures
        pack = fixtures.evidence_pack()
        pack['reporting_context']['material_facts'].append('Margins rose.')
        with patch.object(fixtures, 'evidence_pack', return_value=pack):
            event, manifest, candidate = self.amendment_request()
        proposed = deepcopy(candidate['core_evidence_pack'])
        facts = proposed['reporting_context']['material_facts']
        facts.reverse()
        facts[0] = '  Margins   rose. '
        manifest['proposed_pack'] = self.put('reordered.json', json.dumps(proposed).encode())
        change, = manifest['changes']
        manifest['changes'] = [dict(change, path='/reporting_context/material_facts/'+str(i),
                                    prior=old, new=new) for i, (old, new) in enumerate(zip(
                                        pack['reporting_context']['material_facts'], facts))]
        pin = self.put('reordered-manifest.json', json.dumps(manifest).encode())
        with self.assertRaisesRegex(ValueError, 'claim change'):
            self.store.update('run', dict(event, manifest=pin))
        self.assertEqual(self.get()['revision'], event['expected_revision'])
        self.assertEqual(len(self.store.update('run', event)['continuation']['amendments']), 1)

    def test_correction_preserves_an_existing_host_blocker_with_the_generated_id(self):
        import review_correction as correction
        apply = self.apply

        class Checkpointed(Exception):
            pass

        def intercept(action, **args):
            if action != 'checkpoint_assignment' or self.stage != 'evidence_verifier':
                return apply(action, **args)
            key = canonical_hash(dict(candidate=self.inp, report=args['files'][0],
                                      path='/reporting_context/material_facts/0', finding_id='F1'))
            blocker_id = 'correction-' + canonical_hash(key)[:32]
            prior = apply('classify_blocker', lease_id=args['lease_id'], blocker=dict(
                id=blocker_id, category='host_uncertain', owner='lead', reason='Unknown delivery',
                remediation='Inspect', completion_criteria='Confirmed stopped', evidence=[self.inp]))
            run = apply(action, **args)
            cycle = correction.current(run)
            self.assertEqual(run['blockers'][blocker_id], prior['blockers'][blocker_id])
            self.assertEqual(run['blockers'][cycle['blocker_id']]['category'], 'analytical_validation')
            self.assertEqual(cycle['status'], 'held')
            resumed = apply('resume_evidence_correction', correction_id=cycle['id'], reason='Still unknown')
            self.assertEqual(correction.current(resumed)['status'], 'held')
            raise Checkpointed

        self.apply = intercept
        with self.assertRaises(Checkpointed):
            self.setup_proposal(correction=True, evidence_only=True)

    def test_scenario_input_cannot_identify_another_company_base_or_review(self):
        from review_proposal import verify_scenario_inputs
        self.setup_proposal()
        run = self.get()
        common = json.loads(self.archive.read('TEST', 'run', 'common.json')[0])
        common.update(symbol='TEST', base_version_id=1, work_review_run_id='run')
        verify_scenario_inputs(run, self.archive, common)
        for change in (dict(symbol='OTHER'), dict(base_version_id=True), dict(base_version_id=2),
                       dict(work_review_run_id='other')):
            with self.subTest(change=change), self.assertRaisesRegex(RunConflict, 'identity'):
                verify_scenario_inputs(run, self.archive, dict(common, **change))

    def test_direct_bundle_cannot_claim_an_unrelated_mandatory_document(self):
        from review_recovery import binding
        self.active()
        run = self.get()
        identity = binding(run, self.stage)
        contract = run['stages'][self.stage]['output_contract']
        files = [self.put('answer.json', b'{"answer":1}'), self.put('handoff.json', b'{}')]
        extra = self.contracts['economic-review.md']
        self.assertNotIn(extra, contract['dependencies'])
        bundle = dict(version='review_output_bundle_v1', binding=identity, contract=contract, files=files+[extra])
        manifest = self.put('direct.json', json.dumps(bundle).encode())
        with self.assertRaisesRegex(ValueError, 'reserved'):
            self.apply('output_bundle', manifest=manifest, lease_id=identity['lease_id'])
        self.assertEqual(self.get()['revision'], run['revision'])
        self.apply('checkpoint_assignment', files=files, lease_id=identity['lease_id'])

    def test_null_evidence_request_cannot_pass_as_standalone_preflight(self):
        put = self.put
        def change(name, raw):
            if name == 'evidence_preflight.json':
                raw = json.dumps(dict(json.loads(raw), payload=None)).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['variable_evidence']['attempt'], 0)

    def test_paired_variable_preflight_cannot_override_a_different_direct_freeze(self):
        put = self.put
        def change(name, raw):
            if name == 'variables_preflight.json':
                packet = json.loads(raw)
                raw = json.dumps(dict(packet, key_variables=packet['key_variables'][:-1],
                                      request=packet, response=dict(status='ready_for_analyst_review'))).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_paired_evidence_preflight_cannot_hide_conflicting_direct_proof(self):
        put = self.put
        def change(name, raw):
            if name == 'evidence_preflight.json':
                record = json.loads(raw)
                proof = deepcopy(record['payload']['evidence_provenance'])
                proof['lead']['unresolved_material_count'] = 1
                raw = json.dumps(dict(record, evidence_provenance=proof)).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['variable_evidence']['attempt'], 0)

    def test_variable_reviewer_cannot_claim_a_retired_lease(self):
        from review_recovery import binding
        put = self.put
        def change(name, raw):
            if name == 'variable_evidence-output.json':
                stale = dict(binding(self.get(), 'variable_evidence'), lease_id='prior')
                self.payload['review_provenance']['reviewers'][0]['binding'] = stale
                raw = json.dumps(dict(json.loads(raw), binding=stale)).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'invocation'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_scenario_proof_cannot_claim_a_different_assignment(self):
        from review_recovery import binding
        validate = self.validate_proposal
        def change(*args, **kwargs):
            agents = self.payload['review_provenance']['scenario_agents']
            agents[0]['binding'] = binding(self.get(), 'scenario_b')
            return validate(*args, **kwargs)
        self.validate_proposal = change
        with self.assertRaisesRegex(RunConflict, 'invocation'):
            self.setup_proposal()
        self.assertNotIn('proposal', self.get()['stages']['scenario_validation'])

    def test_amendment_cannot_treat_verdict_as_underlying_source(self):
        def copied_verdict():
            original = self.get()['stages']['evidence_verifier']['artifacts'][0]
            raw = self.archive.read('TEST', 'run', original['path'])[0]
            return self.put('renamed-checks.json', json.dumps(json.loads(raw), indent=2).encode())
        self.check_bad_amendment_source(copied_verdict, 'source')

    def test_late_research_peer_handoff_stops_verifier_dispatch(self):
        from review_workflow import stage_node_id
        author = self.author
        def handoff(stage, agent, data, prefix=''):
            if stage == 'evidence_verifier':
                states = self.get()['stages']
                a, b = states['evidence_assembler'], states['omission_auditor']
                self.apply('activity', activity=dict(id='late-pass', label='First pass', kind='agent',
                           stage='omission_auditor', agent_id=b['agent_id'], input_hash=b['input_hash'],
                           status='completed', inputs=[dict(node_id=stage_node_id('evidence_assembler', a),
                                                            artifacts=[a['artifacts'][0]])]))
            return author(stage, agent, data, prefix)
        self.author = handoff
        with self.assertRaisesRegex(RunConflict, 'peer'):
            self.setup_proposal(evidence_only=True)
        self.assertEqual(self.get()['stages']['evidence_verifier']['attempt'], 0)
        self.assertIn('late-pass', self.get()['activities'])

    def test_current_author_bindings_and_matching_direct_preflights_allow_approval(self):
        from review_recovery import binding
        put = self.put
        def annotate(name, raw):
            if name == 'variable_evidence-output.json':
                reviewer = self.payload['review_provenance']['reviewers'][0]
                reviewer['binding'] = binding(self.get(), 'variable_evidence')
                raw = json.dumps(reviewer).encode()
            if name == 'variables_preflight.json':
                packet = json.loads(raw)
                raw = json.dumps(dict(packet, request=packet, response=dict(status='ready_for_analyst_review'))).encode()
            if name == 'evidence_preflight.json':
                record = json.loads(raw)
                raw = json.dumps(dict(record, **record['payload'])).encode()
            return put(name, raw)
        self.put = annotate
        validate = self.validate_proposal
        def with_identity(*args, **kwargs):
            agents = self.payload['review_provenance']['scenario_agents']
            agents[0]['binding'] = binding(self.get(), 'scenario_a')
            return validate(*args, **kwargs)
        self.validate_proposal = with_identity
        self.assertEqual(self.approve_and_start(self.setup_proposal())['supervision']['decision'], 'approve')

    def test_late_variable_handoff_stops_scenario_dispatch(self):
        from review_workflow import stage_node_id
        apply = self.apply
        def with_handoff(action, **kwargs):
            if action == 'start' and self.stage == 'variables_preflight':
                stages = self.get()['stages']
                a, b = stages['variable_evidence'], stages['variable_impact']
                apply('activity', activity=dict(id='late-variable', label='Impact', kind='agent',
                      stage='variable_impact', agent_id=b['agent_id'], input_hash=b['input_hash'],
                      status='completed', inputs=[dict(node_id=stage_node_id('variable_evidence', a),
                                                       artifacts=[a['artifacts'][0]])]))
            return apply(action, **kwargs)
        self.apply = with_handoff
        with self.assertRaisesRegex(RunConflict, 'peer'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_direct_variable_packet_cannot_hide_a_conflicting_request(self):
        put = self.put
        def change(name, raw):
            if name == 'variables_preflight.json':
                packet = json.loads(raw)
                raw = json.dumps(dict(packet, request=dict(packet, base_version_id=2))).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_amendment_cannot_cite_the_research_inventory_as_underlying_source(self):
        self.check_bad_amendment_source(
            lambda: self.get()['stages']['evidence_assembler']['package']['input'], 'source')

    def test_correction_cannot_cite_a_copy_of_the_research_inventory(self):
        put = self.put
        def change(name, raw):
            if name == 'release.txt':
                data = self.archive.read('TEST', 'run', 'evidence_assembler-input.json')[0]
                raw = json.dumps(json.loads(data), indent=4).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(ValueError, 'source'):
            self.setup_proposal(correction=True, evidence_only=True)
        self.assertEqual(self.get()['evidence_correction']['cycles'][0]['status'], 'queued')

    def test_correction_cannot_use_the_verifier_input_as_source_evidence(self):
        put = self.put
        def change(name, raw):
            if name == 'amendment.json':
                manifest = json.loads(raw)
                manifest['sources'] = [self.get()['stages']['evidence_verifier']['package']['input']]
                raw = json.dumps(manifest).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(ValueError, 'source'):
            self.setup_proposal(correction=True, evidence_only=True)
        self.assertEqual(self.get()['evidence_correction']['cycles'][0]['status'], 'queued')

    def test_amendment_cannot_use_the_adopted_policy_as_source_evidence(self):
        self.check_bad_amendment_source(lambda: self.get()['continuation']['document'], 'source')

    def test_amendment_cannot_cite_a_reformatted_copy_of_its_prior_pack(self):
        def prior():
            raw = self.archive.read('TEST', 'run', 'prior.json')[0]
            return self.put('filing.json', json.dumps(json.loads(raw), indent=4).encode())
        self.check_bad_amendment_source(prior, 'source')

    def test_bound_attachment_cannot_take_a_future_role_contract_name(self):
        from review_recovery import binding, validate_upload
        self.active()
        run = self.get()
        with self.assertRaisesRegex(ValueError, 'reserved'):
            validate_upload(run, 'ECONOMIC-REVIEW.md', binding(run, self.stage))
        validate_upload(run, 'economic-review.md', None)

    def test_correction_waits_for_unbound_system_activity_to_finish(self):
        apply = self.apply
        def with_system(action, **kwargs):
            if action == 'correction_candidate':
                apply('activity', activity=dict(id='audit', kind='system', label='Collect receipts',
                                                stage=self.stage, status='running'))
                with self.assertRaisesRegex(RunConflict, 'system activity'):
                    apply(action, **kwargs)
                apply('activity', activity=dict(id='audit', status='completed'))
            return apply(action, **kwargs)
        self.apply = with_system
        self.setup_proposal(correction=True, evidence_only=True)
        self.assertTrue(self.get()['activities']['audit']['historical'])

    def test_assignment_cannot_reserve_a_future_role_contract_as_output(self):
        from review_recovery import contract
        run = self.get()
        stage = run['stages'][self.stage]
        stage.update(agent_id='author', input_hash=canonical_hash(self.research), lease_id='job')
        outputs = self.prepare()['outputs']
        for name in ('economic-review.md', 'AGENTIC-REVIEW-PROVENANCE.MD'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'reserved'):
                contract(run, self.stage, [self.inp], outputs + [dict(path=name, kind='companion')])
        contract(run, self.stage, [self.inp], outputs)

    def test_verifier_requires_draft_claims_matching_the_assembler_draft(self):
        from work_supervisor import check_verifier_candidate
        candidate = self.setup_proposal(evidence_only=True)
        for edit in (dict(text='Different fact'), dict(anchors=[]), dict(units=' '),
                     dict(kind='derived_fact', calculation='')):
            changed = deepcopy(candidate)
            changed['assembler']['draft_claims'][0].update(edit)
            with self.subTest(edit=edit), self.assertRaisesRegex(ValueError, 'draft'):
                check_verifier_candidate(self.get(), changed, None)
        check_verifier_candidate(self.get(), candidate, None)

    def test_bound_verifier_envelope_queues_exact_correction(self):
        put = self.put
        def wrap(name, raw):
            if name == 'initial-output.JSON':
                report = json.loads(raw)
                identity = report['binding']
                raw = json.dumps(dict(role='claim_verifier', run_id=identity['agent_id'],
                    input_hash=identity['input_hash'], output=report)).encode()
            return put(name, raw)
        self.put = wrap
        self.setup_proposal(correction=True, evidence_only=True)
        cycle, = self.get()['evidence_correction']['cycles']
        self.assertEqual(cycle['status'], 'accepted')
        self.assertEqual(cycle['report']['path'], 'initial-output.JSON')
        self.assertEqual(cycle['finding_id'], 'F1')
        self.assertEqual(self.get()['stages']['evidence_verifier']['execution_attempts'], 2)

    def test_conflicting_verifier_checks_do_not_authorize_variable_work(self):
        put = self.put
        def wrap(name, raw):
            if name == 'evidence_verifier-output.json':
                agent = self.payload['evidence_provenance']['agents'][2]
                agent['checks'] = deepcopy(agent['output']['checks'])
                agent['checks'][0]['status'] = 'unsupported'
                raw = json.dumps(agent).encode()
            return put(name, raw)
        self.put = wrap
        with self.assertRaisesRegex(RunConflict, 'verifier'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['variable_evidence']['attempt'], 0)

    def test_flat_verifier_cannot_hide_another_verdict_in_output(self):
        author = self.author
        def conflicting(stage, agent, data, prefix=''):
            if stage == 'evidence_verifier':
                agent['output']['output'] = dict(outcome='rejected',
                    correction_requests=[dict(path='/reporting_context/material_facts/0', finding_id='F1')])
            return author(stage, agent, data, prefix)
        self.author = conflicting
        with self.assertRaisesRegex(RunConflict, 'verifier'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['variable_evidence']['attempt'], 0)

    def test_correction_assessment_cannot_hide_unlabelled_nested_rejection(self):
        with self.assertRaisesRegex(ValueError, 'verifier'):
            self.setup_proposal(correction=True, evidence_only=True,
                                assessment=dict(output=dict(outcome='rejected', material_change=True)))
        run = self.get()
        cycle, = run['evidence_correction']['cycles']
        self.assertNotEqual(cycle['status'], 'accepted')
        self.assertEqual(run['blockers'][cycle['blocker_id']]['status'], 'open')

    def test_first_pass_envelopes_can_repeat_matching_draft_and_coverage(self):
        put = self.put
        def wrap(name, raw):
            for index, role in enumerate(('evidence_assembler', 'omission_auditor')):
                if name == role + '-output.json':
                    agent = self.payload['evidence_provenance']['agents'][index]
                    agent.update(deepcopy(agent['output']))
                    raw = json.dumps(agent).encode()
            return put(name, raw)
        self.put = wrap
        self.assertTrue(self.setup_proposal())

    def test_proposal_cannot_append_contradictory_assembler_draft_to_raw_original(self):
        author = self.author
        def conflict(stage, agent, data, prefix=''):
            if stage == 'evidence_assembler':
                agent['draft_claims'] = []
            return author(stage, agent, data, prefix)
        self.author = conflict
        with self.assertRaisesRegex(RunConflict, 'assembler'):
            self.setup_proposal()
        self.assertNotIn('proposal', self.get()['stages']['scenario_validation'])

    def test_research_envelope_cannot_hide_an_omission_finding(self):
        put = self.put
        def conflict(name, raw):
            if name == 'omission_auditor-output.json':
                agent = self.payload['evidence_provenance']['agents'][1]
                agent['findings'] = [dict(id='missed', detail='Material omitted source')]
                raw = json.dumps(agent).encode()
            return put(name, raw)
        self.put = conflict
        with self.assertRaisesRegex(RunConflict, 'omission_auditor'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['evidence_verifier']['attempt'], 0)

    def test_correction_rechecks_original_handoff_before_retirement(self):
        apply = self.apply
        def damaged(action, **kwargs):
            if action == 'correction_candidate':
                path = self.archive.path('TEST', 'run', 'initial-handoff.json')
                original = path.read_bytes()
                revision = self.get()['revision']
                path.write_bytes(b'{}')
                with self.assertRaisesRegex(RunConflict, 'initial-handoff.json'):
                    apply(action, **kwargs)
                self.assertEqual(self.get()['revision'], revision)
                path.write_bytes(original)
            return apply(action, **kwargs)
        self.apply = damaged
        self.setup_proposal(correction=True, evidence_only=True)

    def test_continuation_dispatch_rechecks_retired_worker_stop(self):
        import review_correction as correction
        apply = self.apply
        def damaged(action, **kwargs):
            if action == 'start' and self.stage == 'evidence_preflight':
                run = self.get()
                cycle = correction.current(run)
                identity = correction.dispatch_binding(run, cycle, 'continue')
                assignment = correction.assignment_record(run, 'continue')
                host = dict(receipt_source='host_controller', host_event_id='ready',
                            binding=identity, state='stopped')
                path = self.archive.path('TEST', 'run', 'host-stop.json')
                original = path.read_bytes()
                path.write_bytes(b'{}')
                with self.assertRaisesRegex(RunConflict, 'host-stop.json'):
                    apply('correction_dispatch', task='continue', correction_id=cycle['id'],
                          dispatch_id='correction-'+canonical_hash(identity), claimant_id='test',
                          assignment=self.put('plan.json', json.dumps(assignment).encode()),
                          host_receipt=self.put('ready.json', json.dumps(host).encode()))
                self.assertEqual(self.get()['revision'], run['revision'])
                path.write_bytes(original)
                self.checked_dispatch = True
            return apply(action, **kwargs)
        self.apply = damaged
        self.setup_proposal(correction=True)
        self.assertTrue(self.checked_dispatch)

    def test_pending_review_holds_approval_presentation(self):
        pid = self.setup_proposal()
        run = self.apply('activity', activity=dict(id='followup', kind='agent', agent_id='reviewer',
                         label='Pending independent review', input_hash='5'*64, status='pending'))
        self.assertIn('outstanding', run['supervision']['summary'])
        with self.assertRaises(RunConflict):
            self.store.operator_decision('run', self.event('decide_proposal', operator='test',
                                         proposal_id=pid, outcome='approve', reason='Reviewed'))
        self.assertEqual(run['presentation_status'], 'blocked')
        self.assertIn('outstanding', run['unresolved_blockers'][-1]['reason'])

    def test_resolved_system_hold_does_not_freeze_interstage_time(self):
        body = dict(id='maintenance', kind='system', label='Maintenance')
        self.apply('activity', activity=dict(body, status='running'))
        self.clock += 10
        self.apply('activity', activity=dict(body, status='blocked', message='Lost connection'),
                   failure_kind='infrastructure_interruption')
        self.clock += 10
        self.apply('activity', activity=dict(body, status='completed'))
        lease = self.active()['lease_id']
        files = [self.put('answer.json', b'{"answer":1}'), self.put('handoff.json', b'{}')]
        self.apply('checkpoint_assignment', files=files, lease_id=lease)
        done = self.apply('complete', artifacts=files, lease_id=lease)
        self.clock += 5
        resumed = self.get()
        self.assertTrue(resumed['execution_clock_running'])
        self.assertEqual(resumed['execution_elapsed_seconds'], done['execution_elapsed_seconds'] + 5)

    def test_manifest_and_stop_receipts_remain_distinct_after_correction_restart(self):
        from review_recovery import binding
        from review_proposal import verify_archive_originals
        apply = self.apply
        def with_worker(action, **kwargs):
            if action == 'correction_candidate':
                run = apply('activity', activity=dict(id='dependent', kind='agent', stage=self.stage,
                            label='Follow-up', agent_id='helper', input_hash='3'*64, status='running'))
                stop = dict(receipt_source='host_controller', binding=binding(run, self.stage, 'dependent'),
                            host_event_id='helper-stop', state='stopped', host_agent_id='helper')
                kwargs['host_stops']['dependent'] = self.put('helper-stop.json', json.dumps(stop).encode())
                # A second, shadowed stop must never become a permanent archive dependency.
                stops = kwargs['host_stops']
                stops['activity:dependent'] = stops['dependent']
                stops['dependent'] = dict(stops['dependent'], sha256='0'*64)
                with self.assertRaisesRegex(ValueError, 'unused'):
                    apply(action, **kwargs)
                stops['dependent'] = stops.pop('activity:dependent')
            return apply(action, **kwargs)
        self.apply = with_worker
        self.setup_proposal(correction=True, evidence_only=True)
        self.restart()
        run = self.get()
        cycle, = run['evidence_correction']['cycles']
        self.assertEqual(cycle['manifest']['path'], 'amendment.json')
        deps = run['stages']['evidence_verifier']['output_contract']['dependencies']
        self.assertIn(cycle['manifest'], deps)
        self.assertNotIn('helper-stop.json', {pin['path'] for pin in deps})
        self.archive.path('TEST', 'run', 'amendment.json').write_bytes(b'{}')
        with self.assertRaisesRegex(RunConflict, 'amendment.json'):
            verify_archive_originals(run, self.archive, store=self.store)

    def test_correction_assessment_cannot_hide_nested_rejection(self):
        put = self.put
        def wrap(name, raw):
            if name == 'corrected-output.JSON':
                record = json.loads(raw)
                record.update(role='claim_verifier', run_id=record['binding']['agent_id'],
                              output=dict(record, outcome='rejected'))
                raw = json.dumps(record).encode()
            return put(name, raw)
        self.put = wrap
        with self.assertRaisesRegex(ValueError, 'verifier'):
            self.setup_proposal(correction=True, evidence_only=True)
        run = self.get()
        cycle, = run['evidence_correction']['cycles']
        self.assertNotEqual(cycle['status'], 'accepted')
        self.assertEqual(run['blockers'][cycle['blocker_id']]['status'], 'open')

    def test_lead_envelope_cannot_contradict_frozen_variable_lineage(self):
        put = self.put
        def change(name, raw):
            if name == 'lead.json':
                raw = json.dumps(dict(review_provenance=dict(lead=json.loads(raw)),
                                      key_variables=[], removed_variables=[{'source_variable_id': 999}])).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'lead'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_nested_lead_cannot_mask_an_unresolved_lead_record(self):
        put = self.put
        def change(name, raw):
            if name == 'lead.json':
                lead = json.loads(raw)
                raw = json.dumps(dict(lead=dict(lead, unresolved_issue_count=1),
                                      review_provenance=dict(lead=lead))).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'lead'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_evidence_preflight_rejects_conflicting_request_aliases(self):
        put = self.put
        def change(name, raw):
            if name == 'evidence_preflight.json':
                data = json.loads(raw)
                data['request'] = deepcopy(data['payload'])
                data['request']['evidence_provenance']['lead']['unresolved_material_count'] = 1
                raw = json.dumps(data).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['variable_evidence']['attempt'], 0)

    def test_variable_preflight_rejects_conflicting_request_aliases(self):
        put = self.put
        def change(name, raw):
            if name == 'variables_preflight.json':
                packet = json.loads(raw)
                raw = json.dumps(dict(request=packet, payload=dict(packet, base_version_id=2),
                                      response=dict(status='ready_for_analyst_review'))).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_correction_distinguishes_activity_and_stage_stop_receipts(self):
        from review_recovery import binding
        from review_proposal import verify_archive_originals
        apply = self.apply
        def with_activity(action, **kwargs):
            if action == 'correction_candidate':
                name = 'evidence_verifier'
                run = apply('activity', activity=dict(id=name, kind='agent', stage=name,
                            label='Follow-up', agent_id='helper', input_hash='3'*64, status='running'))
                identity = binding(run, name, name)
                stop = dict(receipt_source='host_controller', binding=identity, host_event_id='helper-stop',
                            state='stopped', host_agent_id='helper')
                with self.assertRaises(ValueError):
                    apply(action, **kwargs)
                kwargs['host_stops']['activity:'+name] = self.put('helper-stop.json', json.dumps(stop).encode())
            return apply(action, **kwargs)
        self.apply = with_activity
        self.setup_proposal(correction=True, evidence_only=True)
        self.restart()
        run = self.get()
        self.assertTrue(run['activities']['evidence_verifier']['historical'])
        verify_archive_originals(run, self.archive, store=self.store)
        for name in ('helper-stop.json', 'host-stop.json'):
            path = self.archive.path('TEST', 'run', name)
            original = path.read_bytes()
            path.write_bytes(b'{}')
            with self.subTest(name=name), self.assertRaisesRegex(RunConflict, name):
                verify_archive_originals(run, self.archive, store=self.store)
            path.write_bytes(original)

    def test_matching_preflight_and_lead_records_still_allow_approval(self):
        put = self.put
        def duplicate(name, raw):
            if name == 'evidence_preflight.json':
                data = json.loads(raw)
                raw = json.dumps(dict(data, request=data['payload'])).encode()
            if name == 'lead.json':
                lead = json.loads(raw)
                raw = json.dumps(dict(lead=lead, review_provenance=dict(lead=lead))).encode()
            if name == 'variables_preflight.json':
                packet = json.loads(raw)
                raw = json.dumps(dict(request=packet, payload=packet,
                                      response=dict(status='ready_for_analyst_review'))).encode()
            return put(name, raw)
        self.put = duplicate
        run = self.approve_and_start(self.setup_proposal())
        self.assertEqual(run['supervision']['decision'], 'approve')

    def test_nested_accepted_assessment_preserves_original_through_approval(self):
        put = self.put
        def wrap(name, raw):
            if name == 'corrected-output.JSON':
                report = json.loads(raw)
                raw = json.dumps(dict(role='claim_verifier', run_id=report['binding']['agent_id'],
                                      input_hash=report['input_hash'], output=report)).encode()
            return put(name, raw)
        self.put = wrap
        run = self.approve_and_start(self.setup_proposal(correction=True))
        self.assertEqual(run['supervision']['decision'], 'approve')
        raw = self.archive.read('TEST', 'run', 'corrected-output.JSON')[0]
        assessment = json.loads(raw)['output']
        self.assertEqual(assessment['outcome'], 'accepted')
        self.assertNotIn('findings', assessment)

    def test_correction_envelope_must_match_the_bound_author(self):
        put = self.put
        def wrap(name, raw):
            if name == 'initial-output.JSON':
                report = json.loads(raw)
                raw = json.dumps(dict(role='claim_verifier', run_id='other',
                    input_hash=report['binding']['input_hash'], output=report)).encode()
            return put(name, raw)
        self.put = wrap
        with self.assertRaisesRegex(ValueError, 'current invocation'):
            self.setup_proposal(correction=True, evidence_only=True)
        self.assertEqual(self.get()['evidence_correction']['cycles'], [])

    def test_adverse_verifier_envelope_blocks_proposal(self):
        put = self.put
        def adverse(name, raw):
            if name == 'evidence_verifier-output.json':
                agent = self.payload['evidence_provenance']['agents'][2]
                agent['outcome'] = 'rejected'
                raw = json.dumps(agent).encode()
            return put(name, raw)
        self.put = adverse
        with self.assertRaisesRegex(RunConflict, 'Unresolved verifier verdict'):
            self.setup_proposal()

    def test_correction_host_cannot_consume_the_last_verifier_attempt(self):
        import review_correction as correction
        from work_supervisor import check_assignment
        run = self.get()
        stage = 'evidence_verifier'
        run['stages']['evidence_assembler']['agent_id'] = 'assembler'
        run['stages']['omission_auditor']['agent_id'] = 'auditor'
        cycle = dict(id='cycle', coordinator_id='lead', status='verifying',
                     original_binding=dict(agent_id='original'), dispatches={
                         'correct': dict(state='rejected', coordinator_host_id='host')})
        run['evidence_correction'] = dict(cycles=[cycle], coordinator_id='lead')
        state = run['stages'][stage]
        state.update(required_input_hash='1'*64, execution_attempts=1)
        for author in ('original', 'host'):
            state['agent_id'] = author
            with self.subTest(author=author, step='prepare'), self.assertRaises(RunConflict):
                check_assignment(run, stage, author, '1'*64)
            for action in ('reserve', 'activate'):
                with self.subTest(author=author, step=action), self.assertRaises(RunConflict):
                    correction.check_gate(run, stage, action, dict(agent_id=author))
        self.assertEqual(state['execution_attempts'], 1)
        check_assignment(run, stage, 'independent', '1'*64)
        correction.check_gate(run, stage, 'reserve', dict(agent_id='independent'))

    def test_rejected_dispatch_does_not_mask_subsequent_manual_progress(self):
        import review_correction as correction
        from review_recovery import linked_execution
        apply = self.apply
        def rejected(task):
            run = self.get()
            cycle = correction.current(run)
            identity = correction.dispatch_binding(run, cycle, task)
            claim = dict(task=task, correction_id=cycle['id'], dispatch_id='correction-'+canonical_hash(identity))
            host = dict(receipt_source='host_controller', host_event_id=task+'-stop', binding=identity)
            def pin(name, obj):
                return self.put(task+'-'+name+'.json', json.dumps(obj).encode())
            apply('correction_dispatch', **claim, claimant_id='test',
                  assignment=pin('plan', correction.assignment_record(run, task)),
                  host_receipt=pin('stop', dict(host, state='stopped')))
            receipt = dict(host, host_event_id=task+'-reply', dispatch_id=claim['dispatch_id'],
                           coordinator_host_id='lead', status='rejected')
            held = apply('correction_dispatch_receipt', **claim, host_receipt=pin('reply', receipt))
            self.assertEqual(held['presentation_status'], 'blocked')

        def manual(action, **kwargs):
            if action == 'correction_candidate':
                rejected('correct')
            if action == 'start' and self.stage == 'evidence_preflight':
                rejected('continue')
            run = apply(action, **kwargs)
            if action == 'correction_candidate':
                self.assertEqual(run['presentation_status'], 'running_correcting_evidence')
            return run
        self.apply = manual
        saved = self.approve_and_start(self.setup_proposal(correction=True))
        self.assertEqual(saved['presentation_status'], 'running')
        self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.apply('complete', lease_id=saved['stages']['save']['lease_id'], saved_version_id=2,
                   artifacts=[self.inp], submission_hash=saved['stages']['scenario_validation']['proposal']['submission_hash'])
        self.restart()
        with self.store.connect() as conn:
            linked = linked_execution(conn, 'TEST', 'run')
        self.assertEqual(linked['presentation_status'], 'awaiting_readback')
        self.assertEqual(self.get()['presentation_status'], 'awaiting_readback')
        self.assertEqual([d['state'] for d in correction.current(self.get())['dispatches'].values()],
                         ['rejected', 'rejected'])

    def test_malformed_rejection_does_not_release_committed_correction(self):
        import review_correction as correction
        run = self.get()
        identity = dict(run_id='run', base_version_id=1, task='correct')
        dispatch_id = 'correction-' + canonical_hash(identity)
        claim = dict(binding=identity, state='committed')
        run['evidence_correction'] = dict(cycles=[dict(id='cycle', coordinator_id='lead',
                                                    dispatches=dict(correct=claim))])
        def acknowledge(host, name):
            record = dict(binding=identity, receipt_source='host_controller', host_event_id='evt',
                          coordinator_host_id=host, status='rejected', dispatch_id=dispatch_id)
            event = self.event('correction_dispatch_receipt', task='correct', correction_id='cycle',
                               host_receipt=self.put(name, json.dumps(record).encode()), dispatch_id=dispatch_id)
            correction.dispatch(self.store, run, event, self.clock)
        for i, host in enumerate(('   ', True, {'name': 'lead'})):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, 'acknowledgement'):
                acknowledge(host, f'invalid-{i}.json')
            self.assertEqual(claim['state'], 'committed')
        acknowledge('lead', 'valid.json')
        self.assertEqual(claim['state'], 'rejected')

    def test_supervised_submission_requires_integer_version_ids(self):
        from review_saved_results import check_submission
        request = dict(work_review_run_id='run', base_version_id=1, dry_run=True)
        with self.store.connect() as conn:
            for key in ('base_version_id', 'expected_latest_version_id'):
                for value in (True, 1.0):
                    with self.subTest(key=key, value=value), self.assertRaises(RunConflict):
                        check_submission(conn, 'TEST', dict(request, **{key: value}))
            self.assertEqual(check_submission(conn, 'TEST', request)['id'], 'run')

    def test_unclassified_stop_holds_verified_bundle(self):
        from review_recovery import recovery_plan
        lease = self.active()['lease_id']
        self.apply('checkpoint_assignment', lease_id=lease,
                   files=[self.put('answer.json', b'{"ok":true}'), self.put('handoff.json', b'{}')])
        run = self.apply('block', lease_id=lease, message='Unclassified stop')
        with self.assertRaisesRegex(ValueError, 'Explicit recoverable failure'):
            self.apply('recover_output', lease_id=lease, worker_stopped=True, reason='Stopped')
        inventory = recovery_plan(self.archive, run)['stages'][self.stage]
        self.assertEqual(inventory['output_state'], 'bundle_verified')
        self.assertEqual(inventory['next_action'], 'classify_failure')
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'classify_failure')

    def test_changed_archive_base_blocks_checkpoint_and_recovery(self):
        from review_recovery import recovery_plan
        state = self.active()
        lease = state['lease_id']
        files = [self.put('answer.json', b'{"ok":true}'), self.put('handoff.json', b'{}')]
        path = self.archive.path('TEST', 'run', 'manifest.json')
        original = path.read_bytes()
        path.write_bytes(json.dumps(dict(json.loads(original), base_version_id=9)).encode())
        def plan():
            return recovery_plan(self.archive, self.get())['stages'][self.stage]['next_action']
        with self.subTest(phase='unsealed'):
            self.assertEqual(plan(), 'reconcile_artifacts')
        from unittest.mock import patch
        import web_server as web
        with patch.object(web, 'evaluation_archive', return_value=self.archive), \
             patch.object(web, 'operational_db_path', return_value=self.root/'ops.db'):
            with self.assertRaisesRegex(ValueError, 'archive'):
                web.validate_review_output_upload('TEST', 'run', dict(path='answer.json'),
                                                  state['output_contract']['binding'])
            with self.assertRaisesRegex(ValueError, 'archive'):
                web.validate_archived_artifacts(self.get(), dict(artifacts=files))
        with self.assertRaisesRegex(ValueError, 'archive'):
            self.apply('checkpoint_assignment', lease_id=lease, files=files)
        self.assertFalse(any(p.startswith('bundle-') for p in self.archive.get('TEST','run')['files']))
        path.write_bytes(original)
        self.apply('checkpoint_assignment', lease_id=lease, files=files)
        sealed = path.read_bytes()
        path.write_bytes(json.dumps(dict(json.loads(sealed), base_version_id=True)).encode())
        self.assertEqual(plan(), 'reconcile_artifacts')
        with self.assertRaisesRegex(ValueError, 'archive'):
            self.apply('complete', lease_id=lease, artifacts=files)
        path.write_bytes(sealed)
        self.apply('complete', lease_id=lease, artifacts=files)

    def test_policy_adoption_checks_supervised_archive_before_pinning(self):
        import review_continuation as continuation
        from unittest.mock import patch
        pin = self.put('policy.md', continuation.policy_document())
        manifest = self.archive.get('TEST', 'run')
        for change in (dict(historical=True), dict(methodology_hashes={}), dict(base_version_id=True)):
            with self.subTest(keys=list(change)), patch.object(self.archive, 'get', return_value=dict(manifest, **change)):
                with self.assertRaisesRegex(ValueError, 'archive'):
                    self.apply('adopt_recovery_policy', policy_version=continuation.VERSION, document=pin, reason='Adopt')
        self.assertEqual(self.get()['revision'], 0)
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION, document=pin, reason='Adopt')

    def test_recovery_validator_cannot_be_replaced_on_a_second_interruption(self):
        import review_continuation as continuation
        from review_recovery import binding, recovery_plan
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Adopt')
        lease = self.active()['lease_id']
        files = [self.put('answer.json', b'{"original":true}'), self.put('handoff.json', b'{}')]
        self.apply('checkpoint_assignment', files=files, lease_id=lease)
        identity = binding(self.get(), self.stage)
        dispatch = continuation.dispatch_identity(identity)
        args = dict(lease_id=lease, dispatch_id=dispatch)
        stop = dict(receipt_source='host_controller', binding=identity, host_agent_id=identity['agent_id'],
                    state='stopped', host_event_id='confirmed')
        self.apply('block', lease_id=lease, failure_kind='infrastructure_interruption', message='Offline')
        self.apply('recovery_dispatch', **args, reason='Resume', claimant_id='test',
                   host_receipt=self.put('stop.json', json.dumps(stop).encode()))
        self.apply('block', lease_id=lease, failure_kind='infrastructure_interruption', message='Offline again')
        def guidance(expected, inventory=None):
            run = self.get()
            self.assertEqual(recovery_plan(self.archive, run)['stages'][self.stage]['next_action'], inventory or expected)
            self.assertEqual(run['supervision']['assignments'][0]['next'], expected)
        with self.subTest(state='committed'):
            guidance('reconcile_delivery')
        ack = dict(receipt_source='host_controller', binding=identity, validator_host_id='reader',
                   dispatch_id=dispatch, status='accepted', host_event_id='ack')
        self.apply('recovery_dispatch_receipt', **args, host_receipt=self.put('ack.json', json.dumps(ack).encode()))
        with self.subTest(state='accepted'):
            guidance('verify_validator_stop')
            self.assertFalse(self.get()['execution_clock_running'])
        for action in ('cancel', 'invalidate', 'recover_output'):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, 'validator'):
                self.apply(action, lease_id=lease, worker_stopped=True, reason='Recover')
        proof = dict(stop, host_agent_id='reader', dispatch_id=dispatch, host_event_id='reader-stopped')
        wrong = self.put('wrong-stop.json', json.dumps(dict(proof, host_agent_id='another-reader')).encode())
        with self.assertRaisesRegex(ValueError, 'validator'):
            self.apply('recover_output', lease_id=lease, worker_stopped=True, reason='Resume originals',
                       host_stops={dispatch:wrong})
        pin = self.put('reader-stop.json', json.dumps(proof).encode())
        run = self.apply('recover_output', lease_id=lease, worker_stopped=True, reason='Resume originals',
                         host_stops={dispatch:pin})
        self.assertEqual(run['recovery_validator_stops'][dispatch], pin)
        self.assertEqual(run['supervision']['author_executions'], 1)
        guidance('validate_originals', 'resume_validation')
        blocked = self.apply('block', lease_id=lease, failure_kind='infrastructure_interruption',
                             message='Another interruption')
        replacement = self.put('other-stop.json', json.dumps(dict(proof, host_event_id='new')).encode())
        with self.assertRaisesRegex(ValueError, 'original'):
            self.apply('recover_output', lease_id=lease, worker_stopped=True, reason='Resume',
                       host_stops={dispatch:replacement})
        self.assertEqual(self.get()['revision'], blocked['revision'])
        run = self.apply('recover_output', lease_id=lease, worker_stopped=True, reason='Resume')
        self.assertEqual(run['recovery_validator_stops'][dispatch], pin)
        from review_proposal import verify_archive_originals
        self.stage = 'omission_auditor'
        with self.assertRaisesRegex(ValueError, 'validator'):
            self.apply('invalidate', reason='Refresh peer', worker_stopped=True,
                       host_stops={dispatch:dict(pin, sha256='0'*64)})
        self.assertEqual(self.get()['revision'], run['revision'])
        verify_archive_originals(run, self.archive, store=self.store)
        for name in ('policy.md', 'stop.json', 'ack.json', 'reader-stop.json'):
            path = self.archive.path('TEST', 'run', name)
            raw = path.read_bytes()
            path.write_bytes(b'{}')
            with self.subTest(file=name), self.assertRaisesRegex(RunConflict, name):
                verify_archive_originals(run, self.archive, store=self.store)
            path.write_bytes(raw)

    def test_adopted_contract_holds_old_proposal(self):
        self.setup_proposal()
        run = self.adopt_after_proposal()
        self.assertEqual(run['presentation_status'], 'blocked')
        self.assertIn('post-adoption', run['supervision']['summary'])
        self.assertNotIn('save', run['supervision']['ready'])

    def test_adopted_contract_holds_old_approval(self):
        pid = self.setup_proposal()
        self.store.operator_decision('run', self.event('decide_proposal', operator='fixture',
            proposal_id=pid, outcome='approve', reason='Reviewed before adoption'))
        run = self.adopt_after_proposal()
        self.assertEqual(run['presentation_status'], 'blocked')
        self.assertEqual(run['supervision']['decision'], 'approve')
        self.assertIn('post-adoption', run['supervision']['summary'])
        self.assertNotIn('save', run['supervision']['ready'])

    def adopt_after_proposal(self):
        import economic_contract_compatibility as compatibility
        document = self.put('policy.md', compatibility.policy_bytes())
        manifest = dict(version=compatibility.FEATURE, run_id='run', base_version_id=1,
                        input_hashes=self.get()['input_hashes'], from_version=compatibility.VERSION,
                        to_version=compatibility.ASSET_VERSION, document=document,
                        reason='Synthetic v2 adoption', revalidation_stages=list(compatibility.REVALIDATE))
        return self.apply('adopt_economic_contract', manifest=self.put('adoption.json', json.dumps(manifest).encode()))

    def test_adoption_cannot_schedule_downstream_work_from_old_gates(self):
        self.setup_proposal()
        self.adopt_after_proposal()
        self.stage = 'scenario_a'
        run = self.apply('invalidate', reason='Rebuild under adopted contract')
        self.assertNotIn(self.stage, run['supervision']['ready'])
        self.assertIn('adoption', run['supervision']['held'][self.stage])
        self.assertEqual(run['supervision']['author_executions'], 11)

    def test_correction_preflight_uses_only_the_declared_json_output(self):
        from review_correction import validate_preflight
        self.setup_proposal(correction=True)
        run = self.get()
        state = run['stages']['evidence_preflight']
        raw = self.archive.read('TEST', 'run', 'evidence_preflight.json')[0]
        notes = self.put('notes.json', raw)
        answer = self.put('answer.JSON', json.dumps(json.loads(raw)['response']).encode())
        state['output_contract'] = dict(outputs=[dict(path=answer['path'], kind='output'),
                                                  dict(path=notes['path'], kind='handoff')])
        with self.subTest(source='handoff'), self.assertRaisesRegex(ValueError, 'preflight'):
            validate_preflight(self.store, run, [answer, notes])
        actual = self.put('paired.JSON', raw)
        state['output_contract']['outputs'][0]['path'] = actual['path']
        validate_preflight(self.store, run, [actual])

    def test_supervised_run_reserves_portable_archive_name_before_first_upload(self):
        args = dict(self.args, symbol='LATE', run_id='First')
        self.store.create(**args)
        self.store.update('First', dict(action='cancel', reason='Not started', event_id='close',
                                        expected_revision=0))
        with self.assertRaisesRegex(RunConflict, 'archive'):
            self.store.create(**dict(args, run_id='FIRST'))
        self.assertEqual(self.store.list('LATE', status='active'), [])

    def test_archive_first_rejects_incompatible_mandatory_originals(self):
        method = next(iter(self.pins))
        support = next(iter(self.contracts))
        crlf = self.archive.read('TEST', 'run', support)[0].replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        cases = [(method, b'wrong', False), (support, b'wrong', False),
                 (method.swapcase(), self.archive.read('TEST', 'run', method)[0], False),
                 (support.swapcase(), crlf, False), (support, crlf, True)]
        for i, (name, raw, valid) in enumerate(cases):
            symbol, run_id = 'ARCH' + str(i), 'archive-' + str(i)
            self.archive.create(symbol, run_id, 1, '2026-12-26T00:00:00Z', self.pins)
            self.archive.upload(symbol, run_id, name, hashlib.sha256(raw).hexdigest(), len(raw), 0,
                                base64.b64encode(raw).decode())
            args = dict(self.args, symbol=symbol, run_id=run_id)
            with self.subTest(name=name, valid=valid):
                if valid:
                    self.assertEqual(self.store.create(**args)['revision'], 0)
                    continue
                with self.assertRaises(ValueError):
                    self.store.create(**args)
                self.assertEqual(self.store.list(symbol), [])
                self.assertEqual(self.archive.read(symbol, run_id, name)[0], raw)

    def test_legacy_creation_cannot_take_supervised_archive_alias(self):
        self.apply('cancel', reason='Closed pilot')
        with self.assertRaisesRegex(RunConflict, 'archive'):
            self.store.create(**dict(self.args, run_id='RUN', supervised=False))
        fresh = self.store.create(**dict(self.args, run_id='other', supervised=False))
        self.assertNotIn('supervisor_version', fresh)

    def test_replacement_preserves_supervised_journal_on_unusable_archive_id(self):
        from review_replacement import replace
        spec = dict(symbol='TEST', base_version_id=1, input_hashes=self.pins,
                    review_kind='full', save_required=False)
        body = dict(event_id='replace', expected_revision=0, reason='New independent review',
                    acknowledge_unverified_workers=True)
        self.archive.create('TEST', 'stale', 2, '2026-12-26T00:00:00Z', self.pins)
        for name in ('_fresh', 'CON', 'RUN', 'stale'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                replace(self.store, 'run', dict(body, replacement=dict(spec, run_id=name)))
        self.assertEqual(self.get()['revision'], 0)
        result = replace(self.store, 'run', dict(body, replacement=dict(spec, run_id='fresh')))
        self.assertFalse(result['replacement']['save_required'])

    def test_supervised_admission_checks_existing_archive_before_claiming_company(self):
        for symbol, run_id, base, historical in [('CASE', 'Run1', 1, False), ('STALE', 'run2', 2, False),
                                                  ('OLD', 'run3', 1, True)]:
            self.archive.create(symbol, run_id, base, '2026-12-26T00:00:00Z', self.pins, historical=historical)
            args = dict(self.args, symbol=symbol, run_id=run_id.lower())
            with self.subTest(symbol=symbol), self.assertRaisesRegex(ValueError, 'archive'):
                self.store.create(**args)
            self.assertEqual(self.store.list(symbol), [])
            self.store.create(**dict(args, run_id='fresh-'+symbol))

    def test_supervised_acceptance_requires_nonempty_component(self):
        receipt = self.save_for_archive()
        self.finish_readback(receipt)
        refs = self.archive_components('run')
        raw = b'\xef\xbb\xbf  {}\n'
        digest = hashlib.sha256(raw).hexdigest()
        self.archive.upload('TEST', 'run', 'empty-report.json', digest, len(raw), 0,
                            base64.b64encode(raw).decode(), 'report')
        blank = dict(run_id='run', path='empty-report.json', sha256=digest)
        with self.assertRaisesRegex(ValueError, 'report'):
            self.accept_components('run', receipt, dict(refs, report=blank))
        self.assertEqual(self.archive.get('TEST', 'run')['status'], 'in_progress')
        self.assertEqual(self.accept_components('run', receipt, refs)['status'], 'accepted')

    def test_supervised_reuse_needs_text_explaining_continued_validity(self):
        self.archive.create('TEST', 'prior', 1, '2026-12-26T00:00:00Z', self.pins)
        prior = self.archive_components('prior')
        self.archive.accept('TEST', 'prior', 9, 'a'*64, prior, lambda *args: None)
        receipt = self.save_for_archive()
        self.finish_readback(receipt)
        refs = self.archive_components('run')
        for invalid in (None, False, [], {}):
            reused = dict(prior['report'], continued_validity=invalid)
            with self.subTest(reason=invalid), self.assertRaisesRegex(ValueError, 'continued.validity'):
                self.accept_components('run', receipt, dict(refs, report=reused))
        self.assertEqual(self.archive.get('TEST', 'run')['status'], 'in_progress')
        reused = dict(prior['report'], continued_validity='The original report still covers this date.')
        self.accept_components('run', receipt, dict(refs, report=reused))

    def test_supervised_admission_requires_portable_archive_identity(self):
        for run_id, symbol in [('_run', 'DEMO'), ('CON', 'DEMO2'), ('other', '.TEST')]:
            with self.subTest(run=run_id, symbol=symbol), self.assertRaises(ValueError):
                self.store.create(**dict(self.args, run_id=run_id, symbol=symbol))

    def test_challenge_cannot_accept_an_archive_from_another_base_or_policy(self):
        ids = self.challenge_reviewers()
        event = self.event('challenge_decision', decision='no_change', reviewers=ids,
                           reason='No change', artifacts=[self.inp])
        original = self.archive
        for n, (base, pins, historical) in enumerate([(2, self.pins, False), (1, {}, False), (1, self.pins, True)]):
            other = EvaluationArchive(self.root / f'other-{n}')
            other.create('TEST', 'run', base, '2026-12-26T00:00:00Z', pins, historical=historical)
            self.archive = self.store.archive = other
            for name in ['full.json', *(agent+'.json' for agent in ids)]:
                self.put(name, original.read('TEST', 'run', name)[0])
            with self.subTest(archive=n), self.assertRaisesRegex(RunConflict, 'archive'):
                self.store.update('run', event)
            self.assertEqual(self.get()['revision'], event['expected_revision'])
        self.archive = self.store.archive = original
        self.assertEqual(self.store.update('run', event)['status'], 'completed')

    def contracted_impact_review(self, stage, extra=()):
        self.stage = stage
        body = dict(id='impact', kind='agent', agent_id='fourth', label='Impact',
                    input_hash=canonical_hash(self.research), status='running')
        if stage is not None:
            body['stage'] = stage
        self.apply('activity', activity=body)
        refs = [dict(path=n, sha256=h, bytes=self.archive.get('TEST','run')['files'][n]['bytes'])
                for n,h in self.pins.items()]
        lease = dict(activity_id='impact', lease_id='impact')
        event = self.event('output_contract', **lease, dependencies=refs + [self.inp, *extra],
                           outputs=[dict(path='impact.json', kind='output'), dict(path='notes.json', kind='handoff')])
        if stage is None:
            del event['stage']
        self.store.update('run', event)
        return lease

    def test_unstaged_impact_review_can_checkpoint_and_recover(self):
        from review_recovery import recovery_plan
        self.challenge_reviewers(canonical_hash(self.research))
        lease = self.contracted_impact_review(None)
        self.assertIn('impact', recovery_plan(self.archive, self.get())['activities'])
        files = [self.put('impact.json', b'{"result":1}'), self.put('notes.json', b'{}')]
        self.apply('checkpoint_assignment', **lease, files=files)
        run = self.apply('activity', activity=dict(id='impact', status='completed', artifacts=files))
        restored = recovery_plan(self.archive, run)['activities']['impact']
        self.assertEqual(restored['output_state'], 'bundle_verified')
        self.assertEqual(restored['next_action'], 'retain_completed')

    def test_challenge_requires_distinct_nonblank_review_originals(self):
        ids = self.challenge_reviewers()
        for name, raw in [('blank', b' \t\n'), ('copy', b'{"reviewer": "one"}'),
                          ('reformatted', b'{ "reviewer":"one" }')]:
            report = self.put(name+'.txt', raw)
            self.apply('activity', activity=dict(id=name, label='Impact', kind='agent', agent_id=name,
                       input_hash='3'*64, status='completed', artifacts=[report]))
            revision = self.get()['revision']
            with self.subTest(case=name), self.assertRaisesRegex(RunConflict, 'independent'):
                self.apply('challenge_decision', decision='no_change', reviewers=ids[:2]+[name],
                           reason='No change', artifacts=[self.inp])
            self.assertEqual(self.get()['revision'], revision)
        self.apply('challenge_decision', decision='no_change', reviewers=ids,
                   reason='No change', artifacts=[self.inp])

    def waiting_author_activity(self, status):
        state = self.get()['stages'][self.stage]
        return self.apply('activity', activity=dict(id='worker-report', stage=self.stage, kind='agent',
                          label='Research', agent_id=state['agent_id'], input_hash=state['input_hash'],
                          status=status, artifacts=[self.put('research-note.txt', b'Original research')]))

    def test_started_activity_holds_matching_waiting_author(self):
        from review_recovery import recovery_plan
        from review_reservations import approve_stop
        release = self.waiting_release()
        self.waiting_author_activity('running')
        self.restart()
        run = self.get()
        with self.assertRaises(RunConflict):
            self.apply('activate', lease_id=release['lease_id'], activation_id='duplicate')
        with self.assertRaises(RunConflict):
            approve_stop(self.store, 'run', self.stage, release, 'operator')
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'reconcile_delivery')
        self.assertEqual(recovery_plan(self.archive, run)['stages'][self.stage]['next_action'], 'reconcile_delivery')

    def test_author_activity_after_local_approval_prevents_release(self):
        from review_reservations import approve_stop
        release = self.waiting_release()
        approve_stop(self.store, 'run', self.stage, release, 'operator')
        run = self.waiting_author_activity('completed')
        with self.assertRaises(RunConflict):
            self.store.update('run', dict(release, expected_revision=run['revision'], event_id='release'))
        self.assertEqual(self.get()['supervision']['assignments'][0]['next'], 'reconcile_delivery')

    def test_host_receipt_conflicts_with_waiting_activation(self):
        self.store.update('run', self.prepare())
        self.check_waiting_receipt()

    def test_host_receipt_conflicts_with_approved_release(self):
        from review_reservations import approve_stop
        release = self.waiting_release()
        approve_stop(self.store, 'run', self.stage, release, 'fixture')
        self.check_waiting_receipt()
        release.update(expected_revision=self.get()['revision'], event_id='late-release')
        with self.assertRaises(RunConflict):
            self.store.update('run', release)

    def check_waiting_receipt(self):
        from review_recovery import recovery_plan
        from review_workflow import stage_node_id
        state = self.get()['stages'][self.stage]
        event = self.event('measurement', node_id=stage_node_id(self.stage, state),
                           milestone='host_started', source='host_receipt', occurred_at=self.clock,
                           artifacts=[self.put('start.json', json.dumps(self.host_record()).encode())])
        event.pop('stage')
        self.store.update('run', event)
        self.restart()
        run = self.get()
        with self.assertRaises(RunConflict):
            self.apply('activate', lease_id=state['lease_id'], activation_id='late')
        self.assertEqual(run['supervision']['author_executions'], 0)
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'reconcile_delivery')
        self.assertEqual(recovery_plan(self.archive, run)['stages'][self.stage]['next_action'], 'reconcile_delivery')

    def test_placeholder_receipts_cannot_establish_host_start(self):
        from review_workflow import stage_node_id
        state = self.active()
        node = stage_node_id(self.stage, state)
        event = self.event('measurement', node_id=node, milestone='host_started',
                           source='host_receipt', occurred_at=self.clock)
        event.pop('stage')
        for i, raw in enumerate((b'{}', b'[  ]', b'null', b'""', b'\xef\xbb\xbf ')):
            pin = self.put(f'placeholder-{i}.json', raw)
            with self.subTest(raw=raw), self.assertRaisesRegex(RunConflict, 'measurement'):
                self.store.update('run', dict(event, artifacts=[pin]))
            self.assertEqual(self.get()['revision'], event['expected_revision'])
        self.assertEqual(self.get()['supervision']['assignments'][0]['next'], 'reconcile_delivery')

    def test_verified_output_milestone_holds_waiting_reservation(self):
        from review_recovery import recovery_plan
        from review_reservations import approve_stop
        from review_workflow import stage_node_id
        release = self.waiting_release()
        state = self.get()['stages'][self.stage]
        event = self.event('measurement', node_id=stage_node_id(self.stage, state),
                           milestone='archive_verified', source='tool_receipt', occurred_at=self.clock,
                           artifacts=[self.put('verified.json', b'{"verified":"answer.json"}')])
        event.pop('stage')
        run = self.store.update('run', event)
        with self.assertRaises(RunConflict):
            self.apply('activate', lease_id=state['lease_id'], activation_id='second-delivery')
        with self.assertRaises(RunConflict):
            approve_stop(self.store, 'run', self.stage, release, 'fixture')
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'reconcile_delivery')
        self.assertEqual(recovery_plan(self.archive, run)['stages'][self.stage]['next_action'], 'reconcile_delivery')
        self.assertEqual(self.get()['supervision']['author_executions'], 0)

    def test_contradictory_outage_receipt_cannot_pause_supervised_review(self):
        raw = (b'{"source":"work_tool_error","code":"progress_warning","code":"environment_offline",'
               b'"environment_id":"fixture","tool_call_id":"call"}')
        observation = dict(kind='executor_unavailable', receipt=self.put('outage.json', raw))
        with self.assertRaises(ValueError):
            self.apply('infrastructure_pause', reason='Reported outage', observation=observation)
        self.assertNotIn('infrastructure_recovery', self.get())

    def test_empty_file_does_not_establish_host_delivery(self):
        from review_workflow import stage_node_id
        state = self.active()
        event = self.event('measurement', node_id=stage_node_id(self.stage, state),
                           milestone='host_started', source='host_receipt', occurred_at=self.clock,
                           artifacts=[self.put('empty.txt', b'')])
        event.pop('stage')
        with self.assertRaisesRegex(RunConflict, 'measurement'):
            self.store.update('run', event)
        self.assertEqual(self.get()['supervision']['assignments'][0]['next'], 'reconcile_delivery')
        event.update(source='coordinator_observation', artifacts=[], milestone='dependencies_ready')
        event.pop('occurred_at')
        self.store.update('run', event)

    def test_supervised_measurement_requires_readable_archived_receipt(self):
        from review_workflow import stage_node_id
        state = self.active()
        raw = json.dumps(self.host_record()).encode()
        pin = self.put('start.json', raw)
        event = self.event('measurement', node_id=stage_node_id(self.stage, state),
                           milestone='host_started', source='host_receipt', occurred_at=self.clock,
                           artifacts=[pin])
        event.pop('stage')
        path = self.archive.path('TEST', 'run', pin['path'])
        path.write_bytes(b'{}')
        with self.assertRaisesRegex(RunConflict, 'measurement'):
            self.store.update('run', event)
        self.assertEqual(self.get()['revision'], event['expected_revision'])
        path.write_bytes(raw)
        run = self.store.update('run', event)
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'await_originals')

    def test_upload_requires_exact_run_even_on_case_insensitive_storage(self):
        from unittest.mock import patch
        self.store.update('run', self.prepare())
        # Emulate the same directory being found under two spellings on any OS.
        path = self.archive.path
        def resolve(symbol, run_id, *parts):
            return path(symbol, run_id.lower(), *parts)
        raw = b'{}'
        with patch.object(self.archive, 'path', resolve), self.assertRaisesRegex(ValueError, 'run'):
            self.archive.upload('TEST', 'RUN', 'answer.json', hashlib.sha256(raw).hexdigest(),
                                len(raw), 0, base64.b64encode(raw).decode())
        self.assertNotIn('answer.json', self.archive.get('TEST', 'run')['files'])

    def test_challenge_requires_independently_recorded_first_passes(self):
        ids = self.challenge_reviewers()
        first = self.get()['activities']['one']['artifacts'][0]
        for name, output, inputs in [
                ('shared', first, []),
                ('empty', self.put('empty.txt', b''), []),
                ('informed', self.put('four.json', b'{"reviewer":"four"}'),
                 [dict(node_id='one', artifacts=[first])])]:
            self.apply('activity', activity=dict(id=name, label='Impact', kind='agent', agent_id=name,
                input_hash='3'*64, status='completed', artifacts=[output], inputs=inputs))
            revision = self.get()['revision']
            with self.subTest(case=name), self.assertRaisesRegex(RunConflict, 'independent'):
                self.apply('challenge_decision', decision='no_change', reviewers=ids[:2]+[name],
                           reason='No change', artifacts=[self.inp])
            self.assertEqual(self.get()['revision'], revision)
        self.apply('challenge_decision', decision='no_change', reviewers=ids,
                   reason='No change', artifacts=[self.inp])

    def test_challenge_cannot_use_a_reformatted_peer_report_as_a_dependency(self):
        ids = self.challenge_reviewers(canonical_hash(self.research))
        copy = self.put('context.json', b'{"reviewer":"one"}')
        lease = self.contracted_impact_review(None, [copy])
        files = [self.put('impact.json', b'{"result":1}'), self.put('notes.json', b'{}')]
        self.apply('checkpoint_assignment', **lease, files=files)
        self.apply('activity', activity=dict(id='impact', status='completed', artifacts=files))
        with self.assertRaisesRegex(RunConflict, 'peer outputs'):
            self.apply('challenge_decision', reviewers=ids[:2]+['impact'], decision='re_evaluate',
                       reason='Material', artifacts=[self.inp])

    def test_challenge_cannot_close_with_damaged_reviewer_bundle(self):
        ids = self.challenge_reviewers(canonical_hash(self.research))
        lease = self.contracted_impact_review(self.stage)
        files = [self.put('impact.json', b'{"result":1}'), self.put('notes.json', b'{}')]
        self.apply('checkpoint_assignment', **lease, files=files)
        run = self.apply('activity', activity=dict(id='impact', status='completed', artifacts=files))
        event = self.event('challenge_decision', reviewers=ids[:2]+['impact'], decision='no_change',
                           reason='Checked all three originals', artifacts=[self.inp])
        manifest = run['activities']['impact']['output_bundle']['manifest']
        path = self.archive.path('TEST', 'run', manifest['path'])
        original = path.read_bytes()
        path.write_bytes(b'{}')
        with self.assertRaisesRegex(RunConflict, 'challenge'):
            self.store.update('run', event)
        self.assertEqual(self.get()['revision'], run['revision'])
        path.write_bytes(original)
        self.assertEqual(self.store.update('run', event)['status'], 'completed')

    def test_restore_rechecks_guidance_for_unchanged_binding(self):
        from unittest.mock import patch
        from tools.review_recovery import restore
        from review_recovery import recovery_plan
        state = self.active()
        self.apply('checkpoint_assignment', lease_id=state['lease_id'],
                   files=[self.put('answer.json', b'{"result":1}'), self.put('handoff.json', b'{}')])
        def request(path):
            if path.endswith('/recovery'):
                return dict(recovery=recovery_plan(self.archive, self.get()))
            return dict(run=self.get())
        def read(prefix, ref, request):
            if self.get()['stages'][self.stage]['status'] == 'running':
                self.apply('block', lease_id=state['lease_id'], message='Needs classification')
            return self.archive.read('TEST', 'run', ref['path'])[0]
        with patch('tools.review_recovery.get_file', read):
            result = restore('run', self.stage, self.root/'originals', request)
        self.assertEqual(result['status'], 'restored_for_inspection')
        self.assertEqual(result['next_action'], 'classify_failure')
        self.assertEqual((self.root/'originals'/'answer.json').read_bytes(), b'{"result":1}')

    def test_restore_honors_global_holds_with_a_verified_bundle(self):
        from review_recovery import recovery_plan
        state = self.active()
        self.apply('checkpoint_assignment', lease_id=state['lease_id'],
                   files=[self.put('answer.json', b'{"result":1}'), self.put('handoff.json', b'{}')])
        stopped = self.apply('block', lease_id=state['lease_id'],
                             failure_kind='infrastructure_interruption', message='Offline')
        receipt = self.put('pause.json', json.dumps(dict(source='work_tool_error',
            code='environment_offline', environment_id='fixture', tool_call_id='call')).encode())
        paused = self.apply('infrastructure_pause', reason='Synthetic outage',
            observation=dict(kind='executor_unavailable', receipt=receipt))
        with self.assertRaisesRegex(RunConflict, 'Infrastructure'):
            self.apply('recover_output', lease_id=state['lease_id'], worker_stopped=True, reason='Resume')
        for run, action in [(stopped, 'resume_validation'), (paused, 'reconcile_infrastructure'),
                            (dict(paused, restore_reconciliation_required=True), 'reconcile_restore')]:
            with self.subTest(action=action):
                status = recovery_plan(self.archive, run)['stages'][self.stage]
                self.assertEqual(status['output_state'], 'bundle_verified')
                self.assertEqual(status['next_action'], action)

    def test_supervised_attempts_require_exact_integer_identity(self):
        from tools.review_recovery import get_run
        from review_recovery import binding
        state = self.active()
        run = self.get()
        for bad in (True, 1.0):
            with self.subTest(attempt=bad), self.assertRaisesRegex(RunConflict, 'attempt'):
                self.apply('heartbeat', lease_id=state['lease_id'], attempt=bad)
            plan = dict(binding=dict(binding(run, self.stage), attempt=bad))
            with self.subTest(binding=bad), self.assertRaises(ValueError):
                get_run(plan, lambda path: dict(run=run))
        self.apply('heartbeat', lease_id=state['lease_id'], attempt=1)

    def test_restore_limits_apply_separately_to_dependencies_and_outputs(self):
        from unittest.mock import patch
        from tools.review_recovery import restore
        from review_recovery import MAX_FILES
        self.active()
        run = self.get()
        contract = run['stages'][self.stage]['output_contract']
        outputs = [dict(path=name, sha256=hashlib.sha256(b'{}').hexdigest(), bytes=2)
                   for name in ['answer.json', 'handoff.json'] + [f'detail-{i}.json' for i in range(MAX_FILES-2)]]
        manifest = dict(version='review_output_bundle_v1', contract=contract,
                        binding=contract['binding'], files=outputs)
        raw = json.dumps(manifest).encode()
        pin = self.put('bundle.json', raw)
        record = dict(output_state='bundle_verified', next_action='resume_validation', dependencies=contract['dependencies'],
                      manifest=pin, binding=contract['binding'])
        def request(path):
            if path.endswith('/recovery'):
                return dict(recovery=dict(symbol='TEST', revision=run['revision'], stages={self.stage:record}))
            return dict(run=run)
        def read(prefix, ref, request):
            return b'{}' if ref in outputs else self.archive.read('TEST', 'run', ref['path'])[0]
        with patch('tools.review_recovery.get_file', read), patch('tools.review_recovery.write_bytes_once') as write:
            result = restore('run', self.stage, self.root/'fresh', request)
            self.assertEqual(result['status'], 'restored_for_validation')
            self.assertEqual(write.call_count, len(contract['dependencies']) + MAX_FILES + 1)
            self.assertEqual(result['files'], contract['dependencies'] + outputs + [pin])
            for name, group in [('oversized', outputs + [dict(outputs[0], path='extra.json')]),
                                ('alias', outputs[:-1] + [dict(outputs[0], path='FULL.json')])]:
                raw = json.dumps(dict(manifest, files=group)).encode()
                record['manifest'] = self.put(name+'-bundle.json', raw)
                write.reset_mock()
                with self.subTest(case=name), self.assertRaises(ValueError):
                    restore('run', self.stage, self.root/'fresh', request)
                write.assert_not_called()

    def test_v2_cannot_capture_a_request_only_pinned_as_an_input(self):
        from review_proposal import _check_proposal_records
        request = self.put('validated-input.json', b'{"dry_run":true}')
        preview = self.put('preview.json', b'{"ok":true}')
        run = self.get()
        state = run['stages']['scenario_validation']
        state['output_contract'] = dict(dependencies=[request], outputs=[
            dict(path='request.json', kind='output'), dict(path='preview.json', kind='companion'),
            dict(path='handoff.json', kind='handoff')])
        original = self.put('request.json', b'{"dry_run":true}')
        state['output_bundle'] = dict(files=[original, preview, self.put('handoff.json', b'{}')])
        _check_proposal_records(run, request, preview)
        run['economic_contract'] = dict(event_id='explicit-adoption')
        with self.assertRaisesRegex(RunConflict, 'declared'):
            _check_proposal_records(run, request, preview)
        _check_proposal_records(run, original, preview)

    def test_proposal_cannot_substitute_attachments_for_contracted_outputs(self):
        with self.assertRaisesRegex(RunConflict, 'declared'):
            self.setup_proposal(substitute_preview=True)
        self.assertNotIn('proposal', self.get()['stages']['scenario_validation'])

    def test_challenge_cannot_close_under_infrastructure_hold(self):
        ids = self.challenge_reviewers()
        receipt = self.put('interruption.json', json.dumps(dict(source='work_tool_error',
            code='environment_offline', environment_id='fixture', tool_call_id='call')).encode())
        paused = self.apply('infrastructure_pause', reason='Synthetic outage',
            observation=dict(kind='executor_unavailable', receipt=receipt))
        with self.assertRaisesRegex(RunConflict, 'Infrastructure'):
            self.apply('challenge_decision', decision='no_change', reviewers=ids,
                       reason='No change', artifacts=[self.inp])
        self.assertEqual(self.get()['revision'], paused['revision'])

    def test_challenge_rechecks_reviewer_originals_and_current_base(self):
        from unittest.mock import Mock
        ids = self.challenge_reviewers()
        event = self.event('challenge_decision', decision='supplement_only', reviewers=ids,
                           reason='No valuation effect', artifacts=[self.inp])
        path = self.archive.path('TEST', 'run', 'one.json')
        raw = path.read_bytes()
        path.write_bytes(b'{}')
        with self.assertRaisesRegex(RunConflict, 'challenge'):
            self.store.update('run', event)
        path.write_bytes(raw)
        with self.assertRaisesRegex(RunConflict, 'challenge'):
            self.store.update('run', dict(event, artifacts=[dict(self.inp, sha256='0'*64)]))
        self.store.base_validator = Mock(side_effect=RunConflict('Base changed'))
        with self.assertRaisesRegex(RunConflict, 'Base changed'):
            self.store.update('run', event)
        self.store.base_validator = Mock()
        self.assertEqual(self.store.update('run', event)['status'], 'completed')

    def test_challenge_cannot_ignore_an_unresolved_review(self):
        ids = self.challenge_reviewers()
        self.apply('activity', activity=dict(id='follow-up', kind='agent', agent_id='four',
                   label='Independent follow-up', input_hash='3'*64, status='running'))
        self.apply('activity', activity=dict(id='follow-up', status='blocked', message='Open finding'),
                   failure_kind='analytical_validation')
        with self.assertRaisesRegex(RunConflict, 'analytical finding'):
            self.apply('challenge_decision', decision='no_change', reviewers=ids,
                       reason='No change', artifacts=[self.inp])

    def test_challenge_escalation_cannot_be_overwritten_to_close_blocked_work(self):
        ids = self.challenge_reviewers()
        decision = self.event('challenge_decision', decision='re_evaluate', reviewers=ids,
                              reason='Material change', artifacts=[self.inp])
        self.store.update('run', decision)
        self.stopped_activation()
        revision = self.get()['revision']
        for outcome in ('no_change', 'supplement_only'):
            with self.subTest(outcome=outcome), self.assertRaisesRegex(RunConflict, 'disposition'):
                self.apply('challenge_decision', decision=outcome, reviewers=ids,
                           reason='Close early', artifacts=[self.inp])
        replay = self.store.update('run', decision)
        self.assertEqual(replay['revision'], revision)
        self.assertEqual(replay['challenge_decision']['decision'], 're_evaluate')

    def test_invalidate_without_replacement_keeps_activated_input(self):
        self.observe_stop(self.stopped_activation())
        self.apply('invalidate', reason='Retire the old attempt', worker_stopped=True)
        self.restart()
        next_event = dict(self.prepare(), outputs=[dict(path='second.json', kind='output'),
                                                   dict(path='second-hand.json', kind='handoff')])
        with self.assertRaisesRegex(RunConflict, 'pinned stage input'):
            self.store.update('run', dict(next_event, role_input=self.put('other.json', json.dumps(self.changed_research).encode())))
        self.store.update('run', next_event)

    def test_prior_author_cannot_switch_to_independent_peer(self):
        self.observe_stop(self.stopped_activation())
        self.apply('retry', worker_stopped=True, reason='Recover after confirmed stop')
        self.restart()
        from review_recovery import binding
        from review_reservations import approve_stop
        waiting = dict(self.prepare(), agent_id='independent',
                       outputs=[dict(path='reserve.json', kind='output'), dict(path='h.json', kind='handoff')])
        identity = binding(self.store.update('run', waiting), self.stage)
        host = dict(receipt_source='host_controller', binding=identity, host_agent_id='independent',
                    host_event_id='never-started', state='stopped', activation_state='never_activated')
        record = dict(version='review_reservation_stop_v1', binding=identity, host_stopped=True,
                      activation_state='never_activated',
                      host_receipt=self.put('never-started.json', json.dumps(host).encode()))
        release = self.event('cancel_reservation', lease_id=identity['lease_id'], worker_stopped=True,
                             reason='No activation', proof=self.put('release.json', json.dumps(record).encode()))
        approve_stop(self.store, 'run', self.stage, release, 'fixture')
        self.store.update('run', release)
        self.stage = 'omission_auditor'
        peer = dict(self.prepare(), outputs=[dict(path='independent.json', kind='output'),
                                             dict(path='other-hand.json', kind='handoff')])
        with self.assertRaisesRegex(RunConflict, 'distinct authors'):
            self.store.update('run', peer)
        with self.assertRaisesRegex(ValueError, 'whitespace'):
            self.store.update('run', dict(peer, agent_id=' worker '))
        self.store.update('run', dict(peer, agent_id='independent'))

    def test_typed_binding_required_for_uploaded_original_and_bundle(self):
        from review_recovery import binding, validate_upload, read_bundle
        self.active()
        run = self.get()
        identity = binding(run, self.stage)
        contract = run['stages'][self.stage]['output_contract']
        wrong = dict(identity, attempt=True)
        with self.assertRaisesRegex(ValueError, 'binding'):
            validate_upload(run, 'answer.json', wrong)
        files = [self.put('answer.json', b'{"answer":1}'), self.put('handoff.json', b'{}')]
        bundle = dict(version='review_output_bundle_v1', binding=identity, contract=contract, files=files)
        for i, change in enumerate((dict(binding=wrong), dict(contract=dict(contract, binding=wrong)))):
            pin = self.put(f'wrong-{i}.json', json.dumps(dict(bundle, **change)).encode())
            with self.subTest(case=i), self.assertRaisesRegex(ValueError, 'registered contract'):
                read_bundle(self.archive, run, self.stage, pin)
        self.apply('checkpoint_assignment', files=files, lease_id=identity['lease_id'])

    def test_missing_hash_cannot_hide_a_commit_bound_by_preview(self):
        run = self.approve_and_start(self.setup_proposal())
        result = self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        version = result['version_id']
        sql = 'UPDATE analysis_versions SET agent_submission_hash=? WHERE id=?'
        self.conn.execute(sql, (None, version))
        self.conn.commit()
        with self.assertRaisesRegex(RunConflict, 'Committed Work'):
            self.apply('cancel', reason='Save response missing')
        self.assertEqual(self.get()['revision'], run['revision'])
        preview = self.conn.execute('SELECT agent_submission_preview_json FROM analysis_versions WHERE id=?',
                                    (version,)).fetchone()[0]
        update = 'UPDATE analysis_versions SET agent_submission_preview_json=? WHERE id=?'
        self.conn.execute(update, (json.dumps(dict(json.loads(preview), work_review_run_id='other')), version))
        self.conn.commit()
        with self.assertRaisesRegex(RunConflict, 'Committed Work'):
            self.apply('cancel', reason='Conflicting preview attribution')
        self.conn.execute(update, (preview, version))
        self.conn.execute(sql, (result['submission_hash'], version))
        self.conn.commit()
        saved = self.apply('reconcile_save', lease_id=run['stages']['save']['lease_id'],
                           saved_version_id=version, submission_hash=result['submission_hash'],
                           artifacts=[self.inp])
        self.assertEqual(saved['supervision']['ready'], ['readback'])

    def test_publication_rechecks_inherited_values_under_the_write_lock(self):
        from unittest.mock import patch
        from review_proposal import check_publication
        self.approve_and_start(self.setup_proposal())
        final = dict(self.payload, dry_run=False)

        def concurrent_edit(*args):
            check_publication(*args)
            # A different request completes while the server verifies originals.
            other = self.web.get_db_connection()
            try:
                other.execute("UPDATE analysis_versions SET business_summary_text='Changed by editor' WHERE id=1")
                other.commit()
            finally:
                other.close()

        with patch('review_proposal.check_publication', side_effect=concurrent_edit):
            with self.assertRaises(self.web.AnalysisConflictError):
                self.web.submit_agent_scenarios(self.conn, 'TEST', final)
        self.assertFalse(self.conn.in_transaction)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 1)

    def test_wrong_archive_generation_blocks_commit_replay_and_reconciliation(self):
        start = self.approve_and_start(self.setup_proposal())
        final = dict(self.payload, dry_run=False)
        result = self.web.submit_agent_scenarios(self.conn, 'TEST', final)
        event = self.event('reconcile_save', lease_id=start['stages']['save']['lease_id'],
                           saved_version_id=result['version_id'], submission_hash=result['submission_hash'],
                           artifacts=[self.put('commit.json', json.dumps(result).encode())])
        manifest = self.archive.path('TEST', 'run', 'manifest.json')
        original = manifest.read_bytes()
        manifest.write_bytes(json.dumps(dict(json.loads(original), historical=True)).encode())
        with self.subTest(path='replay'), self.assertRaises(self.web.AnalysisConflictError):
            self.web.submit_agent_scenarios(self.conn, 'TEST', final)
        with self.subTest(path='reconcile'), self.assertRaises(RunConflict):
            self.store.update('run', event)
        manifest.write_bytes(original)
        self.assertEqual(self.get()['revision'], event['expected_revision'])
        self.assertTrue(self.web.submit_agent_scenarios(self.conn, 'TEST', final)['already_saved'])
        self.assertEqual(self.store.update('run', event)['stages']['save']['status'], 'completed')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 2)

    def test_hash_only_lead_does_not_authorize_scenario_assignments(self):
        put = self.put
        def incomplete(name, raw):
            if name == 'lead.json':
                raw = json.dumps(dict(final_set_hash=json.loads(raw)['final_set_hash'])).encode()
            return put(name, raw)
        self.put = incomplete
        with self.assertRaisesRegex(RunConflict, 'lead adjudication'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_standalone_preflight_and_adopted_lead_lineage_still_allow_scenarios(self):
        from review_proposal import verify_scenario_inputs
        self.setup_proposal()
        run = self.get()
        from economic_contract_compatibility import marker, ASSET_VERSION
        run['economic_contract'] = dict(event_id='explicit-adoption', contract_version=ASSET_VERSION,
                                        manifest=self.put('adoption.json', b'{}'))
        def read(name):
            return json.loads(self.archive.read('TEST', 'run', name)[0])
        response = read('evidence_preflight.json')['response']
        common = read('common.json')
        lineage = dict(final_set_hash=read('lead.json')['final_set_hash'],
                       key_variables=common['key_variables'], removed_variables=common['removed_variables'])
        common['base_case']['asset_inventory'] = []
        # The synthetic adoption includes re-review under the same v2 Base.
        blind = read('variable_evidence-input.json')
        blind['base_case'] = common['base_case']
        run['stages']['variable_evidence']['package']['input'] = self.put('v2-blind.json', json.dumps(blind).encode())
        packet = read('variables_preflight.json')
        packet['base_case'] = common['base_case']
        preflight = dict(request=packet, response=dict(status='ready_for_analyst_review'))
        for stage, data in [('lead', lineage), ('evidence_preflight', response), ('variables_preflight', preflight)]:
            run['stages'][stage]['artifacts'] = [self.put(stage + '-only.json', json.dumps(data).encode())]
        with self.subTest(case='no adoption'), self.assertRaisesRegex(RunConflict, 'adoption'):
            verify_scenario_inputs(run, self.archive, common)
        common.update(economic_contract_adoption=marker(run), asset_inventory=[])
        with self.subTest(case='inventory'), self.assertRaisesRegex(RunConflict, 'inventory'):
            verify_scenario_inputs(run, self.archive, dict(common, asset_inventory=[dict(id='different')]))
        verify_scenario_inputs(run, self.archive, common)
        evidence = run['stages']['evidence_preflight']
        good = evidence['artifacts']
        for field in ('claim_count', 'source_count', 'finding_count', 'gap_count'):
            altered = deepcopy(response)
            altered['evidence_provenance_receipt'][field] = False
            evidence['artifacts'] = [self.put(field + '.json', json.dumps(altered).encode())]
            with self.subTest(field=field), self.assertRaisesRegex(RunConflict, 'evidence_preflight'):
                verify_scenario_inputs(run, self.archive, common)
        evidence['artifacts'] = good
        for stage, message in [('lead', 'lineage'), ('variables_preflight', 'variables_preflight')]:
            state = run['stages'][stage]
            pair = state['artifacts']
            state['artifacts'] = [self.put('prior-' + stage + '.json',
                                          self.archive.read('TEST', 'run', stage + '.json')[0]
                                          if stage == 'lead' else json.dumps(packet).encode())]
            with self.subTest(stage=stage), self.assertRaisesRegex(RunConflict, message):
                verify_scenario_inputs(run, self.archive, common)
            state['artifacts'] = pair
        del run['economic_contract']
        del common['economic_contract_adoption']
        with self.assertRaisesRegex(RunConflict, 'lead adjudication'):
            verify_scenario_inputs(run, self.archive, common)

    def test_unrelated_evidence_agents_cannot_authorize_scenario_assignments(self):
        put = self.put
        def unrelated(name, raw):
            if name == 'evidence_preflight.json':
                response = json.loads(raw)['response']
                response['evidence_provenance_receipt']['agent_run_ids']['claim_verifier'] = 'previous-worker'
                raw = json.dumps(response).encode()
            return put(name, raw)
        self.put = unrelated
        with self.assertRaisesRegex(RunConflict, 'evidence_preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def match_base_scores_to_proposal(self):
        first = self.payload['key_variables'][0]
        self.conn.execute('UPDATE analysis_version_key_variables SET confidence=?, importance=? WHERE id=?',
                          (first['confidence'], first['importance'], first['source_variable_ids'][0]))
        self.conn.commit()

    def test_approved_variable_justification_cannot_disappear_after_base_edit(self):
        self.approve_and_start(self.setup_proposal())
        self.match_base_scores_to_proposal()
        with self.assertRaises(self.web.AnalysisConflictError):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 1)

    def test_committed_variable_review_survives_later_base_edit(self):
        receipt = self.save_for_archive()
        self.match_base_scores_to_proposal()
        replay = self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.assertTrue(replay['already_saved'])
        self.finish_readback(receipt)
        self.assertEqual(self.get()['status'], 'completed')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 2)

    def test_previously_committed_preview_without_change_record_remains_verifiable(self):
        from review_proposal import fingerprint
        receipt = self.save_for_archive()
        row = dict(self.conn.execute('SELECT * FROM analysis_versions WHERE id=?',
                                     (receipt['saved_version_id'],)).fetchone())
        preview = json.loads(row['agent_submission_preview_json'])
        del preview['variable_change_review'], preview['scenario_pass_quality_scores']
        row['agent_submission_preview_json'] = json.dumps(preview)
        run = self.get()
        proposal = run['stages']['scenario_validation']['proposal']
        proposal['result_hash'] = fingerprint(dict(preview, dry_run=True))
        self.assertEqual(self.web._verified_supervised_result(self.conn, run, row), preview)

    def test_retired_host_evidence_is_still_required_for_archive_integrity(self):
        from review_proposal import verify_archive_originals
        self.observe_stop(self.stopped_activation())
        self.apply('retry', worker_stopped=True, reason='Retry the same input')
        run = self.get()
        verify_archive_originals(run, self.archive, store=self.store)
        self.archive.path('TEST', 'run', 'stop.json').unlink()
        with self.assertRaisesRegex(RunConflict, 'stop.json'):
            verify_archive_originals(run, self.archive, store=self.store)

    def test_saved_pass_quality_must_match_approval(self):
        receipt = self.save_for_archive()
        key = receipt['saved_version_id']
        sql = 'UPDATE analysis_version_scenario_passes SET quality_score=? WHERE analysis_version_id=? AND pass_index=1'
        original = self.conn.execute('SELECT quality_score FROM analysis_version_scenario_passes '
                                     'WHERE analysis_version_id=? AND pass_index=1', (key,)).fetchone()[0]
        self.conn.execute(sql, (original - 1, key))
        self.conn.commit()
        with self.assertRaises(self.web.AnalysisConflictError):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        with self.assertRaises(RunConflict):
            self.web.validate_review_readback(self.get(), key)
        self.conn.execute(sql, (original, key))
        self.conn.commit()
        self.finish_readback(receipt)

    def test_acceptance_requires_retired_and_unbundled_originals(self):
        author = self.author
        def revise(stage, agent, data):
            if stage == 'evidence_assembler':
                author(stage, agent, data, prefix='prior-')
                self.apply('invalidate', reason='Repeat the independent research pass')
            author(stage, agent, data)
        self.author = revise
        self.apply('activity', activity=dict(id='notes', kind='system', label='Input checks', status='completed',
                                             artifacts=[self.put('notes.json', b'{"checked":true}')]))
        receipt = self.save_for_archive()
        self.finish_readback(receipt)
        refs = self.archive_components('run')
        for name in ('prior-evidence_assembler-output.json', 'notes.json'):
            path = self.archive.path('TEST', 'run', name)
            original = path.read_bytes()
            try:
                path.write_bytes(b'damaged')
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'archive'):
                    self.accept_components('run', receipt, refs)
            finally:
                path.write_bytes(original)
        self.assertEqual(self.archive.get('TEST', 'run')['status'], 'in_progress')
        self.assertEqual(self.accept_components('run', receipt, refs)['status'], 'accepted')

    def test_inherited_business_description_cannot_change_after_approval(self):
        self.approve_and_start(self.setup_proposal())
        self.assertNotIn('business_summary', self.payload)
        original = self.conn.execute('SELECT business_summary_text FROM analysis_versions WHERE id=1').fetchone()[0]
        sql = 'UPDATE analysis_versions SET business_summary_text=? WHERE id=1'
        self.conn.execute(sql, ('New summary after approval',))
        self.conn.commit()
        final = dict(self.payload, dry_run=False)
        with self.assertRaises(self.web.AnalysisConflictError):
            self.web.submit_agent_scenarios(self.conn, 'TEST', final)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 1)
        self.conn.execute(sql, (original,))
        self.conn.commit()
        result = self.web.submit_agent_scenarios(self.conn, 'TEST', final)
        self.assertEqual(result['version_id'], 2)
        self.assertEqual(result['business_description']['business_summary'], original.strip())
        self.conn.execute(sql, ('Edited Base after commit',))
        self.conn.commit()
        replay = self.web.submit_agent_scenarios(self.conn, 'TEST', final)
        self.assertTrue(replay['already_saved'])
        self.assertEqual(replay['business_description'], result['business_description'])

    def test_damaged_preview_binding_cannot_hide_approved_commit_from_cancellation(self):
        run = self.approve_and_start(self.setup_proposal())
        result = self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        version = result['version_id']
        raw = self.conn.execute('SELECT agent_submission_preview_json FROM analysis_versions WHERE id=?',
                                (version,)).fetchone()[0]
        update = 'UPDATE analysis_versions SET agent_submission_preview_json=? WHERE id=?'
        self.conn.execute(update, (json.dumps(dict(json.loads(raw), work_review_run_id='other')), version))
        self.conn.commit()
        with self.assertRaisesRegex(RunConflict, 'Committed Work'):
            self.apply('cancel', reason='Lost save response')
        self.assertEqual(self.get()['revision'], run['revision'])
        self.conn.execute(update, (raw, version))
        self.conn.commit()
        saved = self.apply('reconcile_save', lease_id=run['stages']['save']['lease_id'],
                           saved_version_id=version, submission_hash=result['submission_hash'],
                           artifacts=[self.put('commit.json', json.dumps(result).encode())])
        self.assertEqual(saved['supervision']['ready'], ['readback'])

    def test_verifier_requires_original_independent_research(self):
        # Preserve support for a full agent record as well as a standalone output.
        put = self.put
        def envelope(name, raw):
            if name == 'evidence_assembler-output.json':
                agent = self.payload['evidence_provenance']['agents'][0]
                raw = json.dumps(agent).encode()
            return put(name, raw)
        self.put = envelope
        update = self.store.update
        def checked(key, event):
            if event['action'] == 'prepare_assignment' and event['stage'] == 'evidence_verifier':
                candidate = json.loads(self.archive.read('TEST', 'run', event['role_input']['path'])[0])
                for role in ('assembler', 'omission_auditor'):
                    altered = deepcopy(candidate)
                    altered[role]['findings'].append(dict(id='late', detail='Changed after checkpoint'))
                    pin = self.put(role + '-altered.json', json.dumps(altered).encode())
                    with self.subTest(role=role), self.assertRaisesRegex(RunConflict, 'original'):
                        update(key, dict(event, role_input=pin))
                self.assertEqual(self.get()['revision'], event['expected_revision'])
            if event['action'] == 'activate' and event['stage'] == 'evidence_verifier':
                path = self.archive.path('TEST', 'run', 'omission_auditor-output.json')
                original = path.read_bytes()
                try:
                    path.write_bytes(b'{}')
                    with self.assertRaises(ValueError):
                        update(key, event)
                    self.assertEqual(self.get()['supervision']['author_executions'], 2)
                finally:
                    path.write_bytes(original)
            return update(key, event)
        self.store.update = checked
        self.setup_proposal()

    def test_variable_review_requires_blind_current_preflight_input(self):
        update = self.store.update
        def checked(key, event):
            if event['action'] == 'prepare_assignment' and event['stage'] == 'variable_evidence':
                blind = json.loads(self.archive.read('TEST', 'run', event['role_input']['path'])[0])
                scored = deepcopy(blind)
                scored['variables'][0]['confidence'] = 8
                altered = deepcopy(blind)
                altered['variables'][0]['variable_text'] = 'Different predecessor'
                for i, bad in enumerate([scored, altered, dict(blind, symbol='OTHER'), dict(blind, base_version_id=True),
                                         dict(blind, core_evidence_pack={'stale':True})]):
                    pin = self.put(f'blind-{i}.json', json.dumps(bad).encode())
                    with self.subTest(case=i), self.assertRaises(RunConflict):
                        update(key, dict(event, role_input=pin))
                self.assertEqual(self.get()['revision'], event['expected_revision'])
            if event['action'] == 'activate' and event['stage'] == 'variable_evidence':
                row = self.conn.execute('SELECT id, variable_text FROM analysis_version_key_variables ORDER BY id').fetchone()
                with self.conn:
                    self.conn.execute("UPDATE analysis_version_key_variables SET variable_text='revised' WHERE id=?", (row['id'],))
                try:
                    with self.assertRaisesRegex(RunConflict, 'score-blind'):
                        update(key, event)
                finally:
                    with self.conn:
                        self.conn.execute('UPDATE analysis_version_key_variables SET variable_text=? WHERE id=?',
                                          (row['variable_text'], row['id']))
                for name in ('evidence_preflight.json', 'evidence_verifier-output.json'):
                    path = self.archive.path('TEST', 'run', name)
                    original = path.read_bytes()
                    try:
                        path.write_bytes(b'{}')
                        with self.subTest(name=name), self.assertRaises(ValueError):
                            update(key, event)
                        self.assertEqual(self.get()['supervision']['author_executions'], 3)
                    finally:
                        path.write_bytes(original)
            return update(key, event)
        self.store.update = checked
        self.setup_proposal()

    def test_scenarios_cannot_use_base_changed_after_blind_review(self):
        put = self.put
        def changed(name, raw):
            if name in ('variables_preflight.json', 'common.json'):
                data = json.loads(raw)
                data['base_case']['late_change'] = 'unreviewed'
                raw = json.dumps(data).encode()
            return put(name, raw)
        self.put = changed
        with self.assertRaisesRegex(RunConflict, 'blind'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_false_is_not_a_lead_issue_count(self):
        put = self.put
        def changed(name, raw):
            if name == 'lead.json':
                data = json.loads(raw)
                data['unresolved_issue_count'] = False
                raw = json.dumps(data).encode()
            return put(name, raw)
        self.put = changed
        with self.assertRaisesRegex(RunConflict, 'lead'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_scenario_inputs_checked_before_consuming_attempts(self):
        update = self.store.update
        def checked(key, event):
            if event['action'] == 'prepare_assignment' and event['stage'] == 'scenario_a':
                common = json.loads(self.archive.read('TEST', 'run', 'common.json')[0])
                changed = deepcopy(common)
                changed['key_variables'][0]['confidence'] = 8.125
                different_lead = deepcopy(common)
                different_lead['key_variables'][0]['justification'] = 'Changed after adjudication'
                for i, bad in enumerate([{'a': 1}, changed, different_lead, dict(common, base_case={'old': True}),
                                         dict(common, core_evidence_pack={'old': True}),
                                         dict(common, removed_variables=[{'id': 42}])]):
                    pin = self.put(f'bad-common-{i}.json', json.dumps(bad).encode())
                    with self.subTest(case=i), self.assertRaises(RunConflict):
                        update(key, dict(event, role_input=pin))
                self.assertEqual(self.get()['revision'], event['expected_revision'])
                self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)
            if event['action'] == 'activate' and event['stage'] == 'scenario_a':
                for name in ('lead.json', 'variable_challenger-output.json', 'variables_preflight.json'):
                    pin = self.archive.path('TEST', 'run', name)
                    original = pin.read_bytes()
                    try:
                        pin.write_bytes(b'{}')
                        with self.subTest(name=name), self.assertRaises(ValueError):
                            update(key, event)
                        self.assertEqual(self.get()['revision'], event['expected_revision'])
                    finally:
                        pin.write_bytes(original)
            return update(key, event)
        self.store.update = checked
        self.setup_proposal()

    def test_malformed_stage_cannot_break_supervised_journal_readback(self):
        event = dict(self.event('cancel', reason='Test closure'), stage=1)
        with self.assertRaises(ValueError):
            self.store.update('run', event)
        self.assertEqual(self.get()['revision'], 0)
        self.apply('cancel', reason='Test closure')
        # Old journals can contain the invalid optional label. They must stay readable.
        with self.store.connect() as conn:
            conn.execute("UPDATE work_review_events SET data=json_set(data,'$.stage',1) WHERE run_id='run'")
        self.restart()
        self.assertEqual(self.get()['status'], 'cancelled')

    def test_recovery_guidance_honors_unresolved_host_and_material_blockers(self):
        import review_continuation as continuation
        from review_recovery import recovery_plan
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Adopt')
        lease = self.active()['lease_id']
        files = [self.put('answer.json', b'{"a":1}'), self.put('handoff.json', b'{}')]
        self.apply('checkpoint_assignment', files=files, lease_id=lease)
        self.apply('block', lease_id=lease, failure_kind='infrastructure_interruption', message='Offline')
        for category, expected in [('host_uncertain', 'reconcile_delivery'),
                                   ('unsupported_contract', 'resolve_blocker')]:
            run = self.apply('classify_blocker', lease_id=lease, blocker=dict(id=category,
                category=category, owner='coordinator', reason='Needs inspection',
                remediation='Inspect receipt', completion_criteria='Resolved', evidence=[self.inp]))
            with self.assertRaises(RunConflict):
                self.apply('recover_output', lease_id=lease, worker_stopped=True, reason='Resume')
            with self.subTest(category=category):
                plan = recovery_plan(self.archive, run)['stages'][self.stage]
                self.assertEqual(plan['next_action'], expected)
                self.assertEqual(run['supervision']['assignments'][0]['next'], expected)
            self.apply('resolve_blocker', blocker_id=category, reason='Checked', evidence=files)
        plan = recovery_plan(self.archive, self.get())['stages'][self.stage]
        self.assertEqual(plan['next_action'], 'resume_validation')
        self.apply('recover_output', lease_id=lease, worker_stopped=True, reason='Confirmed stopped')

    def test_recovered_operational_blocker_can_be_resolved_with_proof_after_restart(self):
        import review_continuation as continuation
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Adopt')
        lease = self.active()['lease_id']
        files = [self.put('answer.json', b'{"a":1}'), self.put('handoff.json', b'{}')]
        self.apply('checkpoint_assignment', files=files, lease_id=lease)
        self.apply('classify_blocker', lease_id=lease, blocker=dict(id='offline',
            category='infrastructure_interruption', owner='coordinator', reason='Lost connection',
            remediation='Read originals', completion_criteria='Outputs validated', evidence=[self.inp]))
        self.apply('recover_output', lease_id=lease, worker_stopped=True, reason='Confirmed stopped')
        self.apply('complete', lease_id=lease, artifacts=files)
        self.restart()
        self.assertEqual(self.get()['blockers']['offline']['status'], 'recovery_started')
        args = dict(blocker_id='offline', reason='Validated recovered originals', evidence=files)
        result = self.apply('resolve_blocker', **args)
        self.assertEqual(result['blockers']['offline']['status'], 'resolved')
        with self.assertRaises(ValueError):
            self.apply('resolve_blocker', **args)

    def test_saved_author_inputs_and_outputs_must_survive_readback_and_replay(self):
        start = self.approve_and_start(self.setup_proposal())
        final = dict(self.payload, dry_run=False)
        result = self.web.submit_agent_scenarios(self.conn, 'TEST', final)
        version = result['version_id']
        receipt = dict(saved_version_id=version, submission_hash=result['submission_hash'],
                       artifacts=[self.put('commit.json', json.dumps(result).encode())])
        self.apply('complete', lease_id=start['stages']['save']['lease_id'], **receipt)
        self.stage = 'readback'
        run = self.apply('start', agent_id='reader', input_hash='3'*64)
        event = self.event('complete', lease_id=run['stages']['readback']['lease_id'], **receipt)
        for table, field, altered in [
                ('analysis_versions', 'symbol', 'OTHER'),
                ('analysis_versions', 'source_trigger', 'manual'),
                ('analysis_versions', 'core_evidence_generated_at', '2020-01-01T00:00:00Z'),
                ('analysis_versions', 'company_name', 'Different company'),
                ('analysis_versions', 'business_model_text', 'Different business model'),
                ('analysis_versions', 'business_summary_text', 'Different summary'),
                ('analysis_versions', 'core_evidence_pack_json', '{}'),
                ('analysis_versions', 'raw_ai_response', '{}'),
                ('analysis_version_key_variables', 'confidence', 8.125),
                ('analysis_version_key_variables', 'source_variable_ids_json', '[true]'),
                ('analysis_version_scenario_passes', 'parsed_json', '{}'),
                ('analysis_version_scenario_passes', 'is_outlier', 5)]:
            key = 'id' if table == 'analysis_versions' else 'analysis_version_id'
            row = self.conn.execute(f'SELECT id, {field} FROM {table} WHERE {key}=? ORDER BY id LIMIT 1',
                                    (version,)).fetchone()
            def set_value(value):
                self.conn.execute(f'UPDATE {table} SET {field}=? WHERE id=?', (value, row['id']))
                self.conn.commit()
            set_value(altered)
            try:
                with self.subTest(field=field, path='replay'), self.assertRaises(self.web.AnalysisConflictError):
                    self.web.submit_agent_scenarios(self.conn, 'TEST', final)
                with self.subTest(field=field, path='readback'), self.assertRaises(RunConflict):
                    self.store.update('run', event)
            finally:
                set_value(row[field])
        path = self.archive.path('TEST', 'run', 'request.json')
        original = path.read_bytes()
        path.write_bytes(b'{}')
        with self.assertRaisesRegex(RunConflict, 'approved request'):
            self.store.update('run', event)
        path.write_bytes(original)
        self.assertEqual(self.get()['revision'], run['revision'])
        self.assertEqual(self.store.update('run', event)['status'], 'completed')

    def test_supervisor_and_graph_share_host_start_freshness(self):
        from review_workflow import stage_node_id
        state = self.active()
        self.clock += 210
        node = stage_node_id(self.stage, state)
        event = self.event('measurement', node_id=node, milestone='host_started', source='host_receipt',
                           occurred_at=self.clock, artifacts=[self.put('started.json', json.dumps(self.host_record()).encode())])
        event.pop('stage')
        run = self.store.update('run', event)
        self.assertNotIn(node, run['progress_warning_nodes'])
        self.assertFalse(run['supervision']['assignments'][0]['stale'])
        self.clock += 181
        run = self.get()
        self.assertIn(node, run['progress_warning_nodes'])
        self.assertTrue(run['supervision']['assignments'][0]['stale'])

    def test_waiting_reservation_does_not_need_missing_originals(self):
        from review_recovery import recovery_plan
        run = self.store.update('run', self.prepare())
        state = run['stages'][self.stage]
        self.restart()
        recovery = recovery_plan(self.archive, self.get())['stages'][self.stage]
        self.assertEqual(recovery['next_action'], 'check_activation')
        self.assertEqual(recovery['missing_files'], [])
        self.apply('block', lease_id=state['lease_id'], message='No delivery confirmation')
        recovery = recovery_plan(self.archive, self.get())['stages'][self.stage]
        self.assertEqual(recovery['next_action'], 'verify_never_activated')

    def test_correction_dispatch_cannot_reopen_approval_wait(self):
        import review_correction as correction
        from tools.review_corrector import orchestrate
        self.setup_proposal(correction=True)
        run = self.get()
        cycle = correction.current(run)
        identity = correction.dispatch_binding(run, cycle, 'continue')
        dispatch_id = 'correction-' + canonical_hash(identity)
        assignment = self.put('late.json', json.dumps(correction.assignment_record(run, 'continue')).encode())
        stop = self.put('late-stop.json', json.dumps(dict(receipt_source='host_controller',
                        binding=identity, state='stopped', host_event_id='late')).encode())
        with self.subTest(path='planner'):
            self.assertIsNone(orchestrate('run', lambda path: {'run': run})['task'])
        from unittest.mock import Mock
        host = Mock()
        self.assertEqual(orchestrate('run', lambda path: {'run': run}, host)['status'], 'held')
        host.status.assert_not_called()
        host.dispatch_evidence_correction.assert_not_called()
        with self.assertRaisesRegex(RunConflict, 'already'):
            self.apply('correction_dispatch', correction_id=cycle['id'], task='continue',
                       dispatch_id=dispatch_id, claimant_id='test', assignment=assignment, host_receipt=stop)
        self.assertEqual(self.get()['revision'], run['revision'])

    def test_stale_evidence_preflight_cannot_validate_proposal(self):
        put = self.put
        def stale(name, raw):
            if name == 'evidence_preflight.json':
                data = json.loads(raw)
                data['response']['evidence_provenance_receipt']['claim_count'] += 1
                raw = json.dumps(data).encode()
            return put(name, raw)
        self.put = stale
        with self.assertRaisesRegex(RunConflict, 'evidence_preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_reviewed_variable_aliases_allow_only_consistent_duplicates(self):
        from agentic_review_provenance import matches_reviewed_variable
        short = dict(variable='Claim', type='Bullish', confidence=6, importance=7, driver_category='Core Driver')
        long = dict(variable_text='Claim', variable_type='Bullish', confidence=6, importance=7,
                    driver_category='Core Driver')
        both = {**short, **long}
        self.assertTrue(matches_reviewed_variable(short, long))
        self.assertTrue(matches_reviewed_variable(long, short))
        self.assertTrue(matches_reviewed_variable(both, both))
        for changed in (dict(both, type='Bearish'), dict(both, variable_text='Different')):
            self.assertFalse(matches_reviewed_variable(changed, both))
            self.assertFalse(matches_reviewed_variable(both, changed))

    def test_conflicting_variable_aliases_cannot_change_the_preflight_claim(self):
        put = self.put
        def changed(name, raw):
            if name == 'variables_preflight.json':
                packet = self.payload['key_variable_review_packet']
                item = packet['key_variables'][0]
                item['variable'] = item['variable_text']
                item['variable_text'] = 'A different five-year claim reviewed against the Base'
                raw = json.dumps(packet).encode()
            return put(name, raw)
        self.put = changed
        with self.assertRaisesRegex(RunConflict, 'variables_preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_blocking_review_packet_stops_scenario_reservation(self):
        put = self.put
        def changed(name, raw):
            if name == 'variables_preflight.json':
                packet = json.loads(raw)
                del packet['key_variables'][0]['review']['value_bridge']
                raw = json.dumps(packet).encode()
            return put(name, raw)
        self.put = changed
        with self.assertRaisesRegex(RunConflict, 'variables_preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_stale_variable_support_receipt_cannot_validate_proposal(self):
        from key_variable_review_preflight import review_key_variable_packet
        put = self.put
        def changed(name, raw):
            if name == 'variables_preflight.json':
                packet = json.loads(raw)
                prior = deepcopy(packet)
                first = prior['key_variables'][0]
                first['confidence'] = 1.2 if first['confidence'] != 1.2 else 8.4
                result = review_key_variable_packet(prior)
                self.assertEqual(result['status'], 'ready_for_analyst_review')
                self.assertNotEqual(result['support_preview'], review_key_variable_packet(packet)['support_preview'])
                raw = json.dumps(dict(request=packet, response=result)).encode()
            return put(name, raw)
        self.put = changed
        with self.assertRaisesRegex(RunConflict, 'variables_preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_incomplete_original_variable_review_stops_scenario_reservation(self):
        put = self.put
        def changed(name, raw):
            if name == 'variable_impact-output.json':
                reviewer = json.loads(raw)
                reviewer['records'].pop()
                raw = json.dumps(reviewer).encode()
            return put(name, raw)
        self.put = changed
        with self.assertRaisesRegex(RunConflict, '[Rr]eviewer'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_unrelated_variables_preflight_cannot_validate_proposal(self):
        put = self.put
        def stale(name, raw):
            if name == 'variables_preflight.json':
                data = json.loads(raw)
                data['key_variables'][0]['confidence'] = 1.2
                raw = json.dumps(dict(request=data, response={'status':'ready_for_analyst_review'})).encode()
            return put(name, raw)
        self.put = stale
        with self.assertRaisesRegex(RunConflict, 'variables_preflight'):
            self.setup_proposal()

    def test_stage_metadata_cannot_redirect_the_execution_clock(self):
        lease = self.active()['lease_id']
        # A stage event is keyed by its lease even if a client echoes activity metadata.
        run = self.apply('block', lease_id=lease, message='Offline',
                         failure_kind='infrastructure_interruption', activity={'id': 'other'})
        self.assertFalse(run['execution_clock_running'])
        self.clock += 30
        self.assertEqual(self.get()['execution_excluded_seconds'], 30)

    def test_historical_non_activity_metadata_keeps_supervised_run_readable(self):
        self.active()
        with self.store.connect() as conn:
            conn.execute("""UPDATE work_review_events SET data=json_set(data,'$.activity.id',42)
                            WHERE run_id='run' AND json_extract(data,'$.action')='activate'""")
        self.restart()
        self.assertTrue(self.get()['execution_clock_running'])
        self.assertEqual(self.get()['supervision']['author_executions'], 1)

    def test_correction_cannot_change_an_unrelated_anchor_type(self):
        put = self.put
        def change(name, raw):
            if name in {'initial-input.json', 'candidate.json', 'corrected-input.json'}:
                data = json.loads(raw)
                data['claims'][0]['anchors'][0]['page'] = 1 if name == 'initial-input.json' else True
                raw = json.dumps(data).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(ValueError, 'Unchanged facts'):
            self.setup_proposal(correction=True, evidence_only=True)
        run = self.get()
        self.assertEqual(run['evidence_correction']['cycles'][0]['status'], 'queued')
        self.assertEqual(run['stages']['evidence_verifier']['execution_attempts'], 1)

    def test_rejected_correction_pauses_execution_until_work_resumes(self):
        run = self.setup_proposal(correction=True, assessment={'outcome': 'rejected'})
        self.assertEqual(run['stages']['evidence_verifier']['status'], 'blocked')
        self.assertFalse(run['execution_clock_running'])
        self.clock += 17
        self.assertEqual(self.get()['execution_elapsed_seconds'], run['execution_elapsed_seconds'])

    def test_missing_finding_detail_cannot_break_supervised_journal(self):
        put = self.put
        def change(name, raw):
            if name == 'initial-output.JSON':
                data = json.loads(raw)
                del data['findings'][0]['detail']
                raw = json.dumps(data).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(ValueError, 'finding detail'):
            self.setup_proposal(correction=True, evidence_only=True)
        self.assertEqual(self.get()['evidence_correction']['cycles'], [])
        self.assertNotIn('output_bundle', self.get()['stages']['evidence_verifier'])

    def test_prior_acceptance_cannot_dispatch_with_an_unresolved_request(self):
        import review_correction as correction
        run = self.setup_proposal(correction=True, assessment=dict(correction_requests=[
            dict(path='/reporting_context/material_facts/0', finding_id='F2')]))
        # Older supervised journals could mark this contradictory report accepted.
        cycle = correction.current(run)
        cycle['status'] = 'accepted'
        identity = correction.dispatch_binding(run, cycle, 'continue')
        assignment = self.put('continue.json', json.dumps(correction.assignment_record(run, 'continue')).encode())
        stop = self.put('ready.json', json.dumps(dict(receipt_source='host_controller',
                        binding=identity, state='stopped', host_event_id='ready')).encode())
        event = self.event('correction_dispatch', task='continue', claimant_id='test',
                           dispatch_id='correction-' + canonical_hash(identity),
                           correction_id=cycle['id'], assignment=assignment, host_receipt=stop)
        with self.assertRaisesRegex(RunConflict, 'still requests correction'):
            correction.dispatch(self.store, run, event, self.clock)
        self.assertEqual(cycle['dispatches'], {})

    def test_unresolved_request_prevents_correction_acceptance(self):
        from tools.review_corrector import orchestrate
        run = self.setup_proposal(correction=True, assessment=dict(correction_requests=[
            dict(path='/reporting_context/material_facts/0', finding_id='F2')]))
        cycle = run['evidence_correction']['cycles'][0]
        self.assertEqual(cycle['status'], 'held')
        self.assertEqual(run['blockers'][cycle['blocker_id']]['status'], 'open')
        self.assertEqual(run['stages']['evidence_verifier']['status'], 'blocked')
        self.assertEqual(cycle['assessment']['path'], 'corrected-output.JSON')
        self.assertIsNone(orchestrate('run', lambda route: {'run': run})['task'])
        self.assertNotIn('evidence_preflight', run['supervision']['ready'])
        # A missing historical description must not prevent journal or graph readback.
        with self.store.connect() as conn:
            conn.execute("""UPDATE work_review_runs
                            SET data=json_remove(data,'$.evidence_correction.cycles[0].finding.detail')""")
        reopened = self.get()
        node = next(n for n in reopened['workflow']['nodes'] if n.get('origin') == 'correction')
        self.assertIn('unavailable', node['task'])
        self.assertEqual(reopened['revision'], run['revision'])

    def test_correction_stop_requires_exact_typed_host_original(self):
        put = self.put
        def change(name, raw):
            if name == 'host-stop.json':
                data = json.loads(raw)
                data['binding']['attempt'] = True
                raw = json.dumps(data).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(ValueError, 'terminal host'):
            self.setup_proposal(correction=True)

    def test_recovery_dispatch_needs_concrete_host_event_and_typed_ack(self):
        import review_continuation as continuation
        from review_recovery import binding
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Adopt')
        state = self.active()
        lease = state['lease_id']
        files = [self.put('answer.json', b'{"a":1}'), self.put('handoff.json', b'{}')]
        self.apply('checkpoint_assignment', files=files, lease_id=lease)
        self.apply('classify_blocker', lease_id=lease, blocker=dict(id='lost',
            category='infrastructure_interruption', owner='lead', reason='Lost response',
            remediation='Check host', completion_criteria='Confirmed', evidence=files))
        identity = binding(self.get(), self.stage)
        dispatch = continuation.dispatch_identity(identity)
        stop = dict(receipt_source='host_controller', binding=identity, host_agent_id=identity['agent_id'],
                    state='stopped', host_event_id='confirmed')
        args = dict(lease_id=lease, dispatch_id=dispatch, reason='Resume validation', claimant_id='test')
        invalid = self.put('empty.json', json.dumps(dict(stop, host_event_id='  ')).encode())
        with self.assertRaisesRegex(ValueError, 'terminal host'):
            self.apply('recovery_dispatch', host_receipt=invalid, **args)
        stopped = self.put('stop.json', json.dumps(stop).encode())
        from unittest.mock import patch
        with patch.object(self.store, 'base_validator', side_effect=RunConflict('Base changed')):
            with self.assertRaisesRegex(RunConflict, 'Base changed'):
                self.apply('recover_output', lease_id=lease, worker_stopped=True, reason='Recover originals')
            with self.assertRaisesRegex(RunConflict, 'Base changed'):
                self.apply('recovery_dispatch', host_receipt=stopped, **args)
        with patch.object(self.store, 'unsaved_validator', side_effect=RunConflict('Already committed')):
            with self.assertRaisesRegex(RunConflict, 'Already committed'):
                self.apply('recovery_dispatch', host_receipt=stopped, **args)
        path = self.archive.path('TEST', 'run', 'policy.md')
        path.write_bytes(b'damaged')
        with self.assertRaisesRegex(RunConflict, 'policy'):
            self.apply('recovery_dispatch', host_receipt=stopped, **args)
        path.write_bytes(continuation.policy_document())
        self.apply('recovery_dispatch', host_receipt=stopped, **args)
        def assert_guidance(expected):
            from review_recovery import recovery_plan
            run = self.get()
            task = next(t for t in run['supervision']['assignments'] if t['stage'] == self.stage)
            plan = recovery_plan(self.archive, run)['stages'][self.stage]
            self.assertEqual(task['next'], expected)
            self.assertEqual(plan['next_action'], expected)
        assert_guidance('reconcile_delivery')
        self.clock += 12
        self.assertFalse(self.get()['execution_clock_running'])
        with self.assertRaisesRegex(RunConflict, 'Reconcile committed'):
            self.apply('resolve_blocker', blocker_id='lost', reason='Premature', evidence=files)
        ack = dict(receipt_source='host_controller', binding=identity, validator_host_id='reader',
                   dispatch_id=dispatch, status='accepted', host_event_id='ack')
        wrong = self.put('wrong.json', json.dumps(dict(ack, binding=dict(identity, base_version_id=True))).encode())
        with self.assertRaisesRegex(ValueError, 'acknowledgement'):
            self.apply('recovery_dispatch_receipt', host_receipt=wrong, **args)
        self.assertEqual(self.get()['recovery_dispatches'][dispatch]['state'], 'committed')
        with patch.object(self.store, 'base_validator', side_effect=RunConflict('Base changed')):
            self.apply('recovery_dispatch_receipt', host_receipt=self.put('ack.json', json.dumps(ack).encode()), **args)
        assert_guidance('await_validation')
        self.clock += 7
        self.restart()
        run = self.get()
        self.assertTrue(run['execution_clock_running'])
        self.assertEqual(run['execution_elapsed_seconds'], 7)
        self.assertEqual(run['execution_excluded_seconds'], 12)

    def test_reserved_archive_names_rejected_before_assignment(self):
        for index, name in enumerate(('Manifest.json', 'EVALUATION-INDEX.JSON')):
            request = self.prepare()
            request['outputs'][index]['path'] = name
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'Reserved metadata'):
                self.store.update('run', request)
        self.assertEqual(self.get()['revision'], 0)
        self.assertEqual(self.get()['supervision']['author_executions'], 0)
        self.active()

    def test_upload_must_use_exact_reserved_spelling(self):
        from review_recovery import binding, validate_upload
        self.active()
        run = self.get()
        identity = binding(run, self.stage)
        for path in ('Answer.json', 'handoff.JSON'):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'exact spelling'):
                validate_upload(run, path, identity)
            validate_upload(run, path.lower(), identity)
        validate_upload(run, 'extra.txt', identity)

    def test_prepare_is_atomic_and_replay_does_not_activate(self):
        event = self.prepare()
        self.assertEqual(self.get()['supervision']['ready'], [self.stage, 'omission_auditor'])
        with self.assertRaises(ValueError):
            self.store.update('run', dict(event, outputs=[]))
        self.assertEqual(self.get()['revision'], 0)
        self.store.update('run', event)
        self.restart()
        r = self.store.update('run', event)
        self.assertEqual(r['revision'], 1)
        self.assertEqual(r['supervision']['ready'], ['omission_auditor'])
        s = r['stages'][self.stage]
        self.assertEqual(s['status'], 'reserved')
        self.assertEqual(s['execution_attempts'], 0)
        self.assertEqual(s['input_hash'], canonical_hash(self.research))
        self.assertEqual(len(s['output_contract']['dependencies']), 12)
        self.assertIn('cutoff', s['output_contract']['binding']['methodology_hashes'])
        with self.assertRaises(RunConflict):
            self.store.update('run', dict(event, event_id='second'))

    def test_receipt_loss_late_checkpoint_and_no_implicit_completion(self):
        s = self.active()
        self.clock += 400
        r = self.get()
        self.assertEqual(r['supervision']['assignments'][0]['next'], 'reconcile_delivery')
        self.assertTrue(r['supervision']['assignments'][0]['stale'])
        with self.assertRaises(RunConflict):
            self.apply('invalidate', worker_stopped=True, reason='timer')
        files = [self.put('answer.json', b'{"result":1}')]
        with self.assertRaises(ValueError):
            self.apply('checkpoint_assignment', files=files, lease_id=s['lease_id'])
        files.append(self.put('handoff.json', b'{}'))
        event = self.event('checkpoint_assignment', files=files, lease_id=s['lease_id'])
        r = self.store.update('run', event)
        self.restart()
        self.assertEqual(self.store.update('run', event)['revision'], r['revision'])
        state = r['stages'][self.stage]
        self.assertEqual(state['status'], 'running')
        self.assertEqual(state['output_bundle']['files'], files)
        self.assertNotIn('evidence_verifier', r['supervision']['ready'])
        self.assertEqual(r['supervision']['assignments'][0]['next'], 'validate_originals')
        self.assertIsNone(r['supervision']['assignments'][0]['observed_host_seconds'])
        self.archive.path('TEST', 'run', 'answer.json').write_bytes(b'damaged')
        with self.assertRaises(ValueError):
            self.apply('complete', lease_id=s['lease_id'], artifacts=files)

    def test_supervisor_does_not_apply_to_existing_runs(self):
        old = self.store.create('OLD', 1, {'legacy':'b'*64}, run_id='old')
        self.assertNotIn('supervision', old)
        with self.assertRaises(RunConflict):
            self.store.create(**dict(self.args, supervised=False))
        with self.assertRaises(ValueError):
            self.store.update('old', self.prepare())
        with self.assertRaises(RunConflict):
            self.apply('start', agent_id='bypass', input_hash='3'*64)

    def test_parallel_package_and_stop_controls(self):
        from review_recovery import binding
        s = self.active()
        self.stage = 'omission_auditor'
        other = dict(self.prepare(), outputs=[dict(path='b.json', kind='output'),
                                              dict(path='h.json', kind='handoff')])
        with self.assertRaises(RunConflict):
            self.store.update('run', other)
        other['agent_id'] = 'worker2'
        with self.assertRaises(RunConflict):
            self.store.update('run', dict(other, role_input=self.put('other.json', json.dumps(self.changed_research).encode())))
        self.store.update('run', other)
        self.stage = 'evidence_assembler'
        self.apply('block', lease_id=s['lease_id'], message='Delivery uncertain')
        with self.assertRaises(RunConflict):
            self.apply('retry', worker_stopped=True, reason='timer')
        proof = dict(binding=binding(self.get(), self.stage), activation_id='only-once',
                     host_event_id='confirmed', host_agent_id='worker', receipt_source='host_controller',
                     state='stopped')
        event = self.event('observe_terminal', proof=self.put('stop.json', json.dumps(proof).encode()),
                           operator='test', reason='Independently checked host state')
        with self.assertRaises(RunConflict):
            self.store.update('run', event)
        self.store.operator_decision('run', event)
        r = self.apply('retry', worker_stopped=True, reason='confirmed')
        self.assertEqual(r['supervision']['author_executions'], 1)

    def waiting_release(self):
        from review_recovery import binding
        identity = binding(self.store.update('run', self.prepare()), self.stage)
        host = dict(receipt_source='host_controller', binding=identity, host_agent_id=identity['agent_id'],
                    host_event_id='never-started', state='stopped', activation_state='never_activated')
        record = dict(version='review_reservation_stop_v1', binding=identity, host_stopped=True,
                      activation_state='never_activated',
                      host_receipt=self.put('never-started.json', json.dumps(host).encode()))
        return self.event('cancel_reservation', lease_id=identity['lease_id'], worker_stopped=True,
                          reason='Host confirmed no activation',
                          proof=self.put('release.json', json.dumps(record).encode()))

    def test_restored_output_blocks_waiting_activation_and_release(self):
        from review_reservations import approve_stop
        from review_recovery import recovery_plan
        release = self.waiting_release()
        # The restored folder has an output newer than the waiting journal.
        self.put('ANSWER.json', b'{"finished":true}')
        self.restart()
        status = recovery_plan(self.archive, self.get())['stages'][self.stage]
        with self.subTest(boundary='inventory'):
            self.assertEqual(status['next_action'], 'reconcile_artifacts')
        with self.subTest(boundary='approval'), self.assertRaisesRegex(RunConflict, 'output'):
            approve_stop(self.store, 'run', self.stage, release, 'fixture')
        with self.subTest(boundary='activation'), self.assertRaisesRegex(RunConflict, 'output'):
            self.apply('activate', lease_id=release['lease_id'], activation_id='delayed')
        self.assertEqual(self.get()['supervision']['author_executions'], 0)

    def test_output_reappearing_after_stop_approval_blocks_release(self):
        from review_reservations import approve_stop
        release = self.waiting_release()
        approve_stop(self.store, 'run', self.stage, release, 'fixture')
        self.put('HANDOFF.json', b'{}')
        with self.assertRaisesRegex(RunConflict, 'output'):
            self.store.update('run', release)
        self.assertEqual(self.get()['revision'], release['expected_revision'])

    def test_activation_rechecks_prepared_destinations_after_restore(self):
        reserved = self.store.update('run', self.prepare())
        self.put('answer.json', b'{"finished":true}')
        with self.assertRaisesRegex(RunConflict, 'output'):
            self.apply('activate', lease_id=reserved['stages'][self.stage]['lease_id'], activation_id='late')
        self.assertEqual(self.get()['revision'], reserved['revision'])

    def test_adoption_does_not_activate_a_package_missing_the_new_policy(self):
        import review_continuation as continuation
        from review_reservations import approve_stop
        release = self.waiting_release()
        policy = self.put('policy.md', continuation.policy_document())
        run = self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                         document=policy, reason='Adopt while waiting')
        from review_recovery import recovery_plan
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'verify_never_activated')
        inventory = recovery_plan(self.archive, run)['stages'][self.stage]
        self.assertEqual(inventory['next_action'], 'verify_never_activated')
        with self.assertRaisesRegex(ValueError, 'policy'):
            self.apply('activate', lease_id=release['lease_id'], activation_id='premature')
        self.assertEqual(self.get()['revision'], run['revision'])
        release.update(expected_revision=run['revision'], event_id='release-first')
        approve_stop(self.store, 'run', self.stage, release, 'fixture')
        self.store.update('run', release)
        prepared = self.prepare()
        prepared['outputs'] = [dict(path='fresh-'+p['path'], kind=p['kind']) for p in prepared['outputs']]
        state = self.store.update('run', prepared)['stages'][self.stage]
        self.assertIn(policy, state['output_contract']['dependencies'])
        run = self.apply('activate', lease_id=state['lease_id'], activation_id='fresh')
        self.assertEqual(run['supervision']['author_executions'], 1)

    def test_delayed_activation_cannot_override_approved_release(self):
        from review_reservations import approve_stop
        from review_recovery import recovery_plan
        release = self.waiting_release()
        delayed = self.event('activate', lease_id=release['lease_id'], activation_id='delayed')
        approve_stop(self.store, 'run', self.stage, release, 'fixture')
        self.restart()
        with self.assertRaisesRegex(RunConflict, 'release'):
            self.store.update('run', delayed)
        run = self.get()
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'cancel_reservation')
        self.assertEqual(recovery_plan(self.archive, run)['stages'][self.stage]['next_action'], 'cancel_reservation')
        self.assertEqual(run['revision'], release['expected_revision'])
        result = self.store.update('run', release)
        self.assertEqual(result['supervision']['author_executions'], 0)
        self.assertEqual(result['stages'][self.stage]['status'], 'pending')

    def test_release_requires_current_archive_at_approval_and_cancellation(self):
        from review_reservations import approve_stop
        release = self.waiting_release()
        path = self.archive.path('TEST', 'run', 'manifest.json')
        original = path.read_bytes()
        path.write_bytes(json.dumps(dict(json.loads(original), base_version_id=9)).encode())
        with self.assertRaises(ValueError):
            approve_stop(self.store, 'run', self.stage, release, 'fixture')
        path.write_bytes(original)
        approve_stop(self.store, 'run', self.stage, release, 'fixture')
        path.write_bytes(json.dumps(dict(json.loads(original), historical=True)).encode())
        with self.assertRaises(ValueError):
            self.store.update('run', release)
        self.assertEqual(self.get()['revision'], release['expected_revision'])
        path.write_bytes(original)
        self.assertEqual(self.store.update('run', release)['stages'][self.stage]['status'], 'pending')

    def test_terminal_observation_requires_original_archive_generation(self):
        proof = self.stopped_activation()
        pin = self.put('stop.json', json.dumps(proof).encode())
        observe = self.event('observe_terminal', operator='fixture', proof=pin, reason='Inspected')
        path = self.archive.path('TEST', 'run', 'manifest.json')
        original = path.read_bytes()
        changed = json.loads(original)
        changed['methodology_hashes'][next(iter(self.pins))] = '0' * 64
        path.write_bytes(json.dumps(changed).encode())
        with self.assertRaises(RunConflict):
            self.store.operator_decision('run', observe)
        path.write_bytes(original)
        self.store.operator_decision('run', observe)
        self.restart()
        path.write_bytes(json.dumps(dict(changed, base_version_id=9)).encode())
        with self.assertRaises(RunConflict):
            self.apply('retry', worker_stopped=True, reason='Retire')
        path.write_bytes(original)
        self.assertEqual(self.apply('retry', worker_stopped=True, reason='Retire')['supervision']['author_executions'], 1)

    def test_activity_recovery_holds_unclassified_and_cancelled_bundles(self):
        from review_recovery import recovery_plan
        body = dict(id='audit', kind='agent', stage=self.stage, agent_id='auditor',
                    label='Audit', input_hash=canonical_hash(self.research), status='running')
        self.apply('activity', activity=body)
        refs = [dict(path=n, sha256=h, bytes=self.archive.get('TEST','run')['files'][n]['bytes'])
                for n,h in self.pins.items()]
        lease = dict(activity_id='audit', lease_id='audit')
        self.apply('output_contract', **lease, dependencies=refs+[self.inp], outputs=self.prepare()['outputs'])
        self.apply('checkpoint_assignment', **lease,
                   files=[self.put('answer.json', b'{"result":1}'), self.put('handoff.json', b'{}')])
        for status, expected in [('blocked','classify_failure'), ('cancelled','historical_only')]:
            run = self.apply('activity', activity=dict(body, status=status, message='Stopped'))
            with self.subTest(status=status):
                with self.assertRaises(ValueError):
                    self.apply('recover_output', **lease, worker_stopped=True, reason='Resume')
                plan = recovery_plan(self.archive, run)['activities']['audit']
                self.assertEqual(plan['output_state'], 'bundle_verified')
                self.assertEqual(plan['next_action'], expected)
                from unittest.mock import patch
                from tools.review_recovery import restore
                def request(path):
                    if path.endswith('/recovery'):
                        return dict(recovery=recovery_plan(self.archive, run))
                    return dict(run=run)
                def read(prefix, ref, request):
                    return self.archive.read('TEST', 'run', ref['path'])[0]
                with patch('tools.review_recovery.get_file', read):
                    result = restore('run', self.stage, self.root/status, request, 'audit')
                self.assertEqual(result['status'], 'restored_for_inspection')
                self.assertEqual(result['next_action'], expected)

    def test_cancel_requires_release_of_waiting_reservation(self):
        from review_recovery import binding
        from review_reservations import approve_stop
        run = self.store.update('run', self.prepare())
        identity = binding(run, self.stage)
        with self.assertRaisesRegex(RunConflict, 'waiting reservation'):
            self.apply('cancel', reason='Closing early')
        self.apply('block', lease_id=identity['lease_id'], message='Waiting for host confirmation')
        with self.assertRaisesRegex(RunConflict, 'waiting reservation'):
            self.apply('cancel', reason='Closing blocked work')
        host = dict(receipt_source='host_controller', binding=identity, host_agent_id='worker',
                    host_event_id='never-started', state='stopped', activation_state='never_activated')
        receipt = self.put('never-started.json', json.dumps(host).encode())
        record = dict(version='review_reservation_stop_v1', binding=identity, host_stopped=True,
                      activation_state='never_activated', host_receipt=receipt)
        event = self.event('cancel_reservation', lease_id=identity['lease_id'], worker_stopped=True,
                           reason='Host confirmed no activation',
                           proof=self.put('release.json', json.dumps(record).encode()))
        wrong = dict(identity, base_version_id=True)
        wrong_host = self.put('wrong-host.json', json.dumps(dict(host, binding=wrong)).encode())
        for name, changes in [('binding', dict(binding=wrong)), ('host', dict(host_receipt=wrong_host))]:
            pin = self.put('wrong-' + name + '-record.json', json.dumps(dict(record, **changes)).encode())
            with self.assertRaises(ValueError):
                approve_stop(self.store, 'run', self.stage, dict(event, proof=pin), 'fixture')
        approve_stop(self.store, 'run', self.stage, event, 'fixture')
        self.store.update('run', event)
        closed = self.apply('cancel', reason='Waiting reservation released')
        self.assertEqual(closed['status'], 'cancelled')
        self.assertEqual(closed['supervision']['author_executions'], 0)

    def test_coordinator_and_recovery_follow_supervised_events(self):
        from review_recovery import linked_execution, recovery_plan
        run = self.store.update('run', self.prepare())
        summary = run['workflow']['coordinator']
        self.assertEqual(summary['status'], 'waiting')
        self.assertEqual(summary['latest_activity']['action'], 'prepare_assignment')
        lease = run['stages'][self.stage]['lease_id']
        self.apply('activate', lease_id=lease, activation_id='a')
        files = [self.put('answer.json', b'{"value":1}'), self.put('handoff.json', b'{}')]
        run = self.apply('checkpoint_assignment', lease_id=lease, files=files)
        latest = run['workflow']['coordinator']['latest_activity']
        self.assertEqual(latest['action'], 'checkpoint_assignment')
        self.assertEqual(latest['revision'], run['revision'])
        with self.store.connect() as conn:
            linked = linked_execution(conn, 'TEST', 'run')
        self.assertEqual(linked['coordinator']['latest_activity'], latest)
        closed = self.apply('cancel', reason='No further analysis authorized')
        plan = recovery_plan(self.archive, closed)
        self.assertEqual(plan['supervision']['assignments'], [])
        self.assertEqual(plan['stages'][self.stage]['output_state'], 'bundle_verified')
        self.assertEqual(plan['stages'][self.stage]['next_action'], 'historical_only')

    def stopped_activation(self):
        from review_recovery import binding
        state = self.active()
        self.apply('block', lease_id=state['lease_id'], message='Lost host response',
                   failure_kind='infrastructure_interruption')
        return dict(binding=binding(self.get(), self.stage), activation_id='only-once',
                    host_event_id='terminal-1', host_agent_id='worker',
                    receipt_source='host_controller', state='stopped')

    def observe_stop(self, proof, name='stop.json'):
        pin = self.put(name, json.dumps(proof).encode())
        self.store.operator_decision('run', self.event('observe_terminal', proof=pin, operator='fixture',
                                                      reason='Host record inspected'))

    def test_terminal_observation_requires_typed_identity_and_host_event(self):
        proof = self.stopped_activation()
        for i, bad in enumerate((dict(binding=dict(proof['binding'], attempt=True)),
                                 dict(host_event_id='  '), dict(host_event_id=7))):
            with self.subTest(change=i), self.assertRaisesRegex(RunConflict, 'host evidence'):
                self.observe_stop(dict(proof, **bad), f'bad-{i}.json')
        self.observe_stop(proof)

    def test_retiring_activation_rechecks_stop_original(self):
        self.observe_stop(self.stopped_activation())
        path = self.archive.path('TEST', 'run', 'stop.json')
        raw = path.read_bytes()
        path.write_bytes(b'damaged')
        self.restart()
        revision = self.get()['revision']
        for action in ('cancel', 'invalidate', 'retry'):
            with self.subTest(action=action), self.assertRaisesRegex(RunConflict, 'host evidence'):
                self.apply(action, reason='Host stopped', worker_stopped=True)
            self.assertEqual(self.get()['revision'], revision)
        path.write_bytes(raw)
        closed = self.apply('cancel', reason='Host stopped')
        self.assertEqual(closed['supervision']['assignments'], [])
        self.assertEqual(closed['supervision']['ready'], [])

    def test_pending_retry_pins_the_other_research_assignment(self):
        self.observe_stop(self.stopped_activation())
        run = self.apply('retry', worker_stopped=True, reason='Retry unchanged')
        self.stage = 'omission_auditor'
        peer = dict(self.prepare(), agent_id='peer',
                    outputs=[dict(path='peer.json', kind='output'), dict(path='peer-note.json', kind='handoff')])
        changed = self.put('changed.json', json.dumps(self.changed_research).encode())
        with self.assertRaisesRegex(RunConflict, 'same frozen input'):
            self.store.update('run', dict(peer, role_input=changed))
        self.assertEqual(self.get()['revision'], run['revision'])
        self.store.update('run', peer)

    def test_repin_after_peer_preparation_blocks_activation(self):
        state = self.store.update('run', self.prepare())['stages'][self.stage]
        self.stage = 'omission_auditor'
        self.apply('invalidate', reason='New research cutoff', new_input_hash=canonical_hash(self.changed_research))
        self.stage = 'evidence_assembler'
        with self.assertRaisesRegex(RunConflict, 'same frozen input'):
            self.apply('activate', lease_id=state['lease_id'], activation_id='obsolete')
        run = self.get()
        self.assertEqual(run['supervision']['author_executions'], 0)
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'verify_never_activated')

    def check_stale_waiting_package(self, run):
        from review_recovery import recovery_plan
        state = run['stages'][self.stage]
        with self.assertRaises(ValueError):
            self.apply('activate', lease_id=state['lease_id'], activation_id='obsolete')
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'verify_never_activated')
        self.assertEqual(recovery_plan(self.archive, run)['stages'][self.stage]['next_action'],
                         'verify_never_activated')

    def test_correction_adoption_requires_preparing_waiting_package_again(self):
        import review_continuation as continuation
        import review_correction as correction
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Adopt')
        self.store.update('run', self.prepare())
        run = self.apply('adopt_evidence_correction', policy_version=correction.VERSION,
                         document=self.put('correct.md', correction.policy_document()),
                         reason='Adopt', coordinator_id='coordinator')
        self.check_stale_waiting_package(run)

    def test_economic_adoption_requires_preparing_waiting_package_again(self):
        self.store.update('run', self.prepare())
        self.check_stale_waiting_package(self.adopt_after_proposal())

    def test_closed_challenge_cannot_resume_an_interrupted_support_activity(self):
        from review_recovery import recovery_plan
        ids = self.challenge_reviewers()
        body = dict(id='audit', kind='coordinator', stage=self.stage, agent_id='coordinator',
                    label='Audit', input_hash=canonical_hash(self.research), status='running')
        self.apply('activity', activity=body)
        files = self.archive.get('TEST', 'run')['files']
        refs = [dict(path=n, sha256=h, bytes=files[n]['bytes']) for n, h in self.pins.items()]
        lease = dict(activity_id='audit', lease_id='audit')
        self.apply('output_contract', **lease, dependencies=refs+[self.inp], outputs=self.prepare()['outputs'])
        self.apply('checkpoint_assignment', **lease,
                   files=[self.put('answer.json', b'{"result":1}'), self.put('handoff.json', b'{}')])
        self.apply('activity', activity=dict(body, status='blocked', message='Offline'),
                   failure_kind='infrastructure_interruption')
        run = self.apply('challenge_decision', decision='no_change', reason='No material change',
                         reviewers=ids, artifacts=[self.inp])
        self.assertEqual(run['status'], 'completed')
        with self.assertRaisesRegex(RunConflict, 'closed'):
            self.apply('recover_output', **lease, worker_stopped=True, reason='Resume')
        plan = recovery_plan(self.archive, run)['activities']['audit']
        self.assertEqual(plan['output_state'], 'bundle_verified')
        self.assertEqual(plan['next_action'], 'historical_only')

    def test_waiting_release_retires_associated_runtime_during_pause(self):
        from review_reservations import approve_stop
        from review_recovery import linked_execution
        release = self.waiting_release()
        self.apply('activity', activity=dict(id='prep', kind='coordinator', stage=self.stage, label='Prep',
                       agent_id='lead', input_hash='4'*64, status='running'))
        self.clock += 10
        run = self.apply('block', lease_id=release['lease_id'], message='Awaiting release')
        approve_stop(self.store, 'run', self.stage, release, 'admin')
        self.clock += 10
        self.store.update('run', dict(release, event_id='release', expected_revision=run['revision']))
        self.clock += 80
        self.restart()
        run = self.get()
        self.assertTrue(run['activities']['prep']['historical'])
        self.assertEqual(run['active_work_count'], 0)
        with self.store.connect() as c:
            linked = linked_execution(c, 'TEST', 'run')
        for view in (run, linked):
            self.assertFalse(view['execution_clock_running'])
            self.assertEqual(view['execution_elapsed_seconds'], 20)

    def test_active_author_cannot_be_named_correction_coordinator(self):
        import review_continuation as continuation
        import review_correction as correction
        self.active()
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Adopt')
        args = dict(policy_version=correction.VERSION, document=self.put('correct.md', correction.policy_document()),
                    reason='Adopt', coordinator_id='worker')
        with self.assertRaisesRegex(RunConflict, 'coordinator'):
            self.apply('adopt_evidence_correction', **args)
        self.apply('adopt_evidence_correction', **dict(args, coordinator_id='lead'))
        with self.assertRaisesRegex(RunConflict, 'immutable'):
            self.apply('adopt_evidence_correction', **dict(args, coordinator_id='another'))

    def interrupted_final_stage(self, stage, *, classify=False):
        import review_continuation as continuation
        from review_recovery import binding
        pid = self.setup_proposal()
        self.store.operator_decision('run', self.event('decide_proposal', operator='fixture',
            proposal_id=pid, outcome='approve', reason='Reviewed'))
        self.stage = 'save'
        run = self.apply('start', agent_id='coordinator', input_hash=canonical_hash(self.payload))
        result = self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        receipt = dict(saved_version_id=result['version_id'], submission_hash=result['submission_hash'])
        if stage == 'readback':
            self.apply('complete', lease_id=run['stages']['save']['lease_id'], **receipt,
                       artifacts=[self.put('saved.json', json.dumps(result).encode())])
            self.stage = stage
            run = self.apply('start', agent_id='reader', input_hash=canonical_hash(receipt))
        policy = self.put('policy.md', continuation.policy_document())
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION, document=policy, reason='Resume')
        identity = binding(run, stage)
        refs = [dict(path=n, sha256=h, bytes=self.archive.get('TEST','run')['files'][n]['bytes'])
                for n,h in self.pins.items()]
        refs.extend([policy, self.put('approved.json', json.dumps(self.payload).encode()), self.put('committed.json', json.dumps(receipt).encode())])
        lease = identity['lease_id']
        self.apply('output_contract', lease_id=lease, dependencies=refs,
                   outputs=[dict(path='result.json', kind='output'), dict(path='notes.json', kind='handoff')])
        files = [self.put('result.json', json.dumps(result).encode()), self.put('notes.json', b'{}')]
        self.apply('checkpoint_assignment', lease_id=lease, files=files)
        if classify:
            self.apply('classify_blocker', lease_id=lease, blocker=dict(id='offline',
                category='infrastructure_interruption', owner='coordinator', reason='Lost connection',
                remediation='Read originals', completion_criteria='Output verified', evidence=files))
        else:
            self.apply('block', lease_id=lease, failure_kind='infrastructure_interruption', message='Offline')
        return dict(receipt, lease_id=lease, artifacts=files), identity

    def dispatch_final_validation(self, identity):
        from review_continuation import dispatch_identity
        args = dict(lease_id=identity['lease_id'], dispatch_id=dispatch_identity(identity))
        stop = dict(receipt_source='host_controller', binding=identity, host_agent_id=identity['agent_id'],
                    state='stopped', host_event_id='confirmed')
        self.apply('recovery_dispatch', **args, reason='Resume', claimant_id='test',
                   host_receipt=self.put('stop.json', json.dumps(stop).encode()))
        ack = dict(receipt_source='host_controller', binding=identity, validator_host_id='reader2',
                   dispatch_id=args['dispatch_id'], status='accepted', host_event_id='ack')
        return dict(args, host_receipt=self.put('ack.json', json.dumps(ack).encode()))

    def test_blocked_corrected_verifier_must_resume_before_acceptance(self):
        apply = self.apply

        def interrupt(action, **args):
            if action == 'correction_verification':
                lease = self.get()['stages'][self.stage]['lease_id']
                paused = apply('block', lease_id=lease, failure_kind='infrastructure_interruption',
                               message='Lost host before verification')
                cycle = paused['evidence_correction']['cycles'][-1]
                with self.assertRaises(RunConflict):
                    apply(action, **args)
                self.assertEqual(self.get()['blockers'][cycle['blocker_id']]['status'], 'open')
                apply('recover_output', lease_id=lease, worker_stopped=True, reason='Verified original host stop')
            return apply(action, **args)

        self.apply = interrupt
        self.setup_proposal(correction=True, evidence_only=True)
        self.assertEqual(self.get()['evidence_correction']['cycles'][-1]['status'], 'accepted')

    def test_conflicting_analytical_block_keeps_corrected_verdict_on_hold(self):
        apply = self.apply

        def interrupt(action, **args):
            if action == 'correction_verification':
                lease = self.get()['stages'][self.stage]['lease_id']
                apply('block', lease_id=lease, failure_kind='analytical_validation',
                      message='New evidence contradicts the archived assessment')
            return apply(action, **args)

        self.apply = interrupt
        run = self.setup_proposal(correction=True, assessment=dict(outcome='accepted'))
        cycle = run['evidence_correction']['cycles'][-1]
        self.assertEqual(cycle['status'], 'held')
        self.assertEqual(cycle['verification_outcome'], 'accepted')
        self.assertEqual(run['blockers'][cycle['blocker_id']]['status'], 'open')
        self.assertEqual(run['stages']['evidence_verifier']['failure']['kind'], 'analytical_validation')

    def test_continuation_waits_for_recovery_after_correction_acceptance(self):
        from review_correction import check_dispatch_ready, current
        from tools.review_corrector import orchestrate
        apply = self.apply

        def interrupt(action, **args):
            run = apply(action, **args)
            if action == 'correction_verification':
                lease = run['stages'][self.stage]['lease_id']
                paused = apply('block', lease_id=lease, failure_kind='infrastructure_interruption',
                               message='Host lost before verifier completion')
                with self.subTest(step='plan'):
                    self.assertIsNone(orchestrate('run', lambda path: dict(run=paused))['task'])
                with self.subTest(step='server'), self.assertRaises(RunConflict):
                    check_dispatch_ready(paused, current(paused), 'continue')
                return apply('recover_output', lease_id=lease, worker_stopped=True, reason='Verified stop')
            return run

        self.apply = interrupt
        self.setup_proposal(correction=True, evidence_only=True)
        self.assertEqual(orchestrate('run', lambda path: dict(run=self.get()))['task'], 'continue')

    def test_recover_interrupted_corrected_verifier_without_clearing_finding(self):
        from review_recovery import binding, recovery_plan
        apply = self.apply
        def interrupt(action, **args):
            if action == 'correction_verification':
                run = self.get()
                identity = binding(run, self.stage)
                cycle = run['evidence_correction']['cycles'][-1]
                key = cycle['blocker_id']
                apply('fail', lease_id=identity['lease_id'], message='Lost host after checkpoint',
                      failure_kind='infrastructure_interruption')
                plan = recovery_plan(self.archive, self.get())['stages'][self.stage]
                self.assertEqual(plan['next_action'], 'resume_validation')
                from review_continuation import check_recovery_gate
                from review_runs import STAGES
                with self.assertRaisesRegex(RunConflict, 'Material blocker'):
                    check_recovery_gate(self.get(), self.stage, STAGES, activity_id='helper')
                with self.assertRaisesRegex(RunConflict, 'Material blocker'):
                    check_recovery_gate(self.get(), 'evidence_preflight', STAGES)
                with self.assertRaisesRegex(RunConflict, 'correction'):
                    apply('resolve_blocker', blocker_id=key, reason='Bypass', evidence=[args['assessment']])
                ack = self.dispatch_final_validation(identity)
                with self.assertRaisesRegex(RunConflict, 'committed host'):
                    apply(action, **args)
                resumed = apply('recovery_dispatch_receipt', **ack)
                self.assertEqual(resumed['blockers'][key]['status'], 'open')
                self.assertEqual(resumed['stages'][self.stage]['execution_attempts'], 2)
                with self.assertRaisesRegex(RunConflict, 'correction'):
                    apply('complete', lease_id=identity['lease_id'],
                          artifacts=resumed['stages'][self.stage]['output_bundle']['files'])
            return apply(action, **args)
        self.apply = interrupt
        self.setup_proposal(correction=True, evidence_only=True)
        self.assertEqual(self.get()['stages']['evidence_verifier']['status'], 'completed')

    def test_readback_dispatch_surfaces_blocker_after_acknowledgement(self):
        from review_recovery import recovery_plan
        receipt, identity = self.interrupted_final_stage('readback', classify=True)
        ack = self.dispatch_final_validation(identity)
        self.assertEqual(self.get()['supervision']['assignments'][0]['next'], 'reconcile_delivery')
        run = self.apply('recovery_dispatch_receipt', **ack)
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'resolve_blocker')
        self.assertEqual(recovery_plan(self.archive, run)['stages']['readback']['next_action'], 'resolve_blocker')
        with self.assertRaisesRegex(RunConflict, 'blocker'):
            self.apply('complete', **receipt)
        run = self.apply('resolve_blocker', blocker_id='offline', reason='Restored', evidence=receipt['artifacts'])
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'await_validation')
        self.assertEqual(self.apply('complete', **receipt)['status'], 'completed')

    def test_retired_interrupted_activity_fragment_does_not_block_clean_peer(self):
        raw = b'{"incomplete":'
        self.apply('activity', activity=dict(id='support', stage=self.stage, kind='agent', agent_id='helper',
                   input_hash='a'*64, label='Research', status='failed', message='Disconnected',
                   artifacts=[self.put('answer.json', raw)]), failure_kind='infrastructure_interruption')
        run = self.apply('invalidate', reason='Retire interrupted research')
        self.assertTrue(run['activities']['support']['historical'])
        self.restart()
        self.check_clean_peer(raw)

    def test_retired_cancelled_activity_fragment_still_blocks_copies_only(self):
        raw = b'{"draft":'
        self.apply('activity', activity=dict(id='support', stage=self.stage, kind='agent', agent_id='helper',
                   input_hash='a'*64, label='Research', status='running', artifacts=[self.put('answer.json', raw)]))
        self.apply('activity', activity=dict(id='support', status='cancelled'))
        self.apply('invalidate', reason='Retire cancelled research')
        self.check_clean_peer(raw)

    def test_recovery_ack_required_before_readback_completion(self):
        receipt, identity = self.interrupted_final_stage('readback')
        ack = self.dispatch_final_validation(identity)
        with self.assertRaisesRegex(RunConflict, 'committed host'):
            self.apply('complete', **receipt)
        self.apply('recovery_dispatch_receipt', **ack)
        self.assertEqual(self.apply('complete', **receipt)['status'], 'completed')

    def test_recovered_blocker_cannot_be_stranded_by_readback(self):
        receipt, identity = self.interrupted_final_stage('readback', classify=True)
        self.apply('recover_output', lease_id=identity['lease_id'], worker_stopped=True, reason='Restore')
        with self.assertRaisesRegex(RunConflict, 'blocker'):
            self.apply('complete', **receipt)
        self.assertEqual(self.get()['supervision']['assignments'][0]['next'], 'resolve_blocker')
        self.apply('resolve_blocker', blocker_id='offline', reason='Originals verified', evidence=receipt['artifacts'])
        self.assertEqual(self.apply('complete', **receipt)['status'], 'completed')

    def test_reconcile_save_requires_original_validator_stop(self):
        self.check_final_validator('save', 'reconcile_save')

    def test_reconcile_readback_requires_original_validator_stop(self):
        self.check_final_validator('readback', 'reconcile_readback')

    def check_final_validator(self, stage, action):
        from review_recovery import recovery_plan
        receipt, identity = self.interrupted_final_stage(stage)
        ack = self.dispatch_final_validation(identity)
        self.apply('block', lease_id=identity['lease_id'], failure_kind='infrastructure_interruption',
                   message='Offline again')
        with self.assertRaisesRegex(RunConflict, 'committed host'):
            self.apply(action, **receipt)
        self.assertEqual(self.get()['supervision']['assignments'][0]['next'], 'reconcile_delivery')
        run = self.apply('recovery_dispatch_receipt', **ack)
        with self.assertRaisesRegex(ValueError, 'validator'):
            self.apply(action, **receipt)
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'verify_validator_stop')
        self.assertEqual(recovery_plan(self.archive, run)['stages'][stage]['next_action'], 'verify_validator_stop')
        key = ack['dispatch_id']
        proof = dict(receipt_source='host_controller', binding=identity, dispatch_id=key,
                     host_agent_id='reader2', state='stopped', host_event_id='reader2-stopped')
        pin = self.put('validator-stop.json', json.dumps(proof).encode())
        done = self.apply(action, host_stops={key:pin}, **receipt)
        self.assertEqual(done['stages'][stage]['status'], 'completed')
        self.assertEqual(done['recovery_validator_stops'][key], pin)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 2)

    def test_correction_coordinator_cannot_self_verify_with_padded_identity(self):
        apply = self.apply
        def padded(action, **args):
            if action == 'adopt_evidence_correction':
                verifier = self.payload['evidence_provenance']['agents'][2]['run_id']
                args['coordinator_id'] = ' ' + verifier + ' '
            return apply(action, **args)
        self.apply = padded
        with self.assertRaisesRegex(ValueError, 'coordinator'):
            self.setup_proposal(correction=True)
        self.assertNotIn('evidence_correction', self.get())

    def test_prior_correction_with_coordinator_as_verifier_cannot_publish(self):
        self.approve_and_start(self.setup_proposal(correction=True))
        coordinator = ' ' + self.get()['stages']['evidence_verifier']['agent_id'] + ' '
        with self.store.connect() as c:
            c.execute("""UPDATE work_review_runs SET data=json_set(data,
                '$.evidence_correction.coordinator_id',?, '$.evidence_correction.cycles[0].coordinator_id',?)""",
                (coordinator, coordinator))
        with self.assertRaisesRegex(self.web.AnalysisConflictError, 'coordinator'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 1)

    def test_correction_coordinator_cannot_be_assigned_independent_research(self):
        import review_continuation as continuation
        import review_correction as correction
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Adopt')
        event = dict(policy_version=correction.VERSION, document=self.put('correct.md', correction.policy_document()),
                     reason='Adopt', coordinator_id='worker')
        run = self.apply('adopt_evidence_correction', **event)
        with self.assertRaisesRegex(RunConflict, 'coordinator'):
            self.store.update('run', self.prepare())
        self.assertEqual(self.get()['revision'], run['revision'])
        self.store.update('run', dict(self.prepare(), agent_id='independent'))

    def test_readback_requires_intact_approval_and_save_receipts(self):
        receipt = self.save_for_archive()
        self.stage = 'readback'
        run = self.apply('start', agent_id='reader', input_hash='3'*64)
        event = self.event('complete', lease_id=run['stages']['readback']['lease_id'],
                           **dict(receipt, artifacts=[self.put('read.json', json.dumps(receipt).encode())]))
        proposal = run['stages']['scenario_validation']['proposal']
        for pin in (proposal['preview'], receipt['artifacts'][0]):
            path = self.archive.path('TEST', 'run', pin['path'])
            raw = path.read_bytes()
            path.write_bytes(b'damaged')
            try:
                with self.assertRaisesRegex(RunConflict, 'completion artifacts'):
                    self.store.update('run', event)
                self.assertEqual(self.get()['revision'], run['revision'])
            finally:
                path.write_bytes(raw)
        self.assertEqual(self.store.update('run', event)['status'], 'completed')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 2)

    def test_retry_preserves_frozen_role_input_until_explicit_change(self):
        self.observe_stop(self.stopped_activation())
        self.apply('retry', worker_stopped=True, reason='Retry the same assignment')
        new_input = self.put('changed.json', json.dumps(self.changed_research).encode())
        def reserve():
            return self.store.update('run', dict(self.prepare(), role_input=new_input,
                 outputs=[dict(path='next.json', kind='output'), dict(path='next-handoff.json', kind='handoff')]))
        with self.assertRaisesRegex(RunConflict, 'pinned stage input'):
            reserve()
        self.apply('invalidate', reason='Explicitly change role input', new_input_hash=canonical_hash(self.changed_research))
        self.apply('invalidate', reason='Retain the changed pin')
        with self.assertRaisesRegex(RunConflict, 'pinned stage input'):
            self.store.update('run', self.prepare())
        run = reserve()
        self.assertEqual(run['stages'][self.stage]['input_hash'], canonical_hash(self.changed_research))
        self.assertEqual(run['supervision']['author_executions'], 1)

    def test_infrastructure_resolution_rechecks_archive_and_interruption_before_first_completion(self):
        from review_infrastructure import approve_resolution
        receipt = self.put('outage.json', json.dumps(dict(source='work_tool_error',
            code='environment_offline', environment_id='fixture', tool_call_id='call')).encode())
        path = self.archive.path('TEST', 'run', 'manifest.json')
        original = path.read_bytes()
        observation = dict(kind='executor_unavailable', receipt=receipt)
        path.write_bytes(json.dumps(dict(json.loads(original), base_version_id=9)).encode())
        with self.assertRaises(ValueError):
            self.apply('infrastructure_pause', reason='Synthetic outage', observation=observation)
        path.write_bytes(original)
        paused = self.apply('infrastructure_pause', reason='Synthetic outage', observation=observation)
        event = self.event('infrastructure_resolve', task_id=paused['infrastructure_recovery']['id'],
            reason='Host reconciled', operator='fixture', manual_reconciliation=True,
            writes_reconciled=True, assignments_reconciled=True,
            evidence=[self.put('restored.json', b'{"ready":true}')])
        original = path.read_bytes()  # Include the new resolution evidence.
        path.write_bytes(json.dumps(dict(json.loads(original), base_version_id=9)).encode())
        with self.assertRaises(ValueError):
            approve_resolution(self.store, 'run', event)
        path.write_bytes(original)
        approve_resolution(self.store, 'run', event)
        self.restart()
        path.write_bytes(json.dumps(dict(json.loads(original), historical=True)).encode())
        with self.assertRaises(ValueError):
            self.store.update('run', event)
        path.write_bytes(original)
        outage = self.archive.path('TEST', 'run', 'outage.json')
        raw = outage.read_bytes()
        outage.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            self.store.update('run', event)
        self.assertEqual(self.get()['supervision']['ready'], [])
        outage.write_bytes(raw)
        self.assertIn(self.stage, self.store.update('run', event)['supervision']['ready'])

    def test_infrastructure_hold_and_manual_resolution_preserve_publication_queue(self):
        from review_infrastructure import approve_resolution, due_checks
        from review_saved_results import check_submission
        receipt = self.put('interruption.json', json.dumps(dict(source='work_tool_error',
            code='environment_offline', environment_id='fixture', tool_call_id='call')).encode())
        paused = self.apply('infrastructure_pause', reason='Synthetic outage',
            observation=dict(kind='executor_unavailable', receipt=receipt))
        self.assertEqual(paused['presentation_status'], 'paused_infrastructure')
        self.assertEqual(paused['supervision']['ready'], [])
        with self.assertRaisesRegex(RunConflict, 'Infrastructure'):
            self.store.update('run', self.prepare())
        with self.store.connect() as conn, self.assertRaisesRegex(RunConflict, 'Infrastructure'):
            check_submission(conn, 'TEST', dict(work_review_run_id='run', base_version_id=1, dry_run=True))
        self.restart()
        self.clock += 300
        self.assertEqual(due_checks(self.store), [dict(run_id='run', outcome='adapter_unavailable')])
        self.assertEqual(due_checks(self.store), [])
        self.assertEqual(self.get()['supervision']['ready'], [])
        approved = self.event('infrastructure_resolve', task_id=paused['infrastructure_recovery']['id'],
            reason='Verified restored fixture', operator='fixture', manual_reconciliation=True,
            writes_reconciled=True, assignments_reconciled=True,
            evidence=[self.put('reconnection.json', b'{"fixture":true}')])
        with self.assertRaises(RunConflict):
            self.store.update('run', approved)
        approve_resolution(self.store, 'run', approved)
        resumed = self.store.update('run', approved)
        self.assertIn(self.stage, resumed['supervision']['ready'])
        pid = self.setup_proposal()
        self.assertNotIn('save', self.get()['supervision']['ready'])
        run = self.store.operator_decision('run', self.event('decide_proposal', operator='fixture',
            proposal_id=pid, outcome='approve', reason='Reviewed after recovery'))
        self.assertEqual(run['supervision']['ready'], ['save'])
        self.assertEqual(run['supervision']['author_executions'], 11)
        self.stage = 'save'
        run = self.apply('start', input_hash='2'*64, agent_id='coordinator')
        result = self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        receipt = dict(saved_version_id=result['version_id'], submission_hash=result['submission_hash'],
                       artifacts=[self.put('commit.json', json.dumps(result).encode())])
        saved = self.apply('reconcile_save', lease_id=run['stages']['save']['lease_id'], **receipt)
        self.assertEqual(saved['supervision']['ready'], ['readback'])
        self.stage = 'readback'
        run = self.apply('start', input_hash='3'*64, agent_id='reader')
        done = self.apply('complete', lease_id=run['stages']['readback']['lease_id'], **receipt)
        self.assertEqual(done['status'], 'completed')

        refs = self.archive_components('run')
        for name in ('interruption.json', 'reconnection.json'):
            path = self.archive.path('TEST', 'run', name)
            original = path.read_bytes()
            path.write_bytes(b'{}')
            with self.subTest(file=name), self.assertRaisesRegex(RunConflict, name):
                self.accept_components('run', receipt, refs)
            self.assertEqual(self.archive.get('TEST', 'run')['status'], 'in_progress')
            path.write_bytes(original)
        self.assertEqual(self.accept_components('run', receipt, refs)['status'], 'accepted')

    def test_changed_base_blocks_activation(self):
        r = self.store.update('run', self.prepare())
        def stale(*_):
            raise RunConflict('Base changed')
        self.store.base_validator = stale
        with self.assertRaisesRegex(RunConflict, 'Base changed'):
            self.apply('activate', lease_id=r['stages'][self.stage]['lease_id'], activation_id='a')
        self.assertEqual(self.get()['supervision']['author_executions'], 0)

    def correct_evidence(self, candidate, verifier, assessment=None):
        import review_continuation as continuation
        import review_correction as correction
        from review_recovery import binding

        def pin(name, data):
            return self.put(name + '.json', json.dumps(data).encode())

        self.stage = 'evidence_verifier'
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Fixture adoption')
        self.apply('adopt_evidence_correction', policy_version=correction.VERSION,
                   document=self.put('correction.md', correction.policy_document()),
                   coordinator_id='lead', reason='Fixture adoption')
        source = self.put('release.txt', b'Revenue grew. No sequential comparison disclosed.')
        path = '/reporting_context/material_facts/0'
        prior = deepcopy(candidate)
        text = 'Revenue grew sequentially.'
        prior['core_evidence_pack']['reporting_context']['material_facts'][0] = text
        next(row for row in prior['claims'] if row['path'] == path)['text'] = text

        def start(name, agent, data):
            self.inp = pin(name + '-input', data)
            request = self.prepare()
            request['dependencies'].append(source)
            outputs = [dict(path=name+'-output.JSON', kind='output'),
                       dict(path=name+'-handoff.json', kind='handoff')]
            result = self.store.update('run', dict(request, agent_id=agent, outputs=outputs))
            lease = result['stages'][self.stage]['lease_id']
            return binding(self.apply('activate', lease_id=lease, activation_id=name), self.stage)

        def checkpoint(name, identity, report):
            files = [self.put(name+'-output.JSON', json.dumps(report).encode()),
                     pin(name+'-handoff', dict(name=name))]
            self.apply('checkpoint_assignment', files=files, lease_id=identity['lease_id'])
            return files

        initial = start('initial', 'original-verifier', prior)
        finding = dict(id='F1', detail='Sequential growth is unsupported')
        checkpoint('initial', initial, dict(binding=initial, findings=[finding],
            checks=[dict(path=path, status='unsupported', detail=finding['detail'])],
            correction_requests=[dict(path=path, finding_id='F1')]))
        cycle = correction.current(self.get())
        self.assertEqual(cycle['status'], 'queued')
        stop = pin('host-stop', dict(receipt_source='host_controller', binding=initial,
                   host_agent_id=initial['agent_id'], state='stopped', host_event_id='stop-1'))
        manifest = pin('amendment', dict(version='review_evidence_correction_candidate_v1',
            run_id='run', base_version_id=1, input_hashes=self.get()['input_hashes'],
            correction_id=cycle['id'], candidate=pin('candidate', candidate), mode='wording',
            rationale='Remove unsupported comparison', sources=[source], gap=None))
        self.apply('correction_candidate', correction_id=cycle['id'], manifest=manifest,
                   host_stops={'evidence_verifier': stop})
        fresh = start('corrected', verifier['run_id'], candidate)
        report = dict(version='review_evidence_correction_assessment_v1', binding=fresh,
                      correction_id=cycle['id'], input_hash=fresh['input_hash'], outcome='accepted',
                      material_change=False, contrary_evidence_removed=False,
                      remaining_evidence_sufficient=True, affected_conclusions_supported=True,
                      rationale='Checked every claim and modeling implication',
                      checks=verifier['output']['checks'])
        if assessment:
            report.update(assessment)
        files = checkpoint('corrected', fresh, report)
        r = self.apply('correction_verification', correction_id=cycle['id'], assessment=files[0])
        if assessment:
            return r
        self.assertEqual(correction.current(r)['status'], 'accepted')
        self.apply('complete', lease_id=fresh['lease_id'], artifacts=files)

    def author(self, stage, agent, data, prefix=''):
        name = prefix + stage
        self.stage = stage
        self.inp = self.put(name+'-input.json', json.dumps(data).encode())
        outputs = [dict(path=name+'-'+k+'.json', kind=k) for k in ('output','handoff')]
        result = self.store.update('run', dict(self.prepare(), agent_id=agent['run_id'], outputs=outputs))
        lease = result['stages'][stage]['lease_id']
        self.apply('activate', lease_id=lease, activation_id=name)
        files = [self.put(outputs[0]['path'],json.dumps(agent.get('output',agent)).encode()),
                 self.put(outputs[1]['path'],b'{}')]
        self.apply('checkpoint_assignment', files=files, lease_id=lease)
        self.apply('complete', artifacts=files, lease_id=lease)

    def test_first_pass_cannot_disavow_independence_inside_the_original(self):
        author = self.author
        def change(stage, agent, data, prefix=''):
            if stage == 'evidence_assembler':
                agent['output']['independent_first_pass'] = False
            return author(stage, agent, data, prefix)
        self.author = change
        with self.assertRaisesRegex(RunConflict, 'assembler'):
            self.setup_proposal(evidence_only=True)
        self.assertEqual(self.get()['stages']['evidence_verifier']['attempt'], 0)

    def test_auditor_envelope_cannot_override_a_stale_original_input_hash(self):
        author, put = self.author, self.put
        def change(stage, agent, data, prefix=''):
            if stage == 'omission_auditor':
                agent['output']['input_hash'] = '0' * 64
            return author(stage, agent, data, prefix)
        def wrap(name, raw):
            if name == 'omission_auditor-output.json':
                raw = json.dumps(self.payload['evidence_provenance']['agents'][1]).encode()
            return put(name, raw)
        self.author, self.put = change, wrap
        with self.assertRaisesRegex(RunConflict, 'omission_auditor'):
            self.setup_proposal(evidence_only=True)
        self.assertEqual(self.get()['stages']['evidence_verifier']['attempt'], 0)

    def test_verifier_cannot_reassign_a_different_role_under_a_valid_envelope(self):
        author = self.author
        def change(stage, agent, data, prefix=''):
            if stage == 'evidence_verifier':
                agent['output']['role'] = 'assembler'
            return author(stage, agent, data, prefix)
        self.author = change
        with self.assertRaisesRegex(RunConflict, 'erifier'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['variable_evidence']['attempt'], 0)

    def test_correction_cannot_accept_an_assessment_naming_another_verifier(self):
        with self.assertRaisesRegex(ValueError, 'erifier'):
            self.setup_proposal(correction=True, evidence_only=True, assessment=dict(run_id='original-verifier'))
        run = self.get()
        cycle, = run['evidence_correction']['cycles']
        self.assertEqual(cycle['status'], 'verifying')
        self.assertEqual(run['blockers'][cycle['blocker_id']]['status'], 'open')

    def test_pinned_review_instructions_are_not_a_challenge_report(self):
        ids = self.challenge_reviewers()
        raw = self.archive.read('TEST', 'run', 'economic-review.md')[0]
        copy = self.put('impact-review.md', raw.replace(b'\r\n', b'\n'))
        self.apply('activity', activity=dict(id='copy', label='Impact', kind='agent', agent_id='four',
                   input_hash='3'*64, status='completed', artifacts=[copy]))
        event = self.event('challenge_decision', decision='no_change', reviewers=ids[:2]+['copy'],
                           reason='No change', artifacts=[self.inp])
        with self.assertRaisesRegex(RunConflict, 'independent'):
            self.store.update('run', event)
        self.assertEqual(self.get()['revision'], event['expected_revision'])
        self.store.update('run', dict(event, reviewers=ids))

    def test_pinned_methodology_is_not_a_challenge_disposition(self):
        ids = self.challenge_reviewers()
        raw = self.archive.read('TEST', 'run', next(iter(self.pins)))[0]
        copied = self.put('disposition.md', raw)
        event = self.event('challenge_decision', decision='no_change', reviewers=ids,
                           reason='No change', artifacts=[copied])
        with self.assertRaisesRegex(RunConflict, 'disposition'):
            self.store.update('run', event)
        self.assertEqual(self.get()['revision'], event['expected_revision'])
        self.store.update('run', dict(event, artifacts=[copied, self.inp]))

    def test_scenario_freeze_requires_integer_variable_lineage_before_dispatch(self):
        put = self.put
        def change(name, raw):
            if name == 'common.json':
                common = json.loads(raw)
                sources = common['key_variables'][0]['source_variable_ids']
                sources[0] = float(sources[0])
                raw = json.dumps(common).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'variable'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_amendment_cannot_use_the_superseded_verifier_candidate_as_its_source(self):
        candidate = self.setup_proposal(correction=True, evidence_only=True)
        event, manifest, _ = self.amendment_request(candidate)
        cycle, = self.get()['evidence_correction']['cycles']
        raw = self.archive.read('TEST', 'run', cycle['candidate']['path'])[0]
        prior = json.loads(raw)
        for index, document in enumerate((prior, prior['core_evidence_pack'])):
            source = self.put(f'filing-{index}.json', json.dumps(document, indent=2).encode())
            manifest['changes'][0]['sources'] = [source]
            pin = self.put(f'changed-{index}.json', json.dumps(manifest).encode())
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, 'source'):
                self.store.update('run', dict(event, manifest=pin))
            self.assertEqual(self.get()['revision'], event['expected_revision'])
        self.assertEqual(self.store.update('run', event)['supervision']['author_executions'], 4)

    def amendment_request(self, candidate=None):
        import review_continuation as continuation
        if candidate is None:
            candidate = self.setup_proposal(evidence_only=True)
            self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                       document=self.put('continuation.md', continuation.policy_document()), reason='Adopt')
        self.stage = 'evidence_preflight'
        lease = self.apply('start', input_hash='2'*64, agent_id='lead')['stages'][self.stage]['lease_id']
        prior = candidate['core_evidence_pack']
        prior_pin = self.put('prior.json', json.dumps(prior).encode())
        self.apply('classify_blocker', lease_id=lease, blocker=dict(id='late',
            category='evidence_amendment', owner='lead', reason='Material finding',
            remediation='Revise the dated fact', completion_criteria='Verify again', evidence=[prior_pin]))
        proposed = deepcopy(prior)
        fact = 'Growth occurred year over year, not sequentially.'
        proposed['reporting_context']['material_facts'][0] = fact
        change = dict(path='/reporting_context/material_facts/0',
                      prior=prior['reporting_context']['material_facts'][0], new=fact,
                      reason='Correct comparison', sources=[self.put('source.txt', fact.encode())])
        manifest = dict(version='review_evidence_amendment_v1', run_id='run', base_version_id=1,
                        input_hashes=self.get()['input_hashes'], prior_pack=prior_pin,
                        proposed_pack=self.put('proposed.json', json.dumps(proposed).encode()), changes=[change])
        event = self.event('evidence_amendment', reason='Material update', worker_stopped=True,
                           blocker_id='late', manifest=self.put('material-amendment.json', json.dumps(manifest).encode()))
        return event, manifest, candidate

    def test_amendment_retires_all_stage_holds_even_with_coordinator_stage(self):
        event, _, candidate = self.amendment_request()
        self.clock += 10
        run = self.store.update('run', dict(event, stage='lead'))
        self.assertEqual(run['stages']['evidence_preflight']['status'], 'pending')
        self.assertFalse(run['execution_clock_running'])
        self.clock += 10
        first = self.payload['evidence_provenance']['agents'][0]
        self.author('evidence_assembler', first, candidate['research_input'], 'fresh-')
        self.clock += 5
        resumed = self.get()
        self.assertTrue(resumed['execution_clock_running'])
        self.assertEqual(resumed['execution_elapsed_seconds'], run['execution_elapsed_seconds'] + 5)

    def test_nonclaim_amendment_cannot_grant_an_execution_allowance(self):
        event, manifest, candidate = self.amendment_request()
        # A list of administrative notes must not become a factual claim ledger.
        proposed = dict(candidate['core_evidence_pack'], notes=['Administrative update'])
        manifest['proposed_pack'] = self.put('notes-pack.json', json.dumps(proposed).encode())
        manifest['changes'][0].update(path='/notes/0', prior=None, new=proposed['notes'][0])
        pin = self.put('notes-change.json', json.dumps(manifest).encode())
        with self.assertRaisesRegex(ValueError, 'Core Evidence Pack'):
            self.store.update('run', dict(event, manifest=pin))
        self.assertEqual(self.get()['revision'], event['expected_revision'])
        self.assertEqual(self.get()['continuation']['amendments'], [])

    def test_waiting_assignment_guidance_respects_reconciliation_holds(self):
        from review_recovery import recovery_plan
        from work_supervisor import plan
        reserved = self.store.update('run', self.prepare())
        lease = reserved['stages'][self.stage]['lease_id']
        receipt = self.put('pause.json', json.dumps(dict(source='work_tool_error',
            code='environment_offline', environment_id='fixture', tool_call_id='call')).encode())
        self.apply('infrastructure_pause', reason='Synthetic outage',
                   observation=dict(kind='executor_unavailable', receipt=receipt))
        self.restart()
        paused = self.get()
        with self.assertRaisesRegex(RunConflict, 'Infrastructure'):
            self.apply('activate', lease_id=lease, activation_id='blocked')
        for run, action in [(reserved, 'check_activation'), (paused, 'reconcile_infrastructure'),
                            (dict(paused, restore_reconciliation_required=True), 'reconcile_restore'),
                            (dict(reserved, recovery_dispatches={'pending': dict(state='committed',
                                 binding=dict(stage='omission_auditor'))}), 'reconcile_delivery')]:
            with self.subTest(action=action):
                self.assertEqual(plan(run, self.clock)['assignments'][0]['next'], action)
                self.assertEqual(recovery_plan(self.archive, run)['stages'][self.stage]['next_action'], action)
        self.assertEqual(self.get()['supervision']['author_executions'], 0)

    def test_policy_adoption_cannot_pin_unusable_json_for_every_author(self):
        import review_continuation as continuation
        raw = continuation.policy_document()
        event = self.event('adopt_recovery_policy', policy_version=continuation.VERSION,
                           document=self.put('policy.JSON', raw), reason='Adopt')
        with self.assertRaisesRegex(ValueError, 'JSON'):
            self.store.update('run', event)
        self.assertNotIn('continuation', self.get())
        self.store.update('run', dict(event, document=self.put('policy.md', raw)))
        self.active()

    def test_economic_adoption_checks_remaining_contract_capacity(self):
        from unittest.mock import patch
        event, _, _ = self.amendment_request()
        previous = self.store.update('run', event)
        # Fifteen common pins plus role input and supporting document fit.
        # Adding two more immutable economic pins would strand the new generation.
        with patch('review_recovery.MAX_FILES', 17), self.assertRaisesRegex(RunConflict, 'dependency limit'):
            self.adopt_after_proposal()
        self.assertEqual(self.get()['revision'], previous['revision'])
        self.assertNotIn('economic_contract', self.get())
        self.assertIn('economic_contract', self.adopt_after_proposal())

    def test_correction_adoption_checks_remaining_contract_capacity(self):
        from unittest.mock import patch
        import review_correction as correction
        event, _, _ = self.amendment_request()
        previous = self.store.update('run', event)
        adoption = self.event('adopt_evidence_correction', policy_version=correction.VERSION,
            document=self.put('correction.md', correction.policy_document()),
            reason='Adopt', coordinator_id='coordinator')
        with patch('review_recovery.MAX_FILES', 17), self.assertRaisesRegex(RunConflict, 'dependency limit'):
            self.store.update('run', adoption)
        self.assertEqual(self.get()['revision'], previous['revision'])
        self.assertNotIn('evidence_correction', self.get())
        self.assertIn('evidence_correction', self.store.update('run', adoption))

    def check_bad_amendment_source(self, source, message):
        event, manifest, _ = self.amendment_request()
        source_pin = source()
        manifest['changes'][0]['sources'] = [source_pin]
        pin = self.put('changed-amendment.json', json.dumps(manifest).encode())
        before = self.get()
        with self.assertRaisesRegex(ValueError, message):
            self.store.update('run', dict(event, manifest=pin))
        self.assertEqual(self.get()['revision'], before['revision'])
        self.assertEqual(self.get()['stages'], before['stages'])
        self.assertEqual(self.get()['continuation']['amendments'], [])
        self.assertEqual(self.store.update('run', event)['supervision']['author_executions'], 3)

    def test_amendment_rejects_malformed_mandatory_json(self):
        self.check_bad_amendment_source(lambda: self.put('filing.JSON', b'{"v":1,"v":2}'), 'JSON')

    def test_amendment_cannot_make_a_peer_output_mandatory(self):
        def copied_answer():
            original = self.get()['stages']['omission_auditor']['artifacts'][0]
            raw = self.archive.read('TEST', 'run', original['path'])[0]
            return self.put('renamed.json', json.dumps(json.loads(raw), indent=4).encode())
        self.check_bad_amendment_source(copied_answer, 'peer')

    def test_amendment_rejects_empty_source_record(self):
        self.check_bad_amendment_source(lambda: self.put('placeholder.json', b'{ }'), 'source')

    def test_correction_rejects_bom_only_source_before_retirement(self):
        put = self.put
        self.put = lambda name, raw: put(name, b'\xef\xbb\xbf \n' if name == 'release.txt' else raw)
        with self.assertRaisesRegex(ValueError, 'source'):
            self.setup_proposal(correction=True, evidence_only=True)
        run = self.get()
        self.assertEqual(run['evidence_correction']['cycles'][0]['status'], 'queued')
        self.assertEqual(run['stages']['evidence_verifier']['execution_attempts'], 1)

    def test_whitespace_only_correction_does_not_retire_the_verifier(self):
        put = self.put
        def change(name, raw):
            if name == 'candidate.json':
                candidate = json.loads(raw)
                text = '  Revenue grew sequentially.\n'
                candidate['core_evidence_pack']['reporting_context']['material_facts'][0] = text
                next(row for row in candidate['claims']
                     if row['path'] == '/reporting_context/material_facts/0')['text'] = text
                raw = json.dumps(candidate).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(ValueError, 'wording correction'):
            self.setup_proposal(correction=True, evidence_only=True)
        run = self.get()
        self.assertEqual(run['evidence_correction']['cycles'][0]['status'], 'queued')
        self.assertEqual(run['stages']['evidence_verifier']['execution_attempts'], 1)

    def test_amendment_requires_a_substantive_claim_change(self):
        event, manifest, candidate = self.amendment_request()
        change = manifest['changes'][0]
        for i, text in enumerate(['   ', '  '+change['prior']+'\n']):
            proposed = deepcopy(candidate['core_evidence_pack'])
            proposed['reporting_context']['material_facts'][0] = change['new'] = text
            manifest['proposed_pack'] = self.put(f'new-{i}.json', json.dumps(proposed).encode())
            pin = self.put(f'manifest-{i}.json', json.dumps(manifest).encode())
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'claim'):
                self.store.update('run', dict(event, manifest=pin))
            self.assertEqual(self.get()['revision'], event['expected_revision'])
        self.assertEqual(self.store.update('run', event)['supervision']['author_executions'], 3)

    def test_verifier_cannot_be_assigned_an_empty_claim_with_matching_ledger(self):
        from work_supervisor import check_verifier_candidate
        candidate = self.setup_proposal(evidence_only=True)
        candidate['core_evidence_pack']['reporting_context']['material_facts'][0] = '  '
        next(row for row in candidate['claims'] if row['path'] == '/reporting_context/material_facts/0')['text'] = '  '
        with self.assertRaisesRegex(ValueError, 'claim'):
            check_verifier_candidate(self.get(), candidate, None)

    def test_amendment_requires_nonempty_source_bytes(self):
        event, manifest, _ = self.amendment_request()
        manifest['changes'][0]['sources'] = [self.put('blank.txt', b'  ')]
        pin = self.put('blank-amendment.json', json.dumps(manifest).encode())
        with self.assertRaisesRegex(ValueError, 'source'):
            self.store.update('run', dict(event, manifest=pin))
        self.assertEqual(self.get()['blockers']['late']['status'], 'open')
        self.assertEqual(self.store.update('run', event)['supervision']['author_executions'], 3)

    def test_correction_rejects_empty_source_before_retiring_verifier(self):
        put = self.put
        self.put = lambda name, raw: put(name, b'' if name == 'release.txt' else raw)
        with self.assertRaisesRegex(ValueError, 'source'):
            self.setup_proposal(correction=True, evidence_only=True)
        run = self.get()
        self.assertEqual(run['evidence_correction']['cycles'][0]['status'], 'queued')
        self.assertEqual(run['stages']['evidence_verifier']['execution_attempts'], 1)

    def test_correction_source_reaches_downstream_contracts_once(self):
        self.setup_proposal(correction=True)
        self.restart()
        run = self.get()
        source, = run['evidence_correction']['cycles'][0]['sources']
        for stage in ('evidence_verifier', 'variable_evidence', 'scenario_a', 'scenario_e'):
            with self.subTest(stage=stage):
                self.assertEqual(run['stages'][stage]['output_contract']['dependencies'].count(source), 1)
        self.assertIn(source, run['activities']['economic-check']['output_contract']['dependencies'])

    def test_amendment_cannot_retire_work_if_mandatory_dependencies_will_not_fit(self):
        from unittest.mock import patch
        event, _, _ = self.amendment_request()
        before = self.get()
        # Ten methods, policy, manifest, both packs and one source already fill
        # fifteen slots, leaving no room for the supporting document or role input.
        with patch('review_recovery.MAX_FILES', 15), self.assertRaisesRegex(RunConflict, 'dependency limit'):
            self.store.update('run', event)
        self.assertEqual(self.get()['revision'], before['revision'])
        self.assertEqual(self.get()['stages'], before['stages'])
        self.assertEqual(len(self.store.update('run', event)['continuation']['amendments']), 1)

    def test_retired_evidence_authors_cannot_coordinate_corrections(self):
        import review_correction as correction
        event, _, _ = self.amendment_request()
        roles = ('evidence_assembler', 'omission_auditor', 'evidence_verifier')
        authors = [self.get()['stages'][stage]['agent_id'] for stage in roles]
        self.store.update('run', event)
        self.restart()
        args = dict(policy_version=correction.VERSION, document=self.put('correction.md', correction.policy_document()),
                    reason='Adopt')
        for author in authors:
            with self.assertRaisesRegex(RunConflict, 'coordinator'):
                self.apply('adopt_evidence_correction', coordinator_id=author, **args)
        self.apply('adopt_evidence_correction', coordinator_id='independent-lead', **args)

    def test_correction_cannot_leave_no_room_for_independent_assessment(self):
        from unittest.mock import patch
        apply = self.apply
        def bounded(action, **args):
            if action == 'correction_candidate':
                # Ten methods, two policies, four correction records, one source
                # and one supporting contract leave no room for the assessment.
                with patch('review_recovery.MAX_FILES', 18):
                    return apply(action, **args)
            return apply(action, **args)
        self.apply = bounded
        with self.assertRaisesRegex(RunConflict, 'dependency limit'):
            self.setup_proposal(correction=True, evidence_only=True)
        run = self.get()
        self.assertEqual(run['evidence_correction']['cycles'][0]['status'], 'queued')
        self.assertEqual(run['stages']['evidence_verifier']['execution_attempts'], 1)

    def test_never_activated_author_remains_eligible_to_coordinate_corrections(self):
        import review_continuation as continuation
        import review_correction as correction
        from review_reservations import approve_stop
        release = self.waiting_release()
        approve_stop(self.store, 'run', self.stage, release, 'admin')
        self.store.update('run', release)
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Adopt')
        run = self.apply('adopt_evidence_correction', policy_version=correction.VERSION,
                         document=self.put('correct.md', correction.policy_document()),
                         reason='Adopt', coordinator_id='worker')
        self.assertEqual(run['supervision']['author_executions'], 0)

    def test_challenge_report_cannot_be_the_common_input(self):
        ids = self.challenge_reviewers(canonical_hash(self.research))
        report = self.put('echo.json', json.dumps(self.research, indent=2).encode())
        self.apply('activity', activity=dict(id='echo', kind='agent', label='Impact', agent_id='echo',
                   input_hash=canonical_hash(self.research), status='completed', artifacts=[report]))
        revision = self.get()['revision']
        with self.assertRaisesRegex(RunConflict, 'independent'):
            self.apply('challenge_decision', decision='no_change', reviewers=ids[:2]+['echo'],
                       reason='Checked', artifacts=[self.inp])
        self.assertEqual(self.get()['revision'], revision)

    def test_challenge_report_cannot_repackage_a_contracted_dependency(self):
        ids = self.challenge_reviewers(canonical_hash(self.research))
        brief = self.put('brief.json', b'{"context": "before review"}')
        lease = self.contracted_impact_review(None, [brief])
        files = [self.put('impact.json', b'{"context":"before review"}'),
                 self.put('notes.json', b'{"handoff":true}')]
        self.apply('checkpoint_assignment', **lease, files=files)
        run = self.apply('activity', activity=dict(id='impact', status='completed', artifacts=files))
        with self.assertRaisesRegex(RunConflict, 'independent'):
            self.apply('challenge_decision', decision='re_evaluate', reviewers=ids[:2]+['impact'],
                       reason='Material', artifacts=[self.inp])
        self.assertEqual(self.get()['revision'], run['revision'])

    def test_challenge_report_cannot_be_an_incoming_handoff(self):
        ids = self.challenge_reviewers()
        brief = self.put('brief.md', b'Context for the reviewers')
        self.apply('activity', activity=dict(id='prep', kind='system', label='Prepare',
                   status='completed', artifacts=[brief]))
        self.apply('activity', activity=dict(id='echo', kind='agent', label='Impact', agent_id='echo',
                   input_hash='3'*64, status='completed', artifacts=[brief],
                   inputs=[dict(node_id='prep', artifacts=[brief])]))
        with self.assertRaisesRegex(RunConflict, 'independent'):
            self.apply('challenge_decision', decision='supplement_only', reviewers=ids[:2]+['echo'],
                       reason='Checked', artifacts=[self.inp])

    def test_challenge_empty_records_do_not_count_as_reports(self):
        ids = self.challenge_reviewers()
        for i, raw in enumerate([b'{}', b' [ ] ', b'null', b'"  "', b'\xef\xbb\xbf \n']):
            name = 'empty'+str(i)
            self.apply('activity', activity=dict(id=name, label='Impact', kind='agent', agent_id=name,
                       input_hash='3'*64, status='completed', artifacts=[self.put(name+'.txt', raw)]))
            with self.subTest(raw=raw), self.assertRaisesRegex(RunConflict, 'independent'):
                self.apply('challenge_decision', decision='re_evaluate', reviewers=ids[:2]+[name],
                           reason='Material', artifacts=[self.inp])
        self.apply('challenge_decision', decision='no_change', reviewers=ids,
                   reason='Checked', artifacts=[self.inp])

    def test_challenge_requires_nonblank_disposition_evidence(self):
        ids = self.challenge_reviewers()
        empty = [self.put('blank.md', b' \r\n'), self.put('empty.json', b'{}')]
        event = self.event('challenge_decision', decision='no_change', reviewers=ids,
                           reason='No change', artifacts=empty)
        with self.assertRaisesRegex(RunConflict, 'disposition'):
            self.store.update('run', event)
        self.assertEqual(self.get()['revision'], event['expected_revision'])
        status = self.store.update('run', dict(event, artifacts=empty+[self.put('lead.md', b'Covered by Base')]))
        self.assertEqual(status['status'], 'completed')

    def test_blank_receipts_cannot_complete_save_or_readback(self):
        run = self.approve_and_start(self.setup_proposal())
        result = self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        empty = [self.put('blank.md', b' \t\n'), self.put('placeholder.json', b'[]')]
        for stage in ('save', 'readback'):
            self.stage = stage
            if stage == 'readback':
                run = self.apply('start', agent_id='reader', input_hash='3'*64)
            event = self.event('complete', lease_id=run['stages'][stage]['lease_id'],
                               saved_version_id=result['version_id'], submission_hash=result['submission_hash'],
                               artifacts=empty)
            with self.subTest(stage=stage), self.assertRaisesRegex(RunConflict, 'receipt'):
                self.store.update('run', event)
            self.assertEqual(self.get()['revision'], run['revision'])
            record = self.put(stage+'.json', json.dumps(result).encode())
            run = self.store.update('run', dict(event, artifacts=[record, *empty]))
        self.assertEqual(run['status'], 'completed')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 2)

    def test_only_retired_malformed_peer_json_can_use_byte_identity(self):
        from work_supervisor import json_digest
        pin = dict(path='answer.json')
        for raw in (b'{"v":NaN}', b'{"v":1e999}', b'{"v":1,"v":2}'):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    json_digest(raw, pin)
                self.assertIsNone(json_digest(raw, pin, interrupted=True))
        self.assertEqual(json_digest(b'{ "v":1.0 }', pin, interrupted=True), canonical_hash({'v':1}))

    def test_rejected_nonfinite_original_does_not_strand_clean_peer(self):
        state = self.active()
        raw = b'{"amount":NaN}'
        self.apply('checkpoint_assignment', lease_id=state['lease_id'],
                   files=[self.put('answer.json', raw), self.put('handoff.json', b'{}')])
        self.apply('fail', lease_id=state['lease_id'], message='Rejected nonfinite JSON',
                   failure_kind='analytical_validation')
        self.apply('retry', worker_stopped=True, reason='Rejected original')
        self.check_clean_peer(raw)

    def test_rejected_duplicate_keys_do_not_strand_clean_peer(self):
        state = self.active()
        raw = b'{"amount":0,"amount":10}'
        self.apply('checkpoint_assignment', lease_id=state['lease_id'],
                   files=[self.put('answer.json', raw), self.put('handoff.json', b'{}')])
        self.apply('fail', lease_id=state['lease_id'], message='Rejected ambiguous JSON',
                   failure_kind='analytical_validation')
        self.apply('retry', worker_stopped=True, reason='Rejected original')
        self.check_clean_peer(raw)

    def test_amendment_needs_exact_integer_base(self):
        event, manifest, _ = self.amendment_request()
        for i, invalid in enumerate((True, 1.0)):
            pin = self.put(f'bad-base-{i}.json', json.dumps(dict(manifest, base_version_id=invalid)).encode())
            with self.assertRaisesRegex(ValueError, 'manifest'):
                self.store.update('run', dict(event, manifest=pin))
        self.assertEqual(self.get()['revision'], event['expected_revision'])
        self.assertEqual(len(self.store.update('run', event)['continuation']['amendments']), 1)

    def test_amendment_preserves_original_generation_on_damaged_verifier(self):
        event, _, _ = self.amendment_request()
        for name in ('evidence_verifier-output.json', 'continuation.md', 'omission_auditor-handoff.json'):
            path = self.archive.path('TEST', 'run', name)
            original = path.read_bytes()
            try:
                path.write_bytes(b'corrupt')
                with self.subTest(name=name), self.assertRaises(ValueError):
                    self.store.update('run', event)
                self.assertEqual(self.get()['revision'], event['expected_revision'])
                self.assertEqual(self.get()['continuation']['amendments'], [])
            finally:
                path.write_bytes(original)
        self.assertEqual(len(self.store.update('run', event)['continuation']['amendments']), 1)

    def test_fresh_research_cannot_change_amendment_cutoff(self):
        event, _, candidate = self.amendment_request()
        self.store.update('run', event)
        self.restart()
        from tools.review_control import transfer
        from test_review_handoffs import DispatchTests
        from unittest.mock import Mock, patch
        self.stage = 'evidence_assembler'
        changed = dict(candidate['research_input'], as_of='2099-01-01')
        local = DispatchTests()
        local.setUp()
        self.addCleanup(local.doCleanups)
        contract = 'work-review-preflight.md'
        local.plan.update(run_id='run', role=self.stage, input=local.file('changed.json', changed),
                          contracts=[local.raw_file(contract, (local.repo/'docs'/contract).read_bytes())])
        client = Mock()
        client.get.return_value = self.get()
        client.request.return_value = {'evaluation': self.archive.get('TEST', 'run')}
        spec = dict(run_id='run', stage=self.stage, action='prepare_assignment', agent_id='worker',
                    expected_revision=self.get()['revision'], event_id='fresh', dispatch=local.plan,
                    additional=[], report='dispatch.json', kinds={'scenario_a.json':'output',
                    'scenario_a_financials.json':'handoff'})
        prior = self.archive.read('TEST', 'run', 'prior.json')[0]
        with patch('tools.review_control.get_file', return_value=prior), patch(
                'tools.review_control.preserve_files') as upload:
            with self.assertRaisesRegex(RunConflict, 'cutoff'):
                transfer(local.root, spec, client)
            upload.assert_not_called()
            self.assertFalse((local.root/'dispatch.json').exists())
        self.inp = self.put('changed.json', json.dumps(changed).encode())
        with self.assertRaisesRegex(RunConflict, 'cutoff'):
            self.store.update('run', self.prepare())
        self.inp = self.put('fresh.json', json.dumps(candidate['research_input']).encode())
        run = self.store.update('run', self.prepare())
        self.assertEqual(run['supervision']['author_executions'], 3)

    def test_amendment_resolution_requires_intact_fresh_evidence_preflight(self):
        from evidence_provenance import validate_evidence_provenance
        event, manifest, candidate = self.amendment_request()
        self.store.update('run', event)
        proof = deepcopy(self.payload['evidence_provenance'])
        first, second, verifier = proof['agents']
        pack = json.loads(self.archive.read('TEST', 'run', 'proposed.json')[0])
        proof['pack_hash'] = proof['lead']['pack_hash'] = canonical_hash(pack)
        change = manifest['changes'][0]
        next(x for x in proof['claims'] if x['path'] == change['path'])['text'] = change['new']
        fresh = dict(candidate, core_evidence_pack=pack, claims=proof['claims'])
        verifier['input_hash'] = canonical_hash(fresh)
        self.author('evidence_assembler', first, fresh['research_input'], 'fresh-')
        self.author('omission_auditor', second, fresh['research_input'], 'fresh-')
        self.author('evidence_verifier', verifier, fresh, 'fresh-')
        self.stage = 'evidence_preflight'
        lease = self.apply('start', input_hash='4'*64, agent_id='lead')['stages'][self.stage]['lease_id']
        response = dict(ok=True, symbol='TEST', core_evidence_pack=pack,
                        evidence_provenance_receipt=validate_evidence_provenance(pack, proof))
        raw = json.dumps(response).encode()
        self.apply('complete', lease_id=lease, artifacts=[self.put('fresh-response.json', raw)])
        from review_proposal import verify_amendment_preflight
        for i, bad in enumerate((dict(response, ok=False), dict(response, core_evidence_pack=candidate['core_evidence_pack']))):
            snapshot = self.get()
            snapshot['stages']['evidence_preflight']['artifacts'] = [
                self.put(f'wrong-preflight-{i}.json', json.dumps(bad).encode())]
            with self.subTest(case=i), self.assertRaisesRegex(RunConflict, 'fresh evidence preflight'):
                verify_amendment_preflight(snapshot, self.archive)
        resolution = self.event('resolve_blocker', blocker_id='late', reason='Reverified',
                                evidence=[manifest['proposed_pack']])
        path = self.archive.path('TEST', 'run', 'fresh-response.json')
        path.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            self.store.update('run', resolution)
        self.assertEqual(self.get()['blockers']['late']['status'], 'amendment_started')
        path.write_bytes(raw)
        result = self.store.update('run', resolution)
        self.assertEqual(result['blockers']['late']['status'], 'resolved')
        self.assertEqual(result['supervision']['author_executions'], 6)

    def test_infrastructure_resolution_checks_originals_completed_during_pause(self):
        from review_infrastructure import approve_resolution
        lease = self.active()['lease_id']
        receipt = self.put('outage.json', json.dumps(dict(source='work_tool_error',
            code='environment_offline', environment_id='test', tool_call_id='call')).encode())
        paused = self.apply('infrastructure_pause', reason='Lost host',
                            observation=dict(kind='executor_unavailable', receipt=receipt))
        files = [self.put('answer.json', b'{"result":1}'), self.put('handoff.json', b'{}')]
        self.apply('checkpoint_assignment', files=files, lease_id=lease)
        self.apply('complete', lease_id=lease, artifacts=files)
        event = self.event('infrastructure_resolve', task_id=paused['infrastructure_recovery']['id'],
                           reason='Manual reconciliation', operator='fixture', manual_reconciliation=True,
                           writes_reconciled=True, assignments_reconciled=True, evidence=[self.inp])
        path = self.archive.path('TEST', 'run', 'answer.json')
        raw = path.read_bytes()
        path.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            approve_resolution(self.store, 'run', event)
        path.write_bytes(raw)
        approve_resolution(self.store, 'run', event)
        self.restart()
        path.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            self.store.update('run', event)
        self.assertEqual(self.get()['supervision']['ready'], [])
        path.write_bytes(raw)
        self.assertIn('omission_auditor', self.store.update('run', event)['supervision']['ready'])

    def setup_proposal(self, save=True, *, substitute_challenge=False, peer_dependency=False, correction=False,
                       evidence_only=False, substitute_preview=False, assessment=None, transport_block=False,
                       before_research=None, before_scenarios=None):
        from test_agent_scenario_submission import AgentScenarioSubmissionTests
        import web_server as web
        from unittest.mock import patch
        fixture = AgentScenarioSubmissionTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.web = web
        self.conn = fixture.conn
        for name, value in [('operational_db_path', self.root/'ops.db'), ('evaluation_archive', self.archive)]:
            p = patch.object(web, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        self.store.preview_validator = web.validate_supervised_preview
        self.store.readback_validator = web.validate_review_readback
        self.store.base_validator = web.validate_review_base
        self.store.unsaved_validator = web.validate_review_unsaved
        payload = dict(fixture.v2_payload(), dry_run=True, work_review_run_id='run')
        self.payload = payload
        if before_research:
            before_research()
        from evidence_provenance import evidence_research_input, evidence_verifier_input
        from agentic_review_provenance import blind_reviewer_input
        if save:
            with self.store.connect() as c:
                c.execute("UPDATE work_review_runs SET data=json_set(data,'$.save_required',json('true'))")
        proof = payload['evidence_provenance']
        pack = payload['core_evidence_pack']
        research = evidence_research_input(pack, [next(s for s in proof['source_manifest']
                    if s['source_id'] == i) for i in proof['research_source_ids']])
        first, second, verifier = proof['agents']
        candidate = evidence_verifier_input(research, pack, proof['claims'], first['output'],
                                             second['output'], proof['source_manifest'])
        def finish(stage, document):
            self.stage = stage
            pin = self.put(stage + '.json', json.dumps(document).encode())
            r = self.apply('start', input_hash='2'*64, agent_id='test')
            self.apply('complete', lease_id=r['stages'][stage]['lease_id'], artifacts=[pin])

        self.author('evidence_assembler', first, research)
        self.author('omission_auditor', second, research)
        if correction:
            result = self.correct_evidence(candidate, verifier, assessment)
            if assessment:
                return result
        else:
            self.author('evidence_verifier', verifier, candidate)
        if evidence_only:
            return candidate
        from evidence_provenance import validate_evidence_provenance
        finish('evidence_preflight', dict(
            payload=dict(core_evidence_pack=pack, evidence_provenance=proof),
            response=dict(ok=True, symbol='TEST', core_evidence_pack=pack,
                          evidence_provenance_receipt=validate_evidence_provenance(pack, proof))))
        rows = self.conn.execute('SELECT * FROM analysis_version_key_variables ORDER BY id').fetchall()
        blind = blind_reviewer_input('TEST', 1, pack, payload['key_variable_review_packet']['base_case'], rows)
        for stage, reviewer in zip(('variable_evidence', 'variable_challenger','variable_impact'),
                                   payload['review_provenance']['reviewers']):
            self.author(stage, reviewer, blind)
        finish('lead', payload['review_provenance']['lead'])
        finish('variables_preflight', payload['key_variable_review_packet'])
        common = dict(core_evidence_pack=payload['core_evidence_pack'],
                      key_variables=payload['key_variables'], removed_variables=[],
                      base_case=payload['key_variable_review_packet']['base_case'])
        self.inp = self.put('common.json', json.dumps(common).encode())
        if before_scenarios and before_scenarios(common) is False:
            return self.get()
        for i, agent in enumerate(payload['review_provenance']['scenario_agents']):
            self.stage = name = 'scenario_' + 'abcde'[i]
            outputs = [dict(path=name+'-'+kind+'.json', kind=kind)
                       for kind in ('output','companion','handoff')]
            request = dict(self.prepare(), agent_id=agent['run_id'], outputs=outputs)
            if peer_dependency and name == 'scenario_b':
                request['dependencies'].append(self.get()['stages']['scenario_a']['output_bundle']['files'][0])
            result = self.store.update('run', request)
            lease = result['stages'][name]['lease_id']
            self.apply('activate', lease_id=lease, activation_id=name)
            docs = [payload['scenario_runs'][i], payload['economic_review']['scenario_models'][i], {}]
            files = [self.put(item['path'], json.dumps(doc).encode()) for item,doc in zip(outputs,docs)]
            self.apply('checkpoint_assignment', files=files, lease_id=lease)
            self.apply('complete', artifacts=files, lease_id=lease)
        return self.validate_proposal(substitute_challenge, correction, substitute_preview=substitute_preview,
                                      transport_block=transport_block)

    def validate_proposal(self, substitute_challenge=False, correction=False, prefix='', substitute_preview=False,
                          transport_block=False):
        payload = self.payload
        self.stage = 'scenario_validation'
        challenge = payload['economic_review']['challenge']
        if payload.get('targeted_decision_id'):
            r = self.apply('start', input_hash=canonical_hash(self.research), agent_id='validator')
            self.before_audit()
        body = dict(id=prefix+'economic-check', kind='agent', agent_id=challenge['reviewer_id'],
                    label='Economic challenge', stage=self.stage, phase='economic_challenge',
                    input_hash=challenge['input_hash'], status='running')
        self.apply('activity', activity=body)
        aid = body['id']
        challenge_input = {k:v for k,v in payload['economic_review'].items() if k != 'challenge'}
        refs = [dict(path=n, sha256=h, bytes=self.archive.get('TEST','run')['files'][n]['bytes'])
                for n,h in self.pins.items()]
        if correction:
            from review_continuation import required_dependencies
            refs.extend(required_dependencies(self.get()))
            refs.append(self.get()['continuation']['document'])
        refs.append(self.contracts['economic-review.md'])
        if payload.get('targeted_decision_id'):
            refs.append(r['targeted_policy'])
        refs.append(self.put(prefix+'challenge-input.json',json.dumps(challenge_input).encode()))
        self.apply('output_contract', activity_id=aid, lease_id=aid, dependencies=refs,
                   outputs=[dict(path=prefix+'economic-challenge.json',kind='output'),
                            dict(path=prefix+'challenge-handoff.json',kind='handoff')])
        original = dict(challenge,unresolved_material_count=1) if substitute_challenge else challenge
        files = [self.put(prefix+'economic-challenge.json',json.dumps(original).encode()),
                 self.put(prefix+'challenge-handoff.json',b'{}')]
        self.apply('checkpoint_assignment',activity_id=aid,lease_id=aid,files=files)
        if substitute_challenge:
            files.append(self.put(prefix+'extra-challenge.json',json.dumps(challenge).encode()))
        self.apply('activity', activity=dict(body, status='completed',artifacts=files))
        if substitute_preview or transport_block:
            r = self.apply('start', input_hash=canonical_hash(self.research), agent_id='validator')
            lease = r['stages'][self.stage]['lease_id']
            self.apply('output_contract', lease_id=lease, dependencies=refs+[self.put('validator-input.json',
                       json.dumps(self.research).encode())], outputs=[
                       dict(path='request.json', kind='output'),
                       dict(path='preview.json', kind='companion') if transport_block else
                       dict(path='declared.json', kind='output'),
                       dict(path='validation-notes.json', kind='handoff')])
        elif not payload.get('targeted_decision_id'):
            r = self.apply('start', input_hash='2'*64, agent_id='validator')
        delivered = payload
        if transport_block:
            phase = dict(id='preview', kind='coordinator', stage=self.stage, label='Dry run',
                         agent_id='validator', input_hash=canonical_hash(payload),
                         phase='final_dry_run', status='running')
            self.apply('activity', activity=phase)
            delivered = json.loads(json.dumps(payload), parse_float=lambda x:
                                   int(float(x)) if float(x).is_integer() else float(x))
        preview = self.web.submit_agent_scenarios(self.conn, 'TEST', delivered)
        request = self.put(prefix+'request.json', json.dumps(payload).encode())
        response = self.put(prefix+'preview.json', json.dumps(dict(ok=True, **preview)).encode())
        if transport_block:
            import review_continuation as policy
            files = [request, response, self.put('validation-notes.json', b'{"checked":true}')]
            self.clock += 12
            self.apply('checkpoint_assignment', lease_id=lease, files=files)
            self.apply('adopt_recovery_policy', policy_version=policy.VERSION, reason='Bounded recovery',
                       document=self.put('policy.md', policy.policy_document()))
            self.apply('activity', activity=dict(phase, status='completed'))
            event = self.event('complete', lease_id=lease, artifacts=files,
                               proposal=dict(request=request, preview=response))
            event['event_id'] = 'rejected-completion'
            with self.assertRaisesRegex(RunConflict, 'Archived preview'):
                self.store.update('run', event)
            diagnostic = dict(run_id='run', stage=self.stage, status_code=409,
                              rejected_event_id=event['event_id'], expected_revision=event['expected_revision'],
                              error='Archived preview differs from current dry run',
                              submission_hash=preview['submission_hash'], request=request, preview=response)
            pin = self.put('diagnostic.json', json.dumps(diagnostic).encode())
            blocked = self.apply('classify_blocker', lease_id=lease, blocker=dict(
                id='transport', category='unsupported_contract', owner='validator', reason='Number format',
                remediation='Compare fingerprints', completion_criteria='Exact reproduction',
                evidence=[pin, request, response]))
            return self.event('reconcile_validation', lease_id=lease, blocker_id='transport',
                              manifest=blocked['stages'][self.stage]['checkpoint']['manifest'],
                              diagnostic=pin, reason='Verify sealed preview')
        if substitute_preview:
            files = [request, self.put('declared.json', b'{"ok":false}'), self.put('validation-notes.json', b'{}')]
            self.apply('checkpoint_assignment', lease_id=lease, files=files)
            return self.apply('complete', lease_id=lease, artifacts=files+[response],
                              proposal=dict(request=request, preview=response))
        if payload.get('targeted_decision_id'):
            lease = r['stages'][self.stage]['lease_id']
            files = [request, response, self.put('validation-notes.json', b'{"checked":true}')]
            self.apply('checkpoint_assignment', lease_id=lease, files=files)
            return self.apply('complete', lease_id=lease, artifacts=files,
                              proposal=dict(request=request, preview=response))
        event = self.event('complete', lease_id=r['stages'][self.stage]['lease_id'],
                           artifacts=[request,response], proposal=dict(request=request,preview=response))
        bad = self.put(prefix+'bad.json', json.dumps(dict(preview, submission_hash='0'*64)).encode())
        with self.assertRaisesRegex(RunConflict, 'Archived preview'):
            self.store.update('run', dict(event, artifacts=[request,bad], proposal=dict(request=request,preview=bad)))
        return self.store.update('run', event)['supervision']['proposal_id']

    def test_reconcile_validation(self):
        from review_recovery import validation_guidance
        from review_validation_reconciliation import candidate, VERSION
        from unittest.mock import patch
        self.assertEqual(capabilities()['validation_reconciliation_version'], VERSION)
        event = self.setup_proposal(save=False, transport_block=True)
        before = self.get()
        self.assertEqual(validation_guidance(before, self.stage, None), 'inspect_validation_reconciliation')
        previous = dict(before['blockers']['transport'], status='resolved', id='prior')
        self.assertIsNone(candidate(dict(before, blockers=dict(before['blockers'], prior=previous))))
        self.assertIsNone(candidate(dict(before, recovery_dispatches={
            'unknown': dict(state='committed', binding=dict(stage=self.stage))})))
        self.clock += 900
        with patch.object(self.store, 'preview_validator', wraps=self.store.preview_validator) as validator:
            after = self.store.update('run', event)
            self.assertEqual(self.store.update('run', event)['revision'], before['revision'] + 1)
            validator.assert_called_once()
        self.assertEqual(after['status'], 'completed')
        self.assertEqual(after['review_outcome'], 'dry_run_complete')
        self.assertEqual(after['blockers']['transport']['status'], 'resolved')
        self.assertFalse(after['save_required'])
        self.assertEqual(before['activities'], after['activities'])
        for name, old in before['stages'].items():
            stage = after['stages'][name]
            self.assertEqual(old['attempt'], stage['attempt'])
            for key in ('lease_id', 'output_bundle', 'checkpoint', 'execution_attempts'):
                self.assertEqual(old.get(key), stage.get(key))
        p = after['stages'][self.stage]['proposal']
        audit = p['reconciliation']
        self.assertEqual(audit['diagnostic'], event['diagnostic'])
        self.assertEqual(p['submission_hash'], self.web._agent_submission_hash(self.payload))
        self.assertNotEqual(p['submission_hash'], audit['transport_submission_hash'])
        self.assertGreater(audit['converted_numbers'], 0)
        self.assertEqual(after['workflow']['execution_baseline']['through_validation_seconds'], 12)
        self.assertIn('preview', after['validation_phase_ids'])
        self.assertEqual(after['workflow']['execution_baseline']['validation_phases']['final_dry_run']['seconds'], 12)
        self.assertEqual(after['elapsed_seconds'], 912)
        self.assertEqual(after['execution_elapsed_seconds'], 12)
        graph = next(n for n in after['workflow']['nodes'] if n.get('stage') == self.stage and n['origin'] == 'stage')
        self.assertEqual(graph['elapsed_seconds'], 12)
        with self.assertRaises(RunConflict):
            self.store.update('run', dict(event, event_id='again', expected_revision=after['revision']))

    def test_reconcile_validation_rolls_back(self):
        from unittest.mock import patch
        import math
        event = self.setup_proposal(save=False, transport_block=True)
        before = self.get()
        from review_preparation import _json
        for mismatch in (dict(expected_revision=1), dict(rejected_event_id='request-1'),
                         dict(rejected_event_id='x' * 101), dict(run_id='other'), dict(status_code=409.0)):
            with self.subTest(mismatch=mismatch), patch('review_validation_reconciliation._json',
                    side_effect=lambda raw: dict(_json(raw), **mismatch)), self.assertRaises(RunConflict):
                self.store.update('run', event)
        for change in (dict(stage='save'), dict(lease_id='other'), dict(blocker_id='other'),
                       dict(manifest=event['diagnostic']), dict(diagnostic=event['manifest']),
                       dict(expected_revision=1), dict(artifacts=[]), dict(proposal={}),
                       dict(saved_version_id=1), dict(reason='')):
            with self.subTest(change=change), self.assertRaises((ValueError, RunConflict)):
                self.store.update('run', dict(event, **change))
        for name in ('base_validator', 'unsaved_validator'):
            with patch.object(self.store, name, side_effect=RunConflict('not current')):
                with self.assertRaisesRegex(RunConflict, 'not current'):
                    self.store.update('run', event)
        verify = self.store.preview_validator
        def altered(run, request):
            preview = verify(run, request)
            mid = preview['scenarios'][0]
            mid['price_mid'] = math.nextafter(mid['price_mid'], math.inf)
            return preview
        with patch.object(self.store, 'preview_validator', side_effect=altered):
            with self.assertRaisesRegex(RunConflict, 'Archived preview differs'):
                self.store.update('run', event)
        for name in ('scenario_a-output.json', 'economic-challenge.json', 'request.json',
                     'preview.json', 'diagnostic.json', event['manifest']['path']):
            path = self.archive.path('TEST', 'run', name)
            raw = path.read_bytes()
            try:
                path.write_bytes(b'{}')
                with self.subTest(name=name), self.assertRaises((RunConflict, ValueError)):
                    self.store.update('run', event)
            finally:
                path.write_bytes(raw)
        self.assertEqual(self.get(), before)
        extra = dict(before['blockers']['transport'], id='second', category='analytical_validation')
        self.apply('classify_blocker', lease_id=event['lease_id'], blocker={k:extra[k] for k in
                   ('id','category','owner','reason','remediation','completion_criteria','evidence')})
        with self.assertRaises(RunConflict):
            self.store.update('run', dict(event, expected_revision=self.get()['revision'], event_id='again'))
        self.assertEqual(self.get()['blockers']['transport']['status'], 'open')

    def test_reconcile_validation_requires_matching_journal_history(self):
        from review_proposal import fingerprint
        event = self.setup_proposal(save=False, transport_block=True)
        before = self.get()
        revision = event['expected_revision']
        checkpoint = next(x for x in reversed(before['events']) if x['action'] == 'checkpoint_assignment')
        # Simulate an inconsistent restoration. The current snapshot and all
        # archive files still agree, but a committed journal record does not.
        for rev, path, value in (
                (checkpoint['revision'], '$.files[0].sha256', '0' * 64),
                (revision, '$.blocker.evidence[0].sha256', '0' * 64),
                (revision, '$.blocker.category', 'analytical_validation'),
                (revision, '$.expected_revision', revision - 2),
                (revision, '$.at', self.clock + 1)):
            with self.subTest(path=path):
                with self.store.connect() as c:
                    old, digest = c.execute('SELECT data, digest FROM work_review_events WHERE revision=?',
                                            (rev,)).fetchone()
                    c.execute('UPDATE work_review_events SET data=json_set(data,?,?) WHERE revision=?',
                              (path, value, rev))
                    # A different valid journal can also disagree with the restored snapshot.
                    if path != '$.expected_revision':
                        changed, = c.execute('SELECT data FROM work_review_events WHERE revision=?', (rev,)).fetchone()
                        body = {k: v for k, v in json.loads(changed).items() if k not in ('at', 'revision')}
                        c.execute('UPDATE work_review_events SET digest=? WHERE revision=?', (fingerprint(body), rev))
                try:
                    with self.assertRaises(RunConflict):
                        self.store.update('run', event)
                finally:
                    with self.store.connect() as c:
                        c.execute('UPDATE work_review_events SET data=?, digest=? WHERE revision=?', (old, digest, rev))
                self.assertEqual(self.get(), before)
        with self.store.connect() as c:
            c.execute('DELETE FROM work_review_events WHERE revision=?', (revision - 1,))
        with self.assertRaises(RunConflict):
            self.store.update('run', event)
        self.assertEqual(self.get()['revision'], revision)

    def test_reconcile_validation_cannot_enter_approval(self):
        event = self.setup_proposal(save=True, transport_block=True)
        with self.assertRaisesRegex(RunConflict, 'read-only'):
            self.store.update('run', event)
        self.assertNotIn('proposal', self.get()['stages'][self.stage])

    def test_reconcile_validation_requires_exact_transport(self):
        from review_proposal import read_saved_preview
        from review_validation_reconciliation import compare_transport
        from web_server import _agent_submission_hash
        payload = dict(dry_run=True, samples=[1.0, False, '2.0', 0.125, dict(value=-3.0)])
        wire = dict(payload, samples=[1, False, '2.0', 0.125, dict(value=-3)])
        def result(request):
            return dict(submission_hash=_agent_submission_hash(request))
        audit = dict(transport_submission_hash=result(wire)['submission_hash'])
        self.assertEqual(compare_transport(payload, result(payload), result(wire), audit), result(payload))
        self.assertEqual(audit['converted_numbers'], 2)
        for changed in (payload, dict(wire, extra=True), dict(wire, samples=[1, 0, '2.0', 0.125, dict(value=-3)]),
                        dict(wire, samples=[1, False, '2.0', 0.12500000000000003, dict(value=-3)])):
            with self.assertRaises(RunConflict):
                compare_transport(payload, result(payload), result(changed),
                                  dict(transport_submission_hash=result(changed)['submission_hash']))
        with self.assertRaises(RunConflict):
            compare_transport(payload, result(wire), result(wire), audit)
        with self.assertRaises(RunConflict):
            compare_transport(payload, result(payload), result(wire), dict(transport_submission_hash='0'*64))
        with self.assertRaisesRegex(RunConflict, 'Unsafe'):
            compare_transport(dict(payload, unsafe=2**53), result(payload), result(wire), audit)
        with self.assertRaises(ValueError):
            read_saved_preview(b'{"sample": 1.0000000000000000001}')

    def approve_and_start(self, pid):
        self.store.operator_decision('run', self.event('decide_proposal', operator='fixture',
            proposal_id=pid, outcome='approve', reason='Reviewed'))
        self.stage = 'save'
        return self.apply('start', agent_id='coordinator', input_hash='2'*64)

    def test_variable_reviewer_cannot_hide_changed_records_behind_output(self):
        put = self.put
        def change(name, raw):
            if name == 'variable_evidence-output.json':
                reviewer = self.payload['review_provenance']['reviewers'][0]
                reviewer['output'] = json.loads(raw)
                reviewer['records'][0].update(proposed_confidence=9.9,
                    reasoning='Materially different judgement after the first pass')
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'Reviewer output differs'):
            self.setup_proposal()

    def test_verifier_report_cannot_claim_another_invocation(self):
        from review_recovery import binding
        put = self.put
        def change(name, raw):
            if name == 'evidence_verifier-output.json':
                identity = binding(self.get(), 'evidence_verifier')
                stale = dict(identity, run_id='other', agent_id='retired', lease_id='old')
                raw = json.dumps(dict(json.loads(raw), binding=stale)).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'current invocation'):
            self.setup_proposal()

    def test_verifier_bindings_in_envelope_and_report_must_agree(self):
        from review_proposal import verify_verdict
        from review_recovery import binding
        run = self.get()
        state = run['stages']['evidence_verifier']
        state.update(agent_id='fresh', input_hash='3'*64, lease_id='lease', attempt=2)
        identity = binding(run, 'evidence_verifier')
        output = dict(checks=[], findings=[], binding=identity)
        author = dict(role='claim_verifier', binding=identity, output=output)
        verify_verdict(run, state, author, author)
        stale = dict(identity, attempt=1)
        for envelope in (dict(author, binding=stale), dict(author, output=dict(output, binding=stale))):
            with self.assertRaisesRegex(RunConflict, 'current invocation'):
                verify_verdict(run, state, envelope, envelope)
        with self.assertRaisesRegex(RunConflict, 'current invocation'):
            verify_verdict(run, state, output, dict(author, binding=stale))

    def test_second_current_economic_challenge_blocks_approved_publication(self):
        pid = self.setup_proposal()
        self.approve_and_start(pid)
        self.stage = 'scenario_validation'
        first = self.get()['activities']['economic-check']
        aid = 'independent-followup'
        body = dict(id=aid, kind='agent', agent_id='new-economist', label='Unresolved challenge',
                    stage=self.stage, phase='economic_challenge', input_hash=first['input_hash'],
                    status='running')
        self.apply('activity', activity=body)
        self.apply('output_contract', activity_id=aid, lease_id=aid,
                   dependencies=first['output_contract']['dependencies'],
                   outputs=[dict(path='adverse.json', kind='output'),
                            dict(path='followup-handoff.json', kind='handoff')])
        adverse = dict(self.payload['economic_review']['challenge'], reviewer_id='new-economist',
                       unresolved_material_count=1)
        files = [self.put('adverse.json', json.dumps(adverse).encode()),
                 self.put('followup-handoff.json', b'{}')]
        self.apply('checkpoint_assignment', activity_id=aid, lease_id=aid, files=files)
        self.apply('activity', activity=dict(body, status='completed', artifacts=files))
        with self.assertRaisesRegex(self.web.AnalysisConflictError, 'economic challenge'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 1)

        retired = self.apply('invalidate', worker_stopped=True, reason='Reassess both challenges')
        for key in ('economic-check', aid):
            self.assertTrue(retired['activities'][key]['historical'])
        fresh = self.validate_proposal(prefix='fresh-')
        self.assertNotEqual(pid, fresh)
        self.assertNotIn('save', self.get()['supervision']['ready'])
        with self.assertRaises(RunConflict):
            self.approve_and_start(pid)
        self.approve_and_start(fresh)
        result = self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.assertEqual(result['version_id'], 2)

    def test_recheck_correction_stop_at_approval_and_publication(self):
        pid = self.setup_proposal(correction=True)
        path = self.archive.path('TEST', 'run', 'host-stop.json')
        original = path.read_bytes()
        path.write_bytes(b'{}')
        with self.assertRaisesRegex(RunConflict, 'host-stop.json'):
            self.approve_and_start(pid)
        path.write_bytes(original)
        self.approve_and_start(pid)
        path.write_bytes(b'{}')
        final = dict(self.payload, dry_run=False)
        with self.assertRaisesRegex(self.web.AnalysisConflictError, 'host-stop.json'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', final)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 1)
        path.write_bytes(original)
        self.assertEqual(self.web.submit_agent_scenarios(self.conn, 'TEST', final)['version_id'], 2)

    def test_loss_of_activity_evidence_after_approval_prevents_commit(self):
        pin = self.put('support.txt', b'Original review notes')
        self.apply('activity', activity=dict(id='support', kind='system', status='completed',
                                            label='Evidence check', artifacts=[pin]))
        self.approve_and_start(self.setup_proposal())
        self.archive.path('TEST', 'run', pin['path']).write_bytes(b'')
        with self.assertRaisesRegex(self.web.AnalysisConflictError, 'support.txt'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 1)

    def test_invalid_activity_stage_is_rejected_before_commit(self):
        for stage in ([], {}, False, 0, ''):
            with self.subTest(stage=stage), self.assertRaises(ValueError):
                self.apply('activity', activity=dict(id='bad', kind='agent', agent_id='external',
                           input_hash='a'*64, label='Peer', status='completed', stage=stage))
            self.assertEqual(self.get()['revision'], 0)

    def test_preserved_invalid_activity_stage_cannot_break_readback_or_peer_checks(self):
        self.apply('activity', activity=dict(id='system', kind='system', status='completed', label='Log'))
        self.apply('activity', activity=dict(id='peer', kind='agent', agent_id='external',
                   input_hash='a'*64, label='Peer', status='completed'))
        with self.store.connect() as c:
            c.execute("""UPDATE work_review_runs SET data=json_set(data,
                '$.activities.system.stage',json('[]'), '$.activities.peer.stage',json('{}'))""")
        self.restart()
        self.assertEqual(self.get()['revision'], 2)
        self.active()
        self.stage = 'omission_auditor'
        run = self.apply('invalidate', reason='Refresh the pending inventory')
        self.assertEqual(run['activities']['peer']['stage'], {})

    def test_supervised_activity_cannot_record_missing_original(self):
        activity = dict(id='notes', kind='system', label='Log', status='completed',
                        artifacts=[dict(self.inp, path='missing.json')])
        with self.assertRaisesRegex(RunConflict, 'artifact'):
            self.apply('activity', activity=activity)
        self.assertEqual(self.get()['revision'], 0)
        self.apply('activity', activity=dict(activity, artifacts=[self.inp]))

    def test_supervised_completion_cannot_append_unverified_files_to_bundle(self):
        state = self.active()
        files = [self.put('answer.json', b'{"output":1}'), self.put('handoff.json', b'{}')]
        self.apply('checkpoint_assignment', lease_id=state['lease_id'], files=files)
        for pin in [dict(self.inp, path='missing.json'), dict(self.inp, sha256='0'*64)]:
            with self.subTest(pin=pin), self.assertRaisesRegex(RunConflict, 'artifact'):
                self.apply('complete', lease_id=state['lease_id'], artifacts=files+[pin])
        self.apply('complete', lease_id=state['lease_id'], artifacts=files+[self.inp])

    def test_large_accepted_archive_retains_all_trace_receipts_on_replay(self):
        receipt = self.save_for_archive()
        self.finish_readback(receipt)
        refs = self.archive_components('run')
        # Populate a large restored manifest without hundreds of separate fsyncs.
        path = self.archive.path('TEST', 'run', 'manifest.json')
        manifest = json.loads(path.read_bytes())
        for i in range(501 - len(manifest['files'])):
            name = 'support-' + str(i) + '.txt'
            self.archive.path('TEST', 'run', name).write_bytes(b'notes')
            manifest['files'][name] = dict(path=name, role='other', bytes=5,
                                            sha256=hashlib.sha256(b'notes').hexdigest())
        path.write_bytes(json.dumps(manifest).encode())
        accepted = self.accept_components('run', receipt, refs)
        from unittest.mock import patch
        update = ReviewRunStore.update

        def lose_first_response(store, run_id, event):
            update(store, run_id, event)
            raise TimeoutError('Lost response')

        with patch.object(ReviewRunStore, 'update', lose_first_response), self.assertRaises(TimeoutError):
            self.web.record_archive_acceptance(accepted)
        self.assertNotIn('archive-acceptance', self.get()['activities'])
        self.web.record_archive_acceptance(accepted)
        run = self.get()
        self.assertIn('archive-acceptance', run['activities'])
        recorded = [pin['path'] for name, node in run['activities'].items()
                    if name.startswith('archive-acceptance') for pin in node['artifacts']]
        self.assertCountEqual(recorded, list(accepted['files']))
        self.web.record_archive_acceptance(accepted)
        self.assertEqual(self.get()['revision'], run['revision'])

    def test_gate_originals_rechecked_on_approval_and_publication(self):
        pid = self.setup_proposal()
        def damage(name, operation, error):
            path = self.archive.path('TEST', 'run', name)
            raw = path.read_bytes()
            try:
                path.write_bytes(b'damaged')
                with self.assertRaisesRegex(error, name.split('.')[0]):
                    operation()
            finally:
                path.write_bytes(raw)
        from unittest.mock import patch
        manifest = self.archive.get('TEST', 'run')
        with patch.object(self.archive, 'get', return_value=dict(manifest, base_version_id=42)):
            with self.assertRaisesRegex(ValueError, 'archive'):
                self.approve_and_start(pid)
        damage('lead.json', lambda: self.approve_and_start(pid), RunConflict)
        self.approve_and_start(pid)
        def publish():
            return self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        with patch.object(self.archive, 'get', return_value=dict(manifest, methodology_hashes={})):
            with self.assertRaisesRegex(self.web.AnalysisConflictError, 'archive'):
                publish()
        for name in ('lead.json', 'variables_preflight.json', 'evidence_preflight.json'):
            with self.subTest(name=name):
                damage(name, publish, self.web.AnalysisConflictError)
        self.assertEqual(publish()['version_id'], 2)

    def test_correction_observer_ignores_handoff_requests(self):
        from review_correction import observe_bundle
        run = self.get()
        run['evidence_correction'] = dict(cycles=[])
        stage = 'evidence_verifier'
        handoff = self.put('handoff.json', b'{"correction_requests":["prior finding"]}')
        report = self.put('result.json', b'{"checks":[],"findings":[]}')
        run['stages'][stage].update(
            output_bundle=dict(files=[handoff, report]),
            output_contract=dict(outputs=[dict(path=report['path'], kind='output'),
                                          dict(path=handoff['path'], kind='handoff')]))
        observe_bundle(self.store, run, stage, self.clock, run['stages'], {})
        self.assertEqual(run['evidence_correction']['cycles'], [])

    def test_integral_preview_numbers_preserve_archive_and_approved_result(self):
        from review_proposal import fingerprint
        put = self.put
        server_result = {}

        def compact_number(token):
            number = float(token)
            return int(number) if number.is_integer() else number

        def round_trip(name, raw):
            if name == 'preview.json':
                server_result.update(json.loads(raw))
                server_result.pop('ok')
                raw = json.dumps(json.loads(raw, parse_float=compact_number)).encode()
            return put(name, raw)

        self.put = round_trip
        receipt = self.save_for_archive()
        self.finish_readback(receipt)
        run = self.get()
        self.assertEqual(run['status'], 'completed')
        proposal = run['stages']['scenario_validation']['proposal']
        raw, _ = self.archive.read('TEST', 'run', 'preview.json')
        self.assertIs(type(json.loads(raw)['scenarios'][0]['price_mid']), int)
        self.assertIs(type(server_result['scenarios'][0]['price_mid']), float)
        self.assertEqual(proposal['preview']['sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(proposal['result_hash'], fingerprint(server_result))
        self.assertEqual(receipt['submission_hash'], proposal['submission_hash'])

    def install_rounded_preview_fixture(self):
        put = self.put

        def altered(name, raw):
            if name == 'preview.json':
                changed = raw.replace(b'"probability": 0.25', b'"probability": 0.250000000000000001', 1)
                self.assertNotEqual(changed, raw)
                self.assertEqual(json.loads(raw), json.loads(changed))
                raw = changed
            return put(name, raw)

        self.put = altered

    def test_preview_rejects_decimal_change_hidden_by_float_parsing(self):
        self.install_rounded_preview_fixture()
        with self.assertRaisesRegex(RunConflict, 'Archived preview'):
            self.setup_proposal(save=False)

    def test_approval_from_older_float_comparison_cannot_publish_a_changed_number(self):
        from unittest.mock import patch
        import review_proposal
        self.install_rounded_preview_fixture()
        # Older code compared the fingerprints after decoding every number as a float.
        def legacy_match(actual, archived):
            preview = json.loads(json.dumps(archived, default=float))
            return review_proposal.fingerprint(actual) == review_proposal.fingerprint(preview)

        with patch.object(review_proposal, '_matches_preview', legacy_match):
            self.approve_and_start(self.setup_proposal())
        before = self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0]
        with self.assertRaisesRegex(self.web.AnalysisConflictError, 'Archived preview'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], before)

    def test_preview_comparison_preserves_types_structure_and_exact_values(self):
        from decimal import Decimal
        from review_proposal import _matches_preview

        actual = dict(base_version_id=1, dry_run=True, assumptions='Stable', prices=[0.0, 1.0])
        archived = dict(actual, prices=[0, Decimal('1e0')])
        self.assertTrue(_matches_preview(actual, archived))
        for change in (dict(base_version_id=Decimal('1.0')), dict(dry_run=1), dict(extra=None),
                       dict(assumptions='Changed'), dict(prices=[0, True]), dict(prices=[False, 1]),
                       dict(prices=[0, '1']), dict(prices=[1, 0]), dict(prices=[0]),
                       dict(prices=[Decimal('1e-500'), 1]), dict(prices=[0, Decimal('1e500')])):
            with self.subTest(change=change):
                self.assertFalse(_matches_preview(actual, dict(archived, **change)))
        del archived['assumptions']
        self.assertFalse(_matches_preview(actual, archived))
        self.assertFalse(_matches_preview(float('inf'), Decimal('Infinity')))
        self.assertFalse(_matches_preview(float(2**53), 2**53 + 1))
        self.assertTrue(_matches_preview(-0.0, 0))  # JSON serializers may emit an integer zero.
        self.assertTrue(_matches_preview(-0.0, Decimal('-0.0')))
        self.assertFalse(_matches_preview(0.0, Decimal('-0.0')))
        self.assertFalse(_matches_preview(-0.0, Decimal('0.0')))

    def test_approved_preview_must_match_persisted_result(self):
        run = self.approve_and_start(self.setup_proposal())
        result = self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        version = result['version_id']
        receipt = dict(saved_version_id=version, submission_hash=result['submission_hash'],
                       artifacts=[self.put('commit.json', json.dumps(result).encode())])
        raw = self.conn.execute('SELECT agent_submission_preview_json FROM analysis_versions WHERE id=?',
                                (version,)).fetchone()[0]
        def store_preview(value):
            self.conn.execute('UPDATE analysis_versions SET agent_submission_preview_json=? WHERE id=?',
                              (value, version))
            self.conn.commit()
        for stage in ('save', 'readback'):
            self.stage = stage
            if stage == 'readback':
                run = self.apply('start', agent_id='reader', input_hash='3'*64)
            event = self.event('complete', lease_id=run['stages'][stage]['lease_id'], **receipt)
            precise = raw.replace('"probability": 0.25', '"probability": 0.250000000000000001', 1)
            self.assertNotEqual(precise, raw)
            self.assertEqual(json.loads(precise), json.loads(raw))
            store_preview(precise)
            with self.assertRaisesRegex(RunConflict, 'approved preview'):
                self.store.update('run', event)
            self.assertEqual(self.get()['revision'], run['revision'])
            with self.assertRaisesRegex(self.web.AnalysisConflictError, 'approved preview'):
                self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
            altered = json.loads(raw)
            altered['scenarios'][0]['price_mid'] += 10
            store_preview(json.dumps(altered))
            with self.assertRaisesRegex(RunConflict, 'approved preview'):
                self.store.update('run', event)
            self.assertEqual(self.get()['revision'], run['revision'])
            with self.assertRaisesRegex(self.web.AnalysisConflictError, 'approved preview'):
                self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
            store_preview(raw)
            self.conn.execute("UPDATE analysis_version_scenarios SET probability=probability+1 "
                              "WHERE analysis_version_id=? AND scenario_name='Bear'", (version,))
            self.conn.commit()
            with self.assertRaisesRegex(RunConflict, 'saved scenarios'):
                self.store.update('run', event)
            self.assertEqual(self.get()['revision'], run['revision'])
            bear = next(s for s in json.loads(raw)['scenarios'] if s['scenario_name'] == 'Bear')
            self.conn.execute("UPDATE analysis_version_scenarios SET probability=? "
                              "WHERE analysis_version_id=? AND scenario_name='Bear'", (bear['probability'], version))
            self.web.recalculate_version_dynamic_price_metrics(self.conn, version, 17.50)
            self.conn.commit()
            run = self.store.update('run', event)
        self.assertEqual(run['status'], 'completed')
        replay = self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.assertTrue(replay['already_saved'])
        self.assertEqual(replay['version_id'], version)

    def test_ambiguous_raw_scenario_response_blocks_proposal(self):
        put = self.put
        def ambiguous(name, raw):
            if name == 'scenario_a-output.json':
                agent = self.payload['review_provenance']['scenario_agents'][0]
                agent['raw_response'] = '{"symbol":"OTHER",' + agent['raw_response'][1:]
            return put(name, raw)
        self.put = ambiguous
        with self.assertRaisesRegex(RunConflict, 'raw scenario'):
            self.setup_proposal()

    def test_boolean_model_value_cannot_match_numeric_original(self):
        put = self.put
        def mismatch(name, raw):
            if name == 'scenario_a-companion.json':
                data = json.loads(raw)
                self.assertEqual(data['opening']['preferred'], 0)
                data['opening']['preferred'] = False
                raw = json.dumps(data).encode()
            return put(name, raw)
        self.put = mismatch
        with self.assertRaisesRegex(RunConflict, 'economic model originals'):
            self.setup_proposal()

    def test_lead_lineage_compatibility_and_conflicting_records(self):
        from review_proposal import verify_lead
        run = self.get()
        lead = dict(final_set_hash='1'*64, unresolved_issue_count=0, decisions=[dict(reasoning='Confirmed')])
        payload = dict(review_provenance=dict(lead=lead), key_variables=[dict(id=1)])
        lineage = dict(final_set_hash=lead['final_set_hash'], key_variables=payload['key_variables'],
                       removed_variables=[])
        artifacts = [self.put('lineage.json', json.dumps(lineage).encode())]
        run['stages']['lead']['artifacts'] = artifacts
        with self.assertRaises(RunConflict):
            verify_lead(run, self.archive, payload)
        run['economic_contract'] = dict(event_id='adoption')
        verify_lead(run, self.archive, payload)
        artifacts.append(self.put('proof.json', json.dumps(payload).encode()))
        verify_lead(run, self.archive, payload)
        adverse = dict(lead, unresolved_issue_count=1)
        artifacts.append(self.put('original.json', json.dumps(adverse).encode()))
        with self.assertRaises(RunConflict):
            verify_lead(run, self.archive, payload)

    def test_lead_cannot_replace_archived_unresolved_decisions(self):
        put = self.put
        def unresolved(name, raw):
            if name == 'lead.json':
                data = json.loads(raw)
                data['unresolved_issue_count'] = 1
                data['decisions'][0]['reasoning'] = 'Outstanding material objection'
                raw = json.dumps(data).encode()
            return put(name, raw)
        self.put = unresolved
        with self.assertRaisesRegex(RunConflict, 'lead adjudication'):
            self.setup_proposal()

    def test_supervised_correction_through_publication_and_readback(self):
        r = self.approve_and_start(self.setup_proposal(correction=True))
        result = self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        receipt = dict(saved_version_id=result['version_id'], submission_hash=result['submission_hash'],
                       artifacts=[self.put('commit.json', json.dumps(result).encode())])
        self.apply('complete', lease_id=r['stages']['save']['lease_id'], **receipt)
        self.stage = 'readback'
        r = self.apply('start', agent_id='reader', input_hash='3'*64)
        r = self.apply('complete', lease_id=r['stages']['readback']['lease_id'], **receipt)
        self.assertEqual(r['status'], 'completed')
        self.assertEqual(r['stages']['evidence_verifier']['execution_attempts'], 2)
        self.assertEqual(len(r['evidence_correction']['cycles']), 1)
        self.assertNotIn('findings', json.loads(self.archive.read('TEST','run','corrected-output.JSON')[0]))
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 2)

        refs = self.archive_components('run')
        path = self.archive.path('TEST', 'run', 'host-stop.json')
        raw = path.read_bytes()
        path.write_bytes(b'{}')
        with self.assertRaisesRegex(RunConflict, 'host-stop.json'):
            self.accept_components('run', receipt, refs)
        self.assertEqual(self.archive.get('TEST', 'run')['status'], 'in_progress')
        from review_proposal import verify_archive_originals
        with self.assertRaisesRegex(RunConflict, 'host-stop.json'):
            verify_archive_originals(dict(r, events=[]), self.archive, store=self.store)
        path.write_bytes(raw)
        self.assertEqual(self.accept_components('run', receipt, refs)['status'], 'accepted')

    def test_approval_scope_and_exact_publication(self):
        pid = self.setup_proposal()
        event = self.event('decide_proposal', operator='test', proposal_id=pid,
                           outcome='approve', reason='reviewed')
        with self.assertRaises(RunConflict):
            self.store.update('run', event)
        with self.assertRaises(RunConflict):
            self.store.operator_decision('run', dict(event, proposal_id='x'))
        self.stage = 'save'
        with self.assertRaises(RunConflict):
            self.apply('start', agent_id='coordinator', input_hash='2'*64)
        self.store.operator_decision('run',event)
        self.apply('start', agent_id='coordinator', input_hash='2'*64)
        submit = self.web.submit_agent_scenarios
        final = dict(self.payload, dry_run=False)
        with self.assertRaises(self.web.AnalysisConflictError):
            submit(self.conn, 'TEST', dict(final, business_summary='Changed after approval'))
        result = submit(self.conn, 'TEST', final)
        self.assertFalse(result['dry_run'])
        self.assertTrue(submit(self.conn, 'TEST', final)['already_saved'])
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],2)
        r = self.get()
        args = dict(lease_id=r['stages']['save']['lease_id'], artifacts=[self.inp],
                    submission_hash=r['stages']['scenario_validation']['proposal']['submission_hash'])
        with self.assertRaises(ValueError):
            self.apply('complete', saved_version_id=999, **args)
        saved = self.apply('complete', saved_version_id=2, **args)
        self.assertEqual(saved['presentation_status'], 'awaiting_readback')
        self.assertEqual(saved['supervision']['ready'], ['readback'])
        from review_recovery import linked_execution
        with self.store.connect() as conn:
            linked = linked_execution(conn, 'TEST', 'run')
        self.assertEqual(linked['presentation_status'], 'awaiting_readback')
        self.stage = 'readback'
        r = self.apply('start', agent_id='coordinator', input_hash='3'*64)
        event = self.event('complete', saved_version_id=2, artifacts=[self.inp],
                           lease_id=r['stages']['readback']['lease_id'])
        client = self.http_client()
        for bad in (event, dict(event, submission_hash='0'*64),
                    dict(event, saved_version_id=999, submission_hash=args['submission_hash'])):
            with self.assertRaises(ValueError):
                client.update('run', bad)
            self.assertEqual(self.get()['revision'], r['revision'])
        r = client.update('run', dict(event, submission_hash=args['submission_hash']))
        self.assertEqual(r['stages']['readback']['submission_hash'], args['submission_hash'])
        self.assertEqual(r['status'], 'completed')

    def conflicting_transfer(self):
        def mislabeled(action, activity):
            activity['stage'] = 'scenario_c'
            return self.apply(action, activity=activity)
        self.record_peer_handoff(mislabeled)

    def test_conflicting_label_before_activation_preserves_attempt(self):
        apply = self.apply
        def inject(action, **args):
            if action == 'activate' and self.stage == 'scenario_b':
                self.conflicting_transfer()
            return apply(action, **args)
        self.apply = inject
        with self.assertRaisesRegex(RunConflict, 'uncertain|peer'):
            self.setup_proposal()
        self.assertNotIn('activation', self.get()['stages']['scenario_b']['reservation'])

    def test_conflicting_label_before_completion_preserves_original(self):
        apply = self.apply
        def inject(action, **args):
            if action == 'complete' and self.stage == 'scenario_b':
                self.conflicting_transfer()
            return apply(action, **args)
        self.apply = inject
        with self.assertRaisesRegex(RunConflict, 'peer'):
            self.setup_proposal()
        b = self.get()['stages']['scenario_b']
        self.assertEqual(b['status'], 'running')
        self.assertTrue(b['output_bundle'])

    def test_conflicting_label_prevents_consumption_after_completion(self):
        validate = self.validate_proposal
        def inject(*args, **kw):
            self.conflicting_transfer()
            return validate(*args, **kw)
        self.validate_proposal = inject
        with self.assertRaisesRegex(RunConflict, 'peer'):
            self.setup_proposal()
        self.assertNotIn('proposal', self.get()['stages']['scenario_validation'])

    def test_conflicting_label_after_approval_blocks_publication(self):
        self.approve_and_start(self.setup_proposal())
        self.conflicting_transfer()
        with self.assertRaisesRegex(self.web.AnalysisConflictError, 'peer'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM analysis_versions').fetchone()[0], 1)

    def test_shared_input_handoff_does_not_block_exact_replay(self):
        self.approve_and_start(self.setup_proposal())
        b = self.get()['stages']['scenario_b']
        shared = b['package']['input']
        self.apply('activity', activity=dict(id='common', kind='system', label='Frozen common input',
                   status='completed', artifacts=[shared]))
        self.apply('activity', activity=dict(id='delivery', kind='agent', label='Read shared evidence',
                   agent_id=b['agent_id'], input_hash=b['input_hash'], status='completed',
                   inputs=[dict(node_id='common', artifacts=[shared])]))
        for _ in range(2):
            result = self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
            self.assertEqual(result['version_id'], 2)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM analysis_versions').fetchone()[0], 2)

    def linked_finding(self, stage, *, indirect=False):
        from review_workflow import stage_node_id
        node = stage_node_id(stage, self.get()['stages'][stage])
        link = dict(depends_on=[node])
        if indirect:
            proof = self.put('finding-note.txt', b'Growth requires reconciliation')
            self.apply('activity', activity=dict(id='bridge', kind='system', label='Review',
                       status='completed', artifacts=[proof], **link))
            link = dict(inputs=[dict(node_id='bridge', artifacts=[proof])])
        self.apply('activity', activity=dict(id='objection', kind='system', label='Review objection',
                   status='blocked', message='Growth unsupported', **link),
                   failure_kind='analytical_validation')

    def test_linked_objection_survives_save_invalidation_under_same_approval(self):
        self.approve_and_start(self.setup_proposal())
        self.linked_finding('save')
        before = self.get()
        with self.assertRaisesRegex(RunConflict, 'analytical'):
            self.apply('invalidate', worker_stopped=True, reason='Restart')
        self.assertEqual(self.get()['revision'], before['revision'])
        self.assertFalse(self.get()['activities']['objection'].get('historical'))
        with self.assertRaisesRegex(self.web.AnalysisConflictError, 'analytical'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.stage = 'scenario_validation'
        reset = self.apply('invalidate', worker_stopped=True, reason='New independent verification')
        self.assertNotIn('proposal', reset['stages'][self.stage])
        self.assertTrue(reset['activities']['objection']['historical'])
        self.assertEqual(reset['activities']['objection']['failure'], before['activities']['objection']['failure'])

    def test_transitive_handoff_objection_prevents_save_retry(self):
        self.approve_and_start(self.setup_proposal())
        self.linked_finding('save', indirect=True)
        self.apply('fail', lease_id=self.get()['stages']['save']['lease_id'],
                   failure_kind='infrastructure_interruption', message='Network')
        with self.assertRaisesRegex(RunConflict, 'analytical'):
            self.apply('retry', worker_stopped=True, reason='Operational restart')
        self.assertFalse(self.get()['activities']['bridge'].get('historical'))

    def test_readback_closure_requires_linked_disposition_for_current_lease(self):
        import review_continuation as continuation
        receipt = self.save_for_archive()
        self.stage = 'readback'
        r = self.apply('start', agent_id='reader', input_hash='3'*64)
        lease = r['stages'][self.stage]['lease_id']
        self.linked_finding('readback')
        with self.assertRaisesRegex(RunConflict, 'analytical'):
            self.apply('complete', lease_id=lease, **receipt)
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Adopt')
        self.apply('classify_blocker', lease_id=lease, blocker=dict(id='review',
                   category='analytical_validation', owner='lead', reason='Growth unsupported',
                   remediation='Check', completion_criteria='Verified', evidence=receipt['artifacts']))
        with self.assertRaisesRegex(RunConflict, 'analytical'):
            self.apply('retry', worker_stopped=True, reason='Premature')
        proof = self.put('disposition.txt', b'Original verified')
        self.apply('resolve_blocker', blocker_id='review', reason='Verified', evidence=[proof])
        self.apply('retry', worker_stopped=True, reason='Resolved')
        self.finish_readback(receipt)
        self.assertEqual(self.get()['status'], 'completed')
        self.assertEqual(self.get()['blockers']['review']['resolution']['evidence'], [proof])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM analysis_versions').fetchone()[0], 2)

    def host_record(self, *, milestone='host_started', source='host_receipt'):
        from review_recovery import binding
        return dict(binding=binding(self.get(), self.stage), host_event_id='fixture-' + milestone,
                    receipt_source='host_controller' if source == 'host_receipt' else 'tool',
                    milestone=milestone, occurred_at=self.clock)

    def host_measurement(self, node, pins, milestone='host_started', source='host_receipt'):
        event = self.event('measurement', node_id=node, milestone=milestone, source=source,
                           occurred_at=self.clock, artifacts=pins)
        event.pop('stage')
        return self.store.update('run', event)

    def test_inventory_and_unbound_receipts_leave_start_unknown(self):
        from review_workflow import stage_node_id
        node = stage_node_id(self.stage, self.active())
        before = self.get()
        record = self.host_record()
        invalid = [self.inp, self.put('inventory-copy.txt', json.dumps(self.research, indent=2).encode()),
                   self.put('bare-time.json', b'{"start":1000}')]
        for key, value in [('lease_id', 'another'), ('agent_id', 'other'), ('input_hash', 'f'*64),
                           ('run_id', 'other'), ('base_version_id', True)]:
            other = dict(record, binding=dict(record['binding'], **{key: value}))
            invalid.append(self.put(key+'.json', json.dumps(other).encode()))
        for key, value in [('occurred_at', 1001), ('host_event_id', ''), ('milestone', 'host_finished'),
                           ('receipt_source', 'tool')]:
            invalid.append(self.put(key+'.json', json.dumps(dict(record, **{key: value})).encode()))
        for pin in invalid:
            with self.subTest(pin=pin['path']), self.assertRaisesRegex(RunConflict, 'measurement'):
                self.host_measurement(node, [pin])
        r = self.get()
        self.assertEqual(r['revision'], before['revision'])
        self.assertNotIn('host_started', r.get('execution_measurements', {}).get(node, {}))
        self.assertIsNone(r['supervision']['current_author_measurements'][node]['host_seconds'])
        self.assertEqual(r['supervision']['assignments'][0]['next'], 'reconcile_delivery')

    def test_start_needs_host_evidence_and_cannot_reuse_event_for_finish(self):
        from review_workflow import stage_node_id
        node = stage_node_id(self.stage, self.active())
        event = self.event('measurement', node_id=node, milestone='host_started',
                           source='coordinator_observation')
        event.pop('stage')
        with self.assertRaisesRegex(RunConflict, 'measurement'):
            self.store.update('run', event)
        self.store.update('run', dict(event, milestone='dispatch_requested'))
        self.clock += 3
        start = self.host_record()
        pin = self.put('start.json', json.dumps(start).encode())
        run = self.host_measurement(node, [pin])
        self.assertEqual(run['supervision']['current_author_measurements'][node]['dispatch_wait_seconds'], 3)
        self.restart()
        self.clock += 5
        finish = self.host_record(milestone='host_finished')
        copy = self.put('duplicate.json', json.dumps(dict(finish, host_event_id=start['host_event_id'])).encode())
        with self.assertRaisesRegex(RunConflict, 'measurement'):
            self.host_measurement(node, [copy], 'host_finished')
        self.assertIsNone(self.get()['supervision']['current_author_measurements'][node]['host_seconds'])
        end = self.put('finish.json', json.dumps(finish).encode())
        run = self.host_measurement(node, [end], 'host_finished')
        self.assertEqual(run['supervision']['current_author_measurements'][node]['host_seconds'], 5)

    def test_bound_host_receipts_allow_finish_first_and_zero_duration(self):
        from review_workflow import stage_node_id
        node = stage_node_id(self.stage, self.active())
        finish = self.host_record(milestone='host_finished', source='tool_receipt')
        pin = self.put('finish.json', json.dumps(finish).encode())
        run = self.host_measurement(node, [pin], 'host_finished', 'tool_receipt')
        self.assertIsNone(run['supervision']['current_author_measurements'][node]['host_seconds'])
        start = self.put('host.json', json.dumps(self.host_record()).encode())
        run = self.host_measurement(node, [start])
        self.assertEqual(run['supervision']['current_author_measurements'][node]['host_seconds'], 0)
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'await_originals')

    def test_unassigned_peer_handoff_blocks_auditor_before_reservation(self):
        from review_workflow import stage_node_id
        author = self.author
        def transferred(stage, agent, data, prefix=''):
            if stage == 'omission_auditor':
                assembler = self.get()['stages']['evidence_assembler']
                self.apply('activity', activity=dict(id='transfer', kind='agent', label='First pass',
                           agent_id=agent['run_id'], input_hash=agent['input_hash'], status='completed',
                           inputs=[dict(node_id=stage_node_id('evidence_assembler', assembler),
                                        artifacts=[assembler['artifacts'][0]])]))
            return author(stage, agent, data, prefix)
        self.author = transferred
        with self.assertRaisesRegex(RunConflict, 'peer'):
            self.setup_proposal(evidence_only=True)
        self.assertEqual(self.get()['stages']['omission_auditor']['attempt'], 0)

    def test_unassigned_matching_execution_blocks_activation_after_restart(self):
        state = self.store.update('run', self.prepare())['stages'][self.stage]
        body = dict(id='unstaged', kind='agent', agent_id=state['agent_id'],
                    input_hash=state['input_hash'], label='Author', status='running')
        self.apply('activity', activity=body)
        self.restart()
        with self.assertRaisesRegex(RunConflict, 'uncertain'):
            self.apply('activate', lease_id=state['lease_id'], activation_id='second')
        run = self.get()
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'reconcile_delivery')
        self.assertEqual(run['supervision']['author_executions'], 0)

    def test_unassigned_other_input_is_not_an_activation(self):
        state = self.store.update('run', self.prepare())['stages'][self.stage]
        self.apply('activity', activity=dict(id='unrelated', kind='agent', agent_id=state['agent_id'],
                   input_hash='f'*64, label='Other input', status='completed'))
        run = self.apply('activate', lease_id=state['lease_id'], activation_id='first')
        self.assertEqual(run['supervision']['author_executions'], 1)

    def test_unassigned_peer_handoff_blocks_approved_publication(self):
        self.approve_and_start(self.setup_proposal())
        def unstaged(action, activity):
            activity.pop('stage')
            return self.apply(action, activity=activity)
        self.record_peer_handoff(unstaged)
        with self.assertRaisesRegex(self.web.AnalysisConflictError, 'peer'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM analysis_versions').fetchone()[0], 1)

    def test_unsealed_declared_verdict_is_not_amendment_evidence(self):
        import review_continuation as continuation
        from review_recovery import binding
        class Uploaded(Exception):
            pass
        apply = self.apply
        def interrupt(action, **kwargs):
            if action == 'checkpoint_assignment' and self.stage == 'evidence_verifier':
                raise Uploaded
            return apply(action, **kwargs)
        self.apply = interrupt
        with self.assertRaises(Uploaded):
            self.setup_proposal(evidence_only=True)
        state = self.get()['stages'][self.stage]
        identity = binding(self.get(), self.stage)
        path = next(o['path'] for o in state['output_contract']['outputs'] if o['kind'] == 'output')
        verdict = self.archive.read('TEST', 'run', path)[0]
        copied = self.put('copied-verdict.txt', json.dumps(json.loads(verdict), indent=4).encode())
        apply('adopt_recovery_policy', policy_version=continuation.VERSION,
              document=self.put('policy.md', continuation.policy_document()), reason='Adopt')
        apply('classify_blocker', lease_id=state['lease_id'], blocker=dict(id='material',
              category='evidence_amendment', owner='lead', reason='Material', remediation='Revise',
              completion_criteria='Verify again', evidence=[copied]))
        self.observe_stop(dict(binding=identity, activation_id=self.stage, host_event_id='stop',
                          host_agent_id=state['agent_id'], receipt_source='host_controller', state='stopped'))
        prior = self.payload['core_evidence_pack']
        proposed = deepcopy(prior)
        proposed['reporting_context']['material_facts'][0] = 'Corrected fact'
        change = dict(path='/reporting_context/material_facts/0', new='Corrected fact',
                      prior=prior['reporting_context']['material_facts'][0], reason='Revise', sources=[copied])
        manifest = dict(version='review_evidence_amendment_v1', run_id='run', base_version_id=1,
                        input_hashes=self.get()['input_hashes'], changes=[change],
                        prior_pack=self.put('prior.json', json.dumps(prior).encode()),
                        proposed_pack=self.put('proposal.json', json.dumps(proposed).encode()))
        before = self.get()
        with self.assertRaisesRegex(ValueError, 'source'):
            apply('evidence_amendment', reason='Material', worker_stopped=True, blocker_id='material',
                  manifest=self.put('material.json', json.dumps(manifest).encode()))
        self.assertEqual(self.get()['revision'], before['revision'])
        self.assertEqual(self.get()['continuation']['amendments'], [])

    def assert_review_copy_rejected(self, role, field=None):
        put = self.put
        def replace(name, raw):
            if name == 'release.txt':
                record = json.loads(self.archive.read('TEST', 'run', role+'-output.json')[0])
                raw = json.dumps(record[field] if field else record, indent=2).encode()
            return put(name, raw)
        self.put = replace
        with self.assertRaisesRegex(ValueError, 'source'):
            self.setup_proposal(correction=True, evidence_only=True)
        run = self.get()
        self.assertEqual(run['supervision']['author_executions'], 3)
        self.assertEqual(run['evidence_correction']['cycles'][0]['status'], 'queued')

    def test_first_pass_answer_is_not_correction_evidence(self):
        self.assert_review_copy_rejected('evidence_assembler')

    def test_first_pass_draft_is_not_correction_evidence(self):
        # Keep the draft distinct from both the prior and corrected candidates.
        correct = self.correct_evidence
        def edited(candidate, verifier, *args):
            text = 'Annual growth was positive.'
            candidate['core_evidence_pack']['reporting_context']['material_facts'][0] = text
            next(c for c in candidate['claims'] if c['path'] == '/reporting_context/material_facts/0')['text'] = text
            return correct(candidate, verifier, *args)
        self.correct_evidence = edited
        self.assert_review_copy_rejected('evidence_assembler', 'draft_pack')

    def test_audit_answer_is_not_correction_evidence(self):
        self.assert_review_copy_rejected('omission_auditor')

    def test_review_documents_cannot_establish_measured_time(self):
        from review_workflow import stage_node_id
        node = stage_node_id(self.stage, self.active())
        event = self.event('measurement', node_id=node, milestone='host_started',
                           source='host_receipt', occurred_at=self.clock)
        event.pop('stage')
        doc = self.contracts['economic-review.md']
        raw = self.archive.read('TEST', 'run', doc['path'])[0]
        copy = self.put('copy.txt', raw.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))
        for source in ('host_receipt', 'tool_receipt'):
            with self.subTest(source=source), self.assertRaisesRegex(RunConflict, 'measurement'):
                self.store.update('run', dict(event, source=source, artifacts=[doc, copy]))
        self.assertEqual(self.get()['revision'], event['expected_revision'])
        pin = self.put('host.json', json.dumps(self.host_record()).encode())
        run = self.store.update('run', dict(event, artifacts=[doc, pin]))
        self.assertEqual(run['execution_measurements'][node]['host_started']['occurred_at'], self.clock)

    def test_save_analytical_failure_requires_new_validation_and_approval(self):
        run = self.approve_and_start(self.setup_proposal())
        failed = self.apply('fail', lease_id=run['stages']['save']['lease_id'],
                            failure_kind='analytical_validation', message='Economic finding reopened')
        for action in ('retry', 'invalidate'):
            with self.subTest(action=action), self.assertRaisesRegex(RunConflict, 'analytical'):
                self.apply(action, worker_stopped=True, reason='Restart')
        self.assertEqual(self.get()['revision'], failed['revision'])
        self.stage = 'scenario_validation'
        reset = self.apply('invalidate', worker_stopped=True, reason='Reassess the finding')
        self.assertNotIn('proposal', reset['stages'][self.stage])
        self.stage = 'save'
        with self.assertRaises(RunConflict):
            self.apply('start', agent_id='lead', input_hash='3'*64)

    def test_save_retry_cannot_hide_an_analytical_activity(self):
        self.approve_and_start(self.setup_proposal())
        self.apply('activity', activity=dict(id='unresolved', label='Check', kind='system',
                   stage='save', status='blocked', message='Growth unsupported'),
                   failure_kind='analytical_validation')
        with self.assertRaisesRegex(RunConflict, 'analytical'):
            self.apply('invalidate', worker_stopped=True, reason='Restart')
        with self.assertRaises(self.web.AnalysisConflictError):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))

    def test_readback_retry_requires_disposition_on_the_same_lease(self):
        import review_continuation as continuation
        receipt = self.save_for_archive()
        self.stage = 'readback'
        run = self.apply('start', agent_id='reader', input_hash='3'*64)
        lease = run['stages'][self.stage]['lease_id']
        self.apply('fail', lease_id=lease, failure_kind='analytical_validation', message='Check economic finding')
        with self.assertRaisesRegex(RunConflict, 'analytical'):
            self.apply('retry', worker_stopped=True, reason='Restart')
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Explicit adoption')
        self.apply('classify_blocker', lease_id=lease, blocker=dict(id='review',
                   category='analytical_validation', owner='lead', reason='Check economic finding',
                   remediation='Check original', completion_criteria='Confirmed', evidence=receipt['artifacts']))
        with self.assertRaisesRegex(RunConflict, 'analytical'):
            self.apply('retry', worker_stopped=True, reason='Not resolved yet')
        self.apply('resolve_blocker', blocker_id='review', reason='Original figures verified',
                   evidence=[self.put('review.txt', b'Original financial statement reviewed')])
        self.apply('retry', worker_stopped=True, reason='Finding resolved')
        self.finish_readback(receipt)
        self.assertEqual(self.get()['status'], 'completed')
        self.assertEqual(self.conn.execute('SELECT count(*) FROM analysis_versions').fetchone()[0], 2)

    def test_analytical_save_failure_never_advises_commit_reconciliation(self):
        run = self.approve_and_start(self.setup_proposal())
        run = self.apply('fail', lease_id=run['stages']['save']['lease_id'],
                         failure_kind='analytical_validation', message='Economic finding reopened')
        self.assertEqual(run['supervision']['assignments'][0]['next'], 'resolve_finding')

    def test_rejection_does_not_allow_approval_replay(self):
        pid = self.setup_proposal()
        event = self.event('decide_proposal', operator='test', proposal_id=pid,
                           outcome='reject', reason='request a new assessment')
        r = self.store.operator_decision('run',event)
        self.assertEqual(r['presentation_status'], 'blocked')
        self.assertNotIn('save', r['supervision']['ready'])
        with self.assertRaises(RunConflict):
            self.store.operator_decision('run',dict(event, event_id='approve',
                                         expected_revision=r['revision'], outcome='approve'))

    def test_read_only_proposal_cannot_publish(self):
        self.setup_proposal(save=False)
        self.assertEqual(self.get()['status'],'completed')
        with self.assertRaises(self.web.AnalysisConflictError):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))



    def test_cancelled_rejection_and_readonly_keep_publication_fence(self):
        pid = self.setup_proposal()
        self.store.operator_decision('run', self.event('decide_proposal', operator='test',
            proposal_id=pid, outcome='reject', reason='Changes required'))
        self.apply('cancel', reason='Close rejected review')
        final = dict(self.payload, dry_run=False)
        final.pop('work_review_run_id')
        with self.assertRaises(self.web.AnalysisConflictError):
            self.web.submit_agent_scenarios(self.conn, 'TEST', final)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],1)

    def test_cannot_rebind_rejected_proposal_to_another_run(self):
        pid = self.setup_proposal()
        self.store.operator_decision('run', self.event('decide_proposal', operator='fixture',
            proposal_id=pid, outcome='reject', reason='Material changes required'))
        self.apply('cancel', reason='Closing rejected proposal')
        for save in (False, True):
            with self.subTest(save=save):
                rid = 'later-' + str(save)
                self.store.create('TEST', 1, self.pins, run_id=rid, save_required=save)
                payload = dict(self.payload, work_review_run_id=rid)
                self.assertTrue(self.web.submit_agent_scenarios(self.conn,'TEST',payload)['dry_run'])
                with self.assertRaises(self.web.AnalysisConflictError):
                    self.web.submit_agent_scenarios(self.conn,'TEST',dict(payload,dry_run=False))
                self.store.update(rid,dict(action='cancel',reason='End test',expected_revision=self.store.get(rid)['revision']))
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],1)

    def test_challenge_must_come_from_declared_original(self):
        with self.assertRaisesRegex(RunConflict,'economic challenge'):
            self.setup_proposal(substitute_challenge=True)

    def test_rejected_checkpoint_fragment_allows_clean_peer(self):
        state = self.active()
        raw = b'{"research":'
        self.apply('checkpoint_assignment', lease_id=state['lease_id'],
                   files=[self.put('answer.json', raw), self.put('handoff.json', b'{}')])
        self.apply('fail', lease_id=state['lease_id'], message='Rejected incomplete JSON',
                   failure_kind='analytical_validation')
        self.apply('retry', worker_stopped=True, reason='Rejected original')
        self.check_clean_peer(raw)
        self.assertEqual(self.get()['supervision']['author_executions'], 1)

    def test_interrupted_peer_fragment_does_not_deadlock_a_clean_retry(self):
        proof = self.stopped_activation()
        raw = b'{"research":'
        self.put('answer.json', raw)
        self.observe_stop(proof)
        self.apply('retry', worker_stopped=True, reason='Stopped during writing')
        self.check_clean_peer(raw)

    def check_clean_peer(self, raw):
        self.stage = 'omission_auditor'
        request = dict(self.prepare(), agent_id='auditor',
                       outputs=[dict(path='audit.json', kind='output'),
                                dict(path='audit-handoff.json', kind='handoff')])
        copy_pin = self.put('fragment.txt', raw)
        with self.assertRaisesRegex(RunConflict, 'peer'):
            self.store.update('run', dict(request, dependencies=request['dependencies'] + [copy_pin]))
        result = self.store.update('run', request)
        self.assertEqual(result['stages'][self.stage]['status'], 'reserved')
        self.assertEqual(self.archive.read('TEST', 'run', 'answer.json')[0], raw)

    def test_renamed_peer_output_blocked_even_before_checkpoint(self):
        self.active()
        self.put('answer.json', b'{"research":"private"}')
        alias = self.put('other.json', b'{"research":"private"}')
        self.stage = 'omission_auditor'
        request = dict(self.prepare(), agent_id='auditor',
                       outputs=[dict(path='audit.json', kind='output'),
                                dict(path='audit-handoff.json', kind='handoff')])
        request['dependencies'].append(alias)
        with self.assertRaisesRegex(RunConflict, 'peer'):
            self.store.update('run', request)
        self.assertEqual(self.get()['stages'][self.stage]['status'], 'pending')

    def test_ambiguous_verifier_outputs_rejected_before_dispatch(self):
        update = self.store.update
        def second_verdict(run_id, event):
            if event['action'] == 'prepare_assignment' and event['stage'] == 'evidence_verifier':
                event['outputs'].append(dict(path='second-verdict.json', kind='output'))
            return update(run_id, event)
        self.store.update = second_verdict
        with self.assertRaisesRegex(RunConflict, 'one JSON output'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['evidence_verifier']['attempt'], 0)

    def test_preexisting_bundle_cannot_select_favorable_verdict(self):
        from review_proposal import verify_authors
        self.setup_proposal()
        # Emulate an older contract containing two declared original reports.
        run = self.get()
        state = run['stages']['evidence_verifier']
        raw = self.archive.read('TEST', 'run', 'evidence_verifier-output.json')[0]
        adverse = json.loads(raw)
        adverse['checks'][0].update(status='unsupported', detail='No matching source')
        pin = self.put('adverse.json', json.dumps(adverse).encode())
        state['output_contract']['outputs'].append(dict(path=pin['path'], kind='output'))
        state['output_bundle']['files'].append(pin)
        with self.assertRaisesRegex(RunConflict, 'one JSON output'):
            verify_authors(run, self.archive, self.payload)

    def test_verifier_proof_cannot_drop_rejection_from_sole_original(self):
        put = self.put
        def adverse(name, raw):
            if name == 'evidence_verifier-output.json':
                raw = json.dumps(dict(json.loads(raw), outcome='rejected')).encode()
            return put(name, raw)
        self.put = adverse
        with self.assertRaisesRegex(RunConflict, 'Unresolved verifier verdict'):
            self.setup_proposal()

    def test_accepted_verifier_metadata_requires_the_matching_assessment(self):
        from review_proposal import verify_verdict
        pin = self.put('assessment.json', b'{}')
        state = dict(output_bundle=dict(files=[pin]),
                     output_contract=dict(outputs=[dict(path=pin['path'], kind='output')]))
        from review_recovery import binding
        run = self.get()
        state.update(agent_id='fresh', input_hash='3'*64, lease_id='lease', attempt=2)
        run['stages']['evidence_verifier'] = state
        identity = binding(run, 'evidence_verifier')
        cycle = dict(id='fix', status='accepted', assessment=pin, verifier_binding=identity,
                     new_input_hash=state['input_hash'])
        run['evidence_correction'] = dict(cycles=[cycle])
        proof = dict(output=dict(checks=[dict(path='/a', status='supported')], findings=[]))
        report = dict(proof['output'], version='review_evidence_correction_assessment_v1',
                      outcome='accepted', rationale='Matched current source', binding=identity,
                      correction_id=cycle['id'], input_hash=state['input_hash'])
        verify_verdict(run, state, report, proof)
        for change in (dict(binding=None), dict(binding=dict(identity, base_version_id=True)),
                       dict(correction_id='old'), dict(input_hash='0'*64)):
            with self.assertRaises(RunConflict):
                verify_verdict(run, state, dict(report, **change), proof)
        omitted = dict(report)
        del omitted['findings']
        with self.assertRaises(RunConflict):
            verify_verdict(run, state, omitted, dict(output=dict(proof['output'], findings=[dict(id='new')])))
        with self.assertRaises(RunConflict):
            verify_verdict(run, state, dict(checks=report['checks']), proof)
        with self.assertRaises(RunConflict):
            verify_verdict(run, state, dict(report, findings=[dict(id='new')]), proof)
        cycle['assessment'] = dict(pin, path='other.json')
        with self.assertRaises(RunConflict):
            verify_verdict(run, state, report, proof)

    def test_supporting_pins_allow_only_line_ending_differences(self):
        from work_supervisor import check_supporting_document
        run = self.get()
        self.assertEqual(len(run['supporting_hashes']), 3)
        self.assertEqual(run['input_hashes'], self.args['input_hashes'])
        raw = self.archive.read('TEST', 'run', 'work-review-preflight.md')[0]
        lf = raw.replace(b'\r\n', b'\n')
        check_supporting_document(run, self.stage, lf)
        check_supporting_document(run, self.stage, lf.replace(b'\n', b'\r\n'))
        with self.assertRaises(RunConflict):
            check_supporting_document(run, self.stage, lf + b'Extra instructions')

    def test_reformatted_scenario_peer_response_rejected(self):
        prepare = self.prepare
        def include_peer():
            event = prepare()
            if self.stage == 'scenario_b':
                raw = self.archive.read('TEST', 'run', 'scenario_a-output.json')[0]
                copy = json.dumps(json.loads(raw), sort_keys=True, indent=2).encode()
                self.assertNotEqual(raw, copy)
                event['dependencies'].append(self.put('notes.txt', copy))
            return event
        self.prepare = include_peer
        with self.assertRaisesRegex(RunConflict, 'peer'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_b']['attempt'], 0)

    def test_truncated_supporting_document_rejected(self):
        from unittest.mock import patch
        fixture = WorkSupervisorTests()
        put = fixture.put
        def truncated(name, raw):
            return put(name, b'?' if name == 'work-review-preflight.md' else raw)
        with patch.object(fixture, 'put', side_effect=truncated):
            fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with self.assertRaisesRegex(RunConflict, 'supporting contract'):
            fixture.active()
        self.assertEqual(fixture.get()['revision'], 0)

    def record_peer_handoff(self, apply):
        from review_workflow import stage_node_id
        stages = self.get()['stages']
        a, b = stages['scenario_a'], stages['scenario_b']
        apply('activity', activity=dict(id='first-pass', kind='agent', label='First pass',
              agent_id=b['agent_id'], input_hash=b['input_hash'], stage='scenario_b',
              status='completed', inputs=[dict(node_id=stage_node_id('scenario_a', a),
                                               artifacts=[a['output_bundle']['files'][0]])]))

    def test_late_peer_handoff_prevents_approved_write(self):
        self.approve_and_start(self.setup_proposal())
        self.record_peer_handoff(self.apply)
        with self.assertRaisesRegex(self.web.AnalysisConflictError, 'peer'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM analysis_versions').fetchone()[0], 1)
        self.assertIn('first-pass', self.get()['activities'])

    def test_peer_handoff_prevents_author_completion(self):
        apply = self.apply
        def with_handoff(action, **kwargs):
            if action == 'complete' and self.stage == 'scenario_b':
                self.record_peer_handoff(apply)
            return apply(action, **kwargs)
        self.apply = with_handoff
        with self.assertRaisesRegex(RunConflict, 'peer'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_b']['status'], 'running')

    def test_author_activity_contract_excludes_peer_inputs(self):
        self.approve_and_start(self.setup_proposal())
        self.stage = 'scenario_b'
        stages = self.get()['stages']
        a, b = stages['scenario_a'], stages[self.stage]
        self.apply('activity', activity=dict(id='follow', label='Follow up', kind='agent',
                   agent_id=b['agent_id'], input_hash=b['input_hash'], stage=self.stage, status='running'))
        with self.assertRaisesRegex(RunConflict, 'peer'):
            self.apply('output_contract', activity_id='follow', lease_id='follow',
                       dependencies=b['output_contract']['dependencies'] + [a['output_bundle']['files'][0]],
                       outputs=[dict(path='copy.json', kind='output'), dict(path='copy-h.json', kind='handoff')])

    def test_invalid_amendment_dates_and_sources_preserve_attempts(self):
        event, manifest, candidate = self.amendment_request()
        prior = candidate['core_evidence_pack']
        for i, date in enumerate(('2099-01-01', 'unknown')):
            proposed = deepcopy(prior)
            proposed['reporting_context']['latest_release_date'] = date
            change = dict(manifest['changes'][0], path='/reporting_context/latest_release_date',
                          prior=prior['reporting_context']['latest_release_date'], new=date)
            pin = self.put(f'date-{i}.json', json.dumps(proposed).encode())
            updated = dict(manifest, proposed_pack=pin, changes=[change])
            with self.subTest(date=date), self.assertRaisesRegex(ValueError, 'release date'):
                self.store.update('run', dict(event, manifest=self.put(f'amend-{i}.json', json.dumps(updated).encode())))
        source = prior['sources'][0]
        for i, sources in enumerate(([], [dict(source, date='2099-01-01')], [dict(source, url='invalid')])):
            proposed = json.loads(self.archive.read('TEST', 'run', 'proposed.json')[0])
            proposed['sources'] = sources
            pin = self.put(f'sources-{i}.json', json.dumps(proposed).encode())
            updated = dict(manifest, proposed_pack=pin)
            with self.subTest(sources=sources), self.assertRaisesRegex(ValueError, 'source'):
                self.store.update('run', dict(event, manifest=self.put(f'change-{i}.json', json.dumps(updated).encode())))
        self.assertEqual(self.get()['revision'], event['expected_revision'])
        self.store.update('run', event)

    def test_recovering_save_activity_preserves_approval_wait(self):
        self.setup_proposal()
        self.inp = self.put('other-input.json', json.dumps(self.research).encode())
        lease = self.contracted_impact_review('save')
        files = [self.put('impact.json', b'{"result":1}'), self.put('notes.json', b'{}')]
        self.apply('checkpoint_assignment', **lease, files=files)
        self.apply('activity', activity=dict(id='impact', status='blocked', message='Interrupted'),
                   failure_kind='missing_artifacts')
        self.apply('recover_output', **lease, worker_stopped=True, reason='Stopped')
        run = self.apply('activity', activity=dict(id='impact', status='completed', artifacts=files))
        self.assertEqual(run['stages']['save']['status'], 'pending')
        self.assertFalse(run['execution_clock_running'])
        self.clock += 60
        self.assertEqual(self.get()['execution_elapsed_seconds'], run['execution_elapsed_seconds'])

    def test_standalone_variable_packet_cannot_hide_failed_preflight(self):
        put = self.put
        def change(name, raw):
            if name == 'variables_preflight.json':
                raw = json.dumps(dict(json.loads(raw), status='blocked', ok=False, issues=['unresolved'])).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['scenario_a']['attempt'], 0)

    def test_conflicting_evidence_preflight_success_flags(self):
        put = self.put
        def change(name, raw):
            if name == 'evidence_preflight.json':
                raw = json.dumps(dict(json.loads(raw), ok=False)).encode()
            return put(name, raw)
        self.put = change
        with self.assertRaisesRegex(RunConflict, 'preflight'):
            self.setup_proposal()
        self.assertEqual(self.get()['stages']['variable_evidence']['attempt'], 0)

    def test_scenario_peer_response_rejected_before_reservation(self):
        with self.assertRaisesRegex(RunConflict,'peer'):
            self.setup_proposal(peer_dependency=True)
        self.assertEqual(self.get()['stages']['scenario_b']['attempt'],0)

    def test_partial_activity_classification_holds_publication(self):
        self.approve_and_start(self.setup_proposal())
        body = dict(id='check', kind='system', label='Model check', stage='lead',
                    status='blocked', message='Waiting for workbook')
        self.apply('activity', activity=body, failure_kind='infrastructure_interruption')
        # Activity patches inherit the current status when it is omitted.
        self.apply('activity', activity=dict(id='check', message='Unresolved model mismatch'),
                   failure_kind='analytical_validation')
        self.apply('activity', activity=dict(id='check', status='completed'))
        with self.assertRaisesRegex(self.web.AnalysisConflictError, 'analytical finding'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 1)
        self.restart()
        self.assertEqual(self.get()['activities']['check']['failure']['kind'], 'analytical_validation')

    def test_supervised_worker_cannot_discard_failure_on_completion_or_progress(self):
        lease = self.active()['lease_id']
        files = [self.put('answer.json', b'{"answer":1}'), self.put('handoff.json', b'{}')]
        self.apply('checkpoint_assignment', files=files, lease_id=lease)
        revision = self.get()['revision']
        for action in ('heartbeat', 'progress', 'complete'):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, 'failure_kind'):
                self.apply(action, lease_id=lease, message='Unresolved material discrepancy',
                           failure_kind='analytical_validation', artifacts=files)
        self.assertEqual(self.get()['revision'], revision)
        run = self.apply('block', lease_id=lease, message='Unresolved material discrepancy',
                         failure_kind='analytical_validation')
        self.assertEqual(run['stages'][self.stage]['failure']['kind'], 'analytical_validation')

    def test_correction_handoff_includes_prior_dispatch_originals(self):
        from test_review_corrector import Host
        from tools.review_corrector import orchestrate
        from unittest.mock import patch
        import review_correction
        host = Host()
        host.identity = 'lead'
        apply = self.apply

        def request(path, body=None):
            if body is None:
                self.assertEqual(path, '/api/review-runs/run')
                return dict(run=self.get())
            self.assertEqual(path, '/api/review-runs/run/events')
            return dict(run=self.store.update('run', body))

        def dispatch():
            with patch('tools.review_corrector.get_file', side_effect=lambda prefix, pin, request:
                       self.archive.read('TEST', 'run', pin['path'])[0]), patch(
                       'tools.review_corrector._preserve', side_effect=lambda prefix, data, label, request:
                       self.put(label + '-' + str(self.get()['revision']) + '.json', json.dumps(data).encode())):
                result = orchestrate('run', request, host)
                self.assertEqual(result['status'], 'dispatched', result)

        def correct(action, **kwargs):
            if action == 'correction_candidate':
                dispatch()
            return apply(action, **kwargs)

        self.apply = correct
        self.setup_proposal(correction=True, evidence_only=True)
        dispatch()
        prior = review_correction.current(self.get())['dispatches']['correct']
        originals = host.calls[1][1]['originals']
        for field in ('assignment', 'host_receipt', 'acknowledgement'):
            path = prior[field]['path']
            with self.subTest(field=field):
                self.assertEqual(originals[path], self.archive.read('TEST', 'run', path)[0])

    def test_correction_driver_respects_supervised_holds_and_prior_claims(self):
        from tools.review_corrector import orchestrate
        from unittest.mock import Mock
        self.setup_proposal(correction=True, evidence_only=True)
        for reason in ('infrastructure', 'restore', 'blocker', 'committed', 'accepted', 'rejected', 'cancelled'):
            run = self.get()
            if reason == 'infrastructure':
                run['infrastructure_recovery'] = dict(state='scheduled')
            elif reason == 'restore':
                run['restore_reconciliation_required'] = True
            elif reason == 'blocker':
                run['blockers']['other'] = dict(id='other', status='open', category='analytical_validation')
            elif reason == 'cancelled':
                run['status'] = reason
            else:
                run['evidence_correction']['cycles'][-1]['dispatches']['continue'] = dict(state=reason)
            with self.subTest(reason=reason, mode='plan'):
                self.assertIsNone(orchestrate('run', lambda path: dict(run=run))['task'])
            with self.subTest(reason=reason, mode='execute'):
                host = Mock()
                request = Mock(return_value=dict(run=run))
                self.assertIn(orchestrate('run', request, host)['status'], {'held', 'waiting'})
                request.assert_called_once_with('/api/review-runs/run')
                host.status.assert_not_called()

    def test_recovery_driver_rechecks_supervised_invocation_before_host_contact(self):
        from tools.review_orchestrator import orchestrate
        from review_recovery import recovery_plan
        from unittest.mock import Mock
        import review_continuation as continuation
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Explicit adoption')
        lease = self.active()['lease_id']
        files = [self.put('answer.json', b'{"answer":1}'), self.put('handoff.json', b'{}')]
        self.apply('checkpoint_assignment', files=files, lease_id=lease)
        run = self.apply('block', lease_id=lease, message='Connection lost', failure_kind='infrastructure_interruption')
        plan = recovery_plan(self.archive, run)
        self.assertEqual(plan['stages'][self.stage]['next_action'], 'resume_validation')
        for change in ('pause', 'restore', 'cancel', 'analytical', 'attempt'):
            refreshed, inventory = deepcopy(run), deepcopy(plan)
            if change == 'pause':
                refreshed['infrastructure_recovery'] = dict(state='scheduled')
            elif change == 'restore':
                refreshed['restore_reconciliation_required'] = True
            elif change == 'cancel':
                refreshed['status'] = 'cancelled'
            elif change == 'analytical':
                refreshed['stages'][self.stage]['failure']['kind'] = 'analytical_validation'
            else:
                inventory['stages'][self.stage]['binding']['attempt'] = True
            with self.subTest(change=change):
                host = Mock()
                host.status.side_effect = ValueError('Host must not be contacted')
                request = Mock(side_effect=[dict(run=run), dict(recovery=inventory), dict(run=refreshed)])
                self.assertEqual(orchestrate('run', request, host)['status'], 'held')
                host.status.assert_not_called()

    def test_inconsistent_activity_classification_cannot_disappear(self):
        body = dict(id='check', kind='system', label='Model check', stage='lead',
                    status='completed', message='Unresolved model mismatch')
        with self.assertRaisesRegex(ValueError, 'failure_kind'):
            self.apply('activity', activity=body, failure_kind='analytical_validation')
        self.assertNotIn('check', self.get().get('activities', {}))

    def test_host_hold_requires_real_resolution_evidence(self):
        import review_continuation as continuation
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Adopt')
        lease = self.active()['lease_id']
        blocker = dict(id='host', category='host_uncertain', owner='lead', reason='Unknown',
                       remediation='Inspect receipt', completion_criteria='Verified', evidence=[self.inp])
        self.apply('classify_blocker', lease_id=lease, blocker=blocker)
        empty = self.put('empty.json', b'\xef\xbb\xbf {}')
        with self.assertRaisesRegex(ValueError, 'evidence'):
            self.apply('resolve_blocker', blocker_id='host', reason='Inspected', evidence=[empty])
        self.assertEqual(self.get()['blockers']['host']['status'], 'open')
        proof = self.put('resolved.json', b'{"fixture":"host reconciled"}')
        run = self.apply('resolve_blocker', blocker_id='host', reason='Inspected', evidence=[empty, proof])
        self.assertEqual(run['blockers']['host']['status'], 'resolved')

    def test_resolution_rechecks_the_original_blocker_evidence(self):
        import review_continuation as continuation
        self.apply('adopt_recovery_policy', policy_version=continuation.VERSION,
                   document=self.put('policy.md', continuation.policy_document()), reason='Adopt')
        lease = self.active()['lease_id']
        raw = b'{"fixture":"host uncertain"}'
        pin = self.put('uncertain.json', raw)
        self.apply('classify_blocker', lease_id=lease, blocker=dict(id='host',
                   category='host_uncertain', owner='lead', reason='Unknown', remediation='Inspect',
                   completion_criteria='Confirmed stopped', evidence=[pin]))
        path = self.archive.path('TEST', 'run', pin['path'])
        path.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            self.apply('resolve_blocker', blocker_id='host', reason='Inspected', evidence=[self.inp])
        self.assertEqual(self.get()['blockers']['host']['status'], 'open')
        path.write_bytes(raw)
        self.apply('resolve_blocker', blocker_id='host', reason='Inspected', evidence=[self.inp])

    def paused_task(self):
        receipt = self.put('offline.json', json.dumps(dict(source='work_tool_error',
            code='environment_offline', environment_id='test', tool_call_id='call')).encode())
        run = self.apply('infrastructure_pause', reason='Lost host',
                         observation=dict(kind='executor_unavailable', receipt=receipt))
        self.clock += 300
        return run['infrastructure_recovery']['id']

    def test_interruption_rechecks_outstanding_assignment_inputs(self):
        from review_infrastructure import approve_resolution
        self.active()
        task = self.paused_task()
        event = self.event('infrastructure_resolve', task_id=task, reason='Host restored',
                           operator='fixture', manual_reconciliation=True, writes_reconciled=True,
                           assignments_reconciled=True, evidence=[self.put('online.txt', b'Ready')])
        path = self.archive.path('TEST', 'run', self.inp['path'])
        original = path.read_bytes()
        path.write_bytes(b'{}')
        with self.subTest(step='local'), self.assertRaises(ValueError):
            approve_resolution(self.store, 'run', event)
        path.write_bytes(original)
        approve_resolution(self.store, 'run', event)
        self.restart()
        path.write_bytes(b'{}')
        with self.subTest(step='journal'), self.assertRaises(ValueError):
            self.store.update('run', event)
        self.assertEqual(self.get()['infrastructure_recovery']['state'], 'scheduled')
        path.write_bytes(original)
        resumed = self.store.update('run', event)
        self.assertEqual(resumed['infrastructure_recovery']['state'], 'resolved_manually')

    def test_empty_readiness_evidence_cannot_consume_a_check(self):
        task = self.paused_task()
        with self.assertRaisesRegex(ValueError, 'evidence'):
            self.apply('infrastructure_check', task_id=task, outcome='executor_unavailable',
                       reason='Checked', evidence=[self.put('check.txt', b'   ')])
        self.assertEqual(self.get()['infrastructure_recovery']['attempts'], 0)

    def test_empty_manual_evidence_cannot_release_infrastructure_hold(self):
        from review_infrastructure import approve_resolution
        task = self.paused_task()
        event = self.event('infrastructure_resolve', task_id=task, reason='Checked',
                           operator='fixture', manual_reconciliation=True, writes_reconciled=True,
                           assignments_reconciled=True, evidence=[self.put('empty.json', b'[]')])
        with self.assertRaisesRegex(ValueError, 'evidence'):
            approve_resolution(self.store, 'run', event)
        with self.assertRaises(ValueError):
            self.store.update('run', event)
        self.assertEqual(self.get()['supervision']['ready'], [])

    def test_recheck_readiness_originals_at_both_manual_resolution_boundaries(self):
        from review_infrastructure import approve_resolution
        task = self.paused_task()
        raw = b'{"fixture":"ready"}'
        check = self.put('check.json', raw)
        self.apply('infrastructure_check', task_id=task, outcome='ready_resume_unsupported',
                   reason='Needs manual continuation', evidence=[check])
        event = self.event('infrastructure_resolve', task_id=task, reason='Checked',
                           operator='fixture', manual_reconciliation=True, writes_reconciled=True,
                           assignments_reconciled=True, evidence=[self.inp])
        path = self.archive.path('TEST', 'run', check['path'])
        path.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            approve_resolution(self.store, 'run', event)
        path.write_bytes(raw)
        approve_resolution(self.store, 'run', event)
        self.restart()
        path.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            self.store.update('run', event)
        self.assertEqual(self.get()['supervision']['ready'], [])
        path.write_bytes(raw)
        self.assertIn(self.stage, self.store.update('run', event)['supervision']['ready'])

    def test_analytical_blocker_in_first_activity_event_survives_status_update(self):
        self.approve_and_start(self.setup_proposal())
        body = dict(id='first-report', label='System check', kind='system', stage='lead',
                    status='blocked', message='Unresolved economic inconsistency')
        self.apply('activity', activity=body, failure_kind='analytical_validation')
        self.apply('activity', activity=dict(id=body['id'], status='completed'))
        with self.assertRaisesRegex(self.web.AnalysisConflictError, 'analytical finding'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        self.restart()
        self.assertEqual(self.get()['activities'][body['id']]['failure']['kind'], 'analytical_validation')

    def test_economic_challenger_excludes_previous_activated_authors_only(self):
        from work_supervisor import check_economic_reviewer
        run = self.get()
        old = dict(agent_id='previous', reservation=dict(phase='reserved'))
        run['stage_history'] = [dict(stage='scenario_c', state=old)]
        check_economic_reviewer(run, dict(agent_id='previous'))
        old['reservation'].update(phase='activation_committed', activation=dict(id='sent'))
        with self.assertRaisesRegex(RunConflict, 'independent economic'):
            check_economic_reviewer(run, dict(agent_id='previous'))
        check_economic_reviewer(run, dict(agent_id='independent'))

    def test_scenario_author_cannot_be_own_economic_challenger_with_padded_id(self):
        validate = self.validate_proposal
        def padded(*args, **kwargs):
            author = self.get()['stages']['scenario_a']['agent_id']
            self.payload['economic_review']['challenge']['reviewer_id'] = ' ' + author
            return validate(*args, **kwargs)
        self.validate_proposal = padded
        with self.assertRaisesRegex(RunConflict, 'independent economic'):
            self.setup_proposal()

    def test_system_finding_cannot_be_cleared_by_status_alone(self):
        pid = self.setup_proposal()
        body = dict(id='system-check', label='System check', kind='system',
                    stage='scenario_validation', phase='final_dry_run', status='running')
        self.apply('activity', activity=body)
        self.apply('activity', activity=dict(body, status='blocked', message='Material issue'),
                   failure_kind='analytical_validation')
        run = self.apply('activity', activity=dict(body, status='completed'))
        from review_status import compact_status
        for view in (run, compact_status(run)):
            self.assertEqual(view['presentation_status'], 'blocked')
            self.assertEqual(view['unresolved_blockers'][0]['reason'], 'Material issue')
            self.assertEqual(view['unresolved_blockers'][0]['status'], 'blocked')
            self.assertNotIn('Awaiting local approval', view['supervision']['summary'])
        with self.assertRaisesRegex(RunConflict, 'analytical finding'):
            self.store.operator_decision('run', self.event('decide_proposal', operator='fixture',
                proposal_id=pid, outcome='approve', reason='Reviewed'))

    def test_coordinator_finding_holds_approved_proposal(self):
        pid = self.setup_proposal()
        self.store.operator_decision('run',self.event('decide_proposal',operator='fixture',
            proposal_id=pid,outcome='approve',reason='Reviewed'))
        self.stage = 'save'
        self.apply('start',agent_id='coordinator',input_hash='2'*64)
        body = dict(id='followup', label='Independent follow-up', kind='coordinator',
                    stage='scenario_validation', phase='economic_challenge',
                    agent_id='coordinator',input_hash='4'*64,status='running')
        self.apply('activity',activity=body)
        self.apply('activity',activity=dict(body,status='failed',message='Material finding'),
                   message='Material finding',failure_kind='analytical_validation')
        with self.assertRaises(self.web.AnalysisConflictError):
            self.web.submit_agent_scenarios(self.conn,'TEST',dict(self.payload,dry_run=False))
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],1)

    def archive_components(self, run_id):
        from evaluation_archive import COMPONENTS, digest
        refs = {}
        for role in COMPONENTS:
            path = 'accepted-' + role + '.json'
            raw = json.dumps(dict(component=role)).encode()
            self.archive.upload('TEST', run_id, path, digest(raw), len(raw), 0,
                                base64.b64encode(raw).decode(), role)
            refs[role] = dict(run_id=run_id, path=path, sha256=digest(raw))
        return refs

    def save_for_archive(self):
        run = self.approve_and_start(self.setup_proposal())
        result = self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))
        receipt = dict(saved_version_id=result['version_id'], submission_hash=result['submission_hash'],
                       artifacts=[self.put('commit.json', json.dumps(result).encode())])
        self.apply('complete', lease_id=run['stages']['save']['lease_id'], **receipt)
        return receipt

    def finish_readback(self, receipt):
        self.stage = 'readback'
        run = self.apply('start', agent_id='reader', input_hash='3'*64)
        readback = self.put('readback.json', json.dumps(receipt).encode())
        self.apply('complete', lease_id=run['stages']['readback']['lease_id'],
                   **dict(receipt, artifacts=[readback]))

    def accept_components(self, run_id, receipt, refs):
        return self.archive.accept('TEST', run_id, receipt['saved_version_id'], receipt['submission_hash'],
                                   refs, self.web.verify_archive_version)

    def test_supervised_archive_stays_writable_until_readback(self):
        receipt = self.save_for_archive()
        refs = self.archive_components('run')
        with self.assertRaisesRegex(ValueError, 'readback'):
            self.accept_components('run', receipt, refs)
        self.assertEqual(self.archive.get('TEST', 'run')['status'], 'in_progress')
        self.finish_readback(receipt)
        for _ in range(2):
            manifest = self.accept_components('run', receipt, refs)
            self.assertEqual(manifest['status'], 'accepted')
            self.web.record_archive_acceptance(manifest)
        self.assertEqual(self.get()['activities']['archive-acceptance']['status'], 'completed')

    def test_another_archive_cannot_claim_supervised_version(self):
        self.archive.create('TEST', 'other', 1, '2026-12-26T00:00:00Z', self.pins)
        refs = self.archive_components('other')
        receipt = self.save_for_archive()
        self.finish_readback(receipt)
        with self.assertRaisesRegex(ValueError, 'supervised review'):
            self.accept_components('other', receipt, refs)
        self.assertEqual(self.archive.get('TEST', 'other')['status'], 'in_progress')
        with self.conn:
            self.conn.execute("UPDATE analysis_versions SET agent_submission_preview_json="
                              "json_remove(agent_submission_preview_json, '$.work_review_run_id') WHERE id=?",
                              (receipt['saved_version_id'],))
        with self.assertRaisesRegex(ValueError, 'supervised review'):
            self.accept_components('other', receipt, refs)

    def test_archive_acceptance_rechecks_actual_saved_result(self):
        receipt = self.save_for_archive()
        self.finish_readback(receipt)
        refs = self.archive_components('run')
        with self.conn:
            self.conn.execute('UPDATE analysis_version_scenarios SET price_mid=price_mid+1 WHERE analysis_version_id=?',
                              (receipt['saved_version_id'],))
        with self.assertRaisesRegex(ValueError, 'saved scenarios'):
            self.accept_components('run', receipt, refs)
        self.assertEqual(self.archive.get('TEST', 'run')['status'], 'in_progress')

    def test_repeated_interrupted_readback_reconciles_same_commit(self):
        pid = self.setup_proposal()
        self.store.operator_decision('run',self.event('decide_proposal',operator='fixture',
            proposal_id=pid,outcome='approve',reason='Reviewed'))
        self.stage = 'save'
        r = self.apply('start',agent_id='coordinator',input_hash='2'*64)
        result = self.web.submit_agent_scenarios(self.conn,'TEST',dict(self.payload,dry_run=False))
        commit = dict(saved_version_id=result['version_id'],submission_hash=result['submission_hash'],
                      artifacts=[self.inp])
        r = self.apply('complete',lease_id=r['stages']['save']['lease_id'],**commit)
        executions = r['supervision']['author_executions']
        self.stage = 'readback'
        for i in range(2):
            r = self.apply('start',agent_id='reader',input_hash='3'*64)
            lease = r['stages']['readback']['lease_id']
            r = self.apply('block',lease_id=lease,message='Lost response',
                           failure_kind='infrastructure_interruption')
            if i == 0:
                self.apply('retry',worker_stopped=True,reason='Retry readback')
        self.assertEqual(r['supervision']['assignments'][0]['next'], 'reconcile_readback')
        e = self.event('reconcile_readback',lease_id=lease,**commit)
        for change in (dict(lease_id='obsolete'),dict(saved_version_id=999),
                       dict(submission_hash='0'*64),dict(stage='save')):
            with self.assertRaises(ValueError):
                self.store.update('run',dict(e,**change))
        client = self.http_client()
        with self.assertRaises(ValueError):
            client.update('run', dict(e, artifacts=[dict(self.inp, sha256='0'*64)]))
        from unittest.mock import patch
        missing = EvaluationArchive(self.root / 'missing')
        with patch.object(self.web, 'evaluation_archive', return_value=missing):
            with self.assertRaises(ValueError):
                client.update('run', dict(e, artifacts=[dict(self.inp, path='absent.json')]))
        with patch.object(self.store, 'archive', missing):
            with self.assertRaises(ValueError):
                self.store.update('run', e)
        self.assertEqual(self.get()['revision'], e['expected_revision'])
        r = client.update('run', e)
        self.assertEqual(r['status'],'completed')
        self.assertEqual(r['workflow']['coordinator']['status'], 'completed')
        prior = r['stages']['readback']['commit_reconciliations'][0]['prior']
        self.assertEqual(prior['failure']['kind'], 'infrastructure_interruption')
        self.assertEqual(r['stages']['readback']['attempt'],2)
        self.assertEqual(r['supervision']['author_executions'],executions)
        self.assertEqual(client.update('run',e)['revision'],r['revision'])
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],2)

    def test_unresolved_activity_blocks_approval_and_publication(self):
        pid = self.setup_proposal()
        body = dict(id='unresolved', kind='agent', agent_id='another-reviewer',
                    label='Follow-up challenge', stage='scenario_validation',
                    phase='economic_challenge', input_hash='4'*64, status='running')
        self.apply('activity', activity=body)
        event = lambda: self.event('decide_proposal', operator='test', proposal_id=pid,
                                  outcome='approve', reason='Reviewed')
        with self.assertRaises(RunConflict):
            self.store.operator_decision('run', event())
        self.apply('activity', activity=dict(body,status='failed',message='Material finding'),
                   failure_kind='analytical_validation',message='Material finding')
        with self.assertRaises(RunConflict):
            self.store.operator_decision('run', event())
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],1)

    def test_new_failed_activity_after_approval_blocks_save(self):
        pid = self.setup_proposal()
        self.store.operator_decision('run',self.event('decide_proposal',operator='test',
            proposal_id=pid,outcome='approve',reason='Reviewed'))
        self.stage='save'
        self.apply('start',agent_id='coordinator',input_hash='2'*64)
        body=dict(id='late-finding',kind='agent',agent_id='followup',label='Follow-up',
                  stage='scenario_validation',input_hash='4'*64,status='running')
        self.apply('activity',activity=body)
        self.apply('activity',activity=dict(body,status='failed',message='Analytical failure'),
                   failure_kind='analytical_validation',message='Analytical failure')
        with self.assertRaises(self.web.AnalysisConflictError):
            self.web.submit_agent_scenarios(self.conn,'TEST',dict(self.payload,dry_run=False))

    def test_undeclared_scenario_cannot_substitute_original(self):
        original_put, original_apply = self.put, self.apply
        extra = []
        def substitute(name,raw):
            if name == 'scenario_a-output.json':
                extra.append(original_put('extra-response.json',raw))
                raw=b'{"unusable":true}'
            return original_put(name,raw)
        def checkpoint(action,**kw):
            if self.stage=='scenario_a' and action=='checkpoint_assignment':
                kw['files'].extend(extra)
            return original_apply(action,**kw)
        self.put,self.apply=substitute,checkpoint
        with self.assertRaisesRegex(RunConflict,'original'):
            self.setup_proposal()

    def test_undeclared_model_and_reviewer_cannot_substitute_original(self):
        for target in ('scenario_a-companion.json','variable_evidence-output.json'):
            with self.subTest(target=target):
                fixture=WorkSupervisorTests()
                fixture.setUp()
                try:
                    original_put,original_apply=fixture.put,fixture.apply
                    extra=[]
                    def substitute(name,raw):
                        if name==target:
                            extra.append(original_put('extra-original.json',raw))
                            raw=b'{"unusable":true}'
                        return original_put(name,raw)
                    def checkpoint(action,**kw):
                        if action=='checkpoint_assignment' and extra:
                            kw['files'].extend(extra)
                            extra.clear()
                        return original_apply(action,**kw)
                    fixture.put,fixture.apply=substitute,checkpoint
                    with self.assertRaisesRegex(RunConflict,'original'):
                        fixture.setup_proposal()
                finally:
                    fixture.doCleanups()

    def test_missing_economic_challenge_original_blocks_proposal(self):
        original=self.apply
        def omit_challenge(action,**kw):
            if kw.get('activity_id') == 'economic-check':
                return self.get()
            if action=='activity' and kw.get('activity',{}).get('id')=='economic-check':
                return self.get()
            return original(action,**kw)
        self.apply=omit_challenge
        with self.assertRaisesRegex(RunConflict,'economic challenge'):
            self.setup_proposal()

    def http_client(self):
        from tools.review_run import HTTPStore
        import threading
        server=self.web.BakingMoneyHTTPServer(('127.0.0.1',0),self.web.BakingMoneyHandler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return HTTPStore('http://127.0.0.1:'+str(server.server_port))

    def test_committed_save_reconciliation_keeps_attempt_and_checks_identity(self):
        pid=self.setup_proposal()
        self.store.operator_decision('run',self.event('decide_proposal',operator='test',
            proposal_id=pid,outcome='approve',reason='Reviewed'))
        self.stage='save'
        r=self.apply('start',agent_id='coordinator',input_hash='2'*64)
        state=r['stages']['save']
        final=dict(self.payload,dry_run=False)
        with self.assertRaises(ValueError):
            self.apply('reconcile_save',lease_id=state['lease_id'],artifacts=[self.inp],
                       saved_version_id=2,
                       submission_hash=self.get()['stages']['scenario_validation']['proposal']['submission_hash'])
        self.web.submit_agent_scenarios(self.conn,'TEST',final)
        self.apply('block',lease_id=state['lease_id'],message='Lost acknowledgement',
                   failure_kind='infrastructure_interruption')
        self.assertTrue(self.web.submit_agent_scenarios(self.conn,'TEST',final)['already_saved'])
        args=dict(lease_id=state['lease_id'],artifacts=[self.inp],saved_version_id=2,
                  submission_hash=self.get()['stages']['scenario_validation']['proposal']['submission_hash'])
        for bad in [dict(args,lease_id='obsolete'),dict(args,saved_version_id=999),
                    dict(args,submission_hash='0'*64)]:
            with self.assertRaises(ValueError):
                self.apply('reconcile_save',**bad)
        event=self.event('reconcile_save',**args)
        client = self.http_client()
        with self.assertRaises(ValueError):
            client.update('run',dict(event,artifacts=[dict(self.inp,sha256='0'*64)]))
        r=client.update('run',event)
        self.assertEqual(r['stages']['save']['attempt'],state['attempt'])
        self.assertEqual(r['stages']['save']['status'],'completed')
        self.assertIn('readback',r['supervision']['ready'])
        self.assertEqual(r['presentation_status'], 'awaiting_readback')
        self.assertNotIn('explicit save', r['presentation_label'])
        self.assertEqual(client.update('run',event)['revision'],r['revision'])
        self.stage='readback'
        r=self.apply('start',agent_id='reader',input_hash='3'*64)
        r=self.apply('complete',lease_id=r['stages']['readback']['lease_id'],
                     saved_version_id=2,artifacts=[self.inp],submission_hash=args['submission_hash'])
        self.assertEqual(r['status'],'completed')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],2)


    def test_cancelled_readonly_cannot_publish_unbound(self):
        self.setup_proposal(save=False)
        # Read-only full reviews finish automatically. Cancellation before the
        # final gate is covered by the same persisted publication fence.
        final=dict(self.payload,dry_run=False)
        final.pop('work_review_run_id')
        with self.assertRaises(self.web.AnalysisConflictError):
            self.web.submit_agent_scenarios(self.conn,'TEST',final)

    def test_verifier_handoff_reuses_only_verified_existing_dependencies(self):
        from tools.review_control import transfer
        from test_review_handoffs import DispatchTests
        from unittest.mock import Mock, patch
        fixture=DispatchTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        original=self.prepare
        class HandoffChecked(Exception):
            pass
        def prepare_verifier():
            if self.stage != 'evidence_verifier':
                return original()
            run=self.get()
            prior=run['stages']['evidence_assembler']['output_bundle']['files'][0]
            raw=self.archive.read('TEST','run',prior['path'])[0]
            fixture.raw_file(prior['path'],raw)
            fixture.raw_file(self.inp['path'],self.archive.read('TEST','run',self.inp['path'])[0])
            contract='work-review-preflight.md'
            fixture.plan.update(run_id='run',role=self.stage,input=self.inp,
                contracts=[fixture.raw_file(contract,(fixture.repo/'docs'/contract).read_bytes())],
                outputs=[dict(path=x,format='json') for x in ('verified.json','handed.json')])
            client=Mock()
            client.get.return_value=run
            archive = self.archive.get('TEST', 'run')
            live = capabilities()
            def request(path):
                if path == '/api/work-review/capabilities':
                    return live
                self.assertEqual(path, '/api/evaluations/TEST/run')
                return {'evaluation': archive}
            client.request.side_effect = request
            client.update.return_value=run
            # The journal mutation's return is not needed to verify transfer.
            # Capture the event and end at that boundary.
            client.update.side_effect=HandoffChecked()
            spec=dict(run_id='run',stage=self.stage,expected_revision=run['revision'],
                action='prepare_assignment',event_id='prepare-verifier',report='dispatch-verifier.json',
                agent_id='verifier',dispatch=fixture.plan,additional=[prior],
                kinds={'verified.json':'output','handed.json':'handoff'})
            def check_read(prefix,pin,request):
                return self.archive.read('TEST','run',pin['path'])[0]
            with patch('tools.review_control.get_file',side_effect=check_read), patch(
                    'tools.review_control.preserve_files') as upload:
                archived = archive['methodology_hashes']
                archived['cutoff'] = '0' * 64
                with self.assertRaisesRegex(ValueError, 'additional dependency'):
                    transfer(fixture.root,spec,client)
                upload.assert_not_called()
                del archived['cutoff']
                with patch.dict(live, policy_version='stale'):
                    with self.assertRaisesRegex(ValueError, 'live capability'):
                        transfer(fixture.root, spec, client)
                upload.assert_not_called()
                with self.assertRaises(HandoffChecked):
                    transfer(fixture.root,spec,client)
                uploaded=upload.call_args.args[2]
                self.assertNotIn(prior,uploaded)
                self.assertIn(prior,client.update.call_args.args[1]['dependencies'])
                fixture.raw_file(prior['path'],b'corrupt')
                with self.assertRaises(ValueError):
                    transfer(fixture.root,spec,client)
            raise HandoffChecked
        self.prepare=prepare_verifier
        with self.assertRaises(HandoffChecked):
            self.setup_proposal()


class ControlHTTPTests(unittest.TestCase):
    def test_supervised_archive_creation_rejects_mismatched_immutable_pins(self):
        from test_evaluation_archive_http import ArchiveHTTPTests
        server = ArchiveHTTPTests()
        server.setUp()
        self.addCleanup(server.doCleanups)
        self.addCleanup(server.tearDown)
        pins = capabilities()['methodology_hashes']
        request = dict(symbol='NVDA', base_version_id=1, run_id='original', supervised=True,
                       input_hashes=pins, save_required=False)
        self.assertEqual(server.request('/api/review-runs', request)[0], 201)
        url = '/api/evaluations/NVDA/original'
        valid = dict(base_version_id=1, research_cutoff='2026-12-26T00:00:00Z', methodology_hashes=pins)
        for path, spec in [(url, dict(valid, methodology_hashes={})), (url, dict(valid, historical=True)),
                           (url.replace('original', 'ORIGINAL'), valid)]:
            with self.subTest(path=path):
                self.assertIn(server.request(path, spec)[0], (400, 409))
                self.assertEqual(server.request(path)[0], 404)
        self.assertEqual(server.request(url, valid)[0], 201)
        self.assertEqual(server.request(url, valid)[0], 201)

    def test_local_verifier_transfer_requires_complete_pack_before_upload(self):
        from tools.review_control import transfer
        from unittest.mock import patch
        files, client, spec = self.transfer_fixture()
        run = client.get(spec['run_id'])
        run['supervision']['ready'] = ['evidence_verifier']
        for stage in ('evidence_assembler', 'omission_auditor'):
            run['stages'][stage].update(status='completed', agent_id=stage)
        spec['stage'] = files.plan['role'] = 'evidence_verifier'
        files.plan['input'] = files.file('candidate.json', dict(core_evidence_pack=dict(symbol='NVDA')))
        with patch.object(client, 'get', return_value=run), patch('tools.review_control.preserve_files') as upload, \
                patch.object(client, 'update', side_effect=AssertionError('Reached reservation before pack validation')):
            with self.assertRaisesRegex(ValueError, 'Core Evidence Pack'):
                transfer(files.root, spec, client)
            upload.assert_not_called()
        self.assertFalse((files.root / spec['report']).exists())

    def test_local_scenario_identity_is_checked_before_immutable_upload(self):
        from tools.review_control import transfer
        from unittest.mock import patch
        files, client, spec = self.transfer_fixture()
        run = client.get(spec['run_id'])
        run['supervision']['ready'] = ['scenario_a']
        spec['stage'] = files.plan['role'] = 'scenario_a'
        name = 'economic-review.md'
        files.plan['contracts'] = [files.raw_file(name, (files.repo/'docs'/name).read_bytes())]
        files.plan['input'] = files.file('common.json', dict(symbol='OTHER'))
        files.plan['outputs'].append(dict(path='model.json', format='json'))
        spec['kinds']['model.json'] = 'companion'
        with patch.object(client, 'get', return_value=run), \
                patch('tools.review_control.preserve_files', side_effect=AssertionError('Tried to upload')):
            with self.assertRaisesRegex(RunConflict, 'identity'):
                transfer(files.root, spec, client)
        self.assertFalse((files.root / spec['report']).exists())

    def test_local_transfer_checks_sources_before_immutable_upload(self):
        from tools.review_control import transfer
        files, client, spec = self.transfer_fixture()
        files.plan['input'] = files.file('missing.json', dict(symbol='NVDA', as_of='2026-12-26',
                                           source_manifest=[dict(source_id='missing')]))
        with self.assertRaisesRegex(RunConflict, 'research inventory'):
            transfer(files.root, spec, client)
        self.assertFalse((files.root / spec['report']).exists())
        self.assertEqual(client.request('/api/evaluations/NVDA/'+spec['run_id'])['evaluation']['files'], {})

    def transfer_fixture(self):
        from tools.review_control import HTTPStore
        from test_review_handoffs import DispatchTests
        from test_evaluation_archive_http import ArchiveHTTPTests
        server = ArchiveHTTPTests()
        server.setUp()
        self.addCleanup(server.doCleanups)
        self.addCleanup(server.tearDown)
        client = HTTPStore(server.url)
        files = DispatchTests()
        files.setUp()
        self.addCleanup(files.doCleanups)
        stage = 'evidence_assembler'
        run_id = files.plan['run_id']
        methods = dict(capabilities()['methodology_hashes'], research_cutoff='1' * 64)
        client.create(symbol='NVDA', base_version_id=1, run_id=run_id, supervised=True,
                      input_hashes=dict(methods, story_revision='2' * 64), save_required=False)
        client.request('/api/evaluations/NVDA/'+run_id, dict(base_version_id=1,
                       research_cutoff='2026-12-26T00:00:00Z', methodology_hashes=methods))
        contract = 'work-review-preflight.md'
        files.plan['input'] = files.file('research.json', research_input('NVDA'))
        files.plan.update(role=stage, contracts=[files.raw_file(contract, (files.repo/'docs'/contract).read_bytes())],
                          outputs=[dict(path=x, format='json') for x in ('a.json','h.json')])
        spec = dict(action='prepare_assignment', run_id=run_id, stage=stage, event_id='request-1',
                    expected_revision=0, report='dispatch.json', agent_id='test', dispatch=files.plan,
                    additional=[], kinds={'a.json':'output','h.json':'handoff'})
        return files, client, spec

    def test_transfer_counts_server_expanded_dependencies_before_upload(self):
        from tools.review_control import transfer
        from review_preparation import dispatch_report
        from unittest.mock import patch
        from review_recovery import MAX_FILES
        files, client, spec = self.transfer_fixture()
        run = client.get(spec['run_id'])
        run['continuation'] = dict(document=files.file('policy.json', {'policy':1}), amendments=[])
        count = len(dispatch_report(files.root, files.plan)['files'])
        spec['additional'] = [files.file(f'item-{i}.json', {'i':i}) for i in range(MAX_FILES-count-1)]
        with patch.object(client, 'get', return_value=run), patch('tools.review_control.preserve_files') as upload, \
                patch.object(client, 'update') as update:
            with self.assertRaisesRegex(ValueError, '500'):
                transfer(files.root, spec, client)
            upload.assert_not_called()
            update.assert_not_called()
            self.assertFalse((files.root/spec['report']).exists())

    def test_prepare_downloads_and_checks_adopted_files_before_reservation(self):
        from tools.review_control import transfer
        from tools.review_recovery import put_file
        import review_continuation as continuation
        files, client, spec = self.transfer_fixture()
        prefix = '/api/evaluations/NVDA/'+spec['run_id']
        raw = continuation.policy_document()
        pin = files.raw_file('adopted.md', raw)
        put_file(prefix, pin, raw, client.request)
        client.update(spec['run_id'], dict(action='adopt_recovery_policy', expected_revision=0,
                      event_id='adopt', policy_version=continuation.VERSION, document=pin, reason='Explicit'))
        spec['expected_revision'] = 1
        path = files.root / pin['path']
        path.write_bytes(b'stale policy')
        before = client.request(prefix)['evaluation']['files']
        with self.assertRaisesRegex(ValueError, 'different bytes|changed'):
            transfer(files.root, spec, client)
        self.assertEqual(path.read_bytes(), b'stale policy')
        self.assertEqual(client.request(prefix)['evaluation']['files'], before)
        self.assertEqual(client.get(spec['run_id'])['revision'], 1)
        self.assertFalse((files.root / spec['report']).exists())
        path.unlink()
        result = transfer(files.root, spec, client)
        self.assertEqual(path.read_bytes(), raw)
        self.assertIn(pin, result['contract']['dependencies'])

    def test_handoff_checks_additional_inputs_against_the_contract(self):
        self.check_changed_handoff(change_input=True)

    def test_prior_dispatch_with_matching_outputs_cannot_replace_current_plan(self):
        self.check_changed_handoff(change_input=False)

    def check_changed_handoff(self, *, change_input):
        from tools.review_control import transfer
        from review_preparation import dispatch_report, write_once
        files, client, spec = self.transfer_fixture()
        run_id, stage = spec['run_id'], spec['stage']
        old = dict(files.plan, input=files.file('prior.json', research_input('NVDA')))
        prior = write_once(files.root, 'prior-dispatch.json', dispatch_report(files.root, old))
        extra = files.raw_file('extra.txt', b'original')
        prepared = transfer(files.root, dict(spec, additional=[prior, extra]), client)
        b = prepared['contract']['binding']
        client.update(run_id, dict(action='activate', stage=stage, lease_id=b['lease_id'],
                      activation_id='abc', expected_revision=1, event_id='activate-test'))
        if change_input:
            (files.root / 'extra.txt').write_bytes(b'not the assigned file')
        handoff = dict(version='review_handoff_v1', dispatch=prepared['dispatch'] if change_input else prior,
                       outputs=[files.file('a.json', {'result':1}), files.file('h.json', {'id':1})])
        checkpoint = dict(action='checkpoint_assignment', run_id=run_id, stage=stage, event_id='request-2',
                          expected_revision=2, report='audit.json', binding=b, handoff=handoff)
        prefix = '/api/evaluations/NVDA/'+run_id
        before = client.request(prefix)['evaluation']['files']
        with self.assertRaisesRegex(ValueError, 'changed' if change_input else 'dispatch'):
            transfer(files.root, checkpoint, client)
        self.assertFalse((files.root/'audit.json').exists())
        self.assertEqual(client.request(prefix)['evaluation']['files'], before)
        self.assertEqual(client.get(run_id)['revision'], 2)
        (files.root / 'extra.txt').write_bytes(b'original')
        handoff['dispatch'] = prepared['dispatch']
        self.assertIn('manifest', transfer(files.root, checkpoint, client))

    def test_supervised_archive_protects_future_contract_names_across_upload_routes(self):
        from tools.review_run import HTTPStatusError
        files, client, spec = self.transfer_fixture()
        prefix = '/api/evaluations/NVDA/'+spec['run_id']
        name = 'economic-review.md'
        def chunk(path, raw, start=0, stop=None):
            return dict(path=path, sha256=hashlib.sha256(raw).hexdigest(), total_bytes=len(raw),
                        offset=start, content_base64=base64.b64encode(raw[start:stop]).decode())
        raw = b'incorrect policy'
        client.request(prefix+'/files', chunk(name, raw, 0, 5))
        with self.assertRaisesRegex(HTTPStatusError, 'supporting'):
            client.request(prefix+'/files-batch', dict(files=[chunk(name, raw, 5)]))
        with self.assertRaisesRegex(HTTPStatusError, 'reserved'):
            client.request(prefix+'/files', chunk(name.upper(), raw))
        with self.assertRaisesRegex(HTTPStatusError, 'reserved'):
            client.request(prefix+'/files', chunk(next(iter(capabilities()['methodology_hashes'])), raw))
        self.assertEqual(client.request(prefix)['evaluation']['files'], {})
        original = (files.repo/'docs'/name).read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        client.request(prefix+'/files-batch', dict(files=[chunk(name, original, 0, 5)]))
        self.assertTrue(client.request(prefix+'/files', chunk(name, original, 5))['complete'])

    def test_additional_file_cannot_take_a_later_role_contract_name(self):
        from tools.review_control import transfer
        files, client, spec = self.transfer_fixture()
        name = 'agentic-review-provenance.md'
        raw = (files.repo / 'docs' / name).read_bytes()
        for path, data in [(name.upper(), raw), (name, b'not the required contract')]:
            extra = files.raw_file(path, data)
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'reserved|supporting'):
                transfer(files.root, dict(spec, additional=[extra]), client)
            self.assertEqual(client.request('/api/evaluations/NVDA/'+spec['run_id'])['evaluation']['files'], {})
            self.assertFalse((files.root/spec['report']).exists())
        transfer(files.root, dict(spec, additional=[files.raw_file(name, raw)]), client)

    def test_handoff_rejects_a_different_pinned_dispatch_before_upload(self):
        from tools.review_control import transfer
        from review_preparation import dispatch_report, write_once
        files, client, spec = self.transfer_fixture()
        run_id, stage = spec['run_id'], spec['stage']
        old = dict(files.plan, outputs=[dict(path='prior.json', format='json')])
        prior = write_once(files.root, 'prior-dispatch.json', dispatch_report(files.root, old))
        prepared = transfer(files.root, dict(spec, additional=[prior]), client)
        b = prepared['contract']['binding']
        client.update(run_id, dict(action='activate', stage=stage, lease_id=b['lease_id'],
                      activation_id='abc', expected_revision=1, event_id='activate-test'))
        handoff = dict(version='review_handoff_v1', dispatch=prior,
                       outputs=[files.file('prior.json', {'prior':True}), files.file('h.json', {'id':1})])
        # A generated audit report must never stand in for the author's required output.
        checkpoint = dict(action='checkpoint_assignment', run_id=run_id, stage=stage, event_id='request-2',
                          expected_revision=2, report='a.json', binding=b, handoff=handoff)
        prefix = '/api/evaluations/NVDA/'+run_id
        before = client.request(prefix)['evaluation']['files']
        with self.assertRaisesRegex(ValueError, 'dispatch'):
            transfer(files.root, checkpoint, client)
        self.assertFalse((files.root/'a.json').exists())
        self.assertEqual(client.request(prefix)['evaluation']['files'], before)
        self.assertEqual(client.get(run_id)['revision'], 2)

    def test_dispatch_report_cannot_take_a_future_role_contract_name(self):
        from tools.review_control import transfer
        files, client, spec = self.transfer_fixture()
        with self.assertRaisesRegex(ValueError, 'reserved'):
            transfer(files.root, dict(spec, report='agentic-review-provenance.md'), client)
        self.assertEqual(client.request('/api/evaluations/NVDA/'+spec['run_id'])['evaluation']['files'], {})
        self.assertFalse((files.root/'agentic-review-provenance.md').exists())

    def test_transfer_rejects_case_collision_before_writing_any_dependency(self):
        from tools.review_control import transfer
        from tools.review_recovery import put_file
        files, client, spec = self.transfer_fixture()
        prefix = '/api/evaluations/NVDA/'+spec['run_id']
        pin = files.raw_file('EXTRA.txt', b'original')
        put_file(prefix, pin, b'original', client.request)
        before = client.request(prefix)['evaluation']['files']
        with self.assertRaisesRegex(ValueError, 'case'):
            transfer(files.root, dict(spec, additional=[files.raw_file('extra.txt', b'original')]), client)
        self.assertEqual(client.request(prefix)['evaluation']['files'], before)
        self.assertFalse((files.root/'dispatch.json').exists())

    def test_transfer_rejects_malformed_json_dependency_before_upload(self):
        from tools.review_control import transfer
        files, client, spec = self.transfer_fixture()
        bad = files.raw_file('extra.JSON', b'{"incomplete":')
        with self.assertRaises(ValueError):
            transfer(files.root, dict(spec, additional=[bad]), client)
        self.assertEqual(client.request('/api/evaluations/NVDA/'+spec['run_id'])['evaluation']['files'], {})
        self.assertFalse((files.root/'dispatch.json').exists())

    def test_transfer_rejects_peer_originals_before_upload(self):
        from tools.review_control import transfer
        files, client, spec = self.transfer_fixture()
        run_id = spec['run_id']
        result = transfer(files.root, spec, client)
        binding = result['contract']['binding']
        client.update(run_id, dict(action='activate', stage=spec['stage'], lease_id=binding['lease_id'],
                      activation_id='abc', expected_revision=1, event_id='activate-test'))
        handoff = dict(version='review_handoff_v1', dispatch=result['dispatch'],
                       outputs=[files.file('a.json', {'result':1}), files.file('h.json', {'id':'test'})])
        transfer(files.root, dict(action='checkpoint_assignment', run_id=run_id, stage=spec['stage'],
                 event_id='request-2', expected_revision=2, report='audit.json', binding=binding, handoff=handoff), client)
        prefix = '/api/evaluations/NVDA/'+run_id
        before = client.request(prefix)['evaluation']['files']
        plan = dict(files.plan, role='omission_auditor',
                    outputs=[dict(path=x, format='json') for x in ('b.json','b-handoff.json')])
        other = dict(spec, stage=plan['role'], dispatch=plan, agent_id='peer', expected_revision=3,
                     event_id='peer', report='peer.json', kinds={'b.json':'output','b-handoff.json':'handoff'})
        copy = files.raw_file('context.txt', b'{ "result": 1 }')
        with self.assertRaisesRegex(RunConflict, 'peer outputs'):
            transfer(files.root, dict(other, additional=[copy]), client)
        self.assertEqual(client.request(prefix)['evaluation']['files'], before)
        self.assertFalse((files.root/'peer.json').exists())
        self.assertIn('contract', transfer(files.root, other, client))

    def test_transfer_accepts_uppercase_json_role_input(self):
        from tools.review_control import transfer
        files, client, spec = self.transfer_fixture()
        files.plan['input'] = files.raw_file('role.JSON', (files.root/'research.json').read_bytes())
        result = transfer(files.root, spec, client)
        self.assertIn(files.plan['input'], result['contract']['dependencies'])

    def test_transfer_rejects_inconsistent_peer_before_immutable_upload(self):
        from tools.review_control import transfer
        files, client, spec = self.transfer_fixture()
        transfer(files.root, spec, client)
        before = client.request('/api/evaluations/NVDA/'+spec['run_id'])['evaluation']['files']
        plan = dict(files.plan, role='omission_auditor',
                    outputs=[dict(path=x, format='json') for x in ('b.json','b-handoff.json')])
        plan['input'] = files.file('peer-input.json', dict(research_input('NVDA'), as_of='2026-12-25'))
        other = dict(spec, stage=plan['role'], dispatch=plan, agent_id='peer', expected_revision=1,
                     event_id='peer', report='peer.json', kinds={'b.json':'output','b-handoff.json':'handoff'})
        with self.assertRaisesRegex(ValueError, 'same frozen input'):
            transfer(files.root, other, client)
        self.assertEqual(client.request('/api/evaluations/NVDA/'+spec['run_id'])['evaluation']['files'], before)
        self.assertFalse((files.root/'peer.json').exists())

    def test_roundtrip_transfer_and_recovery(self):
        from tools.review_control import transfer
        files, client, spec = self.transfer_fixture()
        stage, run_id = spec['stage'], spec['run_id']
        contract = files.plan['contracts'][0]['path']
        methods = dict(capabilities()['methodology_hashes'], research_cutoff='1' * 64)
        wrong = files.file('wrong.json', dict(symbol='OTHER', as_of='2026-12-26',
                                               source_manifest=[dict(source_id='release')]))
        with self.assertRaisesRegex(RunConflict, 'research'):
            transfer(files.root, dict(spec, dispatch=dict(files.plan, input=wrong)), client)
        self.assertEqual(client.request('/api/evaluations/NVDA/'+run_id)['evaluation']['files'], {})
        files.plan['contracts'] = [files.raw_file(contract, b'?')]
        with self.assertRaisesRegex(RunConflict, 'supporting contract'):
            transfer(files.root, spec, client)
        self.assertNotIn(contract, client.request('/api/evaluations/NVDA/'+run_id)['evaluation']['files'])
        files.plan['contracts'] = [files.raw_file(contract, (files.repo/'docs'/contract).read_bytes())]
        # The local handoff always adds one receipt to the server's 500-file bundle.
        extra = [dict(path=f'item-{i}.txt', format='text') for i in range(498)]
        oversized = dict(spec, dispatch=dict(files.plan, outputs=files.plan['outputs'] + extra),
                         kinds={**spec['kinds'], **{o['path']:'companion' for o in extra}})
        with self.assertRaisesRegex(ValueError, 'handoff report'):
            transfer(files.root, oversized, client)
        self.assertFalse((files.root / 'dispatch.json').exists())
        for changes in (dict(expected_revision=False), dict(kinds={'a.json':'handoff','h.json':'handoff'}),
                        dict(report='MANIFEST.JSON'),
                        dict(report='A.JSON'), dict(additional=[files.file('h.json', {'wrong':'input'})])):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    transfer(files.root, dict(spec, **changes), client)
                self.assertEqual(client.request('/api/evaluations/NVDA/'+run_id)['evaluation']['files'], {})
        result = transfer(files.root, spec, client)
        b = result['contract']['binding']
        self.assertEqual(b['methodology_hashes'], dict(methods, story_revision='2' * 64))
        # A waiting peer owns its output names even before its first upload.
        other = dict(spec, stage='omission_auditor', dispatch=dict(files.plan, role='omission_auditor'),
                     agent_id='peer', event_id='request-peer', expected_revision=1, report='peer.json')
        with self.assertRaises(ValueError):
            transfer(files.root, other, client)
        self.assertNotIn('peer.json', client.request('/api/evaluations/NVDA/'+run_id)['evaluation']['files'])
        with self.assertRaises(ValueError):
            transfer(files.root, spec, client)
        client.update(run_id, dict(action='activate', stage=stage, lease_id=b['lease_id'],
                      activation_id='abc', expected_revision=1, event_id='activate-test'))
        handoff = dict(version='review_handoff_v1', dispatch=result['dispatch'],
                       outputs=[files.file('a.json', {'result':1}), files.file('h.json', {'id':'test'})])
        checkpoint = dict(action='checkpoint_assignment', run_id=run_id, stage=stage, event_id='request-2',
                          expected_revision=2, report='audit.json', binding=b, handoff=handoff)
        with self.assertRaises(ValueError):
            transfer(files.root, dict(checkpoint, binding=dict(b, attempt=100)), client)
        with self.assertRaisesRegex(ValueError, 'exact current'):
            transfer(files.root, dict(checkpoint, binding=dict(b, attempt=True)), client)
        result = transfer(files.root, checkpoint, client)
        self.assertIn('manifest', result)
        recovery = client.request('/api/review-runs/'+run_id+'/recovery')['recovery']
        self.assertEqual(recovery['supervision']['assignments'][0]['next'],'validate_originals')
        self.assertEqual(recovery['supervision']['author_executions'],1)

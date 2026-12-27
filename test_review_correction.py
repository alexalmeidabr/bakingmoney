"""META r95/VF01 excerpts with synthetic sources and isolated journals only."""
import base64
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import uuid

from agentic_review_provenance import canonical_hash
from evaluation_archive import EvaluationArchive
from evidence_provenance import pack_claims
from review_correction import current, dependencies, dispatch_binding, assignment_record
from review_recovery import binding
from review_runs import ReviewRunStore, RunConflict, STAGES
from test_work_review_preflight import candidate


class CorrectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.archive = EvaluationArchive(self.root / 'archive')
        self.store = ReviewRunStore(self.root / 'ops.db', archive=self.archive, clock=lambda: 1000,
                                    unsaved_validator=lambda r: None)
        from recovery_test_support import methods
        self.pins, self.methods = methods(self.root)
        self.store.create('TEST', 1, self.pins, run_id='run', save_required=False)
        self.archive.create('TEST', 'run', 1, '2026-11-30T00:00:00Z', self.pins)
        for pin in self.methods:
            self.upload(pin['path'], (self.root / pin['path']).read_bytes())
        self.fixture = json.loads((Path(__file__).parent / 'tests/fixtures/meta_revision95_vf01.json').read_text(encoding='utf-8'))
        self.old = candidate()
        self.old['core_evidence_pack']['reporting_context']['material_facts'] += ['Unchanged context.', self.fixture['prior']]
        template = copy.deepcopy(self.old['claims'][-1])
        for i, text in enumerate(self.old['core_evidence_pack']['reporting_context']['material_facts'][1:], 1):
            self.old['claims'].append(dict(copy.deepcopy(template), path='/reporting_context/material_facts/' + str(i), text=text))
        # Match the 50/51 failure shape without treating live company facts as test evidence.
        for i in range(40):
            text = 'Unchanged isolated supporting claim ' + str(i)
            values = self.old['core_evidence_pack']['material_recent_developments']
            path = '/material_recent_developments/' + str(len(values))
            values.append(text)
            self.old['claims'].append(dict(copy.deepcopy(template), path=path, text=text))
        self.source = self.upload('original-source.txt', b'Isolated source fixture: positive YoY growth; seasonal sequential declines.')
        for name in ('evidence_assembler', 'omission_auditor'):
            r = self.event('start', stage=name, agent_id='original-' + name, input_hash='c'*64)
            self.event('complete', stage=name, lease_id=r['stages'][name]['lease_id'],
                       artifacts=[self.upload(name + '.json', {'original': name})])
        self.input_pin = self.upload('original-candidate.json', self.old)
        self.start_verifier(self.old, self.input_pin, first=True)
        report = dict(binding=binding(self.snapshot(), 'evidence_verifier'), checks=[
            copy.deepcopy(self.fixture['check']) if path == self.fixture['path'] else
            dict(path=path, status='supported', detail='Synthetic supporting claim checked.')
            for path in pack_claims(self.old['core_evidence_pack'])],
                      findings=[self.fixture['finding']])
        if getattr(self, 'legacy_binding', False):
            report['binding'].pop('methodology_hashes')
            report['binding'].update(evidence_revision=1, lifetime_execution=1)
        self.event('adopt_recovery_policy', policy_version='review_continuation_v1', reason='Explicit fixture adoption',
                   document=self.upload('continuation.md', (Path(__file__).parent/'docs/review-continuation.md').read_bytes()))
        self.event('adopt_evidence_correction', policy_version='review_evidence_correction_v1', reason='Explicit fixture adoption', coordinator_id='real-coordinator',
                   document=self.upload('correction.md', (Path(__file__).parent/'docs/evidence-correction.md').read_bytes()))
        if getattr(self, 'automatic', False):
            report['correction_requests'] = [dict(path=self.fixture['path'], finding_id=self.fixture['finding']['id'])]
        self.report_pin = self.bundle(report, 'original-report')

    def snapshot(self):
        return self.store.get('run')

    def upload(self, path, value):
        raw = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
        pin = dict(path=path, sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
        self.archive.upload('TEST', 'run', path, pin['sha256'], len(raw), 0, base64.b64encode(raw).decode())
        return pin

    def event(self, action, **kw):
        return self.store.update('run', dict(action=action, event_id=kw.pop('event_id', str(uuid.uuid4())),
            expected_revision=self.snapshot()['revision'], **kw))

    def start_verifier(self, data, pin, first=False, agent='independent-corrected-verifier'):
        from review_continuation import required_dependencies
        action = 'start' if first else 'reserve'
        r = self.event(action, stage='evidence_verifier', agent_id='original-verifier' if first else agent,
                       input_hash=canonical_hash(data))
        self.lease = r['stages']['evidence_verifier']['lease_id']
        prefix = 'original' if first else 'corrected'
        self.event('output_contract', stage='evidence_verifier', lease_id=self.lease,
            input_hashes=self.pins, dependencies=list({p['path']: p for p in
                [pin, self.source, *self.methods, *required_dependencies(r)]}.values()),
            outputs=[dict(path=prefix+'-output.json', kind='output'), dict(path=prefix+'-handoff.json', kind='handoff')])
        if not first:
            self.event('activate', stage='evidence_verifier', lease_id=self.lease, activation_id='fresh-verifier')

    def bundle(self, report, suffix):
        r = self.snapshot()
        contract = r['stages']['evidence_verifier']['output_contract']
        report_pin = self.upload(contract['outputs'][0]['path'], report)
        handoff = self.upload(contract['outputs'][1]['path'], {'original': 'synthetic complete handoff'})
        manifest = self.upload(suffix+'-bundle.json', dict(version='review_output_bundle_v1',
            binding=binding(r, 'evidence_verifier'), contract=contract, files=[report_pin, handoff]))
        self.event('output_bundle', stage='evidence_verifier', lease_id=self.lease, manifest=manifest)
        return report_pin

    def finding(self):
        return self.event('verification_finding', event_id='vf01-correction', lease_id=self.lease,
            candidate=self.input_pin, report=self.report_pin, path=self.fixture['path'],
            finding_id=self.fixture['finding']['id'], coordinator_id='real-coordinator')

    def propose(self, mode='wording', mutate=None, extra_host_stops=None):
        c = current(self.snapshot())
        proposed = copy.deepcopy(self.old)
        path = self.fixture['path']
        if mode == 'wording':
            text = self.fixture['finding']['proposed_correction_or_gap'].removeprefix('Replace opening sentence with: ')
            proposed['core_evidence_pack']['reporting_context']['material_facts'][2] = text
            next(row for row in proposed['claims'] if row['path'] == path)['text'] = text
            gap = None
        else:
            del proposed['core_evidence_pack']['reporting_context']['material_facts'][2]
            proposed['claims'] = [row for row in proposed['claims'] if row['path'] != path]
            gap = dict(id='removed-vf01', detail='Original unsupported claim retained as an explicit research gap.',
                       modeling_impact='Independently assess remaining sufficiency; no monotonic revenue assumption.')
        if mutate:
            mutate(proposed)
        pin = self.upload('proposed-candidate.json', proposed)
        m = dict(version='review_evidence_correction_candidate_v1', run_id='run', base_version_id=1,
                 input_hashes=self.pins, correction_id=c['id'], candidate=pin, mode=mode,
                 rationale='Qualify comparison basis using existing source evidence.', sources=[self.source], gap=gap)
        manifest = self.upload('candidate-amendment.json', m)
        identity = binding(self.snapshot(), 'evidence_verifier')
        stop = self.upload('original-verifier-stop.json', dict(receipt_source='host_controller', binding=identity,
            host_agent_id=identity['agent_id'], state='stopped', host_event_id='fixture-stop'))
        self.event('correction_candidate', correction_id=c['id'], manifest=manifest,
                   host_stops={'evidence_verifier': stop, **(extra_host_stops or {})})
        self.proposed, self.proposed_pin = proposed, pin
        return proposed, pin

    def verify(self, outcome='accepted', **flags):
        c = current(self.snapshot())
        self.start_verifier(self.proposed, self.proposed_pin)
        report = dict(version='review_evidence_correction_assessment_v1', binding=binding(self.snapshot(), 'evidence_verifier'),
            correction_id=c['id'], input_hash=c['new_input_hash'], outcome=outcome, material_change=False,
            contrary_evidence_removed=False, remaining_evidence_sufficient=True, affected_conclusions_supported=True,
            rationale='Independent full verification of exact wording, context, sufficiency and conclusions.',
            checks=[dict(path=path, status='supported', detail='Source context independently matched.')
                    for path in pack_claims(self.proposed['core_evidence_pack'])])
        report.update(flags)
        pin = self.bundle(report, 'corrected-report')
        return self.event('correction_verification', correction_id=c['id'], assessment=pin)

    def test_meta95_fixture_preserves_exact_failure_and_counts(self):
        self.assertEqual(self.fixture['revision'], 95)
        self.assertEqual(self.fixture['path'], '/reporting_context/material_facts/2')
        self.assertEqual(self.fixture['check']['status'], 'uncertain')
        self.assertIn('sequential', self.fixture['finding']['detail'])
        self.assertEqual(len(pack_claims(self.old['core_evidence_pack'])), 51)

    def test_wording_correction_retains_first_passes_invalidates_only_dependencies_and_history(self):
        before = self.snapshot()
        r = self.finding()
        self.assertEqual(r['presentation_status'], 'running_correcting_evidence')
        self.propose()
        r = self.snapshot()
        self.assertEqual(r['stages']['evidence_assembler'], before['stages']['evidence_assembler'])
        self.assertEqual(r['stages']['omission_auditor'], before['stages']['omission_auditor'])
        self.assertEqual(r['input_hashes'], before['input_hashes'])
        self.assertEqual(r['stages']['evidence_verifier']['execution_attempts'], 1)
        self.assertEqual(r['stage_history'][-1]['state']['output_bundle'], before['stages']['evidence_verifier']['output_bundle'])
        self.assertIn('scenario_a', current(r)['affected_stages'])
        self.assertNotIn('omission_auditor', current(r)['affected_stages'])
        r = self.verify()
        self.assertEqual(current(r)['status'], 'accepted')
        self.assertEqual(r['stages']['evidence_verifier']['execution_attempts'], 2)
        self.assertEqual(len(r['continuation']['amendments']), 0)
        self.assertTrue(any(n.get('correction', {}).get('assessment') for n in r['workflow']['nodes']))
        self.assertEqual(r['stages']['evidence_preflight']['status'], 'pending')

    def test_immaterial_removal_requires_independent_sufficiency_and_keeps_gap(self):
        self.finding(); self.propose('remove_immaterial')
        r = self.verify()
        self.assertEqual(current(r)['status'], 'accepted')
        self.assertEqual(current(r)['prior'], self.fixture['prior'])
        self.assertEqual(current(r)['gap']['id'], 'removed-vf01')

    def test_material_or_contrary_removal_and_insufficient_conclusions_are_rejected(self):
        for flag in ('material_change', 'contrary_evidence_removed', 'remaining_evidence_sufficient', 'affected_conclusions_supported'):
            with self.subTest(flag=flag):
                f = CorrectionTests(); f.setUp()
                try:
                    f.finding(); f.propose('remove_immaterial')
                    r = f.verify(**{flag: flag in {'material_change', 'contrary_evidence_removed'}})
                    self.assertEqual(current(r)['status'], 'held')
                    self.assertEqual(r['presentation_status'], 'blocked')
                    with self.assertRaises(RunConflict):
                        f.event('start', stage='evidence_preflight', agent_id='preflight', input_hash='a'*64)
                finally:
                    f.doCleanups()

    def test_independent_failure_cannot_be_self_resolved_or_freeze(self):
        self.finding(); self.propose(); r = self.verify('rejected')
        self.assertEqual(current(r)['status'], 'held')
        with self.assertRaises(RunConflict):
            self.event('resolve_blocker', blocker_id=current(r)['blocker_id'], reason='Coordinator approves', evidence=[self.report_pin])
        with self.assertRaises(RunConflict):
            self.event('invalidate', stage='evidence_verifier', worker_stopped=True, reason='Bypass')

    def test_changed_sources_or_unrelated_facts_require_broader_review(self):
        self.finding()
        with self.assertRaises(ValueError):
            self.propose(mutate=lambda p: p['source_manifest'][0].update(document_id='changed-source'))

    def test_exhausted_budget_holds_instead_of_granting_new_attempts(self):
        with self.store.connect() as con:
            r = json.loads(con.execute('SELECT data FROM work_review_runs').fetchone()[0])
            r['stages']['evidence_verifier']['execution_attempts'] = 2
            con.execute('UPDATE work_review_runs SET data=?', (json.dumps(r),))
        r = self.finding()
        self.assertEqual(current(r)['status'], 'held')
        self.assertIn('budget exhausted', current(r)['reason'])
        self.assertEqual(r['presentation_status'], 'blocked')

    def test_no_coordinator_self_verification_or_duplicate_cycle(self):
        self.finding(); self.propose()
        with self.assertRaises(RunConflict):
            self.start_verifier(self.proposed, self.proposed_pin, agent='real-coordinator')
        self.assertEqual(self.snapshot()['stages']['evidence_verifier']['execution_attempts'], 1)
        with self.assertRaises(RunConflict):
            self.finding()

    def test_explicit_verifier_request_automatically_queues_correction_on_bundle_checkpoint(self):
        f = CorrectionTests(); f.automatic = True; f.setUp()
        try:
            r = f.snapshot()
            self.assertEqual(current(r)['status'], 'queued')
            self.assertEqual(r['presentation_status'], 'running_correcting_evidence')
            self.assertEqual(current(r)['finding_id'], self.fixture['finding']['id'])
        finally:
            f.doCleanups()

    def test_preflight_cannot_complete_without_actual_complete_proof(self):
        self.finding(); self.propose(); r = self.verify()
        files = r['stages']['evidence_verifier']['output_bundle']['files']
        self.event('complete', stage='evidence_verifier', lease_id=self.lease, artifacts=files)
        r = self.event('start', stage='evidence_preflight', agent_id='system', input_hash='d'*64)
        with self.assertRaises(ValueError):
            self.event('complete', stage='evidence_preflight', lease_id=r['stages']['evidence_preflight']['lease_id'], artifacts=[self.report_pin])

    def preflight_record(self, omit_gap=False):
        from test_agent_scenario_submission import evidence_proof, refresh_evidence_verifier_input
        from evidence_provenance import validate_evidence_provenance
        r = self.snapshot(); c = current(r); pack = self.proposed['core_evidence_pack']
        proof = evidence_proof(pack)
        proof['claims'] = copy.deepcopy(self.proposed['claims'])
        proof['source_manifest'] = copy.deepcopy(self.proposed['source_manifest'])
        for index, role in enumerate(('assembler', 'omission_auditor')):
            proof['agents'][index]['output'] = copy.deepcopy(self.proposed[role])
        if c.get('accepted_removal') and not omit_gap:
            proof['lead']['gaps'].append(c['gap'])
        refresh_evidence_verifier_input(pack, proof)
        result = validate_evidence_provenance(pack, proof)
        payload = dict(core_evidence_pack=pack, evidence_provenance=proof)
        response = dict(ok=True, symbol='TEST', core_evidence_pack=pack, evidence_provenance_receipt=result)
        return payload, self.upload('preflight-'+('omit' if omit_gap else 'valid')+'.json', dict(payload=payload, response=response))

    def test_valid_preflight_and_actual_submission_boundary_preserve_exact_candidate_and_gap(self):
        from unittest.mock import patch
        import web_server
        for mode in ('wording', 'remove_immaterial'):
            with self.subTest(mode=mode):
                f = CorrectionTests(); f.setUp()
                try:
                    f.finding(); f.propose(mode); r = f.verify()
                    f.event('complete', stage='evidence_verifier', lease_id=f.lease,
                            artifacts=r['stages']['evidence_verifier']['output_bundle']['files'])
                    r = f.event('start', stage='evidence_preflight', agent_id='system', input_hash='d'*64)
                    payload, pin = f.preflight_record()
                    if mode == 'remove_immaterial':
                        _, missing = f.preflight_record(omit_gap=True)
                        with self.assertRaises(ValueError):
                            f.event('complete', stage='evidence_preflight', lease_id=r['stages']['evidence_preflight']['lease_id'], artifacts=[missing])
                    f.event('complete', stage='evidence_preflight', lease_id=r['stages']['evidence_preflight']['lease_id'], artifacts=[pin])
                    payload.update(work_review_run_id='run', base_version_id=1, dry_run=True)
                    with patch.object(web_server, 'operational_db_path', return_value=f.root/'ops.db'), \
                         patch.object(web_server, 'evaluation_archive', return_value=f.archive), \
                         patch.object(web_server, '_submit_agent_scenarios', return_value={'ok': True}) as submit:
                        self.assertEqual(web_server.submit_agent_scenarios(None, 'TEST', payload), {'ok': True})
                        context_payload = dict(payload); context_payload.pop('dry_run')
                        self.assertEqual(web_server.submit_agent_scenarios(None, 'TEST', context_payload,
                            economic_context_only=True), {'ok': True})
                        with self.assertRaises(web_server.AnalysisConflictError):
                            web_server.submit_agent_scenarios(None, 'TEST', dict(payload, core_evidence_pack=f.old['core_evidence_pack']))
                        with self.assertRaises(web_server.AnalysisConflictError):
                            web_server.submit_agent_scenarios(None, 'TEST', dict(payload, dry_run=False))
                        unbound = dict(payload); unbound.pop('work_review_run_id')
                        with self.assertRaises(web_server.AnalysisConflictError):
                            web_server.submit_agent_scenarios(None, 'TEST', unbound)
                        self.assertEqual(submit.call_count, 2)
                finally:
                    f.doCleanups()

    def test_queued_finding_holds_actual_submission_before_financial_logic(self):
        from unittest.mock import patch
        import web_server
        self.finding()
        with patch.object(web_server, 'operational_db_path', return_value=self.root/'ops.db'), \
             patch.object(web_server, 'evaluation_archive', return_value=self.archive), \
             patch.object(web_server, '_submit_agent_scenarios') as submit:
            with self.assertRaises(web_server.AnalysisConflictError):
                web_server.submit_agent_scenarios(None, 'TEST', dict(work_review_run_id='run', base_version_id=1, dry_run=True))
            submit.assert_not_called()

    def test_separate_same_verifier_infrastructure_blocker_is_not_hidden(self):
        self.finding()
        self.event('classify_blocker', stage='evidence_verifier', lease_id=self.lease,
            blocker=dict(id='transport', category='infrastructure_interruption', owner='Coordinator',
                reason='Genuine connection loss', remediation='Reconcile host', completion_criteria='Actual host status', evidence=[self.report_pin]))
        self.assertEqual(self.snapshot()['presentation_status'], 'blocked')

    def test_older_upstream_invalidation_cannot_strand_active_correction(self):
        self.finding()
        with self.assertRaises(RunConflict):
            self.event('invalidate', stage='omission_auditor', worker_stopped=True, reason='Unsafe generation change')

    def test_meta95_original_report_binding_shape_is_losslessly_compatible(self):
        f = CorrectionTests(); f.legacy_binding = True; f.setUp()
        try:
            r = f.finding(); c = current(r)
            self.assertEqual(c['original_report_binding']['evidence_revision'], 1)
            self.assertEqual(c['original_report_binding']['lifetime_execution'], 1)
            self.assertNotIn('methodology_hashes', c['original_report_binding'])
            self.assertEqual(r['input_hashes'], f.pins)
            f.propose(); r = f.verify()
            self.assertEqual(current(r)['status'], 'accepted')
        finally:
            f.doCleanups()

    def test_completed_dependent_outputs_retire_with_full_original_history(self):
        with self.store.connect() as con:
            r = json.loads(con.execute('SELECT data FROM work_review_runs').fetchone()[0])
            for name in ('variable_evidence', 'lead', 'scenario_a'):
                r['stages'][name] = dict(status='completed', attempt=1, execution_attempts=1,
                    lease_id='old-'+name, agent_id='old-author-'+name, input_hash='f'*64,
                    started_at=1000, finished_at=1000, artifacts=[self.report_pin])
            con.execute('UPDATE work_review_runs SET data=?', (json.dumps(r),))
        self.finding(); self.propose()
        r = self.snapshot()
        for name in ('variable_evidence', 'lead', 'scenario_a'):
            self.assertEqual(r['stages'][name]['status'], 'pending')
            self.assertEqual(r['stages'][name]['execution_attempts'], 1)
            prior = next(row for row in r['stage_history'] if row['stage'] == name)
            self.assertEqual(prior['state']['artifacts'], [self.report_pin])
            self.assertEqual(prior['state']['lease_id'], 'old-'+name)

    def test_total_execution_budget_also_holds_without_refill(self):
        with self.store.connect() as con:
            r = json.loads(con.execute('SELECT data FROM work_review_runs').fetchone()[0])
            r['stages']['evidence_assembler']['execution_attempts'] = 42
            con.execute('UPDATE work_review_runs SET data=?', (json.dumps(r),))
        r = self.finding()
        self.assertEqual(current(r)['status'], 'held')
        self.assertIn('Run author execution budget exhausted', current(r)['reason'])

    def test_correction_cycle_exhaustion_records_hold_and_preserves_count(self):
        self.finding()
        with self.store.connect() as con:
            r = json.loads(con.execute('SELECT data FROM work_review_runs').fetchone()[0])
            first = r['evidence_correction']['cycles'][0]
            first.update(status='accepted', finding_key='prior-finding-one')
            second = copy.deepcopy(first); second.update(id='second', finding_key='prior-finding-two')
            r['evidence_correction']['cycles'].append(second)
            con.execute('UPDATE work_review_runs SET data=?', (json.dumps(r),))
        r = self.event('verification_finding', event_id='third-exhausted', lease_id=self.lease,
            candidate=self.input_pin, report=self.report_pin, path=self.fixture['path'],
            finding_id=self.fixture['finding']['id'], coordinator_id='real-coordinator')
        self.assertEqual(len(r['evidence_correction']['cycles']), 2)
        self.assertIn('budget exhausted', r['evidence_correction']['escalation']['reason'])
        self.assertEqual(r['presentation_status'], 'blocked')

    def test_capabilities_and_mcp_expose_additive_policy_without_changing_original_hashes(self):
        from work_review_preflight import capabilities
        import bakingmoney_mcp_server as mcp
        caps = capabilities()
        self.assertIn('review_evidence_correction_v1', caps['features'])
        self.assertEqual(caps['evidence_correction']['additional_author_executions'], 0)
        p = self.snapshot()['evidence_correction']
        self.assertEqual(caps['evidence_correction']['policy_sha256'], p['document']['sha256'])
        descriptor = mcp.endpoint_tool('record_work_review_event', 'POST', '/api/review-runs/{run_id}/events')
        self.assertIn('review_evidence_correction_v1', descriptor['description'])


if __name__ == '__main__':
    unittest.main()

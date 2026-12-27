"""Recovery regressions use isolated journals, synthetic hosts and no live values."""
import copy
import json
import unittest

from agentic_review_provenance import canonical_hash
from evidence_provenance import evidence_research_input, evidence_verifier_input, validate_evidence_provenance
from review_correction import current
from review_recovery import binding
from review_runs import RunConflict
import test_review_correction as fixture
import test_review_corrector as driver_fixture


class CorrectionRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.CorrectionTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def blocker(self, id, category='host_uncertain'):
        return self.f.event('classify_blocker', stage='evidence_verifier', lease_id=self.f.lease,
            blocker=dict(id=id, category=category, owner='Coordinator', reason='Exact host or evidence needs reconciliation',
                remediation='Recover verified originals or perform full evidence review',
                completion_criteria='Genuine bound host evidence or fresh independent gates', evidence=[self.f.report_pin]))

    def stop(self, id):
        b = binding(self.f.snapshot(), 'evidence_verifier')
        return self.f.upload(id+'.json', dict(receipt_source='host_controller', binding=b,
            host_agent_id=b['agent_id'], state='stopped', host_event_id=id))

    def resolve(self, id):
        return self.f.event('resolve_blocker', blocker_id=id, reason='Actual terminal host evidence reconciled',
                            evidence=[self.stop('stopped-'+id)])

    def test_host_reconciliation_requeues_same_cycle_then_dispatches_once(self):
        self.blocker('lost-host')
        r = self.f.finding(); before = copy.deepcopy(current(r))
        counters = {name: (s['attempt'], s.get('execution_attempts', s['attempt'])) for name, s in r['stages'].items()}
        self.assertEqual(before['hold']['kind'], 'host_uncertainty')
        r = self.resolve('lost-host'); c = current(r)
        self.assertEqual(c['id'], before['id']); self.assertEqual(len(r['evidence_correction']['cycles']), 1)
        self.assertEqual(c['status'], 'queued'); self.assertEqual(c['hold_history'][0]['reason'], before['reason'])
        self.assertEqual(c['original_binding'], before['original_binding']); self.assertEqual(c['report'], before['report'])
        self.assertEqual(r['blockers'][c['blocker_id']]['status'], 'open')
        self.assertNotIn('assessment', c)
        self.assertEqual(counters, {name: (s['attempt'], s.get('execution_attempts', s['attempt'])) for name, s in r['stages'].items()})
        boundary = driver_fixture.CorrectorTests(); boundary.f = self.f
        host = driver_fixture.Host()
        from tools.review_corrector import orchestrate
        self.assertEqual(orchestrate('run', boundary.request, host)['status'], 'dispatched')
        orchestrate('run', boundary.request, host)
        self.assertEqual(len(host.calls), 1)
        self.f.propose(); r = self.f.verify()
        self.assertEqual(current(r)['status'], 'accepted')

    def test_all_host_holds_must_be_resolved_before_requeue(self):
        self.blocker('host-one'); self.blocker('host-two'); self.f.finding()
        self.assertEqual(current(self.resolve('host-one'))['status'], 'held')
        self.assertEqual(current(self.resolve('host-two'))['status'], 'queued')

    def test_host_resolution_does_not_refund_exhausted_budget(self):
        self.blocker('host'); self.f.finding()
        with self.f.store.connect() as con:
            r = json.loads(con.execute('SELECT data FROM work_review_runs').fetchone()[0])
            r['stages']['evidence_assembler']['execution_attempts'] = 42
            con.execute('UPDATE work_review_runs SET data=?', (json.dumps(r),))
        r = self.resolve('host'); c = current(r)
        self.assertEqual(c['status'], 'held'); self.assertEqual(c['hold']['kind'], 'budget')
        self.assertIn('budget exhausted', c['reason'])
        self.assertEqual(r['stages']['evidence_assembler']['execution_attempts'], 42)
        self.assertEqual(len(r['evidence_correction']['cycles']), 1)

    def test_host_resolution_never_requeues_an_independent_rejection(self):
        self.f.finding(); self.f.propose(); r = self.f.verify('rejected', remaining_evidence_sufficient=False)
        assessment = current(r)['assessment']
        self.blocker('host'); r = self.resolve('host')
        self.assertEqual(current(r)['status'], 'held'); self.assertEqual(current(r)['assessment'], assessment)

    def test_lost_recovery_ack_reconciliation_requeues_without_new_author_execution(self):
        from review_continuation import dispatch_identity
        self.blocker('transport', 'infrastructure_interruption')
        r = self.f.snapshot(); b = binding(r, 'evidence_verifier'); dispatch = dispatch_identity(b)
        self.f.event('recovery_dispatch', stage='evidence_verifier', lease_id=self.f.lease,
            dispatch_id=dispatch, claimant_id='recovery-owner', host_receipt=self.stop('recovery-stop'),
            reason='Genuine stopped host and independently read complete originals')
        r = self.f.finding()
        self.assertEqual(current(r)['hold']['kind'], 'host_uncertainty')
        ack = self.f.upload('recovered-ack.json', dict(receipt_source='host_controller', binding=b,
            dispatch_id=dispatch, status='accepted', host_event_id='original-delivery-ack', validator_host_id='recovered-host'))
        r = self.f.event('recovery_dispatch_receipt', stage='evidence_verifier', lease_id=self.f.lease,
                        dispatch_id=dispatch, host_receipt=ack)
        self.assertEqual(current(r)['status'], 'queued')
        self.assertEqual(r['stages']['evidence_verifier'].get('execution_attempts', r['stages']['evidence_verifier']['attempt']), 1)
        with self.assertRaisesRegex(ValueError, 'terminal recovery-validator'):
            self.f.propose()
        wrong_stop = self.stop('original-author-is-not-the-validator')
        with self.assertRaises(ValueError):
            self.f.propose(extra_host_stops={dispatch: wrong_stop})
        validator_stop = self.f.upload('validator-stopped.json', dict(receipt_source='host_controller', binding=b,
            dispatch_id=dispatch, host_agent_id='recovered-host', state='stopped', host_event_id='validator-terminal'))
        self.f.propose(extra_host_stops={dispatch: validator_stop})
        r = self.f.snapshot()
        self.assertEqual(current(r)['status'], 'verifying')
        self.assertEqual(r['recovery_validator_stops'][dispatch], validator_stop)

    def test_host_metadata_commits_even_when_saved_result_readiness_is_unavailable(self):
        self.blocker('host'); self.f.finding()
        validator = self.f.store.unsaved_validator
        self.f.store.unsaved_validator = None
        r = self.resolve('host')
        self.assertEqual(r['blockers']['host']['status'], 'resolved')
        self.assertEqual(current(r)['status'], 'held')
        self.assertEqual(current(r)['hold']['kind'], 'readiness')
        self.assertIn('unsaved-result reconciliation', current(r)['reason'])
        self.f.store.unsaved_validator = validator
        boundary = driver_fixture.CorrectorTests(); boundary.f = self.f
        from tools.review_corrector import orchestrate
        host = driver_fixture.Host()
        self.assertEqual(orchestrate('run', boundary.request, host)['status'], 'dispatched')
        self.assertEqual(current(self.f.snapshot())['status'], 'queued')
        self.assertEqual(len(host.calls), 1)

    def test_missing_original_archive_holds_work_without_rolling_back_host_resolution(self):
        from unittest.mock import patch
        self.blocker('host'); self.f.finding()
        with patch('review_correction._bundle_report', side_effect=ValueError('Original bundle unavailable')):
            r = self.resolve('host')
        self.assertEqual(r['blockers']['host']['status'], 'resolved')
        self.assertEqual(current(r)['hold']['kind'], 'readiness')
        counters = copy.deepcopy(r['stages'])
        r = self.f.event('resume_evidence_correction', correction_id=current(r)['id'], reason='Complete exact archive independently readable again')
        self.assertEqual(current(r)['status'], 'queued')
        for name in counters:
            self.assertEqual(r['stages'][name]['attempt'], counters[name]['attempt'])

    def test_explicit_readiness_retry_never_accepts_an_independent_rejection(self):
        self.f.finding(); self.f.propose(); r = self.f.verify('rejected')
        with self.assertRaises(RunConflict):
            self.f.event('resume_evidence_correction', correction_id=current(r)['id'], reason='Cannot self approve')

    def material_manifest(self, link=True, correction_id=None):
        c = current(self.f.snapshot())
        self.blocker('material-fact', 'evidence_amendment')
        prior = self.f.proposed['core_evidence_pack']; proposed = copy.deepcopy(prior)
        proposed['cash_flow_and_balance_sheet'][0] = 'Material cash scope requires full fresh evidence assessment.'
        prior_pin = self.f.upload('broader-prior.json', prior)
        self.material_pack = proposed
        manifest = dict(version='review_evidence_amendment_v1', run_id='run', base_version_id=1,
            input_hashes=self.f.pins, prior_pack=prior_pin, proposed_pack=self.f.upload('broader-pack.json', proposed),
            changes=[dict(path='/cash_flow_and_balance_sheet/0', prior=prior['cash_flow_and_balance_sheet'][0],
                          new=proposed['cash_flow_and_balance_sheet'][0], reason='Material factual scope', sources=[self.f.source])])
        if link:
            manifest['supersedes_correction'] = dict(correction_id=correction_id or c['id'],
                reason='Carry the rejected exact claim and conclusions through full fresh independent evidence gates')
        return self.f.upload('broader-manifest.json', manifest)

    def amend(self, manifest):
        return self.f.event('evidence_amendment', blocker_id='material-fact', manifest=manifest,
                            worker_stopped=True, reason='Broader evidence reassessment with explicit correction disposition')

    def full_fresh_evidence(self):
        from test_agent_scenario_submission import evidence_proof, refresh_evidence_verifier_input
        from review_continuation import required_dependencies
        pack = self.material_pack; proof = evidence_proof(pack)
        research = evidence_research_input(pack, proof['source_manifest'])
        candidate = None
        for index, name in enumerate(('evidence_assembler', 'omission_auditor', 'evidence_verifier')):
            candidate = evidence_verifier_input(research, pack, proof['claims'], proof['agents'][0]['output'],
                proof['agents'][1]['output'], proof['source_manifest']) if name == 'evidence_verifier' else None
            data = candidate if candidate else research
            input_pin = self.f.upload('fresh-'+name+'-input.json', data)
            r = self.f.event('reserve', stage=name, agent_id='fresh-independent-'+name, input_hash=canonical_hash(data))
            lease = r['stages'][name]['lease_id']
            outputs = [dict(path='fresh-'+name+'-output.json', kind='output'), dict(path='fresh-'+name+'-handoff.json', kind='handoff')]
            refs = {p['path']: p for p in [input_pin, self.f.source, *self.f.methods, *required_dependencies(r)]}
            self.f.event('output_contract', stage=name, lease_id=lease, input_hashes=self.f.pins,
                         dependencies=list(refs.values()), outputs=outputs)
            r = self.f.event('activate', stage=name, lease_id=lease, activation_id='fresh-'+name)
            output = dict(proof['agents'][index]['output'], binding=binding(r, name))
            files = [self.f.upload(outputs[0]['path'], output), self.f.upload(outputs[1]['path'], {'original': name})]
            bundle = self.f.upload('fresh-'+name+'-bundle.json', dict(version='review_output_bundle_v1',
                binding=binding(r, name), contract=r['stages'][name]['output_contract'], files=files))
            self.f.event('output_bundle', stage=name, lease_id=lease, manifest=bundle)
            self.f.event('complete', stage=name, lease_id=lease, artifacts=files)
            proof['agents'][index].update(output=output, run_id='fresh-independent-'+name, input_hash=canonical_hash(data))
        refresh_evidence_verifier_input(pack, proof)
        from review_correction import required_gaps
        proof['lead']['gaps'].extend(required_gaps(self.f.snapshot(), pack))
        result = validate_evidence_provenance(pack, proof)
        receipt = self.f.upload('fresh-preflight.json', dict(payload=dict(core_evidence_pack=pack, evidence_provenance=proof),
            response=dict(ok=True, symbol='TEST', core_evidence_pack=pack, evidence_provenance_receipt=result)))
        r = self.f.event('start', stage='evidence_preflight', agent_id='preflight-system', input_hash=canonical_hash(candidate))
        return self.f.event('complete', stage='evidence_preflight', lease_id=r['stages']['evidence_preflight']['lease_id'], artifacts=[receipt]), receipt

    def test_explicit_broader_amendment_carries_rejection_until_fresh_independent_preflight(self):
        self.f.finding(); self.f.propose('remove_immaterial'); r = self.f.verify('rejected', remaining_evidence_sufficient=False)
        original = copy.deepcopy(current(r)); manifest = self.material_manifest()
        r = self.amend(manifest); c = current(r)
        self.assertEqual(c['status'], 'superseded'); self.assertEqual(c['assessment'], original['assessment'])
        self.assertEqual(c['supersession']['prior_status'], 'held')
        self.assertEqual(r['blockers'][c['blocker_id']]['status'], 'amendment_started')
        self.assertEqual(r['blockers'][c['blocker_id']]['category'], 'analytical_validation')
        self.assertEqual(len(r['continuation']['amendments']), 1)
        self.assertEqual(r['stages']['evidence_verifier']['execution_attempts'], 2)
        with self.assertRaises(RunConflict):
            self.f.event('resolve_blocker', blocker_id=c['blocker_id'], reason='Cannot self approve before preflight', evidence=[manifest])
        r, receipt = self.full_fresh_evidence()
        self.assertEqual(r['stages']['evidence_verifier']['execution_attempts'], 3)
        for blocker_id in ('material-fact', c['blocker_id']):
            r = self.f.event('resolve_blocker', blocker_id=blocker_id, reason='Complete full fresh independent evidence preflight', evidence=[receipt])
            self.assertEqual(r['blockers'][blocker_id]['resolution']['amendment_id'], c['supersession']['amendment_id'])
        r = self.f.event('reserve', stage='variable_evidence', agent_id='fresh-variable-reviewer', input_hash='a'*64)
        self.assertEqual(r['stages']['variable_evidence']['status'], 'reserved')
        self.assertFalse(current(r).get('accepted_removal', False))
        from review_correction import required_gaps
        self.assertEqual(required_gaps(r, self.material_pack), [original['gap']])

    def test_broader_amendment_requires_exact_archived_correction_disposition(self):
        self.f.finding(); self.f.propose(); self.f.verify('rejected', remaining_evidence_sufficient=False)
        manifest = self.material_manifest(link=False); before = self.f.snapshot()
        with self.assertRaises(RunConflict):
            self.amend(manifest)
        after = self.f.snapshot()
        self.assertEqual(after['revision'], before['revision'])
        self.assertEqual(after['stages'], before['stages'])
        self.assertEqual(len(after['continuation']['amendments']), 0)
        self.assertEqual(current(after)['status'], 'held')

    def test_wrong_correction_id_cannot_dispose_another_finding(self):
        self.f.finding(); self.f.propose(); self.f.verify('rejected', remaining_evidence_sufficient=False)
        manifest = self.material_manifest(correction_id='unrelated-correction')
        with self.assertRaises(ValueError):
            self.amend(manifest)
        self.assertEqual(current(self.f.snapshot())['status'], 'held')

    def completed_correction(self):
        self.f.finding(); self.f.propose(); self.f.verify()
        with self.f.store.connect() as con:
            r = json.loads(con.execute('SELECT data FROM work_review_runs').fetchone()[0])
            r.update(status='completed', finished_at=1000)
            con.execute('UPDATE work_review_runs SET data=?,terminal=1', (json.dumps(r),))

    def test_completed_correction_does_not_fence_later_unbound_scenario_submission(self):
        from unittest.mock import patch
        import web_server
        self.completed_correction()
        payload = dict(mode='add_to_existing', base_version_id=2, dry_run=True)
        with patch.object(web_server, 'operational_db_path', return_value=self.f.root/'ops.db'), \
             patch.object(web_server, 'evaluation_archive', return_value=self.f.archive), \
             patch.object(web_server, '_submit_agent_scenarios', return_value={'ordinary_validation': 'reached'}) as submit:
            self.assertEqual(web_server.submit_agent_scenarios(None, 'TEST', payload), {'ordinary_validation': 'reached'})
            submit.assert_called_once()

    def test_completed_history_does_not_fence_new_unadopted_review(self):
        from review_saved_results import check_submission
        self.completed_correction()
        self.f.store.create('TEST', 2, self.f.pins, run_id='new-review', save_required=False)
        with self.f.store.connect() as con:
            self.assertIsNone(check_submission(con, 'TEST', dict(base_version_id=2, dry_run=True)))
            with self.assertRaises(RunConflict):
                check_submission(con, 'TEST', dict(work_review_run_id='run', base_version_id=1, dry_run=True))

    def test_active_correction_still_requires_matching_bound_review(self):
        from review_saved_results import check_submission
        self.f.finding()
        with self.f.store.connect() as con:
            for payload in [dict(base_version_id=1), dict(work_review_run_id='other', base_version_id=1),
                            dict(work_review_run_id='run', base_version_id=2)]:
                with self.assertRaises(RunConflict):
                    check_submission(con, 'TEST', payload)

    def test_explicit_completed_binding_and_abandonment_fence_remain_enforced(self):
        from review_saved_results import check_submission
        from review_correction import check_submission as corrected_submission
        self.completed_correction()
        with self.f.store.connect() as con:
            run = check_submission(con, 'TEST', dict(work_review_run_id='run', base_version_id=1, dry_run=True))
            self.assertEqual(run['id'], 'run')
            with self.assertRaises(RunConflict):
                corrected_submission(run, dict(dry_run=True, core_evidence_pack=self.f.old['core_evidence_pack']), self.f.archive)
            run['abandonment'] = {'replacement_run_id': 'replacement'}
            con.execute('UPDATE work_review_runs SET data=?', (json.dumps(run),))
        with self.f.store.connect() as con:
            with self.assertRaises(RunConflict):
                check_submission(con, 'TEST', dict(base_version_id=2, dry_run=True))

    def test_completed_same_base_approval_proposal_still_blocks_unbound_submission_and_save(self):
        from unittest.mock import patch
        import web_server
        self.completed_correction()
        with self.f.store.connect() as con:
            r = json.loads(con.execute('SELECT data FROM work_review_runs').fetchone()[0])
            r['review_outcome'] = 'dry_run_complete'
            con.execute('UPDATE work_review_runs SET data=?', (json.dumps(r),))
        with patch.object(web_server, 'operational_db_path', return_value=self.f.root/'ops.db'), \
             patch.object(web_server, 'evaluation_archive', return_value=self.f.archive), \
             patch.object(web_server, '_submit_agent_scenarios', return_value={'ordinary_validation': 'reached'}) as submit:
            for base in (1, '1', '01', ' 1 ', 1.0, True):
                for dry_run in (True, False):
                    with self.subTest(base=base, dry_run=dry_run), self.assertRaises(web_server.AnalysisConflictError):
                        web_server.submit_agent_scenarios(None, 'TEST', dict(base_version_id=base, dry_run=dry_run))
            submit.assert_not_called()
            for base in (2, '2'):
                self.assertEqual(web_server.submit_agent_scenarios(None, 'TEST', dict(base_version_id=base, dry_run=True)),
                                 {'ordinary_validation': 'reached'})


if __name__ == '__main__':
    unittest.main()

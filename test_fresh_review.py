"""Synthetic isolated full-route integration, with temporary valuation, operations and archive roots."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from agentic_review_provenance import canonical_hash
import fresh_inputs as inputs
import fresh_review as fresh
from fresh_validation import audit_input, translate
from review_preparation import DISPATCH_ROLES
from review_runs import ReviewRunStore, RunConflict
import test_work_supervisor as fixtures
import test_agent_scenario_submission as financial


class Fresh(unittest.TestCase):
    def setUp(self):
        h = self.h = fixtures.WorkSupervisorTests()
        h.cutoff = '2026-11-30T12:00:00Z'
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.root = h.root / 'fresh'
        h.root.mkdir()
        f = financial.AgentScenarioSubmissionTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        web = self.web = financial.web_server
        self.conn = f.conn
        for key, value in [('operational_db_path', h.root/'ops.db'), ('evaluation_archive', h.archive)]:
            p = patch.object(web, key, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        self.payload = dict(f.v2_payload(), dry_run=True, work_review_run_id='run')
        self.spec = dict(version=fresh.VERSION, administrator_id='admin', policy_sha256=fresh.metadata()['sha256'], cutoff=h.cutoff)
        self.args = dict(h.args, fresh=self.spec, full_intent=dict(
            intent='full', authorization_id='user-full', reason='Rebuild from current public information'))
        h.store = ReviewRunStore(h.root/'ops.db', lambda: h.clock, h.archive, web.validate_review_unsaved,
            web.validate_review_base, web.validate_supervised_preview, web.validate_review_readback,
            web.targeted_baseline)
        h.stage = None
        self.policy = h.put(fresh.POLICY, (Path(__file__).parent/'docs'/fresh.POLICY).read_bytes())
        self.methods = [dict(path=n, sha256=v, bytes=h.archive.get('TEST','run')['files'][n]['bytes'])
                        for n,v in h.pins.items()] + [self.policy]

    def put(self, name, obj):
        return self.h.put(name + '.json', json.dumps(obj).encode())

    def begin(self, save=False, identical=False):
        h = self.h
        if identical:
            for row in self.payload['key_variables']:
                self.conn.execute('UPDATE analysis_version_key_variables SET confidence=?,importance=? WHERE id=?',
                                  (row['confidence'], row['importance'], row['source_variable_ids'][0]))
            self.conn.commit()
        self.run = h.store.create(**dict(self.args, save_required=save))
        self.marker = fresh.marker(self.run)
        self.payload['fresh_review'] = self.marker
        self.assertEqual(self.run['supervision']['ready'], [])
        return h.apply('adopt_fresh_review', document=self.policy, version=fresh.VERSION,
                       readback_sha256=self.policy['sha256'])

    def role(self, stage, agent, obj):
        return dict(role_input=self.put(stage+'-input', obj),
                    isolation=inputs.isolation(self.run, stage, agent, canonical_hash(obj)))

    def outputs(self, stage, companion=False):
        kinds = ['output', 'companion', 'handoff'] if companion else ['output', 'handoff']
        return [dict(path=stage+'-'+k+'.json', kind=k) for k in kinds]

    def author(self, stage, agent, obj, original, companion=None):
        h = self.h
        h.stage = stage
        outputs = self.outputs(stage, companion is not None)
        r = h.apply('prepare_assignment', agent_id=agent, outputs=outputs,
                    dependencies=[h.contracts[DISPATCH_ROLES[stage]]], **self.role(stage, agent, obj))
        lease = r['stages'][stage]['lease_id']
        h.apply('activate', lease_id=lease, activation_id=stage)
        files = [self.put(stage+'-output', original), self.put(stage+'-handoff', {})]
        if companion is not None:
            files.append(self.put(stage+'-companion', companion))
        h.apply('checkpoint_assignment', files=files, lease_id=lease)
        h.apply('complete', lease_id=lease, artifacts=files)

    def finish(self, stage, doc):
        h = self.h
        h.stage = stage
        r = h.apply('start', agent_id='admin', input_hash=canonical_hash(doc))
        if stage == 'variables_preflight' and self.payload.get('economic_contract_adoption'):
            lease = r['stages'][stage]['lease_id']
            h.apply('output_contract', lease_id=lease, outputs=self.outputs(stage),
                    dependencies=self.methods+[self.put(stage+'-input', doc)])
            files = [self.put(stage+'-output', doc), self.put(stage+'-handoff', {})]
            h.apply('checkpoint_assignment', lease_id=lease, files=files)
        else:
            files = [self.put(stage, doc)]
        h.apply('complete', lease_id=r['stages'][stage]['lease_id'], artifacts=files)

    def research(self):
        from evidence_provenance import (evidence_research_input, evidence_verifier_input,
                                         validate_evidence_provenance)
        p = self.payload
        proof, pack = p['evidence_provenance'], p['core_evidence_pack']
        research = evidence_research_input(pack, proof['source_manifest'])
        first, second, verifier = proof['agents']
        candidate = evidence_verifier_input(research, pack, proof['claims'], first['output'],
                                             second['output'], proof['source_manifest'])
        for stage, author, role in [('evidence_assembler',first,research), ('omission_auditor',second,research),
                                    ('evidence_verifier',verifier,candidate)]:
            self.author(stage, author['run_id'], role, author['output'])
        self.finish('evidence_preflight', dict(
            request=dict(core_evidence_pack=pack, evidence_provenance=proof),
            response=dict(ok=True, symbol='TEST', core_evidence_pack=pack,
                          evidence_provenance_receipt=validate_evidence_provenance(pack, proof))))
        common = dict(fresh_review=self.marker, core_evidence_pack=pack)
        self.h.stage = None
        self.h.apply('fresh_discovery', agent_id='discover', **self.role('discovery', 'discover', dict(common, source_manifest=proof['source_manifest'])))
        review = p['economic_review']
        review['methodology_hashes'] = self.h.pins
        packet = p['key_variable_review_packet']
        packet.update(fresh_review=self.marker, work_review_run_id='run')
        p.update(business_model='Operating model rebuilt from public records.',
                 business_summary='Fresh operating history and opportunities.')
        base = packet['base_case']
        base.update(as_of=pack['as_of'], growth_trajectory=review['growth_trajectory'],
                    cash_reconciliation=review['cash_reconciliation'], business_model=p['business_model'],
                    business_summary=p['business_summary'], capital_requirements='Check reinvestment and operating cash.',
                    annual_base=[dict(year=i, revenue=i*200, owner_cash=i*6, diluted_shares=10,
                                      funding='Funded from owner cash.') for i in range(1,6)])
        rows = packet['key_variables']
        for i, row in enumerate(rows,1):
            row.pop('source_variable_ids')
            row['driver_id'] = 'D' + str(i)
        p['key_variables'] = [{k: row[k] for k in inputs.FINAL} for row in rows]
        self.blind = dict(common, symbol='TEST', base_version_id=1, base_case=base, variables=[
            dict({k: row[k] for k in inputs.CLAIM}, source_ids=['q3-release']) for row in rows])
        self.h.apply('fresh_candidates', agent_id='discover', document=self.put('discovery', self.blind))

    def freeze(self):
        h, p = self.h, self.payload
        proof = p['review_provenance']
        proof.update(input_hash=canonical_hash(self.blind), fresh_review=self.marker,
                     final_set_hash=canonical_hash(inputs.frozen(self.blind, p['key_variables'])))
        for author in proof['scenario_agents']:
            author['final_set_hash'] = proof['final_set_hash']
        for role, author in zip(('variable_evidence', 'variable_challenger', 'variable_impact'), proof['reviewers']):
            author.update(input_hash=proof['input_hash'], material_omissions=[],
                          omissions_and_overlap='All effects separately reviewed.')
            for row in author['records']:
                row['driver_id'] = 'D' + str(row.pop('source_variable_id'))
            self.author(role, author['run_id'], self.blind, author)
        lead = proof['lead']
        obj = dict(self.blind, reviewers=proof['reviewers'])
        lead.update(lead_id='lead', input_hash=canonical_hash(obj), final_set_hash=proof['final_set_hash'],
                    base_reconciliation='Reconciled the common funded Base.',
                    omissions_and_overlap='Separate demand and margin impacts.')
        for decision in lead['decisions']:
            decision.update(driver_id='D' + str(decision.pop('source_variable_id')), disposition='freeze')
        h.stage = 'lead'
        params = self.role('lead', 'lead', obj)
        r = h.apply('start', agent_id='lead', input_hash=lead['input_hash'], **params)
        lease = r['stages']['lead']['lease_id']
        h.apply('output_contract', lease_id=lease, outputs=self.outputs('lead'),
                dependencies=self.methods+[h.contracts[DISPATCH_ROLES['lead']], params['role_input']])
        files = [self.put('lead-output', dict(lead=lead, key_variables=p['key_variables'])),
                 self.put('lead-handoff', {})]
        h.apply('checkpoint_assignment', lease_id=lease, files=files)
        h.apply('complete', lease_id=lease, artifacts=files)
        packet = p['key_variable_review_packet']
        response = inputs.preflight(h.get(), h.archive, packet)
        self.finish('variables_preflight', dict(request=packet, response=dict(response, ok=True, symbol='TEST',
                                                                             base_version_id=1)))
        self.common = dict(core_evidence_pack=p['core_evidence_pack'], base_case=packet['base_case'],
                           fresh_review=self.marker, key_variables=p['key_variables'])

        if p.get('economic_contract_adoption'):
            self.common.update(economic_contract_adoption=p['economic_contract_adoption'],
                               asset_inventory=p['economic_review']['asset_inventory'])

    def scenarios(self):
        h, p = self.h, self.payload
        self.assertEqual(h.get()['supervision']['ready'], ['scenario_'+s for s in 'abcde'])
        for i, author in enumerate(p['review_provenance']['scenario_agents']):
            if i == 4:
                h.stage = 'scenario_validation'
                with self.assertRaises(ValueError):
                    h.apply('start', agent_id='validator', input_hash='1'*64)
            self.author('scenario_'+'abcde'[i], author['run_id'], self.common,
                        p['scenario_runs'][i], p['economic_review']['scenario_models'][i])
        h.stage = 'scenario_validation'
        r = h.apply('start', agent_id='validator', input_hash=canonical_hash(self.common))
        self.lease = r['stages'][h.stage]['lease_id']
        h.apply('output_contract', lease_id=self.lease, outputs=self.outputs('validation', True),
                dependencies=self.methods+[self.put('validation-input', self.common)])

    def audit(self):
        h, p = self.h, self.payload
        review = p['economic_review']
        challenge = review.pop('challenge')
        review.pop('context')
        body = dict(id='economic-check', kind='agent', agent_id=challenge['reviewer_id'],
                    label='Economic challenge', stage=h.stage, phase='economic_challenge',
                    input_hash=challenge['input_hash'], status='running')
        with self.assertRaisesRegex(ValueError, 'aggregate'):
            h.apply('activity', activity=body)
        context = self.web.submit_agent_scenarios(self.conn, 'TEST', p, economic_context_only=True)
        req = self.put('aggregate-request', p)
        with self.assertRaisesRegex(ValueError, 'receipt'):
            h.apply('fresh_aggregate', lease_id=self.lease, request=req, response=self.put('false-aggregate', {}))
        r = h.apply('fresh_aggregate', lease_id=self.lease, request=req, response=self.put('aggregate', context))
        audit = audit_input(p, context['economic_review_context'])
        challenge['input_hash'] = body['input_hash'] = canonical_hash(audit)
        self.assertEqual(r['fresh_aggregate']['audit_hash'], body['input_hash'])
        role = self.role('economic_challenger', body['agent_id'], audit)
        coordinator = r['stages'][h.stage]['agent_id']
        duplicate = dict(body, agent_id=coordinator)
        with self.assertRaisesRegex(RunConflict, 'distinct isolated'):
            h.apply('activity', activity=duplicate, role_input=role['role_input'],
                    isolation=inputs.isolation(r, 'economic_challenger', coordinator, body['input_hash']))
        h.apply('activity', activity=body, **role)
        aid = body['id']
        h.apply('output_contract', activity_id=aid, lease_id=aid, outputs=self.outputs('audit'),
                dependencies=self.methods+[role['role_input'], h.contracts['economic-review.md']])
        files = [self.put('audit-output', challenge), self.put('audit-handoff', {})]
        h.apply('checkpoint_assignment', activity_id=aid, lease_id=aid, files=files)
        h.apply('activity', activity=dict(body, status='completed', artifacts=files))
        p['economic_review'] = dict(audit, challenge=challenge)
        with self.assertRaisesRegex(ValueError, 'sealed'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', p)
        adjudication = dict(fresh_review=self.marker, lead_id='lead', audit_hash=body['input_hash'],
                            challenge_hash=canonical_hash(challenge), finding_ids=[f['id'] for f in challenge['findings']],
                            unresolved=False, resolution='Evidence supports the quantified risks.')
        request = self.put('seal-request', p)
        with self.assertRaisesRegex(ValueError, 'adjudication'):
            h.apply('fresh_seal', lease_id=self.lease, request=request,
                    adjudication=self.put('bad-findings', dict(adjudication, unresolved=True)))
        r = h.apply('fresh_seal', lease_id=self.lease, request=request, adjudication=self.put('adjudication', adjudication))
        self.mapping = dict(fresh_review=self.marker, seal_id=r['fresh_seal']['id'], late_omission=False, retired=[],
                            links=[dict(driver_id='D'+str(i), predecessor_ids=[i],
                                        reason='Same independently assessed outcome.') for i in range(1,7)])

    def reconcile(self):
        h, p = self.h, self.payload
        with self.assertRaisesRegex(ValueError, 'Map all'):
            h.apply('fresh_lineage', lease_id=self.lease,
                    document=self.put('bad-mapping', dict(self.mapping, links=self.mapping['links'][1:])))
        h.apply('fresh_lineage', lease_id=self.lease, document=self.put('mapping', self.mapping))
        p['fresh_lineage'] = self.mapping
        with self.assertRaisesRegex(ValueError, 'sealed'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(p, final_base_reconciliation={'consistent':False}))
        with self.assertRaisesRegex(ValueError, 'sealed'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(p, fresh_lineage=dict(self.mapping, links=[])))
        self.preview = self.web.submit_agent_scenarios(self.conn, 'TEST', p)
        req, resp = self.put('validation-output', p), self.put('validation-companion', dict(self.preview, ok=True))
        files = [req, resp, self.put('validation-handoff', {})]
        h.apply('checkpoint_assignment', lease_id=self.lease, files=files)
        return h.apply('complete', lease_id=self.lease, artifacts=files, proposal=dict(request=req, preview=resp))

    def test_identical(self):
        self.begin(identical=True)
        self.research()
        self.freeze()
        self.scenarios()
        self.audit()
        r = self.reconcile()
        self.assertEqual(r['review_outcome'], 'dry_run_complete')
        self.assertEqual(self.preview['run_count'], 5)
        from review_saved_results import check_submission
        with self.h.store.connect() as database:
            for intent, mode in [('overlay', 'add_to_existing'), ('saved_variables', 'new_version')]:
                separate = dict(base_version_id=1, mode=mode, dry_run=True,
                                scenario_only_intent=dict(intent=intent, authorization_id='user-scenarios'))
                self.assertIsNone(check_submission(database, 'TEST', separate))
                for wrong in [dict(key_variables=[]), dict(fresh_review=self.marker),
                              dict(fresh_lineage={}), dict(work_review_run_id='run'),
                              dict(scenario_only_intent=dict(intent=intent, authorization_id='user-full'))]:
                    with self.assertRaises(RunConflict):
                        check_submission(database, 'TEST', dict(separate, **wrong))
        self.assertEqual([x['dispositions'] for x in r['fresh_lineage']['dispositions']], [['retained']]*6)
        with self.assertRaises(ValueError):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))


    def test_adopted_economic_assets(self):
        from economic_assets_test_support import upgrade
        from economic_contract_compatibility import marker, required_dependencies
        self.begin()
        run = self.h.adopt_after_proposal()
        self.methods.extend(required_dependencies(run))
        self.payload = dict(upgrade(self.payload, self.conn), economic_contract_adoption=marker(run),
                            work_review_run_id='run', fresh_review=self.marker, dry_run=True)
        self.research()
        self.freeze()
        self.scenarios()
        self.audit()
        self.reconcile()
        self.assertEqual(self.preview['economic_review_receipt']['version'], 'economic_review_v2')

    def test_real_preparation_report_and_isolation(self):
        from test_review_handoffs import DispatchTests
        from work_review_preflight import FEATURES, capabilities
        from work_supervisor import review_document_hashes
        r = self.begin()
        self.assertIn(self.policy['sha256'], review_document_hashes(r))
        h = self.h
        h.stage = 'evidence_assembler'
        files = DispatchTests()
        files.setUp()
        self.addCleanup(files.doCleanups)
        required = {k:v for k,v in capabilities().items() if k in ('capabilities_version', 'economic_review_version',
                     'policy_version', 'candidate_preflight_version', 'methodology_hashes')}
        required['required_features'] = [*FEATURES, fresh.VERSION]
        role = financial.evidence_research_input(self.payload['core_evidence_pack'],
                                                self.payload['evidence_provenance']['source_manifest'])
        contracts = [files.raw_file(n, (files.repo/'docs'/n).read_bytes())
                     for n in ('work-review-preflight.md', fresh.POLICY)]
        files.plan.update(run_id='run', role=h.stage, requirements=files.file('fresh-required.json', required),
            input=files.file('inventory.json', role), contracts=contracts,
            outputs=[dict(path=k+'.json',format='json') for k in ('answer','handoff')])
        report = files.dispatch()
        pins = [h.put(pin['path'],(files.root/pin['path']).read_bytes()) for pin in report['files']]
        kwargs = dict(h.prepare(), role_input=files.plan['input'],
                      isolation=inputs.isolation(r, h.stage, 'worker', canonical_hash(role)))
        original = self.put('dispatch-original', report)
        for outputs in ([None], [{}]):
            with self.subTest(outputs=outputs), self.assertRaises(ValueError):
                h.store.update('run', dict(kwargs, dispatch=original, dependencies=pins+[original], outputs=outputs))
        for bad in (True,False):
            dispatch = self.put('dispatch-'+str(bad), dict(report, earlier_target=1) if bad else report)
            params = dict(kwargs, dispatch=dispatch, dependencies=pins+[dispatch])
            if bad:
                with self.assertRaisesRegex(RunConflict, 'Dispatch report'):
                    h.store.update('run', params)
            else:
                result = h.store.update('run', params)
                self.assertEqual(result['stages'][h.stage]['status'],'reserved')

    def test_excluded_original_and_complex_lineage_survive_readback(self):
        from economic_review_test_support import build_review
        p = self.payload
        p['scenario_runs'][-1] = financial.run(90)
        p['review_provenance']['scenario_agents'][-1]['raw_response'] = json.dumps(p['scenario_runs'][-1])
        p['economic_review'] = build_review(p)
        self.begin(save=True)
        self.research()
        self.freeze()
        self.scenarios()
        self.audit()
        for row, ids in zip(self.mapping['links'], ([1], [1], [2,3], [], [4], [6]), strict=True):
            row.update(predecessor_ids=ids, reason='Synthetic separation of overlapping funded outcomes.')
        self.mapping['retired'] = [dict(predecessor_id=5, reason='Mechanism no longer material in synthetic model.')]
        r = self.reconcile()
        self.assertEqual(self.preview['outlier_pass_indices'], [5])
        self.assertEqual(self.preview['retained_run_count'], 4)
        self.assertEqual(len(self.preview['economic_review_receipt']['model_hashes']), 5)
        self.assertEqual([x['dispositions'] for x in self.preview['fresh_receipt']['dispositions']],
                         [['split'], ['split'], ['merged'], ['added'], ['revised'], ['retained']])
        self.publish(r)

    def test_publication_requires_exact_approval_and_replay(self):
        self.begin(save=True)
        self.research()
        self.freeze()
        self.scenarios()
        self.audit()
        self.publish(self.reconcile())

    def publish(self, run):
        publish = dict(self.payload, dry_run=False)
        with self.assertRaises(ValueError):
            self.web.submit_agent_scenarios(self.conn, 'TEST', publish)
        h = self.h
        proposal = run['stages']['scenario_validation']['proposal']
        run = h.approve_and_start(proposal['id'])
        with self.assertRaises(ValueError):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(publish, business_model='Changed'))
        saved = self.web.submit_agent_scenarios(self.conn, 'TEST', publish)
        replay = self.web.submit_agent_scenarios(self.conn, 'TEST', publish)
        self.assertEqual(saved['version_id'], replay['version_id'])
        receipt = dict(saved_version_id=saved['version_id'], submission_hash=saved['submission_hash'],
                       artifacts=[self.put('commit', saved)])
        h.apply('complete', lease_id=run['stages']['save']['lease_id'], **receipt)
        h.finish_readback(receipt)
        self.assertEqual(h.get()['status'], 'completed')

    def test_late_omission_is_durable(self):
        self.begin()
        self.research()
        self.freeze()
        self.scenarios()
        self.audit()
        h = self.h
        late = self.put('omission', dict(seal_id=self.mapping['seal_id'], omission='Operating lease understated.',
                                         evidence='Revised maturity table in filing.'))
        r = h.apply('fresh_omission', document=late)
        self.assertIn('governed', r['routing']['next_step'])
        with self.assertRaisesRegex(ValueError, 'governed'):
            h.apply('fresh_lineage', lease_id=self.lease, document=self.put('mapping', self.mapping))
        with self.assertRaises(ValueError):
            h.apply('invalidate', reason='Retune because old price differs', new_input_hash='1'*64)
        self.assertIsNotNone(h.get()['fresh_seal'])

    def test_late_omission_blocks_previously_approved_publication(self):
        self.begin(save=True)
        self.research()
        self.freeze()
        self.scenarios()
        self.audit()
        h = self.h
        proposal = self.reconcile()['stages']['scenario_validation']['proposal']
        h.approve_and_start(proposal['id'])
        late = self.put('late-after-approval', dict(seal_id=self.mapping['seal_id'],
            omission='Operating lease understated.', evidence='Revised maturity table in filing.'))
        h.apply('fresh_omission', document=late)
        with self.assertRaisesRegex(ValueError, 'governed'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', dict(self.payload, dry_run=False))

    def test_adopted_metadata_cannot_carry_prior_judgment(self):
        import economic_contract_compatibility as ec
        self.begin()
        h = self.h
        doc = h.put('economic-policy.md', ec.policy_bytes())
        manifest = dict(version=ec.FEATURE, run_id='run', base_version_id=1,
                        input_hashes=h.get()['input_hashes'], from_version=ec.VERSION, to_version=ec.ASSET_VERSION,
                        document=doc, reason='Saved target of $120 and prior rating of Strong Buy',
                        revalidation_stages=list(ec.REVALIDATE))
        with self.assertRaisesRegex(RunConflict, 'Historical'):
            h.apply('adopt_economic_contract', manifest=self.put('leak-adoption', manifest))
        self.assertNotIn('economic_contract', h.get())
        h.adopt_after_proposal()

    def test_aggregate_requires_auditable_models_before_commit(self):
        self.begin()
        self.research()
        self.freeze()
        self.scenarios()
        p = deepcopy(self.payload)
        for key in ('challenge', 'context'):
            p['economic_review'].pop(key)
        context = self.web.submit_agent_scenarios(self.conn, 'TEST', p, economic_context_only=True)
        response = self.put('context-receipt', context)
        missing = deepcopy(p)
        missing.pop('business_summary')
        missing['key_variable_review_packet']['base_case']['business_summary'] = None
        with self.assertRaisesRegex(ValueError, 'business description'):
            self.web.submit_agent_scenarios(self.conn, 'TEST', missing, economic_context_only=True)
        for i, patch in enumerate([dict(base_anchor_run_id='unrecognized-model'),
                                   dict(forecast_rationales=[]), dict(units='inconsistent')]):
            wrong = dict(p, economic_review=dict(p['economic_review'], **patch))
            with self.subTest(patch=patch), self.assertRaisesRegex(ValueError, 'economic_review'):
                self.h.apply('fresh_aggregate', lease_id=self.lease, request=self.put(f'wrong-{i}', wrong),
                             response=response)
        self.assertNotIn('fresh_aggregate', self.h.get())
        self.audit()

    def test_discovery_rejects_unusable_history_and_inconsistent_base(self):
        self.begin()
        self.research()
        snapshot = fresh.current(self.h.store, self.h.get())
        manifest = self.payload['evidence_provenance']['source_manifest']
        for field in ('growth_trajectory', 'cash_reconciliation', 'metrics', 'annual_base',
                      'shares', 'profit', 'revenue'):
            bad = deepcopy(self.blind)
            if field == 'annual_base':
                bad['base_case'][field][-1]['owner_cash'] += 10
            elif field in ('shares', 'profit', 'revenue'):
                bad['base_case']['metrics'][field]['unit'] = {
                    'shares':'shares', 'profit':'EUR million', 'revenue':'USD billion'}[field]
            else:
                bad['base_case'][field] = {'placeholder': True}
            with self.subTest(field=field), self.assertRaises(ValueError):
                inputs.candidates(self.h.get(), bad, snapshot, manifest)

    def test_pending_phase_cannot_skip_lineage_on_partial_update(self):
        self.begin()
        h = self.h
        h.stage = 'scenario_validation'
        pending = dict(id='preview-task', kind='system', status='pending', label='Preview',
                       stage=h.stage, phase='final_dry_run')
        h.apply('activity', activity=pending)
        with self.assertRaisesRegex(RunConflict, 'lineage'):
            h.apply('activity', activity=dict(id=pending['id'], status='running'))

    def test_amendment_preserves_originals_and_retires_dependent_discovery(self):
        import review_continuation as continuation
        self.begin()
        h = self.h
        h.apply('adopt_recovery_policy', policy_version=continuation.VERSION, reason='Adopt continuation',
                document=h.put('continuation.md', continuation.policy_document()))
        self.research()
        original = h.get()
        h.stage = 'evidence_preflight'
        h.apply('invalidate', reason='Recheck evidence after a new factual finding')
        event, manifest, _ = h.amendment_request(self.blind)
        updated = h.store.update('run', event)
        self.assertNotIn('fresh_candidates', updated)
        self.assertNotIn('fresh_discovery', updated)
        self.assertEqual(updated['fresh_contexts'], original['fresh_contexts'])
        self.assertIn(original['fresh_candidates']['artifacts'][0], list(fresh.originals(updated)))
        self.assertEqual(updated['fresh_discovery_history'][0]['event_id'], event['event_id'])
        self.assertEqual(updated['supervision']['author_executions'], original['supervision']['author_executions'])

    def test_audit_cannot_start_after_parent_hold(self):
        self.begin()
        self.research()
        self.freeze()
        self.scenarios()
        h, p = self.h, self.payload
        review = p['economic_review']
        for field in ('challenge', 'context'):
            review.pop(field)
        actual = self.web.submit_agent_scenarios(self.conn, 'TEST', p, economic_context_only=True)
        h.apply('fresh_aggregate', lease_id=self.lease, request=self.put('request', p),
                response=self.put('context', actual))
        h.apply('block', lease_id=self.lease, message='New material issue identified.',
                failure_kind='analytical_validation')
        audit = audit_input(p, actual['economic_review_context'])
        body = dict(id='economic-check', kind='agent', agent_id='auditor', label='Economic challenge',
                    stage=h.stage, phase='economic_challenge', status='running', input_hash=canonical_hash(audit))
        with self.assertRaisesRegex(RunConflict, 'aggregate'):
            h.apply('activity', activity=body, **self.role('economic_challenger', 'auditor', audit))
        self.assertNotIn('auditor', h.get()['fresh_contexts'])

    def test_isolation_and_admission(self):
        from work_review_preflight import check_startup, capabilities
        deployed = capabilities()
        requirements = dict(deployed, required_features=[fresh.VERSION])
        self.assertEqual(check_startup(deployed, requirements)['status'], 'compatible')
        for change in (dict(fresh_review={}), dict(features=[]), dict(work_supervisor={}),
                       dict(features=[fresh.VERSION]), dict(work_supervisor=None)):
            with self.assertRaises(ValueError):
                check_startup(dict(deployed, **change), requirements)
        h = self.h
        for change in (dict(full_intent=None), dict(supervised=False), dict(fresh=dict(self.spec, version='old'))):
            with self.assertRaises(ValueError):
                h.store.create(**dict(self.args, **change))
        self.begin()
        self.assertNotIn('Material five-year driver', json.dumps(h.get()))
        self.assertEqual(h.store.create(**self.args)['id'], 'run')
        with self.assertRaises(ValueError):
            h.store.create(**dict(self.args, fresh=None))
        h.stage = 'evidence_assembler'
        research = financial.evidence_research_input(self.payload['core_evidence_pack'],
                                                     self.payload['evidence_provenance']['source_manifest'])
        extra = self.put('notes', dict(attachments=[dict(old_target=100)]))
        params = dict(h.prepare(), **self.role(h.stage, 'worker', research))
        for key in ('inherited_context', 'memory', 'prior_files', 'attachments', 'private_tools'):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'isolation'):
                h.store.update('run', dict(params, isolation=dict(params['isolation'], **{key:True})))
        with self.assertRaisesRegex(ValueError, 'attachment'):
            h.store.update('run', dict(params, dependencies=params['dependencies']+[extra]))
        for i, bad in enumerate([{'priorDriver':'old'}, {'source_variable_ids':[1]}, {'tools':[{'toolOutput':'rating'}]},
                                 {'notes':'Material five-year driver 2'}, {'notes':'Saved target of $120'},
                                 {'data':[{'attachments':[]}]}, {'data':{'rating':'Buy'}}, {'savedTarget':32},
                                 {'text':json.dumps({'nested':{'savedTarget':89, 'priorDriver':'old'}})},
                                 {'text':json.dumps([{'history':json.dumps({'sourceVariableId':4})}])},
                                 {'notes':'Filing summary. Snapshot: {"savedTarget":88}.'},
                                 {'text':r'Note: {"prior\u0044river":"An earlier assumption"}.'},
                                 {'previous_scenarios':[]}, {'prior_valuation':82}, {'old_recommendation':'Buy'}]):
            obj = deepcopy(research)
            obj['source_manifest'][0]['extra'] = bad
            pin = self.put(f'leak{i}', obj)
            declaration = inputs.isolation(self.run, h.stage, 'worker', canonical_hash(obj))
            with self.subTest(i=i), self.assertRaises(RunConflict):
                h.store.update('run', dict(params, role_input=pin, isolation=declaration))
        self.assertEqual(h.get()['stages'][h.stage]['attempt'], 0)
        with self.assertRaisesRegex(ValueError, 'distinct isolated'):
            h.store.update('run', dict(params, agent_id='admin'))
        reserved = h.store.update('run', params)
        with self.assertRaisesRegex(ValueError, 'handoff'):
            h.apply('activity', activity=dict(id='extra', kind='agent', status='running', stage=h.stage,
                    agent_id='worker', label='Independent discovery', input_hash=canonical_hash(research),
                    inputs=[dict(node_id='other', artifacts=[extra])]))
        self.conn.execute('UPDATE analysis_version_key_variables SET confidence=7 WHERE id=1')
        self.conn.commit()
        self.assertIn('changed', h.get()['routing']['next_step'])
        with self.assertRaisesRegex(ValueError, 'changed'):
            h.apply('activate', lease_id=reserved['stages'][h.stage]['lease_id'], activation_id='one')

    def test_review_coverage_and_no_predispatch_leak(self):
        self.begin()
        self.research()
        h = self.h
        with self.assertRaises(ValueError):
            h.apply('fresh_lineage', document=self.put('early', {}))
        h.stage = 'variable_evidence'
        other = deepcopy(self.blind)
        other['variables'] = other['variables'][1:]
        with self.assertRaisesRegex(ValueError, 'candidate'):
            h.apply('prepare_assignment', agent_id='test', role_input=self.put('partial', other),
                    isolation=inputs.isolation(self.run, h.stage, 'test', canonical_hash(other)))
        self.freeze()
        h.stage = 'scenario_a'
        changed = deepcopy(self.common)
        changed['key_variables'][0]['confidence'] += .1
        with self.assertRaisesRegex(ValueError, 'preflight'):
            h.apply('prepare_assignment', agent_id='new', outputs=self.outputs('scenario', True),
                    dependencies=[h.contracts['economic-review.md']], **self.role(h.stage, 'new', changed))
        leaked = deepcopy(self.payload['key_variable_review_packet'])
        leaked['key_variables'][0]['review']['saved_target'] = 57.0
        with self.assertRaisesRegex(RunConflict, 'historical'):
            inputs.preflight(h.get(), h.archive, leaked)
        bad = deepcopy(self.payload['key_variable_review_packet'])
        bad['key_variables'][0]['source_variable_ids'] = []
        with self.assertRaises(ValueError):
            inputs.preflight(h.get(), h.archive, bad)
        self.assertEqual(h.get()['stages']['scenario_a']['attempt'], 0)


class Lineage(unittest.TestCase):
    def test_private_draft_review_preserves_material_omissions(self):
        from review_drafts import author_check, feedback
        stage = 'variable_evidence'
        contract = dict(binding=dict(stage=stage, agent_id='reviewer', input_hash='1'*64),
                        role_input=dict(path='input.json'),
                        documents={'input.json':json.dumps(dict(fresh_review={}, variables=[dict(driver_id='D1')]))},
                        outputs=[dict(path='review.json', kind='output'), dict(path='handoff.json', kind='handoff')])
        checker = author_check(contract, [dict(path=p['path'], format='json') for p in contract['outputs']])
        record = dict(role='evidence', run_id='reviewer', input_hash='1'*64, blind_first_pass=True,
                      omissions_and_overlap='A material omission requires independent review.',
                      material_omissions=['A funding obligation is missing.'])
        for handoff in ['{}', 'malformed']:
            files = {'review.json':json.dumps(record), 'handoff.json':handoff}
            result = feedback(checker, json.dumps(files), 2)
            self.assertEqual((result['status'], result['remaining']), ('preserve_objection', 0))

    def test_recovery_requires_unused_context_across_roles_and_attempts(self):
        digest = '2'*64
        run = dict(fresh_id='a'*64, fresh={'administrator_id':'admin'}, fresh_contexts={'worker':{}},
                   research_claims={'pair':{'thread':'research'}}, evidence_correction={'coordinator_id':'corrector'},
                   stages={'lead':{'input_hash':digest, 'agent_id':'lead'}},
                   recovery_dispatches={'earlier':{'claimant_id':'validator'}},
                   activities={'task':{'agent_id':'coord'}}, stage_history=[{'state':{'agent_id':'old'}}])
        for agent in ('admin', 'worker', 'research', 'corrector', 'validator', 'lead', 'coord', 'old'):
            event = dict(action='recovery_dispatch', stage='lead', claimant_id=agent,
                         isolation=inputs.isolation(run, 'recovery_validator', agent, digest))
            with self.subTest(agent=agent), self.assertRaisesRegex(RunConflict, 'isolated context'):
                fresh.guard(None, run, event)

    def test_isolated_recovery_confirmation(self):
        from tools.review_orchestrator import confirm_isolation
        run = dict(fresh_id='a'*64)
        digest = '2'*64
        declaration = inputs.isolation(run, 'recovery_validator', 'independent', digest)
        with self.assertRaises(ValueError):
            confirm_isolation(object(), run, 'recovery_validator', digest)
        from unittest.mock import Mock
        host = Mock()
        host.confirm_isolation.return_value = dict(declaration, inherited_context=True)
        with self.assertRaises(ValueError):
            confirm_isolation(host, run, 'recovery_validator', digest)
        host.confirm_isolation.return_value = declaration
        self.assertEqual(confirm_isolation(host, run, 'recovery_validator', digest), declaration)

    def test_linked_objection_blocks_recovery_and_publication(self):
        from review_recovery import operational_hold
        from work_supervisor import global_hold
        run = dict(fresh=True, supervisor_version='work_supervisor_v1', fresh_policy=True,
                   fresh_candidates=True, status='running', activities={'linked':dict(
                        status='completed', failure={'kind':'analytical_validation'})})
        self.assertIn('objection', global_hold(run))
        self.assertEqual(operational_hold(run), 'reconcile_fresh_review')

    def test_nested_saved_claim_is_not_a_candidate(self):
        claim = dict(driver_id='D1', variable_text='Previously stored original text',
                     variable_type='Bullish', driver_category='Core Driver', source_ids=['release'])
        with self.assertRaises(ValueError):
            inputs.screen(dict(base_case=dict(notes=[claim])), dict(variables=[claim]), candidate_text=True)


    def test_split_merge_add_retire_and_unknown(self):
        prior = {i:dict(variable_text='Driver '+str(i), variable_type='Bullish',
                        driver_category='Core Driver', confidence=6, importance=8) for i in range(1,7)}
        rows = [dict(prior[i], driver_id='D'+str(i)) for i in prior]
        link = lambda i, ids: dict(driver_id='D'+str(i), predecessor_ids=ids, reason='Detailed economic explanation')
        mapping = dict(links=[link(i, ids) for i,ids in enumerate(([1], [1], [2,3], [], [4], [6]),1)],
                       retired=[dict(predecessor_id=5, reason='No longer material to revenue.')])
        originals = deepcopy(rows)
        stored, removed, types = translate(rows, mapping, prior)
        self.assertEqual(rows, originals)
        self.assertEqual(removed[0]['source_variable_id'],5)
        self.assertEqual([x['dispositions'] for x in types],
                         [['split'], ['split'], ['merged'], ['added'], ['revised'], ['retained']])
        for bad in (dict(retired=[]), dict(retired=mapping['retired']*2),
                    dict(retired=[dict(predecessor_id=1, reason='Conflicts with earlier link.')]),
                    *(dict(links=[broken]+mapping['links'][1:]) for broken in
                      [link(1,[True]), link(1,[1.0]),link(1,[1,1]),link(1,[99]),link(2,[1]),dict(link(1,[1]), reason='')])):
            with self.assertRaises(ValueError):
                translate(rows,dict(mapping,**bad),prior)

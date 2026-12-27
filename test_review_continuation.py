"""Synthetic late-discovery cases: no production company data or model calls."""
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
from review_runs import ReviewRunStore, RunConflict, STAGES
from test_agent_scenario_submission import evidence_pack


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.archive = EvaluationArchive(self.root / 'archive')
        self.store = ReviewRunStore(self.root / 'ops.db', archive=self.archive, clock=lambda: 1000,
            unsaved_validator=lambda run: None)  # Synthetic operations-only fixture: no valuations.
        import recovery_test_support as support
        self.pins, self.method_refs = support.methods(self.root)
        self.pins['research_cutoff'] = 'b' * 64
        self.store.create('TEST', 1, self.pins, run_id='run', save_required=False)
        self.archive.create('TEST', 'run', 1, '2026-11-30T00:00:00Z', self.pins)
        for pin in self.method_refs: self.upload(pin['path'], (self.root / pin['path']).read_bytes())

    def upload(self, path, value):
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        pin = dict(path=path, sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
        self.archive.upload('TEST', 'run', path, pin['sha256'], len(raw), 0,
                            base64.b64encode(raw).decode())
        return pin

    def event(self, action, **kw):
        run = self.store.get('run')
        return self.store.update('run', dict(action=action, event_id=str(uuid.uuid4()),
                                             expected_revision=run['revision'], **kw))

    def adopt(self):
        path = Path(__file__).parent / 'docs' / 'review-continuation.md'
        self.policy = self.upload('continuation-policy.md', path.read_bytes())
        return self.event('adopt_recovery_policy', policy_version='review_continuation_v1',
                          document=self.policy, reason='Explicitly adopt bounded operational continuation')

    def start(self, stage):
        return self.event('start', stage=stage, agent_id='host-' + stage, input_hash='c'*64)

    def complete(self, stage):
        run = self.start(stage)
        return self.event('complete', stage=stage, lease_id=run['stages'][stage]['lease_id'],
                          artifacts=[self.upload(stage + '.json', {'original': stage})])

    def late_fixture(self):
        for stage in STAGES:
            if stage == 'lead': break
            if stage == 'evidence_verifier':
                run = self.start(stage)
                self.event('fail', stage=stage, lease_id=run['stages'][stage]['lease_id'],
                           message='First pass failed analytical validation', failure_kind='analytical_validation')
                self.event('retry', stage=stage, worker_stopped=True, reason='Correct specific findings')
            self.complete(stage)
        # Synthetic prior contract: anchor to actual old verifier input, not a
        # conveniently supplied unrelated pack. Real contract validation is tested
        # by the adjacent HTTP/archive suites.
        self.old = evidence_pack()
        self.old_pin = self.upload('prior-pack.json', self.old)
        self.candidate_pin = self.upload('old-verifier-input.json', {'core_evidence_pack': self.old})
        with self.store.connect() as c:
            raw = json.loads(c.execute('SELECT data FROM work_review_runs').fetchone()[0])
            raw['stages']['evidence_verifier']['input_hash'] = canonical_hash({'core_evidence_pack': self.old})
            from review_recovery import contract
            raw['stages']['evidence_verifier']['output_contract'] = contract(raw, 'evidence_verifier',
                [self.candidate_pin,*self.method_refs],
                [dict(path='evidence_verifier.json',kind='output'),dict(path='old-verifier-handoff.json',kind='handoff')])
            c.execute('UPDATE work_review_runs SET data=?', (json.dumps(raw),))
        run = self.start('lead')
        self.lead_lease = run['stages']['lead']['lease_id']
        self.adopt()
        self.classify('late-fact', 'evidence_amendment')
        self.classify('sotp', 'unsupported_contract')
        self.classify('funding', 'analytical_validation')

    def classify(self, id, category):
        return self.event('classify_blocker', stage='lead', lease_id=self.lead_lease,
            blocker=dict(id=id, category=category, owner='Lead coordinator', reason='Material unresolved finding',
                         remediation='Resolve with source-backed amendment or supported contract',
                         completion_criteria='Matching independent validation of exact revised inputs',
                         evidence=[self.old_pin]))

    def amendment(self, suffix='1'):
        proposed = copy.deepcopy(self.old)
        proposed['cash_flow_and_balance_sheet'][0] = 'Cash includes advance lease payments.' + suffix
        new = self.upload('proposed-pack-' + suffix + '.json', proposed)
        source = self.upload('lease-footnote-' + suffix + '.txt', b'Synthetic primary footnote')
        manifest = self.upload('amendment-' + suffix + '.json', dict(
            version='review_evidence_amendment_v1', run_id='run', base_version_id=1,
            input_hashes=self.pins, prior_pack=self.old_pin, proposed_pack=new,
            changes=[dict(path='/cash_flow_and_balance_sheet/0', prior=self.old['cash_flow_and_balance_sheet'][0],
                          new=proposed['cash_flow_and_balance_sheet'][0], reason='Correct lease cash scope', sources=[source])]))
        return manifest, new

    def finish_fresh_evidence(self, manifest, new):
        from review_continuation import required_dependencies
        from review_recovery import binding
        for stage in ('evidence_assembler','omission_auditor','evidence_verifier'):
            full_input={'role':stage,'proposed_pack':new,'amendment':manifest}
            dep=self.upload('fresh-input-'+stage+'.json',full_input)
            r=self.event('reserve',stage=stage,agent_id='fresh-host-'+stage,input_hash=canonical_hash(full_input))
            lease=r['stages'][stage]['lease_id']
            outputs=[dict(path='fresh-'+stage+'.json',kind='output'),dict(path='fresh-'+stage+'-handoff.json',kind='handoff')]
            deps=[dep,*self.method_refs,*required_dependencies(r)]
            with self.assertRaises((ValueError,RunConflict)):
                self.event('output_contract',stage=stage,lease_id=lease,dependencies=[dep,*self.method_refs],outputs=outputs)
            r=self.event('output_contract',stage=stage,lease_id=lease,dependencies=deps,outputs=outputs)
            r=self.event('activate',stage=stage,lease_id=lease,activation_id='activate-fresh-'+stage)
            if stage=='evidence_verifier':
                self.assertEqual(r['stages'][stage]['attempt'],3)
                self.assertEqual(r['stages'][stage]['execution_attempts'],3)
            files=[self.upload(out['path'],{'original':'fresh independent synthetic output'}) for out in outputs]
            bundle=self.upload('fresh-'+stage+'-bundle.json',dict(version='review_output_bundle_v1',
                binding=binding(r,stage),contract=r['stages'][stage]['output_contract'],files=files))
            self.event('output_bundle',stage=stage,lease_id=lease,manifest=bundle)
            r=self.event('complete',stage=stage,lease_id=lease,artifacts=files)
        return r

    def grouped_amendment(self):
        proposed = copy.deepcopy(self.old)
        proposed['cash_flow_and_balance_sheet'][0] = 'Cash includes advance lease payments.'
        proposed['capital_structure_and_dilution'][0] = 'Award settlement also requires funding.'
        new = self.upload('grouped-proposed-pack.json', proposed)
        source = self.upload('grouped-source.txt', b'Synthetic primary footnotes for both corrections')
        ids = ['late-fact', 'second-fact']
        manifest = self.upload('grouped-amendment.json', dict(
            version='review_evidence_amendment_v1', run_id='run', base_version_id=1,
            input_hashes=self.pins, prior_pack=self.old_pin, proposed_pack=new, blocker_ids=ids,
            changes=[dict(path='/' + field + '/0', prior=self.old[field][0], new=proposed[field][0],
                          reason='Material factual scope correction', sources=[source])
                     for field in ('cash_flow_and_balance_sheet', 'capital_structure_and_dilution')]))
        return manifest, new, ids

    def test_one_verified_amendment_resolves_multiple_explicitly_bound_findings(self):
        self.late_fixture(); self.classify('second-fact', 'evidence_amendment')
        manifest, new, ids = self.grouped_amendment()
        before = self.store.get('run')
        event = dict(action='evidence_amendment', blocker_ids=ids, manifest=manifest,
                     worker_stopped=True, reason='One fresh pack addresses both findings',
                     expected_revision=before['revision'], event_id='grouped-revision')
        r = self.store.update('run', event)
        self.assertEqual(self.store.update('run', event), r)
        amendment = r['continuation']['amendments'][0]
        self.assertEqual(amendment['blocker_ids'], ids)
        self.assertEqual(len(r['continuation']['amendments']), 1)
        self.assertEqual(r['stages']['evidence_verifier']['execution_attempts'], 2)
        self.assertEqual(r['input_hashes'], before['input_hashes'])
        for id in ids:
            self.assertEqual(r['blockers'][id]['amendment_id'], amendment['id'])
            self.assertEqual(r['blockers'][id]['status'], 'amendment_started')
            with self.assertRaises(RunConflict):
                self.event('resolve_blocker', blocker_id=id, evidence=[manifest], reason='Preflight is not ready')
        self.finish_fresh_evidence(manifest, new)
        run = self.event('start', stage='evidence_preflight', agent_id='preflight-system',
                         input_hash=canonical_hash({'pack': new, 'manifest': manifest}))
        lease = run['stages']['evidence_preflight']['lease_id']
        proof = self.upload('grouped-preflight.json', {'scope': 'Synthetic journal fixture, no real factual certification'})
        run = self.event('complete', stage='evidence_preflight', lease_id=lease, artifacts=[proof])
        for id in ids:
            run = self.event('resolve_blocker', blocker_id=id, evidence=[manifest, proof],
                             reason='Fresh full evidence review covers this finding')
            resolution = run['blockers'][id]['resolution']
            self.assertEqual(resolution['amendment_id'], amendment['id'])
            self.assertEqual(resolution['evidence_revision'], amendment['id'])
            self.assertEqual(resolution['evidence_preflight']['lease_id'], lease)
        self.assertEqual(len(run['continuation']['amendments']), 1)
        self.assertEqual(run['stages']['evidence_verifier']['execution_attempts'], 3)
        self.assertEqual(run['blockers']['sotp']['status'], 'open')
        self.assertEqual(run['blockers']['funding']['status'], 'open')
        from review_continuation import check_gate
        with self.assertRaises(RunConflict): check_gate(run, 'lead', STAGES)

    def test_grouped_amendment_rejects_invalid_or_unbound_blocker_sets_atomically(self):
        self.late_fixture(); self.classify('second-fact', 'evidence_amendment')
        manifest, _, ids = self.grouped_amendment()
        invalid = [dict(blocker_ids=[]), dict(blocker_ids='late-fact'),
                   dict(blocker_ids=['late-fact', 'late-fact']), dict(blocker_ids=['late-fact', 'unknown']),
                   dict(blocker_ids=['late-fact', 'sotp']), dict(blocker_ids=['late-fact']),
                   dict(blocker_id='late-fact', blocker_ids=ids), dict(blocker_id='late-fact')]
        for fields in invalid:
            with self.subTest(fields=fields):
                before = self.store.get('run')
                with self.assertRaises((ValueError, RunConflict)):
                    self.event('evidence_amendment', manifest=manifest, worker_stopped=True,
                               reason='Ambiguous or unsupported group must not consume an allowance', **fields)
                self.assertEqual(self.store.get('run'), before)

    def test_explicit_adoption_preserves_pins_and_requires_exact_archived_policy(self):
        r = self.adopt()
        self.assertEqual(r['input_hashes'], self.pins)
        self.assertEqual(r['continuation']['policy_version'], 'review_continuation_v1')
        self.assertEqual(r['continuation']['amendments'], [])
        with self.assertRaises((ValueError, RunConflict)):
            self.event('adopt_recovery_policy', policy_version='review_continuation_v1',
                       document=self.upload('fake-policy.md', b'fake'), reason='Different document')
        with self.assertRaises((ValueError, RunConflict)):
            self.event('invalidate', stage='all', input_hashes={'method':'d'*64}, reason='Silent policy migration')

    def test_late_amendment_after_two_executions_keeps_counts_and_other_blockers(self):
        self.late_fixture()
        prior = self.store.get('run')
        manifest, new = self.amendment()
        r = self.event('evidence_amendment', blocker_id='late-fact', manifest=manifest,
                       worker_stopped=True, reason='Verify materially amended evidence')
        self.assertEqual(r['stages']['evidence_verifier']['attempt'], 2)
        self.assertEqual(r['stages']['evidence_verifier']['execution_attempts'], 2)
        self.assertTrue(all(x['status']=='pending' for x in r['stages'].values()))
        self.assertEqual(r['input_hashes'], prior['input_hashes'])
        self.assertEqual(r['base_version_id'], 1)
        self.assertEqual(r['blockers']['late-fact']['status'], 'amendment_started')
        self.assertEqual(r['blockers']['sotp']['status'], 'open')
        self.assertEqual(r['blockers']['funding']['status'], 'open')
        self.assertTrue(any(x['state'].get('output_contract') for x in r['stage_history']))
        self.assertEqual(r['continuation']['amendments'][0]['proposed_pack'], new)
        # New allowance is explicit and bounded, not a counter refund.
        from review_continuation import check_budget
        check_budget(r, 'evidence_verifier')
        r['stages']['evidence_verifier']['execution_attempts'] = 4
        with self.assertRaises(RunConflict): check_budget(r, 'evidence_verifier')
        r['stages']['evidence_verifier']['execution_attempts'] = 2
        r['stages']['evidence_assembler']['execution_attempts'] = 44
        with self.assertRaises(RunConflict): check_budget(r, 'evidence_verifier')

    def test_prior_pack_must_be_in_the_exact_current_verifier_input(self):
        self.late_fixture()
        with self.store.connect() as c:
            raw=json.loads(c.execute('SELECT data FROM work_review_runs').fetchone()[0])
            raw['stages']['evidence_verifier']['input_hash']='f'*64
            c.execute('UPDATE work_review_runs SET data=?',(json.dumps(raw),))
        manifest,_=self.amendment('wrong-input')
        with self.assertRaises((ValueError,RunConflict)):
            self.event('evidence_amendment',blocker_id='late-fact',manifest=manifest,
                       worker_stopped=True,reason='Unbound dependency cannot authorize continuation')

    def test_amended_verifier_activates_third_lifetime_execution_with_full_contract(self):
        self.late_fixture();manifest,new=self.amendment('end-to-end')
        self.event('evidence_amendment',blocker_id='late-fact',manifest=manifest,
                   worker_stopped=True,reason='Full fresh evidence generation')
        r=self.finish_fresh_evidence(manifest,new)
        self.assertEqual(r['stages']['evidence_verifier']['status'],'completed')
        self.assertEqual(r['stages']['evidence_preflight']['status'],'pending')
        self.assertEqual(r['blockers']['sotp']['status'],'open')
        # Ordinary invalidation retains the consumed allowance for this revision.
        self.event('invalidate',stage='evidence_verifier',worker_stopped=True,reason='Changed same revision input')
        r=self.store.get('run')
        self.assertEqual(r['stages']['evidence_verifier']['execution_attempts'],3)

    def test_hash_only_or_unanchored_pack_changes_do_not_grant_allowance(self):
        self.late_fixture()
        for kind in ('hash-only', 'unrelated-prior'):
            manifest, _ = self.amendment(kind)
            raw = json.loads(self.archive.read('TEST','run',manifest['path'])[0])
            if kind == 'hash-only':
                raw['proposed_pack'] = self.upload('same-content.json', json.dumps(self.old, indent=4).encode())
            else:
                other = copy.deepcopy(self.old); other['cash_flow_and_balance_sheet']=['Unrelated prior']
                raw['prior_pack'] = self.upload('unrelated.json', other)
            bad = self.upload('bad-' + kind + '.json', raw)
            before = self.store.get('run')
            with self.assertRaises((ValueError, RunConflict)):
                self.event('evidence_amendment', blocker_id='late-fact', manifest=bad,
                           worker_stopped=True, reason='Attempt semantic bypass')
            self.assertEqual(self.store.get('run'), before)

    def test_blocker_lease_cas_replay_resolution_and_gate(self):
        self.late_fixture()
        before = self.store.get('run')
        with self.assertRaises((ValueError, RunConflict)):
            self.event('classify_blocker', stage='lead', lease_id='old-lease', blocker={})
        from review_continuation import check_gate
        with self.assertRaises(RunConflict): check_gate(before, 'lead', STAGES)
        with self.assertRaises(RunConflict): check_gate(before, 'scenario_a', STAGES)
        check_gate(before, 'evidence_assembler', STAGES)
        with self.assertRaises(RunConflict):
            self.event('resolve_blocker', blocker_id='late-fact', reason='Not yet verified', evidence=[self.old_pin])
        for id in ('sotp', 'funding'):
            r = self.event('resolve_blocker', blocker_id=id,
                           evidence=[self.upload('resolved-' + id + '.json', {'decision':'Source-backed disposition'})],
                           reason='Explicit lead disposition; analytical gates still required')
        self.assertEqual(r['stages']['lead']['status'], 'blocked')
        with self.assertRaises(RunConflict): check_gate(r, 'lead', STAGES)
        ev = dict(action='adopt_recovery_policy', policy_version='review_continuation_v1', document=self.policy,
                  reason='Exact adoption', event_id='stable', expected_revision=r['revision'])
        a=self.store.update('run',ev);b=self.store.update('run',ev)
        self.assertEqual(a,b)
        with self.assertRaises(RunConflict):self.store.update('run',dict(ev,reason='Different'))

    def test_amendment_requires_stopped_hosts_and_is_bounded_even_with_changed_facts(self):
        self.late_fixture();manifest,_=self.amendment()
        with self.assertRaises((ValueError,RunConflict)):
            self.event('evidence_amendment',blocker_id='late-fact',manifest=manifest,reason='No stop confirmation')
        with self.store.connect() as c:
            raw=json.loads(c.execute('SELECT data FROM work_review_runs').fetchone()[0])
            raw['continuation']['amendments']=[{'id':'one'},{'id':'two'}]
            c.execute('UPDATE work_review_runs SET data=?',(json.dumps(raw),))
        with self.assertRaises((ValueError,RunConflict)):
            self.event('evidence_amendment',blocker_id='late-fact',manifest=manifest,
                       worker_stopped=True,reason='Third amendment must hold')

    def test_amendment_cannot_retire_uncertain_host_or_dispatch_bindings(self):
        self.late_fixture();manifest,_=self.amendment('host-uncertain')
        self.classify('host-unknown','host_uncertain')
        with self.assertRaises((ValueError,RunConflict)):
            self.event('evidence_amendment',blocker_id='late-fact',manifest=manifest,
                       worker_stopped=True,reason='A Boolean cannot resolve host uncertainty')
        with self.store.connect() as c:
            raw=json.loads(c.execute('SELECT data FROM work_review_runs').fetchone()[0])
            raw['blockers']['host-unknown']['status']='resolved'
            raw['recovery_dispatches']={'pending':{'state':'committed','binding':{'stage':'lead'}}}
            c.execute('UPDATE work_review_runs SET data=?',(json.dumps(raw),))
        with self.assertRaises((ValueError,RunConflict)):
            self.event('evidence_amendment',blocker_id='late-fact',manifest=manifest,
                       worker_stopped=True,reason='Dispatch acknowledgement remains unknown')
        with self.assertRaises((ValueError,RunConflict)):
            self.event('invalidate',stage='lead',worker_stopped=True,reason='Cannot retire uncertain dispatch')

    def test_policy_is_opt_in_and_old_retry_ceiling_remains(self):
        self.start('evidence_assembler')
        for attempt in (1,2):
            r=self.store.get('run')
            self.event('fail',stage='evidence_assembler',lease_id=r['stages']['evidence_assembler']['lease_id'],message='Failed')
            if attempt==1:
                self.event('retry',stage='evidence_assembler',reason='Correct failure')
                self.start('evidence_assembler')
        with self.assertRaises(RunConflict):self.event('retry',stage='evidence_assembler',reason='Third')
        from review_continuation import check_budget
        with self.assertRaises(RunConflict):check_budget(self.store.get('run'),'evidence_assembler')

"""Synthetic originals on disposable archive, operations and valuation databases."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

import targeted_review as tr
import test_work_supervisor as fixtures
from agentic_review_provenance import canonical_hash
from review_runs import ReviewRunStore, RunConflict
from review_status import compact_status


def variables():
    return [dict(id=i, variable_text='Driver ' + str(i), variable_type='Bullish',
                 driver_category='Core Driver', confidence=6.0, importance=8.0) for i in range(1, 7)]


def retained(prior):
    return [dict(tr.fields(r), source_variable_ids=[r['id']]) for r in prior]


class Lineage(unittest.TestCase):
    def test_feature_mismatch_fails_startup(self):
        from work_review_preflight import check_startup, capabilities
        deployed = capabilities()
        requirements = dict(deployed, required_features=[tr.VERSION])
        self.assertEqual(check_startup(deployed, requirements)['status'], 'compatible')
        with self.assertRaisesRegex(ValueError, 'policy bytes'):
            check_startup(dict(deployed, targeted_review={}), requirements)

    def test_exact_delta(self):
        old = variables()
        final = retained(old)
        self.assertEqual(tr.changes(old, list(reversed(final)), []), [])
        for field, value in [('variable_text', 'Different claim'), ('variable_type', 'Bearish'),
                             ('driver_category', 'Potential Driver'), ('confidence', 6.1), ('importance', 7.5)]:
            row = {**final[0], field: value}
            self.assertEqual(tr.changes(old, [row, *final[1:]], []),
                             [dict(prior=[old[0]], new=tr.fields(row), index=0)])
        self.assertEqual(len(tr.changes(old, [dict(final[0], confidence=6.1),
            dict(final[1], confidence=5.9), *final[2:]], [])), 2)
        new = dict(final[0], source_variable_ids=[], variable_text='Additional outcome')
        self.assertEqual(len(tr.changes(old, final + [new], [])), 1)
        self.assertEqual(len(tr.changes(old, final[1:] + [new],
                    [dict(source_variable_id=1, justification='Superseded') ])), 2)
        self.assertEqual(len(tr.changes(old, final + [dict(new, source_variable_ids=[1])], [])), 2)
        merged = dict(new, source_variable_ids=[1, 2])
        self.assertEqual(len(tr.changes(old, [merged, *final[2:]], [])), 1)
        for override in [dict(confidence=True), dict(source_variable_ids=[True]), dict(source_variable_ids=[1, 1]),
                         dict(source_variable_ids=[]), dict(variable='Contradiction'), dict(source_variable_ids=[7])]:
            with self.assertRaises(ValueError):
                tr.changes(old, [{**final[0], **override}, *final[1:]], [])

    def test_change_gate_matches_submission_lineage_and_trimmed_text(self):
        old = variables()
        final = retained(old)
        addition = dict(tr.fields(old[0]), variable_text='New independent driver')
        # The financial endpoint strips the outer whitespace on every claim.
        with self.subTest(case='formatting'):
            self.assertEqual(tr.changes(old, [dict(final[0], variable_text=' Driver 1 '), *final[1:]], []), [])
        with self.subTest(case='compatible predecessor'):
            self.assertEqual(tr.changes(old, [dict(final[0], source_variable_id=1), *final[1:]], []), [])
        with self.subTest(case='addition'):
            self.assertEqual(tr.changes(old, [*final, addition], []), [dict(index=6, prior=[], new=addition)])
        for bad in (True, 1.0, 2):
            with self.assertRaises(RunConflict):
                tr.changes(old, [dict(final[0], source_variable_id=bad), *final[1:]], [])


class Routing(unittest.TestCase):
    vote = dict(driver='Market share', direction='up', action='confidence')

    def setUp(self):
        h = self.h = fixtures.WorkSupervisorTests()
        h.cutoff = '2026-11-30T12:00:00Z'
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.root = h.root / 'routed'
        h.root.mkdir()
        self.snapshot = dict(sha256='1'*64, variables=variables())
        h.store = ReviewRunStore(h.root/'ops.db', lambda: h.clock, h.archive, lambda r: None,
                                 lambda symbol, base: None, targeted_baseline=lambda *a: self.snapshot)
        self.policy = tr.metadata()
        self.spec = dict(version=tr.VERSION, intent='user_challenge', issue_id='challenge', revision=1,
                         event_id='earnings', cutoff=h.cutoff, reason='Share gains underestimated',
                         authorization_id='request-1', policy_sha256=self.policy['sha256'])
        self.reports = {}
        self.sequence = 0

    def begin(self, **kw):
        h = self.h
        self.spec.update(kw)
        self.create = dict(h.args, review_kind='challenge', targeted=self.spec)
        self.run = h.store.create(**self.create)
        self.target = self.run['target_id']
        self.policy_pin = h.put(tr.POLICY, (Path(__file__).parent/'docs'/tr.POLICY).read_bytes())
        h.stage = None
        h.apply('adopt_targeted_review', version=tr.VERSION, document=self.policy_pin,
                readback_sha256=self.policy_pin['sha256'])
        self.prior = self.run['targeted_baseline']['variables']
        self.unchanged = retained(self.prior)
        self.edited = deepcopy(self.unchanged)
        self.edited[0]['confidence'] = round(self.edited[0]['confidence'] + .1, 1)

    def archive(self, doc):
        self.sequence += 1
        return self.h.put(f'decision-{self.sequence}.json', json.dumps(dict(target_id=self.target, **doc)).encode())

    def decision(self, event_type, decision, **kw):
        event = {}
        if event_type == 'targeted_final':
            event['decision'] = decision
            if 'frozen_sha256' in kw:
                event['frozen_input'] = self.h.inp
        doc = dict(reason='Reviewed claim', dissent='Preserved contrary view', monitoring='Next results',
                   unresolved=False, model_only=False, decision=decision)
        doc.update(kw)
        return self.h.apply(event_type, document=self.archive(doc), **event)

    def screen(self, novelty='incremental', **kw):
        doc = dict(claim='Share gains', date='2026-11-29', uncertainty='Cyclicality',
                   would_change='New guidance', contrary_evidence='Pricing', saved_coverage='Partial',
                   classification='Judgment', overlay='None', sources=['Quarterly report'], calculation=False, novelty=novelty,
                   development='New release', model_action='Investigate', milestone='Next quarter')
        doc.update(kw)
        self.screened = self.decision('targeted_screen', 'screen', **doc)['screen']

    def author(self, role, **kw):
        h = self.h
        h.stage = None
        finding = kw.pop('resolve_input', None)
        common = dict(input_hash=canonical_hash(finding)) if finding else (
            self.screened if role in tr.IMPACT else self.intake)
        refs = [dict(path=n, sha256=v, bytes=h.archive.get('TEST','run')['files'][n]['bytes'])
                for n,v in h.pins.items()]
        refs += [self.policy_pin, *self.screened['artifacts']]
        if finding:
            refs.append(kw['finding'])
            if 'subject' in finding:
                refs.extend(h.get()['activities'][finding['subject']]['artifacts'])
        elif role not in tr.IMPACT:
            refs.extend(self.intake['artifacts'])
        if role == tr.RECONCILER:
            for p in tr.PROPOSALS:
                refs.extend(h.get()['activities'][p]['output_bundle']['files'])
        body = dict(id=role, kind='agent', agent_id='person-'+role, label=role,
                    input_hash=common['input_hash'], status='running')
        h.apply('activity', activity=body)
        outputs = [dict(path=role+'-'+kind+'.json', kind=kind) for kind in ('output', 'handoff')]
        h.apply('output_contract', activity_id=role, lease_id=role, dependencies=refs, outputs=outputs)
        report = dict(agent_id=body['agent_id'], input_hash=body['input_hash'], reason='Checked '+role,
                      evidence='Primary filing', target_id=self.target, unresolved=False)
        report.update(kw)
        files = [h.put(outputs[0]['path'], json.dumps(report).encode()), h.put(outputs[1]['path'], b'{}')]
        h.apply('checkpoint_assignment', activity_id=role, lease_id=role, files=files)
        h.apply('activity', activity=dict(id=role, status='completed', artifacts=files))
        self.reports[role] = canonical_hash(report)

    def record_intake(self, decision):
        self.intake = self.decision('targeted_intake', decision, screen_id=self.screened['id'], **self.vote)['intake']

    def investigate(self):
        self.screen()
        for role in tr.IMPACT:
            self.author(role, stance='support', **self.vote)
        self.record_intake('investigate')

    def edits(self, withdraw=False):
        def proposal(rows):
            return dict(key_variables=rows, removed_variables=[], changes=tr.changes(self.prior, rows, []))
        for role in tr.PROPOSALS:
            self.author(role, mechanism='Margins', uncertainty='Retention', interaction='Pricing',
                        double_counting='No duplicate', **proposal(self.edited))
        self.author(tr.RECONCILER, proposals=[self.reports[p] for p in tr.PROPOSALS],
                    accepted='Share', rejected='Pricing', dissent='Retained')
        self.reconciled = self.decision('targeted_reconcile', 'withdrawn' if withdraw else 'verify',
                   intake_id=self.intake['id'], accepted='Share', rejected='Pricing',
                   reconciler_hash=self.reports[tr.RECONCILER],
                   **proposal(self.unchanged if withdraw else self.edited))['reconciliation']

    def test_challenge_missing_and_disagreeing_votes(self):
        self.begin()
        self.screen()
        for i in range(2):
            self.author(tr.IMPACT[i], stance='support', **dict(self.vote, driver=str(i)))
        with self.assertRaisesRegex(ValueError, 'independent'):
            self.record_intake('investigate')
        self.author(tr.IMPACT[2], stance='covered')
        with self.assertRaisesRegex(ValueError, 'two votes'):
            self.record_intake('investigate')
        self.record_intake('covered')
        r = self.decision('targeted_final', 'no_change', changes=[], intake_id=self.intake['id'])
        self.assertEqual(r['status'], 'completed')
        self.assertEqual(compact_status(r)['routing']['outcome'], 'no_change')
        self.assertEqual(r['supervision']['ready'], [])

    def test_supplement_dedup_and_relabel(self):
        self.begin(intent='company_update')
        self.screen('supplement_only')
        self.record_intake('supplement_only')
        r = self.decision('targeted_final', 'supplement_only', intake_id=self.intake['id'],
                          changes=[], supplement='Supplemental citation')
        self.assertEqual(r['supervision']['author_executions'], 0)
        self.assertEqual(self.h.store.create(**self.create)['revision'], r['revision'])
        for spec in (dict(self.create, run_id='alias'), dict(self.create, review_kind='full', run_id='alias'),
                     dict(self.h.args, run_id='alias'), dict(self.h.args, run_id='alias', review_kind='challenge')):
            with self.assertRaises(ValueError):
                self.h.store.create(**spec)
        with self.assertRaisesRegex(ValueError, 'parent'):
            self.h.store.create(**dict(self.h.args, run_id='cross_base', base_version_id=2, parent_run_id='run'))
        self.h.store.create(**dict(self.h.args, run_id='fresh',
            full_intent=dict(intent='full', authorization_id='independent', reason='New explicit request')))

    def test_withdrawn_retains_escalation(self):
        self.begin()
        self.investigate()
        with self.assertRaises(ValueError):
            self.record_intake('covered')
        self.edits(withdraw=True)
        result = self.decision('targeted_final', 'no_change', intake_id=self.intake['id'],
                               reconciliation_id=self.reconciled['id'], changes=[])
        self.assertEqual(result['intake'], self.intake)
        self.assertEqual(result['review_outcome'], 'no_change')
        self.assertEqual(result['supervision']['author_executions'], 0)

    def test_missing_reconciliation_blocks_research_before_reserving(self):
        from unittest.mock import patch
        self.begin()
        self.investigate()
        self.edits()
        h = self.h
        h.stage = 'evidence_assembler'
        original = h.archive.read
        def missing(symbol, run_id, path):
            if path == self.reconciled['artifacts'][0]['path']:
                raise KeyError(path)
            return original(symbol, run_id, path)
        dated = dict(h.research, as_of=h.cutoff[:10])
        dated['source_manifest'][0].update(published_on='2026-11-29', checked_on=h.cutoff[:10])
        h.inp = h.put('dated.json', json.dumps(dated).encode())
        with patch.object(h.archive, 'read', side_effect=missing):
            with self.assertRaisesRegex(RunConflict, 'Restore'):
                h.store.update('run', h.prepare())
            self.assertEqual(h.get()['supervision']['ready'], [])
        self.assertIn('evidence_assembler', h.get()['supervision']['ready'])
        self.assertEqual(h.get()['stages'][h.stage]['attempt'], 0)
        h.store.update('run', h.prepare())

    def test_model_only_and_stale_hold(self):
        self.begin()
        self.screen()
        h = self.h
        doc = self.archive(dict(kind='model_only', reason='Net debt', sensitivity='Lower per share',
                                remedy='Separate valuation decision'))
        run = h.apply('targeted_hold', document=doc)
        self.assertEqual(run['presentation_status'], 'blocked')
        self.assertEqual(run['routing']['sensitivity'], 'Lower per share')
        self.assertIn('Separate valuation', run['supervision']['summary'])
        with self.assertRaises(ValueError):
            h.apply('challenge_decision', decision='no_change')
        with self.assertRaises(ValueError):
            h.apply('resolve_targeted_hold', document=doc)
        self.snapshot['variables'][0]['confidence'] = 1.0
        self.assertIn('changed', h.get()['routing']['hold'])
        with self.assertRaisesRegex(ValueError, 'changed'):
            h.apply('start', input_hash='3'*64, agent_id='bad')

    def test_material_conflict_needs_fresh_independent_verification(self):
        self.begin()
        self.screen()
        for role in tr.IMPACT:
            self.author(role, stance='support', unresolved=(role == 'impact_3'), **self.vote)
        with self.assertRaisesRegex(ValueError, 'reviewer objections'):
            self.record_intake('investigate')
        h = self.h
        doc = self.archive(dict(kind='dissent', subject='impact_3', reason='Conflicting period',
                                remedy='Verify in annual report'))
        h.apply('targeted_hold', document=doc)
        resolution = self.archive(dict(reason='Period reconciled', finding=doc))
        with self.assertRaises(ValueError):
            h.apply('resolve_targeted_hold', document=resolution)
        finding = tr.document(h.store, h.get(), doc)
        self.author('resolution_1', finding=doc, resolved=True, resolve_input=finding)
        for flag in ('unresolved', 'model_only'):
            with self.subTest(flag=flag), self.assertRaises(RunConflict):
                h.apply('resolve_targeted_hold', document=self.archive(
                    dict(reason='Still open', finding=doc, **{flag: True})))
        h.apply('resolve_targeted_hold', document=resolution)
        self.record_intake('investigate')
        self.assertEqual(h.get()['targeted_findings'][1]['resolution_of'], 'impact_3')

    def test_story_revision_and_underlying_event(self):
        from company_news import NewsStore
        from test_company_news import story
        h = self.h
        news = NewsStore(h.store.db_path)
        news.record_story('TEST', 'release', 'article', story(base_version_id=1))
        with self.assertRaisesRegex(ValueError, 'news revision'):
            self.begin(intent='news', issue_id='release', revision=2)
        self.begin(intent='news', issue_id='release', revision=1)
        self.screen('covered')
        self.record_intake('covered')
        result = self.decision('targeted_final', 'no_change', intake_id=self.intake['id'], changes=[])
        self.assertNotIn('activities', result)
        news.record_story('TEST', 'release', 'decision', story(1, base_version_id=1, review_run_id='run'))
        linked = news.detail('TEST', 'release')['story']['review_execution']['routing']
        self.assertEqual((linked['revision'], linked['outcome']), (1, 'no_change'))
        news.record_story('TEST', 'syndicated', 'copy', story(base_version_id=1))
        with self.assertRaises(ValueError):
            news.record_story('TEST', 'syndicated', 'wrong', story(1, base_version_id=1, review_run_id='run'))
        duplicate = h.store.create(**dict(self.create, run_id='copy', targeted=dict(self.spec, issue_id='syndicated')))
        self.assertEqual(duplicate['duplicate_of'], 'run')
        with self.assertRaisesRegex(ValueError, 'duplicate event'):
            tr.screen(duplicate, dict(claim='Same item', date='2026-11-29', uncertainty='Low', would_change='New facts',
                contrary_evidence='None found', saved_coverage='Modeled', overlay='None', classification='Fact',
                sources=['Report'], calculation=False, development='Same', model_action='None',
                milestone='Next release', novelty='incremental'))
        h.store.update('copy', dict(action='cancel', event_id='stop-copy', expected_revision=0,
                                    reason='Retain the duplicate for history'))
        news.record_story('TEST', 'release', 'update',
                          dict(story(2, base_version_id=1), news_summary='New guidance changes the outlook.'))
        revision = h.store.create(**dict(self.create, run_id='new_guidance', targeted=dict(self.spec, revision=3)))
        self.assertNotIn('duplicate_of', revision)

    def test_story_lineage_allows_progress_but_never_backdates_new_facts(self):
        from company_news import NewsStore
        from test_company_news import story
        news = NewsStore(self.h.store.db_path)
        news.record_story('TEST', 'release', 'initial', story(base_version_id=1))
        self.begin(intent='news', issue_id='release')
        progress = dict(story(1, base_version_id=1, review_run_id='run'), status='reviewing')
        news.record_story('TEST', 'release', 'progress', progress)
        update = dict(progress, expected_revision=2, news_summary='Second disclosure reverses guidance.')
        with self.assertRaises(ValueError):
            news.record_story('TEST', 'release', 'stale-link', update)
        del update['review_run_id']
        news.record_story('TEST', 'release', 'new-facts', update)
        with self.assertRaises(ValueError):
            news.record_story('TEST', 'release', 'stale-progress', dict(progress, expected_revision=3))

    def test_decision_update_is_not_a_new_disclosure(self):
        from company_news import NewsStore
        from test_company_news import story
        news = NewsStore(self.h.store.db_path)
        news.record_story('TEST', 'release', 'initial', story(base_version_id=1))
        self.begin(intent='news', issue_id='release')
        self.screen('covered')
        self.record_intake('covered')
        self.decision('targeted_final', 'no_change', intake_id=self.intake['id'], changes=[])
        news.record_story('TEST', 'release', 'workflow-only', dict(story(1, base_version_id=1,
                          review_run_id='run'), decision_summary='No change after review.'))
        duplicate = self.h.store.create(**dict(self.create, run_id='decision', targeted=dict(self.spec, revision=2)))
        self.assertEqual(duplicate.get('duplicate_of'), 'run')

    def test_reserved_names_and_late_contract_while_held(self):
        self.begin()
        self.screen()
        h = self.h
        for name in ('impact_2', 'proposal_3', tr.RECONCILER, 'resolution_1'):
            with self.subTest(name=name), self.assertRaises(RunConflict):
                h.apply('activity', activity=dict(id=name, kind='system', status='completed', label='System task'))
        role = 'impact_1'
        h.apply('activity', activity=dict(id=role, label='Impact', kind='agent', agent_id='voter',
                    input_hash=self.screened['input_hash'], status='running'))
        doc = self.archive(dict(kind='evidence', reason='Missing results', remedy='Obtain filing'))
        h.apply('targeted_hold', document=doc)
        refs = [dict(path=n, sha256=v, bytes=h.archive.get('TEST','run')['files'][n]['bytes'])
                for n,v in h.pins.items()]
        contract = dict(activity_id=role, lease_id=role, dependencies=[*refs, self.policy_pin, *self.screened['artifacts']],
                        outputs=[dict(path='review-'+k+'.json', kind=k) for k in ('output', 'handoff')])
        with self.assertRaises(RunConflict):
            h.apply('output_contract', **contract)
        finding = tr.document(h.store, h.get(), doc)
        self.author('resolution_1', finding=doc, resolved=True, resolve_input=finding)
        h.apply('resolve_targeted_hold', document=self.archive(dict(reason='Filing verified', finding=doc)))
        h.apply('output_contract', **contract)
        with self.assertRaisesRegex(RunConflict, 'outstanding review activities'):
            self.record_intake('covered')

    def test_explicit_read_only_full_replacement_after_targeted_review(self):
        from review_replacement import replace
        self.begin(intent='company_update')
        self.screen('covered')
        self.record_intake('covered')
        self.decision('targeted_final', 'no_change', intake_id=self.intake['id'], changes=[])
        store = self.h.store
        full = dict(intent='full', reason='Independent full review', authorization_id='fresh-full')
        store.create(**dict(self.h.args, run_id='full', full_intent=full))
        spec = dict(self.h.args, run_id='fresh', review_kind='full')
        body = dict(event_id='replace', expected_revision=0, reason='Separate explicit replacement',
                    acknowledge_unverified_workers=True, replacement=spec)
        # A newer saved Base cannot silently drop or reuse the earlier consent.
        with self.assertRaises(RunConflict):
            replace(store, 'full', dict(body, replacement=dict(spec, base_version_id=2, full_intent=full)))
        for invalid in (None, full, dict(full, authorization_id=self.spec['authorization_id'])):
            with self.subTest(intent=invalid), self.assertRaises(ValueError):
                replace(store, 'full', dict(body, replacement=dict(spec, full_intent=invalid)))
            self.assertEqual(store.get('full')['status'], 'running')
        spec['full_intent'] = dict(full, authorization_id='new-request')
        replacement = replace(store, 'full', body)['replacement']
        self.assertEqual(replacement['full_intent'], spec['full_intent'])
        self.assertEqual(replacement['replaces_run_id'], 'full')
        self.assertEqual(replace(store, 'full', body)['replacement']['id'], 'fresh')
        self.assertFalse(replacement['save_required'])

    def test_bad_policy_replay_and_contract_bypass(self):
        h = self.h
        with self.assertRaisesRegex(ValueError, 'policy mismatch'):
            self.begin(policy_sha256='0'*64)
        self.begin(policy_sha256=self.policy['sha256'])
        with self.assertRaisesRegex(ValueError, 'different request'):
            h.store.create(**dict(self.create, targeted=dict(self.spec, revision=True)))
        from tools.review_run import reconcile_create
        with self.assertRaisesRegex(ValueError, 'different request'):
            reconcile_create(h.store, dict(self.create, targeted=dict(self.spec, revision=True)))
        with self.assertRaises(ValueError):
            self.screen(calculation=True)
        self.screen()
        h.stage = 'scenario_a'
        for action in ('start', 'reserve', 'activate', 'recover_output', 'prepare_assignment', 'recovery_dispatch'):
            with self.subTest(action=action), self.assertRaises(ValueError):
                h.apply(action, agent_id='bypass', input_hash='3'*64)
        with self.assertRaises(ValueError):
            h.apply('activity',activity=dict(id='hidden', stage='scenario_a', kind='agent', agent_id='bypass',
                    label='Early', status='running', input_hash='3'*64))
        with self.assertRaises(ValueError):
            h.apply('activity', activity=dict(id='impact_1', label='Vote', kind='agent', agent_id='voter',
                    input_hash=self.screened['input_hash'], status='completed'))
        h.stage = None
        h.apply('activity', activity=dict(id='impact_1', label='Vote', kind='agent', agent_id='voter',
                    input_hash=self.screened['input_hash'], status='running'))
        with self.assertRaisesRegex(ValueError, 'original review bundle'):
            h.apply('activity', activity=dict(id='impact_1', status='completed'))

    def test_formal_reversal_and_separate_overlay(self):
        h = self.h

        def start():
            for row in h.payload['key_variables']:
                h.conn.execute('UPDATE analysis_version_key_variables SET confidence=?, importance=? WHERE id=?',
                               (row['confidence'], row['importance'], row['source_variable_ids'][0]))
            h.conn.commit()
            h.store.targeted_baseline = h.web.targeted_baseline
            self.begin()
            self.investigate()
            self.edits()

        def freeze(common):
            result = self.decision('targeted_final', 'no_change', changes=[], intake_id=self.intake['id'],
                        reconciliation_id=self.reconciled['id'], frozen_sha256=h.inp['sha256'])
            self.assertEqual(result['intake']['decision'], 'investigate')
            self.assertEqual(result['status'], 'completed')
            self.assertTrue(all(result['stages']['scenario_'+s]['attempt'] == 0 for s in 'abcde'))
            return False

        h.setup_proposal(save=False, before_research=start, before_scenarios=freeze)
        from review_saved_results import check_submission
        with h.store.connect() as c:
            unbound = dict(mode='add_to_existing', base_version_id=1, dry_run=True)
            with self.assertRaises(ValueError):
                check_submission(c, 'TEST', unbound)
            separate = dict(unbound, scenario_only_intent=dict(intent='overlay', authorization_id='user-2'))
            self.assertIsNone(check_submission(c, 'TEST', separate))
            for key, value in [('key_variables', []), ('targeted_decision_id', 'wrong'), ('mode', 'new_version'),
                               ('targeted', self.spec), ('full_intent', dict(intent='full'))]:
                with self.assertRaises(ValueError):
                    check_submission(c, 'TEST', {**separate, key: value})

    def test_end_to_end(self):
        h = self.h

        def start():
            h.store.targeted_baseline = h.web.targeted_baseline
            from economic_review import challenge_input_hash
            review = h.payload['economic_review']
            review['methodology_hashes'] = h.pins
            review['challenge']['input_hash'] = challenge_input_hash(review)
            self.begin()
            self.investigate()
            self.edits()
            self.assertEqual(set(h.get()['supervision']['ready']), {'evidence_assembler', 'omission_auditor'})
            h.stage = 'evidence_assembler'

        def freeze(common):
            self.assertEqual(h.get()['supervision']['ready'], [])
            h.stage = 'scenario_a'
            with self.assertRaises(ValueError):
                h.store.update('run', h.prepare())
            delta = tr.changes(self.prior, common['key_variables'], [])
            kw = dict(intake_id=self.intake['id'], reconciliation_id=self.reconciled['id'],
                      frozen_sha256=h.inp['sha256'])
            with self.assertRaisesRegex(ValueError, 'actual final'):
                self.decision('targeted_final', 'no_change', changes=[], **kw)
            r = self.decision('targeted_final', 'five', changes=delta, **kw)
            self.assertEqual(r['supervision']['ready'], ['scenario_'+s for s in 'abcde'])
            from work_supervisor import plan
            from review_recovery import operational_hold
            held = deepcopy(r)
            held['activities']['objection'] = dict(id='objection', label='New linked finding',
                kind='system', status='blocked', failure=dict(kind='analytical_validation', reason='Check sales'))
            with self.subTest(gate='queue'):
                self.assertEqual(plan(held, h.clock)['ready'], [])
            with self.subTest(gate='recovery'):
                self.assertEqual(operational_hold(held), 'reconcile_targeted_review')
            with self.subTest(gate='direct'), self.assertRaisesRegex(RunConflict, 'analytical finding'):
                tr.guard(h.store, held, h.prepare())
            with self.subTest(gate='display'):
                from review_presentation import presentation
                from review_runs import STAGES
                held['routing'] = tr.status(held)
                items = presentation(held, h.clock, STAGES)['unresolved_blockers']
                self.assertEqual([x['category'] for x in items], ['analytical_validation'])
            h.payload['targeted_decision_id'] = r['scenario_decision']['id']
            with self.assertRaises(ValueError):
                h.apply('invalidate', reason='bypass')
            with self.assertRaises(h.web.AnalysisConflictError):
                h.web.submit_agent_scenarios(h.conn, 'TEST', h.payload, economic_context_only=True)
            # Inspect the actual first reservation, then simulate a lost activation acknowledgement.
            update = h.store.update
            def observed(run_id, event):
                result = update(run_id, event)
                if event.get('stage') == 'scenario_a' and event['action'] == 'prepare_assignment':
                    state = result['stages']['scenario_a']
                    self.assertEqual(state['output_contract']['binding']['targeted_decision_id'],
                                     h.payload['targeted_decision_id'])
                    h.store.targeted_baseline = lambda *a: self.snapshot
                    try:
                        self.assertEqual(h.get()['supervision']['ready'], [])
                        with self.assertRaisesRegex(ValueError, 'changed'):
                            update(run_id, h.event('activate', lease_id=state['lease_id'], activation_id='a'))
                    finally:
                        h.store.targeted_baseline = h.web.targeted_baseline
                if event.get('stage') == 'scenario_a' and event['action'] == 'activate':
                    self.assertEqual(update(run_id, event)['revision'], result['revision'])
                    self.assertEqual(result['supervision']['assignments'][0]['next'], 'reconcile_delivery')
                    with self.assertRaises(ValueError):
                        update(run_id, h.event('activate', lease_id=event['lease_id'], activation_id='new-id'))
                    h.store.update = update
                return result
            h.store.update = observed

        def audit():
            lease = h.get()['stages'][h.stage]['lease_id']
            refs = [dict(path=n, sha256=v, bytes=h.archive.get('TEST','run')['files'][n]['bytes'])
                    for n,v in h.pins.items()]
            h.apply('output_contract', lease_id=lease, dependencies=[*refs, self.policy_pin,
                h.put('validator-input.json', json.dumps(h.research).encode())], outputs=[
                dict(path='request.json', kind='output'), dict(path='preview.json', kind='companion'),
                dict(path='validation-notes.json', kind='handoff')])
            request = deepcopy(h.payload)
            del request['economic_review']['challenge']
            del request['economic_review']['context']
            with self.assertRaisesRegex(ValueError, 'aggregate'):
                h.apply('activity', activity=dict(id='premature', phase='economic_challenge',
                        kind='agent', stage=h.stage, agent_id='early', status='running', input_hash='3'*64))
            receipt = h.web.submit_agent_scenarios(h.conn, 'TEST', request, economic_context_only=True)
            held = h.get()
            held['activities']['objection'] = dict(id='objection', label='Audit note', kind='system',
                stage='scenario_validation', status='blocked', failure=dict(kind='analytical_validation'))
            with self.subTest(gate='context'), self.assertRaisesRegex(RunConflict, 'analytical finding'):
                tr.check_submission(h.store, held, request, True)
            for broken in (dict(request, targeted_decision_id='wrong'), dict(request, mode='add_to_existing'),
                           dict(request, scenario_runs=request['scenario_runs'][:4])):
                with self.assertRaises(h.web.AnalysisConflictError):
                    h.web.submit_agent_scenarios(h.conn, 'TEST', broken, economic_context_only=True)
            pin = h.put('context-request.json', json.dumps(request).encode())
            with self.assertRaisesRegex(ValueError, 'economic-context receipt'):
                h.apply('targeted_aggregate', lease_id=lease, request=pin, response=pin)
            h.apply('targeted_aggregate', lease_id=lease, request=pin,
                    response=h.put('context-response.json', json.dumps(receipt).encode()))
            audit_hash = h.get()['targeted_aggregate']['audit_hash']
            body = dict(id='economic-check', phase='economic_challenge', kind='agent', stage=h.stage,
                        label='Economic challenge', agent_id='independent', status='running', input_hash=audit_hash)
            with self.subTest(gate='independence'), self.assertRaises(RunConflict):
                tr.guard(h.store, h.get(), h.event('activity', activity=dict(body, agent_id='person-impact_1')))
            started = h.get()
            started['activities'][body['id']] = body
            with self.subTest(gate='bundle'), self.assertRaises(RunConflict):
                tr.guard(h.store, started, h.event('activity', activity=dict(id=body['id'], status='completed')))

        h.before_audit = audit
        h.setup_proposal(save=False, before_research=start, before_scenarios=freeze)
        run = h.get()
        self.assertEqual(run['status'], 'completed')
        self.assertEqual(run['scenario_decision']['decision'], 'five')
        self.assertEqual([run['stages']['scenario_'+s]['attempt'] for s in 'abcde'], [1]*5)
        self.assertEqual(h.conn.execute('SELECT count(*) FROM analysis_versions').fetchone()[0], 1)

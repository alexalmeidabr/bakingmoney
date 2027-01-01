"""Release continuity in isolated synthetic journals and archives only."""
import hashlib
import json
import tarfile
from pathlib import Path
import unittest
from unittest.mock import patch

import test_economic_contract_submission as economics
import test_work_supervisor as supervision
import test_review_handoffs as handoffs
import review_preparation
from economic_review import METHOD_FILES
from review_release_history import inspect_originals
from review_releases import CURRENT, POLICIES, SUPPORT, supporting_pins
from review_runs import RunConflict
from work_review_preflight import capabilities, check_startup


ROOT = Path(__file__).parent
CUTOFF = '2026-12-26T00:00:00Z'
CATALOG = json.loads((ROOT / 'review_release_catalog.json').read_bytes())
with tarfile.open(ROOT / 'maintenance/work_releases/originals.tar.xz', 'r:xz') as corpus:
    ORIGINALS = {item.name: corpus.extractfile(item).read() for item in corpus}


def release(pr, variant='git'):
    row = next(r for r in CATALOG['releases'] if r['pr'] == pr)
    return {**row['git'], **row[variant]}


def canonical(files):
    return {name: files[name] for name in METHOD_FILES}


def requirements(caps):
    return {k: v for k, v in caps.items() if k.endswith('_version') or k == 'methodology_hashes'}


def opposite(raw):
    return raw.replace(b'\r\n', b'\n') if b'\r\n' in raw else raw.replace(b'\n', b'\r\n')


class ContinuityTests(unittest.TestCase):
    def fixture(self, cls):
        case = cls('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_existing_economic_adoption_dry_run(self):
        raw = opposite(economics.policy_bytes())
        def earlier_methods(root):
            pins = canonical(release(159))
            refs = []
            for name, digest in pins.items():
                (root / name).write_bytes(ORIGINALS[digest])
                refs.append(dict(path=name, sha256=digest, bytes=len(ORIGINALS[digest])))
            return pins, refs

        with (patch('test_economic_contract_submission.released_methods', earlier_methods),
              patch('test_economic_contract_submission.policy_bytes', return_value=raw),
              patch('economic_contract_compatibility.policy_bytes', return_value=raw)):
            h = self.fixture(economics.CompatibleSubmissionTests)
        before = h.store.get('compatible')['economic_contract']
        self.assertTrue(h.final_dry_run()['dry_run'])
        self.assertEqual(h.store.get('compatible')['economic_contract'], before)
        self.assertEqual(h.archive.read('TEST', 'compatible', h.document['path'])[0], raw)

    def test_existing_reconciliation_no_repeat_or_save(self):
        import review_continuation
        h = self.fixture(supervision.WorkSupervisorTests)
        with patch.object(review_continuation, 'policy_document', return_value=opposite(review_continuation.policy_document())):
            event = h.setup_proposal(save=False, transport_block=True)
        before = h.get()
        after = h.store.update('run', event)
        self.assertEqual(h.store.update('run', event)['revision'], before['revision'] + 1)
        self.assertEqual(after['review_outcome'], 'dry_run_complete')
        self.assertFalse(after['save_required'])
        self.assertEqual(after['continuation'], before['continuation'])
        for stage, state in before['stages'].items():
            self.assertEqual(after['stages'][stage]['attempt'], state['attempt'])

    def historical(self, pr, variant='git', *, legacy=False):
        """Install a predecessor's state directly, without exercising new admission."""
        h = self.fixture(supervision.WorkSupervisorTests)
        files = release(pr, variant)
        h.pins = canonical(files)
        h.args['input_hashes'] = dict(h.pins, cutoff='1' * 64)
        h.archive = supervision.EvaluationArchive(h.root / 'previous')
        h.store = supervision.ReviewRunStore(h.root / 'previous.db', lambda: h.clock,
                                             h.archive, lambda r: None, lambda symbol, base: None)
        run = h.store._prepare_run(**h.args)
        if legacy:
            del run['supporting_hashes']
        else:
            run['supporting_hashes'] = {name: release(pr)[name] for name in SUPPORT}
        with h.store.connect() as c:
            c.execute('INSERT INTO work_review_runs VALUES(?,?,?,?,?)', ('run', 'TEST', 0, h.clock, json.dumps(run)))
        h.archive.create('TEST', 'run', 1, CUTOFF, h.pins)
        for name in h.pins:
            h.put(name, ORIGINALS[files[name]])
        h.contracts = {name: h.put(name, ORIGINALS[files[name]]) for name in SUPPORT}
        h.inp = h.put('full.json', json.dumps(h.research).encode())
        return h

    def inspect(self, h, **kwargs):
        run = h.get()
        with h.store.connect() as journal:
            return inspect_originals(journal, h.archive, run, **kwargs)

    def test_exact_corpus_and_both_current_platforms(self):
        self.assertEqual(set(SUPPORT), set(review_preparation.DISPATCH_ROLES.values()))
        self.assertEqual(set(ORIGINALS), set(CATALOG['lengths']))
        for digest, raw in ORIGINALS.items():
            self.assertEqual(len(raw), CATALOG['lengths'][digest])
            self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
        for row in CATALOG['releases']:
            for variant in ('git', 'windows'):
                files = release(row['pr'], variant)
                self.assertTrue(METHOD_FILES <= files.keys())
                self.assertTrue(set(files.values()) <= ORIGINALS.keys())
        self.assertEqual(release(189), release(CURRENT))
        for variant in ('git', 'windows'):
            files = release(CURRENT, variant)
            caps = capabilities()
            self.assertEqual(caps['methodology_hashes'], canonical(files))
            for key, (name, _) in POLICIES.items():
                if key in ('fresh_review', 'targeted_review'):
                    self.assertEqual(caps[key]['sha256'], files[name])
                else:
                    caps[key]['policy_sha256'] = files[name]
            self.assertEqual(check_startup(caps, requirements(caps))['status'], 'compatible')
        for name in SUPPORT:
            self.assertEqual(ORIGINALS[release(CURRENT)[name]],
                             ORIGINALS[release(CURRENT, 'windows')[name]].replace(b'\r\n', b'\n'))

    def test_original_inputs_remain_eligible_without_migration(self):
        for pr, variant, legacy in ((152, 'windows', True), (159, 'git', False),
                                    (186, 'windows', False), (192, 'git', True)):
            with self.subTest(pr=pr):
                h = self.historical(pr, variant, legacy=legacy)
                before = h.get()
                manifest = h.archive.get('TEST', 'run')
                self.assertIn((pr, variant), self.inspect(h, cutoff=CUTOFF)['releases'])
                self.assertEqual(h.get(), before)
                self.assertEqual(h.archive.get('TEST', 'run'), manifest)
                self.assertEqual(h.store.create(**h.args)['revision'], 0)  # Exact replay only.
                h.active()
                after = h.get()
                self.assertEqual(after['stages'][h.stage]['attempt'], 1)
                self.assertEqual(before['input_hashes'], after['input_hashes'])
                self.assertEqual(before.get('supporting_hashes'), after.get('supporting_hashes'))
                self.assertFalse(after['save_required'])
                if pr != CURRENT:
                    with self.assertRaises(RunConflict):
                        h.store.create(**dict(h.args, run_id='new', symbol='OTHER'))

    def test_partial_mixed_or_replaced_support_cannot_advance(self):
        from work_supervisor import check_supporting_document
        h = self.historical(152, legacy=True)
        run = h.get()
        for pins in ({}, None, {n: release(CURRENT)[n] for n in SUPPORT}):
            with self.assertRaises(RunConflict):
                supporting_pins(dict(run, supporting_hashes=pins))
        for name in SUPPORT:
            role = next(k for k, value in review_preparation.DISPATCH_ROLES.items() if value == name)
            with self.assertRaises(RunConflict):
                check_supporting_document(run, role, ORIGINALS[release(CURRENT)[name]])
        with self.assertRaises(RunConflict):
            self.inspect(h, cutoff='2026-12-27T00:00:00Z')
        original = h.archive.path('TEST', 'run', 'work-review-preflight.md')
        original.write_bytes(ORIGINALS[release(CURRENT)['work-review-preflight.md']])
        with self.assertRaises((ValueError, RuntimeError)):
            h.store.update('run', h.prepare())
        self.assertEqual(h.get(), run)

    def test_historical_inspection_cannot_approve_or_rebuild_missing_methods(self):
        h = self.historical(186)
        before = h.get()
        with self.assertRaises(RunConflict):
            h.apply('decide_proposal', outcome='approve')
        h.archive.path('TEST', 'run', min(METHOD_FILES)).unlink()
        with self.assertRaises(RunConflict):
            self.inspect(h)
        with self.assertRaises(RunConflict):
            h.store.update('run', h.prepare())
        self.assertEqual(before, h.get())

    def test_side_by_side_rollback_holds_unknown_successors(self):
        old = self.historical(159)
        new = self.historical(192, 'windows')
        snapshots = [h.get() for h in (old, new)]
        self.assertIn((159, 'git'), self.inspect(old, last=159)['releases'])
        with self.assertRaises(RunConflict):
            self.inspect(new, last=186)
        self.assertIn((192, 'windows'), self.inspect(new)['releases'])
        self.assertEqual(snapshots, [h.get() for h in (old, new)])

    def test_known_prior_handoff_holds_new_dispatch(self):
        h = self.fixture(handoffs.HandoffTests)
        files = release(186)
        caps = capabilities()
        caps.pop('fresh_review')
        caps['features'].remove('fresh_review_v1')
        caps['methodology_hashes'] = canonical(files)
        for key in ('continuation', 'economic_contract_coverage'):
            caps[key]['policy_sha256'] = files[POLICIES[key][0]]
        req = dict(requirements(caps), required_features=list(review_preparation.FEATURES))
        plan = dict(h.plan, requirements=h.file('historical-req.json', req),
                    capabilities=h.file('historical-caps.json', caps),
                    methodology=[h.raw_file(n, ORIGINALS[files[n]]) for n in sorted(METHOD_FILES)],
                    contracts=[h.raw_file('economic-review.md', ORIGINALS[files['economic-review.md']])])
        # Construct the original on-disk receipt with the predecessor's declaration.
        with patch('review_preparation.check_startup', review_preparation._recorded_startup):
            saved = h.file('prior.json', h.dispatch(plan))
        with self.assertRaises(RunConflict):
            h.dispatch(plan)
        result = h.handoff(dict(h.handoff_plan, dispatch=saved))
        self.assertFalse(result['stage_completion_permitted'])
        with self.assertRaises(ValueError):
            h.handoff(dict(h.handoff_plan, dispatch=h.file('wrong.json', dict(result, plan=plan))))

    def test_stale_capabilities_mixed_sets_and_unapproved_contracts(self):
        h = self.fixture(handoffs.HandoffTests)
        for key in ('continuation', 'economic_contract_coverage', 'work_supervisor', 'fresh_review'):
            caps = capabilities()
            caps[key]['version'] = 'future'
            with self.assertRaises(ValueError):
                check_startup(caps, requirements(caps))
        caps = capabilities()
        caps['continuation']['policy_sha256'] = hashlib.sha256(
            opposite((ROOT / 'docs/review-continuation.md').read_bytes())).hexdigest()
        with self.assertRaises(RunConflict):
            check_startup(caps, requirements(caps))
        caps = capabilities()
        name = next(k for k, digest in caps['methodology_hashes'].items() if digest != release(152)[k])
        caps['methodology_hashes'][name] = release(152)[name]
        with self.assertRaises(RunConflict):
            check_startup(caps, requirements(caps))
        wrong = h.raw_file('economic-review.md', ORIGINALS[release(152)['economic-review.md']])
        with self.assertRaises(RunConflict):
            h.dispatch(dict(h.plan, contracts=[wrong]))

    def test_adoptions_require_the_exact_durable_event_and_version(self):
        import review_continuation as policy
        for defect in ('missing', 'wrong-digest', 'unknown', 'damaged'):
            h = self.historical(159)
            doc = h.put('pinned.md', policy.policy_document())
            h.apply('adopt_recovery_policy', policy_version=policy.VERSION, document=doc, reason='Synthetic')
            self.inspect(h)
            with h.store.connect() as c:
                if defect == 'missing':
                    c.execute('DELETE FROM work_review_events')
                elif defect == 'wrong-digest':
                    c.execute("UPDATE work_review_events SET digest='invalid'")
                elif defect == 'unknown':
                    c.execute("""UPDATE work_review_runs SET data=json_set(data,
                               '$.continuation.policy_version', 'unknown')""")
                else:
                    h.archive.path('TEST', 'run', 'pinned.md').write_bytes(b'damaged')
            before = h.get()
            with self.assertRaises((ValueError, RuntimeError)):
                h.store.update('run', h.prepare())
            self.assertEqual(h.get(), before)

    def test_economic_adoption_cannot_mix_platforms_or_use_an_unrelated_manifest(self):
        import review_continuation as policy
        from review_release_history import check_economics
        h = self.fixture(economics.CompatibleSubmissionTests)
        run = h.store.get('compatible')
        other = opposite(policy.policy_document())
        with (patch.object(policy, 'policy_document', return_value=other),
              self.assertRaises(RunConflict)):
            h.event('adopt_recovery_policy', policy_version=policy.VERSION, reason='Mismatch',
                    document=h.upload('other.md', other))
        self.assertEqual(h.store.get('compatible')['revision'], run['revision'])
        # A readable original manifest still binds its exact reason to the stored state.
        changed = dict(run['economic_contract'], reason='Conflicting decision')
        with h.store.connect() as c:
            c.execute("UPDATE work_review_runs SET data=json_set(data,'$.economic_contract',json(?))",
                      (json.dumps(changed),))
        with self.assertRaisesRegex(RunConflict, 'manifest'):
            check_economics(h.archive, h.store.get('compatible'), h.store.db_path)
        h.archive.path('TEST', 'compatible', h.manifest['path']).unlink()
        with self.assertRaises(RunConflict):
            check_economics(h.archive, h.store.get('compatible'), h.store.db_path)

    def test_legacy_adoption_still_requires_an_explicit_id(self):
        import review_continuation as policy
        h = self.fixture(economics.CompatibleSubmissionTests)
        event = dict(action='adopt_recovery_policy', expected_revision=1,
                     policy_version=policy.VERSION, reason='Legacy',
                     document=h.upload('original.md', policy.policy_document()))
        with self.assertRaisesRegex(ValueError, 'explicit ID'):
            h.store.update('compatible', event)
        self.assertEqual(h.store.get('compatible')['revision'], 1)

    def test_adoptions_outside_status_window(self):
        import review_continuation as policy
        h = self.historical(186)
        event = h.event('adopt_recovery_policy', policy_version=policy.VERSION, reason='Original',
                        document=h.put('original.md', policy.policy_document()))
        h.store.update('run', event)
        for _ in range(100):
            h.apply('adopt_recovery_policy', policy_version=policy.VERSION, reason='Same policy',
                    document=event['document'])
        self.assertEqual(len(h.get()['events']), 100)
        self.inspect(h)
        with h.store.connect() as c:
            c.execute("UPDATE work_review_events SET digest='invalid' WHERE revision=1")
        with self.assertRaises(RunConflict):
            self.inspect(h)

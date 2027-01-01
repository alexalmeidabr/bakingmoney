"""Release continuity in isolated synthetic journals and archives only."""
import hashlib
import json
import tarfile
import tempfile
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


class CheckoutTests(unittest.TestCase):
    def test_accept_only_known_unmodified_windows_copies(self):
        from maintenance.work_releases.checkout import candidates, POLICY_FILES
        old, new = release(192, 'windows'), release(CURRENT)
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work).resolve()
            (folder / 'docs').mkdir()
            paths = [folder / 'docs' / name for name in POLICY_FILES]
            for file in paths:
                file.write_bytes(ORIGINALS[old[file.name]])
            self.assertEqual(candidates(folder, old, new), ['docs/' + n for n in POLICY_FILES])
            paths[0].write_bytes(ORIGINALS[new[paths[0].name]])
            self.assertEqual(candidates(folder, old, new), ['docs/' + POLICY_FILES[1]])
            paths[1].write_bytes(ORIGINALS[new[paths[1].name]])
            self.assertEqual(candidates(folder, old, new), [])
            for body in (b'', paths[1].read_bytes() + b'edit', ORIGINALS[old[paths[0].name]]):
                paths[1].write_bytes(body)
                with self.assertRaises(ValueError):
                    candidates(folder, old, new)
                self.assertEqual(paths[1].read_bytes(), body)

    def test_checkout_refuses_missing_or_linked_files_before_install(self):
        from maintenance.work_releases.checkout import candidates, POLICY_FILES
        old, new = release(192, 'windows'), release(CURRENT)
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            (root / 'docs').mkdir()
            with self.assertRaises(ValueError):
                candidates(root, old, new)
            for name in POLICY_FILES:
                (root / 'docs' / name).write_bytes(ORIGINALS[old[name]])
            from types import SimpleNamespace
            actual_stat = Path.stat

            def linked(path, *args, **kwargs):
                stat = actual_stat(path, *args, **kwargs)
                if path.name == POLICY_FILES[-1]:
                    return SimpleNamespace(st_mode=stat.st_mode, st_nlink=2, st_file_attributes=0)
                return stat

            with patch.object(Path, 'stat', linked), self.assertRaises(ValueError):
                candidates(root, old, new)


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

        def existing(store, *args, **kwargs):
            run = store._prepare_run(*args, **kwargs)
            with store.connect() as c:
                c.execute('INSERT INTO work_review_runs VALUES(?,?,?,?,?)',
                          (run['id'], run['symbol'], 0, run['created_at'], json.dumps(run)))
            return store.get(run['id'])

        with (patch('recovery_test_support.methods', earlier_methods),
              patch.object(economics.ReviewRunStore, 'create', existing),
              patch('test_economic_contract_submission.policy_bytes', return_value=raw),
              patch('economic_contract_compatibility.policy_bytes', return_value=raw)):
            h = self.fixture(economics.CompatibleSubmissionTests)
        before = h.store.get('compatible')['economic_contract']
        self.assertTrue(h.final_dry_run()['dry_run'])
        self.assertEqual(h.store.get('compatible')['economic_contract'], before)
        self.assertEqual(h.archive.read('TEST', 'compatible', h.document['path'])[0], raw)

    def test_existing_reconciliation_no_repeat_or_save(self):
        import review_continuation
        h = self.historical(192, 'windows')
        raw = ORIGINALS[release(192, 'windows')['review-continuation.md']]
        self.assertNotEqual(raw, review_continuation.policy_document())
        with patch.object(review_continuation, 'policy_document', return_value=raw):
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
        h.root = h.root / 'previous'
        h.root.mkdir()
        h.archive = supervision.EvaluationArchive(h.root / 'archive')
        h.restart()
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
        self.assertEqual(release(189), release(192))
        self.assertEqual(CURRENT, 194)
        for name in (*METHOD_FILES, *SUPPORT):
            self.assertNotEqual(release(192)[name], release(CURRENT)[name])
        for name, _ in POLICIES.values():
            self.assertEqual(release(192)[name], release(CURRENT)[name])
            self.assertEqual(release(CURRENT)[name], release(CURRENT, 'windows')[name])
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
                                    (186, 'windows', False), (192, 'git', True),
                                    (192, 'windows', False), (CURRENT, 'git', False)):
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

    def test_release_cutover_and_rollback(self):
        old = self.historical(192, 'windows')
        new = self.historical(CURRENT)
        before = [h.get() for h in (old, new)]
        self.assertIn((192, 'windows'), self.inspect(old, last=192)['releases'])
        with self.assertRaises(RunConflict):
            self.inspect(new, last=192)
        self.assertIn((CURRENT, 'git'), self.inspect(new)['releases'])
        self.assertEqual(before, [h.get() for h in (old, new)])
        for variant in ('git', 'windows'):
            files = release(192, variant)
            caps = capabilities()
            caps.pop('work_release')
            caps['methodology_hashes'] = canonical(files)
            for key, (name, _) in POLICIES.items():
                if 'policy_sha256' in caps[key]:
                    caps[key]['policy_sha256'] = files[name]
            from review_releases import check_discovery
            check_discovery(caps, current=False)
            with self.assertRaises(RunConflict):
                check_startup(caps, requirements(caps))
        # Neither a partial checkout nor a matched pair of old Windows policies
        # can become the current release by keeping new canonical hashes.
        caps = capabilities()
        for key in ('continuation', 'economic_contract_coverage'):
            caps[key]['policy_sha256'] = release(192, 'windows')[POLICIES[key][0]]
            with self.assertRaises(RunConflict):
                check_startup(caps, requirements(caps))

    def test_existing_transfer_uses_adopted_economic_version_only(self):
        from review_releases import continuation_startup
        h = self.historical(192)
        plan = dict(run_id='run', role=h.stage)
        caps = capabilities()
        caps.pop('work_release')
        caps['methodology_hashes'] = canonical(release(192))
        req = dict(requirements(caps), required_features=caps['features'])
        for adopted in (False, True):
            if adopted:
                h.adopt_after_proposal()
            before = h.get()
            manifest = h.archive.get('TEST', 'run')
            expected = 'economic_review_v2' if adopted else 'economic_review_v1'
            for version in ('economic_review_v1', 'economic_review_v2'):
                with self.subTest(adopted=adopted, version=version):
                    args = (plan, caps, dict(req, economic_review_version=version),
                            before, manifest, capabilities())
                    if version == expected:
                        self.assertEqual(continuation_startup(*args)['economic_review_version'], version)
                    else:
                        with self.assertRaises(RunConflict):
                            continuation_startup(*args)
                    self.assertEqual(h.get(), before)

    def test_v2_selection_without_adoption_cannot_upload_a_current_dispatch(self):
        from tools.review_control import transfer
        control = self.fixture(supervision.ControlHTTPTests)
        files, client, spec = control.transfer_fixture()
        caps = capabilities()
        req = dict(requirements(caps), required_features=caps['features'], economic_review_version='economic_review_v2')
        spec['dispatch']['requirements'] = files.file('v2-req.json', req)
        with self.assertRaisesRegex(RunConflict, 'economic'):
            transfer(files.root, spec, client)
        self.assertEqual(client.get(spec['run_id'])['revision'], 0)
        self.assertFalse((files.root / spec['report']).exists())
        self.assertFalse(client.request('/api/evaluations/NVDA/' + spec['run_id'])['evaluation']['files'])

    def test_running_reader_and_remote_role_contracts_are_required_for_startup(self):
        # A #193 process serving the #194 files used to report the same ten
        # hashes and policy metadata as the new reader after a pull.
        caps = capabilities()
        req = requirements(caps)
        previous = dict(caps)
        previous.pop('work_release', None)
        with self.assertRaises(RunConflict):
            check_startup(previous, req)
        from review_releases import CATALOG_SHA256
        proof = caps['work_release']
        self.assertEqual(proof, dict(reader=CURRENT, catalog_sha256=CATALOG_SHA256,
                                    supporting_hashes={name: release(CURRENT)[name] for name in SUPPORT}))
        for invalid in (dict(proof, reader=192), dict(proof, catalog_sha256='0'*64),
                        dict(proof, supporting_hashes={}), dict(proof, reader=float(CURRENT))):
            with self.subTest(proof=invalid), self.assertRaises(RunConflict):
                check_startup(dict(caps, work_release=invalid), req)
        for name in SUPPORT:
            stale = dict(proof['supporting_hashes'], **{name: release(192)[name]})
            with self.subTest(name=name), self.assertRaises(RunConflict):
                check_startup(dict(caps, work_release=dict(proof, supporting_hashes=stale)), req)

    def test_explicit_checkout_never_borrows_a_policy_from_the_running_application(self):
        from shutil import copytree
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            docs = copytree(ROOT / 'docs', root / 'docs')
            normal = capabilities()
            self.assertEqual(normal, capabilities(root))
            for key, (name, _) in POLICIES.items():
                with self.subTest(policy=name):
                    path = docs / name
                    original = path.read_bytes()
                    try:
                        path.write_bytes(original + b'local edit')
                        with self.assertRaises(RunConflict):
                            check_startup(capabilities(root), requirements(normal))
                        path.unlink()
                        with self.assertRaises(ValueError):
                            capabilities(root)
                    finally:
                        path.write_bytes(original)

    def test_remote_discovery_reads_its_own_role_contracts(self):
        from shutil import copytree
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            docs = copytree(ROOT / 'docs', root / 'docs')
            caps = capabilities()
            req = requirements(caps)
            for name in SUPPORT:
                path = docs / name
                for variant in ('git', 'windows'):
                    path.write_bytes(ORIGINALS[release(CURRENT, variant)[name]])
                    self.assertEqual(check_startup(capabilities(root), req)['status'], 'compatible')
                path.write_bytes(ORIGINALS[release(192)[name]])
                with self.assertRaises(RunConflict):
                    check_startup(capabilities(root), req)
                path.unlink()
                with self.assertRaises(ValueError):
                    capabilities(root)
                path.write_bytes(ORIGINALS[release(CURRENT)[name]])

    def test_live_reader_requires_all_release_features_even_with_minimal_request(self):
        caps = capabilities()
        for feature in caps['features']:
            missing = [v for v in caps['features'] if v != feature]
            with self.subTest(feature=feature), self.assertRaises(RunConflict):
                check_startup(dict(caps, features=missing), requirements(caps))

    def test_historical_transfer_binds_original_windows_adoption_before_upload(self):
        import review_continuation as policy
        from review_releases import continuation_startup
        h = self.historical(192, 'windows')
        files = release(192, 'windows')
        raw = ORIGINALS[files['review-continuation.md']]
        with patch.object(policy, 'policy_document', return_value=raw):
            h.apply('adopt_recovery_policy', policy_version=policy.VERSION, reason='Windows adoption',
                    document=h.put('original.md', raw))
        before = h.get()
        plan = dict(run_id='run', role=h.stage)
        manifest = h.archive.get('TEST', 'run')
        recorded = capabilities()
        recorded.pop('work_release', None)
        recorded['methodology_hashes'] = canonical(files)
        req = dict(requirements(recorded), required_features=list(review_preparation.FEATURES))
        live = capabilities()
        # The LF pair is valid in isolation, but contradicts the durable adoption.
        with self.assertRaises(RunConflict):
            continuation_startup(plan, recorded, req, before, manifest, live)
        for key in ('continuation', 'economic_contract_coverage'):
            recorded[key]['policy_sha256'] = files[POLICIES[key][0]]
        receipt = continuation_startup(plan, recorded, req, before, manifest, live)
        self.assertEqual(receipt['status'], 'compatible')
        self.assertEqual(h.get(), before)

    def test_wrong_installed_policy_cannot_pin_an_unusable_adoption(self):
        import review_continuation as policy
        h = self.fixture(supervision.WorkSupervisorTests)
        before = h.get()
        raw = ORIGINALS[release(192, 'windows')['review-continuation.md']]
        with patch.object(policy, 'policy_document', return_value=raw):
            with self.assertRaises(RunConflict):
                h.apply('adopt_recovery_policy', policy_version=policy.VERSION, reason='Wrong checkout',
                        document=h.put('stale.md', raw))
        self.assertEqual(h.get(), before)

    def test_known_prior_handoff_holds_new_dispatch(self):
        h = self.fixture(handoffs.HandoffTests)
        files = release(186)
        caps = capabilities()
        caps.pop('work_release')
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

    def test_old_canonical_set_cannot_be_admitted_through_unmanaged_route(self):
        h = self.fixture(supervision.WorkSupervisorTests)
        for pr in (159, 186, 192):
            with self.assertRaises(RunConflict):
                h.store.create('OLD', 1, canonical(release(pr)), run_id=f'old-{pr}', save_required=False)

    def test_current_run_cannot_hide_a_durable_adoption(self):
        import review_continuation as policy
        h = self.fixture(supervision.WorkSupervisorTests)
        h.apply('adopt_recovery_policy', policy_version=policy.VERSION, reason='Original',
                document=h.put('original.md', policy.policy_document()))
        with h.store.connect() as c:
            c.execute("UPDATE work_review_runs SET data=json_remove(data,'$.continuation')")
        before = h.get()
        with self.assertRaises(RunConflict):
            h.store.update('run', h.prepare())
        self.assertEqual(h.get(), before)

    def test_recovery_claim_rechecks_original_adoption(self):
        import review_continuation as policy
        from review_recovery import binding
        h = self.fixture(supervision.WorkSupervisorTests)
        h.apply('adopt_recovery_policy', policy_version=policy.VERSION, reason='Original',
                document=h.put('original.md', policy.policy_document()))
        lease = h.active()['lease_id']
        files = [h.put('answer.json', b'{"a":1}'), h.put('handoff.json', b'{}')]
        h.apply('checkpoint_assignment', files=files, lease_id=lease)
        h.apply('classify_blocker', lease_id=lease, blocker=dict(id='lost',
                category='infrastructure_interruption', owner='lead', reason='Lost response',
                remediation='Check host', completion_criteria='Confirmed', evidence=files))
        identity = binding(h.get(), h.stage)
        stop = dict(receipt_source='host_controller', binding=identity, host_agent_id=identity['agent_id'],
                    state='stopped', host_event_id='confirmed')
        claim = h.event('recovery_dispatch', host_receipt=h.put('stop.json', json.dumps(stop).encode()),
                        lease_id=lease, dispatch_id=policy.dispatch_identity(identity),
                        reason='Resume validation', claimant_id='test')
        with h.store.connect() as c:
            c.execute("UPDATE work_review_events SET digest='damaged' WHERE revision=1")
        before = h.get()
        with self.assertRaises(RunConflict):
            h.store.update('run', claim)
        self.assertEqual(h.get(), before)

    def test_v2_opt_in_still_requires_the_deployed_default_and_typed_metadata(self):
        caps = capabilities()
        req = dict(requirements(caps), economic_review_version='economic_review_v2',
                   required_features=['economic_contract_coverage_v1'])
        for bad in (dict(caps, economic_review_version='unsupported'),
                    dict(caps, work_supervisor=dict(caps['work_supervisor'], automatic_dispatch=0))):
            with self.subTest(default=bad['economic_review_version']), self.assertRaises(ValueError):
                check_startup(bad, req)

    def test_actual_transfer_rejects_stale_live_capabilities_before_upload(self):
        from tools.review_control import transfer
        control = self.fixture(supervision.ControlHTTPTests)
        files, client, spec = control.transfer_fixture()
        request = client.request

        def changed(path, *args, **kwargs):
            if path == '/api/work-review/capabilities':
                return dict(capabilities(), methodology_hashes=canonical(release(159)))
            return request(path, *args, **kwargs)

        with patch.object(client, 'request', side_effect=changed), self.assertRaises(ValueError):
            transfer(files.root, spec, client)
        self.assertEqual(client.get(spec['run_id'])['revision'], 0)
        self.assertFalse((files.root / spec['report']).exists())
        self.assertFalse(client.request('/api/evaluations/NVDA/' + spec['run_id'])['evaluation']['files'])

    def test_isolated_transfer_from_prior_release_needs_original_neutral_receipt(self):
        from test_fresh_review import Fresh, financial, fresh, inputs, canonical_hash
        from work_review_preflight import FEATURES
        from review_preparation import continuation_report
        for variant in ('git', 'windows'):
            with self.subTest(variant=variant):
                previous = release(192, variant)
                pins = canonical(previous)
                t = self.fixture(Fresh)
                h = t.h
                # Build a pre-upgrade journal with pristine archive bytes. Restore
                # the normal admission guards before attempting a transfer.
                h.archive = h.store.archive = supervision.EvaluationArchive(h.root / 'prior')
                h.archive.create('TEST', 'run', 1, h.cutoff, pins)
                t.args['input_hashes'] = dict(pins, cutoff='1' * 64)
                h.pins = pins
                for name in pins:
                    h.put(name, ORIGINALS[pins[name]])
                support = {name: release(192)[name] for name in SUPPORT}
                h.contracts = {name: h.put(name, ORIGINALS[previous[name]]) for name in SUPPORT}
                policy = fresh.POLICY
                t.policy = h.put(policy, ORIGINALS[previous[policy]])
                with patch('review_releases.check_admission'), patch('work_supervisor.supporting_hashes',
                                                                    return_value=support):
                    run = t.begin()
                h.stage = 'evidence_assembler'
                files = self.fixture(handoffs.DispatchTests)
                caps = capabilities()
                caps.pop('work_release')
                caps['methodology_hashes'] = pins
                for key in ('continuation', 'economic_contract_coverage'):
                    caps[key]['policy_sha256'] = previous[POLICIES[key][0]]
                req = {key: caps[key] for key in ('capabilities_version', 'economic_review_version',
                       'policy_version', 'candidate_preflight_version', 'methodology_hashes')}
                req['required_features'] = [*FEATURES, fresh.VERSION]
                role = financial.evidence_research_input(t.payload['core_evidence_pack'],
                                                             t.payload['evidence_provenance']['source_manifest'])
                plan = dict(files.plan, run_id='run', role=h.stage, requirements=files.file('fresh-req.json', req),
                            input=files.file('inventory.json', role), capabilities=files.file('neutral.json', caps),
                            methodology=[files.raw_file(n, ORIGINALS[pins[n]]) for n in sorted(pins)],
                            contracts=[files.raw_file(n, ORIGINALS[previous[n]]) for n in
                                       (review_preparation.DISPATCH_ROLES[h.stage], policy)],
                            outputs=[dict(path=k+'.json', format='json') for k in ('answer', 'handoff')])
                meta = h.archive.get('TEST', 'run')
                with self.assertRaises(ValueError):
                    files.dispatch(plan)
                report = continuation_report(files.root, plan, run, meta, capabilities())
                deps = [h.put(pin['path'], (files.root/pin['path']).read_bytes()) for pin in report['files']]
                dispatch = t.put('dispatch', report)
                kwargs = dict(h.prepare(), role_input=plan['input'], dispatch=dispatch, dependencies=deps+[dispatch],
                              isolation=inputs.isolation(run, h.stage, 'worker', canonical_hash(role)))
                # A lookalike receipt can carry unapproved context to an isolated author.
                bad_caps = files.file('extra.json', dict(caps, prior_target=12))
                bad_plan = dict(plan, capabilities=bad_caps)
                with self.assertRaisesRegex(RunConflict, 'neutral fresh'):
                    continuation_report(files.root, bad_plan, run, meta, capabilities())
                with self.assertRaisesRegex(RunConflict, 'fresh startup fields'):
                    extra = dict(plan, requirements=files.file('extra-req.json', dict(req, note='extra')))
                    continuation_report(files.root, extra, run, meta, capabilities())
                stale = capabilities()
                del stale['work_release']
                with self.assertRaises(RunConflict):
                    continuation_report(files.root, plan, run, meta, stale)
                bad = t.put('changed', dict(report, plan=bad_plan))
                h.put(bad_caps['path'], (files.root/bad_caps['path']).read_bytes())
                with self.assertRaisesRegex(RunConflict, 'neutral fresh'):
                    h.store.update('run', dict(kwargs, dispatch=bad, dependencies=deps+[bad_caps, bad]))
                self.assertEqual(h.get()['revision'], run['revision'])
                result = h.store.update('run', kwargs)
                self.assertEqual(result['stages'][h.stage]['status'], 'reserved')
                self.assertEqual(result['input_hashes'], run['input_hashes'])

    def test_transfer_for_existing_older_supervised_run_keeps_both_checks(self):
        import base64
        import web_server as web
        from tools.review_control import HTTPStore, transfer
        from test_evaluation_archive_http import ArchiveHTTPTests
        server = self.fixture(ArchiveHTTPTests)
        self.addCleanup(server.tearDown)
        client = HTTPStore(server.url)
        files = self.fixture(handoffs.DispatchTests)
        docs = release(186)
        pins = canonical(docs)
        store = web.review_store_for_work()
        saved = store._prepare_run('NVDA', 1, pins, run_id='previous', supervised=True, save_required=False)
        del saved['supporting_hashes']
        with store.connect() as c:
            c.execute('INSERT INTO work_review_runs VALUES(?,?,?,?,?)',
                      ('previous', 'NVDA', 0, saved['updated_at'], json.dumps(saved)))
        store.archive.create('NVDA', 'previous', 1, CUTOFF, pins)
        for name in (*pins, *SUPPORT):
            raw = ORIGINALS[docs[name]]
            store.archive.upload('NVDA', 'previous', name, docs[name], len(raw), 0, base64.b64encode(raw).decode())
        caps = capabilities()
        caps.pop('work_release')
        caps.pop('fresh_review')
        caps['features'].remove('fresh_review_v1')
        caps['methodology_hashes'] = pins
        for key in ('continuation', 'economic_contract_coverage'):
            caps[key]['policy_sha256'] = docs[POLICIES[key][0]]
        req = dict(requirements(caps), required_features=list(review_preparation.FEATURES))
        stage = 'evidence_assembler'
        role = review_preparation.DISPATCH_ROLES[stage]
        plan = dict(files.plan, run_id='previous', role=stage,
                    input=files.file('research.json', supervision.research_input('NVDA')),
                    requirements=files.file('original-req.json', req),
                    capabilities=files.file('original-caps.json', caps),
                    methodology=[files.raw_file(n, ORIGINALS[pins[n]]) for n in sorted(pins)],
                    contracts=[files.raw_file(role, ORIGINALS[docs[role]])],
                    outputs=[dict(path=x, format='json') for x in ('a.json', 'h.json')])
        spec = dict(action='prepare_assignment', run_id='previous', stage=stage, event_id='request-1',
                    expected_revision=0, report='dispatch.json', agent_id='test', dispatch=plan,
                    additional=[], kinds={'a.json':'output','h.json':'handoff'})
        with self.assertRaises(ValueError):
            files.dispatch(plan)
        request = client.request

        def stale(path, *args, **kwargs):
            if path == '/api/work-review/capabilities':
                return caps
            return request(path, *args, **kwargs)

        with patch.object(client, 'request', side_effect=stale), self.assertRaises(ValueError):
            transfer(files.root, spec, client)
        self.assertEqual(client.get('previous')['revision'], 0)
        self.assertFalse((files.root / spec['report']).exists())
        prepared = transfer(files.root, spec, client)
        after = client.get('previous')
        self.assertEqual(after['input_hashes'], pins)
        self.assertNotIn('supporting_hashes', after)
        self.assertEqual(after['revision'], 1)
        self.assertEqual(after['stages'][stage]['status'], 'reserved')
        self.assertEqual(after['stages'][stage]['execution_attempts'], 0)
        binding = prepared['contract']['binding']
        client.update('previous', dict(action='activate', stage=stage, lease_id=binding['lease_id'],
                      activation_id='activate-test', expected_revision=1, event_id='activate-test'))
        handoff = dict(version='review_handoff_v1', dispatch=prepared['dispatch'],
                       outputs=[files.file('a.json', {'result': 1}), files.file('h.json', {'id': 'test'})])
        checkpoint = dict(action='checkpoint_assignment', run_id='previous', stage=stage,
                          expected_revision=2, event_id='request-2', report='audit.json',
                          binding=binding, handoff=handoff)
        with patch.object(client, 'request', side_effect=stale):
            result = transfer(files.root, checkpoint, client)
        self.assertIn('manifest', result)
        self.assertEqual(client.get('previous')['supervision']['author_executions'], 1)

    def test_reserved_event_fields_never_strand_a_journal_after_adoption(self):
        import review_continuation as policy
        h = self.fixture(supervision.WorkSupervisorTests)
        event = h.event('adopt_recovery_policy', policy_version=policy.VERSION, reason='Original',
                        document=h.put('original.md', policy.policy_document()))
        for field in ('at', 'revision'):
            with self.assertRaisesRegex(ValueError, 'server-assigned'):
                h.store.update('run', dict(event, **{field: 1}))
            self.assertEqual(h.get()['revision'], 0)
        h.store.update('run', event)
        self.assertEqual(h.store.update('run', event)['revision'], 1)
        h.active()
        self.assertEqual(h.get()['stages'][h.stage]['execution_attempts'], 1)

    def test_historical_route_receipt_uses_its_own_policy_bytes(self):
        h = self.fixture(handoffs.HandoffTests)
        caps = capabilities()
        req = dict(requirements(caps), required_features=[*review_preparation.FEATURES, 'targeted_review_v1'])
        plan = dict(h.plan, requirements=h.file('targeted-req.json', req))
        saved = h.file('targeted.json', h.dispatch(plan))
        with patch('targeted_review.metadata', return_value={}):
            self.assertFalse(h.handoff(dict(h.handoff_plan, dispatch=saved))['stage_completion_permitted'])
            with self.assertRaises(ValueError):
                h.dispatch(plan)

    def test_prepare_cannot_repopulate_a_missing_adopted_original(self):
        import review_continuation as policy
        import web_server as web
        from tools.review_control import transfer
        from tools.review_recovery import put_file
        control = self.fixture(supervision.ControlHTTPTests)
        files, client, spec = control.transfer_fixture()
        run_id = spec['run_id']
        raw = policy.policy_document()
        pin = files.raw_file('adopted.md', raw)
        put_file('/api/evaluations/NVDA/' + run_id, pin, raw, client.request)
        client.update(run_id, dict(action='adopt_recovery_policy', expected_revision=0, event_id='adopt',
                      policy_version=policy.VERSION, document=pin, reason='Explicit'))
        archive = web.evaluation_archive()
        manifest = archive.get('NVDA', run_id)
        del manifest['files'][pin['path']]
        archive.path('NVDA', run_id, pin['path']).unlink()
        archive.path('NVDA', run_id, 'manifest.json').write_bytes(json.dumps(manifest).encode())
        with self.assertRaises(ValueError):
            transfer(files.root, dict(spec, expected_revision=1, additional=[pin]), client)
        self.assertEqual(archive.get('NVDA', run_id), manifest)
        self.assertEqual(client.get(run_id)['revision'], 1)

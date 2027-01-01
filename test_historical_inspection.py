"""No company data, review execution or replay. Only synthetic original receipts."""
import base64
import io
import json
import uuid
from pathlib import Path
import tempfile
import unittest
import zipfile

from agentic_review_provenance import canonical_hash
from evaluation_archive import EvaluationArchive
from maintenance.work_releases.inspect_history import inspect_history
from review_preparation import _pin, _InputFiles, _dispatch, dispatch_receipt, dispatch_report
from review_proposal import fingerprint
from review_release_history import check_execution, check_reconciliation, inspect_originals
from review_releases import SUPPORT, check_contract
from review_runs import ReviewRunStore, RunConflict
from test_review_releases import CUTOFF, ORIGINALS, canonical, release, requirements
from work_review_preflight import _recorded_startup, capabilities, check_startup


def encode(obj):
    return json.dumps(obj).encode()


class HistoricalTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.db = self.root / 'operations.db'
        self.archive = EvaluationArchive(self.root / 'archive')
        self.store = ReviewRunStore(self.db, archive=self.archive)
        self.pins = canonical(release(124))
        self.run = self.store._prepare_run('TEST', 1, self.pins, 'run', save_required=False)
        self.run['stages']['evidence_verifier'].update(attempt=2, status='blocked')
        self.persist()
        self.archive.create('TEST', 'run', 1, CUTOFF, self.pins)
        self.docs = {name: ORIGINALS[d] for name, d in self.pins.items()}
        self.docs.update({name: ORIGINALS[release(117)[name]] for name in SUPPORT})
        current = capabilities()
        self.caps = {k: current[k] for k in ('capabilities_version', 'economic_review_version',
                     'policy_version', 'candidate_preflight_version')}
        self.caps.update(methodology_hashes=self.pins, features=['challenge_reviews_v1',
                         'company_review_history_v1', 'review_preparation_v1', 'review_measurements_v1'])

    def persist(self):
        with self.store.connect() as c:
            c.execute('INSERT OR REPLACE INTO work_review_runs VALUES (?,?,?,?,?)',
                      ('run', 'TEST', 0, 0, json.dumps(self.run)))

    def put(self, name, raw, role='other'):
        pin = _pin(name, raw)
        self.archive.upload('TEST', 'run', name, pin['sha256'], len(raw), 0,
                            base64.b64encode(raw).decode(), role)
        return pin

    def bundle(self, extra=(), role='audit', name='checkpoint.zip'):
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            for path, data in [*self.docs.items(), *extra]:
                z.writestr(path, data)
        pin = self.put(name, out.getvalue(), role)
        self.record(pin)
        return pin

    def record(self, pin):
        rev = self.run['revision'] + 1
        entry = dict(action='complete', stage='evidence_assembler', artifacts=[pin], expected_revision=rev-1)
        event_id = str(uuid.uuid4())
        if rev % 2 == 0:
            entry['event_id'] = event_id
        saved = dict(entry, event_id=event_id, revision=rev, at=1.0)
        with self.store.connect() as c:
            c.execute('INSERT INTO work_review_events VALUES (?,?,?,?,?)',
                      ('run', event_id, fingerprint(entry), rev, json.dumps(saved)))
        self.run['revision'] = rev
        self.run['stages']['evidence_assembler'].setdefault('artifacts', []).append(pin)
        self.persist()

    def report(self, *, prefix='', missing=(), edit=None):
        req = dict(requirements(self.caps), required_features=self.caps['features'])
        inputs = {'requirements.json': encode(req), 'caps.json': encode(self.caps),
                  'input.json': encode({'original': True})}
        plan = dict(version='review_dispatch_v1', run_id='run', role='evidence_assembler',
                    requirements=_pin('requirements.json', inputs['requirements.json']),
                    capabilities=_pin('caps.json', inputs['caps.json']),
                    input=_pin('input.json', inputs['input.json']),
                    methodology=[_pin(prefix + n, self.docs[n]) for n in self.pins],
                    contracts=[_pin('work-review-preflight.md', self.docs['work-review-preflight.md'])],
                    outputs=[dict(path='out.json', format='json')])
        report = _InputFiles(self.root).report()
        report['files'] = [plan['requirements'], plan['capabilities'], *plan['methodology'],
                           *plan['contracts'], plan['input']]
        dispatch_receipt(report, plan, _recorded_startup(self.caps, req), self.pins,
                         canonical_hash({'original': True}))
        inputs['plan.json'] = encode(plan)
        report['plan_file'] = _pin('plan.json', inputs['plan.json'])
        if edit:
            edit(report)
        inputs['report.json'] = encode(report)
        for name, data in inputs.items():
            if name not in missing:
                self.put(name, data)
        return plan

    def inspect(self, bundle=None, reports=('report.json',), rev=None):
        if rev is None:
            rev = self.run['revision']
        return inspect_history(self.db, self.archive.root, 'run', rev, reports, bundle=bundle)

    def snapshot(self):
        return {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def test_exact_checkpoint_and_prior_guide_no_new_authority(self):
        pin = self.bundle()
        self.report()
        before = self.snapshot()
        result = self.inspect(pin)
        self.assertEqual(result['reports'][0]['status'], 'matched')
        self.assertEqual(result['bundle'], pin)
        self.assertIn('work-review-preflight.md', result['members'])
        self.assertEqual(result['members']['work-review-preflight.md'],
                         _pin('work-review-preflight.md', self.docs['work-review-preflight.md']))
        self.assertFalse(result['execution_permitted'])
        self.assertEqual(self.snapshot(), before)
        with self.store.connect() as c:
            for guard in (check_execution, check_reconciliation, inspect_originals):
                with self.assertRaises(RunConflict):
                    guard(c, self.archive, self.run)
        self.assertEqual(self.store.get('run')['stages']['evidence_verifier']['attempt'], 2)

    def test_flat_methods_with_exact_adopted_sources_prefix_keep_missing_plan_on_hold(self):
        for name, data in self.docs.items():
            self.put(name, data)
        self.report(prefix='adopted_sources/', missing=['plan.json'])
        item = self.inspect()['reports'][0]
        self.assertEqual(item['status'], 'hold')
        self.assertTrue(item['inputs_matched'])
        self.assertEqual([p['path'] for p in item['unresolved']], ['plan.json'])

    def test_missing_inputs_are_not_recovered_by_hash_or_basename(self):
        pin = self.bundle([('folder/input.json', encode({'original': True}))])
        self.report(missing=['input.json', 'caps.json'])
        self.put('backup_caps.json', encode(self.caps))
        item = self.inspect(pin)['reports'][0]
        self.assertEqual(item['status'], 'hold')
        self.assertFalse(item['inputs_matched'])
        self.assertEqual({p['path'] for p in item['unresolved']}, {'input.json', 'caps.json'})

    def test_exact_flat_report_preserves_startup_without_relaxing_new_work_or_handoff(self):
        for name, data in self.docs.items():
            self.put(name, data)
        plan = self.report()
        folder = self.archive.path('TEST', 'run')
        saved = json.loads((folder / 'report.json').read_bytes())
        item = self.inspect()['reports'][0]
        self.assertEqual(item['status'], 'matched')
        self.assertEqual(item['startup_receipt'], saved['startup_receipt'])
        self.assertEqual(item['required_features'], self.caps['features'])
        with self.assertRaises(RunConflict):
            check_contract('work-review-preflight.md', self.docs['work-review-preflight.md'], self.caps)
        with self.assertRaises(RunConflict):
            check_startup(self.caps, dict(requirements(self.caps), required_features=self.caps['features']))
        with self.assertRaises(RunConflict):
            dispatch_report(folder, plan)
        with self.assertRaises(RunConflict):
            _dispatch(folder, plan, _InputFiles(folder), historical=True)

    def test_missing_or_changed_container_and_other_role_fail_closed(self):
        pin = self.bundle()
        other = self.bundle(role='other', name='not-audit.zip')
        for wrong in (None, other, dict(pin, sha256='0' * 64), dict(pin, bytes=pin['bytes'] + 1),
                      dict(pin, path='other.zip'), dict(pin, path='../checkpoint.zip')):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                self.inspect(wrong, ())
        self.archive.path('TEST', 'run', pin['path']).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.inspect(pin, ())

    def test_unsafe_duplicate_or_linked_members_reject_the_whole_container(self):
        link = zipfile.ZipInfo('link')
        link.create_system = 3
        link.external_attr = 0o120777 << 16
        # ZipInfo's constructor rewrites backslashes on Windows. Set the wire name explicitly.
        backslash = zipfile.ZipInfo()
        backslash.filename = 'folder\\file'
        cases = [['../original'], ['/root'], ['CON.md'], ['C:/dir/file'], [backslash],
                 ['x//y'], ['x/./y'], ['x', 'x/file'], ['alias', 'ALIAS'], [link],
                 ['WORK-REVIEW-PREFLIGHT.md']]
        for i, paths in enumerate(cases):
            pin = self.bundle([(p, b'irrelevant') for p in paths], name=f'unsafe{i}.zip')
            with self.subTest(i=i), self.assertRaises(ValueError):
                self.inspect(pin, ())

    def test_bad_member_limits_and_corrupt_zip(self):
        from unittest.mock import patch
        pin = self.bundle()
        with patch('maintenance.work_releases.archived_inputs.MAX_MEMBERS', 2), self.assertRaises(ValueError):
            self.inspect(pin, ())
        malformed = self.put('malformed.zip', b'invalid', 'audit')
        self.record(malformed)
        with self.assertRaises(ValueError):
            self.inspect(malformed, ())

    def test_do_not_mix_checkpoints_or_override_a_registered_original(self):
        full = self.bundle()
        name = next(iter(self.pins))
        raw = self.docs.pop(name)
        partial = self.bundle(name='partial.zip')
        with self.assertRaises(ValueError):
            self.inspect(partial, ())
        self.put(name, raw + b'edit')
        with self.assertRaises(ValueError):
            self.inspect(full, ())

    def test_reject_damaged_methods_other_guide_and_mixed_releases(self):
        name = next(iter(self.pins))
        original = self.docs[name]
        self.docs[name] = original + b'changed'
        with self.assertRaises(ValueError):
            self.inspect(self.bundle(), ())
        self.docs[name] = original
        self.docs['work-review-preflight.md'] = ORIGINALS[release(124)['work-review-preflight.md']]
        with self.assertRaises(ValueError):
            self.inspect(self.bundle(name='different.zip'), ())
        self.run['input_hashes'][name] = release(194)[name]
        self.persist()
        with self.assertRaises(ValueError):
            self.inspect(None, ())

    def test_revision_and_unadopted_or_supervised_state_are_not_interchangeable(self):
        pin = self.bundle()
        with self.assertRaises(ValueError):
            self.inspect(pin, (), rev=0)
        for key, value in (('supervisor_version', 'work_supervisor_v1'), ('supporting_hashes', {}),
                           ('save_required', True), ('fresh', {}), ('targeted', {}), ('continuation', {}),
                           ('revision', 2), ('base_version_id', 2), ('id', 'another')):
            before = self.run.copy()
            self.run[key] = value
            self.persist()
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.inspect(pin, (), rev=self.run['revision'])
            self.run = before

    def test_no_generic_directory_rewrite(self):
        for name, data in self.docs.items():
            self.put(name, data)
        self.report(prefix='other_directory/')
        self.assertEqual(self.inspect()['reports'][0]['status'], 'hold')

    def test_pinned_observation_cannot_omit_the_actual_challenge_declaration(self):
        self.caps['features'].remove('challenge_reviews_v1')
        self.report()
        self.assertEqual(self.inspect(self.bundle())['reports'][0]['status'], 'hold')

    def test_valid_plan_cannot_certify_a_changed_report_or_grant_reading(self):
        self.report(edit=lambda q: q.update(agent_read_status='verified', stage_completion_permitted=True))
        self.assertEqual(self.inspect(self.bundle())['reports'][0]['status'], 'hold')

    def test_another_run_with_identical_methods_is_not_an_original(self):
        self.report(edit=lambda q: q['plan'].update(run_id='other'))
        self.assertEqual(self.inspect(self.bundle())['reports'][0]['status'], 'hold')

    def test_reject_inconsistent_plan_file_even_if_registered(self):
        replacement = encode({'run_id': 'other'})
        self.report(missing=['plan.json'], edit=lambda q: q.update(plan_file=_pin('plan.json', replacement)))
        self.put('plan.json', replacement)
        self.assertEqual(self.inspect(self.bundle())['reports'][0]['status'], 'hold')

    def test_cli_separates_missing_reports_from_missing_originals_and_creates_no_database(self):
        from contextlib import redirect_stdout
        from maintenance.work_releases.inspect_history import main
        pin = self.bundle()
        missing = self.root / 'absent.db'
        args = ['--archive', str(self.archive.root), '--run-id', 'run', '--revision', str(self.run['revision']),
                '--bundle', pin['path'], pin['sha256'], str(pin['bytes'])]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main([*args, '--journal', str(missing)]), 2)
            self.assertFalse(missing.exists())
            args += ['--journal', str(self.db)]
            self.assertEqual(main(args), 0)
            self.assertEqual(main([*args, '--bundle', pin['path'], pin['sha256'], str(pin['bytes'])]), 2)
            self.assertEqual(main([*args, '--report', 'missing.json']), 1)

    def test_checkpoint_must_also_be_an_original_in_the_same_journal(self):
        pin = self.bundle()
        self.run['stages']['evidence_assembler']['artifacts'] = []
        self.persist()
        with self.assertRaises(ValueError):
            self.inspect(pin, ())
        self.record(dict(pin, sha256='b' * 64))
        with self.assertRaises(ValueError):
            self.inspect(pin, ())

    def test_zip_cannot_stand_in_for_missing_journal_artifact(self):
        pin = self.bundle()
        name = next(iter(self.pins))
        self.record(_pin(name, self.docs[name]))
        with self.assertRaises(ValueError):
            self.inspect(pin, ())

    def test_exact_recorded_method_layout_and_context_remain_distinct(self):
        self.run['input_hashes'] = dict(self.pins, news_revision='c' * 64)
        self.persist()
        for name, data in self.docs.items():
            self.put(name, data)
        self.report(prefix='adopted_sources/')
        result = self.inspect(reports=('report.json', 'absent.json'))
        self.assertEqual(result['status'], 'hold')
        self.assertEqual(result['originals']['unverified_context_pins'], ['news_revision'])
        self.assertEqual(result['reports'][0]['method_layout'], 'adopted_sources')
        self.assertEqual(result['reports'][0]['status'], 'matched')
        with self.assertRaises(ValueError):
            self.inspect(reports=('report.json', 'REPORT.json'))

    def test_conflicting_flat_input_and_checkpoint_cannot_be_cherry_picked(self):
        pin = self.bundle([('input.json', b'{"replacement":true}')])
        self.report()
        item = self.inspect(pin)['reports'][0]
        self.assertEqual(item['status'], 'hold')
        self.assertEqual(item['unresolved'], [_pin('input.json', encode({'original': True}))])

    def test_preparation_size_budget_is_checked_before_reading_role_inputs(self):
        from unittest.mock import patch
        pin = self.bundle()
        self.report()
        with patch('maintenance.work_releases.inspect_history.MAX_INPUT_BYTES', 1):
            self.assertEqual(self.inspect(pin)['reports'][0]['status'], 'hold')

    def test_complete_checkpoint_accepts_identical_direct_copy_but_never_assembles_partial_set(self):
        pin = self.bundle()
        name = next(iter(self.pins))
        self.put(name, self.docs.pop(name))
        self.assertEqual(self.inspect(pin, ())['status'], 'inspected')
        with self.assertRaises(ValueError):
            self.inspect(self.bundle(name='partial.zip'), ())

    def test_checkpoint_requires_the_original_receipt_in_a_verified_event(self):
        pin = self.bundle()
        self.assertEqual(self.inspect(pin, ())['status'], 'inspected')
        with self.store.connect() as c:
            c.execute('UPDATE work_review_events SET digest=?', ('0' * 64,))
        with self.assertRaises(ValueError):
            self.inspect(pin, ())
        with self.store.connect() as c:
            event = json.loads(c.execute('SELECT data FROM work_review_events').fetchone()[0])
            event['artifacts'] = []
            request = {k: v for k, v in event.items() if k not in ('revision', 'at', 'event_id')}
            c.execute('UPDATE work_review_events SET data=?, digest=?', (json.dumps(event), fingerprint(request)))
        with self.assertRaises(ValueError):
            self.inspect(pin, ())

    def test_explicit_and_server_ids_and_all_event_fingerprints_are_checked(self):
        self.bundle()
        pin = self.bundle(name='copy.zip')
        self.assertEqual(self.inspect(pin, ())['status'], 'inspected')
        with self.store.connect() as c:
            c.execute('UPDATE work_review_events SET digest=? WHERE revision=1', ('1' * 64,))
        with self.assertRaises(ValueError):
            self.inspect(pin, ())

    def test_inspection_does_not_block_writer_and_detects_a_changed_run(self):
        from unittest.mock import patch
        from maintenance.work_releases import inspect_history as reader
        pin = self.bundle()
        self.report()
        original = reader._report
        committed = []

        def concurrent_update(*args):
            with self.store.connect() as c:
                c.execute('PRAGMA busy_timeout=50')
                c.execute('UPDATE work_review_runs SET data=?', (json.dumps(dict(self.run, status='blocked')),))
            committed.append(True)
            return original(*args)

        with patch.object(reader, '_report', concurrent_update), self.assertRaises(ValueError):
            self.inspect(pin)
        self.assertEqual(committed, [True])

    def test_member_cannot_hide_extra_content_behind_declared_size_and_crc(self):
        import struct
        import zlib
        from maintenance.work_releases.archived_inputs import _members
        for compression in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            out = io.BytesIO()
            with zipfile.ZipFile(out, 'w', compression=compression) as z:
                z.writestr('contract.md', b'prefix plus omitted text')
            data = bytearray(out.getvalue())
            # Both headers declare a valid checksum for just the prefix.
            for crc in (14, data.index(b'PK\x01\x02') + 16):
                struct.pack_into('<I', data, crc, zlib.crc32(b'prefix'))
                struct.pack_into('<I', data, crc + 8, len(b'prefix'))
            with self.subTest(compression=compression), self.assertRaises(ValueError):
                _members(data)

    def test_adopted_policy_must_be_direct_and_match_any_checkpoint_copy(self):
        name = 'review-continuation.md'
        raw = ORIGINALS[release(140)[name]]
        document = self.put(name, raw)
        event = dict(action='adopt_recovery_policy', expected_revision=0, event_id='policy',
                     policy_version='review_continuation_v1', reason='original', document=document)
        with self.store.connect() as c:
            c.execute('INSERT INTO work_review_events VALUES (?,?,?,?,?)',
                      ('run', 'policy', fingerprint(event), 1, json.dumps(dict(event, revision=1, at=1.0))))
        self.run.update(revision=1, continuation=dict(policy_version=event['policy_version'],
                        reason='original', document=document, adopted_at=1.0,
                        input_hashes=self.pins, amendments=[]))
        good = self.bundle([(name, raw)])
        self.assertEqual(self.inspect(good, ())['status'], 'inspected')
        with self.assertRaises(ValueError):
            self.inspect(self.bundle([(name, raw + b'edit')], name='changed.zip'), ())
        self.archive.path('TEST', 'run', name).unlink()
        with self.assertRaises(FileNotFoundError):
            self.inspect(good, ())

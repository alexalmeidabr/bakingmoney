"""Only fictional examples, in an isolated temporary directory."""
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from economic_review import challenge_input_hash
from review_drafts import private_draft_report
from review_preparation import _pin


class EconomicPairTests(unittest.TestCase):
    def test_reference_matches_frozen_files_and_existing_private_checker(self):
        from maintenance.economic_pair import reference as ref
        for name in ref.CASES:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as folder:
                parents, expected, draft = ref.example(name)
                for path, data in {**parents, **expected}.items():
                    self.assertEqual(_pin(path, data), ref.pins()[name][path])
                work = json.loads(expected['challenge-work.json'])
                review = work if 'fresh_material' in work else work['economic_review']
                self.assertEqual(challenge_input_hash(review), draft['input_hash'])
                self.assertNotIn('challenge', review)
                self.assertEqual(5, len(review['scenario_models']))
                self.assertFalse(review['context']['runs'][-1]['retained'])
                root = Path(folder)
                (root / 'challenge-work.json').write_bytes(expected['challenge-work.json'])
                raw = json.dumps(draft).encode()
                (root / 'draft.json').write_bytes(raw)
                report = private_draft_report(root, dict(role='economic_challenger',
                    input=ref.pins()[name]['challenge-work.json'], draft=_pin('draft.json', raw)))
                self.assertEqual('checked', report['feedback']['status'], report)


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        from maintenance.economic_pair import compare, reference
        self.compare = compare
        self.ref = reference
        self.name = 'wrapper-operating-v1'

    def test_six_cases_twice_with_independent_readback(self):
        self.assertEqual(len(self.ref.CASES), 6)
        for name in self.ref.CASES:
            with self.subTest(case=name):
                report = self.compare.compare(name)
                self.assertEqual(report['status'], 'match', report)
                self.assertEqual(len(report['copies']), 2)
                for receipts in report['copies']:
                    self.assertEqual(list(receipts), ['economic-before.json', 'challenge-work.json'])
                    for path, pin in receipts.items():
                        self.assertEqual(pin, self.ref.pins()[name][path])

    def test_candidate_receives_only_original_dependencies(self):
        original = self.compare.reconstruct
        seen = []

        def observe(files):
            seen.append(tuple(files))
            return original(files)

        with patch.object(self.compare, 'reconstruct', observe):
            self.assertEqual(self.compare.compare(self.name)['status'], 'match')
        self.assertEqual(seen, [('assignment.json', 'request.json', 'response.json')] * 2)

    def test_shared_changes_hold_before_reconstruction(self):
        parents, expected, draft = self.ref.example('fresh-operating-v2')
        for path, old, new in [
            ('assignment.json', b'economic_challenger', b'lead'),
            ('assignment.json', b'"outlier_filter": true', b'"outlier_filter": false'),
            ('assignment.json', b'synthetic-opt-in', b'stale-adoption'),
            ('request.json', b'"base_version_id": 1', b'"base_version_id": 2'),
            ('request.json', b'economic_review_v2', b'economic_review_v1'),
            ('request.json', b'"source_id": "results"', b'"source_id": "another"'),
            ('request.json', b'scenario-e', b'scenario-d'),
            ('response.json', b'"retained": false', b'"retained": true'),
            ('response.json', b'"save_permitted": false', b'"save_permitted": true'),
        ]:
            with self.subTest(path=path, old=old):
                self.assertIn(old, parents[path])
                changed = {**parents, path: parents[path].replace(old, new, 1)}
                with patch.object(self.ref, 'example', return_value=(changed, expected, draft)), \
                        patch.object(self.compare, 'reconstruct') as builder:
                    report = self.compare.compare('fresh-operating-v2')
                    self.assertEqual(report['status'], 'hold', report)
                    self.assertIn(path, report['detail'])
                    builder.assert_not_called()

    def test_missing_order_or_damaged_reference_never_falls_back(self):
        for path in ('request.json', 'economic-before.json', 'challenge-work.json'):
            parents, expected, draft = self.ref.example(self.name)
            if path in parents:
                del parents[path]
            else:
                expected[path] = expected[path][:-1]
            with self.subTest(path=path), patch.object(
                    self.ref, 'example', return_value=(parents, expected, draft)):
                self.assertEqual(self.compare.compare(self.name)['status'], 'hold')

    def test_candidate_drift_rejects_even_equivalent_json(self):
        before, work = 'economic-before.json', 'challenge-work.json'
        original = self.compare.reconstruct
        for path, change, reason in [
            (work, lambda b: b.replace(b'"source_id": "results",\n      "document_id": "test-results"',
                                       b'"document_id": "test-results",\n      "source_id": "results"'), 'source_manifest'),
            (work, lambda b: b.replace(b'"source_id": "notes"', b'"source_id": "other"'), 'source_manifest'),
            (before, lambda b: b.replace(b'"year": 2027', b'"year": 2027.0', 1), 'year'),
            (before, lambda b: b.replace(b'0.1,', b'0.100001,', 1), 'scenario_models'),
            (before, lambda b: b.replace(b'0.1,', b'0.10,', 1), 'numeric spelling'),
            (before, lambda b: b.replace(b'\n', b'\r\n'), 'encoding'),
            (work, lambda b: b'\xef\xbb\xbf' + b, 'encoding'),
            (work, lambda b: b.replace('é'.encode(), b'\\u00e9'), 'encoding'),
            (before, lambda b: b[:-1], 'encoding'),
            (work, lambda b: b[:220], 'invalid'),
            (work, lambda b: b.replace(b'{', b'{"bad":1,"bad":2,', 1), 'invalid'),
            (before, lambda b: b.replace(b'0.1,', b'NaN,', 1), 'invalid'),
        ]:
            def drift(inputs):
                result = original(inputs)
                altered = change(result[path])
                self.assertNotEqual(altered, result[path])
                return {**result, path: altered}

            with self.subTest(path=path, reason=reason), patch.object(self.compare, 'reconstruct', drift):
                report = self.compare.compare('fresh-operating-v2' if reason == 'encoding' else self.name)
                self.assertEqual(report['status'], 'fallback', report)
                for part in (path, reason, 'byte '):
                    self.assertIn(part, report['detail'])

    def test_second_attempt_corruption_and_interruption(self):
        original = self.compare._write_pair
        for fail in ('interrupt', 'corrupt', 'missing', 'extra'):
            def faulty(folder, files):
                if folder.name != 'candidate-2':
                    return original(folder, files)
                target = folder / 'challenge-work.json'
                if fail == 'interrupt':
                    target.write_bytes(b'{')
                    raise OSError('interrupted write')
                original(folder, files)
                if fail == 'corrupt':
                    target.write_bytes(b'{}')
                elif fail == 'missing':
                    target.unlink()
                else:
                    (folder / 'extra').write_bytes(b'')

            with self.subTest(fail=fail), patch.object(self.compare, '_write_pair', faulty):
                report = self.compare.compare(self.name)
                self.assertEqual(report['status'], 'fallback', report)
                self.assertEqual(len(report['copies']), 1)

    def test_damage_to_shared_original_overrides_candidate_failure(self):
        def damage(folder, files):
            (folder.parent / 'reference' / 'request.json').write_bytes(b'{}')
            raise OSError('interrupted write')

        with patch.object(self.compare, '_write_pair', damage):
            report = self.compare.compare(self.name)
        self.assertEqual(report['status'], 'hold', report)
        self.assertIn('request.json', report['detail'])
        self.assertIn('interrupted write', report['detail'])

    def test_receive_corrupt_independent_copy(self):
        copy = shutil.copyfile

        def truncated(source, dest):
            copy(source, dest)
            dest = Path(dest)
            if dest.name == 'economic-before.json' and dest.parent.name == 'readback-1':
                dest.write_bytes(dest.read_bytes()[:-1])

        with patch.object(self.compare.shutil, 'copyfile', truncated):
            report = self.compare.compare('fresh-operating-v1')
        self.assertEqual(report['status'], 'fallback', report)
        self.assertIn('economic-before.json byte ', report['detail'])
        self.assertEqual(report['copies'], [])

    def test_mismatched_hashes_and_double_binding_fail_in_builder(self):
        for case in ('fresh-financial-v1', 'wrapper-operating-v2'):
            parents, _, _ = self.ref.example(case)
            for key in ('challenge_hash', 'input_hash'):
                assignment = json.loads(parents['assignment.json'])
                assignment[key] = '0' * 64
                with self.subTest(case=case, key=key), self.assertRaisesRegex(ValueError, 'binding'):
                    self.compare.reconstruct({**parents, 'assignment.json': json.dumps(assignment).encode()})
            for key in ('challenge', 'context', 'fresh_material'):
                request = json.loads(parents['request.json'])
                request['economic_review'][key] = {}
                with self.subTest(case=case, key=key), self.assertRaisesRegex(ValueError, 'pre-context'):
                    self.compare.reconstruct({**parents, 'request.json': json.dumps(request).encode()})

    def test_command_never_passes_a_fallback_or_hold(self):
        for status in ('fallback', 'hold'):
            with patch.object(self.compare, 'compare', return_value={'status': status}), \
                    patch('builtins.print'):
                self.assertEqual(self.compare.main([]), 1)

    def test_late_corruption_does_not_pass_on_stale_checks(self):
        original = self.compare._write_pair
        for location, expected in [('candidate-1', 'fallback'), ('readback-1', 'fallback'),
                                   ('reference-copy', 'hold')]:
            def after_first(folder, files):
                original(folder, files)
                if folder.name == 'candidate-2':
                    (folder.parent / location / 'economic-before.json').write_bytes(b'{}')

            with self.subTest(location=location), patch.object(self.compare, '_write_pair', after_first):
                report = self.compare.compare(self.name)
                self.assertEqual(report['status'], expected, report)
                self.assertIn('economic-before.json', report['detail'])

    def test_missing_or_malformed_baseline_holds_all_reconstruction(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'pins.json'
            with patch.object(self.ref, 'BASELINE', path), \
                    patch.object(self.compare, 'reconstruct') as builder:
                for value in (None, b'{', b'{}', b'{"a":1,"a":2}'):
                    if value:
                        path.write_bytes(value)
                    with self.subTest(value=value):
                        self.assertEqual(self.compare.compare(self.name)['status'], 'hold')
                builder.assert_not_called()

    def test_retained_failure_preserves_both_originals_and_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'evidence'
            root.mkdir()
            original = self.compare._write_pair

            def damage(folder, files):
                original(folder, files)
                (folder / 'challenge-work.json').write_bytes(b'{}')

            with patch.object(self.compare, '_write_pair', damage):
                report = self.compare.compare(self.name, evidence=root)
            self.assertEqual(report['status'], 'fallback')
            case = root / self.name
            self.assertEqual((case / 'candidate-1' / 'challenge-work.json').read_bytes(), b'{}')
            for location in ('reference', 'reference-copy'):
                folder = case / location
                for path, pin in self.ref.pins()[self.name].items():
                    self.assertEqual(_pin(path, (folder / path).read_bytes()), pin)
            # Never reuse, replace or clean up an existing case directory.
            self.assertEqual(self.compare.compare(self.name, evidence=root)['status'], 'hold')
            self.assertEqual((case / 'candidate-1' / 'challenge-work.json').read_bytes(), b'{}')

    def test_receipt_lengths_must_be_integers(self):
        for path in ('assignment.json', 'challenge-work.json'):
            baseline = self.ref.pins()
            pin = baseline[self.name][path]
            pin['bytes'] = float(pin['bytes'])
            with self.subTest(path=path), patch.object(self.ref, 'pins', return_value=baseline):
                self.assertEqual(self.compare.compare(self.name)['status'], 'hold')

    def test_reports_both_lost_exclusion_and_source_order(self):
        original = self.compare.reconstruct

        def altered(inputs):
            pair = original(inputs)
            before = json.loads(pair['economic-before.json'])
            before['scenario_models'].pop()
            work = json.loads(pair['challenge-work.json'])
            work['fresh_material']['source_manifest'].reverse()
            return {'economic-before.json': json.dumps(before).encode(),
                    'challenge-work.json': json.dumps(work).encode()}

        with patch.object(self.compare, 'reconstruct', altered):
            report = self.compare.compare('fresh-operating-v1')
        self.assertEqual(report['status'], 'fallback')
        for field in ('scenario_models', 'source_manifest'):
            self.assertIn(field, report['detail'])
        self.assertTrue(report['reference_verified'])
        self.assertEqual(len(report['differences']), 2)
        for diff in report['differences']:
            path = diff['receipt']['path']
            self.assertNotEqual(diff['receipt']['sha256'], report['reference'][path]['sha256'])
        self.assertNotEqual(report['bindings']['candidate-1'], report['bindings']['expected'])

    def test_bad_review_shape_is_a_candidate_failure_and_other_cases_can_run(self):
        original = self.compare.reconstruct
        for work in (b'{"economic_review":null}', b'{"economic_review":[]}', b'["fresh_material"]'):
            def malformed(files):
                return {**original(files), 'challenge-work.json': work}

            with self.subTest(work=work), patch.object(self.compare, 'reconstruct', malformed):
                report = self.compare.compare(self.name)
                self.assertEqual('fallback', report['status'])
                self.assertIsNone(report['bindings']['candidate-1'])
                self.assertTrue(report['reference_verified'])
                self.assertIn('challenge-work.json', report['detail'])

    def test_batch_checks_retained_files_after_the_last_case(self):
        original = self.compare._write_pair
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def damage(folder, files):
                original(folder, files)
                if folder.parent.name == self.ref.CASES[-1] and folder.name == 'candidate-2':
                    for name, location in zip(self.ref.CASES, ('reference-copy', 'candidate-2', 'readback-1')):
                        (root / name / location / 'challenge-work.json').write_bytes(b'{}')

            with patch.object(self.compare, '_write_pair', damage), \
                    patch.object(tempfile, 'mkdtemp', return_value=tmp), patch('builtins.print'):
                result = self.compare.main(['--retain'])
            reports = json.loads((root / 'report.json').read_bytes())
            self.assertEqual(1, result)
            self.assertEqual(['hold', 'fallback', 'fallback', 'match', 'match', 'match'],
                             [r['status'] for r in reports])
            self.assertFalse(reports[0]['reference_verified'])
            for report in reports[1:3]:
                self.assertTrue(report['reference_verified'])
                self.assertIn('challenge-work.json', report['detail'])

    def test_manifest_changes_between_cases_block_the_batch(self):
        original = self.compare.compare
        with tempfile.TemporaryDirectory() as tmp:
            baseline = Path(tmp) / 'baseline.json'
            baseline.write_bytes(self.ref.BASELINE.read_bytes())

            def drift(name, **kwargs):
                result = original(name, **kwargs)
                if name == self.ref.CASES[0]:
                    pins = self.ref.pins()
                    pins[name]['request.json']['sha256'] = '0' * 64
                    baseline.write_text(json.dumps(pins), encoding='utf-8')
                return result

            with patch.object(self.ref, 'BASELINE', baseline), patch.object(self.compare, 'compare', drift), \
                    patch('sys.stdout', new_callable=io.StringIO) as stdout:
                rc = self.compare.main([])
            self.assertEqual(1, rc)
            reports = json.loads(stdout.getvalue())
            self.assertEqual(6, len(reports))
            self.assertTrue(all(r['status'] == 'hold' and not r['reference_verified'] for r in reports))

    def test_retain_never_replaces_an_existing_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'report.json'
            path.write_bytes(b'previous report')
            with patch.object(tempfile, 'mkdtemp', return_value=tmp), \
                    patch.object(self.compare, 'compare', return_value={'status': 'hold'}), \
                    patch('builtins.print'):
                self.assertEqual(self.compare.main(['--retain']), 1)
            self.assertEqual(b'previous report', path.read_bytes())

    def test_assignment_requires_exact_parent_inventory_and_typed_base(self):
        parents, _, _ = self.ref.example(self.name)
        request = json.loads(parents['request.json'])
        request['base_version_id'] = True
        for changed in ({**parents, 'challenge-work.json': b'{}'},
                        {**parents, 'request.json': json.dumps(request).encode()}):
            with self.assertRaises(ValueError):
                self.compare.reconstruct(changed)

    def test_junction_cannot_stand_in_for_an_independent_copy(self):
        def redirected(path):
            return path.name == 'reference-copy'

        with patch.object(Path, 'is_junction', redirected, create=True):
            report = self.compare.compare(self.name)
        self.assertEqual('hold', report['status'])
        self.assertFalse(report['reference_verified'])

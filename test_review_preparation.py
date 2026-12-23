"""Mechanical preparation only: synthetic files, no model/network/database access."""
import importlib
import io
import json
import hashlib
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from test_work_review_preflight import candidate


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def function(self, name):
        self.assertIsNotNone(importlib.util.find_spec('review_preparation'), 'mechanical preparation helper is missing')
        return getattr(importlib.import_module('review_preparation'), name)

    def file(self, path, value):
        raw = json.dumps(value, ensure_ascii=False).encode('utf-8')
        (self.root/path).write_bytes(raw)
        return dict(path=path, sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))

    def test_inventory_verifies_exact_bytes_without_claiming_an_agent_read(self):
        pin = self.file('original.json', {'assumption': 'independently selected'})
        result = self.function('inventory')(self.root, [pin])
        self.assertEqual(result['files'], [pin])
        self.assertEqual(result['reader'], 'preparation_tool')
        self.assertEqual(result['agent_read_status'], 'not_recorded')
        self.assertFalse(result['evidence_verified'])

    def test_tampering_missing_files_and_escape_fail_before_preparation(self):
        fn = self.function('inventory')
        pin = self.file('original.json', {'x': 1})
        for bad in (dict(pin, sha256='f'*64), dict(pin, bytes=999), dict(pin, path='missing.json'),
                    dict(pin, path='../original.json')):
            with self.subTest(pin=bad), self.assertRaises(ValueError): fn(self.root, [bad])
        (self.root/'original.json').write_text('{}')
        with self.assertRaises(ValueError): fn(self.root, [pin])

    def test_candidate_check_uses_complete_original_and_keeps_source_verification_separate(self):
        pin = self.file('candidate.json', candidate()); before = (self.root/'candidate.json').read_bytes()
        result = self.function('candidate_report')(self.root, pin)
        self.assertEqual(result['candidate_receipt']['claim_count'], 9)
        self.assertFalse(result['candidate_receipt']['evidence_verified'])
        self.assertEqual((self.root/'candidate.json').read_bytes(), before)
        value = candidate(); del value['omission_auditor']
        bad = self.file('incomplete.json', value)
        with self.assertRaises(ValueError): self.function('candidate_report')(self.root, bad)

    def test_assembly_preserves_explicit_fields_and_original_author_outputs(self):
        raw = {'symbol': 'TEST', 'assumptions': 'author original', 'scenarios': [{'name': 'Bear', 'probability': 30}]}
        pin = self.file('runs.json', [raw]); before = (self.root/'runs.json').read_bytes()
        plan = dict(version='review_assembly_v1', literal_fields={'dry_run': True, 'mode': 'new_version'},
                    bindings=[dict(field='scenario_runs', source=pin)])
        result = self.function('assemble')(self.root, plan)
        self.assertEqual(result['payload'], {'dry_run': True, 'mode': 'new_version', 'scenario_runs': [raw]})
        self.assertEqual((self.root/'runs.json').read_bytes(), before)
        self.assertFalse(result['manifest']['evidence_verified'])

    def test_assembly_rejects_overrides_duplicate_fields_and_save_payloads(self):
        fn = self.function('assemble'); pin = self.file('runs.json', [])
        base = dict(version='review_assembly_v1', literal_fields={'dry_run': True},
                    bindings=[dict(field='scenario_runs', source=pin)])
        for plan in (dict(base, literal_fields={'dry_run': False}), dict(base, literal_fields={}),
                     dict(base, bindings=base['bindings']*2),
                     dict(base, bindings=[dict(field='dry_run', source=pin)])):
            with self.subTest(plan=plan), self.assertRaises(ValueError): fn(self.root, plan)

    def test_duplicate_json_keys_and_nonfinite_values_are_not_silently_normalized(self):
        fn = self.function('assemble')
        for raw in (b'{"a":1,"a":2}', b'{"a":NaN}'):
            (self.root/'bad.json').write_bytes(raw)
            pin = dict(path='bad.json', sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                fn(self.root, dict(version='review_assembly_v1', literal_fields={'dry_run': True},
                                   bindings=[dict(field='bad', source=pin)]))

    def test_output_is_immutable_and_exact_replay_does_not_replace_original(self):
        fn = self.function('write_once'); value = {'dry_run': True}
        one = fn(self.root, 'out.json', value); self.assertEqual(one, fn(self.root, 'out.json', value))
        with self.assertRaises(ValueError): fn(self.root, 'out.json', {'dry_run': False})
        self.assertEqual(json.loads((self.root/'out.json').read_text()), value)

    def test_cli_writes_bound_payload_and_manifest_without_rewriting_inputs(self):
        fn = self.function('main'); pin = self.file('runs.json', [])
        self.file('plan.json', dict(version='review_assembly_v1', literal_fields={'dry_run': True},
                                  bindings=[dict(field='scenario_runs', source=pin)]))
        args = ['assemble', '--root', str(self.root), '--file', 'plan.json', '--output', 'payload.json']
        with redirect_stdout(io.StringIO()) as output: self.assertEqual(fn(args), 0)
        summary = json.loads(output.getvalue())
        self.assertEqual(json.loads((self.root/'payload.json').read_text()), {'dry_run': True, 'scenario_runs': []})
        self.assertEqual(summary['measurement_kind'], 'preparation_tool_wall_time')
        self.assertGreaterEqual(summary['elapsed_seconds'], 0)
        manifest = json.loads((self.root/'payload.json.manifest.json').read_text())
        self.assertEqual(manifest['files'], [pin]); self.assertFalse(manifest['evidence_verified'])
        with self.assertRaises(ValueError): fn(args[:-1]+['runs.json'])

    def test_cli_inventory_binds_plan_bytes_and_rejects_bad_plan_without_output(self):
        fn=self.function('main'); pin=self.file('data.json', {'x':1})
        plan=self.file('plan.json', {'files':[pin]})
        args=['inventory','--root',str(self.root),'--file','plan.json','--output','manifest.json']
        with redirect_stdout(io.StringIO()): self.assertEqual(fn(args),0)
        self.assertEqual(json.loads((self.root/'manifest.json').read_text())['plan_file'],plan)
        (self.root/'bad.json').write_text('{"files":[]}',encoding='utf-8')
        command=[sys.executable,str(Path(__file__).parent/'tools'/'review_prepare.py'),'inventory','--root',
                 str(self.root),'--file','bad.json','--output','bad-output.json']
        run=subprocess.run(command,capture_output=True,text=True,timeout=10)
        self.assertEqual(run.returncode,2);self.assertFalse((self.root/'bad-output.json').exists())


if __name__ == '__main__': unittest.main()

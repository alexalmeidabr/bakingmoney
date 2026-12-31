"""Run the Work command-line entry points against disposable loopback storage."""
from contextlib import redirect_stdout
import hashlib
from io import StringIO, UnsupportedOperation
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_evaluation_archive_http as fixtures
from tools import review_corrector, review_inputs, review_run


TEXT = 'Praça – € 東 📊\n"quoted" \\u2013'


class RedirectedWorkTests(unittest.TestCase):
    setUp = fixtures.ArchiveHTTPTests.setUp
    tearDown = fixtures.ArchiveHTTPTests.tearDown
    request = fixtures.ArchiveHTTPTests.request

    def cli(self, tool, *args, encoding='cp1252', code=0):
        result = subprocess.run(
            [sys.executable, f'tools/{tool}.py', *args, '--api', self.url],
            cwd=Path(__file__).resolve().parent,
            env={**os.environ, 'PYTHONIOENCODING': encoding},
            capture_output=True, timeout=15)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(result.stderr, b'')
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertTrue(result.stdout.isascii(), result.stdout[:100])
        value = json.loads(result.stdout)
        for decoder in ('utf-8', 'cp1252'):
            self.assertEqual(json.loads(result.stdout.decode(decoder)), value)
        return value

    def test_existing_create_status_and_recovery_keep_original_blocker_and_attempt(self):
        spec = dict(symbol='NVDA', base_version_id=1, input_hashes={'old': 'a'*64},
                    run_id='cli', save_required=False)
        path = self.root / 'create.json'
        data = json.dumps(spec).encode()
        path.write_bytes(data)
        route = '/api/review-runs/cli'
        self.assertEqual(self.request('/api/review-runs', spec)[0], 201)
        stage = 'evidence_assembler'
        started = self.request(route + '/events', dict(action='start', expected_revision=0,
            stage=stage, agent_id='test', input_hash='b'*64))[1]['run']
        self.assertEqual(self.request(route + '/events', dict(action='block', expected_revision=1,
            stage=stage, lease_id=started['stages'][stage]['lease_id'],
            failure_kind='analytical_validation', message=TEXT))[0], 200)

        for encoding in ('cp1252', 'utf-8'):
            for args in [('create', '--file', path), ('status', '--run', 'cli')]:
                with self.subTest(encoding=encoding, command=args[0]):
                    run = self.cli('review_run', *args, encoding=encoding, code=2)
                    self.assertEqual(run['stages'][stage]['message'], TEXT)
                    self.assertEqual(run['input_hashes'], spec['input_hashes'])
                    self.assertIs(run['save_required'], False)
                    self.assertEqual((run['revision'], run['status']), (2, 'blocked'))
            with self.subTest(encoding=encoding, command='plan'):
                plan = self.cli('review_orchestrator', '--run', 'cli', encoding=encoding)
                self.assertEqual(plan['status'], 'plan_only')
                self.assertEqual(plan['recovery']['stages'][stage]['failure']['reason'], TEXT)

        stored = self.request(route)[1]['run']
        self.assertEqual((stored['revision'], stored['stages'][stage]['attempt']), (2, 1))
        self.assertEqual(stored['stages'][stage]['message'], TEXT)
        self.assertEqual(path.read_bytes(), data)

    def test_redirected_receipt_does_not_change_utf8_artifact_or_its_digest(self):
        source = self.root / 'source.json'
        original = json.dumps({'text': TEXT, 'numbers': [1, 1.0, None]}).encode()
        source.write_bytes(original)
        pin = self.cli('review_run', 'write', '--root', self.root, '--file', source,
                       '--output', 'result.json')
        raw = (self.root / 'result.json').read_bytes()
        self.assertEqual(source.read_bytes(), original)
        self.assertIn('Praça – € 東 📊'.encode(), raw)
        self.assertEqual([type(n) for n in json.loads(raw)['numbers']], [int, float, type(None)])
        self.assertEqual(pin, dict(path='result.json', bytes=len(raw),
                                  sha256=hashlib.sha256(raw).hexdigest()))

        prefix = '/api/evaluations/NVDA/transfer'
        self.assertEqual(self.request(prefix, dict(base_version_id=1,
            research_cutoff='2026-12-26T10:00:00Z'))[0], 201)
        pins = self.root / 'pins.json'
        pins.write_text(json.dumps([pin]), encoding='utf-8')
        receipt = self.cli('evaluation_transfer', '--symbol', 'NVDA', '--run', 'transfer',
                           '--root', self.root, '--files', pins)
        self.assertEqual(receipt['files'], [pin])
        self.assertEqual((self.root / 'result.json').read_bytes(), raw)


class WorkOutputStreamTests(unittest.TestCase):
    def test_create_returns_committed_run_when_terminal_probe_is_unsupported(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 'ops.db'
            spec = Path(td) / 'create.json'
            spec.write_text(json.dumps(dict(symbol='TEST', base_version_id=1,
                input_hashes={'old': 'a'*64}, run_id='cli', save_required=False)), encoding='utf-8')
            with redirect_stdout(StringIO()) as out, \
                    patch.object(out, 'isatty', side_effect=UnsupportedOperation('no terminal')):
                self.assertEqual(review_run.main(['create', '--db', str(db), '--file', str(spec)]), 0)
            self.assertTrue(out.getvalue().isascii())
            receipt = json.loads(out.getvalue())
            stored = review_run.ReviewRunStore(db).get('cli')
            self.assertEqual((receipt['id'], receipt['revision']), ('cli', 0))
            self.assertEqual(stored['revision'], receipt['revision'])

    def test_output_failure_propagates_without_retry(self):
        with redirect_stdout(StringIO()) as out, \
                patch.object(out, 'write', side_effect=BrokenPipeError) as write, \
                self.assertRaises(BrokenPipeError):
            review_run.print_cli_json({'reason': TEXT})
        write.assert_called_once()

    def test_correction_plan_keeps_unicode_and_json_types(self):
        finding = {'status': 'held', 'reason': TEXT, 'values': [False, 1, 1.0, None]}
        reply = {'run': {'evidence_correction': {'cycles': [finding]}}}
        writes = []
        with patch.object(review_corrector.HTTPStore, 'request', return_value=reply), \
                patch.object(sys, 'argv', ['review_corrector', '--run', 'cli']), \
                redirect_stdout(SimpleNamespace(write=writes.append)):
            self.assertEqual(review_corrector.main(), 0)
        record = ''.join(writes)
        self.assertTrue(record.isascii())
        plan = json.loads(record)
        self.assertEqual(plan['status'], 'plan_only')
        self.assertEqual(list(plan['correction']), list(finding))
        self.assertEqual(plan['correction'], finding)
        self.assertEqual([type(x) for x in plan['correction']['values']],
                         [bool, int, float, type(None)])

    def test_candidate_receipt_preserves_console_text_and_strict_numbers(self):
        with tempfile.TemporaryDirectory() as td:
            candidate = Path(td) / 'candidate.json'
            candidate.write_text('{}', encoding='utf-8')
            args = ['candidate', '--file', str(candidate), '--symbol', 'TEST', '--api', 'http://127.0.0.1:1']
            receipt = {'candidate_receipt': {'scope': TEXT}}
            for tty in (False, True):
                with self.subTest(tty=tty), redirect_stdout(StringIO()) as out, \
                        patch.object(out, 'isatty', return_value=tty), \
                        patch.object(review_inputs.HTTPStore, 'request', return_value=receipt):
                    self.assertEqual(review_inputs.main(args), 0)
                    self.assertEqual(json.loads(out.getvalue()), receipt)
                    self.assertEqual('Praça' in out.getvalue(), tty)
            with patch.object(review_inputs.HTTPStore, 'request', return_value={'bad': float('nan')}), \
                    redirect_stdout(StringIO()) as out, self.assertRaises(ValueError):
                review_inputs.main(args)
            self.assertEqual(out.getvalue(), '')

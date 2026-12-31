import tempfile, unittest, hashlib, json
import io
from contextlib import redirect_stdout
from pathlib import Path
from review_runs import ReviewRunStore
from tools.review_run import atomic_json, artifact_record, verify_artifacts, HTTPStore, main

class ArtifactTest(unittest.TestCase):

    def challenge_fixture(self, directory):
        root = Path(directory) / 'run'
        root.mkdir()
        raw = b'# Challenge disposition\nNo modeled change.\n'
        (root / 'review.md').write_bytes(raw)
        pin = dict(path='review.md', sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
        store = ReviewRunStore(root / 'ops.db')
        from recovery_test_support import existing_challenge
        run = existing_challenge(store, 'RDDT', 999, {'method': 'a'*64}, run_id='challenge',
                           review_kind='challenge', save_required=False)
        for i in range(3):
            run = store.update(run['id'], dict(expected_revision=run['revision'], action='activity', activity=dict(
                id='r'+str(i), label='Reviewer', kind='agent', agent_id='reviewer'+str(i), input_hash='b'*64,
                status='completed', artifacts=[pin])))
        event = dict(expected_revision=run['revision'], action='challenge_decision', decision='no_change',
                     reason='Covered by saved model.', reviewers=['r0','r1','r2'], artifacts=[dict(pin)])
        args = ['event', '--db', str(root/'ops.db'), '--run', run['id'], '--root', str(root),
                '--file', str(root/'event.json')]
        return root, store, event, args

    def test_cli_records_markdown_challenge_disposition_without_weakening_stage_json_checks(self):
        with tempfile.TemporaryDirectory() as td:
            root, store, event, args = self.challenge_fixture(td)
            with self.assertRaises(json.JSONDecodeError):
                artifact_record(root, 'review.md')
            (root/'event.json').write_text(json.dumps(event), encoding='utf-8')
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(args), 0)
            self.assertEqual(json.loads(output.getvalue())['review_outcome'], 'no_change')
            run = store.get('challenge')
            self.assertEqual((run['revision'], run['status'], run['review_outcome']), (4, 'completed', 'no_change'))
            self.assertEqual(run['challenge_decision']['artifacts'], event['artifacts'])

    def test_cli_rejects_bad_disposition_files_before_mutating_the_journal(self):
        for bad in ('changed_bytes', 'wrong_hash', 'wrong_size', 'missing', 'escape'):
            with self.subTest(case=bad), tempfile.TemporaryDirectory() as td:
                root, store, event, args = self.challenge_fixture(td)
                pin = event['artifacts'][0]
                if bad == 'changed_bytes': (root/'review.md').write_bytes(b'changed')
                elif bad == 'wrong_hash': pin['sha256'] = 'f'*64
                elif bad == 'wrong_size': pin['bytes'] += 1
                elif bad == 'missing': pin['path'] = 'missing.md'
                else:
                    (Path(td)/'outside.md').write_bytes((root/'review.md').read_bytes())
                    pin['path'] = '../outside.md'
                (root/'event.json').write_text(json.dumps(event), encoding='utf-8')
                with self.assertRaises(ValueError):
                    main(args)
                run = store.get('challenge')
                self.assertEqual((run['revision'], run['status']), (3, 'running'))
                self.assertNotIn('challenge_decision', run)

    def test_large_output_is_atomic_and_verifiable(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dest = root / 'outputs' / 'review.json'
            value = {'records': ['x' * 40000]}
            atomic_json(dest, value)
            record = artifact_record(root, 'outputs/review.json')
            self.assertEqual(json.loads(dest.read_text()), value)
            self.assertTrue(verify_artifacts(root, [record]))
            dest.write_text('{}')
            with self.assertRaises(ValueError):
                verify_artifacts(root, [record])

    def test_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                artifact_record(Path(td), '../outside.json')
            with self.assertRaises(ValueError):
                artifact_record(Path(td), str(Path(td) / 'absolute.json'))

    def test_remote_checkpoint_client_is_loopback_only(self):
        with self.assertRaises(ValueError):
            HTTPStore('https://example.com')
        with self.assertRaises(ValueError):
            HTTPStore('http://127.0.0.1/other')
        with self.assertRaises(ValueError):
            HTTPStore('http://user:secret@127.0.0.1')

    def test_symlink_cannot_escape(self):
        import os
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as other:
            root = Path(td)
            out = Path(other) / 'out.json'
            out.write_text('{}')
            try:
                (root / 'linked.json').symlink_to(out)
            except (OSError, NotImplementedError):
                self.skipTest('Symlink creation unavailable')
            with self.assertRaises(ValueError):
                artifact_record(root, 'linked.json')
if __name__ == '__main__':
    unittest.main()

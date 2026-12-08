import tempfile, unittest, hashlib, json
from pathlib import Path
from tools.review_run import atomic_json, artifact_record, verify_artifacts, HTTPStore

class ArtifactTest(unittest.TestCase):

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

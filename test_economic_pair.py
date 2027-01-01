"""Only fictional examples, in an isolated temporary directory."""
import json
from pathlib import Path
import tempfile
import unittest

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
                    self.assertEqual(_pin(path, data), ref.PINS[name][path])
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
                    input=ref.PINS[name]['challenge-work.json'], draft=_pin('draft.json', raw)))
                self.assertEqual('checked', report['feedback']['status'], report)

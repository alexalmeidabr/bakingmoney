"""Status can omit transport-heavy detail without mutating its authoritative input."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from review_runs import ReviewRunStore
from review_status import compact_status
from work_review_preflight import capabilities


class CompactStatusTests(unittest.TestCase):
    def test_large_contract_and_history_are_retained_in_full_original_only(self):
        with tempfile.TemporaryDirectory() as folder:
            now = [1000]
            store = ReviewRunStore(Path(folder) / 'ops.db', clock=lambda: now[0])
            run = store.create('TEST', 1, {'method': 'a'*64}, run_id='compact')
            run = store.update(run['id'], dict(expected_revision=0, event_id='start', action='start',
                stage='evidence_assembler', agent_id='original-host', input_hash='b'*64))
            now[0] += 200
            run = store.get('compact')
            run['stages']['evidence_assembler']['output_contract'] = {
                'dependencies': [dict(path=f'original-{i}.json', sha256='c'*64, bytes=1234) for i in range(500)]}
            run['events'].extend([{'message': 'Preserved full history. ' * 50} for _ in range(100)])
            original = deepcopy(run)
            compact = compact_status(run)
            self.assertEqual(run, original)
            self.assertLess(len(json.dumps(compact)), len(json.dumps(run)) // 10)
            self.assertEqual(compact['stages']['evidence_assembler']['health'], 'warning')
            self.assertEqual(compact['stages']['evidence_assembler']['no_progress_seconds'], 200)
            self.assertEqual(compact['input_hashes'], {'method': 'a'*64})
            self.assertEqual(compact['stages']['evidence_assembler']['lease_id'],
                             run['stages']['evidence_assembler']['lease_id'])
            compact['input_hashes']['method'] = 'f'*64
            self.assertEqual(run, original)
            self.assertEqual(store.get('compact')['revision'], 1)

    def test_discovery_advertises_opt_in_transports_without_requiring_new_methodology(self):
        caps = capabilities()
        self.assertEqual(caps['archive_transfer']['version'], 'evaluation_transfer_v1')
        self.assertEqual(caps['archive_transfer']['max_batch_bytes'], 1048576)
        self.assertEqual(caps['compact_status']['version'], 'review_status_v1')
        self.assertTrue(caps['compact_status']['opt_in'])
        self.assertEqual(len(caps['methodology_hashes']), 10)

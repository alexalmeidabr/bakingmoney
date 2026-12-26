"""Opt-in bounded transport against disposable app databases and real archives."""
import base64
from contextlib import closing
import json
import unittest

import web_server as web
import test_evaluation_archive_http as fixtures
from evaluation_archive import digest


def chunk(name, raw, **extra):
    return dict(path=name, sha256=digest(raw), total_bytes=len(raw), offset=0,
                content_base64=base64.b64encode(raw).decode(), role='audit', **extra)


class ArchiveTransferHTTPTests(unittest.TestCase):
    setUp = fixtures.ArchiveHTTPTests.setUp
    tearDown = fixtures.ArchiveHTTPTests.tearDown
    request = fixtures.ArchiveHTTPTests.request

    def create_archive(self):
        prefix = '/api/evaluations/NVDA/bulk'
        self.assertEqual(self.request(prefix, dict(base_version_id=1,
            research_cutoff='2026-12-26T10:00:00Z'))[0], 201)
        return prefix

    def test_batch_roundtrip_preserves_binary_originals_and_requires_separate_read(self):
        prefix = self.create_archive()
        originals = {'first.md': 'Original\r\né\n'.encode(), 'source.zip': bytes(range(256)) * 3000,
                     'empty.json': b''}
        body = {'files': [chunk(name, raw) for name, raw in originals.items()]}
        code, written = self.request(prefix + '/files-batch', body)
        self.assertEqual(code, 200)
        self.assertEqual(len(written['receipts']), 3)
        self.assertNotIn('content_base64', json.dumps(written))
        # A lost acknowledgement is reconciled by exact immutable replay.
        self.assertEqual(self.request(prefix + '/files-batch', body), (200, written))
        reads = [dict(path=name, sha256=digest(raw), bytes=len(raw), offset=0,
                      limit=max(1, len(raw))) for name, raw in originals.items()]
        code, readback = self.request(prefix + '/read-batch', {'files': reads})
        self.assertEqual(code, 200)
        for item, (name, raw) in zip(readback['files'], originals.items()):
            self.assertEqual(base64.b64decode(item['content_base64'], validate=True), raw)
            self.assertEqual((item['path'], item['sha256'], item['bytes']), (name, digest(raw), len(raw)))
            self.assertTrue(item['complete'])
        # The old routes see the same originals; batch transfer does not save a version.
        self.assertEqual(self.request(prefix + '/files/source.zip?download=1', raw=True),
                         (200, originals['source.zip']))
        with closing(web.get_db_connection()) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 1)

    def test_readback_rejects_bad_identity_and_corrupted_archive(self):
        prefix = self.create_archive()
        self.request(prefix + '/files', chunk('raw.json', b'{}'))
        pin = dict(path='raw.json', sha256=digest(b'{}'), bytes=2, offset=0, limit=2)
        self.assertEqual(self.request(prefix + '/read-batch', {'files': [dict(pin, sha256='f'*64)]})[0], 409)
        web.evaluation_archive().path('NVDA', 'bulk', 'raw.json').write_bytes(b'XX')
        self.assertEqual(self.request(prefix + '/read-batch', {'files': [pin]})[0], 409)

    def test_batch_failure_reports_committed_prefix_without_overwriting_original(self):
        prefix = self.create_archive()
        self.request(prefix + '/files', chunk('immutable.json', b'{}'))
        body = {'files': [chunk('first.json', b'[]'), chunk('immutable.json', b'XX'),
                          chunk('never.json', b'{}')]}
        code, result = self.request(prefix + '/files-batch', body)
        self.assertEqual(code, 409)
        self.assertEqual(result['failed_index'], 1)
        self.assertEqual([x['path'] for x in result['receipts']], ['first.json'])
        manifest = self.request(prefix)[1]['evaluation']
        self.assertEqual(set(manifest['files']), {'first.json', 'immutable.json'})
        self.assertEqual(self.request(prefix + '/files/immutable.json?download=1', raw=True), (200, b'{}'))

    def test_oversized_and_malformed_batches_fail_before_writing(self):
        prefix = self.create_archive()
        cases = [[], [chunk('x.json', b'{}')] * 33,
                 [chunk('x.bin', b'x' * 525000), chunk('y.bin', b'y' * 525000)],
                 [chunk('ok.json', b'{}'), dict(chunk('bad.json', b'{}'), offset=True)]]
        for files in cases:
            with self.subTest(count=len(files)):
                self.assertEqual(self.request(prefix + '/files-batch', {'files': files})[0], 400)
                self.assertEqual(self.request(prefix)[1]['evaluation']['files'], {})
        read = dict(path='x.json', sha256='a'*64, bytes=2, offset=0, limit=1048576)
        self.assertEqual(self.request(prefix + '/read-batch', {'files': [read, read]})[0], 400)

    def test_compact_status_and_event_receipts_keep_pins_revisions_and_full_detail(self):
        route = '/api/review-runs/status'
        self.request('/api/review-runs', dict(symbol='NVDA', base_version_id=1, run_id='status',
            input_hashes={'method': 'a'*64}, save_required=False))
        event = dict(expected_revision=0, event_id='start', action='start', stage='evidence_assembler',
                     agent_id='host-original', input_hash='b'*64)
        code, reply = self.request(route + '/events?compact_receipt=1', event)
        self.assertEqual(code, 200)
        self.assertEqual(reply['run']['view'], 'review_status_v1')
        self.assertEqual(reply['run']['revision'], 1)
        self.assertEqual(reply['run']['input_hashes'], {'method': 'a'*64})
        stage = reply['run']['stages']['evidence_assembler']
        self.assertEqual((stage['status'], stage['agent_id']), ('running', 'host-original'))
        self.assertTrue(stage['lease_id'])
        self.assertEqual(reply['event_receipt']['event_id'], 'start')
        self.assertNotIn('workflow', reply['run'])
        self.assertNotIn('events', reply['run'])
        self.assertNotIn('updates', stage)
        # Replay remains exactly once, stale different events still conflict.
        self.assertEqual(self.request(route + '/events?compact_receipt=1', event)[1]['run']['revision'], 1)
        self.assertEqual(self.request(route + '/events?compact_receipt=1', dict(event, event_id='different'))[0], 409)
        full = self.request(route)[1]['run']
        compact = self.request(route + '?summary=1')[1]['run']
        self.assertIn('events', full)
        self.assertIn('workflow', full)
        self.assertEqual(full['revision'], compact['revision'])
        self.assertEqual(full['stages']['evidence_assembler']['lease_id'], compact['stages']['evidence_assembler']['lease_id'])
        self.assertEqual(self.request(route + '/events?compact_receipt=0', dict(expected_revision=1,
            event_id='progress', action='progress', stage='evidence_assembler', lease_id=stage['lease_id'],
            message='Still researching'))[1]['run']['revision'], 2)
        replay = self.request(route + '/events?compact_receipt=1', event)[1]
        self.assertEqual(replay['run']['revision'], 2)
        self.assertEqual(replay['event_receipt']['current_revision'], 2)
        self.assertNotIn('revision', replay['event_receipt'])

    def test_compact_response_does_not_skip_completion_archive_gate(self):
        prefix = self.create_archive()
        route = '/api/review-runs/bulk'
        self.request('/api/review-runs', dict(symbol='NVDA', base_version_id=1, run_id='bulk',
            input_hashes={'method': 'a'*64}, save_required=False))
        run = self.request(route + '/events', dict(expected_revision=0, action='start', stage='evidence_assembler',
            agent_id='host-original', input_hash='b'*64))[1]['run']
        event = dict(expected_revision=1, action='complete', stage='evidence_assembler',
            lease_id=run['stages']['evidence_assembler']['lease_id'],
            artifacts=[dict(path='missing.json', sha256=digest(b'{}'), bytes=2)])
        self.assertEqual(self.request(route + '/events?compact_receipt=1', event)[0], 404)
        self.assertEqual(self.request(route)[1]['run']['revision'], 1)

    def test_compact_get_and_event_responses_share_historical_activity_status(self):
        route = '/api/review-runs/activity-status'
        self.request('/api/review-runs', dict(symbol='NVDA', base_version_id=1, run_id='activity-status',
            input_hashes={'method': 'a'*64}, save_required=False))
        self.assertEqual(self.request(route + '/events', dict(expected_revision=0, action='activity',
            event_id='author', activity=dict(id='author', label='Author', kind='agent', agent_id='host',
                                            input_hash='b'*64, status='running')))[0], 200)
        event = dict(expected_revision=1, action='invalidate', event_id='changed', stage='all',
                     input_hashes={'method': 'c'*64}, worker_stopped=True, reason='Synthetic changed inputs')
        code, reply = self.request(route + '/events?compact_receipt=1', event)
        self.assertEqual(code, 200)
        compact_get = self.request(route + '?summary=1')[1]['run']
        full = self.request(route)[1]['run']
        full_node = next(n for n in full['workflow']['nodes'] if n['id'] == 'author')
        for compact in (reply['run'], compact_get):
            activity = compact['activities']['author']
            self.assertEqual(activity['status'], 'superseded')
            self.assertEqual(activity['health'], full_node['health'])
            self.assertTrue(activity['historical'])
            self.assertEqual(activity['recorded_status'], 'running')
            self.assertEqual(activity['retired_at'], full_node['retired_at'])
            self.assertEqual(compact['revision'], full['revision'])
            self.assertEqual(compact['input_hashes'], {'method': 'c'*64})
            self.assertNotIn('workflow', compact)
        self.assertEqual(full['activities']['author']['status'], 'running')
        self.assertEqual(self.request(route + '/events?compact_receipt=1', event)[1]['run']['revision'], 2)


class BatchOwnershipHTTPTests(unittest.TestCase):
    def setUp(self):
        from test_review_recovery_http import RecoveryHTTPTests
        RecoveryHTTPTests.setUp(self)

    tearDown = fixtures.ArchiveHTTPTests.tearDown
    request = fixtures.ArchiveHTTPTests.request

    def test_every_batch_entry_uses_existing_output_ownership_guard(self):
        from test_review_recovery_http import RecoveryHTTPTests
        request, (a, b) = RecoveryHTTPTests.parallel_writers(self)
        prefix = '/api/evaluations/NVDA/owners'
        for identity in (None, a['binding']):
            item = chunk('b.json', b'{"author":"B"}')
            if identity:
                item['output_binding'] = identity
            self.assertEqual(self.request(prefix + '/files-batch', {'files': [item]})[0], 400)
            self.assertNotIn('b.json', request(prefix)['evaluation']['files'])
        body = {'files': [chunk('b.json', b'{"author":"B"}', output_binding=b['binding'])]}
        self.assertEqual(self.request(prefix + '/files-batch', body)[0], 200)
        code, result = self.request(prefix + '/files-batch', {'files': [
            chunk('a.json', b'{"author":"A"}', output_binding=a['binding']),
            chunk('b-handoff.json', b'{}', output_binding=a['binding'])]})
        self.assertEqual(code, 400)
        self.assertEqual(result['failed_index'], 1)
        self.assertEqual([x['path'] for x in result['receipts']], ['a.json'])
        self.assertNotIn('b-handoff.json', request(prefix)['evaluation']['files'])
        self.assertEqual(request('/api/review-runs/owners')['run']['stages']['omission_auditor']['status'], 'running')

    def test_error_flush_keeps_exact_owner_binding_and_cannot_complete_a_role(self):
        from test_review_recovery_http import RecoveryHTTPTests
        from tools.evaluation_transfer import preserve_files
        from tools.review_run import HTTPStatusError
        request, (a, b) = RecoveryHTTPTests.parallel_writers(self)
        prefix = '/api/evaluations/NVDA/owners'
        raw = b'{"author":"A"}'
        (self.root / 'a.json').write_bytes(raw)
        pins = [dict(path='a.json', sha256=digest(raw), bytes=len(raw)),
                dict(path='a-handoff.json', sha256=digest(b'{}'), bytes=2)]
        before = request('/api/review-runs/owners')['run']
        with self.assertRaises(HTTPStatusError) as rejected:
            preserve_files(prefix, self.root, pins, request, output_binding=b['binding'])
        self.assertEqual(rejected.exception.status_code, 400)
        self.assertNotIn('a.json', request(prefix)['evaluation']['files'])
        with self.assertRaisesRegex(ValueError, 'missing'):
            preserve_files(prefix, self.root, pins, request, output_binding=a['binding'])
        self.assertEqual(self.request(prefix + '/files/a.json?download=1', raw=True), (200, raw))
        self.assertNotIn('a-handoff.json', request(prefix)['evaluation']['files'])
        after = request('/api/review-runs/owners')['run']
        self.assertEqual(after['revision'], before['revision'])
        for stage in ('evidence_assembler', 'omission_auditor'):
            self.assertEqual(after['stages'][stage]['status'], 'running')
            self.assertEqual(after['stages'][stage]['output_contract'], before['stages'][stage]['output_contract'])
            self.assertNotIn('output_bundle', after['stages'][stage])

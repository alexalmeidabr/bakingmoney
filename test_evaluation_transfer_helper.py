"""The helper must transfer actual bytes, verify them independently, and print receipts only."""
import base64
from contextlib import closing
import json
import unittest
from unittest import mock

import test_evaluation_archive_http as fixtures
from evaluation_archive import digest
from tools.review_run import HTTPStore


class TransferHelperTests(unittest.TestCase):
    setUp = fixtures.ArchiveHTTPTests.setUp
    tearDown = fixtures.ArchiveHTTPTests.tearDown
    request = fixtures.ArchiveHTTPTests.request

    def setup_files(self, originals):
        request = HTTPStore(self.url).request
        prefix = '/api/evaluations/NVDA/helper'
        request(prefix, dict(base_version_id=1, research_cutoff='2026-12-26T10:00:00Z'))
        pins = []
        for path, raw in originals.items():
            (self.root / path).write_bytes(raw)
            pins.append(dict(path=path, sha256=digest(raw), bytes=len(raw)))
        return request, prefix, pins

    def test_many_small_files_use_one_write_one_independent_read_and_return_no_bytes(self):
        from tools.evaluation_transfer import preserve_files
        originals = {f'original-{i}.json': json.dumps({'fact': i, 'original': 'é\r\n'}).encode() for i in range(20)}
        request, prefix, pins = self.setup_files(originals)
        calls = []
        def counted(path, body=None):
            calls.append(path)
            return request(path, body)
        result = preserve_files(prefix, self.root, pins, counted)
        self.assertEqual(calls, [prefix + '/files-batch', prefix + '/read-batch'])
        self.assertEqual(result['status'], 'files_preserved')
        self.assertEqual(result['files'], pins)
        self.assertNotIn('content_base64', json.dumps(result))
        self.assertEqual(self.request(prefix)[1]['evaluation']['status'], 'in_progress')

    def test_large_original_uses_full_sized_chunks_and_compares_every_returned_byte(self):
        from tools.evaluation_transfer import preserve_files
        raw = bytes(range(256)) * 24716  # 6,327,296 bytes: same scale as the observed ZIP.
        request, prefix, pins = self.setup_files({'primary.zip': raw})
        calls = []
        def counted(path, body=None):
            calls.append(path)
            return request(path, body)
        result = preserve_files(prefix, self.root, pins, counted)
        self.assertEqual(result['files'], pins)
        self.assertEqual(calls.count(prefix + '/files-batch'), 7)
        self.assertEqual(calls.count(prefix + '/read-batch'), 7)
        calls.clear()
        self.assertEqual(preserve_files(prefix, self.root, pins, counted)['files'], pins)
        self.assertEqual(calls.count(prefix + '/files-batch'), 1)
        self.assertEqual(calls.count(prefix + '/read-batch'), 7)
        with closing(fixtures.web.get_db_connection()) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0], 1)

    def test_dishonest_readback_and_receipts_never_produce_verified_result(self):
        from tools.evaluation_transfer import preserve_files
        request, prefix, pins = self.setup_files({'raw.json': b'{"original":1}'})
        for mutation in ('bytes', 'offset', 'next_offset', 'complete', 'missing', 'upload'):
            def faulty(path, body=None):
                result = request(path, body)
                if path.endswith('/read-batch'):
                    file = result['files'][0]
                    if mutation == 'bytes': file['content_base64'] = base64.b64encode(b'XXXXXXXXXXXXXX').decode()
                    elif mutation == 'offset': file['offset'] = 1
                    elif mutation == 'next_offset': file['next_offset'] = 1
                    elif mutation == 'complete': file['complete'] = False
                    elif mutation == 'missing': result['files'] = []
                elif mutation == 'upload' and path.endswith('/files-batch'):
                    result['receipts'][0]['sha256'] = 'f' * 64
                return result
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                preserve_files(prefix, self.root, pins, faulty)

    def test_changed_local_original_stops_before_upload(self):
        from tools.evaluation_transfer import preserve_files
        request, prefix, pins = self.setup_files({'raw.json': b'{}'})
        (self.root / 'raw.json').write_bytes(b'[]')
        with self.assertRaises(ValueError):
            preserve_files(prefix, self.root, pins, request)
        self.assertEqual(request(prefix)['evaluation']['files'], {})

    def test_later_missing_or_changed_file_preserves_prior_original_and_still_stops(self):
        from tools.evaluation_transfer import preserve_files
        for fault in ('missing', 'changed'):
            with self.subTest(fault=fault):
                first, bad, later = (fault + suffix for suffix in ('-first.json', '-bad.json', '-later.json'))
                originals = {first: b'Finished original\r\n', bad: b'{}', later: b'Not reached'}
                request, prefix, pins = self.setup_files(originals)
                if fault == 'missing':
                    (self.root / bad).unlink()
                else:
                    (self.root / bad).write_bytes(b'[]')
                calls = []
                def counted(path, body=None):
                    calls.append(path)
                    return request(path, body)
                expected_error = 'missing' if fault == 'missing' else 'changed'
                with self.assertRaisesRegex(ValueError, expected_error):
                    preserve_files(prefix, self.root, pins, counted)
                self.assertEqual(calls, [prefix + '/files-batch', prefix + '/read-batch'])
                manifest = request(prefix)['evaluation']
                self.assertIn(first, manifest['files'])
                self.assertNotIn(bad, manifest['files'])
                self.assertNotIn(later, manifest['files'])
                self.assertEqual(self.request(prefix + '/files/' + first + '?download=1', raw=True),
                                 (200, originals[first]))
                self.assertEqual((self.root / first).read_bytes(), originals[first])

    def test_full_entry_or_byte_group_is_read_back_before_next_local_read(self):
        import tools.evaluation_transfer as helper
        for boundary in ('entries', 'bytes'):
            with self.subTest(boundary=boundary):
                originals = ({f'entry-{i}.json': b'{}' for i in range(32)} if boundary == 'entries'
                             else {'full-byte-group.bin': b'x' * 1048576})
                bad = boundary + '-missing.json'
                request, prefix, pins = self.setup_files(dict(originals, **{bad: b'{}'}))
                (self.root / bad).unlink()
                calls = []
                def counted(path, body=None):
                    calls.append(path)
                    return request(path, body)
                original_read = helper._read
                def observe_read(root, pin):
                    if pin['path'] == bad:
                        self.assertEqual(calls, [prefix + '/files-batch', prefix + '/read-batch'])
                        self.assertTrue(set(originals) <= set(request(prefix)['evaluation']['files']))
                    return original_read(root, pin)
                with mock.patch.object(helper, '_read', side_effect=observe_read):
                    with self.assertRaisesRegex(ValueError, 'missing'):
                        helper.preserve_files(prefix, self.root, pins, counted)
                self.assertNotIn(bad, request(prefix)['evaluation']['files'])

    def test_error_flush_still_rejects_bad_readback_and_does_not_retry(self):
        from tools.evaluation_transfer import preserve_files
        request, prefix, pins = self.setup_files({'first.json': b'{}', 'missing.json': b'[]'})
        (self.root / 'missing.json').unlink()
        calls = []
        def faulty_readback(path, body=None):
            calls.append(path)
            result = request(path, body)
            if path.endswith('/read-batch'):
                result['files'][0]['content_base64'] = base64.b64encode(b'XX').decode()
            return result
        with self.assertRaisesRegex(ValueError, 'readback bytes/range mismatch') as raised:
            preserve_files(prefix, self.root, pins, faulty_readback)
        self.assertIn('missing', str(raised.exception.__context__))
        self.assertEqual(calls, [prefix + '/files-batch', prefix + '/read-batch'])
        self.assertNotIn('missing.json', request(prefix)['evaluation']['files'])

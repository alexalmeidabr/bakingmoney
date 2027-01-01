"""Bounded disk-backed transfers and shared backup limits; synthetic data only."""
from contextlib import ExitStack, closing
import hashlib
import http.client
from io import BytesIO
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock
import zipfile

import evaluation_backup as backup
import test_evaluation_backup as fixtures
import test_evaluation_archive_http as http_fixtures
import web_server as web
from evaluation_archive import atomic_json


class BoundedReader(BytesIO):
    def __init__(self, data, short_reads=False):
        super().__init__(data)
        self.requests = []
        self.short_reads = short_reads

    def read(self, size=-1):
        if not 0 < size <= backup.COPY_CHUNK_BYTES:
            raise AssertionError(f'Unbounded package read: {size}')
        self.requests.append(size)
        return super().read(min(size, 8191) if self.short_reads else size)


class CountingSink:
    def __init__(self):
        self.count = 0
        self.max_write = 0
        self.digest = hashlib.sha256()

    def write(self, data):
        self.count += len(data)
        self.max_write = max(self.max_write, len(data))
        self.digest.update(data)
        return len(data)


class GeneratedBody:
    """Large synthetic request without allocating a large Python bytes object."""
    def __init__(self, length):
        self.remaining = length
        self.chunk = bytes(backup.COPY_CHUNK_BYTES)
        self.max_read = 0

    def read(self, size):
        if not 0 < size <= backup.COPY_CHUNK_BYTES:
            raise AssertionError(f'Unbounded package read: {size}')
        self.max_read = max(self.max_read, size)
        size = min(size, self.remaining)
        self.remaining -= size
        return self.chunk if size == len(self.chunk) else self.chunk[:size]


class BackupTransportTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.tmp = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp)
        self.h = object.__new__(web.BakingMoneyHandler)
        self.h.headers = {}
        self.h.path = '/api/backup/import?restore_env=0'
        self.h.wfile = CountingSink()
        self.h.rfile = BoundedReader(b'')
        self.h.connection = mock.Mock()
        self.h.connection.gettimeout.return_value = None
        self.h._send_json = mock.Mock()
        self.h.send_response = mock.Mock()
        self.h.send_header = mock.Mock()
        self.h.end_headers = mock.Mock()
        self.stack.enter_context(mock.patch.object(web, 'DB_PATH', self.root/'bakingmoney.db'))
        self.stack.enter_context(mock.patch.object(web, 'ENV_PATH', self.root/'.env'))
        self.stack.enter_context(mock.patch.object(web, 'BACKUP_DIR', self.root/'backups'))
        self.stack.enter_context(mock.patch.object(web, 'paper_restore_blocked', return_value=False))
        jobs = self.stack.enter_context(mock.patch.object(web, 'get_job_manager'))
        jobs.return_value.has_pending.return_value = False
        self.stack.enter_context(mock.patch.object(web, '_build_backup_manifest', return_value={}))
        self.files = []
        real_temp = tempfile.TemporaryFile

        def capture_file(*args, **kwargs):
            f = real_temp(*args, **kwargs)
            self.files.append(f)
            return f

        self.stack.enter_context(mock.patch.object(web.tempfile, 'TemporaryFile', side_effect=capture_file))

    def test_export_above_old_512_mib_limit_is_disk_backed_and_chunked(self):
        length = 513 * 1024 * 1024

        def build(stream, *args):
            self.assertGreaterEqual(stream.fileno(), 0)
            # Sparse synthetic transfer exercises the real former boundary cheaply.
            stream.truncate(length)

        with mock.patch.object(backup, 'build_package', side_effect=build):
            self.h.handle_backup_export(False)
        self.h.send_response.assert_called_once_with(200)
        self.h.send_header.assert_any_call('Content-Length', str(length))
        self.assertEqual(self.h.wfile.count, length)
        self.assertLessEqual(self.h.wfile.max_write, backup.COPY_CHUNK_BYTES)
        self.h._send_json.assert_not_called()
        self.assertTrue(all(f.closed for f in self.files))

    def test_restore_spools_short_reads_then_passes_seekable_disk_file(self):
        data = os.urandom(2 * backup.COPY_CHUNK_BYTES + 19)
        self.h.headers = {'Content-Length': str(len(data)), 'Content-Type': 'application/zip'}
        self.h.rfile = BoundedReader(data, short_reads=True)

        def restore(package, *args):
            self.assertGreaterEqual(package.fileno(), 0)
            self.assertEqual(package.tell(), 0)
            self.assertEqual(backup.package_size(package), len(data))
            self.assertEqual(hashlib.file_digest(package, 'sha256').hexdigest(), hashlib.sha256(data).hexdigest())
            return {'success': True}

        with mock.patch.object(backup, 'restore_package', side_effect=restore) as called, \
                mock.patch.object(web, 'PaperStore'):
            self.h.handle_backup_import()
        called.assert_called_once()
        self.h._send_json.assert_called_once_with({'success': True})
        self.assertTrue(all(f.closed for f in self.files))
        self.assertTrue(self.h.close_connection)

    def test_restore_above_old_512_mib_boundary_spools_without_buffering(self):
        length = 513 * 1024 * 1024
        self.h.headers = {'Content-Length': str(length), 'Content-Type': 'application/zip'}
        self.h.rfile = GeneratedBody(length)

        def restore(package, *args):
            self.assertEqual(os.fstat(package.fileno()).st_size, length)
            self.assertEqual(package.tell(), 0)
            return {'success': True}

        with mock.patch.object(backup, 'restore_package', side_effect=restore), \
                mock.patch.object(web, 'PaperStore'):
            self.h.handle_backup_import()
        self.h._send_json.assert_called_once_with({'success': True})
        self.assertEqual(self.h.rfile.remaining, 0)
        self.assertLessEqual(self.h.rfile.max_read, backup.COPY_CHUNK_BYTES)
        self.assertTrue(all(f.closed for f in self.files))

    def test_truncated_upload_never_reaches_restore_and_removes_spool(self):
        self.h.headers = {'Content-Length': '100', 'Content-Type': 'application/zip'}
        self.h.rfile = BoundedReader(b'truncated')
        with mock.patch.object(backup, 'restore_package') as restore:
            self.h.handle_backup_import()
        restore.assert_not_called()
        self.assertEqual(self.h._send_json.call_args.args[1], 400)
        self.assertIn('incomplete', self.h._send_json.call_args.args[0]['error'])
        self.assertTrue(all(f.closed for f in self.files))

    def test_invalid_length_oversize_and_chunked_uploads_do_not_read_body(self):
        for headers, status in (
            ({'Content-Length': 'invalid'}, 400),
            ({'Content-Length': '0'}, 413),
            ({'Content-Length': str(backup.MAX_PACKAGE_BYTES + 1)}, 413),
            ({'Content-Length': '10', 'Transfer-Encoding': 'chunked'}, 400),
        ):
            with self.subTest(headers=headers):
                self.h._send_json.reset_mock()
                self.h.headers = headers
                self.h.handle_backup_import()
                self.assertEqual(self.h._send_json.call_args.args[1], status)
                self.assertFalse(self.h.rfile.requests)
                self.assertTrue(self.h.close_connection)
        self.assertFalse(self.files)

    def test_failed_validation_and_disk_failure_remove_spool(self):
        data = b'not-a-zip'
        self.h.headers = {'Content-Length': str(len(data)), 'Content-Type': 'application/zip'}
        self.h.rfile = BoundedReader(data)
        with mock.patch.object(backup, 'restore_package', side_effect=zipfile.BadZipFile('invalid')):
            self.h.handle_backup_import()
        self.assertEqual(self.h._send_json.call_args.args[1], 400)
        self.assertTrue(self.files[0].closed)
        self.h._send_json.reset_mock()
        with mock.patch.object(backup, 'build_package', side_effect=OSError('disk full')):
            self.h.handle_backup_export(False)
        self.assertEqual(self.h._send_json.call_args.args[1], 500)
        self.assertTrue(all(f.closed for f in self.files))

    def test_disconnect_does_not_append_json_or_leak_temporary_file(self):
        def build(stream, *args):
            stream.write(b'a' * (backup.COPY_CHUNK_BYTES + 1))

        self.h.wfile.write = mock.Mock(side_effect=BrokenPipeError('client disconnected'))
        with mock.patch.object(backup, 'build_package', side_effect=build):
            self.h.handle_backup_export(False)
        self.h.send_response.assert_called_once_with(200)
        self.h._send_json.assert_not_called()
        self.assertTrue(self.h.close_connection)
        self.assertTrue(all(f.closed for f in self.files))

    def test_limits_fail_before_export_headers_and_restore_installation(self):
        with mock.patch.object(backup, 'build_package', side_effect=backup.BackupLimitError('size limit')):
            self.h.handle_backup_export(False)
        self.h.send_response.assert_not_called()
        self.h._send_json.assert_called_once_with({'error': 'size limit'}, 413)
        self.assertTrue(all(f.closed for f in self.files))

    def test_idle_upload_times_out_without_installing_or_leaking_spool(self):
        self.h.headers = {'Content-Length': '100', 'Content-Type': 'application/zip'}
        self.h.connection = mock.Mock()
        self.h.connection.gettimeout.return_value = None
        self.h.rfile.read = mock.Mock(side_effect=TimeoutError('upload stalled'))
        with mock.patch.object(backup, 'restore_package') as restore:
            self.h.handle_backup_import()
        restore.assert_not_called()
        self.assertEqual(self.h._send_json.call_args.args[1], 408)
        self.h.connection.settimeout.assert_any_call(backup.TRANSFER_TIMEOUT_SECONDS)
        self.h.connection.settimeout.assert_called_with(None)
        self.assertTrue(all(f.closed for f in self.files))

    def test_download_timeout_does_not_append_json_and_restores_socket_timeout(self):
        def build(stream, *args):
            stream.write(b'a' * (backup.COPY_CHUNK_BYTES + 1))

        self.h.wfile.write = mock.Mock(side_effect=TimeoutError('download stalled'))
        with mock.patch.object(backup, 'build_package', side_effect=build):
            self.h.handle_backup_export(False)
        self.h.send_response.assert_called_once_with(200)
        self.h._send_json.assert_not_called()
        self.h.connection.settimeout.assert_called_with(None)
        self.assertTrue(self.h.close_connection)
        self.assertTrue(all(f.closed for f in self.files))

    def test_timeout_during_installation_is_not_reported_as_unstarted_upload(self):
        self.h.headers = {'Content-Length': '3', 'Content-Type': 'application/zip'}
        self.h.rfile = BoundedReader(b'zip')
        with mock.patch.object(backup, 'restore_package', side_effect=TimeoutError('install failed')):
            self.h.handle_backup_import()
        self.assertEqual(self.h._send_json.call_args.args[1], 500)
        self.assertNotIn('no restore was started', self.h._send_json.call_args.args[0]['error'])
        self.assertTrue(all(f.closed for f in self.files))


class BackupIdleHTTPTests(unittest.TestCase):
    def test_stalled_upload_releases_real_http_maintenance_admission(self):
        fixture = http_fixtures.ArchiveHTTPTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(fixture.tearDown)
        conn = http.client.HTTPConnection('127.0.0.1', fixture.server.server_port, timeout=2)
        self.addCleanup(conn.close)
        with mock.patch.object(backup, 'TRANSFER_TIMEOUT_SECONDS', 0.05), \
                mock.patch.object(backup, 'restore_package') as install:
            conn.putrequest('POST', '/api/backup/import')
            conn.putheader('Content-Type', 'application/zip')
            conn.putheader('Content-Length', '100')
            conn.endheaders()
            conn.send(b'partial')
            response = conn.getresponse()
            self.assertEqual(response.status, 408)
            response.read()
            install.assert_not_called()
        self.assertEqual(fixture.request('/api/health')[0], 200)
        self.assertFalse(web._activity_gate.exclusive)


class SharedBackupLimitTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.BackupTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_compressed_limit_stops_writes_before_temporary_zip_exceeds_limit(self):
        f = self.fixture
        with tempfile.TemporaryFile(mode='w+b') as out, mock.patch.object(backup, 'MAX_PACKAGE_BYTES', 500):
            with self.assertRaises(backup.BackupLimitError):
                backup.build_package(out, f.db, f.ops, f.archive.root, {})
            self.assertLessEqual(backup.package_size(out), backup.MAX_PACKAGE_BYTES)

    def test_actual_disk_package_roundtrip_and_zip64(self):
        f = self.fixture
        package = f.root/'backup.zip'
        # Lower only zipfile's test threshold to force real ZIP64 records.
        with mock.patch.object(zipfile, 'ZIP64_LIMIT', 100):
            backup.build_package(package, f.db, f.ops, f.archive.root, {})
        result = f.restore(package)
        self.assertTrue(result['restored_evaluations'])
        self.assertTrue(result['restored_operations'])
        with zipfile.ZipFile(package) as z:
            self.assertTrue(any(x.extract_version >= 45 for x in z.infolist()))

    def test_disk_backed_restore_failure_keeps_originals_and_clears_marker(self):
        f = self.fixture
        package = f.root/'backup.zip'
        backup.build_package(package, f.db, f.ops, f.archive.root, {})
        f.restore(package)
        archive_file = f.dest/'Evaluations/NVDA/run1/report.md'
        archive_file.write_bytes(b'local-original')
        def contents(path):
            with closing(sqlite3.connect(path)) as db:
                return list(db.iterdump())

        # SQLite safety snapshots may normalize file headers; compare all data/schema.
        before_db = contents(f.dest/'bakingmoney.db')
        before_ops = contents(f.dest/'bakingmoney.operations.db')

        def fail():
            raise OSError('injected install failure')

        with self.assertRaisesRegex(OSError, 'injected'):
            f.restore(package, initialize=fail)
        self.assertEqual(archive_file.read_bytes(), b'local-original')
        self.assertEqual(contents(f.dest/'bakingmoney.db'), before_db)
        self.assertEqual(contents(f.dest/'bakingmoney.operations.db'), before_ops)
        self.assertFalse((f.dest/'backups'/backup.MARKER).exists())

    @unittest.skipUnless(os.environ.get('BAKINGMONEY_LARGE_BACKUP_TEST') == '1',
                         'Opt-in real >512 MiB ZIP roundtrip requires temporary disk space')
    def test_real_large_v2_package_roundtrip(self):
        f = self.fixture
        manifest = f.archive.create('NVDA', 'large-fixture', 1, '2027-01-01T00:00:00Z')
        block = os.urandom(backup.COPY_CHUNK_BYTES)
        # Construct only synthetic fixture files/receipts, each below the archive cap.
        for i in range(3):
            name = f'large-{i}.zip'
            path = f.archive.path('NVDA', 'large-fixture', name)
            with path.open('wb') as out:
                for _ in range(171):
                    out.write(block)
            manifest['files'][name] = dict(path=name, sha256=backup.checksum(path),
                                           bytes=path.stat().st_size, role='other')
        atomic_json(f.archive.path('NVDA', 'large-fixture', 'manifest.json'), manifest)
        with tempfile.TemporaryFile(mode='w+b') as package:
            backup.build_package(package, f.db, f.ops, f.archive.root, {})
            self.assertGreater(backup.package_size(package), 512 * 1024 * 1024)
            self.assertTrue(f.restore(package)['restored_evaluations'])
        for name, receipt in manifest['files'].items():
            self.assertEqual(backup.checksum(f.dest/'Evaluations/NVDA/large-fixture'/name), receipt['sha256'])

    def test_compressed_boundary_is_identical_in_export_and_restore(self):
        f = self.fixture
        data = f.package().getvalue()
        with mock.patch.object(backup, 'MAX_PACKAGE_BYTES', len(data)):
            self.assertEqual(backup.check_package_size(BytesIO(data)), len(data))
            f.restore(BytesIO(data))
        with mock.patch.object(backup, 'MAX_PACKAGE_BYTES', len(data) - 1):
            with self.assertRaises(backup.BackupLimitError):
                f.restore(BytesIO(data))
        with mock.patch.object(backup, 'MAX_PACKAGE_BYTES', 1):
            with self.assertRaises(backup.BackupLimitError):
                f.package()
        self.assertGreater(backup.MAX_PACKAGE_BYTES, 512 * 1024 * 1024)

    def test_expanded_entry_and_manifest_limits_apply_on_both_paths(self):
        data = self.fixture.package().getvalue()
        for constant in ('MAX_EXPANDED_BYTES', 'MAX_ENTRIES', 'MAX_MANIFEST_BYTES'):
            with self.subTest(limit=constant), mock.patch.object(backup, constant, 1):
                with self.assertRaises(ValueError):
                    self.fixture.package()
                with self.assertRaises(ValueError):
                    self.fixture.restore(BytesIO(data))

    def test_expanded_budget_includes_manifest_before_installation(self):
        data = self.fixture.package().getvalue()
        with zipfile.ZipFile(BytesIO(data)) as z:
            total = sum(x.file_size for x in z.infolist())
        with mock.patch.object(backup, 'MAX_EXPANDED_BYTES', total):
            self.fixture.restore(BytesIO(data))
        with mock.patch.object(backup, 'MAX_EXPANDED_BYTES', total - 1):
            with self.assertRaises(backup.BackupLimitError):
                self.fixture.restore(BytesIO(data))


if __name__ == '__main__':
    unittest.main()

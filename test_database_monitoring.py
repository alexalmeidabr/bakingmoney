from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest import mock

import database_monitoring as dm
from test_http_concurrency import ConcurrentHTTPTests


class MetricsTests(unittest.TestCase):
    def test_capacity_loss_is_explicit_scoped_to_window_and_survives_restart(self):
        monitor = dm.Monitor()
        now = int(time.time() // 300) * 300
        with tempfile.TemporaryDirectory() as td, mock.patch.object(dm, 'MAX_SERIES', 2):
            path = Path(td) / 'history.json'
            monitor.start_history(path)
            with mock.patch.object(dm.time, 'time', return_value=now - 7200):
                monitor.record('db', 'main:INSERT', 20, error=True, busy=True)
            with mock.patch.object(dm.time, 'time', return_value=now):
                monitor.record('db', 'main:SELECT', 1)
                monitor.record('http', '/api/analysis 200', 1)
                day = monitor.snapshot(24)
                self.assertTrue(day['coverage']['capacity_truncated'])
                self.assertEqual(day['coverage']['dropped_samples'], 1)
                self.assertEqual(day['coverage']['dropped_series'], 1)
                self.assertEqual(sum(m['busy_errors'] for m in day['metrics']), 0)
                self.assertFalse(monitor.snapshot(1)['coverage']['capacity_truncated'])
            monitor.close()
            restored = dm.Monitor()
            restored.start_history(path)
            try:
                self.assertTrue(restored.snapshot(24)['coverage']['capacity_truncated'])
                self.assertEqual(restored.snapshot(24)['coverage']['dropped_samples'], 1)
            finally:
                restored.close()

    def test_shutdown_waits_for_slow_flush_then_persists_latest_counts(self):
        monitor = dm.Monitor()
        entered, release, closed = threading.Event(), threading.Event(), threading.Event()
        with tempfile.TemporaryDirectory() as td:
            monitor.path = Path(td) / 'history.json'
            monitor.record('http', '/api/analysis 200', 1)
            original = Path.write_text
            def slow_write(path, data, **kwargs):
                if threading.current_thread().name == 'slow-metrics-test':
                    entered.set()
                    if not release.wait(10):
                        raise TimeoutError('Test gate expired')
                return original(path, data, **kwargs)
            with mock.patch.object(Path, 'write_text', slow_write):
                monitor.thread = threading.Thread(target=monitor.flush, name='slow-metrics-test')
                monitor.thread.start()
                self.assertTrue(entered.wait(2))
                monitor.record('http', '/api/analysis 200', 2)
                closer = threading.Thread(target=lambda: (monitor.close(), closed.set()))
                closer.start()
                try:
                    # Previously close returned after two seconds, leaving an
                    # older writer able to replace its final snapshot.
                    self.assertFalse(closed.wait(2.2))
                finally:
                    release.set()
                    closer.join(3)
                    monitor.thread.join(3)
                self.assertTrue(closed.is_set())
                data = json.loads(monitor.path.read_text())
                self.assertEqual(data['rows'][0][3][0], 2)
                self.assertIsNone(monitor.history_error)

    def test_histograms_retention_and_history_restart(self):
        monitor = dm.Monitor()
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'history.json'
            monitor.start_history(path)
            monitor.record('db', 'main:SELECT', 20)
            monitor.record('db', 'main:SELECT', 100, error=True, busy=True)
            monitor.close()
            restored = dm.Monitor()
            restored.start_history(path)
            try:
                metric = restored.snapshot(24)['metrics'][0]
                self.assertEqual(metric['count'], 2)
                self.assertEqual(metric['busy_errors'], 1)
                self.assertEqual(metric['p95_ms'], 100)
                self.assertEqual(metric['average_ms'], 60)
                with mock.patch.object(dm.time, 'time', return_value=dm.time.time() + dm.RETENTION + 400):
                    restored.record('db', 'main:SELECT', 1)
                    self.assertEqual(len(restored.rows), 1)
            finally:
                restored.close()

    def test_sqlite_busy_is_measured_without_retaining_sql_or_values(self):
        monitor = dm.Monitor()
        with mock.patch.object(dm, 'monitor', monitor), tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'db.sqlite'
            with closing(dm.connect(path)) as first, closing(dm.connect(path, timeout=.02)) as second:
                first.execute('CREATE TABLE private(value TEXT)')
                first.execute('INSERT INTO private VALUES(?)', ('secret-account-number',))
                with self.assertRaises(sqlite3.OperationalError):
                    second.execute('INSERT INTO private VALUES(?)', ('private evidence',))
                first.rollback()
                with second:
                    second.execute('INSERT INTO private VALUES(?)', ('after-rollback',))
                self.assertEqual(list(second.execute('SELECT value FROM private'))[0][0], 'after-rollback')
            data = monitor.snapshot(24)
            self.assertEqual(data['open_connections']['main'], 0)
            self.assertEqual(sum(m['busy_errors'] for m in data['metrics']), 1)
            self.assertTrue(any(m['kind'] == 'transaction' for m in data['metrics']))
            serialized = json.dumps(data)
            self.assertNotIn('secret-account-number', serialized)
            self.assertNotIn('private evidence', serialized)
            self.assertNotIn('CREATE TABLE', serialized)

    def test_missing_database_not_created_by_diagnostics(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'absent.db'
            self.assertFalse(dm.database_status(path)['exists'])
            self.assertFalse(path.exists())

    def test_history_failure_does_not_stop_collection(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'history.json'
            path.write_text('broken')
            monitor = dm.Monitor()
            monitor.start_history(path)
            try:
                self.assertIsNotNone(monitor.history_error)
                monitor.record('http', '/api/analysis 200', 1)
                self.assertEqual(monitor.snapshot(24)['metrics'][0]['count'], 1)
            finally:
                monitor.close()

    def test_route_labels_remove_symbols_parameters_and_identifiers(self):
        label = dm.route_label('/api/evaluations/SECRET-TICKER/run_123/files/private.md?token=secret')
        self.assertEqual(label, '/api/evaluations/:item/:item/files/:item')


class DashboardHTTPTests(ConcurrentHTTPTests):
    def test_dashboard_and_validation(self):
        status, data = self.request('GET', '/api/admin/database-health?hours=168')
        self.assertEqual(status, 200)
        self.assertEqual(data['hours'], 168)
        self.assertEqual(set(data['databases']), {'main', 'operations'})
        self.assertIn('workers', data)
        self.assertIn('coverage', data)
        self.assertEqual(self.request('GET', '/api/admin/database-health?hours=999')[0], 400)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([loader.loadTestsFromTestCase(MetricsTests),
                               DashboardHTTPTests('test_dashboard_and_validation')])


if __name__ == '__main__':
    unittest.main()

"""Bounded aggregate telemetry; never retains SQL, parameters or request bodies."""
import json
from contextlib import contextmanager
from contextvars import ContextVar
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import system_monitor as sm

# Request-local: mobile reads cannot change any database, while desktop writes
# and running workers retain their ordinary connections on other threads.
READ_ONLY_REQUEST = ContextVar('bakingmoney_read_only_request', default=False)


@contextmanager
def read_only_scope():
    token = READ_ONLY_REQUEST.set(True)
    try:
        yield
    finally:
        READ_ONLY_REQUEST.reset(token)

LIMITS = (1, 5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000, 120000)
RETENTION = 7 * 86400
MAX_SERIES = 30000


def route_label(path):
    words = {'api', 'analysis', 'positions', 'jobs', 'review-runs', 'events', 'evaluations',
             'files', 'accept', 'agent-scenarios', 'preflight', 'core-evidence', 'key-variables',
             'price', 'refresh-prices', 'momentum', 'update', 'backup', 'export', 'import',
             'configuration', 'general', 'prompts', 'alerts', 'status', 'health', 'earnings-review',
             'action-plan', 'action-plan-simulations', 'manual-execution-quotes', 'refresh',
             'manual-execution-triggers', 'versions', 'external-scenarios'}
    words.update({'paper-trading', 'preview', 'reconcile', 'run', 'arm', 'pause', 'stop',
                  'settings', 'cycles', 'ib-connections', 'ib-accounts', 'refresh',
                  'rerun-scenarios', 'update-cutoff', 'news-monitor', 'company-news',
                  'calendar', 'economic-review', 'context', 'capabilities'})
    return '/'.join(p if not p or p in words else ':item' for p in path.split('?')[0].split('/'))[:180]


class Monitor:
    def __init__(self):
        self.lock = threading.Lock()
        self.flush_lock = threading.Lock()
        self.rows = {}
        self.connections = {'main': 0, 'operations': 0}
        self.active = 0
        self.started = time.time()
        self.history_error = None
        self.path = None
        self.stop = threading.Event()
        self.thread = None
        self.last_prune = 0
        self.capacity_lost_until = 0
        self.dropped_series = 0
        self.dropped_samples = 0

    def record(self, kind, label, milliseconds, error=False, busy=False):
        try:
            now = int(time.time() // 300) * 300
            milliseconds = max(0, float(milliseconds))
            if not math.isfinite(milliseconds):
                return
            key = (now, kind, label)
            with self.lock:
                if now != self.last_prune:
                    self.rows = {k: v for k, v in self.rows.items() if k[0] >= now - RETENTION}
                    self.last_prune = now
                if key not in self.rows and len(self.rows) >= MAX_SERIES:
                    oldest = min(self.rows)
                    self.capacity_lost_until = max(self.capacity_lost_until, oldest[0] + 300)
                    self.dropped_series += 1
                    self.dropped_samples += self.rows.pop(oldest)[0]
                row = self.rows.setdefault(key, [0, 0., 0., 0, 0, [0] * (len(LIMITS) + 1)])
                row[0] += 1
                row[1] += milliseconds
                row[2] = max(row[2], milliseconds)
                row[3] += int(error)
                row[4] += int(busy)
                index = next((i for i, bound in enumerate(LIMITS) if milliseconds <= bound), len(LIMITS))
                row[5][index] += 1
        except Exception:
            # Telemetry must not change the result of a business operation.
            pass

    def start_history(self, path):
        self.path = Path(path)
        try:
            if self.path.exists():
                if self.path.stat().st_size > 32 * 1024 * 1024:
                    raise ValueError('History exceeds size limit')
                data = json.loads(self.path.read_text(encoding='utf-8'))
                loss = data.get('capacity_loss', {})
                for field in ('capacity_lost_until', 'dropped_series', 'dropped_samples'):
                    value = loss.get(field, 0)
                    if type(value) is not int or value < 0:
                        raise ValueError('Invalid capacity-loss metadata')
                    setattr(self, field, value)
                # Legacy snapshots at the cap cannot prove that no earlier
                # buckets were evicted by the previous implementation.
                if 'capacity_loss' not in data and len(data['rows']) >= MAX_SERIES:
                    self.capacity_lost_until = max(self.capacity_lost_until,
                                                   max(row[0] for row in data['rows']) + 300)
                for timestamp, kind, label, row in data['rows'][-MAX_SERIES:]:
                    if (timestamp >= time.time() - RETENTION and kind in {'http', 'db', 'transaction', 'backup', 'worker', 'api', 'stage', 'broker'}
                            and isinstance(label, str) and len(label) <= 180
                            and len(row) == 6 and len(row[5]) == len(LIMITS) + 1
                            and all(isinstance(n, (int, float)) and math.isfinite(n) and n >= 0
                                    for n in row[:5] + row[5])):
                        self.rows[(timestamp, kind, label)] = row
        except Exception:
            self.history_error = 'Previous metrics history could not be loaded'
        def persist():
            while not self.stop.wait(60):
                self.flush()
        self.thread = threading.Thread(target=persist, name='BakingMoney-metrics', daemon=True)
        self.thread.start()

    def flush(self):
        if self.path is None:
            return
        # Acquire before taking the snapshot, so a delayed writer can never
        # replace a snapshot taken later. Collection uses its own short lock.
        with self.flush_lock:
            self._flush_locked()

    def _flush_locked(self):
        try:
            with self.lock:
                rows = [[*k, [*v[:5], list(v[5])]] for k, v in self.rows.items() if k[0] >= time.time() - RETENTION]
                loss = dict(capacity_lost_until=self.capacity_lost_until,
                            dropped_series=self.dropped_series, dropped_samples=self.dropped_samples)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix('.tmp')
            temporary.write_text(json.dumps({'schema_version': 2, 'rows': rows, 'capacity_loss': loss}, allow_nan=False), encoding='utf-8')
            os.replace(temporary, self.path)
            self.history_error = None
        except Exception:
            self.history_error = 'Metrics history could not be saved; current metrics remain available'

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join()
        self.flush()

    def snapshot(self, hours):
        groups, trend = {}, {}
        with self.lock:
            rows = [(k, [*v[:5], list(v[5])]) for k, v in self.rows.items()
                    if k[0] >= time.time() - hours * 3600]
            active, connections = self.active, dict(self.connections)
            coverage = dict(capacity_truncated=self.capacity_lost_until > time.time() - hours * 3600,
                            capacity_lost_until=self.capacity_lost_until or None,
                            dropped_series=self.dropped_series, dropped_samples=self.dropped_samples,
                            series_limit=MAX_SERIES)
        for (timestamp, kind, label), row in rows:
            for dest, key in ((groups, (kind, label)), (trend, (timestamp, kind))):
                total = dest.setdefault(key, [0, 0., 0., 0, 0, [0] * (len(LIMITS) + 1)])
                for i in (0, 1, 3, 4):
                    total[i] += row[i]
                total[2] = max(total[2], row[2])
                total[5] = [a + b for a, b in zip(total[5], row[5])]
        def values(row):
            def percentile(p):
                count = 0
                for i, number in enumerate(row[5]):
                    count += number
                    if count >= row[0] * p:
                        return min(LIMITS[i], row[2]) if i < len(LIMITS) else row[2]
                return 0
            return dict(count=row[0], average_ms=row[1] / max(1, row[0]), max_ms=row[2],
                        errors=row[3], busy_errors=row[4], p50_ms=percentile(.5), p95_ms=percentile(.95))
        return dict(hours=hours, observed_since=self.started, active_requests=active,
                    first_sample_at=min((k[0] for k, _ in rows), default=None),
                    open_connections=connections, history_error=self.history_error,
                    coverage=coverage,
                    metrics=[dict(kind=k[0], label=k[1], **values(v)) for k, v in sorted(groups.items())],
                    trend=[dict(timestamp=k[0], kind=k[1], **values(v)) for k, v in sorted(trend.items())])


monitor = Monitor()


class TimedCursor(sqlite3.Cursor):
    def execute(self, sql, parameters=()):
        return self.connection.measure(lambda: super(TimedCursor, self).execute(sql, parameters), sql)

    def executemany(self, sql, parameters):
        return self.connection.measure(lambda: super(TimedCursor, self).executemany(sql, parameters), sql)

    def executescript(self, sql):
        return self.connection.measure(lambda: super(TimedCursor, self).executescript(sql), 'SCRIPT')

    def fetchone(self):
        return self.connection.measure(lambda: super(TimedCursor, self).fetchone(), 'FETCH')

    def fetchall(self):
        return self.connection.measure(lambda: super(TimedCursor, self).fetchall(), 'FETCH')

    def fetchmany(self, size=None):
        return self.connection.measure(lambda: super(TimedCursor, self).fetchmany() if size is None
                                       else super(TimedCursor, self).fetchmany(size), 'FETCH')

    def __next__(self):
        return self.connection.measure(lambda: super(TimedCursor, self).__next__(), 'FETCH')


class TimedConnection(sqlite3.Connection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.metric_label = 'main'
        self.transaction_started = None
        self.counted = False
        self.closed_metric = False
        self.monitor_key = id(self)

    def measure(self, callback, sql):
        start = time.perf_counter()
        error = busy = False
        failure = None
        try:
            return callback()
        except StopIteration:
            raise
        except Exception as exc:
            failure = exc
            error = True
            code = getattr(exc, 'sqlite_errorcode', 0) or 0
            busy = (code & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
            raise
        finally:
            operation = (str(sql).strip().split() or ['OTHER'])[0].upper()
            if operation not in {'SELECT', 'INSERT', 'UPDATE', 'DELETE', 'PRAGMA', 'BEGIN',
                                 'COMMIT', 'ROLLBACK', 'FETCH', 'SCRIPT'}:
                operation = 'OTHER'
            monitor.record('db', self.metric_label + ':' + operation,
                           (time.perf_counter() - start) * 1000, error, busy)
            sm.recorder.database(self.metric_label, operation, (time.perf_counter()-start)*1000, failure)
            sm.recorder.connection(self.monitor_key, self.metric_label, 'transaction', self.in_transaction)
            if self.in_transaction and self.transaction_started is None:
                self.transaction_started = start
            elif not self.in_transaction:
                self.end_transaction()

    def end_transaction(self):
        if self.transaction_started is not None:
            monitor.record('transaction', self.metric_label,
                           (time.perf_counter() - self.transaction_started) * 1000)
            self.transaction_started = None

    def cursor(self, factory=TimedCursor):
        return super().cursor(factory)

    def execute(self, sql, parameters=()):
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql, parameters):
        return self.cursor().executemany(sql, parameters)

    def executescript(self, sql):
        return self.cursor().executescript(sql)

    def commit(self):
        return self.measure(super().commit, 'COMMIT')

    def rollback(self):
        return self.measure(super().rollback, 'ROLLBACK')

    def __exit__(self, *args):
        try:
            return self.measure(lambda: super(TimedConnection, self).__exit__(*args), 'COMMIT' if args[0] is None else 'ROLLBACK')
        finally:
            self.end_transaction()

    def close(self):
        try:
            return super().close()
        finally:
            self.end_transaction()
            sm.recorder.connection(self.monitor_key, self.metric_label, 'close')
            if self.counted and not self.closed_metric:
                with monitor.lock:
                    monitor.connections[self.metric_label] -= 1
                self.closed_metric = True


def connect(path, timeout=5, label='main'):
    if READ_ONLY_REQUEST.get():
        connection = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True,
                                     timeout=timeout, factory=TimedConnection)
        connection.execute('PRAGMA query_only=ON')
    else:
        connection = sqlite3.connect(path, timeout=timeout, factory=TimedConnection)
    connection.metric_label = label
    with monitor.lock:
        monitor.connections[label] += 1
    connection.counted = True
    sm.recorder.connection(connection.monitor_key, label, 'open')
    return connection


def database_status(path):
    path = Path(path)
    result = dict(exists=path.is_file(), bytes=0, wal_bytes=0, journal_mode=None)
    if not result['exists']:
        return result
    try:
        result['bytes'] = path.stat().st_size
        wal = Path(str(path) + '-wal')
        result['wal_bytes'] = wal.stat().st_size if wal.exists() else 0
        c = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=.1)
        try:
            result['journal_mode'] = c.execute('PRAGMA journal_mode').fetchone()[0]
            result['page_count'] = c.execute('PRAGMA page_count').fetchone()[0]
            result['free_pages'] = c.execute('PRAGMA freelist_count').fetchone()[0]
        finally:
            c.close()
    except Exception:
        result['error'] = 'Database metadata temporarily unavailable'
    return result


"""One bounded, durable in-app AI worker. Uncertain mutations never auto-retry."""
from contextlib import contextmanager
from contextvars import ContextVar
import asyncio
import hashlib
import json
import logging
import queue
import sqlite3
import threading
import time
import uuid
from database_monitoring import connect as monitored_connect
from request_concurrency import overlaps
import system_monitor as sm
_progress = ContextVar('operational_progress', default=None)

def report_progress(message):
    callback = _progress.get()
    if callback:
        try:
            callback(message)
        except Exception:
            # Monitoring must never turn a successful business operation into
            # a failed analysis/cutoff update merely because its journal is busy.
            logging.getLogger(__name__).warning('Unable to persist AI progress', exc_info=True)

def in_background_job():
    return _progress.get() is not None

class JobConflict(ValueError):
    pass

class JobCapacity(ValueError):
    pass

class JobManager:

    def __init__(self, db_path, capacity=8, clock=time.time, loop_factory=None, on_close=None):
        self.db_path = str(db_path)
        self.clock = clock
        self.capacity = capacity
        self.tasks = queue.Queue()
        self.lock = threading.Lock()
        self.pending_resources = {}
        self.active_mutations = {}
        self.closed = False
        self.loop_factory = loop_factory
        self.on_close = on_close
        self.failure = None
        with self.connect() as c:
            c.executescript('CREATE TABLE IF NOT EXISTS operational_jobs(\n   id TEXT PRIMARY KEY,request_key TEXT UNIQUE NOT NULL,digest TEXT NOT NULL,operation TEXT NOT NULL,\n   state TEXT NOT NULL,created REAL NOT NULL,updated REAL NOT NULL,progress_at REAL NOT NULL,\n   message TEXT NOT NULL,result TEXT);')
            c.execute("UPDATE operational_jobs SET state='interrupted',message='Server restarted; reconcile any saved result before retrying',updated=? WHERE state IN ('queued','running')", (clock(),))
        self.worker = threading.Thread(target=self._work, name='BakingMoney-AI-worker', daemon=True)
        self.worker.start()

    @contextmanager
    def connect(self):
        c = monitored_connect(self.db_path, timeout=2, label='operations')
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def _snapshot(self, row, include_result=True):
        r = dict(row)
        r['status'] = r.pop('state')
        now = self.clock()
        r['elapsed_seconds'] = max(0, now - r['created'])
        r['no_progress_seconds'] = max(0, now - r['progress_at'])
        if r['status'] == 'running' and r['no_progress_seconds'] >= 300:
            r['status'] = 'blocked'
        if self.failure and r['status'] in ('queued', 'running', 'blocked'):
            r['status'] = 'interrupted'
            r['message'] = 'Worker monitoring failed; reconcile any result before restarting: ' + self.failure
        r['result'] = json.loads(r['result']) if include_result and r['result'] else None
        r.pop('digest', None)
        return r

    def get(self, id):
        with self.connect() as c:
            row = c.execute('SELECT * FROM operational_jobs WHERE id=?', (id,)).fetchone()
        if not row:
            raise KeyError('Job not found')
        return self._snapshot(row)

    def get_by_request(self, request_key):
        with self.connect() as c:
            row = c.execute('SELECT * FROM operational_jobs WHERE request_key=?', (request_key,)).fetchone()
        if not row:raise KeyError('Job request not found; do not assume it was submitted')
        return self._snapshot(row)

    def list(self):
        with self.connect() as c:
            rows = c.execute('SELECT * FROM operational_jobs ORDER BY created DESC LIMIT 30').fetchall()
        return [self._snapshot(r, False) for r in rows]

    def has_pending(self):
        with self.connect() as c:
            return bool(c.execute("SELECT 1 FROM operational_jobs WHERE state IN ('queued','running') LIMIT 1").fetchone())

    @contextmanager
    def mutation(self, resources):
        token = object()
        with self.lock:
            if self.failure:
                raise JobConflict('AI worker state is uncertain; reconcile its result before editing')
            if any(overlaps(resources, held) for held in
                   [*self.pending_resources.values(), *self.active_mutations.values()]):
                raise JobConflict('Another operation is editing the same resource; reconcile it before saving')
            self.active_mutations[token] = resources
        try:
            yield
        finally:
            with self.lock:
                self.active_mutations.pop(token, None)

    def submit(self, key, operation, payload, callback, resources=('*',)):
        if not isinstance(key, str) or not key or len(key) > 120:
            raise ValueError('A request key of at most 120 characters is required')
        fingerprint = hashlib.sha256(json.dumps([operation, payload], sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        with self.lock:
            if self.closed or self.failure or not self.worker.is_alive():
                raise JobCapacity('AI worker is stopped')
            with self.connect() as c:
                c.execute('BEGIN IMMEDIATE')
                old = c.execute('SELECT * FROM operational_jobs WHERE request_key=?', (key,)).fetchone()
                if old:
                    if old['digest'] != fingerprint:
                        raise JobConflict('Request key already belongs to different work')
                    return self._snapshot(old)
                if any(overlaps(resources, held) for held in self.active_mutations.values()):
                    raise JobConflict('Another request is editing this resource')
                count = c.execute("SELECT COUNT(*) FROM operational_jobs WHERE state IN ('queued','running')").fetchone()[0]
                if count >= self.capacity:
                    raise JobCapacity('AI queue is full; wait for current work to finish')
                id = str(uuid.uuid4())
                now = self.clock()
                c.execute('INSERT INTO operational_jobs VALUES(?,?,?,?,?,?,?,?,?,NULL)', (id, key, fingerprint, operation, 'queued', now, now, now, 'Queued'))
            self.pending_resources[id] = resources
            self.tasks.put((id, sm.background(callback, operation)))
        return self.get(id)

    def _set(self, id, state=None, message=None, result=None):
        with self.connect() as c:
            if state:
                c.execute('UPDATE operational_jobs SET state=?,updated=? WHERE id=?', (state, self.clock(), id))
            if message:
                c.execute('UPDATE operational_jobs SET message=?,progress_at=?,updated=? WHERE id=?', (str(message)[:2000], self.clock(), self.clock(), id))
            if result is not None:
                c.execute('UPDATE operational_jobs SET result=? WHERE id=?', (json.dumps(result, allow_nan=False), id))

    def _work(self):
        loop = None
        while True:
            item = self.tasks.get()
            if item is None:
                self.tasks.task_done()
                if self.on_close:
                    try:self.on_close()
                    except Exception:logging.getLogger(__name__).warning('Unable to close AI worker connection', exc_info=True)
                if loop:
                    loop.close()
                return
            id, callback = item
            try:
                self._set(id, 'running', 'Starting in-app AI operation')
                if self.loop_factory and loop is None:
                    loop = self.loop_factory()
                    asyncio.set_event_loop(loop)
                token = _progress.set(lambda message: self._set(id, message=message))
                try:
                    result = callback()
                    if not isinstance(result, dict) or 'status_code' not in result or 'data' not in result:
                        raise ValueError('AI handler did not return a captured JSON response')
                    self._set(id, 'succeeded' if 200 <= result['status_code'] < 300 else 'failed', 'Finished', result)
                finally:
                    _progress.reset(token)
            except Exception as e:
                try:
                    self._set(id, 'failed', 'Operation failed; inspect the error before retrying', {'status_code': 500, 'data': {'error': str(e)[:1000]}})
                except Exception as bookkeeping_error:
                    self.failure = str(bookkeeping_error)[:500]
                    logging.getLogger(__name__).error('AI worker bookkeeping unavailable; no callback will be replayed', exc_info=True)
                    if self.on_close:
                        try:self.on_close()
                        except Exception:pass
                    if loop:loop.close()
                    return
            finally:
                with self.lock:
                    self.pending_resources.pop(id, None)
                self.tasks.task_done()

    def close(self):
        with self.lock:
            if not self.closed:
                self.closed = True
                self.tasks.put(None)
        self.worker.join(timeout=4)


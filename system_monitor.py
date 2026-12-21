"""Bounded, passive request tracing. No SQL, payloads, account IDs or broker text."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
import math
import re
import threading
import time
import uuid

_trace = ContextVar('system_trace', default=None)
_parent = ContextVar('system_span', default=None)
_connection = ContextVar('system_connection', default=None)
_suspended = ContextVar('system_suspended', default=False)
MAX_ACTIVE = 128
MAX_RECENT = 100
MAX_SPANS = 100
MAX_EVENTS = 100
RETENTION = 7 * 86400
PROFILES = {'live', 'paper', 'paper-execution', 'unknown'}
STAGES = {'application.access', 'application.dispatch', 'response.prepare',
          'plan.calculate', 'db.operation', 'tws.queue', 'tws.execute',
          'tws.connect', 'tws.contracts', 'tws.quotes', 'tws.retry',
          'tws.batch', 'tws.account', 'tws.history', 'tws.order-preview',
          'tws.submit', 'tws.cancel', 'paper.command', 'paper.monitor', 'ai.job'}
STAGES.update({'db.load-analyses', 'db.load-positions', 'db.save-positions'})
COUNTERS = {'contracts', 'batches', 'quotes_received', 'missing_quotes',
            'retry_contracts', 'retry_recovered', 'blocked_contracts',
            'delayed_quotes', 'cached_quotes', 'fresh_quotes', 'timeouts',
            'outbound_requests', 'batch_index', 'first_quote_ms', 'queue_wait_ms'}
NAMES = {'preview': 'Preview Plan', 'reconcile': 'Sync broker', 'run': 'Execute action plan',
         'refresh-prices': 'Refresh analysis prices', 'positions': 'Positions',
         'action-plan': 'Action Plan', 'momentum': 'Update momentum', 'export': 'Export backup'}


def safe_call(function):
    @wraps(function)
    def safe(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception:
            return None
    return safe


def profile(value=None):
    if value is None:
        value = _connection.get()
    if value is None:
        from ib_connections import active_profile
        value = active_profile.get()
    return value if value in PROFILES else 'unknown'


def normalized(path):
    from database_monitoring import route_label
    return route_label(path)


def operation(path):
    parts = path.split('?')[0].strip('/').split('/')
    for part in reversed(parts):
        if part in NAMES:
            return NAMES[part]
    return normalized(path)


def outcome(status):
    if status == 202: return 'accepted'
    if status == 409: return 'conflict'
    if status >= 500: return 'server failure'
    if status >= 400: return 'rejected'
    return 'success'


class Recorder:
    def __init__(self):
        self.lock = threading.RLock()
        self.active = {}
        self.recent = deque(maxlen=MAX_RECENT)
        self.slow = deque(maxlen=MAX_RECENT)
        self.broker_calls = deque(maxlen=10000)
        self.events = deque(maxlen=MAX_EVENTS)
        self.connections = {}
        self.broker = {}
        self.dropped = 0
        self.started_at = time.time()

    def _export(self, trace):
        result = {k: deepcopy(v) for k, v in trace.items() if not k.startswith('_')}
        now = time.perf_counter()
        if trace.get('finished_at') is None:
            result['duration_ms'] = max(0, (now - trace['_start']) * 1000)
        result['admission_to_finish_ms'] = result['duration_ms'] + result['counters'].get('queue_wait_ms', 0)
        for span in result['spans']:
            if span.get('duration_ms') is None:
                span['elapsed_ms'] = max(0, result['duration_ms'] - span['offset_ms'])
        return result

    @safe_call
    def begin(self, method, path, parent_id=None, source='http'):
        trace = dict(id=uuid.uuid4().hex, parent_id=parent_id, method=method,
                     endpoint=normalized(path), operation=operation(path), source=source,
                     started_at=time.time(), finished_at=None, status=None, outcome='running',
                     duration_ms=0, spans=[], db={}, counters={}, dropped_spans=0,
                     _start=time.perf_counter())
        with self.lock:
            if len(self.active) >= MAX_ACTIVE:
                self.dropped += 1
                return None
            self.active[trace['id']] = trace
        return trace

    @safe_call
    def finish(self, trace, status):
        if not trace: return
        with self.lock:
            trace.update(finished_at=time.time(), status=status,
                         duration_ms=max(0, (time.perf_counter()-trace['_start'])*1000),
                         outcome=('partial success' if status < 300 and
                                  (trace['counters'].get('missing_quotes', 0) or
                                   trace['counters'].get('blocked_contracts', 0)) else outcome(status)))
            self.active.pop(trace['id'], None)
            exported = self._export(trace)
            self.recent.appendleft(exported)
            if trace['duration_ms'] >= 1000 or status >= 400 or trace['outcome'] == 'partial success':
                self.slow.appendleft(exported)
        record('api', trace['method'] + ' ' + trace['endpoint'] + ' ' + trace['outcome'],
               trace['duration_ms'], status >= 500)

    @safe_call
    def database(self, label, name, elapsed, error=None):
        if _suspended.get(): return
        trace = _trace.get()
        if trace is None and error is None: return
        code = getattr(error, 'sqlite_errorname', None)
        category = ('busy/locked' if code and ('BUSY' in code or 'LOCKED' in code) else
                    'constraint' if code and 'CONSTRAINT' in code else 'database error')
        with self.lock:
            if trace:
                metric = trace['db'].setdefault(label+':'+name, dict(count=0, duration_ms=0, errors=0))
                metric['count'] += 1
                metric['duration_ms'] += elapsed
                metric['errors'] += int(error is not None)
            if error is not None:
                self.events.appendleft(dict(at=time.time(), kind='database', category=category,
                    code=code if code and re.fullmatch(r'SQLITE_[A-Z_]+', code) else 'SQLITE_ERROR',
                    operation=label+':'+name, trace_id=trace['id'] if trace else None))

    @safe_call
    def connection(self, key, label, action, transaction=False):
        with self.lock:
            if action == 'open':
                if len(self.connections) < 256:
                    self.connections[key] = dict(database=label, opened_at=time.time(), transaction_at=None)
            elif action == 'close': self.connections.pop(key, None)
            elif key in self.connections:
                entry = self.connections[key]
                if transaction and entry['transaction_at'] is None: entry['transaction_at'] = time.time()
                if not transaction: entry['transaction_at'] = None

    @safe_call
    def broker_event(self, connection, code):
        connection = profile(connection)
        if type(code) is not int: return
        category = ('pacing' if code == 100 else 'subscription limit' if code == 101 else
                    'connectivity lost' if code in {1100, 1300, 2103, 2105, 2110} else
                    'connectivity restored' if code in {1101, 1102, 2104, 2106} else
                    'information' if code in {2107, 2108, 2158} else
                    'delayed data' if code in {10167, 10090} else
                    'permission' if code in {354, 10089, 10168} else
                    'contract' if code == 200 else 'broker message')
        trace = _trace.get()
        with self.lock:
            self.events.appendleft(dict(at=time.time(), kind='broker', profile=connection,
                category=category, code=code, trace_id=trace['id'] if trace else None))
            state = self.broker.setdefault(connection, {})
            state['last_event_at'] = time.time()
            # Farm events do not prove the entire upstream connection is healthy.
            if code in {1100, 1300, 2110}: state['upstream'] = 'interrupted'
            if code in {1101, 1102}: state['upstream'] = 'restored'
        record('broker', connection+':'+category, 0, category in {'pacing', 'permission', 'contract'})

    @safe_call
    def connected(self, connection, connected):
        with self.lock:
            state = self.broker.setdefault(profile(connection), {})
            state.update(connected=bool(connected), checked_at=time.time())

    @safe_call
    def broker_call(self, connection):
        now = time.time()
        with self.lock:
            self.broker_calls.append((now, connection))
            while self.broker_calls and self.broker_calls[0][0] < now-60:
                self.broker_calls.popleft()

    @safe_call
    def snapshot(self, hours):
        cutoff = time.time() - hours*3600
        with self.lock:
            recent = [deepcopy(t) for t in self.recent if t['started_at'] >= cutoff]
            active = [self._export(t) for t in self.active.values()]
            now = time.time()
            return dict(active=active, recent=recent,
                slow=[deepcopy(t) for t in self.slow if t['started_at'] >= cutoff],
                events=[deepcopy(e) for e in self.events if e['at'] >= cutoff],
                connections=[dict(v, age_seconds=max(0, now-v['opened_at']),
                    transaction_seconds=max(0, now-v['transaction_at']) if v['transaction_at'] else None)
                    for v in self.connections.values()], broker=deepcopy(self.broker),
                broker_rates={p: dict(last_second=sum(1 for at, c in self.broker_calls if c==p and at>=now-1),
                    last_minute=sum(1 for at, c in self.broker_calls if c==p and at>=now-60)) for p in PROFILES},
                started_at=self.started_at, dropped_traces=self.dropped,
                detail_limit=MAX_RECENT, span_limit=MAX_SPANS,
                detail_scope='Recent traces and events are bounded and reset on server restart. Aggregates retain seven days.')


recorder = Recorder()


@safe_call
def record(kind, label, elapsed, error=False):
    if _suspended.get(): return
    from database_monitoring import monitor
    monitor.record(kind, label, elapsed, error)


def current_id():
    trace = _trace.get()
    return trace['id'] if trace else None


@contextmanager
def suspend():
    token = _suspended.set(True)
    try:
        yield None
    finally:
        _suspended.reset(token)


@contextmanager
def request(method, path, parent_id=None, source='http'):
    trace = recorder.begin(method, path, parent_id, source)
    token = _trace.set(trace)
    parent = _parent.set(None)
    try:
        yield trace
    finally:
        _parent.reset(parent)
        _trace.reset(token)


@contextmanager
def span(name, connection=None):
    """Only fixed application stage names enter telemetry; business errors propagate."""
    start = time.perf_counter()
    trace = _trace.get()
    row = None
    token = None
    connection = profile(connection)
    connection_token = _connection.set(connection)
    try:
        if name in STAGES and trace:
            with recorder.lock:
                if len(trace['spans']) < MAX_SPANS:
                    row = dict(id=len(trace['spans'])+1, parent_id=_parent.get(), name=name,
                        profile=connection, offset_ms=max(0, (start-trace['_start'])*1000),
                        duration_ms=None, failed=False)
                    trace['spans'].append(row)
                else: trace['dropped_spans'] += 1
            if row: token = _parent.set(row['id'])
    except Exception:
        row = None
    failed = False
    try:
        yield
    except BaseException as exc:
        failed = True
        if row:
            with recorder.lock:
                row['error_category'] = 'timeout' if isinstance(exc, TimeoutError) else 'validation' if isinstance(exc, ValueError) else 'operation failure'
        raise
    finally:
        elapsed = max(0, (time.perf_counter()-start)*1000)
        if token is not None: _parent.reset(token)
        _connection.reset(connection_token)
        if row:
            with recorder.lock: row.update(duration_ms=elapsed, failed=failed)
        if name in STAGES:
            # Include endpoint for stage comparison without unbounded IDs/symbols.
            label = connection+':'+name+(' '+trace['method']+' '+trace['endpoint'] if trace else '')
            record('stage', label, elapsed, failed)


def timed(name, connection=None):
    def decorate(function):
        @wraps(function)
        def run(*args, **kwargs):
            with span(name, connection):
                return function(*args, **kwargs)
        return run
    return decorate


@safe_call
def queue_span(started, finished, connection):
    trace = _trace.get()
    duration = max(0, (finished-started)*1000)
    connection = profile(connection)
    record('stage', connection+':tws.queue'+(' '+trace['method']+' '+trace['endpoint'] if trace else ''), duration)
    if trace:
        with recorder.lock:
            if len(trace['spans']) < MAX_SPANS:
                trace['spans'].append(dict(id=len(trace['spans'])+1, parent_id=_parent.get(),
                    name='tws.queue', profile=connection, offset_ms=max(0,(started-trace['_start'])*1000),
                    duration_ms=duration, failed=False))
            else: trace['dropped_spans'] += 1


@safe_call
def count(name, value):
    if name not in COUNTERS or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0: return
    trace = _trace.get()
    if trace:
        with recorder.lock:
            trace['counters'][name] = trace['counters'].get(name, 0) + value


@safe_call
def first_quote():
    trace = _trace.get()
    if trace:
        with recorder.lock:
            trace['counters'].setdefault('first_quote_ms', max(0, (time.perf_counter()-trace['_start'])*1000))


@safe_call
def attach_broker(ib, connection):
    """Observe events once per IB object, without issuing any broker request."""
    connection = profile(connection)
    if getattr(ib, '_bakingmoney_telemetry', False): return
    ib._bakingmoney_telemetry = True
    if hasattr(ib, 'errorEvent'):
        ib.errorEvent += lambda req_id, code, message, *args: recorder.broker_event(connection, code)
    if hasattr(ib, 'disconnectedEvent'):
        ib.disconnectedEvent += lambda *args: recorder.connected(connection, False)
    methods = {'connect': 'tws.connect', 'qualifyContracts': 'tws.contracts',
        'reqContractDetails': 'tws.contracts', 'reqMarketRule': 'tws.contracts',
        'reqMktData': 'tws.quotes', 'reqTickers': 'tws.quotes',
        'cancelMktData': 'tws.quotes', 'reqMarketDataType': 'tws.quotes',
        'reqHistoricalData': 'tws.history', 'reqAccountSummary': 'tws.account',
        'reqAccountUpdates': 'tws.account', 'reqPositions': 'tws.account',
        'reqAllOpenOrders': 'tws.account', 'reqOpenOrders': 'tws.account',
        'reqCompletedOrders': 'tws.account', 'reqExecutions': 'tws.account',
        'whatIfOrder': 'tws.order-preview', 'placeOrder': 'tws.submit', 'cancelOrder': 'tws.cancel'}
    for method, stage in methods.items():
        original = getattr(ib, method, None)
        if not callable(original): continue
        def wrap(function, name, stage):
            @wraps(function)
            def observed(*args, **kwargs):
                # Counts API invocations, not the underlying wire-message rate.
                count('outbound_requests', 1)
                recorder.broker_call(connection)
                record('broker', connection+':'+name, 0)
                with span(stage, connection):
                    try:
                        result = function(*args, **kwargs)
                    except BaseException:
                        if name == 'connect': recorder.connected(connection, False)
                        raise
                if name == 'connect': recorder.connected(connection, True)
                return result
            return observed
        setattr(ib, method, wrap(original, method, stage))


def background(function, name, connection=None):
    """Link an async completion to admission; callback remains exactly once."""
    parent_id = current_id()
    queued_at = time.perf_counter()
    @wraps(function)
    def run(*args, **kwargs):
        with request('JOB', '/api/jobs/'+name, parent_id, 'background') as trace:
            count('queue_wait_ms', (time.perf_counter()-queued_at)*1000)
            status = 500
            try:
                with span('paper.command' if connection else 'ai.job', connection):
                    result = function(*args, **kwargs)
                status = result.get('status_code', 200) if isinstance(result, dict) else 200
                return result
            finally:
                recorder.finish(trace, status)
    return run

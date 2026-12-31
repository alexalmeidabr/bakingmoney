"""Durable, fail-closed paper order engine. No broker or web imports here."""
from contextlib import contextmanager, nullcontext
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import system_monitor as sm
from database_monitoring import connect as monitored_connect
import threading
import time
from time import monotonic
import uuid
from zoneinfo import ZoneInfo
from request_concurrency import MaintenanceBusy
from paper_preparation import Preparation, PreparationCancelled
from paper_sessions import broker_trade_date

TERMINAL = {'FILLED', 'CANCELLED', 'REJECTED', 'REVIEWED_NOT_EXECUTED'}
TWS_REJECTION_CODES = {201, 383}
TRACKED_OPERATIONS = {'reconcile','preview','review-order','resolve-order'}
EXECUTING = {'running', 'manual'}
DEFAULTS = dict(schedule_mode='daily', minutes_after_open=30, interval_minutes=30,
                trading_session='auto',
                min_trade_usd=300., max_order_pct=10., max_position_pct=10., daily_turnover_pct=20.,
                initial_deployment_enabled=False, initial_turnover_pct=100., cash_buffer_usd=100.,
                max_spread_pct=.5, regular_max_spread_pct=None, spread_retries=0, spread_retry_minutes=2,
                snapshot_retries=3, snapshot_retry_seconds=2,
                quote_retries=3, quote_retry_seconds=2, quote_timeout_seconds=5,
                max_quote_age_seconds=10., max_price_drift_pct=1.,
                limit_buffer_pct=.1, order_timeout_seconds=120., max_working_orders=5)
BOUNDS = dict(minutes_after_open=(0, 300), interval_minutes=(15, 240), min_trade_usd=(1, 100000),
              max_order_pct=(.1, 10), max_position_pct=(.1, 10), daily_turnover_pct=(.1, 100),
              initial_turnover_pct=(.1, 100), cash_buffer_usd=(100, 1000000), max_spread_pct=(.01, 1),
              regular_max_spread_pct=(.01, 1), spread_retries=(0, 5), spread_retry_minutes=(1, 30),
              snapshot_retries=(0, 3), snapshot_retry_seconds=(1, 10),
              quote_retries=(0, 5), quote_retry_seconds=(1, 10), quote_timeout_seconds=(1, 10),
              max_quote_age_seconds=(1, 10), max_price_drift_pct=(.01, 2),
              limit_buffer_pct=(0, .25), order_timeout_seconds=(30, 600), max_working_orders=(1, 10))


class TradingBlocked(ValueError):
    pass


@dataclass
class SnapshotBudget:
    """Pre-submit retries belong to the original row, including delayed checks."""
    context: str = 'Broker reconciliation'
    attempts: int = 0


@dataclass
class RowPreflight:
    """Keep the last reconciled snapshot even if a later quote blocks this row."""
    snapshot: dict
    budget: SnapshotBudget
    proceeds_checked: bool = False


SPREAD_EXPIRED = 'Spread recheck window expired. Run a new preview.'
QUOTE_EXPIRED = 'Live quote retry window expired. Run a new preview.'
PREVIEW_LIFETIME_SECONDS = 300
PREVIEW_VERSION = 'validated_preview_v1'
FUNDING_WINDOW = timedelta(seconds=30)
FUNDING_INTERVAL = timedelta(seconds=5)
FUNDING_EXPIRED = 'Sale funding window expired. Check settled cash and run a new preview.'


class CashShortfall(TradingBlocked):
    """All non-cash limits permit the minimum, but spendable USD does not."""
    def __init__(self, quote, balances, reserve, buffer, fee, budget, quantity, limit, minimum):
        self.quote = quote
        self.diagnostics = dict(funding=dict(**balances, reserve_and_commitments=reserve,
            buffer=buffer, fee=fee, budget=budget, affordable_shares=quantity,
            limit_price=limit, minimum=minimum))
        super().__init__(
            f"Only ${budget:,.2f} usable for {quantity} whole {'share' if quantity == 1 else 'shares'} at ${limit:,.2f}, "
            f"below the ${minimum:,.2f} minimum. Cash ${balances['cash']:,.2f}, "
            f"settled ${balances['settled_cash']:,.2f}, available funds ${balances['available_funds']:,.2f}. "
            f"Verified sale proceeds ${balances['verified_proceeds']:,.2f} included in cash. "
            f"Reserve and open buys ${reserve:,.2f}, additional buffer needed ${buffer:,.2f}, fee allowance ${fee:,.2f}.")


def portfolio_binding(snapshot):
    """Allocation inputs whose change needs a new preview, excluding mark-to-market NAV."""
    return dict(account=snapshot['account'],
                cash=number(snapshot.get('cash')),
                positions={str(k):{field:p.get(field) for field in ('conid', 'symbol', 'quantity', 'currency', 'sec_type')}
                           for k,p in snapshot['positions'].items() if number(p.get('quantity')) != 0})


def preview_payload(plan):
    # Checks keep their own append-only history as execution progresses. They
    # cannot change the approved allocation, its inputs or preview results.
    return {k:v for k,v in plan.items() if k not in {'checks', 'preparation_metrics', 'validation'}}


def validate_preview(cycle, control, identity, now):
    if not identity or not cycle or cycle['id'] != identity or control.get('last_cycle_id') != identity:
        raise TradingBlocked('The confirmed preview is no longer current. Run a new preview.')
    plan = cycle['plan']; validation = plan.get('validation') or {}
    if (cycle['state'] != 'preview' or plan.get('preview_status') != 'complete'
            or validation.get('version') != PREVIEW_VERSION
            or validation.get('digest') != digest(preview_payload(plan))):
        raise TradingBlocked('A complete, unused validated preview is required. Run a new preview.')
    if cycle['revision'] != control['revision'] or plan['settings'] != control['settings']:
        raise TradingBlocked('Preview controls changed. Run a new preview.')
    if (not date(validation.get('validated_at')) <= now < date(validation.get('expires_at'))
            or validation.get('trade_date') != broker_trade_date(now)):
        raise TradingBlocked('Preview expired. Run a new preview (valid for at most five minutes).')
    return plan


def retry_deadline(cycle, retry):
    if retry.get('kind') == 'funding':
        return date(retry['funding_expires_at'])
    if retry.get('kind') == 'quote':
        return date(retry['quote_expires_at'])
    interval = timedelta(minutes=cycle['plan']['settings']['spread_retry_minutes'])
    return min(date(retry['session_end']), date(retry['retry_at']) + interval)


def expiry_reason(retry):
    if retry.get('kind') == 'funding':
        return FUNDING_EXPIRED + ' ' + retry['reason']
    return QUOTE_EXPIRED if retry.get('kind') == 'quote' else SPREAD_EXPIRED


def quote_binding(quote):
    return {key:quote.get(key) for key in ('conid', 'trading_session', 'session_start', 'session_end')}


class MissingQuote(TradingBlocked):
    """Only raised for missing sides on a live-data request before submission."""
    def __init__(self, message, conid, session, *, failed_at=None):
        super().__init__(message)
        self.binding = quote_binding(dict(session, conid=conid))
        self.failed_at = failed_at


def quote_exhausted(exc, attempts):
    if not attempts: return str(exc)
    unit = 'retry' if attempts == 1 else 'retries'
    return f'{exc} Quote unavailable after {attempts} {unit}.'


class WideSpread(TradingBlocked):
    """A complete quote exceeded the applicable spread limit."""
    def __init__(self, message, quote):
        super().__init__(message)
        self.quote = quote


class PreparationSuperseded(TradingBlocked):
    """Preparation stopped because a newer user control already took effect."""
    pass


class SnapshotPending(TradingBlocked):
    """Position and execution reads need another completed broker snapshot."""


class OrderNotSubmitted(TradingBlocked):
    """The broker adapter proves this intent never entered the socket boundary."""


def is_paper_account_id(value):
    return bool(re.fullmatch(r'DUR?[0-9]+', str(value or '')))


def now_utc(): return datetime.now(timezone.utc)
def stamp(value=None): return (value or now_utc()).isoformat()
def encode(value): return json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':'))


def diagnostic_value(value):
    # Keep unavailable SDK values inspectable without emitting invalid JSON.
    if value is None or isinstance(value, (bool, int)): return value
    if isinstance(value, float) and math.isfinite(value): return value
    return str(value)[:2000]
def digest(value): return hashlib.sha256(encode(value).encode()).hexdigest()


def number(value):
    if isinstance(value, bool): raise TradingBlocked('Boolean is not a numeric trading input.')
    try: result = float(value)
    except (TypeError, ValueError, OverflowError): raise TradingBlocked('Missing numeric trading input.') from None
    if not math.isfinite(result): raise TradingBlocked('Non-finite trading input.')
    return result


def date(value):
    try:
        result = datetime.fromisoformat(value)
        if result.tzinfo is None: raise ValueError()
        return result
    except (TypeError, ValueError): raise TradingBlocked('Missing timezone-aware broker timestamp.') from None


def settings_patch(current, patch):
    if not isinstance(patch, dict) or set(patch) - set(DEFAULTS): raise TradingBlocked('Unknown execution settings.')
    result = {**DEFAULTS, **current, **patch}
    if result['schedule_mode'] not in {'manual', 'daily', 'interval'}: raise TradingBlocked('Choose manual, daily or interval evaluation.')
    if result['trading_session'] not in {'auto', 'regular', 'extended'}: raise TradingBlocked('Unknown paper trading hours policy.')
    if result['trading_session'] == 'extended' and result['schedule_mode'] != 'manual':
        raise TradingBlocked('Extended-hours paper trading requires manual mode.')
    if not isinstance(result['initial_deployment_enabled'], bool): raise TradingBlocked('Initial deployment must be a boolean.')
    for key, (low, high) in BOUNDS.items():
        if key == 'regular_max_spread_pct' and result[key] is None: continue
        value = number(result[key])
        if not low <= value <= high: raise TradingBlocked(f'{key} must be between {low} and {high}.')
        if key in {'minutes_after_open', 'interval_minutes', 'spread_retry_minutes'} and int(value) != value:
            raise TradingBlocked(f'{key} must be whole minutes.')
        if key in {'max_working_orders', 'spread_retries', 'snapshot_retries', 'snapshot_retry_seconds',
                   'quote_retries', 'quote_retry_seconds', 'quote_timeout_seconds'} and int(value) != value:
            raise TradingBlocked(f'{key} must be a whole number.')
        result[key] = value
    return result


def schedule_slot(now, settings):
    if settings['schedule_mode'] == 'manual': return None
    local = now.astimezone(ZoneInfo('America/New_York'))
    minute = local.hour * 60 + local.minute
    start = 570 + int(settings['minutes_after_open'])
    if local.weekday() > 4 or minute < start or minute >= 960: return None
    if settings['schedule_mode'] == 'daily':
        if minute >= min(start + 30, 960): return None
        return f'{local.date()}:daily'
    return f"{local.date()}:interval:{(minute - start) // int(settings['interval_minutes'])}"


def quote_session(settings):
    policy = settings.get('trading_session', 'auto')
    # Automatic scheduling keeps its existing regular-hours-only scope.
    return 'regular' if policy == 'auto' and settings['schedule_mode'] != 'manual' else policy


def spread_limit(settings, mode):
    if mode == 'regular' and settings.get('regular_max_spread_pct') is not None:
        return settings['regular_max_spread_pct']
    return settings['max_spread_pct']


def evaluate_order(row, quote, snapshot, settings, *, reserve, daily_used, fee, now, turnover_pct=None,
                   cash_equivalent_symbols=(), commitments=0, cash_policy=None, allow_proceeds=True):
    if not is_paper_account_id(snapshot.get('account')):
        raise TradingBlocked('Execution is restricted to the verified DU paper account.')
    action = row.get('action')
    if action not in {'Add', 'Strong Add', 'Starter Buy', 'Trim', 'Strong Trim', 'Sell', 'Strong Sell'}:
        raise TradingBlocked('The action plan does not recommend an executable trade.')
    if row.get('allocation_execution_blocked') or row.get('allocation_status', 'ready') != 'ready':
        raise TradingBlocked('The allocation model blocks this instrument.')
    if any(row.get(k) for k in ('rating_guardrail_applied', 'extension_guardrail_applied', 'minimum_trade_size_blocked')):
        raise TradingBlocked('An action-plan execution guardrail is active.')
    if quote.get('currency') != 'USD' or quote.get('sec_type') != 'STK':
        raise TradingBlocked('Only USD stocks and stock-type ETFs are supported.')
    policy = settings.get('trading_session', 'auto')
    mode = quote.get('trading_session') if policy == 'auto' else policy
    if mode not in {'regular', 'extended'}: raise TradingBlocked('Unknown paper trading session.')
    if not quote.get('live') or quote.get('halted'):
        raise TradingBlocked('A live, unhalted quote is required.')
    if mode == 'extended':
        if settings['schedule_mode'] != 'manual': raise TradingBlocked('Extended-hours paper trading requires manual mode.')
        if (quote.get('trading_session') != mode or not quote.get('session_allowed')
                or not date(quote.get('session_start')) <= now < date(quote.get('session_end'))):
            raise TradingBlocked('Broker-reported extended trading session is closed or unavailable.')
    elif quote.get('trading_session', 'regular') != mode or not quote.get('regular_hours'):
        raise TradingBlocked('A live, unhalted quote during regular hours is required.')
    if policy == 'auto' and (not quote.get('session_allowed')
            or not date(quote.get('session_start')) <= now < date(quote.get('session_end'))):
        raise TradingBlocked('Broker-reported trading session is closed or unavailable.')
    age = (now - date(quote.get('observed_at'))).total_seconds()
    if not 0 <= age <= settings['max_quote_age_seconds']: raise TradingBlocked('Execution quote is stale or future-dated.')
    bid, ask = number(quote.get('bid')), number(quote.get('ask'))
    if bid <= 0 or ask < bid: raise TradingBlocked('Invalid bid/ask spread.')
    spread = (ask - bid) / ((ask + bid) / 2) * 100
    maximum = spread_limit(settings, mode)
    if spread > maximum:
        raise WideSpread(f"Bid/ask spread {spread:.8g}% exceeds configured limit {maximum:.8g}% "
                         f"(bid USD {bid:g}; ask USD {ask:g}).", quote)
    basis = number(row.get('current_price'))
    if basis <= 0 or abs((ask + bid) / 2 / basis - 1) * 100 > settings['max_price_drift_pct']:
        raise TradingBlocked('Price changed materially; rebuild the action plan.')
    conid = int(number(quote.get('conid')))
    if conid <= 0 or quote.get('symbol') != row.get('symbol'): raise TradingBlocked('Contract identity mismatch.')
    nav = number(snapshot.get('nav'))
    if nav <= 0: raise TradingBlocked('Positive fresh net liquidation is required.')
    positions = snapshot.get('positions', {})
    if any(number(p.get('quantity')) < 0 for p in positions.values()): raise TradingBlocked('Short positions require manual review.')
    owned = number(positions.get(str(conid), {}).get('quantity', 0))
    if any(p.get('symbol') == row.get('symbol') and str(p.get('conid')) != str(conid) and number(p.get('quantity')) != 0
           for p in positions.values()): raise TradingBlocked('Owned contract differs from the selected contract.')
    buy = action in {'Add', 'Strong Add', 'Starter Buy'}
    tick = Decimal(str(number(quote.get('min_tick'))))
    if tick <= 0: raise TradingBlocked('A verified market-rule tick is required.')
    raw = Decimal(str(ask if buy else bid)) * (Decimal(1) + Decimal(str(settings['limit_buffer_pct'])) / 100 * (1 if buy else -1))
    limit = float((raw / tick).to_integral_value(rounding=ROUND_CEILING if buy else ROUND_FLOOR) * tick)
    if limit <= 0: raise TradingBlocked('Invalid limit price.')
    target = number(row.get('target_weight_mid'))
    if not 0 <= target <= 100: raise TradingBlocked('Invalid target weight.')
    cap = min(settings['max_position_pct'], number(row.get('linear_effective_cap', settings['max_position_pct'])))
    cash_management = row.get('row_kind') == 'cash_management'
    if cash_management:
        if (row.get('symbol') not in cash_equivalent_symbols
                or row.get('cash_management_version') != 'cash_management_v1'
                or row.get('cash_management_action') not in {'park', 'release'}
                or buy != (row.get('cash_management_action') == 'park')):
            raise TradingBlocked('Cash-management instrument or action is not configured.')
        # Configured cash equivalents represent the reserve, not an equity bet.
        # Per-order, daily, cash, fee, quote and settlement limits still apply.
        cap = 100
    if buy: target = min(target, cap)
    if action in {'Sell', 'Strong Sell'}: target = 0
    quantity = math.floor(max(0, nav * target / 100 / limit - owned) if buy else max(0, owned - nav * target / 100 / limit))
    if cash_management:
        quantity = (math.floor(max(0, number(row.get('cash_management_max_buy_amount'))) / limit) if buy else
                    min(math.floor(owned), int(number(row.get('cash_management_max_sell_shares')))))
    elif buy and row.get('suggested_share_count') is not None:
        # A target can be much larger than the allocation funded for this row.
        # Newly verified cash must not absorb another row's share of the plan.
        planned = number(row['suggested_share_count'])
        if planned < 0 or not planned.is_integer():
            raise TradingBlocked('Invalid Action Plan share count.')
        quantity = min(quantity, int(planned))
    remaining = max(0, nav * (turnover_pct or settings['daily_turnover_pct']) / 100 - daily_used)
    quantity = min(quantity, math.floor(nav * settings['max_order_pct'] / 100 / limit), math.floor(remaining / limit))
    fee = number(fee)
    if fee < 0: raise TradingBlocked('Invalid commission estimate.')
    minimum = max(settings['min_trade_usd'], number(row.get('minimum_execution_amount', 0)))
    if buy:
        balances = {k:number(snapshot.get(k)) for k in ('cash', 'settled_cash', 'available_funds')}
        # A raw cash floor inside the reserve. Open orders and costs never
        # count as reserve coverage. The broker's buying power cannot add cash.
        protected = max(reserve, settings['cash_buffer_usd'])
        proceeds = number(snapshot.get('verified_proceeds', 0))
        if snapshot.get('proceeds_date') != broker_trade_date(now):
            proceeds = 0
        eligible = Decimal(str(balances['settled_cash']))
        if allow_proceeds:
            eligible += Decimal(str(proceeds))
        ceiling = min(balances['cash'], balances['available_funds'], number(snapshot.get('ledger_cap', balances['cash'])),
                      float(eligible))
        # Decimal arithmetic keeps an exact whole-share boundary affordable
        # without granting a tolerance that could spend part of the reserve.
        costs = Decimal(str(protected)) + Decimal(str(commitments)) + Decimal(str(fee))
        spendable = max(Decimal(0), Decimal(str(ceiling)) - costs)
        budget = float(spendable)
        settled = max(Decimal(0), Decimal(str(balances['settled_cash'])) - costs)
        if cash_policy is not None:
            cash_policy.update(verified_proceeds=proceeds, cash_ceiling=ceiling, protected_cash=protected,
                               commitments=commitments, fee=fee, budget=budget,
                               settled_budget=float(settled))
        affordable = int(spendable // Decimal(str(limit)))
        if affordable * limit < minimum <= quantity * limit:
            raise CashShortfall(quote, dict(balances, verified_proceeds=proceeds, cash_ceiling=ceiling),
                                reserve + commitments, protected-reserve, fee,
                                budget, affordable, limit, minimum)
        quantity = min(quantity, affordable)
        if cash_policy is not None:
            cash_policy['uses_proceeds'] = quantity * Decimal(str(limit)) > settled
    else: quantity = min(quantity, math.floor(owned))
    if quantity <= 0 or quantity * limit < minimum:
        raise TradingBlocked(f'Trade below ${minimum:,.2f} minimum after target, share, order or turnover limits '
                             f'({quantity} × ${limit:,.2f}).')
    return dict(account=snapshot['account'], conid=conid, symbol=row['symbol'], side='BUY' if buy else 'SELL',
                quantity=quantity, limit_price=limit, estimated_fee=fee,
                trading_session=mode, trade_date=broker_trade_date(now))


class ExecutionLock:
    def __init__(self, path): self.path, self.file = Path(path), None
    def acquire(self):
        if self.file: return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = self.path.open('a+b')
        if f.tell() == 0: f.write(b'0'); f.flush()
        f.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError: f.close(); return False
        self.file = f
        return True
    def close(self):
        if self.file:
            self.file.close(); self.file = None


class PaperStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS paper_control (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS paper_cycles (id TEXT PRIMARY KEY,slot TEXT UNIQUE,state TEXT,created_at TEXT,plan TEXT,next_index INTEGER DEFAULT 0,blocked TEXT DEFAULT '[]',revision INTEGER,bootstrap INTEGER);
                CREATE TABLE IF NOT EXISTS paper_orders (id TEXT PRIMARY KEY,cycle_id TEXT,row_index INTEGER,ref TEXT UNIQUE,account TEXT,client_id INTEGER,conid INTEGER,symbol TEXT,side TEXT,quantity REAL,limit_price REAL,estimated_fee REAL,state TEXT,filled REAL DEFAULT 0,perm_id INTEGER,order_id INTEGER,created_at TEXT,updated_at TEXT,reason TEXT,UNIQUE(cycle_id,row_index));
                CREATE UNIQUE INDEX IF NOT EXISTS paper_one_active_contract ON paper_orders(account,conid) WHERE state NOT IN ('FILLED','CANCELLED','REJECTED','REVIEWED_NOT_EXECUTED');
                CREATE TABLE IF NOT EXISTS paper_fills (exec_id TEXT PRIMARY KEY,ref TEXT,account TEXT,client_id INTEGER,conid INTEGER,quantity REAL,cum_qty REAL,price REAL,commission REAL,time TEXT);
                CREATE TABLE IF NOT EXISTS paper_events (id INTEGER PRIMARY KEY,time TEXT,kind TEXT,message TEXT);
                CREATE TABLE IF NOT EXISTS paper_order_evidence (id INTEGER PRIMARY KEY,ref TEXT NOT NULL,time TEXT NOT NULL,kind TEXT NOT NULL,data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS paper_evidence_ref ON paper_order_evidence(ref,id);
            ''')
            c.execute('BEGIN IMMEDIATE')
            columns = {r['name'] for r in c.execute('PRAGMA table_info(paper_orders)')}
            from paper_order_recovery import install
            install(c)
            if 'trading_session' not in columns:
                c.execute("ALTER TABLE paper_orders ADD COLUMN trading_session TEXT NOT NULL DEFAULT 'regular'")
            if 'trade_date' not in columns:
                c.execute('ALTER TABLE paper_orders ADD COLUMN trade_date TEXT')
            if 'time_evidence' not in {r['name'] for r in c.execute('PRAGMA table_info(paper_fills)')}:
                c.execute('ALTER TABLE paper_fills ADD COLUMN time_evidence TEXT')
            c.execute('INSERT OR IGNORE INTO paper_control VALUES (1,?)', (encode(dict(state='paused', reason='Not enabled', settings=DEFAULTS, revision=0,
                       account=None, last_snapshot=None, last_cycle_id=None, command=None, busy=False, cancel_requested=False)),))
    @contextmanager
    def db(self):
        c = monitored_connect(self.path, timeout=5)
        c.row_factory = sqlite3.Row
        try:
            with c: yield c
        finally: c.close()
    def control(self):
        with self.db() as c: value = json.loads(c.execute('SELECT data FROM paper_control WHERE id=1').fetchone()[0])
        value['settings'] = {**DEFAULTS, **value['settings']}
        value.setdefault('operation_receipts', {})
        return value
    def change(self, function, bump=False):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            value = json.loads(c.execute('SELECT data FROM paper_control WHERE id=1').fetchone()[0])
            value['settings'] = {**DEFAULTS, **value['settings']}
            value.setdefault('operation_receipts', {})
            function(value)
            if bump:
                value['revision'] += 1
                value.pop('snapshot_retry', None)
            c.execute('UPDATE paper_control SET data=? WHERE id=1', (encode(value),))
            return value
    def event(self, kind, message):
        with self.db() as c: c.execute('INSERT INTO paper_events(time,kind,message) VALUES (?,?,?)', (stamp(), kind, str(message)[:2000]))
    @staticmethod
    def _record_operation(value, command, status, message=None, cycle_id=None):
        name = command.get('name')
        if name not in TRACKED_OPERATIONS: return
        receipts = value.setdefault('operation_receipts', {})
        if status == 'queued':
            receipts[name] = dict(id=command['request_id'], status=status, requested_at=stamp(),
                                  started_at=None, finished_at=None, message=None, cycle_id=None,
                                  account=command.get('account'),order_ref=command.get('order_ref'),revision=command['revision'],
                                  review_id=(command.get('confirmation') or {}).get('review_id'))
            return
        receipt = receipts.get(name)
        if not receipt or receipt['id'] != command['request_id'] or receipt['status'] not in {'queued', 'running'}: return
        resolution=value.get('last_order_resolution') or {}
        committed=(name=='resolve-order' and bool(resolution.get('review_id'))
            and resolution.get('review_id')==(command.get('confirmation') or {}).get('review_id')
            and resolution.get('ref')==command.get('order_ref') and command.get('account')==value.get('account'))
        if status == 'completed' and command['revision'] != value['revision'] and not committed:
            status, message = 'interrupted', value.get('reason')
        receipt.update(status=status, message=message)
        if status == 'running': receipt['started_at'] = stamp()
        else: receipt.update(finished_at=stamp(), cycle_id=cycle_id)

    def record_operation(self, command, status, message=None, cycle_id=None):
        if command.get('name') not in TRACKED_OPERATIONS: return
        return self.change(lambda v:self._record_operation(v, command, status, message, cycle_id))

    def pause(self, reason, force=False, failure=False):
        current = self.control()
        inflight = any(r['status'] in {'queued', 'running'} for r in current.get('operation_receipts', {}).values())
        if not force and not inflight and current['state'] == 'paused' and current['reason'] == reason and current.get('command') is None: return
        def revoke(v):
            v.update(state='paused', reason=reason, command=None, baseline_recovery=None, order_recovery=None)
            for receipt in v.setdefault('operation_receipts', {}).values():
                if receipt['status'] in {'queued', 'running'}:
                    receipt.update(status='failed' if failure else 'interrupted', message=str(reason), finished_at=stamp())
            if (v.get('preparation') or {}).get('status') == 'running':
                v['preparation'] = {**v['preparation'], 'status':'cancelled'}
        self.change(revoke, bump=True)
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            for row in c.execute("SELECT id,plan FROM paper_cycles WHERE state='active'").fetchall():
                plan = json.loads(row['plan'])
                plan.setdefault('interruption_reason', str(reason))
                c.execute("UPDATE paper_cycles SET state='abandoned',plan=? WHERE id=? AND state='active'",
                          (encode(plan), row['id']))
        self.event('pause', reason)
    def configure(self, patch):
        values = settings_patch(self.control()['settings'], patch)
        self.pause('Execution settings changed; preview and rearm required.')
        return self.change(lambda v: v.update(settings=values), bump=True)
    def use_automatic_hours(self):
        # Startup already revoked execution. Migrate new-plan policy only; never
        # change frozen plans or the native flags of owned pending orders.
        if self.control()['settings'].get('trading_session') != 'auto':
            self.change(lambda v:v['settings'].update(trading_session='auto'), bump=True)
    def orders(self, active=False):
        with self.db() as c:
            return self._order_rows(c, c.execute("SELECT * FROM paper_orders" + (" WHERE state NOT IN ('FILLED','CANCELLED','REJECTED','REVIEWED_NOT_EXECUTED')" if active else '') + ' ORDER BY created_at,id'))

    @staticmethod
    def _order_rows(c, rows):
        rows = [dict(r) for r in rows]
        if not rows: return rows
        by_ref = {r['ref']: r for r in rows}
        marks = ','.join('?' for _ in by_ref)
        # Bound each response; retain the latest rejection and other error even
        # after repeated status callbacks, plus the original dispatch.
        evidence = c.execute(f'''SELECT * FROM (SELECT *,ROW_NUMBER() OVER
            (PARTITION BY ref ORDER BY id DESC) AS rank,
            ROW_NUMBER() OVER (PARTITION BY ref,kind,
                CASE WHEN json_extract(data,'$.code') IN (201,383) THEN 1 ELSE 0 END
                ORDER BY id DESC) AS message_rank FROM paper_order_evidence
            WHERE ref IN ({marks})) WHERE rank<=50 OR kind='dispatch'
                OR (kind='error' AND message_rank=1) ORDER BY id''', tuple(by_ref))
        for item in evidence:
            by_ref[item['ref']].setdefault('submission', []).append(dict(
                id=item['id'], time=item['time'], kind=item['kind'], data=json.loads(item['data'])))
        for item in c.execute(f'SELECT ref,receipt FROM paper_order_resolutions WHERE ref IN ({marks})', tuple(by_ref)):
            by_ref[item['ref']]['resolution'] = json.loads(item['receipt'])
        for row in rows:
            issue = submission_issue(row.get('submission', []))
            if issue:
                if row['state'] in TERMINAL:
                    issue.pop('guidance', None)
                elif row['filled'] > 0 and issue['code'] == 383:
                    issue['guidance'] = ('This order has reported fills. Use Sync broker to reconcile the fills and '
                        'remaining order in TWS. Manual absence review is unavailable for orders with fill evidence. '
                        'It will not be resent.')
                row['broker_issue'] = issue
        return rows

    def order_evidence(self, ref, kind, data):
        if kind not in {'dispatch', 'return', 'error', 'status', 'open_order', 'warning', 'exception'}:
            raise ValueError('Unknown submission evidence kind')
        payload = encode(data)
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            owned = c.execute('SELECT * FROM paper_orders WHERE ref=?', (ref,)).fetchone()
            if not owned:
                raise TradingBlocked('Submission evidence requires an existing durable order intent.')
            if kind == 'dispatch':
                if (any(data.get(k) != owned[k] for k in ('ref', 'account', 'client_id', 'conid', 'symbol', 'side', 'quantity', 'limit_price'))
                        or not isinstance(data.get('order_id'), int) or isinstance(data['order_id'], bool) or data['order_id'] <= 0
                        or owned['order_id'] is not None and owned['order_id'] != data['order_id']):
                    raise TradingBlocked('Dispatch evidence differs from its durable intent.')
                # Persist the API identity with the original dispatch even when
                # the socket call never returns. Restart can correlate callbacks.
                c.execute('UPDATE paper_orders SET order_id=? WHERE ref=?', (data['order_id'], ref))
            last = c.execute('SELECT data FROM paper_order_evidence WHERE ref=? AND kind=? ORDER BY id DESC LIMIT 1', (ref, kind)).fetchone()
            if not last or last['data'] != payload:
                c.execute('INSERT INTO paper_order_evidence(ref,time,kind,data) VALUES (?,?,?,?)',
                          (ref, stamp(), kind, payload))
    def status(self, offset=0, limit=50):
        with self.db() as c:
            control = self.control()
            pending = c.execute("SELECT count(*) FROM paper_orders WHERE state NOT IN ('FILLED','CANCELLED','REJECTED','REVIEWED_NOT_EXECUTED')").fetchone()[0]
            active_cycles = c.execute("SELECT count(*) FROM paper_cycles WHERE state='active'").fetchone()[0]
            cycles = []
            for r in c.execute('SELECT * FROM paper_cycles ORDER BY created_at DESC,rowid DESC LIMIT ? OFFSET ?', (limit, offset)):
                cycles.append(self._public_cycle(r))
            latest = c.execute('SELECT * FROM paper_cycles WHERE id=?', (control.get('last_cycle_id'),)).fetchone()
            current = self._public_cycle(latest) if latest else None
            if current:
                current['stale'] = current['state'] == 'preview' and current['revision'] != control['revision']
                if current['state'] == 'preview':
                    try: validate_preview(self.cycle(current['id']), control, current['id'], now_utc())
                    except (TradingBlocked, KeyError) as exc:
                        current.update(stale=True, stale_reason=str(exc))
                current['orders'] = self._order_rows(c, c.execute('SELECT * FROM paper_orders WHERE cycle_id=? ORDER BY row_index', (current['id'],)))
            return dict(control=control, cycles=cycles, current_plan=current,
                        open_orders=self._order_rows(c, c.execute("SELECT * FROM paper_orders WHERE state NOT IN ('FILLED','CANCELLED','REJECTED','REVIEWED_NOT_EXECUTED') ORDER BY created_at,id")),
                        activity=dict(pending_orders=pending, active_cycles=active_cycles,
                                      working=bool(pending or active_cycles or control.get('snapshot_retry') or control.get('busy') or control.get('command') or
                                                   (control.get('preparation') or {}).get('status') == 'running')),
                        orders=self._order_rows(c, c.execute('SELECT * FROM paper_orders ORDER BY created_at DESC,rowid DESC LIMIT ? OFFSET ?', (limit, offset))),
                        fills=[dict(r) for r in c.execute('SELECT * FROM paper_fills ORDER BY time DESC,exec_id DESC LIMIT ? OFFSET ?', (limit, offset))],
                        events=[dict(r) for r in c.execute('SELECT * FROM paper_events ORDER BY id DESC LIMIT ? OFFSET ?', (limit, offset))],
                        **{'total_'+key: c.execute('SELECT count(*) FROM paper_'+key).fetchone()[0] for key in ('orders', 'fills', 'events', 'cycles')},
                        offset=offset, limit=limit, server_time=stamp())
    @staticmethod
    def _public_cycle(row):
        result = dict(row); plan = json.loads(result['plan']); result['blocked'] = json.loads(result['blocked'])
        result['spread_retries'] = []
        result['quote_retries'] = []
        result['funding_waits'] = []
        if result['state'] == 'active':
            for block in result['blocked']:
                if block.get('retry_at'):
                    key = {'quote':'quote_retries', 'funding':'funding_waits'}.get(block.get('kind'), 'spread_retries')
                    result[key].append(block)
            result['blocked'] = [b for b in result['blocked'] if not b.get('retry_at')]
        result['preview_status'] = plan.get('preview_status')
        result['preview_results'] = plan.get('preview_results', [])
        result['preparation_metrics'] = plan.get('preparation_metrics')
        result['interruption_reason'] = plan.get('interruption_reason')
        result['checks'] = plan.get('checks', {})
        result['validation'] = plan.get('validation')
        result['plan'] = {k: plan.get(k) for k in ('account', 'fingerprint', 'observed_at', 'settings')}
        result['plan']['rows'] = [{k: item.get(k) for k in ('symbol', 'action', 'current_price', 'target_weight_mid',
                                'suggested_share_count', 'executable_action_amount',
                                'analysis_version_id', 'execution_blocked_reason', 'execution_contract')} for item in plan.get('rows', [])]
        return result
    def record_check(self, cycle_id, row_index, check):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            row = c.execute('SELECT plan FROM paper_cycles WHERE id=?', (cycle_id,)).fetchone()
            plan = json.loads(row['plan'])
            checks = plan.setdefault('checks', {})
            prior = checks.get(str(row_index))
            if prior and prior.get('wide_spread'):
                check['previous_spreads'] = prior.pop('previous_spreads', []) + [prior]
            elif prior:
                # A preflight repeated after a snapshot timeout supersedes its
                # inputs for trading, but retains the original fee/quote evidence.
                check['previous_spreads'] = prior.pop('previous_spreads', [])
                check['previous_preflights'] = prior.pop('previous_preflights', []) + [prior]
            checks[str(row_index)] = check
            c.execute('UPDATE paper_cycles SET plan=? WHERE id=?', (encode(plan), cycle_id))
    def record_preview(self, cycle_id, result=None, status=None, metrics=None, quote_attempts=None):
        # Estimates belong to the cycle, never to the broker order journal.
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            row = c.execute('SELECT plan,blocked FROM paper_cycles WHERE id=?', (cycle_id,)).fetchone()
            plan, blocked = json.loads(row['plan']), json.loads(row['blocked'])
            if result is not None:
                if quote_attempts is not None:
                    plan['rows'][result['row_index']]['quote_attempts'] = quote_attempts
                plan.setdefault('preview_results', []).append(result)
                plan['preview_results'].sort(key=lambda row:row['row_index'])
                if result['state'] == 'blocked':
                    blocked.append(dict(row_index=result['row_index'], symbol=plan['rows'][result['row_index']]['symbol'], reason=result['reason']))
            if status is not None: plan['preview_status'] = status
            if metrics is not None: plan['preparation_metrics'] = metrics
            c.execute('UPDATE paper_cycles SET plan=?,blocked=? WHERE id=?', (encode(plan), encode(blocked), cycle_id))
    def cycle(self, cycle_id):
        with self.db() as c: row = c.execute('SELECT * FROM paper_cycles WHERE id=?', (cycle_id,)).fetchone()
        if not row: return None
        row = dict(row); row['plan'] = json.loads(row['plan']); row['blocked'] = json.loads(row['blocked']); return row
    def has_slot(self, slot):
        with self.db() as c:
            return c.execute('SELECT 1 FROM paper_cycles WHERE slot=?', (slot,)).fetchone() is not None
    def new_cycle(self, plan, slot, preview, bootstrap=False):
        control = self.control(); identity = uuid.uuid4().hex
        # Preserve the frozen plan exactly; ordering is an explicit execution step.
        with self.db() as c:
            try: c.execute('INSERT INTO paper_cycles(id,slot,state,created_at,plan,revision,bootstrap) VALUES (?,?,?,?,?,?,?)',
                           (identity, slot, 'preview' if preview else 'active', stamp(), encode(plan), control['revision'], int(bootstrap)))
            except sqlite3.IntegrityError: return None
        self.change(lambda v: v.update(last_cycle_id=identity))
        return identity

    def seal_preview(self, identity, now):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            row = c.execute('SELECT plan,blocked FROM paper_cycles WHERE id=?', (identity,)).fetchone()
            plan = json.loads(row['plan'])
            plan['preview_blocked'] = json.loads(row['blocked'])
            if len(plan.get('preview_results', [])) != len(plan['rows']):
                raise TradingBlocked('Preview checks are incomplete.')
            sessions = {str(check['quote']['conid']):quote_binding(check['quote'])
                        for check in plan.get('checks', {}).values() if check.get('quote', {}).get('session_end')}
            expires = min([now + timedelta(seconds=PREVIEW_LIFETIME_SECONDS),
                           date(plan['observed_at']) + timedelta(seconds=PREVIEW_LIFETIME_SECONDS)]
                          + [date(q['session_end']) for q in sessions.values()])
            plan['preview_status'] = 'complete'
            plan['validation'] = dict(version=PREVIEW_VERSION, validated_at=stamp(now), expires_at=stamp(expires),
                trade_date=broker_trade_date(now), sessions=sessions, digest=digest(preview_payload(plan)))
            c.execute('UPDATE paper_cycles SET plan=? WHERE id=?', (encode(plan), identity))

    def activate_preview(self, identity, revision, account, manual, *, clock=now_utc):
        # Claim this exact cycle once, atomically with the manual authorization.
        # A newer preview, Pause, settings update or second Execute wins by
        # making the comparison fail; no replacement plan is built implicitly.
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            control = json.loads(c.execute('SELECT data FROM paper_control WHERE id=1').fetchone()[0])
            control['settings'] = {**DEFAULTS, **control['settings']}
            row = c.execute('SELECT * FROM paper_cycles WHERE id=?', (identity,)).fetchone()
            cycle = dict(row) if row else None
            if cycle: cycle['plan'] = json.loads(cycle['plan'])
            plan = validate_preview(cycle, control, identity, clock())
            if control['revision'] != revision or plan['account'] != account or control['state'] not in {'paused', 'running'}:
                raise PreparationSuperseded('Preview confirmation was superseded by newer controls.')
            if c.execute("SELECT 1 FROM paper_cycles WHERE state='active'").fetchone():
                raise TradingBlocked('A paper cycle is already active.')
            if c.execute("SELECT 1 FROM paper_orders WHERE state NOT IN ('FILLED','CANCELLED','REJECTED','REVIEWED_NOT_EXECUTED')").fetchone():
                raise TradingBlocked('Resolve outstanding orders before executing a preview.')
            if manual:
                control.update(state='manual', account=account, cancel_requested=False,
                    reason='Executing the validated preview once; automatic trading is off.', revision=revision+1)
            c.execute("UPDATE paper_cycles SET state='active',revision=?,blocked='[]' WHERE id=?", (control['revision'], identity))
            c.execute('UPDATE paper_control SET data=? WHERE id=1', (encode(control),))
        return identity
    @staticmethod
    def _advance(c, cycle, retry, block=None):
        # The first pass owns the cursor. Quote and spread retries use the
        # original row and replace only their waiting record, in the same
        # transaction as a claim. Never rewind or append duplicate plan rows.
        blocked = cycle['blocked'].copy()
        if retry: blocked.remove(retry)
        if block: blocked.append(block)
        updated = c.execute("""UPDATE paper_cycles SET next_index=next_index+?,blocked=?
            WHERE id=? AND state='active' AND next_index=? AND blocked=?""",
            (0 if retry else 1, encode(blocked), cycle['id'], cycle['next_index'], encode(cycle['blocked'])))
        if not updated.rowcount:
            raise PreparationSuperseded('Paper cycle changed during order checks.')

    def skip_row(self, cycle, reason, retry=None, pending=None, *, clock=now_utc, funding=None):
        index = retry['row_index'] if retry else cycle['next_index']
        symbol = cycle['plan']['rows'][index].get('symbol')
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            # A wide quote or journal lock can outlast the current window.
            if retry and pending and clock() >= retry_deadline(cycle, retry):
                reason, pending = expiry_reason(retry), None
            block = dict(row_index=index, symbol=symbol, reason=str(reason), **(pending or {}))
            # A final reconciliation can supersede a successful fee check.
            # Keep its evidence on the block without retaining any retry state.
            if not pending:
                if funding is not None:
                    block['funding'] = funding
                elif retry and retry.get('funding') and reason == expiry_reason(retry):
                    block['funding'] = retry['funding']
            self._advance(c, cycle, retry, block)
        if pending and pending.get('awaiting_sale'):
            self.event('sale_wait', f"{symbol} awaiting sale reconciliation. {reason}")
        elif pending and pending.get('kind') == 'funding':
            self.event('funding_wait', f"{symbol} awaiting usable sale proceeds until {pending['funding_expires_at']}. {reason}")
        elif pending and pending.get('kind') == 'quote':
            self.event('quote_wait', f"{symbol}: {reason} Quote retry {pending['quote_attempts']} due {pending['retry_at']}.")
        elif pending:
            self.event('spread_wait', f"{symbol}: {reason} Recheck {pending['attempt']} due {pending['retry_at']}.")
        else:
            self.event('blocked', f"{symbol}: {reason}")

    def claim(self, cycle, intent, now=None, retry=None, *, clock=now_utc, expires=None, final_policy=None):
        identity = uuid.uuid4().hex
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            control = json.loads(c.execute('SELECT data FROM paper_control WHERE id=1').fetchone()[0])
            if control['state'] not in EXECUTING or control['revision'] != cycle['revision']:
                raise TradingBlocked('Execution was paused or settings changed before submission.')
            now = clock() if retry or now is None else now
            if (retry and now >= retry_deadline(cycle, retry)) or (expires and now >= expires):
                return None  # No claim. The caller closes just this waiting row.
            intent = dict(intent, id=identity, cycle_id=cycle['id'],
                          row_index=retry['row_index'] if retry else cycle['next_index'], ref='bm-paper-' + identity,
                          state='SUBMITTING', created_at=stamp(now), updated_at=stamp(now))
            fields = ','.join(intent); marks = ','.join('?' for _ in intent)
            try: c.execute(f'INSERT INTO paper_orders({fields}) VALUES ({marks})', tuple(intent.values()))
            except sqlite3.IntegrityError: raise TradingBlocked('An order already owns this contract or cycle step.') from None
            if final_policy:
                # Persist the funding decision with the claim. A broker refresh
                # can resize a buy after its commission check.
                plan = json.loads(c.execute('SELECT plan FROM paper_cycles WHERE id=?', (cycle['id'],)).fetchone()[0])
                check = plan['checks'][str(intent['row_index'])]
                if check.get('cash_policy') != final_policy:
                    check['preflight_cash_policy'] = check.get('cash_policy')
                    check['cash_policy'] = final_policy
                    c.execute('UPDATE paper_cycles SET plan=? WHERE id=?', (encode(plan), cycle['id']))
            self._advance(c, cycle, retry)
        return intent
    def update_order(self, ref, **changes):
        allowed = {'state', 'filled', 'perm_id', 'order_id', 'reason', 'updated_at'}
        if not changes or set(changes) - allowed: raise ValueError('Invalid order journal update')
        with self.db() as c: c.execute('UPDATE paper_orders SET ' + ','.join(k+'=?' for k in changes) + ' WHERE ref=?', (*changes.values(), ref))
    def fill(self, value):
        fields = ('exec_id', 'ref', 'account', 'client_id', 'conid', 'quantity', 'cum_qty', 'price', 'commission', 'time')
        with self.db() as c:
            old = c.execute('SELECT * FROM paper_fills WHERE exec_id=?', (value.get('exec_id'),)).fetchone()
            if old and any(str(old[k]) != str(value.get(k)) for k in ('ref', 'account', 'client_id', 'conid')):
                raise TradingBlocked('An execution ID was reused with a different order identity.')
            if old and any(number(old[k]) != number(value.get(k)) for k in ('quantity', 'cum_qty', 'price')):
                raise TradingBlocked('An execution correction requires manual reconciliation; original evidence was retained.')
            cursor = c.execute('INSERT OR IGNORE INTO paper_fills (' + ','.join(fields) + ',time_evidence) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                               (*[value.get(k) for k in fields], encode(value['time_evidence']) if value.get('time_evidence') else None))
            # Commission reports can arrive after executions; preserve identity/quantity.
            if value.get('commission') is not None:
                c.execute('UPDATE paper_fills SET commission=? WHERE exec_id=?', (value['commission'], value['exec_id']))
            return cursor.rowcount == 1
    def daily_used(self, now):
        trading_day = broker_trade_date(now)
        shares, total = {}, 0.
        with self.db() as c:
            fills = c.execute('SELECT ref,quantity,price,time FROM paper_fills').fetchall()
        for fill in fills:
            quantity = number(fill['quantity'])
            shares[fill['ref']] = shares.get(fill['ref'], 0) + quantity
            try: same_day = broker_trade_date(date(fill['time'])) == trading_day
            except TradingBlocked: same_day = True  # Unknown timing must not release turnover.
            if same_day: total += quantity * number(fill['price'])
        for order in self.orders():
            # Unwitnessed fills and unresolved commitments remain reserved even
            # if the order was created before midnight or in a previous session.
            total += max(0, order['filled'] - shares.get(order['ref'], 0)) * order['limit_price']
            if order['state'] not in TERMINAL: total += max(0, order['quantity'] - order['filled']) * order['limit_price']
        return total

    def funding_evidence(self, data, now, client_id):
        """Explain the USD cash gap from today's own reconciled trades, across cycles.

        Gross sale amounts can explain the difference between cash and settled
        cash. They are never added to cash. Independently reconstruct net cash
        from the first order's frozen snapshot to catch lagging purchase debits.
        """
        cash = number(data['cash'])
        gap = cash - number(data['settled_cash'])
        fallback = dict(verified_proceeds=0., ledger_cap=cash)
        if not is_paper_account_id(data['account']):
            return fallback
        day = broker_trade_date(now)
        with self.db() as c:
            trades = c.execute("""SELECT f.*, o.side, o.state, o.filled, o.perm_id, o.cycle_id,
                                  o.client_id AS owner, o.conid AS contract, o.limit_price, o.estimated_fee
                FROM paper_orders o JOIN paper_fills f ON f.ref=o.ref
                WHERE o.account=? AND o.trade_date=? ORDER BY o.rowid, f.cum_qty""",
                (data['account'],day)).fetchall()
            if not trades: return fallback
            first = c.execute("""SELECT json_extract(plan,'$.account_snapshot.account') AS account,
                                 json_extract(plan,'$.account_snapshot.observed_at') AS observed_at,
                                 json_extract(plan,'$.account_snapshot.cash') AS cash
                                 FROM paper_cycles WHERE id=?""",(trades[0]['cycle_id'],)).fetchone()
        if not first: return fallback
        opening = dict(first)
        if opening.get('account') != data['account']: return fallback
        # A buy fill releases its working-order reservation. Until the broker
        # balance catches up, even the settled fallback must respect that debit.
        net = Decimal(str(number(opening['cash'])))
        for f in trades:
            amount = Decimal(str(f['quantity'])) * Decimal(str(f['price']))
            net += amount if f['side'] == 'SELL' else -amount
            net -= Decimal(str(number(f['commission'] if f['commission'] is not None else f['estimated_fee'])))
        net_cash = float(net)
        fallback['ledger_cap'] = min(cash, net_cash)
        if gap <= 0 or abs(net_cash - cash) > .01: return fallback
        fresh = {f['exec_id']:f for f in data['fills'] if f.get('confirmed_sale') is True}
        gross = sale_fees = purchases = buy_fees = 0.
        shares = {}
        try:
            cutoff = min(now, date(data.get('read_started_at') or data['observed_at']))
            start = date(opening.get('observed_at'))
            if broker_trade_date(start) != day: return fallback
            for f in trades:
                qty, price, fee = number(f['quantity']), number(f['price']), number(f['commission'])
                when = date(f['time'])
                if (f['account'] != data['account'] or f['client_id'] != f['owner']
                        or f['conid'] != f['contract'] or fee < 0 or price <= 0 or qty <= 0
                        or not start <= when <= cutoff or broker_trade_date(when) != day):
                    return fallback
                shares[f['ref']] = shares.get(f['ref'], 0) + qty
                if shares[f['ref']] != f['cum_qty']: return fallback
                if f['side'] == 'BUY':
                    purchases += qty * price
                    buy_fees += fee
                    continue
                proof = fresh.get(f['exec_id'])
                if (f['side'] != 'SELL' or f['state'] not in {'FILLED','CANCELLED'}
                        or f['owner'] != client_id or not proof or not f['perm_id']
                        or any(f[k] != proof.get(k) for k in ('ref','account','client_id','perm_id','conid',
                                                             'quantity','cum_qty','price'))
                        or price < f['limit_price']
                        or date(proof.get('time')) != when):
                    return fallback
                gross += qty * price
                sale_fees += fee
        except TradingBlocked:
            return fallback
        if any(shares[f['ref']] != f['filled'] for f in trades): return fallback
        # Purchases may debit settled cash or consume the day's sale proceeds.
        # Require a full match, including fees booked against either balance.
        # A smaller unexplained gap never qualifies just because it fits.
        explained = [sale - debit for sale in (gross, gross - sale_fees)
                     for debit in (0., purchases, purchases + buy_fees)
                     if sale > debit]
        matched = min(explained, key=lambda value: abs(value-gap), default=0.)
        if gross <= sale_fees or matched <= 0 or abs(gap-matched) > .01: return fallback
        return dict(verified_proceeds=min(gap, matched), ledger_cap=min(cash, net_cash))

    def sale_fills(self, cycle):
        """Only witnessed executions from this cycle. Gross value is diagnostic only."""
        with self.db() as c:
            rows = c.execute("""SELECT o.symbol, SUM(f.quantity * f.price) AS gross
                FROM paper_orders o JOIN paper_fills f ON f.ref=o.ref AND f.account=o.account
                WHERE o.cycle_id=? AND o.account=? AND o.side='SELL'
                GROUP BY o.symbol ORDER BY o.symbol""", (cycle['id'], cycle['plan']['account']))
            return {r['symbol']:r['gross'] for r in rows if r['gross'] > 0}

    def buy_commitments(self, account):
        """Keep unresolved buy cash reserved until verified fills/cancellation.

        Broker balances may already include some reservations; subtracting ours
        again is conservative. Never count proceeds from pending sells as cash.
        Retain the full fee estimate for partial fills until the order is terminal.
        """
        return sum(max(0, number(o['quantity']) - number(o['filled'])) * number(o['limit_price'])
                   + number(o['estimated_fee']) for o in self.orders(active=True)
                   if o['account'] == account and o['side'] == 'BUY')

    def execution_totals(self):
        """Signed, deduplicated fills included in a verified position snapshot."""
        with self.db() as c:
            fills = c.execute('SELECT f.conid,f.quantity,o.side FROM paper_fills f '
                              'JOIN paper_orders o ON o.ref=f.ref').fetchall()
        totals = {}
        for fill in fills:
            key = str(fill['conid'])
            totals[key] = totals.get(key, 0) + number(fill['quantity']) * (1 if fill['side'] == 'BUY' else -1)
        return totals

    def execution_identity(self):
        with self.db() as c:
            rows = c.execute('SELECT exec_id,ref,account,client_id,conid,quantity,cum_qty,price '
                             'FROM paper_fills ORDER BY exec_id').fetchall()
        return digest([dict(row) for row in rows])


def native_state(status, filled, quantity):
    if filled >= quantity: return 'FILLED'
    return {'Filled': 'UNCERTAIN', 'Cancelled': 'CANCELLED', 'ApiCancelled': 'CANCELLED',
            'Inactive': 'REJECTED', 'Submitted': 'SUBMITTED', 'PreSubmitted': 'SUBMITTED',
            'PendingSubmit': 'SUBMITTING', 'ApiPending': 'SUBMITTING', 'PendingCancel': 'CANCEL_REQUESTED'}.get(status, 'UNCERTAIN')


def submission_issue(events):
    """Diagnostic projection only: a TWS error is never a terminal receipt."""
    latest = None
    # A newly recorded status can replay an older SDK log. Prefer the latest
    # correlated rejection callback; use SDK logs only as a fallback. Event
    # insertion order does not establish a new occurrence of a copied log entry.
    data = [(event.get('kind'), event.get('data') or {}) for event in reversed(events)]
    sources = ([item for kind, item in data if kind == 'error'],
               [entry for _, item in data for entry in reversed(item.get('log') or [])])
    for entries in sources:
        for entry in entries:
            code, message = entry.get('code'), entry.get('message')
            if isinstance(code, bool) or not isinstance(code, int) or code <= 0 or not message:
                continue
            label = 'TWS error' if code in TWS_REJECTION_CODES else 'TWS message'
            issue = dict(code=code, message=str(message)[:2000], summary=f'{label} {code}: {str(message)[:2000]}')
            if code == 383:
                issue['guidance'] = ('Review TWS Global Configuration > Presets > Stocks (and any symbol preset) > '
                    'Precautionary Settings > Size Limit. Changing this limit does not resolve the existing order. '
                    'Check TWS Orders, Trades and Portfolio and remove any remaining untransmitted copy before '
                    'using Sync broker and Review unresolved order. A new preview is required after manual resolution.')
            if code in TWS_REJECTION_CODES:
                return issue
            if latest is None:
                latest = issue
    return latest


def pending_rejection_reason(issue=None, filled=0):
    message = issue['summary'] if issue else 'TWS reported an order rejection.'
    next_step = ('Use Sync broker to reconcile reported fills and the remaining order; manual absence review is unavailable. It will not be resent.'
                 if filled > 0 else 'Use Sync broker and Review unresolved order before a new preview; it will not be resent.')
    return message + ' Broker confirmation is missing; cash and turnover remain reserved. ' + next_step


def submission_state(remote, filled, quantity, *, verified_filled=0, reported_issue=None):
    details = remote.get('broker_details') or {}
    if details.get('what_if') is True:
        return 'UNCERTAIN', 'TWS returned a what-if result, not an execution confirmation. Reconcile before retrying; it will not be resent.'
    # Only independently validated, deduplicated executions may override a
    # cache-only outcome. A status.filled/cumQty claim alone is insufficient.
    if quantity > 0 and verified_filled == quantity and filled == quantity:
        return 'FILLED', None
    state = native_state(remote.get('status'), filled, quantity)
    cached = remote.get('identity_source') == 'local_cache'
    issue = submission_issue([dict(kind='error', data=reported_issue or {}), dict(kind='status', data=details)])
    rejected = remote.get('rejection_reported') or bool(issue and issue['code'] in TWS_REJECTION_CODES)
    if cached and rejected:
        return 'REJECTION_PENDING', pending_rejection_reason(issue, filled)
    if (remote.get('status') not in {'Filled', 'Cancelled', 'ApiCancelled'} and details.get('transmit') is False
            and (not cached or remote.get('callback_observed'))):
        return 'UNTRANSMITTED', 'TWS reports this order as untransmitted. Review its warning in TWS; cash remains reserved and it will not be resent.'
    if cached and remote.get('status') in {'Filled', 'Cancelled', 'ApiCancelled', 'Inactive'}:
        # A local SDK cancellation/rejection is not a completed broker receipt.
        # Never release reservations using cache-only terminal evidence.
        return 'UNCERTAIN', 'Only a local terminal status is available; broker outcome is unconfirmed. Reconcile before retrying; it will not be resent.'
    if state in {'REJECTED', 'CANCELLED'} and issue:
        return state, issue['summary']
    if state == 'REJECTED':
        return state, 'TWS reports this order as rejected/inactive. Review the broker messages before preparing a new plan.'
    return state, None


class PaperEngine:
    def __init__(self, store, broker, clock=now_utc, action_lock=None, stop_event=None, invalidate_connection=None):
        self.stop_event = stop_event or threading.Event()
        self.invalidate_connection = invalidate_connection
        self._reconnected_at = None
        self.next_quote_due = None
        self.store, self.broker, self.clock = store, broker, clock
        self.action_lock = action_lock or threading.RLock()
        if hasattr(broker, 'set_submission_recorder'):
            broker.set_submission_recorder(store.order_evidence, store.orders(active=True))
    def startup(self):
        self.store.pause('App restarted; reconcile and explicitly enable paper execution.', force=True)
        self.store.use_automatic_hours()
        self.store.change(lambda v: v.update(busy=False, command=None))
    def _identity(self, data):
        if (not is_paper_account_id(self.broker.account)
                or data.get('account') != self.broker.account):
            raise TradingBlocked('Broker account is not the configured DU paper account.')
        observed = date(data.get('observed_at'))
        if self._reconnected_at is not None and observed < self._reconnected_at:
            raise TradingBlocked('Broker snapshot predates the new paper connection.')
        if not 0 <= (self.clock() - observed).total_seconds() <= 30:
            raise TradingBlocked('Fresh broker account evidence is required.')
        for key in ('nav', 'cash', 'settled_cash', 'available_funds'): number(data.get(key))
        if not isinstance(data.get('positions'), dict) or not isinstance(data.get('orders'), list) or not isinstance(data.get('fills'), list):
            raise TradingBlocked('Incomplete broker reconciliation snapshot.')
    def _baseline_key(self, data, totals):
        positions = {str(k): {field: p.get(field) for field in ('conid', 'symbol', 'currency', 'sec_type', 'quantity')}
                     for k, p in data['positions'].items()}
        return digest(dict(account=data['account'], positions=positions, execution_totals=totals,
                           executions=self.store.execution_identity()))

    def _check_retry_controls(self, revision):
        if self.store.control()['revision'] != revision:
            raise PreparationSuperseded('Newer paper controls stopped snapshot recovery.')
        if self.stop_event.is_set():
            raise RuntimeError('Paper monitor stopped during snapshot recovery.')

    def _wait_for_snapshot(self, seconds, revision):
        # No action lock during the delay or IB calls. Pause and Stop still
        # revoke the cycle immediately, including while TWS is unavailable.
        deadline = monotonic() + seconds
        while True:
            self._check_retry_controls(revision)
            remaining = deadline - monotonic()
            if remaining <= 0: return
            self.stop_event.wait(min(.25, remaining))

    def _read_snapshot(self, control, budget):
        revision = control['revision']
        settings = control['settings']
        limit = int(settings['snapshot_retries'])
        delay = int(settings['snapshot_retry_seconds'])
        identity = (self.broker.account, self.broker.client_id, self.broker.allowed)
        day = broker_trade_date(self.clock())
        reconnect = False
        while True:
            try:
                if reconnect:
                    self.broker.reconnect_for_snapshot()
                    # Even a recent observation from the old session is unusable.
                    self._reconnected_at = self.clock()
                    self._check_retry_controls(revision)
                    if identity != (self.broker.account, self.broker.client_id, self.broker.allowed):
                        raise RuntimeError('Paper account, client or permission changed during reconnect.')
                data = self.broker.snapshot()
                if reconnect:
                    self._check_retry_controls(revision)
                    if broker_trade_date(self.clock()) != day:
                        raise RuntimeError('Trading date changed during snapshot recovery. Preview again.')
                return data
            except (TimeoutError, ConnectionError) as exc:
                self._check_retry_controls(revision)
                if (not budget or not limit or control.get('cancel_requested')
                        or control.get('order_resolution_conflict') or not hasattr(self.broker, 'reconnect_for_snapshot')):
                    raise
                detail = str(exc).strip() or ('TWS snapshot timed out.' if isinstance(exc, TimeoutError)
                                              else 'TWS connection interrupted.')
                if budget.attempts >= limit:
                    unit = 'retry' if limit == 1 else 'retries'
                    raise TimeoutError(f'{detail} Snapshot recovery exhausted after {limit} {unit}.') from exc
                budget.attempts += 1
                progress = dict(attempt=budget.attempts, limit=limit, context=budget.context,
                                reason=detail, revision=revision, started_at=stamp(self.clock()))
                def publish(v):
                    if v['revision'] != revision:
                        raise PreparationSuperseded('Newer controls stopped snapshot recovery.')
                    v['snapshot_retry'] = progress
                self.store.change(publish)
                self.store.event('snapshot_retry', f'{budget.context}: {detail} Retry {budget.attempts} of {limit}.')
                if self.invalidate_connection: self.invalidate_connection()
                self._wait_for_snapshot(delay, revision)
                self._check_retry_controls(revision)
                reconnect = True

    def reconcile(self, strict=True, recovery_id=None, expected_revision=None, *, budget=None):
        control = self.store.control()
        budget = None if recovery_id is not None else (budget or SnapshotBudget())
        start = budget.attempts if budget else 0
        try:
            data = self._reconcile(control, strict, recovery_id, expected_revision, budget)
            if budget and budget.attempts > start and self.store.control()['revision'] == control['revision']:
                self.store.event('snapshot_recovered', f'{budget.context}: fresh broker snapshot reconciled.')
            return data
        finally:
            if budget and budget.attempts > start:
                self.store.change(lambda v: v.pop('snapshot_retry', None)
                                  if v['revision'] == control['revision'] else None)

    def _reconcile(self, control, strict, recovery_id, expected_revision, budget):
        revision = control['revision']
        allow_settling = strict or control['state'] in EXECUTING
        deadline = monotonic() + 5
        for attempt in range(20):
            if self.store.control()['revision'] != revision:
                raise PreparationSuperseded('A newer control change superseded broker reconciliation.')
            if expected_revision is not None and revision != expected_revision:
                raise PreparationSuperseded('A newer control change superseded broker reconciliation.')
            try: data = self._read_snapshot(control, budget)
            except Exception:
                if self.store.control()['revision'] != revision:
                    raise PreparationSuperseded('A newer control change superseded broker reconciliation.') from None
                raise
            # Three immediate reads handle short snapshot races. An owned fill
            # can take longer to reach positions/executions: pump events for a
            # bounded settling window, without holding the action lock or sending
            # orders. Never infer a fill or advance an inconsistent checkpoint.
            with self.action_lock:
                if self.store.control()['revision'] != revision:
                    raise PreparationSuperseded('A newer control change superseded broker reconciliation.')
                self._identity(data)
                try:
                    return self._reconcile_snapshot(data, strict, recovery_id, expected_revision, revision,
                                                    defer_transient=True)
                except SnapshotPending as exc:
                    issue = exc.diagnostics
                    if attempt >= 2 and (not allow_settling or not issue['owned_activity'] or monotonic() >= deadline or attempt == 19):
                        issue.update(status='blocked', attempts=attempt+1)
                        previous_issue = control.get('last_reconciliation_issue') or {}
                        if (allow_settling or control.get('reason') != str(exc)
                                or previous_issue.get('account') != data['account'] or previous_issue.get('reason') != str(exc)):
                            self.store.change(lambda v:v.update(last_reconciliation_issue=issue))
                        self.store.pause(str(exc), failure=True)
                        if strict: raise TradingBlocked(str(exc)) from None
                        return data
                    sm.count('reconciliation_rechecks', 1)
            if attempt >= 2:
                remaining = max(0, deadline-monotonic())
                if remaining:
                    try: self.broker.pump(min(.25, remaining))
                    except Exception:
                        if self.store.control()['revision'] != revision:
                            raise PreparationSuperseded('A newer control change superseded broker reconciliation.') from None
                        raise

    def _reconcile_snapshot(self, data, strict, recovery_id, expected_revision, revision, defer_transient=False):
        if self.store.control().get('order_resolution_conflict'):
            message = 'Broker evidence appeared for a manually reviewed order; execution is held for investigation.'
            self.store.pause(message, failure=True)
            raise TradingBlocked(message)
        saved = {o['ref']: o for o in self.store.orders()}
        from paper_order_recovery import check_resolved_evidence
        check_resolved_evidence(self,saved.values(),data)
        previous = self.store.control().get('last_snapshot') or {}
        expected = previous.get('positions')
        expected = {str(k): number(v['quantity']) for k, v in expected.items()} if expected is not None else None
        baseline_totals = previous.get('execution_totals')
        legacy = expected is not None and baseline_totals is None
        baseline_totals = baseline_totals or {}
        problem = None
        for fill in data['fills']:
            local = saved.get(fill.get('ref'))
            if not local: continue
            if any(str(fill.get(k)) != str(local[k]) for k in ('account', 'client_id', 'conid')):
                raise TradingBlocked('Execution account/client/contract mismatch.')
            if local['perm_id'] not in (None, 0) and fill.get('perm_id') not in (None, 0, local['perm_id']):
                raise TradingBlocked('Execution permanent identity mismatch.')
            qty, cum, price = (number(fill.get(k)) for k in ('quantity', 'cum_qty', 'price'))
            if not fill.get('exec_id') or not 0 < qty <= local['quantity'] or not qty <= cum <= local['quantity'] or price <= 0:
                raise TradingBlocked('Invalid execution report; manual reconciliation required.')
            self.store.fill(fill)
            if cum > local['filled']:
                local['filled'] = cum
                self.store.update_order(local['ref'], filled=cum)
        with self.store.db() as c:
            witnessed = {r['ref']: number(r['shares']) for r in c.execute(
                'SELECT ref,SUM(quantity) AS shares FROM paper_fills GROUP BY ref')}
        observed = {}
        for remote in data['orders']:
            if remote.get('account') != self.broker.account: raise TradingBlocked('Foreign account in paper order snapshot.')
            local = saved.get(remote.get('ref'))
            # Only an exact historical cache diagnostic explicitly preserved in
            # the resolution can pass the conflict preflight above.
            if local and local['state']=='REVIEWED_NOT_EXECUTED': continue
            if not local:
                if (remote.get('status') not in {'Filled', 'Cancelled', 'ApiCancelled', 'Inactive'}
                        or remote.get('identity_source') == 'local_cache'):
                    problem = 'An external or untracked paper order is open; reconcile it before enabling.'
                continue
            missing_api_ids = remote.get('client_id') is None or remote.get('order_id') is None
            permanent_id = remote.get('perm_id')
            proven_completed = (remote.get('identity_source') == 'completed' and permanent_id not in (None, 0)
                and (permanent_id == local['perm_id'] or any(
                    f.get('perm_id') == permanent_id and all(str(f.get(k)) == str(local[k])
                    for k in ('ref', 'account', 'client_id', 'conid')) for f in data['fills'])))
            if missing_api_ids and not proven_completed:
                self.store.pause('Completed order lacks verified permanent identity; reconcile before enabling.', failure=True)
                raise TradingBlocked('Completed order lacks verified permanent identity; reconcile before enabling.')
            identity_fields = ('account', 'conid', 'side') + (() if remote.get('client_id') is None else ('client_id',))
            if any(str(remote.get(k)) != str(local[k]) for k in identity_fields) or number(remote.get('quantity')) != local['quantity']:
                self.store.pause('Broker order identity differs from its durable intent.', failure=True)
                raise TradingBlocked('Broker order identity differs from its durable intent.')
            if bool(remote.get('outside_rth', False)) != (local.get('trading_session', 'regular') == 'extended'):
                self.store.pause('Broker order trading session differs from its durable intent.', failure=True)
                raise TradingBlocked('Broker order trading session differs from its durable intent.')
            changed_price = number(remote.get('limit_price')) != local['limit_price']
            changed_ids = ((local['perm_id'] not in (None, 0) and remote.get('perm_id') not in (None, 0)
                            and remote['perm_id'] != local['perm_id']) or
                           (local['order_id'] is not None and remote.get('order_id') is not None and remote['order_id'] != local['order_id']))
            if changed_price or changed_ids:
                self.store.pause('Broker order price or permanent identity changed; review the order in TWS.', failure=True)
                raise TradingBlocked('Broker order price or permanent identity changed; review the order in TWS.')
            if remote.get('broker_details'):
                self.store.order_evidence(local['ref'], 'status', dict(remote['broker_details'],
                    source=remote.get('identity_source'), callback_observed=remote.get('callback_observed', False)))
            observed[local['ref']] = remote
            filled = max(local['filled'], number(remote.get('filled')))
            if not 0 <= filled <= local['quantity']: raise TradingBlocked('Invalid broker filled quantity.')
            state, reason = submission_state(remote, filled, local['quantity'],
                                             verified_filled=witnessed.get(local['ref'], 0),
                                             reported_issue=local.get('broker_issue'))
            if local['state'] in TERMINAL and state not in TERMINAL:
                state, reason = local['state'], local.get('reason')
            if local['state'] == 'CANCEL_REQUESTED' and state not in TERMINAL | {'UNCERTAIN'}:
                state = 'CANCEL_REQUESTED'
            self.store.update_order(local['ref'], state=state, filled=filled, perm_id=remote.get('perm_id') or local['perm_id'],
                                    order_id=remote.get('order_id') if remote.get('order_id') is not None else local['order_id'],
                                    reason=reason, updated_at=stamp(self.clock()))
            local.update(state=state, filled=filled)
            if state == 'UNCERTAIN': problem = 'Broker order state is uncertain; no automatic replay is allowed.'
            if state in {'UNTRANSMITTED', 'REJECTION_PENDING'}: problem = reason
        for local in self.store.orders(active=True):
            if local['ref'] not in observed:
                if local['filled'] >= local['quantity']:
                    self.store.update_order(local['ref'], state='FILLED')
                else:
                    issue = local.get('broker_issue')
                    if issue and issue['code'] in TWS_REJECTION_CODES:
                        reason = pending_rejection_reason(issue, local['filled'])
                        self.store.update_order(local['ref'], state='REJECTION_PENDING', reason=reason)
                        problem = f"{local['symbol']}: {reason}"
                    else:
                        self.store.update_order(local['ref'], state='UNCERTAIN', reason='Not found in broker open/completed orders.')
                        problem = 'An order is missing from broker history; reconcile before enabling. It will not be resent.'
        # A terminal receipt can disappear from the next completed-order query.
        # Keep its filled quantity blocked until durable, deduplicated execution
        # shares prove it; a missing callback must never release the reservation.
        pending_execution = any(number(o['filled']) > witnessed.get(o['ref'], 0) for o in saved.values())
        execution_wait = 'Broker filled quantity awaits execution evidence; reconcile before enabling.'
        holdings_mismatch = 'Paper holdings changed outside verified executions; review and reconcile before enabling.'
        if not problem and pending_execution: problem = execution_wait
        actual = {str(k): number(v['quantity']) for k, v in data['positions'].items()}
        totals = self.store.execution_totals()
        if expected is not None:
            for key in totals.keys() | baseline_totals.keys():
                expected[key] = expected.get(key, 0) + totals.get(key, 0) - number(baseline_totals.get(key, 0))
        positions_verified = expected is None or all(abs(expected.get(k, 0) - actual.get(k, 0)) <= .000001
                                                    for k in expected.keys() | actual.keys())
        if not problem and not positions_verified and not (legacy and totals):
            problem = holdings_mismatch
        if defer_transient and not legacy and problem in {execution_wait, holdings_mismatch}:
            differences = []
            for key in sorted((expected or {}).keys() | actual.keys()):
                wanted, observed = (expected or {}).get(key,0), actual.get(key,0)
                if abs(wanted-observed) <= .000001: continue
                position = data['positions'].get(key) or previous.get('positions',{}).get(key) or {}
                symbol = position.get('symbol') or next((o['symbol'] for o in saved.values() if str(o['conid']) == key), key)
                differences.append(dict(conid=key,symbol=symbol,expected=wanted,observed=observed,
                    baseline=number(previous.get('positions',{}).get(key,{}).get('quantity',0)),
                    baseline_executions=number(baseline_totals.get(key,0)),verified_executions=totals.get(key,0)))
            keys = {item['conid'] for item in differences}
            owned_activity = pending_execution or any(str(o['conid']) in keys and
                (o['state'] not in TERMINAL or totals.get(str(o['conid']),0) != number(baseline_totals.get(str(o['conid']),0)))
                for o in saved.values())
            pending = SnapshotPending(problem)
            pending.diagnostics = dict(account=data['account'],reason=problem,observed_at=data['observed_at'],baseline_at=previous.get('observed_at'),
                differences=differences,owned_activity=owned_activity,
                pending_executions=[dict(symbol=o['symbol'],conid=o['conid'],ref=o['ref'],filled=o['filled'],
                    witnessed=witnessed.get(o['ref'],0)) for o in saved.values() if number(o['filled'])>witnessed.get(o['ref'],0)])
            raise pending
        public = {k: data[k] for k in ('account', 'nav', 'cash', 'settled_cash', 'available_funds', 'positions', 'observed_at')}
        public['execution_totals'] = totals
        if legacy and totals:
            open_orders = bool(self.store.orders(active=True)) or any(
                o.get('status') not in {'Filled', 'Cancelled', 'ApiCancelled', 'Inactive'} for o in data['orders'])
            message = ('Resolve open paper orders before reviewing the legacy holdings baseline; execution remains paused.'
                       if open_orders else 'Review broker holdings to initialize this legacy reconciliation baseline; execution remains paused.')
            if recovery_id is not None:
                if problem: raise TradingBlocked(problem)
                if open_orders: raise TradingBlocked(message)
                with self.action_lock:
                    def accept(value):
                        proposal = value.get('baseline_recovery') or {}
                        if value['revision'] != expected_revision:
                            raise PreparationSuperseded('A newer control change superseded baseline recovery.')
                        if (value['state'] != 'paused'
                                or proposal.get('id') != recovery_id
                                or proposal.get('evidence_key') != self._baseline_key(data, totals)):
                            raise TradingBlocked('Broker holdings, executions or controls changed; Sync broker and review again.')
                        value.update(last_snapshot=public, account=self.broker.account, baseline_recovery=None,
                                     reason='Broker holdings baseline reviewed; execution remains paused.')
                    self.store.change(accept, bump=True)
                self._publish_portfolio(data)
                self.store.event('baseline_recovered', 'Reviewed broker holdings and execution checkpoint; no orders replayed.')
                return data
            if not problem:
                with self.action_lock:
                    current = self.store.control()
                    if current['revision'] != revision:
                        raise PreparationSuperseded('A newer control change superseded baseline review.')
                    if current['state'] != 'paused' or current['reason'] != message:
                        self.store.pause(message, failure=True)
                    revision = self.store.control()['revision']
                    key = self._baseline_key(data, totals)
                    existing = self.store.control().get('baseline_recovery')
                    # Monitoring must still handle cancellations, and it must
                    # not replace a review token while its evidence is unchanged.
                    proposal = (existing if existing and existing['evidence_key'] == key else
                                dict(id=uuid.uuid4().hex, snapshot=public, evidence_key=key))
                    if open_orders: proposal = None
                    self.store.change(lambda v: v.update(baseline_recovery=proposal)
                        if v['state'] == 'paused' and v['revision'] == revision else None)
                if strict: raise TradingBlocked(message)
                return data
            positions_verified = False
        elif recovery_id is not None:
            raise TradingBlocked('No legacy baseline review is pending. Sync broker before continuing.')
        # Snapshot positions and their execution checkpoint advance together.
        # A failed reconciliation must not acknowledge fills against stale holdings.
        if positions_verified and not problem:
            as_of = self.clock()
            evidence = self.store.funding_evidence(data, as_of, self.broker.client_id)
            evidence['proceeds_date'] = broker_trade_date(as_of)
            data.update(evidence)
            public.update(evidence)
            self.store.change(lambda v: v.update(last_snapshot=public, account=self.broker.account))
            self._publish_portfolio(data)
        if problem:
            if not strict:
                from paper_order_recovery import retain_pending_review
                # The review acknowledges no execution/checkpoint and grants no
                # permission. Keep monitoring without discarding the user's
                # bounded proposal for the same unchanged absent intent/cache.
                if retain_pending_review(self,data): return data
            self.store.pause(problem, failure=True)
            if strict: raise TradingBlocked(problem)
        return data
    def _publish_portfolio(self, data):
        publish = getattr(self.broker, 'publish_portfolio', None)
        if publish is not None:
            publish(data)

    def command(self, name, account=None, expected_revision=None, recovery_id=None, order_ref=None, confirmation=None, preview_id=None):
        if name in {'review-order','resolve-order'}:
            from paper_order_recovery import prepare, resolve
            return (prepare(self, account, expected_revision, order_ref) if name == 'review-order'
                    else resolve(self, confirmation))
        if name in {'arm','run'} and self.store.control().get('order_resolution_requires_preview'):
            raise TradingBlocked('Run a new preview after manually reviewing an unresolved order.')
        if name == 'pause':
            with self.action_lock: self.store.pause('Paused locally; open orders continue to be monitored.', force=True)
            return
        if name == 'stop':
            with self.action_lock:
                self.store.pause('Stopped locally; cancellation of owned paper orders requested.', force=True)
                self.store.change(lambda v: v.update(cancel_requested=True))
            return
        revision = self.store.control()['revision']
        if expected_revision is not None and revision != expected_revision:
            if name == 'recover': raise PreparationSuperseded('A newer control change superseded baseline recovery.')
            raise TradingBlocked('A newer Pause, Stop or settings change superseded this command.')
        if name == 'recover':
            control = self.store.control()
            if (account != self.broker.account or control['state'] != 'paused'
                    or isinstance(expected_revision, bool) or not isinstance(expected_revision, int)
                    or not recovery_id or (control.get('baseline_recovery') or {}).get('id') != recovery_id):
                raise TradingBlocked('A current local review of the exact paper account baseline is required.')
            return self.reconcile(recovery_id=recovery_id, expected_revision=expected_revision)
        data = self.reconcile(expected_revision=revision, budget=SnapshotBudget(name.capitalize()))
        if name == 'reconcile':
            with self.action_lock:
                self.store.change(lambda v: v.update(reason='Broker sync completed; execution remains paused.')
                    if v['state'] == 'paused' and v['revision'] == revision else None)
            return data
        if name == 'arm':
            if self.store.control()['settings'].get('trading_session', 'regular') == 'extended':
                raise TradingBlocked('Extended-hours paper trading requires manual mode.')
            if self.store.control()['settings']['schedule_mode'] == 'manual':
                raise TradingBlocked('Manual mode disables the schedule. Choose daily or interval before enabling automatic trading.')
            if not self.broker.allowed or account != self.broker.account:
                raise TradingBlocked('Local paper permission and exact account confirmation are required.')
            if self.store.orders(active=True): raise TradingBlocked('Resolve or cancel outstanding orders before enabling.')
            active = self.store.cycle(self.store.control().get('last_cycle_id'))
            if active and active['state'] == 'active': raise TradingBlocked('A paper cycle is already active; wait or pause it first.')
            def arm(value):
                if value['revision'] != revision: raise TradingBlocked('Control state changed during reconciliation.')
                value.update(state='running', reason='Paper execution enabled locally.', account=account, cancel_requested=False)
            with self.action_lock: self.store.change(arm, bump=True)
            self.store.event('enabled', 'Paper execution enabled for the verified account.')
            return
        if name not in {'preview', 'run'}: raise TradingBlocked('Unknown paper execution command.')
        manual = False
        if name == 'run':
            if not self.broker.allowed or account != self.broker.account:
                raise TradingBlocked('Local paper permission and exact account confirmation are required.')
            if self.store.orders(active=True): raise TradingBlocked('Resolve outstanding orders before starting a paper cycle.')
            state = self.store.control()['state']
            if state not in {'paused', 'running'}: raise TradingBlocked('A paper cycle is already active; wait or pause it first.')
            manual = state == 'paused'
            cycle = self.store.cycle(preview_id) if preview_id else None
            plan = validate_preview(cycle, self.store.control(), preview_id, self.clock())
            if plan['account'] != self.broker.account or plan['fingerprint'] != self.broker.fingerprint():
                raise TradingBlocked('Preview account or analysis/allocation inputs changed. Run a new preview.')
            if portfolio_binding(plan['account_snapshot']) != portfolio_binding(data):
                raise TradingBlocked('Holdings or cash changed since preview. Run a new preview.')
            basis = number(plan['account_snapshot']['nav'])
            if basis <= 0 or abs(number(data['nav']) / basis - 1) * 100 > plan['settings']['max_price_drift_pct']:
                raise TradingBlocked('Portfolio value changed materially since preview. Run a new preview.')
            if self._reconnected_at is not None and self._reconnected_at > date(plan['validation']['validated_at']):
                raise TradingBlocked('Broker connection changed after preview. Run a new preview.')
            if self.stop_event.is_set(): raise PreparationSuperseded('Paper monitor stopped before execution.')
            with self.action_lock:
                identity = self.store.activate_preview(preview_id, revision, account, manual, clock=self.clock)
            self.store.event('cycle', f'Executing validated preview {identity}; refreshing trade checks only.')
            return identity
        return self._begin(data, 'preview:' + uuid.uuid4().hex if name == 'preview' else 'manual:' + uuid.uuid4().hex,
                           name == 'preview', expected_revision=revision, manual=manual)
    def _begin(self, data, slot, preview=False, expected_revision=None, manual=False):
        control = self.store.control()
        if expected_revision is not None and control['revision'] != expected_revision:
            raise PreparationSuperseded('A newer control change superseded paper preparation.')
        revision, token = control['revision'], uuid.uuid4().hex
        self._preparation_cycle = None
        def register(value):
            # Check under the same write transaction as registration: a newer
            # Pause/Stop/settings change must never acquire stale running progress.
            if value['revision'] != revision:
                raise PreparationSuperseded('A newer control change superseded paper preparation.')
            value['preparation'] = {'id':token, 'status':'running', 'stage':'starting',
                                    'completed':0, 'total':None, 'elapsed_seconds':0}
        self.store.change(register)
        def report(info):
            def update(v):
                same = v['revision'] == revision
                manual_transition = (self._preparation_cycle and v.get('last_cycle_id') == self._preparation_cycle
                                     and v['state'] == 'manual' and v['revision'] == revision + 1)
                if (same or manual_transition) and (v.get('preparation') or {}).get('id') == token:
                    v['preparation'] = dict(info, id=token)
            self.store.change(update)
        settings = control['settings']
        progress = Preparation(report, lambda:self.stop_event.is_set() or self.store.control()['revision'] != revision,
                               max_quote_age_seconds=settings['max_quote_age_seconds'],
                               quote_retries=settings['quote_retries'], quote_retry_seconds=settings['quote_retry_seconds'],
                               quote_timeout_seconds=settings['quote_timeout_seconds'])
        self._preparation = progress
        context = self.broker.preparation(progress) if hasattr(self.broker,'preparation') else nullcontext()
        try:
            with context:
                identity = self._begin_prepared(data, slot, preview, expected_revision, manual)
            progress.finish()
            return identity
        except PreparationCancelled as exc:
            progress.finish('cancelled')
            raise PreparationSuperseded(str(exc)) from exc
        except BaseException:
            progress.finish('failed')
            raise
        finally:
            if self._preparation_cycle:
                self.store.record_preview(self._preparation_cycle, metrics=progress.summary())
            self._preparation = None

    def _begin_prepared(self, data, slot, preview=False, expected_revision=None, manual=False):
        control = self.store.control()
        if expected_revision is not None and control['revision'] != expected_revision:
            raise PreparationCancelled('A newer control change superseded plan preparation.')
        active = self.store.cycle(control.get('last_cycle_id'))
        if active and active['state'] == 'active': raise TradingBlocked('A paper cycle is already active; pause it before previewing another plan.')
        self._preparation.begin('market_data')
        session = quote_session(control['settings'])
        if session == 'extended' and not preview and not manual:
            raise TradingBlocked('Extended-hours paper trading requires manual mode.')
        plan = self.broker.plan(data, trading_session=session) if session != 'regular' else self.broker.plan(data)
        self._preparation.check()
        if plan.get('account') != self.broker.account or not isinstance(plan.get('rows'), list) or not plan.get('fingerprint'):
            raise TradingBlocked('Incomplete paper action plan.')
        if not 0 <= (self.clock() - date(plan.get('observed_at'))).total_seconds() <= 180:
            raise TradingBlocked('Plan preparation exceeded its freshness budget.')
        rows = [r for r in plan['rows'] if r.get('action') in {'Add', 'Strong Add', 'Starter Buy', 'Trim', 'Strong Trim', 'Sell', 'Strong Sell'}]
        rows.sort(key=lambda r: (r.get('row_kind') == 'cash_management' and r.get('cash_management_action') == 'park',
                                 r.get('action') in {'Add', 'Strong Add', 'Starter Buy'}))
        plan = {**plan, 'rows': rows, 'settings': control['settings'], 'account_snapshot': data}
        if preview: plan.update(preview_status='checking', preview_results=[])
        bootstrap = bool(control['settings']['initial_deployment_enabled'] and not any(number(p['quantity']) for p in data['positions'].values()) and not self.store.orders())
        with self.action_lock:
            if not preview and self.store.control()['revision'] != control['revision']:
                raise PreparationCancelled('Execution state changed while preparing the plan.')
            if manual:
                self.store.change(lambda v: v.update(state='manual', account=self.broker.account,
                    reason='Executing one paper action-plan cycle; automatic trading is off.', cancel_requested=False), bump=True)
            try: identity = self.store.new_cycle(plan, slot, preview, bootstrap)
            except Exception:
                if manual: self.store.pause('Manual cycle could not be recorded; no automatic trading enabled.')
                raise
        if identity:
            self._preparation_cycle = identity
            self.store.event('preview' if preview else 'cycle', f'Prepared paper action plan cycle {identity}.')
            if preview:
                cycle = self.store.cycle(identity)
                cycle['preview_releases'] = {}
                cycle['preview_sales'] = []
                cycle['preview_commitments'] = 0
                self._preparation.begin('order_checks', len(rows))
                try:
                    ready = deque(enumerate(rows))
                    waiting = {}
                    while ready or waiting:
                        self._preparation.check()
                        retry = None
                        index = min(waiting, key=lambda i:date(waiting[i]['retry_at']), default=None)
                        # Resolve deferred sales before estimating the reserve
                        # available to stock purchases, including release fees.
                        pending_sale = ready and ready[0][1]['action'] in {'Add','Strong Add','Starter Buy'} and any(
                            rows[i]['action'] in {'Sell','Strong Sell','Trim','Strong Trim'} for i in waiting)
                        if ready and not pending_sale and (index is None or self.clock() < date(waiting[index]['retry_at'])):
                            index, item = ready.popleft()
                            if index % 6 == 0: self._warm_quotes(cycle, data, index)
                        else:
                            remaining = (date(waiting[index]['retry_at']) - self.clock()).total_seconds()
                            if remaining > 0:
                                self.broker.pump(min(.1, remaining))
                                continue
                            item, retry = rows[index], waiting.pop(index)
                        try:
                            if item.get('execution_blocked_reason'): raise TradingBlocked(item['execution_blocked_reason'])
                            if retry:
                                expires = retry_deadline(cycle, retry)
                                if self.clock() >= expires: raise TradingBlocked(QUOTE_EXPIRED)
                                intent, _, _ = self._intent(cycle, item, data, row_index=index, retry=retry)
                                if self.clock() >= expires: raise TradingBlocked(QUOTE_EXPIRED)
                            else:
                                intent, _, _ = self._intent(cycle, item, data, row_index=index)
                            result = dict(row_index=index, state='planned', reason=None,
                                          **{k: intent[k] for k in ('side', 'quantity', 'limit_price', 'estimated_fee', 'trading_session', 'trade_date')})
                            result['estimated_value'] = intent['quantity'] * intent['limit_price']
                            if item.get('cash_management_action') == 'release':
                                cycle['preview_releases'][str(intent['conid'])] = intent['quantity']
                            if intent['side'] == 'SELL':
                                cycle['preview_sales'].append(item['symbol'])
                                cycle['preview_commitments'] += intent['estimated_fee']
                            else:
                                cycle['preview_commitments'] += result['estimated_value'] + intent['estimated_fee']
                        except (TradingBlocked, ValueError) as exc:
                            reason = str(exc)
                            if isinstance(exc, MissingQuote):
                                if retry and self.clock() >= expires:
                                    pending, reason = None, QUOTE_EXPIRED
                                else:
                                    pending, reason = self._quote_wait(cycle, item, exc, retry)
                                if pending:
                                    waiting[index] = pending
                                    self._preparation.waiting(item['symbol'], pending['quote_attempts'], reason)
                                    continue
                            result = dict(row_index=index, state='blocked', reason=reason)
                            if isinstance(exc, CashShortfall) and cycle['preview_sales']:
                                result['funding_sales'] = list(cycle['preview_sales'])
                                self.store.event('funding_preview', f"{item.get('symbol')} needs sale proceeds. {reason}")
                            else:
                                self.store.event('blocked', f"{item.get('symbol')}: {reason}")
                        self._preparation.quote_waits.pop(item['symbol'], None)
                        self.store.record_preview(identity, result=result, quote_attempts=(retry or item).get('quote_attempts', 0))
                        self._preparation.advance(item.get('symbol'))
                    self._preparation.check()
                    if self.broker.fingerprint() != plan['fingerprint']:
                        raise TradingBlocked('Analysis changed while checking the preview; rebuild required.')
                except BaseException:
                    self.store.record_preview(identity, status='incomplete')
                    raise
                self.store.seal_preview(identity, self.clock())
                with self.action_lock:
                    self.store.change(lambda v: v.update(reason='Preview ready; execution remains paused.',order_resolution_requires_preview=False)
                        if v['state'] == 'paused' and v['revision'] == control['revision'] else None)
            return identity
    def _warm_quotes(self, cycle, data, index):
        if not hasattr(self.broker, 'refresh_quotes'): return
        settings = cycle['plan']['settings']
        try:
            self.broker.refresh_quotes(cycle['plan']['rows'][index:index+6], data,
                trading_session=quote_session(settings),
                max_quote_age_seconds=settings['max_quote_age_seconds'],
                cancelled=lambda:self.store.control()['revision'] != cycle['revision'])
        except PreparationCancelled as exc:
            raise PreparationSuperseded(str(exc)) from exc

    def _intent(self, cycle, item, data, row_index=None, retry=None, preflight=None):
        check = dict(started_at=stamp(self.clock()), stage='quote', max_spread_pct=cycle['plan']['settings']['max_spread_pct'])
        check['quote_attempts'] = (retry or item).get('quote_attempts', 0)
        try:
            result = self._checked_intent(cycle, item, data, check, retry)
            if preflight is not None:
                preflight.proceeds_checked = check.get('cash_policy', {}).get('uses_proceeds', False)
            return result
        except Exception as exc:
            check.update(getattr(exc, 'diagnostics', {}))
            if isinstance(exc, MissingQuote): check['quote'] = dict(exc.binding)
            if isinstance(exc, WideSpread): check['wide_spread'] = True
            check['reason'] = (str(exc) or type(exc).__name__)[:2000]
            raise
        finally:
            check['checked_at'] = stamp(self.clock())
            self.store.record_check(cycle['id'], cycle['next_index'] if row_index is None else row_index, check)

    def _cash_reserve(self, cycle, item, data):
        linear = cycle['plan'].get('summary', {}).get('linear_summary', {})
        minimum = number(linear.get('minimum_cash_reserve_amount', 0))
        if item.get('row_kind') == 'cash_management':
            return max(0, minimum)
        reserve = max(0, minimum, number(linear.get('protected_cash_after_release', linear.get('target_reserve_amount', 0))))
        symbols = linear.get('cash_management', {}).get('symbols', [])
        if reserve <= 0 or not symbols:
            return reserve
        equivalent_value = 0
        session = quote_session(cycle['plan']['settings'])
        for key, position in data.get('positions', {}).items():
            if position.get('symbol') not in symbols:
                continue
            quantity = number(position.get('quantity'))
            if quantity <= 0:
                continue
            # Preview reserves only the remaining shares at the bid. Execution
            # always starts from reconciled holdings and never credits a sale twice.
            quantity -= cycle.get('preview_releases', {}).get(str(key), 0)
            if quantity <= 0:
                continue
            # A position committed to another sell cannot protect future cash.
            if any(str(order.get('conid')) == str(key) and order.get('side') == 'SELL'
                   and order.get('status') not in {'Filled', 'Cancelled', 'ApiCancelled'}
                   for order in data.get('orders', [])):
                continue
            try:
                options = {} if session == 'regular' else dict(trading_session=session)
                quote = self.broker.quote({'symbol':position['symbol']}, data, **options)
                age = (self.clock()-date(quote.get('observed_at'))).total_seconds()
                bid, ask = number(quote.get('bid')), number(quote.get('ask'))
                if (str(quote.get('conid')) != str(key) or quote.get('symbol') != position['symbol']
                        or quote.get('currency') != 'USD' or quote.get('sec_type') != 'STK'
                        or not quote.get('live') or quote.get('halted') or bid <= 0 or ask < bid
                        or not 0 <= age <= cycle['plan']['settings']['max_quote_age_seconds']):
                    continue
                equivalent_value += quantity * bid
            except (TradingBlocked, ValueError):
                # Unknown holdings value never reduces the required cash.
                continue
        return max(minimum, 0, reserve-equivalent_value)

    def _checked_intent(self, cycle, item, data, check, retry):
        settings = cycle['plan']['settings']
        session = quote_session(settings)
        options = {} if session == 'regular' else dict(trading_session=session)
        if retry and retry.get('kind') in {'quote', 'funding'}:
            options['fresh'] = True
        quote = self.broker.quote(item, data, **options)
        check['quote'] = {k:diagnostic_value(quote.get(k)) for k in
            ('bid','ask','observed_at','trading_session','session_start','session_end','live','halted','min_tick','conid')}
        try:
            bid, ask = number(quote.get('bid')), number(quote.get('ask'))
            if bid > 0 and ask >= bid: check['spread_pct'] = (ask-bid)/((ask+bid)/2)*100
        except TradingBlocked: pass
        check['stage'] = 'market_protection'
        validation = cycle['plan'].get('validation')
        if validation and cycle['state'] == 'active':
            original = validation['sessions'].get(str(quote.get('conid')))
            if (broker_trade_date(self.clock()) != validation['trade_date']
                    or original is None or quote_binding(quote) != original):
                raise TradingBlocked('Preview trading date or session changed. Run a new preview.')
        if self._reconnected_at is not None and date(quote.get('observed_at')) < self._reconnected_at:
            raise TradingBlocked('Execution quote predates the new paper connection.')
        check['max_spread_pct'] = spread_limit(settings, quote.get('trading_session', 'regular'))
        if retry and (quote.get('trading_session') != retry.get('trading_session','regular') or not quote.get('session_allowed')
                      or quote.get('session_start') != retry['session_start']
                      or quote.get('session_end') != retry['session_end'] or quote.get('conid') != retry['conid']
                      or (retry.get('trade_date') and broker_trade_date(self.clock()) != retry['trade_date'])
                      or not date(retry['retry_at']) <= date(quote.get('observed_at')) <= self.clock()):
            raise TradingBlocked('Recheck needs a new quote for the same contract and session.')
        if retry and self.clock() >= retry_deadline(cycle, retry):
            raise TradingBlocked(expiry_reason(retry))
        if retry:
            if getattr(self, '_preparation', None) is not None:
                self._preparation.check()
            elif self.stop_event.is_set() or self.store.control()['revision'] != cycle['revision']:
                raise PreparationSuperseded('New controls stopped the quote retry.')
        linear = cycle['plan'].get('summary', {}).get('linear_summary', {})
        reserve = self._cash_reserve(cycle, item, data)
        cash = linear.get('cash_management', {})
        cash_symbols = cash.get('symbols', [])
        if item.get('minimum_execution_amount') is None:
            item = {**item, 'minimum_execution_amount': cycle['plan'].get('settings_min_trade_usd', 0)}
        policy = {}
        if item['action'] in {'Add','Strong Add','Starter Buy'}:
            check['cash_policy'] = policy
        args = dict(reserve=reserve, commitments=self.store.buy_commitments(data['account']) + cycle.get('preview_commitments', 0),
                    cash_policy=policy,
                    cash_equivalent_symbols=cash_symbols,
                    daily_used=self.store.daily_used(self.clock()), now=self.clock(),
                    turnover_pct=settings['initial_turnover_pct'] if cycle['bootstrap'] else settings['daily_turnover_pct'])
        intent = evaluate_order(item, quote, data, settings, fee=0, **args)
        intent.update(client_id=self.broker.client_id, ref='bm-paper-preview')
        check['stage'] = 'commission'
        estimate = self.broker.preview_order(intent)
        if estimate.get('broker_preview'): check['broker_preview'] = estimate['broker_preview']
        progress = getattr(self, '_preparation', None)
        if progress is not None: progress.check()
        args['now'] = self.clock()
        check['stage'] = 'final_validation'
        intent = evaluate_order(item, quote, data, settings, fee=number(estimate.get('commission')), **args)
        if policy.get('uses_proceeds'):
            proof = estimate.get('broker_preview') or {}
            try:
                approved = (proof.get('status') in {'PreSubmitted','Submitted'} and not proof.get('warningText')
                            and not proof.get('messages') and not proof.get('error')
                            and proof.get('commissionCurrency') == 'USD'
                            and all(0 <= number(proof.get(key)) < 1e100 for key in ('initMarginAfter','maintMarginAfter')))
            except TradingBlocked:
                approved = False
            if not approved:
                raise TradingBlocked('No Borrowing requires a successful broker WhatIf credit check for sale proceeds.')
        intent['client_id'] = self.broker.client_id
        check['stage'] = 'complete'
        return intent, quote, reserve

    def _cancel_due_orders(self, expected_revision):
        control = self.store.control()
        if control['revision'] != expected_revision:
            raise PreparationSuperseded('A newer control change superseded order cancellation monitoring.')
        active = self.store.orders(active=True)
        try:
            for order in active:
                expired = (self.clock() - date(order['created_at'])).total_seconds() >= control['settings']['order_timeout_seconds']
                if (control.get('cancel_requested') or expired) and order['state'] != 'CANCEL_REQUESTED':
                    if not self.broker.allowed: raise TradingBlocked('Paper trading permission is required to cancel the owned order.')
                    if self.broker.cancel(order):
                        self.store.update_order(order['ref'], state='CANCEL_REQUESTED', reason='Awaiting broker cancellation acknowledgement.')
                        self.store.event('cancel_requested', order['ref'])
        except Exception as exc:
            if self.store.control()['revision'] != expected_revision:
                raise PreparationSuperseded('A newer control change superseded order cancellation monitoring.') from exc
            raise
        # Cancellation performs broker IO. A newer Pause/Stop/settings change
        # wins on both success and failure, retaining its reason and any command
        # queued afterwards instead of letting stale work pause the engine again.
        if self.store.control()['revision'] != expected_revision:
            raise PreparationSuperseded('A newer control change superseded order cancellation monitoring.')
        return active

    def _preflight_row(self, cycle, item, preflight, index, retry):
        budget = preflight.budget
        original = None
        while True:
            if retry and self.clock() >= retry_deadline(cycle, retry):
                raise TradingBlocked(expiry_reason(retry))
            try:
                intent, quote, reserve = self._intent(cycle, item, preflight.snapshot, row_index=index,
                                                      retry=retry, preflight=preflight)
            except (MissingQuote, WideSpread, CashShortfall) as exc:
                # A deferred row must pass the same reconnect check as a usable quote.
                binding = exc.binding if isinstance(exc, MissingQuote) else quote_binding(exc.quote)
                if original is not None and (binding, broker_trade_date(self.clock())) != original:
                    raise RuntimeError('Contract or session changed during snapshot recovery. Preview again.') from exc
                raise
            binding = (quote_binding(quote), intent['trade_date'])
            if original is not None and binding != original:
                raise RuntimeError('Contract or session changed during snapshot recovery. Preview again.')
            original = binding
            before = budget.attempts
            try:
                preflight.snapshot = self.reconcile(expected_revision=cycle['revision'], budget=budget)
                self._cancel_due_orders(cycle['revision'])
            except (TimeoutError, ConnectionError, ValueError) as exc:
                # A failed account check is never a row-local spread block.
                if self.store.control()['revision'] != cycle['revision']:
                    raise PreparationSuperseded('Broker check superseded by newer controls.') from exc
                fallback = 'Broker snapshot timed out.' if isinstance(exc, TimeoutError) else 'Invalid broker evidence.'
                detail = str(exc).strip() or fallback
                raise RuntimeError(f"{item['symbol']} was not submitted. {detail} Sync broker and preview again.") from exc
            if budget.attempts == before:
                return intent, quote, self._cash_reserve(cycle, item, preflight.snapshot)
            # The recovered snapshot is a new starting point, never authority
            # to submit with the quote and fee from the discarded connection.
            if cycle['plan']['fingerprint'] != self.broker.fingerprint():
                raise RuntimeError('Plan changed during snapshot recovery. Preview again.')
            if quote.get('session_end') and self.clock() >= date(quote['session_end']):
                raise RuntimeError('Trading session ended during snapshot recovery. Preview again.')

    def _quote_wait(self, cycle, item, exc, retry, snapshot_attempts=0):
        settings = cycle['plan']['settings']
        used = (retry or item).get('quote_attempts', 0)
        if used >= settings['quote_retries']:
            return None, quote_exhausted(exc, used)
        binding = exc.binding
        now = self.clock()
        failed_at = exc.failed_at or now
        day = broker_trade_date(failed_at)
        expected = (item.get('execution_contract') or {}).get('conid')
        if (not binding['conid'] or (expected and binding['conid'] != expected)
                or binding['trading_session'] not in {'regular','extended'}
                or quote_session(settings) not in ('auto', binding['trading_session'])
                or day != broker_trade_date(now)
                or (retry and (binding != quote_binding(retry) or day != retry.get('trade_date', day)))):
            return None, 'Quote retry requires the same qualified contract and session.'
        due = failed_at + timedelta(seconds=settings['quote_retry_seconds'])
        if not date(binding['session_start']) <= failed_at <= now or due >= date(binding['session_end']):
            return None, 'No time for another live quote before the session ends.'
        pending = dict(binding, kind='quote', trade_date=day, quote_attempts=used+1, retry_at=stamp(due),
                       attempt=retry['attempt'] if retry else 0, snapshot_attempts=snapshot_attempts)
        # Never turn a short market data retry into a late submission after
        # sleep or prolonged slot contention. Keep any earlier spread cutoff.
        expires = min(date(binding['session_end']), due + timedelta(seconds=30))
        if retry and retry.get('funding_expires_at'):
            # A temporary quote failure must not restart the funding window.
            deadline = min(date(retry['funding_expires_at']), retry_deadline(cycle, retry))
            if due >= deadline or now >= deadline:
                return None, FUNDING_EXPIRED
            pending['funding_expires_at'] = stamp(deadline)
            expires = min(expires, deadline)
        if pending['attempt']:
            deadline = date(retry['spread_expires_at']) if retry.get('kind') == 'quote' else retry_deadline(cycle, retry)
            if due >= deadline: return None, SPREAD_EXPIRED
            pending['spread_expires_at'] = stamp(deadline)
            expires = min(expires, deadline)
        if now >= expires: return None, QUOTE_EXPIRED
        pending['quote_expires_at'] = stamp(expires)
        return pending, str(exc)

    def _pending_sales(self, cycle):
        """Track the original sale rows through price checks, dispatch and reconciliation."""
        rows = cycle['plan']['rows']
        pending = {b['row_index'] for b in cycle['blocked'] if b.get('retry_at')
                   and rows[b['row_index']]['action'] in {'Sell','Strong Sell','Trim','Strong Trim'}}
        pending.update(o['row_index'] for o in self.store.orders(active=True)
                       if o['cycle_id'] == cycle['id'] and o['side'] == 'SELL')
        return pending

    def _funding_wait(self, cycle, exc, retry, budget, item):
        sales = self.store.sale_fills(cycle)
        unresolved = self._pending_sales(cycle)
        if not sales and not unresolved:
            return None, str(exc)
        now = self.clock()
        binding = quote_binding(exc.quote)
        day = broker_trade_date(now)
        if (not binding['session_start'] or not binding['session_end']
                or not date(binding['session_start']) <= now < date(binding['session_end'])
                or day != broker_trade_date(date(exc.quote['observed_at']))):
            return None, FUNDING_EXPIRED + ' ' + str(exc)
        deadline = date(binding['session_end'])
        if retry:
            deadline = min(deadline, retry_deadline(cycle, retry))
        # A sale awaiting its own market checks or broker receipt has no
        # spendable proceeds. Wake on a sale resolution, keeping any earlier
        # retry deadline. Start balance polling only after reconciliation.
        if unresolved:
            due = now
            symbols = ', '.join(cycle['plan']['rows'][i]['symbol'] for i in sorted(unresolved))
            reason = f'Waiting for sale confirmation ({symbols}). {exc}'
        else:
            deadline = min(deadline, now + FUNDING_WINDOW)
            due = now + FUNDING_INTERVAL
            sold = ', '.join(f'{symbol} ${amount:,.2f}' for symbol, amount in sales.items())
            reason = f'Sales filled ({sold} gross). {exc}'
        if due >= deadline:
            return None, 'Insufficient funds after sales. Check settled cash and run a new preview. ' + reason
        return dict(binding, kind='funding', retry_at=stamp(due), trade_date=day,
                    funding_expires_at=stamp(deadline), snapshot_attempts=budget.attempts,
                    quote_attempts=(retry or item).get('quote_attempts', 0),
                    attempt=(retry or {}).get('attempt', 0),
                    funding=exc.diagnostics['funding'], sales=sales, awaiting_sale=sorted(unresolved)), reason

    def _spread_wait(self, settings, exc, retry, budget, item):
        quote = exc.quote
        attempt = (retry['attempt'] if retry else 0) + 1
        if (attempt > settings.get('spread_retries', 0) or quote.get('trading_session') != 'regular'
                or not quote.get('session_allowed') or not quote.get('session_start')
                or not quote.get('session_end') or not quote.get('conid')):
            return None
        due = self.clock() + timedelta(minutes=settings['spread_retry_minutes'])
        if not date(quote['session_start']) <= self.clock() < due < date(quote['session_end']): return None
        return dict(attempt=attempt, snapshot_attempts=budget.attempts, trading_session='regular',
                    trade_date=broker_trade_date(self.clock()),
                    quote_attempts=(retry or item).get('quote_attempts', 0),
                    retry_at=stamp(due), session_start=quote['session_start'],
                    session_end=quote['session_end'], conid=quote['conid'])

    def step(self, monitor=False):
        self.next_quote_due = None
        try:
            control = self.store.control()
            if not monitor and not self.store.orders(active=True) and control['state'] not in EXECUTING and not control.get('cancel_requested'): return
            data = self.reconcile(strict=False)
            control = self.store.control()
            active = self._cancel_due_orders(control['revision'])
            control = self.store.control()
            if control.get('cancel_requested'):
                if active: return  # Keep reservations until cancellation is acknowledged.
                self.store.change(lambda v: v.update(cancel_requested=False))
            if control['state'] not in EXECUTING: return
            if not self.broker.allowed: raise TradingBlocked('Paper execution environment permission is disabled.')
            cycle = self.store.cycle(control.get('last_cycle_id'))
            if not cycle or cycle['state'] != 'active':
                if control['state'] == 'manual':
                    self.store.pause('Manual cycle is complete or unavailable; automatic trading remains off.')
                    return
                slot = schedule_slot(self.clock(), control['settings'])
                if slot:
                    if self.store.has_slot(slot): return
                    identity = self._begin(data, slot)
                    cycle = self.store.cycle(identity) if identity else None
                else: return
            if not cycle: return
            if cycle['revision'] != self.store.control()['revision'] or cycle['plan']['fingerprint'] != self.broker.fingerprint():
                raise TradingBlocked('Plan inputs or execution settings changed; preview and rearm required.')
            warm_until = cycle['next_index']
            settings = cycle['plan']['settings']
            while True:
                index = cycle['next_index']
                # Short quote windows can expire during a long first pass.
                # Keep the existing spread rechecks behind first-pass rows.
                first_pass = index < len(cycle['plan']['rows'])
                parking = first_pass and cycle['plan']['rows'][index].get('cash_management_action') == 'park'
                waits = [b for b in cycle['blocked'] if b.get('retry_at')]
                if any(b.get('awaiting_sale') for b in waits):
                    pending_sales = self._pending_sales(cycle)
                    waits = [b for b in waits if not b.get('awaiting_sale')
                             or not pending_sales.issuperset(b['awaiting_sale'])
                             or self.clock() >= retry_deadline(cycle, b)]
                # Cash-equivalent releases change reserve coverage even if
                # cash appears sufficient. Other sales only hold cash-short buys.
                releases = [b for b in waits
                            if cycle['plan']['rows'][b['row_index']].get('cash_management_action') == 'release']
                needs_funding = not first_pass or cycle['plan']['rows'][index].get('action') in {'Add', 'Strong Add', 'Starter Buy'}
                if releases and needs_funding:
                    retry = min(releases, key=lambda b:date(b['retry_at']))
                    if self.clock() < date(retry['retry_at']):
                        self.next_quote_due = date(retry['retry_at'])
                        return  # Keep the dependent row unconsumed while funding retries.
                else:
                    retry = min((b for b in waits
                                 if not first_pass or parking or b.get('kind') in {'quote','funding'}),
                                key=lambda b:date(b['retry_at']), default=None)
                if retry and self.clock() >= date(retry['retry_at']):
                    index = retry['row_index']
                elif first_pass:
                    retry = None
                else:
                    if not retry: break
                    if retry.get('kind') in {'quote','funding'}:
                        self.next_quote_due = date(retry['retry_at'])
                    return
                current = self.store.control()
                if current['revision'] != cycle['revision'] or current['state'] not in EXECUTING:
                    raise PreparationSuperseded('A newer control change stopped order dispatch.')
                # Slow quote checks for blocked rows must not starve earlier
                # working orders of their individual cancellation timeouts.
                self._cancel_due_orders(cycle['revision'])
                if len(self.store.orders(active=True)) >= int(cycle['plan']['settings'].get('max_working_orders', 5)):
                    return
                if not retry and index >= warm_until:
                    self._warm_quotes(cycle, data, index)
                    warm_until = index + 6
                item = cycle['plan']['rows'][index]
                if item.get('row_kind') != 'cash_management' and item.get('action') in {'Add', 'Strong Add', 'Starter Buy'}:
                    active_rows = {o['row_index'] for o in self.store.orders(active=True) if o['cycle_id'] == cycle['id']}
                    if any(cycle['plan']['rows'][i].get('cash_management_action') == 'release' for i in active_rows):
                        return  # Reconcile the cash-equivalent sale before checking funded stock buys.
                if item.get('cash_management_action') == 'park':
                    # Parking cannot race unfinished stock orders or their retries.
                    waits = [b for b in waits if b['row_index'] != index]
                    if self.store.orders(active=True) or waits:
                        if waits:
                            self.next_quote_due = min(date(b['retry_at']) for b in waits)
                        return
                item = {**item, 'minimum_execution_amount': max(number(item.get('minimum_execution_amount') or 0),
                            number(cycle['plan'].get('settings_min_trade_usd') or 0))}
                budget = SnapshotBudget(f"Before submitting {item['symbol']}",
                                        attempts=retry['snapshot_attempts'] if retry else 0)
                preflight = RowPreflight(data, budget)
                check_retry = retry
                try:
                    if item.get('execution_blocked_reason'): raise TradingBlocked(item['execution_blocked_reason'])
                    if retry:
                        if self.clock() >= date(retry['session_end']):
                            raise TradingBlocked('Trading session ended before the recheck.')
                        expires = retry_deadline(cycle, retry)
                        if self.clock() >= expires:
                            raise TradingBlocked(expiry_reason(retry))
                        if retry.get('kind') == 'funding' and not retry.get('awaiting_sale'):
                            if date(data['observed_at']) < date(retry['retry_at']):
                                return  # The next monitor pass reconciles a fresh account snapshot.
                            self.store.event('funding_check', f"{item['symbol']} checking available sale proceeds.")
                        elif retry.get('awaiting_sale'):
                            # Count even the first slow or missing quote against
                            # the window. Keep the original journal row for _advance.
                            expires = min(expires, self.clock() + FUNDING_WINDOW)
                            check_retry = dict(retry, funding_expires_at=stamp(expires))
                            self.store.event('sale_check', f"{item['symbol']} rechecking cash after sale reconciliation.")
                        elif retry.get('kind') == 'quote':
                            self.store.event('quote_retry', f"{item['symbol']}: live quote retry {retry['quote_attempts']} of {int(settings['quote_retries'])}.")
                        else:
                            self.store.event('spread_recheck', f"{item['symbol']}: checking spread again ({retry['attempt']}).")
                    intent, quote, reserve = self._preflight_row(cycle, item, preflight, index, check_retry)
                    if retry and self.clock() >= expires:
                        raise TradingBlocked(expiry_reason(retry))
                    final_policy = {}
                    updated = evaluate_order(item, quote, preflight.snapshot, cycle['plan']['settings'],
                        allow_proceeds=preflight.proceeds_checked, cash_policy=final_policy,
                        cash_equivalent_symbols=cycle['plan'].get('summary', {}).get('linear_summary', {}).get('cash_management', {}).get('symbols', []),
                        reserve=reserve, commitments=self.store.buy_commitments(preflight.snapshot['account']),
                        daily_used=self.store.daily_used(self.clock()), fee=intent['estimated_fee'], now=self.clock(),
                        turnover_pct=cycle['plan']['settings']['initial_turnover_pct'] if cycle['bootstrap'] else None)
                    intent['quantity'] = min(intent['quantity'], updated['quantity'])
                    if final_policy:
                        final_policy['uses_proceeds'] = (intent['quantity'] * Decimal(str(intent['limit_price']))
                                                         > Decimal(str(final_policy['settled_budget'])))
                except (TradingBlocked, ValueError) as exc:
                    current = self.store.control()
                    if current['revision'] != cycle['revision'] or current['state'] not in EXECUTING:
                        raise PreparationSuperseded('A newer pause or control change stopped order dispatch.') from exc
                    pending = None
                    reason = str(exc) or type(exc).__name__
                    if isinstance(exc, CashShortfall):
                        pending, reason = self._funding_wait(cycle, exc, check_retry, budget, item)
                    elif isinstance(exc, MissingQuote):
                        pending, reason = self._quote_wait(cycle, item, exc, check_retry, budget.attempts)
                    elif isinstance(exc, WideSpread) and not (retry and retry.get('funding_expires_at')):
                        pending = self._spread_wait(settings, exc, retry, budget, item)
                    if retry and not pending and isinstance(exc, WideSpread):
                        count = retry['attempt']
                        if count: reason += f" Stopped after {count} spread recheck{'s' if count != 1 else ''}."
                    self.store.skip_row(cycle, reason, retry, pending, clock=self.clock,
                                        funding=exc.diagnostics['funding'] if isinstance(exc, CashShortfall) else None)
                    cycle = self.store.cycle(cycle['id'])
                    continue
                finally:
                    data = preflight.snapshot
                # Network-bound quote/what-if completed. Check again immediately
                # before the write-ahead record and nonblocking socket dispatch.
                if cycle['plan']['fingerprint'] != self.broker.fingerprint(): raise TradingBlocked('Analysis changed before submission.')
                with self.action_lock:
                    current = self.store.control()
                    if current['revision'] != cycle['revision'] or current['state'] not in EXECUTING:
                        raise PreparationSuperseded('A newer control change stopped order dispatch.')
                    if self.stop_event.is_set():
                        raise RuntimeError('Paper monitor stopped before order submission.')
                    intent = self.store.claim(cycle, intent, retry=retry, clock=self.clock, final_policy=final_policy,
                                              expires=expires if retry else None)
                    if intent is None:
                        self.store.skip_row(cycle, expiry_reason(retry), retry)
                        cycle = self.store.cycle(cycle['id'])
                        continue
                    if retry:
                        # The broker checks this again after its own blocking IO.
                        key = {'quote':'quote_expires_at', 'funding':'funding_expires_at'}.get(retry.get('kind'), 'spread_expires_at')
                        intent[key] = stamp(expires)
                    try:
                        remote = self.broker.submit(intent)
                        if any(str(remote.get(k)) != str(intent[k]) for k in ('ref', 'account', 'client_id', 'conid', 'side')):
                            raise TradingBlocked('Submission receipt identity mismatch.')
                        if bool(remote.get('outside_rth', False)) != (intent['trading_session'] == 'extended'):
                            raise TradingBlocked('Submission receipt trading session mismatch.')
                        filled = number(remote.get('filled', 0))
                        if not 0 <= filled <= intent['quantity'] or number(remote.get('quantity')) != intent['quantity'] or number(remote.get('limit_price')) != intent['limit_price']:
                            raise TradingBlocked('Submission receipt quantity or price mismatch.')
                        state, reason = submission_state(remote, filled, intent['quantity'])
                        self.store.update_order(intent['ref'], state=state, reason=reason,
                                                order_id=remote.get('order_id'), perm_id=remote.get('perm_id'), filled=filled)
                    except OrderNotSubmitted as exc:
                        self.store.update_order(intent['ref'], state='REJECTED', reason=str(exc)[:1000])
                        raise TradingBlocked('Order blocked before broker dispatch; rebuild and rearm after review.') from exc
                    except Exception as exc:
                        self.store.update_order(intent['ref'], state='UNCERTAIN', reason=str(exc)[:1000])
                        raise TradingBlocked('Submission outcome uncertain; reconcile broker history. No automatic replay.') from exc
                self.store.event('submitted', f"{intent['side']} {intent['quantity']} {intent['symbol']} paper shares at limit {intent['limit_price']}.")
                # Submit distinct orders without waiting for earlier fills. All
                # broker calls still belong to this single owner thread. Refresh
                # holdings/cash and prove executions before using the next slot.
                data = self.reconcile(expected_revision=cycle['revision'],
                                      budget=SnapshotBudget(f"After submitting {intent['symbol']}"))
                self._cancel_due_orders(cycle['revision'])
                cycle = self.store.cycle(cycle['id'])
            if self.store.orders(active=True): return
            with self.action_lock:
                current = self.store.control()
                if current['revision'] != cycle['revision']: return
                with self.store.db() as c: c.execute("UPDATE paper_cycles SET state='completed' WHERE id=?", (cycle['id'],))
                self.store.event('completed', f"Paper cycle {cycle['id']} completed.")
                if current['state'] == 'manual': self.store.pause('Manual paper cycle completed; automatic trading remains off.')
        except PreparationSuperseded:
            return False
        except Exception as exc:
            reason = str(exc).strip() or f'Paper execution interrupted ({type(exc).__name__}). Sync broker and preview again.'
            self.store.pause(reason, failure=True)
            return False


class PaperService:
    """One app-owned monitor thread. HTTP only queues commands; never owns IB."""
    def __init__(self, store, broker_factory, activity_gate=None):
        self.store, self.factory, self.gate = store, broker_factory, activity_gate
        self.actions = threading.RLock()
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self.thread = None
        self.lease = ExecutionLock(store.path.with_suffix('.paper-executor.lock'))
        self.owns_process = False
        self.monitor_parent = (None, None)
        # Process-local evidence only: durable operation receipts are history,
        # never proof that this worker still has a broker connection.
        self._connection_lock = threading.Lock()
        self._connection = dict(state='unknown', checked_at=None, sync_id=None, preview_id=None)
        self._connection_tick = None
        self._connection_broker = None
    def _observe_connection(self, broker, sync_id=None, preview_id=None):
        """Owner-thread observation of cached socket state; performs no broker IO."""
        try: state = 'connected' if broker.connection_state() is True else 'disconnected'
        except Exception: state = 'unknown' if broker is not None else 'disconnected'
        with self._connection_lock:
            previous = self._connection
            same_session = broker is self._connection_broker and previous['state'] == 'connected'
            self._connection = dict(state=state, checked_at=now_utc().isoformat(),
                sync_id=(sync_id or (previous['sync_id'] if same_session else None)) if state == 'connected' else None,
                # An ordinary sync retains this connection's validated preview.
                # A disconnect, recovery invalidation or new owner clears it.
                preview_id=(preview_id or (previous.get('preview_id') if same_session else None))
                    if state == 'connected' else None)
            self._connection_tick = time.monotonic()
            self._connection_broker = broker
    def connection_status(self):
        """HTTP reads copied metadata, never the thread-owned IB client."""
        with self._connection_lock:
            result = dict(self._connection)
            age = None if self._connection_tick is None else max(0, time.monotonic()-self._connection_tick)
        if not (self.thread and self.thread.is_alive() and self.owns_process) or age is None or age > 15:
            result.update(state='unknown', sync_id=None, preview_id=None)
        return dict(result, age_seconds=age, server_time=now_utc().isoformat())
    def start(self):
        if self.thread and self.thread.is_alive(): return
        self.owns_process = self.lease.acquire()
        if not self.owns_process: return
        self.thread = threading.Thread(target=self._run, name='BakingMoney-Paper-Execution', daemon=True)
        self.thread.start()
    def request(self, name, account=None, expected_revision=None, recovery_id=None, order_ref=None, confirmation=None, preview_id=None):
        if not self.thread or not self.thread.is_alive() or not self.owns_process:
            raise TradingBlocked('The paper monitor is not available in this app process.')
        with self.actions:
            if name in {'pause', 'stop'}:
                self.store.pause('Paused locally.' if name == 'pause' else 'Stopped locally; cancellation requested.', force=True)
                if name == 'stop': self.store.change(lambda v: v.update(cancel_requested=True))
                return
            active = self.store.cycle(self.store.control().get('last_cycle_id'))
            if name in {'arm', 'run', 'preview'} and active and active['state'] == 'active':
                raise TradingBlocked('A paper cycle is already active; wait or pause it first.')
            if name == 'run':
                validate_preview(active, self.store.control(), preview_id, now_utc())
            def enqueue(value):
                if name in {'arm', 'run', 'recover','review-order','resolve-order'} and (isinstance(expected_revision, bool) or not isinstance(expected_revision, int)
                        or value['revision'] != expected_revision):
                    raise TradingBlocked('This confirmation is stale. Refresh status and confirm the current paper action.')
                if value.get('busy') or value.get('command'): raise TradingBlocked('A paper operation is already in progress.')
                if name in {'arm','run'} and value.get('order_resolution_requires_preview'):
                    raise TradingBlocked('Run a new preview after manually reviewing an unresolved order.')
                if name in {'review-order','resolve-order'} and value['state'] != 'paused':
                    raise TradingBlocked('Pause execution before reviewing an unresolved order.')
                if name == 'recover' and (not recovery_id or value['state'] != 'paused'
                        or (value.get('baseline_recovery') or {}).get('id') != recovery_id):
                    raise TradingBlocked('This baseline review is stale. Sync broker and review again.')
                value['command'] = dict(name=name, account=account, revision=value['revision'], request_id=uuid.uuid4().hex)
                if name == 'run': value['command']['preview_id'] = preview_id
                if name == 'recover': value['command']['recovery_id'] = recovery_id
                if name == 'review-order':
                    value['command']['order_ref'] = order_ref
                    value['order_recovery']=None
                if name == 'resolve-order':
                    value['command']['confirmation'] = confirmation
                    value['command']['order_ref'] = confirmation.get('order_ref')
                self.store._record_operation(value, value['command'], 'queued')
            self.store.change(enqueue)
            self.monitor_parent = (sm.current_id(), time.perf_counter())
    @contextmanager
    def _admission(self):
        from contextlib import ExitStack, nullcontext
        with ExitStack() as stack:
            try: stack.enter_context(self.gate.enter() if self.gate else nullcontext())
            except MaintenanceBusy: admitted = False
            else: admitted = True
            # Only gate admission is deferred. Failures inside admitted work,
            # including MaintenanceBusy, still propagate and pause execution.
            yield admitted
    @contextmanager
    def _trace_command(self, command):
        if not command:
            yield None
            return
        name = command.get('name', 'unknown')
        parent_id, queued_at = self.monitor_parent
        with sm.request('JOB', '/api/paper-trading/'+name, parent_id, 'paper command') as trace:
            if queued_at is not None:
                sm.count('queue_wait_ms', max(0, (time.perf_counter()-queued_at)*1000))
            status = 500
            completion = dict(status=200, outcome=None)
            try:
                with sm.span('paper.command', 'paper-execution'):
                    yield completion
                status = completion['status']
            except PreparationSuperseded:
                status = 409
                completion['outcome'] = 'superseded'
                raise
            finally:
                sm.recorder.finish(trace, status, completion['outcome'])

    def _run(self):
        import asyncio
        loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
        broker = None
        engine = None
        try:
            self.store.pause('App restarted; reconcile and explicitly enable paper execution.', force=True)
            self.store.use_automatic_hours()
            self.store.change(lambda v: v.update(busy=False, command=None, operation=None, preparation=None))
            self.ready.set()
            while not self.stop_event.is_set():
                command = None
                try:
                    with self._admission() as admitted:
                        if admitted:
                            control = self.store.control()
                            command = control.get('command')
                            with self._trace_command(command) as completion:
                                needed = command or control['state'] in EXECUTING or control.get('cancel_requested') or self.store.orders(active=True)
                                if needed and engine is None:
                                    broker = self.factory()
                                    self._observe_connection(broker)
                                    engine = PaperEngine(self.store, broker, action_lock=self.actions,
                                        stop_event=self.stop_event, invalidate_connection=lambda:self._observe_connection(None))
                                if command:
                                    claimed = [False]
                                    def claim_command(value):
                                        if value.get('command') == command and value['revision'] == command.get('revision'):
                                            value.update(command=None, busy=True, operation=command['name']); claimed[0] = True
                                            self.store._record_operation(value, command, 'running')
                                    with self.actions: self.store.change(claim_command)
                                    if claimed[0]:
                                        try:
                                            arguments = dict(account=command.get('account'), expected_revision=command['revision'])
                                            if command['name'] == 'recover': arguments['recovery_id'] = command.get('recovery_id')
                                            if command['name'] == 'review-order': arguments['order_ref'] = command['order_ref']
                                            if command['name'] == 'resolve-order': arguments['confirmation'] = command['confirmation']
                                            if command['name'] == 'run': arguments['preview_id'] = command.get('preview_id')
                                            result = engine.command(command['name'], **arguments)
                                            self.store.record_operation(command, 'completed',
                                                {'reconcile':'Broker sync complete.','preview':'Preview ready.',
                                                 'review-order':'Broker evidence check completed.',
                                                 'resolve-order':'Manual order finding recorded; execution remains paused.'}.get(command['name']),
                                                result if command['name'] == 'preview' else None)
                                            self._observe_connection(broker,
                                                sync_id=command['request_id'] if command['name'] == 'reconcile' else None,
                                                preview_id=command['request_id'] if command['name'] == 'preview' else None)
                                        finally: self.store.change(lambda v: v.update(busy=False, operation=None))
                                    elif completion is not None:
                                        completion.update(status=409, outcome='superseded')
                                        self.store.record_operation(command, 'interrupted', 'Superseded by newer controls.')
                                if engine and engine.step(monitor=True) is False:
                                    if completion is not None:
                                        completion.update(status=500, outcome='interrupted')
                                    broker.close(); broker = engine = None
                                    self._observe_connection(None)
                                if broker: broker.pump(.05)
                                if engine: self._observe_connection(broker)
                except PreparationSuperseded:
                    if command: self.store.record_operation(command, 'interrupted', self.store.control().get('reason'))
                    # The newer Pause/Stop/settings change is authoritative. Do
                    # not overwrite its reason or clear a newly queued command.
                    if broker:
                        try: broker.close()
                        except Exception: pass
                    broker = engine = None
                    self._observe_connection(None)
                except Exception as exc:
                    with self.actions:
                        current = self.store.control()
                        # The command may already have paused itself, or a newer
                        # user control may have won while its broker IO failed.
                        if command:
                            superseded=current['state']=='paused' and current['revision']!=command['revision']
                            self.store.record_operation(command,'interrupted' if superseded else 'failed',
                                current.get('reason') if superseded else str(exc))
                        if not (command and current['state'] == 'paused' and current['revision'] != command['revision']):
                            self.store.pause(str(exc), failure=True)
                    if broker:
                        try: broker.close()
                        except Exception: pass
                    broker = engine = None
                    self._observe_connection(None)
                # Pump while idle; blocking time.sleep would starve IB events.
                for _ in range(10):
                    delay = .5
                    if engine and engine.next_quote_due:
                        remaining = (engine.next_quote_due - engine.clock()).total_seconds()
                        if remaining <= 0:
                            engine.next_quote_due = None
                            break
                        delay = min(delay, remaining)
                    if self.stop_event.wait(delay): break
                    try:
                        with self._admission() as admitted:
                            if admitted:
                                if broker: broker.pump(0)
                                self._observe_connection(broker)
                    except Exception:
                        self._observe_connection(None)
        finally:
            self._observe_connection(None)
            if broker: broker.close()
            loop.close()
            self.lease.close(); self.owns_process = False
    def close(self):
        self.stop_event.set()
        if self.thread: self.thread.join(20)
        if not self.thread or not self.thread.is_alive(): self.lease.close()


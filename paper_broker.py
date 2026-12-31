"""Dedicated, thread-owned IB paper execution boundary. No reader session is reused."""
import system_monitor as sm
import asyncio
import hashlib
import json
import math
import os
import re
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import action_plan_prices
import cash_management
import portfolio_refresh
from broker_logging import install_paper_snapshot_logging, quiet_connection_refusals
from linear_model_v2 import LINEAR_MODEL_V2
from paper_execution import (MissingQuote, OrderNotSubmitted, FUNDING_EXPIRED, QUOTE_EXPIRED, SPREAD_EXPIRED, is_paper_account_id,
                             diagnostic_value, quote_binding, quote_exhausted, TWS_REJECTION_CODES, submission_issue)
from paper_preparation import Preparation, PreparationCancelled
from paper_sessions import session_window, automatic_session

OPEN_ORDER_IDENTITY = ('account', 'client_id', 'order_id', 'ref', 'conid')


def utcnow():
    return datetime.now(timezone.utc)


def number(value, *, positive=False, field='numeric value'):
    message = f'TWS returned an unavailable or invalid {field}.'
    if isinstance(value, bool): raise ValueError(message)
    try: result = float(value)
    except (TypeError, ValueError, OverflowError): raise ValueError(message) from None
    if not math.isfinite(result) or abs(result) >= 1e100 or (positive and result <= 0):
        raise ValueError(message)
    return result


class BrokerPreviewError(ValueError):
    def __init__(self, message, response):
        super().__init__(message)
        self.diagnostics = {'broker_preview':response}


def _settlement_schedule(value):
    """IBKR SettledCashByDate entries are cumulative balances, not increments."""
    result = {}
    for entry in str(value).split(';'):
        day, separator, amount = entry.partition(':')
        if not separator or not re.fullmatch(r'\d{8}', day):
            raise ValueError('Malformed SettledCashByDate evidence')
        day = datetime.strptime(day, '%Y%m%d').date()
        if day in result:
            raise ValueError('Duplicate SettledCashByDate date')
        result[day] = number(amount, field="settled cash amount")
    return result


def _snapshot_read(label, call, *args):
    try:
        return call(*args)
    except TimeoutError as exc:
        raise TimeoutError(f'TWS timed out while reading {label}.') from exc


def _fresh_usd_balances(ib, account):
    """Collect a completed, fresh account download, never cached accountValues()."""
    rows = []
    def observe(value):
        if value.account == account and not getattr(value, 'modelCode', ''):
            rows.append((value.tag, value.currency, value.value))
    ib.accountValueEvent += observe
    try:
        # This dedicated client may already have the connect-time subscription.
        # Restart it so reqAccountUpdates waits for a new accountDownloadEnd.
        ib.client.reqAccountUpdates(False, account)
        ib.reqAccountUpdates(account)
    finally:
        try:
            ib.client.reqAccountUpdates(False, account)
        finally:
            ib.accountValueEvent -= observe

    values, dated = {}, None
    foreign_cash = False
    received = set()
    relevant = {'NetLiquidation', 'CashBalance', 'TotalCashBalance', 'SettledCash',
                'SettledCashByDate', 'AvailableFunds'}
    for original_tag, currency, value in rows:
        tag = original_tag.removeprefix('$LEDGER-')
        if tag.lower() == 'accountready' and str(value).lower() in {'false', '0'}:
            raise ValueError('Paper account is not ready; fresh balances cannot be certified')
        if tag not in relevant:
            continue
        received.add(f'{original_tag}:{currency}')
        if tag == 'SettledCashByDate':
            schedule = _settlement_schedule(value)
            if currency == 'USD':
                dated = schedule
            elif currency != 'BASE' and any(abs(v) > 1e-8 for v in schedule.values()):
                foreign_cash = True
        elif currency == 'USD':
            values[tag] = number(value, field=tag)
        elif currency != 'BASE' and tag in {'CashBalance', 'TotalCashBalance', 'SettledCash'}:
            foreign_cash = foreign_cash or abs(number(value, field=tag)) > 1e-8
    if foreign_cash:
        raise ValueError('Foreign cash prevents certifying USD-only settled/available funds')
    if dated is not None:
        today = utcnow().astimezone(ZoneInfo('America/New_York')).date()
        settled_dates = [day for day in dated if day <= today]
        if not settled_dates:
            raise ValueError('SettledCashByDate has no balance settled by the current New York date')
        settled = dated[max(settled_dates)]
        if 'SettledCash' in values and abs(values['SettledCash'] - settled) > .01:
            raise ValueError('Conflicting USD settled cash evidence')
        values['SettledCash'] = settled
    if 'CashBalance' not in values and 'TotalCashBalance' in values:
        values['CashBalance'] = values['TotalCashBalance']
    required = ('NetLiquidation', 'CashBalance', 'SettledCash', 'AvailableFunds')
    missing = [key for key in required if key not in values]
    if missing:
        raise ValueError('Fresh USD balance evidence is incomplete; missing: ' + ', '.join(missing)
                         + '; received: ' + (', '.join(sorted(received)) or 'no required account values'))
    if values['NetLiquidation'] <= 0:
        raise ValueError('Positive fresh USD NetLiquidation is required')
    return values


def regular_hours(hours, zone, now=None):
    """Interpret IB liquidHours with the contract's DST-aware exchange zone."""
    now = (now or utcnow()).astimezone(ZoneInfo(zone))
    for session in str(hours).split(';'):
        day, _, periods = session.partition(':')
        if not periods or periods == 'CLOSED':
            continue
        for period in periods.split(','):
            start, end = period.split('-')
            def parse(value):
                value = value if ':' in value else day + ':' + value
                return datetime.strptime(value, '%Y%m%d:%H%M').replace(tzinfo=ZoneInfo(zone))
            if parse(start) <= now < parse(end):
                return True
    return False


class PaperBroker:
    QUOTE_TIMEOUT_SECONDS = 5
    PREPARATION_CONCURRENCY = 6
    def __init__(self, web):
        self.web = web
        self._owner = threading.get_ident()
        self.account = os.getenv('IB_PAPER_ACCOUNT_ID', '').strip()
        self.allowed = os.getenv('IB_PAPER_TRADING_ALLOWED', '').strip().lower() == 'true'
        self.client_id = int(os.getenv('IB_PAPER_EXECUTION_CLIENT_ID', '21'))
        self._contracts = {}
        self._last_snapshot = None
        self._closed = False
        self._sent_refs = set()
        self._submission_ids = {}
        self._submission_sink = None
        self._submission_record_error = None
        self._submission_callbacks = set()
        self._submission_rejections = set()
        self._quote_evidence = {}
        self._quote_failures = {}
        self._pending_quote_misses = {}
        self._quote_age_limit = 10
        self._refresh_cancelled = lambda: False
        self._quote_wave = False
        self._preparation = None
        self._detail_cache = {}
        self._rule_cache = {}
        self._rule_tasks = {}
        self._profile = self._validated_profile()
        self._binding()
        try:
            asyncio.get_event_loop()
        except RuntimeError:
            asyncio.set_event_loop(asyncio.new_event_loop())
        self._connect()

    def _validated_profile(self):
        profiles = self.web.get_ib_profiles()
        profile = profiles.get('paper')
        if not is_paper_account_id(self.account) or not profile or profile.error:
            raise ValueError('A valid exact DU paper account/profile is required')
        if tuple(profile.expected_accounts) != (self.account,):
            raise ValueError('Paper profile expected account mismatch')
        if self.client_id <= 0 or self.client_id == profile.client_id:
            raise ValueError('Execution client must be dedicated and nonzero')
        live = profiles.get('live')
        if live:
            aliases = {'localhost', '127.0.0.1', '::1'}
            same = (live.host.lower() == profile.host.lower() or
                    {live.host.lower(), profile.host.lower()} <= aliases)
            if (same and live.port == profile.port) or self.client_id == live.client_id:
                raise ValueError('Execution cannot use live endpoint/client')
        return profile

    def _connect(self):
        from ib_insync import IB
        self.ib = IB()
        install_paper_snapshot_logging(self.ib, self.account)
        self.ib.errorEvent += self._submission_error
        self.ib.orderStatusEvent += self._submission_status
        self.ib.openOrderEvent += self._submission_open_order
        self._native_open_order = getattr(self.ib.wrapper, 'openOrder', None)
        if self._native_open_order:
            self.ib.wrapper.openOrder = self._raw_submission_open_order
        from paper_ib_compat import install_execution_clock
        self.ib.TimezoneTWS = os.getenv('IB_PAPER_TWS_TIMEZONE', '').strip()
        self._execution_time_evidence = install_execution_clock(self.ib)
        sm.attach_broker(self.ib, 'paper-execution')
        self.ib.RequestTimeout = 15
        self.ib.RaiseRequestErrors = True
        with quiet_connection_refusals(self.ib.client):
            try:
                self.ib.connect(self._profile.host, self._profile.port, clientId=self.client_id,
                                timeout=15, readonly=not self.allowed, account=self.account)
                self._identity()
            except BaseException:
                self.ib.disconnect()
                raise

    def reconnect_for_snapshot(self):
        """Isolate late replies from requests such as positions that reuse SDK keys."""
        self._thread()
        if self._submission_record_error or self._preparation is not None:
            raise ValueError('Paper broker is not ready for snapshot recovery.')
        if (os.getenv('IB_PAPER_ACCOUNT_ID', '').strip() != self.account
                or int(os.getenv('IB_PAPER_EXECUTION_CLIENT_ID', '21')) != self.client_id
                or (os.getenv('IB_PAPER_TRADING_ALLOWED', '').strip().lower() == 'true') != self.allowed):
            raise ValueError('Paper account, client or permission changed during snapshot recovery.')
        profile = self._validated_profile()
        if (profile.host, profile.port) != (self._profile.host, self._profile.port):
            raise ValueError('Paper endpoint changed during snapshot recovery.')
        self._binding()
        old = self.ib
        old.disconnect()
        if self._native_open_order:
            old.wrapper.openOrder = self._native_open_order
        old.errorEvent -= self._submission_error
        old.orderStatusEvent -= self._submission_status
        old.openOrderEvent -= self._submission_open_order
        # Keep the qualified contract identities and submission journal bindings,
        # including sent refs. No price, fee or account cache crosses connections.
        # Undelivered misses count against this cycle even after reconnecting.
        self._quote_evidence.clear()
        self._quote_failures.clear()
        self._detail_cache.clear()
        self._rule_cache.clear()
        self._rule_tasks.clear()
        self._last_snapshot = None
        self._connect()

    def _thread(self):
        if threading.get_ident() != self._owner:
            raise RuntimeError('Paper broker may only be used on its owner thread')
        if self._closed:
            raise RuntimeError('Paper broker is closed')

    def _binding(self):
        conn = self.web.get_db_connection()
        try:
            row = conn.execute('SELECT connection_profile FROM ib_accounts WHERE account_id=?', (self.account,)).fetchone()
            if not row or row[0] != 'paper':
                raise ValueError('Paper account must already be bound to persisted paper profile')
        finally:
            conn.close()

    def _identity(self):
        self._thread()
        if self._submission_record_error:
            raise ValueError('Submission diagnostics could not be persisted; reconciliation is required')
        self._binding()
        if not self.ib.isConnected() or set(self.ib.managedAccounts()) != {self.account}:
            raise ValueError('Broker managed account does not match exact configured paper account')

    def _permission(self):
        self._identity()
        if not self.allowed or os.getenv('IB_PAPER_TRADING_ALLOWED', '').strip().lower() != 'true':
            raise ValueError('Paper trading is disabled; restart with explicit environment permission')

    def set_submission_recorder(self, sink, orders):
        self._submission_sink = sink
        for item in orders:
            if (item['account'] == self.account and item['client_id'] == self.client_id
                    and item.get('order_id') is not None):
                self._submission_ids[item['order_id']] = item

    def _record_submission(self, ref, kind, data):
        if self._submission_sink:
            try: self._submission_sink(ref, kind, data)
            except Exception as exc:
                # eventkit reports callback errors instead of propagating them.
                # Retain this latch so the next owner-thread guard stops dispatch.
                self._submission_record_error = diagnostic_value(exc)
                raise

    def _submission_error(self, order_id, code, message, contract=None, *args):
        intent = self._submission_ids.get(order_id)
        if not intent or (contract is not None and contract.conId != intent['conid']): return
        self._record_submission(intent['ref'], 'error', dict(order_id=order_id,
            code=diagnostic_value(code), message=diagnostic_value(message)))
        if code in TWS_REJECTION_CODES: self._submission_rejections.add(intent['ref'])

    def _submission_trade(self, trade, kind):
        intent = self._submission_ids.get(trade.order.orderId)
        if not intent: return
        item = self._order(trade)
        if (item and all(str(item.get(k)) == str(intent[k]) for k in
                         ('ref', 'account', 'client_id', 'conid', 'symbol', 'side'))
                and item['quantity'] == intent['quantity'] and item['limit_price'] == intent['limit_price']):
            self._submission_callbacks.add(intent['ref'])
            self._record_submission(intent['ref'], kind, item['broker_details'])

    def _submission_status(self, trade): self._submission_trade(trade, 'status')
    def _submission_open_order(self, trade): self._submission_trade(trade, 'open_order')

    def _raw_submission_open_order(self, order_id, contract, order, state):
        capture = getattr(self, '_open_snapshot', None)
        if capture is not None and not order.whatIf:
            try:
                # The SDK reuses existing Trades without refreshing their status,
                # transmit flag or several identity fields. Keep the actual query
                # callback, before the SDK can merge it into its local cache.
                raw = self._order(SimpleNamespace(order=order, contract=contract, orderState=state,
                    orderStatus=SimpleNamespace(status=state.status, filled=0, permId=order.permId, whyHeld=None)))
                if raw:
                    raw['order_id'] = order_id
                    raw['broker_details']['order_id'] = order_id
                    raw['callback_observed'] = True
                    capture['orders'][tuple(raw[k] for k in OPEN_ORDER_IDENTITY)] = raw
            except Exception as exc:
                capture['error'] = diagnostic_value(exc)
        self._native_open_order(order_id, contract, order, state)
        intent = self._submission_ids.get(order_id)
        if (intent and order.account == intent['account'] and order.clientId == intent['client_id']
                and contract.conId == intent['conid'] and order.orderRef == intent['ref']):
            self._record_submission(intent['ref'], 'warning', dict(order_id=order_id,
                status=diagnostic_value(state.status), warning=diagnostic_value(state.warningText)))

    @staticmethod
    def _submission_details(trade):
        o, s = trade.order, trade.orderStatus
        return dict(order_id=o.orderId, perm_id=o.permId or s.permId,
            status=s.status, transmit=bool(o.transmit), what_if=bool(o.whatIf),
            why_held=diagnostic_value(getattr(s, 'whyHeld', None)),
            warning=diagnostic_value(getattr(getattr(trade, 'orderState', None), 'warningText', None)),
            advanced_error=diagnostic_value(getattr(trade, 'advancedError', None)),
            log=[dict(time=diagnostic_value(entry.time), status=diagnostic_value(entry.status),
                      code=diagnostic_value(entry.errorCode), message=diagnostic_value(entry.message))
                 for entry in getattr(trade, 'log', [])[-50:]])

    @staticmethod
    def _contract(c):
        conid = int(c.conId)
        if conid <= 0:
            raise ValueError('Broker contract has no conid')
        return dict(conid=conid, symbol=c.symbol, currency=c.currency, sec_type=c.secType)

    def _order(self, trade, *, completed=False):
        o, s, c = trade.order, trade.orderStatus, trade.contract
        if not o.account:
            raise ValueError('Broker order account evidence missing')
        if o.account != self.account:
            return None
        quantity, filled = number(o.totalQuantity, field="order quantity"), number(s.filled, field="filled quantity")
        if completed and s.status == 'Filled' and quantity == 0:
            # TWS can return zero totalQuantity after a complete fill. Only the
            # completed callback's explicit filledQuantity can supply that total;
            # identity, execution witnesses and the durable intent are still
            # checked by reconciliation. Never infer an original partial order.
            try: quantity = number(o.filledQuantity, positive=True, field="completed order quantity")
            except (ValueError, TypeError, OverflowError):
                raise ValueError('Fully completed order lacks valid filled quantity') from None
            filled = max(filled, quantity)
        # Native status.filled is authoritative; trade.fills may repeat executions.
        # completedOrder omits both API IDs; native Order defaults are zero.
        # Zero remains a genuine identity on open-order callbacks (client 0).
        return dict(ref=o.orderRef, account=o.account, client_id=None if completed and o.clientId == 0 else o.clientId,
                    conid=int(c.conId), symbol=c.symbol, side=o.action,
                    quantity=quantity, filled=filled, status=s.status,
                    outside_rth=bool(o.outsideRth),
                    perm_id=o.permId or s.permId, order_id=None if completed and o.orderId == 0 else o.orderId,
                    identity_source='completed' if completed else 'api',
                    broker_details=self._submission_details(trade),
                    rejection_reported=o.orderRef in getattr(self, '_submission_rejections', set()),
                    callback_observed=o.orderRef in getattr(self, '_submission_callbacks', set()),
                    limit_price=number(o.lmtPrice, field="order limit price") if o.orderType == 'LMT' else None)

    @sm.timed('tws.account', 'paper-execution')
    def snapshot(self):
        self._thread()
        if not self.ib.isConnected():
            raise ConnectionError('TWS disconnected before the broker snapshot.')
        read_started_at = utcnow().isoformat()
        self._identity()
        self.ib.client.cancelPositions()
        try:
            positions = _snapshot_read('positions', self.ib.reqPositions)  # waits for positionEnd, never cached positions()
        finally:
            self.ib.client.cancelPositions()
        if positions is None:
            raise ValueError('Position completion missing')
        values = _snapshot_read('account balances', _fresh_usd_balances, self.ib, self.account)
        normalized = {}
        for p in positions:
            if p.account != self.account:
                continue
            c = p.contract
            item = self._contract(c)
            item['quantity'] = number(p.position, field="position quantity")
            item['avg_cost'] = number(p.avgCost, field="average position cost")
            if str(c.conId) in normalized:
                raise ValueError('Ambiguous duplicate position contract')
            normalized[str(c.conId)] = item
            self._contracts[int(c.conId)] = c
        orders = {}
        # Completed callbacks also enter ib.trades(), including on connect. Use
        # the completed response as their authoritative source so its omitted
        # IDs cannot return disguised as an API client-0/order-0 observation.
        terminal = {'Filled', 'Cancelled', 'ApiCancelled', 'Inactive'}
        evidence = [(t, False, 'local_cache') for t in self.ib.trades()
                    if t.orderStatus.status not in terminal or
                    (t.order.orderId in self._submission_ids and t.order.orderRef == self._submission_ids[t.order.orderId]['ref'])]
        capture = dict(orders={}, error=None)
        self._open_snapshot = capture
        try:
            open_orders = _snapshot_read('open orders', self.ib.reqAllOpenOrders)
        finally:
            self._open_snapshot = None
        if capture['error']:
            raise ValueError('Invalid fresh open-order callback: ' + capture['error'])
        evidence += [(t, False, 'api') for t in open_orders]
        evidence += [(t, True, 'completed') for t in _snapshot_read('completed orders', self.ib.reqCompletedOrders, False)]
        for trade, completed, source in evidence:
            item = self._order(trade, completed=completed)
            if item:
                if source == 'api':
                    raw = capture['orders'].get(tuple(item[k] for k in OPEN_ORDER_IDENTITY))
                    if raw:
                        cached_details = item['broker_details']
                        raw = dict(raw, broker_details=dict(raw['broker_details']))
                        raw['filled'] = max(raw['filled'], item['filled'])
                        # SDK history remains diagnostic, never terminal proof.
                        raw['broker_details'].update(log=cached_details['log'],
                            advanced_error=cached_details['advanced_error'])
                        item = raw
                    elif item['status'] in terminal:
                        # Merely returning an SDK-cancelled Trade from an open
                        # query is not fresh cancellation/rejection confirmation.
                        source = 'local_cache'
                item['identity_source'] = source
                key = ((item['account'], 'perm', item['perm_id'], item['ref']) if item['perm_id'] else
                       (item['account'], 'api', item['client_id'], item['order_id'], item['ref']))
                previous = orders.get(key)
                if previous:
                    for field in ('client_id', 'order_id', 'conid', 'side', 'quantity', 'limit_price', 'outside_rth'):
                        if previous[field] is not None and item[field] is not None and previous[field] != item[field]:
                            raise ValueError('Conflicting broker order identity or financial evidence')
                    for field in ('client_id', 'order_id'):
                        if item[field] is None: item[field] = previous[field]
                    item['filled'] = max(previous['filled'], item['filled'])
                orders[key] = item
        fills = {}
        from ib_insync import ExecutionFilter
        # Cached fills retain the first callback. Prefer the completed query's
        # newer observation, but never downgrade a known clock to an unknown one.
        cached = list(self.ib.fills())
        executions = _snapshot_read('executions', self.ib.reqExecutions, ExecutionFilter(acctCode=self.account))
        for index, f in enumerate([*cached, *executions]):
            e = f.execution
            if e.acctNumber != self.account:
                continue
            if not e.execId:
                raise ValueError('Execution identity is missing')
            commission = None
            report = f.commissionReport
            if report and report.execId == e.execId and report.currency == 'USD':
                try:
                    commission = number(report.commission, field="execution commission")
                    if commission < 0: commission = None
                except (ValueError, TypeError):
                    pass
            execution_time = getattr(e, 'time', None)
            if not execution_time or execution_time.utcoffset() is None or execution_time.year < 2000:
                # ib_insync uses callback receipt time for live Fill.time. It
                # cannot prove the trading date when Execution.time is absent.
                execution_time = None
            item = dict(exec_id=e.execId, ref=e.orderRef, account=e.acctNumber,
                confirmed_sale=(index >= len(cached) and e.side == 'SLD' and f.contract.currency == 'USD'
                                and f.contract.secType == 'STK' and execution_time is not None
                                and bool(e.permId)),
                client_id=e.clientId, perm_id=e.permId, conid=int(f.contract.conId), quantity=number(e.shares, field="execution shares"),
                cum_qty=number(e.cumQty, field="cumulative execution shares"), price=number(e.price, positive=True, field="execution price"), commission=commission,
                time=(execution_time.astimezone(timezone.utc).isoformat() if execution_time and execution_time.utcoffset() is not None else None),
                time_evidence=getattr(e, '_paper_time_evidence', None))
            if item['time_evidence'] and item['time_evidence'].get('normalized') != item['time']:
                raise ValueError('Execution timestamp differs from its raw clock evidence')
            previous = fills.get(e.execId)
            if previous:
                if (any(item[k] != previous[k] for k in ('ref', 'account', 'client_id', 'conid', 'quantity', 'cum_qty', 'price'))
                        or (item['perm_id'] not in (None, 0) and previous['perm_id'] not in (None, 0)
                            and item['perm_id'] != previous['perm_id'])):
                    raise ValueError('Conflicting execution identity or financial evidence')
                if item['time'] is None and previous['time'] is not None:
                    item.update(time=previous['time'], time_evidence=previous['time_evidence'])
                if item['commission'] is None: item['commission'] = previous['commission']
                if item['perm_id'] in (None, 0): item['perm_id'] = previous['perm_id']
            fills[e.execId] = item
        # Completed-order callbacks omit orderStatus.filled in ib_insync. Recover
        # cumulative execution evidence once by identity, never sum callback copies.
        for item in orders.values():
            matched = [f['cum_qty'] for f in fills.values() if f['ref'] and
                       all(f[k] == item[k] for k in ('account', 'ref', 'conid')) and
                       (f['client_id'] == item['client_id'] or
                        item['client_id'] is None and item['identity_source'] == 'completed' and
                        item['perm_id'] and f['perm_id'] == item['perm_id'])]
            item['filled'] = max([item['filled'], *matched])
            if item['status'] == 'Filled':
                item['filled'] = max(item['filled'], item['quantity'])
        self._identity()
        self._last_snapshot = dict(account=self.account, nav=values['NetLiquidation'], cash=values['CashBalance'],
            settled_cash=values['SettledCash'], available_funds=values['AvailableFunds'],
            positions=normalized, orders=list(orders.values()), fills=list(fills.values()),
            read_started_at=read_started_at, observed_at=utcnow().isoformat())
        return self._last_snapshot

    def _fingerprint(self, conn):
        # Caller holds one SQLite read transaction. The normal read selects the
        # current version, including v2. decision_only=True selects legacy-only
        # history, so cannot represent this executor's current allocation inputs.
        decisions = self.web.list_analysis_symbols(conn)
        data = {'decisions': decisions, 'settings': self.web.get_general_configuration(conn)}
        ids = sorted({int(item['analysis_version_id']) for item in decisions})
        if ids:
            placeholders = ','.join('?' for _ in ids)
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            # Explicit small projections exclude raw responses, evidence packs,
            # pass artifacts and all unselected history. Hash KV text as well as
            # scores, and pending external weights even before overlay rebuild.
            projections = {
                'analysis_version_key_variables': ('id', 'analysis_version_id', 'variable_text',
                    'variable_type', 'driver_category', 'confidence', 'importance'),
                'analysis_external_scenarios': ('id', 'analysis_version_id', 'external_weight', 'scenarios_json'),
                'analysis_final_scenario_overlays': ('analysis_version_id', 'bakingmoney_weight',
                    'external_total_weight', 'final_scenarios_json', 'expected_price', 'expected_cagr', 'upside', 'is_stale'),
            }
            for table, wanted in projections.items():
                if table not in tables:
                    continue
                columns = {r[1] for r in conn.execute('PRAGMA table_info("' + table + '")')}
                projection = ','.join('"' + name + '"' for name in wanted if name in columns)
                rows = [list(r) for r in conn.execute(
                    'SELECT ' + projection + ' FROM "' + table + '" WHERE analysis_version_id IN (' + placeholders + ')', ids)]
                data[table] = sorted(rows, key=lambda row: json.dumps(row, default=str))
        return hashlib.sha256(json.dumps(data, sort_keys=True, default=str, separators=(',', ':')).encode()).hexdigest()

    def fingerprint(self):
        self._thread()
        conn = self.web.get_db_connection()
        try:
            conn.execute('BEGIN')
            return self._fingerprint(conn)
        finally:
            conn.close()

    def _selected_contract(self, row, snapshot):
        if snapshot.get('account') != self.account:
            raise ValueError('Quote snapshot account mismatch')
        symbol = row.get('symbol') or (row.get('execution_contract') or {}).get('symbol')
        owned = [p for p in snapshot['positions'].values() if p['symbol'] == symbol and p['quantity'] != 0]
        if len(owned) > 1:
            raise ValueError('Multiple owned contracts for symbol')
        supplied = row.get('execution_contract') or {}
        if owned:
            conid = int(owned[0]['conid'])
            if supplied.get('conid') and int(supplied['conid']) != conid:
                raise ValueError('Owned contract mismatch')
        else:
            conid = int(supplied.get('conid') or 0)
        c = self._contracts.get(conid)
        if not c or (symbol and c.symbol != symbol) or c.secType != 'STK' or c.currency != 'USD':
            raise ValueError('Exact qualified USD stock contract unavailable')
        return c

    @contextmanager
    def preparation(self, progress):
        self._identity()
        if self._preparation is not None:
            raise RuntimeError('Nested paper preparations are not supported')
        self._preparation = progress
        self._detail_cache, self._rule_cache, self._rule_tasks = {}, {}, {}
        self._quote_evidence.clear()
        self._quote_failures.clear()
        self._pending_quote_misses.clear()
        self._quote_age_limit = progress.max_quote_age_seconds
        # Execution follows preparation on this same dedicated owner.
        if progress.quote_timeout_seconds is not None:
            self.QUOTE_TIMEOUT_SECONDS = progress.quote_timeout_seconds
        try:
            yield
        finally:
            self._preparation = None
            self._detail_cache, self._rule_cache, self._rule_tasks = {}, {}, {}

    def _check_preparation(self):
        if self._refresh_cancelled(): raise PreparationCancelled('Quote refresh superseded by a newer control.')
        if self._preparation is not None: self._preparation.check()

    def _details(self, c):
        self._check_preparation()
        if self._preparation is not None and c.conId in self._detail_cache:
            self._preparation.count('detail_cache_hits')
            return self._detail_cache[c.conId]
        if self._preparation is not None: self._preparation.count('contract_detail_requests')
        details = self.ib.reqContractDetails(c)
        if len(details) != 1 or int(details[0].contract.conId) != c.conId:
            raise ValueError('Ambiguous/missing contract details')
        self._check_preparation()
        if self._preparation is not None: self._detail_cache[c.conId] = details[0]
        return details[0]

    @staticmethod
    def _rule_id(details):
        exchanges = details.validExchanges.split(',')
        rules = details.marketRuleIds.split(',')
        if 'SMART' not in exchanges or len(exchanges) != len(rules):
            raise ValueError('SMART market rule unavailable')
        rule = rules[exchanges.index('SMART')]
        if not rule or int(rule) <= 0:
            raise ValueError('Market increment rule unavailable')
        return int(rule)

    @staticmethod
    def _increment(increments, price):
        if not increments: raise ValueError('Market increment rule unavailable')
        eligible = [r for r in increments if number(r.lowEdge, field="market-rule price boundary") <= price]
        if not eligible:
            raise ValueError('Market increment unavailable at this price')
        return number(max(eligible, key=lambda r: float(r.lowEdge)).increment, positive=True, field="minimum price increment")

    def _tick(self, details, price):
        self._check_preparation()
        rule = self._rule_id(details)
        if (self._preparation is not None or self._quote_wave) and rule in self._rule_cache:
            increments = self._rule_cache[rule]
            if self._preparation is not None: self._preparation.count('rule_cache_hits')
        else:
            if self._preparation is not None: self._preparation.count('market_rule_requests')
            increments = self.ib.reqMarketRule(rule)
            self._check_preparation()
            if self._preparation is not None and increments: self._rule_cache[rule] = increments
        return self._increment(increments, price)

    async def _load_rule_async(self, details):
        rule = self._rule_id(details)
        if rule not in self._rule_cache:
            if rule not in self._rule_tasks:
                if self._preparation is not None: self._preparation.count('market_rule_requests')
                self._rule_tasks[rule] = asyncio.ensure_future(self.ib.reqMarketRuleAsync(rule))
            # ib_insync keys this response by rule ID; never launch two requests for that ID.
            task = self._rule_tasks[rule]
            try:
                with sm.span('tws.contracts', 'paper-execution'):
                    increments = await asyncio.shield(task)
                if not increments: raise ValueError('Market increment rule unavailable')
            except Exception:
                if self._rule_tasks.get(rule) is task: self._rule_tasks.pop(rule, None)
                raise
            self._rule_cache[rule] = increments
        else:
            if self._preparation is not None: self._preparation.count('rule_cache_hits')
        return self._rule_cache[rule]

    @contextmanager
    def _quote_stream(self, c):
        # A new contract object gives ib_insync a request-local ticker. Reusing
        # its cached ticker suppresses freshly received unchanged price/size.
        from ib_insync import Contract, util
        c = Contract.create(**util.dataclassAsDict(c))
        sides, failures = {}, []
        updated = asyncio.Event()
        ticker = request_id = None
        def rejected(req_id, code, message, contract):
            if request_id is not None and req_id == request_id and code in {321, 354, 2186, 10089, 10167, 10168, 10189}:
                failures.append((code, str(message)))
                updated.set()
        def observe(tickers):
            if ticker is None: return
            for t in tickers:
                if t is not ticker: continue
                if t.marketDataType == 1:
                    for tick in t.ticks:
                        if tick.tickType not in (1, 2): continue
                        side = 'bid' if tick.tickType == 1 else 'ask'
                        when = tick.time
                        if not when or when.utcoffset() is None or not 0 <= (utcnow()-when).total_seconds() <= 10:
                            sides.pop(side, None)
                            continue
                        try:
                            if number(tick.size, field="quote size") <= 0:
                                sides.pop(side, None)
                                continue
                            sides[side] = (number(tick.price, positive=True, field="bid/ask price"), when)
                        except (ValueError, TypeError):
                            sides.pop(side, None)
                            continue
                updated.set()
        self._quote_evidence.pop(c.conId, None)
        self.ib.pendingTickersEvent += observe
        self.ib.errorEvent += rejected
        try:
            self.ib.reqMarketDataType(1)
            ticker = self.ib.reqMktData(c, '', False, False)
            if self._preparation is not None: self._preparation.count('quote_requests')
            request_id = self.ib.wrapper.ticker2ReqId['mktData'][ticker]
            yield SimpleNamespace(ticker=ticker, sides=sides, failures=failures, updated=updated)
        finally:
            self.ib.pendingTickersEvent -= observe
            self.ib.errorEvent -= rejected
            if ticker is not None:
                try:
                    self.ib.cancelMktData(c)
                finally:
                    # These ticker/contract objects are private to this request.
                    # Do not accumulate cancelled subscriptions on the long-lived IB.
                    getattr(self.ib.wrapper, 'tickers', {}).pop(id(c), None)
                    getattr(self.ib.wrapper, 'reqId2Ticker', {}).pop(request_id, None)
                    getattr(self.ib.wrapper, 'pendingTickers', set()).discard(ticker)

    @staticmethod
    def _quote_ready(stream):
        if stream.failures:
            code, message = stream.failures[0]
            raise ValueError(f'IBKR market data error {code}: {message}')
        return len(stream.sides) == 2 and getattr(stream.ticker, 'halted', None) in (0, 1, 2)

    def _session_fields(self, details, trading_session):
        if trading_session not in {'auto', 'regular', 'extended'}: raise ValueError('Unknown paper trading session')
        now = utcnow()
        regular = session_window(details.liquidHours, details.timeZoneId, now)
        if trading_session == 'auto':
            selected = automatic_session(details.liquidHours, getattr(details, 'tradingHours', ''), details.timeZoneId, now)
            if selected is None: raise ValueError('Broker-reported trading session is closed or unavailable')
            trading_session, window = selected
        else:
            window = (regular if trading_session == 'regular' else
                      session_window(getattr(details, 'tradingHours', ''), details.timeZoneId, now, extended=True))
        return dict(trading_session=trading_session, regular_hours=regular is not None,
                    session_allowed=window is not None, session_start=window[0].isoformat() if window else None,
                    session_end=window[1].isoformat() if window else None)

    def _quote_result(self, c, details, stream, tick=None, trading_session='regular', requested=None):
        self._quote_ready(stream)
        if len(stream.sides) != 2 or stream.ticker.marketDataType != 1:
            missing = ','.join(side for side in ('bid', 'ask') if side not in stream.sides) or 'none'
            message = ('Fresh real-time bid/ask receipt evidence unavailable'
                       f' (missing sides: {missing}; market data type: {stream.ticker.marketDataType})')
            if (stream.ticker.marketDataType == 1 and getattr(stream.ticker, 'halted', None) not in (1, 2)
                    and requested and requested.get('session_allowed')
                    and requested == self._session_fields(details, trading_session)):
                raise MissingQuote(message, int(c.conId), requested, failed_at=utcnow())
            raise ValueError(message)
        if getattr(stream.ticker, 'halted', None) != 0:
            raise ValueError('Halt status unknown or halted')
        bid, ask = stream.sides['bid'][0], stream.sides['ask'][0]
        observed = min(stream.sides['bid'][1], stream.sides['ask'][1])
        if ask < bid or not 0 <= (utcnow()-observed).total_seconds() <= 10:
            raise ValueError('Crossed/stale bid/ask')
        result = self._contract(c)
        result.update(bid=bid, ask=ask, observed_at=observed.astimezone(timezone.utc).isoformat(),
            live=True, halted=False,
            min_tick=self._tick(details, max(bid, ask)) if tick is None else tick)
        result.update(self._session_fields(details, trading_session))
        self._quote_evidence[c.conId] = result.copy()
        sm.first_quote()
        sm.count('fresh_quotes', 1)
        return result

    @sm.timed('tws.quotes', 'paper-execution')
    def quote(self, row, snapshot, *, trading_session='regular', fresh=False):
        self._identity()
        c = self._selected_contract(row, snapshot)
        self._check_preparation()
        key = (c.conId, trading_session)
        missed = self._pending_quote_misses.pop(key, None)
        if missed is not None:
            raise missed
        details = self._details(c)
        fields = self._session_fields(details, trading_session)
        if fresh:
            self._quote_failures.pop(key, None)
            self._quote_evidence.pop(c.conId, None)
        cached = self._quote_evidence.get(c.conId)
        failure = self._quote_failures.get(key)
        if failure and 0 <= time.monotonic() - failure[0] <= self.QUOTE_TIMEOUT_SECONDS:
            raise ValueError(failure[1])
        if (cached and cached['live'] and not cached['halted']
                and cached.get('trading_session', 'regular') == fields['trading_session']):
            age = (utcnow()-datetime.fromisoformat(cached['observed_at'])).total_seconds()
            if 0 <= age <= self._quote_age_limit:
                if self._preparation is not None: self._preparation.count('quote_cache_hits')
                result = cached.copy()
                result.update(fields)
                self._quote_evidence[c.conId] = result.copy()
                return result
        with self._quote_stream(c) as stream:
            for _ in range(math.ceil(self.QUOTE_TIMEOUT_SECONDS * 4)):
                self._check_preparation()
                self.ib.sleep(.25)
                if self._quote_ready(stream): break
            self._check_preparation()
            return self._quote_result(c, details, stream, trading_session=trading_session, requested=fields)

    def refresh_quotes(self, rows, snapshot, *, trading_session='regular', max_quote_age_seconds=10,
                       cancelled=lambda:False):
        """Refresh one bounded lookahead wave; orders/what-if stay serialized."""
        self._identity()
        self._quote_age_limit = min(10, max_quote_age_seconds)
        previous = self._refresh_cancelled
        previous_wave = self._quote_wave
        self._refresh_cancelled = cancelled
        self._quote_wave = True
        async def collect(row):
            c = None
            try:
                self._check_preparation()
                c = self._selected_contract(row, snapshot)
                # The previous wave may have filled the last order slot before
                # this row was checked. Only the engine can authorise a retry.
                if (c.conId, trading_session) in self._pending_quote_misses:
                    return
                details = self._detail_cache.get(c.conId) if self._preparation is not None else None
                if details is None:
                    result = await asyncio.wait_for(self.ib.reqContractDetailsAsync(c), 15)
                    if len(result) != 1 or result[0].contract.conId != c.conId:
                        raise ValueError('Ambiguous/missing contract details')
                    details = result[0]
                # Preview and Execute share this owner. An unchanged, live
                # receipt remains evidence only for the configured quote age
                # and the exact broker-reported session window. Never redate it.
                fields = self._session_fields(details, trading_session)
                cached = self._quote_evidence.get(c.conId)
                if (cached and cached['live'] and not cached['halted']
                        and all(cached.get(k) == fields.get(k) for k in ('trading_session', 'session_start', 'session_end'))
                        and 0 <= (utcnow()-datetime.fromisoformat(cached['observed_at'])).total_seconds() <= self._quote_age_limit):
                    self._quote_evidence[c.conId] = {**cached, **fields}
                    return
                self._quote_failures.pop((c.conId, trading_session), None)
                await self._quote_async(row, snapshot, details, trading_session)
            except PreparationCancelled:
                raise
            except Exception as exc:
                if c is not None:
                    self._quote_evidence.pop(c.conId, None)
                    key = (c.conId, trading_session)
                    if isinstance(exc, MissingQuote):
                        self._pending_quote_misses[key] = exc.with_traceback(None)
                    else:
                        self._quote_failures[key] = (time.monotonic(), str(exc))
        async def run_wave():
            tasks = [asyncio.create_task(collect(r)) for r in rows[:self.PREPARATION_CONCURRENCY]
                     if not r.get('execution_blocked_reason')]
            try:
                pending = set(tasks)
                while pending:
                    self._check_preparation()
                    done, pending = await asyncio.wait(pending, timeout=.05, return_when=asyncio.FIRST_COMPLETED)
                    for task in done: task.result()
                self._check_preparation()
            finally:
                for task in tasks:
                    if not task.done(): task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                for task in self._rule_tasks.values():
                    if not task.done(): task.cancel()
                await asyncio.gather(*self._rule_tasks.values(), return_exceptions=True)
                self._rule_tasks.clear()
        try:
            from ib_insync.util import run
            run(run_wave())
        finally:
            self._refresh_cancelled = previous
            self._quote_wave = previous_wave

    @sm.timed_async('tws.quotes', 'paper-execution')
    async def _quote_async(self, row, snapshot, details, trading_session='regular'):
        self._identity()
        c = self._selected_contract(row, snapshot)
        requested = self._session_fields(details, trading_session)
        with self._quote_stream(c) as stream:
            deadline = asyncio.get_running_loop().time() + self.QUOTE_TIMEOUT_SECONDS
            while not self._quote_ready(stream):
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0: break
                stream.updated.clear()
                try: await asyncio.wait_for(stream.updated.wait(), remaining)
                except asyncio.TimeoutError: break
            if len(stream.sides) != 2 or stream.ticker.marketDataType != 1 or stream.ticker.halted != 0:
                return self._quote_result(c, details, stream, trading_session=trading_session, requested=requested)
            await self._load_rule_async(details)
            # The quote may change during that await. Select its increment only
            # from the final sides; _tick now uses the completed rule cache.
            return self._quote_result(c, details, stream, trading_session=trading_session, requested=requested)

    async def _plan_quote(self, row, snapshot, detail, trading_session, semaphore):
        """Recover missing inputs before allocation. Backoff never holds a stream slot."""
        progress, symbol = self._preparation, row['symbol']
        binding = None
        try:
            for attempt in range(progress.quote_retries + 1):
                try:
                    async with semaphore:
                        progress.check()
                        if binding:
                            fields = self._session_fields(detail, trading_session)
                            if not fields['session_allowed'] or quote_binding(dict(fields, conid=detail.contract.conId)) != binding:
                                raise ValueError('Quote retry session or contract changed during preparation.')
                        result = await self._quote_async(row, snapshot, detail, trading_session)
                        if binding and (not result['session_allowed'] or quote_binding(result) != binding):
                            self._quote_evidence.pop(detail.contract.conId, None)
                            raise ValueError('Quote retry session or contract changed during preparation.')
                        return result
                except MissingQuote as exc:
                    if binding and exc.binding != binding:
                        raise ValueError('Quote retry session or contract changed during preparation.') from exc
                    if attempt >= progress.quote_retries:
                        raise ValueError(quote_exhausted(exc, attempt)) from exc
                    binding = exc.binding
                    progress.waiting(symbol, attempt + 1, str(exc))
                await asyncio.sleep(progress.quote_retry_seconds)
        finally:
            progress.quote_waits.pop(symbol, None)

    async def _collect_universe(self, symbols, snapshot, selections, trading_session='regular'):
        progress = self._preparation
        progress.begin('market_data', len(symbols))
        quotes, contracts, blocked = {}, {}, {}
        semaphore = asyncio.Semaphore(self.PREPARATION_CONCURRENCY)
        from ib_insync import Stock, Contract
        async def qualify(symbol):
            async with semaphore:
                progress.check()
                owned = [p for p in snapshot['positions'].values() if p['symbol'] == symbol and p['quantity'] != 0]
                if len(owned) > 1: raise ValueError('Multiple owned contracts for symbol')
                if owned:
                    requested = self._contracts.get(int(owned[0]['conid']))
                    if requested is None: raise ValueError('Owned contract missing; no symbol fallback')
                else:
                    key = (selections.get(symbol) or {}).get('contract_key', '')
                    requested = (Contract(conId=int(key.split(':')[1]), exchange='SMART')
                                 if key.startswith('conid:') else Stock(symbol, 'SMART', 'USD'))
                expected = requested.conId
                progress.count('contract_detail_requests')
                with sm.span('tws.contracts', 'paper-execution'):
                    details = await asyncio.wait_for(self.ib.reqContractDetailsAsync(requested), 15)
                progress.check()
                if len(details) != 1: raise ValueError('Contract qualification ambiguous/unavailable')
                detail = details[0]; c = detail.contract
                if (c.symbol != symbol or c.secType != 'STK' or c.currency != 'USD'
                        or c.conId <= 0 or (expected and c.conId != expected)):
                    raise ValueError('Qualified contract identity mismatch')
                c.exchange = 'SMART'
                self._contracts[c.conId] = c
                self._detail_cache[c.conId] = detail
                contracts[symbol] = self._contract(c)
                return detail

        async def collect(symbol):
            try:
                detail = await qualify(symbol)
                row = dict(symbol=symbol, execution_contract=contracts[symbol])
                quotes[symbol] = await self._plan_quote(row, snapshot, detail, trading_session, semaphore)
            except PreparationCancelled:
                raise
            except Exception as exc:
                blocked[symbol] = str(exc)
            progress.advance(symbol)
        tasks = [asyncio.create_task(collect(symbol)) for symbol in symbols]
        pending = set(tasks)
        try:
            while pending:
                progress.check()
                done, pending = await asyncio.wait(pending, timeout=.05, return_when=asyncio.FIRST_COMPLETED)
                for task in done: task.result()
            progress.check()
            return quotes, contracts, blocked
        finally:
            for task in tasks:
                if not task.done(): task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            rule_tasks = list(self._rule_tasks.values())
            for task in rule_tasks:
                if not task.done(): task.cancel()
            if rule_tasks: await asyncio.gather(*rule_tasks, return_exceptions=True)

    def publish_portfolio(self, snapshot):
        self._thread()
        self._identity()
        if snapshot.get('account') != self.account:
            raise ValueError('Portfolio account mismatch')
        portfolio_refresh.publish_paper_portfolio(self.web, snapshot)

    @sm.timed('plan.calculate', 'paper-execution')
    def plan(self, snapshot, *, trading_session='regular'):
        if self._preparation is None:
            with self.preparation(Preparation()):
                return self.plan(snapshot, trading_session=trading_session)
        self._identity()
        if snapshot.get('account') != self.account:
            raise ValueError('Plan account mismatch')
        when = datetime.fromisoformat(snapshot['observed_at'])
        if not 0 <= (utcnow()-when).total_seconds() <= 15:
            raise ValueError('Fresh snapshot required for plan')
        conn = self.web.get_db_connection()
        try:
            conn.execute('BEGIN')
            analyses = self.web.list_analysis_symbols(conn)
            before = self._fingerprint(conn)
            selections = action_plan_prices.load_contract_selections(conn, self.account)
            cash_symbols = cash_management.configured_symbols(
                self.web.get_general_configuration(conn).get('action_plan_settings', {}))
        finally:
            conn.close()
        symbols = sorted({a['symbol'] for a in analyses} | {p['symbol'] for p in snapshot['positions'].values()} | set(cash_symbols))
        from ib_insync.util import run
        sm.count('contracts', len(symbols))
        quotes, contracts, blocked = run(self._collect_universe(symbols, snapshot, selections, trading_session))
        sm.count('quotes_received', len(quotes))
        sm.count('blocked_contracts', len(blocked))
        self._check_preparation()
        self._preparation.begin('allocation_model')
        positions = []
        for p in snapshot['positions'].values():
            if p['quantity'] == 0:
                continue
            q = quotes.get(p['symbol'])
            price = (q['bid']+q['ask'])/2 if q else None
            positions.append(dict(symbol=p['symbol'], position=p['quantity'], avgCost=p.get('avg_cost'),
                currency=p['currency'], contract_key='conid:'+str(p['conid']), price=price,
                marketValue=price*p['quantity'] if price else None, price_source='live_bid_ask' if q else None,
                market_observed_at=q['observed_at'] if q else None, price_status='tws_received' if q else 'unavailable'))
        if len({p['symbol'] for p in positions}) != len(positions):
            raise ValueError('Cannot persist multiple owned contracts under one symbol')
        conn = self.web.get_db_connection()
        try:
            conn.execute('BEGIN IMMEDIATE')
            self._check_preparation()
            if self._fingerprint(conn) != before:
                raise ValueError('Analysis/settings changed while refreshing paper plan')
            self._binding()
            saved_summary = self.web.load_portfolio_summary_cache(conn, self.account)
            read_started_at = snapshot.get('read_started_at')
            if (saved_summary and (not read_started_at or portfolio_refresh.cache_is_newer(saved_summary, read_started_at))
                    and not portfolio_refresh.paper_portfolio_matches(saved_summary, self.web.load_positions_cache(conn, self.account), snapshot)):
                raise ValueError('The portfolio changed while preparing this plan. Preview again.')
            self.web.save_positions_cache(conn, positions, account_id=self.account, commit=False, reconcile_legacy=False)
            self.web.save_portfolio_summary_cache(conn, dict(account_id=self.account, base_currency='USD',
                net_liquidation=snapshot['nav'], total_cash_value=snapshot['cash'], actual_cash=snapshot['cash'],
                settled_cash=snapshot['settled_cash'], available_funds=snapshot['available_funds'],
                ledger_cash_usd=snapshot['cash']), account_id=self.account, commit=False, reconcile_legacy=False)
            for symbol, c in contracts.items():
                action_plan_prices.save_contract_selection(conn,self.account,symbol,'conid:'+str(c['conid']),c['sec_type'],c['currency'],utcnow().isoformat())
            for symbol, q in quotes.items():
                proof = dict(q, contract_key='conid:'+str(q['conid']), price=(q['bid']+q['ask'])/2,
                    market_observed_at=q['observed_at'], bid_tick_at=q['observed_at'], ask_tick_at=q['observed_at'],
                    price_source='live_bid_ask', acquisition_kind='streaming_live', security_type=q['sec_type'])
                action_plan_prices.persist_observation(conn,self.account,symbol,proof)
            payload = self.web.build_action_plan(conn, account_id=self.account, include_manual_execution=False)
            rows = payload['linear_action_plan']
            for row in rows:
                symbol = row['symbol']
                row['execution_contract'] = contracts.get(symbol)
                row['execution_quote'] = quotes.get(symbol)
                row['quote_attempts'] = self._preparation.quote_attempts.get(symbol, 0)
                if symbol in blocked:
                    row['execution_blocked_reason'] = blocked[symbol]
                if (row.get('linear_model_version') != LINEAR_MODEL_V2
                        and not (row.get('row_kind') == 'cash_management' and symbol in cash_symbols)):
                    row['execution_blocked_reason'] = '; '.join(filter(None,
                        [row.get('execution_blocked_reason'), 'Current Linear v2 allocation required']))
            self._check_preparation()
            conn.commit()
            return dict(account=self.account, fingerprint=before, rows=rows, summary=payload['summary'],
                settings_min_trade_usd=number(payload['settings']['action_min_executable_trade_amount'], field='minimum trade amount'),
                observed_at=utcnow().isoformat())
        finally:
            conn.close()

    def _intent(self, intent, *, submission=False):
        self._identity()
        if intent.get('account') != self.account or intent.get('client_id') != self.client_id:
            raise ValueError('Order account/client mismatch')
        ref = intent.get('ref', '')
        if not re.fullmatch(r'bm-paper-[A-Za-z0-9_-]+', ref):
            raise ValueError('Not an executor-owned order reference')
        c = self._contracts.get(int(intent.get('conid') or 0))
        if not c or c.symbol != intent.get('symbol') or c.secType != 'STK' or c.currency != 'USD':
            raise ValueError('Exact qualified execution contract missing')
        qty = number(intent['quantity'], positive=True, field='order quantity')
        price = number(intent['limit_price'], positive=True, field='order limit price')
        if qty != int(qty) or intent['side'] not in ('BUY','SELL'):
            raise ValueError('Only whole-share BUY/SELL allowed')
        details = self._details(c)
        tick = self._tick(details, price)
        if Decimal(str(price)) % Decimal(str(tick)) != 0:
            raise ValueError('Limit price violates market increment')
        session = intent.get('trading_session', 'regular')
        if session not in {'regular', 'extended'}: raise ValueError('Unknown paper trading session')
        if submission:
            fields = self._session_fields(details, session)
            if not (fields.get('session_allowed') if session == 'extended' else fields['regular_hours']):
                raise ValueError('Outside broker-reported paper trading session')
        from ib_insync import LimitOrder
        order = LimitOrder(intent['side'],int(qty),price,account=self.account,orderRef=ref,
                           clientId=self.client_id,tif='DAY',outsideRth=session == 'extended',
                           transmit=True,whatIf=False)
        c.exchange = 'SMART'
        return c,order

    @contextmanager
    def _preview_messages(self):
        # This IB is owner-thread-only. Observe the actual ID allocated by the
        # SDK's whatIfOrder without replacing its order construction/dispatch.
        allocate = self.ib.client.getReqId
        request_id, messages = [None], []
        def identify(*args, **kwargs):
            value = allocate(*args, **kwargs)
            if request_id[0] is None: request_id[0] = value
            return value
        def observe(identity, code, message, *args):
            if request_id[0] is not None and identity == request_id[0] and len(messages) < 20:
                messages.append(dict(code=diagnostic_value(code), message=diagnostic_value(message)))
        self.ib.errorEvent += observe
        self.ib.client.getReqId = identify
        try: yield messages
        finally:
            self.ib.client.getReqId = allocate
            self.ib.errorEvent -= observe

    @sm.timed('tws.order-preview', 'paper-execution')
    def preview_order(self, intent):
        c, order = self._intent(intent)
        self._check_preparation()
        if self._preparation is not None: self._preparation.count('what_if_requests')
        messages = []
        try:
            with self._preview_messages() as messages: state = self.ib.whatIfOrder(c, order)
        except PreparationCancelled: raise
        except Exception as exc:
            self._check_preparation()
            code = getattr(exc, 'code', None)
            if code is None: code = getattr(exc, 'errorCode', None)
            response = dict(error=diagnostic_value(exc), error_code=diagnostic_value(code), messages=messages)
            # Keep disconnections/timeouts as hard failures, and preserve
            # control cancellation. Evidence must not change error policy.
            exc.diagnostics = {'broker_preview':response}
            raise
        self._check_preparation()
        response = {k:diagnostic_value(getattr(state, k, None)) for k in
            ('status','commission','minCommission','maxCommission','commissionCurrency','warningText',
             'initMarginBefore','initMarginChange','initMarginAfter','maintMarginBefore','maintMarginChange','maintMarginAfter')}
        response['messages'] = messages
        issue = submission_issue([dict(kind='error', data=message) for message in messages])
        if issue and issue['code'] in TWS_REJECTION_CODES:
            raise BrokerPreviewError(issue['summary'], response)
        raw = getattr(state, 'commission', None)
        # TWS can provide a fee range instead of a single estimate. Reserve
        # its validated upper end; never invent a fee or use the lower bound.
        import sys
        source = 'single_estimate'
        if raw is None or raw == sys.float_info.max:
            try:
                minimum = number(getattr(state, 'minCommission', None), field='minimum commission')
                maximum = number(getattr(state, 'maxCommission', None), field='maximum commission')
                if not 0 <= minimum <= maximum or getattr(state, 'status', None) not in {'PreSubmitted','Submitted'}:
                    raise ValueError('Invalid commission range')
            except ValueError:
                raise BrokerPreviewError('TWS did not provide a usable commission estimate or complete valid fee range; order remains blocked.', response) from None
            commission, source = maximum, 'maximum_range'
        else:
            try: commission = number(raw, field='commission estimate')
            except ValueError:
                raise BrokerPreviewError('TWS returned an invalid commission estimate; order remains blocked.', response) from None
        if commission < 0:
            raise BrokerPreviewError('TWS returned a negative commission estimate; order remains blocked.', response)
        if getattr(state, 'commissionCurrency', None) != 'USD':
            raise BrokerPreviewError('TWS commission estimate is not confirmed in USD; order remains blocked.', response)
        response.update(commission_source=source, reserved_commission=commission)
        return {'commission':commission, 'broker_preview':response}

    def _validate_submission_quote(self, intent, c, order):
        # Pure owner-thread checks: do not introduce blocking IO after the clock
        # is sampled. Re-read the current evidence, rather than a pre-write copy.
        evidence = self._quote_evidence.get(c.conId)
        session = intent.get('trading_session', 'regular')
        now = utcnow()
        if 'funding_expires_at' in intent and now >= datetime.fromisoformat(intent['funding_expires_at']):
            raise ValueError(FUNDING_EXPIRED)
        if 'spread_expires_at' in intent and now >= datetime.fromisoformat(intent['spread_expires_at']):
            raise ValueError(SPREAD_EXPIRED)
        if 'quote_expires_at' in intent and now >= datetime.fromisoformat(intent['quote_expires_at']):
            raise ValueError(QUOTE_EXPIRED)
        if (not evidence or not evidence['live'] or evidence['halted']
                or evidence.get('trading_session', 'regular') != session
                or not 0 <= (now-datetime.fromisoformat(evidence['observed_at'])).total_seconds() <= min(10, self._quote_age_limit)):
            raise ValueError('Fresh live session quote expired or changed before submission')
        if session == 'regular' and not evidence['regular_hours']:
            raise ValueError('Fresh live regular-session quote expired before submission')
        if (not evidence.get('session_allowed')
                or not datetime.fromisoformat(evidence['session_start']) <= now < datetime.fromisoformat(evidence['session_end'])):
            raise ValueError(f'Broker-reported {session} trading session closed before submission')
        if ((intent['side'] == 'BUY' and order.lmtPrice < evidence['ask']) or
                (intent['side'] == 'SELL' and order.lmtPrice > evidence['bid'])):
            raise ValueError('Limit is no longer marketable against verified quote')
        if not order.transmit or order.whatIf:
            raise ValueError('Execution requires transmit=True and whatIf=False')

    def submit(self, intent):
        ref = intent.get('ref')
        # A previous invocation may have reached TWS even if this invocation is
        # disabled or its quote expired. Never classify that reference as safe.
        if isinstance(ref, str) and ref in self._sent_refs:
            raise ValueError('Order reference already dispatched; reconcile instead of resending')
        try:
            self._permission()
            c, order = self._intent(intent,submission=True)
            self._validate_submission_quote(intent, c, order)
            order.orderId = self.ib.client.getReqId()
            self._submission_ids[order.orderId] = intent
            self._record_submission(ref, 'dispatch', dict(account=order.account,
                client_id=self.client_id, order_id=order.orderId, ref=order.orderRef,
                conid=c.conId, symbol=c.symbol, side=order.action, quantity=order.totalQuantity,
                limit_price=order.lmtPrice, order_type=order.orderType, tif=order.tif,
                exchange=c.exchange, transmit=order.transmit, what_if=order.whatIf,
                outside_rth=order.outsideRth))
            # The journal/permission checks can wait on SQLite. Finish every
            # blocking guard before the final clock/session/marketability check.
            self._permission()
            self._check_preparation()
            self._validate_submission_quote(intent, c, order)
        except Exception as exc:
            # This invocation has not entered placeOrder and this reference has
            # never been sent. The journal may release its unsent reservation.
            raise OrderNotSubmitted(str(exc)) from exc
        # Record before entering the network boundary: an exception may still mean acceptance.
        self._sent_refs.add(intent['ref'])
        try:
            trade = self.ib.placeOrder(c,order)
            self.ib.sleep(0)
            result = self._order(trade)
            result['identity_source'] = 'local_cache'
            self._record_submission(ref, 'return', result['broker_details'])
            self._identity()
            return result
        except Exception as exc:
            self._record_submission(ref, 'exception', dict(message=diagnostic_value(exc)))
            raise

    def cancel(self, record):
        self._permission()
        order_id = number(record.get('order_id'), field='order ID') if record.get('order_id') is not None else -1
        if (record.get('account') != self.account or record.get('client_id') != self.client_id
                or not re.fullmatch(r'bm-paper-[A-Za-z0-9_-]+', record.get('ref', ''))
                or int(record.get('conid') or 0) <= 0 or order_id < 0 or order_id != int(order_id)):
            raise ValueError('Cancel requires exact executor account/client/ref/conid/order identity')
        for trade in self.ib.reqAllOpenOrders():
            item = self._order(trade)
            if item and all(item.get(k) == record.get(k) for k in ('account','client_id','ref','conid','order_id')):
                if (trade.contract.symbol != record.get('symbol') or trade.contract.secType != 'STK'
                        or trade.contract.currency != 'USD'):
                    raise ValueError('Cancel contract identity mismatch')
                if record.get('perm_id') and item['perm_id'] != record['perm_id']:
                    raise ValueError('Cancel permanent identity mismatch')
                self.ib.cancelOrder(trade.order)
                self.ib.sleep(0)
                return True  # request accepted, never means broker cancellation confirmation
        return False

    def connection_state(self):
        self._thread()
        return self.ib.isConnected()

    def pump(self, seconds):
        self._thread()
        self.ib.sleep(max(0,min(float(seconds),5)))

    def close(self):
        self._thread()
        self.ib.disconnect()
        self._closed = True

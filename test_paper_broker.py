import os
import asyncio
import logging
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as N
from unittest.mock import patch
from ib_insync import IB as NativeIB, Stock, Order, OrderState, OrderStatus, Trade, Execution, Fill, CommissionReport, Position, Ticker
from eventkit import Event

import paper_broker


class FakeIB:
    def __init__(self):
        self.client = N(cancelPositions=lambda: self.calls.append(('cancelPositions',)),
                        getReqId=lambda: self.getReqId(),
                        reqAccountSummary=lambda *args: self.reqAccountSummary(*args),
                        cancelAccountSummary=lambda *args: self.cancelAccountSummary(*args),
                        reqAccountUpdates=lambda subscribe, account: self.calls.append(('accountUpdates', subscribe, account)))
        self.wrapper = self
        self.accountSummaryEvent = Event()
        self.accountValueEvent = Event()
        self.pendingTickersEvent = Event()
        self.errorEvent = Event()
        self.orderStatusEvent = Event()
        self.openOrderEvent = Event()
        self.ticker2ReqId = {'mktData': {}}
        self.calls = []
        self.open = []
        self.completed = []
        self.executions = []
        self.pos = []
        self.accounts = ['DU123']
        self.tags = {'NetLiquidation': 100000, 'TotalCashValue': 50000, 'CashBalance':50000, 'SettledCash': 49000, 'AvailableFunds': 48000}
        self.contract = Stock('ABC', 'SMART', 'USD', conId=123)
        self.details = N(contract=self.contract, minTick=.01, validExchanges='SMART', marketRuleIds='26',
                         liquidHours='20260616:0930-20260616:1600', timeZoneId='America/New_York')
        self.data_type = 1
    def connect(self, *a, **k): self.calls.append(('connect', a, k)); return self
    def disconnect(self): self.calls.append(('disconnect',))
    def isConnected(self): return True
    def managedAccounts(self): return self.accounts
    def reqPositions(self): return self.pos
    def getReqId(self): return 42
    def startReq(self, request_id): return None
    def reqAccountSummary(self, *args):
        for tag, value in self.tags.items(): self.accountSummaryEvent.emit(N(account='DU123', tag=tag, value=str(value), currency='USD'))
    def cancelAccountSummary(self, req_id): self.calls.append(('cancelSummary',req_id))
    def reqAccountUpdates(self, account):
        self.calls.append(('accountUpdates', True, account))
        for tag, value in self.tags.items():
            self.accountValueEvent.emit(N(account=account, tag=tag, value=str(value), currency='USD'))
    def _run(self, value): return value
    def reqAllOpenOrders(self): return self.open
    def reqCompletedOrders(self, apiOnly): return self.completed
    def reqExecutions(self, *a): return self.executions
    def fills(self): return self.executions
    def trades(self): return self.open
    def qualifyContracts(self, c): return [self.contract]
    def reqContractDetails(self, c): return [self.details]
    async def reqContractDetailsAsync(self, c): return self.reqContractDetails(c)
    def reqMarketRule(self, r): return [N(lowEdge=0, increment=.01), N(lowEdge=100, increment=.05)]
    async def reqMarketRuleAsync(self, r): return self.reqMarketRule(r)
    def reqMarketDataType(self, v): pass
    def reqMktData(self, c, *args):
        self.ticker = Ticker(contract=c, marketDataType=self.data_type, halted=0, bid=100, ask=100.1)
        self.ticker2ReqId['mktData'][self.ticker] = 42
        self.invalid_ticks = '49' in args[0].split(',')
        try: asyncio.get_running_loop().call_soon(self.sleep, 0)
        except RuntimeError: pass
        return self.ticker
    def cancelMktData(self, c): self.calls.append(('cancelMktData', c.conId))
    def sleep(self, seconds):
        if hasattr(self, 'ticker'):
            if self.invalid_ticks:
                self.errorEvent.emit(42, 321, 'Incorrect generic tick list of 49', self.ticker.contract)
                return
            now = datetime.now(timezone.utc)
            self.ticker.ticks = [N(tickType=1, price=100, size=1, time=now), N(tickType=2, price=100.1, size=1, time=now)]
            self.pendingTickersEvent.emit([self.ticker])
    def whatIfOrder(self, c, o): self.preview = o; return N(commission='1.25', commissionCurrency='USD')
    def placeOrder(self, c, o):
        self.calls.append(('place',)); o.clientId=21; o.orderId=o.orderId or 7
        t = Trade(c, o, OrderStatus(status='PendingSubmit')); self.open.append(t); return t
    def cancelOrder(self, o): self.calls.append(('cancel', o)); return True


class BrokerFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.db = os.path.join(self.tmp.name, 'test.db')
        c=self.conn(); c.execute('create table ib_accounts(account_id text, connection_profile text)'); c.execute("insert into ib_accounts values ('DU123','paper')")
        c.execute('create table analysis_versions(id integer, symbol text, expected_price real)'); c.execute("insert into analysis_versions values(1,'ABC',140)")
        c.execute('create table app_settings(key text, value text)'); c.commit(); c.close()
        self.ib = FakeIB()
        self.web = N(get_db_connection=self.conn, get_ib_profiles=lambda: {'paper': N(error=None, host='127.0.0.1', port=7497, client_id=20, expected_accounts=('DU123',)), 'live': N(host='127.0.0.1',port=7496,client_id=7)})
        self.web.get_ib_account = lambda conn, account: dict(account_id=account, connection_profile='paper')
        self.web.load_portfolio_summary_cache = lambda conn, account: None
        self.web.load_positions_cache = lambda conn, account: []
        self.web.overlay_cached_market_fields = lambda positions, cached: positions
        self.web.save_positions_cache = lambda *a, **k: None
        self.web.save_portfolio_summary_cache = lambda *a, **k: None
        self.web.list_analysis_symbols=lambda conn:[dict(row) for row in conn.execute('select id as analysis_version_id,symbol,expected_price from analysis_versions v where id=(select max(id) from analysis_versions latest where latest.symbol=v.symbol) order by symbol')]
        self.web.get_general_configuration=lambda conn:dict(conn.execute('select key,value from app_settings'))
        self.env=patch.dict(os.environ, {'IB_PAPER_ACCOUNT_ID':'DU123','IB_PAPER_TRADING_ALLOWED':'false'}, clear=True); self.env.start()
        self.factory=patch('ib_insync.IB', return_value=self.ib); self.factory.start()
    def tearDown(self): self.factory.stop(); self.env.stop(); self.tmp.cleanup()
    def conn(self):
        c=sqlite3.connect(self.db); c.row_factory=sqlite3.Row; return c
    def broker(self): return paper_broker.PaperBroker(self.web)
    def intent(self): return dict(account='DU123', client_id=21, ref='bm-paper-abc', conid=123, symbol='ABC', side='BUY', quantity=3, limit_price=100.15)


class BrokerTests(BrokerFixture):
    def test_closed_tws_retries_are_quiet_and_still_propagate(self):
        # Exercise the native SDK's actual four-message refusal path without IO.
        with patch('ib_insync.IB', side_effect=NativeIB), patch('ib_insync.connection.Connection.connectAsync',
                   side_effect=ConnectionRefusedError(22, 'Connection refused')) as connect:
            with self.assertNoLogs('ib_insync.client', level=logging.INFO):
                for _ in range(3):
                    with self.assertRaises(ConnectionRefusedError):
                        self.broker()
        self.assertEqual(connect.call_count, 3)

    def test_quote_returns_scoped_broker_error_without_waiting_for_missing_ticks(self):
        b = self.broker(); b._contracts[123] = self.ib.contract
        polls = []
        def rejected(seconds):
            polls.append(seconds)
            self.ib.errorEvent.emit(42, 354, 'Required market data not subscribed', self.ib.contract)
        self.ib.sleep = rejected
        with self.assertRaisesRegex(ValueError, '354.*not subscribed'):
            b.quote({'symbol': 'ABC', 'execution_contract': {'conid': 123}}, {'account': 'DU123', 'positions': {}})
        self.assertEqual(len(polls), 1)
        self.assertEqual(len(self.ib.errorEvent), 2)  # Telemetry and persistent submission evidence.
        self.assertIn(('cancelMktData', 123), self.ib.calls)

    def test_quote_waits_for_halt_status_after_bid_ask_arrives(self):
        b = self.broker(); b._contracts[123] = self.ib.contract
        original = self.ib.sleep
        polls = []
        def delayed_halt(seconds):
            polls.append(seconds)
            self.ib.ticker.halted = float('nan') if len(polls) == 1 else 0
            original(seconds)
        self.ib.sleep = delayed_halt
        result = b.quote({'symbol': 'ABC', 'execution_contract': {'conid': 123}}, {'account': 'DU123', 'positions': {}})
        self.assertTrue(result['live'])
        self.assertFalse(result['halted'])
        self.assertEqual(len(polls), 2)

    def test_unrelated_broker_error_does_not_reject_current_quote(self):
        b = self.broker(); b._contracts[123] = self.ib.contract
        original = self.ib.sleep
        def unrelated(seconds):
            self.ib.errorEvent.emit(99, 354, 'Other request lacks data', self.ib.contract)
            original(seconds)
        self.ib.sleep = unrelated
        result = b.quote({'symbol': 'ABC', 'execution_contract': {'conid': 123}}, {'account': 'DU123', 'positions': {}})
        self.assertTrue(result['live'])
        self.assertEqual(len(self.ib.errorEvent), 2)  # Per-quote rejection handler was removed.

    def test_snapshot_with_native_ib_position_and_account_callbacks(self):
        # Keep the real IB/Client/Wrapper boundary; replace socket operations only.
        # A wrapper-level cancelPositions call must fail this regression.
        from contextlib import ExitStack
        native = NativeIB()
        native.RequestTimeout = 1
        b = self.broker()
        b.ib = native
        def positions():
            native.wrapper.position('DU123', self.ib.contract, 4, 90)
            native.wrapper.positionEnd()
        def summary(request_id, group, tags):
            for tag, value in self.ib.tags.items():
                if tag not in {'CashBalance', 'SettledCash'}:
                    native.wrapper.accountSummary(request_id, 'DU123', tag, str(value), 'USD')
            native.wrapper.accountSummaryEnd(request_id)
        def updates(subscribe, account):
            if not subscribe: return
            for tag, value in self.ib.tags.items():
                if tag == 'CashBalance': tag = '$LEDGER-CashBalance'
                if tag == 'SettledCash':
                    tag, value = 'SettledCashByDate', '20261217:49000;20261218:50000'
                native.wrapper.updateAccountValue(tag, str(value), 'USD', account)
            native.wrapper.accountDownloadEnd(account)
        with ExitStack() as stack:
            for obj, name, options in [
                (native, 'isConnected', {'return_value': True}),
                (native, 'managedAccounts', {'return_value': ['DU123']}),
                (native.client, 'isReady', {'return_value': True}),
                (native.client, 'cancelPositions', {}),
                (native.client, 'reqPositions', {'side_effect': positions}),
                (native.client, 'reqAccountSummary', {'side_effect': summary}),
                (native.client, 'cancelAccountSummary', {}),
                (native.client, 'reqAccountUpdates', {'side_effect': updates}),
                (native, 'reqAllOpenOrders', {'return_value': []}),
                (native, 'reqCompletedOrders', {'return_value': []}),
                (native, 'reqExecutions', {'return_value': []}),
            ]:
                stack.enter_context(patch.object(obj, name, **options))
            with patch.object(paper_broker, 'utcnow', return_value=datetime(2026, 12, 17, 18, tzinfo=timezone.utc)):
                snapshot = b.snapshot()
        self.assertEqual(snapshot['nav'], 100000)
        self.assertEqual(snapshot['available_funds'], 48000)
        self.assertEqual(snapshot['cash'], 50000)
        self.assertEqual(snapshot['settled_cash'], 49000)
        self.assertEqual(snapshot['positions']['123']['quantity'], 4)
        self.assertEqual(snapshot['read_started_at'], '2026-12-17T18:00:00+00:00')

    def test_dated_settlement_is_cumulative_and_excludes_future_cash_at_new_york_cutoff(self):
        self.ib.tags.pop('SettledCash')
        self.ib.tags['$LEDGER-CashBalance'] = self.ib.tags.pop('CashBalance')
        self.ib.tags['SettledCashByDate'] = '20261216:41000;20261217:45000;20261218:50000'
        with patch.object(paper_broker, 'utcnow', return_value=datetime(2026, 12, 18, 0, 30, tzinfo=timezone.utc)):
            self.assertEqual(self.broker().snapshot()['settled_cash'], 45000)

    def test_invalid_or_future_only_settlement_never_becomes_spendable(self):
        self.ib.tags.pop('SettledCash')
        cases = ['20261218:50000', '20261217:NaN', '20260230:50000',
                 '20261217:10;20261217:20', '20261217:10;', 'not-a-date:50000']
        with patch.object(paper_broker, 'utcnow', return_value=datetime(2026, 12, 17, 18, tzinfo=timezone.utc)):
            for value in cases:
                with self.subTest(value=value):
                    self.ib.tags['SettledCashByDate'] = value
                    with self.assertRaises(ValueError): self.broker().snapshot()

    def test_account_download_timeout_does_not_use_cached_balances(self):
        b = self.broker()
        def fail(account): raise TimeoutError('No accountDownloadEnd')
        self.ib.reqAccountUpdates = fail
        with self.assertRaises(TimeoutError): b.snapshot()
        self.assertIsNone(b._last_snapshot)
        self.assertEqual(sum(call[:2] == ('accountUpdates', False) for call in self.ib.calls), 2)

    def test_missing_balance_diagnostics_identify_field_and_received_currency(self):
        self.ib.tags.pop('CashBalance')
        with self.assertRaisesRegex(ValueError, 'missing.*CashBalance.*received.*USD'):
            self.broker().snapshot()

    def test_native_account_download_must_finish_even_if_balance_callbacks_arrive(self):
        native = NativeIB()
        native.RequestTimeout = .01
        def updates(subscribe, account):
            if subscribe:
                for tag, value in self.ib.tags.items():
                    native.wrapper.updateAccountValue(tag, str(value), 'USD', account)
                # Deliberately omit accountDownloadEnd; these values are incomplete.
        with patch.object(native.client, 'reqAccountUpdates', side_effect=updates):
            with self.assertRaises(TimeoutError):
                paper_broker._fresh_usd_balances(native, 'DU123')
        self.assertEqual(len(native.accountValueEvent), 0)

    def test_each_balance_download_requires_new_values(self):
        b = self.broker()
        self.assertEqual(b.snapshot()['cash'], 50000)
        self.ib.tags.clear()
        with self.assertRaisesRegex(ValueError, 'missing.*CashBalance'):
            b.snapshot()

    def test_conflicting_settlement_and_account_reset_block_snapshots(self):
        with patch.object(paper_broker, 'utcnow', return_value=datetime(2026, 12, 17, 18, tzinfo=timezone.utc)):
            self.ib.tags['SettledCashByDate'] = '20261217:48000'
            with self.assertRaisesRegex(ValueError, 'Conflicting USD settled cash'):
                self.broker().snapshot()
        self.ib.tags.pop('SettledCashByDate')
        self.ib.tags['AccountReady'] = 'false'
        with self.assertRaisesRegex(ValueError, 'account is not ready'):
            self.broker().snapshot()

    def test_usd_total_cash_ledger_alias_is_supported_without_aggregate_cash_fallback(self):
        self.ib.tags['$LEDGER-TotalCashBalance'] = self.ib.tags.pop('CashBalance')
        self.assertEqual(self.broker().snapshot()['cash'], 50000)


    def test_verified_dur_paper_account_is_accepted(self):
        account = 'DUR12345'
        os.environ['IB_PAPER_ACCOUNT_ID'] = account
        c = self.conn(); c.execute("UPDATE ib_accounts SET account_id=?", (account,)); c.commit(); c.close()
        profiles = self.web.get_ib_profiles(); profiles['paper'].expected_accounts = (account,)
        self.web.get_ib_profiles = lambda: profiles
        self.ib.accounts = [account]
        self.assertEqual(self.broker().account, account)

    def native_completed(self, ref, status, quantity=7, perm_id=123):
        native = NativeIB()
        native.wrapper.startReq('completedOrders')
        native.wrapper.completedOrder(self.ib.contract, Order(account='DU123', orderRef=ref,
            permId=perm_id, totalQuantity=quantity, action='BUY', orderType='LMT', lmtPrice=100),
            OrderState(status=status))
        return native.wrapper._results['completedOrders'][0]

    def test_zero_total_completed_fill_recovers_after_restart_without_replay(self):
        self.assert_restart_recovery('Filled', filled=7, reported_quantity=0)

    def test_partial_cancellation_recovers_after_restart_without_replay(self):
        self.assert_restart_recovery('Cancelled', filled=5, reported_quantity=7)

    def assert_restart_recovery(self, status, filled, reported_quantity):
        from datetime import timedelta
        from pathlib import Path
        from paper_execution import PaperStore, PaperEngine
        path = Path(self.tmp.name) / 'restart-recovery.db'
        store = PaperStore(path)
        baseline = datetime.now(timezone.utc) - timedelta(seconds=10)
        store.change(lambda v: v.update(state='manual', last_snapshot={
            'positions': {}, 'observed_at': baseline.isoformat()}))
        cycle = store.cycle(store.new_cycle({'rows': [{}, {}]}, 'recovery', False))
        saved = store.claim(cycle, dict(self.intent(), quantity=7, limit_price=100, estimated_fee=1), baseline)
        store.update_order(saved['ref'], filled=filled, perm_id=0, order_id=7)
        # Reproduce an older version stopping after saving the fill but before
        # acknowledging the completed order or updating its account snapshot.
        fill_time = baseline + timedelta(seconds=1)
        store.fill(dict(exec_id='recovery-fill', ref=saved['ref'], account='DU123', client_id=21,
                        conid=123, quantity=filled, cum_qty=filled, price=100, commission=1, time=fill_time.isoformat()))
        completed = self.native_completed(saved['ref'], status, quantity=reported_quantity)
        completed.order.filledQuantity = filled
        self.ib.completed = [completed]
        e = Execution(execId='recovery-fill', acctNumber='DU123', clientId=21, orderId=7,
                      permId=123, orderRef=saved['ref'], shares=filled, cumQty=filled, price=100)
        self.ib.executions = [Fill(self.ib.contract, e, CommissionReport(), fill_time)]
        self.ib.pos = [Position('DU123', self.ib.contract, filled, 100)]
        # A new store, engine and broker model a process restart and reconnect.
        store = PaperStore(path)
        engine = PaperEngine(store, self.broker())
        engine.startup()
        with self.assertRaisesRegex(ValueError, 'Review broker holdings'):
            engine.reconcile()
        control = store.control()
        engine.command('recover', account='DU123', expected_revision=control['revision'],
                       recovery_id=control['baseline_recovery']['id'])
        for _ in range(2):
            engine.reconcile()
        engine.step(monitor=True)
        result = store.status()
        terminal = 'FILLED' if status == 'Filled' else 'CANCELLED'
        self.assertEqual((result['orders'][0]['state'], result['orders'][0]['filled']), (terminal, filled))
        self.assertEqual(result['orders'][0]['perm_id'], 123)
        self.assertEqual(result['orders'][0]['order_id'], 7)
        self.assertEqual(result['total_fills'], 1)
        self.assertEqual(result['activity']['pending_orders'], 0)
        self.assertEqual(result['control']['last_snapshot']['positions']['123']['quantity'], filled)
        self.assertEqual(result['control']['last_snapshot']['available_funds'], 48000)
        self.assertEqual(result['control']['state'], 'paused')
        self.assertEqual(result['current_plan']['state'], 'abandoned')
        self.assertFalse(result['activity']['working'])
        self.assertFalse(any(c[0] == 'place' for c in self.ib.calls))

    def test_completed_zero_total_is_normalized_only_with_valid_full_fill_evidence(self):
        from ib_insync.util import UNSET_DOUBLE
        broker = self.broker()
        completed = self.native_completed('bm-paper-normalized', 'Filled', quantity=0)
        for filled in (0, -1, float('nan'), UNSET_DOUBLE):
            with self.subTest(filled=filled):
                completed.order.filledQuantity = filled
                with self.assertRaisesRegex(ValueError, 'completed.*filled quantity'):
                    broker._order(completed, completed=True)
        completed.order.filledQuantity = 7
        result = broker._order(completed, completed=True)
        self.assertEqual((result['quantity'], result['filled']), (7, 7))
        # A nonzero original quantity must never be replaced by filledQuantity.
        completed.order.totalQuantity = 9
        self.assertEqual(broker._order(completed, completed=True)['quantity'], 9)
        completed.order.totalQuantity = 0
        completed.orderStatus.status = 'Cancelled'
        self.assertEqual(broker._order(completed, completed=True)['quantity'], 0)

    def test_completed_normalization_does_not_hide_changed_order_identity(self):
        from pathlib import Path
        from paper_execution import PaperStore, PaperEngine, TradingBlocked
        for field, value in [('filledQuantity', 8), ('clientId', 22), ('permId', 456), ('lmtPrice', 101)]:
            with self.subTest(field=field):
                store = PaperStore(Path(self.tmp.name) / (field + '.db'))
                store.change(lambda v: v.update(state='running'))
                cycle = store.cycle(store.new_cycle({'rows': []}, field, False))
                saved = store.claim(cycle, dict(self.intent(), quantity=7, limit_price=100, estimated_fee=1), datetime.now(timezone.utc))
                store.update_order(saved['ref'], perm_id=123, order_id=7)
                completed = self.native_completed(saved['ref'], 'Filled', quantity=0)
                completed.order.filledQuantity = 7
                setattr(completed.order, field, value)
                self.ib.completed = [completed]
                e = Execution(execId='identity-fill', acctNumber='DU123', clientId=21,
                    permId=123, orderRef=saved['ref'], shares=7, cumQty=7, price=100)
                self.ib.executions = [Fill(self.ib.contract, e, CommissionReport(), datetime.now(timezone.utc))]
                self.ib.pos = [Position('DU123', self.ib.contract, 7, 100)]
                with self.assertRaises(TradingBlocked):
                    PaperEngine(store, self.broker()).reconcile()

    def test_zero_total_completed_order_merges_with_live_original_quantity(self):
        completed = self.native_completed('bm-paper-merged', 'Filled', quantity=0)
        completed.order.filledQuantity = 7
        self.ib.completed = [completed]
        self.ib.open = [Trade(self.ib.contract, Order(account='DU123', clientId=21, orderId=7,
            permId=123, orderRef='bm-paper-merged', totalQuantity=7, action='BUY', orderType='LMT', lmtPrice=100),
            OrderStatus(status='Submitted', filled=2))]
        result = self.broker().snapshot()['orders']
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0]['quantity'], result[0]['filled'], result[0]['client_id']), (7, 7, 21))

    def test_normalized_completed_order_still_requires_permanent_identity_proof(self):
        from pathlib import Path
        from paper_execution import PaperStore, PaperEngine, TradingBlocked
        store = PaperStore(Path(self.tmp.name) / 'unproven-completed.db')
        store.change(lambda v: v.update(state='running'))
        cycle = store.cycle(store.new_cycle({'rows': []}, 'unproven', False))
        saved = store.claim(cycle, dict(self.intent(), quantity=7, limit_price=100, estimated_fee=1), datetime.now(timezone.utc))
        store.update_order(saved['ref'], perm_id=0, order_id=7)
        completed = self.native_completed(saved['ref'], 'Filled', quantity=0)
        completed.order.filledQuantity = 7
        self.ib.completed = [completed]
        with self.assertRaisesRegex(TradingBlocked, 'lacks verified permanent identity'):
            PaperEngine(store, self.broker()).reconcile()
        self.assertEqual(store.orders()[0]['state'], 'SUBMITTING')
        self.assertEqual(store.control()['state'], 'paused')

    def test_native_completed_order_reconciles_after_reconnect(self):
        from paper_execution import PaperStore, PaperEngine
        for status, filled in [('Filled', 7), ('Cancelled', 5), ('Cancelled', 0)]:
            with self.subTest(status=status, filled=filled):
                path = os.path.join(self.tmp.name, f'{status}-{filled}.db')
                store = PaperStore(path)
                store.change(lambda v: v.update(state='running'))
                cycle = store.cycle(store.new_cycle({'rows': []}, 'test', False))
                intent = dict(self.intent(), quantity=7, limit_price=100, estimated_fee=1)
                saved = store.claim(cycle, intent, datetime.now(timezone.utc))
                store.update_order(saved['ref'], state='SUBMITTED', perm_id=123, order_id=7)
                self.ib.completed = [self.native_completed(saved['ref'], status)]
                self.ib.executions = []
                self.ib.pos = []
                if filled:
                    e = Execution(execId=f'exec-{status}', acctNumber='DU123', clientId=21,
                        permId=123, orderRef=saved['ref'], shares=filled, cumQty=filled, price=100)
                    self.ib.executions = [Fill(self.ib.contract, e, CommissionReport(), datetime.now(timezone.utc))]
                    self.ib.pos = [Position('DU123', self.ib.contract, filled, 100)]
                broker = self.broker()
                evidence = broker.snapshot()['orders'][0]
                self.assertIsNone(evidence['client_id'])
                self.assertIsNone(evidence['order_id'])
                self.assertEqual(evidence['filled'], filled)
                PaperEngine(store, broker).reconcile()
                order = store.orders()[0]
                self.assertEqual((order['state'], order['filled']), ('FILLED' if status == 'Filled' else 'CANCELLED', filled))
                self.assertEqual((order['client_id'], order['order_id'], order['perm_id']), (21, 7, 123))
                self.assertEqual(store.control()['state'], 'running')

    def test_native_completed_and_live_evidence_merge_by_permanent_identity(self):
        completed = self.native_completed('bm-paper-native', 'Cancelled')
        live = Trade(self.ib.contract, Order(account='DU123', clientId=21, orderId=7,
            orderRef='bm-paper-native', permId=123, totalQuantity=7, action='BUY', orderType='LMT', lmtPrice=100),
            OrderStatus(status='Submitted', filled=2))
        self.ib.open = [live]
        self.ib.completed = [completed]
        # Native completedOrder also inserts its result into ib.trades().
        self.ib.trades = lambda: [live, completed]
        orders = self.broker().snapshot()['orders']
        self.assertEqual(len(orders), 1)
        self.assertEqual((orders[0]['client_id'], orders[0]['order_id'], orders[0]['filled'], orders[0]['status']),
                         (21, 7, 2, 'Cancelled'))

    def test_completed_evidence_preserves_explicit_identity_conflicts(self):
        completed = self.native_completed('bm-paper-native', 'Cancelled')
        completed.order.clientId = 22
        self.ib.completed = [completed]
        self.ib.open = [Trade(self.ib.contract, Order(account='DU123', clientId=21, orderId=7,
            orderRef='bm-paper-native', permId=123, totalQuantity=7, action='BUY', orderType='LMT', lmtPrice=100),
            OrderStatus(status='Submitted'))]
        with self.assertRaisesRegex(ValueError, 'Conflicting broker order'):
            self.broker().snapshot()

    def test_readonly_and_dedicated_client(self):
        b=self.broker(); self.assertFalse(b.allowed); self.assertEqual(self.ib.calls[0][2]['clientId'],21); self.assertTrue(self.ib.calls[0][2]['readonly'])
    def test_live_account_rejected_before_connection(self):
        os.environ['IB_PAPER_ACCOUNT_ID']='U123'
        with self.assertRaises(ValueError): self.broker()
        self.assertEqual(self.ib.calls,[])
    def test_binding_required_before_connection(self):
        c=self.conn(); c.execute("update ib_accounts set connection_profile='live'"); c.commit(); c.close()
        with self.assertRaises(ValueError): self.broker()
        self.assertEqual(self.ib.calls,[])
    def test_managed_mismatch_disconnects(self):
        self.ib.accounts=['U123']
        with self.assertRaises(ValueError): self.broker()
        self.assertEqual(self.ib.calls[-1],('disconnect',))
    def test_snapshot_requires_all_fresh_cash_fields(self):
        b=self.broker(); del self.ib.tags['SettledCash']
        with self.assertRaises(ValueError): b.snapshot()
    def test_only_fresh_usd_stock_sale_confirmations_are_eligible(self):
        e=Execution(execId='s1',acctNumber='DU123',clientId=21,orderRef='bm-paper-x',side='SLD',
                    shares=2,cumQty=2,price=100,time=datetime.now(timezone.utc),permId=333)
        f=Fill(self.ib.contract,e,CommissionReport(execId='s1',commission=1,currency='USD'),e.time)
        self.ib.executions=[f]
        broker=self.broker()
        self.assertTrue(broker.snapshot()['fills'][0]['confirmed_sale'])
        with patch.object(self.ib,'reqExecutions',return_value=[]):
            self.assertFalse(broker.snapshot()['fills'][0]['confirmed_sale'])
        e.side='BOT'
        self.assertFalse(broker.snapshot()['fills'][0]['confirmed_sale'])

    def test_snapshot_external_orders_dedup_fills(self):
        o=Order(account='DU123', clientId=9, orderRef='manual', orderId=8, totalQuantity=7, action='BUY')
        self.ib.open=[Trade(self.ib.contract,o,OrderStatus(status='Submitted',filled=3))]
        e=Execution(execId='e1', acctNumber='DU123',clientId=9,orderRef='manual', shares=3,cumQty=3,price=100)
        f=Fill(self.ib.contract,e,CommissionReport(execId='e1',commission=1,currency='USD'),datetime.now(timezone.utc))
        self.ib.executions=[f,f]
        s=self.broker().snapshot(); self.assertEqual(s['orders'][0]['client_id'],9); self.assertEqual(s['orders'][0]['filled'],3); self.assertEqual(len(s['fills']),1)
    def test_owner_thread(self):
        b=self.broker(); errors=[]
        def other():
            try: b.snapshot()
            except RuntimeError as e: errors.append(e)
        t=threading.Thread(target=other); t.start(); t.join(); self.assertEqual(len(errors),1)
    def test_disabled_submit_never_places(self):
        b=self.broker()
        with self.assertRaises(ValueError): b.submit(self.intent())
        self.assertFalse(any(c[0]=='place' for c in self.ib.calls))
    def test_unknown_contract_cannot_submit(self):
        os.environ['IB_PAPER_TRADING_ALLOWED']='true'; b=self.broker()
        with self.assertRaises(ValueError): b.submit(self.intent())
    def test_cancel_manual_ref_rejected(self):
        b=self.broker(); i=self.intent(); i['ref']='manual'
        with self.assertRaises(ValueError): b.cancel(i)
    def test_fingerprint_ignores_positions_cash(self):
        b=self.broker(); before=b.fingerprint(); c=self.conn(); c.execute('create table positions_cache(qty real)'); c.execute('insert into positions_cache values(10)'); c.commit(); c.close(); self.assertEqual(before,b.fingerprint())
        c=self.conn(); c.execute('update analysis_versions set expected_price=150'); c.commit(); c.close(); self.assertNotEqual(before,b.fingerprint())
    def test_quote_requires_live_ticks_and_uses_market_rule(self):
        b=self.broker(); b._contracts[123]=self.ib.contract
        q=b.quote({'execution_contract':dict(conid=123,symbol='ABC')},{'account':'DU123','positions':{}})
        self.assertTrue(q['live']); self.assertEqual(q['min_tick'],.05)
    def test_delayed_quote_rejected(self):
        self.ib.data_type=3; b=self.broker(); b._contracts[123]=self.ib.contract
        with self.assertRaises(ValueError): b.quote({'execution_contract':dict(conid=123,symbol='ABC')},{'account':'DU123','positions':{}})
    def test_session_dst(self):
        self.assertTrue(paper_broker.regular_hours('20260309:0930-20260309:1600','America/New_York',datetime(2026,3,9,13,31,tzinfo=timezone.utc)))
        self.assertFalse(paper_broker.regular_hours('20260309:CLOSED','America/New_York',datetime(2026,3,9,13,31,tzinfo=timezone.utc)))



class DispatchTests(BrokerFixture):
    def prepared(self):
        os.environ['IB_PAPER_TRADING_ALLOWED']='true'; b=self.broker(); b._contracts[123]=self.ib.contract
        with self.session():
            b.quote(dict(symbol='ABC',execution_contract=dict(conid=123)),dict(account='DU123',positions={}))
        return b
    def session(self):
        return patch('paper_broker.session_window',return_value=(
            datetime(2000,1,1,tzinfo=timezone.utc),datetime(2100,1,1,tzinfo=timezone.utc)))
    def test_submit_limit_day_exact_account_and_no_repeat(self):
        b=self.prepared()
        with self.session(): result=b.submit(self.intent())
        self.assertEqual(result['ref'],'bm-paper-abc'); self.assertEqual(result['account'],'DU123')
        o=self.ib.open[0].order
        self.assertEqual((o.orderType,o.tif,o.outsideRth,o.account),('LMT','DAY',False,'DU123'))
        with self.session(), self.assertRaises(ValueError): b.submit(self.intent())
    def test_whatif_commission_and_no_submit(self):
        b=self.prepared(); self.assertEqual(b.preview_order(self.intent())['commission'],1.25)
        self.assertFalse(any(c[0]=='place' for c in self.ib.calls))
    def test_whatif_unknown_currency_rejected(self):
        b=self.prepared(); self.ib.whatIfOrder=lambda c,o:N(commission=1,commissionCurrency='EUR')
        with self.assertRaises(ValueError): b.preview_order(self.intent())
    def test_tick_and_session_guard(self):
        b=self.prepared(); i=self.intent(); i['limit_price']=100.12
        with self.session(), self.assertRaises(ValueError): b.submit(i)
        with patch('paper_broker.regular_hours',return_value=False), self.assertRaises(ValueError): b.submit(self.intent())
    def test_submit_wrong_account_client_ref_contract(self):
        b=self.prepared()
        for field,value in [('account','DU999'),('client_id',20),('ref','manual'),('conid',999),('symbol','XYZ'),('side','SHORT'),('quantity',1.2)]:
            i=self.intent(); i[field]=value
            with self.subTest(field=field), self.session(), self.assertRaises(ValueError): b.submit(i)
    def test_permission_revocation_and_binding_checked_each_dispatch(self):
        b=self.prepared(); os.environ['IB_PAPER_TRADING_ALLOWED']='false'
        with self.session(), self.assertRaises(ValueError): b.submit(self.intent())
        os.environ['IB_PAPER_TRADING_ALLOWED']='true'
        c=self.conn(); c.execute("update ib_accounts set connection_profile='live'"); c.commit(); c.close()
        with self.session(), self.assertRaises(ValueError): b.submit(self.intent())
    def test_cancel_only_exact_own_identity(self):
        b=self.prepared()
        with self.session(): record=b.submit(self.intent())
        bad=dict(record,conid=999)
        self.assertFalse(b.cancel(bad))
        self.assertTrue(b.cancel(record)); self.assertEqual(self.ib.calls[-1][0],'cancel')
    def test_uncertain_submission_cannot_retry(self):
        b=self.prepared()
        def fail(*a): raise OSError('uncertain network')
        self.ib.placeOrder=fail
        with self.session(), self.assertRaises(OSError): b.submit(self.intent())
        with self.session(), self.assertRaises(ValueError): b.submit(self.intent())
    def test_quote_owned_never_uses_symbol_fallback(self):
        b=self.broker(); b._contracts[123]=self.ib.contract
        s=dict(account='DU123', positions={'999':dict(symbol='ABC',conid=999,quantity=3)})
        with self.assertRaises(ValueError): b.quote(dict(symbol='ABC',execution_contract=dict(conid=123)),s)
    def test_quote_requires_actual_events_not_fields(self):
        b=self.broker(); b._contracts[123]=self.ib.contract; self.ib.sleep=lambda s:None
        with self.assertRaises(ValueError): b.quote(dict(symbol='ABC',execution_contract=dict(conid=123)),dict(account='DU123',positions={}))
    def test_quote_halt_unknown_rejected(self):
        b=self.broker(); b._contracts[123]=self.ib.contract
        original=self.ib.reqMktData
        def request(*args):
            t=original(*args); t.halted=float('nan'); return t
        self.ib.reqMktData=request
        with self.assertRaises(ValueError): b.quote(dict(symbol='ABC',execution_contract=dict(conid=123)),dict(account='DU123',positions={}))
    def test_plan_persists_paper_observations_and_builds_without_manual(self):
        b=self.broker(); c=self.conn(); paper_broker.action_plan_prices.init_schema(c); c.commit(); c.close()
        self.web.list_analysis_symbols=lambda c:[dict(symbol='ABC',analysis_version_id=1)]
        captured={}
        self.web.save_positions_cache=lambda c,p,**k:captured.update(positions=p,position_args=k)
        self.web.save_portfolio_summary_cache=lambda c,s,**k:captured.update(summary=s,summary_args=k)
        def build(c,**kwargs):
            captured['build']=kwargs
            captured['selection']=paper_broker.action_plan_prices.load_contract_selections(c,'DU123')
            captured['observations']=paper_broker.action_plan_prices.load_observations(c,'DU123')
            return dict(linear_action_plan=[dict(symbol='ABC',action='Add')],summary=dict(test=True),settings=dict(action_min_executable_trade_amount=450))
        self.web.build_action_plan=build
        p=b.plan(b.snapshot()); self.assertTrue(p['rows'][0]['execution_quote']['live']); self.assertEqual(p['settings_min_trade_usd'],450)
        self.assertEqual(captured['build'],dict(account_id='DU123',include_manual_execution=False))
        self.assertEqual(captured['selection']['ABC']['contract_key'],'conid:123')
        self.assertIn('ABC',captured['observations']); self.assertEqual(captured['summary']['actual_cash'],50000)
    def test_plan_cannot_overwrite_a_newer_different_portfolio(self):
        from datetime import timedelta
        b=self.broker()
        c=self.conn()
        try:
            paper_broker.action_plan_prices.init_schema(c)
            c.commit()
        finally:
            c.close()
        data=b.snapshot()
        self.web.load_portfolio_summary_cache=lambda c,a:dict(actual_cash=1,
            updated_at=(datetime.fromisoformat(data['observed_at'])+timedelta(seconds=1)).isoformat())
        with self.assertRaisesRegex(ValueError,'portfolio changed'):
            b.plan(data)

    def test_plan_fence_includes_updates_saved_during_the_snapshot_read(self):
        from datetime import timedelta
        b=self.broker()
        c=self.conn()
        try:
            paper_broker.action_plan_prices.init_schema(c)
            c.commit()
        finally:
            c.close()
        data=b.snapshot()
        finished=datetime.fromisoformat(data['observed_at'])
        data['read_started_at']=(finished-timedelta(seconds=2)).isoformat()
        self.web.load_portfolio_summary_cache=lambda c,a:dict(actual_cash=1,
            updated_at=(finished-timedelta(seconds=1)).isoformat())
        with self.assertRaisesRegex(ValueError,'portfolio changed'):
            b.plan(data)
        data.pop('read_started_at')
        with self.assertRaisesRegex(ValueError,'portfolio changed'):
            b.plan(data)

    def test_plan_accepts_its_own_matching_published_snapshot(self):
        from datetime import timedelta
        b=self.broker()
        c=self.conn()
        try:
            paper_broker.action_plan_prices.init_schema(c)
            c.commit()
        finally:
            c.close()
        data=b.snapshot()
        self.web.load_portfolio_summary_cache=lambda c,a:dict(actual_cash=data['cash'],
            updated_at=(datetime.fromisoformat(data['observed_at'])+timedelta(seconds=1)).isoformat())
        self.web.build_action_plan=lambda c,**k:dict(linear_action_plan=[dict(symbol='ABC',action='Add')],
            summary={},settings=dict(action_min_executable_trade_amount=300))
        self.assertEqual(b.plan(data)['rows'][0]['symbol'], 'ABC')

    def test_plan_missing_quote_explicitly_blocks_row(self):
        b=self.broker(); c=self.conn(); paper_broker.action_plan_prices.init_schema(c); c.commit(); c.close()
        self.web.list_analysis_symbols=lambda c:[dict(symbol='ABC',analysis_version_id=1)]
        self.web.save_positions_cache=lambda *a,**k:None
        self.web.save_portfolio_summary_cache=lambda *a,**k:None
        self.web.build_action_plan=lambda c,**k:dict(linear_action_plan=[dict(symbol='ABC',action='Add')],summary={},settings=dict(action_min_executable_trade_amount=300))
        self.ib.data_type=3
        p=b.plan(b.snapshot()); row=p['rows'][0]
        self.assertIsNone(row['execution_quote']); self.assertIn('real-time',row['execution_blocked_reason'])
    def test_completed_partial_fill_uses_cumulative_quantity_not_duplicates(self):
        o=Order(account='DU123',clientId=21,orderRef='bm-paper-x',orderId=9,totalQuantity=7,action='BUY')
        self.ib.completed=[Trade(self.ib.contract,o,OrderStatus(status='Cancelled',filled=0))]
        e=Execution(execId='e2',acctNumber='DU123',clientId=21,orderRef='bm-paper-x',shares=2,cumQty=5,price=100)
        f=Fill(self.ib.contract,e,CommissionReport(),datetime.now(timezone.utc)); self.ib.executions=[f,f]
        s=self.broker().snapshot(); self.assertEqual(s['orders'][0]['filled'],5)

    def test_spread_deadline_rechecked_after_dispatch_journal_wait(self):
        from datetime import timedelta
        from paper_execution import OrderNotSubmitted
        broker = self.prepared()
        start = datetime.now(timezone.utc)
        deadline = start + timedelta(seconds=1)
        intent = dict(self.intent(), spread_expires_at=deadline.isoformat())
        with self.session(), patch('paper_broker.utcnow', return_value=start) as clock:
            def wait_for_journal(ref, kind, data):
                if kind == 'dispatch':
                    clock.return_value = deadline
            broker.set_submission_recorder(wait_for_journal, [])
            with self.assertRaisesRegex(OrderNotSubmitted, 'Spread recheck window expired'):
                broker.submit(intent)
        self.assertFalse(any(c[0]=='place' for c in self.ib.calls))
        self.assertNotIn(intent['ref'], broker._sent_refs)

    def test_funding_deadline_checked_after_dispatch_journal_wait(self):
        from datetime import timedelta
        from paper_execution import OrderNotSubmitted
        broker = self.prepared()
        start = datetime.now(timezone.utc)
        deadline = start + timedelta(seconds=1)
        intent = dict(self.intent(), funding_expires_at=deadline.isoformat())
        with self.session(), patch('paper_broker.utcnow', return_value=start) as clock:
            def wait_for_journal(ref, kind, data):
                if kind == 'dispatch':
                    clock.return_value = deadline
            broker.set_submission_recorder(wait_for_journal, [])
            with self.assertRaisesRegex(OrderNotSubmitted, 'funding window expired'):
                broker.submit(intent)
        self.assertFalse(any(c[0]=='place' for c in self.ib.calls))

    def test_submit_rejects_quote_expired_during_whatif(self):
        b=self.prepared(); b._quote_evidence[123]['observed_at']='2020-01-01T00:00:00+00:00'
        with self.session(), self.assertRaisesRegex(ValueError,'expired'): b.submit(self.intent())
    def test_cancel_after_restart_needs_no_contract_cache(self):
        b=self.prepared()
        with self.session(): record=b.submit(self.intent())
        b._contracts.clear(); self.assertTrue(b.cancel(record))
    def test_fresh_cash_request_subscriptions_are_closed(self):
        b=self.broker(); b.snapshot(); b.snapshot()
        self.assertEqual(sum(c[:2]==('accountUpdates',False) for c in self.ib.calls),4)
        self.assertEqual(sum(c[0]=='cancelPositions' for c in self.ib.calls),4)
    def test_requires_usd_ledger_cash(self):
        del self.ib.tags['CashBalance']
        with self.assertRaisesRegex(ValueError,'incomplete'): self.broker().snapshot()
    def test_foreign_cash_blocks_aggregate_settled_funds(self):
        original=self.ib.reqAccountUpdates
        def request(*args):
            original(*args); self.ib.accountValueEvent.emit(N(account='DU123',tag='$LEDGER-CashBalance',value='1000',currency='EUR'))
        self.ib.reqAccountUpdates=request
        with self.assertRaisesRegex(ValueError,'Foreign cash'): self.broker().snapshot()
    def test_actual_linear_v2_web_plan_uses_isolated_paper_cache(self):
        # Import with environment/restore side effects disabled, then use a disposable DB.
        with patch('dotenv.load_dotenv'), patch('evaluation_backup.recover_pending'), patch.dict(os.environ,{'USERPROFILE':self.tmp.name}):
            import web_server as web
        from test_rating_model_v2 import inputs
        path=os.path.join(self.tmp.name,'full.db')
        with patch.object(web,'DB_PATH',path), patch.dict(os.environ,{'IB_PAPER_ENABLED':'true'}):
            web.init_db(); c=web.get_db_connection()
            now=web.utcnow_iso() if hasattr(web,'utcnow_iso') else web.utc_now_iso()
            web.upsert_ib_account(c,'DU123'); c.execute("update ib_accounts set connection_profile='paper' where account_id='DU123'")
            c.execute('INSERT INTO analysis_roots(symbol,created_at,updated_at) VALUES(?,?,?)',('ABC',now,now))
            root_id=c.execute("select id from analysis_roots where symbol='ABC'").fetchone()[0]
            variables=[dict(variable='Upside',type='Bullish',driver_category='Core Driver',confidence=8,importance=10),dict(variable='Downside',type='Bearish',driver_category='Core Driver',confidence=5,importance=10)]
            web._insert_analysis_version(c,root_id,'ABC','ABC',100,'Model','Summary','Assumptions',inputs()['scenarios'],web.normalize_key_variables_for_payload(variables),'{}','test',score_methodology=web.FIVE_YEAR_OUTCOME_V2)
            c.commit(); c.close()
            b=paper_broker.PaperBroker(web); p=b.plan(b.snapshot()); row=p['rows'][0]
            self.assertEqual(row['linear_model_version'],web.LINEAR_MODEL_V2)
            self.assertEqual(row['execution_contract']['conid'],123); self.assertNotIn('execution_blocked_reason',row)
            c=web.get_db_connection()
            saved=web.load_portfolio_summary_cache(c,account_id='DU123'); c.close()
            self.assertEqual(saved['actual_cash'],50000)
    def test_completed_terminal_evidence_wins_over_stale_trade_cache(self):
        o=Order(account='DU123',clientId=21,orderRef='bm-paper-x',orderId=9,totalQuantity=7,action='BUY')
        self.ib.open=[Trade(self.ib.contract,o,OrderStatus(status='Submitted',filled=3))]
        self.ib.completed=[Trade(self.ib.contract,o,OrderStatus(status='Filled',filled=0))]
        s=self.broker().snapshot(); self.assertEqual(len(s['orders']),1)
        self.assertEqual((s['orders'][0]['status'],s['orders'][0]['filled']),('Filled',7))
    def test_reconnect_discards_timed_out_client_and_quotes_but_keeps_claims(self):
        old = self.ib
        broker = self.broker()
        broker._contracts[123] = old.contract
        broker._quote_evidence[123] = {"live":True}
        broker._quote_failures[(123,"regular")] = (0,"prior failure")
        broker._last_snapshot = {"account":broker.account}
        broker._sent_refs.add("bm-paper-kept")
        replacement = FakeIB()
        with patch("ib_insync.IB", return_value=replacement):
            broker.reconnect_for_snapshot()
        self.assertIn(("disconnect",),old.calls)
        self.assertIs(broker.ib,replacement)
        self.assertEqual(len(old.orderStatusEvent),0)
        self.assertEqual(len(replacement.orderStatusEvent),1)
        self.assertIsNone(broker._last_snapshot)
        self.assertFalse(broker._quote_evidence)
        self.assertFalse(broker._quote_failures)
        self.assertIn("bm-paper-kept",broker._sent_refs)
        data = broker.snapshot()
        self.assertEqual(data["account"],"DU123")
        self.assertIs(broker._selected_contract({"symbol":"ABC","execution_contract":{"conid":123}},data),old.contract)
        self.assertTrue(any(c[0]=="accountUpdates" for c in replacement.calls))

    def test_snapshot_reconnect_refuses_permission_or_account_changes(self):
        broker = self.broker()
        with patch.dict(os.environ, {"IB_PAPER_TRADING_ALLOWED":"true"}), self.assertRaisesRegex(ValueError,"permission"):
            broker.reconnect_for_snapshot()
        profiles = self.web.get_ib_profiles()
        profiles["paper"].port = 7498
        with patch.object(self.web, "get_ib_profiles", return_value=profiles), self.assertRaisesRegex(ValueError, "endpoint"):
            broker.reconnect_for_snapshot()
        bad = FakeIB()
        bad.accounts = ["DU999"]
        with patch("ib_insync.IB", return_value=bad), self.assertRaisesRegex(ValueError,"managed account"):
            broker.reconnect_for_snapshot()
        self.assertIn(("disconnect",),bad.calls)

    def test_timed_out_execution_read_restarts_from_positions_on_new_connection(self):
        from paper_execution import PaperEngine, PaperStore
        broker = self.broker()
        store = PaperStore(self.db)
        seen = []
        engine = PaperEngine(store, broker, invalidate_connection=lambda:seen.append("invalidate"))
        replacement = FakeIB()
        with patch.object(self.ib, "reqExecutions", side_effect=TimeoutError()), \
                patch("ib_insync.IB", return_value=replacement), \
                patch.object(engine, "_wait_for_snapshot"), \
                patch.object(replacement, "reqPositions", wraps=replacement.reqPositions) as positions, \
                patch.object(replacement, "reqExecutions", wraps=replacement.reqExecutions) as fills:
            engine.command("reconcile")
        positions.assert_called_once()
        fills.assert_called_once()
        self.assertEqual(seen, ["invalidate"])
        self.assertIs(broker.ib, replacement)
        self.assertEqual(store.control()["state"], "paused")
        self.assertEqual(store.control()["last_snapshot"]["account"], "DU123")
        self.assertEqual(store.orders(), [])

    def test_blank_snapshot_timeouts_name_the_failed_read(self):
        broker = self.broker()
        for method, label in [('reqPositions', 'positions'), ('reqAccountUpdates', 'account balances'),
                              ('reqAllOpenOrders', 'open orders'), ('reqCompletedOrders', 'completed orders'),
                              ('reqExecutions', 'executions')]:
            with self.subTest(method=method), patch.object(self.ib, method, side_effect=TimeoutError()):
                with self.assertRaisesRegex(TimeoutError, 'timed out while reading ' + label):
                    broker.snapshot()

    def test_snapshot_timeout_raises_and_closes_position_request(self):
        b=self.broker()
        def fail(): raise TimeoutError('No positionEnd')
        self.ib.reqPositions=fail
        with self.assertRaises(TimeoutError): b.snapshot()
        self.assertEqual(sum(c[0]=='cancelPositions' for c in self.ib.calls),2)
    def test_live_endpoint_and_reader_client_collision_rejected(self):
        os.environ['IB_PAPER_EXECUTION_CLIENT_ID']='20'
        with self.assertRaises(ValueError): self.broker()
        os.environ['IB_PAPER_EXECUTION_CLIENT_ID']='21'
        original=self.web.get_ib_profiles
        def collision():
            profiles=original(); profiles['paper'].port=7496; return profiles
        self.web.get_ib_profiles=collision
        with self.assertRaises(ValueError): self.broker()
        self.assertEqual(self.ib.calls,[])

    def test_fingerprint_ignores_history_and_hashes_selected_variables_settings_overlays(self):
        c=self.conn()
        c.execute('create table analysis_version_key_variables(id integer,analysis_version_id integer,variable_text text,variable_type text,driver_category text,confidence real,importance real)')
        c.execute("insert into analysis_versions values(2,'ABC',160)")
        c.execute("insert into analysis_version_key_variables values(1,1,'Old','Bullish','Core Driver',5,5)")
        c.execute("insert into analysis_version_key_variables values(2,2,'Current','Bullish','Core Driver',7,8)")
        c.execute('create table analysis_external_scenarios(id integer,analysis_version_id integer,external_weight real,scenarios_json text)')
        c.execute("insert into analysis_external_scenarios values(1,2,20,'[]')")
        c.execute('alter table analysis_versions add column raw_ai_response text')
        c.execute("update analysis_versions set raw_ai_response=? where id=1", ('historical artifact ' * 10000,))
        c.commit(); c.close()
        b=self.broker(); before=b.fingerprint()
        c=self.conn(); c.execute('update analysis_versions set expected_price=999,raw_ai_response=? where id=1',('Changed historical artifact ' * 10000,)); c.execute("update analysis_version_key_variables set confidence=1 where analysis_version_id=1"); c.commit(); c.close()
        self.assertEqual(before,b.fingerprint())
        c=self.conn(); c.execute("update analysis_version_key_variables set variable_text='Revised' where analysis_version_id=2"); c.commit(); c.close()
        variables=b.fingerprint(); self.assertNotEqual(before,variables)
        c=self.conn(); c.execute('update analysis_version_key_variables set confidence=9 where analysis_version_id=2'); c.commit(); c.close()
        confidence=b.fingerprint(); self.assertNotEqual(variables,confidence)
        c=self.conn(); c.execute("insert into app_settings values('linear_v2.max_single_stock_pct','8')"); c.commit(); c.close()
        settings=b.fingerprint(); self.assertNotEqual(confidence,settings)
        c=self.conn(); c.execute('update analysis_external_scenarios set external_weight=30'); c.commit(); c.close()
        self.assertNotEqual(settings,b.fingerprint())

    def test_definite_quote_expiry_is_not_submitted(self):
        from paper_execution import OrderNotSubmitted
        b=self.prepared(); b._quote_evidence[123]['observed_at']='2020-01-01T00:00:00+00:00'
        with self.session(), self.assertRaises(OrderNotSubmitted): b.submit(self.intent())
        self.assertNotIn(self.intent()['ref'],b._sent_refs)
    def test_definite_disabled_permission_is_not_submitted(self):
        from paper_execution import OrderNotSubmitted
        b=self.prepared(); os.environ['IB_PAPER_TRADING_ALLOWED']='false'
        with self.assertRaises(OrderNotSubmitted): b.submit(self.intent())
        self.assertNotIn(self.intent()['ref'],b._sent_refs)
    def test_socket_timeout_is_not_downgraded(self):
        from paper_execution import OrderNotSubmitted
        b=self.prepared()
        def fail(*args): raise TimeoutError('Socket receipt uncertain')
        self.ib.placeOrder=fail
        with self.session(), self.assertRaises(TimeoutError) as caught: b.submit(self.intent())
        self.assertNotIsInstance(caught.exception,OrderNotSubmitted)
        os.environ['IB_PAPER_TRADING_ALLOWED']='false'
        with self.assertRaises(Exception) as duplicate: b.submit(self.intent())
        self.assertNotIsInstance(duplicate.exception,OrderNotSubmitted)
    def test_cancel_accepts_broker_order_id_zero(self):
        b=self.prepared()
        with self.session(): record=b.submit(self.intent())
        self.ib.open[0].order.orderId=0; record['order_id']=0
        self.assertTrue(b.cancel(record))
        for invalid in (None,-1):
            record['order_id']=invalid
            with self.assertRaises(ValueError): b.cancel(record)


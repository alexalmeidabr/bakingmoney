"""Submission diagnostics never turn missing acknowledgements into safe replays."""
import json
import os
from datetime import timedelta
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from ib_insync import IB as NativeIB, OrderState, TradeLogEntry
import paper_broker
from paper_execution import PaperEngine, PaperStore, TradingBlocked, OrderNotSubmitted, submission_state, submission_issue
import test_paper_broker as fixtures
from test_paper_execution import FakeBroker, NOW, row, begin_execution_fixture


class SubmissionIssueTests(TestCase):
    def test_replayed_old_status_log_cannot_replace_the_latest_recorded_rejection(self):
        for old_code, new_code in ((201, 383), (383, 201)):
            with self.subTest(old_code=old_code, new_code=new_code):
                events = [dict(kind='error', data=dict(code=old_code, message='Earlier rejection')),
                          dict(kind='error', data=dict(code=new_code, message='Current rejection')),
                          dict(kind='status', data=dict(log=[dict(code=old_code, message='Earlier rejection')]))]
                issue = submission_issue(events)
                self.assertEqual(issue['code'], new_code)
                self.assertEqual(issue['message'], 'Current rejection')

    def test_sdk_log_is_a_fallback_when_no_rejection_callback_was_recorded(self):
        events = [dict(kind='error', data=dict(code=399, message='Advisory message')),
                  dict(kind='status', data=dict(log=[dict(code=383, message='Size Limit 500')]))]
        self.assertEqual(submission_issue(events)['code'], 383)

    def test_recorded_rejection_remains_primary_when_a_later_warning_arrives(self):
        events = [dict(kind='error', data=dict(code=383, message='Size Limit 500')),
                  dict(kind='error', data=dict(code=399, message='Advisory message'))]
        self.assertEqual(submission_issue(events)['code'], 383)


class SubmissionBoundaryTests(fixtures.BrokerFixture):
    prepared = fixtures.DispatchTests.prepared
    session = fixtures.DispatchTests.session

    def recorded_broker(self, journal='journal.db'):
        broker = self.prepared()
        self.store = PaperStore(Path(self.tmp.name) / journal)
        self.store.change(lambda c: c.update(state='manual'))
        cycle_id = self.store.new_cycle({'rows': [{'symbol': 'ABC'}]}, 'manual:test', False)
        intent = self.store.claim(self.store.cycle(cycle_id), self.intent(), NOW)
        broker.set_submission_recorder(self.store.order_evidence, self.store.orders())
        return broker, intent

    def test_quote_expiring_during_dispatch_write_is_not_submitted(self):
        broker, intent = self.recorded_broker()
        clock = [paper_broker.utcnow()]
        broker._quote_evidence[123]['observed_at'] = clock[0].isoformat()
        persist = broker._submission_sink
        def delayed(ref, kind, data):
            persist(ref, kind, data)
            if kind == 'dispatch': clock[0] += timedelta(seconds=11)
        broker._submission_sink = delayed
        with patch('paper_broker.utcnow', side_effect=lambda: clock[0]), self.session():
            with self.assertRaisesRegex(OrderNotSubmitted, 'expired'): broker.submit(intent)
        self.assertFalse(any(c[0] == 'place' for c in self.ib.calls))
        self.assertNotIn(intent['ref'], broker._sent_refs)
        self.assertEqual(self.store.orders()[0]['submission'][0]['kind'], 'dispatch')

    def test_session_closing_during_dispatch_write_is_not_submitted(self):
        for session in ('regular', 'extended'):
            with self.subTest(session=session):
                broker, intent = self.recorded_broker(f'session-{session}.db')
                intent['trading_session'] = session
                clock = [paper_broker.utcnow()]
                broker._quote_evidence[123].update(observed_at=clock[0].isoformat(),
                    trading_session=session, regular_hours=session == 'regular', session_allowed=True,
                    session_start=(clock[0] - timedelta(minutes=1)).isoformat(),
                    session_end=(clock[0] + timedelta(seconds=1)).isoformat())
                persist = broker._submission_sink
                def delayed(ref, kind, data):
                    persist(ref, kind, data)
                    if kind == 'dispatch': clock[0] += timedelta(seconds=2)
                broker._submission_sink = delayed
                with patch('paper_broker.utcnow', side_effect=lambda: clock[0]), self.session():
                    with self.assertRaisesRegex(OrderNotSubmitted, 'closed'): broker.submit(intent)
                self.assertFalse(any(c[0] == 'place' for c in self.ib.calls))
                self.assertNotIn(intent['ref'], broker._sent_refs)

    def test_permission_revoked_during_dispatch_write_is_not_submitted(self):
        broker, intent = self.recorded_broker()
        persist = broker._submission_sink
        def revoked(ref, kind, data):
            persist(ref, kind, data)
            if kind == 'dispatch': os.environ['IB_PAPER_TRADING_ALLOWED'] = 'false'
        broker._submission_sink = revoked
        with self.session(), self.assertRaisesRegex(OrderNotSubmitted, 'disabled'): broker.submit(intent)
        self.assertFalse(any(c[0] == 'place' for c in self.ib.calls))
        self.assertNotIn(intent['ref'], broker._sent_refs)

    def test_stricter_configured_quote_age_is_checked_after_the_write(self):
        broker, intent = self.recorded_broker()
        broker._quote_age_limit = 1
        clock = [paper_broker.utcnow()]
        broker._quote_evidence[123]['observed_at'] = clock[0].isoformat()
        persist = broker._submission_sink
        def delayed(ref, kind, data):
            persist(ref, kind, data)
            if kind == 'dispatch': clock[0] += timedelta(seconds=2)
        broker._submission_sink = delayed
        with patch('paper_broker.utcnow', side_effect=lambda: clock[0]), self.session():
            with self.assertRaisesRegex(OrderNotSubmitted, 'expired'): broker.submit(intent)
        self.assertFalse(any(c[0] == 'place' for c in self.ib.calls))

    def test_halt_or_unmarketable_quote_after_dispatch_write_is_not_submitted(self):
        for label, change in [('halted', {'halted': True}), ('unmarketable', {'ask': 101})]:
            with self.subTest(label=label):
                broker, intent = self.recorded_broker(f'quote-{label}.db')
                persist = broker._submission_sink
                def changed(ref, kind, data):
                    persist(ref, kind, data)
                    if kind == 'dispatch': broker._quote_evidence[123].update(change)
                broker._submission_sink = changed
                with self.session(), self.assertRaises(OrderNotSubmitted): broker.submit(intent)
                self.assertFalse(any(c[0] == 'place' for c in self.ib.calls))

    def test_exact_dispatch_flags_are_durable_before_the_socket_call(self):
        broker, intent = self.recorded_broker()
        original = self.ib.placeOrder
        def place(c, order):
            recorded = PaperStore(self.store.path).orders()[0]['submission'][0]
            self.assertEqual(recorded['kind'], 'dispatch')
            self.assertEqual(recorded['data']['order_id'], order.orderId)
            self.assertEqual(recorded['data']['ref'], intent['ref'])
            self.assertEqual((recorded['data']['transmit'], recorded['data']['what_if']), (True, False))
            self.assertEqual((recorded['data']['exchange'], recorded['data']['tif']), ('SMART', 'DAY'))
            return original(c, order)
        self.ib.placeOrder = place
        with self.session(): broker.submit(intent)
        self.assertEqual([x['kind'] for x in self.store.orders()[0]['submission']], ['dispatch', 'return'])

    def test_delayed_warnings_are_correlated_to_the_actual_order_after_return(self):
        broker, intent = self.recorded_broker()
        with self.session(): remote = broker.submit(intent)
        order_id = remote['order_id']
        self.ib.errorEvent.emit(order_id + 1, 399, 'Another request', self.ib.contract)
        self.ib.errorEvent.emit(-1, 2100, 'Account subscription changed', None)
        self.ib.errorEvent.emit(order_id, 399, '<b>Exact caution</b>', self.ib.contract)
        events = PaperStore(self.store.path).orders()[0]['submission']
        errors = [x['data'] for x in events if x['kind'] == 'error']
        self.assertEqual(errors, [{'order_id': order_id, 'code': 399, 'message': '<b>Exact caution</b>'}])
        json.dumps(self.store.status(), allow_nan=False)

    def test_size_limit_callback_is_correlated_and_never_retransmits(self):
        broker, intent = self.recorded_broker()
        with self.session(): remote = broker.submit(intent)
        order_id = remote['order_id']
        self.ib.errorEvent.emit(order_id + 1, 383, 'Unrelated order', self.ib.contract)
        self.assertNotIn(intent['ref'], broker._submission_rejections)
        self.ib.errorEvent.emit(order_id, 383, '719 exceeds Size Limit 500', self.ib.contract)
        self.assertIn(intent['ref'], broker._submission_rejections)
        observed = broker._order(self.ib.open[0])
        observed['identity_source'] = 'local_cache'
        self.assertEqual(submission_state(observed, 0, intent['quantity'])[0], 'REJECTION_PENDING')
        self.assertEqual(self.store.orders()[0]['broker_issue']['code'], 383)
        with self.session(), self.assertRaisesRegex(ValueError, 'already dispatched'):
            broker.submit(intent)

    def test_status_callbacks_and_raw_open_order_warnings_survive_reload(self):
        broker, intent = self.recorded_broker()
        with self.session(): remote = broker.submit(intent)
        trade = self.ib.open[0]
        trade.order.transmit = False
        self.ib.openOrderEvent.emit(trade)
        broker._native_open_order = lambda *a: None
        broker._raw_submission_open_order(remote['order_id'], trade.contract, trade.order,
                                         OrderState(status='PendingSubmit', warningText='Precaution requires review'))
        self.ib.orderStatusEvent.emit(trade)
        events = PaperStore(self.store.path).orders()[0]['submission']
        self.assertTrue(any(x['kind'] == 'warning' and x['data']['warning'] == 'Precaution requires review' for x in events))
        self.assertTrue(any(x['kind'] == 'status' and x['data']['transmit'] is False for x in events))
        observed = broker.snapshot()['orders'][0]
        self.assertEqual(submission_state(observed, 0, intent['quantity'])[0], 'UNTRANSMITTED')

    def test_foreign_callback_cannot_be_attached_to_the_owned_intent(self):
        broker, intent = self.recorded_broker()
        with self.session(): broker.submit(intent)
        trade = self.ib.open[0]
        trade.order.orderRef = 'foreign'
        self.ib.orderStatusEvent.emit(trade)
        self.assertFalse(any(x['kind'] == 'status' for x in self.store.orders()[0]['submission']))

    def test_socket_failure_retains_the_attempt_and_never_resends(self):
        broker, intent = self.recorded_broker()
        self.ib.placeOrder = lambda *a: (_ for _ in ()).throw(TimeoutError('Acknowledgement lost'))
        with self.session(), self.assertRaises(TimeoutError): broker.submit(intent)
        self.assertEqual([x['kind'] for x in self.store.orders()[0]['submission']], ['dispatch', 'exception'])
        self.assertEqual(PaperStore(self.store.path).orders()[0]['order_id'], 42)
        with self.session(), self.assertRaisesRegex(ValueError, 'already dispatched'): broker.submit(intent)

    def test_failed_write_before_socket_is_proven_not_dispatched(self):
        broker, intent = self.recorded_broker()
        broker._submission_sink = lambda *a: (_ for _ in ()).throw(OSError('Journal unavailable'))
        with self.session(), self.assertRaises(OrderNotSubmitted): broker.submit(intent)
        self.assertFalse(any(c[0] == 'place' for c in self.ib.calls))
        self.assertNotIn(intent['ref'], broker._sent_refs)

    def test_failed_delayed_evidence_write_latches_the_owner_guard(self):
        broker, intent = self.recorded_broker()
        with self.session(): broker.submit(intent)
        broker._submission_sink = lambda *a: (_ for _ in ()).throw(OSError('Journal unavailable'))
        with self.assertRaises(OSError): broker._submission_error(self.ib.open[0].order.orderId, 399, 'Warning')
        with self.assertRaisesRegex(ValueError, 'could not be persisted'): broker.snapshot()

    def test_cached_rejection_is_retained_when_broker_queries_omit_it(self):
        broker, intent = self.recorded_broker()
        with self.session(): broker.submit(intent)
        trade = self.ib.open[0]
        trade.orderStatus.status = 'Cancelled'
        trade.log.append(TradeLogEntry(NOW, 'Cancelled', 'Order rejected', 201))
        self.ib.trades = lambda: [trade]
        self.ib.reqAllOpenOrders = lambda: []
        self.ib.reqCompletedOrders = lambda *a: []
        remote = broker.snapshot()['orders'][0]
        self.assertEqual(remote['identity_source'], 'local_cache')
        self.assertEqual(submission_state(remote, 0, intent['quantity'])[0], 'REJECTION_PENDING')

    def test_fresh_open_order_callback_cannot_promote_a_cached_size_limit_cancellation(self):
        from copy import copy
        broker, intent = self.recorded_broker()
        with self.session(): broker.submit(intent)
        trade = self.ib.open[0]
        trade.orderStatus.status = 'Cancelled'
        trade.log.append(TradeLogEntry(NOW, 'Cancelled', 'Size Limit 500', 383))
        self.ib.errorEvent.emit(trade.order.orderId, 383, 'Size Limit 500', trade.contract)
        native = NativeIB()
        key = native.wrapper.orderKey(trade.order.clientId, trade.order.orderId, trade.order.permId)
        native.wrapper.trades[key] = trade
        broker._native_open_order = native.wrapper.openOrder
        raw_status, transmit, raw_quantity = ['Submitted'], [True], [trade.order.totalQuantity]
        def query():
            native.wrapper._results['openOrders'] = []
            # ib_insync reuses the Trade and leaves its old Cancelled status.
            order = copy(trade.order)
            order.transmit = transmit[0]
            order.totalQuantity = raw_quantity[0]
            broker._raw_submission_open_order(trade.order.orderId, trade.contract, order,
                                              OrderState(status=raw_status[0]))
            return native.wrapper._results.pop('openOrders')
        self.ib.reqAllOpenOrders = query
        self.ib.trades = lambda: [trade]
        self.ib.reqCompletedOrders = lambda *a: []
        for status, send, expected in [('Submitted', True, 'SUBMITTED'),
                                       ('PendingSubmit', False, 'UNTRANSMITTED'),
                                       ('Cancelled', True, 'CANCELLED')]:
            with self.subTest(status=status):
                raw_status[0], transmit[0] = status, send
                observed = broker.snapshot()['orders'][0]
                self.assertEqual(observed['status'], status)
                self.assertEqual(observed['broker_details']['transmit'], send)
                self.assertEqual(submission_state(observed, 0, intent['quantity'])[0], expected)
                self.assertIsNone(broker._open_snapshot)
        # A previous query's raw callback cannot authenticate a later SDK result.
        self.ib.reqAllOpenOrders = lambda: [trade]
        observed = broker.snapshot()['orders'][0]
        self.assertEqual(observed['identity_source'], 'local_cache')
        self.assertEqual(submission_state(observed, 0, intent['quantity'])[0], 'REJECTION_PENDING')
        self.ib.reqAllOpenOrders = query
        raw_quantity[0] = float('nan')
        with self.assertRaisesRegex(ValueError, 'Invalid fresh open-order callback'):
            broker.snapshot()
        self.assertIsNone(broker._open_snapshot)
        with self.session(), self.assertRaisesRegex(ValueError, 'already dispatched'):
            broker.submit(intent)

    def test_native_sdk_rejection_after_dispatch_is_not_a_confirmed_cancellation(self):
        broker, intent = self.recorded_broker()
        native = NativeIB()
        native.wrapper.clientId = 21
        native.client.getReqId = lambda: 5021
        native.client.placeOrder = lambda *a: None
        native.isConnected = lambda: True
        native.managedAccounts = lambda: ['DU123']
        native.reqContractDetails = self.ib.reqContractDetails
        native.reqMarketRule = self.ib.reqMarketRule
        native.errorEvent += broker._submission_error
        native.orderStatusEvent += broker._submission_status
        native.openOrderEvent += broker._submission_open_order
        native.sleep = lambda *a: native.wrapper.error(5021, 201, 'Order rejected by TWS precaution', '{"reason":"test"}')
        broker.ib = native
        with self.session(): remote = broker.submit(intent)
        # ib_insync maps the error to Cancelled locally. It is not a broker cancel receipt.
        self.assertEqual(remote['status'], 'Cancelled')
        self.assertEqual(submission_state(remote, 0, intent['quantity'])[0], 'REJECTION_PENDING')
        events = PaperStore(self.store.path).orders()[0]['submission']
        self.assertTrue(any(x['kind'] == 'error' and x['data']['code'] == 201 for x in events))
        self.assertTrue(any(x['kind'] == 'status' and x['data']['advanced_error'] == '{"reason":"test"}' for x in events))

    def test_native_open_order_callback_retains_warning_text_lost_by_trade_object(self):
        broker, intent = self.recorded_broker()
        native = NativeIB(); native.wrapper.clientId = 21
        native.client.getReqId = lambda: 5021
        native.client.placeOrder = lambda *a: None
        native.isConnected = lambda: True; native.managedAccounts = lambda: ['DU123']
        native.reqContractDetails = self.ib.reqContractDetails
        native.reqMarketRule = self.ib.reqMarketRule
        native.sleep = lambda *a: None
        broker.ib = native
        broker._native_open_order = native.wrapper.openOrder
        native.wrapper.openOrder = broker._raw_submission_open_order
        native.openOrderEvent += broker._submission_open_order
        with self.session(): broker.submit(intent)
        trade = native.trades()[0]
        trade.order.transmit = False
        native.wrapper.openOrder(5021, trade.contract, trade.order,
                                 OrderState(status='PendingSubmit', warningText='Exact raw openOrder warning'))
        events = PaperStore(self.store.path).orders()[0]['submission']
        self.assertTrue(any(x['kind'] == 'warning' and x['data']['warning'] == 'Exact raw openOrder warning' for x in events))

    def test_durable_dispatch_is_still_returned_after_many_later_callbacks(self):
        broker, intent = self.recorded_broker()
        with self.session(): broker.submit(intent)
        for i in range(60): self.store.order_evidence(intent['ref'], 'error', {'code': 399, 'message': str(i)})
        events = self.store.status()['orders'][0]['submission']
        self.assertEqual(len(events), 51)
        self.assertEqual(events[0]['kind'], 'dispatch')

    def test_restart_binds_the_write_ahead_id_even_when_dispatch_never_returned(self):
        broker, intent = self.recorded_broker()
        original = self.ib.placeOrder
        def accepted_then_lost(c, order):
            original(c, order)
            raise TimeoutError('Lost return')
        self.ib.placeOrder = accepted_then_lost
        with self.session(), self.assertRaises(TimeoutError): broker.submit(intent)
        restarted = self.broker()
        restarted.set_submission_recorder(self.store.order_evidence, PaperStore(self.store.path).orders(active=True))
        self.assertEqual(restarted._submission_ids[42]['ref'], intent['ref'])
        restarted._submission_error(42, 201, 'Late rejection after reconnect', self.ib.contract)
        self.assertEqual(self.store.orders()[0]['submission'][-1]['data']['code'], 201)



class SubmissionRecoveryTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.store = PaperStore(Path(temp.name) / 'paper.db')
        self.broker = FakeBroker()
        self.engine = PaperEngine(self.store, self.broker, clock=lambda: NOW)
        self.engine.startup(); self.store.configure({'schedule_mode': 'manual'})
        begin_execution_fixture(self.engine); self.engine.step()
        self.intent = self.store.orders()[0]

    def remote(self, **patches):
        remote = self.broker.data['orders'][0]
        remote.update(patches)
        return remote

    def test_untracked_cache_only_terminal_order_keeps_execution_held(self):
        remote = self.remote(status='Cancelled', identity_source='api')
        self.broker.data['orders'].append(dict(remote, ref='external-order', conid=987,
                                              identity_source='local_cache'))
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertIn('external or untracked', self.store.control()['reason'])
        with self.assertRaises(TradingBlocked):
            self.engine.reconcile()
        self.assertEqual(len(self.broker.sent), 1)

    def test_size_limit_error_survives_absent_history_restart_and_many_callbacks(self):
        message = 'Order size of 719 exceeds the Size Limit of 500. Check Global Configuration/Presets.'
        self.store.order_evidence(self.intent['ref'], 'error', {'code': 383, 'message': message})
        # A later warning and repeated status observations must not hide the rejection.
        self.store.order_evidence(self.intent['ref'], 'error', {'code': 399, 'message': 'Later warning'})
        for i in range(60):
            self.store.order_evidence(self.intent['ref'], 'status', {'status': 'Cancelled', 'sequence': i})
        self.broker.data['orders'] = []
        reserved = self.store.buy_commitments(self.broker.account)
        turnover = self.store.daily_used(NOW)
        restarted = PaperEngine(PaperStore(self.store.path), self.broker, clock=lambda: NOW)
        restarted.startup()
        for _ in range(3):
            restarted.reconcile(strict=False)
        saved = self.store.orders()[0]
        self.assertEqual(saved['state'], 'REJECTION_PENDING')
        self.assertEqual(saved['broker_issue']['code'], 383)
        self.assertIn(message, saved['reason'])
        self.assertIn('cash and turnover remain reserved', saved['reason'])
        self.assertIn('Size Limit', saved['broker_issue']['guidance'])
        self.assertIn('TWS error 383', self.store.control()['reason'])
        self.assertEqual(self.store.buy_commitments(self.broker.account), reserved)
        self.assertEqual(self.store.daily_used(NOW), turnover)
        for action in ('preview', 'run', 'arm'):
            with self.assertRaises(TradingBlocked):
                restarted.command(action, account=self.broker.account)
        self.assertEqual(len(self.broker.sent), 1)
        public = self.store.status()
        for order in [public['orders'][0], public['open_orders'][0], public['current_plan']['orders'][0]]:
            self.assertEqual(order['broker_issue']['message'], message)

    def test_size_limit_cache_rejection_stays_reserved_until_fresh_terminal_receipt(self):
        reserved = self.store.buy_commitments(self.broker.account)
        remote = self.remote(status='Cancelled', identity_source='local_cache',
            broker_details={'transmit': True, 'what_if': False,
                            'log': [{'code': 383, 'message': '719 exceeds Size Limit 500'}]})
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.orders()[0]['state'], 'REJECTION_PENDING')
        self.assertEqual(self.store.buy_commitments(self.broker.account), reserved)
        remote.update(identity_source='api')
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.orders()[0]['state'], 'CANCELLED')
        self.assertIn('TWS error 383', self.store.orders()[0]['reason'])
        self.assertNotIn('guidance', self.store.orders()[0]['broker_issue'])
        self.assertEqual(self.store.buy_commitments(self.broker.account), 0)
        self.assertEqual(len(self.broker.sent), 1)

    def test_size_limit_error_cannot_override_verified_full_execution(self):
        self.witnessed_cached_fill()
        self.store.order_evidence(self.intent['ref'], 'error', {'code': 383, 'message': 'Earlier size limit'})
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.orders()[0]['state'], 'FILLED')
        self.assertNotIn('guidance', self.store.orders()[0]['broker_issue'])
        self.assertEqual(len(self.broker.sent), 1)

    def test_partial_execution_with_size_limit_error_keeps_remaining_intent_held(self):
        self.witnessed_cached_fill(fraction=.5)
        remote = self.broker.data['orders'][0]
        remote.update(status='Cancelled', filled=self.intent['quantity'] * .5)
        self.store.order_evidence(self.intent['ref'], 'error', {'code': 383, 'message': 'Size Limit 500'})
        self.engine.reconcile(strict=False)
        saved = self.store.orders()[0]
        self.assertEqual(saved['state'], 'REJECTION_PENDING')
        self.assertEqual(saved['filled'], self.intent['quantity'] * .5)
        self.assertIn('manual absence review is unavailable', saved['reason'])
        self.assertNotIn('Review unresolved order', saved['reason'])
        self.assertIn('reported fills', saved['broker_issue']['guidance'])
        self.assertNotIn('Review unresolved order', saved['broker_issue']['guidance'])
        self.assertGreater(self.store.buy_commitments(self.broker.account), 0)
        self.assertEqual(len(self.store.status()['fills']), 1)
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertEqual(len(self.broker.sent), 1)

    def test_recorded_rejection_wins_over_repeated_older_sdk_log_during_reconciliation(self):
        reserved = self.store.buy_commitments(self.broker.account)
        for old_code, new_code in ((201, 383), (383, 201)):
            with self.subTest(old_code=old_code, new_code=new_code):
                self.store.order_evidence(self.intent['ref'], 'error', dict(code=old_code, message='Earlier rejection'))
                self.store.order_evidence(self.intent['ref'], 'error', dict(code=new_code, message='Current rejection'))
                self.remote(status='Cancelled', identity_source='local_cache',
                    broker_details={'transmit': True, 'what_if': False,
                                    'log': [dict(code=old_code, message='Earlier rejection')]})
                for _ in range(2):
                    self.engine.reconcile(strict=False)
                saved = self.store.orders()[0]
                self.assertEqual(saved['state'], 'REJECTION_PENDING')
                self.assertEqual(saved['broker_issue']['code'], new_code)
                self.assertIn(f'TWS error {new_code}: Current rejection', saved['reason'])
                self.assertEqual(self.store.buy_commitments(self.broker.account), reserved)
        self.assertEqual(len(self.broker.sent), 1)

    def test_size_limit_diagnostic_does_not_bypass_identity_or_whatif_checks(self):
        remote = self.remote(status='Cancelled', identity_source='local_cache',
            broker_details={'log': [{'code': 383, 'message': 'Size Limit 500'}], 'what_if': True})
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.orders()[0]['state'], 'UNCERTAIN')
        remote['broker_details']['what_if'] = False
        remote['quantity'] += 1
        with self.assertRaisesRegex(TradingBlocked, 'identity differs'):
            self.engine.reconcile()
        self.assertGreater(self.store.buy_commitments(self.broker.account), 0)


    def witnessed_cached_fill(self, *, fraction=1, positions_match=True):
        qty = self.intent['quantity'] * fraction
        self.remote(status='Filled', filled=self.intent['quantity'], identity_source='local_cache',
                    broker_details={'transmit': True, 'what_if': False, 'log': []})
        self.broker.data['fills'] = [dict(exec_id='verified-fill', ref=self.intent['ref'],
            account=self.intent['account'], client_id=self.intent['client_id'], perm_id=self.intent['perm_id'],
            conid=self.intent['conid'], quantity=qty, cum_qty=qty, price=self.intent['limit_price'],
            commission=1, time=NOW.isoformat())]
        self.broker.data['positions'] = {str(self.intent['conid']): dict(symbol=self.intent['symbol'],
            conid=self.intent['conid'], quantity=qty if positions_match else 0, sec_type='STK', currency='USD')}

    def test_full_execution_proof_resolves_cached_fill_without_completed_receipt(self):
        self.witnessed_cached_fill()
        self.engine.reconcile()
        self.engine.reconcile()
        saved = self.store.orders()[0]
        self.assertEqual((saved['state'], saved['filled'], saved['reason']), ('FILLED', self.intent['quantity'], None))
        self.assertEqual(self.store.execution_totals(), {str(self.intent['conid']): self.intent['quantity']})
        self.assertEqual(self.store.buy_commitments(self.broker.account), 0)
        self.assertEqual(len(self.broker.sent), 1)

    def test_cached_fill_recovery_survives_restart_without_a_new_execution_callback(self):
        self.witnessed_cached_fill()
        self.engine.reconcile()
        self.broker.data['fills'] = []  # The independently validated original is durable.
        reloaded = PaperStore(self.store.path)
        engine = PaperEngine(reloaded, self.broker, clock=lambda: NOW)
        engine.startup(); engine.reconcile()
        self.assertEqual(reloaded.orders()[0]['state'], 'FILLED')
        self.assertEqual(len(self.broker.sent), 1)

    def test_incomplete_execution_proof_cannot_release_cached_fill_reservation(self):
        self.witnessed_cached_fill(fraction=.5)
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.orders()[0]['state'], 'UNCERTAIN')
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertGreater(self.store.buy_commitments(self.broker.account), 0)
        self.assertEqual(len(self.broker.sent), 1)

    def test_duplicate_partial_reports_with_full_cumqty_do_not_prove_a_full_fill(self):
        self.witnessed_cached_fill(fraction=.5)
        self.broker.data['fills'][0]['cum_qty'] = self.intent['quantity']
        self.broker.data['fills'] *= 2
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.orders()[0]['state'], 'UNCERTAIN')
        self.assertEqual(self.store.execution_totals(), {str(self.intent['conid']): self.intent['quantity'] / 2})
        self.assertEqual(self.store.control()['state'], 'paused')

    def test_full_execution_proof_does_not_accept_a_whatif_as_an_order_receipt(self):
        self.witnessed_cached_fill()
        self.broker.data['orders'][0]['broker_details']['what_if'] = True
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.orders()[0]['state'], 'UNCERTAIN')
        self.assertEqual(self.store.control()['state'], 'paused')

    def test_full_execution_does_not_bypass_a_holdings_mismatch(self):
        self.witnessed_cached_fill(positions_match=False)
        self.store.pause('Test paused before reconciliation')
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertIn('holdings changed outside verified executions', self.store.control()['reason'])
        self.assertEqual(len(self.broker.sent), 1)

    def test_execution_identity_conflict_is_still_rejected_before_fill_recovery(self):
        self.witnessed_cached_fill()
        self.broker.data['fills'][0]['client_id'] = 999
        with self.assertRaisesRegex(TradingBlocked, 'Execution account/client/contract mismatch'):
            self.engine.reconcile()
        self.assertNotEqual(self.store.orders()[0]['state'], 'FILLED')

    def test_untransmitted_retains_cash_and_blocks_rearm_after_restart(self):
        reserved = self.store.buy_commitments(self.broker.account)
        self.remote(status='PendingSubmit', broker_details={'transmit': False})
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.orders()[0]['state'], 'UNTRANSMITTED')
        self.assertEqual(self.store.buy_commitments(self.broker.account), reserved)
        reloaded = PaperStore(self.store.path)
        recovered = PaperEngine(reloaded, self.broker, clock=lambda: NOW)
        recovered.startup(); recovered.reconcile(strict=False)
        with self.assertRaises(TradingBlocked): recovered.command('run', account=self.broker.account)
        self.assertEqual(len(self.broker.sent), 1)

    def test_cache_only_rejection_reserves_cash_until_authoritative_confirmation(self):
        reserved = self.store.buy_commitments(self.broker.account)
        remote = self.remote(status='Cancelled', identity_source='local_cache',
                             broker_details={'log': [{'code': 201, 'message': 'Rejected'}]})
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.orders()[0]['state'], 'REJECTION_PENDING')
        self.assertEqual(self.store.buy_commitments(self.broker.account), reserved)
        remote.update(status='Inactive', identity_source='api')
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.orders()[0]['state'], 'REJECTED')
        self.assertEqual(self.store.buy_commitments(self.broker.account), 0)
        self.assertEqual(len(self.broker.sent), 1)

    def test_missing_history_stays_unknown_with_the_original_evidence_intact(self):
        self.store.order_evidence(self.intent['ref'], 'error', {'code': 399, 'message': 'Original warning'})
        reserved = self.store.buy_commitments(self.broker.account)
        self.broker.data['orders'] = []
        self.engine.reconcile(strict=False)
        saved = PaperStore(self.store.path).orders()[0]
        self.assertEqual(saved['state'], 'UNCERTAIN')
        self.assertIn('Not found', saved['reason'])
        self.assertEqual(saved['submission'][0]['data']['message'], 'Original warning')
        self.assertEqual(self.store.buy_commitments(self.broker.account), reserved)

    def test_inactive_without_broker_receipt_is_not_proof_of_rejection(self):
        self.remote(status='Inactive', identity_source='local_cache', broker_details={'log': []})
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.orders()[0]['state'], 'UNCERTAIN')
        self.assertGreater(self.store.buy_commitments(self.broker.account), 0)

    def test_whatif_result_cannot_acknowledge_an_execution(self):
        self.remote(status='PreSubmitted', broker_details={'what_if': True})
        self.engine.reconcile(strict=False)
        self.assertEqual(self.store.orders()[0]['state'], 'UNCERTAIN')
        self.assertIn('what-if', self.store.orders()[0]['reason'])

    def test_unacknowledged_outgoing_transmit_true_does_not_prove_untransmitted(self):
        remote = self.remote(status='PendingSubmit', identity_source='local_cache', perm_id=0,
                             broker_details={'transmit': True})
        self.assertEqual(submission_state(remote, 0, self.intent['quantity'])[0], 'SUBMITTING')
        remote['broker_details']['transmit'] = False
        self.assertEqual(submission_state(remote, 0, self.intent['quantity'])[0], 'SUBMITTING')

    def test_identity_conflicts_still_stop_reconciliation(self):
        self.remote(status='PendingSubmit', conid=999, broker_details={'transmit': False})
        with self.assertRaisesRegex(TradingBlocked, 'identity'): self.engine.reconcile()

    def test_response_caps_do_not_delete_original_evidence(self):
        for i in range(60): self.store.order_evidence(self.intent['ref'], 'error', {'code': 399, 'message': str(i)})
        self.assertEqual(len(self.store.status()['orders'][0]['submission']), 50)
        with self.store.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM paper_order_evidence').fetchone()[0], 60)

    def test_untransmitted_first_order_stops_the_remaining_cycle_without_replay(self):
        fresh = PaperStore(self.store.path.with_name('multi.db'))
        broker = FakeBroker()
        original_plan, original_submit = broker.plan, broker.submit
        def plan(*a, **kw):
            result = original_plan(*a, **kw)
            result['rows'].append(dict(row(), symbol='BBB'))
            return result
        def submit(intent):
            remote = original_submit(intent)
            remote.update(status='PendingSubmit', broker_details={'transmit': False})
            return remote
        broker.plan, broker.submit = plan, submit
        engine = PaperEngine(fresh, broker, clock=lambda: NOW)
        engine.startup(); fresh.configure({'schedule_mode': 'manual'})
        begin_execution_fixture(engine); engine.step(); engine.step()
        self.assertEqual(len(broker.sent), 1)
        self.assertEqual(fresh.control()['state'], 'paused')
        self.assertEqual(fresh.orders()[0]['state'], 'UNTRANSMITTED')
        self.assertGreater(fresh.buy_commitments(broker.account), 0)
        self.assertEqual(fresh.status()['current_plan']['state'], 'abandoned')


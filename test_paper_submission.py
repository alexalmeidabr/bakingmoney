"""Submission diagnostics never turn missing acknowledgements into safe replays."""
import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from ib_insync import IB as NativeIB, OrderState, TradeLogEntry
from paper_execution import PaperEngine, PaperStore, TradingBlocked, OrderNotSubmitted, submission_state
import test_paper_broker as fixtures
from test_paper_execution import FakeBroker, NOW, row


class SubmissionBoundaryTests(fixtures.BrokerFixture):
    prepared = fixtures.DispatchTests.prepared
    session = fixtures.DispatchTests.session

    def recorded_broker(self):
        broker = self.prepared()
        self.store = PaperStore(Path(self.tmp.name) / 'journal.db')
        self.store.change(lambda c: c.update(state='manual'))
        cycle_id = self.store.new_cycle({'rows': [{'symbol': 'ABC'}]}, 'manual:test', False)
        intent = self.store.claim(self.store.cycle(cycle_id), self.intent(), NOW)
        broker.set_submission_recorder(self.store.order_evidence, self.store.orders())
        return broker, intent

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
        self.engine.command('run', account=self.broker.account); self.engine.step()
        self.intent = self.store.orders()[0]

    def remote(self, **patches):
        remote = self.broker.data['orders'][0]
        remote.update(patches)
        return remote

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
        engine.command('run', account=broker.account); engine.step(); engine.step()
        self.assertEqual(len(broker.sent), 1)
        self.assertEqual(fresh.control()['state'], 'paused')
        self.assertEqual(fresh.orders()[0]['state'], 'UNTRANSMITTED')
        self.assertGreater(fresh.buy_commitments(broker.account), 0)
        self.assertEqual(fresh.status()['current_plan']['state'], 'abandoned')


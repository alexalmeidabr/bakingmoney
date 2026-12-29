"""Native SDK callbacks with no socket, broker account or live database access."""
import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import logging
import unittest
from unittest.mock import Mock, patch

from ib_insync import IB, CommissionReport, Execution, Order, OrderStatus, Stock, Trade

from broker_logging import install_paper_snapshot_logging


class SnapshotLoggingTests(unittest.TestCase):
    def setUp(self):
        try:
            previous = asyncio.get_event_loop()
        except RuntimeError:
            previous = None
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.addCleanup(asyncio.set_event_loop, previous)
        self.addCleanup(self.loop.close)
        self.ib = IB()
        self.ib.client.send = Mock()
        self.logger = self.ib.wrapper._logger
        self.contract = Stock('ABC', 'SMART', 'USD', conId=123)
        self.execution = Execution(execId='fill-1', acctNumber='DU123', clientId=21,
                                   orderId=7, permId=17, shares=3, price=100, cumQty=3,
                                   time=datetime(2026, 12, 29, 16, tzinfo=timezone.utc))
        self.commission = CommissionReport(execId='fill-1', commission=1, currency='USD')
        install_paper_snapshot_logging(self.ib, 'DU123')
        self.next_id = 100

    def historical(self, report=None, contract=None):
        self.next_id += 1
        future = self.ib.wrapper.startReq(self.next_id)
        self.ib.wrapper.execDetails(self.next_id, contract or self.contract,
                                   replace(report or self.execution))
        self.ib.wrapper.execDetailsEnd(self.next_id)
        return future.result()

    def commission_report(self, report=None):
        self.ib.wrapper.commissionReport(replace(report or self.commission))

    def warning(self, ib=None, code=2100, message=None, req_id=-1):
        (ib or self.ib).wrapper.error(req_id, code,
            message or 'API client has been unsubscribed from account data.', '')

    def cancel(self):
        self.ib.client.reqAccountUpdates(True, 'DU123')
        self.ib.client.reqAccountUpdates(False, 'DU123')

    def test_repeated_history_is_debug_but_every_requested_fill_is_returned(self):
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            first = self.historical()
            repeated = self.historical()
        self.assertEqual([r.levelno for r in logs.records], [logging.INFO, logging.DEBUG])
        self.assertEqual(len(first), 1)
        self.assertEqual(len(repeated), 1)
        self.assertEqual(first[0].execution, repeated[0].execution)
        self.assertEqual(len(self.ib.fills()), 1)

    def test_new_fill_execution_correction_and_contract_change_remain_visible(self):
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            self.historical()
            self.historical(replace(self.execution, execId='fill-2'))
            self.historical(replace(self.execution, price=101))
            self.historical(replace(self.execution, price=101),
                            Stock('XYZ', 'SMART', 'USD', conId=456))
        self.assertEqual([r.levelno for r in logs.records], [logging.INFO] * 4)

    def test_live_execution_and_fill_events_remain_visible(self):
        trade = Trade(self.contract, Order(orderId=7, clientId=21, permId=17),
                      OrderStatus(status='Submitted'))
        self.ib.wrapper.permId2Trade[17] = trade
        events = []
        self.ib.execDetailsEvent += lambda *args: events.append(args)
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            self.ib.wrapper.execDetails(-1, self.contract, replace(self.execution))
            self.historical()
            # Even a repeated live callback is not classified as history.
            self.ib.wrapper.execDetails(-1, self.contract, replace(self.execution))
        self.assertEqual([r.levelno for r in logs.records],
                         [logging.INFO, logging.INFO, logging.DEBUG, logging.INFO])
        self.assertEqual(len(events), 1)
        self.assertEqual(len(trade.fills), 1)

    def test_commission_repeats_are_debug_and_all_corrections_and_events_survive(self):
        trade = Trade(self.contract, Order(orderId=7, clientId=21, permId=17))
        self.ib.wrapper.permId2Trade[17] = trade
        self.historical()
        events = []
        self.ib.commissionReportEvent += lambda *args: events.append(args)
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            self.commission_report()
            self.commission_report()
            self.commission_report(replace(self.commission, commission=2))
            self.commission_report(replace(self.commission, commission=2, realizedPNL=5))
        self.assertEqual([r.levelno for r in logs.records],
                         [logging.INFO, logging.DEBUG, logging.INFO, logging.INFO])
        self.assertEqual(len(events), 4)
        self.assertEqual(self.ib.fills()[0].commissionReport.commission, 2)
        self.assertEqual(self.ib.fills()[0].commissionReport.realizedPNL, 5)

    def test_info_console_has_no_repeated_report_but_debug_retains_full_detail(self):
        with self.assertLogs(self.logger, level=logging.INFO) as logs:
            for _ in range(3):
                self.historical()
                self.commission_report()
        self.assertEqual(len(logs.records), 2)
        with self.assertLogs(self.logger, level=logging.DEBUG) as debug:
            self.historical()
            self.commission_report()
        self.assertEqual([r.levelno for r in debug.records], [logging.DEBUG] * 2)
        self.assertIn("execId='fill-1'", debug.records[0].getMessage())
        self.assertIn('commission=1', debug.records[1].getMessage())

    def test_commission_before_execution_does_not_hide_first_usable_report(self):
        self.commission_report()  # Native SDK ignores this orphan.
        self.historical()
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            self.commission_report()
            self.commission_report()
        self.assertEqual([r.levelno for r in logs.records], [logging.INFO, logging.DEBUG])

    def test_known_local_unsubscribe_is_debug_once_and_keeps_error_event(self):
        events = []
        self.ib.errorEvent += lambda *args: events.append(args)
        self.cancel()
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            self.warning()
            self.warning()
        self.assertEqual([r.levelno for r in logs.records], [logging.DEBUG, logging.INFO])
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0][0:2], (-1, 2100))
        self.assertEqual(self.ib.client.send.call_args_list[0].args, (6, 2, True, 'DU123'))
        self.assertEqual(self.ib.client.send.call_args_list[1].args, (6, 2, False, 'DU123'))

    def test_delayed_expected_unsubscribe_is_debug_outside_the_sending_call(self):
        with patch('broker_logging.time.monotonic', return_value=100):
            self.cancel()
        with patch('broker_logging.time.monotonic', return_value=101):
            with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
                self.warning()
        self.assertEqual(logs.records[0].levelno, logging.DEBUG)

    def test_unexpected_and_expired_subscription_warnings_remain_visible(self):
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            self.warning()
            self.ib.client.reqAccountUpdates(False, 'DU123')  # No active subscription.
            self.warning()
            with patch('broker_logging.time.monotonic', return_value=100):
                self.cancel()
            with patch('broker_logging.time.monotonic', return_value=103):
                self.warning()
        self.assertEqual([r.levelno for r in logs.records], [logging.INFO] * 3)

    def test_other_codes_requests_and_warning_texts_are_not_demoted(self):
        self.cancel()
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            self.warning(code=2101, message='Unable to subscribe to account')
            self.warning(req_id=7)
            self.warning(message='An unexpected account subscription change')
            self.warning(code=1100, message='Connectivity lost')
            self.warning()
        self.assertEqual([r.levelno for r in logs.records],
                         [logging.INFO, logging.INFO, logging.INFO, logging.ERROR, logging.DEBUG])

    def test_competing_subscription_clears_expected_warning(self):
        self.cancel()
        self.ib.client.reqAccountUpdates(True, 'DU456')
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            self.warning()
        self.assertEqual(logs.records[0].levelno, logging.INFO)

    def test_failed_cancel_keeps_exception_and_does_not_authorize_suppression(self):
        self.ib.client.reqAccountUpdates(True, 'DU123')
        failure = ConnectionError('socket unavailable')
        self.ib.client.send.side_effect = failure
        with self.assertRaises(ConnectionError) as raised:
            self.ib.client.reqAccountUpdates(False, 'DU123')
        self.assertIs(raised.exception, failure)
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            self.warning()
        self.assertEqual(logs.records[0].levelno, logging.INFO)

    def test_other_clients_and_shared_logging_configuration_are_untouched(self):
        peer = IB()
        config = (self.logger.level, list(self.logger.handlers), list(self.logger.filters))
        self.historical()
        self.cancel()
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            peer.wrapper.execDetails(-1, self.contract, replace(self.execution))
            self.warning(peer)
            self.ib.wrapper._logger.error('Unrelated failure')
        self.assertEqual([r.levelno for r in logs.records],
                         [logging.INFO, logging.INFO, logging.ERROR])
        self.assertEqual((self.logger.level, self.logger.handlers, self.logger.filters), config)
        self.assertIs(peer.wrapper._logger, self.logger)

    def test_disconnect_clears_log_cache_and_pending_cancellations(self):
        self.historical()
        self.cancel()
        self.ib.disconnectedEvent.emit()
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            self.historical()
            self.warning()
        self.assertEqual([r.levelno for r in logs.records], [logging.INFO] * 2)

    def test_install_is_idempotent_and_cache_is_bounded(self):
        callback = self.ib.wrapper.execDetails
        install_paper_snapshot_logging(self.ib, 'DU123')
        self.assertIs(self.ib.wrapper.execDetails, callback)
        tracker = self.ib._paper_snapshot_logging
        tracker.MAX_REPORTS = 2
        for i in range(3):
            self.historical(replace(self.execution, execId=f'fill-{i}'))
        self.assertEqual(len(tracker.reports), 2)
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            self.historical(replace(self.execution, execId='fill-0'))
        self.assertEqual(logs.records[0].levelno, logging.INFO)

    def test_decoder_composes_with_execution_clock_and_preserves_receipts(self):
        from paper_ib_compat import install_execution_clock
        evidence = install_execution_clock(self.ib)
        fields = ['11', '101', '7', '123', 'ABC', 'STK', '', '0', '', '',
                  'SMART', 'USD', 'ABC', '', 'fill-clock', '20261229-16:00:00',
                  'DU123', 'NYSE', 'BOT', '3', '100', '17', '21', '0', '3',
                  '100', 'bm-paper-test', '', '0', '', '1']
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            for req_id in (101, 102):
                future = self.ib.wrapper.startReq(req_id)
                fields[1] = str(req_id)
                self.ib.client.decoder.handlers[11](fields)
                self.ib.wrapper.execDetailsEnd(req_id)
                fill = future.result()[0]
                self.assertEqual(fill.execution._paper_time_evidence['source'], 'broker_utc')
        self.assertEqual([r.levelno for r in logs.records], [logging.INFO, logging.DEBUG])
        self.assertEqual(evidence['fill-clock']['normalized'], '2026-12-29T16:00:00+00:00')

    def test_native_balance_refresh_keeps_completed_new_values_and_quiets_own_warnings(self):
        from paper_broker import _fresh_usd_balances
        self.ib.RequestTimeout = 1
        self.ib.client.reqAccountUpdates(subscribe=True, acctCode='DU123')
        active = [True]
        cash = [1000]
        def send(message, version, subscribe, account):
            self.assertEqual((message, version, account), (6, 2, 'DU123'))
            if not subscribe:
                if active[0]:
                    self.loop.call_soon(self.warning)
                active[0] = False
                return
            active[0] = True
            for tag, value in {'NetLiquidation': 5000, 'CashBalance': cash[0],
                               'SettledCash': cash[0], 'AvailableFunds': cash[0]}.items():
                self.loop.call_soon(self.ib.wrapper.updateAccountValue,
                                    tag, str(value), 'USD', account)
            self.loop.call_soon(self.ib.wrapper.accountDownloadEnd, account)
        self.ib.client.send.side_effect = send
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            first = _fresh_usd_balances(self.ib, 'DU123')
            cash[0] = 900
            second = _fresh_usd_balances(self.ib, 'DU123')
            self.loop.run_until_complete(asyncio.sleep(0))
        warnings = [r for r in logs.records if 'Warning 2100' in r.getMessage()]
        self.assertEqual(len(warnings), 3)
        self.assertEqual({r.levelno for r in warnings}, {logging.DEBUG})
        self.assertEqual(first['CashBalance'], 1000)
        self.assertEqual(second['CashBalance'], 900)
        self.assertEqual(len(self.ib.accountValueEvent), 0)
        self.assertFalse(active[0])

    def test_original_callback_exception_propagates_and_log_scope_is_restored(self):
        peer = IB()
        failure = RuntimeError('invalid native report')
        def fail(reqId, contract, execution):
            peer.wrapper._logger.info('execDetails malformed report')
            raise failure
        peer.wrapper.execDetails = fail
        install_paper_snapshot_logging(peer, 'DU123')
        with self.assertLogs(self.logger, level=logging.INFO) as logs:
            with self.assertRaises(RuntimeError) as raised:
                peer.wrapper.execDetails(1, self.contract, self.execution)
            peer.wrapper._logger.info('execDetails unrelated activity')
        self.assertIs(raised.exception, failure)
        self.assertEqual([r.levelno for r in logs.records], [logging.INFO, logging.INFO])
        self.assertEqual(len(peer._paper_snapshot_logging.reports), 0)


if __name__ == '__main__':
    unittest.main()

"""Fresh broker downloads, with native SDK callbacks and no socket IO."""
import asyncio
import unittest
from unittest.mock import patch

from ib_insync import IB, Stock

import portfolio_refresh


class FreshDownloadTests(unittest.TestCase):
    def setUp(self):
        previous_loop = asyncio.get_event_loop_policy().get_event_loop()
        asyncio.set_event_loop(asyncio.new_event_loop())
        self.addCleanup(asyncio.set_event_loop, previous_loop)
        self.addCleanup(asyncio.get_event_loop().close)
        self.ib = IB()
        self.ib.RequestTimeout = .02
        self.ready = patch.object(self.ib.client, 'isReady', return_value=True)
        self.ready.start()
        self.addCleanup(self.ready.stop)
        self.contract = Stock('SGOV', 'SMART', 'USD', conId=123)
        self.ib.wrapper.position('DU_TEST', self.contract, 47, 100)
        self.ib.wrapper.accountSummary(1, 'DU_TEST', 'CashBalance', '303.24', 'USD')
        self.ib.wrapper.accountSummary(1, 'DU_TEST', 'NetLiquidation', '115527.74', 'USD')

    def test_positions_wait_for_new_download_and_exclude_closed_cached_positions(self):
        def download():
            self.ib.wrapper.position('DU_TEST', self.contract, 27, 100)
            self.ib.wrapper.positionEnd()
        closed = Stock('CLOSED', 'SMART', 'USD', conId=456)
        self.ib.wrapper.position('DU_TEST', closed, 10, 90)
        with patch.object(self.ib.client, 'reqPositions', side_effect=download), \
                patch.object(self.ib.client, 'cancelPositions') as cancel:
            rows = portfolio_refresh.fresh_positions(self.ib)
        self.assertEqual([(p.contract.conId, p.position) for p in rows], [(123, 27)])
        self.assertEqual(cancel.call_count, 1)

    def test_summary_uses_only_new_rows_and_releases_subscription(self):
        def download(req_id, group, tags):
            self.assertIn('$LEDGER:ALL', tags)
            self.ib.wrapper.accountSummary(req_id, 'DU_TEST', 'NetLiquidation', '115619.48', 'USD')
            self.ib.wrapper.accountSummary(req_id, 'DU_TEST', 'TotalCashValue', '442.07', 'USD')
            self.ib.wrapper.accountSummaryEnd(req_id)
        with patch.object(self.ib.client, 'reqAccountSummary', side_effect=download), \
                patch.object(self.ib.client, 'cancelAccountSummary') as cancel:
            rows = portfolio_refresh.fresh_summary(self.ib)
        self.assertEqual({r.tag: r.value for r in rows},
                         {'NetLiquidation': '115619.48', 'TotalCashValue': '442.07'})
        cancel.assert_called_once()
        self.assertEqual(len(self.ib.accountSummaryEvent), 0)
        self.assertFalse(self.ib.wrapper._futures)

    def test_summary_excludes_late_callbacks_from_an_earlier_request(self):
        original_callback = self.ib.wrapper.accountSummary
        def download(req_id, group, tags):
            def receive(request, tag, value):
                self.ib.client.decoder.interpret(['63', '1', str(request), 'DU_TEST', tag, value, 'USD'])
            receive(req_id + 100, 'CashBalance', '9000')
            receive(req_id, 'CashBalance', '442.07')
            receive(req_id, 'NetLiquidation', '115619.48')
            receive(req_id + 100, 'CashBalance', '8000')
            self.ib.client.decoder.interpret(['64', '1', str(req_id)])
        with patch.object(self.ib.client, 'reqAccountSummary', side_effect=download), \
                patch.object(self.ib.client, 'cancelAccountSummary'):
            rows = portfolio_refresh.fresh_summary(self.ib)
        self.assertEqual([(r.tag, r.value) for r in rows],
                         [('CashBalance', '442.07'), ('NetLiquidation', '115619.48')])
        self.assertEqual(self.ib.wrapper.accountSummary, original_callback)
        self.assertNotIn('accountSummary', self.ib.wrapper.__dict__)
        # All callbacks still reach the SDK and its other subscribers.
        self.assertEqual(self.ib.wrapper.acctSummary[('DU_TEST', 'CashBalance', 'USD')].value, '8000')

    def test_an_empty_current_response_cannot_borrow_rows_from_an_earlier_request(self):
        def download(req_id, group, tags):
            self.ib.wrapper.accountSummary(req_id + 100, 'DU_TEST', 'CashBalance', '9000', 'USD')
            self.ib.wrapper.accountSummaryEnd(req_id)
        with patch.object(self.ib.client, 'reqAccountSummary', side_effect=download), \
                patch.object(self.ib.client, 'cancelAccountSummary'):
            with self.assertRaisesRegex(ValueError, 'no balances'):
                portfolio_refresh.fresh_summary(self.ib)
        self.assertNotIn('accountSummary', self.ib.wrapper.__dict__)

    def test_repeated_values_from_the_current_request_use_the_latest_callback(self):
        def download(req_id, group, tags):
            self.ib.wrapper.accountSummary(req_id, 'DU_TEST', 'CashBalance', '442.07', 'USD')
            self.ib.wrapper.accountSummary(req_id, 'DU_TEST', 'CashBalance', '441.07', 'USD')
            self.ib.wrapper.accountSummaryEnd(req_id)
        with patch.object(self.ib.client, 'reqAccountSummary', side_effect=download), \
                patch.object(self.ib.client, 'cancelAccountSummary'):
            rows = portfolio_refresh.fresh_summary(self.ib)
        self.assertEqual([r.value for r in rows], ['441.07'])

    def test_existing_callback_override_is_restored_even_when_subscription_cancel_fails(self):
        from unittest.mock import Mock
        override = Mock(wraps=self.ib.wrapper.accountSummary)
        self.ib.wrapper.accountSummary = override
        def download(req_id, group, tags):
            self.ib.wrapper.accountSummary(req_id, 'DU_TEST', 'CashBalance', '442.07', 'USD')
            self.ib.wrapper.accountSummaryEnd(req_id)
        with patch.object(self.ib.client, 'reqAccountSummary', side_effect=download), \
                patch.object(self.ib.client, 'cancelAccountSummary', side_effect=TimeoutError('Cancel failed')):
            with self.assertRaisesRegex(TimeoutError, 'Cancel failed'):
                portfolio_refresh.fresh_summary(self.ib)
        self.assertIs(self.ib.wrapper.accountSummary, override)
        override.assert_called_once()
        self.assertFalse(self.ib.wrapper._futures)

    def test_incomplete_download_never_returns_cached_balances_or_holdings(self):
        for request, cancel, read in (
                ('reqAccountSummary', 'cancelAccountSummary', portfolio_refresh.fresh_summary),
                ('reqPositions', 'cancelPositions', portfolio_refresh.fresh_positions)):
            with self.subTest(request=request), patch.object(self.ib.client, request), \
                    patch.object(self.ib.client, cancel) as cancelled:
                with self.assertRaises(TimeoutError):
                    read(self.ib)
                self.assertTrue(cancelled.called)
                self.assertFalse(self.ib.wrapper._futures)
        self.assertEqual(len(self.ib.accountSummaryEvent), 0)
        self.assertNotIn('accountSummary', self.ib.wrapper.__dict__)


if __name__ == '__main__':
    unittest.main()

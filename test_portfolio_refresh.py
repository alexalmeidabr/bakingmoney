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


if __name__ == '__main__':
    unittest.main()

"""Synthetic account data only. No broker connections or investment writes."""
import copy
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import portfolio_refresh
import paper_trading_api
import web_server as web
from paper_execution import PaperEngine, PaperStore, TradingBlocked, DEFAULTS, evaluate_order
from test_multi_account_portfolio_db import FakeIB, FakePosition, FakeSummaryItem, CapturingPositionsHandler
from test_paper_execution import FakeBroker, snapshot, row, quote, NOW
from test_paper_trading_api import Handler


class PortfolioSyncTests(unittest.TestCase):
    account = 'DU12345'

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / 'portfolio.db'
        # Consecutive Windows clock reads can be identical. These races need
        # a strictly ordered start, concurrent publication and completion.
        from itertools import count
        start, ticks = datetime.now(timezone.utc), count()
        for p in (patch.object(web, 'DB_PATH', self.db),
                  patch.object(web, 'utc_now_iso', side_effect=lambda:
                               (start + timedelta(microseconds=next(ticks))).isoformat()),
                  patch.dict('os.environ', {'IB_PAPER_ENABLED': 'true', 'IB_PAPER_ACCOUNT_ID': self.account})):
            p.start()
            self.addCleanup(p.stop)
        web.init_db()
        with closing(web.get_db_connection()) as conn, conn:
            for account in (self.account, 'U_OTHER'):
                web.save_positions_cache(conn, [dict(symbol='SGOV', position=47, price=100.4,
                    marketValue=4718.8, avgCost=100.43, currency='USD', contract_key='conid:123',
                    price_source='last', price_status='cached_stale',
                    price_last_successful_at='2026-12-30T15:00:00+00:00')], account_id=account)
                web.save_portfolio_summary_cache(conn, dict(net_liquidation=115527.74, actual_cash=303.24), account_id=account)
            conn.execute("UPDATE ib_accounts SET connection_profile='paper' WHERE account_id=?", (self.account,))
        self.data = dict(account=self.account, nav=115619.48, cash=442.07, settled_cash=24383.77,
            available_funds=86742.88, observed_at=web.utc_now_iso(), orders=[], fills=[],
            positions={'123': dict(symbol='SGOV', conid=123, quantity=27, avg_cost=100.45, currency='USD')})
        self.data['read_started_at'] = self.data['observed_at']

    def state(self, account=None):
        with closing(web.get_db_connection()) as conn:
            return (web.load_portfolio_summary_cache(conn, account or self.account),
                    web.load_positions_cache(conn, account or self.account))

    def refresh(self, *, during_quotes=None, fail=None, missing_cash=False):
        ib = FakeIB(positions=[FakePosition(self.account, 'SGOV', 27, 100.45, 123)],
            managed_accounts=[self.account], summary_items=[
                FakeSummaryItem(self.account, 'NetLiquidation', '115619.48'),
                FakeSummaryItem(self.account, 'CashBalance', '442.07')])
        ib.positions = lambda: [FakePosition(self.account, 'SGOV', 47, 100.43, 123)]
        ib.accountSummary = lambda: [FakeSummaryItem(self.account, 'CashBalance', '303.24')]
        if fail:
            ib.client.reqAccountSummary = Mock(side_effect=fail)
        if missing_cash:
            ib._summary_items = ib._summary_items[:1]
        def prices(*args, **kwargs):
            if during_quotes:
                during_quotes()
            return {}, {}, {}
        handler = CapturingPositionsHandler()
        with patch.object(web, 'get_ib_connection', return_value=ib), \
                patch.object(web, 'request_ib_tickers_with_retry', side_effect=prices), \
                patch.object(web, 'list_analysis_symbols', return_value=[]):
            web.BakingMoneyHandler.handle_positions_api(handler, refresh=True, account_id=self.account)
        return handler.response

    def test_positions_refresh_ignores_sdk_caches(self):
        result = self.refresh()
        self.assertEqual(result['status'], 200)
        self.assertEqual(result['payload']['positions'][0]['position'], 27)
        self.assertEqual(result['payload']['portfolio_summary']['actual_cash'], 442.07)
        self.assertEqual(self.state('U_OTHER')[1][0]['position'], 47)

    def test_failed_balance_download_preserves_all_prior_holdings_cash_and_timestamp(self):
        before = self.state()
        result = self.refresh(fail=TimeoutError('Missing accountSummaryEnd'))
        self.assertEqual(self.state(), before)
        self.assertEqual(result['payload']['data_source'], 'cached')
        self.assertIn('could not be updated', result['payload']['warning'])

    def test_completed_summary_missing_cash_preserves_the_previous_portfolio(self):
        before = self.state()
        result = self.refresh(missing_cash=True)
        self.assertEqual(self.state(), before)
        self.assertEqual(result['payload']['data_source'], 'cached')

    def test_slow_positions_refresh_cannot_overwrite_a_reconciled_fill(self):
        newer = copy.deepcopy(self.data)
        newer['positions']['123']['quantity'] = 28
        newer['cash'] = 341.67
        def publish():
            newer['observed_at'] = web.utc_now_iso()
            portfolio_refresh.publish_paper_portfolio(web, newer)
        result = self.refresh(during_quotes=publish)
        self.assertEqual(result['status'], 200)
        self.assertEqual(self.state()[1][0]['position'], 28)
        self.assertEqual(self.state()[0]['actual_cash'], 341.67)
        self.assertEqual(result['payload']['positions'][0]['position'], 28)
        self.assertEqual(result['payload']['data_source'], 'cached')
        self.assertIn('newer saved holdings', result['payload']['warning'])

    def test_publication_updates_cash_and_revalues_holdings_atomically_without_quotes(self):
        other = self.state('U_OTHER')
        with patch.object(web, 'get_ib_connection', side_effect=AssertionError('No broker IO')):
            portfolio_refresh.publish_paper_portfolio(web, self.data)
        summary, positions = self.state()
        self.assertEqual(summary['actual_cash'], 442.07)
        self.assertEqual(positions[0]['position'], 27)
        self.assertAlmostEqual(positions[0]['marketValue'], 2710.8)
        self.assertEqual(positions[0]['price_last_successful_at'], '2026-12-30T15:00:00+00:00')
        self.assertEqual(positions[0]['price_status'], 'cached_stale')
        self.assertEqual(self.state('U_OTHER'), other)
        before = self.state()
        portfolio_refresh.publish_paper_portfolio(web, dict(self.data, observed_at=web.utc_now_iso()))
        self.assertEqual(self.state(), before, 'Idle monitoring must not stamp cached prices as new')

    def test_failed_transaction_does_not_leave_cash_and_holdings_from_different_snapshots(self):
        before = self.state()
        with patch.object(web, 'save_portfolio_summary_cache', side_effect=RuntimeError('Interrupted save')):
            with self.assertRaises(RuntimeError):
                portfolio_refresh.publish_paper_portfolio(web, self.data)
        self.assertEqual(self.state(), before)

    def test_older_publication_and_foreign_account_cannot_replace_portfolio(self):
        before = self.state()
        old_time = (datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        old = dict(self.data, read_started_at=old_time, observed_at=old_time)
        portfolio_refresh.publish_paper_portfolio(web, old)
        self.assertEqual(self.state(), before)
        with self.assertRaises(ValueError):
            portfolio_refresh.publish_paper_portfolio(web, dict(self.data, account='U_OTHER'))

    def test_older_paper_read_finishing_after_a_newer_refresh_cannot_roll_it_back(self):
        older = copy.deepcopy(self.data)
        newer = copy.deepcopy(self.data)
        newer['positions']['123']['quantity'] = 28
        newer['cash'] = 341.67
        newer['read_started_at'] = web.utc_now_iso()
        newer['observed_at'] = web.utc_now_iso()
        portfolio_refresh.publish_paper_portfolio(web, newer)
        saved = self.state()
        # The old read's completion time is later than the new cache write.
        older['observed_at'] = web.utc_now_iso()
        portfolio_refresh.publish_paper_portfolio(web, older)
        self.assertEqual(self.state(), saved)
        self.assertEqual(self.state()[1][0]['position'], 28)
        # A genuinely later read can still publish a new position and cash.
        older['read_started_at'] = web.utc_now_iso()
        older['observed_at'] = web.utc_now_iso()
        portfolio_refresh.publish_paper_portfolio(web, older)
        self.assertEqual(self.state()[1][0]['position'], 27)

    def test_unknown_read_start_cannot_overwrite_saved_portfolio(self):
        before = self.state()
        data = dict(self.data)
        data.pop('read_started_at')
        portfolio_refresh.publish_paper_portfolio(web, data)
        self.assertEqual(self.state(), before)

    def test_unpriced_cash_equivalent_is_disclosed_without_fabricating_a_price(self):
        data = copy.deepcopy(self.data)
        data['positions']['999'] = dict(symbol='SGOV', conid=999, quantity=27, avg_cost=100.45, currency='USD')
        del data['positions']['123']
        portfolio_refresh.publish_paper_portfolio(web, data)
        cash = portfolio_refresh.paper_cash_summary(web, self.account)
        self.assertFalse(cash['cash_equivalent_valuation_complete'])
        self.assertIsNone(self.state()[1][0]['price'])

    def test_status_positions_and_action_plan_use_identical_cash_calculations(self):
        portfolio_refresh.publish_paper_portfolio(web, self.data)
        service = SimpleNamespace(owns_process=False, thread=None,
            connection_status=lambda: dict(state='unknown'))
        with patch.object(web, 'get_paper_service', return_value=service), \
                patch.object(web, 'list_analysis_symbols', return_value=[]), \
                patch.object(web, 'get_ib_connection', side_effect=AssertionError('No broker IO')):
            handler = Handler()
            paper_trading_api.dispatch(web, handler, 'GET')
            positions = CapturingPositionsHandler()
            web.BakingMoneyHandler.handle_positions_api(positions, account_id=self.account)
            action = CapturingPositionsHandler()
            web.BakingMoneyHandler.handle_action_plan_get(action, account_id=self.account)
        self.assertEqual(handler.response[0], 200)
        summary = handler.response[1]['portfolio_summary']
        for field in ('actual_cash', 'cash_equivalent_value', 'cash_like_available', 'portfolio_value_used'):
            self.assertEqual(summary[field], positions.response['payload']['portfolio_summary'][field])
            self.assertEqual(summary[field], action.response['payload']['summary'][field])
        self.assertAlmostEqual(summary['cash_like_available'], 3152.87)
        self.assertNotEqual(summary['cash_like_available'], self.data['available_funds'])

    def test_engine_publishes_only_a_successfully_reconciled_snapshot(self):
        broker = FakeBroker()
        broker.publish_portfolio = Mock()
        store = PaperStore(self.db)
        engine = PaperEngine(store, broker, clock=lambda: NOW)
        engine.reconcile()
        broker.publish_portfolio.assert_called_once()
        broker.publish_portfolio.reset_mock()
        broker.data['positions'] = {'123': dict(conid=123, quantity=28)}
        with self.assertRaises(TradingBlocked):
            engine.reconcile()
        broker.publish_portfolio.assert_not_called()

    def test_large_margin_capacity_never_relaxes_actual_or_settled_cash_limits(self):
        data = snapshot()
        data.update(cash=392.07, settled_cash=24383.77, available_funds=86742.88)
        with self.assertRaises(TradingBlocked):
            evaluate_order(row(), quote(), data, DEFAULTS, reserve=100, daily_used=0, fee=1, now=NOW)
        data.update(cash=10000, settled_cash=392.07)
        with self.assertRaises(TradingBlocked):
            evaluate_order(row(), quote(), data, DEFAULTS, reserve=100, daily_used=0, fee=1, now=NOW)


if __name__ == '__main__':
    unittest.main()

"""Disposable portfolios and fake broker sessions; never connects to TWS."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

import web_server as web
from ib_connections import active_profile, ProfileError
from test_multi_account_portfolio_db import FakeIB, FakePosition, FakeSummaryItem, CapturingPositionsHandler


class DualConnectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'test.db'
        self.db_patch = mock.patch.object(web, 'DB_PATH', self.db)
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        self.env = mock.patch.dict(os.environ, {'IB_PAPER_ENABLED': 'true', 'IB_PAPER_ACCOUNT_ID': 'DU_PAPER',
                                                'IB_PAPER_PORT': '7497', 'IB_PAPER_CLIENT_ID': '20'})
        self.env.start()
        self.addCleanup(self.env.stop)
        web.init_db()
        state_patch = mock.patch.object(web, '_ib_profile_status', {})
        state_patch.start()
        self.addCleanup(state_patch.stop)
        conn = web.get_db_connection()
        with conn:
            for account, symbol in [('U_REAL_A', 'NVDA'), ('U_REAL_B', 'AMZN')]:
                web.save_positions_cache(conn, [{'symbol': symbol, 'position': 10, 'price': 100}], account_id=account)
                web.save_portfolio_summary_cache(conn, {'net_liquidation': 10000, 'actual_cash': 9000}, account_id=account)
        conn.close()
        self.live = FakeIB(managed_accounts=['U_REAL_A', 'U_REAL_B'], summary_items=[
            FakeSummaryItem(a, 'NetLiquidation', '10000') for a in ('U_REAL_A', 'U_REAL_B')])
        self.paper = FakeIB(managed_accounts=['DU_PAPER'], summary_items=[
            FakeSummaryItem('DU_PAPER', 'NetLiquidation', '117000'),
            FakeSummaryItem('DU_PAPER', 'TotalCashValue', '117000')])

    def run_refresh(self, account=None):
        handler = CapturingPositionsHandler()
        with mock.patch.object(web, 'get_ib_connection', side_effect=lambda: self.paper if active_profile.get() == 'paper' else self.live), \
             mock.patch.object(web, 'list_analysis_symbols', return_value=[]):
            web.BakingMoneyHandler.handle_positions_api(handler, refresh=True, account_id=account)
        return handler.response

    def test_selected_paper_refresh_preserves_both_live_accounts(self):
        # Discovery creates the paper account; selecting it routes only to paper.
        handler = CapturingPositionsHandler()
        with mock.patch.object(web, 'get_ib_connection', side_effect=lambda: self.paper if active_profile.get() == 'paper' else (_ for _ in ()).throw(ConnectionRefusedError())), \
             mock.patch.object(web, 'list_analysis_symbols', return_value=[]):
            web.BakingMoneyHandler.handle_ib_connections_refresh(handler)
        self.assertEqual(handler.response['status'], 200)
        self.assertEqual({x['profile_id']: x['status'] for x in handler.response['payload']['connections']},
                         {'live': 'offline', 'paper': 'connected'})
        conn = web.get_db_connection()
        self.addCleanup(conn.close)
        self.assertEqual(web.load_positions_cache(conn, 'U_REAL_A')[0]['symbol'], 'NVDA')
        self.assertEqual(web.load_positions_cache(conn, 'U_REAL_B')[0]['symbol'], 'AMZN')
        self.assertEqual(web.load_portfolio_summary_cache(conn, 'DU_PAPER')['actual_cash'], 117000)
        self.assertEqual(web.get_ib_account(conn, 'DU_PAPER')['connection_profile'], 'paper')
        self.assertEqual(self.run_refresh('DU_PAPER')['payload']['data_source'], 'live')

    def test_wrong_paper_session_does_not_change_any_cache(self):
        self.paper = FakeIB(managed_accounts=['U_REAL_A'])
        handler = CapturingPositionsHandler()
        with mock.patch.object(web, 'get_ib_connection', return_value=self.paper):
            web.run_ib_profile('paper', lambda: web.BakingMoneyHandler.handle_positions_api(
                handler, refresh=True, _profile_refresh=True))
        self.assertEqual(handler.response['status'], 409)
        conn = web.get_db_connection()
        self.addCleanup(conn.close)
        self.assertEqual(web.load_positions_cache(conn, 'U_REAL_A')[0]['position'], 10)
        self.assertEqual(len(web.list_ib_accounts(conn)), 2)

    def test_selected_live_refresh_never_connects_to_paper(self):
        seen = []
        def broker():
            seen.append(active_profile.get())
            return self.live
        handler = CapturingPositionsHandler()
        with mock.patch.object(web, 'get_ib_connection', side_effect=broker), mock.patch.object(web, 'list_analysis_symbols', return_value=[]):
            web.BakingMoneyHandler.handle_positions_api(handler, refresh=True, account_id='U_REAL_A')
        self.assertEqual(seen, ['live'])

    def test_paper_worker_is_independent_of_blocked_live_worker(self):
        entered, release = threading.Event(), threading.Event()
        def block():
            entered.set()
            release.wait(3)
        with ThreadPoolExecutor(2) as pool:
            pending = pool.submit(web.run_ib_profile, 'live', block)
            try:
                self.assertTrue(entered.wait(1))
                paper = pool.submit(web.run_ib_profile, 'paper', lambda: (threading.current_thread().name, active_profile.get()))
                name, profile = paper.result(1)
                self.assertEqual(profile, 'paper')
                self.assertNotEqual(name, 'MainThread')
            finally:
                release.set()
                pending.result(1)

    def test_connection_uses_readonly_and_exact_paper_account(self):
        fake = mock.Mock()
        fake.disconnectedEvent = mock.MagicMock()
        fake.isConnected.return_value = False
        fake.managedAccounts.return_value = ['DU_PAPER']
        with mock.patch('ib_insync.IB', return_value=fake), mock.patch.object(web, '_paper_ib', None):
            web.run_ib_profile('paper', web.get_ib_connection)
        self.assertTrue(fake.connect.call_args.kwargs['readonly'])
        self.assertEqual(fake.connect.call_args.kwargs['account'], 'DU_PAPER')

    def test_paper_profile_disabled_never_refreshes_through_live(self):
        conn = web.get_db_connection()
        web.upsert_ib_account(conn, 'DU_PAPER')
        conn.execute("UPDATE ib_accounts SET connection_profile='paper' WHERE account_id='DU_PAPER'")
        conn.commit()
        conn.close()
        with mock.patch.dict(os.environ, {'IB_PAPER_ENABLED': 'false'}), mock.patch.object(web, 'get_ib_connection') as connect:
            handler = CapturingPositionsHandler()
            web.BakingMoneyHandler.handle_positions_api(handler, refresh=True, account_id='DU_PAPER')
            self.assertEqual(handler.response['status'], 409)
            connect.assert_not_called()

    def test_absent_live_account_is_preserved_when_other_account_refreshes(self):
        self.live = FakeIB(managed_accounts=['U_REAL_A'], summary_items=[FakeSummaryItem('U_REAL_A', 'NetLiquidation', '20000')])
        self.run_refresh('U_REAL_A')
        conn = web.get_db_connection()
        self.addCleanup(conn.close)
        self.assertEqual(web.load_positions_cache(conn, 'U_REAL_B')[0]['symbol'], 'AMZN')
        self.assertEqual(web.load_portfolio_summary_cache(conn, 'U_REAL_B')['net_liquidation'], 10000)

    def test_quote_refresh_routes_to_paper_and_checks_identity(self):
        conn = web.get_db_connection()
        web.upsert_ib_account(conn, 'DU_PAPER')
        conn.execute("UPDATE ib_accounts SET connection_profile='paper' WHERE account_id='DU_PAPER'")
        now = web.utc_now_iso()
        conn.execute('INSERT INTO analysis_roots (symbol, created_at, updated_at) VALUES (?, ?, ?)', ('NVDA', now, now))
        root_id = conn.execute("SELECT id FROM analysis_roots WHERE symbol='NVDA'").fetchone()[0]
        conn.execute("INSERT INTO analysis_versions (analysis_root_id, version_number, symbol, current_price, expected_price, "
                     "confidence_level, assumptions_text, business_model_text, business_summary_text, raw_ai_response, "
                     "source_trigger, created_at) VALUES (?, 1, 'NVDA', 100, 160, 6, 'a', 'b', 'c', '{}', 'test', ?)", (root_id, now))
        conn.commit()
        conn.close()
        seen = []
        def broker():
            seen.append(active_profile.get())
            return self.paper
        handler = CapturingPositionsHandler()
        handler._read_json_body = lambda: {'symbols': ['NVDA']}
        handler.path = '/api/manual-execution-quotes/refresh?account_id=DU_PAPER'
        with mock.patch.object(web, 'get_ib_connection', side_effect=broker), \
             mock.patch.object(web, 'request_ib_tickers_with_retry', return_value=({}, {}, {})):
            web.BakingMoneyHandler.handle_manual_execution_quotes_refresh(handler, account_id='DU_PAPER')
        self.assertEqual(seen, ['paper'])
        self.assertEqual(handler.response['status'], 200)

    def test_disabled_paper_is_reported_in_account_status(self):
        conn = web.get_db_connection()
        self.addCleanup(conn.close)
        web.upsert_ib_account(conn, 'DU_PAPER')
        conn.execute("UPDATE ib_accounts SET connection_profile='paper' WHERE account_id='DU_PAPER'")
        conn.commit()
        with mock.patch.dict(os.environ, {'IB_PAPER_ENABLED': 'false'}):
            account = next(a for a in web.serialize_ib_accounts_for_api(conn) if a['account_id'] == 'DU_PAPER')
        self.assertEqual(account['environment'], 'paper')
        self.assertEqual(account['connection_status'], 'disabled')

    def test_disabled_paper_quote_refresh_does_not_use_live(self):
        conn = web.get_db_connection()
        web.upsert_ib_account(conn, 'DU_PAPER')
        conn.execute("UPDATE ib_accounts SET connection_profile='paper' WHERE account_id='DU_PAPER'")
        conn.commit()
        conn.close()
        handler = CapturingPositionsHandler()
        handler._read_json_body = lambda: {'symbols': ['NVDA']}
        with mock.patch.dict(os.environ, {'IB_PAPER_ENABLED': 'false'}), mock.patch.object(web, 'get_ib_connection') as connect:
            web.BakingMoneyHandler.handle_manual_execution_quotes_refresh(handler, account_id='DU_PAPER')
        self.assertEqual(handler.response['status'], 409)
        connect.assert_not_called()

    def test_paper_discovery_cannot_reassign_legacy_live_portfolio(self):
        legacy_db = Path(self.tmp.name) / 'legacy.db'
        with mock.patch.object(web, 'DB_PATH', legacy_db):
            web.init_db()
            conn = web.get_db_connection()
            web.save_positions_cache(conn, [{'symbol': 'NVDA', 'position': 10, 'price': 100}], account_id=web.LEGACY_IB_ACCOUNT_ID)
            web.save_portfolio_summary_cache(conn, {'net_liquidation': 10000, 'actual_cash': 9000}, account_id=web.LEGACY_IB_ACCOUNT_ID)
            conn.close()
            captured = CapturingPositionsHandler()
            with mock.patch.object(web, 'get_ib_connection', return_value=self.paper), mock.patch.object(web, 'list_analysis_symbols', return_value=[]):
                web.run_ib_profile('paper', lambda: web.BakingMoneyHandler.handle_positions_api(captured, refresh=True, _profile_refresh=True))
            conn = web.get_db_connection()
            try:
                self.assertEqual(web.load_positions_cache(conn, web.LEGACY_IB_ACCOUNT_ID)[0]['position'], 10)
                self.assertEqual(web.load_portfolio_summary_cache(conn, web.LEGACY_IB_ACCOUNT_ID)['net_liquidation'], 10000)
                self.assertEqual(web.load_positions_cache(conn, 'DU_PAPER'), [])
                self.assertEqual(web.load_portfolio_summary_cache(conn, 'DU_PAPER')['actual_cash'], 117000)
                self.assertIn(web.LEGACY_IB_ACCOUNT_ID, [a['account_id'] for a in web.serialize_ib_accounts_for_api(conn)])
            finally:
                conn.close()
            # A later live session must still be able to reconcile legacy state,
            # even though the paper profile has already registered its account.
            self.live = FakeIB(managed_accounts=['U_REAL_A'], positions=[FakePosition('U_REAL_A', 'NVDA', 10, 100, 1)],
                               summary_items=[FakeSummaryItem('U_REAL_A', 'NetLiquidation', '10000')])
            with mock.patch.object(web, 'get_ib_connection', return_value=self.live), \
                 mock.patch.object(web, 'request_ib_tickers_with_retry', return_value=({}, {}, {})), \
                 mock.patch.object(web, 'list_analysis_symbols', return_value=[]):
                web.run_ib_profile('live', lambda: web.BakingMoneyHandler.handle_positions_api(captured, refresh=True, _profile_refresh=True))
            conn = web.get_db_connection()
            try:
                self.assertIsNone(web.get_ib_account(conn, web.LEGACY_IB_ACCOUNT_ID))
                self.assertEqual(web.load_positions_cache(conn, 'U_REAL_A')[0]['position'], 10)
                self.assertEqual(web.load_portfolio_summary_cache(conn, 'DU_PAPER')['actual_cash'], 117000)
            finally:
                conn.close()


if __name__ == '__main__':
    unittest.main()

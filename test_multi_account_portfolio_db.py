import os
import tempfile
import unittest
from unittest import mock
from ib_insync import IB

import web_server


LEGACY_POSITION_COLUMNS = """
  symbol TEXT PRIMARY KEY,
  position REAL,
  price REAL,
  avg_cost REAL,
  change_percent REAL,
  market_value REAL,
  unrealized_pnl REAL,
  daily_pnl REAL,
  currency TEXT,
  updated_at TEXT NOT NULL
"""


LEGACY_SUMMARY_COLUMNS = """
  id INTEGER PRIMARY KEY CHECK (id = 1),
  account_id TEXT,
  base_currency TEXT,
  net_liquidation REAL,
  total_cash_value REAL,
  settled_cash REAL,
  available_funds REAL,
  buying_power REAL,
  excess_liquidity REAL,
  ledger_cash_usd REAL,
  actual_cash REAL,
  updated_at TEXT NOT NULL
"""


def pk_columns(conn, table):
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return [row["name"] for row in sorted([row for row in rows if row["pk"]], key=lambda row: row["pk"])]


def table_columns(conn, table):
    return [row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()]


class FakeSummaryItem:
    def __init__(self, account, tag, value, currency="USD"):
        self.account = account
        self.tag = tag
        self.value = value
        self.currency = currency


class FakeContract:
    def __init__(self, symbol, con_id, currency="USD"):
        self.symbol = symbol
        self.conId = con_id
        self.currency = currency


class FakePosition:
    def __init__(self, account, symbol, quantity, avg_cost, con_id):
        self.account = account
        self.contract = FakeContract(symbol, con_id)
        self.position = quantity
        self.avgCost = avg_cost


class FakeTicker:
    def __init__(self, contract, price=100.0, close=95.0):
        self.contract = contract
        self.last = price
        self.close = close
        self.prevClose = close

    def marketPrice(self):
        return self.last


class FakeIB:
    def __init__(self, positions=None, summary_items=None, managed_accounts=None):
        self._native = IB()
        self.client, self.wrapper = self._native.client, self._native.wrapper
        self.accountSummaryEvent = self._native.accountSummaryEvent
        self.RequestTimeout = 1
        self._positions = positions or []
        self._summary_items = summary_items or []
        self._managed_accounts = managed_accounts or []
        self.client.isReady = lambda: True
        self.client.cancelPositions = lambda: None
        self.client.reqPositions = self._download_positions
        self.client.reqAccountSummary = self._download_summary
        self.client.cancelAccountSummary = lambda request_id: None

    def reqPositions(self):
        return self._native.reqPositions()

    def _run(self, awaitable):
        return self._native._run(awaitable)

    def _download_positions(self):
        # A completed response, intentionally separate from positions().
        self.wrapper._results['positions'].extend(self._positions)
        self.wrapper.positionEnd()

    def _download_summary(self, request_id, group, tags):
        for item in self._summary_items:
            self.wrapper.accountSummary(request_id, item.account, item.tag, item.value, item.currency)
        self.wrapper.accountSummaryEnd(request_id)

    def positions(self):
        return self._positions

    def accountSummary(self):
        return self._summary_items

    def managedAccounts(self):
        return self._managed_accounts

    def qualifyContracts(self, *contracts):
        return list(contracts)


class CapturingPositionsHandler:
    def __init__(self):
        self.response = None

    def _send_json(self, payload, status=200):
        self.response = {"payload": payload, "status": status}


class MultiAccountPortfolioDatabaseTests(unittest.TestCase):
    def init_temp_db(self, db_path):
        with mock.patch.object(web_server, "DB_PATH", db_path):
            web_server.init_db()
        return web_server.sqlite3.connect(db_path)

    def open_app_conn(self, db_path):
        conn = web_server.sqlite3.connect(db_path)
        conn.row_factory = web_server.sqlite3.Row
        return conn

    def create_legacy_portfolio_tables(self, db_path, include_summary_account_id=True):
        conn = self.open_app_conn(db_path)
        try:
            conn.execute(f"CREATE TABLE positions_cache ({LEGACY_POSITION_COLUMNS})")
            summary_columns = LEGACY_SUMMARY_COLUMNS
            if not include_summary_account_id:
                summary_columns = summary_columns.replace("  account_id TEXT,\n", "")
            conn.execute(f"CREATE TABLE portfolio_summary_cache ({summary_columns})")
            conn.commit()
        finally:
            conn.close()

    def insert_legacy_position(self, conn, symbol, position, avg_cost=80.0, market_value=1000.0):
        conn.execute(
            """
            INSERT INTO positions_cache (
              symbol, position, price, avg_cost, change_percent, market_value,
              unrealized_pnl, daily_pnl, currency, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (symbol, position, 100.0, avg_cost, 1.5, market_value, 123.0, 12.0, "USD", "2026-01-01T00:00:00+00:00"),
        )

    def insert_legacy_summary(self, conn, account_id="U1111111"):
        conn.execute(
            """
            INSERT INTO portfolio_summary_cache (
              id, account_id, base_currency, net_liquidation, total_cash_value, settled_cash,
              available_funds, buying_power, excess_liquidity, ledger_cash_usd, actual_cash, updated_at
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (account_id, "USD", 100000.0, 12000.0, 11000.0, 9000.0, 50000.0, 8000.0, 7000.0, 7000.0, "2026-01-01T00:00:00+00:00"),
        )

    def create_modern_portfolio_state(self, conn, account_id, positions=None, summary=None):
        if positions is not None:
            web_server.save_positions_cache(conn, positions, account_id=account_id)
        if summary is not None:
            web_server.save_portfolio_summary_cache(conn, summary, account_id=account_id)

    def run_fake_positions_refresh(self, db_path, ib, account_id=None):
        handler = CapturingPositionsHandler()
        tickers = [FakeTicker(position.contract) for position in ib.positions()]
        with mock.patch.object(web_server, "DB_PATH", db_path), \
             mock.patch.object(web_server, "ensure_event_loop", return_value=None), \
             mock.patch.object(web_server, "get_ib_connection", return_value=ib), \
             mock.patch.object(web_server, "request_ib_tickers_batched", return_value=(tickers, {})), \
             mock.patch.object(web_server, "list_analysis_symbols", return_value=[]):
            web_server.BakingMoneyHandler.handle_positions_api(handler, refresh=True, account_id=account_id)
        return handler.response

    def run_fake_positions_request(self, db_path, account_id=None, analysis_items=None):
        handler = CapturingPositionsHandler()
        with mock.patch.object(web_server, "DB_PATH", db_path), \
             mock.patch.object(web_server, "list_analysis_symbols", return_value=analysis_items or []):
            web_server.BakingMoneyHandler.handle_positions_api(handler, refresh=False, account_id=account_id)
        return handler.response

    def run_fake_ib_accounts_request(self, db_path):
        handler = CapturingPositionsHandler()
        with mock.patch.object(web_server, "DB_PATH", db_path):
            web_server.BakingMoneyHandler.handle_ib_accounts_get(handler)
        return handler.response

    def run_fake_action_plan_request(self, db_path, account_id=None, analysis_items=None):
        handler = CapturingPositionsHandler()
        with mock.patch.object(web_server, "DB_PATH", db_path), \
             mock.patch.object(web_server, "list_analysis_symbols", return_value=analysis_items or []):
            web_server.BakingMoneyHandler.handle_action_plan_get(handler, account_id=account_id)
        return handler.response

    def run_fake_action_plan_detail_request(self, db_path, symbol, account_id=None, analysis_items=None):
        handler = CapturingPositionsHandler()
        with mock.patch.object(web_server, "DB_PATH", db_path), \
             mock.patch.object(web_server, "list_analysis_symbols", return_value=analysis_items or []):
            web_server.BakingMoneyHandler.handle_action_plan_detail_get(handler, symbol, account_id=account_id)
        return handler.response

    def sample_analysis_items(self):
        return [
            {
                "symbol": "NVDA",
                "company_name": "NVIDIA",
                "rating": "Buy",
                "current_price": 100.0,
                "upside": 25.0,
                "expected_price": 125.0,
                "expected_cagr": 12.0,
                "confidence_diff": 35.0,
                "bullish_confidence": 70.0,
                "bearish_confidence": 35.0,
                "core_confidence_diff": 35.0,
                "core_bullish_confidence": 70.0,
                "core_bearish_confidence": 35.0,
                "potential_confidence_diff": 20.0,
                "potential_bullish_confidence": 60.0,
                "potential_bearish_confidence": 40.0,
            }
        ]

    def test_unpriced_sell_holding_remains_owned_and_blocked_in_account_apis(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "unpriced-sell.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(
                        conn, "U_TEST_A",
                        positions=[{"symbol": "NVDA", "position": 10, "avgCost": 90, "price": None,
                                    "marketValue": None, "price_status": "unavailable", "contract_key": "conid:1"}],
                        summary={"net_liquidation": 100000, "actual_cash": 5000},
                    )
                    self.create_modern_portfolio_state(
                        conn, "U_TEST_B",
                        positions=[{"symbol": "NVDA", "position": 4, "avgCost": 90, "price": 100,
                                    "marketValue": 400, "price_status": "cached_stale", "contract_key": "conid:2"}],
                        summary={"net_liquidation": 200000, "actual_cash": 10000},
                    )
                finally:
                    conn.close()
            analysis = [{**self.sample_analysis_items()[0], "rating": "Sell", "current_price": None}]
            positions = self.run_fake_positions_request(db_path, account_id="U_TEST_A", analysis_items=analysis)
            plan = self.run_fake_action_plan_request(db_path, account_id="U_TEST_A", analysis_items=analysis)
            other = self.run_fake_positions_request(db_path, account_id="U_TEST_B", analysis_items=analysis)
            self.assertEqual(positions["payload"]["positions"][0]["position"], 10)
            self.assertIsNone(positions["payload"]["positions"][0]["marketValue"])
            self.assertEqual(other["payload"]["positions"][0]["price"], 100)
            self.assertEqual(plan["status"], 200)
            for key in ("action_plan", "linear_action_plan"):
                row = next(item for item in plan["payload"][key] if item["symbol"] == "NVDA")
                self.assertEqual(row["owned_share_quantity"], 10)
                self.assertIsNone(row["current_position_market_value"])
                self.assertIsNone(row["current_position_weight"])
                self.assertEqual(row["desired_action"], "Sell")
                self.assertEqual(row["action"], "Watch / Price Refresh")
                self.assertEqual(row["executable_action_amount"], 0)
                self.assertEqual(row["suggested_share_count"], 0)
                self.assertIn("price", row["price_refresh_diagnostic"].lower())

    def test_stored_tws_quote_is_stale_after_restart_in_positions_and_action_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "previous-session-quote.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(
                        conn, "U_TEST_A",
                        positions=[{"symbol": "NVDA", "position": 10, "avgCost": 90, "price": 100,
                                    "marketValue": 1000, "price_status": "tws_received", "price_source": "last",
                                    "price_last_successful_at": "2026-11-10T10:00:00+00:00", "contract_key": "conid:1"}],
                        summary={"net_liquidation": 100000, "actual_cash": 5000},
                    )
                finally:
                    conn.close()
            analysis = [{**self.sample_analysis_items()[0], "rating": "Sell"}]
            positions = self.run_fake_positions_request(db_path, account_id="U_TEST_A", analysis_items=analysis)
            plan = self.run_fake_action_plan_request(db_path, account_id="U_TEST_A", analysis_items=analysis)
            row = positions["payload"]["positions"][0]
            self.assertEqual(row["price"], 100)
            self.assertEqual(row["price_status"], "cached_stale")
            self.assertEqual(row["price_source"], "cached")
            self.assertEqual(row["price_last_successful_at"], "2026-11-10T10:00:00+00:00")
            for key in ("action_plan", "linear_action_plan"):
                action = next(item for item in plan["payload"][key] if item["symbol"] == "NVDA")
                self.assertEqual(action["desired_action"], "Sell")
                self.assertEqual(action["executable_action_amount"], 1000)
                self.assertEqual(action["suggested_share_count"], 10)
                self.assertNotEqual(action["funding_status"], "Price refresh required")

    def test_successful_refresh_is_current_for_followup_account_requests(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "current-session-quote.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.upsert_ib_account(conn, "U_TEST_A")
                    conn.commit()
                finally:
                    conn.close()
            ib = FakeIB(positions=[FakePosition("U_TEST_A", "NVDA", 10, 90, 1)],
                        summary_items=[FakeSummaryItem("U_TEST_A", "NetLiquidation", "100000"),
                                       FakeSummaryItem("U_TEST_A", "CashBalance", "5000")],
                        managed_accounts=["U_TEST_A"])
            refreshed = self.run_fake_positions_refresh(db_path, ib, account_id="U_TEST_A")
            stored = self.run_fake_positions_request(db_path, account_id="U_TEST_A")
            self.assertEqual(refreshed["payload"]["positions"][0]["price_status"], "tws_received")
            self.assertEqual(stored["payload"]["positions"][0]["price_status"], "tws_received")

    def test_positions_refresh_requests_quotes_when_legacy_tws_setting_is_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "legacy-disabled-endpoint.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.upsert_ib_account(conn, "U_TEST_A")
                    conn.execute(
                        "INSERT INTO app_settings (key, value, updated_at) VALUES ('use_tws_data', '0', ?)",
                        (web_server.utc_now_iso(),),
                    )
                    conn.commit()
                finally:
                    conn.close()
            position = FakePosition("U_TEST_A", "NVDA", 10, 90, 1)
            ib = FakeIB(
                positions=[position],
                summary_items=[FakeSummaryItem("U_TEST_A", "NetLiquidation", "100000"), FakeSummaryItem("U_TEST_A", "CashBalance", "5000")],
                managed_accounts=["U_TEST_A"],
            )
            handler = CapturingPositionsHandler()
            tickers_by_contract_key = {
                web_server.market_data_contract_key(position.contract): FakeTicker(position.contract, price=123.0),
            }
            with mock.patch.object(web_server, "DB_PATH", db_path), \
                 mock.patch.object(web_server, "ensure_event_loop", return_value=None), \
                 mock.patch.object(web_server, "get_ib_connection", return_value=ib), \
                 mock.patch.object(web_server, "unique_market_data_contracts", side_effect=lambda contracts: list(contracts)), \
                 mock.patch.object(web_server, "request_ib_tickers_with_retry", return_value=(tickers_by_contract_key, {}, {"unique_contracts_requested": 1, "initial_quotes_received": 1, "retry_contracts": 0, "retry_quotes_recovered": 0, "cached_prices_used": 0, "unavailable_prices": 0, "incomplete": False, "affected_symbols": []})) as request_quotes, \
                 mock.patch.object(web_server, "list_analysis_symbols", return_value=[]):
                web_server.BakingMoneyHandler.handle_positions_api(handler, refresh=True, account_id="U_TEST_A")

            self.assertEqual(handler.response["status"], 200)
            request_quotes.assert_called_once()
            self.assertEqual(handler.response["payload"]["positions"][0]["price"], 123.0)

    def test_failed_refresh_stales_selected_account_quote_without_affecting_other_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "failed-after-success.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.upsert_ib_account(conn, "U_TEST_A")
                    web_server.upsert_ib_account(conn, "U_TEST_B")
                    conn.commit()
                finally:
                    conn.close()
            ib = FakeIB(
                positions=[FakePosition("U_TEST_A", "NVDA", 10, 90, 1),
                           FakePosition("U_TEST_B", "NVDA", 4, 80, 2)],
                summary_items=[FakeSummaryItem("U_TEST_A", "NetLiquidation", "100000"),
                               FakeSummaryItem("U_TEST_A", "CashBalance", "5000"),
                               FakeSummaryItem("U_TEST_B", "NetLiquidation", "200000"),
                               FakeSummaryItem("U_TEST_B", "CashBalance", "10000")],
                managed_accounts=["U_TEST_A", "U_TEST_B"],
            )
            successful = self.run_fake_positions_refresh(db_path, ib, account_id="U_TEST_A")
            first = successful["payload"]["positions"][0]
            self.assertEqual(first["price_status"], "tws_received")
            handler = CapturingPositionsHandler()
            with mock.patch.object(web_server, "DB_PATH", db_path), \
                 mock.patch.object(web_server, "ensure_event_loop", return_value=None), \
                 mock.patch.object(web_server, "get_ib_connection", side_effect=RuntimeError("TWS disconnected")), \
                 mock.patch.object(web_server, "list_analysis_symbols", return_value=[]):
                web_server.BakingMoneyHandler.handle_positions_api(handler, refresh=True, account_id="U_TEST_A")
            stale = handler.response["payload"]["positions"][0]
            self.assertEqual(handler.response["status"], 200)
            self.assertEqual(stale["price"], first["price"])
            self.assertEqual(stale["price_last_successful_at"], first["price_last_successful_at"])
            self.assertEqual(stale["price_status"], "cached_stale")
            analysis = [{**self.sample_analysis_items()[0], "rating": "Sell"}]
            plan = self.run_fake_action_plan_request(db_path, account_id="U_TEST_A", analysis_items=analysis)
            for key in ("action_plan", "linear_action_plan"):
                row = next(item for item in plan["payload"][key] if item["symbol"] == "NVDA")
                self.assertEqual(row["desired_action"], "Sell")
                self.assertGreater(row["executable_action_amount"], 0)
                self.assertGreater(row["suggested_share_count"], 0)
                self.assertNotEqual(row["funding_status"], "Price refresh required")
            other = self.run_fake_positions_request(db_path, account_id="U_TEST_B")
            self.assertEqual(other["payload"]["positions"][0]["price_status"], "tws_received")

    def test_legacy_migration_with_real_account_id_preserves_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "legacy-real.db")
            self.create_legacy_portfolio_tables(db_path)
            conn = self.open_app_conn(db_path)
            try:
                self.insert_legacy_position(conn, "NVDA", 100, avg_cost=50.0, market_value=10000.0)
                self.insert_legacy_position(conn, "MSFT", 25, avg_cost=200.0, market_value=5000.0)
                self.insert_legacy_summary(conn, "U1111111")
                conn.commit()
            finally:
                conn.close()

            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual(pk_columns(conn, "positions_cache"), ["account_id", "symbol"])
                self.assertEqual(pk_columns(conn, "portfolio_summary_cache"), ["account_id"])
                self.assertNotIn("id", table_columns(conn, "portfolio_summary_cache"))
                accounts = web_server.list_ib_accounts(conn)
                self.assertEqual([row["account_id"] for row in accounts], ["U1111111"])
                rows = conn.execute(
                    "SELECT account_id, symbol, position, avg_cost, market_value FROM positions_cache ORDER BY symbol"
                ).fetchall()
                self.assertEqual([(row["account_id"], row["symbol"]) for row in rows], [("U1111111", "MSFT"), ("U1111111", "NVDA")])
                self.assertEqual(rows[1]["position"], 100)
                self.assertEqual(rows[1]["avg_cost"], 50.0)
                summary = web_server.load_portfolio_summary_cache(conn, "U1111111")
                self.assertEqual(summary["account_id"], "U1111111")
                self.assertEqual(summary["net_liquidation"], 100000.0)
                self.assertEqual(summary["actual_cash"], 7000.0)
            finally:
                conn.close()

    def test_legacy_migration_without_account_id_uses_placeholder(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "legacy-placeholder.db")
            self.create_legacy_portfolio_tables(db_path, include_summary_account_id=False)
            conn = self.open_app_conn(db_path)
            try:
                self.insert_legacy_position(conn, "NVDA", 12)
                conn.commit()
            finally:
                conn.close()

            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()

            conn = self.open_app_conn(db_path)
            try:
                account = web_server.get_ib_account(conn, web_server.LEGACY_IB_ACCOUNT_ID)
                self.assertIsNotNone(account)
                self.assertEqual(account["display_name"], "Legacy Account")
                rows = conn.execute("SELECT account_id, symbol FROM positions_cache").fetchall()
                self.assertEqual([(row["account_id"], row["symbol"]) for row in rows], [(web_server.LEGACY_IB_ACCOUNT_ID, "NVDA")])
            finally:
                conn.close()

    def test_empty_legacy_database_does_not_create_placeholder_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "empty-legacy.db")
            self.create_legacy_portfolio_tables(db_path)

            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual(web_server.list_ib_accounts(conn), [])
                self.assertEqual(pk_columns(conn, "positions_cache"), ["account_id", "symbol"])
                self.assertEqual(pk_columns(conn, "portfolio_summary_cache"), ["account_id"])
            finally:
                conn.close()

    def test_migration_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "idempotent.db")
            self.create_legacy_portfolio_tables(db_path)
            conn = self.open_app_conn(db_path)
            try:
                self.insert_legacy_position(conn, "NVDA", 100)
                self.insert_legacy_summary(conn, "U1111111")
                conn.commit()
            finally:
                conn.close()

            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                web_server.init_db()

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM ib_accounts").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM positions_cache").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM portfolio_summary_cache").fetchone()[0], 1)
                self.assertEqual(pk_columns(conn, "positions_cache"), ["account_id", "symbol"])
            finally:
                conn.close()

    def test_same_symbol_can_exist_in_multiple_accounts(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "multi.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.save_positions_cache(conn, [{"symbol": "NVDA", "position": 100, "avgCost": 50, "marketValue": 10000}], account_id="U1111111")
                    web_server.save_positions_cache(conn, [{"symbol": "NVDA", "position": 25, "avgCost": 400, "marketValue": 2500}], account_id="U2222222")
                    u1 = web_server.load_positions_cache(conn, "U1111111")
                    u2 = web_server.load_positions_cache(conn, "U2222222")
                    self.assertEqual(u1[0]["position"], 100)
                    self.assertEqual(u1[0]["avgCost"], 50)
                    self.assertEqual(u2[0]["position"], 25)
                    self.assertEqual(u2[0]["avgCost"], 400)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM positions_cache WHERE symbol = 'NVDA'").fetchone()[0], 2)
                finally:
                    conn.close()

    def test_position_cache_preserves_explicit_timestamp_meaning_across_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "position-times.db")
            market_time = "2026-11-22T10:00:00+00:00"
            retrieval_time = "2026-11-22T10:01:00+00:00"
            legacy_time = "2026-11-22T10:02:00+00:00"
            rows = [
                {"symbol": "BOTH", "position": 1, "price": 10, "market_observed_at": market_time,
                 "retrieved_at": retrieval_time, "price_last_successful_at": legacy_time},
                {"symbol": "MARKET", "position": 1, "price": 10, "market_observed_at": market_time,
                 "price_last_successful_at": legacy_time},
                {"symbol": "RETRIEVED", "position": 1, "price": 10, "retrieved_at": retrieval_time,
                 "price_last_successful_at": legacy_time},
                {"symbol": "LEGACY", "position": 1, "price": 10,
                 "price_last_successful_at": legacy_time},
                {"symbol": "NONE", "position": 1, "price": 10},
            ]
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.save_positions_cache(conn, rows, account_id="U1111111")
                finally:
                    conn.close()
                conn = web_server.get_db_connection()
                try:
                    saved = {row["symbol"]: row for row in web_server.load_positions_cache(conn, "U1111111")}
                finally:
                    conn.close()
            self.assertEqual((market_time, retrieval_time),
                             (saved["BOTH"]["market_observed_at"], saved["BOTH"]["retrieved_at"]))
            self.assertEqual((market_time, None),
                             (saved["MARKET"]["market_observed_at"], saved["MARKET"]["retrieved_at"]))
            self.assertEqual((None, retrieval_time),
                             (saved["RETRIEVED"]["market_observed_at"], saved["RETRIEVED"]["retrieved_at"]))
            self.assertEqual((None, legacy_time),
                             (saved["LEGACY"]["market_observed_at"], saved["LEGACY"]["retrieved_at"]))
            self.assertEqual((None, None),
                             (saved["NONE"]["market_observed_at"], saved["NONE"]["retrieved_at"]))

    def test_position_cleanup_is_account_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "cleanup.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.save_positions_cache(conn, [{"symbol": "NVDA", "position": 10}, {"symbol": "MSFT", "position": 5}], account_id="U1111111")
                    web_server.save_positions_cache(conn, [{"symbol": "NVDA", "position": 25}, {"symbol": "AMZN", "position": 4}], account_id="U2222222")
                    web_server.save_positions_cache(conn, [{"symbol": "NVDA", "position": 10}], account_id="U1111111")
                    rows = conn.execute("SELECT account_id, symbol FROM positions_cache ORDER BY account_id, symbol").fetchall()
                    self.assertEqual(
                        [(row["account_id"], row["symbol"]) for row in rows],
                        [("U1111111", "NVDA"), ("U2222222", "AMZN"), ("U2222222", "NVDA")],
                    )
                    web_server.save_positions_cache(conn, [], account_id="U1111111")
                    rows = conn.execute("SELECT account_id, symbol FROM positions_cache ORDER BY account_id, symbol").fetchall()
                    self.assertEqual([(row["account_id"], row["symbol"]) for row in rows], [("U2222222", "AMZN"), ("U2222222", "NVDA")])
                finally:
                    conn.close()

    def test_portfolio_summary_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "summary.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.save_portfolio_summary_cache(conn, {"net_liquidation": 100000, "actual_cash": 10000, "base_currency": "USD"}, account_id="U1111111")
                    web_server.save_portfolio_summary_cache(conn, {"net_liquidation": 250000, "actual_cash": 50000, "base_currency": "USD"}, account_id="U2222222")
                    web_server.save_portfolio_summary_cache(conn, {"net_liquidation": 125000, "actual_cash": 15000, "base_currency": "USD"}, account_id="U1111111")
                    self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U1111111")["net_liquidation"], 125000)
                    self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U2222222")["net_liquidation"], 250000)
                    self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U2222222")["actual_cash"], 50000)
                finally:
                    conn.close()

    def test_single_account_helpers_remain_backward_compatible(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "single.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.save_positions_cache(conn, [{"symbol": "MSFT", "position": 7, "marketValue": 700}], account_id="U1111111")
                    web_server.save_portfolio_summary_cache(conn, {"net_liquidation": 7000, "actual_cash": 700}, account_id="U1111111")
                    self.assertEqual(web_server.load_positions_cache(conn)[0]["symbol"], "MSFT")
                    self.assertEqual(web_server.load_portfolio_summary_cache(conn)["net_liquidation"], 7000)
                finally:
                    conn.close()

    def test_ambiguous_multiple_accounts_require_account_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "ambiguous.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.save_positions_cache(conn, [{"symbol": "MSFT", "position": 7}], account_id="U1111111")
                    web_server.save_positions_cache(conn, [{"symbol": "NVDA", "position": 3}], account_id="U2222222")
                    with self.assertRaisesRegex(ValueError, "account_id is required"):
                        web_server.load_positions_cache(conn)
                    with self.assertRaisesRegex(ValueError, "account_id is required"):
                        web_server.load_portfolio_summary_cache(conn)
                finally:
                    conn.close()

    def test_primary_keys_are_account_keyed(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "schema.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual(pk_columns(conn, "ib_accounts"), ["account_id"])
                self.assertEqual(pk_columns(conn, "positions_cache"), ["account_id", "symbol"])
                self.assertEqual(pk_columns(conn, "portfolio_summary_cache"), ["account_id"])
            finally:
                conn.close()

    def test_old_backup_without_ib_accounts_validates_and_migrates(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "old-backup.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
            conn = self.open_app_conn(db_path)
            try:
                conn.execute("DROP TABLE positions_cache")
                conn.execute("DROP TABLE portfolio_summary_cache")
                conn.execute("DROP TABLE ib_accounts")
                conn.execute(f"CREATE TABLE positions_cache ({LEGACY_POSITION_COLUMNS})")
                conn.execute(f"CREATE TABLE portfolio_summary_cache ({LEGACY_SUMMARY_COLUMNS})")
                self.insert_legacy_position(conn, "NVDA", 100)
                self.insert_legacy_summary(conn, "U1111111")
                conn.commit()
            finally:
                conn.close()

            web_server._validate_backup_db_file(db_path)
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()

            conn = self.open_app_conn(db_path)
            try:
                self.assertIsNotNone(web_server.get_ib_account(conn, "U1111111"))
                self.assertEqual(web_server.load_positions_cache(conn, "U1111111")[0]["symbol"], "NVDA")
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U1111111")["net_liquidation"], 100000.0)
            finally:
                conn.close()

    def test_new_backup_preserves_multiple_accounts(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "source.db")
            snapshot_path = os.path.join(tmp, "snapshot.db")
            restored_path = os.path.join(tmp, "restored.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.save_positions_cache(conn, [{"symbol": "NVDA", "position": 100}], account_id="U1111111")
                    web_server.save_positions_cache(conn, [{"symbol": "NVDA", "position": 25}], account_id="U2222222")
                    web_server.save_portfolio_summary_cache(conn, {"net_liquidation": 100000}, account_id="U1111111")
                    web_server.save_portfolio_summary_cache(conn, {"net_liquidation": 250000}, account_id="U2222222")
                finally:
                    conn.close()

            web_server._create_db_backup_snapshot(db_path, snapshot_path)
            web_server._validate_backup_db_file(snapshot_path)
            os.replace(snapshot_path, restored_path)
            with mock.patch.object(web_server, "DB_PATH", restored_path):
                web_server.init_db()

            conn = self.open_app_conn(restored_path)
            try:
                accounts = [row["account_id"] for row in web_server.list_ib_accounts(conn)]
                self.assertEqual(accounts, ["U1111111", "U2222222"])
                self.assertEqual(web_server.load_positions_cache(conn, "U1111111")[0]["position"], 100)
                self.assertEqual(web_server.load_positions_cache(conn, "U2222222")[0]["position"], 25)
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U1111111")["net_liquidation"], 100000)
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U2222222")["net_liquidation"], 250000)
            finally:
                conn.close()

    def test_single_account_summary_filters_rows_to_detected_account(self):
        items = [
            FakeSummaryItem("U1111111", "NetLiquidation", "100000", "USD"),
            FakeSummaryItem("U1111111", "TotalCashValue", "12000", "USD"),
            FakeSummaryItem("U1111111", "SettledCash", "11000", "USD"),
            FakeSummaryItem("U1111111", "CashBalance", "9000", "USD"),
            FakeSummaryItem("", "NetLiquidation", "999999", "USD"),
        ]
        summary = web_server.fetch_ib_portfolio_summary(FakeIB(summary_items=items, managed_accounts=["U1111111"]))
        self.assertEqual(summary["account_id"], "U1111111")
        self.assertEqual(summary["net_liquidation"], 100000.0)
        self.assertEqual(summary["total_cash_value"], 12000.0)
        self.assertEqual(summary["settled_cash"], 11000.0)
        self.assertEqual(summary["ledger_cash_usd"], 9000.0)
        self.assertNotIn("999999", str(summary))

    def test_one_managed_account_allows_multiple_summary_identifiers(self):
        ib = FakeIB(
            positions=[FakePosition("U1111111", "NVDA", 12, 80, 1)],
            summary_items=[
                FakeSummaryItem("U1111111", "NetLiquidation", "120000", "USD"),
                FakeSummaryItem("U1111111", "CashBalance", "5000", "USD"),
                FakeSummaryItem("All", "NetLiquidation", "999999", "USD"),
                FakeSummaryItem("GROUP_SUMMARY", "CashBalance", "888888", "USD"),
            ],
            managed_accounts=["U1111111"],
        )
        summary = web_server.fetch_ib_portfolio_summary(ib)
        self.assertEqual(summary["account_id"], "U1111111")
        self.assertEqual(summary["net_liquidation"], 120000.0)
        self.assertEqual(summary["ledger_cash_usd"], 5000.0)

    def test_zero_managed_multiple_summary_accounts_are_rejected(self):
        items = [
            FakeSummaryItem("U1111111", "NetLiquidation", "100000", "USD"),
            FakeSummaryItem("U2222222", "NetLiquidation", "250000", "USD"),
        ]
        with self.assertRaises(web_server.MultipleIBAccountsDetectedError):
            web_server.fetch_ib_portfolio_summary(FakeIB(summary_items=items))

    def test_live_refresh_rejects_multiple_position_accounts_without_cache_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "multiple-position-accounts.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(
                        conn,
                        "U1111111",
                        positions=[{"symbol": "NVDA", "position": 100, "avgCost": 50, "marketValue": 10000}],
                        summary={"net_liquidation": 100000, "actual_cash": 10000},
                    )
                finally:
                    conn.close()

            ib = FakeIB(
                positions=[
                    FakePosition("U1111111", "NVDA", 100, 50, 1),
                    FakePosition("U2222222", "MSFT", 20, 200, 2),
                ],
                summary_items=[FakeSummaryItem("U1111111", "NetLiquidation", "100000")],
            )
            response = self.run_fake_positions_refresh(db_path, ib)
            self.assertEqual(response["status"], 409)
            self.assertIn("Multiple Interactive Brokers accounts", response["payload"]["error"])

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual([row["account_id"] for row in web_server.list_ib_accounts(conn)], ["U1111111"])
                positions = web_server.load_positions_cache(conn, "U1111111")
                self.assertEqual(len(positions), 1)
                self.assertEqual(positions[0]["symbol"], "NVDA")
                self.assertEqual(positions[0]["position"], 100)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM positions_cache WHERE account_id = 'U2222222'").fetchone()[0], 0)
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U1111111")["net_liquidation"], 100000)
            finally:
                conn.close()

    def test_live_refresh_rejects_managed_position_account_mismatch_without_cache_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "account-mismatch.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(
                        conn,
                        "U1111111",
                        positions=[{"symbol": "NVDA", "position": 100, "avgCost": 50, "marketValue": 10000}],
                        summary={"net_liquidation": 100000, "actual_cash": 10000},
                    )
                finally:
                    conn.close()

            ib = FakeIB(
                positions=[FakePosition("U2222222", "NVDA", 100, 50, 1)],
                summary_items=[FakeSummaryItem("U1111111", "NetLiquidation", "100000")],
                managed_accounts=["U1111111"],
            )
            response = self.run_fake_positions_refresh(db_path, ib)
            self.assertEqual(response["status"], 409)

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual([row["account_id"] for row in web_server.list_ib_accounts(conn)], ["U1111111"])
                self.assertEqual(web_server.load_positions_cache(conn, "U1111111")[0]["position"], 100)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM positions_cache WHERE account_id = 'U2222222'").fetchone()[0], 0)
                self.assertIsNone(web_server.load_portfolio_summary_cache(conn, "U2222222"))
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U1111111")["net_liquidation"], 100000)
            finally:
                conn.close()

    def test_live_refresh_discovers_two_managed_accounts_and_saves_each(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "two-managed-accounts.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()

            ib = FakeIB(
                positions=[
                    FakePosition("U_TEST_A", "NVDA", 100, 10, 1),
                    FakePosition("U_TEST_A", "MSFT", 50, 200, 2),
                    FakePosition("U_TEST_B", "NVDA", 25, 40, 3),
                    FakePosition("U_TEST_B", "AMZN", 4, 500, 4),
                ],
                summary_items=[
                    FakeSummaryItem("U_TEST_A", "NetLiquidation", "100000"),
                    FakeSummaryItem("U_TEST_A", "CashBalance", "10000"),
                    FakeSummaryItem("U_TEST_B", "NetLiquidation", "250000"),
                    FakeSummaryItem("U_TEST_B", "CashBalance", "50000"),
                    FakeSummaryItem("All", "NetLiquidation", "999999"),
                ],
                managed_accounts=["U_TEST_A", "U_TEST_B"],
            )
            response = self.run_fake_positions_refresh(db_path, ib)
            self.assertEqual(response["status"], 409)
            self.assertEqual(response["payload"]["code"], "account_selection_required")
            self.assertEqual(response["payload"]["multi_account_refresh"]["account_count"], 2)

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual([row["account_id"] for row in web_server.list_ib_accounts(conn)], ["U_TEST_A", "U_TEST_B"])
                rows = conn.execute(
                    """
                    SELECT account_id, symbol, position, avg_cost, market_value
                    FROM positions_cache
                    ORDER BY account_id, symbol
                    """
                ).fetchall()
                self.assertEqual(
                    [(row["account_id"], row["symbol"], row["position"], row["avg_cost"]) for row in rows],
                    [
                        ("U_TEST_A", "MSFT", 50, 200),
                        ("U_TEST_A", "NVDA", 100, 10),
                        ("U_TEST_B", "AMZN", 4, 500),
                        ("U_TEST_B", "NVDA", 25, 40),
                    ],
                )
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U_TEST_A")["net_liquidation"], 100000)
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U_TEST_A")["actual_cash"], 10000)
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U_TEST_B")["net_liquidation"], 250000)
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U_TEST_B")["actual_cash"], 50000)
            finally:
                conn.close()

    def test_multi_account_refresh_removes_stale_positions_per_account_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "multi-account-stale-cleanup.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(
                        conn,
                        "U_TEST_A",
                        positions=[{"symbol": "NVDA", "position": 100}, {"symbol": "MSFT", "position": 50}],
                        summary={"net_liquidation": 100000},
                    )
                    self.create_modern_portfolio_state(
                        conn,
                        "U_TEST_B",
                        positions=[{"symbol": "MSFT", "position": 20}, {"symbol": "AMZN", "position": 4}],
                        summary={"net_liquidation": 250000},
                    )
                finally:
                    conn.close()

            ib = FakeIB(
                positions=[
                    FakePosition("U_TEST_A", "NVDA", 100, 10, 1),
                    FakePosition("U_TEST_B", "MSFT", 20, 200, 2),
                    FakePosition("U_TEST_B", "AMZN", 4, 500, 3),
                ],
                summary_items=[
                    FakeSummaryItem("U_TEST_A", "NetLiquidation", "110000"),
                    FakeSummaryItem("U_TEST_B", "NetLiquidation", "260000"),
                ],
                managed_accounts=["U_TEST_A", "U_TEST_B"],
            )
            response = self.run_fake_positions_refresh(db_path, ib)
            self.assertEqual(response["status"], 409)
            self.assertEqual(response["payload"]["code"], "account_selection_required")

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual([row["symbol"] for row in web_server.load_positions_cache(conn, "U_TEST_A")], ["NVDA"])
                self.assertEqual([row["symbol"] for row in web_server.load_positions_cache(conn, "U_TEST_B")], ["AMZN", "MSFT"])
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U_TEST_A")["net_liquidation"], 110000)
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U_TEST_B")["net_liquidation"], 260000)
            finally:
                conn.close()

    def test_new_linked_account_is_registered_on_later_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "new-linked-account.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()

            first_ib = FakeIB(
                positions=[FakePosition("U_TEST_A", "NVDA", 100, 10, 1)],
                summary_items=[FakeSummaryItem("U_TEST_A", "NetLiquidation", "100000")],
                managed_accounts=["U_TEST_A"],
            )
            first_response = self.run_fake_positions_refresh(db_path, first_ib)
            self.assertEqual(first_response["status"], 200)

            second_ib = FakeIB(
                positions=[
                    FakePosition("U_TEST_A", "NVDA", 100, 10, 1),
                    FakePosition("U_TEST_B", "AMZN", 4, 500, 2),
                ],
                summary_items=[
                    FakeSummaryItem("U_TEST_A", "NetLiquidation", "100000"),
                    FakeSummaryItem("U_TEST_B", "NetLiquidation", "250000"),
                ],
                managed_accounts=["U_TEST_A", "U_TEST_B"],
            )
            second_response = self.run_fake_positions_refresh(db_path, second_ib)
            self.assertEqual(second_response["status"], 409)
            self.assertEqual(second_response["payload"]["code"], "account_selection_required")

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual([row["account_id"] for row in web_server.list_ib_accounts(conn)], ["U_TEST_A", "U_TEST_B"])
                self.assertEqual(web_server.load_positions_cache(conn, "U_TEST_A")[0]["symbol"], "NVDA")
                self.assertEqual(web_server.load_positions_cache(conn, "U_TEST_B")[0]["symbol"], "AMZN")
            finally:
                conn.close()

    def test_multi_account_refresh_rejects_unmanaged_position_account_without_cache_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "unexpected-position-account.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(
                        conn,
                        "U_TEST_A",
                        positions=[{"symbol": "NVDA", "position": 100}],
                        summary={"net_liquidation": 100000},
                    )
                finally:
                    conn.close()

            ib = FakeIB(
                positions=[
                    FakePosition("U_TEST_A", "NVDA", 100, 10, 1),
                    FakePosition("U_TEST_C", "AMZN", 4, 500, 2),
                ],
                summary_items=[
                    FakeSummaryItem("U_TEST_A", "NetLiquidation", "110000"),
                    FakeSummaryItem("U_TEST_B", "NetLiquidation", "250000"),
                ],
                managed_accounts=["U_TEST_A", "U_TEST_B"],
            )
            response = self.run_fake_positions_refresh(db_path, ib)
            self.assertEqual(response["status"], 409)

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual([row["account_id"] for row in web_server.list_ib_accounts(conn)], ["U_TEST_A"])
                self.assertEqual(web_server.load_positions_cache(conn, "U_TEST_A")[0]["position"], 100)
                self.assertIsNone(web_server.get_ib_account(conn, "U_TEST_B"))
                self.assertIsNone(web_server.get_ib_account(conn, "U_TEST_C"))
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U_TEST_A")["net_liquidation"], 100000)
            finally:
                conn.close()

    def test_live_refresh_rejects_multiple_summary_accounts_without_cache_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "multiple-summary-accounts.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(
                        conn,
                        "U1111111",
                        positions=[{"symbol": "NVDA", "position": 100, "avgCost": 50, "marketValue": 10000}],
                        summary={"net_liquidation": 100000, "actual_cash": 10000},
                    )
                finally:
                    conn.close()

            ib = FakeIB(
                positions=[FakePosition("U1111111", "NVDA", 100, 50, 1)],
                summary_items=[
                    FakeSummaryItem("U1111111", "NetLiquidation", "100000"),
                    FakeSummaryItem("U2222222", "NetLiquidation", "250000"),
                ],
            )
            response = self.run_fake_positions_refresh(db_path, ib)
            self.assertEqual(response["status"], 409)

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual([row["account_id"] for row in web_server.list_ib_accounts(conn)], ["U1111111"])
                self.assertEqual(web_server.load_positions_cache(conn, "U1111111")[0]["position"], 100)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM positions_cache WHERE account_id = 'U2222222'").fetchone()[0], 0)
                self.assertIsNone(web_server.load_portfolio_summary_cache(conn, "U2222222"))
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U1111111")["net_liquidation"], 100000)
            finally:
                conn.close()

    def test_single_account_live_refresh_still_saves_positions_and_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "single-live-refresh.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()

            ib = FakeIB(
                positions=[FakePosition("U1111111", "NVDA", 12, 80, 1)],
                summary_items=[
                    FakeSummaryItem("U1111111", "NetLiquidation", "120000"),
                    FakeSummaryItem("U1111111", "CashBalance", "5000"),
                ],
                managed_accounts=["U1111111"],
            )
            response = self.run_fake_positions_refresh(db_path, ib)
            self.assertEqual(response["status"], 200)

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual([row["account_id"] for row in web_server.list_ib_accounts(conn)], ["U1111111"])
                position = web_server.load_positions_cache(conn, "U1111111")[0]
                self.assertEqual(position["symbol"], "NVDA")
                self.assertEqual(position["position"], 12)
                self.assertEqual(position["marketValue"], 1200.0)
                summary = web_server.load_portfolio_summary_cache(conn, "U1111111")
                self.assertEqual(summary["net_liquidation"], 120000.0)
                self.assertEqual(summary["ledger_cash_usd"], 5000.0)
            finally:
                conn.close()

    def test_single_managed_account_refresh_allows_multiple_summary_identifiers(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "single-managed-summary-groups.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()

            ib = FakeIB(
                positions=[FakePosition("U1111111", "NVDA", 12, 80, 1)],
                summary_items=[
                    FakeSummaryItem("U1111111", "NetLiquidation", "120000"),
                    FakeSummaryItem("U1111111", "CashBalance", "5000"),
                    FakeSummaryItem("All", "NetLiquidation", "999999"),
                    FakeSummaryItem("GROUP_SUMMARY", "CashBalance", "888888"),
                ],
                managed_accounts=["U1111111"],
            )
            response = self.run_fake_positions_refresh(db_path, ib)
            self.assertEqual(response["status"], 200)

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual([row["account_id"] for row in web_server.list_ib_accounts(conn)], ["U1111111"])
                self.assertEqual(web_server.load_positions_cache(conn, "U1111111")[0]["position"], 12)
                summary = web_server.load_portfolio_summary_cache(conn, "U1111111")
                self.assertEqual(summary["net_liquidation"], 120000.0)
                self.assertEqual(summary["ledger_cash_usd"], 5000.0)
            finally:
                conn.close()

    def test_single_managed_account_refresh_allows_blank_position_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "blank-position-account.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()

            ib = FakeIB(
                positions=[FakePosition("", "NVDA", 12, 80, 1)],
                summary_items=[FakeSummaryItem("U1111111", "NetLiquidation", "120000")],
                managed_accounts=["U1111111"],
            )
            response = self.run_fake_positions_refresh(db_path, ib)
            self.assertEqual(response["status"], 200)

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual([row["account_id"] for row in web_server.list_ib_accounts(conn)], ["U1111111"])
                self.assertEqual(web_server.load_positions_cache(conn, "U1111111")[0]["symbol"], "NVDA")
            finally:
                conn.close()

    def test_zero_managed_accounts_unambiguous_live_data_falls_back_to_single_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "zero-managed-unambiguous.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()

            ib = FakeIB(
                positions=[FakePosition("U1111111", "NVDA", 12, 80, 1)],
                summary_items=[
                    FakeSummaryItem("U1111111", "NetLiquidation", "120000"),
                    FakeSummaryItem("U1111111", "CashBalance", "5000"),
                ],
                managed_accounts=[],
            )
            response = self.run_fake_positions_refresh(db_path, ib)
            self.assertEqual(response["status"], 200)

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual([row["account_id"] for row in web_server.list_ib_accounts(conn)], ["U1111111"])
                self.assertEqual(web_server.load_positions_cache(conn, "U1111111")[0]["position"], 12)
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U1111111")["net_liquidation"], 120000)
            finally:
                conn.close()

    def test_zero_managed_accounts_with_no_usable_ids_selects_no_account(self):
        self.assertIsNone(web_server._select_live_ib_account_id([], [], []))

    def test_ib_accounts_endpoint_returns_deterministic_masked_accounts(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "ib-accounts-api.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.upsert_ib_account(conn, "U_TEST_B")
                    web_server.upsert_ib_account(conn, "U_TEST_A")
                    web_server.save_portfolio_summary_cache(conn, {"net_liquidation": 100000}, account_id="U_TEST_A")
                    conn.commit()
                finally:
                    conn.close()

            response = self.run_fake_ib_accounts_request(db_path)
            self.assertEqual(response["status"], 200)
            self.assertEqual(
                [item["account_id"] for item in response["payload"]["accounts"]],
                ["U_TEST_A", "U_TEST_B"],
            )
            self.assertEqual(
                [item["masked_account_id"] for item in response["payload"]["accounts"]],
                ["U***ST_A", "U***ST_B"],
            )
            self.assertEqual(
                [item["portfolio_data_available"] for item in response["payload"]["accounts"]],
                [True, False],
            )

    def test_positions_api_single_account_without_account_id_preserves_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "positions-single-account-api.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(
                        conn,
                        "U_TEST_A",
                        positions=[{"symbol": "NVDA", "position": 100, "marketValue": 10000}],
                        summary={"net_liquidation": 100000, "actual_cash": 5000},
                    )
                finally:
                    conn.close()

            response = self.run_fake_positions_request(db_path)
            self.assertEqual(response["status"], 200)
            self.assertEqual(response["payload"]["positions"][0]["symbol"], "NVDA")
            self.assertEqual(response["payload"]["portfolio_summary"]["portfolio_value_used"], 100000)

    def test_positions_api_requires_account_selection_for_multiple_accounts(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "positions-multiple-account-required.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(conn, "U_TEST_A", positions=[{"symbol": "NVDA", "position": 100}], summary={"net_liquidation": 100000})
                    self.create_modern_portfolio_state(conn, "U_TEST_B", positions=[{"symbol": "NVDA", "position": 25}], summary={"net_liquidation": 250000})
                finally:
                    conn.close()

            response = self.run_fake_positions_request(db_path)
            self.assertEqual(response["status"], 409)
            self.assertEqual(response["payload"]["code"], "account_selection_required")
            self.assertNotIn("U_TEST_A", str(response["payload"]))
            self.assertNotIn("U_TEST_B", str(response["payload"]))

    def test_positions_api_explicit_account_is_scoped_and_merges_global_analysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "positions-explicit-accounts.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(
                        conn,
                        "U_TEST_A",
                        positions=[{"symbol": "NVDA", "position": 100, "marketValue": 10000, "avgCost": 10}],
                        summary={"net_liquidation": 100000, "actual_cash": 5000},
                    )
                    self.create_modern_portfolio_state(
                        conn,
                        "U_TEST_B",
                        positions=[{"symbol": "NVDA", "position": 25, "marketValue": 5000, "avgCost": 40}],
                        summary={"net_liquidation": 250000, "actual_cash": 50000},
                    )
                finally:
                    conn.close()

            response_a = self.run_fake_positions_request(db_path, account_id="U_TEST_A", analysis_items=self.sample_analysis_items())
            response_b = self.run_fake_positions_request(db_path, account_id="U_TEST_B", analysis_items=self.sample_analysis_items())
            self.assertEqual(response_a["status"], 200)
            self.assertEqual(response_b["status"], 200)
            self.assertEqual(response_a["payload"]["positions"][0]["position"], 100)
            self.assertEqual(response_b["payload"]["positions"][0]["position"], 25)
            self.assertEqual(response_a["payload"]["positions"][0]["rating"], "Buy")
            self.assertEqual(response_b["payload"]["positions"][0]["rating"], "Buy")
            self.assertEqual(response_a["payload"]["portfolio_summary"]["portfolio_value_used"], 100000)
            self.assertEqual(response_b["payload"]["portfolio_summary"]["portfolio_value_used"], 250000)

    def test_positions_api_unknown_account_returns_404_without_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "positions-unknown-account.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(conn, "U_TEST_A", positions=[{"symbol": "NVDA", "position": 100}], summary={"net_liquidation": 100000})
                finally:
                    conn.close()

            response = self.run_fake_positions_request(db_path, account_id="U_TEST_UNKNOWN")
            self.assertEqual(response["status"], 404)
            self.assertEqual(response["payload"]["code"], "account_not_found")
            self.assertNotIn("U_TEST_UNKNOWN", str(response["payload"]))

    def test_positions_refresh_with_account_id_persists_all_accounts_but_returns_selected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "positions-refresh-selected-account.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.upsert_ib_account(conn, "U_TEST_A")
                    web_server.upsert_ib_account(conn, "U_TEST_B")
                    conn.commit()
                finally:
                    conn.close()

            ib = FakeIB(
                positions=[
                    FakePosition("U_TEST_A", "NVDA", 100, 10, 1),
                    FakePosition("U_TEST_B", "NVDA", 25, 40, 2),
                ],
                summary_items=[
                    FakeSummaryItem("U_TEST_A", "NetLiquidation", "100000"),
                    FakeSummaryItem("U_TEST_A", "CashBalance", "5000"),
                    FakeSummaryItem("U_TEST_B", "NetLiquidation", "250000"),
                    FakeSummaryItem("U_TEST_B", "CashBalance", "50000"),
                ],
                managed_accounts=["U_TEST_A", "U_TEST_B"],
            )
            response = self.run_fake_positions_refresh(db_path, ib, account_id="U_TEST_A")
            self.assertEqual(response["status"], 200)
            self.assertEqual(response["payload"]["positions"][0]["position"], 100)
            self.assertEqual(response["payload"]["portfolio_summary"]["portfolio_value_used"], 100000)
            self.assertEqual(response["payload"]["multi_account_refresh"]["account_count"], 2)

            response_b = self.run_fake_positions_request(db_path, account_id="U_TEST_B")
            self.assertEqual(response_b["status"], 200)
            self.assertEqual(response_b["payload"]["positions"][0]["position"], 25)
            self.assertEqual(response_b["payload"]["portfolio_summary"]["portfolio_value_used"], 250000)

    def test_refresh_skips_unready_managed_account_without_blocking_ready_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "refresh-ready-and-unready.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.upsert_ib_account(conn, "U_TEST_A")
                    conn.commit()
                finally:
                    conn.close()

            ib = FakeIB(
                positions=[
                    FakePosition("U_TEST_A", "NVDA", 100, 10, 1),
                    FakePosition("U_TEST_B", "AMZN", 4, 500, 2),
                ],
                summary_items=[
                    FakeSummaryItem("U_TEST_A", "NetLiquidation", "100000"),
                    FakeSummaryItem("U_TEST_A", "CashBalance", "5000"),
                ],
                managed_accounts=["U_TEST_A", "U_TEST_B"],
            )
            response = self.run_fake_positions_refresh(db_path, ib, account_id="U_TEST_A")
            self.assertEqual(response["status"], 200)
            self.assertEqual(response["payload"]["positions"][0]["symbol"], "NVDA")
            self.assertEqual(response["payload"]["multi_account_refresh"]["account_count"], 2)
            self.assertEqual(response["payload"]["multi_account_refresh"]["accounts_refreshed"], ["U***ST_A"])
            self.assertEqual(response["payload"]["multi_account_refresh"]["accounts_skipped"], ["U***ST_B"])

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual([row["account_id"] for row in web_server.list_ib_accounts(conn)], ["U_TEST_A", "U_TEST_B"])
                self.assertEqual(web_server.load_positions_cache(conn, "U_TEST_A")[0]["symbol"], "NVDA")
                self.assertIsNone(web_server.load_portfolio_summary_cache(conn, "U_TEST_B"))
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM positions_cache WHERE account_id = 'U_TEST_B'").fetchone()[0], 0)
            finally:
                conn.close()

    def test_refresh_preserves_cached_state_for_unready_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "refresh-preserve-unready-cache.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(
                        conn,
                        "U_TEST_A",
                        positions=[{"symbol": "NVDA", "position": 10, "marketValue": 1000}],
                        summary={"net_liquidation": 90000},
                    )
                    self.create_modern_portfolio_state(
                        conn,
                        "U_TEST_B",
                        positions=[{"symbol": "AMZN", "position": 4, "marketValue": 2000}],
                        summary={"net_liquidation": 250000},
                    )
                finally:
                    conn.close()

            ib = FakeIB(
                positions=[
                    FakePosition("U_TEST_A", "NVDA", 100, 10, 1),
                    FakePosition("U_TEST_B", "AMZN", 8, 500, 2),
                ],
                summary_items=[
                    FakeSummaryItem("U_TEST_A", "NetLiquidation", "100000"),
                    FakeSummaryItem("U_TEST_A", "CashBalance", "5000"),
                ],
                managed_accounts=["U_TEST_A", "U_TEST_B"],
            )
            response = self.run_fake_positions_refresh(db_path, ib, account_id="U_TEST_A")
            self.assertEqual(response["status"], 200)

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual(web_server.load_positions_cache(conn, "U_TEST_A")[0]["position"], 100)
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U_TEST_A")["net_liquidation"], 100000)
                self.assertEqual(web_server.load_positions_cache(conn, "U_TEST_B")[0]["position"], 4)
                self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U_TEST_B")["net_liquidation"], 250000)
            finally:
                conn.close()

    def test_refresh_without_selection_registers_unready_account_and_still_requires_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "refresh-unready-no-selection.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.upsert_ib_account(conn, "U_TEST_A")
                    conn.commit()
                finally:
                    conn.close()

            ib = FakeIB(
                positions=[FakePosition("U_TEST_A", "NVDA", 100, 10, 1)],
                summary_items=[
                    FakeSummaryItem("U_TEST_A", "NetLiquidation", "100000"),
                    FakeSummaryItem("U_TEST_A", "CashBalance", "5000"),
                ],
                managed_accounts=["U_TEST_A", "U_TEST_B"],
            )
            response = self.run_fake_positions_refresh(db_path, ib)
            self.assertEqual(response["status"], 409)
            self.assertEqual(response["payload"]["code"], "account_selection_required")
            self.assertEqual(response["payload"]["multi_account_refresh"]["accounts_refreshed"], ["U***ST_A"])
            self.assertEqual(response["payload"]["multi_account_refresh"]["accounts_skipped"], ["U***ST_B"])

            conn = self.open_app_conn(db_path)
            try:
                self.assertEqual([row["account_id"] for row in web_server.list_ib_accounts(conn)], ["U_TEST_A", "U_TEST_B"])
                self.assertEqual(web_server.load_positions_cache(conn, "U_TEST_A")[0]["symbol"], "NVDA")
                self.assertIsNone(web_server.load_portfolio_summary_cache(conn, "U_TEST_B"))
            finally:
                conn.close()

    def test_unready_positions_account_returns_empty_available_response(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "positions-unready-account.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(conn, "U_TEST_A", positions=[{"symbol": "NVDA", "position": 100}], summary={"net_liquidation": 100000})
                    web_server.upsert_ib_account(conn, "U_TEST_B")
                    conn.commit()
                finally:
                    conn.close()

            response = self.run_fake_positions_request(db_path, account_id="U_TEST_B")
            self.assertEqual(response["status"], 200)
            self.assertEqual(response["payload"]["positions"], [])
            self.assertFalse(response["payload"]["portfolio_data_available"])
            self.assertEqual(response["payload"]["warning"], web_server.PORTFOLIO_DATA_UNAVAILABLE_ERROR)

    def test_unready_action_plan_returns_portfolio_data_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "action-plan-unready-account.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(conn, "U_TEST_A", positions=[{"symbol": "NVDA", "position": 100}], summary={"net_liquidation": 100000})
                    web_server.upsert_ib_account(conn, "U_TEST_B")
                    conn.commit()
                finally:
                    conn.close()

            response = self.run_fake_action_plan_request(db_path, account_id="U_TEST_B", analysis_items=self.sample_analysis_items())
            detail = self.run_fake_action_plan_detail_request(db_path, "NVDA", account_id="U_TEST_B", analysis_items=self.sample_analysis_items())
            self.assertEqual(response["status"], 409)
            self.assertEqual(response["payload"]["code"], "portfolio_data_unavailable")
            self.assertEqual(detail["status"], 409)
            self.assertEqual(detail["payload"]["code"], "portfolio_data_unavailable")

    def test_action_plan_is_account_scoped_and_detail_uses_same_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "action-plan-account-context.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(
                        conn,
                        "U_TEST_A",
                        positions=[{"symbol": "NVDA", "position": 100, "marketValue": 10000, "price": 100, "avgCost": 10}],
                        summary={"net_liquidation": 100000, "actual_cash": 5000},
                    )
                    self.create_modern_portfolio_state(
                        conn,
                        "U_TEST_B",
                        positions=[{"symbol": "NVDA", "position": 25, "marketValue": 5000, "price": 100, "avgCost": 40}],
                        summary={"net_liquidation": 250000, "actual_cash": 50000},
                    )
                finally:
                    conn.close()

            analysis_items = self.sample_analysis_items()
            response_a = self.run_fake_action_plan_request(db_path, account_id="U_TEST_A", analysis_items=analysis_items)
            response_b = self.run_fake_action_plan_request(db_path, account_id="U_TEST_B", analysis_items=analysis_items)
            self.assertEqual(response_a["status"], 200)
            self.assertEqual(response_b["status"], 200)
            row_a = next(row for row in response_a["payload"]["linear_action_plan"] if row["symbol"] == "NVDA")
            row_b = next(row for row in response_b["payload"]["linear_action_plan"] if row["symbol"] == "NVDA")
            self.assertEqual(row_a["owned_share_quantity"], 100)
            self.assertEqual(row_b["owned_share_quantity"], 25)
            self.assertAlmostEqual(row_a["current_position_weight"], 10.0)
            self.assertAlmostEqual(row_b["current_position_weight"], 1.0)
            self.assertEqual(response_a["payload"]["summary"]["portfolio_value_used"], 100000)
            self.assertEqual(response_b["payload"]["summary"]["portfolio_value_used"], 250000)

            detail_a = self.run_fake_action_plan_detail_request(db_path, "NVDA", account_id="U_TEST_A", analysis_items=analysis_items)
            detail_b = self.run_fake_action_plan_detail_request(db_path, "NVDA", account_id="U_TEST_B", analysis_items=analysis_items)
            self.assertEqual(detail_a["status"], 200)
            self.assertEqual(detail_b["status"], 200)
            self.assertEqual(detail_a["payload"]["action_detail"]["owned_share_quantity"], 100)
            self.assertEqual(detail_b["payload"]["action_detail"]["owned_share_quantity"], 25)

    def test_action_plan_requires_selection_and_rejects_unknown_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "action-plan-account-errors.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(conn, "U_TEST_A", positions=[{"symbol": "NVDA", "position": 100}], summary={"net_liquidation": 100000})
                    self.create_modern_portfolio_state(conn, "U_TEST_B", positions=[{"symbol": "NVDA", "position": 25}], summary={"net_liquidation": 250000})
                finally:
                    conn.close()

            missing = self.run_fake_action_plan_request(db_path, analysis_items=self.sample_analysis_items())
            unknown = self.run_fake_action_plan_request(db_path, account_id="U_TEST_UNKNOWN", analysis_items=self.sample_analysis_items())
            detail_unknown = self.run_fake_action_plan_detail_request(db_path, "NVDA", account_id="U_TEST_UNKNOWN", analysis_items=self.sample_analysis_items())
            self.assertEqual(missing["status"], 409)
            self.assertEqual(missing["payload"]["code"], "account_selection_required")
            self.assertEqual(unknown["status"], 404)
            self.assertEqual(unknown["payload"]["code"], "account_not_found")
            self.assertEqual(detail_unknown["status"], 404)
            self.assertNotIn("U_TEST_UNKNOWN", str(unknown["payload"]))

    def test_single_account_action_plan_backward_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "action-plan-single-account.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    self.create_modern_portfolio_state(
                        conn,
                        "U_TEST_A",
                        positions=[{"symbol": "NVDA", "position": 100, "marketValue": 10000, "price": 100}],
                        summary={"net_liquidation": 100000, "actual_cash": 5000},
                    )
                finally:
                    conn.close()

            response = self.run_fake_action_plan_request(db_path, analysis_items=self.sample_analysis_items())
            detail = self.run_fake_action_plan_detail_request(db_path, "NVDA", analysis_items=self.sample_analysis_items())
            self.assertEqual(response["status"], 200)
            self.assertEqual(detail["status"], 200)
            self.assertEqual(detail["payload"]["action_detail"]["owned_share_quantity"], 100)

    def test_legacy_account_auto_reconciles_to_first_real_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "legacy-reconcile.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.save_positions_cache(
                        conn,
                        [
                            {"symbol": "NVDA", "position": 100, "avgCost": 50, "marketValue": 10000},
                            {"symbol": "MSFT", "position": 20, "avgCost": 200, "marketValue": 4000},
                        ],
                        account_id=web_server.LEGACY_IB_ACCOUNT_ID,
                    )
                    web_server.save_portfolio_summary_cache(
                        conn,
                        {"net_liquidation": 100000, "actual_cash": 10000},
                        account_id=web_server.LEGACY_IB_ACCOUNT_ID,
                    )
                    web_server.action_plan_prices.save_contract_selection(
                        conn, web_server.LEGACY_IB_ACCOUNT_ID, "NVDA", "conid:123",
                        "STK", "USD", "2026-11-22T10:00:00+00:00",
                    )
                    conn.commit()
                    web_server.save_portfolio_summary_cache(
                        conn,
                        {"net_liquidation": 100000, "actual_cash": 10000},
                        account_id="U1111111",
                    )
                    self.assertEqual([row["account_id"] for row in web_server.list_ib_accounts(conn)], ["U1111111"])
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM positions_cache WHERE account_id = ?", (web_server.LEGACY_IB_ACCOUNT_ID,)).fetchone()[0], 0)
                    rows = conn.execute("SELECT account_id, symbol, position, avg_cost, market_value FROM positions_cache ORDER BY symbol").fetchall()
                    self.assertEqual([(row["account_id"], row["symbol"], row["position"]) for row in rows], [("U1111111", "MSFT", 20), ("U1111111", "NVDA", 100)])
                    self.assertEqual(rows[1]["avg_cost"], 50)
                    self.assertEqual(rows[1]["market_value"], 10000)
                    self.assertIsNone(web_server.load_portfolio_summary_cache(conn, web_server.LEGACY_IB_ACCOUNT_ID))
                    self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U1111111")["actual_cash"], 10000)
                    self.assertEqual(
                        web_server.action_plan_prices.load_contract_selections(conn, "U1111111")["NVDA"]["contract_key"],
                        "conid:123",
                    )
                finally:
                    conn.close()

    def test_legacy_reconciliation_is_idempotent_after_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "legacy-reconcile-idempotent.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.save_positions_cache(conn, [{"symbol": "NVDA", "position": 100}], account_id=web_server.LEGACY_IB_ACCOUNT_ID)
                    web_server.save_portfolio_summary_cache(conn, {"net_liquidation": 100000}, account_id="U1111111")
                    web_server.save_positions_cache(conn, [{"symbol": "NVDA", "position": 120}], account_id="U1111111")
                    web_server.save_portfolio_summary_cache(conn, {"net_liquidation": 125000}, account_id="U1111111")
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM ib_accounts").fetchone()[0], 1)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM positions_cache").fetchone()[0], 1)
                    self.assertEqual(web_server.load_positions_cache(conn, "U1111111")[0]["position"], 120)
                    self.assertEqual(web_server.load_portfolio_summary_cache(conn, "U1111111")["net_liquidation"], 125000)
                finally:
                    conn.close()

    def test_legacy_reconciliation_does_not_merge_conflicting_real_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "legacy-conflict.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.save_positions_cache(conn, [{"symbol": "NVDA", "position": 100}], account_id=web_server.LEGACY_IB_ACCOUNT_ID)
                    conn.execute(
                        """
                        INSERT INTO positions_cache (
                          account_id, symbol, position, price, avg_cost, change_percent,
                          market_value, unrealized_pnl, daily_pnl, currency, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        ("U1111111", "MSFT", 20, None, None, None, None, None, None, "USD", web_server.utc_now_iso()),
                    )
                    conn.commit()
                    with self.assertRaisesRegex(RuntimeError, "target account data already exists"):
                        web_server.reconcile_legacy_account_to_real_account(conn, "U1111111")
                    self.assertIsNotNone(web_server.get_ib_account(conn, web_server.LEGACY_IB_ACCOUNT_ID))
                    self.assertIsNone(web_server.get_ib_account(conn, "U1111111"))
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM positions_cache WHERE account_id = ?", (web_server.LEGACY_IB_ACCOUNT_ID,)).fetchone()[0], 1)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM positions_cache WHERE account_id = 'U1111111'").fetchone()[0], 1)
                finally:
                    conn.close()

    def test_multiple_accounts_do_not_trigger_legacy_auto_move(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "legacy-multiple-accounts.db")
            with mock.patch.object(web_server, "DB_PATH", db_path):
                web_server.init_db()
                conn = web_server.get_db_connection()
                try:
                    web_server.save_positions_cache(conn, [{"symbol": "NVDA", "position": 100}], account_id=web_server.LEGACY_IB_ACCOUNT_ID)
                    web_server.upsert_ib_account(conn, "U2222222")
                    conn.execute(
                        """
                        INSERT INTO positions_cache (
                          account_id, symbol, position, price, avg_cost, change_percent,
                          market_value, unrealized_pnl, daily_pnl, currency, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        ("U2222222", "AMZN", 5, None, None, None, None, None, None, "USD", web_server.utc_now_iso()),
                    )
                    conn.commit()
                    web_server.save_positions_cache(conn, [{"symbol": "MSFT", "position": 20}], account_id="U1111111")
                    accounts = [row["account_id"] for row in web_server.list_ib_accounts(conn)]
                    self.assertEqual(set(accounts), {web_server.LEGACY_IB_ACCOUNT_ID, "U1111111", "U2222222"})
                    self.assertEqual(web_server.load_positions_cache(conn, web_server.LEGACY_IB_ACCOUNT_ID)[0]["symbol"], "NVDA")
                    self.assertEqual(web_server.load_positions_cache(conn, "U1111111")[0]["symbol"], "MSFT")
                    self.assertEqual(web_server.load_positions_cache(conn, "U2222222")[0]["symbol"], "AMZN")
                finally:
                    conn.close()


if __name__ == "__main__":
    unittest.main()

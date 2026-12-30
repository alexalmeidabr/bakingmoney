import os
import tempfile
import unittest
from unittest import mock

import web_server


class ManualAnalysisPriceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(web_server, "DB_PATH", os.path.join(self.tmp.name, "test.db"))
        patcher.start()
        self.addCleanup(patcher.stop)
        web_server.init_db()
        self.conn = web_server.get_db_connection()
        self.addCleanup(self.conn.close)
        now = web_server.utc_now_iso()
        self.conn.execute(
            "INSERT INTO analysis_roots (symbol, created_at, updated_at) VALUES ('TEST', ?, ?)",
            (now, now),
        )
        root_id = self.conn.execute("SELECT id FROM analysis_roots WHERE symbol = 'TEST'").fetchone()["id"]
        self.conn.execute(
            """INSERT INTO analysis_versions
               (analysis_root_id, version_number, symbol, company_name, current_price, expected_price,
                confidence_level, assumptions_text, business_model_text, business_summary_text,
                raw_ai_response, source_trigger, created_at)
               VALUES (?, 1, 'TEST', 'Test Company', 100, 200, 5, '', '', '', '{}', 'test', ?)""",
            (root_id, now),
        )
        self.version_id = self.conn.execute("SELECT id FROM analysis_versions WHERE symbol = 'TEST'").fetchone()["id"]
        self.conn.commit()

    def test_manual_price_survives_failed_refresh_and_recalculates_metrics(self):
        detail = web_server.update_manual_analysis_price(self.conn, "TEST", price=125, version_id=self.version_id)
        self.assertEqual(detail["manual_price"], 125)
        self.assertEqual(detail["version"]["current_price"], 125)
        self.assertAlmostEqual(detail["version"]["upside"], 60)
        self.assertAlmostEqual(detail["version"]["expected_cagr"], ((200 / 125) ** 0.2 - 1) * 100)

        with mock.patch.object(web_server, "fetch_ib_prices", return_value={
            "prices": {"TEST": None}, "price_sources": {}, "diagnostics": {}, "skipped_symbols": [],
        }) as fetch:
            result = web_server.refresh_latest_analysis_market_prices(self.conn)
        fetch.assert_called_once_with(["TEST", "SGOV"], return_details=True, require_fresh_symbols={"TEST", "SGOV"})
        self.assertEqual(result["manual_override_symbols"], ["TEST"])
        self.assertEqual(result["updated"], 0)
        self.assertEqual(web_server.get_analysis_detail(self.conn, "TEST")["manual_price"], 125)

        with mock.patch.object(web_server, "request_ai_analysis", side_effect=RuntimeError("stop")) as generate:
            with self.assertRaisesRegex(RuntimeError, "stop"):
                web_server.upsert_analysis(self.conn, "TEST")
        self.assertEqual(generate.call_args.kwargs["current_price"], 125)

    def test_direct_ib_quote_replaces_manual_price(self):
        web_server.update_manual_analysis_price(self.conn, "TEST", price=125)
        with mock.patch.object(web_server, "fetch_ib_prices", return_value={
            "prices": {"TEST": 80}, "price_sources": {"TEST": "last"},
            "fresh_quote_symbols": ["TEST"],
            "diagnostics": {}, "skipped_symbols": [],
        }):
            result = web_server.refresh_latest_analysis_market_prices(self.conn)
        detail = web_server.get_analysis_detail(self.conn, "TEST")
        self.assertEqual(result["manual_replaced_symbols"], ["TEST"])
        self.assertEqual(result["manual_override_symbols"], [])
        self.assertIsNone(detail["manual_price"])
        self.assertIsNone(detail["manual_price_updated_at"])
        self.assertEqual(detail["version"]["current_price"], 80)
        self.assertAlmostEqual(detail["version"]["upside"], 150)

    def test_portfolio_fallback_does_not_replace_manual_price(self):
        web_server.update_manual_analysis_price(self.conn, "TEST", price=125)
        with mock.patch.object(web_server, "fetch_ib_prices", return_value={
            "prices": {"TEST": 80}, "price_sources": {"TEST": "portfolio_market_price_fallback"},
            "diagnostics": {}, "skipped_symbols": [],
        }), mock.patch.object(web_server, "fetch_latest_historical_close") as historical:
            result = web_server.refresh_latest_analysis_market_prices(self.conn)
        historical.assert_not_called()
        self.assertEqual(result["manual_override_symbols"], ["TEST"])
        self.assertEqual(result["manual_replaced_symbols"], [])
        self.assertEqual(web_server.get_analysis_detail(self.conn, "TEST")["version"]["current_price"], 125)

    def test_cached_direct_ib_price_does_not_replace_manual_price(self):
        web_server.update_manual_analysis_price(self.conn, "TEST", price=125)
        with mock.patch.object(web_server, "fetch_ib_prices", return_value={
            "prices": {"TEST": 80}, "price_sources": {"TEST": "last"},
            "fresh_quote_symbols": [], "diagnostics": {}, "skipped_symbols": [],
        }):
            result = web_server.refresh_latest_analysis_market_prices(self.conn)
        self.assertEqual(result["manual_override_symbols"], ["TEST"])
        self.assertEqual(result["manual_replaced_symbols"], [])
        self.assertEqual(web_server.get_analysis_detail(self.conn, "TEST")["version"]["current_price"], 125)

    def test_unknown_quote_source_does_not_clear_manual_price(self):
        web_server.update_manual_analysis_price(self.conn, "TEST", price=125)
        with mock.patch.object(web_server, "fetch_ib_prices", return_value={
            "prices": {"TEST": 80}, "price_sources": {"TEST": "new_unverified_fallback"},
            "diagnostics": {}, "skipped_symbols": [],
        }):
            result = web_server.refresh_latest_analysis_market_prices(self.conn)
        self.assertEqual(result["manual_override_symbols"], ["TEST"])
        self.assertEqual(result["updated"], 0)
        self.assertEqual(web_server.get_analysis_detail(self.conn, "TEST")["manual_price"], 125)

    def test_refresh_only_touches_roots_with_updated_prices(self):
        web_server.update_manual_analysis_price(self.conn, "TEST", price=125)
        old_time = "2000-01-01T00:00:00+00:00"
        self.conn.execute("UPDATE analysis_roots SET updated_at = ? WHERE symbol = 'TEST'", (old_time,))
        self.conn.execute(
            "INSERT INTO analysis_roots (symbol, created_at, updated_at) VALUES ('OTHER', ?, ?)",
            (old_time, old_time),
        )
        other_root = self.conn.execute("SELECT id FROM analysis_roots WHERE symbol = 'OTHER'").fetchone()["id"]
        self.conn.execute(
            """INSERT INTO analysis_versions
               (analysis_root_id, version_number, symbol, company_name, current_price, expected_price,
                confidence_level, assumptions_text, business_model_text, business_summary_text,
                raw_ai_response, source_trigger, created_at)
               VALUES (?, 1, 'OTHER', 'Other Company', 100, 200, 5, '', '', '', '{}', 'test', ?)""",
            (other_root, old_time),
        )
        self.conn.commit()
        with mock.patch.object(web_server, "fetch_ib_prices", return_value={
            "prices": {"TEST": 80, "OTHER": 90},
            "price_sources": {"TEST": "portfolio_market_price_fallback", "OTHER": "last"},
            "diagnostics": {}, "skipped_symbols": [],
        }):
            result = web_server.refresh_latest_analysis_market_prices(self.conn)
        timestamps = {row["symbol"]: row["updated_at"] for row in self.conn.execute(
            "SELECT symbol, updated_at FROM analysis_roots"
        )}
        self.assertEqual(result["updated"], 1)
        self.assertEqual(timestamps["TEST"], old_time)
        self.assertNotEqual(timestamps["OTHER"], old_time)

    def test_refresh_does_not_override_manual_edit_while_ib_request_runs(self):
        web_server.update_manual_analysis_price(self.conn, "TEST", price=125)
        def quote_after_edit(symbols, return_details, require_fresh_symbols):
            self.assertEqual(require_fresh_symbols, {"TEST", "SGOV"})
            web_server.update_manual_analysis_price(self.conn, "TEST", price=130)
            return {"prices": {"TEST": 80}, "price_sources": {"TEST": "last"},
                    "fresh_quote_symbols": ["TEST"],
                    "diagnostics": {}, "skipped_symbols": []}
        with mock.patch.object(web_server, "fetch_ib_prices", side_effect=quote_after_edit):
            result = web_server.refresh_latest_analysis_market_prices(self.conn)
        self.assertEqual(result["updated"], 0)
        self.assertEqual(web_server.get_analysis_detail(self.conn, "TEST")["manual_price"], 130)

    def test_failed_recalculation_rolls_back_manual_price_replacement(self):
        web_server.update_manual_analysis_price(self.conn, "TEST", price=125)
        quote = {"prices": {"TEST": 80}, "price_sources": {"TEST": "last"},
                 "fresh_quote_symbols": ["TEST"],
                 "diagnostics": {}, "skipped_symbols": []}
        with mock.patch.object(web_server, "fetch_ib_prices", return_value=quote), mock.patch.object(
            web_server, "recalculate_version_dynamic_price_metrics", side_effect=RuntimeError("recalculation failed")
        ):
            with self.assertRaisesRegex(RuntimeError, "recalculation failed"):
                web_server.refresh_latest_analysis_market_prices(self.conn)
        self.assertFalse(self.conn.in_transaction)
        detail = web_server.get_analysis_detail(self.conn, "TEST")
        self.assertEqual(detail["manual_price"], 125)
        self.assertEqual(detail["version"]["current_price"], 125)

        with mock.patch.object(web_server, "fetch_ib_prices", return_value=quote):
            result = web_server.refresh_latest_analysis_market_prices(self.conn)
        self.assertEqual(result["manual_replaced_symbols"], ["TEST"])

    def test_clear_requires_valid_ib_price_and_recalculates(self):
        web_server.update_manual_analysis_price(self.conn, "TEST", price=125)
        with mock.patch.object(web_server, "get_latest_price_for_symbol", return_value=None):
            with self.assertRaisesRegex(ValueError, "manual price was kept"):
                web_server.update_manual_analysis_price(self.conn, "TEST", clear=True)
        self.assertEqual(web_server.get_analysis_detail(self.conn, "TEST")["manual_price"], 125)

        with mock.patch.object(web_server, "get_latest_price_for_symbol", return_value=80):
            detail = web_server.update_manual_analysis_price(self.conn, "TEST", clear=True)
        self.assertIsNone(detail["manual_price"])
        self.assertEqual(detail["version"]["current_price"], 80)
        self.assertAlmostEqual(detail["version"]["upside"], 150)

    def test_external_scenario_cagrs_follow_the_new_price(self):
        web_server.create_external_scenario(self.conn, self.version_id, {
            "title": "Independent", "external_weight": 0.4,
            "scenarios": [
                {"name": "Bear", "price_low": 50, "price_high": 80, "probability": 25},
                {"name": "Base", "price_low": 150, "price_high": 200, "probability": 50},
                {"name": "Bull", "price_low": 250, "price_high": 300, "probability": 25},
            ],
        })
        original = web_server.list_external_scenarios(self.conn, self.version_id)[0]["scenarios"][1]["cagr_mid"]
        detail = web_server.update_manual_analysis_price(self.conn, "TEST", price=125)
        base = detail["external_scenarios"][0]["scenarios"][1]
        self.assertNotAlmostEqual(base["cagr_mid"], original)
        self.assertAlmostEqual(base["cagr_mid"], ((175 / 125) ** 0.2 - 1) * 100)

    def test_invalid_price_and_stale_version_leave_saved_price_unchanged(self):
        for bad in (None, 0, -1, float("nan"), float("inf"), True, "125"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                web_server.update_manual_analysis_price(self.conn, "TEST", price=bad)
        with self.assertRaisesRegex(ValueError, "latest analysis version"):
            web_server.update_manual_analysis_price(self.conn, "TEST", price=125, version_id=self.version_id + 1)
        self.assertIsNone(web_server.get_analysis_detail(self.conn, "TEST")["manual_price"])

    def test_add_symbol_with_explicit_price_saves_override_after_generation(self):
        handler = object.__new__(web_server.BakingMoneyHandler)
        handler._read_json_body = lambda: {"symbol": "TEST", "currentPrice": 135}
        handler._send_json = mock.Mock()
        with mock.patch.object(web_server, "upsert_analysis", return_value={}) as generate:
            handler.handle_analysis_post()
        self.assertEqual(generate.call_args.kwargs["current_price"], 135)
        self.assertEqual(web_server.get_analysis_detail(self.conn, "TEST")["manual_price"], 135)
        self.assertEqual(handler._send_json.call_args.kwargs["status"], 201)


if __name__ == "__main__":
    unittest.main()

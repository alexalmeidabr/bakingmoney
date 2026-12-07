import copy
import http.client
import tempfile
import threading
import unittest
from http.server import HTTPServer
from types import SimpleNamespace
from unittest import mock

import bakingmoney_mcp_server
from key_variable_review_preflight import review_key_variable_packet
from key_variable_scoring_preview import FIVE_YEAR_OUTCOME_V2
import web_server


def packet():
    result = {
        "symbol": "TEST",
        "base_version_id": None,
        "methodology_version": FIVE_YEAR_OUTCOME_V2,
        "base_case": {
            "as_of": "2026-12-07",
            "metrics": {"annual_replacement": {"value": 15, "unit": "USD billion"}},
        },
        "key_variables": [{
            "source_variable_id": 12537,
            "variable_text": "GPU replacement costs are materially below Base by 2031.",
            "variable_type": "Bullish",
            "driver_category": "Core Driver",
            "confidence": 6,
            "importance": 9,
            "score_methodology": FIVE_YEAR_OUTCOME_V2,
            "review": {
                "base_relative_valuation": "above",
                "outcome_test": "Annual GPU replacement below $12B by 2031 at comparable output.",
                "confidence_reasoning": "Fleet life and recontracting evidence weakly support this complete outcome.",
                "value_bridge": "Three billion dollars less annual replacement expense increases owner FCF per share.",
                "funding_and_dilution": "At comparable output there is no added funding or share dilution.",
                "base_comparisons": [{
                    "metric": "annual_replacement",
                    "stated_base_value": 15,
                    "operator": "<",
                    "threshold": 12,
                    "unit": "USD billion",
                }],
                "economic_effect_keys": ["gpu_replacement_cash"],
            },
        }],
    }
    for offset in range(1, 6):
        item = copy.deepcopy(result["key_variables"][0])
        item["source_variable_id"] += offset
        item["variable_text"] = f"Distinct annual replacement outcome {offset} changes owner value by 2031."
        item["confidence"] = 5
        item["review"]["neutral_basis"] = "no_usable_evidence"
        item["review"]["economic_effect_keys"] = [f"independent_cash_{offset}"]
        result["key_variables"].append(item)
    return result


class KeyVariablePreflightTests(unittest.TestCase):
    def test_valid_claim_has_a_read_only_preview(self):
        result = review_key_variable_packet(packet())
        self.assertEqual(result["status"], "ready_for_analyst_review")
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["support_preview"]["groups"]["Core Driver Bullish"]["support_points"], .9)

    def test_nbis_wrong_base_and_asml_base_restating_hurdle(self):
        data = packet()
        item = data["key_variables"][0]["review"]["base_comparisons"][0]
        item["stated_base_value"] = 20
        item["threshold"] = 17  # Could satisfy the Bull text despite worse cash than Base.
        result = review_key_variable_packet(data)
        self.assertEqual(result["status"], "needs_review")
        self.assertIsNone(result["support_preview"])
        self.assertEqual({i["code"] for i in result["issues"]},
                         {"BASE_ANCHOR_MISMATCH", "BASE_ALREADY_SATISFIES"})

    def test_unmeasurable_claim_and_missing_valuation_and_base_link(self):
        data = packet()
        review = data["key_variables"][0]["review"]
        review["outcome_test"] = "growth"
        review["value_bridge"] = ""
        review["funding_and_dilution"] = ""
        review["base_comparisons"] = []
        codes = {i["code"] for i in review_key_variable_packet(data)["issues"]}
        self.assertTrue({"UNMEASURABLE_OUTCOME", "MISSING_VALUE_BRIDGE",
                         "MISSING_FUNDING_CHECK", "MISSING_BASE_DIFFERENCE"} <= codes)

    def test_shared_effect_requires_an_explanation_on_both_claims(self):
        data = packet()
        second = copy.deepcopy(data["key_variables"][0])
        second["source_variable_id"] = 12617
        second["variable_text"] = "Owner cash exceeds Base after lower GPU replacement by 2031."
        data["key_variables"].append(second)
        issues = review_key_variable_packet(data)["issues"]
        self.assertEqual([x["code"] for x in issues], ["UNRESOLVED_OVERLAP", "UNRESOLVED_OVERLAP"])
        for item in data["key_variables"]:
            item["review"]["overlap_resolution"] = "Distinct contributions independently isolated in the valuation bridge."
        self.assertEqual(review_key_variable_packet(data)["status"], "ready_for_analyst_review")

    def test_incomplete_set_and_unreviewed_saved_id_are_blocked(self):
        data = packet()
        data["key_variables"].pop()
        result = review_key_variable_packet(data, saved_variable_ids=range(12537, 12543))
        self.assertEqual({issue["code"] for issue in result["issues"]},
                         {"INCOMPLETE_SET", "UNREVIEWED_PREDECESSOR"})
        data["removed_variables"] = [{
            "source_variable_id": 12542,
            "justification": "Duplicates the other cash conversion economics in the common Base.",
        }]
        result = review_key_variable_packet(data, saved_variable_ids=range(12537, 12543))
        self.assertEqual({issue["code"] for issue in result["issues"]}, {"INCOMPLETE_SET"})

    def test_neutral_requires_evidence_basis_without_deleting_variable(self):
        data = packet()
        data["key_variables"][0]["confidence"] = 5
        self.assertEqual(review_key_variable_packet(data)["issues"][0]["code"], "UNEXPLAINED_NEUTRAL")
        data["key_variables"][0]["review"]["neutral_basis"] = "balanced"
        result = review_key_variable_packet(data)
        self.assertEqual(result["status"], "ready_for_analyst_review")
        self.assertEqual(result["support_preview"]["groups"]["Core Driver Bullish"]["support_points"], 0)

    def test_malformed_claim_does_not_crash_and_legacy_score_rejected(self):
        data = packet()
        data["key_variables"][0]["source_variable_id"] = []
        data["key_variables"][0]["review"]["base_comparisons"][0]["metric"] = []
        self.assertEqual(review_key_variable_packet(data)["status"], "needs_review")
        data = packet()
        data["key_variables"][0]["score_methodology"] = "legacy"
        with self.assertRaises(ValueError):
            review_key_variable_packet(data)

    def test_preflight_mcp_route_is_explicitly_allowed(self):
        path = "/api/analysis/TEST/key-variables/preflight"
        self.assertTrue(any(pattern.fullmatch(path) for pattern in bakingmoney_mcp_server.ROUTES["POST"]))
        self.assertEqual(
            bakingmoney_mcp_server.ENDPOINT_BY_NAME["preflight_analysis_key_variables"],
            ("POST", "/api/analysis/{symbol}/key-variables/preflight"),
        )
        tool = next(item for item in bakingmoney_mcp_server.TOOLS
                    if item["name"] == "preflight_analysis_key_variables")
        self.assertTrue(tool["annotations"]["readOnlyHint"])

    def test_http_handler_rejects_stale_base_and_does_not_write(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            web_server, "DB_PATH", directory + "/pilot.db"
        ):
            web_server.init_db()
            conn = web_server.get_db_connection()
            try:
                now = web_server.utc_now_iso()
                root_id = conn.execute(
                    "INSERT INTO analysis_roots (symbol, created_at, updated_at) VALUES ('TEST', ?, ?)",
                    (now, now),
                ).lastrowid
                new_id = web_server._insert_analysis_version(
                    conn, root_id, "TEST", "Test Co", 25, "Model", "Summary", "Base",
                    [{"scenario_name": n, "price_low": lo, "price_high": hi, "probability": p}
                     for n, lo, hi, p in (("Bear", 10, 20, .25), ("Base", 30, 40, .5), ("Bull", 50, 70, .25))],
                    web_server.normalize_key_variables_for_payload([{
                        "variable": "Older saved variable", "type": "Bullish",
                        "driver_category": "Core Driver", "confidence": 5, "importance": 8,
                    }]), "{}", "test",
                )
                conn.commit()
                before = conn.execute("SELECT count(*) FROM analysis_versions").fetchone()[0]
                sent = []
                handler = SimpleNamespace(
                    _read_json_body=lambda: packet(),
                    _send_json=lambda data, status=200: sent.append((status, data)),
                )
                web_server.BakingMoneyHandler.handle_key_variable_review_preflight(handler, "TEST")
                self.assertEqual(sent[0][0], 409)
                body = packet()
                body["base_version_id"] = new_id
                body["key_variables"][0]["source_variable_id"] = conn.execute(
                    "SELECT id FROM analysis_version_key_variables WHERE analysis_version_id = ?",
                    (new_id,),
                ).fetchone()[0]
                source_id = body["key_variables"][0].pop("source_variable_id")
                body["key_variables"][0]["source_variable_ids"] = [source_id]
                for item in body["key_variables"][1:]:
                    item["source_variable_id"] = None
                handler._read_json_body = lambda: body
                web_server.BakingMoneyHandler.handle_key_variable_review_preflight(handler, "TEST")
                self.assertEqual(sent[1][0], 200)
                self.assertEqual(sent[1][1]["status"], "ready_for_analyst_review")
                first_preview = sent[1][1]["support_preview"]["variables"][0]
                self.assertEqual(first_preview["source_variable_id"], source_id)
                self.assertEqual(first_preview["source_variable_ids"], [source_id])
                self.assertEqual(conn.execute("SELECT count(*) FROM analysis_versions").fetchone()[0], before)
            finally:
                conn.close()

    def test_work_agent_http_mcp_round_trip_in_isolated_database(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            web_server, "DB_PATH", directory + "/isolated.db"
        ):
            web_server.init_db()
            with HTTPServer(("127.0.0.1", 0), web_server.BakingMoneyHandler) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                connection_type = http.client.HTTPConnection
                def isolated_connection(_host, _port, **kwargs):
                    return connection_type("127.0.0.1", server.server_port, **kwargs)
                try:
                    with mock.patch.object(bakingmoney_mcp_server.http.client, "HTTPConnection",
                                           side_effect=isolated_connection):
                        result = bakingmoney_mcp_server.call_api({
                            "method": "POST",
                            "path": "/api/analysis/TEST/key-variables/preflight",
                            "json_body": {
                                **packet(),
                                "key_variables": [
                                    {**item, "source_variable_id": None}
                                    for item in packet()["key_variables"]
                                ],
                            },
                        })
                finally:
                    server.shutdown()
                    thread.join(timeout=2)
            self.assertEqual(result["status_code"], 200)
            self.assertEqual(result["data"]["status"], "ready_for_analyst_review")
            conn = web_server.get_db_connection()
            try:
                self.assertEqual(conn.execute("SELECT count(*) FROM analysis_roots").fetchone()[0], 0)
                self.assertEqual(conn.execute("SELECT count(*) FROM analysis_versions").fetchone()[0], 0)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()

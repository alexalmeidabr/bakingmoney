import http.client
import os
import tempfile
import threading
import unittest
from http.server import HTTPServer
from unittest import mock

import bakingmoney_mcp_server
from key_variable_scoring_preview import FIVE_YEAR_OUTCOME_V2
from test_key_variable_review_preflight import packet as sample_packet
import web_server


class KeyVariableShadowDraftTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db_path = os.path.join(self.temp.name, "shadow.db")
        patcher = mock.patch.object(web_server, "DB_PATH", self.db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        web_server.init_db()
        self.conn = web_server.get_db_connection()
        self.addCleanup(self.conn.close)
        now = web_server.utc_now_iso()
        self.root_id = self.conn.execute(
            "INSERT INTO analysis_roots (symbol, created_at, updated_at) VALUES ('TEST', ?, ?)",
            (now, now),
        ).lastrowid
        self.saved_version_id = self._insert_version()
        self.saved_ids = [row["id"] for row in self.conn.execute(
            "SELECT id FROM analysis_version_key_variables WHERE analysis_version_id = ? ORDER BY id",
            (self.saved_version_id,),
        )]
        self.conn.commit()

    def _insert_version(self):
        variables = [
            {"variable": f"Saved economic mechanism {i} changes owner value.",
             "type": "Bullish", "driver_category": "Core Driver",
             "confidence": 5, "importance": 8}
            for i in range(6)
        ]
        return web_server._insert_analysis_version(
            self.conn, self.root_id, "TEST", "Test Co", 25, "Model", "Summary", "Base",
            [{"scenario_name": name, "price_low": low, "price_high": high, "probability": p}
             for name, low, high, p in
             (("Bear", 10, 20, .25), ("Base", 30, 40, .5), ("Bull", 50, 70, .25))],
            web_server.normalize_key_variables_for_payload(variables), "{}", "test",
        )

    def payload(self):
        result = sample_packet()
        result["base_version_id"] = self.saved_version_id
        for item, source_id in zip(result["key_variables"], self.saved_ids):
            item["source_variable_id"] = source_id
        return result

    def _counts(self):
        return (
            self.conn.execute("SELECT count(*) FROM analysis_versions").fetchone()[0],
            self.conn.execute("SELECT count(*) FROM analysis_version_key_variables").fetchone()[0],
            self.conn.execute("SELECT count(*) FROM analysis_key_variable_edits").fetchone()[0],
        )

    def test_append_only_revisions_preserve_live_legacy_scores(self):
        before = self._counts()
        live_before = web_server.get_analysis_detail(self.conn, "TEST")["version"]
        first = web_server.create_review_draft(self.conn, "TEST", self.payload(), web_server.utc_now_iso())
        self.assertEqual(first["revision"], 1)
        self.assertEqual(first["preflight_status"], "ready_for_analyst_review")
        self.assertEqual(first["preflight"]["support_preview"]["groups"]["Core Driver Bullish"]["support_points"], .9)
        self.assertEqual(first["methodology_version"], FIVE_YEAR_OUTCOME_V2)
        revised = self.payload()
        revised["key_variables"][0]["confidence"] = 6.5
        second = web_server.revise_review_draft(
            self.conn, "TEST", first["id"], revised, 1, web_server.utc_now_iso()
        )
        self.assertEqual(second["revision"], 2)
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(second["review_packet"]["key_variables"][0]["confidence"], 6.5)
        self.assertEqual(web_server.get_review_draft(self.conn, "TEST", first["id"])["review_packet"]["key_variables"][0]["confidence"], 6)
        self.assertEqual(len(web_server.list_review_drafts(self.conn, "TEST")), 2)
        self.assertEqual(before, self._counts())
        self.assertEqual(self.conn.execute(
            "SELECT confidence FROM analysis_version_key_variables WHERE id = ?",
            (self.saved_ids[0],),
        ).fetchone()[0], 5)
        live_after = web_server.get_analysis_detail(self.conn, "TEST")["version"]
        for field in ("expected_price", "upside", "rating", "core_confidence_diff",
                      "potential_confidence_diff"):
            self.assertEqual(live_before[field], live_after[field])

    def test_conflicts_and_stale_base_do_not_write(self):
        first = web_server.create_review_draft(self.conn, "TEST", self.payload(), web_server.utc_now_iso())
        with self.assertRaises(web_server.ReviewDraftConflict):
            web_server.create_review_draft(self.conn, "TEST", self.payload(), web_server.utc_now_iso())
        revised = web_server.revise_review_draft(
            self.conn, "TEST", first["id"], self.payload(), 1, web_server.utc_now_iso()
        )
        with self.assertRaises(web_server.ReviewDraftConflict):
            web_server.revise_review_draft(self.conn, "TEST", first["id"], self.payload(), 1, web_server.utc_now_iso())
        self._insert_version()
        self.conn.commit()
        self.assertTrue(web_server.get_review_draft(self.conn, "TEST", revised["id"])["stale_base"])
        with self.assertRaises(web_server.ReviewDraftConflict):
            web_server.revise_review_draft(self.conn, "TEST", revised["id"], self.payload(), 2, web_server.utc_now_iso())
        self.assertEqual(len(web_server.list_review_drafts(self.conn, "TEST")), 2)

    def test_incomplete_preflight_is_stored_as_needs_review(self):
        broken = self.payload()
        broken["key_variables"][0]["review"]["base_comparisons"][0]["stated_base_value"] = 20
        row = web_server.create_review_draft(self.conn, "TEST", broken, web_server.utc_now_iso())
        self.assertEqual(row["preflight_status"], "needs_review")
        self.assertIsNone(row["preflight"]["support_preview"])
        self.assertIn("BASE_ANCHOR_MISMATCH", {issue["code"] for issue in row["preflight"]["issues"]})

    def test_backup_snapshot_contains_shadow_draft_and_original_version(self):
        created = web_server.create_review_draft(self.conn, "TEST", self.payload(), web_server.utc_now_iso())
        destination = os.path.join(self.temp.name, "backup.db")
        web_server._create_db_backup_snapshot(self.db_path, destination)
        backup = web_server.sqlite3.connect(destination)
        try:
            self.assertEqual(backup.execute(
                "SELECT revision FROM analysis_key_variable_review_drafts WHERE id = ?",
                (created["id"],),
            ).fetchone()[0], 1)
            self.assertEqual(backup.execute("SELECT count(*) FROM analysis_versions").fetchone()[0], 1)
        finally:
            backup.close()

    def test_work_agent_http_mcp_create_get_revise_and_read_back(self):
        before = self._counts()
        with HTTPServer(("127.0.0.1", 0), web_server.BakingMoneyHandler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            original = http.client.HTTPConnection

            def connection(_host, _port, **kwargs):
                return original("127.0.0.1", server.server_port, **kwargs)

            def call(method, path, body=None):
                args = {"method": method, "path": path}
                if body is not None:
                    args["json_body"] = body
                return bakingmoney_mcp_server.call_api(args)

            try:
                with mock.patch.object(bakingmoney_mcp_server.http.client, "HTTPConnection", side_effect=connection):
                    path = "/api/analysis/TEST/key-variables/review-drafts"
                    created = call("POST", path, self.payload())
                    self.assertEqual(created["status_code"], 201)
                    draft = created["data"]["draft"]
                    self.assertEqual(draft["revision"], 1)
                    self.assertEqual(call("GET", path)["data"]["drafts"][0]["id"], draft["id"])
                    self.assertNotIn("review_packet", call("GET", path)["data"]["drafts"][0])
                    self.assertEqual(call("GET", f"{path}/{draft['id']}")["data"]["draft"]["revision"], 1)
                    revised = self.payload()
                    revised["key_variables"][0]["confidence"] = 6.5
                    revised["expected_revision"] = 1
                    result = call("PUT", f"{path}/{draft['id']}", revised)
                    self.assertEqual(result["status_code"], 201)
                    self.assertEqual(result["data"]["draft"]["revision"], 2)
                    self.assertEqual(result["data"]["draft"]["review_packet"]["key_variables"][0]["confidence"], 6.5)
                    self.assertEqual(call("PUT", f"{path}/{draft['id']}", revised)["status_code"], 409)
                    self.assertEqual(call("POST", path, self.payload())["status_code"], 409)
            finally:
                server.shutdown()
                thread.join(timeout=2)
        self.assertEqual(before, self._counts())
        self.assertEqual(self.conn.execute(
            "SELECT count(*) FROM analysis_key_variable_review_drafts"
        ).fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()

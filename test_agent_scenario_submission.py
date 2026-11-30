import json
import os
import tempfile
import unittest
from unittest import mock

import web_server


def variables():
    return [
        {"variable": f"Material five-year driver {i}", "type": "Bullish" if i % 2 else "Bearish",
         "driver_category": "Core Driver", "confidence": 5, "importance": 8}
        for i in range(1, 7)
    ]


def run(shift=0):
    return {
        "symbol": "TEST", "assumptions": "Demand, margins and financing determine outcomes.",
        "scenarios": [
            {"name": "Bear", "price_low": 10 + shift, "price_high": 20 + shift, "probability": 25},
            {"name": "Base", "price_low": 30 + shift, "price_high": 40 + shift, "probability": 50},
            {"name": "Bull", "price_low": 60 + shift, "price_high": 80 + shift, "probability": 25},
        ],
    }


class AgentScenarioSubmissionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patcher = mock.patch.object(web_server, "DB_PATH", os.path.join(self.temp.name, "test.db"))
        patcher.start()
        self.addCleanup(patcher.stop)
        web_server.init_db()
        self.conn = web_server.get_db_connection()
        self.addCleanup(self.conn.close)
        now = web_server.utc_now_iso()
        root_id = self.conn.execute(
            "INSERT INTO analysis_roots (symbol, created_at, updated_at) VALUES ('TEST', ?, ?)",
            (now, now),
        ).lastrowid
        self.version_id = web_server._insert_analysis_version(
            self.conn, root_id, "TEST", "Test Co", 25, "Model", "Summary", "Prior assumptions",
            [{"scenario_name": name, "price_low": low, "price_high": high, "probability": prob}
             for name, low, high, prob in (("Bear", 10, 20, .25), ("Base", 30, 40, .5), ("Bull", 60, 80, .25))],
            web_server.normalize_key_variables_for_payload(variables()), "{}", "test",
        )
        self.conn.commit()

    def payload(self, mode="new_version"):
        return {"mode": mode, "base_version_id": self.version_id,
                "scenario_runs": [run(0), run(1), run(2), run(3), run(4)]}

    def test_full_analysis_dry_run_and_new_version(self):
        payload = self.payload()
        payload["key_variables"] = variables()
        payload["key_variables"][0]["confidence"] = 6
        payload["dry_run"] = True
        with mock.patch.object(web_server, "request_ai_step_with_telemetry", side_effect=AssertionError("AI called")):
            preview = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
            self.assertEqual(preview["retained_run_count"], 5)
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)
            payload["dry_run"] = False
            result = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(result["analysis"]["version"]["version_number"], 2)
        self.assertEqual(result["analysis"]["version"]["key_variables"][0]["confidence"], 6)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM analysis_version_scenario_passes WHERE analysis_version_id = ?",
            (result["version_id"],),
        ).fetchone()[0], 5)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM analysis_version_key_variables WHERE analysis_version_id = ?",
            (self.version_id,),
        ).fetchone()[0], 6)

    def test_scenario_only_new_version_copies_variables(self):
        result = web_server.submit_agent_scenarios(self.conn, "TEST", self.payload())
        self.assertEqual(result["analysis"]["version"]["version_number"], 2)
        self.assertEqual(result["key_variable_count"], 6)

    def test_existing_version_overlay_and_weight_validation(self):
        payload = self.payload("add_to_existing")
        payload.update({"title": "Five Work agents", "external_weight": .4})
        result = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(result["external_scenario"]["analysis_version_id"], self.version_id)
        self.assertFalse(result["final_scenario_overlay"]["is_stale"])
        self.assertAlmostEqual(result["final_scenario_overlay"]["external_total_weight"], .4)
        self.assertEqual(len(result["external_scenario"]["agent_runs"]), 5)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)
        payload["external_weight"] = .7
        with self.assertRaisesRegex(ValueError, "more than 100"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(len(web_server.list_external_scenarios(self.conn, self.version_id)), 1)

    def test_revised_variables_require_new_version(self):
        payload = self.payload("add_to_existing")
        payload.update({"key_variables": variables(), "title": "Invalid", "external_weight": .3})
        with self.assertRaisesRegex(ValueError, "new version"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)


if __name__ == "__main__":
    unittest.main()

import hashlib
import json
from copy import deepcopy
import http.client
import os
import tempfile
import threading
import unittest
from http.server import HTTPServer
from unittest import mock

import web_server
import bakingmoney_mcp_server
from agentic_review_provenance import blind_reviewer_input, canonical_hash
from evidence_provenance import (
    COVERAGE_TOPICS, evidence_research_input, evidence_verifier_input, pack_claims,
)
from key_variable_scoring_preview import FIVE_YEAR_OUTCOME_V2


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


def evidence_pack(symbol="TEST"):
    return {
        "symbol": symbol, "as_of": "2026-11-30",
        "reporting_context": {
            "latest_reporting_period": "Q3 2026",
            "latest_release_date": "2026-11-25",
            "material_facts": ["Revenue grew."],
        },
        "guidance_and_outlook": ["Guidance maintained."],
        "segment_and_operating_facts": ["Core segment expanded."],
        "cash_flow_and_balance_sheet": ["Net cash positive."],
        "capital_structure_and_dilution": ["Share count stable."],
        "material_recent_developments": ["New product shipped."],
        "valuation_context": ["Forward earnings considered."],
        "sources": [{
            "title": "Q3 release", "date": "2026-11-25",
            "source_type": "Company release", "url": "https://example.com/release",
        }],
    }


def refresh_evidence_verifier_input(pack, proof):
    assembler, auditor, verifier = proof["agents"]
    research = evidence_research_input(pack, proof["source_manifest"])
    verifier["input_hash"] = canonical_hash(evidence_verifier_input(
        research, pack, proof["claims"], assembler["output"], auditor["output"],
        proof["source_manifest"],
    ))


def evidence_proof(pack):
    manifest = [{
        "source_id": "q3-release", "document_id": "issuer-q3-2026",
        "url": pack["sources"][0]["url"], "source_type": "Company release",
        "published_on": "2026-11-25", "checked_on": pack["as_of"],
        "primary": True, "status": "accessible",
    }]
    claims = [
        {"path": path, "text": text, "kind": "reported_fact",
         "period": "Q3 2026", "units": "not applicable",
         "anchors": [{"source_id": "q3-release", "location": "Financial review",
                      "source_detail": text}]}
        for path, text in pack_claims(pack).items()
    ]
    research_hash = canonical_hash(evidence_research_input(pack, manifest))
    pack_hash = canonical_hash(pack)
    proof = {
        "pack_hash": pack_hash, "source_manifest": manifest,
        "research_source_ids": ["q3-release"], "claims": claims,
        "agents": [
            {"role": "assembler", "run_id": "evidence-1", "input_hash": research_hash,
             "independent_first_pass": True,
             "output": {"draft_pack": deepcopy(pack), "draft_claims": deepcopy(claims), "findings": []}},
            {"role": "omission_auditor", "run_id": "evidence-2", "input_hash": research_hash,
             "independent_first_pass": True, "output": {
                 "coverage": [{"topic": topic, "status": "reviewed", "detail": "Reviewed source section.",
                               "source_ids": ["q3-release"]} for topic in COVERAGE_TOPICS],
                 "findings": [{"id": "warrants", "detail": "Reconcile warrants with the share count."}],
             }},
            {"role": "claim_verifier", "run_id": "evidence-3", "output": {
                "checks": [{"path": claim["path"], "status": "supported",
                            "detail": "Matched disclosure context."} for claim in claims],
                "findings": [],
            }},
        ],
        "lead": {"pack_hash": pack_hash, "unresolved_material_count": 0, "gaps": [],
                 "resolutions": [{"finding_ref": "omission_auditor/warrants",
                                  "disposition": "dismissed_with_evidence",
                                  "detail": "The note confirms zero outstanding warrants."}]},
    }
    refresh_evidence_verifier_input(pack, proof)
    return proof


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
            core_evidence_pack=evidence_pack(), core_evidence_generated_at="2026-11-25T00:00:00Z",
        )
        self.conn.commit()

    def payload(self, mode="new_version"):
        result = {"mode": mode, "base_version_id": self.version_id,
                  "scenario_runs": [run(0), run(1), run(2), run(3), run(4)]}
        if mode == "new_version":
            result["expected_latest_version_id"] = self.conn.execute(
                "SELECT id FROM analysis_versions ORDER BY version_number DESC LIMIT 1"
            ).fetchone()["id"]
        return result

    def reviewed_variables(self):
        source_ids = [row[0] for row in self.conn.execute(
            "SELECT id FROM analysis_version_key_variables WHERE analysis_version_id = ? ORDER BY id",
            (self.version_id,),
        )]
        return [{**item, "source_variable_ids": [source_id], "justification": ""}
                for item, source_id in zip(variables(), source_ids)]

    def v2_payload(self):
        reviewed = self.reviewed_variables()
        packet_variables = []
        for index, item in enumerate(reviewed):
            item["score_methodology"] = FIVE_YEAR_OUTCOME_V2
            item["justification"] = "Reassessed this full five-year outcome against the verified Base model."
            if index == 0:
                item["confidence"] = 6.3
                item["importance"] = 8.5
            packet_variables.append({
                "source_variable_ids": item["source_variable_ids"],
                "variable_text": item["variable"], "variable_type": item["type"],
                "driver_category": item["driver_category"],
                "confidence": item["confidence"], "importance": item["importance"],
                "score_methodology": FIVE_YEAR_OUTCOME_V2,
                "review": {
                    "base_relative_valuation": "above" if item["type"] == "Bullish" else "below",
                    "outcome_test": f"Material funded owner-value outcome {index} by year five.",
                    "confidence_reasoning": "Evidence on both sides was reviewed for the exact five-year hurdle.",
                    "neutral_basis": "balanced" if item["confidence"] == 5 else None,
                    "value_bridge": "Operating economics change funded owner cash and fully diluted value per share.",
                    "funding_and_dilution": "Funding and diluted shares have been checked against the common Base.",
                    "base_comparisons": [],
                    "qualitative_base_difference": "This economic outcome differs materially from the verified Base path.",
                    "economic_effect_keys": [f"independent_effect_{index}"],
                },
            })
        packet = {
            "symbol": "TEST", "base_version_id": self.version_id,
            "methodology_version": FIVE_YEAR_OUTCOME_V2,
            "base_case": {"as_of": "2026-12-07", "metrics": {
                "revenue": {"value": 1000, "unit": "USD million"},
                "profit": {"value": 100, "unit": "USD million"},
                "owner_cash": {"value": 30, "unit": "USD million"},
                "net_debt": {"value": -70, "unit": "USD million"},
                "shares": {"value": 10, "unit": "million shares"}}},
            "key_variables": packet_variables,
        }
        payload = self.payload()
        payload.update({
            "score_methodology": FIVE_YEAR_OUTCOME_V2, "key_variables": reviewed,
            "key_variable_review_packet": packet,
            "final_base_reconciliation": {"consistent": True,
                "explanation": "The final Base owner cash, funding and diluted shares agree with the reviewed economic Base."},
            "core_evidence_pack": evidence_pack(),
        })
        payload["evidence_provenance"] = evidence_proof(payload["core_evidence_pack"])
        saved_rows = self.conn.execute(
            """SELECT id, variable_text, variable_type, driver_category
               FROM analysis_version_key_variables
               WHERE analysis_version_id = ? ORDER BY id""",
            (self.version_id,),
        ).fetchall()
        input_hash = canonical_hash(blind_reviewer_input(
            "TEST", self.version_id, payload["core_evidence_pack"],
            packet["base_case"], saved_rows,
        ))
        pack_hash = canonical_hash(payload["core_evidence_pack"])
        set_hash = canonical_hash({
            "key_variables": reviewed, "removed_variables": [],
        })
        source_ids = [row["id"] for row in saved_rows]
        reviewers = []
        for role in ("evidence", "challenger", "financial_impact"):
            records = []
            for source_id in source_ids:
                record = {"source_variable_id": source_id,
                          "reasoning": "The exact funded outcome was independently reviewed."}
                if role == "financial_impact":
                    record.update(proposed_importance=8,
                                  value_bridge="Conditional owner cash changes per diluted share.")
                else:
                    record.update(proposed_confidence=5, evidence_for=[],
                                  evidence_against=[])
                records.append(record)
            reviewers.append({
                "role": role, "run_id": f"{role}-independent-1",
                "input_hash": input_hash, "blind_first_pass": True,
                "records": records,
            })
        payload["review_provenance"] = {
            "input_hash": input_hash, "pack_hash": pack_hash,
            "final_set_hash": set_hash, "reviewers": reviewers,
            "lead": {
                "unresolved_issue_count": 0, "final_set_hash": set_hash,
                "base_reconciliation": "The economic Base is reconciled to the saved version.",
                "source_review_notes": "The lead checked source dates, URLs and material claims.",
                "decisions": [
                    {"source_variable_id": source_id,
                     "reasoning": "The lead independently resolved this exact five-year claim."}
                    for source_id in source_ids
                ],
            },
            "scenario_agents": [
                {"run_id": f"scenario-{index}", "pack_hash": pack_hash,
                 "final_set_hash": set_hash,
                 "raw_response": json.dumps(item, ensure_ascii=False)}
                for index, item in enumerate(payload["scenario_runs"], start=1)
            ],
        }
        from economic_review_test_support import build_review
        payload["economic_review"] = build_review(payload)
        return payload

    def test_v2_input_hash_survives_integral_float_transport(self):
        payload = self.v2_payload()
        base = payload["key_variable_review_packet"]["base_case"]
        base["metrics"]["owner_cash"]["value"] = 30.0
        saved_rows = self.conn.execute(
            """SELECT id, variable_text, variable_type, driver_category
               FROM analysis_version_key_variables
               WHERE analysis_version_id = ? ORDER BY id""",
            (self.version_id,),
        ).fetchall()
        blind = blind_reviewer_input("TEST", self.version_id,
                                     payload["core_evidence_pack"], base, saved_rows)
        stable_hash = canonical_hash(blind)
        payload["review_provenance"]["input_hash"] = stable_hash
        for reviewer in payload["review_provenance"]["reviewers"]:
            reviewer["input_hash"] = stable_hash
        transported = json.loads(json.dumps(payload).replace('"value": 30.0', '"value": 30'))
        transported["dry_run"] = True
        preview = web_server.submit_agent_scenarios(self.conn, "TEST", transported)
        self.assertEqual(preview["review_provenance_receipt"]["input_hash"], stable_hash)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)
        transported["dry_run"] = False
        saved = web_server.submit_agent_scenarios(self.conn, "TEST", transported)
        self.assertEqual(saved["analysis"]["version"]["review_provenance_status"],
                         "structurally_validated")

    def test_v2_legacy_hash_still_accepts_unchanged_float_payload(self):
        payload = self.v2_payload()
        base = payload["key_variable_review_packet"]["base_case"]
        base["metrics"]["owner_cash"]["value"] = 30.0
        saved_rows = self.conn.execute(
            """SELECT id, variable_text, variable_type, driver_category
               FROM analysis_version_key_variables
               WHERE analysis_version_id = ? ORDER BY id""",
            (self.version_id,),
        ).fetchall()
        blind = blind_reviewer_input("TEST", self.version_id,
                                     payload["core_evidence_pack"], base, saved_rows)
        legacy_hash = hashlib.sha256(json.dumps(
            blind, sort_keys=True, ensure_ascii=False,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")).hexdigest()
        self.assertNotEqual(legacy_hash, canonical_hash(blind))
        payload["review_provenance"]["input_hash"] = legacy_hash
        for reviewer in payload["review_provenance"]["reviewers"]:
            reviewer["input_hash"] = legacy_hash
        payload["dry_run"] = True
        receipt = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(receipt["review_provenance_receipt"]["input_hash"], legacy_hash)


    def test_versioned_rubric_dry_run_save_and_decision_isolation(self):
        payload = self.v2_payload()
        payload["dry_run"] = True
        preview = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(preview["score_methodology"], FIVE_YEAR_OUTCOME_V2)
        self.assertEqual(preview["evidence_provenance_receipt"]["pack_hash"],
                         preview["review_provenance_receipt"]["pack_hash"])
        self.assertEqual(preview["probability_meta"]["probability_source_mode_used"], "ai")
        self.assertIsNone(preview["probability_meta"]["backend_scenario_probabilities"])
        self.assertEqual(preview["support_preview"]["groups"]["Core Driver Bullish"]["support_points"], 1.105)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)
        payload["dry_run"] = False
        result = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        version = result["analysis"]["version"]
        self.assertEqual(version["rating"], "Buy")
        self.assertEqual(preview['scenario_set_rating_preview']['rating'], 'Buy')
        self.assertEqual(preview['rating_status'], 'new_version_preview')
        self.assertIsNone(version["core_confidence_diff"])
        self.assertEqual(version["key_variables"][0]["confidence"], 6.3)
        self.assertEqual(version["key_variables"][0]["importance"], 8.5)
        self.assertEqual(version["review_provenance_status"], "structurally_validated")
        self.assertEqual(version["evidence_provenance_status"], "structurally_validated")
        self.assertEqual(version["evidence_provenance"], payload["evidence_provenance"])
        self.assertEqual(version["evidence_provenance_receipt"], preview["evidence_provenance_receipt"])
        self.assertEqual(version["review_provenance_receipt"]["scenario_run_count"], 5)
        self.assertEqual(web_server.list_analysis_symbols(self.conn)[0]["rating"], "Buy")
        legacy_decision = web_server.list_analysis_symbols(self.conn, decision_only=True)[0]
        self.assertEqual(legacy_decision["analysis_version_id"], self.version_id)
        self.assertEqual(legacy_decision["score_methodology"], "legacy_directional_v1")
        plan = web_server.build_action_plan(self.conn)
        self.assertEqual(plan["summary"]["pending_rating_calibration_symbols"], [])
        self.assertEqual(plan["summary"]["decision_basis"], "latest_analysis_linear_v2")
        self.assertEqual(plan['linear_action_plan'][0]['analysis_version_id'], result['version_id'])
        self.assertEqual(web_server.submit_agent_scenarios(self.conn, "TEST", payload)["version_id"], result["version_id"])

    def test_versioned_rubric_requires_matching_preflight_and_reconciliation(self):
        payload = self.v2_payload()
        payload["key_variables"][0].pop("score_methodology")
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "score_methodology"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        payload = self.v2_payload()
        payload["key_variable_review_packet"]["key_variables"][0]["importance"] = 7
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "differs from the preflight"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        payload = self.v2_payload()
        del payload["final_base_reconciliation"]
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "final Base/scenario reconciliation"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)

    def test_full_v2_blocks_unsupported_claims_unresolved_omissions_and_pack_changes(self):
        for change, expected in (
            ("missing", "requires evidence_provenance"),
            ("wrong_attribution", "unsupported or unresolved"),
            ("omitted_warrants", "resolve every agent finding"),
            ("changed_pack", "pack hash differs"),
        ):
            with self.subTest(change=change):
                payload = self.v2_payload()
                pack = payload["core_evidence_pack"]
                proof = payload["evidence_provenance"]
                if change == "missing":
                    del payload["evidence_provenance"]
                elif change == "wrong_attribution":
                    proof["agents"][2]["output"]["checks"][0]["status"] = "contradicted"
                elif change == "omitted_warrants":
                    proof["lead"]["resolutions"] = []
                else:
                    pack["reporting_context"]["material_facts"].append("Goodwill changed.")
                for dry_run in (True, False):
                    payload["dry_run"] = dry_run
                    with self.assertRaisesRegex(web_server.AnalysisValidationError, expected):
                        web_server.submit_agent_scenarios(self.conn, "TEST", payload)
                self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)

    def test_evidence_preflight_route_returns_bound_receipt_without_database(self):
        path = "/api/analysis/TEST/core-evidence/preflight"
        self.assertTrue(any(pattern.fullmatch(path) for pattern in bakingmoney_mcp_server.ROUTES["POST"]))
        handler = object.__new__(web_server.BakingMoneyHandler)
        payload = self.v2_payload()
        handler.path = path
        handler._read_json_body = lambda: payload
        handler._send_json = lambda result, status=200: (status, result)
        with mock.patch.object(web_server, "get_db_connection", side_effect=AssertionError("Database opened")):
            status, result = handler.do_POST()
            self.assertEqual(status, 200)
            self.assertEqual(result["core_evidence_pack"], payload["core_evidence_pack"])
            self.assertEqual(result["evidence_provenance_receipt"]["pack_hash"],
                             payload["review_provenance"]["pack_hash"])
            proof = payload["evidence_provenance"]
            proof["claims"][0]["anchors"][0]["location"] = "An unverified replacement locator"
            status, result = handler.do_POST()
            self.assertEqual(status, 400)
            self.assertIn("claim_verifier input hash", result["error"])

    def test_v2_full_review_rejects_missing_or_changed_agentic_provenance(self):
        payload = self.v2_payload()
        del payload["review_provenance"]
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "review_provenance"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        payload = self.v2_payload()
        payload["review_provenance"]["reviewers"][1]["records"].pop()
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "every saved predecessor"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        payload = self.v2_payload()
        payload["review_provenance"]["lead"]["unresolved_issue_count"] = 1
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "Lead must resolve"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        payload = self.v2_payload()
        payload["review_provenance"]["scenario_agents"][0]["raw_response"] = json.dumps(run(99))
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "output was changed"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        payload = self.v2_payload()
        payload["review_provenance"]["scenario_agents"][1]["pack_hash"] = "wrong"
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "different pack"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)

    def test_v2_scenario_only_inherits_rubric_and_blocks_legacy_rerun(self):
        saved = web_server.submit_agent_scenarios(self.conn, "TEST", self.v2_payload())
        version_id = saved["version_id"]
        scenario_only = {
            "mode": "new_version", "base_version_id": version_id,
            "expected_latest_version_id": version_id, "scenario_runs": [run(2)],
            "final_base_reconciliation": {"consistent": True,
                "explanation": "The updated scenario Base retains the prior funded owner-cash and dilution anchors."},
        }
        second = web_server.submit_agent_scenarios(self.conn, "TEST", scenario_only)
        self.assertEqual(second["score_methodology"], FIVE_YEAR_OUTCOME_V2)
        self.assertEqual(second["probability_meta"]["probability_source_mode_used"], "ai")
        self.assertEqual(second["analysis"]["version"]["rating"], "Buy")
        self.assertEqual(second["analysis"]["version"]["key_variables"][0]["score_methodology"], FIVE_YEAR_OUTCOME_V2)
        with mock.patch.object(web_server, "generate_core_evidence_pack", side_effect=AssertionError("AI invoked")):
            with self.assertRaisesRegex(web_server.AnalysisValidationError, "Work-agent submission"):
                web_server.rerun_scenarios_from_existing_version(self.conn, "TEST", second["version_id"])

    def test_v2_work_agent_http_dry_run_save_and_independent_get(self):
        server = HTTPServer(("127.0.0.1", 0), web_server.BakingMoneyHandler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def request(method, path, payload=None):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            body = json.dumps(payload).encode("utf-8") if payload is not None else None
            try:
                connection.request(method, path, body=body,
                                   headers={"Content-Type": "application/json"} if body else {})
                response = connection.getresponse()
                return response.status, json.loads(response.read().decode("utf-8"))
            finally:
                connection.close()

        payload = self.v2_payload()
        status, context = request("POST", "/api/analysis/TEST/economic-review/context", {**payload, "dry_run": False})
        self.assertEqual(status, 200)
        self.assertFalse(context["save_permitted"])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM analysis_versions").fetchone()[0], 1)
        payload["dry_run"] = True
        status, preview = request("POST", "/api/analysis/TEST/agent-scenarios", payload)
        self.assertEqual(status, 200)
        self.assertEqual(preview["probability_meta"]["probability_source_mode_used"], "ai")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM analysis_versions").fetchone()[0], 1)
        payload["dry_run"] = False
        status, saved = request("POST", "/api/analysis/TEST/agent-scenarios", payload)
        self.assertEqual(status, 201)
        status, readback = request("GET", "/api/analysis/TEST")
        self.assertEqual(status, 200)
        self.assertEqual(readback["analysis"]["version"]["id"], saved["version_id"])
        self.assertEqual(readback["analysis"]["version"]["key_variables"][0]["confidence"], 6.3)
        self.assertEqual(readback["analysis"]["version"]["rating"], "Buy")
        self.assertEqual(readback["analysis"]["version"]["economic_review"], payload["economic_review"])
        self.assertEqual(readback["analysis"]["version"]["economic_review_status"], "identities_validated_review_recorded")

    def test_full_analysis_dry_run_and_new_version(self):
        payload = self.payload()
        payload["key_variables"] = self.reviewed_variables()
        payload["key_variables"][0]["confidence"] = 6
        payload["key_variables"][0]["justification"] = "Confidence rose with verified demand."
        payload["core_evidence_pack"] = evidence_pack()
        payload["dry_run"] = True
        with mock.patch.object(web_server, "request_ai_step_with_telemetry", side_effect=AssertionError("AI called")):
            preview = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
            self.assertEqual(preview["retained_run_count"], 5)
            self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)
            payload["dry_run"] = False
            result = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(result["analysis"]["version"]["version_number"], 2)
        self.assertEqual(result["analysis"]["version"]["key_variables"][0]["confidence"], 6)
        self.assertEqual(result["analysis"]["version"]["core_evidence_pack"]["as_of"], "2026-11-30")
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM analysis_version_scenario_passes WHERE analysis_version_id = ?",
            (result["version_id"],),
        ).fetchone()[0], 5)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM analysis_version_key_variables WHERE analysis_version_id = ?",
            (self.version_id,),
        ).fetchone()[0], 6)

    def test_tenth_scores_survive_draft_and_work_agent_save(self):
        revised = self.reviewed_variables()
        revised[0]["confidence"] = 5.3
        revised[0]["importance"] = 8.5
        revised[0]["justification"] = "Incremental evidence raises the outcome likelihood."
        draft = web_server.save_key_variable_edits(self.conn, "TEST", self.version_id, revised)
        self.assertEqual(draft["saved_key_variable_edits"]["key_variables"][0]["confidence"], 5.3)
        self.assertEqual(draft["saved_key_variable_edits"]["key_variables"][0]["importance"], 8.5)
        payload = self.payload()
        payload.update({"key_variables": revised, "core_evidence_pack": evidence_pack()})
        saved = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(saved["analysis"]["version"]["key_variables"][0]["confidence"], 5.3)
        self.assertEqual(saved["analysis"]["version"]["key_variables"][0]["importance"], 8.5)
        self.assertIn("5 → 5.3", saved["analysis"]["version"]["key_variables"][0]["change_summary"])

        revised[0]["confidence"] = 5.35
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "0.1 increments"):
            web_server.save_key_variable_edits(self.conn, "TEST", self.version_id, revised)
        revised[0]["confidence"] = 5.3
        revised[0]["importance"] = 8.55
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "0.1 increments"):
            web_server.import_key_variable_edits(self.conn, "TEST", self.version_id,
                                                 {"key_variables": revised})

    def test_scenario_only_new_version_copies_variables(self):
        result = web_server.submit_agent_scenarios(self.conn, "TEST", self.payload())
        self.assertEqual(result["analysis"]["version"]["version_number"], 2)
        self.assertEqual(result["key_variable_count"], 6)
        self.assertIsNone(result["analysis"]["version"]["core_evidence_pack"])
        self.assertTrue(all(not item["justification"] for item in result["analysis"]["version"]["key_variables"]))

    def test_aggregate_assumptions_preserve_all_retained_authors_and_exclude_outlier(self):
        self.conn.execute('INSERT INTO app_settings (key,value,updated_at) VALUES (?,?,?)',
            (web_server.SCENARIO_PROBABILITY_SETTING_SOURCE_MODE,'ai',web_server.utc_now_iso()))
        self.conn.commit()
        payload = self.payload()
        payload['scenario_runs'] = [run(0), run(2), run(4), run(1000)]
        notes = ['A assumes weak demand.', 'B assumes steady demand.', 'C assumes stronger demand.', 'OUTLIER assumes extraordinary demand.']
        for item, note in zip(payload['scenario_runs'], notes): item['assumptions'] = note
        preview = web_server.submit_agent_scenarios(self.conn, 'TEST', dict(payload, dry_run=True))
        self.assertEqual(preview['retained_run_count'], 3)
        self.assertEqual(preview['outlier_pass_indices'], [4])
        self.assertAlmostEqual(preview['scenario_set_expected_price'], 40.75)
        for note in notes[:3]: self.assertIn(note, preview['assumptions'])
        self.assertNotIn(notes[3], preview['assumptions'])
        saved = web_server.submit_agent_scenarios(self.conn, 'TEST', payload)
        readback = web_server.get_analysis_detail(self.conn, 'TEST')['version']
        self.assertEqual(readback['assumptions'], preview['assumptions'])
        self.assertEqual(len(readback['scenario_passes']), 4)
        self.assertEqual([x['parsed_json']['assumptions'] for x in readback['scenario_passes']], notes)
        self.assertEqual(web_server.submit_agent_scenarios(self.conn,'TEST',payload)['version_id'],saved['version_id'])

    def test_single_run_assumptions_are_preserved_verbatim(self):
        payload = self.payload()
        payload['scenario_runs'] = [dict(run(),assumptions='One author; no aggregate narrative.')]
        preview = web_server.submit_agent_scenarios(self.conn, 'TEST', dict(payload,dry_run=True))
        self.assertEqual(preview['assumptions'], 'One author; no aggregate narrative.')

    def test_identical_work_agent_save_reuses_version(self):
        payload = self.payload()
        first = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        again = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(again["version_id"], first["version_id"])
        self.assertTrue(again["already_saved"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 2)

    def test_legacy_payload_without_latest_version_precondition(self):
        payload = self.payload()
        del payload["expected_latest_version_id"]
        payload["dry_run"] = True
        self.assertTrue(web_server.submit_agent_scenarios(self.conn, "TEST", payload)["dry_run"])
        payload["dry_run"] = False
        saved = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(saved["analysis"]["version"]["version_number"], 2)
        self.assertEqual(web_server.submit_agent_scenarios(self.conn, "TEST", payload)["version_id"], saved["version_id"])
        changed = {**payload, "business_summary": "New conclusion"}
        with self.assertRaisesRegex(web_server.AnalysisConflictError, "latest version"):
            web_server.submit_agent_scenarios(self.conn, "TEST", changed)

    def test_identical_retry_uses_saved_preview_after_settings_change(self):
        payload = self.payload()
        first = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.conn.execute(
            "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)",
            (web_server.SCENARIO_PROBABILITY_SETTING_SOURCE_MODE, "ai", web_server.utc_now_iso()),
        )
        self.conn.commit()
        retry = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertTrue(retry["already_saved"])
        self.assertEqual(retry["version_id"], first["version_id"])
        self.assertEqual(retry["scenario_set_expected_price"], first["scenario_set_expected_price"])
        self.assertEqual(retry["scenarios"], first["scenarios"])
        self.assertEqual(retry["probability_meta"], first["probability_meta"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 2)

    def test_identical_retry_reflects_saved_version_price_refresh(self):
        payload = self.payload()
        saved = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        web_server.update_manual_analysis_price(self.conn, "TEST", price=35)
        retry = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(retry["version_id"], saved["version_id"])
        self.assertEqual(retry["scenario_set_expected_cagr"], retry["analysis"]["version"]["expected_cagr"])
        self.assertEqual(retry["scenarios"], retry["analysis"]["version"]["scenarios"])

    def test_changed_save_from_stale_base_is_rejected(self):
        web_server.submit_agent_scenarios(self.conn, "TEST", self.payload())
        changed = self.payload()
        changed["business_summary"] = "A corrected summary"
        changed["expected_latest_version_id"] = self.version_id
        with self.assertRaisesRegex(web_server.AnalysisConflictError, "latest version"):
            web_server.submit_agent_scenarios(self.conn, "TEST", changed)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 2)

    def test_mojibake_in_nested_run_is_rejected_even_in_dry_run(self):
        payload = self.payload()
        payload["dry_run"] = True
        payload["scenario_runs"][0]["assumptions"] += " Q3 sales â‚¬10bn."
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "encoding.*scenario_runs\\[0\\].assumptions"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)

    def test_inherited_corrupted_summary_is_rejected_but_explicit_correction_saves(self):
        bad = "Revenue " + "\u00e2\u201a\u00ac" + "10bn"
        self.conn.execute("UPDATE analysis_versions SET business_summary_text = ? WHERE id = ?",
                          (bad, self.version_id))
        self.conn.commit()
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                payload = self.payload()
                payload["dry_run"] = dry_run
                with self.assertRaisesRegex(web_server.AnalysisValidationError, "encoding.*business_summary"):
                    web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        corrected = self.payload()
        corrected["business_summary"] = "Revenue €10bn"
        saved = web_server.submit_agent_scenarios(self.conn, "TEST", corrected)
        self.assertEqual(saved["analysis"]["version"]["business_summary"], "Revenue €10bn")

    def test_price_change_during_work_submission_rejects_stale_calculation(self):
        other = web_server.get_db_connection()
        self.addCleanup(other.close)
        original = web_server.get_scenario_probability_settings
        changed = False

        def change_price(conn):
            nonlocal changed
            if not changed:
                changed = True
                web_server.update_manual_analysis_price(other, "TEST", price=35)
            return original(conn)

        with mock.patch.object(web_server, "get_scenario_probability_settings", side_effect=change_price):
            with self.assertRaisesRegex(web_server.AnalysisConflictError, "price changed"):
                web_server.submit_agent_scenarios(self.conn, "TEST", self.payload())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)

    def test_valid_unicode_narrative_survives_save_and_readback(self):
        payload = self.payload()
        payload["business_summary"] = "Revenue €10bn — 2029–30 outlook."
        saved = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(saved["analysis"]["version"]["business_summary"], payload["business_summary"])
        self.assertEqual(web_server.get_analysis_detail(self.conn, "TEST")["version"]["business_summary"], payload["business_summary"])

    def test_delete_route_dispatches_only_the_exact_symbol_and_version(self):
        class Capture(web_server.BakingMoneyHandler):
            def handle_analysis_version_delete(self, symbol, version_id):
                self.called = (symbol, version_id)

            def _send_json(self, payload, status=200):
                self.called = (status, payload)

        handler = Capture.__new__(Capture)
        handler.path = "/api/analysis/ASML/versions/864"
        web_server.BakingMoneyHandler.do_DELETE(handler)
        self.assertEqual(handler.called, ("ASML", 864))
        handler.path = "/api/analysis/ASML/versions/not-an-id"
        web_server.BakingMoneyHandler.do_DELETE(handler)
        self.assertEqual(handler.called[0], 400)

    def test_delete_unreferenced_version_preserves_later_version_number(self):
        first = web_server.submit_agent_scenarios(self.conn, "TEST", self.payload())
        # Simulate a historical correction created from v1 before stale-base
        # protection existed, as with ASML v8/v9.
        root_id = self.conn.execute("SELECT id FROM analysis_roots WHERE symbol = 'TEST'").fetchone()["id"]
        second_id = web_server._insert_analysis_version(
            self.conn, root_id, "TEST", "Test Co", 25, "Model", "Corrected summary", "Assumptions",
            [{"scenario_name": name, "price_low": lo, "price_high": hi, "probability": p}
             for name, lo, hi, p in (("Bear", 10, 20, .25), ("Base", 30, 40, .5), ("Bull", 60, 80, .25))],
            web_server.normalize_key_variables_for_payload(variables()), "{}", "test", base_version_id=self.version_id,
        )
        self.conn.commit()
        deleted = web_server.delete_analysis_version(self.conn, "TEST", first["version_id"])
        self.assertEqual(deleted["deleted_version_id"], first["version_id"])
        detail = web_server.get_analysis_detail(self.conn, "TEST")
        self.assertEqual(detail["selected_version_id"], second_id)
        self.assertEqual([v["version_number"] for v in detail["versions"]], [1, 3])
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_delete_rejects_version_used_for_variable_lineage(self):
        first = web_server.submit_agent_scenarios(self.conn, "TEST", self.payload())
        later = self.payload()
        later["base_version_id"] = first["version_id"]
        web_server.submit_agent_scenarios(self.conn, "TEST", later)
        with self.assertRaisesRegex(ValueError, "referenced"):
            web_server.delete_analysis_version(self.conn, "TEST", first["version_id"])

    def test_delete_rejects_last_version_and_wrong_symbol(self):
        with self.assertRaisesRegex(ValueError, "last version"):
            web_server.delete_analysis_version(self.conn, "TEST", self.version_id)
        saved = web_server.submit_agent_scenarios(self.conn, "TEST", self.payload())
        with self.assertRaisesRegex(ValueError, "not found"):
            web_server.delete_analysis_version(self.conn, "OTHER", saved["version_id"])

    def test_version_number_is_not_reused_after_deleting_latest(self):
        second = web_server.submit_agent_scenarios(self.conn, "TEST", self.payload())
        web_server.delete_analysis_version(self.conn, "TEST", second["version_id"])
        web_server.init_db()  # A restart or restore must retain the high-water mark.
        third = web_server.submit_agent_scenarios(self.conn, "TEST", self.payload())
        self.assertEqual([v["version_number"] for v in third["analysis"]["versions"]], [1, 3])
        self.assertNotEqual(third["version_id"], second["version_id"])

    def test_new_versions_keep_active_manual_price_and_explicit_price_replaces_it(self):
        web_server.update_manual_analysis_price(self.conn, "TEST", price=35)
        payload = self.payload()
        payload["current_price"] = 40
        payload["dry_run"] = True
        web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(web_server.get_analysis_detail(self.conn, "TEST")["manual_price"], 35)

        payload["dry_run"] = False
        explicit = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(explicit["analysis"]["manual_price"], 40)
        self.assertEqual(explicit["analysis"]["version"]["current_price"], 40)

        # A historical base version must not revive its old price.
        inherited = web_server.submit_agent_scenarios(self.conn, "TEST", self.payload())
        self.assertEqual(inherited["analysis"]["version"]["current_price"], 40)
        self.assertEqual(inherited["analysis"]["manual_price"], 40)

    def test_in_app_new_version_uses_active_manual_price_with_historical_base(self):
        web_server.update_manual_analysis_price(self.conn, "TEST", price=35)
        valid = web_server.validate_scenario_output(run(), "TEST", current_price=35)["parsed"]
        scenario_runs = [{
            "pass_index": 1, "parsed_json": run(), "validation_status": "valid",
            "rejection_reason": None, "is_outlier": False, "quality_score": 10,
        }]
        core = {"pack": evidence_pack(), "prompt": "Prompt", "generated_at": "2026-11-30T00:00:00Z",
                "model": "test", "reasoning_effort": "low", "telemetry": {}}
        with mock.patch.object(web_server, "generate_core_evidence_pack", return_value=core) as evidence, mock.patch.object(
            web_server, "generate_scenarios_multi_pass", return_value=(valid, scenario_runs)
        ) as generation, mock.patch.object(web_server, "request_ai_step_with_telemetry", side_effect=AssertionError("AI called")):
            detail = web_server.rerun_scenarios_from_existing_version(
                self.conn, "TEST", self.version_id, destination="new_version",
            )
        self.assertEqual(evidence.call_args.kwargs["current_price"], 35)
        self.assertEqual(generation.call_args.kwargs["current_price"], 35)
        self.assertEqual(detail["version"]["current_price"], 35)

    def test_review_requires_every_prior_id_and_a_reason_for_changes(self):
        payload = self.payload()
        payload.update({"key_variables": self.reviewed_variables(), "core_evidence_pack": evidence_pack(), "dry_run": True})
        payload["key_variables"].pop()
        payload["key_variables"].append({**variables()[-1], "source_variable_ids": [],
                                         "justification": "New material driver discovered."})
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "missing IDs"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        payload["key_variables"] = self.reviewed_variables()
        payload["key_variables"][0]["importance"] = 9
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "justification is required"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)

    def test_removed_snapshot_and_split_lineage_survive_save(self):
        payload = self.payload()
        revised = self.reviewed_variables()
        removed = revised.pop()
        revised.append({**revised[0], "variable": "Separate market mechanism", "source_variable_ids": revised[0]["source_variable_ids"],
                        "justification": "Demand and adoption have separate mechanisms."})
        revised[0]["justification"] = "Separates demand from adoption."
        payload.update({"key_variables": revised, "removed_variables": [{"source_variable_id": removed["source_variable_ids"][0],
                        "justification": "No longer material at five years."}], "core_evidence_pack": evidence_pack()})
        result = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        version = result["analysis"]["version"]
        self.assertEqual(len(version["removed_variables"]), 1)
        self.assertEqual(version["removed_variables"][0]["variable_text"], removed["variable"])
        self.assertEqual(sum(item["source_variable_ids"] == revised[0]["source_variable_ids"]
                             for item in version["key_variables"]), 2)
        self.assertTrue(any("Split" in item["change_summary"] for item in version["key_variables"]))
        self.assertIn("Removed:", version["removed_variables"][0]["change_summary"])
        self.assertIn("Type: Bearish → N/A", version["removed_variables"][0]["change_summary"])

    def test_added_variable_review_precedes_reason_with_full_scoring_fields(self):
        revised = self.reviewed_variables()
        removed = revised.pop()
        added = {**variables()[-1], "variable": "New material driver", "type": "Bullish", "source_variable_ids": [],
                 "justification": "New evidence establishes this as material."}
        revised.append(added)
        payload = self.payload()
        payload.update({"key_variables": revised, "core_evidence_pack": evidence_pack(),
                        "removed_variables": [{"source_variable_id": removed["source_variable_ids"][0],
                                               "justification": "Replaced by a distinct driver."}]})
        draft = web_server.save_key_variable_edits(self.conn, "TEST", self.version_id,
            revised, payload["removed_variables"])
        self.assertIn('Added: "New material driver"',
                      draft["saved_key_variable_edits"]["key_variables"][-1]["change_summary"])
        result = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        version = result["analysis"]["version"]
        summary = version["key_variables"][-1]["change_summary"]
        self.assertIn('Added: "New material driver"', summary)
        self.assertIn("Type: N/A → Bullish", summary)
        self.assertIn("Category: N/A → Core Driver", summary)
        self.assertIn("Confidence: N/A → 5", summary)
        self.assertIn("Importance: N/A → 8", summary)
        self.assertEqual(version["key_variables"][-1]["justification"], added["justification"])
        self.assertIn("Confidence: 5 → N/A", version["removed_variables"][0]["change_summary"])

    def test_change_summary_precedes_separate_justification_in_version_and_draft(self):
        revised = self.reviewed_variables()
        revised[0]["type"] = "Bearish"
        revised[0]["confidence"] = 4
        revised[0]["importance"] = 9
        revised[0]["justification"] = "New filings alter the downside likelihood."
        draft = web_server.save_key_variable_edits(self.conn, "TEST", self.version_id, revised)
        edited = draft["saved_key_variable_edits"]["key_variables"][0]
        self.assertIn("Type: Bullish → Bearish", edited["change_summary"])
        self.assertIn("Confidence:", edited["change_summary"])
        self.assertIn("Importance:", edited["change_summary"])
        self.assertEqual(edited["justification"], revised[0]["justification"])

        payload = self.payload()
        payload.update({"key_variables": revised, "core_evidence_pack": evidence_pack()})
        saved = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        changed = saved["analysis"]["version"]["key_variables"][0]
        self.assertEqual(changed["change_summary"], edited["change_summary"])
        self.assertEqual(changed["justification"], revised[0]["justification"])

    def test_legacy_variable_without_valid_lineage_is_not_mislabeled_added(self):
        variable_ids = [row["id"] for row in self.conn.execute(
            "SELECT id FROM analysis_version_key_variables WHERE analysis_version_id = ? ORDER BY id LIMIT 2",
            (self.version_id,),
        )]
        for malformed in (None, '', '[]', '["unknown"]', '17'):
            with self.subTest(malformed=malformed):
                self.conn.execute(
                    """UPDATE analysis_version_key_variables
                       SET source_variable_ids_json = ?, justification = ?, reviewed_new_variable = NULL
                       WHERE id = ?""",
                    (malformed, "Historical note", variable_ids[0]),
                )
                self.conn.execute(
                    "UPDATE analysis_version_key_variables SET source_variable_ids_json = ? WHERE id = ?",
                    (f'[{variable_ids[0]}]', variable_ids[1]),
                )
                self.conn.commit()
                detail = web_server.get_analysis_detail(self.conn, "TEST")
                self.assertEqual(detail["version"]["key_variables"][0]["change_summary"],
                                 "Prior change details unavailable")

    def test_manual_and_import_drafts_require_complete_review(self):
        revised = self.reviewed_variables()
        revised[0]["variable"] = "Updated demand mechanism"
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "justification is required"):
            web_server.save_key_variable_edits(self.conn, "TEST", self.version_id, revised)
        revised[0]["justification"] = "Demand is now measurable through renewals."
        removed = revised.pop()
        with self.assertRaisesRegex(web_server.AnalysisValidationError, "missing IDs"):
            web_server.import_key_variable_edits(self.conn, "TEST", self.version_id,
                                                 {"key_variables": revised})
        result = web_server.save_key_variable_edits(self.conn, "TEST", self.version_id, revised,
            [{"source_variable_id": removed["source_variable_ids"][0], "justification": "Risk is immaterial."}])
        self.assertEqual(len(result["saved_key_variable_edits"]["removed_variables"]), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)

    def test_full_analysis_rejects_missing_or_wrong_company_evidence(self):
        payload = self.payload()
        payload["key_variables"] = self.reviewed_variables()
        for dry_run in (True, False):
            payload["dry_run"] = dry_run
            with self.assertRaisesRegex(ValueError, "core_evidence_pack is required"):
                web_server.submit_agent_scenarios(self.conn, "TEST", payload)
            payload["core_evidence_pack"] = evidence_pack("OTHER")
            with self.assertRaisesRegex(web_server.AnalysisValidationError, "symbol does not match"):
                web_server.submit_agent_scenarios(self.conn, "TEST", payload)
            payload.pop("core_evidence_pack")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)

    def test_evidence_timestamp_validation_precedes_preview_and_save(self):
        for invalid in ([], {}, "", "not-a-date", "2026-11-30T12:00:00"):
            for dry_run in (True, False):
                with self.subTest(invalid=invalid, dry_run=dry_run):
                    payload = self.payload()
                    payload.update({"core_evidence_pack": evidence_pack(),
                                    "core_evidence_generated_at": invalid, "dry_run": dry_run})
                    with self.assertRaisesRegex(web_server.AnalysisValidationError, "core_evidence_generated_at"):
                        web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)

        for mode in ("new_version", "add_to_existing"):
            with self.subTest(mode=mode):
                payload = self.payload(mode)
                payload["core_evidence_generated_at"] = "2026-11-30T12:00:00Z"
                if mode == "add_to_existing":
                    payload.update({"title": "Work agents", "external_weight": .4,
                                    "core_evidence_pack": evidence_pack()})
                with self.assertRaisesRegex(web_server.AnalysisValidationError, "requires a Core Evidence Pack and new_version mode"):
                    web_server.submit_agent_scenarios(self.conn, "TEST", payload)

        payload = self.payload()
        payload.update({"core_evidence_pack": evidence_pack(),
                        "core_evidence_generated_at": "2026-11-30T12:00:00Z"})
        result = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(result["analysis"]["version"]["core_evidence_generated_at"],
                         "2026-11-30T12:00:00Z")

    def test_new_version_rejects_blank_business_fields(self):
        for field in ("business_model", "business_summary"):
            payload = self.payload()
            payload[field] = "  "
            with self.assertRaisesRegex(web_server.AnalysisValidationError, field):
                web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)

    def test_existing_version_overlay_and_weight_validation(self):
        payload = self.payload("add_to_existing")
        payload.update({"title": "Five Work agents", "external_weight": .4,
                        "core_evidence_pack": evidence_pack()})
        result = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(result["external_scenario"]["analysis_version_id"], self.version_id)
        self.assertFalse(result["final_scenario_overlay"]["is_stale"])
        self.assertAlmostEqual(result["final_scenario_overlay"]["external_total_weight"], .4)
        self.assertEqual(len(result["external_scenario"]["agent_runs"]), 5)
        self.assertEqual(result["external_scenario"]["core_evidence_pack"]["symbol"], "TEST")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)
        payload["external_weight"] = .7
        with self.assertRaisesRegex(ValueError, "more than 100"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(len(web_server.list_external_scenarios(self.conn, self.version_id)), 1)

    def test_identical_external_set_retry_does_not_increase_weight(self):
        payload = self.payload("add_to_existing")
        payload.update({"title": "Agent set", "external_weight": .4,
                        "core_evidence_pack": evidence_pack()})
        first = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        retry = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertTrue(retry["already_saved"])
        self.assertEqual(retry["external_scenario"]["id"], first["external_scenario"]["id"])
        self.assertAlmostEqual(retry["final_scenario_overlay"]["external_total_weight"], .4)
        self.assertEqual(len(web_server.list_external_scenarios(self.conn, self.version_id)), 1)

    def test_external_retry_reflects_manual_scenario_edit(self):
        payload = self.payload("add_to_existing")
        payload.update({"title": "Agent set", "external_weight": .4,
                        "core_evidence_pack": evidence_pack()})
        saved = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        edit = json.loads(saved["external_scenario"]["scenario_json"])
        edit["scenarios"][0]["price_low"] += 1
        web_server.update_external_scenario(self.conn, self.version_id,
            saved["external_scenario"]["id"], {"title": "Edited set", "external_weight": 40,
            "scenario_json": edit})
        web_server.recalculate_final_scenario_overlay(self.conn, self.version_id)
        retry = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertTrue(retry["already_saved"])
        self.assertEqual(retry["scenarios"], retry["external_scenario"]["scenarios"])
        self.assertEqual(retry["scenario_set_expected_price"],
                         web_server.calculate_expected_price(retry["external_scenario"]["scenarios"]))
        self.assertIsNone(retry["probability_meta"])
        self.assertIsNone(retry["external_scenario"]["agent_runs"])
        self.assertEqual(len(web_server.list_external_scenarios(self.conn, self.version_id)), 1)

    def test_external_retry_reflects_manual_weight_edit(self):
        payload = self.payload("add_to_existing")
        payload.update({"title": "Agent set", "external_weight": .4})
        saved = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        web_server.update_external_scenario(self.conn, self.version_id,
            saved["external_scenario"]["id"], {"title": "Renamed set", "external_weight": 50,
            "scenario_json": saved["external_scenario"]["scenario_json"]})
        retry = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(retry["external_scenario"]["external_weight"], .5)
        self.assertAlmostEqual(retry["external_total_weight_after"], .5)
        self.assertEqual(len(web_server.list_external_scenarios(self.conn, self.version_id)), 1)

    def test_v2_external_retry_invalidates_rating_after_manual_scenario_edit(self):
        version_id = web_server.submit_agent_scenarios(self.conn, 'TEST', self.v2_payload())['version_id']
        payload = {'mode': 'add_to_existing', 'base_version_id': version_id,
                   'scenario_runs': [run(i) for i in range(5)], 'title': 'V2 agent set', 'external_weight': .4,
                   'final_base_reconciliation': {'consistent': True,
                       'explanation': 'The synthetic scenario set retains the same funded Base economics.'}}
        original = web_server.submit_agent_scenarios(self.conn, 'TEST', payload)
        original_preview = original['scenario_set_rating_preview']
        self.assertEqual(original_preview['rating'], 'Buy')
        self.assertEqual(original_preview['inputs']['effective_expected_price'], 40.75)
        item = original['external_scenario']
        # Renaming or changing overlay weight does not change this set's rating.
        web_server.update_external_scenario(self.conn, version_id, item['id'],
            {'title': 'Renamed set', 'external_weight': .5, 'scenario_json': item['scenario_json']})
        unchanged = web_server.submit_agent_scenarios(self.conn, 'TEST', payload)
        self.assertEqual(unchanged['scenario_set_rating_preview'], original_preview)
        web_server.update_external_scenario(self.conn, version_id, item['id'], {
            'title': 'Edited set', 'external_weight': .5,
            'scenarios': [{'name': name, 'price_low': price, 'price_high': price, 'probability': probability}
                          for name, price, probability in [('Bear', 1, .25), ('Base', 2, .5), ('Bull', 3, .25)]]})
        web_server.recalculate_final_scenario_overlay(self.conn, version_id)
        replay = web_server.submit_agent_scenarios(self.conn, 'TEST', payload)
        self.assertTrue(replay['already_saved'])
        self.assertEqual(replay['scenario_set_expected_price'], 2)
        self.assertIsNone(replay['scenario_set_rating_preview'])
        self.assertEqual(replay['rating_status'], 'invalidated_by_scenario_edit')
        self.assertIsNone(replay['external_scenario']['agent_runs'])
        stored = self.conn.execute('SELECT agent_submission_preview_json FROM analysis_external_scenarios WHERE id = ?',
                                   (item['id'],)).fetchone()[0]
        self.assertEqual(json.loads(stored)['scenario_set_rating_preview'], original_preview)
        self.assertEqual(len(web_server.list_external_scenarios(self.conn, version_id)), 1)

    def test_external_set_rechecks_weight_inside_save_transaction(self):
        payload = self.payload("add_to_existing")
        payload.update({"title": "Agent set", "external_weight": .4})
        other = web_server.get_db_connection()
        self.addCleanup(other.close)
        original = web_server.list_external_scenarios
        changed = False

        def add_competing_set(conn, version_id):
            nonlocal changed
            result = original(conn, version_id)
            if not changed:
                changed = True
                web_server.create_external_scenario(other, version_id, {
                    "title": "Competing set", "external_weight": .7,
                    "scenarios": run()["scenarios"],
                })
            return result

        with mock.patch.object(web_server, "list_external_scenarios", side_effect=add_competing_set):
            with self.assertRaisesRegex(ValueError, "more than 100"):
                web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(len(original(self.conn, self.version_id)), 1)

    def test_existing_version_validates_evidence_before_preview_or_save(self):
        payload = self.payload("add_to_existing")
        payload.update({"title": "Work agents", "external_weight": .4,
                        "core_evidence_pack": evidence_pack("OTHER")})
        for dry_run in (True, False):
            payload["dry_run"] = dry_run
            with self.assertRaisesRegex(web_server.AnalysisValidationError, "symbol does not match"):
                web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_external_scenarios").fetchone()[0], 0)

    def test_malformed_key_variable_types_are_validation_errors(self):
        for field in ("type", "driver_category"):
            for value in ([], {}):
                with self.subTest(field=field, value=value):
                    payload = self.payload()
                    payload["key_variables"] = variables()
                    payload["key_variables"][0][field] = value
                    payload["core_evidence_pack"] = evidence_pack()
                    with self.assertRaisesRegex(web_server.AnalysisValidationError, field):
                        web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)

    def test_weight_edit_preserves_agent_runs_but_scenario_edit_clears_them(self):
        payload = self.payload("add_to_existing")
        payload.update({"title": "Agent set", "external_weight": .4,
                        "core_evidence_pack": evidence_pack()})
        item = web_server.submit_agent_scenarios(self.conn, "TEST", payload)["external_scenario"]
        edit = {"title": "Renamed set", "external_weight": 50,
                "scenario_json": item["scenario_json"]}
        renamed = web_server.update_external_scenario(self.conn, self.version_id, item["id"], edit)
        self.assertEqual(len(renamed["agent_runs"]), 5)
        self.assertEqual(renamed["core_evidence_pack"]["symbol"], "TEST")
        edit["scenario_json"] = json.loads(edit["scenario_json"])
        edit["scenario_json"]["scenarios"][0]["price_low"] += 1
        changed = web_server.update_external_scenario(self.conn, self.version_id, item["id"], edit)
        self.assertIsNone(changed["agent_runs"])
        self.assertIsNone(changed["core_evidence_pack"])

    def test_one_percent_is_a_percentage(self):
        payload = self.payload()
        payload["scenario_runs"] = [run()]
        for percentages in ((1, 74, 25), (1, 49.9, 49)):
            with self.subTest(percentages=percentages):
                for scenario, probability in zip(payload["scenario_runs"][0]["scenarios"], percentages):
                    scenario["probability"] = probability
                validation = web_server.validate_scenario_output(payload["scenario_runs"][0], "TEST", current_price=25)
                self.assertTrue(validation["ok"])
                self.assertAlmostEqual(validation["parsed"]["scenarios"][0]["probability"], .01, places=3)
        result = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(result["analysis"]["version"]["version_number"], 2)

    def test_unhashable_scenario_name_is_rejected(self):
        for name in ([], {}):
            with self.subTest(name=name):
                payload = self.payload()
                payload["scenario_runs"][0]["scenarios"][0]["name"] = name
                validation = web_server.validate_scenario_output(
                    payload["scenario_runs"][0], "TEST", current_price=25
                )
                self.assertFalse(validation["ok"])
                self.assertEqual(validation["reason"], "invalid_scenario_names")
                with self.assertRaisesRegex(
                    web_server.AnalysisValidationError, "invalid_scenario_names"
                ):
                    web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)

    def test_all_outlier_fallback_reports_all_retained(self):
        payload = self.payload()
        payload["scenario_runs"] = [run(0), run(1), run(1000), run(1001)]
        payload["dry_run"] = True
        preview = web_server.submit_agent_scenarios(self.conn, "TEST", payload)
        self.assertEqual(preview["retained_run_count"], 4)
        self.assertEqual(preview["outlier_pass_indices"], [])

    def test_in_app_rerun_adds_external_set_without_new_version(self):
        valid = web_server.validate_scenario_output(run(), "TEST", current_price=25)["parsed"]
        scenario_runs = [{
            "pass_index": 1, "parsed_json": run(), "validation_status": "valid",
            "rejection_reason": None, "is_outlier": False, "quality_score": 10,
        }]
        core = {"pack": evidence_pack(), "prompt": "Prompt", "generated_at": "2026-11-30T00:00:00Z",
                "model": "test", "reasoning_effort": "low", "telemetry": {}}
        with mock.patch.object(web_server, "generate_core_evidence_pack", return_value=core), mock.patch.object(
            web_server, "generate_scenarios_multi_pass", return_value=(valid, scenario_runs)
        ), mock.patch.object(web_server, "request_ai_step_with_telemetry", side_effect=AssertionError("AI called")):
            result = web_server.rerun_scenarios_from_existing_version(
                self.conn, "TEST", self.version_id, destination="add_to_existing",
                external_weight=.5, external_title="In-app rerun",
            )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM analysis_versions").fetchone()[0], 1)
        self.assertEqual(result["external_scenario"]["core_evidence_pack"]["symbol"], "TEST")
        self.assertEqual(len(result["external_scenario"]["agent_runs"]), 1)
        self.assertFalse(result["final_scenario_overlay"]["is_stale"])

    def test_in_app_add_rejects_saved_key_variable_edits_before_generation(self):
        root_id = self.conn.execute("SELECT id FROM analysis_roots WHERE symbol = 'TEST'").fetchone()[0]
        self.conn.execute(
            "INSERT INTO analysis_key_variable_edits (analysis_root_id, based_on_version_id, key_variables_json, updated_at) "
            "VALUES (?, ?, ?, ?)",
            (root_id, self.version_id, json.dumps(variables()), web_server.utc_now_iso()),
        )
        self.conn.commit()
        with mock.patch.object(web_server, "generate_core_evidence_pack", side_effect=AssertionError("AI called")):
            with self.assertRaisesRegex(ValueError, "key-variable edits require a new"):
                web_server.rerun_scenarios_from_existing_version(
                    self.conn, "TEST", self.version_id, destination="add_to_existing",
                    external_weight=.5, external_title="Should not run",
                )

    def test_revised_variables_require_new_version(self):
        payload = self.payload("add_to_existing")
        payload.update({"key_variables": variables(), "title": "Invalid", "external_weight": .3})
        with self.assertRaisesRegex(ValueError, "new version"):
            web_server.submit_agent_scenarios(self.conn, "TEST", payload)


if __name__ == "__main__":
    unittest.main()

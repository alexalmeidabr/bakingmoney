from copy import deepcopy
import json
from pathlib import Path
from unittest import mock
import unittest
from economic_review import EconomicReviewError, validate_economic_review
from economic_review_test_support import build_review, rebind
import test_agent_scenario_submission as submission_tests
import web_server
import bakingmoney_mcp_server
from review_runs import ReviewRunStore


class EconomicReviewTests(unittest.TestCase):
    def setUp(self):
        self.fixture = submission_tests.AgentScenarioSubmissionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.payload = self.fixture.v2_payload()

    def validate(self, review=None):
        review = review or self.payload["economic_review"]
        self.payload["economic_review"] = review
        context = review["context"]
        return validate_economic_review(self.payload, context["aggregate"],
            [i for i,r in enumerate(context["runs"],1) if r["retained"]])

    def test_valid_funded_operating_and_financial_models(self):
        self.assertEqual(self.validate()["status"], "identities_validated_review_recorded")
        financial = build_review(self.payload, kind="financial")
        # A financial-company anchor uses common capital instead of industrial net debt.
        self.payload["key_variable_review_packet"]["base_case"]["metrics"]["common_equity"] = {"value": 1500, "unit": "USD million"}
        from economic_review import review_context
        financial["context"] = review_context(self.payload, financial["context"]["aggregate"], [1,2,3,4,5])
        self.assertEqual(self.validate(rebind(financial))["unresolved_material_count"], 0)

    def test_cash_normalization_and_every_funding_identity_are_checked(self):
        changes=[("cash_close",-50), ("debt_close",30), ("shares_close",1),
                 ("owner_cash",5), ("preferred_close",5), ("sbc_offset_cash",1),
                 ("debt_repaid",40), ("buyback_shares",1), ("conversion_shares",1)]
        for field,amount in changes:
            with self.subTest(field=field):
                review=deepcopy(self.payload["economic_review"])
                review["scenario_models"][0]["scenarios"][0]["years"][0][field]+=amount
                with self.assertRaises(EconomicReviewError): self.validate(rebind(review))
        review=deepcopy(self.payload["economic_review"])
        review["cash_reconciliation"]["owner_cash"]+=10
        with self.assertRaisesRegex(EconomicReviewError,"owner_cash"):self.validate(rebind(review))

    def test_nan_boolean_and_missing_periods_are_rejected(self):
        for value in (float("nan"),float("inf"),True):
            review=build_review(self.payload)
            review["scenario_models"][0]["opening"]["cash"]=value
            with self.assertRaises(EconomicReviewError):self.validate(review)
        review=build_review(self.payload)
        review["scenario_models"][0]["scenarios"][0]["years"].pop()
        with self.assertRaisesRegex(EconomicReviewError,"five annual"):self.validate(rebind(review))

    def test_unfunded_interim_liquidity_and_capital_are_rejected(self):
        review=build_review(self.payload)
        review["scenario_models"][0]["scenarios"][0]["years"][0]["minimum_cash"]=1000
        with self.assertRaisesRegex(EconomicReviewError,"liquidity"):self.validate(rebind(review))
        review=build_review(self.payload,kind="financial")
        review["scenario_models"][0]["scenarios"][0]["years"][0]["required_capital"]=2000
        with self.assertRaisesRegex(EconomicReviewError,"capital"):self.validate(rebind(review))

    def test_models_cannot_be_detached_from_raw_runs_or_evidence(self):
        for key in ("pack_hash","final_set_hash","base_case_hash"):
            review=build_review(self.payload);review["context"][key]="a"*64
            with self.assertRaisesRegex(EconomicReviewError,"context"):self.validate(rebind(review))
        review=build_review(self.payload);review["scenario_models"][0]["run_hash"]="b"*64
        with self.assertRaisesRegex(EconomicReviewError,"identity"):self.validate(rebind(review))

    def test_challenge_missing_coverage_staleness_and_authorship_block(self):
        for change in ("missing", "stale", "author", "unresolved", "outlier"):
            review=build_review(self.payload)
            if change=="missing":review["challenge"]["coverage"].pop()
            if change=="stale":review["growth_trajectory"]["trajectory_assessment"]="changed"
            if change=="author":review["challenge"]["reviewer_id"]=review["context"]["runs"][0]["run_id"]
            if change=="unresolved":review["challenge"]["unresolved_material_count"]=1
            if change=="outlier":review["challenge"]["outlier_dispositions"][0]["retained"]=False
            with self.assertRaises(EconomicReviewError):self.validate(review)

    def test_unjustified_recovery_missing_source_and_valuation_mismatch_block(self):
        review=build_review(self.payload);review["forecast_rationales"].pop()
        with self.assertRaisesRegex(EconomicReviewError,"forecast"):self.validate(rebind(review))
        review=build_review(self.payload);review["forecast_rationales"][0]["source_ids"]=["invented"]
        with self.assertRaisesRegex(EconomicReviewError,"source"):self.validate(rebind(review))
        review=build_review(self.payload);review["scenario_models"][0]["scenarios"][0]["valuation"]["multiple_low"]+=1
        with self.assertRaisesRegex(EconomicReviewError,"price_low"):self.validate(rebind(review))

    def test_numeric_base_anchor_cannot_be_a_different_forecast(self):
        review=build_review(self.payload)
        self.payload["key_variable_review_packet"]["base_case"]["metrics"]["owner_cash"]["value"]=592
        from economic_review import review_context
        review["context"]=review_context(self.payload,review["context"]["aggregate"],[1,2,3,4,5])
        with self.assertRaisesRegex(EconomicReviewError,"Base.owner_cash"):self.validate(rebind(review))

    def test_normalization_and_context_boolean_types_cannot_silently_change(self):
        review=build_review(self.payload)
        review["cash_reconciliation"]["normalized_annual_owner_cash"]=592
        with self.assertRaisesRegex(EconomicReviewError,"opening.owner_cash"):self.validate(rebind(review))
        review=build_review(self.payload)
        review["context"]["runs"][0]["retained"]=1
        with self.assertRaisesRegex(EconomicReviewError,"context"):self.validate(rebind(review))

    def test_quarter_and_annual_history_may_share_the_same_period_end(self):
        review=build_review(self.payload)
        annual=deepcopy(review["growth_trajectory"]["periods"][0]);annual["frequency"]="annual"
        review["growth_trajectory"]["periods"].append(annual)
        self.assertEqual(self.validate(rebind(review))["unresolved_material_count"],0)

    def test_deterioration_requires_numeric_funded_stress_models(self):
        review=build_review(self.payload)
        review["growth_trajectory"]["classifications"]["owner_cash"]="declining"
        with self.assertRaisesRegex(EconomicReviewError,"deteriorating"):self.validate(rebind(review))
        for model,raw in zip(review["scenario_models"],self.payload["scenario_runs"]):
            for kind in ("persistent_weakness","delayed_recovery"):
                stress=deepcopy(model);stress["scenarios"]=stress["scenarios"][:1]
                # Fund a modest actual cash deterioration, with exact cumulative debt/cash effect.
                total=0
                for i,row in enumerate(stress["scenarios"][0]["years"]):
                    extra=1 if kind=="persistent_weakness" or i<2 else 0
                    total+=extra;row["other_owner_costs"]+=extra;row["owner_cash"]-=extra;row["cash_close"]-=total
                review["downside_tests"].append({"run_id":model["run_id"],"kind":kind,"financial_model":stress,
                    "price_low":raw["scenarios"][0]["price_low"]-total/10,"price_high":raw["scenarios"][0]["price_high"]-total/10,
                    "interpretation":"Synthetic stress illustrates the full funding bridge; economic severity remains reviewer judgment."})
        self.assertEqual(len(self.validate(rebind(review))["downside_tests"]),10)
        review["downside_tests"][0]["financial_model"]["scenarios"][0]["years"][0]["cash_close"]+=1
        with self.assertRaisesRegex(EconomicReviewError,"cash_close"):self.validate(rebind(review))

    def test_missing_contract_blocks_preview_and_save_without_writes(self):
        del self.payload["economic_review"]
        for dry in (True,False):
            self.payload["dry_run"]=dry
            self.payload["economic_context_only"]=True  # A JSON flag cannot enable the private context-only path.
            with self.assertRaisesRegex(web_server.AnalysisValidationError,"economic_review"):
                web_server.submit_agent_scenarios(self.fixture.conn,"TEST",self.payload)
        self.assertEqual(self.fixture.conn.execute("SELECT count(*) FROM analysis_versions").fetchone()[0],1)

    def test_context_is_explicitly_noncommitting_even_with_save_intent(self):
        del self.payload["economic_review"]
        self.payload["dry_run"]=False
        result=web_server.submit_agent_scenarios(self.fixture.conn,"TEST",self.payload,economic_context_only=True)
        self.assertFalse(result["save_permitted"])
        self.assertEqual(result["status"],"economic_context_only")
        self.assertEqual(self.fixture.conn.execute("SELECT count(*) FROM analysis_versions").fetchone()[0],1)
        self.payload["economic_review"]=build_review(self.payload,result["economic_review_context"])
        self.assertIn("economic_review_receipt",web_server.submit_agent_scenarios(self.fixture.conn,"TEST",{**self.payload,"dry_run":True}))

    def test_version_readback_backup_and_exact_retry_preserve_original_contract(self):
        self.payload["dry_run"]=True
        preview=web_server.submit_agent_scenarios(self.fixture.conn,"TEST",self.payload)
        self.payload["dry_run"]=False
        saved=web_server.submit_agent_scenarios(self.fixture.conn,"TEST",self.payload)
        again=web_server.submit_agent_scenarios(self.fixture.conn,"TEST",self.payload)
        self.assertEqual(saved["version_id"],again["version_id"])
        self.assertTrue(again["already_saved"])
        version=saved["analysis"]["version"]
        self.assertEqual(version["economic_review"],self.payload["economic_review"])
        self.assertEqual(version["economic_review_receipt"],preview["economic_review_receipt"])
        self.assertEqual(self.fixture.conn.execute("SELECT count(*) FROM analysis_versions").fetchone()[0],2)
        backup=Path(self.fixture.temp.name)/"snapshot.db"
        web_server._create_db_backup_snapshot(web_server.DB_PATH,str(backup))
        web_server._validate_backup_db_file(str(backup))
        with mock.patch.object(web_server,"DB_PATH",str(backup)):
            conn=web_server.get_db_connection()
            try:restored=web_server.get_analysis_detail(conn,"TEST",version_id=saved["version_id"])["version"]
            finally:conn.close()
        self.assertEqual(restored["economic_review"],version["economic_review"])
        self.assertEqual(restored["economic_review_receipt"],version["economic_review_receipt"])
        changed=deepcopy(self.payload);changed["economic_review"]["challenge"]["coverage"][0]["resolution"]="A different reviewed resolution."
        with self.assertRaises(web_server.AnalysisConflictError):web_server.submit_agent_scenarios(self.fixture.conn,"TEST",changed)

    def test_preexisting_tracked_run_exception_is_explicit_and_server_verified(self):
        boundary=float(self.fixture.conn.execute("SELECT value FROM app_settings WHERE key='economic_review_rollout_at'").fetchone()[0])
        store=ReviewRunStore(web_server.operational_db_path(),clock=lambda:boundary-100)
        run=store.create("TEST",self.fixture.version_id,{"methodology":"a"*64},run_id="old-review")
        # Isolated fixture writes emulate an already-completed validation checkpoint.
        with store.connect() as conn:
            row=json.loads(conn.execute("SELECT data FROM work_review_runs WHERE id=?",(run["id"],)).fetchone()[0])
            row["stages"]["scenario_validation"]["status"]="completed"
            conn.execute("UPDATE work_review_runs SET data=? WHERE id=?",(json.dumps(row),run["id"]))
        del self.payload["economic_review"]
        self.payload.update(dry_run=True,economic_review_legacy_run_id="old-review",economic_review_legacy_reason="Continue original verified pinned review without retrospectively changing accepted inputs.")
        result=web_server.submit_agent_scenarios(self.fixture.conn,"TEST",self.payload)
        self.assertEqual(result["economic_review_receipt"]["status"],"grandfathered_original_pins")
        self.payload["economic_review_legacy_run_id"]="invented"
        with self.assertRaisesRegex(web_server.AnalysisValidationError,"verified"):web_server.submit_agent_scenarios(self.fixture.conn,"TEST",self.payload)
        # A newly registered run is not eligible regardless of its caller's reason.
        with store.connect() as conn:
            conn.execute("UPDATE work_review_runs SET terminal=1 WHERE id='old-review'")
        store_new=ReviewRunStore(web_server.operational_db_path(),clock=lambda:boundary+100)
        store_new.create("TEST",self.fixture.version_id,{"methodology":"a"*64},run_id="new-review")
        with store_new.connect() as conn:
            row=json.loads(conn.execute("SELECT data FROM work_review_runs WHERE id='new-review'").fetchone()[0])
            row["stages"]["scenario_validation"]["status"]="completed"
            conn.execute("UPDATE work_review_runs SET data=? WHERE id='new-review'",(json.dumps(row),))
        self.payload["economic_review_legacy_run_id"]="new-review"
        with self.assertRaisesRegex(web_server.AnalysisValidationError,"pre-existing"):web_server.submit_agent_scenarios(self.fixture.conn,"TEST",self.payload)

    def test_legacy_readback_is_not_relabelled_economically_validated(self):
        # Historical full v2 row lacking the new artifact remains readable as such.
        self.fixture.conn.execute("UPDATE analysis_versions SET score_methodology=? WHERE id=?",(web_server.FIVE_YEAR_OUTCOME_V2,self.fixture.version_id))
        version=web_server.get_analysis_detail(self.fixture.conn,"TEST")["version"]
        self.assertEqual(version["economic_review_status"],"not_reviewed_under_contract")

    def test_mcp_context_route_is_discoverable_and_not_aliased_to_submission(self):
        self.assertTrue(any(pattern.fullmatch('/api/analysis/TEST/economic-review/context') for pattern in bakingmoney_mcp_server.ROUTES['POST']))
        with mock.patch.object(bakingmoney_mcp_server,"call_api",return_value={"status_code":200}) as call:
            bakingmoney_mcp_server.call_endpoint("get_economic_review_context",{"symbol":"TEST","json_body":{"dry_run":False}})
        self.assertEqual(call.call_args[0][0]["path"],"/api/analysis/TEST/economic-review/context")


if __name__=="__main__":unittest.main()

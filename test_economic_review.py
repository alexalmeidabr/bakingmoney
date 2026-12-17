from copy import deepcopy
import json
import base64
import gzip
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
import unittest
from economic_review import EconomicReviewError, validate_economic_review
from economic_review_test_support import build_review, rebind
from agentic_review_provenance import blind_reviewer_input, canonical_hash
import test_agent_scenario_submission as submission_tests
import web_server
import bakingmoney_mcp_server
from review_runs import ReviewRunStore, STAGES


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

    def legacy_checkpoint(self, compressed=False, receipt_status=200):
        """Original server-validated payload and immutable predeployment journal/archive."""
        boundary=float(self.fixture.conn.execute("SELECT value FROM app_settings WHERE key='economic_review_rollout_at'").fetchone()[0])
        original=deepcopy(self.payload);original.pop("economic_review");original["dry_run"]=True
        # Simulate the original server before the new economic gate existed.
        with mock.patch.object(web_server,"validate_economic_review",return_value=None):
            receipt=web_server.submit_agent_scenarios(self.fixture.conn,"TEST",original)
        store=ReviewRunStore(web_server.operational_db_path(),clock=lambda:boundary-100)
        pins={"methodology":"a"*64}
        run=store.create("TEST",self.fixture.version_id,pins,run_id="old-review")
        archive=web_server.evaluation_archive()
        moment=datetime.fromtimestamp(boundary-100,timezone.utc).isoformat()
        with mock.patch("evaluation_archive.now",return_value=moment):
            archive.create("TEST",run["id"],self.fixture.version_id,"2026-11-30T00:00:00Z",pins)
            raw=json.dumps(original,ensure_ascii=False).encode()
            path="submission_validated.json.gz" if compressed else "submission_validated.json"
            if compressed:raw=gzip.compress(raw)
            artifacts=[]
            for name,data in ((path,raw),("dry_run_response.json",json.dumps({"status_code":receipt_status,"data":receipt}).encode())):
                result=archive.upload("TEST",run["id"],name,hashlib.sha256(data).hexdigest(),len(data),0,base64.b64encode(data).decode(),role="audit")
                artifacts.append({k:result[k] for k in ("path","sha256","bytes")})
        self.finish_validation(store,run,artifacts)
        request={**original,"economic_review_legacy_run_id":run["id"],
                 "economic_review_legacy_reason":"Continue exact original accepted payload with immutable original research pins."}
        return request,store,archive,artifacts,boundary

    def finish_validation(self,store,run,artifacts,suffix=""):
        for stage in STAGES:
            if stage=="save":break
            run=store.update(run["id"],{"expected_revision":run["revision"],"event_id":stage+"-start"+suffix,"stage":stage,"action":"start","agent_id":"fixture-"+stage,"input_hash":"e"*64})
            run=store.update(run["id"],{"expected_revision":run["revision"],"event_id":stage+"-complete"+suffix,"stage":stage,"action":"complete","lease_id":run["stages"][stage]["lease_id"],"artifacts":artifacts})
        return run

    def test_legacy_rejects_changed_scenarios_despite_valid_structural_provenance(self):
        payload,_,_,_,_=self.legacy_checkpoint()
        for raw,agent in zip(payload["scenario_runs"],payload["review_provenance"]["scenario_agents"]):
            for s in raw["scenarios"]:
                s["price_low"]*=100;s["price_high"]*=100
            agent["raw_response"]=json.dumps(raw,ensure_ascii=False)
        for dry in (True,False):
            with self.assertRaisesRegex(web_server.AnalysisValidationError,"original.*(payload|submission|checkpoint)"):
                web_server.submit_agent_scenarios(self.fixture.conn,"TEST",{**payload,"dry_run":dry})
        self.assertEqual(self.fixture.conn.execute("SELECT count(*) FROM analysis_versions").fetchone()[0],1)

    def test_operating_profit_cannot_be_capitalized_as_equity_to_omit_debt(self):
        review=deepcopy(self.payload["economic_review"])
        model=review["scenario_models"][1];model["opening"]["debt"]+=1000
        for s,raw in zip(model["scenarios"],self.payload["scenario_runs"][1]["scenarios"]):
            for year in s["years"]:year["debt_close"]+=1000
            s["valuation"].update(level="equity",basis="profit",
                multiple_low=raw["price_low"]*10/100,multiple_high=raw["price_high"]*10/100)
        self.payload["economic_review"]=rebind(review)
        for dry in (True,False):
            with self.assertRaisesRegex(web_server.AnalysisValidationError,"operating.*profit.*enterprise"):
                web_server.submit_agent_scenarios(self.fixture.conn,"TEST",{**self.payload,"dry_run":dry})
        self.assertEqual(self.fixture.conn.execute("SELECT count(*) FROM analysis_versions").fetchone()[0],1)

    def test_operating_owner_cash_equity_valuation_remains_supported(self):
        review=deepcopy(self.payload["economic_review"])
        model=review["scenario_models"][1]
        for s,raw in zip(model["scenarios"],self.payload["scenario_runs"][1]["scenarios"]):
            s["valuation"].update(level="equity",basis="owner_cash",
                multiple_low=raw["price_low"]*10/30,multiple_high=raw["price_high"]*10/30)
        self.assertEqual(self.validate(rebind(review))["status"],"identities_validated_review_recorded")

    def test_legacy_rejects_changed_evidence_with_fresh_structural_hashes(self):
        payload,_,_,_,_=self.legacy_checkpoint()
        pack=payload["core_evidence_pack"]
        pack["reporting_context"]["material_facts"][0]="Different newly researched facts."
        payload["evidence_provenance"]=submission_tests.evidence_proof(pack)
        rows=self.fixture.conn.execute("SELECT id,variable_text,variable_type,driver_category FROM analysis_version_key_variables WHERE analysis_version_id=? ORDER BY id",(self.fixture.version_id,)).fetchall()
        proof=payload["review_provenance"]
        proof["input_hash"]=canonical_hash(blind_reviewer_input("TEST",self.fixture.version_id,pack,payload["key_variable_review_packet"]["base_case"],rows))
        proof["pack_hash"]=canonical_hash(pack)
        for reviewer in proof["reviewers"]:reviewer["input_hash"]=proof["input_hash"]
        for agent in proof["scenario_agents"]:agent["pack_hash"]=proof["pack_hash"]
        for dry in (True,False):
            with self.assertRaisesRegex(web_server.AnalysisValidationError,"original.*submission"):
                web_server.submit_agent_scenarios(self.fixture.conn,"TEST",{**payload,"dry_run":dry})

    def test_legacy_rejects_changed_pins_and_revalidation_after_deployment(self):
        payload,store,_,artifacts,boundary=self.legacy_checkpoint()
        store.clock=lambda:boundary+100
        run=store.get("old-review")
        run=store.update(run["id"],{"expected_revision":run["revision"],"event_id":"new-inputs","action":"invalidate","stage":"all","reason":"Different methodology pins after deployment.","input_hashes":{"methodology":"b"*64}})
        self.finish_validation(store,run,artifacts,"-again")
        for dry in (True,False):
            with self.assertRaisesRegex(web_server.AnalysisValidationError,"checkpoint"):
                web_server.submit_agent_scenarios(self.fixture.conn,"TEST",{**payload,"dry_run":dry})

    def test_legacy_checks_original_pins_and_archive_integrity(self):
        payload,store,archive,_,_=self.legacy_checkpoint()
        with store.connect() as conn:
            saved=json.loads(conn.execute("SELECT data FROM work_review_runs WHERE id='old-review'").fetchone()[0])
            changed=deepcopy(saved);changed["input_hashes"]={"methodology":"b"*64}
            conn.execute("UPDATE work_review_runs SET data=? WHERE id='old-review'",(json.dumps(changed),))
        with self.assertRaisesRegex(web_server.AnalysisValidationError,"pins"):
            web_server.submit_agent_scenarios(self.fixture.conn,"TEST",payload)
        with store.connect() as conn:conn.execute("UPDATE work_review_runs SET data=? WHERE id='old-review'",(json.dumps(saved),))
        archive.path("TEST","old-review","submission_validated.json").write_bytes(b'{"tampered":true}')
        with self.assertRaisesRegex(web_server.AnalysisValidationError,"integrity"):
            web_server.submit_agent_scenarios(self.fixture.conn,"TEST",payload)

    def test_legacy_requires_successful_receipt_from_accepted_event(self):
        payload,store,_,_,_=self.legacy_checkpoint()
        with store.connect() as conn:
            saved=json.loads(conn.execute("SELECT data FROM work_review_runs WHERE id='old-review'").fetchone()[0])
            saved["stages"]["scenario_validation"]["artifacts"]=saved["stages"]["scenario_validation"]["artifacts"][:1]
            conn.execute("UPDATE work_review_runs SET data=? WHERE id='old-review'",(json.dumps(saved),))
        with self.assertRaisesRegex(web_server.AnalysisValidationError,"accepted event"):
            web_server.submit_agent_scenarios(self.fixture.conn,"TEST",payload)

    def test_legacy_rejects_unsuccessful_original_dry_run_response(self):
        payload,_,_,_,_=self.legacy_checkpoint(receipt_status=400)
        with self.assertRaisesRegex(web_server.AnalysisValidationError,"successful dry-run"):
            web_server.submit_agent_scenarios(self.fixture.conn,"TEST",payload)

    def test_legacy_uses_full_history_when_invalidation_is_beyond_snapshot_tail(self):
        payload,store,_,_,boundary=self.legacy_checkpoint()
        original=store.get("old-review");store.clock=lambda:boundary+100
        run=store.update(original["id"],{"expected_revision":original["revision"],"event_id":"invalidate-new-pins","action":"invalidate","stage":"all","reason":"Inputs changed after deployment.","input_hashes":{"methodology":"b"*64}})
        # Emulate an inconsistent restored snapshot: old accepted pins/stages,
        # but the persisted journal still records the intervening invalidation.
        with store.connect() as conn:
            row=json.loads(conn.execute("SELECT data FROM work_review_runs WHERE id='old-review'").fetchone()[0])
            row["input_hashes"]=original["input_hashes"];row["stages"]=original["stages"]
            conn.execute("UPDATE work_review_runs SET data=? WHERE id='old-review'",(json.dumps(row),))
        run=store.update(run["id"],{"expected_revision":run["revision"],"event_id":"save-start","action":"start","stage":"save","agent_id":"fixture-save","input_hash":"f"*64})
        for i in range(110):
            run=store.update(run["id"],{"expected_revision":run["revision"],"event_id":"beat-"+str(i),"action":"heartbeat","stage":"save","lease_id":run["stages"]["save"]["lease_id"]})
        self.assertFalse(any(e.get("action")=="invalidate" for e in run["events"]))
        with self.assertRaisesRegex(web_server.AnalysisValidationError,"invalidated"):
            web_server.submit_agent_scenarios(self.fixture.conn,"TEST",payload)

    def test_financial_earnings_owner_cash_and_book_equity_bases_remain_supported(self):
        self.payload["key_variable_review_packet"]["base_case"]["metrics"]["common_equity"]={"value":1500,"unit":"USD million"}
        for basis,driver in (("profit",100),("owner_cash",30),("book_value",1500)):
            review=build_review(self.payload,kind="financial")
            for model,raw in zip(review["scenario_models"],self.payload["scenario_runs"]):
                for s,prices in zip(model["scenarios"],raw["scenarios"]):
                    s["valuation"].update(basis=basis,level="equity",multiple_low=prices["price_low"]*10/driver,multiple_high=prices["price_high"]*10/driver)
            with self.subTest(basis=basis):self.assertEqual(self.validate(rebind(review))["status"],"identities_validated_review_recorded")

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
        payload,store,_,artifacts,boundary=self.legacy_checkpoint(compressed=True)
        result=web_server.submit_agent_scenarios(self.fixture.conn,"TEST",payload)
        self.assertEqual(result["economic_review_receipt"]["status"],"grandfathered_original_pins")
        receipt=result["economic_review_receipt"]
        self.assertEqual(receipt["original_submission_artifact"]["path"],"submission_validated.json.gz")
        self.assertEqual(receipt["original_dry_run_artifact"]["path"],"dry_run_response.json")
        saved=web_server.submit_agent_scenarios(self.fixture.conn,"TEST",{**payload,"dry_run":False})
        self.assertEqual(saved["analysis"]["version"]["economic_review_receipt"],receipt)
        self.assertEqual(web_server.submit_agent_scenarios(self.fixture.conn,"TEST",{**payload,"dry_run":False})["version_id"],saved["version_id"])
        payload["economic_review_legacy_run_id"]="invented"
        with self.assertRaisesRegex(web_server.AnalysisValidationError,"verified"):web_server.submit_agent_scenarios(self.fixture.conn,"TEST",payload)
        # A newly registered run is not eligible regardless of its caller's reason.
        run=store.get("old-review")
        store.update(run["id"],{"expected_revision":run["revision"],"event_id":"close-old","action":"cancel","reason":"Fixture complete."})
        store_new=ReviewRunStore(web_server.operational_db_path(),clock=lambda:boundary+100)
        new_run=store_new.create("TEST",self.fixture.version_id,{"methodology":"a"*64},run_id="new-review")
        self.finish_validation(store_new,new_run,artifacts)
        payload["economic_review_legacy_run_id"]="new-review"
        with self.assertRaisesRegex(web_server.AnalysisValidationError,"pre-existing"):web_server.submit_agent_scenarios(self.fixture.conn,"TEST",payload)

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

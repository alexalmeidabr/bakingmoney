"""Synthetic, funded fixtures for isolated tests; never company research."""
from agentic_review_provenance import canonical_hash
from economic_review import VERSION, POLICY, METHOD_FILES, SCOPES, LEDGER, review_context, challenge_input_hash


def build_review(payload, context=None, kind="operating"):
    if context is None:
        import web_server as w
        runs = []
        for i, raw in enumerate(payload["scenario_runs"], 1):
            parsed = w.validate_scenario_output(raw, raw["symbol"])["parsed"]
            runs.append({"pass_index": i, "parsed": parsed, "midpoints": w.compute_scenario_midpoints(parsed["scenarios"]),
                         "validation_status": "valid", "is_outlier": False})
        retained = w.filter_outlier_runs(runs, enabled=True)
        aggregate = w.aggregate_scenario_runs(retained, payload["core_evidence_pack"]["symbol"])["scenarios"]
        context = review_context(payload, aggregate, [r["pass_index"] for r in retained])
    source = payload["evidence_provenance"]["source_manifest"][0]["source_id"]
    review = {"version": VERSION, "policy_version": POLICY, "units": "millions", "currency": "USD", "price_currency": "USD",
              "context": context, "methodology_hashes": {name: canonical_hash(name) for name in METHOD_FILES},
              "growth_trajectory": {"periods": [{"period_end": "2026-09-30", "kind": "reported", "frequency": "quarterly", "source_ids": [source],
                  "metrics": {name: {"value": val, "units": "USD million"} for name, val in
                              (("activity", 100), ("net_revenue", 1000), ("operating_profit", 100), ("owner_cash", 30))}}],
                  "limitations": "Synthetic single-period test fixture; no real source research.",
                  "comparability_notes": "No acquisitions or currency changes in synthetic fixture.",
                  "trajectory_assessment": "Constant synthetic operations, no recovery assumed."},
              "cash_reconciliation": {"model_type": kind, "period": "2026 synthetic fixture", "source_ids": [source],
                  "normalized_annual_owner_cash": 30, "normalization_notes": "Synthetic annual base equals the known annual owner cash; no seasonal annualization.",
                  "sbc_treatment": "Five of cash offsets, no incremental net future dilution."},
              "scenario_models": [], "forecast_rationales": []}
    review["base_anchor_run_id"] = context["runs"][0]["run_id"]
    review["base_reconciliation_notes"] = "Synthetic coherent anchor; peer Base models share these known financial identities."
    review["growth_trajectory"]["classifications"] = {m: "stable" for m in ("activity", "net_revenue", "operating_profit", "owner_cash")}
    review["downside_tests"] = []
    if kind == "operating":
        review["cash_reconciliation"].update(operating_cash_flow=50, required_capex=20, unadjusted_fcf=30,
              adjusted_fcf=30, owner_cash=30, adjustments=[], owner_adjustments=[])
    else:
        review["cash_reconciliation"].update(net_income=100, noncash_sbc=5, capital_retained=60,
              sbc_offset_cash=5, other_owner_costs=10, owner_cash=30, capital_basis="Synthetic required common capital.")
    for binding, raw in zip(context["runs"], payload["scenario_runs"]):
        model = {"run_id": binding["run_id"], "run_hash": binding["run_hash"], "model_type": kind,
                 "opening": {"year": 2026, "cash": 20, "debt": 100, "preferred": 0, "shares": 10,
                             "profit": 100, "revenue": 1000, "owner_cash": 30},
                 "funding_notes": "Synthetic unchanged debt and funded SBC offsets; no acquisitions or buybacks.", "scenarios": []}
        if kind == "financial":
            model["opening"]["common_equity"] = 1000
        for s in raw["scenarios"]:
            path = {"name": s["name"], "years": []}
            for i in range(1, 6):
                row = dict.fromkeys(LEDGER, 0)
                row.update(year=2026+i, revenue=1000, profit=100, owner_cash=30,
                           new_awards_shares=.1, sbc_offset_shares=.1, sbc_offset_price=50, sbc_offset_cash=5,
                           cash_close=20+30*i, debt_close=100, shares_close=10, minimum_cash=10)
                if kind == "operating":
                    row.update(cash_interest=10, cash_taxes=10, capex=20, recurring_cash_costs=10, working_capital=10, other_owner_costs=5)
                else:
                    row.update(noncash_sbc=5, capital_retained=60, required_capital=900+60*i,
                               other_equity_uses=0, common_equity_close=1000+100*i, other_owner_costs=10)
                path["years"].append(row)
            last=path["years"][-1]
            # Solve only the synthetic valuation fixture; this is not forecast construction.
            denominator = last["profit"]
            net_cash = last["cash_close"]-last["debt_close"] if kind == "operating" else 0
            path["valuation"] = {"level": "enterprise" if kind == "operating" else "equity", "basis": "profit",
                "multiple_low": (s["price_low"]*10-net_cash)/denominator,
                "multiple_high": (s["price_high"]*10-net_cash)/denominator,
                "other_claims": 0, "fx_rate": 1, "shares_per_traded_unit": 1,
                "justification": "Synthetic test multiples with exact known terminal outputs.",
                "cash_cross_check": "Synthetic common value divided by known owner cash."}
            model["scenarios"].append(path)
        review["scenario_models"].append(model)
        for metric in ("revenue", "profit", "owner_cash"):
            review["forecast_rationales"].append({"run_id": binding["run_id"], "metric": metric, "source_ids": [source],
                "mechanism": "Constant synthetic unit economics.", "timing": "Years one through five.",
                "funding": "Explicit synthetic cash and financing schedule.", "contrary_evidence": "Synthetic uncertainty reviewed.",
                "falsifier": "A change in synthetic operations would invalidate this fixture."})
    ids = [r["run_id"] for r in context["runs"]]+["aggregate"]
    review["challenge"] = {"reviewer_id": "independent-final-challenger", "lead_id": "lead",
        "independent_of_model_authors": True, "input_hash": challenge_input_hash(review), "unresolved_material_count": 0,
        "coverage": [{"scope": scope, "run_ids": ids, "source_ids": [source],
                      "assessment": "All synthetic original paths and aggregate inspected.",
                      "sensitivity": "A one/two-year delay and persistent weakness were checked in this synthetic fixture.",
                      "resolution": "No unsupported recovery; synthetic math funded and reconciled."} for scope in sorted(SCOPES)],
        "findings": [], "outlier_dispositions": [{**{k:r[k] for k in ("run_id","retained")},
                      "resolution": "Actual algorithm result preserves the modeled economic coverage."} for r in context["runs"]]}
    return review


def rebind(review):
    review["challenge"]["input_hash"] = challenge_input_hash(review)
    return review

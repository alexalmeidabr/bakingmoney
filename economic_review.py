"""Versioned financial identities and recorded economic challenge for Work reviews.

This verifies supplied numbers and provenance, not source truth, independence,
forecast plausibility, or the calibration of scenario probabilities.
All monetary amounts and share counts use millions; prices are per traded unit.
"""
import math
import re
from datetime import date

from agentic_review_provenance import canonical_hash

VERSION = "economic_review_v1"
ASSET_VERSION = "economic_review_v2"
SUPPORTED_VERSIONS = (VERSION, ASSET_VERSION)
POLICY = "economic_safeguards_2026_12_17"
SCENARIOS = {"Bear", "Base", "Bull"}
SCOPES = {"trajectory_recovery", "owner_cash", "funding_dilution",
          "persistent_weakness", "terminal_value", "concentration", "aggregate_outliers"}
METHOD_FILES = {
    "BakingMoney_Stock_Analysis_Methodology.md", "BakingMoney_Core_Evidence_Pack_Methodology.md",
    "BakingMoney_Key_Variables_Methodology.md", "BakingMoney_Five_Year_Scenarios_Methodology.md",
    "BakingMoney_Analysis_Common_Methodology.md", "BakingMoney_Work_Review_Operations.md",
    "BakingMoney_Agentic_Methodology_Reinforcement_2026-12-07.md", "agent-scenario-api.md",
    "BakingMoney_MCP_Documentation.md", "BakingMoney_Technical_Architecture_and_Calculations.md",
}
LEDGER = ("revenue", "profit", "owner_cash", "debt_issued", "debt_repaid", "debt_converted",
          "preferred_issued", "preferred_redeemed", "preferred_converted", "preferred_close",
          "conversion_shares", "conversion_price", "equity_issued_shares", "equity_issue_price",
          "new_awards_shares", "sbc_offset_shares", "sbc_offset_price", "sbc_offset_cash",
          "buyback_shares", "buyback_price", "common_distributions", "preferred_dividends",
          "acquisitions", "tra_payments", "other_cash_uses", "cash_close", "debt_close",
          "shares_close", "minimum_cash", "other_owner_costs")
OPERATING_COSTS = ("cash_interest", "cash_taxes", "capex", "recurring_cash_costs", "working_capital")


class EconomicReviewError(ValueError):
    pass


def require(ok, path, detail):
    if not ok:
        raise EconomicReviewError(f"economic_review.{path}: {detail}")


def obj(value, path):
    require(isinstance(value, dict), path, "object required")
    return value


def text(value, path):
    require(isinstance(value, str) and bool(value.strip()), path, "nonempty text required")
    return value


def number(value, path, nonnegative=False):
    require(type(value) in (int, float) and math.isfinite(value), path, "finite number required")
    require(not nonnegative or value >= 0, path, "must be nonnegative")
    return value


def same(actual, expected, path, tolerance=.01):
    number(actual, path)
    require(math.isclose(actual, expected, rel_tol=1e-8, abs_tol=tolerance),
            path, f"identity differs: supplied {actual}, calculated {expected}")


def finite_tree(value, path=""):
    if isinstance(value, float):
        number(value, path)
    elif isinstance(value, dict):
        for key, item in value.items():
            finite_tree(item, path + "." + str(key))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            finite_tree(item, path + f"[{i}]")


def digest(value, path):
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None,
            path, "SHA256 digest required")


def sources(value, allowed, path):
    require(isinstance(value, list) and bool(value) and all(isinstance(s, str) for s in value),
            path, "source IDs required")
    require(set(value) <= allowed, path, "source not in accessible evidence manifest")


def scenario_vector(scenarios):
    return [{"name": s.get("scenario_name", s.get("name")), "price_low": s["price_low"],
             "price_high": s["price_high"], "probability": s["probability"]}
            for s in sorted(scenarios, key=lambda s: s.get("scenario_name", s.get("name")))]


def review_context(payload, aggregate, retained_indices):
    """Public read-only binding helper; also used by the context-preflight route."""
    proof = payload["review_provenance"]
    agents = proof["scenario_agents"]
    retained = set(retained_indices)
    result = {
        "symbol": payload["core_evidence_pack"]["symbol"],
        "base_version_id": payload["base_version_id"],
        "pack_hash": proof["pack_hash"], "final_set_hash": proof["final_set_hash"],
        "base_case_hash": canonical_hash(payload["key_variable_review_packet"]["base_case"]),
        "runs": [{"run_id": a["run_id"], "run_hash": canonical_hash(r),
                  "retained": i in retained}
                 for i, (a, r) in enumerate(zip(agents, payload["scenario_runs"]), 1)],
        "aggregate": scenario_vector(aggregate),
    }
    if 'fresh_review' in payload:
        result['fresh_review'] = payload['fresh_review']
    if isinstance(payload.get('economic_review'), dict) and payload['economic_review'].get('version') == ASSET_VERSION:
        result['economic_review_version'] = ASSET_VERSION
        result['economic_contract_adoption'] = payload.get('economic_contract_adoption')
    return result


def challenge_input_hash(review):
    return canonical_hash({k: v for k, v in review.items() if k != "challenge"})


def _cash_reconciliation(cash, allowed):
    path = "cash_reconciliation"
    obj(cash, path)
    text(cash.get("period"), path + ".period")
    sources(cash.get("source_ids"), allowed, path + ".source_ids")
    text(cash.get("sbc_treatment"), path + ".sbc_treatment")
    number(cash.get("normalized_annual_owner_cash"), path + ".normalized_annual_owner_cash")
    text(cash.get("normalization_notes"), path + ".normalization_notes")
    if cash.get("model_type") == "financial":
        for key in ("net_income", "noncash_sbc", "capital_retained", "sbc_offset_cash", "other_owner_costs", "owner_cash"):
            number(cash.get(key), path + "." + key, key not in ("net_income", "owner_cash"))
        same(cash["owner_cash"], cash["net_income"] + cash["noncash_sbc"] - cash["capital_retained"]
             - cash["sbc_offset_cash"] - cash["other_owner_costs"], path + ".owner_cash")
        text(cash.get("capital_basis"), path + ".capital_basis")
        return
    require(cash.get("model_type") == "operating", path, "operating or financial model_type required")
    for key in ("operating_cash_flow", "required_capex", "unadjusted_fcf", "adjusted_fcf", "owner_cash"):
        number(cash.get(key), path + "." + key, key == "required_capex")
    same(cash["unadjusted_fcf"], cash["operating_cash_flow"] - cash["required_capex"], path + ".unadjusted_fcf")
    for field, result in (("adjustments", "adjusted_fcf"), ("owner_adjustments", "owner_cash")):
        rows = cash.get(field)
        require(isinstance(rows, list), path + "." + field, "adjustment list required (may be empty)")
        seen = set()
        for row in rows:
            obj(row, path + "." + field)
            key = text(row.get("id"), path + "." + field + ".id")
            require(key not in seen, path + "." + field, "duplicate adjustment ID")
            seen.add(key)
            number(row.get("amount"), path + "." + field + ".amount")
            require(row.get("recurrence") in ("recurring", "nonrecurring", "uncertain"), path, "recurrence required")
            text(row.get("explanation"), path + "." + field + ".explanation")
            sources(row.get("source_ids"), allowed, path + "." + field + ".source_ids")
        same(cash[result], cash["unadjusted_fcf"] + sum(r["amount"] for r in rows), path + "." + result)


def _model(model, raw_run, path, diagnostic=False, assets=None):
    kind = model.get("model_type")
    require(kind in ("operating", "financial"), path, "operating or financial model_type required")
    opening = obj(model.get("opening"), path + ".opening")
    for key in ("cash", "debt", "preferred", "shares", "profit", "revenue", "owner_cash"):
        number(opening.get(key), path + ".opening." + key, key in ("cash", "debt", "preferred", "shares", "revenue"))
    require(opening["shares"] > 0 and type(opening.get("year")) is int, path, "positive starting shares and integer year required")
    text(model.get("funding_notes"), path + ".funding_notes")
    if assets is None:
        require('asset_units' not in opening and 'asset_funding_notes' not in model, path,
                'v2 asset fields require economic_review_v2; they cannot be silently ignored')
    else:
        from economic_assets import opening as asset_opening
        opening_units = asset_opening(model, assets, path)
    scenarios = model.get("scenarios")
    expected_names = {"Bear"} if diagnostic else SCENARIOS
    require(isinstance(scenarios, list) and len(scenarios) == len(expected_names) and all(isinstance(s, dict) for s in scenarios), path, "modeled scenarios required")
    require({s.get("name") for s in scenarios if isinstance(s.get("name"), str)} == expected_names, path, "scenario names required once")
    terminals = {}
    prices = {s.get("name", s.get("scenario_name")): s for s in raw_run["scenarios"]}
    for s in scenarios:
        sp = path + "." + s["name"]
        years = s.get("years")
        require(isinstance(years, list) and len(years) == 5, sp, "five annual periods required")
        cash, debt, pref, shares = (opening[k] for k in ("cash", "debt", "preferred", "shares"))
        asset_units = dict(opening_units) if assets is not None else None
        equity = number(opening.get("common_equity"), path + ".opening.common_equity", True) if kind == "financial" else None
        for i, row in enumerate(years, 1):
            rp = sp + f".years[{i}]"
            obj(row, rp)
            if assets is None:
                require(not {'asset_flows', 'asset_transfers', 'asset_units_close', 'asset_cash_net'} & set(row),
                        rp, 'v2 asset flows require economic_review_v2')
            require(type(row.get("year")) is int and row["year"] == opening["year"] + i, rp, "consecutive annual periods required")
            for key in LEDGER:
                number(row.get(key), rp + "." + key, key not in ("profit", "owner_cash"))
            same(row["sbc_offset_cash"], row["sbc_offset_shares"] * row["sbc_offset_price"], rp + ".sbc_offset_cash")
            require(row["sbc_offset_shares"] <= row["new_awards_shares"], rp, "SBC offsets exceed modeled new awards")
            converted = row["debt_converted"] + row["preferred_converted"]
            if converted:
                require(row["conversion_price"] > 0, rp, "conversion price required")
                same(row["conversion_shares"], converted / row["conversion_price"], rp + ".conversion_shares", 1e-6)
            else:
                same(row["conversion_shares"], 0, rp + ".conversion_shares", 1e-6)
            for amount, price_key in (("equity_issued_shares", "equity_issue_price"), ("buyback_shares", "buyback_price"), ("sbc_offset_shares", "sbc_offset_price")):
                require(not row[amount] or row[price_key] > 0, rp, "positive execution price required for issued/repurchased shares")
            issue = row["equity_issued_shares"] * row["equity_issue_price"]
            buybacks = row["buyback_shares"] * row["buyback_price"]
            if kind == "operating":
                for key in OPERATING_COSTS:
                    number(row.get(key), rp + "." + key, key != "working_capital")
                owner = row["profit"] - sum(row[k] for k in OPERATING_COSTS) - row["other_owner_costs"] - row["sbc_offset_cash"]
            else:
                for key in ("noncash_sbc", "capital_retained", "required_capital", "other_equity_uses", "common_equity_close"):
                    number(row.get(key), rp + "." + key, True)
                owner = row["profit"] + row["noncash_sbc"] - row["capital_retained"] - row["other_owner_costs"] - row["sbc_offset_cash"]
                equity += row["profit"] + row["noncash_sbc"] + issue + converted - buybacks - row["common_distributions"] - row["preferred_dividends"] - row["sbc_offset_cash"] - row["other_equity_uses"]
                same(row["common_equity_close"], equity, rp + ".common_equity_close")
                require(equity + .01 >= row["required_capital"], rp, "required common capital is unfunded")
            same(row["owner_cash"], owner, rp + ".owner_cash")
            if assets is not None:
                from economic_assets import annual as asset_annual
                asset_units, asset_cash = asset_annual(row, asset_units, assets, rp)
                cash += asset_cash
            cash += owner + row["debt_issued"] - row["debt_repaid"] + issue + row["preferred_issued"] - row["preferred_redeemed"] - buybacks - sum(row[k] for k in ("common_distributions", "preferred_dividends", "acquisitions", "tra_payments", "other_cash_uses"))
            debt += row["debt_issued"] - row["debt_repaid"] - row["debt_converted"]
            pref += row["preferred_issued"] - row["preferred_redeemed"] - row["preferred_converted"]
            shares += row["equity_issued_shares"] + row["conversion_shares"] + row["new_awards_shares"] - row["sbc_offset_shares"] - row["buyback_shares"]
            for key, value in (("cash_close", cash), ("debt_close", debt), ("preferred_close", pref)):
                same(row[key], value, rp + "." + key)
            same(row["shares_close"], shares, rp + ".shares_close", 1e-6)
            require(cash + .01 >= row["minimum_cash"] and debt >= -.01 and pref >= -.01 and shares > 0,
                    rp, "unfunded interim liquidity, debt, preferred or shares")
        last = years[-1]
        valuation = obj(s.get("valuation"), sp + ".valuation")
        basis, level = valuation.get("basis"), valuation.get("level")
        require(basis in ("profit", "owner_cash", "book_value"), sp, "unsupported valuation basis")
        require(level in ("enterprise", "equity"), sp, "enterprise or equity level required")
        allowed = {"operating": {("profit", "enterprise"), ("owner_cash", "equity")},
                   "financial": {("profit", "equity"), ("owner_cash", "equity"), ("book_value", "equity")}}
        require((basis, level) in allowed[kind], sp,
                "incompatible valuation: operating profit requires enterprise; operating owner_cash and financial profit/owner_cash/book_value require equity")
        for key in ("multiple_low", "multiple_high", "other_claims", "fx_rate", "shares_per_traded_unit"):
            number(valuation.get(key), sp + ".valuation." + key, True)
        require(0 < valuation["multiple_low"] <= valuation["multiple_high"] and valuation["fx_rate"] > 0 and valuation["shares_per_traded_unit"] > 0, sp, "positive ordered multiples, FX and traded-unit ratio required")
        text(valuation.get("justification"), sp + ".valuation.justification")
        text(valuation.get("cash_cross_check"), sp + ".valuation.cash_cross_check")
        asset_values = None
        if assets is None:
            require(not {'nonoperating_assets', 'cash_value', 'cash_value_notes', 'other_claim_ids'} & set(valuation), sp,
                    'v2 terminal asset fields require economic_review_v2')
        else:
            from economic_assets import terminal as asset_terminal
            asset_values = asset_terminal(valuation, asset_units, cash, assets, sp + '.valuation')
        driver = {"profit": last["profit"], "owner_cash": last["owner_cash"], "book_value": equity}.get(basis)
        if kind == "financial" and basis in ("profit", "owner_cash"):
            driver -= last["preferred_dividends"]
        cross = []
        for endpoint in ("low", "high"):
            value = driver * valuation["multiple_" + endpoint] - valuation["other_claims"]
            if level == "enterprise":
                value -= debt - (cash if asset_values is None else valuation['cash_value']) + pref
            elif kind == "operating":
                value -= pref
                if asset_values is not None:
                    value += valuation['cash_value']
            if asset_values is not None:
                value += asset_values[endpoint]
            require(diagnostic or value > 0, sp, "nonpositive common value requires an explicit supported restructuring/zero-value representation; do not clamp prices")
            price = max(0, value) / shares * valuation["fx_rate"] * valuation["shares_per_traded_unit"]
            same(prices[s["name"]]["price_" + endpoint], price, sp + ".price_" + endpoint)
            cross.append(value / last["owner_cash"] if last["owner_cash"] > 0 else None)
        terminals[s["name"]] = {"revenue": last["revenue"], "profit": last["profit"], "owner_cash": last["owner_cash"],
            "net_debt": debt - cash, "shares": shares, "owner_cash_multiples": cross}
        if kind == "financial":
            terminals[s["name"]]["common_equity"] = equity
        if asset_values is not None:
            terminals[s['name']].update(nonoperating_asset_value_low=asset_values['low'],
                nonoperating_asset_value_high=asset_values['high'], cash_value=valuation['cash_value'],
                asset_units=dict(asset_units))
    return terminals


def validate_economic_history(review, allowed, as_of):
    """Apply the submission history and cash identities before freezing fresh inputs."""
    history = obj(review.get("growth_trajectory"), "growth_trajectory")
    rows = history.get("periods")
    require(isinstance(rows, list) and bool(rows), "growth_trajectory", "comparable history required")
    seen = set()
    for row in rows:
        obj(row, "growth_trajectory.periods")
        try:
            period_end = date.fromisoformat(row.get("period_end", ""))
        except (ValueError, TypeError):
            raise EconomicReviewError("economic_review.growth_trajectory: ISO period_end required")
        require(row.get("kind") in ("reported", "guidance"), "growth_trajectory", "reported/guidance kind required")
        require(row["kind"] != "reported" or period_end <= date.fromisoformat(as_of),
                "growth_trajectory", "a future period cannot be a reported result")
        require(row.get("frequency") in ("quarterly", "annual", "ytd"), "growth_trajectory", "explicit period frequency required")
        key = (row["period_end"], row["kind"], row["frequency"])
        require(key not in seen, "growth_trajectory", "duplicate period")
        seen.add(key)
        metrics = obj(row.get("metrics"), "growth_trajectory.metrics")
        for metric in ("activity", "net_revenue", "operating_profit", "owner_cash"):
            item = obj(metrics.get(metric), "growth_trajectory." + metric)
            if item.get("value") is None:
                text(item.get("limitation"), "growth_trajectory." + metric + ".limitation")
            else:
                number(item["value"], "growth_trajectory." + metric)
            text(item.get("units"), "growth_trajectory." + metric + ".units")
        sources(row.get("source_ids"), allowed, "growth_trajectory.source_ids")
    if len([r for r in rows if r["kind"] == "reported" and r["frequency"] == "quarterly"]) < 8:
        text(history.get("limitations"), "growth_trajectory.limitations")
    text(history.get("comparability_notes"), "growth_trajectory.comparability_notes")
    text(history.get("trajectory_assessment"), "growth_trajectory.trajectory_assessment")
    classifications = obj(history.get("classifications"), "growth_trajectory.classifications")
    for metric in ("activity", "net_revenue", "operating_profit", "owner_cash"):
        require(classifications.get(metric) in ("accelerating", "stable", "decelerating", "declining", "indeterminate"),
                "growth_trajectory.classifications." + metric, "explicit trajectory classification required")
    _cash_reconciliation(review.get("cash_reconciliation"), allowed)
    return classifications


def validate_base_units(metrics, model_type, assets, *, currency=None):
    """The provisional Base and the final models must use the same named units."""
    capital = "common_equity" if model_type == "financial" else "net_debt"
    fields = ["revenue", "profit", "owner_cash", capital, "shares"]
    if assets:
        fields.extend(("nonoperating_asset_value_low", "nonoperating_asset_value_high", "cash_value"))
    if currency is None:
        unit = obj(metrics.get("revenue"), "Base.revenue").get("unit")
        require(isinstance(unit, str) and re.fullmatch(r"[A-Z]{3} million", unit),
                "Base.revenue", "use one currency code and millions throughout the Base")
        currency = unit[:3]
    for metric in fields:
        item = obj(metrics.get(metric), "Base." + metric)
        require(item.get("unit") == ("million shares" if metric == "shares" else currency + " million"),
                "Base." + metric, "Base units differ from financial model")
    return fields


def validate_model_inputs(payload, aggregate, retained_indices):
    """Verify the complete economics an auditor receives. This grants no audit receipt."""
    review = obj(payload.get("economic_review"), "contract")
    finite_tree(review)
    version = review.get('version')
    require(version in SUPPORTED_VERSIONS and review.get("policy_version") == POLICY, "version", "supported economic review contract required")
    require(review.get("units") == "millions" and re.fullmatch(r"[A-Z]{3}", str(review.get("currency", ""))) is not None, "units", "millions and currency code required")
    require(re.fullmatch(r"[A-Z]{3}", str(review.get("price_currency", ""))) is not None, "price_currency", "traded price currency required")
    expected = review_context(payload, aggregate, retained_indices)
    obj(review.get("context"), "context")
    require(canonical_hash(review["context"]) == canonical_hash(expected), "context", "context differs from evidence, Base, variables, runs or actual aggregation; obtain a fresh context preflight")
    hashes = obj(review.get("methodology_hashes"), "methodology_hashes")
    require(METHOD_FILES <= set(hashes), "methodology_hashes", "all ten methodology hashes required")
    for name, value in hashes.items():
        digest(value, "methodology_hashes." + name)
    allowed = {s["source_id"] for s in payload["evidence_provenance"]["source_manifest"] if s.get("status") == "accessible"}
    assets = None
    if version == ASSET_VERSION:
        from economic_assets import inventory
        assets = dict(inventory=inventory(review.get('asset_inventory'), allowed), allowed=allowed)
        require(isinstance(payload.get('economic_contract_adoption'), dict), 'adoption', 'explicit recorded v2 contract adoption required')
        require(payload['key_variable_review_packet']['base_case'].get('asset_inventory') == review['asset_inventory'],
                'asset_inventory', 'the complete inventory must be included in the score-blind Base')
    else:
        require('asset_inventory' not in review and 'economic_contract_adoption' not in payload,
                'version', 'v2 asset coverage/adoption cannot be downgraded or ignored')
    classifications = validate_economic_history(review, allowed, payload["core_evidence_pack"]["as_of"])
    models = review.get("scenario_models")
    require(isinstance(models, list) and len(models) == len(expected["runs"]), "scenario_models", "one model per original run required")
    terminals = {}
    for i, (model, binding, raw) in enumerate(zip(models, expected["runs"], payload["scenario_runs"]), 1):
        obj(model, f"scenario_models[{i}]")
        require(model.get("run_id") == binding["run_id"] and model.get("run_hash") == binding["run_hash"], "scenario_models", "model order/identity differs from original run")
        require(model.get("model_type") == review["cash_reconciliation"]["model_type"], "scenario_models", "cash normalization and model types differ")
        terminals[binding["run_id"]] = _model(model, raw, f"scenario_models[{i}]", assets=assets)
        require(abs(model["opening"]["year"] - date.fromisoformat(payload["core_evidence_pack"]["as_of"]).year) <= 1,
                f"scenario_models[{i}].opening.year", "opening fiscal year is not near the research cutoff")
        same(model["opening"]["owner_cash"], review["cash_reconciliation"]["normalized_annual_owner_cash"],
             f"scenario_models[{i}].opening.owner_cash")
    anchor_id = review.get("base_anchor_run_id")
    require(isinstance(anchor_id, str) and anchor_id in terminals, "base_anchor_run_id", "a coherent modeled Base anchor is required")
    anchor = terminals[anchor_id]["Base"]
    metrics = payload["key_variable_review_packet"]["base_case"]["metrics"]
    fields = validate_base_units(metrics, models[0]["model_type"], assets is not None, currency=review["currency"])
    for metric in fields:
        same(metrics[metric].get("value"), anchor[metric], "Base." + metric, 1e-6 if metric == "shares" else .01)
    text(review.get("base_reconciliation_notes"), "base_reconciliation_notes")
    tests = review.get("downside_tests")
    require(isinstance(tests, list), "downside_tests", "explicit downside tests list required (may be empty for supported stable/improving trajectory)")
    adverse = any(classifications[m] in ("decelerating", "declining") for m in ("net_revenue", "operating_profit", "owner_cash"))
    needed = {(r["run_id"], k) for r in expected["runs"] for k in ("persistent_weakness", "delayed_recovery")} if adverse else set()
    tested = set()
    stress_results = {}
    for test in tests:
        obj(test, "downside_tests")
        run_id, kind = test.get("run_id"), test.get("kind")
        require(isinstance(run_id, str) and run_id in terminals and kind in ("persistent_weakness", "delayed_recovery"), "downside_tests", "known run and stress kind required")
        require((run_id, kind) not in tested, "downside_tests", "duplicate stress")
        tested.add((run_id, kind))
        original = next(m for m in models if m["run_id"] == run_id)
        model = obj(test.get("financial_model"), "downside_tests.financial_model")
        require(model.get("opening") == original["opening"] and model.get("model_type") == original["model_type"], "downside_tests", "stress must retain the actual opening balance and model type")
        for endpoint in ("price_low", "price_high"):
            number(test.get(endpoint), "downside_tests." + endpoint, True)
        require(test["price_low"] <= test["price_high"], "downside_tests", "ordered stress prices required")
        stress_results[run_id + "/" + kind] = _model(model, {"scenarios": [{"name": "Bear", "price_low": test["price_low"], "price_high": test["price_high"]}]}, "downside_tests." + run_id + "." + kind, diagnostic=True, assets=assets)
        base_years = next(s["years"] for s in original["scenarios"] if s["name"] == "Base")
        stress_years = model["scenarios"][0]["years"]
        compare_year = -1 if kind == "persistent_weakness" else 0
        require(any(stress_years[compare_year][m] < base_years[compare_year][m] - .01 for m in ("profit", "owner_cash")),
                "downside_tests", "a stress must include weaker operating profit or owner cash than Base, not only a multiple label")
        text(test.get("interpretation"), "downside_tests.interpretation")
    require(needed <= tested, "downside_tests", "deteriorating trajectory requires funded persistent-weakness and delayed-recovery tests for every run")
    rationale = review.get("forecast_rationales")
    required = {(r["run_id"], m) for r in expected["runs"] for m in ("revenue", "profit", "owner_cash")}
    require(isinstance(rationale, list), "forecast_rationales", "forecast/recovery rationale required")
    covered = set()
    for row in rationale:
        obj(row, "forecast_rationales")
        key = (row.get("run_id"), row.get("metric"))
        require(all(isinstance(v, str) for v in key) and key in required and key not in covered, "forecast_rationales", "unexpected or duplicate run/metric")
        covered.add(key)
        for field in ("mechanism", "timing", "funding", "contrary_evidence", "falsifier"):
            text(row.get(field), "forecast_rationales." + field)
        sources(row.get("source_ids"), allowed, "forecast_rationales.source_ids")
    require(covered == required, "forecast_rationales", "every Base revenue/profit/owner-cash forecast must be justified")
    return expected, allowed, terminals, stress_results


def validate_economic_review(payload, aggregate, retained_indices):
    expected, allowed, terminals, stress_results = validate_model_inputs(payload, aggregate, retained_indices)
    review = payload["economic_review"]
    version = review["version"]
    models = review["scenario_models"]
    anchor_id = review["base_anchor_run_id"]
    challenge = validate_challenge(review, expected, allowed, version == ASSET_VERSION)
    delay_growth = {}
    for model in models:
        start = model["opening"]["profit"]
        end = terminals[model["run_id"]]["Base"]["profit"]
        delay_growth[model["run_id"]] = {str(n): (end / start) ** (1 / (5 - n)) - 1 if start > 0 and end > 0 else None for n in (1, 2)}
    return {"version": version, "policy_version": POLICY,
            "status": "identities_validated_review_recorded", "review_hash": canonical_hash(review),
            "context_hash": canonical_hash(expected), "challenge_input_hash": challenge["input_hash"],
            "model_hashes": [canonical_hash(m) for m in models], "terminals": terminals,
            "downside_tests": stress_results, "base_anchor_run_id": anchor_id,
            "delayed_recovery_required_growth": delay_growth,
            "expected_value_contributions": {s["name"]: (s["price_low"] + s["price_high"]) / 2 * s["probability"] for s in expected["aggregate"]},
            "unresolved_material_count": 0,
            "tolerances": {"money_millions_and_price_absolute": .01, "shares_millions_absolute": 1e-6, "relative": 1e-8},
            "scope": "Numeric identities and supplied review records; not source truth, independence, economic realism or calibrated probabilities."}


def validate_challenge(review, expected, allowed, include_assets):
    """Shared challenge checks. Submission still derives context from the actual aggregate."""
    challenge = obj(review.get("challenge"), "challenge")
    reviewer = text(challenge.get("reviewer_id"), "challenge.reviewer_id")
    require(reviewer not in {r["run_id"] for r in expected["runs"]} and challenge.get("independent_of_model_authors") is True, "challenge", "independent challenger required")
    require(challenge.get("input_hash") == challenge_input_hash(review), "challenge.input_hash", "challenge inputs changed")
    text(challenge.get("lead_id"), "challenge.lead_id")
    require(type(challenge.get("unresolved_material_count")) is int and challenge["unresolved_material_count"] == 0, "challenge", "unresolved material findings block submission")
    coverage = challenge.get("coverage")
    required_scopes = SCOPES | ({'nonoperating_assets'} if include_assets else set())
    require(isinstance(coverage, list) and len(coverage) == len(required_scopes), "challenge.coverage", "all economic scopes required")
    scopes = set()
    run_ids = {r["run_id"] for r in expected["runs"]} | {"aggregate"}
    for row in coverage:
        obj(row, "challenge.coverage")
        scope = row.get("scope")
        require(isinstance(scope, str) and scope in required_scopes and scope not in scopes, "challenge.coverage", "invalid/duplicate scope")
        scopes.add(scope)
        ids = row.get("run_ids")
        require(isinstance(ids, list) and all(isinstance(v, str) for v in ids) and len(ids) == len(run_ids) and set(ids) == run_ids, "challenge.coverage", "all original runs and aggregate must be reviewed")
        for field in ("assessment", "sensitivity", "resolution"):
            text(row.get(field), "challenge.coverage." + field)
        sources(row.get("source_ids"), allowed, "challenge.coverage.source_ids")
    findings = challenge.get("findings")
    require(isinstance(findings, list), "challenge.findings", "findings list required")
    seen = set()
    for row in findings:
        obj(row, "challenge.findings")
        key = text(row.get("id"), "challenge.findings.id")
        require(key not in seen, "challenge.findings", "duplicate finding ID")
        seen.add(key)
        require(row.get("disposition") in ("corrected", "dismissed_with_evidence", "quantified_uncertainty"), "challenge.findings", "unresolved finding")
        for field in ("detail", "resolution", "sensitivity"):
            text(row.get(field), "challenge.findings." + field)
        sources(row.get("source_ids"), allowed, "challenge.findings.source_ids")
    dispositions = challenge.get("outlier_dispositions")
    require(isinstance(dispositions, list) and len(dispositions) == len(expected["runs"]), "challenge.outlier_dispositions", "every run disposition required")
    for row, binding in zip(dispositions, expected["runs"]):
        obj(row, "challenge.outlier_dispositions")
        require(row.get("run_id") == binding["run_id"] and type(row.get("retained")) is bool and row["retained"] == binding["retained"], "challenge.outlier_dispositions", "actual outlier result differs")
        text(row.get("resolution"), "challenge.outlier_dispositions.resolution")
    return challenge

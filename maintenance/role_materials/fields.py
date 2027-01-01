"""Field locators for the selected synthetic shapes. These never construct an answer."""
from economic_assets import FLOW_NUMBERS, VALUE_NUMBERS
from economic_review import LEDGER, OPERATING_COSTS
from subscription_research_checks import CASH, GROWTH

MONEY = "millions of model currency"
SHARES = "million shares"
PRICE = "price currency per traded unit"
NUMBER = "finite number"

# Exact reviewed section IDs. Retain the complete parents and cross-references.
FIELD_SECTIONS = {
    "super": "super:168-188 super:224-238",
    "pack": "pack:62-74 pack:75-76 pack:77-84 pack:96-97",
    "host": "pack:14-28 host:190-254",
    "verify": "verify:12-39",
    "vars": "vars:493-494 vars:498-540",
    "proof": "proof:26-36 proof:37-101 proof:104-106",
    "check": "check:16-29 check:30-69 check:73-82",
    "fresh": "fresh:116-123 fresh:124-133 fresh:134-139",
    "target": "target:125-150",
    "api": "api:48-49 api:89-132 tech:68-75",
    "models": "models:23-34 models:42-59 models:60-71 models:243-271",
}


def sections(source, path, role):
    if source == "assets":
        if "valuation" in path:
            return ["assets:186-237"]
        return ["assets:131-185" if "years" in path else "assets:105-130"]
    if source == "econ":
        if role == "economic_challenger":
            return ["econ:253-278"]
        if "valuation" in path:
            return ["econ:197-215"]
        return ["econ:132-163", "econ:164-172", "econ:173-196"]
    return FIELD_SECTIONS[source].split()


class Outline:
    def __init__(self, role):
        self.role = role
        self.destinations = []
        self.rows = []

    def file(self, path, authority, kind="output", fmt="json"):
        self.destinations.append(dict(path=path, kind=kind, format=fmt))
        self.authority = authority

    def add(self, path, names, kind="nonblank text", count="one each", unit="n/a",
            when="required", *, source=None):
        source = source or self.authority
        self.rows.append(dict(path=path, names=names.split(), type=kind, count=count, unit=unit,
                              condition=when, authority=source, sections=sections(source, path, self.role),
                              destination=self.destinations[-1]["path"]))


def evidence(g, role):
    g.authority = "pack"
    a = g.add
    a("/", "role run_id input_hash", when="if present, match original assignment", source="super")
    if role != "evidence_verifier":
        a("/", "independent_first_pass", "boolean", when="if present, require real independence", source="super")
        a("/", "binding", "object", when="if supplied, match accepted assignment", source="super")
    a("/", "findings", "object array", "all, including objections")
    a("/findings/*", "id detail", when="unique IDs")
    if role == "evidence_verifier":
        a("/", "binding", "object", when="exact accepted reservation binding", source="verify")
        a("/", "checks", "object array", "one per final claim")
        a("/checks/*", "path status detail", when="recompute and reopen, hold any unsupported claim")
        a("/", "correction_requests", "object array", "one", when="eligible automatic intake", source="verify")
        a("/correction_requests/*", "path finding_id", when="if requested", source="verify")
        return
    if role == "omission_auditor":
        a("/", "coverage", "object array", "one per topic, eight total")
        a("/coverage/*", "topic status detail", when="reviewed, gap or not_applicable with reasons")
        a("/coverage/*", "source_ids", "ID array", "all applicable", when="accessible sources for review")
        return
    a("/", "draft_pack", "object")
    p = "/draft_pack"
    a(p, "symbol as_of", when="assigned symbol and ISO cutoff")
    a(p, "reporting_context", "object")
    a(p + "/reporting_context", "latest_reporting_period latest_release_date")
    a(p + "/reporting_context", "material_facts", "text array", "all material")
    a(p, "guidance_and_outlook segment_and_operating_facts cash_flow_and_balance_sheet "
      "capital_structure_and_dilution material_recent_developments valuation_context",
      "text array", "complete per section")
    a(p, "sources", "object array", "full dated sources")
    a(p + "/sources/*", "title date source_type url")
    a("/", "draft_claims", "object array", "one per claim")
    p = "/draft_claims/*"
    a(p, "path kind text period units", when="match exact pack claim")
    a(p, "calculation", when="derived fact")
    a(p, "anchors", "object array", "all supporting passages")
    a(p + "/anchors/*", "source_id location source_detail", when="preserve source and context")
    for filename in (GROWTH, CASH):
        g.file(filename, "host", "companion")
        a("/", "symbol as_of")
        a("/", "status", when="must equal complete")
        a("/", "limitations", "text or text array", "one or more")
        a("/", "rows", "object array", "complete nonempty history")
        a("/rows/*", "period units source_id location")
        if filename == GROWTH:
            a("/rows/*", "metric basis", when="reported or derived")
            a("/rows/*", "value", NUMBER, unit="row units")
            a("/rows/*", "calculation", when="derived")
        else:
            a("/rows/*", "operating_cash_flow investment unadjusted_fcf adjusted_fcf owner_cash",
              NUMBER, unit="matching row units", when="reconcile spend, adjustments and owner basis")
            a("/rows/*", "owner_cash_basis")
            a("/rows/*", "adjustments", "object array", "zero or more")
            a("/rows/*/adjustments/*", "amount", NUMBER, unit="signed row units")
            a("/rows/*/adjustments/*", "reason")


def reviewer(g, role, fresh):
    a = g.add
    a("/", "role run_id input_hash", when="assigned wire role, independent author and blind input hash")
    a("/", "blind_first_pass", "boolean", when="only attest witnessed independence")
    a("/", "records", "object array", "exactly once per eligible ID")
    p = "/records/*"
    if fresh:
        a(p, "driver_id", source="fresh")
        a("/", "omissions_and_overlap", source="fresh")
        a("/", "material_omissions", "array", "all", when="any material omission holds", source="fresh")
    else:
        a(p, "source_variable_id", "integer")
        a(p, "variable type driver_category rubric_version", when="exact original identity", source="vars")
        a(p, "five_year_reasoning", when="saved methodology original only, never combine with reasoning",
          source="vars")
        a(p, "classification_or_wording_issue overlap_or_missing_driver uncertainty change_cause", source="vars")
        a(p, "base_relative_impact", when="where relevant", source="vars")
    a(p, "reasoning", when="preserve exact rationale and dissent" if fresh else
      "distinct provenance representation only, never combine aliases or replace the saved original")
    if not fresh or role != "variable_impact":
        a(p, "evidence_for evidence_against", "dated evidence arrays", "all per side",
          when="explain empty lists", source="vars")
    if role == "variable_impact":
        a(p, "proposed_importance", NUMBER, unit="1–10 in tenths", when="conditional magnitude")
        a(p, "value_bridge", when="funded conditional per-share transmission, preserve uncertainty")
    else:
        a(p, "proposed_confidence", NUMBER, unit="1–10 in tenths", when="whole five-year outcome")


def lead(g, fresh, v2):
    a = g.add
    # lead_records unwraps a nested lead, which would hide adjacent v2 lineage.
    # Keep one complete flat original on targeted v2. Fresh has a closed envelope.
    flat = v2 and not fresh
    parent = "/" if flat else "/lead"
    decisions = "/decisions/*" if flat else "/lead/decisions/*"
    if not flat:
        a("/", "lead", "object")
    a(parent, "unresolved_issue_count", "integer", when="hold any unresolved issue")
    a(parent, "base_reconciliation source_review_notes final_set_hash")
    a(parent, "decisions", "object array", "one per ID")
    a(decisions, "reasoning")
    a("/", "key_variables", "object array", "six or more distinct material outcomes", when="exact freeze")
    p = "/key_variables/*"
    a(p, "variable_text variable_type driver_category score_methodology", when="same reviewed claim")
    a(p, "confidence importance", NUMBER, unit="1–10 in tenths", when="preserve rubric calibration")
    if fresh:
        a("/lead", "lead_id input_hash omissions_and_overlap", source="fresh")
        a("/lead/decisions/*", "driver_id disposition", when="freeze or exclude", source="fresh")
        a(p, "driver_id", source="fresh")
    else:
        a(decisions, "source_variable_id", "integer")
        a(p, "justification", "text", when="explain each change or addition, retain unchanged reasons", source="vars")
        a(p, "source_variable_ids", "integer array", "all linked",
          when="every successor, including singleton or empty addition", source="target")
        a(p, "source_variable_id", "integer", when="optional, must match sole entry of source_variable_ids",
          source="target")
        a(p, "lineage_reason", when="merge or split", source="check")
        a("/", "removed_variables", "object array", "all removals", source="check")
        a("/removed_variables/*", "source_variable_id", "integer", source="check")
        a("/removed_variables/*", "justification", source="check")


def preflight():
    """Downstream locators, outside the lead's original."""
    g = Outline("validation")
    g.file("variable-preflight.json", "check")
    a = g.add
    a("/", "request response", "object", when="exact separate preflight pair")
    a("/request", "symbol methodology_version")
    a("/request", "base_version_id", "integer", when="exact Base on these existing-company routes")
    a("/request", "base_case", "object")
    a("/request", "fresh_review", "object", when="fresh only", source="fresh")
    a("/request", "work_review_run_id", when="supervised", source="super")
    a("/request", "key_variables", "object array", "exact freeze with reviews")
    a("/request", "removed_variables", "object array", "all applicable", when="saved list only")
    p = "/request/key_variables/*"
    a(p, "review", "object", when="separate preflight only, retain exact original freeze")
    p += "/review"
    a(p, "base_relative_valuation outcome_test confidence_reasoning value_bridge funding_and_dilution",
      when="preflight", source="check")
    a(p, "economic_effect_keys", "ID array", "all applicable", when="preflight", source="check")
    a(p, "base_comparisons", "object array", "all numeric tests", when="preflight", source="check")
    a(p + "/base_comparisons/*", "metric operator unit", when="numeric comparison", source="check")
    a(p + "/base_comparisons/*", "stated_base_value threshold", NUMBER, unit="same metric unit",
      when="numeric comparison", source="check")
    a(p, "qualitative_base_difference", when="qualitative or extra condition", source="check")
    a(p, "neutral_basis", when="neutral Confidence", source="check")
    a(p, "overlap_resolution", when="shared effect", source="check")
    return g.rows


def assets(g, y, v):
    g.authority = "assets"
    a = g.add
    a("/", "asset_funding_notes")
    a("/opening", "asset_units", "numeric map", "all IDs", "inventory units")
    a(y, "asset_units_close", "numeric map", "all IDs", "inventory units")
    a(y, "asset_cash_net", NUMBER, unit=MONEY, when="signed, reconcile once")
    a(y, "asset_flows", "object array", "one per asset including inactive")
    p = y + "/asset_flows/*"
    a(p, "asset_id explanation")
    a(p, "accounting_scope", when="must equal outside_operating_profit_and_owner_cash")
    a(p, "source_ids", "ID array", "accessible sources")
    for name in FLOW_NUMBERS:
        a(p, name, NUMBER, unit="inventory units" if "units" in name else MONEY, when="nonnegative")
    a(y, "asset_transfers", "object array", "0–100 in execution order")
    p = y + "/asset_transfers/*"
    a(p, "id from_asset_id to_asset_id explanation", when="unique, distinct assets, no unfunded cycles")
    a(p, "units_out units_in", NUMBER, unit="respective inventory units", when="positive")
    a(p, "transfer_value", NUMBER, unit=MONEY, when="positive noncash transfer")
    a(p, "source_ids", "ID array", "accessible sources")
    a(v, "cash_value", NUMBER, unit=MONEY, when="nonnegative and funded")
    a(v, "cash_value_notes")
    a(v, "other_claim_ids", "ID array", "all applicable")
    a(v, "nonoperating_assets", "object array", "one per asset including disposed")
    p = v + "/nonoperating_assets/*"
    a(p, "asset_id rationale funding_reconciliation")
    a(p, "source_ids claim_ids", "ID arrays", "all applicable")
    for name in VALUE_NUMBERS:
        unit = ("inventory units" if name == "remaining_units" else
                MONEY + " per asset unit" if "per_unit" in name else MONEY)
        a(p, name, NUMBER, unit=unit, when="reconcile ordered endpoints, only net value may be negative")


def scenario(g, role, variant):
    a = g.add
    a("/", "symbol", when="if supplied, assigned identity", source="api")
    a("/", "assumptions", when="independent thesis and limitations", source="api")
    a("/", "scenarios", "object array", "exactly Bear, Base and Bull", source="api")
    p = "/scenarios/*"
    a(p, "name", when="unique outcome name in this shape", source="api")
    a(p, "price_low price_high", NUMBER, unit=PRICE,
      when="positive ordered endpoints, nondecreasing midpoints Bear ≤ Base ≤ Bull, never retune", source="api")
    a(p, "probability", NUMBER, unit="consistent percent or fraction",
      when="independent path weights, each within 0–100% and total exactly 100% before aggregation", source="api")
    g.rows[-1]["sections"].append("models:23-34")
    g.file(role + "_financials.json", "econ", "companion")
    a("/", "run_id run_hash model_type funding_notes", when="own original, exact hash and sector")
    a("/", "opening", "object")
    a("/opening", "year", "integer", unit="fiscal year")
    a("/opening", "cash debt preferred profit revenue owner_cash", NUMBER, unit=MONEY)
    a("/opening", "shares", NUMBER, unit=SHARES)
    a("/", "scenarios", "object array", "three named outcomes")
    a(p, "name", when="same exact outcome")
    a(p, "years", "object array", "five consecutive annual rows per outcome")
    a(p, "valuation", "object")
    y, v = p + "/years/*", p + "/valuation"
    a(y, "year", "integer", unit="fiscal year")
    for name in LEDGER:
        unit = (SHARES if "shares" in name else "model currency per share" if "price" in name else MONEY)
        a(y, name, NUMBER, unit=unit, when="funded annual roll-forward, reconcile claims and dilution once")
    if variant == "financial_v1":
        a("/opening", "common_equity", NUMBER, unit=MONEY)
        a(y, "noncash_sbc capital_retained required_capital other_equity_uses common_equity_close",
          NUMBER, unit=MONEY, when="meet capital needs, exclude restricted liquidity")
    else:
        a(y, " ".join(OPERATING_COSTS), NUMBER, unit=MONEY, when="working capital may release cash")
    a(v, "level basis justification cash_cross_check", when="compatible sector, claims and basis")
    a(v, "multiple_low multiple_high", NUMBER, unit="multiple", when="positive and ordered")
    a(v, "other_claims", NUMBER, unit=MONEY, when="nonnegative")
    a(v, "fx_rate", NUMBER, unit="traded currency per model currency", when="positive")
    a(v, "shares_per_traded_unit", NUMBER, unit="shares per traded unit", when="positive")
    if variant == "operating_v2":
        assets(g, y, v)
    g.file(role + ".md", "models", fmt="text")
    a("/", "notes", "original text", "all declared notes", when="retain sources, ordinary weakness, investment, "
      "timing, financing, taxes, dilution, concentration, departure from Base, stress and objections")


def challenge(g):
    a = g.add
    a("/", "reviewer_id input_hash lead_id", when="distinct author, hash entire review excluding challenge")
    a("/", "independent_of_model_authors", "boolean", when="require actual independence")
    a("/", "unresolved_material_count", "integer", when="preserve all findings, block if unresolved")
    a("/", "coverage", "object array", "exactly one per applicable scope")
    a("/coverage/*", "scope assessment sensitivity resolution")
    a("/coverage/*", "run_ids", "ID array", "every original plus aggregate")
    a("/coverage/*", "source_ids", "ID array", "accessible sources")
    a("/", "findings", "object array", "all, including dissent")
    a("/findings/*", "id detail sensitivity resolution disposition",
      when="unique IDs, evidenced resolution or quantified uncertainty")
    a("/findings/*", "source_ids", "ID array", "accessible sources")
    a("/", "outlier_dispositions", "object array", "all five in original order")
    a("/outlier_dispositions/*", "run_id resolution", when="independent economic case for each disposition")
    a("/outlier_dispositions/*", "retained", "boolean", when="actual aggregate selection")


def outline(role, contract_key, route, variant):
    g = Outline(role)
    g.file(role + ".json", contract_key)
    if contract_key == "start":
        evidence(g, role)
    elif role == "lead":
        lead(g, route == "fresh", variant == "operating_v2")
    elif role.startswith("variable_"):
        reviewer(g, role, route == "fresh")
    elif role.startswith("scenario_"):
        scenario(g, role, variant)
    elif role == "economic_challenger":
        challenge(g)
    else:
        raise ValueError("unrecognized role contract")
    return g

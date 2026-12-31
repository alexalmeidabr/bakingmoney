"""Read-only, explicit review gates for five-year key-variable score packets.

This checks structured assertions supplied by reviewers. It cannot infer the
economic meaning of free-form prose or certify that the Base model is correct.
It never writes analysis versions or feeds legacy ratings and allocation.
"""

from decimal import Decimal, InvalidOperation
from datetime import date
import re

from key_variable_scoring_preview import (
    FIVE_YEAR_OUTCOME_V2,
    calculate_key_variable_support_preview,
)


OPERATORS = {
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
}
EFFECT_KEY = re.compile(r"^[a-z][a-z0-9_]*$")


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not number.is_finite():
        raise ValueError(f"{name} must be a finite number")
    return number


def _explanation(value):
    return isinstance(value, str) and len(value.strip()) >= 12


def validate_base_metrics(base):
    metrics = base.get("metrics")
    if not isinstance(metrics, dict) or not metrics:
        raise ValueError("base_case.metrics must contain the verified Base anchors")
    normalized_metrics = {}
    for name, entry in metrics.items():
        if not isinstance(name, str) or not EFFECT_KEY.fullmatch(name) or not isinstance(entry, dict):
            raise ValueError("base_case.metrics needs named value/unit entries")
        unit = entry.get("unit")
        if not isinstance(unit, str) or not unit.strip():
            raise ValueError(f"base_case.metrics.{name}.unit is required")
        normalized_metrics[name] = (_number(entry.get("value"), f"base_case.metrics.{name}.value"), unit.strip())
    return normalized_metrics


def review_key_variable_packet(packet, *, saved_variable_ids=None, fresh_marker=None):
    """Return blocking issues and, only when ready, additive support preview.

    Schema is intentionally separate from the live variable save format. The
    analyst must reconcile the supplied Base metrics against the actual saved
    model and attest to qualitative economic distinctions after this preflight.
    """
    if not isinstance(packet, dict) or packet.get("methodology_version") != FIVE_YEAR_OUTCOME_V2:
        raise ValueError(f"methodology_version must be {FIVE_YEAR_OUTCOME_V2}")
    if (packet.get('fresh_review') != fresh_marker or (fresh_marker is not None and saved_variable_ids is not None)
            or (fresh_marker is None and isinstance(packet.get('key_variables'), list)
                and any(isinstance(v, dict) and 'driver_id' in v for v in packet['key_variables']))):
        raise ValueError('Fresh variables require the matching isolated journal preflight')
    base = packet.get("base_case")
    if not isinstance(base, dict) or not isinstance(base.get("as_of"), str):
        raise ValueError("base_case.as_of must be an ISO date")
    try:
        date.fromisoformat(base["as_of"])
    except ValueError as exc:
        raise ValueError("base_case.as_of must be an ISO date") from exc
    normalized_metrics = validate_base_metrics(base)
    variables = packet.get("key_variables")
    if not isinstance(variables, list) or not variables:
        raise ValueError("key_variables must be a nonempty array")

    issues = []
    effect_users = {}
    seen_text = {}
    lineage_count = {}
    lineages = []

    def flag(code, index, detail, source_id=None):
        issues.append({"code": code, "variable_index": index,
                       "source_variable_id": source_id, "detail": detail})

    if len(variables) < 6:
        flag("INCOMPLETE_SET", None, "A full review needs at least six distinct material variables.")

    for index, item in enumerate(variables):
        if not isinstance(item, dict):
            raise ValueError(f"key_variables[{index}] must be an object")
        source_id = item.get("source_variable_id")
        sources = item.get("source_variable_ids", [source_id] if source_id is not None else [])
        if not isinstance(sources, list) or len(sources) != len(set(
            value for value in sources if type(value) is int
        )) or any(type(value) is not int for value in sources):
            flag("INVALID_LINEAGE", index, "source_variable_ids must be distinct integer IDs.", source_id)
            sources = []
        lineages.append(sources)
        if source_id is not None and (type(source_id) is not int or sources != [source_id]):
            flag("INVALID_LINEAGE", index, "source_variable_id must match the one predecessor ID.", source_id)
        for value in sources:
            lineage_count[value] = lineage_count.get(value, 0) + 1
        if len(sources) > 1 and not _explanation(item.get("lineage_reason")):
            flag("MISSING_MERGE_REASON", index, "Explain why these predecessor claims were merged.", source_id)
        claim = item.get("variable_text", item.get("variable"))
        if not isinstance(claim, str) or not claim.strip():
            flag("MISSING_CLAIM", index, "State the complete five-year outcome.", source_id)
        else:
            canonical = " ".join(claim.lower().split())
            if canonical in seen_text:
                flag("DUPLICATE_CLAIM", index, f"Repeats key_variables[{seen_text[canonical]}].", source_id)
            seen_text[canonical] = index
        review = item.get("review")
        if not isinstance(review, dict):
            flag("MISSING_REVIEW", index, "Provide an explicit Base-relative review.", source_id)
            continue

        kind = item.get("variable_type", item.get("type"))
        expected = "above" if kind == "Bullish" else "below" if kind == "Bearish" else None
        if review.get("base_relative_valuation") != expected:
            flag("WRONG_BASE_DIRECTION", index, "Bullish must increase, Bearish decrease per-share value relative to Base.", source_id)
        if not _explanation(review.get("outcome_test")):
            flag("UNMEASURABLE_OUTCOME", index, "Describe an observable five-year threshold or economic result.", source_id)
        if not _explanation(review.get("confidence_reasoning")):
            flag("MISSING_CONFIDENCE_REASONING", index, "Explain evidence for/against this complete outcome.", source_id)
        if item.get("confidence") == 5 and review.get("neutral_basis") not in ("no_usable_evidence", "balanced"):
            flag("UNEXPLAINED_NEUTRAL", index, "A score of 5 needs no_usable_evidence or balanced.", source_id)
        if not _explanation(review.get("value_bridge")):
            flag("MISSING_VALUE_BRIDGE", index, "Explain the conditional operating-to-per-share value effect.", source_id)
        if not _explanation(review.get("funding_and_dilution")):
            flag("MISSING_FUNDING_CHECK", index, "Account for funding, cash and diluted shares, including when unchanged.", source_id)

        comparisons = review.get("base_comparisons")
        qualitative = review.get("qualitative_base_difference")
        if not isinstance(comparisons, list):
            flag("MISSING_BASE_COMPARISON", index, "Provide base_comparisons (possibly empty with a qualitative explanation).", source_id)
            comparisons = []
        if not comparisons and not _explanation(qualitative):
            flag("MISSING_BASE_DIFFERENCE", index, "Specify the economic difference from Base, not only current direction.", source_id)
        base_satisfies_all = bool(comparisons)
        for comparison in comparisons:
            if not isinstance(comparison, dict):
                flag("INVALID_BASE_COMPARISON", index, "Each comparison needs a metric, stated Base, operator and outcome threshold.", source_id)
                base_satisfies_all = False
                continue
            metric = comparison.get("metric")
            if not isinstance(metric, str) or metric not in normalized_metrics:
                flag("UNKNOWN_BASE_METRIC", index, f"Metric {metric!r} is absent from the common Base.", source_id)
                base_satisfies_all = False
                continue
            base_value, unit = normalized_metrics[metric]
            if comparison.get("unit") != unit:
                flag("BASE_UNIT_MISMATCH", index, f"{metric} must use {unit}.", source_id)
                base_satisfies_all = False
            try:
                cited_base = _number(comparison.get("stated_base_value"), "stated_base_value")
                threshold = _number(comparison.get("threshold"), "threshold")
            except ValueError as exc:
                flag("INVALID_BASE_COMPARISON", index, str(exc), source_id)
                base_satisfies_all = False
                continue
            if cited_base != base_value:
                flag("BASE_ANCHOR_MISMATCH", index,
                     f"{metric} states {cited_base} {unit}; common Base is {base_value} {unit}.", source_id)
            operator = comparison.get("operator")
            if operator not in OPERATORS:
                flag("INVALID_BASE_COMPARISON", index, "operator must be >, >=, < or <=.", source_id)
                base_satisfies_all = False
            elif not OPERATORS[operator](base_value, threshold):
                base_satisfies_all = False
        if base_satisfies_all and not _explanation(qualitative):
            flag("BASE_ALREADY_SATISFIES", index,
                 "The common Base already meets all stated thresholds; specify a distinct additional economic condition or rewrite.", source_id)

        effect_keys = review.get("economic_effect_keys")
        if not isinstance(effect_keys, list) or not effect_keys or any(
            not isinstance(key, str) or not EFFECT_KEY.fullmatch(key) for key in effect_keys
        ) or len(effect_keys) != len(set(effect_keys)):
            flag("MISSING_EFFECT_KEYS", index, "List distinct normalized economic_effect_keys for overlap checks.", source_id)
        else:
            for key in effect_keys:
                effect_users.setdefault(key, []).append((index, source_id, review))

    for effect, users in effect_users.items():
        if len(users) < 2:
            continue
        for index, source_id, review in users:
            if not _explanation(review.get("overlap_resolution")):
                flag("UNRESOLVED_OVERLAP", index,
                     f"Effect {effect!r} is also claimed by other variables; explain independent effects, mutual exclusion or consolidation.", source_id)

    if saved_variable_ids is not None:
        saved = set(saved_variable_ids)
        for prior_id in lineage_count:
            if prior_id not in saved:
                flag("UNKNOWN_PREDECESSOR", None, f"Source ID {prior_id} is not in the selected Base version.", prior_id)
        removed = packet.get("removed_variables", [])
        if not isinstance(removed, list):
            raise ValueError("removed_variables must be an array")
        removed_ids = set()
        for item in removed:
            prior_id = item.get("source_variable_id") if isinstance(item, dict) else None
            if type(prior_id) is not int or prior_id not in saved or prior_id in removed_ids or prior_id in lineage_count:
                flag("INVALID_REMOVAL", None, "A removed variable must be a unique, unretained saved ID.", prior_id)
                continue
            removed_ids.add(prior_id)
            if not _explanation(item.get("justification")):
                flag("MISSING_REMOVAL_REASON", None, "Explain why the saved variable is removed.", prior_id)
        for prior_id in sorted(saved - removed_ids - lineage_count.keys()):
            flag("UNREVIEWED_PREDECESSOR", None, f"Saved variable {prior_id} has no review or removal.", prior_id)
        for prior_id, count in lineage_count.items():
            if count > 1 and not all(
                _explanation(item.get("lineage_reason")) for item, sources in zip(variables, lineages)
                if prior_id in sources
            ):
                flag("MISSING_SPLIT_REASON", None, f"Explain why saved variable {prior_id} has {count} successors.", prior_id)

    # Score inputs are validated even when review issues remain. Historical 0s,
    # missing score tags and invalid group labels must never pass the preflight.
    preview = calculate_key_variable_support_preview(
        variables, methodology_version=FIVE_YEAR_OUTCOME_V2
    )
    return {
        "methodology_version": FIVE_YEAR_OUTCOME_V2,
        "status": "needs_review" if issues else "ready_for_analyst_review",
        "issues": issues,
        "support_preview": None if issues else preview,
        "note": "Read-only checks of supplied assertions; verify saved Base and qualitative economics manually before finalizing.",
    }

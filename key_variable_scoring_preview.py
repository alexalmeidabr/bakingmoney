"""Read-only, versioned key-variable support calculation for methodology pilots.

This module is deliberately separate from the live confidence, scenario, rating,
and allocation calculations. It never rewrites or infers legacy score meanings.
"""

from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List


FIVE_YEAR_OUTCOME_V2 = "five_year_outcome_v2_2026_12_07"
SUPPORT_CALCULATION_V2 = "additive_support_v2_2026_12_07"
CATEGORIES = ("Core Driver", "Potential Driver")
TYPES = ("Bullish", "Bearish")


def _new_rubric_score(value: Any, field: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{field} must be a number from 1 to 10 in 0.1 increments")
    try:
        score = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{field} must be a number from 1 to 10 in 0.1 increments") from exc
    if not score.is_finite() or not 1 <= score <= 10 or score * 10 != (score * 10).to_integral_value():
        raise ValueError(f"{field} must be a number from 1 to 10 in 0.1 increments")
    return score


def calculate_key_variable_support_preview(
    key_variables: List[Dict[str, Any]], *, methodology_version: str
) -> Dict[str, Any]:
    """Return raw scores and additive group support; no downstream decisions.

    All records must be freshly tagged with the requested rubric. A missing or
    mismatched version is an error rather than an implicit conversion of old data.
    """
    if methodology_version != FIVE_YEAR_OUTCOME_V2:
        raise ValueError("Unsupported preview methodology version")
    if not isinstance(key_variables, list):
        raise ValueError("key_variables must be a list")

    totals = {(category, kind): [Decimal(0), Decimal(0), Decimal(0), 0]
              for category in CATEGORIES for kind in TYPES}
    raw_variables = []
    for index, item in enumerate(key_variables):
        if not isinstance(item, dict) or item.get("score_methodology") != methodology_version:
            raise ValueError(f"key_variables[{index}] must declare score_methodology={methodology_version}")
        category = item.get("driver_category")
        kind = item.get("variable_type", item.get("type"))
        if (category, kind) not in totals:
            raise ValueError(f"key_variables[{index}] needs a valid driver_category and Bullish/Bearish type")
        confidence = _new_rubric_score(item.get("confidence"), "confidence")
        importance = _new_rubric_score(item.get("importance"), "importance")
        support = max(Decimal(0), confidence - 5)
        weight, support_sum, raw_sum, count = totals[(category, kind)]
        totals[(category, kind)] = [weight + importance, support_sum + support * importance,
                                     raw_sum + confidence * importance, count + 1]
        source_ids = item.get("source_variable_ids")
        if source_ids is None:
            source_id = item.get("source_variable_id", item.get("id"))
            source_ids = [source_id] if source_id is not None else []
        elif not isinstance(source_ids, list):
            raise ValueError(f"key_variables[{index}].source_variable_ids must be a list")
        raw_variables.append({
            "source_variable_id": source_ids[0] if len(source_ids) == 1 else None,
            "source_variable_ids": source_ids.copy(),
            "variable_type": kind,
            "driver_category": category,
            "confidence": float(confidence),
            "importance": float(importance),
            "support": float(support),
        })

    groups = {}
    for category in CATEGORIES:
        for kind in TYPES:
            weight, support_sum, raw_sum, count = totals[(category, kind)]
            groups[f"{category} {kind}"] = {
                "count": count,
                "importance_total": float(weight),
                "weighted_support_numerator": float(support_sum),
                # A fixed importance scale avoids diluting an existing Bear
                # when a neutral or weakly supported Bear is added. It leaves
                # the measure unbounded; downstream thresholds need calibration.
                "support_points": float(support_sum / 10) if weight else None,
                "raw_weighted_confidence": float(raw_sum / weight) if weight else None,
            }

    nets = {}
    for category in CATEGORIES:
        bull = groups[f"{category} Bullish"]["support_points"]
        bear = groups[f"{category} Bearish"]["support_points"]
        nets[category] = bull - bear if bull is not None and bear is not None else None

    return {
        "methodology_version": methodology_version,
        "support_calculation_version": SUPPORT_CALCULATION_V2,
        "status": "read_only_preview",
        "variables": raw_variables,
        "groups": groups,
        "net_support": nets,
    }

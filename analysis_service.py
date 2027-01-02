import json
import math
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

SCENARIO_ORDER = ["Bear", "Base", "Bull"]
SCENARIO_SET = set(SCENARIO_ORDER)
VARIABLE_TYPES = {"Bullish", "Bearish"}
DRIVER_CATEGORIES = {"Core Driver", "Potential Driver"}
DEFAULT_DRIVER_CATEGORY = "Core Driver"
MIN_KEY_VARIABLES = 6


class AnalysisValidationError(ValueError):
    pass


def _safe_float(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise AnalysisValidationError(f"{name} must be a valid number")

    if not math.isfinite(number):
        raise AnalysisValidationError(f"{name} must be a finite number")

    return number


def _safe_int_0_10(value: Any, name: str) -> int:
    number = _safe_float(value, name)
    rounded = round(number)
    if not math.isclose(number, rounded, abs_tol=1e-9):
        raise AnalysisValidationError(f"{name} must be an integer")
    integer = int(rounded)
    if integer < 0 or integer > 10:
        raise AnalysisValidationError(f"{name} must be in [0, 10]")
    return integer


def _safe_tenth_0_10(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise AnalysisValidationError(f"{name} must be a number in 0.1 increments from 0 to 10")
    number = _safe_float(value, name)
    try:
        exact = Decimal(str(value))
    except InvalidOperation:
        raise AnalysisValidationError(f"{name} must be a number in 0.1 increments from 0 to 10")
    if number < 0 or number > 10 or exact * 10 != (exact * 10).to_integral_value():
        raise AnalysisValidationError(f"{name} must be a number in 0.1 increments from 0 to 10")
    return round(number, 1)


def validate_scenario_rows(payload):
    """Check a single raw scenario response before server enrichment or draft model checks."""
    if not isinstance(payload, dict):
        return {"ok": False, "reason": "payload_not_json", "parsed": None}

    assumptions = payload.get("assumptions")
    if not isinstance(assumptions, str) or not assumptions.strip():
        return {"ok": False, "reason": "missing_assumptions", "parsed": None}

    scenarios = payload.get("scenarios")
    if not isinstance(scenarios, list) or len(scenarios) != 3:
        return {"ok": False, "reason": "invalid_scenarios_shape", "parsed": None}

    # A percentage-scale set uses percentages for every entry, including
    # exactly 1 (one percent, not a unit fraction). Match the accepted
    # 90–110% total before normalizing to avoid a different rounding rule.
    try:
        raw_probability_sum = sum(float(item["probability"]) for item in scenarios)
    except (TypeError, ValueError, KeyError, OverflowError):
        raw_probability_sum = None
    percentage_input = raw_probability_sum is not None and 90.0 <= raw_probability_sum <= 110.0

    seen = set()
    normalized = []
    prob_sum_pct = 0.0
    for item in scenarios:
        if not isinstance(item, dict):
            return {"ok": False, "reason": "invalid_scenario_item", "parsed": None}

        name = item.get("name")
        if not isinstance(name, str) or name not in {"Bear", "Base", "Bull"} or name in seen:
            return {"ok": False, "reason": "invalid_scenario_names", "parsed": None}

        if any(isinstance(item.get(key), bool) for key in ("price_low", "price_high", "probability")):
            return {"ok": False, "reason": "invalid_numeric_field", "parsed": None}
        try:
            price_low = float(item.get("price_low"))
            price_high = float(item.get("price_high"))
            probability = float(item.get("probability"))
        except (TypeError, ValueError, OverflowError):
            return {"ok": False, "reason": "invalid_numeric_field", "parsed": None}

        if not all(math.isfinite(v) for v in [price_low, price_high, probability]):
            return {"ok": False, "reason": "non_finite_numeric_field", "parsed": None}
        if price_low <= 0 or price_high <= 0:
            return {"ok": False, "reason": "non_positive_price", "parsed": None}
        probability_normalized = probability / 100.0 if percentage_input or probability > 1 else probability
        if probability_normalized < 0 or probability_normalized > 1:
            return {"ok": False, "reason": "invalid_probability_range", "parsed": None}
        if price_low > price_high:
            return {"ok": False, "reason": "price_low_gt_price_high", "parsed": None}

        seen.add(name)
        prob_sum_pct += probability_normalized
        normalized.append(
            {
                "scenario_name": name,
                "price_low": price_low,
                "price_high": price_high,
                "probability": probability_normalized,
            }
        )

    if seen != {"Bear", "Base", "Bull"}:
        return {"ok": False, "reason": "missing_required_scenarios", "parsed": None}
    if prob_sum_pct < 0.9 or prob_sum_pct > 1.1:
        return {"ok": False, "reason": "probability_total_out_of_range", "parsed": None}

    normalized = sorted(normalized, key=lambda s: ["Bear", "Base", "Bull"].index(s["scenario_name"]))
    mids = {s["scenario_name"]: (s["price_low"] + s["price_high"]) / 2.0 for s in normalized}
    if not (mids["Bear"] <= mids["Base"] <= mids["Bull"]):
        return {"ok": False, "reason": "scenario_midpoint_order_invalid", "parsed": None}
    return {"ok": True, "reason": None, "parsed": normalized}


def _normalize_probability(value: float) -> float:
    return value / 100.0 if value > 1 else value


def normalize_driver_category(value: Any) -> str:
    if value is None or value == "":
        return DEFAULT_DRIVER_CATEGORY
    if not isinstance(value, str) or value not in DRIVER_CATEGORIES:
        raise AnalysisValidationError("driver_category must be Core Driver or Potential Driver")
    return value


def extract_json_payload(text: str) -> Dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        raise AnalysisValidationError("AI response was empty")

    stripped = text.strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start == -1 or end == -1 or start >= end:
            raise AnalysisValidationError("AI response did not contain valid JSON")
        try:
            return json.loads(stripped[start : end + 1])
        except json.JSONDecodeError as exc:
            raise AnalysisValidationError(f"Unable to parse AI JSON response: {exc}")


def parse_analysis_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise AnalysisValidationError("AI payload must be a JSON object")

    symbol = payload.get("symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        raise AnalysisValidationError("symbol is required")
    symbol = symbol.strip().upper()

    assumptions = payload.get("assumptions", "")
    if assumptions is None:
        assumptions = ""
    if not isinstance(assumptions, str):
        raise AnalysisValidationError("assumptions must be text")

    raw_scenarios = payload.get("scenarios")
    if not isinstance(raw_scenarios, list):
        raise AnalysisValidationError("scenarios must be an array")
    if len(raw_scenarios) != 3:
        raise AnalysisValidationError("scenarios must include exactly 3 items")

    scenarios = []
    seen_names = set()
    total_probability = 0.0

    for item in raw_scenarios:
        if not isinstance(item, dict):
            raise AnalysisValidationError("each scenario must be an object")

        scenario_name = item.get("name")
        if not isinstance(scenario_name, str) or scenario_name not in SCENARIO_SET:
            raise AnalysisValidationError("scenario name must be Bear, Base, or Bull")
        if scenario_name in seen_names:
            raise AnalysisValidationError("duplicate scenario names are not allowed")

        price_low = _safe_float(item.get("price_low"), f"{scenario_name}.price_low")
        price_high = _safe_float(item.get("price_high"), f"{scenario_name}.price_high")
        probability = _safe_float(item.get("probability"), f"{scenario_name}.probability")

        if price_low > price_high:
            raise AnalysisValidationError(f"{scenario_name} price_low cannot exceed price_high")

        probability_normalized = _normalize_probability(probability)
        if probability_normalized < 0:
            raise AnalysisValidationError(f"{scenario_name} probability cannot be negative")

        scenarios.append(
            {
                "scenario_name": scenario_name,
                "price_low": price_low,
                "price_high": price_high,
                "probability": probability_normalized,
            }
        )
        total_probability += probability_normalized
        seen_names.add(scenario_name)

    if seen_names != SCENARIO_SET:
        raise AnalysisValidationError("scenarios must include exactly one Bear, Base, and Bull")

    if abs(total_probability - 1.0) > 0.02:
        raise AnalysisValidationError("scenario probabilities must sum to 100%")

    raw_variables = payload.get("key_variables")
    if not isinstance(raw_variables, list):
        raise AnalysisValidationError("key_variables must be an array")
    if len(raw_variables) < MIN_KEY_VARIABLES:
        raise AnalysisValidationError(f"key_variables must contain at least {MIN_KEY_VARIABLES} items")

    key_variables = []
    for index, item in enumerate(raw_variables):
        if not isinstance(item, dict):
            raise AnalysisValidationError("each key variable must be an object")

        variable_text = item.get("variable")
        if not isinstance(variable_text, str) or not variable_text.strip():
            raise AnalysisValidationError(f"key_variables[{index}].variable is required")

        variable_type = item.get("type")
        if not isinstance(variable_type, str) or variable_type not in VARIABLE_TYPES:
            raise AnalysisValidationError(f"key_variables[{index}].type must be Bullish or Bearish")

        confidence = _safe_tenth_0_10(item.get("confidence"), f"key_variables[{index}].confidence")
        importance = _safe_tenth_0_10(item.get("importance"), f"key_variables[{index}].importance")
        try:
            driver_category = normalize_driver_category(item.get("driver_category"))
        except AnalysisValidationError:
            raise AnalysisValidationError(f"key_variables[{index}].driver_category must be Core Driver or Potential Driver")

        key_variables.append(
            {
                "variable_text": variable_text.strip(),
                "variable_type": variable_type,
                "driver_category": driver_category,
                "confidence": confidence,
                "importance": importance,
            }
        )

    return {
        "symbol": symbol,
        "assumptions": assumptions.strip(),
        "scenarios": sorted(
            scenarios,
            key=lambda s: SCENARIO_ORDER.index(s["scenario_name"]),
        ),
        "key_variables": key_variables,
    }


def calculate_expected_price(scenarios: List[Dict[str, Any]]) -> float:
    expected = 0.0
    for scenario in scenarios:
        midpoint = (scenario["price_low"] + scenario["price_high"]) / 2.0
        expected += midpoint * scenario["probability"]
    return expected


def calculate_upside(expected_price: float, current_price: Optional[float]) -> Optional[float]:
    if current_price is None or current_price == 0:
        return None
    return ((expected_price / current_price) - 1.0) * 100.0


def calculate_overall_confidence(key_variables: List[Dict[str, Any]]) -> Optional[float]:
    if not key_variables:
        return None

    weight_total = sum(item["importance"] for item in key_variables)
    if weight_total <= 0:
        return None

    weighted_confidence = sum(item["confidence"] * item["importance"] for item in key_variables)
    return weighted_confidence / weight_total


def _key_variable_type(item: Dict[str, Any]) -> Optional[str]:
    return item.get("variable_type") or item.get("type")


def _key_variable_driver_category(item: Dict[str, Any]) -> str:
    try:
        return normalize_driver_category(item.get("driver_category"))
    except AnalysisValidationError:
        return DEFAULT_DRIVER_CATEGORY


def calculate_confidence_for_category(
    key_variables: List[Dict[str, Any]],
    driver_category: str,
    variable_type: str,
) -> Optional[float]:
    normalized_category = normalize_driver_category(driver_category)
    filtered = [
        item
        for item in key_variables or []
        if _key_variable_driver_category(item) == normalized_category
        and _key_variable_type(item) == variable_type
    ]
    return calculate_overall_confidence(filtered)


def _confidence_diff(bullish: Optional[float], bearish: Optional[float]) -> Optional[float]:
    if bullish is None or bearish is None:
        return None
    return bullish - bearish


def calculate_confidence_breakdown(key_variables: List[Dict[str, Any]]) -> Dict[str, Optional[float]]:
    core_bullish = calculate_confidence_for_category(key_variables, "Core Driver", "Bullish")
    core_bearish = calculate_confidence_for_category(key_variables, "Core Driver", "Bearish")
    potential_bullish = calculate_confidence_for_category(key_variables, "Potential Driver", "Bullish")
    potential_bearish = calculate_confidence_for_category(key_variables, "Potential Driver", "Bearish")
    bullish_potential_driver_count = sum(
        1
        for item in key_variables or []
        if _key_variable_driver_category(item) == "Potential Driver"
        and _key_variable_type(item) == "Bullish"
    )
    bullish = calculate_overall_confidence([
        item for item in key_variables or [] if _key_variable_type(item) == "Bullish"
    ])
    bearish = calculate_overall_confidence([
        item for item in key_variables or [] if _key_variable_type(item) == "Bearish"
    ])
    return {
        "bullish_confidence": bullish,
        "bearish_confidence": bearish,
        "confidence_diff": _confidence_diff(bullish, bearish),
        "core_bullish_confidence": core_bullish,
        "core_bearish_confidence": core_bearish,
        "core_confidence_diff": _confidence_diff(core_bullish, core_bearish),
        "potential_bullish_confidence": potential_bullish,
        "potential_bearish_confidence": potential_bearish,
        "potential_confidence_diff": _confidence_diff(potential_bullish, potential_bearish),
        "bullish_potential_driver_count": bullish_potential_driver_count,
    }

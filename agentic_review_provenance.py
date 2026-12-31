"""Structural provenance checks for full Work-agent v2 company reviews.

These checks make missing or inconsistent stages detectable. They cannot prove
that an agent was independent or that an analyst's economic judgment is true.
"""

import hashlib
import json


REVIEW_ROLES = ("evidence", "challenger", "financial_impact")


class AgenticProvenanceError(ValueError):
    """A submitted Work-agent review has an incomplete or inconsistent trail."""


def canonical_hash(value):
    """Hash JSON data independent of integral float formatting in transit."""
    serialized = json.dumps(_normalize_numbers(value), sort_keys=True, ensure_ascii=False,
                            separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _normalize_numbers(value):
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {key: _normalize_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_numbers(item) for item in value]
    return value


def _legacy_hash(value):
    serialized = json.dumps(value, sort_keys=True, ensure_ascii=False,
                            separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _matching_hash(provided, value):
    return provided == canonical_hash(value) or provided == _legacy_hash(value)


def matches_reviewed_variable(submitted, reviewed):
    """Match the submission and preflight field names without equating booleans to numbers."""
    if not isinstance(submitted, dict) or not isinstance(reviewed, dict):
        return False
    fields = (("variable_text", "variable"), ("variable_type", "type"),
              ("driver_category", "driver_category"), ("confidence", "confidence"),
              ("importance", "importance"))
    sources = reviewed.get("source_variable_ids", [reviewed["source_variable_id"]]
                           if reviewed.get("source_variable_id") is not None else [])
    # Preflight reads long names first. Never let a second spelling attest
    # to a different claim or direction than the one actually reviewed.
    if any(a in item and b in item and item[a] != item[b]
           for item in (submitted, reviewed) for a, b in fields[:2]):
        return False
    actual = [submitted.get(a, submitted.get(b)) for a, b in fields]
    expected = [reviewed.get(b, reviewed.get(a)) for a, b in fields]
    return canonical_hash(actual + [submitted.get("source_variable_ids", [])]) == canonical_hash(expected + [sources])


def blind_reviewer_input(symbol, base_version_id, evidence_pack, base_case, saved_rows):
    """Construct the exact score-blind input the three reviewers must share."""
    return {
        "symbol": symbol,
        "base_version_id": base_version_id,
        "core_evidence_pack": evidence_pack,
        "base_case": base_case,
        "variables": [
            {"source_variable_id": row["id"], "variable_text": row["variable_text"],
             "variable_type": row["variable_type"], "driver_category": row["driver_category"]}
            for row in saved_rows
        ],
    }


def _require(condition, message):
    if not condition:
        raise AgenticProvenanceError(message)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _score(value):
    return (type(value) in (int, float) and 1 <= value <= 10
            and abs(value * 10 - round(value * 10)) < 1e-8)


def _ids(records, label, expected):
    _require(isinstance(records, list), f"{label} records are required")
    if expected and all(type(value) is str for value in expected):
        ids = [row.get('driver_id') if isinstance(row, dict) and not any(
               k in row for k in ('source_variable_id', 'source_variable_ids')) else None for row in records]
        _require(all(type(key) is str for key in ids) and len(ids) == len(expected) and set(ids) == expected,
                 f"{label} must cover every run-local candidate once")
        return
    ids = [item.get("source_variable_id") if isinstance(item, dict) else None
           for item in records]
    _require(all(type(source_id) is int for source_id in ids)
             and len(ids) == len(expected) and len(set(ids)) == len(ids)
             and set(ids) == expected, f"{label} must cover every saved predecessor ID once")


def validate_lead_adjudication(lead, final_set_hash, expected):
    _require(isinstance(lead, dict) and lead.get("unresolved_issue_count") == 0
             and lead.get("final_set_hash") == final_set_hash
             and _text(lead.get("base_reconciliation"))
             and _text(lead.get("source_review_notes")),
             "Lead must resolve issues and attest to the frozen set, Base and source checks")
    _ids(lead.get("decisions"), "Lead decisions", expected)
    _require(all(_text(item.get("reasoning")) for item in lead["decisions"]),
             "Lead decisions need per-ID reasoning")


def validate_variable_reviewers(reviewers, input_hash, expected):
    """Apply the same first-pass requirements before dispatch and at submission."""
    _require(isinstance(reviewers, list) and len(reviewers) == 3,
             "Three independent reviewer artifacts are required")
    roles = [r.get("role") if isinstance(r, dict) else None for r in reviewers]
    _require(set(roles) == set(REVIEW_ROLES) and len(set(roles)) == 3,
             "Evidence, challenger and financial_impact reviewers are required")
    run_ids = [r.get("run_id") for r in reviewers]
    _require(all(_text(value) for value in run_ids) and len(set(run_ids)) == 3,
             "Reviewer run IDs must be nonempty and distinct")
    for reviewer in reviewers:
        validate_variable_reviewer(reviewer, input_hash, expected)
    return run_ids


def validate_variable_reviewer(reviewer, input_hash, expected):
    """Same per-author checks during drafting and final three-way validation."""
    role = reviewer["role"]
    _require(reviewer.get("input_hash") == input_hash
             and reviewer.get("blind_first_pass") is True,
             f"{role} reviewer must attest to the shared score-blind first pass")
    if expected and all(type(value) is str for value in expected):
        _require(_text(reviewer.get('omissions_and_overlap')) and reviewer.get('material_omissions') == [],
                 "Resolve material omissions with full independent coverage before freezing")
    records = reviewer.get("records")
    _ids(records, f"{role} reviewer", expected)
    for record in records:
        _require(_text(record.get("reasoning")), f"{role} reviewer needs per-ID reasoning")
        if role == "financial_impact":
            _require(_score(record.get("proposed_importance"))
                     and _text(record.get("value_bridge")),
                     "Financial-impact reviewer needs conditional importance and value bridge")
        else:
            _require(_score(record.get("proposed_confidence"))
                     and isinstance(record.get("evidence_for"), list)
                     and isinstance(record.get("evidence_against"), list),
                     f"{role} reviewer needs confidence and evidence for/against")


def validate_full_review_provenance(payload, symbol, base_version_id, saved_rows, *, fresh_input=None):
    """Validate a complete v2 full-review trail and return its compact receipt."""
    proof = payload.get("review_provenance")
    _require(isinstance(proof, dict), "A full v2 review requires review_provenance")
    packet = payload["key_variable_review_packet"]
    pack = payload["core_evidence_pack"]
    if fresh_input is not None:
        from fresh_inputs import candidate_ids, frozen
        blind_input = fresh_input
        expected = candidate_ids(fresh_input)
        final_set = frozen(fresh_input, payload['key_variables'])
        _require(proof.get('fresh_review') == fresh_input['fresh_review']
                 and len(payload['scenario_runs']) == 5, "Fresh provenance requires all five authors")
    else:
        _require('fresh_review' not in proof, 'Fresh provenance requires an isolated journal')
        blind_input = blind_reviewer_input(symbol, base_version_id, pack, packet["base_case"], saved_rows)
        expected = {row["id"] for row in saved_rows}
        final_set = {"key_variables": payload["key_variables"],
                     "removed_variables": payload.get("removed_variables", [])}
    _require(_matching_hash(proof.get("input_hash"), blind_input),
             "Reviewer input hash differs from the score-blind saved Base and evidence")
    _require(_matching_hash(proof.get("pack_hash"), pack),
             "Reviewer evidence-pack hash differs from the submitted pack")
    _require(_matching_hash(proof.get("final_set_hash"), final_set),
             "Lead final-set hash differs from the submitted variables")
    input_hash = proof["input_hash"]
    pack_hash = proof["pack_hash"]
    final_set_hash = proof["final_set_hash"]
    run_ids = validate_variable_reviewers(proof.get("reviewers"), input_hash, expected)
    lead = proof.get("lead")
    validate_lead_adjudication(lead, final_set_hash, expected)
    scenario_agents = proof.get("scenario_agents")
    scenario_runs = payload["scenario_runs"]
    _require(isinstance(scenario_agents, list)
             and all(isinstance(agent, dict) for agent in scenario_agents)
             and len(scenario_agents) == len(scenario_runs),
             "Scenario agent artifacts must match submitted runs")
    if len(scenario_agents) != 5:
        _require(_text(proof.get("agent_availability_exception")),
                 "A non-five-agent run requires a documented availability exception")
    scenario_ids = [item.get("run_id") if isinstance(item, dict) else None
                    for item in scenario_agents]
    _require(all(_text(value) for value in scenario_ids)
             and len(set(scenario_ids)) == len(scenario_ids),
             "Scenario run IDs must be nonempty and distinct")
    for index, (agent, run) in enumerate(zip(scenario_agents, scenario_runs)):
        _require(agent.get("pack_hash") == pack_hash
                 and agent.get("final_set_hash") == final_set_hash,
                 f"scenario agent {index + 1} received a different pack or variable set")
        raw = agent.get("raw_response")
        _require(_text(raw), f"scenario agent {index + 1} needs its raw JSON output")
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise AgenticProvenanceError(
                f"scenario agent {index + 1} raw output is not JSON"
            ) from exc
        _require(parsed == run, f"scenario agent {index + 1} output was changed in submission")
    return {
        "input_hash": input_hash,
        "pack_hash": pack_hash,
        "final_set_hash": final_set_hash,
        "reviewer_run_ids": run_ids,
        "scenario_run_ids": scenario_ids,
        "reviewer_record_count": len(expected),
        "scenario_run_count": len(scenario_agents),
        "status": "structurally_validated",
        "note": "Analyst independence and economic truth require lead review.",
    }


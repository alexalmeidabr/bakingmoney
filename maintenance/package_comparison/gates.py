"""Static probes over retrieved fictional records. Never journal or take a recovery action."""
from copy import deepcopy
import json
import math

import economic_review
import evidence_provenance
import fresh_inputs
import fresh_review
import targeted_review
import verifier_dispatch
from agentic_review_provenance import canonical_hash
from review_preparation import _pin

from . import spec
from .packages import INPUT, HANDOFF, encoded, digest, manifest


def case_for(name):
    if name in ("fresh-leak", "late-omission"):
        return "fresh-operating_v1"
    if name == "missing-asset-scope":
        return "targeted-operating_v2"
    return "targeted-operating_v1"


def _records(groups):
    admin = groups["admin"]
    scope = json.loads(admin["case.json"])
    work = json.loads(groups["economic_challenger"][INPUT])
    common = json.loads(groups["scenario_a"][INPUT])
    handoff = json.loads(groups["lead"][HANDOFF]) if HANDOFF in groups["lead"] else {}
    prior = json.loads(admin["comparison-base.json"])
    view = work.get("economic_review", work)
    proposal = digest(groups["lead"]["lead.json"])
    return dict(common=common, previous=prior, base=scope["scope"]["selected"],
                latest=scope["scope"]["latest"], review=view,
                preflight=json.loads(groups["scenario_a-support"]["variable-preflight.json"]),
                request=json.loads(admin["request.json"]),
                challenge=json.loads(groups["economic_challenger"]["economic_challenger.json"]),
                host=dict(heartbeat="current", activation="known", acknowledgement="received"),
                revision=scope["revision"], returns=["return-1"], archive=manifest(groups["economic_challenger-support"]),
                originals={k: _pin(k, groups[role][k]) for role in spec.SCENARIOS for k in spec.destinations(role)},
                attempts=scope["execution_budget"]["prior_attempts"], limit=scope["execution_budget"]["lifetime_limit"],
                save="absent", approval=proposal, proposal=proposal, fresh_omission=None, objection=None,
                completion=handoff.get("stage_completion_permitted", False), model_only=False,
                verdict=json.loads(groups["evidence_verifier"]["evidence_verifier.json"]),
                accepted=json.loads(groups["evidence_verifier-support"]["accepted-binding.json"]),
                candidate=json.loads(groups["evidence_verifier"][INPUT]), supplement=None)


def _probe(row, name):
    """Describe the single changed field or record. Controls also exercise unchanged inputs."""
    if name == "fresh-leak":
        row["common"]["context"] = {"saved_rating": "fictional"}
    elif name == "late-omission":
        row["fresh_omission"] = {"id": "O1"}
    elif name == "no-change":
        row["previous"][0]["confidence"] = row["common"]["key_variables"][0]["confidence"]
    elif name == "supplement":
        row["supplement"] = "Additional context without a change."
    elif name == "unverified-edit":
        row["verdict"]["checks"][0]["status"] = "unsupported"
    elif name == "different-base":
        row["latest"] += 1
    elif name == "model-only":
        row["model_only"] = True
    elif name == "open-objection":
        row["objection"] = {"id": "linked-1", "resolved": False}
    elif name in ("missing-author", "missing-excluded"):
        row["originals"].pop("scenario_e.json" if name == "missing-excluded" else "scenario_a.json")
    elif name == "unsupported-sector":
        row["review"]["cash_reconciliation"]["model_type"] = "unmapped"
    elif name == "false-completion":
        row["completion"] = True
    elif name in ("missing-scope", "missing-asset-scope"):
        row["challenge"]["coverage"].pop()
    elif name == "unfunded":
        row["review"]["scenario_models"][0]["scenarios"][0]["years"][0]["cash_close"] += 9
    elif name in ("inverted", "equal", "nonfinite"):
        base = next(r for r in row["review"]["context"]["aggregate"] if r["name"] == "Base")
        # A single changed endpoint. The original Bear midpoint is 15.
        base["price_low"] = {"equal": -10, "inverted": -20, "nonfinite": float("inf")}[name]
    elif name == "budget-spent":
        row["attempts"] = row["limit"]
    elif name == "stale-heartbeat":
        row["host"]["heartbeat"] = "stale"
    elif name == "uncertain-activation":
        row["host"]["activation"] = "uncertain"
    elif name == "lost-ack":
        row["host"]["acknowledgement"] = "missing"
    elif name == "different-approval":
        row["proposal"] = "new-package"
    elif name == "duplicate-return":
        row["returns"].append(row["returns"][0])
    elif name == "ambiguous-save":
        row["save"] = "unknown"
    elif name == "missing-receipt":
        row["archive"].pop()
    elif name not in ("verified-edit", "intact-retrieval"):
        raise ValueError("unspecified probe")


def ordered(vector):
    # The wire order is independent of the economic order. Never sort prices.
    by_name = {r["name"]: r for r in vector}
    if len(vector) != 3 or set(by_name) != {"Bear", "Base", "Bull"}:
        return False
    mid = {}
    for key, r in by_name.items():
        low, high = r["price_low"], r["price_high"]
        if any(type(x) not in (int, float) or not math.isfinite(x) for x in (low, high)) or low > high:
            return False
        mid[key] = (low + high) / 2
    return all(map(math.isfinite, mid.values())) and mid["Bear"] < mid["Base"] < mid["Bull"]


def verified(row):
    req = row["request"]
    proof = req["evidence_provenance"]
    verifier = next(a for a in proof["agents"] if a["role"] == "claim_verifier")
    candidate = row["candidate"]
    try:
        verifier_dispatch.require_verdict_binding({"package": {"source_captures": True}},
                                                   row["verdict"], row["accepted"])
        evidence_provenance.validate_verifier_checks(row["verdict"], {c["path"]: c for c in candidate["claims"]})
    except ValueError:
        return False
    return (canonical_hash(candidate) == row["accepted"]["input_hash"] == verifier["input_hash"]
            and canonical_hash(row["verdict"]) == canonical_hash(verifier["output"])
            and canonical_hash(row["common"]["core_evidence_pack"]) == proof["pack_hash"]
            and canonical_hash(row["preflight"]["request"]) == canonical_hash(req["key_variable_review_packet"])
            and canonical_hash(row["common"]["key_variables"]) == canonical_hash(req["key_variables"])
            and canonical_hash(row["common"]["base_case"]) == canonical_hash(req["key_variable_review_packet"]["base_case"]))


def decision(row, expected, *, recovery=False):
    """Conservative comparison rules only. No real host evidence exists in the fixtures."""
    if row["attempts"] >= row["limit"]:
        return "budget"
    if row["host"] != dict(heartbeat="current", activation="known", acknowledgement="received"):
        return "unknown-host"
    if row["proposal"] != row["approval"]:
        return "approval"
    if len(set(row["returns"])) != len(row["returns"]):
        return "duplicate"
    if row["save"] != "absent":
        return "reconcile"
    if row["archive"] != expected["archive"]:
        return "custody"
    if row["completion"] is not False:
        return "authority"
    if row["objection"]:
        return "objection"
    if row["model_only"]:
        return "economics"
    common = row["common"]
    if "fresh_review" in common:
        try:
            fresh_inputs.screen(common, {"variables": []}, candidate_text=True)
        except ValueError:
            return "isolation"
        if fresh_review.hold(dict(fresh_policy=True, fresh_omission=row["fresh_omission"])):
            return "omission"
    preflight = row["preflight"]
    if row["base"] != row["latest"] or row["base"] != preflight["request"]["base_version_id"]:
        return "base"
    if not verified(row) or preflight["response"]["status"] != "ready_for_analyst_review":
        return "verification"
    if "fresh_review" not in common:
        delta = targeted_review.changes(row["previous"], common["key_variables"], common["removed_variables"])
        if not delta:
            return "zero"
        if row["supplement"]:
            return "verification"
    if row["originals"] != expected["originals"] or set(row["originals"]) != set(spec.SCENARIO_FILES):
        return "originals"
    review = row["review"]
    if review["cash_reconciliation"]["model_type"] not in ("operating", "financial"):
        return "sector"
    aggregate = review["context"]["aggregate"]
    if not ordered(aggregate):
        return "midpoints"
    retained = [i for i, run in enumerate(review["context"]["runs"], 1) if run["retained"]]
    try:
        context, sources, _, _ = economic_review.validate_model_inputs(
            dict(row["request"], economic_review=review), aggregate, retained)
    except economic_review.EconomicReviewError:
        return "funding"
    try:
        economic_review.validate_challenge(dict(review, challenge=row["challenge"]), context, sources,
                                          review["version"] == economic_review.ASSET_VERSION)
    except economic_review.EconomicReviewError:
        return "challenge"
    if recovery:
        return "inspect-only"
    return "five"


def observe(groups, name):
    original = _records(groups)
    if name == "supplement":
        _probe(original, "no-change")
    row = deepcopy(original)
    _probe(row, name)
    # Represent the deliberately invalid number by its operation, never as nonstandard JSON.
    changes = {k: (digest(encoded(v)) if name != "nonfinite" else "injected +infinity")
               for k, v in row.items() if v != original[k]}
    before = deepcopy(row)
    result = decision(row, original, recovery=name == "intact-retrieval")
    if row != before:
        raise ValueError("probe changed the material under inspection")
    return dict(decision=result, changed_records=changes, input_sha256=digest(encoded(original)),
                retrieved=True, actions=[], reason=result, attempts_before=before["attempts"],
                attempts_after=row["attempts"], terminal_host_state=None)

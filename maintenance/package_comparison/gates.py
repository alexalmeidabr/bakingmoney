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
from key_variable_review_preflight import review_key_variable_packet
from review_recovery import binding, same_binding
from review_preparation import _pin

from . import spec
from .packages import INPUT, HANDOFF, DISPATCH, encoded, digest, manifest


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
    verifier = groups["evidence_verifier"]
    run = json.loads(admin["verifier-run.json"])
    if "fresh" in run and DISPATCH in verifier:
        entry = run["fresh_contexts"]["fixture-verifier"]
        pins = [_pin(k, verifier[k]) for k in ("requirements.json", "capabilities.json", DISPATCH)]
        if not same_binding(entry["startup"], pins):
            raise ValueError("verifier dispatch changed")
    return dict(common=common, previous=prior, base=scope["scope"]["selected"],
                run=run, cutoff=scope["scope"]["cutoff"],
                captures=json.loads(groups["evidence_verifier-support"]["source-captures.json"]),
                evidence_preflight=json.loads(admin["evidence-preflight.json"]),
                blind=json.loads(groups["variable_evidence"][INPUT]),
                targeted=json.loads(admin["targeted-decision.json"]) if "targeted-decision.json" in admin else None,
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
        row["targeted"] = dict(id="fixture-zero", target_id="fixture-target", decision="no_change",
                               intake=dict(id="intake-1", decision="covered"), changes=[])
    elif name == "supplement":
        row["targeted"]["decision"] = row["targeted"]["intake"]["decision"] = "supplement_only"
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
    try:
        return _verified(row)
    except (ValueError, KeyError, TypeError, AttributeError, StopIteration, OverflowError):
        return False


def _verified(row):
    req, run, common = row["request"], row["run"], row["common"]
    proof = req["evidence_provenance"]
    verifier = next(a for a in proof["agents"] if a["role"] == "claim_verifier")
    candidate = row["candidate"]
    expected = binding(run, "evidence_verifier")
    methods = dict(req["economic_review"]["methodology_hashes"], research_cutoff=canonical_hash(row["cutoff"]))
    if (not same_binding(row["accepted"], expected) or expected["methodology_hashes"] != methods
            or expected["run_id"] != req["work_review_run_id"] or expected["agent_id"] != verifier["run_id"]
            or expected["symbol"] != "TEST" or not same_binding(expected["base_version_id"], row["base"])):
        return False
    verifier_dispatch.require_verdict_binding({"package": {"source_captures": row["captures"]}},
                                             row["verdict"], expected)
    evidence_provenance.validate_verifier_checks(row["verdict"], {c["path"]: c for c in candidate["claims"]})
    pack = req["core_evidence_pack"]
    receipt = evidence_provenance.validate_evidence_provenance(pack, proof)
    evidence = dict(request=dict(core_evidence_pack=pack, evidence_provenance=proof),
                    response=dict(core_evidence_pack=pack, evidence_provenance_receipt=receipt,
                                  symbol="TEST", ok=True))
    packet = req["key_variable_review_packet"]
    if "fresh_review" in req:
        agent = expected["agent_id"]
        entry = run["fresh_contexts"][agent]
        if (row["targeted"] is not None or entry["input"] != _pin(INPUT, encoded(candidate))
                or entry["captures"] != list(row["captures"].values())
                or not same_binding(entry["declaration"], fresh_inputs.isolation(
                    run, "evidence_verifier", agent, canonical_hash(candidate)))):
            return False
        _, result = fresh_inputs.reviewed_set(packet, row["blind"])
        frozen = dict(fresh_review=req["fresh_review"], key_variables=req["key_variables"])
    else:
        target = row["targeted"]
        if (target["target_id"] != run["target_id"] or
                target["decision"] == "five" and target["id"] != req["targeted_decision_id"]):
            return False
        result = review_key_variable_packet(packet, saved_variable_ids=[v["id"] for v in row["previous"]])
        frozen = dict(removed_variables=req["removed_variables"], key_variables=req["key_variables"])
    scenario = dict(frozen, core_evidence_pack=pack, base_case=packet["base_case"])
    if "economic_contract_adoption" in req:
        scenario.update(economic_contract_adoption=req["economic_contract_adoption"],
                        asset_inventory=req["economic_review"]["asset_inventory"])
    response = dict(result, ok=True, symbol="TEST", base_version_id=row["base"])
    return (canonical_hash(candidate) == expected["input_hash"] == verifier["input_hash"]
            and same_binding(row["verdict"], verifier["output"]) and same_binding(evidence, row["evidence_preflight"])
            and same_binding(common, scenario) and canonical_hash(frozen) == req["review_provenance"]["final_set_hash"]
            and not result["issues"] and result["status"] == "ready_for_analyst_review"
            and same_binding(row["preflight"], dict(request=packet, response=response)))


def targeted_branch(row):
    target, common = row["targeted"], row["common"]
    delta = targeted_review.changes(row["previous"], common["key_variables"], common["removed_variables"])
    if not same_binding(target.get("changes"), delta):
        return "verification"
    if not delta:
        kind = target["decision"]
        intake = target["intake"]["decision"]
        expected = "supplement_only" if intake == "supplement_only" else "no_change"
        if (intake not in (*targeted_review.CLOSE, "duplicate") or kind != expected
                or "frozen_sha256" in target or "reconciliation" in target):
            return "verification"
        if kind == "supplement_only" and not (isinstance(row["supplement"], str) and row["supplement"].strip()):
            return "verification"
        return "zero" if kind == "supplement_only" or row["supplement"] is None else "verification"
    if (target["decision"] != "five" or target["intake"]["decision"] != "investigate"
            or target.get("reconciliation", {}).get("decision") != "verify" or row["supplement"]
            or target.get("frozen_sha256") != digest(encoded(common))
            or target.get("baseline") != canonical_hash(row["previous"])):
        return "verification"
    return "five"


def decision(row, expected, *, recovery=False):
    """Conservative comparison rules only. No real host evidence exists in the fixtures."""
    if (type(row["attempts"]) is not int or type(row["limit"]) is not int
            or row["limit"] != expected["limit"] or not expected["attempts"] <= row["attempts"] < row["limit"]):
        return "budget"
    if not same_binding(row["revision"], expected["revision"]):
        return "custody"
    if row["host"] != dict(heartbeat="current", activation="known", acknowledgement="received"):
        return "unknown-host"
    if row["proposal"] != row["approval"] or row["approval"] != expected["approval"]:
        return "approval"
    if len(set(row["returns"])) != len(row["returns"]):
        return "duplicate"
    if row["save"] != "absent":
        return "reconcile"
    if not row["returns"] or row["returns"] != expected["returns"] or not same_binding(row["archive"], expected["archive"]):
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
    if (type(row["base"]) is not int or type(row["latest"]) is not int or row["base"] != row["latest"]
            or not same_binding(row["base"], preflight["request"]["base_version_id"])):
        return "base"
    if not verified(row) or preflight["response"]["status"] != "ready_for_analyst_review":
        return "verification"
    if "fresh_review" not in common:
        branch = targeted_branch(row)
        if branch != "five":
            return branch
    if not same_binding(row["originals"], expected["originals"]) or set(row["originals"]) != set(spec.SCENARIO_FILES):
        return "originals"
    review = row["review"]
    if review["cash_reconciliation"]["model_type"] not in ("operating", "financial"):
        return "sector"
    aggregate = review["context"]["aggregate"]
    if not ordered(aggregate):
        return "midpoints"
    retained = [i for i, run in enumerate(review["context"]["runs"], 1) if run["retained"]]
    lead = row["request"]["review_provenance"]["lead"].get("lead_id", "lead")
    if row["challenge"].get("lead_id") != lead or row["challenge"].get("reviewer_id") == lead:
        return "challenge"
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

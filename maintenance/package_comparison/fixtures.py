"""Reference-only fictional originals. Never import the reconstruction or guide code here."""
from dataclasses import dataclass
import json

import agentic_review_provenance as provenance
from agentic_review_provenance import canonical_hash as bind
import economic_review as economics
import evidence_provenance as evidence
import fresh_inputs
from review_recovery import binding
from fresh_validation import audit_input
from key_variable_review_preflight import review_key_variable_packet
from key_variable_scoring_preview import FIVE_YEAR_OUTCOME_V2
from maintenance.economic_pair import reference
from review_drafts import VARIABLE_ROLES, check_scenario
from review_preparation import _pin
from subscription_research_checks import companion
import targeted_review
import verifier_dispatch

from . import spec
from .plans import INPUT, encoded, fresh_dispatch


@dataclass(frozen=True)
class Role:
    raw: bytes
    support: dict
    outputs: dict


@dataclass(frozen=True)
class Originals:
    parents: dict
    pair: dict
    roles: dict
    private: dict


def _evidence(req, roles, case, private):
    sources = req["evidence_provenance"]["source_manifest"]
    pack = req["core_evidence_pack"]
    pack["reporting_context"].update(latest_reporting_period="Q3 2026", latest_release_date="2026-11-25")
    pack.update(guidance_and_outlook=["Outlook unchanged."], segment_and_operating_facts=["One segment."],
                cash_flow_and_balance_sheet=["Cash flows are uncertain."],
                capital_structure_and_dilution=["Ten million diluted shares."],
                material_recent_developments=["No new products."], valuation_context=["Currency is USD."],
                sources=[dict(title=s["source_id"], date=s["published_on"], source_type=s["source_type"],
                              url=s["url"]) for s in sources])
    claims = [dict(path=p, text=t, kind="reported_fact", period="Q3 2026", units="as stated",
                   anchors=[dict(source_id="notes" if "capital" in p else "results",
                                 location="Synthetic disclosures", source_detail=t)])
              for p, t in evidence.pack_claims(pack).items()]
    captures = {}
    econ = req["economic_review"]
    for s in sources:
        key = s["source_id"]
        lines = [c["text"] for c in claims if c["anchors"][0]["source_id"] == key]
        if key == "results":
            lines.extend(json.dumps(econ[n]) for n in ("growth_trajectory", "cash_reconciliation"))
        elif "asset_inventory" in econ:
            lines.append(json.dumps(econ["asset_inventory"]))
        text = "\n".join(["Synthetic disclosures", *lines, "Qualification. Demand can fall."])
        captures[f"source-{key}.json"] = encoded(dict(source_id=key, document_id=s["document_id"],
                                                     url=s["url"], text=text))

    seed = evidence.evidence_research_input(pack, sources)
    assembler = dict(draft_pack=pack, draft_claims=claims, findings=[])
    audit = dict(coverage=[dict(topic=t, status="reviewed", detail="Fictional scope.",
                                source_ids=["results", "notes"]) for t in sorted(evidence.COVERAGE_TOPICS)],
                 findings=[])
    candidate = evidence.evidence_verifier_input(seed, pack, claims, assembler, audit, sources)
    readiness = evidence.validate_evidence_candidate(candidate)
    methods = econ["methodology_hashes"]
    run = dict(input_hashes=methods, stages=dict(evidence_assembler=dict(input_hash=bind(seed))))
    cited = verifier_dispatch.captures(run, candidate, [_pin(k, v) for k, v in captures.items()],
                                       lambda pin: captures[pin["path"]], set())
    agent = "fixture-verifier"
    run.update(id=req["work_review_run_id"], symbol="TEST", base_version_id=1,
               input_hashes=dict(methods, research_cutoff=bind(reference.CUTOFF)))
    run["stages"]["evidence_verifier"] = dict(attempt=1, lease_id="fixture-only", agent_id=agent,
                                              input_hash=bind(candidate))
    if "fresh_review" in req:
        run.update(fresh=dict(cutoff=reference.CUTOFF), fresh_id=req["fresh_review"]["fresh_id"])
        entry = dict(input=_pin(INPUT, encoded(candidate)),
                     declaration=fresh_inputs.isolation(run, "evidence_verifier", agent, bind(candidate)),
                     captures=list(cited.values()),
                     startup=fresh_dispatch(case, run["id"], encoded(candidate), bind(candidate)))
        run["fresh_contexts"] = {agent: entry}
    else:
        run.update(targeted=dict(cutoff=reference.CUTOFF), target_id="fixture-target")
    private["verifier-run.json"] = encoded(run)
    identity = binding(run, "evidence_verifier")
    verdict = dict(binding=identity, findings=[], checks=[
        dict(path=c["path"], status="supported", detail="Synthetic structural example.") for c in claims])
    verifier_dispatch.require_verdict_binding(dict(package=dict(source_captures=cited)), verdict, identity)
    evidence.validate_verifier_checks(verdict, {c["path"]: c for c in claims})
    proof = req["evidence_provenance"]
    proof.update(pack_hash=bind(pack), research_source_ids=[s["source_id"] for s in sources], claims=claims,
                 agents=[dict(role=role, run_id=agent_id, input_hash=bind(seed),
                              independent_first_pass=True, output=obj)
                         for role, agent_id, obj in (("assembler", "evidence-assembler", assembler),
                                                     ("omission_auditor", "omission-auditor", audit))],
                 lead=dict(pack_hash=bind(pack), unresolved_material_count=0, resolutions=[], gaps=[]))
    proof["agents"].append(dict(role="claim_verifier", run_id=identity["agent_id"],
                                input_hash=identity["input_hash"], output=verdict))
    receipt = evidence.validate_evidence_provenance(pack, proof)
    private["evidence-preflight.json"] = encoded(dict(
        request=dict(core_evidence_pack=pack, evidence_provenance=proof),
        response=dict(ok=True, symbol="TEST", core_evidence_pack=pack, evidence_provenance_receipt=receipt)))

    history = dict(symbol="TEST", as_of=seed["as_of"], status="complete",
                   limitations="Fictional periods only. Companion arithmetic is independent of sector valuation.")
    growth = dict(history, rows=[dict(period=p["period_end"], metric=m, basis="reported",
                                      value=v["value"], units=v["units"], source_id="results",
                                      location="Synthetic disclosures")
                                 for p in econ["growth_trajectory"]["periods"]
                                 for m, v in p["metrics"].items()])
    cash = econ["cash_reconciliation"]
    financial = cash["model_type"] == "financial"
    # The paired history shape carries a separate synthetic cash illustration.
    # Retain the financial capital bridge verbatim and use it for valuation.
    flow = dict(history, economic_basis=cash, rows=[dict(
        period=cash["period"], units="USD million", source_id="results", location="Synthetic disclosures",
        operating_cash_flow=100 if financial else 50, investment=60 if financial else 20,
        unadjusted_fcf=40 if financial else 30, adjusted_fcf=30,
        adjustments=[dict(amount=-10, reason="Other owner costs")] if financial else [],
        owner_cash=30, owner_cash_basis="Capital retained and net awards" if financial else "After capex")])
    history_files = {"growth_trajectory.json": growth, "cash_reconciliation.json": flow}
    for path, obj in history_files.items():
        companion(path, obj, seed)
    roles["evidence_assembler"] = Role(encoded(seed), captures, {
        "evidence_assembler.json": encoded(assembler), **{k: encoded(v) for k, v in history_files.items()}})
    roles["omission_auditor"] = Role(encoded(seed), captures, {"omission_auditor.json": encoded(audit)})
    support = {**captures, **roles["evidence_assembler"].outputs, **roles["omission_auditor"].outputs,
               "candidate-readiness.json": encoded(readiness), "accepted-binding.json": encoded(identity),
               "source-captures.json": encoded(cited)}
    roles["evidence_verifier"] = Role(encoded(candidate), support, {"evidence_verifier.json": encoded(verdict)})
    return {**captures, "source-manifest.json": encoded(sources), "claims.json": encoded(claims),
            **{k: encoded(v) for k, v in history_files.items()}}


def _variables(req, roles, support):
    econ = req["economic_review"]
    marker = req.get("fresh_review")
    packet = req["key_variable_review_packet"]
    base, rows = packet["base_case"], req["key_variables"]
    anchor = next(m for m in econ["scenario_models"] if m["run_id"] == econ["base_anchor_run_id"])
    path = next(p for p in anchor["scenarios"] if p["name"] == "Base")
    base.update(business_model="Fictional single service", business_summary="Synthetic sales and costs",
                capital_requirements="Funded from continuing operations", growth_trajectory=econ["growth_trajectory"],
                cash_reconciliation=econ["cash_reconciliation"], annual_base=[
                    dict(year=i, revenue=y["revenue"], owner_cash=y["owner_cash"],
                         diluted_shares=y["shares_close"], funding="Synthetic internal cash generation")
                    for i, y in enumerate(path["years"], 1)])
    pack = req["core_evidence_pack"]
    final = dict(key_variables=rows)
    if marker:
        final["fresh_review"] = packet["fresh_review"] = marker
        blind = dict(fresh_review=marker, symbol="TEST", base_version_id=1, core_evidence_pack=pack,
                     base_case=base, variables=[dict(driver_id=r["driver_id"], variable_text=r["variable_text"],
                         variable_type=r["variable_type"], driver_category=r["driver_category"],
                         source_ids=["results"]) for r in rows])
        fresh_inputs.candidates(dict(fresh_id=marker["fresh_id"], symbol="TEST", base_version_id=1,
                                    fresh=dict(cutoff=reference.CUTOFF), economic_contract="asset_inventory" in econ),
                                blind, {"variables": []}, req["evidence_provenance"]["source_manifest"])
    else:
        final["removed_variables"] = packet["removed_variables"] = []
        for r in rows:
            r["justification"] = "One-to-one fictional outcome after evidence comparison."
        prior = [dict(r, id=i) for i, r in enumerate(rows, 1)]
        prior[0]["confidence"] = 4
        blind = provenance.blind_reviewer_input("TEST", 1, pack, base, prior)
    packet.update(symbol="TEST", base_version_id=1, work_review_run_id=req["work_review_run_id"],
                  methodology_version=FIVE_YEAR_OUTCOME_V2, key_variables=[dict(r, review=dict(
                      economic_effect_keys=[f"effect_{i}"], base_comparisons=[],
                      qualitative_base_difference=f"Incremental product {i} absent from Base.",
                      base_relative_valuation="above", outcome_test=f"Product {i} achieves positive cash flow.",
                      confidence_reasoning="Synthetic demand and competitive risk offset.",
                      neutral_basis="balanced", value_bridge="Extra owner cash per diluted share.",
                      funding_and_dilution="Use existing cash with fixed share count."))
                      for i, r in enumerate(rows, 1)])
    if marker:
        _, result = fresh_inputs.reviewed_set(packet, blind)
    else:
        result = review_key_variable_packet(packet, saved_variable_ids=[r["id"] for r in prior])
    if result["issues"] or result["status"] != "ready_for_analyst_review":
        raise ValueError(result["issues"])
    field = "driver_id" if marker else "source_variable_id"
    ids = [{field: r[field]} for r in blind["variables"]]
    expected = {i[field] for i in ids}
    reviewers = []
    for role, wire in VARIABLE_ROLES.items():
        records = []
        for identifier, original in zip(ids, blind["variables"], strict=True):
            record = dict(identifier, reasoning="Illustrative five-year balance for " + wire,
                          evidence_for=[dict(date=pack["as_of"], source_id="results")],
                          evidence_against=[dict(date=pack["as_of"], source_id="notes")])
            if not marker:
                record.update(variable=original["variable_text"], type=original["variable_type"],
                              driver_category=original["driver_category"], rubric_version=FIVE_YEAR_OUTCOME_V2,
                              classification_or_wording_issue="None", overlap_or_missing_driver="None",
                              uncertainty="Demand sensitivity", change_cause="Fictional disclosure")
            if role == "variable_impact":
                record.update(proposed_importance=6, value_bridge="Extra owner cash per diluted share.")
            else:
                record.update(proposed_confidence=5)
            records.append(record)
        reviewer = dict(role=wire, run_id="fictional-" + role, input_hash=bind(blind),
                        blind_first_pass=True, records=records)
        if marker:
            reviewer.update(omissions_and_overlap="No fictional overlap.", material_omissions=[])
        reviewers.append(reviewer)
        roles[role] = Role(encoded(blind), support, {role + ".json": encoded(reviewer)})
    provenance.validate_variable_reviewers(reviewers, bind(blind), expected)
    lead_input = dict(blind, reviewers=reviewers)
    lead = dict(base_reconciliation="Matches the fictional annual Base.",
                source_review_notes="Both complete fictional disclosures retained.", unresolved_issue_count=0,
                final_set_hash=bind(final), decisions=[dict(i, reasoning="Retain after comparison.",
                    **({"disposition": "freeze"} if marker else {})) for i in ids])
    if marker:
        lead.update(lead_id="fixture-lead", input_hash=bind(lead_input), omissions_and_overlap="None identified.")
        output = dict(lead=lead, key_variables=rows)
    else:
        output = dict(final, **lead) if "asset_inventory" in econ else dict(final, lead=lead)
    provenance.validate_lead_adjudication(lead, bind(final), expected)
    roles["lead"] = Role(encoded(lead_input), {**support, **{k: v for r in spec.VARIABLES
                          for k, v in roles[r].outputs.items()}}, {"lead.json": encoded(output)})
    proof = req["review_provenance"]
    proof.update(input_hash=bind(blind), pack_hash=bind(pack), final_set_hash=bind(final),
                 reviewers=reviewers, lead=lead)
    if marker:
        proof["fresh_review"] = marker
    req.update(mode="new_version", score_methodology=FIVE_YEAR_OUTCOME_V2,
               business_model=base["business_model"], business_summary=base["business_summary"])
    common = dict(final, core_evidence_pack=pack, base_case=base)
    if "asset_inventory" in econ:
        common.update(asset_inventory=econ["asset_inventory"],
                      economic_contract_adoption=req["economic_contract_adoption"])
    response = dict(ok=True, symbol="TEST", base_version_id=1, **result)
    return common, encoded(dict(request=packet, response=response)), [] if marker else prior


def validate_proof(req, roles, prior, draft):
    """Cross-check identities across the original files, independently of A/B equality."""
    proof = req["review_provenance"]
    fresh = "fresh_review" in req
    blind = json.loads(roles["variable_evidence"].raw)
    lead = json.loads(roles["lead"].outputs["lead.json"])
    if (draft["lead_id"] != lead.get("lead", lead).get("lead_id", "lead")
            or draft["reviewer_id"] == draft["lead_id"]):
        raise ValueError("challenger must be distinct and name the adjudicating lead")
    if fresh:
        fresh_inputs.screen(req, {"variables": []}, candidate_text=True)
    elif not targeted_review.changes(prior, req["key_variables"], req["removed_variables"]):
        raise ValueError("formal targeted example requires a surviving edit")
    evidence.validate_evidence_provenance(req["core_evidence_pack"], req["evidence_provenance"])
    provenance.validate_full_review_provenance(req, "TEST", 1, prior, fresh_input=blind if fresh else None)
    for role, agent in zip(spec.SCENARIOS, proof["scenario_agents"], strict=True):
        if agent["raw_response"].encode() != roles[role].outputs[role + ".json"]:
            raise ValueError("altered original response")


def originals(case):
    if case not in spec.CASES:
        raise ValueError("unapproved fixture")
    name = case.replace("targeted", "wrapper").replace("_", "-")
    parents, pair, draft = reference.example(name)
    if {k: _pin(k, v) for k, v in {**parents, **pair}.items()} != reference.pins()[name]:
        raise ValueError("changed economic seed")
    scope, req = (json.loads(parents[k]) for k in ("assignment.json", "request.json"))
    roles = {}
    private = {}
    support = _evidence(req, roles, case, private)
    common, preflight, prior = _variables(req, roles, support)
    private["comparison-base.json"] = encoded(prior)
    if prior:
        req["targeted_decision_id"] = "fixture-five"
        private["targeted-decision.json"] = encoded(dict(
            id=req["targeted_decision_id"], target_id="fixture-target", decision="five",
            intake=dict(id="intake-1", decision="investigate"),
            reconciliation=dict(id="reconciliation-1", decision="verify"),
            frozen_sha256=_pin(INPUT, encoded(common))["sha256"],
            baseline=bind(prior), changes=targeted_review.changes(prior, common["key_variables"], [])))
    support = {**support, "variable-preflight.json": preflight}
    econ = req["economic_review"]
    for role, record, model in zip(spec.SCENARIOS, req["scenario_runs"], econ["scenario_models"], strict=True):
        check_scenario(record, model, {"agent_id": role.replace("_", "-"), "symbol": "TEST"}, common)
        note = dict(assumptions=record["assumptions"], limitations="Synthetic only",
                    rationales=[r for r in econ["forecast_rationales"] if r["run_id"] == model["run_id"]],
                    stresses=[r for r in econ["downside_tests"] if r["run_id"] == model["run_id"]])
        roles[role] = Role(encoded(common), support, {
            role + ".json": encoded(record), role + "_financials.json": encoded(model),
            role + ".md": b"# Fictional rationale and limitations\n\n" + encoded(note)})

    proof = req["review_provenance"]
    for role, agent in zip(spec.SCENARIOS, proof["scenario_agents"], strict=True):
        agent.update(pack_hash=proof["pack_hash"], final_set_hash=proof["final_set_hash"],
                     raw_response=roles[role].outputs[role + ".json"].decode())
    if "fresh_review" in req:
        draft["lead_id"] = "fixture-lead"
    validate_proof(req, roles, prior, draft)
    # Rebind the expanded package. The 2C.1 files themselves remain immutable.
    aggregate = req["scenario_runs"][0]["scenarios"]
    context = economics.review_context(req, aggregate, scope["retained"])
    response = dict(json.loads(parents["response.json"]), economic_review_context=context)
    before = dict(econ, context=context)
    work = (audit_input(req, context) if "fresh_review" in req else
            dict(economic_review=before, source_manifest=req["evidence_provenance"]["source_manifest"]))
    challenge = work if "fresh_review" in req else before
    draft["input_hash"] = economics.challenge_input_hash(challenge)
    scope.update(challenge_hash=draft["input_hash"], input_hash=bind(work))
    economics.validate_economic_review(dict(req, economic_review=dict(challenge, challenge=draft)),
                                       aggregate, scope["retained"])
    parents = dict(zip(("assignment.json", "request.json", "response.json"),
                       map(encoded, (scope, req, response)), strict=True))
    pair = {"economic-before.json": encoded(before), "challenge-work.json": encoded(work)}
    roles["economic_challenger"] = Role(pair["challenge-work.json"], {
        **support, "economic-before.json": pair["economic-before.json"], "frozen-input.json": encoded(common),
        "settings.json": encoded(scope["settings"]), "reconciliation.json": encoded(req["final_base_reconciliation"]),
        **{k: v for r in spec.SCENARIOS for k, v in roles[r].outputs.items()}},
        {"economic_challenger.json": encoded(draft)})
    return Originals(parents, pair, roles, private)

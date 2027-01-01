"""Shared role copy and logical records. No case-specific values or inputs."""

BOUNDARY = dict(
    required_reading="Follow stock:48-63 in full. Read complete applicable methods and contracts, "
                     "then the role-specific sections in order. Never shorten required reading.",
    optional="Independent discovery remains open beyond the inventory. Preserve authorized extras "
             "separately. Never substitute excerpts, old findings or private checks for originals.",
    exclusions="Exclude peer drafts, hidden metadata, unapproved attachments, old scores, targets, "
               "ratings, recommendations, private feedback and administrative records. Check names "
               "and nested content. Only expressly required completed originals cross stages.",
    stop="Hold missing, stale or conflicting inputs, uncertain isolation, unsupported economics or "
         "open objections. Preserve originals, dissent and linked holds for independent recheck.")
CHECK_LIMIT = "eligible own draft only within remaining budget, no extra execution or erasure of objections"
CONDITIONS = {
    "fresh": "Require explicit fresh adoption, new isolated thread and no inherited context, "
             "prior files, memory or comparison before seal.",
    "targeted": "Require adopted supervised read-only route, separate intake and formal verification. "
                "Scenarios only after a surviving edit on the same Base.",
    "assets": " Require exact approved operating v2 policy, capability, adoption marker, manifest "
              "and inventory before affected work and before fresh discovery.",
}
FOCUS = {
    "evidence_assembler": ("CE", "20", "What do the dated sources establish about growth, cash, "
                           "capital, commitments, uncertainty and adverse evidence?"),
    "omission_auditor": ("CE", "21", "Which periods, balances, footnotes or contrary disclosures "
                         "are missing across the eight topics? Search independently."),
    "evidence_verifier": ("CE", "23 97 59 24 25", "Does each claim survive reopening the underlying "
                          "sources, checking qualifications and recomputing derivations?"),
    "variable_evidence": ("CK", "26", "How strongly does the evidence support each entire outcome?"),
    "variable_challenger": ("CK", "27", "Which assumptions, asymmetric tests, missing drivers, overlap "
                            "or problems with neutrality change independent confidence?"),
    "variable_impact": ("CKF", "28", "What is the conditional per-share impact after dependencies, "
                        "funding and dilution, separate from probability?"),
    "lead": ("CKF", "29 65", "After all three originals, which exact claims survive? Resolve or hold "
             "each objection with reasons. Never average. Freeze once for separate formal preflight."),
    **{f"scenario_{s}": ("CSFK", "33 58 34 63 84 64 85",
                         "What independent Bear, Base and Bull paths follow from the evidence? Test "
                         "the common Base, explain departures and keep scores frozen. Never retune.")
       for s in "abcde"},
    "economic_challenger": ("CSF", "39 40 65 88", "Do the actual aggregate and every original, including "
                             "exclusions, withstand source, funding, stress and concentration checks?"),
}


def supporting(role):
    common = ["Separate cutoff, complete role input and output contracts, approved handoffs, source "
              "manifest, full originals and all authorized cited captures with contrary qualifications.",
              "Retain every active policy, objection, declared file and permitted note in original order."]
    if role == "evidence_verifier":
        common.append("Structural readiness, both discovery originals, exact accepted binding and complete "
                      "source_captures once per cited ID after continuation and correction adoption.")
    if role in ("evidence_assembler", "omission_auditor"):
        common.append("Independently preserve newly discovered sources with precise locations and contrary "
                      "facts. The ordered initial source inventory remains intact.")
    if role == "evidence_assembler":
        common.append("This fixture selects the optional paired-research history companions. Keep them "
                      "separate from sector economics. Never impose an industrial cash measure on a "
                      "financial institution. Hold if the chosen history contract cannot be supported.")
    if role.startswith("variable_") or role == "lead":
        common.append("One preflighted evidence pack, identical blind candidate packet, dated annual Base, "
                      "funding, history and source access. Retain every omission and overlap.")
    if role == "lead":
        common.append("Ordered originals from evidence, challenger and financial impact, with authorized "
                      "follow-ups only. Keep a reason for every field change and dissent.")
    if role.startswith("scenario_"):
        common.append("Identical preflighted frozen set, Base, units, evidence and complete dependencies "
                      "for all five authors. Preserve rationale, measurements, limitations and stress material.")
    if role == "economic_challenger":
        common.append("During validation only. All five originals, models, companion files and notes including "
                      "excluded cases, frozen variables, preflight, manifest, history, reconciliations, "
                      "stresses, rationales, actual settings, prices, probabilities and aggregate. "
                      "Preserve independent findings before separate lead adjudication.")
    return common


def separate_records(role):
    if role in ("evidence_assembler", "omission_auditor"):
        return {
            "discovery": dict(authority="pack:62-74", count="all newly located sources from this author",
                              destination="existing plan-governed structured return, no invented key",
                              text="source_id document_id url source_type status",
                              dates="published_on checked_on, ISO dates", boolean="primary",
                              detail="preserve every period, unit, passage location, limitation and contrary fact"),
        }
    if not (role.startswith("scenario_") or role == "economic_challenger"):
        return {}
    # Logical records under economic_review. Do not extend an author's JSON or companion.
    return {
        "forecast_rationales": dict(authority="econ:226-231", count="all required metrics for every run",
                                    text="run_id metric mechanism timing funding contrary_evidence falsifier",
                                    citations="source_ids, accessible ID array"),
        "downside_tests": dict(authority="econ:232-246", count="both kinds per run on deterioration. "
                               "Explain any permitted empty list.",
                               text="run_id kind interpretation", kinds="persistent_weakness delayed_recovery",
                               prices="price_low price_high, finite per traded unit. Diagnostic zero only.",
                               financial_model="Same opening, sector and adopted ledger, one five-year "
                               "Bear path. Test first-year delay and terminal weakness against Base."),
    }

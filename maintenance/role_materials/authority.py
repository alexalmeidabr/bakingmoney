"""Administrative trace to the existing reviewed sources. Never a role input."""
from pathlib import Path

import review_releases
from work_review_preflight import capabilities
from work_supervisor import supporting_digest
from maintenance.work_reference import inventory as ref
from maintenance.work_reference.build import READING

BASELINE = "39984ffbbf10976bc6def8513bd4d252db233930"
WORKSTREAMS = {
    "Stock index": ("CO", "stock agents project fresh"),
    "Shared methodology": ("C", "common lessons rating linear"),
    "Core evidence": ("E", "pack verify fix"),
    "Key variables": ("K", "vars proof check draft"),
    "Five-year scenarios": ("S", "models"),
    "Operations": ("O", "ops cont prep recover super host archive replace batch infra runtime perf "
                   "recon metrics graph manual cli concurrency inputs transfer corrector orchestrator"),
    "Financial and API": ("FO", "start econ assets tech api mcp bridge"),
    "Triggers": ("T", "challenge target news feed pilot"),
    "Source adoption": ("OC", "release migration"),
}

# Pointers into the duty index. Keep coordinator-only activities outside DISPATCH_ROLES.
TASKS = {
    "admission": ("O", "01 02 03 07 83 90", "Authority, selected/latest Base, settings, ten pins and adoptions"),
    "coordination": ("O", "06 43 69 71 08 09 44 98 72 73 53", "Queue, leases, capacity, private originals and "
                     "receipts. Keep stored drafts separate from private feedback."),
    "evidence_reconciliation": ("CE", "19 22 24 25", "Reconcile both first passes, reopen sources and resolve "
                                "or disclose every finding. Structural readiness must precede verification."),
    "discovery": ("CKSF", "10 19 24 93 11 86", "Fresh only. After verification and preflight, a distinct "
                  "isolated author builds one annual Base and six or more local candidates with no ceiling. "
                  "Exclude predecessor identities and saved context."),
    "lineage": ("CO", "10 31 33 41 42", "Seal after independent audit. Hold late omissions. Only then compare "
                "history under separate administration."),
    "intake": ("TE", "94 12 13 68 14", "Preserve pilot, channel, revision, duplicate/novelty, saved coverage, "
               "decision ID and cutoff. Check supplied DCF and units. A story alone cannot start valuation."),
    **{f"impact_{i}": ("TK", "12 14", "Private original on one screen. Two matching driver, action and "
                       "direction tuples support investigation only.") for i in range(1, 4)},
    **{f"proposal_{i}": ("TKF", "14 15", "Independent complete edits, financial mechanism, evidence, uncertainty, "
                         "interactions and double counting.") for i in range(1, 4)},
    "edit_reconciler": ("TKF", "15 92", "Distinct reconciler. Bind three ordered originals, dispositions and "
                        "dissent. Retain separate formal evidence and variable reviews."),
    "resolution_N": ("TO", "92 89", "Separate independent verification and lead decision for the named hold "
                     "only. No model-only release or inferred host termination."),
    "targeted_decision": ("TO", "15 32 16 92", "Same Base comparison. One A–E group for a verified surviving "
                          "edit, zero for resolved no-change or supplement. Hold changed economics without "
                          "edits, model-only issues, missing facts or unresolved dissent."),
    "other_routes": ("OS", "67 17 81 66", "Separate initial, unchanged scenarios and authorized overlays. "
                     "Only overlays require an external-set title and weight. Separate external and effective "
                     "results. Edits need new_version. Retain the permitted Base owner on each route."),
    "historical_only": ("O", "18 38 62 70 74 82", "Retain original pins, trigger rules and historical meanings "
                        "only. Apply the targeted amendment to new work. No legacy rerun or migration."),
    "validation": ("OF", "06 24 25 30 39 40 65 88 41 91 50", "Bind exact originals. Separate payload, actual "
                   "context, independent challenge, lead, financial checks and final dry run. Preserve private "
                   "checks, objections, bounded corrections and independent re-verification."),
    "recovery": ("O", "77 45 95 46 47 48 49 89", "Keep spent attempts and linked objections. Reconcile "
                 "activation, returns and committed saves. No inferred stop, retry or approval transfer."),
    "publication": ("O", "50 51 52 87 54 80 81 55 56", "Never save read-only work. Exact local approval for "
                    "eligible saves, dry_run change only, destination, archive and independent readback. "
                    "Report effective comparisons, prices, probabilities, retained runs and disagreements. "
                    "Separate ratings and sizing."),
    "maintenance": ("O", "04 05 76 78 57 75 79 96", "Tool and release boundaries, no migration"),
}


def task_materials(name):
    """Logical handoffs only. Actual paths and conditional records follow the pinned plan."""
    if name.startswith("impact_"):
        return ("Same screen and input hash, source brief and comparison",
                "Private JSON and handoff, target_id, agent_id, input_hash, reason, evidence, unresolved, "
                "stance and supported tuple, materiality and financial transmission")
    if name.startswith("proposal_"):
        return ("Screen and intake receipts, same intake hash",
                "Independent JSON and handoff, target_id, agent_id, input_hash, reason, evidence, unresolved, "
                "key_variables, removed_variables, changes, mechanism, uncertainty, interaction and double_counting")
    return {
        "admission": ("Intent, authority, settings, backend and source identities", "Scope, pins and policy receipts"),
        "coordination": ("Current revisions and reservations", "Invocation, handoff, measurement and recovery records"),
        "evidence_reconciliation": ("Both complete discovery originals, source inventory and any required histories",
                                    "Full six-part candidate, complete manifest, disposition of each finding, "
                                    "gap impacts and readiness receipt with exact verifier hash. "
                                    "Keep verifier verdicts and later evidence preflight distinct."),
        "discovery": ("Adopted marker, verified pack, manifest and approved financial contract",
                      "Business, comparable growth and cash, capital requirements, years 1–5, funding, claims, "
                      "dilution, sector metrics, adopted assets, unscored drivers, ID and source links"),
        "lineage": ("Independent challenge, lead and exact request", "Seal, then separate predecessor mapping"),
        "intake": ("Issue, date, sources, novelty, contrary evidence, coverage and overlay",
                   "Screen, decision, full comparison and applicable formula, period, units, cash, claims, "
                   "dilution and per-share checks. Preserve independent passes and notification controls."),
        "edit_reconciler": ("Screen, intake and all three bundles", "Independent JSON and handoff with ordered "
                            "proposal hashes, accepted and rejected alternatives and dissent. The separate lead "
                            "targeted_reconcile binds the exact candidate and reconciler hash. Verify requires "
                            "changes. Withdrawn or rejected preserves the unchanged case."),
        "resolution_N": ("Finding, affected originals and applicable screen", "Independent JSON and handoff. "
                         "The verifier records its own reason, evidence and boolean unresolved. Require resolved "
                         "true on the exact finding and no remaining objection. Preserve the lead's separate "
                         "reason and finding receipt. Do not clear any other issue."),
        "targeted_decision": ("Same saved Base, intake, reconciliation, frozen set and objections",
                              "Bind the applicable reconciliation and all predecessors. Only after verify and "
                              "formal preflight require event frozen_input and document frozen_sha256. Otherwise "
                              "forbid both and require empty changes. Include a supplement for supplement_only. "
                              "Hold unresolved and model_only issues with their remedy and sensitivity."),
        "other_routes": ("Exact independent request and Base", "Authorized mode, unchanged variables or new version"),
        "historical_only": ("Original authorized pins", "Server-verified historical scope and previous rubric"),
        "validation": ("Evidence, preflight pair, models, companion files, notes and actual aggregate",
                       "Request and context, full audit, dispositions, lead adjudication, preview and gate receipts. "
                       "Time payload_preparation, economic_challenge and final_dry_run separately within the "
                       "same validation lease. Count the challenger once. Keep unknown timings unknown."),
        "recovery": ("Current checkpoint, lease, host evidence, attempts and readback", "Originals and unresolved holds"),
        "publication": ("Validated request, original authority and current approval", "Result, readback and report"),
        "maintenance": ("Release catalog and repository", "Compatibility evidence and unknowns"),
    }[name]


def targeted_fields(tasks):
    """Keep independent returns separate from lead decisions. These are names, never supplied answers."""
    reviewer = "target_id agent_id input_hash reason evidence unresolved".split()
    decision = "target_id decision reason dissent monitoring unresolved model_only".split()
    for task in ("intake", "edit_reconciler", "targeted_decision"):
        tasks[task]["decision_gate"] = "unresolved and model_only must both be false"
    tasks["intake"].update(
        screen_fields="target_id claim date sources uncertainty would_change contrary_evidence saved_coverage "
                      "overlay classification calculation unresolved model_only".split(),
        conditional="Include checks for calculations, development, model_action, milestone and novelty for "
                    "news or updates, and duplicate_of when supplied. Investigation needs driver, action and direction.",
        lead_fields=decision + ["screen_id"])
    for i in range(1, 4):
        tasks[f"impact_{i}"].update(reviewer_fields=reviewer + ["stance"],
                                    if_support=["driver", "action", "direction"])
        tasks[f"proposal_{i}"]["reviewer_fields"] = reviewer + (
            "key_variables removed_variables changes mechanism uncertainty interaction double_counting".split())
    tasks["edit_reconciler"].update(
        reviewer_fields=reviewer + "proposals accepted rejected dissent".split(),
        lead_fields=decision + "intake_id reconciler_hash accepted rejected key_variables removed_variables changes".split())
    tasks["resolution_N"].update(reviewer_fields=reviewer + ["finding", "resolved"],
                                 lead_fields=["target_id", "finding", "reason"])
    tasks["targeted_decision"].update(lead_fields=decision + ["intake_id", "changes"],
                                      conditional_fields=["reconciliation_id", "frozen_sha256", "supplement"])


def inventory():
    docs, duties, spans, locations = ref.inventory()
    canonical, pairs = ref.dependencies()
    snapshot = capabilities()  # checkout only
    review_releases.check_discovery(snapshot, current=True)
    if (snapshot["work_release"]["reader"] != 194
            or snapshot["work_supervisor"]["version"] != "work_supervisor_v1"
            or not {"review_preparation_v1", "review_measurements_v1", "company_review_history_v1",
                    "challenge_reviews_v1"} <= set(snapshot["features"])):
        raise ValueError("unreviewed local release")
    groups = {name: dict(focus=list(focus), sources=keys.split())
              for name, (focus, keys) in WORKSTREAMS.items()}
    if sorted(k for group in groups.values() for k in group["sources"]) != sorted(docs):
        raise ValueError("missing or repeated source")
    sources, lines, supporting = {}, {}, {}
    policies = {name: version for name, version in review_releases.POLICIES.values()}
    for key, row in docs.items():
        name = Path(row["path"]).name
        external = key in ref.EXTERNAL
        if not external:
            raw = (ref.ROOT / row["path"]).read_bytes()
            ref.verify_source(row, raw)
            lines[key] = raw.decode("utf8").splitlines(keepends=True)
            if name in review_releases.SUPPORT:
                # The discovery digest allows CRLF for these three documents only.
                # Every source, range and guide still pins its own exact checkout bytes.
                supporting[name] = supporting_digest(raw)
        status = ("external hold" if external else "canonical" if name in canonical else
                  "role contract" if name in review_releases.SUPPORT else
                  "conditional policy" if name in policies else "support by duty only")
        sources[key] = dict(path=row["path"], status=status, policy=policies.get(name),
                            bytes=int(row["bytes"]) if external else len(raw),
                            sha256=row["sha256"] if external else ref.digest(raw),
                            verified_checkout=not external)
    lookup = {Path(s["path"]).name: k for k, s in sources.items()}
    if {n: sources[lookup[n]]["sha256"] for n in canonical} != snapshot["methodology_hashes"]:
        raise ValueError("method inventory differs from checkout")
    if supporting != snapshot["work_release"]["supporting_hashes"]:
        raise ValueError("contract differs from checkout")
    for feature, (name, version) in review_releases.POLICIES.items():
        policy = snapshot[feature]
        if (policy["version"] != version
                or policy.get("sha256", policy.get("policy_sha256")) != sources[lookup[name]]["sha256"]):
            raise ValueError("policy differs from checkout")

    def section(key, first, last):
        if not 1 <= first <= last <= int(docs[key]["lines"]):
            raise ValueError("invalid section")
        sha = None if key in ref.EXTERNAL else ref.digest("".join(lines[key][first-1:last]).encode())
        return dict(source=key, first=first, last=last, parent=sources[key]["sha256"], sha256=sha)

    sections = {f"{s['source']}:{s['first']}-{s['last']}":
                dict(**section(s["source"], int(s["first"]), int(s["last"])), duties=s["duties"].split(","))
                for s in spans}
    for i, row in duties.items():
        row["effective"] = ref.VERSIONS[row["version"]]
        row["authority"] = section(*ref.owner(row, locations[i]))
        row["sections"] = [f"{k}:{a}-{b}" for k, a, b in locations[i]]
    changes = ref.table(ref.HERE / "changes.tsv", "source original candidate reason duties")
    for row in changes:
        row.update(section(row["source"], *map(int, row["candidate"].split("-"))))
        row["duties"] = row["duties"].split(",")
        if not set(row["duties"]) <= duties.keys():
            raise ValueError("unknown transition duty")
    reading = [dict(reader=label, duties=ids.split(), focus=message) for label, ids, message in READING]
    tasks = {name: dict(focus=list(focus), duties=ids.split(), boundary=note)
             for name, (focus, ids, note) in TASKS.items()}
    for name, task in tasks.items():
        task["inputs"], task["preserve"] = task_materials(name)
    targeted_fields(tasks)
    if ({d for r in reading for d in r["duties"]} != duties.keys()
            or {d for r in tasks.values() for d in r["duties"]} - duties.keys()
            or tasks.keys() & dict(pairs).keys()):
        raise ValueError("unmapped or ambiguous navigation")
    return dict(baseline=BASELINE, prior_index=ref.REVISION, reader=review_releases.CURRENT,
                external_holds=sorted(ref.EXTERNAL), local_snapshot=snapshot,
                workstreams=groups, sources=sources, canonical=canonical, contracts=dict(pairs),
                duties=duties, sections=sections, changes=changes, reading=reading, tasks=tasks)

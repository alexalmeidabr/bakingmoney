"""Assemble the fixed reference and freeze all material before evaluating B."""
from hashlib import sha256
import json
from pathlib import Path

import fresh_inputs
from review_drafts import author_check
from review_preparation import DISPATCH_ROLES, _pin
from review_releases import POLICIES, SUPPORT
from work_review_preflight import FEATURES, capabilities, check_startup

from . import fixtures, spec
from .fixtures import encoded

DOCS = Path(__file__).resolve().parents[2] / "docs"
INPUT = "role-input.json"
PLAN = "plan.json"
DISPATCH = "dispatch.json"
HANDOFF = "handoff.json"


def digest(raw):
    return sha256(raw).hexdigest()


def manifest(files):
    return [_pin(k, v) for k, v in files.items()]


def fingerprint(groups):
    return digest(encoded({k: manifest(v) for k, v in groups.items()}))


def declarations(role):
    return [dict(path=n, kind="companion" if n.endswith("_financials.json") or
                 n in ("cash_reconciliation.json", "growth_trajectory.json") else "output",
                 format="json" if n.endswith(".json") else "text") for n in spec.destinations(role)]


def release(case):
    caps = capabilities()
    route, variant = case.split("-")
    policies = ["continuation", "evidence_correction", "verifier_dispatch", route + "_review"]
    if variant.endswith("v2"):
        policies.append("economic_contract_coverage")
    names = [POLICIES[k][0] for k in policies]
    required = {k: caps[k] for k in ("capabilities_version", "economic_review_version",
                "policy_version", "candidate_preflight_version", "methodology_hashes")}
    required["required_features"] = list(dict.fromkeys([*FEATURES, *(POLICIES[k][1] for k in policies)]))
    if variant.endswith("v2"):
        required["economic_review_version"] = "economic_review_v2"
    check_startup(caps, required)
    if caps["work_release"]["reader"] != 194 or caps["work_supervisor"]["version"] != "work_supervisor_v1":
        raise ValueError("unexpected reader or supervisor")
    methods = {n: ((DOCS / n) if (DOCS / n).is_file() else DOCS / "methodology" / n).read_bytes()
               for n in required["methodology_hashes"]}
    contracts = {n: (DOCS / n).read_bytes() for n in (*SUPPORT, *names)}
    return {"requirements.json": encoded(required), "capabilities.json": encoded(caps)}, methods, contracts


def private_record(role, files, inputs, outputs, declared):
    """The record can never enter a plan or a handoff. No author or host is invoked."""
    common = json.loads(files[INPUT])
    primary = json.loads(outputs[role + ".json"])
    identity = dict(stage=role, agent_id=primary.get("run_id", role.replace("_", "-")),
                    input_hash=fixtures.bind(common), symbol="TEST")
    if role == "evidence_verifier":
        identity = json.loads(inputs["accepted-binding.json"])
    body = dict(binding=identity, role_input=_pin(INPUT, files[INPUT]),
                documents={INPUT: files[INPUT].decode()}, outputs=declared, assignment={})
    if role == "evidence_verifier":
        body["assignment"]["source_captures"] = json.loads(inputs["source-captures.json"])
    returned = {k: v.decode() for k, v in outputs.items()}
    warning = author_check(body, declared)(json.dumps(returned))
    return encoded(dict(scope="synthetic structural check only", binding=identity,
                        originals=returned, warning=warning))


def freeze(case):
    source = fixtures.originals(case)
    startup, methods, contracts = release(case)
    scope = json.loads(source.parents["assignment.json"])
    route, variant = case.split("-")
    active = {k: v for k, v in contracts.items() if k not in SUPPORT}
    admin = {**source.parents, **source.private, **contracts}
    for path in ("work-supervisor.md", "subscription-controller.md", "key_variable_preflight.md"):
        admin[path] = (DOCS / path).read_bytes()
    admin["case.json"] = encoded(dict(
        release=spec.BASE, reader=194, route=route, variant=variant, scope=scope, revision=1,
        research_cutoff=_pin("cutoff.txt", scope["cutoff"].encode()), adoptions=manifest(active),
        destination="offline only", supervised=True, save_required=False, holds=[],
        execution_budget=dict(allowed_live_executions=0, prior_attempts=1, lifetime_limit=2),
        methods=manifest(methods), contracts=manifest(contracts), startup=manifest(startup)))
    admin["cutoff.txt"] = scope["cutoff"].encode()
    if "adoption" in scope:
        admin["adoption.json"] = encoded(scope["adoption"]["manifest"])
        if _pin("adoption.json", admin["adoption.json"]) != scope["adoption"]["marker"]["manifest"]:
            raise ValueError("adoption mismatch")
    groups = {"admin": admin, "private": {}}
    for role, record in source.roles.items():
        name = DISPATCH_ROLES[role]
        docs = {name: contracts[name], **active}
        files = {**startup, **methods, **docs, INPUT: record.raw}
        declared = declarations(role)
        if route == "fresh":
            fresh_inputs.screen(json.loads(record.raw), {"variables": []}, candidate_text=True)
        if role not in ("lead", "economic_challenger"):
            groups["private"][role + ".json"] = private_record(role, files, record.support,
                                                              record.outputs, declared)
        plan = dict(version="review_dispatch_v1", run_id=scope["run_id"], role=role,
                    requirements=_pin("requirements.json", startup["requirements.json"]),
                    capabilities=_pin("capabilities.json", startup["capabilities.json"]),
                    methodology=manifest(methods), input=_pin(INPUT, record.raw), contracts=manifest(docs),
                    outputs=[dict(path=o["path"], format=o["format"]) for o in declared])
        # These additional originals stay under separate custody. No new role attachment.
        groups[role + "-support"] = dict(record.support)
        groups[role] = {**files, PLAN: encoded(plan), **record.outputs}
    return groups

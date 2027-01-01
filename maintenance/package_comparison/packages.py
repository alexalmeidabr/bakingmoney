"""Assemble the fixed reference and freeze all material before evaluating B."""
import json

import fresh_inputs
from review_drafts import author_check
from review_preparation import DISPATCH_ROLES, _pin
from review_releases import SUPPORT

from . import fixtures, spec
from .plans import (DISPATCH, HANDOFF, INPUT, PLAN, DOCS, declarations, digest, encoded,
                    fingerprint, manifest, plan_for, release)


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
        plan = plan_for(scope["run_id"], role, startup, methods, docs, record.raw)
        # These additional originals stay under separate custody. No new role attachment.
        groups[role + "-support"] = dict(record.support)
        groups[role] = {**files, PLAN: encoded(plan), **record.outputs}
    return groups

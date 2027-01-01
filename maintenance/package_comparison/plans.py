"""Closed release inputs, shared plans and the expected fresh verifier receipt."""
from hashlib import sha256
import json
from pathlib import Path

import review_preparation as prep
from review_preparation import DISPATCH_ROLES, _pin
from review_releases import POLICIES, SUPPORT
from work_review_preflight import FEATURES, capabilities, check_startup

from . import spec

DOCS = Path(__file__).resolve().parents[2] / "docs"
INPUT = "role-input.json"
PLAN = "plan.json"
DISPATCH = "dispatch.json"
HANDOFF = "handoff.json"


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()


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


def plan_for(run_id, role, startup, methods, docs, raw):
    declared = declarations(role)
    return dict(version="review_dispatch_v1", run_id=run_id, role=role,
                requirements=_pin("requirements.json", startup["requirements.json"]),
                capabilities=_pin("capabilities.json", startup["capabilities.json"]),
                methodology=manifest(methods), input=_pin(INPUT, raw), contracts=manifest(docs),
                outputs=[dict(path=o["path"], format=o["format"]) for o in declared])


def fresh_dispatch(case, run_id, raw, input_hash):
    """Prepare the verifier's neutral dispatch reference before binding its verdict."""
    startup, methods, contracts = release(case)
    role = "evidence_verifier"
    docs = {k: v for k, v in contracts.items() if k not in SUPPORT or k == DISPATCH_ROLES[role]}
    plan = plan_for(run_id, role, startup, methods, docs, raw)
    actual = check_startup(json.loads(startup["capabilities.json"]), json.loads(startup["requirements.json"]))
    files = prep._InputFiles(Path("."))
    pins = [plan["requirements"], plan["capabilities"], *plan["methodology"], *plan["contracts"], plan["input"]]
    for pin in pins:
        files.items[pin["path"]] = (pin, None)
    report = prep.dispatch_receipt(files.report(), plan, actual, actual["methodology_hashes"], input_hash)
    return pins[:2] + [_pin(DISPATCH, encoded(report))]

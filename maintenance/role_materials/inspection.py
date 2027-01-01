"""Independent expectations for the closed fictional views. Never call the renderer."""
import json
from functools import lru_cache

from economic_review import SCOPES
from evidence_provenance import COVERAGE_TOPICS
from maintenance.work_reference.inventory import digest
from subscription_evidence import checked_json
from .declarations import BOUNDARY, CHECK_LIMIT, CONDITIONS, FOCUS, separate_records, supporting
from .fields import outline, preflight

# Required specialist duties and documents, specified separately from navigation order.
SPECIALIST = {
    "evidence_assembler": ("20", "pack start", "assembler"),
    "omission_auditor": ("21", "pack start", "omission_auditor"),
    "evidence_verifier": ("23 97 59 24 25", "pack start", "claim_verifier"),
    "variable_evidence": ("26", "vars pack proof", "evidence"),
    "variable_challenger": ("27", "vars pack proof", "challenger"),
    "variable_impact": ("28", "vars pack proof", "financial_impact"),
    "lead": ("29 65", "vars pack proof", "lead"),
    "economic_challenger": ("39 40 65 88", "econ models vars", "economic_challenger"),
    **{f"scenario_{s}": ("33 58 34 63 84 64 85", "econ models api tech", f"scenario_{s}") for s in "abcde"},
}
CAPTURES = {
    "capture-1.json": "c2ece4837f7736c31f43378c5f3fa2e1f814630244070deb5b04d76f067ddb35",
    "capture-2.json": "3e44f95b0e9bd682731e4d205575de9cd7c2f10a0f084a9d4a485df339b90827",
}


def require(ok):
    if not ok:
        raise ValueError("incomplete or exposed synthetic view")


# Fingerprint the reviewed static declarations separately from rendered views and
# checkout-specific section hashes. Never learn a baseline from a candidate guide.
DECLARATIONS_SHA256 = "48d08e7f5ffb6ac65f4af06a781765850a03c5b6c4477a7ca9e9b48c8ba718ce"


def declaration_bytes():
    catalog = {"preflight": preflight()}
    for role, (_, refs, _) in SPECIALIST.items():
        contract = next(k for k in ("start", "proof", "econ") if k in refs.split())
        for route in ("fresh", "targeted"):
            for variant in ("operating_v1", "financial_v1", "operating_v2"):
                spec = outline(role, contract, route, variant)
                catalog["/".join((role, route, variant))] = dict(
                    focus=list(FOCUS[role][0]), question=FOCUS[role][2], **BOUNDARY,
                    condition=CONDITIONS[route] + (CONDITIONS["assets"] if variant == "operating_v2" else ""),
                    supporting=supporting(role), separate_records=separate_records(role),
                    private_checks=dict(ceiling=3, limit=CHECK_LIMIT),
                    destinations=spec.destinations, fields=spec.rows)
    return {key: json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
            for key, value in catalog.items()}


@lru_cache(maxsize=1)
def _reviewed():
    entries = declaration_bytes()
    fingerprint = digest(b"".join(k.encode() + b"\0" + entries[k] + b"\n" for k in sorted(entries)))
    require(fingerprint == DECLARATIONS_SHA256)
    return entries


def reviewed(key):
    return json.loads(_reviewed()[key])


def expected_inputs(role, fresh, v2):
    if role in ("omission_auditor", "evidence_assembler"):
        return "symbol as_of source_manifest".split()
    if role == "evidence_verifier":
        return "research_input core_evidence_pack claims assembler omission_auditor source_manifest".split()
    if role == "economic_challenger":
        if fresh:
            return ["economic_review excluding challenge", "context", "fresh_material"]
        return ["economic_review excluding challenge with actual context", "source_manifest"]
    if role.startswith("scenario_"):
        start = "fresh_review" if fresh else "removed_variables"
        end = " economic_contract_adoption asset_inventory" if v2 else ""
        return (start + " core_evidence_pack base_case key_variables" + end).split()
    base = "symbol base_version_id core_evidence_pack base_case variables"
    return (("fresh_review " if fresh else "") + base + (" reviewers" if role == "lead" else "")).split()


def check(index, role, route, variant, raw, originals):
    require(role in SPECIALIST and route in ("fresh", "targeted")
            and variant in ("operating_v1", "financial_v1", "operating_v2"))
    require(type(raw) is bytes and type(originals) is dict and originals.keys() == CAPTURES.keys())
    for name, sha in CAPTURES.items():
        require(type(originals[name]) is bytes and digest(originals[name]) == sha)
    doc = checked_json(raw)
    require(isinstance(doc, dict) and json.dumps(doc, ensure_ascii=False, indent=2).encode() == raw)
    fresh, v2 = route == "fresh", variant == "operating_v2"
    ids, refs, wire = SPECIALIST[role]
    order = ["07", "10" if fresh else "12", "08", "19"]
    policies = ["fresh" if fresh else "target", "cont", "fix", "verify"]
    if v2:
        order.append("35")
        policies.append("assets")
    if role == "lead" or role.startswith("variable_"):
        order += ["93", "11" if fresh else "99", "86", "60", "61"]
    order.extend(ids.split())
    if role == "lead":
        order.append("31" if fresh else "32")
        if not fresh:
            refs += " check"
    if role in ("lead", "variable_impact", "economic_challenger") or role.startswith("scenario_"):
        refs += " econ"
        if v2 or variant == "financial_v1":
            order.append("36" if v2 else "37")

    contract = index["contracts"][role]
    key = next(k for k, s in index["sources"].items() if s["path"] == "docs/" + contract)
    source = index["sources"][key]
    declared = reviewed("/".join((role, route, variant)))
    records = declared["separate_records"]
    expected = dict(
        generator="offline_role_materials_v1", delivery="prohibited", role=role, route=route, variant=variant,
        subscription_author=role not in ("lead", "economic_challenger"), wire_role=wire,
        **declared,
        contract=dict(path=contract, sha256=source["sha256"], bytes=source["bytes"]),
        methods=[dict(path=n, sha256=index["local_snapshot"]["methodology_hashes"][n]) for n in index["canonical"]],
        assumed_policies=policies, inputs=expected_inputs(role, fresh, v2),
        captures=[dict(path=k, sha256=v, bytes=146) for k, v in CAPTURES.items()],
        observations=dict.fromkeys("supplied accessible inherited_context observed_reads declared_reading independence".split()),
        topics=list(COVERAGE_TOPICS) if role == "omission_auditor" else [],
        scopes=sorted(SCOPES | ({"nonoperating_assets"} if v2 else set())) if role == "economic_challenger" else [])
    expected["duties"] = []
    for i in order:
        row = index["duties"][i]
        expected["duties"].append(dict(id=i, owner=row["role"], sections=[row["owner"]], obligation=row["duty"],
                                       trigger=row["when"], version=row["effective"], stop=row["stop"]))

    # Allow only the assigned sources and their exact approved sections.
    allowed = set(refs.split() + policies + ["common", "stock", "super", "host"])
    anchors = {name for f in declared["fields"] for name in f["sections"]}
    anchors.update(("cont:9-25", "fix:9-21", "verify:1-11", "super:151-154"))
    anchors.add({"start": "start:67-93", "proof": "vars:480-481", "econ": "econ:72-89"}[key])
    if role.startswith("scenario_") and not fresh:
        anchors.update(("target:125-150", "target:169-182"))
    anchors.update(r["authority"] for r in records.values())
    if role == "economic_challenger":
        anchors.add("models:288-293")
        if v2:
            anchors.add("assets:244-252")
    if role == "lead":
        anchors.add("fresh:124-133" if fresh else "target:125-150")
        if v2:
            anchors.add("assets:84-96")
    sections = {k: {} for k in allowed}
    for i in order:
        duty = index["duties"][i]
        owner = duty["authority"]
        sections[owner["source"]][duty["owner"]] = owner["sha256"]
        anchors.update(s for s in duty["sections"] if s.split(":")[0] in allowed)
    for name in anchors:
        row = index["sections"][name]
        sections[row["source"]][name] = row["sha256"]
    expected["references"] = {}
    for k in allowed:
        source = index["sources"][k]
        require(source["verified_checkout"] and sections[k] and all(sections[k].values()))
        expected["references"][k] = {**{n: source[n] for n in ("path", "sha256", "bytes", "policy")},
                                     "sections": sections[k]}
    # Compare JSON types too. Python equality would admit true for 1 and 3.0 for 3.
    require(json.dumps(doc, sort_keys=True) == json.dumps(expected, sort_keys=True))
    return digest(raw)

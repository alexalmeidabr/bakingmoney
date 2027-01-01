"""Inspect one blank role guide on stdout or inspect the separate administrative map."""
import argparse
import json
import sys

from economic_review import SCOPES
from evidence_provenance import COVERAGE_TOPICS
from review_drafts import MAX_CHECKS, VARIABLE_ROLES
from maintenance.work_reference.inventory import digest
from .authority import inventory as authority_index
from .fields import outline
from .declarations import BOUNDARY, CHECK_LIMIT, CONDITIONS, FOCUS, separate_records, supporting
from .inspection import check, reviewed

ROUTES = ("fresh", "targeted")
VARIANTS = ("operating_v1", "financial_v1", "operating_v2")
GENERATOR = "offline_role_materials_v1"


def inventory():
    index = authority_index()
    if FOCUS.keys() != index["contracts"].keys() or MAX_CHECKS != 3:
        raise ValueError("unreviewed role or feedback boundary")
    index["tasks"]["validation"]["preflight_fields"] = reviewed("preflight")
    return index


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")


def captures():
    """Inert local sentinels. No external documents or URLs are read."""
    return {f"capture-{i}.json": encode(dict(source_id=f"S{i}", document_id=f"D{i}",
            url=f"https://example.invalid/{i}", text=f"synthetic passage {i}\nqualification {i}\ncontrary {i}"))
            for i in (1, 2)}


def inputs(role, fresh, v2):
    if role in ("evidence_assembler", "omission_auditor"):
        return ["symbol", "as_of", "source_manifest"]
    if role == "evidence_verifier":
        return ["research_input", "core_evidence_pack", "claims", "assembler", "omission_auditor",
                "source_manifest"]
    if role == "economic_challenger":
        return (["economic_review excluding challenge", "context", "fresh_material"] if fresh else
                ["economic_review excluding challenge with actual context", "source_manifest"])
    if role.startswith("scenario_"):
        return (["fresh_review" if fresh else "removed_variables", "core_evidence_pack", "base_case",
                 "key_variables"] + (["economic_contract_adoption", "asset_inventory"] if v2 else []))
    return ((["fresh_review"] if fresh else []) +
            ["symbol", "base_version_id", "core_evidence_pack", "base_case", "variables"] +
            (["reviewers"] if role == "lead" else []))


def navigation(role, fresh, variant):
    focus, duties, question = FOCUS[role]
    order = ["07", "10" if fresh else "12", "08", "19"]
    if variant == "operating_v2":
        order.append("35")
    if role in VARIABLE_ROLES or role == "lead":
        order.extend(["93", "11" if fresh else "99", "86", "60", "61"])
    order.extend(duties.split())
    if role == "lead":
        order.append("31" if fresh else "32")
    if "F" in focus:
        order.extend({"financial_v1": ["37"], "operating_v2": ["36"]}.get(variant, []))
    return list(focus), order, question


def brief(index, role, route, variant):
    if role not in FOCUS or route not in ROUTES or variant not in VARIANTS:
        raise ValueError("unsupported inspection shape")
    fresh, v2 = route == "fresh", variant == "operating_v2"
    doc = index["contracts"][role]
    key = {"work-review-preflight.md": "start", "agentic-review-provenance.md": "proof",
           "economic-review.md": "econ"}[doc]
    focus, order, question = navigation(role, fresh, variant)
    output = outline(role, key, route, variant)
    records = separate_records(role)
    anchors = {"cont:9-25", "fix:9-21", "verify:1-11", "super:151-154"}
    anchors.update(name for row in output.rows for name in row["sections"])
    if key == "start":
        anchors.add("start:67-93")
    if key == "proof":
        anchors.add("vars:480-481")
    if key == "econ":
        anchors.add("econ:72-89")
    if role.startswith("scenario_") and not fresh:
        anchors.update(("target:125-150", "target:169-182"))
    anchors.update(item["authority"] for item in records.values())
    if role == "economic_challenger":
        anchors.add("models:288-293")
        if v2:
            anchors.add("assets:244-252")
    if role == "lead":
        anchors.add("fresh:124-133" if fresh else "target:125-150")
        if v2:
            anchors.add("assets:84-96")
    if not anchors <= index["sections"].keys():
        raise ValueError("unresolved field authority")
    policies = ["fresh" if fresh else "target", "cont", "fix", "verify"] + (["assets"] if v2 else [])
    references = {key, "super", *policies, *(s.split(":")[0] for s in anchors)}
    if "F" in focus:
        references.add("econ")
    duties = []
    for identifier in order:
        d = index["duties"][identifier]
        if d["status"] in ("historical", "operator-only"):
            raise ValueError("unapproved duty")
        references.add(d["authority"]["source"])
        duties.append(dict(id=identifier, owner=d["role"], sections=[d["owner"]], obligation=d["duty"],
                           trigger=d["when"], version=d["effective"], stop=d["stop"]))
    # Export only reviewed locators, never the administrative cross-reference table.
    locators = {}
    for k in sorted(references):
        source = index["sources"][k]
        sections = {index["duties"][i]["owner"]: index["duties"][i]["authority"]["sha256"]
                    for i in order if index["duties"][i]["authority"]["source"] == k}
        sections.update({name: row["sha256"] for name, row in index["sections"].items()
                         if row["source"] == k and (name in anchors or set(order).intersection(row["duties"]))})
        if not source["verified_checkout"] or not sections or not all(sections.values()):
            raise ValueError("unavailable authority")
        locators[k] = dict(path=source["path"], sha256=source["sha256"], bytes=source["bytes"],
                           policy=source["policy"], sections=sections)
    return dict(generator=GENERATOR, delivery="prohibited", role=role, route=route, variant=variant,
                subscription_author=role not in ("lead", "economic_challenger"),
                wire_role=VARIABLE_ROLES.get(role, {"evidence_assembler": "assembler",
                                           "evidence_verifier": "claim_verifier"}.get(role, role)),
                focus=focus, question=question, duties=duties, references=locators,
                contract=dict(path=doc, sha256=locators[key]["sha256"], bytes=locators[key]["bytes"]),
                methods=[dict(path=n, sha256=index["local_snapshot"]["methodology_hashes"][n])
                         for n in index["canonical"]],
                **BOUNDARY,
                assumed_policies=policies,
                condition=CONDITIONS[route] + (CONDITIONS["assets"] if v2 else ""),
                inputs=inputs(role, fresh, v2), supporting=supporting(role),
                separate_records=records,
                captures=[dict(path=p, sha256=digest(raw), bytes=len(raw)) for p, raw in captures().items()],
                private_checks=dict(ceiling=MAX_CHECKS, limit=CHECK_LIMIT),
                observations=dict(supplied=None, accessible=None, inherited_context=None, observed_reads=None,
                                  declared_reading=None, independence=None),
                topics=list(COVERAGE_TOPICS) if role == "omission_auditor" else [],
                scopes=sorted(SCOPES | ({"nonoperating_assets"} if v2 else set()))
                if role == "economic_challenger" else [],
                destinations=output.destinations, fields=output.rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    option = parser.add_mutually_exclusive_group(required=True)
    option.add_argument("--index", action="store_true")
    option.add_argument("--role", choices=sorted(FOCUS))
    parser.add_argument("--route", choices=ROUTES)
    parser.add_argument("--variant", choices=VARIANTS)
    args = parser.parse_args()
    if args.index and (args.route or args.variant) or args.role and not (args.route and args.variant):
        parser.error("use --index alone or specify role, route and variant together")
    index = inventory()
    result = index if args.index else brief(index, args.role, args.route, args.variant)
    raw = encode(result)
    if args.role:
        check(index, args.role, args.route, args.variant, raw, captures())
    sys.stdout.buffer.write(raw)


if __name__ == "__main__":
    main()

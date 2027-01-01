"""Cross-check the source inventory, clause locations, duties and control references."""
import ast
import csv
from collections import defaultdict
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REVISION = "80acd87e8e59feea74f05083665a00563bcf0a18"
EXTERNAL = {"project": "@Project-instructions", "pilot": "@BakingMoney_News_Monitoring.md"}
ROUTES = set("all analysis work release bridge draft fresh targeted news saved older scenarios typed "
             "operating financial predecessor publication report tooling initial".split())
STATUS = {"current", "conditional", "operator-only", "historical"}
STAGES = ("Admission", "Route", "Evidence", "Variables", "Economics", "Operations", "Reporting")
VERSIONS = {
    "project": "Supplied Project instructions and explicit user authority",
    "release": f"Release {REVISION[:7]} and its retained predecessors",
    "startup": "work_review_capabilities_v1 and required features",
    "supervised": "work_supervisor_v1",
    "reservation": "review_reservations_v1",
    "bridge": "Bridge 2.0.0 at the inspected revision",
    "dispatch": "review_preparation_v1 · review_dispatch_v1 · review_handoff_v1",
    "pins": "Exact applicable run pins and original role contract",
    "controller": "Original subscription controller and private draft contract",
    "fresh": "fresh_review_v1 · supervised with explicit adoption",
    "targeted": "targeted_review_v1 · supervised, read-only and explicitly adopted",
    "pilot": "News Monitoring pilot, 18 Dec 2026 · see targeted amendment",
    "old-challenge": "22 Dec 2026 challenge contract on original journals only",
    "saved": "Original scenario-only or external-set contract",
    "candidate": "evidence_candidate_v1",
    "verifier": "review_verifier_dispatch_v1 after continuation and correction",
    "correction": "review_evidence_correction_v1",
    "rubric": "five_year_outcome_v2_2026_12_07",
    "economic": "economic_safeguards_2026_12_17 · economic_review_v1 or adopted operating v2",
    "financial": "economic_review_v1 · financial capital model",
    "assets": "economic_contract_coverage_v1 and adopted economic_review_v2",
    "legacy-economics": "Original tracked checkpoint · grandfathered_original_pins",
    "transfer": "evaluation_transfer_v1 for batches · original archive binding",
    "continuation": "review_continuation_v1",
    "recovery": "review_recovery_v1",
    "old-output": "review_legacy_output_v1",
    "infrastructure": "review_infrastructure_recovery_v1",
    "replacement": "review_replacement_v1",
    "reconciliation": "review_validation_reconciliation_v1",
    "measurement": "review_measurements_v1",
    "rating": "Rating v2 and effective settings",
    "linear": "Linear v2 and effective settings",
    "cli": "Redirected JSON at PR #191",
    "legacy-rubric": "legacy_directional_v1 and original evaluator",
    "snapshot": "Dated record at the cited location",
}


def table(path, fields):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        if reader.fieldnames != fields.split():
            raise ValueError(f"{path.name}: unexpected columns")
        rows = list(reader)
    for i, row in enumerate(rows, 2):
        if None in row or not all(value and value.strip() for value in row.values()):
            raise ValueError(f"{path.name}:{i}: missing or extra field")
    return rows


def indexed(rows, field):
    result = {}
    for row in rows:
        key = row[field]
        if key in result:
            raise ValueError(f"duplicate {field}: {key}")
        result[key] = row
    return result


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def verify_source(row, raw):
    # Compare complete bytes without rewriting line endings. These are engineering
    # snapshots only. Never feed an alternate checkout digest into run admission.
    if (str(len(raw)), digest(raw)) not in (
        (row["bytes"], row["sha256"]), (row["windows_bytes"], row["windows_sha256"])
    ) or len(raw.decode("utf-8").splitlines()) != int(row["lines"]):
        raise ValueError(f"source drift: {row['path']}")


def sources(directory, external):
    rows = table(directory / "baseline.tsv", "key path lines bytes sha256 windows_bytes windows_sha256")
    documents = indexed(rows, "key")
    indexed(rows, "path")
    if set(external) - EXTERNAL.keys() or not EXTERNAL.keys() <= documents.keys():
        raise ValueError("unexpected external source set")
    for key, row in documents.items():
        if key in EXTERNAL:
            if row["path"] != EXTERNAL[key]:
                raise ValueError("external source identity mismatch")
            if key not in external:
                continue
            path = external[key]
        else:
            path = ROOT / row["path"]
            if not path.resolve().is_relative_to(ROOT):
                raise ValueError("invalid source path")
        verify_source(row, path.read_bytes())
    return documents


def coverage(rows, documents, duties):
    """Partition every line exactly once. A mixed span can retain several duties."""
    next_line = {key: 1 for key in documents}
    locations = defaultdict(list)
    for row in rows:
        key = row["source"]
        first, last = int(row["first"]), int(row["last"])
        ids = row["duties"].split(",")
        if (next_line.get(key) != first or not first <= last <= int(documents[key]["lines"])
                or len(ids) != len(set(ids)) or not set(ids) <= duties.keys()):
            raise ValueError(f"gap, overlap or invalid mapping at {key}:{first}-{last}")
        for identifier in ids:
            locations[identifier].append((key, first, last))
        next_line[key] = last + 1
    for key, row in documents.items():
        if next_line[key] != int(row["lines"]) + 1:
            raise ValueError(f"incomplete coverage: {key}")
    if locations.keys() != duties.keys():
        raise ValueError("orphaned duty")
    return locations


def owner(row, locations):
    match = re.fullmatch(r"([a-z]+):([1-9][0-9]*)-([1-9][0-9]*)", row["owner"])
    if match:
        source, a, b = match.groups()
        start, end = int(a), int(b)
        if any(key == source and first <= start <= end <= last for key, first, last in locations):
            return source, start, end
        # Some owner sections cross multiple consecutive subclauses.
        lines = {i for key, first, last in locations if key == source for i in range(first, last + 1)}
        if 1 <= start <= end <= max(lines, default=0) and set(range(start, end + 1)) <= lines:
            return source, start, end
    raise ValueError(f"D{row['id']}: missing or unlinked owner")


@lru_cache(maxsize=None)
def definitions(path, modified):
    """Cache syntax by filename and modification time during repeated checks."""
    tree = ast.parse((ROOT / path).read_bytes())
    return [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.ClassDef))]


def control(reference):
    path, symbol = reference.split(":")
    if not re.fullmatch(r"(?:tools/)?[a-z0-9_]+\.py", path):
        raise ValueError(f"invalid control path: {path}")
    nodes = definitions(path, (ROOT / path).stat().st_mtime_ns)
    matches = [node for node in nodes if node.name == symbol]
    if len(matches) != 1:
        raise ValueError(f"missing or ambiguous control: {reference}")
    return matches[0]


def check_duties(rows):
    duties = indexed(rows, "id")
    if set(duties) != {f"{i:02}" for i in range(1, 100)}:
        raise ValueError("missing or extra duty")
    for key, row in duties.items():
        if (row["stage"] not in STAGES or row["status"] not in STATUS
                or row["route"] not in ROUTES or row["version"] not in VERSIONS):
            raise ValueError(f"unsupported scope: D{key}")
        if len(row["criterion"].split()) < 4:
            raise ValueError(f"missing acceptance criterion: D{key}")
        control(row["control"])
    return duties


def dependencies():
    """Snapshot the complete requirements, including the actual role assignments."""
    from economic_review import METHOD_FILES
    from review_preparation import DISPATCH_ROLES

    if len(METHOD_FILES) != 10 or len(DISPATCH_ROLES) != 13:
        raise ValueError("review changed transfer requirements")
    return sorted(METHOD_FILES), list(DISPATCH_ROLES.items())


def review_hashes(directory, duties, locations):
    # Include the exact input fields, their prior locations and the referenced
    # source blocks. Rendering never writes or approves this independent snapshot.
    result = {
        "sources": digest((directory / "baseline.tsv").read_bytes()),
        "transition": digest((directory / "changes.tsv").read_bytes()),
        "dependencies": digest(json.dumps([REVISION, *dependencies()]).encode()),
    }
    for key, row in duties.items():
        path, _ = row["control"].split(":")
        node = control(row["control"])
        block = (ROOT / path).read_text(encoding="utf-8").splitlines()[node.lineno-1:node.end_lineno]
        fields = [*row.values(), VERSIONS[row["version"]], str(node.lineno), *block]
        # The startup control split into current and recorded checks. Retain the
        # reviewed implementation behind the public wrapper in the same row.
        if row["control"] == "work_review_preflight.py:check_startup":
            recorded = control("work_review_preflight.py:_recorded_startup")
            lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
            fields.extend(lines[recorded.lineno-1:recorded.end_lineno])
        if row["control"] == "web_server.py:aggregate_scenario_runs":
            # D39 and D85 also depend on the actual screen and endpoint checks.
            lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
            for name in ("_screen_scenario_runs", "_require_scenario_order", "compute_price_mid"):
                helper = control(f"{path}:{name}")
                fields.extend(lines[helper.lineno-1:helper.end_lineno])
        fields.extend(f"{doc}:{start}-{end}" for doc, start, end in locations[key])
        result["D" + key] = digest("\n".join(fields).encode())
    return result


def inventory(directory=HERE, external=None):
    docs = sources(directory, external or {})
    duties = check_duties(table(directory / "duties.tsv",
                                "id stage role audience when route status version owner duty "
                                "evidence stop control criterion"))
    rows = table(directory / "coverage.tsv", "source first last duties")
    locations = coverage(rows, docs, duties)
    for key, row in duties.items():
        owner(row, locations[key])
    expected = indexed(table(directory / "reviewed.tsv", "key sha256"), "key")
    actual = review_hashes(directory, duties, locations)
    changed = [key for key, sha in actual.items() if expected.get(key, {}).get("sha256") != sha]
    if changed or actual.keys() != expected.keys():
        raise ValueError(f"review source, scope, control or judgment changes: {changed}")
    return docs, duties, rows, locations

"""Offline comparison of closed, fictional packages. No run store, transport or worker."""
import json
from pathlib import Path
import stat
from time import perf_counter_ns

from agentic_review_provenance import canonical_hash
from economic_review import challenge_input_hash
from maintenance.economic_pair.reconstruct import PARENTS, reconstruct
from maintenance.role_materials import guides
import review_preparation as prep
from review_preparation import _pin
from review_recovery import pins, validate_destinations
from work_supervisor import check_author_outputs

from . import gates, spec
from .packages import (DISPATCH, HANDOFF, INPUT, PLAN, declarations, digest, encoded,
                       fingerprint, freeze, manifest)

CHALLENGER = "economic_challenger"
BEFORE = "economic-before.json"
SUPPORT = CHALLENGER + "-support"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def regular(path, directory=False):
    check_metadata(path.lstat(), path.name, directory)


def check_metadata(mode, name, directory=False):
    ok = stat.S_ISDIR(mode.st_mode) if directory else stat.S_ISREG(mode.st_mode) and mode.st_nlink == 1
    if not ok or getattr(mode, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("linked or unexpected file type: " + name)


def names(root, expected):
    regular(root, True)
    delta = {p.name for p in root.iterdir()} ^ set(expected)
    require(not delta, "inventory difference: " + str(sorted(delta)[:3]))


def write(folder, files):
    folder.mkdir()
    for name, raw in files.items():
        dest = prep._output_path(folder, name)
        with dest.open("xb") as stream:
            stream.write(raw)


def read(folder, expected):
    names(folder, expected)
    files = {}
    for path in expected:
        regular(folder / path)
        files[path] = (folder / path).read_bytes()
    return files


def identical(files, expected):
    for name, raw in expected.items():
        seen = files[name]
        if seen != raw:
            first = next((i for i, (a, b) in enumerate(zip(seen, raw)) if a != b),
                         min(len(seen), len(raw)))
            raise ValueError(f"{name} changed at byte {first}: {digest(seen)} != {digest(raw)}")


def _guide(index, case, role, groups, raw=None):
    """Check the closed 2C.2 template, then bind only the two actual source locators."""
    route, variant = case.split("-")
    support = groups[role + "-support"]
    captures = manifest({k: v for k, v in support.items() if k in ("source-results.json", "source-notes.json")})
    require(len(captures) == 2, "missing source capture")
    if raw is None:
        template = guides.brief(index, role, route, variant)
        view = dict(template, captures=captures)
        raw = guides.encode(view)
    else:
        view = prep._json(raw)
        require(raw == guides.encode(view) and view["captures"] == captures, "source locators")
        template = dict(view, captures=guides.brief(index, role, route, variant)["captures"])
        rendered = guides.brief(index, role, route, variant)
        require(raw == guides.encode(dict(rendered, captures=captures)), "guide bytes changed")
    guides.check(index, role, route, variant, guides.encode(template), guides.captures())
    require(view["destinations"] == declarations(role), "destination drift")
    for item in [*view["methods"], *view["references"].values()]:
        name = Path(item["path"]).name
        content = groups[role].get(name, groups["admin"].get(name))
        require(content is not None and digest(content) == item["sha256"], "missing guide authority")
    return raw


def _candidate(case, dependencies, index):
    # Neither expected economic file is passed into this function.
    require(INPUT not in dependencies[CHALLENGER] and BEFORE not in dependencies[SUPPORT], "answer exposed")
    pair = reconstruct({k: dependencies["admin"][k] for k in PARENTS})
    require(set(pair) == {BEFORE, "challenge-work.json"}, "unexpected reconstruction")
    dependencies[SUPPORT][BEFORE] = pair[BEFORE]
    dependencies[CHALLENGER][INPUT] = pair["challenge-work.json"]
    views = {role + ".json": _guide(index, case, role, dependencies) for role in spec.ROLES}
    return views


def _receipts(folder, role, files, extra=()):
    plan = prep._json(files[PLAN])
    declared = declarations(role)
    deps = [plan["requirements"], plan["capabilities"], *plan["methodology"], *plan["contracts"], plan["input"]]
    destinations = [dict(path=o["path"], kind=o["kind"]) for o in declared]
    validate_destinations(pins(deps), destinations + [dict(path=HANDOFF, kind="handoff")])
    check_author_outputs(role, destinations)
    dispatch = prep.dispatch_report(folder, plan)
    require(plan["role"] == role and dispatch["input_hash"] == canonical_hash(prep._json(files[INPUT])),
            "wrong assignment")
    require(plan["outputs"] == [dict(path=o["path"], format=o["format"]) for o in declared], "wrong outputs")
    # Fresh startup accepts only the neutral dispatch receipt. Keep the plan
    # independently pinned in the comparison inventory for both routes.
    dispatch_raw = encoded(dispatch if "fresh-review.md" in files else
                           dict(dispatch, plan_file=_pin(PLAN, files[PLAN])))
    if DISPATCH not in files:
        with (folder / DISPATCH).open("xb") as stream:
            stream.write(dispatch_raw)
    else:
        identical(files, {DISPATCH: dispatch_raw})
    outputs = [_pin(k, files[k]) for k in [*spec.destinations(role), *extra]]
    handoff = prep.handoff_report(folder, dict(version="review_handoff_v1",
                                  dispatch=_pin(DISPATCH, dispatch_raw), outputs=pins(outputs)))
    require(handoff["status"] == spec.READY and handoff["stage_completion_permitted"] is False and
            handoff["evidence_verified"] is False and handoff["archive_status"] == "not_recorded" and
            [x["file"]["path"] for x in handoff["output_checks"] if x["additional"]] == list(extra),
            "invalid handoff")
    return {DISPATCH: dispatch_raw, HANDOFF: encoded(handoff)}


def _verify_bindings(root, groups):
    verifier = "evidence_verifier"
    candidate = prep.candidate_report(root / verifier, _pin(INPUT, groups[verifier][INPUT]))
    identical(groups[verifier + "-support"], {"candidate-readiness.json": encoded(candidate["candidate_receipt"])})
    scope = prep._json(groups["admin"]["assignment.json"])
    work = prep._json(groups[CHALLENGER][INPUT])
    body = work if "fresh_material" in work else work["economic_review"]
    support = groups[SUPPORT]
    assembly = prep.assemble(root / SUPPORT, dict(version="review_assembly_v1", literal_fields={"dry_run": True},
        bindings=[dict(field=field, source=_pin(name, support[name])) for field, name in
                  (("economic_review", BEFORE), ("source_manifest", "source-manifest.json"))]))
    payload = assembly["payload"]
    material = work.get("fresh_material", work)
    require(payload["dry_run"] is True and payload["source_manifest"] == material["source_manifest"]
            and payload["economic_review"] == {k: v for k, v in body.items() if k != "fresh_material"}
            and scope["input_hash"] == canonical_hash(work) and scope["challenge_hash"] == challenge_input_hash(body),
            "economic or assembly binding")
    for r in spec.SCENARIOS:
        identical(support, {n: groups[r][n] for n in spec.destinations(r)})
        identical(support, {"frozen-input.json": groups[r][INPUT]})
        identical(support, {"variable-preflight.json": groups[r + "-support"]["variable-preflight.json"]})
    row = gates._records(groups)
    require(gates.decision(row, row) == "five", "incomplete positive route or preflight")
    return dict(challenge=scope["challenge_hash"], private_input=scope["input_hash"],
                assembly=assembly["manifest"]["payload_hash"], candidate=candidate["canonical_input_hash"])


def _inspect(root, frozen):
    names(root, frozen)
    groups = {}
    for group, files in frozen.items():
        folder = root / group
        wanted = list(files) + ([DISPATCH, HANDOFF] if group in spec.ROLES else [])
        actual = read(folder, wanted)
        identical(actual, files)
        if group in spec.ROLES:
            identical(actual, _receipts(folder, group, actual))
        groups[group] = actual
    return groups, _verify_bindings(root, groups)


def _inventory(groups):
    ledger = {}
    for group, files in groups.items():
        role = group.removesuffix("-support")
        custody = group != role or role not in spec.ROLES
        parent = (groups[role][PLAN] if role in spec.ROLES else groups["admin"]["case.json"])
        outputs = spec.destinations(role) if not custody else []
        ledger[group] = [dict(**pin, position=i, source=group, parent_sha256=digest(parent),
                              audience="custody" if custody else role,
                              purpose="original" if name in outputs else
                              "receipt" if name in (DISPATCH, HANDOFF) else
                              "plan" if name == PLAN else "input" if not custody else "retained")
                         for i, (name, pin) in enumerate(zip(files, manifest(files)), 1)]
    return ledger


def recheck(root, case, side, index, frozen=None):
    """Rebuild expected A independently and open both closed trees. Ignore writer reports."""
    if frozen is None:
        frozen = freeze(case)
    require(fingerprint(frozen) == spec.ROOTS[case], "reference identity")
    primary, binding = _inspect(root / side, frozen)
    retrieved, repeated_binding = _inspect(root / (side + "-copy"), frozen)
    require(binding == repeated_binding and primary == retrieved, "inconsistent retrieval")
    views = {}
    if side == "B":
        views = read(root / "inspection", [r + ".json" for r in spec.ROLES])
        for r in spec.ROLES:
            _guide(index, case, r, retrieved, views[r + ".json"])
    return dict(inventory=_inventory(retrieved), binding=binding, retrieved=True, guides=manifest(views),
                handoffs={role: digest(retrieved[role][HANDOFF]) for role in spec.ROLES})


def _prepare(root, case, side, index, frozen):
    start = perf_counter_ns()
    dependencies = {group: dict(files) for group, files in frozen.items()}
    locally_made = 0
    views = {}
    if side == "B":
        for key, name in ((CHALLENGER, INPUT), (SUPPORT, BEFORE)):
            locally_made += len(dependencies[key].pop(name))
        views = _candidate(case, dependencies, index)
        write(root / "inspection", views)
    folder = root / side
    folder.mkdir()
    seen = set()
    supplied = repeated = receipts = 0
    for group, files in dependencies.items():
        for path, raw in files.items():
            if side == "B" and (group, path) in ((CHALLENGER, INPUT), (SUPPORT, BEFORE)):
                continue
            supplied += len(raw)
            if raw in seen:
                repeated += len(raw)
            seen.add(raw)
        write(folder / group, files)
        if group in spec.ROLES:
            reports = _receipts(folder / group, group, files)
            receipts += sum(map(len, reports.values()))
            with (folder / group / HANDOFF).open("xb") as stream:
                stream.write(reports[HANDOFF])
    prepared = perf_counter_ns()
    copy = root / (side + "-copy")
    copy.mkdir()
    for group, files in frozen.items():
        paths = list(files) + ([DISPATCH, HANDOFF] if group in spec.ROLES else [])
        write(copy / group, read(folder / group, paths))
    checked = recheck(root, case, side, index, frozen)
    return dict(**checked, decision=spec.READY, differences=[], manual_interventions=0, failures=0,
                supplied_bytes=supplied, repeated_bytes=repeated, reconstructed_bytes=locally_made,
                receipt_bytes=receipts, guide_bytes=sum(map(len, views.values())),
                preparation_ns=prepared - start, verification_ns=perf_counter_ns() - prepared)


def fallback(path, case, index):
    try:
        recheck(path, case, "A", index)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        return dict(decision="hold", fallback=None, reference_error=str(exc))
    return dict(decision="fallback", fallback="verified A only")


def positive(root, case, index):
    path = root / case
    path.mkdir()
    result = dict(case=case, expected="match", decision="hold", fallback=None, reviewer="offline comparison")
    try:
        frozen = freeze(case)
        require(fingerprint(frozen) == spec.ROOTS[case], "reference identity")
        for side in ("A", "B"):
            result[side] = _prepare(path, case, side, index, frozen)
        for key in ("inventory", "binding", "handoffs"):
            require(result["A"][key] == result["B"][key], key + " mismatch")
        result["decision"] = "match"
    except (ValueError, KeyError, TypeError, OSError) as exc:
        result["defect"] = str(exc)
        failed = "B" if "A" in result else "A"
        result[failed] = dict(failures=1, decision="reject", differences=[str(exc)])
        if failed == "B":
            result.update(fallback(path, case, index))
    return result

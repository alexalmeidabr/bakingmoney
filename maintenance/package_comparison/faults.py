"""Replay a single transfer fault on a disposable copy. Keep both originals immutable."""
import json
import os
import stat
from types import SimpleNamespace

from evaluation_archive import upload_name
import review_preparation as prep
from review_recovery import pins

from . import spec
from .compare import _receipts, check_metadata, identical, names, read, regular, require, write
from .packages import DISPATCH, HANDOFF, INPUT, PLAN, digest, encoded, manifest

ROLE = "scenario_e"  # Excluded but still mandatory.
ORIGINAL, MODEL, NOTE = spec.destinations(ROLE)
EXTRA = {"additional-note": ("supplement.md", b"Fictional supplementary discussion.\n"),
         "additional-plan": ("supplement.json", b'{"note":"extra administrative plan"}\n')}


def case_for(name):
    return "targeted-operating_v2" if name in EXTRA else "fresh-operating_v2"


def _mutation(side, name, files):
    outputs = {
        "duplicate": ORIGINAL, "input-overlap": INPUT, "case-alias": ORIGINAL.upper(),
        "reserved-name": "NUL.json", "path-escape": "../escape.json",
        "local-241": "x" * 236 + ".json", "archive-121": "x" * 116 + ".json",
        "archive-metadata": "manifest.json",
    }
    plan = json.loads(files[PLAN])
    if name in outputs:
        plan["outputs"].append(dict(path=outputs[name], format="json"))
    elif name == "wrong-format":
        plan["outputs"][0]["format"] = "text"
    elif name == "stale-plan":
        plan["run_id"] += "-stale"
    elif name in EXTRA:
        key, value = EXTRA[name]
        files[key] = value
    elif name == "missing-original" or (name == "interrupted-copy" and side == "B"):
        files.pop(ORIGINAL)
    elif name == "missing-v2-policy":
        files.pop("economic-review-v2.md")
    elif name == "missing-capture":
        files.pop("source-notes.json")
    elif name == "missing-note":
        files.pop(NOTE)
    elif name == "bad-json":
        files[MODEL] = files[MODEL][:-3]
    elif name == "injected-peer":
        files["peer.json"] = b'{"unauthorized":"peer response"}'
    elif name == "substitution":
        files[ORIGINAL] = files[ORIGINAL].replace(b"Fictional", b"Different", 1)
    elif (name == "copy-corruption" and side == "B") or (name == "reference-damage" and side == "A"):
        files[NOTE] += b"!"
    elif name == "lost-archive":
        files.pop(HANDOFF)
    files[PLAN] = encoded(plan)


def _judge(folder, files, baseline, receipts, link_mode, details):
    plan = prep._json(files[PLAN])
    try:
        if len(receipts) > 500:
            pins(receipts)
    except ValueError:
        return "receipt-limit"
    try:
        if link_mode == "synthetic-stat":
            check_metadata(SimpleNamespace(st_mode=(folder / ORIGINAL).lstat().st_mode, st_nlink=2), ORIGINAL)
        for path in files:
            regular(folder / path)
    except ValueError:
        return "linked"
    if HANDOFF not in files:
        return "archive"
    if set(spec.destinations(ROLE)) - files.keys():
        return "required"
    if "economic-review-v2.md" not in files:
        return "conditional"
    if set(baseline) - files.keys():
        return "dependency"
    extra = sorted(files.keys() - baseline.keys())
    allowed = dict(EXTRA.values())
    if any(allowed.get(k) != files[k] for k in extra):
        return "restricted"
    for output in plan["outputs"]:
        try:
            prep._output_path(folder, output["path"])
        except ValueError:
            return "portable"
        try:
            upload_name(output["path"])
        except ValueError:
            return "archive-name"
    try:
        prep.dispatch_report(folder, plan)
    except ValueError as exc:
        if "duplicates another output" in str(exc):
            return "overlap"
        if "require JSON syntax" in str(exc):
            return "format"
        raise
    if baseline[PLAN] != files[PLAN]:
        return "plan"
    try:
        for k in (ORIGINAL, MODEL):
            prep._json(files[k])
    except ValueError:
        return "syntax"
    if any(files[k] != raw for k, raw in baseline.items()):
        return "changed"
    results = _receipts(folder, ROLE, files, extra)
    if not extra:
        identical(files, results)
    else:
        details["supplemental_handoff"] = json.loads(results[HANDOFF])
    return json.loads(results[HANDOFF])["status"]


def check_link_pair(folder, expected):
    """Only this deliberate, closed two-name probe may be inspected after rejection."""
    paths = (folder / ORIGINAL, folder / "mirror.json")
    left, right = (p.lstat() for p in paths)
    require(all(stat.S_ISREG(s.st_mode) and s.st_nlink == 2 and
                not getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                for s in (left, right)) and os.path.samestat(left, right), "invalid link probe")
    observed = {p.name: p.read_bytes() for p in paths}
    identical(observed, {p.name: expected for p in paths})
    return observed[ORIGINAL]


def observe(root, side, name, folder, *, replay=False):
    """Check all declared files again from the retrieved copy, including allowed extras."""
    require(name in spec.FILE_CASES and side in ("A", "B"), "unknown mutation")
    base = root / case_for(name) / (side + "-copy")
    regular(base.parent, True)
    regular(base, True)
    baseline = {}
    for group in (ROLE, ROLE + "-support"):
        directory = base / group
        regular(directory, True)
        files = read(directory, sorted(p.name for p in directory.iterdir()))
        require(not baseline.keys() & files.keys(), "dependency collision")
        baseline.update(files)
    actual = dict(baseline)
    _mutation(side, name, actual)
    linked = name == "hard-link"
    if not replay:
        write(folder, actual)
        if linked:
            try:
                os.link(folder / ORIGINAL, folder / "mirror.json")
            except PermissionError:
                # Preserve the denial. A synthetic stat exercises the same guard,
                # without claiming that the host permitted a real link.
                with (folder / "link-denied.txt").open("xb") as stream:
                    stream.write(b"PermissionError\n")
    link_mode = None
    regular(folder, True)
    if linked and (folder / "link-denied.txt").exists():
        link_mode = "synthetic-stat"
        observed = read(folder, [*actual, "link-denied.txt"])
        require(observed.pop("link-denied.txt") == b"PermissionError\n", "link probe state")
        identical(observed, actual)
        actual = observed
    elif linked:
        link_mode = "native"
        names(folder, [*actual, "mirror.json"])
        original = check_link_pair(folder, actual[ORIGINAL])
        for path in actual.keys() - {ORIGINAL}:
            regular(folder / path)
        observed = {k: (folder / k).read_bytes() if k != ORIGINAL else original for k in actual}
        identical(observed, actual)
        actual = observed
    else:
        observed = read(folder, actual)
        identical(observed, actual)
        actual = observed
    receipts = manifest(actual)
    if name == "archive-501":
        receipts = [prep._pin(f"item{i}.json", actual[ORIGINAL]) for i in range(501)]
    details = {}
    decision = _judge(folder, actual, baseline, receipts, link_mode, details)
    changes = {k: dict(before=digest(baseline[k]) if k in baseline else None,
                       after=digest(actual[k]) if k in actual else None)
               for k in sorted(actual.keys() | baseline.keys()) if actual.get(k) != baseline.get(k)}
    if link_mode == "native":
        changes["mirror.json"] = dict(linked=ORIGINAL, inspected=True, sha256=digest(actual[ORIGINAL]))
    elif link_mode == "synthetic-stat":
        changes["link-denied.txt"] = dict(permission_denied=True, simulated_link_count=2)
    return dict(**details, decision=decision, reason=decision, differences=changes,
                inventory=manifest(actual), link_mode=link_mode,
                additional=sorted(actual.keys() - baseline.keys()) if decision == spec.READY else [],
                receipt_count=len(receipts), retrieved=not linked, handoff_revalidated=decision == spec.READY,
                original_handoff=digest(baseline[HANDOFF]), binding=json.loads(baseline[DISPATCH])["input_hash"])


def disposition(a, b):
    if a["decision"] != spec.READY:
        return "hold"
    if b["decision"] != spec.READY or a != b:
        return "fallback"
    return "match"

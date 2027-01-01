"""Synthetic inspection only. No worker delivery, runtime configuration or live calls."""

import argparse
import json
from pathlib import Path
import tempfile

from .reference import SECTIONS, check_manual, checked_path, read, receipt, require, snapshot


def encode(value):
    return (json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n").encode()


def inventory(files):
    return {name: receipt(data) for name, data in files.items()}


def seal(files):
    return {**files, "handoff.json": encode(inventory(files))}


def prepare(spec, documents, arm):
    """The only variable is the ordered list of section references."""
    plan = {key: spec[key] for key in ("format", "reference", "reader", "manual", "access", "destination")}
    plan["sections"] = spec["sections"]
    plan["reading"] = spec["orders"][arm]
    plan["inputs"] = inventory(documents)
    return seal({**documents, "navigation.json": encode(plan), "lookup.json": encode(spec["fixture"]),
                 "blank.json": encode(spec["template"])})


def inspect(packet, arm, spec, documents):
    """Read back against the fixed contract, never against a candidate's own inventory alone."""
    names = set(documents) | {"lookup.json", "blank.json", "navigation.json", "handoff.json"}
    require(packet.keys() == names, "inventory")
    check_manual(packet[spec["manual"]], spec)
    require(all(packet[name] == raw for name, raw in documents.items()), "document")
    require(packet["lookup.json"] == encode(spec["fixture"]), "fixture")
    require(packet["blank.json"] == encode(spec["template"]), "template")
    expected = dict(format="offline_reading_order_v1", reference=spec["reference"], reader=194,
                    manual=spec["manual"], access=spec["access"], destination="result.json",
                    inputs=inventory(documents), sections=spec["sections"], reading=list(SECTIONS))
    if arm == "B":
        expected["reading"][1:3] = ["rules", "catalog"]
    else:
        require(arm == "A", "unknown arm")
    require(packet["navigation.json"] == encode(expected), "navigation")
    observed = inventory({k: v for k, v in packet.items() if k != "handoff.json"})
    require(packet["handoff.json"] == encode(observed), "handoff")
    return expected


def compare(pair, spec, documents):
    require(pair.keys() == {"A", "B"}, "pair")
    a, b = [inspect(pair[arm], arm, spec, documents) for arm in ("A", "B")]
    # The receipt is derived from the exact per-arm bytes, so it must also
    # differ. Neither receipt is an instruction or an acceptance decision.
    different = sorted(k for k in pair["A"] if pair["A"][k] != pair["B"][k])
    require(different == ["handoff.json", "navigation.json"], "unexpected differences")
    normalized = dict(b, reading=[b["reading"][i] for i in (0, 2, 1, 3)])
    require(encode(normalized) == encode(a), "non-order change")
    return {"A": a["reading"], "B": b["reading"], "different": different,
            "inventories": {k: inventory(v) for k, v in pair.items()}}


def faults(packet, spec):
    """Recompute receipts after edits so the test cannot pass on a stale receipt alone."""
    files = {k: v for k, v in packet.items() if k != "handoff.json"}
    manual = spec["manual"]
    lines = files[manual].splitlines(keepends=True)
    for name, line in (("missing-paragraph", 280), ("missing-route-note", 251)):
        edited = b"".join(lines[:line - 1] + lines[line:])
        yield name, "manual identity", seal({**files, manual: edited})
    yield "stale-document", "document", seal({**files, "archive-transfer-performance.md": b"old\n"})
    for name, key, value in (
        ("duplicate-pointer", "reading", ["prefix", "rules", "rules", "remainder"]),
        ("no-swap", "reading", list(SECTIONS)),
        ("changed-permission", "access", dict(spec["access"], execute=True)),
        ("reduced-search", "access", dict(spec["access"], search="seed-only")),
        ("redirected-output", "destination", "lookup.json"),
        ("stale-release", "reader", 193),
    ):
        plan = json.loads(files["navigation.json"])
        plan[key] = value
        yield name, "navigation", seal({**files, "navigation.json": encode(plan)})
    plan = json.loads(files["navigation.json"])
    plan["sections"]["catalog"]["last"] = 243
    yield "truncated-pointer", "navigation", seal({**files, "navigation.json": encode(plan)})
    case = json.loads(files["lookup.json"])
    case["arguments"]["query"]["private"] = {"peer": {"answer": "fictional"}}
    yield "nested-private-answer", "fixture", seal({**files, "lookup.json": encode(case)})
    filled = dict(spec["template"], disposition="fictional")
    yield "filled-template", "template", seal({**files, "blank.json": encode(filled)})
    yield "case-alias", "inventory", seal({**files, "LOOKUP.json": files["lookup.json"]})
    yield "broken-handoff", "handoff", {**packet, "handoff.json": b"{}"}


def probes(pair, spec, documents):
    results = {}
    for name, reason, packet in faults(pair["B"], spec):
        try:
            compare({"A": pair["A"], "B": packet}, spec, documents)
        except ValueError as exc:
            observed = str(exc)
        else:
            observed = "accepted"
        require(observed == reason, f"unexpected probe outcome: {name} ({observed})")
        results[name] = dict(expected=reason, observed=observed)
    require(len(results) == 14, "probe coverage")
    return results


def directory(path, names):
    checked_path(path, directory=True)
    require({p.name for p in path.iterdir()} == set(names), "directory inventory")


def readback(root, baseline):
    spec, documents, evidence = baseline
    pair = {}
    for arm in ("A", "B"):
        folder = root / arm
        names = set(documents) | {"lookup.json", "blank.json", "navigation.json", "handoff.json"}
        directory(folder, names)
        pair[arm] = {name: read(folder / name) for name in sorted(names)}
    comparison = compare(pair, spec, documents)
    return dict(format=spec["format"], status="offline match", comparison=comparison,
                authority=evidence, probes=probes(pair, spec, documents),
                pilot="hold", dispatch=False, reading_time=None, measurement=None,
                holds=["recurring avoidable lookup cost unproven", "external originals",
                       "native Windows link evidence separate", "private host isolation unverified",
                       "no pilot authorization"])


def verify(root):
    directory(root, {"A", "B", "comparison.json"})
    report = readback(root, snapshot())
    require(read(root / "comparison.json") == encode(report), "report drift")
    return report


def build(root):
    directory(root, set())
    baseline = snapshot()
    spec, documents, _ = baseline
    pair = {arm: prepare(spec, documents, arm) for arm in ("A", "B")}
    # Reject unexpected filenames, content or substituted outputs before
    # creating either folder. Recheck the actual bytes after staging.
    compare(pair, spec, documents)
    for arm, packet in pair.items():
        folder = root / arm
        folder.mkdir()
        for name, raw in packet.items():
            with (folder / name).open("xb") as stream:
                stream.write(raw)
    report = readback(root, baseline)
    with (root / "comparison.json").open("xb") as stream:
        stream.write(encode(report))
    return verify(root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", type=Path, help="check an existing independent copy without modifying it")
    args = parser.parse_args()
    if args.verify is None:
        root = Path(tempfile.mkdtemp(prefix="bm-order-"))
        print(f"Retained inspection directory: {root}", flush=True)
        report = build(root)
    else:
        report = verify(args.verify)
    print(json.dumps(dict(status=report["status"], pilot=report["pilot"], probes=len(report["probes"]),
                          comparison=receipt(encode(report))), sort_keys=True))


if __name__ == "__main__":
    main()

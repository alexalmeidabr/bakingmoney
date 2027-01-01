"""Run or independently replay the offline package comparisons."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import tempfile
from time import perf_counter_ns

from maintenance.role_materials import guides
from review_preparation import _json
from . import faults, gates, spec
from .compare import (BEFORE, CHALLENGER, SUPPORT, identical, names, positive, read,
                      recheck, regular, require)
from .packages import DISPATCH, HANDOFF, INPUT, digest, encoded, fingerprint, freeze

METRICS = ("supplied_bytes", "repeated_bytes", "reconstructed_bytes", "guide_bytes",
           "receipt_bytes", "preparation_ns", "verification_ns", "manual_interventions", "failures")
ERRORS = (ValueError, KeyError, TypeError, OSError, IndexError, OverflowError)
UNKNOWN = ["reading_time", "host_time", "queue_time", "tool_receipts", "tokens", "billing",
           "payload_preparation", "economic_challenge", "final_dry_run", "end_to_end_benefit"]


def score(name, a, b):
    result = faults.disposition(a, b)
    actual = a["decision"], b["decision"], result
    require(actual == spec.FILE_CASES[name], f"{name}: unexpected outcomes {actual}")
    return result


def _retrieved(root, case, side):
    frozen = freeze(case)
    require(fingerprint(frozen) == spec.ROOTS[case], "changed reference")
    path = root / case / (side + "-copy")
    return {k: read(path / k, [*v, *([DISPATCH, HANDOFF] if k in spec.ROLES else [])])
            for k, v in frozen.items()}


def _probes(root, report, *, replay):
    examples = {}
    folder = root / "probes"
    if not replay:
        folder.mkdir()
    regular(folder, True)
    for name, expected in spec.FILE_CASES.items():
        case = faults.case_for(name)
        row = dict(source=case, expected=list(expected), fallback=None)
        report["files"][name] = row
        for side in "AB":
            row[side] = faults.observe(root, side, name, folder / (name + side), replay=replay)
        row["decision"] = score(name, row["A"], row["B"])
        if row["decision"] == "fallback":
            row["fallback"] = "A only after final independent reference check"
    names(folder, [n + side for n in spec.FILE_CASES for side in "AB"])
    for name, expected in spec.GATES.items():
        case = gates.case_for(name)
        row = dict(source=case, expected=expected)
        report["gates"][name] = row
        for side in "AB":
            if (case, side) not in examples:
                examples[case, side] = _retrieved(root, case, side)
            row[side] = gates.observe(examples[case, side], name)
            require(row[side]["decision"] == expected, f"{name} {side} unexpected gate")
        require(row["A"] == row["B"], "divergent inputs or dispositions")
        row["decision"] = expected


def private_warnings(frozen):
    return {Path(k).stem: doc["warning"] for k, raw in frozen["private"].items()
            if (doc := _json(raw))["warning"]}


def header(index):
    return dict(reference=spec.BASE, roots=spec.ROOTS, reviewer="offline mechanical comparison only",
                unknown=UNKNOWN, generator=guides.GENERATOR, external_holds=index["external_holds"])


def _durations(obj, keys):
    require(all(type(obj[k]) is int and obj[k] >= 0 for k in keys), "invalid local duration")


def validate_header(report, index):
    require(encoded({k: report[k] for k in header(index)}) == encoded(header(index)), "changed scope")


def validate_result(case, result, frozen):
    """Recount the closed inventory independently of preparation counters."""
    meta = dict(case=case, expected="match", decision="match", fallback=None, reviewer="offline comparison")
    require(set(result) == {*meta, "A", "B"} and all(result[k] == v for k, v in meta.items()),
            "inconsistent comparison decision")
    for side in "AB":
        row = result[side]
        _durations(row, ("preparation_ns", "verification_ns"))
        made = {(CHALLENGER, INPUT), (SUPPORT, BEFORE)} if side == "B" else set()
        incoming = [v for k, files in frozen.items() for n, v in files.items() if (k, n) not in made]
        size = sum(map(len, incoming))
        checks = dict(decision=spec.READY, differences=[], manual_interventions=0, failures=0, retrieved=True,
                      supplied_bytes=size, repeated_bytes=size - sum(map(len, set(incoming))),
                      reconstructed_bytes=sum(len(frozen[k][n]) for k, n in made),
                      receipt_bytes=sum(p["bytes"] for role in spec.ROLES for p in row["inventory"][role]
                                        if p["path"] in (HANDOFF, DISPATCH)),
                      guide_bytes=sum(g["bytes"] for g in row["guides"]))
        require(set(row) == {*checks, "preparation_ns", "verification_ns", "inventory", "guides",
                             "handoffs", "binding"} and encoded({k: row[k] for k in checks}) == encoded(checks),
                f"{side} decision, failure or byte-count discrepancy")


def _final_inventory(root, report, index, replay):
    """Check all closed files again after the last probe, including fallback references."""
    for case in spec.CASES:
        path = root / case
        names(path, ("A", "A-copy", "B", "B-copy", "inspection"))
        frozen = freeze(case)
        require(fingerprint(frozen) == spec.ROOTS[case], "changed reference")
        result = report["packages"][case]
        validate_result(case, result, frozen)
        if replay:
            require(report["private_warnings"][case] == private_warnings(frozen), "missing private warning")
        else:
            report["private_warnings"][case] = private_warnings(frozen)
        for side in "AB":
            row = result[side]
            if replay:
                actual = recheck(path, case, side, index, frozen)
                for k, v in actual.items():
                    require(encoded(row[k]) == encoded(v), f"{case} {side} {k} changed")
            for suffix in ("", "-copy"):
                source = path / (side + suffix)
                names(source, frozen)
                for group, files in frozen.items():
                    records = row["inventory"][group]
                    actual = read(source / group, [*files, *([DISPATCH, HANDOFF] if group in spec.ROLES else [])])
                    identical(actual, files)
                    require([(p["path"], p["bytes"], p["sha256"]) for p in records] ==
                            [(k, len(v), digest(v)) for k, v in actual.items()], "late inventory corruption")
        require(result["A"]["inventory"] == result["B"]["inventory"], "inventory drift")
        views = read(path / "inspection", [role + ".json" for role in spec.ROLES])
        require(result["B"]["guides"] == [dict(path=n, sha256=digest(raw), bytes=len(raw))
                                          for n, raw in views.items()], "guide drift")


def _replay_probes(root, report):
    replayed = dict(files={}, gates={})
    _probes(root, replayed, replay=True)
    for k in replayed:
        require(encoded(replayed[k]) == encoded(report[k]), k + " failed reproduction")


def final_check(root, report, index):
    """If the last pass detects drift, prove A again before reporting any fallback."""
    try:
        _final_inventory(root, report, index, False)
    except ERRORS:
        # A report discrepancy alone, or uncertainty on either reference copy,
        # cannot establish candidate-only damage. Do not repair either tree.
        report["status"] = "hold"
        failed = set()
        for case in spec.CASES:
            row = report["packages"][case]
            for side in "AB":
                try:
                    recheck(root / case, case, side, index)
                except ERRORS as error:
                    failed.add(side)
                    row[side].update(decision="reject", failures=1, differences=[str(error)], retrieved=False)
                    row.update(decision="hold", defect=str(error))
        if failed == {"B"}:
            report["status"] = "fallback"
            for row in report["packages"].values():
                if row["B"]["failures"]:
                    row.update(decision="fallback", fallback="verified A only")
        raise
    _replay_probes(root, report)
    names(root, [*spec.CASES, "probes"])


def summary(report):
    result = dict(status=report["status"], reference=spec.BASE, packages=len(report["packages"]),
                  files=len(report["files"]), gates=len(report["gates"]), unknown=UNKNOWN)
    if report["status"] != "match":
        return dict(result, error=report.get("error", "incomplete"))
    for side in "AB":
        rows = [r[side] for r in report["packages"].values()]
        result[side] = {k: sum(row[k] for row in rows) for k in METRICS}
        result[side]["handoffs"] = sum(len(row["handoffs"]) for row in rows)
        result[side]["file_rejections"] = sum(r[side]["decision"] != spec.READY for r in report["files"].values())
    result["file_decisions"] = dict(Counter(r["decision"] for r in report["files"].values()))
    result["gate_decisions"] = dict(Counter(r["decision"] for r in report["gates"].values()))
    result["link_check"] = [report["files"]["hard-link"][s]["link_mode"] for s in "AB"]
    result["draft_limitations_per_side"] = sum(len(v) for v in report["private_warnings"].values())
    result["index_ns"] = report["index_ns"]
    result["probe_ns"] = report["probe_ns"]
    result["final_check_ns"] = report["final_check_ns"]
    return result


def run(root):
    names(root, [])
    report = dict(status="hold", packages={}, files={}, gates={}, private_warnings={})
    try:
        start = perf_counter_ns()
        index = guides.inventory()
        report.update(header(index), index_ns=perf_counter_ns() - start)
        for case in spec.CASES:
            result = positive(root, case, index)
            report["packages"][case] = result
            if result["decision"] == "fallback":
                # The affected A was checked by positive(). An earlier reference
                # may since have changed, in which case hold the whole batch.
                for previous in report["packages"]:
                    if previous != case:
                        recheck(root / previous, previous, "A", index)
                report["status"] = "fallback"
            require(result["decision"] == "match", case + ": " + result.get("defect", "unexpected hold"))
        start = perf_counter_ns()
        _probes(root, report, replay=False)
        report["probe_ns"] = perf_counter_ns() - start
        start = perf_counter_ns()
        final_check(root, report, index)
        report["final_check_ns"] = perf_counter_ns() - start
        report["status"] = "match"
    except ERRORS as error:
        report["error"] = str(error)
    raw = encoded(report)
    with (root / "report.json").open("xb") as stream:
        stream.write(raw)
    require((root / "report.json").read_bytes() == raw, "report readback")
    return dict(summary(report), report_sha256=digest(raw))


def verify(root):
    """Recompute receipts and every decision without writing or trusting recorded success."""
    names(root, [*spec.CASES, "probes", "report.json"])
    regular(root / "report.json")
    raw = (root / "report.json").read_bytes()
    report = _json(raw)
    index = guides.inventory()
    validate_header(report, index)
    _durations(report, ("index_ns", "probe_ns", "final_check_ns"))
    require(set(report) == {*header(index), "status", "packages", "private_warnings", "files", "gates",
                            "index_ns", "probe_ns", "final_check_ns"}
            and report["status"] == "match" and list(report["packages"]) == list(spec.CASES)
            and list(report["private_warnings"]) == list(spec.CASES),
            "reference, coverage or report mismatch")
    _final_inventory(root, report, index, True)
    _replay_probes(root, report)
    require((root / "report.json").read_bytes() == raw, "report changed during replay")
    return dict(status="reproduced", reference=spec.BASE, report_sha256=digest(raw),
                role_pairs=len(spec.CASES) * len(spec.ROLES), files=len(spec.FILE_CASES), gates=len(spec.GATES))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--retain", action="store_true")
    mode.add_argument("--verify", type=Path, metavar="RETAINED_DIRECTORY")
    args = parser.parse_args(argv)
    try:
        if args.verify:
            out = verify(args.verify)
        elif args.retain:
            root = Path(tempfile.mkdtemp(prefix="bm-2c3-"))
            print(str(root), file=sys.stderr, flush=True)
            out = run(root)
        else:
            with tempfile.TemporaryDirectory(prefix="bm-2c3-") as work:
                out = run(Path(work))
    except ERRORS as exc:
        out = dict(status="hold", error=str(exc))
    print(json.dumps(out, indent=2))
    return 0 if out["status"] in ("match", "reproduced") else 1


if __name__ == "__main__":
    sys.exit(main())

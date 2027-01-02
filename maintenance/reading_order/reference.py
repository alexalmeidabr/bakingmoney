"""Read the approved checkout and the closed, fictional 2D.1 specification."""

import json
from pathlib import Path
import re
import stat

from maintenance.role_materials import authority
from maintenance.work_reference import catalog
from maintenance.work_reference.inventory import HERE, ROOT, digest


# Review new pins independently. Never recompute expectations from a candidate.
LAYOUT_SHA256 = "fbd75cded377e59f87c33e1da72ef6d4356176f3379f9d70f191f3c980759e42"
REFERENCE = "8d0d2b136e16e06b063f32837962f626ca76678f"
INDEX_PINS = {
    "baseline.tsv": "3fe06e1dae85f1bc0a129fcd9ffe4af8a7e2998c605fc2ee888495e4238828b2",
    # Step 9.1 changes only the D39 and D85 code comparisons. The document
    # baseline and layout remain at #198. Replay prior reports on their own revision.
    "reviewed.tsv": "8b745ca77c05987acc001e0c87569d8b5361ac75298bcdb0f61020740ed0ac60",
}
SECTIONS = ("prefix", "catalog", "rules", "remainder")
HEADINGS = (b"## 3. Complete named-tool catalog", b"## 4. Arguments and validation", b"## 5. Examples")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def receipt(data):
    return {"bytes": len(data), "sha256": digest(data)}


def checked_path(path, *, directory=False):
    """Fixed names in a trusted, stationary local copy only."""
    info = path.lstat()
    regular = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    require(regular and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            "unsupported file or directory alias")
    if not directory:
        require(info.st_nlink == 1, "unsupported file link count")


def read(path):
    checked_path(path)
    return path.read_bytes()


def layout():
    # Only the development fixture permits Git's Windows checkout conversion.
    raw = read(Path(__file__).with_name("layout.json"))
    lf = raw.replace(b"\r\n", b"\n")
    require(raw in (lf, lf.replace(b"\n", b"\r\n")) and digest(lf) == LAYOUT_SHA256,
            "unreviewed reading layout")
    return json.loads(lf)


def check_manual(raw, spec):
    require(receipt(raw) == {k: spec[k] for k in ("bytes", "sha256")}, "manual identity")
    lines = raw.splitlines(keepends=True)
    require(len(lines) == 401, "manual length")
    starts = [1]
    for heading in HEADINGS:
        matches = [i for i, line in enumerate(lines, 1) if line.rstrip(b"\n") == heading]
        require(len(matches) == 1, "manual heading")
        starts.extend(matches)
    require(starts == [1, 103, 253, 286], "section boundaries")
    for key, first, end in zip(SECTIONS, starts, starts[1:] + [len(lines) + 1], strict=True):
        span = b"".join(lines[first - 1:end - 1])
        require(spec["sections"][key] == dict(first=first, last=end - 1, **receipt(span)),
                "section identity")


def check_catalog(manual, bridge):
    """Compare the actual tables to literal declarations without importing the server."""
    endpoints, keys, generic = catalog.declarations(bridge)
    require((len(endpoints), len(keys)) == (107, 20), "registry counts")
    require(generic["name"] == "call_bakingmoney_api" and catalog.same_contract(
        generic["annotations"], {"readOnlyHint": False, "destructiveHint": True}), "generic boundary")
    lines = manual.decode("utf-8").splitlines()
    rows = [re.fullmatch(r"\| `([^`]+)` \| `([^`]+)` \| `([^`]+)` \|", line)
            for line in lines[111:218]]
    require(all(rows) and [row.groups() for row in rows] == endpoints, "named registry drift")
    require(lines[221:241] == [f"| `{key}` |" for key in sorted(keys)], "query registry drift")
    require(lines[283].startswith(f"`{generic['name']}` accepts "), "generic reference")


def snapshot():
    spec = layout()
    # Bind the #198 source list and the reviewed checkout controls before the
    # shared inventory follows paths from that list. Both indexes use LF.
    for name, expected in INDEX_PINS.items():
        require(digest(read(HERE / name)) == expected, f"reference index drift: {name}")
    index = authority.inventory()
    require(spec["reference"] == REFERENCE and spec["reader"] == index["reader"] == 194,
            "unreviewed release")
    require(index["external_holds"] == ["pilot", "project"], "external scope")
    # Keep whole documents in each inspection copy. The administrative source
    # index and duty evidence stay outside the two views.
    files = {}
    for key, entry in index["sources"].items():
        if entry["status"] not in {"canonical", "role contract", "conditional policy"} and key != "batch":
            continue
        path = ROOT / entry["path"]
        data = read(path)
        require(entry["verified_checkout"] and receipt(data) == {k: entry[k] for k in ("bytes", "sha256")},
                "source changed during inspection")
        require(path.name not in files, "duplicate document")
        files[path.name] = data
    require(len(files) == 20 and set(index["canonical"]) <= files.keys(), "document set")
    manual = files[spec["manual"]]
    check_manual(manual, spec)
    bridge = read(catalog.BRIDGE)
    require(digest(bridge) == index["sources"]["bridge"]["sha256"], "bridge changed")
    check_catalog(manual, bridge)

    # Keep conditional and historical references attached to their own scopes.
    spans = {name: row for name, row in index["sections"].items() if row["source"] == "mcp"}
    ids = {"05", "07", "75", "76"}.union(*(row["duties"] for row in spans.values()))
    evidence = dict(reference=REFERENCE, index_pins=INDEX_PINS, reader=index["reader"], sources=index["sources"],
                    external_holds=index["external_holds"], sections=spec["sections"],
                    manual_coverage=spans, duties={i: index["duties"][i] for i in sorted(ids)},
                    canonical=index["canonical"], contracts=index["contracts"],
                    named_endpoints=107, generic=catalog.GENERIC, query_keys=20)
    return spec, files, evidence

"""Run from the repository root with python -m maintenance.work_reference.build."""
import argparse
from collections import defaultdict
from pathlib import Path
import tempfile

from . import catalog, inventory
from .inventory import HERE, STAGES, VERSIONS, control, owner


# Navigation only. These groups are not dispatch roles, dependencies or executable gates.
READING = [
    ("Administrator", "01 02 03 07 83 90", "Authority, actual Base, original release and authorized route"),
    ("Fresh full", "10 11 31 33 41 42", "Isolation through seal, then administrative lineage"),
    ("Targeted", "94 12 13 68 14 15 16 92", "Issue and revision, intake, formal gates and final comparison"),
    ("Other requests", "67 17 81 18 82", "Initial, unchanged variables, overlay or historical scope"),
    ("Coordinator", "06 43 69 71 08 44 98 72 73 53", "Current queue, private contracts, originals and measured transfers"),
    ("Research and verification", "19 20 21 22 97 23 59 24 25", "Independent discovery, complete candidate and formal evidence gate"),
    ("Variables and lead", "93 86 99 26 27 28 60 61 62 09 29 30 31 32", "Common Base, three reviews, adjudication and exact preflight"),
    ("Model authors", "66 33 58 34 35 36 37 38 63 84 64 85", "Applicable economic contract and three paths per author"),
    ("Independent audit", "39 40 65 88 41 42 91", "Actual aggregate, challenge, adjudication and applicable seal"),
    ("Recovery", "77 45 95 46 47 48 49 70 89", "Separate authority for the exact operation"),
    ("Publication and reporting", "50 51 52 87 54 80 81 55 56", "Preview or authorized commit, readback and effective comparison"),
    ("Maintenance", "04 05 76 78 57 74 75 79 96", "Source adoption, discovery, tooling and test boundaries"),
]


def ref(path, first, last, label):
    if path.startswith("@"):
        return f"{label} L{first}–{last} (external)"
    return (f"[{label} L{first}–{last}](https://github.com/alexalmeidabr/bakingmoney/"
            f"blob/{inventory.REVISION}/{path}#L{first}-L{last})")


def manifest(docs):
    methods, assignments = inventory.dependencies()
    names = {Path(row["path"]).name: key for key, row in docs.items()}
    lines = [
        "## Dependency manifest",
        "",
        "The table lists the complete canonical Git files at the inspected revision. Use the actual",
        "run’s exact originals and separate cutoff pin. These reference hashes are never startup inputs.",
        "",
        "| Complete canonical file | Git bytes | SHA-256 |",
        "| --- | ---: | --- |",
    ]
    for name in methods:
        row = docs[names[name]]
        lines.append(f"| [{name}](../../{row['path']}) | {row['bytes']} | `{row['sha256']}` |")
    lines.extend(["", "| Existing dispatch roles | Additional complete document |",
                  "| --- | --- |"])
    groups = defaultdict(list)
    for role, name in assignments:
        groups[name].append(f"`{role}`")
    for name, roles in groups.items():
        row = docs[names[name]]
        lines.append(f"| {', '.join(roles)} | [{name}](../../{row['path']}) |")
    lines.extend([
        "",
        "Keep all other dependencies, including the applicable role and policy versions, adoption",
        "manifests, instructions, independent requirements and observed capabilities, sources and cited",
        "captures, prior verified handoffs, role inputs, every original output destination and companions.",
        "The [source inventory](baseline.tsv) lists exact reference identities separately. Only the",
        "three supporting contracts have the limited supporting digest convention. Archive originals",
        "remain exact. A reference hash cannot establish adoption or replace a missing dependency.",
        "",
    ])
    return lines


def prior_locations(ranges):
    # Consecutive locations for this duty share one compact source reference.
    segments = []
    for doc, first, last in ranges:
        if segments and (segments[-1][0], segments[-1][2]) == (doc, first - 1):
            first = segments.pop()[1]
        segments.append((doc, first, last))
    return ", ".join(f"{key} {first}–{last}" for key, first, last in segments)


ORIGINAL_RANGES = {
    "work_review_preflight.py:check_startup": (67, 108),
    "economic_contract_compatibility.py:check_submission": (162, 281),
    "review_preparation.py:dispatch_report": (238, 239),
    "review_preparation.py:handoff_report": (242, 289),
}


def render_index(data):
    docs, duties, spans, locations = data
    if {key for _, ids, _ in READING for key in ids.split()} != duties.keys():
        raise ValueError("unreachable or unknown duty in reading order")
    lines = [
        "# Work review duty index",
        "",
        f"**Offline review of {inventory.REVISION[:7]}** · {len(duties)} duties · {len(spans)} source ranges",
        "",
        "This navigation aid is outside the runtime and Project Sources. Keep full reading, independent",
        "discovery and the original review gates. No row proves reading, authority or completion.",
        "If sources conflict, preserve both and hold the affected work. See the [review notes](README.md)",
        "for exceptions and unverified attachments. Use [source keys](baseline.tsv) to read the ranges.",
        "The [coverage map](coverage.tsv) gives every prior",
        "location. All clauses remain verbatim in their original sources, including example qualifications.",
        "",
        "## Reading order by task",
        "",
        "Use the applicable branch alongside the shared stages. Start with the accountable role and",
        "trigger. A label gives context only. It never allows an omission or adds a dispatch role.",
        "",
        "| Reader or branch | Start here | Focus |",
        "| --- | --- | --- |",
    ]
    for reader, ids, focus in READING:
        links = " · ".join(f"[{key}](#d{key})" for key in ids.split())
        lines.append(f"| {reader} | {links} | {focus} |")
    lines.extend(["", " · ".join(f"[{s}](#{s.lower()})" for s in STAGES), ""])
    lines.extend(manifest(docs))
    for stage in STAGES:
        lines.extend([f"## {stage}", ""])
        for key, row in duties.items():
            if row["stage"] != stage:
                continue
            doc, start, end = owner(row, locations[key])
            path = docs[doc]["path"]
            source = ref(path, start, end, Path(path).name.lstrip("@"))
            code, symbol = row["control"].split(":")
            node = control(row["control"])
            # Published links target REVISION. The separate review lock still checks
            # the full current implementation and its current source location.
            start_line, end_line = ORIGINAL_RANGES.get(row["control"], (node.lineno, node.end_lineno))
            implementation = ref(code, start_line, end_line, f"`{symbol}`")
            lines.extend([
                f"### D{key}",
                "",
                f"**{row['role']}** · {row['when']} · {row['status']} · {row['route']}",
                "",
                row["duty"],
                "",
                f"- **Readers** · {row['audience']}",
                f"- **Version** · {VERSIONS[row['version']]}",
                f"- **Evidence** · {row['evidence']}",
                f"- **Stop** · {row['stop']}",
                f"- **Review** · {row['criterion']}",
                f"- **Owner** · {source}",
                f"- **Control to inspect** · {implementation}",
                f"- **Source ranges** · {prior_locations(locations[key])}",
                "",
            ])
    return "\n".join(lines)


def render(external=None):
    data = inventory.inventory(external=external)
    return {"catalog.md": catalog.render().encode(), "index.md": render_index(data).encode()}


def emit(outputs, write=False, directory=HERE):
    for name, data in outputs.items():
        path = directory / name
        if write:
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
                tmp.write(data)
            Path(tmp.name).replace(path)
        elif not path.is_file() or path.read_bytes() != data:
            raise ValueError(f"{name} differs from a clean rebuild")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="replace only the two staged views")
    parser.add_argument("--project", type=Path, help="optional supplied Project text snapshot")
    parser.add_argument("--pilot", type=Path, help="optional extracted pilot text snapshot")
    args = parser.parse_args()
    external = {k: v for k, v in vars(args).items() if k != "write" and v}
    try:
        emit(render(external), args.write)
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))
    print("Staged views written." if args.write else "Clean rebuild matches both staged views.")
    for key in ("project", "pilot"):
        print(key, "text snapshot matched" if key in external else "external text unchecked")
    print("Project attachment bytes and independent human review remain separate checks.")


if __name__ == "__main__":
    main()

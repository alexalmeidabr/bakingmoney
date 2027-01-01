"""Derive the two standalone economic paragraphs and the complete bridge tables."""
import argparse
from pathlib import Path
import re

from . import catalog
from .inventory import ROOT
from maintenance.work_releases.build import document_paths
from economic_review import METHOD_FILES


def replace_once(text, pattern, replacement):
    result, count = re.subn(pattern, lambda _: replacement, text, flags=re.MULTILINE)
    if count != 1:
        raise ValueError(f"Expected one excerpt boundary for {pattern!r}")
    return result


def notices(owner):
    title = "## Effective economic contract\n\n"
    if owner.count(title) != 1:
        raise ValueError("Missing or repeated economic contract heading")
    full, safeguards, _ = owner.split(title)[1].split("\n\n", 2)
    if (not full.startswith("**Full v2 Work submissions.** ") or
            not safeguards.startswith("**Economic safeguards** ") or "\n" in full + safeguards):
        raise ValueError("Check economic excerpts against the approved contract")
    return full, safeguards


def guide(text):
    rows, _ = catalog.discover()
    text = replace_once(text, r"It exposes \*\*\d+ named operations\*\*",
                        f"It exposes **{len(rows)} named operations**")
    text = replace_once(text, r"returns \*\*\d+ tools\*\* covering \d+ named endpoint tools",
                        f"returns **{len(rows)+1} tools** covering {len(rows)} named endpoint tools")
    start, end = "<!-- BEGIN BRIDGE CATALOG -->", "<!-- END BRIDGE CATALOG -->"
    if text.count(start) != 1 or text.count(end) != 1 or text.index(start) >= text.index(end):
        raise ValueError("Check bridge boundaries")
    block = start + catalog.render().split(start)[1].rstrip("\n")
    return replace_once(text, start + r"[\s\S]*?" + end, block)


def render(root=ROOT):
    first, second = notices((root / "docs/economic-review.md").read_text(encoding="utf-8"))
    results = {}
    for rel in document_paths():
        if Path(rel).name not in METHOD_FILES:
            continue
        path = root / rel
        text = path.read_bytes().decode("utf-8")
        if "\r" in text:
            raise ValueError(f"Unexpected checkout bytes for {rel}")
        prefix = "../" if path.parent.name == "methodology" else ""
        link = (f" See [contract]({prefix}economic-review.md#effective-economic-contract)"
                f" and [source adoption]({prefix}project-sources.md).")
        text = replace_once(text, r"^\*\*Full v2 Work submissions\.\*\* .+$", first + link)
        text = replace_once(text, r"^\*\*Economic safeguards\*\* .+$", second)
        if path.name == "BakingMoney_MCP_Documentation.md":
            text = guide(text)
        results[path] = text.encode("utf-8")
    return results


def check(write=False):
    for path, output in render().items():
        if path.read_bytes() != output:
            if not write:
                raise ValueError(f"Generated excerpt differs in {path.name}")
            path.write_bytes(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="regenerate in a disposable candidate checkout")
    check(parser.parse_args().write)

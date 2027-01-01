"""Audit this release against #193 using local Git. Never change either source."""
import csv
from collections import defaultdict
from hashlib import sha256
import re
import subprocess

from . import inventory, excerpts
from .inventory import ROOT, HERE, indexed, table, verify_source

BASE = "94e9bb8e42f9d1e549df655a9263c5cc9ae2b87d"
# Independent reader's digest of the 18 changed guide paths and checkout rules.
# Text equivalence does not imply human approval or Project attachment identity.
REVIEW = "9b9629c2665324c8fb565f8f4d346957184e618d538dfc86d6febee771bfcaa4"
REASONS = {"reading", "order", "approval", "target", "fresh", "contract",
           "notice", "catalog", "settings", "authors", "release"}


def prior(path):
    return subprocess.check_output(["git", "show", f"{BASE}:{path}"], cwd=ROOT)


def rows(name):
    lines = prior(f"maintenance/work_reference/{name}.tsv").decode("utf-8").splitlines()
    return list(csv.DictReader(lines, delimiter="\t"))


def bounds(span):
    if not re.fullmatch(r"[1-9]\d*-[1-9]\d*", span):
        raise ValueError(f"Bad transition range {span}")
    return tuple(map(int, span.split("-")))


def compare(key, old, new, edits, prior_ids, current_ids):
    """Match unchanged lines one-to-one and changed passages in both directions."""
    a = b = 1
    mapped = {}

    def same(stop, target):
        if stop - a != target - b or old[a-1:stop-1] != new[b-1:target-1]:
            raise ValueError(f"Unmapped text in {key} at {a}/{b}")
        for i in range(a, stop):
            j = i - a + b
            if not prior_ids[i] <= current_ids[j]:
                raise ValueError(f"Lost duty at {key}:{i}")
            mapped[i] = (j, j)

    for edit in edits:
        i, j = bounds(edit["original"])
        x, y = bounds(edit["candidate"])
        if not (a <= i <= j <= len(old) and b <= x <= y <= len(new)):
            raise ValueError(f"Broken or overlapping transition for {key}")
        same(i, x)
        if old[i-1:j] == new[x-1:y] or edit["reason"] not in REASONS:
            raise ValueError(f"Unexplained transition for {key}")
        duties = set(edit["duties"].split(","))
        for pos in range(i, j+1):
            if not prior_ids[pos] <= duties:
                raise ValueError(f"Lost original duty at {key}:{pos}")
            mapped[pos] = (x, y)
        if any(not duties <= current_ids[pos] for pos in range(x, y+1)):
            raise ValueError(f"Missing destination for {key}:{x}")
        a, b = j+1, y+1
    same(len(old)+1, len(new)+1)
    return mapped


def duties_per_line(spans):
    result = defaultdict(dict)
    for row in spans:
        ids = set(row["duties"].split(","))
        for i in range(int(row["first"]), int(row["last"])+1):
            result[row["source"]][i] = ids
    return result


def source_changes(previous, docs):
    """Report each changed body or checkout rule using the two verified inventories."""
    columns = ["key", "path", "release", "git_bytes", "git_sha256", "windows_bytes", "windows_sha256"]
    lines = ["\t".join(columns)]
    for key in sorted(docs):
        if previous[key] == docs[key]:
            continue
        for release, row in (("193", previous[key]), ("194", docs[key])):
            size, sha = row["bytes"], row["sha256"]
            win_size = size if row["windows_bytes"] == "-" else row["windows_bytes"]
            win_sha = sha if row["windows_sha256"] == "-" else row["windows_sha256"]
            lines.append("\t".join([key, row["path"], release, size, sha, win_size, win_sha]))
    return ("\n".join(lines) + "\n").encode()


def check():
    docs, duties, current, _ = inventory.inventory()
    previous = indexed(rows("baseline"), "key")
    old_duties = indexed(rows("duties"), "id")
    old_ids, new_ids = map(duties_per_line, (rows("coverage"), current))
    if docs.keys() != previous.keys() or duties.keys() != old_duties.keys():
        raise ValueError("Source or duty set changed")
    by_key = defaultdict(list)
    for row in table(HERE / "changes.tsv", "source original candidate reason duties"):
        key = row["source"]
        if key not in docs or key in inventory.EXTERNAL:
            raise ValueError("Unknown or external change")
        by_key[key].append(row)

    spans = {}
    reviewed = {".gitattributes": (ROOT / ".gitattributes").read_bytes().replace(b"\r\n", b"\n")}
    for key, doc in docs.items():
        path = doc["path"]
        if previous[key]["path"] != path:
            raise ValueError(f"Source identity changed for {key}")
        if key in inventory.EXTERNAL:
            if previous[key] != doc or old_ids[key] != new_ids[key]:
                raise ValueError(f"External baseline changed for {key}")
            continue
        old = prior(path)
        verify_source(previous[key], old)
        # inventory() has already checked the complete raw checkout against its
        # exact digest and length. Use Git lines only for this editorial comparison.
        raw = (ROOT / path).read_bytes()
        new = raw if inventory.digest(raw) == doc["sha256"] else raw.replace(b"\r\n", b"\n")
        if inventory.digest(new) != doc["sha256"]:
            raise ValueError(f"Cannot recover Git text for {key}")
        if old != new:
            reviewed[path] = new
        spans[key] = compare(key, old.splitlines(keepends=True), new.splitlines(keepends=True),
                             by_key.get(key, ()), old_ids[key], new_ids[key])
        if path.endswith(".md") and old != new:
            for dest in re.findall(r"\]\(([^)# ]+)", new.decode()):
                if "://" not in dest:
                    target = (ROOT / path).parent.joinpath(dest).resolve()
                    if not target.is_relative_to(ROOT) or not target.is_file():
                        raise ValueError(f"Unresolved link in {path} to {dest}")

    for key, previous_row in old_duties.items():
        src, span = previous_row["owner"].split(":")
        if src in spans:
            a, b = bounds(span)
            previous_row["owner"] = f"{src}:{spans[src][a][0]}-{spans[src][b][1]}"
        if previous_row != duties[key]:
            raise ValueError(f"Changed owner or obligation D{key}")
    digest = sha256("".join(f"{p}\t{sha256(raw).hexdigest()}\n"
                            for p, raw in sorted(reviewed.items())).encode()).hexdigest()
    if digest != REVIEW:
        raise ValueError("Repeat independent comparison for the changed source set")
    if (HERE / "sources.tsv").read_bytes() != source_changes(previous, docs):
        raise ValueError("Check the two release inventories against sources.tsv")
    excerpts.check()
    return len(docs), len(duties), sum(map(len, by_key.values()))


if __name__ == "__main__":
    print("Source entries, retained duties and mapped edits:", *check())
    print("External text has separate checks. Human approval and actual attachment verification remain open.")

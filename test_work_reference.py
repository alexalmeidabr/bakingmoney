"""Offline Work reference checks. No application, credentials or live HTTP."""
import ast
from collections import Counter
from copy import deepcopy
import csv
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import bakingmoney_mcp_server as bridge
from economic_review import METHOD_FILES
from maintenance.work_reference import build, catalog, excerpts, inventory, transition
from review_preparation import DISPATCH_ROLES


HERE = inventory.HERE
ROOT = inventory.ROOT


def parse_catalog(text):
    """Independent readback, including row order, repeated values and count claims."""
    lines = text.splitlines()
    start, end = "<!-- BEGIN BRIDGE CATALOG -->", "<!-- END BRIDGE CATALOG -->"
    if lines.count(start) != 1 or lines.count(end) != 1 or lines[-1] != end:
        raise ValueError("catalog boundaries")
    header, *block = lines[lines.index(start) + 1:-1]
    expected = (f"**{len(bridge.ENDPOINTS)+1} tools** · {len(bridge.ENDPOINTS)} named endpoints"
                f" · 1 generic tool · {len(bridge.QUERY_KEYS)} query keys")
    if header != expected or text.count("`call_bakingmoney_api`") != 1:
        raise ValueError("counts or generic")
    named, keys = [], []
    in_queries = False
    for line in block:
        if line == "| Allowed query key |" and not in_queries:
            in_queries = True
        elif line not in {"", "| --- | --- | --- |", "| --- |", "| Named tool | Method | Route template |"}:
            fields = line.removeprefix("| ").removesuffix(" |").split(" | ")
            if not all(re.fullmatch(r"`[^`]+`", field) for field in fields):
                raise ValueError("bad table row")
            values = tuple(field[1:-1] for field in fields)
            if in_queries and len(values) == 1:
                keys.append(values[0])
            elif not in_queries and len(values) == 3:
                named.append(values)
            else:
                raise ValueError("wrong table")
    if named != bridge.ENDPOINTS or keys != sorted(bridge.QUERY_KEYS):
        raise ValueError("catalog drift")
    return named, keys


class CatalogTests(unittest.TestCase):
    def test_exact_tables_lookup_and_discovery(self):
        rows, keys = parse_catalog((HERE / "catalog.md").read_text(encoding="utf-8"))
        self.assertEqual(len({n for n, _, _ in rows}), len(rows))
        self.assertEqual([(n, *v) for n, v in bridge.ENDPOINT_BY_NAME.items()], rows)
        tools = bridge.result_for({"id": 9, "method": "tools/list"})["result"]["tools"]
        self.assertEqual([x["name"] for x in tools], [r[0] for r in rows] + ["call_bakingmoney_api"])
        self.assertEqual(tools[-1]["annotations"], {"readOnlyHint": False, "destructiveHint": True})
        for tool, (name, method, route) in zip(tools[:-1], rows, strict=True):
            with self.subTest(tool=name):
                self.assertTrue(tool["description"].startswith(f"{method} {route}. "))
                schema = tool["inputSchema"]
                self.assertEqual(schema["required"], re.findall(r"{(\w+)}", route))
                self.assertIs(schema["additionalProperties"], False)
                props = schema["properties"]
                self.assertEqual(props["query"], {
                    "type": "object", "additionalProperties": False,
                    "properties": {k: {"type": "string"} for k in keys}})
                body = {"json_body", "body_base64", "content_type"} if method in {"POST", "PUT"} else set()
                self.assertEqual(set(props), set(schema["required"]) | body | {"query"})
                self.assertEqual(tool["annotations"], {
                    "readOnlyHint": method == "GET" or name in {
                        "preflight_analysis_core_evidence", "preflight_analysis_key_variables",
                        "preflight_evidence_candidate", "read_evaluation_batch"},
                    "destructiveHint": method == "DELETE" or name in {
                        "import_backup", "reset_prompt_configuration", "replace_work_review_run"}})

    def test_exact_published_guide_and_historical_verification(self):
        guide = (ROOT / "docs/BakingMoney_MCP_Documentation.md").read_text(encoding="utf-8")
        actual = re.findall(r"^\| `(\w+)` \| `([A-Z]+)` \| `(/api/[^\x60]+)` \|$", guide, re.M)
        self.assertEqual(actual, bridge.ENDPOINTS)
        self.assertEqual(len(actual), len(set(actual)))
        queries = guide.split("| Allowed query key |")[1].split("<!-- END BRIDGE CATALOG -->")[0]
        self.assertEqual(re.findall(r"^\| `(\w+)` \|$", queries, re.M), sorted(bridge.QUERY_KEYS))
        history = guide.split("## 9. Historical coverage")[1]
        self.assertIn("all 69 named operations", history)
        self.assertIn("70 tools", history)
        self.assertIn("replace_work_review_run", guide.split("## 8. Data access")[1])
        self.assertEqual(excerpts.guide(guide), guide)
        for marker in ("BEGIN", "END"):
            with self.assertRaises(ValueError):
                excerpts.guide(guide + f"<!-- {marker} BRIDGE CATALOG -->")
        self.assertEqual(len(excerpts.render()), 10)
        excerpts.check()

    def test_reject_edited_or_reordered_generated_output(self):
        text = catalog.render()
        first, second = [line for line in text.splitlines() if line.startswith("| `")][:2]
        key = f"| `{min(bridge.QUERY_KEYS)}` |"
        for original, altered in [
            (first, ""), (first, first + "\n" + first), (first, first + "\n| `other` | `GET` | `/api/other` |"),
            (first, second), (first, first.replace("get_", "renamed_")),
            (first, first.replace("GET", "PUT")), ("{symbol}", "{other}"),
            (first + "\n" + second, second + "\n" + first), (key, ""),
            (key, key + "\n" + key), (key, "| `other` |"), (key, key + "\n| `other` |"),
            ("1 generic tool", "2 generic tools"), (f"{len(bridge.QUERY_KEYS)} query keys", "0 query keys"),
            ("<!-- END BRIDGE CATALOG -->", "")]:
            with self.subTest(edit=altered), self.assertRaises(ValueError):
                parse_catalog(text.replace(original, altered, 1))

    def test_reject_collisions_before_lookup_and_query_set(self):
        for other in [("example", "POST", "/api/other"),
                      ("other", "GET", "/api/example"), ("call_bakingmoney_api", "POST", "/api/test")]:
            with self.subTest(other=other), self.assertRaisesRegex(ValueError, "duplicate (tool|route)"):
                catalog.declarations(f"ENDPOINTS=[('example', 'GET', '/api/example'), {other!r}]\nQUERY_KEYS={{'x'}}")
        with self.assertRaisesRegex(ValueError, "duplicate query"):
            catalog.declarations("ENDPOINTS=[('example','GET','/api/x')]\nQUERY_KEYS={'x','x'}")
        with patch.dict(bridge.ENDPOINT_BY_NAME, extra=("GET", "/api/test")), self.assertRaises(ValueError):
            catalog.discover()
        with patch.object(bridge, "TOOLS", bridge.TOOLS + [bridge.TOOLS[-1]]), self.assertRaises(ValueError):
            catalog.discover()

    def test_discovery_preserves_json_types_for_safety_annotations(self):
        for index in (0, -1):
            tools = deepcopy(bridge.TOOLS)
            hints = tools[index]["annotations"]
            hints.update({name: int(value) for name, value in hints.items()})
            with self.subTest(tool=tools[index]["name"]), patch.object(bridge, "TOOLS", tools):
                with self.assertRaises(ValueError):
                    catalog.discover()

    def test_generic_contract_drift_is_rejected_even_when_annotations_match(self):
        for key in ("method", "query", "body", "required", "warning"):
            with self.subTest(field=key):
                altered = deepcopy(bridge.TOOLS[-1])
                schema = altered["inputSchema"]
                if key == "method":
                    schema["properties"]["method"]["enum"] = ["GET"]
                elif key == "query":
                    schema["properties"]["query"]["additionalProperties"] = True
                elif key == "body":
                    del schema["properties"]["body_base64"]
                elif key == "required":
                    schema["required"] = ["path"]
                else:
                    altered["description"] = "Read-only access"
                with patch.object(bridge, "TOOLS", [*bridge.TOOLS[:-1], altered]), self.assertRaises(ValueError):
                    catalog.discover()

    @patch.object(bridge.http.client, "HTTPConnection")
    def test_every_named_route_through_real_substitution_and_allowlist(self, connection):
        # Stop exactly at the HTTP boundary, including for destructive operations.
        http = connection.return_value
        response = http.getresponse.return_value
        response.status = 200
        response.read.return_value = b"{}"
        response.getheader.return_value = "application/json"
        tools = bridge.result_for({"id": 1, "method": "tools/list"})["result"]["tools"]
        for (name, method, template), tool in zip(bridge.ENDPOINTS, tools[:-1], strict=True):
            with self.subTest(name=name):
                http.request.reset_mock()
                schema = tool["inputSchema"]
                args = {k: i if schema["properties"][k]["type"] == "integer" else f"item_{i}"
                        for i, k in enumerate(schema["required"], 1)}
                route = template.format(**args)
                request = {"id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
                self.assertFalse(bridge.result_for(request)["result"]["isError"])
                http.request.assert_called_once()
                self.assertEqual(http.request.call_args.args, (method, route +
                    ("?include_env=0" if route == "/api/backup/export" else "")))
        connection.reset_mock()
        for request in [dict(method="GET", path="/api/positions", query={"unknown": "1"}),
                        dict(method="GET", path="/api/positions", query={"refresh": True}),
                        dict(method="POST", path="/api/not-registered"),
                        dict(method="GET", path="/api/positions", json_body={})]:
            with self.assertRaises(ValueError):
                bridge.call_api(request)
        connection.assert_not_called()
        query = {key: "synthetic input" for key in bridge.QUERY_KEYS}
        bridge.call_api(dict(method="GET", path="/api/positions", query=query))
        self.assertEqual(parse_qs(urlsplit(http.request.call_args.args[1]).query),
                         {k: [v] for k, v in query.items()})


class InventoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        for tsv in HERE.glob("*.tsv"):
            shutil.copyfile(tsv, self.directory / tsv.name)

    def test_lossless_forward_and_reverse_mapping(self):
        docs, duties, spans, locations = inventory.inventory()
        self.assertEqual(len(docs), 52)
        self.assertEqual(len(duties), 99)
        for key, source in docs.items():
            covered = [n for row in spans if row["source"] == key
                       for n in range(int(row["first"]), int(row["last"]) + 1)]
            self.assertEqual(covered, list(range(1, int(source["lines"]) + 1)), key)
        for key, rule in duties.items():
            doc, where = rule["owner"].split(":")
            start, end = map(int, where.split("-"))
            retained = {i for name, a, b in locations[key] if name == doc for i in range(a, b + 1)}
            self.assertTrue(set(range(start, end+1)) <= retained)
            self.assertTrue(rule["evidence"] and rule["stop"] and rule["criterion"])
        self.assertEqual({rule["status"] for rule in duties.values()}, inventory.STATUS)

    def test_known_conflicts_keep_both_locations_and_distinct_scopes(self):
        docs, duties, spans, _ = inventory.inventory()

        def linked(source, line):
            return next(set(r["duties"].split(",")) for r in spans if r["source"] == source
                        and int(r["first"]) <= line <= int(r["last"]))

        for key, row in docs.items():
            if Path(row["path"]).name in METHOD_FILES:
                lines = (ROOT / row["path"]).read_text(encoding="utf-8").splitlines()
                [notice] = [i for i, line in enumerate(lines, 1) if "**Economic safeguards**" in line]
                self.assertTrue({"58", "35", "37", "38"} <= linked(key, notice))
        self.assertTrue({"30", "74"} <= linked("stock", 46))
        self.assertIn("30", linked("ops", 82))
        self.assertIn("31", linked("fresh", 134))
        self.assertIn("32", linked("check", 16))
        self.assertEqual(duties["82"]["status"], "historical")
        self.assertIn("82", linked("pilot", 45))
        self.assertTrue({"16", "68", "82"} <= linked("target", 73))
        self.assertEqual(duties["10"]["version"], "fresh")
        self.assertEqual(duties["16"]["version"], "targeted")
        self.assertEqual(duties["37"]["version"], "financial")
        self.assertIn("74", linked("mcp", 395))
        self.assertIn("74", linked("vars", 395))
        self.assertIn("60", linked("vars", 409))

    def test_contract_substitution_and_wrong_revision_block_regeneration(self):
        # Keep cardinalities intact and use real documents. A count check cannot detect these changes.
        changed = dict(DISPATCH_ROLES, scenario_a=DISPATCH_ROLES["evidence_verifier"])
        other = (METHOD_FILES - {"agent-scenario-api.md"}) | {"fresh-review.md"}
        for ctx in (patch.dict(DISPATCH_ROLES, changed),
                    patch("economic_review.METHOD_FILES", other),
                    patch.object(inventory, "REVISION", "a" * 40)):
            with self.subTest(case=ctx), ctx, self.assertRaises(ValueError):
                build.render()

    def test_every_redirected_output_site_is_in_the_frozen_map(self):
        docs, _, _, locations = inventory.inventory()
        files = {row["path"]: key for key, row in docs.items()}
        sites = Counter()
        for path in (ROOT / "tools").glob("*.py"):
            raw = path.read_bytes()
            if b"print_cli_json" not in raw:
                continue
            for node in ast.walk(ast.parse(raw)):
                if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "print_cli_json":
                    sites[path.name] += 1
                    relative = path.relative_to(ROOT).as_posix()
                    self.assertIn(relative, files)
                    self.assertTrue(any(k == files[relative] and lo <= node.lineno <= hi
                                        for k, lo, hi in locations["57"]), relative)
        self.assertEqual(sites, Counter({"review_run.py": 2, "review_inputs.py": 1,
                                         "evaluation_transfer.py": 1, "review_corrector.py": 1,
                                         "review_orchestrator.py": 1}))

    def test_scope_and_exception_references_reach_the_source_clauses(self):
        _, duties, _, locations = inventory.inventory()
        for duty, key, line in [
            ("05", "mcp", 82), ("74", "mcp", 82), ("74", "mcp", 97),
            ("74", "mcp", 260), ("74", "mcp", 266), ("74", "mcp", 395),
            ("10", "fresh", 29), ("41", "fresh", 169), ("40", "fresh", 164),
            ("01", "api", 79), ("17", "api", 77), ("81", "api", 77),
            ("16", "target", 141), ("49", "recon", 47), ("49", "recon", 58),
            ("33", "pilot", 45), ("82", "pilot", 45),
            ("56", "tech", 335), ("57", "cli", 55)]:
            with self.subTest(duty=duty, source=key, line=line):
                self.assertTrue(any(k == key and lo <= line <= hi for k, lo, hi in locations[duty]))
        self.assertNotIn("Core-only", str(duties["82"]))
        self.assertIn("idempotent", duties["49"]["criterion"])
        self.assertIn("unresolved", duties["14"]["stop"].lower())
        self.assertIn("unresolved dissent", duties["16"]["criterion"].lower())

    def test_drift_with_valid_structure_still_requires_review(self):
        for field, new in [
            ("criterion", "Accept the fields without reviewing contrary evidence."),
            ("duty", "Record present evidence only."), ("when", "Only when convenient"),
            ("evidence", "A summary"), ("stop", "Never stop"), ("role", "Coordinator"),
            ("version", "assets"), ("route", "operating"), ("route", "unsupported"),
            ("owner", ""), ("owner", "common:4000-4001"),
            ("control", "evidence_provenance.py:missing_function")]:
            with self.subTest(field=field):
                self.mutate("duties", lambda rows: rows[18].update({field: new}))
                with self.assertRaises(ValueError):
                    inventory.inventory(self.directory)

    def mutate(self, name, edit):
        path = self.directory / (name + ".tsv")
        rows = list(csv.DictReader((HERE / path.name).read_text(encoding="utf-8").splitlines(),
                                   delimiter="\t"))
        columns = list(rows[0])
        edit(rows)
        with path.open("w", encoding="utf-8", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=columns, delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

    def test_missing_extra_duplicate_or_orphaned_reference(self):
        for name, change in [
            ("duties", lambda r: r.pop(18)), ("duties", lambda r: r.append(r[1])),
            ("duties", lambda r: r.append(dict(r[0], id="100"))),
            ("coverage", lambda r: r.pop(0)), ("coverage", lambda r: r.append(r[0])),
            ("coverage", lambda r: r[0].update(duties="100")),
            ("coverage", lambda r: r[0].update(duties="01,01")),
            ("coverage", lambda r: r[0].update(duties="02")),
            ("coverage", lambda r: r[-1].update(last="197")),
            ("baseline", lambda r: r.pop(1)), ("reviewed", lambda r: r.pop())]:
            with self.subTest(name=name, edit=change):
                self.mutate(name, change)
                with self.assertRaises(ValueError):
                    inventory.inventory(self.directory)
                shutil.copyfile(HERE / (name + ".tsv"), self.directory / (name + ".tsv"))

    def test_wrong_bytes_and_unconfirmed_external_text(self):
        docs = inventory.sources(HERE, {})
        for key in ["stock", "assets", "cont", "proof", "target", "fresh"]:
            source = docs[key]
            raw = (ROOT / source["path"]).read_bytes()
            with self.assertRaises(ValueError):
                inventory.verify_source(source, raw + b" ")
        with self.assertRaises(ValueError):
            inventory.inventory(external={"pilot": HERE / "index.md"})

    def test_reference_keeps_all_role_requirements_and_reading_links(self):
        docs, duties, *_ = inventory.inventory()
        self.assertEqual(METHOD_FILES, {Path(docs[key]["path"]).name for key in
                                       "stock common pack vars models ops lessons tech mcp api".split()})
        expected = {}
        for name, roles in [
            ("work-review-preflight.md", "evidence_assembler omission_auditor evidence_verifier"),
            ("agentic-review-provenance.md", "variable_evidence variable_challenger variable_impact lead"),
            ("economic-review.md", "scenario_a scenario_b scenario_c scenario_d scenario_e economic_challenger")
        ]:
            expected.update(dict.fromkeys(roles.split(), name))
        self.assertEqual(expected, DISPATCH_ROLES)
        text = (HERE / "index.md").read_text(encoding="utf-8").split("## Dependency manifest")[0]
        self.assertEqual(set(re.findall(r"\]\(#d(\d+)\)", text)), duties.keys())
        with patch.object(build, "READING", build.READING[1:]), self.assertRaises(ValueError):
            build.render_index(inventory.inventory())

    def test_published_duties_and_reverse_locations_round_trip(self):
        # Parse the checked-in Markdown independently of the range compactor.
        text = (HERE / "index.md").read_text(encoding="utf-8")
        blocks = {}
        for part in text.split("\n### D")[1:]:
            key, body = part.split("\n", 1)
            self.assertNotIn(key, blocks)
            blocks[key] = body.split("\n## ")[0]
        docs, duties, ranges, _ = inventory.inventory()
        self.assertEqual(blocks.keys(), duties.keys())
        for key, row in duties.items():
            body = blocks[key]
            for field in ("duty", "evidence", "stop", "criterion", "role", "audience", "when"):
                self.assertIn(row[field], body, (key, field))
            source, lines = row["owner"].split(":")
            file = docs[source]["path"]
            if file.startswith("@"):
                self.assertIn(file[1:] + " L" + lines.replace("-", "–") + " (external)", body)
            else:
                self.assertIn("/" + file + "#L" + lines.replace("-", "-L"), body)
            control_file, symbol = row["control"].split(":")
            self.assertIn("/" + control_file + "#L", body)
            self.assertIn("`" + symbol + "`", body)
            [locations] = re.findall(r"^- \*\*Source ranges\*\* · (.*)$", body, re.M)
            actual = [(source, i) for source, a, b in re.findall(r"([a-z]+) (\d+)–(\d+)", locations)
                      for i in range(int(a), int(b) + 1)]
            expected = [(s["source"], i) for s in ranges if key in s["duties"].split(",")
                        for i in range(int(s["first"]), int(s["last"]) + 1)]
            self.assertEqual(actual, expected, key)

    def test_all_links_and_separate_dependency_table(self):
        text = (HERE / "index.md").read_text(encoding="utf-8")
        self.assertEqual(set(re.findall(r"^### D(\d+)$", text, re.M)), set(inventory.inventory()[1]))
        manifest = text.split("## Dependency manifest\n")[1].split("## Admission\n")[0]
        self.assertEqual(set(re.findall(r"^\| \[([^\]]+.md)\]", manifest, re.M)), METHOD_FILES)
        for role, name in DISPATCH_ROLES.items():
            [line] = [line for line in manifest.splitlines() if f"`{role}`" in line]
            self.assertIn(f"[{name}]", line)
        for filename in ("index.md", "README.md", "catalog.md"):
            body = (HERE / filename).read_text(encoding="utf-8")
            for target in re.findall(r"\]\(([^)]+)\)", body):
                if target.startswith("https://"):
                    prefix = "https://github.com/alexalmeidabr/bakingmoney/blob/" + inventory.REVISION + "/"
                    self.assertTrue(target.startswith(prefix))
                    path, span = target[len(prefix):].split("#L")
                    start, end = map(int, span.split("-L"))
                    self.assertTrue(1 <= start <= end <= len((ROOT / path).read_bytes().splitlines()))
                    continue
                relative, _, fragment = target.partition("#")
                path = HERE / (relative or filename)
                self.assertTrue(path.is_file(), target)
                if fragment:
                    headings = re.findall(r"^#+ (.+)$", path.read_text(encoding="utf-8"), re.M)
                    self.assertIn(fragment, {h.lower().replace(" ", "-") for h in headings}, target)


class TransitionTests(unittest.TestCase):
    def setUp(self):
        self.old = ["Introduction", "Test the strongest contrary explanation.", "Keep dissent."]
        self.new = ["Introduction", "Test the strongest contrary explanation,",
                    "even if it does not change the result.", "Keep dissent."]
        self.edit = dict(original="2-2", candidate="2-3", reason="contract", duties="34,35")
        self.before = {1: {"01"}, 2: {"34", "35"}, 3: {"42"}}
        self.after = {1: {"01"}, 2: {"34", "35"}, 3: {"34", "35"}, 4: {"42"}}

    def compare(self, edits):
        return transition.compare("fixture", self.old, self.new, edits, self.before, self.after)

    def test_map_both_edges_of_an_expanded_clause(self):
        self.assertEqual(self.compare([self.edit]), {1: (1, 1), 2: (2, 3), 3: (4, 4)})

    def test_reject_unexplained_changed_text_or_duplicate_mapping(self):
        for edits in ([], [self.edit, self.edit], [dict(self.edit, reason="unreviewed")],
                      [dict(self.edit, duties="34")], [dict(self.edit, original="2-1")]):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                self.compare(edits)
        self.new[-1] = "Drop dissent."
        with self.assertRaises(ValueError):
            self.compare([self.edit])

    def test_reject_missing_obligation_even_if_text_stays_intact(self):
        for line in (1, 2, 3, 4):
            with self.subTest(line=line), patch.dict(self.after, {line: set()}), self.assertRaises(ValueError):
                self.compare([self.edit])

    def test_exact_transitions_for_git_and_windows(self):
        with (HERE / "sources.tsv").open(encoding="utf-8", newline="") as src:
            rows = list(csv.DictReader(src, delimiter="\t"))
        self.assertEqual(len(rows), 40)
        self.assertEqual(len({r['path'] for r in rows}), 20)
        docs = inventory.inventory()[0]
        for old, new in zip(rows[::2], rows[1::2], strict=True):
            self.assertEqual((old["key"], old["path"], old["release"]), (new["key"], new["path"], "193"))
            self.assertEqual(new["release"], "194")
            doc = docs[new["key"]]
            self.assertEqual(doc["path"], new["path"])
            for field in ("bytes", "sha256"):
                self.assertEqual(doc[field], new["git_" + field])
                win = doc["windows_" + field]
                self.assertEqual(doc[field] if win == "-" else win, new["windows_" + field])
            self.assertNotEqual(old["windows_sha256"], new["windows_sha256"])
            self.assertEqual(old["git_sha256"] == new["git_sha256"], new["key"] in {"cont", "assets"})

    def test_generated_excerpts_reject_missing_owners_and_duplicate_markers(self):
        owner = (ROOT / "docs/economic-review.md").read_text(encoding="utf-8")
        guide = (ROOT / "docs/BakingMoney_MCP_Documentation.md").read_text(encoding="utf-8")
        for text in (owner.replace("## Effective economic contract", ""), owner + owner):
            with self.assertRaises(ValueError):
                excerpts.notices(text)
        for text in (guide.replace("<!-- BEGIN BRIDGE CATALOG -->", ""), guide + "<!-- END BRIDGE CATALOG -->"):
            with self.assertRaises(ValueError):
                excerpts.guide(text)


class RebuildTests(unittest.TestCase):
    def test_two_clean_builds_offline_without_database_or_network(self):
        script = """
import sys
def deny(event, args):
    if event.startswith(('socket.', 'sqlite3.connect', 'subprocess.')):
        raise RuntimeError(event)
sys.addaudithook(deny)
from maintenance.work_reference.build import emit, render
import hashlib
outputs = render()
emit(outputs)
print([hashlib.sha256(blob).hexdigest() for blob in outputs.values()])
"""
        outputs = []
        for seed in ["42", "73"]:
            process = subprocess.run([sys.executable, "-B", "-c", script],
                                     env={**os.environ, "PYTHONHASHSEED": seed}, cwd=ROOT,
                                     capture_output=True, timeout=60)
            self.assertEqual(process.returncode, 0, process.stderr)
            outputs.append(process.stdout)
        self.assertEqual(*outputs)

    def test_check_does_not_overwrite_drift(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            files = build.render()
            build.emit(files, write=True, directory=out)
            for name in files:
                path = out / name
                original = path.read_bytes()
                path.write_bytes(original + b" ")
                with self.assertRaises(ValueError):
                    build.emit(files, directory=out)
                self.assertEqual(path.read_bytes(), original + b" ")
                path.write_bytes(original)


if __name__ == "__main__":
    unittest.main()

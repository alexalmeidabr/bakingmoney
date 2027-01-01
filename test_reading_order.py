"""Offline 2D.1 tests. Only fictional inputs and disposable directories."""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from maintenance.reading_order import check, reference


class ReadingOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec, cls.docs, cls.evidence = reference.snapshot()
        cls.pair = {arm: check.prepare(cls.spec, cls.docs, arm) for arm in "AB"}

    def test_only_the_two_pointers_change(self):
        a, b = [json.loads(self.pair[k]["navigation.json"]) for k in "AB"]
        self.assertEqual(a["reading"], ["prefix", "catalog", "rules", "remainder"])
        self.assertEqual(b["reading"], ["prefix", "rules", "catalog", "remainder"])
        b["reading"][1:3] = reversed(b["reading"][1:3])
        self.assertEqual(a, b)
        self.assertEqual(len(a["inputs"]), 20)
        self.assertEqual(a["destination"], "result.json")
        self.assertEqual(a["access"], dict(search="all-staged-references", reopen=True, network=False,
                                           execute=False, publish=False))
        self.assertEqual(self.evidence["external_holds"], ["pilot", "project"])
        self.assertEqual(len(self.evidence["canonical"]), 10)
        self.assertEqual(len(self.evidence["contracts"]), 13)
        self.assertTrue({"05", "07", "75", "76"} <= self.evidence["duties"].keys())

    def test_independent_git_byte_receipts(self):
        # Independently calculated from the 20 Git blobs. Verify the Git form
        # on Windows as well, without modifying either staged copy or its pins.
        from maintenance.work_reference import inventory
        rows = inventory.table(inventory.HERE / "baseline.tsv",
                               "key path lines bytes sha256 windows_bytes windows_sha256")
        git = {}
        for row in rows:
            name = Path(row["path"]).name
            if name in self.docs:
                raw = self.docs[name]
                if reference.digest(raw) != row["sha256"]:
                    self.assertEqual(reference.digest(raw), row["windows_sha256"])
                    raw = raw.replace(b"\r\n", b"\n")
                self.assertEqual(reference.digest(raw), row["sha256"])
                git[name] = raw
        for arm, expected in (
            ("A", "94180d4fb8c452fc4e79869e81919684cf1b584c02873976004966bfed87792a"),
            ("B", "8c9a7bba669510a8caa172fc91fb32925c4357cdc0f49ac8e50bb45cd584c5c3"),
        ):
            receipt = check.prepare(self.spec, git, arm)["handoff.json"]
            self.assertEqual(hashlib.sha256(receipt).hexdigest(), expected)

    def test_boundaries_and_full_manual(self):
        raw = (reference.ROOT / "docs/BakingMoney_MCP_Documentation.md").read_bytes()
        self.assertEqual(len(raw), 30567)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         "f24530acb6d4af6d5a55583c88cf445d73beb6618a0b2dc89abbfc999d7247e8")
        for arm in self.pair.values():
            self.assertEqual(arm[self.spec["manual"]], raw)
        sections = self.spec["sections"]
        parts = [b"".join(raw.splitlines(True)[s["first"]-1:s["last"]])
                 for s in sorted(sections.values(), key=lambda x: x["first"])]
        self.assertEqual(b"".join(parts), raw)
        self.assertIn(b"### Route notes", parts[1])
        self.assertIn(b"each HTTP handler decides", parts[2])
        bad = deepcopy(self.spec)
        bad["sections"]["catalog"]["last"] -= 1
        with self.assertRaisesRegex(ValueError, "section identity"):
            reference.check_manual(raw, bad)

    def test_endpoint_method_key_and_generic_drift(self):
        raw = self.docs[self.spec["manual"]]
        bridge = reference.catalog.BRIDGE.read_bytes()
        for before, after in ((b"get_system_monitor", b"get_monitor"),
                              (b"GET", b"PUT"), (b"/api/admin/system-monitor", b"/api/other"),
                              (b"`compact_receipt` |", b"`other` |")):
            with self.subTest(before=before), self.assertRaisesRegex(ValueError, "registry drift"):
                reference.check_catalog(raw.replace(before, after), bridge)
        with self.assertRaisesRegex(ValueError, "generic boundary"):
            reference.check_catalog(raw, bridge.replace(b'"destructiveHint": True', b'"destructiveHint": False'))

    def test_all_prespecified_failures(self):
        results = check.probes(self.pair, self.spec, self.docs)
        self.assertEqual(set(results), {"missing-paragraph", "missing-route-note", "stale-document",
                         "duplicate-pointer", "no-swap", "changed-permission", "reduced-search",
                         "redirected-output", "stale-release", "nested-private-answer",
                         "filled-template", "case-alias", "broken-handoff"})
        for result in results.values():
            self.assertEqual(result["expected"], result["observed"])
            self.assertNotEqual(result["observed"], "accepted")

    def test_shared_damage_and_forged_receipts(self):
        for target in ("lookup.json", "blank.json", self.spec["manual"]):
            pair = {}
            for arm, original in self.pair.items():
                files = dict(original)
                del files["handoff.json"]
                files[target] += b" "
                pair[arm] = check.seal(files)
            with self.subTest(target=target), self.assertRaises(ValueError):
                check.compare(pair, self.spec, self.docs)

    def test_stale_contract_or_extra_file(self):
        for key in ("economic-review.md", "review-continuation.md", "agent-scenario-api.md"):
            packet = dict(self.pair["A"])
            del packet[key]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "inventory"):
                check.inspect(packet, "A", self.spec, self.docs)
        extra = dict(self.pair["B"], **{"result.json": b"private"})
        with self.assertRaisesRegex(ValueError, "inventory"):
            check.inspect(extra, "B", self.spec, self.docs)

    def test_separate_copy_and_independent_byte_readback(self):
        with tempfile.TemporaryDirectory() as tmp, patch("socket.socket", side_effect=AssertionError), \
                patch("sqlite3.connect", side_effect=AssertionError):
            a = Path(tmp) / "original"
            a.mkdir()
            report = check.build(a)
            self.assertEqual(report["pilot"], "hold")
            self.assertFalse(report["dispatch"])
            self.assertIsNone(report["reading_time"])
            b = shutil.copytree(a, Path(tmp) / "copy")
            self.assertEqual(check.verify(b), report)
            for arm in "AB":
                root = b / arm
                inventory = json.loads((root / "handoff.json").read_bytes())
                self.assertEqual(set(inventory), {p.name for p in root.iterdir()} - {"handoff.json"})
                for name, binding in inventory.items():
                    data = (root / name).read_bytes()
                    self.assertEqual(binding, {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
                    if name in self.docs:
                        self.assertEqual(data, self.docs[name])
            (b / "comparison.json").write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "report drift"):
                check.verify(b)
            (b / "B" / "lookup.json").write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "fixture"):
                check.verify(b)
            self.assertEqual(check.verify(a), report)

    def test_native_link_held_before_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, alias = Path(tmp) / "source", Path(tmp) / "alias"
            src.write_bytes(b"fictional")
            try:
                os.link(src, alias)
            except PermissionError as exc:
                self.skipTest(f"native link creation unverified: {exc}")
            for path in (src, alias):
                with self.assertRaisesRegex(ValueError, "link count"):
                    reference.read(path)

    def test_never_overwrite_an_existing_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "original"
            path.write_bytes(b"original")
            with self.assertRaisesRegex(ValueError, "directory inventory"):
                check.build(Path(tmp))
            self.assertEqual(path.read_bytes(), b"original")

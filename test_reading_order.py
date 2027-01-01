"""Offline 2D.1 tests. Only fictional inputs and disposable directories."""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
from types import SimpleNamespace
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

    def test_each_copy_resolves_pointers_without_admin_files(self):
        for arm, packet in self.pair.items():
            navigation = json.loads(packet["navigation.json"])
            lines = packet[navigation["manual"]].splitlines(keepends=True)
            ranges = navigation["sections"]
            self.assertEqual(set(ranges), set(navigation["reading"]))
            actual = []
            for pointer in navigation["reading"]:
                span = ranges[pointer]
                actual.append((span["first"], span["last"]))
                raw = b"".join(lines[span["first"]-1:span["last"]])
                self.assertEqual(len(raw), span["bytes"])
                self.assertEqual(hashlib.sha256(raw).hexdigest(), span["sha256"])
            middle = [(103, 252), (253, 285)]
            self.assertEqual(actual, [(1, 102), *(middle if arm == "A" else reversed(middle)), (286, 401)])

    def test_shared_pointer_drift_with_fresh_receipts(self):
        pair = {}
        for arm, packet in self.pair.items():
            files = dict(packet)
            del files["handoff.json"]
            plan = json.loads(files["navigation.json"])
            plan["sections"]["rules"]["last"] -= 1
            files["navigation.json"] = check.encode(plan)
            pair[arm] = check.seal(files)
        with self.assertRaisesRegex(ValueError, "navigation"):
            check.compare(pair, self.spec, self.docs)

    def test_mismatched_release_index_held_before_source_reads(self):
        original = reference.read
        for name in ("reviewed.tsv", "baseline.tsv"):
            def drift(path):
                return b"other release" if path.name == name else original(path)

            with self.subTest(name=name), patch.object(reference, "read", drift), \
                    patch.object(reference.authority, "inventory", side_effect=AssertionError):
                with self.assertRaisesRegex(ValueError, "reference index"):
                    reference.snapshot()

    def test_unexpected_output_rejected_before_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            packet = dict(self.pair["B"], **{"unexpected.json": b"private"})
            with patch.object(check, "prepare", side_effect=[self.pair["A"], packet]):
                with self.assertRaisesRegex(ValueError, "inventory"):
                    check.build(root)
            self.assertEqual(list(root.iterdir()), [])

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
            ("A", "460f9bc6ae7d9e1e0d099f031bdecf541e1f90015cd268b4dee1b4047190bbb2"),
            ("B", "bc59fd48afa746cf71eb14f2b0dd31e53ad442b68507c4f49777c5dd3c11b6a0"),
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
                         "filled-template", "case-alias", "broken-handoff", "truncated-pointer"})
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

    def test_simulated_alias_metadata_rejected_before_read(self):
        # Exercise the guard even on hosts that cannot create native links.
        for count, flags in ((2, 0), (1, stat.FILE_ATTRIBUTE_REPARSE_POINT)):
            metadata = SimpleNamespace(st_mode=stat.S_IFREG, st_nlink=count, st_file_attributes=flags)
            with self.subTest(count=count, flags=flags), patch.object(Path, "lstat", return_value=metadata), \
                    patch.object(Path, "read_bytes", side_effect=AssertionError):
                with self.assertRaisesRegex(ValueError, "alias|link count"):
                    reference.read(Path("fixture"))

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

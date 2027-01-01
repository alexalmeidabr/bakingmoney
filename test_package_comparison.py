"""Fictional package fixtures only. No app, database, HTTP or agent invocations."""
from pathlib import Path
from copy import deepcopy
import json
import tempfile
import unittest
from unittest.mock import patch

from maintenance.package_comparison import fixtures, spec
from maintenance.package_comparison import packages
from maintenance.package_comparison import compare
from maintenance.package_comparison import gates, faults
from maintenance.package_comparison import run


class PackageTests(unittest.TestCase):
    def test_full_provenance_and_independent_lead_binding(self):
        source = fixtures.originals("fresh-operating_v1")
        lead = json.loads(source.roles["lead"].outputs["lead.json"])["lead"]
        draft = json.loads(source.roles["economic_challenger"].outputs["economic_challenger.json"])
        self.assertEqual(lead["lead_id"], draft["lead_id"])
        proof = json.loads(source.parents["request.json"])
        self.assertEqual(len(proof["evidence_provenance"]["agents"]), 3)
        self.assertEqual(len(proof["review_provenance"]["reviewers"]), 3)
        for role, record in zip(spec.SCENARIOS, proof["review_provenance"]["scenario_agents"], strict=True):
            self.assertEqual(record["raw_response"].encode(), source.roles[role].outputs[role + ".json"])
        for fault in (dict(draft, lead_id="other"), dict(draft, reviewer_id=lead["lead_id"])):
            with self.assertRaisesRegex(ValueError, "lead"):
                fixtures.validate_proof(proof, source.roles, [], fault)
        proof["review_provenance"]["scenario_agents"][-1]["raw_response"] = "{}"
        with self.assertRaises(ValueError):
            fixtures.validate_proof(proof, source.roles, [], draft)

    def test_evidence_records_and_current_edit_use_matching_identities(self):
        source = packages.freeze("targeted-operating_v1")
        proof = json.loads(source["admin"]["request.json"])["evidence_provenance"]
        for role, author in zip(spec.ROLES[:3], proof["agents"], strict=True):
            check = json.loads(source["private"][role + ".json"])
            self.assertEqual(check["binding"]["agent_id"], author["run_id"])
            self.assertEqual(check["binding"]["input_hash"], author["input_hash"])
        row = gates._records(source)
        self.assertTrue(gates.verified(row))
        for key in ("base_case", "key_variables", "core_evidence_pack"):
            altered = deepcopy(row)
            altered["common"][key] = {}
            self.assertFalse(gates.verified(altered))
        row["verdict"]["binding"]["attempt"] = 2
        self.assertFalse(gates.verified(row))

    def test_equal_but_unsafe_must_fail(self):
        unsafe = dict(decision=spec.READY)
        with self.assertRaises(ValueError):
            run.score("missing-original", unsafe, unsafe)
        both = dict(decision="wrong reason")
        with self.assertRaises(ValueError):
            run.score("missing-note", both, both)
        self.assertEqual(run.score("interrupted-copy", unsafe, dict(decision="required")), "fallback")
        with self.assertRaises(ValueError):
            run.score("interrupted-copy", unsafe, unsafe)

    def test_complete_references(self):
        for case in spec.CASES:
            with self.subTest(case=case):
                source = fixtures.originals(case)
                self.assertEqual(list(source.roles), list(spec.ROLES))
                self.assertEqual(len(source.roles["economic_challenger"].support.keys()
                                     & set(spec.SCENARIO_FILES)), 15)
                for role, records in source.roles.items():
                    self.assertEqual(list(records.outputs), spec.destinations(role))
                    self.assertFalse(any("guide" in k for k in records.support))
                self.assertEqual(len({source.roles[k].raw for k in spec.SCENARIOS}), 1)
                self.assertEqual(len({source.roles[k].raw for k in spec.VARIABLES}), 1)
                self.assertEqual(source.roles["omission_auditor"].raw,
                                 source.roles["evidence_assembler"].raw)
                self.assertEqual(source.roles["economic_challenger"].raw,
                                 source.pair["challenge-work.json"])

    def test_pins_and_disjoint_materials(self):
        for case in spec.CASES:
            with self.subTest(case=case):
                frozen = packages.freeze(case)
                self.assertEqual(packages.fingerprint(frozen), spec.ROOTS[case])
                for role in spec.ROLES:
                    files = frozen[role]
                    self.assertFalse(any("guide" in k or "private" in k for k in files))
                    self.assertEqual("economic-review-v2.md" in files, case.endswith("v2"))
                    self.assertNotIn("comparison-base.json", files)
                    self.assertNotIn("assignment.json", files)
                    if role in spec.SCENARIOS:
                        self.assertEqual(set(files) & set(spec.SCENARIO_FILES), set(spec.destinations(role)))

    def test_expanded_comparison_and_independent_retrieval(self):
        case = spec.CASES[0]
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            result = compare.positive(root, case, compare.guides.inventory())
            self.assertEqual(result["decision"], "match")
            self.assertEqual(len(result["A"]["handoffs"]), 13)
            self.assertEqual(result["A"]["handoffs"], result["B"]["handoffs"])
            self.assertGreater(result["B"]["guide_bytes"], 0)
            self.assertEqual(result["A"]["guide_bytes"], 0)
            self.assertEqual(result["A"]["supplied_bytes"] - result["B"]["supplied_bytes"],
                             result["B"]["reconstructed_bytes"])
            frozen = packages.freeze(case)
            run.validate_result(case, result, frozen)
            for key, changed in (("decision", "reject"), ("differences", ["ignored"]), ("failures", 1),
                                 ("manual_interventions", False), ("reconstructed_bytes", 0), ("guide_bytes", 1),
                                 ("receipt_bytes", 0), ("supplied_bytes", 1), ("repeated_bytes", 2),
                                 ("preparation_ns", -1), ("verification_ns", None)):
                altered = deepcopy(result)
                altered["B"][key] = changed
                with self.subTest(key=key), self.assertRaises(ValueError):
                    run.validate_result(case, altered, frozen)
            with self.assertRaises(ValueError):
                run.validate_result(case, dict(result, fallback="anything"), frozen)
            for side in ("A", "B"):
                self.assertEqual(result[side]["manual_interventions"], 0)
                self.assertTrue(result[side]["retrieved"])
            altered = root / case / "B-copy" / "scenario_e" / "scenario_e.md"
            altered.write_bytes(altered.read_bytes() + b" ")
            with self.assertRaisesRegex(ValueError, "scenario_e.md"):
                compare.recheck(root / case, case, "B", compare.guides.inventory())
            batch = dict(packages={case: result}, private_warnings={})
            with patch.object(spec, "CASES", (case,)), self.assertRaisesRegex(ValueError, "scenario_e.md"):
                run.final_check(root, batch, compare.guides.inventory())
            self.assertEqual(batch["packages"][case]["decision"], "fallback")
            self.assertEqual(batch["packages"][case]["B"]["failures"], 1)
            self.assertEqual(batch["status"], "fallback")

    def test_limitations_and_report_identity(self):
        case = "fresh-operating_v2"
        data = packages.freeze(case)
        warnings = run.private_warnings(data)
        self.assertEqual(set(warnings), set(spec.SCENARIOS))
        self.assertTrue(all("Source manifest unavailable" in s for s in warnings.values()))
        self.assertNotIn("source_manifest", json.loads(data["scenario_a"][packages.INPUT]))
        self.assertIn("source-manifest.json", data["scenario_a-support"])
        self.assertEqual(run.private_warnings(packages.freeze("fresh-operating_v1")), {})
        index = compare.guides.inventory()
        header = run.header(index)
        for field in ("unknown", "reviewer", "generator", "external_holds", "roots"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                run.validate_header(dict(header, **{field: None}), index)

    def test_failed_candidate_needs_a_complete_fallback(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            index = compare.guides.inventory()
            case = spec.CASES[0]
            with patch.object(compare, "reconstruct", side_effect=ValueError("broken candidate")):
                record = compare.positive(root, case, index)
            self.assertEqual(record["decision"], "fallback")
            self.assertIn("broken candidate", record["defect"])
            (root / case / "A-copy" / "lead" / "lead.json").write_bytes(b"{}")
            self.assertEqual(compare.fallback(root / case, case, index)["decision"], "hold")

    def test_filesystem_types_and_limits(self):
        from types import SimpleNamespace
        import stat
        for mode, links, flags in ((stat.S_IFLNK, 1, 0), (stat.S_IFREG, 2, 0),
                                  (stat.S_IFREG, 1, stat.FILE_ATTRIBUTE_REPARSE_POINT)):
            with self.assertRaises(ValueError):
                compare.check_metadata(SimpleNamespace(st_mode=mode, st_nlink=links,
                                                       st_file_attributes=flags), "fixture")
        with tempfile.TemporaryDirectory() as work:
            self.assertEqual(len(faults.prep._output_path(work, "a" * 240).name), 240)
            self.assertEqual(faults.upload_name("a" * 120), "a" * 120)
            self.assertEqual(len(faults.pins([faults.prep._pin(str(i), b"x") for i in range(500)])), 500)

    def test_inert_controls(self):
        examples = {c: packages.freeze(c) for c in set(map(gates.case_for, spec.GATES))}
        for name, expected in spec.GATES.items():
            groups = examples[gates.case_for(name)]
            with self.subTest(name=name):
                initial = packages.fingerprint(groups)
                self.assertEqual(gates.observe(groups, name)["decision"], expected)
                self.assertEqual(initial, packages.fingerprint(groups))

    def test_files_and_plan_fixtures(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)
            for case in set(map(faults.case_for, spec.FILE_CASES)):
                data = packages.freeze(case)
                for side in ("A-copy", "B-copy"):
                    root = path / case / side
                    root.mkdir(parents=True)
                    for group in (faults.ROLE, faults.ROLE + "-support"):
                        files = data[group].copy()
                        compare.write(root / group, files)
                        if group == faults.ROLE:
                            receipt = compare._receipts(root / group, group, files)
                            (root / group / packages.HANDOFF).write_bytes(receipt[packages.HANDOFF])
            for name, expected in spec.FILE_CASES.items():
                with self.subTest(name=name):
                    pair = [faults.observe(path, side, name, path / (name + side)) for side in "AB"]
                    self.assertEqual(tuple(r["decision"] for r in pair), expected[:2])
                    self.assertEqual(faults.disposition(*pair), expected[2])
                    for side, record in zip("AB", pair):
                        if name in faults.EXTRA:
                            receipt = record["supplemental_handoff"]
                            self.assertEqual([o["file"]["path"] for o in receipt["output_checks"]
                                              if o["additional"]], [faults.EXTRA[name][0]])
                            self.assertNotEqual(packages.digest(packages.encoded(receipt)), record["original_handoff"])
                        if record["link_mode"] == "synthetic-stat":
                            self.assertNotIn("mirror.json", record["differences"])
                            self.assertIn("link-denied.txt", record["differences"])
                        self.assertEqual(record, faults.observe(path, side, name, path / (name + side), replay=True))

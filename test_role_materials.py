"""Synthetic inspection only. No assignments, host, application, database or saved work."""
import hashlib
import json
from pathlib import Path
from dataclasses import replace
import subprocess
import sys
import unittest
from unittest.mock import patch

from maintenance.role_materials import guides


ROLES = (
    "evidence_assembler omission_auditor evidence_verifier variable_evidence "
    "variable_challenger variable_impact lead scenario_a scenario_b scenario_c "
    "scenario_d scenario_e economic_challenger"
).split()
CONTRACTS = (["work-review-preflight.md"] * 3 + ["agentic-review-provenance.md"] * 4
             + ["economic-review.md"] * 6)
VARIANTS = ("operating_v1", "financial_v1", "operating_v2")


class MaterialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = guides.inventory()

    def view(self, role, route="fresh", variant="operating_v1"):
        return guides.brief(self.index, role, route, variant)

    def test_inventory(self):
        index = self.index
        self.assertEqual(index["reader"], 194)
        self.assertEqual(len(index["canonical"]), 10)
        self.assertEqual(len(index["workstreams"]), 9)
        self.assertEqual(len(index["reading"]), 12)
        self.assertEqual(len(index["sources"]), 52)
        self.assertEqual(len(index["sections"]), 723)
        self.assertEqual(len(index["changes"]), 94)
        self.assertEqual(index["external_holds"], ["pilot", "project"])
        self.assertEqual(set(index["duties"]), {f"{i:02}" for i in range(1, 100)})
        self.assertEqual({d for order in index["reading"] for d in order["duties"]}, set(index["duties"]))
        for key, section in index["sections"].items():
            doc = index["sources"][section["source"]]
            if section["source"] in ("project", "pilot"):
                self.assertIsNone(section["sha256"])
                continue
            raw = (Path(__file__).parent / doc["path"]).read_bytes()
            lines = raw.decode("utf8").splitlines(keepends=True)
            selected = "".join(lines[section["first"]-1:section["last"]]).encode()
            self.assertEqual(hashlib.sha256(selected).hexdigest(), section["sha256"], key)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), section["parent"], key)
        for edit in index["changes"]:
            self.assertIn(edit["parent"], {s["parent"] for s in index["sections"].values()})

    def test_matrix_has_separate_destinations_and_complete_methods(self):
        self.assertEqual(set(ROLES), set(self.index["contracts"]))
        for route in ("fresh", "targeted"):
            for variant in VARIANTS:
                names = set()
                for role, contract in zip(ROLES, CONTRACTS):
                    with self.subTest(role=role, route=route, variant=variant):
                        v = self.view(role, route, variant)
                        self.assertEqual(v["contract"]["path"], contract)
                        self.assertEqual(len(v["contract"]["sha256"]), 64)
                        self.assertEqual(len(v["methods"]), 10)
                        self.assertEqual(v["private_checks"]["ceiling"], 3)
                        self.assertTrue(v["duties"] and v["inputs"] and v["question"])
                        self.assertTrue(all(d["sections"] for d in v["duties"]))
                        self.assertTrue(all(x is None for x in v["observations"].values()))
                        self.assertEqual(v["delivery"], "prohibited")
                        paths = [o["path"] for o in v["destinations"]]
                        self.assertFalse(names.intersection(paths))
                        names.update(paths)
                        self.assertEqual(len(paths), len(set(paths)))
                        for field in v["fields"]:
                            self.assertEqual(set(field), {"path", "names", "type", "count", "unit",
                                                          "condition", "authority", "sections", "destination"})
                            self.assertTrue(all(field.values()))
                            self.assertIn(field["destination"], paths)
                            self.assertIn(field["authority"], v["references"])
                            for name in field["sections"]:
                                key = name.split(":")[0]
                                self.assertEqual(v["references"][key]["sections"][name],
                                                 self.index["sections"][name]["sha256"])
                        if route == "fresh":
                            for excluded in ("source_variable_id", "removed_variables", "prior_score"):
                                self.assertNotIn(excluded, json.dumps(v))
                        guides.check(self.index, role, route, variant, guides.encode(v), guides.captures())
        for unsupported in (("impact_1",), ("lead", "historical"), ("scenario_d", "fresh", "financial_v2")):
            with self.assertRaises(ValueError):
                self.view(*unsupported)

    def test_windows_support_digest_does_not_replace_raw_pin(self):
        read = Path.read_bytes

        def windows(path):
            data = read(path)
            if path.name in CONTRACTS:
                return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            return data

        with patch.object(Path, "read_bytes", windows):
            idx = guides.inventory()
            for role, name in zip(ROLES, CONTRACTS):
                source = windows(Path(__file__).parent / "docs" / name)
                out = guides.brief(idx, role, "fresh", "operating_v1")["contract"]
                self.assertEqual(out["sha256"], hashlib.sha256(source).hexdigest())
                self.assertEqual(out["bytes"], len(source))
                self.assertEqual(idx["local_snapshot"]["work_release"]["supporting_hashes"][name],
                                 hashlib.sha256(source.replace(b"\r\n", b"\n")).hexdigest())

    def test_stdout_matches_exact_inspected_bytes(self):
        output = subprocess.check_output(
            [sys.executable, "-B", "-X", "utf8", "-S", "-m", "maintenance.role_materials.guides",
             "--role", "evidence_verifier", "--route", "fresh", "--variant", "operating_v1"],
            cwd=Path(__file__).parent)
        self.assertEqual(self.check_verifier(output, guides.captures()), hashlib.sha256(output).hexdigest())

    def test_authority_and_context_omissions_or_leaks(self):
        # The candidate cannot choose the expected role, variant, content or boundary.
        for change in (
                lambda v: v["duties"].pop(), lambda v: v["contract"].clear(),
                lambda v: v["methods"].pop(), lambda v: v["fields"].pop(),
                lambda v: v["inputs"].pop(), lambda v: v["destinations"].pop(),
                lambda v: v["captures"].pop(), lambda v: v.update(peer_answer="private"),
                lambda v: v["contract"].update(path="OLD_20261010.json"),
                lambda v: v["methods"][0].update(target=123),
                lambda v: v["fields"][0].update(qualification="skip"),
                lambda v: v["private_checks"].update(transcript=[]),
                lambda v: v["observations"].update(inherited_context=True),
                lambda v: v["private_checks"].update(ceiling=3.0),
                lambda v: v.update(role="lead")):
            v = self.view("evidence_verifier")
            change(v)
            with self.assertRaises(ValueError):
                self.check_verifier(guides.encode(v), guides.captures())
        good = guides.encode(self.view("evidence_verifier"))
        for bad in ({}, {"a": b"metadata"}, {**guides.captures(), "peer": b"hidden"}):
            with self.assertRaises(ValueError):
                self.check_verifier(good, bad)
        fixtures = guides.captures()
        key = next(iter(fixtures))
        self.assertIn(b"qualification", fixtures[key])
        fixtures[key] = fixtures[key].replace(b"qualification", b"")
        with self.assertRaises(ValueError):
            self.check_verifier(good, fixtures)
        with self.assertRaises(ValueError):
            self.check_verifier(b'{"role":"lead",' + good[1:], guides.captures())

    def check_verifier(self, raw, captures):
        return guides.check(self.index, "evidence_verifier", "fresh", "operating_v1", raw, captures)

    def test_non_dispatch_tasks_and_blind_boundaries(self):
        tasks = self.index["tasks"]
        self.assertTrue({"admission", "coordination", "discovery", "lineage", "intake",
                         "impact_1", "impact_2", "impact_3", "proposal_1", "proposal_2", "proposal_3",
                         "edit_reconciler", "targeted_decision", "other_routes", "validation",
                         "recovery", "publication"} <= set(tasks))
        self.assertFalse(set(tasks).intersection(ROLES))
        self.assertTrue(all(set(t["duties"]) <= self.index["duties"].keys() for t in tasks.values()))
        self.assertEqual(self.view(ROLES[0])["inputs"], self.view(ROLES[1])["inputs"])
        self.assertEqual(len(self.view("evidence_verifier")["inputs"]), 6)
        for group in (ROLES[3:6], ROLES[7:12]):
            for role in group:
                self.assertEqual(self.view(group[0])["inputs"], self.view(role)["inputs"])
        self.assertEqual(len(self.view("omission_auditor")["topics"]), 8)
        self.assertIn("reviewers", self.view("lead")["inputs"])
        self.assertEqual(len(self.view("economic_challenger")["scopes"]), 7)
        self.assertEqual(len(self.view("economic_challenger", variant="operating_v2")["scopes"]), 8)

    def test_role_specific_fields(self):
        def names(v):
            return {n for f in v["fields"] for n in f["names"]}
        for role, expected in zip(ROLES[:7], ("draft_claims", "coverage", "binding",
                                              "proposed_confidence", "evidence_against",
                                              "proposed_importance", "final_set_hash")):
            self.assertIn(expected, names(self.view(role)))
        self.assertNotIn("proposed_confidence", names(self.view("variable_impact")))
        self.assertFalse("driver_id" in names(self.view("lead", "targeted")))
        self.assertIn("removed_variables", names(self.view("lead", "targeted")))
        for variant in VARIANTS:
            for role in ROLES[7:12]:
                v = self.view(role, variant=variant)
                self.assertEqual([o["kind"] for o in v["destinations"]], ["output", "companion", "output"])
                self.assertEqual([o["format"] for o in v["destinations"]], ["json", "json", "text"])
                fields = names(v)
                self.assertTrue({"opening", "year", "name", "funding_notes", "years", "owner_cash",
                                 "shares_close", "probability", "price_high", "valuation",
                                 "preferred_close", "sbc_offset_cash", "shares_per_traded_unit"} <= fields)
                self.assertEqual("common_equity_close" in fields, variant == "financial_v1")
                self.assertEqual("cash_taxes" in fields, variant != "financial_v1")
                self.assertEqual("remaining_units" in fields, variant == "operating_v2")
                self.assertEqual("asset_transfers" in fields, variant == "operating_v2")
                self.assertEqual("asset_inventory" in v["inputs"], variant == "operating_v2")
                self.assertEqual("assets" in v["references"], variant == "operating_v2")
        self.assertTrue({"coverage", "sensitivity", "source_ids", "resolution", "retained",
                         "outlier_dispositions"} <= names(self.view("economic_challenger")))

    def test_contract_anchors_and_separate_handoffs(self):
        for task in self.index["tasks"].values():
            self.assertTrue(task["inputs"] and task["preserve"] and task["boundary"])
        self.assertIn("resolution_N", self.index["tasks"])
        for role, duty in zip(ROLES, "20 21 59 26 27 28 29 33 33 33 33 33 40".split()):
            v = self.view(role)
            self.assertIn(duty, {r["id"] for r in v["duties"]})
            self.assertEqual(v["subscription_author"], role not in ("lead", "economic_challenger"))
            for f in v["fields"]:
                self.assertTrue(v["references"][f["authority"]]["sections"], (role, f["names"]))
            if role in ROLES[7:12]:
                self.assertIn("forecast_rationales", v["separate_records"])
                self.assertIn("downside_tests", v["separate_records"])
            if role == "lead":
                self.assertFalse(any("review" in row["names"] for row in v["fields"]))
        self.assertIn("review", {n for row in self.index["tasks"]["validation"]["preflight_fields"]
                                 for n in row["names"]})

    def test_account_for_every_duty_in_role_or_separate_task(self):
        mapped = {d for task in self.index["tasks"].values() for d in task["duties"]}
        self.assertIn("22", self.index["tasks"]["evidence_reconciliation"]["duties"])
        for role in ROLES:
            for route in ("fresh", "targeted"):
                for variant in VARIANTS:
                    v = self.view(role, route, variant)
                    mapped.update(r["id"] for r in v["duties"])
                    for record in v["separate_records"].values():
                        name = record["authority"]
                        self.assertIn(name, v["references"][name.split(":")[0]]["sections"])
        self.assertEqual(mapped, set(self.index["duties"]))
        tasks = self.index["tasks"]
        self.assertNotIn("99", tasks["discovery"]["duties"])
        historical = {i for i, d in self.index["duties"].items() if d["status"] == "historical"}
        self.assertEqual(historical, set(tasks["historical_only"]["duties"]))
        self.assertFalse(any(historical.intersection(t["duties"])
                             for k, t in tasks.items() if k != "historical_only"))
        for name in ("impact_1", "impact_2", "impact_3", "proposal_1", "proposal_2", "proposal_3",
                     "edit_reconciler", "resolution_N"):
            self.assertIn("handoff", tasks[name]["preserve"])
        self.assertIn("payload_preparation", tasks["validation"]["preserve"])
        self.assertIn("model_only", tasks["targeted_decision"]["preserve"])
        resolution = tasks["resolution_N"]
        for field in ("agent_id", "input_hash", "reason", "evidence", "unresolved", "resolved", "finding"):
            self.assertIn(field, resolution["reviewer_fields"])
        self.assertEqual(resolution["lead_fields"], ["target_id", "finding", "reason"])
        for task in ("intake", "edit_reconciler", "targeted_decision"):
            self.assertEqual(tasks[task]["decision_gate"], "unresolved and model_only must both be false")
        self.assertIn("reconciler_hash", tasks["edit_reconciler"]["lead_fields"])
        self.assertNotIn("reconciler_hash", tasks["edit_reconciler"]["reviewer_fields"])
        self.assertIn("forbid", tasks["targeted_decision"]["preserve"])
        for role, name, section in (("evidence_assembler", "draft_pack", "pack:77-84"),
                                    ("variable_evidence", "reasoning", "proof:37-101"),
                                    ("economic_challenger", "findings", "econ:253-278")):
            rows = self.view(role, "targeted")["fields"]
            self.assertIn(section, next(f["sections"] for f in rows if name in f["names"]))

    def test_materials_match_independent_economic_examples(self):
        from maintenance.economic_pair import reference

        def verify(rows, value, path="/"):
            if isinstance(value, dict):
                names = {n for r in rows if r["path"] == path for n in r["names"]}
                self.assertEqual(names, set(value), path)
                for key, child in value.items():
                    if key not in ("asset_units", "asset_units_close"):
                        verify(rows, child, path.rstrip("/") + "/" + key)
            elif isinstance(value, list) and value:
                verify(rows, value[0], path + "/*")

        for case in reference.CASES:
            label, sector, version = case.split("-")
            route = "fresh" if label == "fresh" else "targeted"
            variant = sector + "_" + version
            parents, expected, challenge = reference.example(case)
            request = json.loads(parents["request.json"])
            review = json.loads(expected["economic-before.json"])
            for role in ROLES[7:12]:
                v = self.view(role, route, variant)
                for spec, original in zip(v["destinations"], (request["scenario_runs"][0],
                                                               review["scenario_models"][0])):
                    verify([f for f in v["fields"] if f["destination"] == spec["path"]], original)
            verify(self.view("economic_challenger", route, variant)["fields"], challenge)

    def test_renderer_drift_is_detected(self):
        stage = "scenario_b"
        for defect in ("addition", "omission"):
            bad = self.view(stage)
            if defect == "addition":
                bad["peer_answer"] = "hidden"
            else:
                bad["fields"] = [f for f in bad["fields"] if "debt_repaid" not in f["names"]]
            with patch.object(guides, "brief", return_value=bad):
                rendered = guides.encode(self.view(stage))
                with self.assertRaises(ValueError):
                    guides.check(self.index, stage, "fresh", "operating_v1", rendered, guides.captures())
        altered = {k: v.replace(b"qualification", b"") for k, v in guides.captures().items()}
        with patch.object(guides, "captures", return_value=altered):
            with self.assertRaises(ValueError):
                self.check_verifier(guides.encode(self.view("evidence_verifier")), altered)

    def test_shared_contract_changes_cannot_approve_themselves(self):
        from maintenance.role_materials.fields import Outline
        original = Outline.add

        def incorrect_unit(self, *args, **kwargs):
            original(self, *args, **kwargs)
            if "shares_close" in self.rows[-1]["names"]:
                self.rows[-1]["unit"] = "million USD"

        for change in (patch.dict(guides.BOUNDARY, peer_answer="private"),
                       patch.dict(guides.BOUNDARY, exclusions="accept prior targets"),
                       patch.object(Outline, "add", incorrect_unit)):
            with change, self.assertRaises(ValueError):
                v = self.view("scenario_b")
                guides.check(self.index, "scenario_b", "fresh", "operating_v1", guides.encode(v), guides.captures())

    def test_every_reference_resolves_and_operational_limits_survive(self):
        for role in ROLES:
            for route in ("fresh", "targeted"):
                for variant in VARIANTS:
                    v = self.view(role, route, variant)
                    for key, ref in v["references"].items():
                        self.assertTrue(ref["sections"], (role, route, variant, key))
                        for name, sha in ref["sections"].items():
                            self.assertEqual(name.split(":")[0], key)
                            self.assertEqual(len(sha), 64)
                    if role.startswith("scenario_"):
                        condition = next(f["condition"] for f in v["fields"] if "probability" in f["names"])
                        self.assertIn("100%", condition)
                        self.assertIn("models:23-34", v["references"]["models"]["sections"])
                    if role == "lead":
                        self.assertIn("neutral", " ".join(v["supporting"]))
                        self.assertIn("vars:487-488", v["references"]["vars"]["sections"])
                    if role == "economic_challenger":
                        self.assertIn("econ:72-89", v["references"]["econ"]["sections"])
                        self.assertIn("revenue", v["separate_records"]["forecast_rationales"]["count"])

    def test_discovery_and_reviewer_contracts(self):
        assembler = self.view("evidence_assembler")
        self.assertIn("mandatory history", " ".join(assembler["supporting"]))
        for path in ("cash_reconciliation.json", "growth_trajectory.json"):
            status, = [f for f in assembler["fields"] if f["destination"] == path and "status" in f["names"]]
            self.assertEqual(status["condition"], "must equal complete")
        assets = self.view("scenario_a", variant="operating_v2")
        scope, = [f for f in assets["fields"] if "accounting_scope" in f["names"]]
        self.assertIn("outside_operating_profit_and_owner_cash", scope["condition"])
        for route in ("fresh", "targeted"):
            for role in ROLES[:3]:
                v = self.view(role, route)
                root = {n for f in v["fields"] if f["path"] == "/" and f["destination"] == role + ".json"
                        for n in f["names"]}
                common = {"role", "run_id", "input_hash", "binding", "findings"}
                if role == "evidence_verifier":
                    self.assertEqual(root, common | {"checks", "correction_requests"})
                else:
                    self.assertEqual(root, common | {"independent_first_pass"} |
                                     ({"draft_pack", "draft_claims"} if role == "evidence_assembler" else {"coverage"}))
                    discovery = v["separate_records"]["discovery"]
                    self.assertEqual(discovery["text"].split(), "source_id document_id url source_type status".split())
                    self.assertIn("contrary", discovery["detail"])
                    self.assertIn("primary", discovery["boolean"])
            for role in ROLES[3:6]:
                v = self.view(role, route)
                fields = {n for f in v["fields"] if f["path"] == "/records/*" for n in f["names"]}
                score = ({"proposed_importance", "value_bridge"} if role == "variable_impact" else
                         {"proposed_confidence", "evidence_for", "evidence_against"})
                if route == "fresh":
                    self.assertEqual(fields, score | {"driver_id", "reasoning"})
                else:
                    saved = set(reviewer(role)["records"][0])
                    self.assertEqual(fields, saved | {"base_relative_impact", "reasoning"})
                    self.assertIn("never combine", next(f["condition"] for f in v["fields"]
                                                        if "reasoning" in f["names"]))
        for role in ROLES[7:12]:
            rows = self.view(role)["fields"]
            self.assertIn("nondecreasing", next(f["condition"] for f in rows if "price_low" in f["names"]))

    def test_lead_shapes_match_current_readers(self):
        from agentic_review_provenance import canonical_hash, validate_lead_adjudication
        from fresh_inputs import FINAL
        from review_proposal import check_scenario_identity, lead_records
        from targeted_review import changes

        def fields(v, path):
            return {n: row["condition"] for row in v["fields"] if row["path"] == path for n in row["names"]}

        previous = dict(id=14, variable_text="fictional", variable_type="Bullish",
                        driver_category="Core Driver", confidence=3, importance=4)
        successor = dict(previous, source_variable_ids=[14], source_variable_id=14)
        del successor["id"]
        frozen = dict(key_variables=[successor], removed_variables=[])
        self.assertEqual(changes([previous], [successor], []), [])
        check_scenario_identity(dict(symbol="TEST", base_version_id=5, id="offline"), frozen)
        decision = dict(unresolved_issue_count=0, final_set_hash=canonical_hash(frozen),
                        base_reconciliation="fixture", source_review_notes="fixture",
                        decisions=[dict(source_variable_id=14, reasoning="fixture")])
        for variant in VARIANTS:
            fresh = self.view("lead", "fresh", variant)
            self.assertEqual(set(fields(fresh, "/key_variables/*")), FINAL)
            self.assertEqual(set(fields(fresh, "/")), {"lead", "key_variables"})
            targeted = self.view("lead", "targeted", variant)
            spec = fields(targeted, "/key_variables/*")
            self.assertIn("every successor", spec["source_variable_ids"])
            self.assertIn("optional", spec["source_variable_id"])
            original = (dict(frozen, **decision) if variant == "operating_v2" else dict(frozen, lead=decision))
            self.assertEqual(set(fields(targeted, "/")), set(original))
            record, = lead_records([original], frozen)
            validate_lead_adjudication(record, canonical_hash(frozen), {14})
            if variant == "operating_v2":
                self.assertTrue(frozen.keys() <= record.keys())
                self.assertTrue(decision.keys() <= fields(targeted, "/").keys())


def raw(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def reviewer(stage="variable_evidence", *, bridge=False):
    # Independently specify the fixture and expected field spelling.
    packet = dict(fixture="offline_saved_list_v1", variables=[
        dict(source_variable_id=41, variable="Fixture α", type="Bullish", driver_category="Core Driver"),
        dict(source_variable_id=57, variable="Fixture β", type="Bearish", driver_category="Potential Driver")])
    role = {"variable_evidence": "evidence", "variable_challenger": "challenger",
            "variable_impact": "financial_impact"}[stage]
    key = hashlib.sha256(json.dumps(packet, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    rows = []
    for identity in packet["variables"]:
        r = dict(identity, rubric_version="five_year_outcome_v2_2026_12_07",
                 evidence_for=[dict(source_id="S1", date="2026-01-03", detail="α / text")],
                 evidence_against=[dict(source_id="S2", date="2026-01-04", detail="qualification")],
                 five_year_reasoning=" A\r\nβ\n\t留 / «quoted» ", classification_or_wording_issue="retained",
                 overlap_or_missing_driver="unresolved", uncertainty="preserve", change_cause="mixed")
        if role == "financial_impact":
            r.update(proposed_importance=5.1, base_relative_impact="conditional", value_bridge=(
                dict(unit="USD/share", low=-1.0, high=1, assumptions=["one", "two"], source_ids=["S2", "S1"],
                     dissent="do not erase\r\nobjection") if bridge else "original text with dissent"))
        else:
            r["proposed_confidence"] = 6.0
        rows.append(r)
    return dict(role=role, run_id="offline-" + stage, input_hash=key, blind_first_pass=True, records=rows)


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        from maintenance.role_materials import projections
        self.codec = projections

    def test_exact_rationale_projection_under_each_explicit_role(self):
        for stage in ("variable_evidence", "variable_challenger", "variable_impact"):
            record = reviewer(stage)
            source = raw(record)
            expected = source.replace(b'"five_year_reasoning":', b'"reasoning":')
            p = self.codec.project(source, stage, "saved_rationale_fixture_v1")
            self.assertEqual(p.source, source)
            self.assertEqual(p.destination, expected)
            self.assertEqual(self.codec.inverse(expected, stage, p.profile), source)
            self.assertEqual(p.pointers, tuple((f"/records/{i}/five_year_reasoning", f"/records/{i}/reasoning")
                                               for i in range(2)))
            for name, value in (("source", source), ("destination", expected)):
                binding = p.receipt()[name]
                self.assertEqual(binding["bytes"], len(value))
                self.assertEqual(binding["sha256"], hashlib.sha256(value).hexdigest())
            self.assertTrue(p.receipt()["round_trip"])
            with self.assertRaises(ValueError):
                replace(p, pointers=()).receipt()
            self.assertEqual(p.receipt()["ids"], [41, 57])
            if stage != "variable_impact":
                self.assertNotIn(b"base_relative_impact", expected)

    def test_explicit_synthetic_bridge_only_with_exact_inverse(self):
        stage = "variable_impact"
        doc = reviewer(stage, bridge=True)
        source = raw(doc)
        for profile in (None, "production", "saved_rationale_fixture_v1"):
            with self.assertRaises(ValueError):
                self.codec.project(source, stage, profile)
        profile = "saved_bridge_fixture_v1"
        p = self.codec.project(source, stage, profile)
        for i, item in enumerate(doc["records"]):
            item["value_bridge"] = raw(item["value_bridge"]).decode()
            self.assertIn((f"/records/{i}/value_bridge", f"/records/{i}/value_bridge"), p.pointers)
        expected = raw(doc).replace(b'"five_year_reasoning":', b'"reasoning":')
        self.assertEqual(p.destination, expected)
        self.assertEqual(self.codec.inverse(expected, stage, profile), source)
        with self.assertRaises(ValueError):
            self.codec.inverse(expected, stage, "saved_bridge_v2")
        for bad in ("rounded", "", "{}", '{"unit":"USD/share","unit":"USD/share"}', "null"):
            changed = json.loads(expected)
            changed["records"][1]["value_bridge"] = bad
            with self.assertRaises(ValueError):
                self.codec.inverse(raw(changed), stage, profile)

    def test_conflicts_omissions_and_unbound_inputs_hold(self):
        stage = "variable_evidence"
        for change in (
                lambda d, r: d.update(role="financial_impact"), lambda d, r: d.update(input_hash="0" * 64),
                lambda d, r: d.update(run_id="offline-variable_challenger"),
                lambda d, r: d.update(blind_first_pass=1), lambda d, r: d.update(omitted=False),
                lambda d, r: d["records"].pop(), lambda d, r: d["records"].append(r),
                lambda d, r: r.update(reasoning=r["five_year_reasoning"]),
                lambda d, r: r.update(variable="stale"), lambda d, r: r.update(type="Bearish"),
                lambda d, r: r.update(five_year_reasoning="  "), lambda d, r: r.update(rubric_version="legacy"),
                lambda d, r: r.update(source_variable_id=41.0), lambda d, r: r.update(source_variable_id=57),
                lambda d, r: r.update(proposed_confidence=True), lambda d, r: r.update(proposed_confidence=4.01),
                lambda d, r: r.update(base_relative_impact=None), lambda d, r: r.pop("uncertainty"),
                lambda d, r: r.pop("five_year_reasoning"), lambda d, r: r.pop("evidence_for"),
                lambda d, r: r["evidence_for"][0].update(peer="hidden"),
                lambda d, r: r["evidence_for"][0].update(source_id="missing")):
            d = reviewer()
            change(d, d["records"][0])
            with self.assertRaises(ValueError):
                self.codec.project(raw(d), stage, "saved_rationale_fixture_v1")
        good = raw(reviewer())
        for wrong in ("lead", "variable_impact", "variable_challenger", "evidence"):
            with self.assertRaises(ValueError):
                self.codec.project(good, wrong, "saved_rationale_fixture_v1")
        for bad in (b"\xef\xbb\xbf" + good, good + b"\r\n", good.replace(b"6.0", b"6.00"),
                    good.replace(b'"detail":', b'"detail":"x","detail":'), good.replace(b"6.0", b"NaN")):
            with self.assertRaises(ValueError):
                self.codec.project(bad, stage, "saved_rationale_fixture_v1")

    def test_unsupported_bridges_hold_without_repairs(self):
        for bad in ({"unit": "USD"}, {"low": True}, {"high": float("inf")}, {"low": float("nan")},
                    {"low": 2}, {"dissent": ""}, {"assumptions": []}, {"source_ids": ["unknown"]},
                    {"hidden": "x"}, {"high": "1.00"}):
            doc = reviewer("variable_impact", bridge=True)
            doc["records"][0]["value_bridge"].update(bad)
            with self.assertRaises(ValueError):
                self.codec.project(raw(doc), "variable_impact", "saved_bridge_fixture_v1")

    def test_profiles_cannot_reinterpret_the_same_destination(self):
        stage = "variable_impact"
        p = self.codec.project(raw(reviewer(stage, bridge=True)), stage, self.codec.BRIDGE)
        with self.assertRaises(ValueError):
            self.codec.inverse(p.destination, stage, self.codec.RATIONALE)
        for text in ('{"summary":"flattened"}', '  [1,2]', '{"units":'):
            doc = reviewer(stage)
            doc["records"][0]["value_bridge"] = text
            with self.assertRaises(ValueError):
                self.codec.project(raw(doc), stage, self.codec.RATIONALE)

    def test_exact_tenths_and_overflow_hold(self):
        for stage, key in (("variable_impact", "proposed_importance"),
                           ("variable_challenger", "proposed_confidence")):
            for bad in (5.00000000001, 10**400):
                doc = reviewer(stage)
                doc["records"][0][key] = bad
                with self.assertRaises(ValueError):
                    self.codec.project(raw(doc), stage, self.codec.RATIONALE)
        doc = reviewer("variable_impact", bridge=True)
        doc["records"][0]["value_bridge"]["high"] = 10**400
        with self.assertRaises(ValueError):
            self.codec.project(raw(doc), "variable_impact", self.codec.BRIDGE)

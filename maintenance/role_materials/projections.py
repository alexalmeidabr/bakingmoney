"""Two closed, synthetic saved-list projections. No file I/O or production codec."""
from dataclasses import dataclass
import json
import math

from agentic_review_provenance import canonical_hash, validate_variable_reviewer
from key_variable_scoring_preview import FIVE_YEAR_OUTCOME_V2, _new_rubric_score
from maintenance.work_reference.inventory import digest
from review_drafts import VARIABLE_ROLES
from subscription_evidence import checked_json

VERSION = "offline_projection_v1"
RATIONALE = "saved_rationale_fixture_v1"
BRIDGE = "saved_bridge_fixture_v1"
ENVELOPE = {"role", "run_id", "input_hash", "blind_first_pass", "records"}
NARRATIVE = {"classification_or_wording_issue", "overlap_or_missing_driver", "uncertainty", "change_cause"}
BRIDGE_FIELDS = {"unit", "low", "high", "assumptions", "source_ids", "dissent"}


def require(ok):
    if not ok:
        raise ValueError("unapproved, ambiguous or irreversible fixture projection")


def packet():
    return dict(fixture="offline_saved_list_v1", variables=[
        dict(source_variable_id=41, variable="Fixture α", type="Bullish", driver_category="Core Driver"),
        dict(source_variable_id=57, variable="Fixture β", type="Bearish", driver_category="Potential Driver")])


def serialize(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def parse(raw):
    require(type(raw) is bytes)
    try:
        value = checked_json(raw)
    except (OverflowError, RecursionError) as exc:
        raise ValueError("unrepresentable fixture") from exc
    # This profile admits only exact compact encodings. Never normalize a supplied original.
    require(serialize(value) == raw and isinstance(value, dict))
    return value


def text(value):
    return isinstance(value, str) and bool(value.strip())


def check_bridge(b):
    require(isinstance(b, dict) and b.keys() == BRIDGE_FIELDS and b["unit"] == "USD/share")
    try:
        require(all(type(b[k]) in (int, float) and math.isfinite(b[k]) for k in ("low", "high")))
    except OverflowError as exc:
        raise ValueError("unrepresentable bridge endpoint") from exc
    require(b["low"] <= b["high"] and text(b["dissent"]))
    require(isinstance(b["assumptions"], list) and b["assumptions"] and all(map(text, b["assumptions"])))
    ids = b["source_ids"]
    require(isinstance(ids, list) and ids and all(s in ("S1", "S2") for s in ids) and len(ids) == len(set(ids)))


def validate(doc, stage, profile, *, projected):
    require(stage in VARIABLE_ROLES and profile in (RATIONALE, BRIDGE))
    impact = stage == "variable_impact"
    require(impact or profile != BRIDGE)
    expected = packet()
    variables = {v["source_variable_id"]: v for v in expected["variables"]}
    require(doc.keys() == ENVELOPE and doc["role"] == VARIABLE_ROLES[stage]
            and doc["run_id"] == "offline-" + stage and doc["input_hash"] == canonical_hash(expected)
            and doc["blind_first_pass"] is True)
    rows = doc["records"]
    require(isinstance(rows, list) and len(rows) == len(variables))
    rationale = "reasoning" if projected else "five_year_reasoning"
    extra = {"proposed_importance", "value_bridge", "base_relative_impact"} if impact else {"proposed_confidence"}
    seen = set()
    for r in rows:
        require(isinstance(r, dict))
        key = r.get("source_variable_id")
        require(type(key) is int and key in variables and key not in seen)
        seen.add(key)
        required = (variables[key].keys() | NARRATIVE | extra |
                    {rationale, "rubric_version", "evidence_for", "evidence_against"})
        require(required <= r.keys() <= required | {"base_relative_impact"})
        score = "proposed_importance" if impact else "proposed_confidence"
        _new_rubric_score(r[score], score)
        require(all(r[k] == v for k, v in variables[key].items()) and r["rubric_version"] == FIVE_YEAR_OUTCOME_V2)
        require(all(text(r[k]) for k in NARRATIVE | {rationale}))
        require(r["change_cause"] in ("new evidence", "methodology rescore", "wording", "mixed"))
        require("base_relative_impact" not in r or text(r["base_relative_impact"]))
        for side in ("evidence_for", "evidence_against"):
            require(isinstance(r[side], list) and r[side])  # no empty-list explanation codec in this profile
            for item in r[side]:
                require(isinstance(item, dict) and item.keys() == {"source_id", "date", "detail"})
                require((item["source_id"], item["date"]) in (("S1", "2026-01-03"), ("S2", "2026-01-04"))
                        and text(item["detail"]))
        if profile == BRIDGE:
            bridge = r["value_bridge"]
            if projected:
                require(text(bridge))
                bridge = parse(bridge.encode("utf-8"))
            check_bridge(bridge)
        elif impact:
            # A serialized bridge must never acquire a second valid inverse as prose.
            value = r["value_bridge"]
            require(text(value) and not value.lstrip().startswith(("{", "[")))
    if projected:
        validate_variable_reviewer(doc, canonical_hash(expected), set(variables))


def inverse(destination, stage, profile):
    """Recover from the destination alone, without a source byte cache or guessed values."""
    doc = parse(destination)
    validate(doc, stage, profile, projected=True)
    for i, row in enumerate(doc["records"]):
        original = {}
        for name, value in row.items():
            if name == "value_bridge" and profile == BRIDGE:
                value = parse(value.encode("utf-8"))
            original["five_year_reasoning" if name == "reasoning" else name] = value
        doc["records"][i] = original
    validate(doc, stage, profile, projected=False)
    return serialize(doc)


@dataclass(frozen=True)
class Projection:
    stage: str
    profile: str
    source: bytes
    destination: bytes
    pointers: tuple

    def receipt(self):
        def pin(raw):
            return dict(bytes=len(raw), sha256=digest(raw))
        doc = parse(self.source)
        require(inverse(self.destination, self.stage, self.profile) == self.source)
        expected = []
        for i, row in enumerate(doc["records"]):
            root = f"/records/{i}/"
            for name in row:
                if name == "five_year_reasoning":
                    expected.append((root + name, root + "reasoning"))
                if name == "value_bridge" and self.profile == BRIDGE:
                    expected.append((root + name, root + name))
        require(self.pointers == tuple(expected))
        return dict(version=VERSION, profile=self.profile, stage=self.stage, role=doc["role"],
                    run_id=doc["run_id"], input_hash=doc["input_hash"], rubric=FIVE_YEAR_OUTCOME_V2,
                    ids=[r["source_variable_id"] for r in doc["records"]], pointers=self.pointers,
                    source=pin(self.source), destination=pin(self.destination), round_trip=True)


def project(source, stage, profile):
    doc = parse(source)
    validate(doc, stage, profile, projected=False)
    pointers = []
    for i, row in enumerate(doc["records"]):
        prefix = f"/records/{i}/"
        out = {}
        for name, value in row.items():
            target = "reasoning" if name == "five_year_reasoning" else name
            if name != target or (profile == BRIDGE and name == "value_bridge"):
                pointers.append((prefix + name, prefix + target))
            if profile == BRIDGE and name == "value_bridge":
                value = serialize(value).decode("utf-8")
            out[target] = value
        doc["records"][i] = out
    result = Projection(stage, profile, source, serialize(doc), tuple(pointers))
    result.receipt()
    return result

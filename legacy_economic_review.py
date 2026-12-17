"""Verify an exact predeployment validation checkpoint, not merely an old run.

Only immutable, journal-accepted archive files can authorize continuation of
the original contract. Missing historical proof fails closed into the new gate.
"""
import gzip
import json
import math
from datetime import datetime
from io import BytesIO

MAX_CHECKPOINT_BYTES = 16 * 1024 * 1024
LEGACY_SELECTOR_FIELDS = {"economic_review_legacy_run_id", "economic_review_legacy_reason"}


def _require(condition, detail):
    if not condition:
        raise ValueError("economic_review original validated checkpoint: " + detail)


def _before(value, boundary):
    return type(value) in (int, float) and math.isfinite(value) and 0 < value < boundary


def _document(raw, path):
    """Bound decompression as well as archived bytes; never load ZIP or pickle."""
    try:
        if path.endswith(".json.gz"):
            with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
                raw = stream.read(MAX_CHECKPOINT_BYTES + 1)
        if len(raw) > MAX_CHECKPOINT_BYTES:
            return None
        value = json.loads(raw.decode("utf-8-sig"))
        return value if isinstance(value, dict) else None
    except (ValueError, UnicodeError, OSError, EOFError, RecursionError):
        return None


def verify_original_checkpoint(store, archive, run, boundary, payload, fingerprint):
    """Return server-verified original pins, artifacts and submission fingerprint."""
    stage = run["stages"]["scenario_validation"]
    _require(_before(stage.get("finished_at"), boundary), "validation must have completed before deployment")
    # Snapshot GET truncates events to 100. Eligibility must inspect persisted
    # history so later invalidations cannot disappear behind heartbeat traffic.
    with store.connect() as conn:
        events = conn.execute(
            "SELECT data FROM work_review_events WHERE run_id=? ORDER BY revision DESC", (run["id"],)
        ).fetchall()
    completion = None
    invalidated = False
    for row in events:
        event = json.loads(row[0])
        _require(isinstance(event, dict), "journal event is malformed")
        if event.get("action") == "invalidate" and event.get("stage") not in ("save", "readback"):
            invalidated = True
        if event.get("stage") == "scenario_validation" and event.get("action") == "complete":
            completion = event
            break
    _require(not invalidated, "analysis inputs were invalidated after the accepted validation")
    _require(completion is not None, "no accepted validation completion event")
    _require(_before(completion.get("at"), boundary)
             and completion["at"] == stage["finished_at"]
             and isinstance(stage.get("lease_id"), str)
             and completion.get("lease_id") == stage["lease_id"]
             and completion.get("artifacts") == stage.get("artifacts")
             and bool(stage.get("artifacts")), "current validation differs from the original accepted event")

    manifest = archive.get(run["symbol"], run["id"])
    _require(isinstance(manifest, dict) and isinstance(manifest.get("files"), dict), "archive manifest is malformed")
    try:
        created = datetime.fromisoformat(manifest["created_at"].replace("Z", "+00:00"))
        _require(created.tzinfo is not None and _before(created.timestamp(), boundary),
                 "archive must predate deployment")
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError("economic_review original validated checkpoint: invalid original archive date") from exc
    _require(manifest.get("symbol") == run["symbol"] and manifest.get("run_id") == run["id"]
             and manifest.get("base_version_id") == run["base_version_id"]
             and bool(manifest.get("methodology_hashes"))
             and manifest["methodology_hashes"] == run["input_hashes"],
             "current pins differ from the immutable original archive pins")

    submitted = {k: v for k, v in payload.items() if k not in LEGACY_SELECTOR_FIELDS}
    expected_hash = fingerprint(submitted)  # Existing importer ignores only dry_run.
    original_ref = None
    receipt_ref = None
    for ref in stage["artifacts"]:
        _require(isinstance(ref, dict), "accepted artifact reference is malformed")
        path = ref.get("path", "")
        if (not isinstance(path, str) or not path.endswith((".json", ".json.gz"))
                or type(ref.get("bytes")) is not int or not 0 < ref["bytes"] <= MAX_CHECKPOINT_BYTES):
            continue
        registered = manifest["files"].get(path)
        _require(isinstance(registered, dict) and all(registered.get(k) == ref.get(k) for k in ("path", "sha256", "bytes")),
                 "accepted artifact digest or size differs from the original archive")
        raw, registered = archive.read(run["symbol"], run["id"], path)
        _require(all(registered.get(k) == ref.get(k) for k in ("path", "sha256", "bytes")),
                 "accepted artifact digest or size differs from the archive")
        doc = _document(raw, path)
        if doc is None:
            continue
        if (doc.get("mode") == "new_version" and doc.get("base_version_id") == run["base_version_id"]
                and isinstance(doc.get("scenario_runs"), list)
                and not (LEGACY_SELECTOR_FIELDS & doc.keys())
                and fingerprint(doc) == expected_hash):
            original_ref = dict(ref)
        receipt = (doc.get("data") if type(doc["status_code"]) is int and doc["status_code"] == 200 else None) if "status_code" in doc else doc
        if (isinstance(receipt, dict) and receipt.get("dry_run") is True
                and doc.get("ok") is not False and receipt.get("ok") is not False and receipt.get("mode") == "new_version"
                and receipt.get("symbol") == run["symbol"]
                and receipt.get("base_version_id") == run["base_version_id"]
                and receipt.get("run_count") == len(submitted["scenario_runs"])
                and receipt.get("submission_hash") == expected_hash):
            receipt_ref = dict(ref)
    _require(original_ref is not None and receipt_ref is not None,
             "payload does not match the original submission and successful dry-run receipt")
    return {"original_submission_hash": expected_hash,
            "original_validation_event_id": completion["event_id"],
            "original_validation_revision": completion["revision"],
            "original_submission_artifact": original_ref,
            "original_dry_run_artifact": receipt_ref,
            "input_hashes": dict(manifest["methodology_hashes"])}

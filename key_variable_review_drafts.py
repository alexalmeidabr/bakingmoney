"""Persist new-rubric review packets separately from live analysis versions.

Drafts are append-only and have no reader in legacy ratings, scenario
probabilities, allocations, or the company-details live variable view.
"""

import json

from key_variable_review_preflight import review_key_variable_packet
from key_variable_scoring_preview import SUPPORT_CALCULATION_V2


class ReviewDraftConflict(ValueError):
    """The selected Base or the expected draft revision has changed."""


def _latest_version(conn, symbol):
    return conn.execute(
        """SELECT r.id AS root_id, v.id AS version_id
           FROM analysis_roots r JOIN analysis_versions v
             ON v.analysis_root_id = r.id
           WHERE r.symbol = ?
           ORDER BY v.version_number DESC LIMIT 1""",
        (symbol,),
    ).fetchone()


def _check_base(conn, symbol, packet):
    if not isinstance(packet, dict) or packet.get("symbol") != symbol:
        raise ValueError("Review packet symbol must match the route.")
    latest = _latest_version(conn, symbol)
    if latest is None:
        raise ValueError("A saved analysis version is required for a review draft.")
    version_id = packet.get("base_version_id")
    if type(version_id) is not int or version_id != latest["version_id"]:
        raise ReviewDraftConflict("Base version is no longer the latest saved analysis.")
    return latest


def _review(conn, packet, version_id):
    saved_ids = [row["id"] for row in conn.execute(
        "SELECT id FROM analysis_version_key_variables WHERE analysis_version_id = ?",
        (version_id,),
    )]
    return review_key_variable_packet(packet, saved_variable_ids=saved_ids)


def _metadata(row, latest_id):
    return {
        "id": row["id"],
        "symbol": row["symbol"],
        "base_version_id": row["base_version_id"],
        "methodology_version": row["methodology_version"],
        "support_calculation_version": row["support_calculation_version"],
        "revision": row["revision"],
        "preflight_status": row["preflight_status"],
        "issue_count": row["issue_count"],
        "created_at": row["created_at"],
        "stale_base": row["base_version_id"] != latest_id,
    }


def _insert(conn, *, root_id, symbol, version_id, revision, packet, preflight, now):
    serialized = json.dumps(packet, ensure_ascii=False, allow_nan=False)
    checks = json.dumps(preflight, ensure_ascii=False, allow_nan=False)
    cursor = conn.execute(
        """INSERT INTO analysis_key_variable_review_drafts (
             analysis_root_id, symbol, base_version_id, methodology_version,
             support_calculation_version, revision, packet_json, preflight_json,
             preflight_status, issue_count, created_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (root_id, symbol, version_id, preflight["methodology_version"],
         SUPPORT_CALCULATION_V2, revision, serialized, checks,
         preflight["status"], len(preflight["issues"]), now),
    )
    return cursor.lastrowid


def create_review_draft(conn, symbol, packet, now):
    """Create first draft for the current Base; never touch analysis_versions."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        latest = _check_base(conn, symbol, packet)
        existing = conn.execute(
            """SELECT id, revision FROM analysis_key_variable_review_drafts
               WHERE analysis_root_id = ? AND base_version_id = ?
                 AND methodology_version = ?
               ORDER BY revision DESC LIMIT 1""",
            (latest["root_id"], latest["version_id"], packet.get("methodology_version")),
        ).fetchone()
        if existing:
            raise ReviewDraftConflict(
                f"Review draft already exists at revision {existing['revision']}; update draft {existing['id']}."
            )
        preflight = _review(conn, packet, latest["version_id"])
        draft_id = _insert(
            conn, root_id=latest["root_id"], symbol=symbol,
            version_id=latest["version_id"], revision=1,
            packet=packet, preflight=preflight, now=now,
        )
        result = get_review_draft(conn, symbol, draft_id)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise


def revise_review_draft(conn, symbol, draft_id, packet, expected_revision, now):
    """Append a revision if the caller reviewed the current saved draft."""
    if type(expected_revision) is not int or expected_revision < 1:
        raise ValueError("expected_revision must be a positive integer.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        latest = _check_base(conn, symbol, packet)
        previous = conn.execute(
            """SELECT * FROM analysis_key_variable_review_drafts
               WHERE id = ? AND analysis_root_id = ?""",
            (draft_id, latest["root_id"]),
        ).fetchone()
        if previous is None:
            raise ValueError("Review draft not found for this symbol.")
        if previous["base_version_id"] != latest["version_id"]:
            raise ReviewDraftConflict("Review draft is attached to an older Base version.")
        if previous["methodology_version"] != packet.get("methodology_version"):
            raise ValueError("A revision cannot change the scoring methodology version.")
        current = conn.execute(
            """SELECT id, revision FROM analysis_key_variable_review_drafts
               WHERE analysis_root_id = ? AND base_version_id = ?
                 AND methodology_version = ?
               ORDER BY revision DESC LIMIT 1""",
            (latest["root_id"], latest["version_id"], previous["methodology_version"]),
        ).fetchone()
        if current["id"] != draft_id or current["revision"] != expected_revision:
            raise ReviewDraftConflict(
                f"Review draft has moved to revision {current['revision']} (ID {current['id']})."
            )
        preflight = _review(conn, packet, latest["version_id"])
        new_id = _insert(
            conn, root_id=latest["root_id"], symbol=symbol,
            version_id=latest["version_id"], revision=expected_revision + 1,
            packet=packet, preflight=preflight, now=now,
        )
        result = get_review_draft(conn, symbol, new_id)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise


def get_review_draft(conn, symbol, draft_id):
    row = conn.execute(
        """SELECT d.* FROM analysis_key_variable_review_drafts d
           JOIN analysis_roots r ON r.id = d.analysis_root_id
           WHERE r.symbol = ? AND d.id = ?""",
        (symbol, draft_id),
    ).fetchone()
    if row is None:
        return None
    latest = _latest_version(conn, symbol)
    result = _metadata(row, latest["version_id"] if latest else None)
    result["review_packet"] = json.loads(row["packet_json"])
    result["preflight"] = json.loads(row["preflight_json"])
    return result


def list_review_drafts(conn, symbol):
    latest = _latest_version(conn, symbol)
    if latest is None:
        return []
    rows = conn.execute(
        """SELECT id, symbol, base_version_id, methodology_version,
                  support_calculation_version, revision, preflight_status,
                  issue_count, created_at
           FROM analysis_key_variable_review_drafts
           WHERE analysis_root_id = ?
           ORDER BY id DESC""",
        (latest["root_id"],),
    )
    return [_metadata(row, latest["version_id"]) for row in rows]

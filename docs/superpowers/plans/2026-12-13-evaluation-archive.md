# Evaluation Archive Implementation Plan

> Execute natively in this session under the user's instruction to start the PR; approved design is recorded alongside this plan.

**Goal:** durable per-company evidence and reports, recoverable on another PC.
**Architecture:** immutable file archive, explicit accepted-version references, HTTP/MCP adapter, staged versioned backups.
**Tech Stack:** Python standard library, existing HTTP server, vanilla JS.
**Spec:** docs/superpowers/specs/2026-12-13-evaluation-archive-design.md

## Global constraints
Use isolated temporary databases and mocked model/IB boundaries; preserve latest-version and replay protections. Never write real evaluations or credentials into the repository. Archive paths are relative, portable and cannot escape through symlinks.

## Review focus
- Interrupted/chunk retries do not duplicate or corrupt artifacts.
- Reused or failed-review artifacts do not silently become accepted baselines.
- Corrupt/traversing/oversized backups fail before modifying local state.
- Restore failures preserve both databases and archive; old backups disclose missing history.
- Browser changes company while a document list is loading; stale responses must be ignored.

## Tasks
- [x] Add `evaluation_archive.py` store and tests for immutable uploads, validation, version references, chunk retries and path isolation.
- [x] Add `evaluation_api.py`, wire HTTP and named MCP routes, and company archive viewer. Test adapter contracts and route allowlists.
- [x] Add `evaluation_backup.py`, replace backup handlers with package v2 staging/validation/rollback, operations reconciliation, and legacy warnings. Test roundtrip and failures with real temporary SQLite snapshots.
- [x] Add `tools/evaluation_archive.py` manifest-driven copy/upload helper; test repeated imports and partial upload recovery. Update Work protocol, migration instructions and backup UI.
- [x] Run affected tests, full Python regression suite and JS checks; inspect diff, commit and open PR with validation and deployment requirements.

Verification and independent review findings: `docs/testing/evaluation-archive-2026-12-13.md`. Full Python suite retains one independently reproduced main-branch navigation assertion failure; all archive and JS checks pass.

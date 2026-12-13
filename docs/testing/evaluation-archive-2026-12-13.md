# Evaluation archive verification — 13 December 2026

All development used disposable databases and synthetic files. No live company saves,
OpenAI calls, IB/TWS calls, credentials or historical production imports were used.

## Results

- Full Python suite: **672 passed, 1 failed, 252 subtests passed**.
- The failure is `test_alerts_feature.py::AlertsUiStructureTests::test_earnings_review_navigation_uses_internal_view_state_without_hash`.
  It expects the literal `if (setView(screen.view, viewOptions) === false) return false;`.
  The identical test also fails on unchanged main (`f221620`) in an isolated worktree.
  This PR does not change navigation behavior to satisfy that pre-existing source-text assertion.
- All JavaScript tests: **266 passed** (`node --test test_*.js`).
- New archive, backup and HTTP regression tests: **23 passed**, including portability subtests.
- `git diff --check` passed.

## Verified behavior

- Unicode uploads, complete and interrupted chunk replays, immutable file receipts, reserved
  Windows filenames, metadata aliases, case collisions and path/symlink isolation.
- Accepted component roles/hashes, explicit valid reuse, duplicate-version rejection and
  suppressed current coverage when no accepted set matches the latest business version.
- Real ephemeral HTTP create/upload/accept/read/download and backup/restore roundtrip.
- Same numeric version ID with a different submission after a legacy restore is unverified
  history, not accepted coverage. Reused components also need valid live lineage.
- Base-version scope is explicit; external overlays do not inherit full current coverage.
- Repeatable historical copying preserves original source files and rejects changed hashes.
- Version 2 backups include both databases and archive; modified files, duplicate/traversing
  entries and case-colliding paths fail before replacement. Partial uploads are excluded.
- Injected installation failure restores the original databases, archive, environment and
  tunnel identity. Legacy journal reconciliation is staged before any data is replaced.
- Restored pending jobs become interrupted; unfinished review runs require explicit reconciliation.
- Company navigation ignores stale archive-list responses.

## Independent review and decisions

One independent read-only whole-branch review identified five Important findings and no
Critical or Minor findings. Fixes cover post-save creation replay, live lineage after legacy
restore, Windows metadata/run naming, interrupted partial writes, and explicit base-version
scope. Reproducing tests for creation replay, naming, partial writes and legacy installation
failure were observed failing before the fixes and passing after. The lineage collision was
independently reproduced over HTTP and now has an automated passing HTTP regression.

Scope decision: the accepted index covers `new_version` base submissions in this foundation.
External overlay files can be archived; publishing an overlay-aware accepted component set
is deferred to the partial/scenario workflow design. UI and API disclose this scope and do
not present base documents as full coverage after an overlay is applied.

Historical live migration is intentionally a deployment step using an explicit verified
mapping. The PR supplies storage, importer and required Work instructions; it cannot reach
arbitrary ChatGPT chat runtimes without those coordinators submitting file bytes. Actual
Windows execution and power-loss recovery have not been tested; Windows path aliases are
covered by portable validation tests and exception rollback uses real files/SQLite snapshots.

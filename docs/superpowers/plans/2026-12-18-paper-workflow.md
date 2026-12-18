# Paper workflow implementation plan

> **For agentic workers:** Use executing-plans to implement this plan task by task.

**Goal:** Present the latest paper plan alongside broker orders, with clear manual workflow and operation status.

**Architecture:** Keep planned estimates in the existing cycle JSON, never in the broker order journal. Add a pagination-independent current-plan projection with linked orders. Render one visible table and retain historical detail.

**Tech stack:** Python/sqlite, browser JavaScript, HTML/CSS, unittest and node:test.

**Spec:** Alex's approved design in this conversation: Planned/Blocked rows, actual order states, sensible monitor text, collapsed settings and Sync → Preview → Execute.

## Global constraints
- No trading-policy changes or real broker calls in tests.
- Execution still rebuilds and validates fresh inputs; show this explicitly.
- Preserve local-browser controls, revision protections, conditional polling and audit history.

## Review focus
- A later preview validation failure must override earlier quote success.
- Partial/interrupted/legacy previews must never imply complete readiness.
- The current plan and linked orders must remain available on every history page.
- Orders link by cycle and row index, never just ticker; no duplicate proposal/order.
- A live service thread must not imply broker connectivity or successful monitoring.

### Task 1: Persist and expose preview results
Files: paper_execution.py, test_paper_execution.py.
Interface: current_plan contains public cycle fields, preview_status, preview_results, stale flag and cycle orders; per-row results contain row_index, state, reason and optional intent estimates.
- [x] Add failing tests for sizing, later blocks, incomplete previews, pagination and execution linkage.
- [x] Run new tests and observe failures.
- [x] Persist each result without creating order records; mark checking/complete/incomplete.
- [x] Expose the current cycle independently of history pagination, preserving legacy JSON compatibility.
- [x] Run paper backend tests.

### Task 2: Render the manual workflow
Files: static/paper_trading.js, static/index.html, static/paper_trading.css, test_paper_trading_ui.js.
Interface: consume current_plan; existing controls and order APIs stay intact.
- [x] Add failing tests for merged rows, accurate status, partial/stale handling, totals and operation labels.
- [x] Render formatted estimates, readable blockers, preview counts and rebuild explanation.
- [x] Reorder controls and collapse the two settings panels with useful summaries.
- [x] Run paper UI and broader suites; inspect desktop/mobile mock rendering.

### Finish
- [x] Review the full diff and have a fresh reviewer inspect the change.
- [ ] Fix material findings, rerun checks, commit and open a PR against main.

## Ledger
- Base: 56f4e33044b953375e42cebdda625dc610415763.
- Isolated checkout created from a local bundle because Git clone's shell is unavailable in this sandbox.
- Task 1/2 share current_plan and preview_results as defined above. No interface conflict.
- User authorized implementation and PR; proceed without another approval step.
- Task 1 complete: four new backend tests observed failing before implementation, then green; focused backend 115/115.
- Task 2 complete: new rendering/operation tests observed failing before implementation, then green; focused UI 36/36. Includes a sub-cent price precision regression verified RED to GREEN.
- Desktop and 390px mobile fixture checked with no broker connection; settings start collapsed, workflow order correct, wide table scrolls within its container.
- Fresh review: no material findings. Minor polish deferred: table heading follows the summary/note rather than preceding it.
- Full Python suite: 943 run, 2 failures, 1 error, 1 skipped. Both Alerts UI assertion failures and Windows symlink permission error reproduced on the unchanged base.
- Full JavaScript suite: only the two pre-existing Linear v2 tests fail, both reproduced on the unchanged base.

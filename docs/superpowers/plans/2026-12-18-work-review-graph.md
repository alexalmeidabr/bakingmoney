# Work Review Graph Implementation Plan

> **For agentic workers:** Execute inline with superpowers:executing-plans; preserve existing safety gates.

**Goal:** Display recorded agents, coordinator and system work and file handoffs for a selected version or active review.

**Architecture:** Extend the journal with append-preserved activity records, provide a graph projection with historical stage fallback, and render SVG edges and HTML cards with an archive-backed details dialog. Existing stage execution and analytical gates remain authoritative.

**Tech Stack:** Python/SQLite, vanilla JavaScript, CSS, SVG, unittest, Node test runner.

**Spec:** `docs/superpowers/specs/2026-12-18-work-review-graph-design.md`

## Global Constraints

- Coordinator/system nodes must have distinct labels and a display toggle.
- Never infer actual handoffs from workflow order; use dashed dependency edges.
- Preserve raw files, hashes, prior attempts and the existing journal/valuation safeguards.
- Test with temporary databases and external boundaries mocked.

## Review Focus

- Viewed-version data cannot be replaced by an unrelated active review.
- Stale attempts and changed files cannot masquerade as current handoffs.
- Hidden system nodes cannot produce fabricated direct agent handoffs.
- Late requests cannot replace a new company/version or dialog.
- Supplementary activity events cannot change completed stage/valuation state.

### Task 1: Persist and project recorded activity

Files: `review_workflow.py`, `review_runs.py`, `operational_api.py`, `test_review_workflow.py`, HTTP integration tests.

Interfaces: `record_activity(run, event, now)` updates optional `activities`; `workflow(run)` returns nodes/edges. `ReviewRunStore.list(symbol=None, version_id=None)` filters by producing version and returns workflow summaries. GET individual run includes full graph and attempts.

- [x] Write failing tests for immutable activity identity/receipts, handoff validation, retries/history, stage compatibility and selected-version filtering.
- [x] Run tests and inspect expected failures.
- [x] Implement activity recording and projection without altering stage gate semantics. Validate managed archive receipts for activity outputs.
- [x] Run journal and HTTP tests, then commit.

### Task 2: Render graph and file inspector

Files: `static/work_review_graph.js`, `static/review_progress.js`, `static/app.js`, `static/index.html`, `static/styles.css`, graph and polling tests.

Interfaces: `WorkReviewGraph.create(win, host, onModeChange)` returns `render(run, context)` and `clear()`; `ReviewProgress.showCompany(symbol, versionId)` binds version.

- [x] Write failing tests for graph levels, hidden-node topology, selected-version routing, mode changes, late reads and verified artifact assembly.
- [x] Implement cards, accessible SVG edge controls, node info dialogs and safe file previews/downloads; keep polling lifecycle checks.
- [x] Run Node tests and inspect expanded/compact layouts with synthetic fixtures.
- [x] Commit.

### Task 3: Document, verify and publish

Files: operational documentation and `docs/work-review-graph.md`.

- [x] Document activity events, coordinator responsibilities and legacy gaps.
- [x] Run full Python and Node suites; review the final diff and resolve material findings.
- [ ] Publish a feature branch through GitHub and open a PR with scope and validation.


## Execution verification

Implemented in an isolated checkout. Independent review identified global invalidation, oversized polling responses and lost multi-file arrow references; all were reproduced with failing tests and fixed. Also tested dialog-close races and Escape handling. Focused Python: 25/25; focused Node: 35/35. Full Python: 924 total, two baseline UI assertion failures, one Windows symlink permission error and one skip. Full Node: 370 total, two baseline Linear UI assertion failures. All five failures were reproduced against unchanged baseline files. Native Chrome synthetic fixture verified graph layout, coordinator/system visibility, expansion and Markdown preview. No live database, model or IB operations were used as fixtures.

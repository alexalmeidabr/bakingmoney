# Bounded Review Recovery Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Give recorded blockers supported, bounded continuation without weakening analytical gates.

**Architecture:** Extend CAS journal events with explicit policy adoption, blocker records and evidence amendments. An opt-in host adapter resumes validation of independently verified original bundles through durable dispatch commitments.

**Tech Stack:** Python 3.12, SQLite operations journal, existing HTTP/MCP events and managed archive, unittest/pytest.

**Spec:** docs/superpowers/specs/2026-12-26-bounded-review-recovery-design.md

## Global Constraints

- No live records, worker control, paid models, valuation writes or restarts.
- Preserve all ten canonical hashes, global pins, baseline and original attempts.
- Two amendments; two executions per stage/revision; 44 tracked author executions.
- Full evidence rebuild; full original contract reading; no new analytical reuse.
- Missing or uncertain host evidence holds execution; never infer host termination.

## Review Focus

- Legacy journals missing modern execution counters: count starts conservatively.
- Multiple blockers: resolving evidence does not clear economic/model findings.
- Alternate start/reserve/activate/invalidate routes cannot reset budgets.
- Concurrent events and acknowledgement loss cannot duplicate host dispatch.
- Corrupt or mismatched archive/policy receipts cannot authorize continuation.

### Task 1: Journal policy, blockers and amendment budgets

Files: create `review_continuation.py`, `test_review_continuation.py`; modify
`review_runs.py`, `review_reservations.py`, `review_recovery.py`, `review_status.py`,
`work_review_preflight.py`; create `docs/review-continuation.md`.

Interfaces: `transition(store, run, event, now, stages)`,
`check_budget(run, stage)`, `check_gate(run, stage, stages)`,
`summary(run)`. Events use existing stable IDs, expected revisions and leases.

- [x] Write failing tests for explicit adoption and classified blockers.
- [x] Add amendment tests proving monotonic counts, full invalidation, bounds,
  receipt integrity, multiple blockers, lease/CAS/replay and no hash-only refill.
- [x] Run tests; expect rejection of unknown actions before implementation.
- [x] Implement transitions, entry-point budget/gate checks and discoverable policy.
- [x] Run focused tests; expect all pass. Commit implementation and tests.

### Task 2: Bounded host recovery adapter

Files: create `tools/review_orchestrator.py`, `test_review_orchestrator.py`;
extend `review_continuation.py` with durable dispatch commitment/receipt events.

Interfaces: `orchestrate(run_id, request, host=None, max_dispatches=3)`; host
`status(binding)` and `resume_validation(dispatch_id, assignment)` return genuine
controller receipts. No host means plan only. No shell dispatch inference.

- [x] Write failing tests for exact-byte restoration and confirmed host stop,
  immutable dispatch IDs, acknowledgement loss, replay and analytical holds.
- [x] Implement opt-in adapter and archive checks using existing recovery helpers.
- [x] Run focused tests and adjacent HTTP/archive suites; expect all pass.
- [x] Document adoption, MCP events, host limitations and remaining follow-up.
- [x] Commit; run full Python suite, compile and whitespace/hash checks.

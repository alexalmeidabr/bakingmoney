# Full review operational reliability Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Make a full Work review observable, resumable and bounded while keeping long app AI calls off the HTTP request loop.

**Architecture:** SQLite run/event journals and a file-based local coordinator preserve accepted outputs. One durable background worker runs only existing in-app AI handlers; HTTP and MCP read status independently. Work-agent execution stays external and its analytical gates remain authoritative.

**Tech Stack:** Python stdlib SQLite/threading, existing Python unittest and Node test, plain JavaScript.

**Spec:** docs/superpowers/specs/2026-12-08-operational-reliability.md

## Global Constraints

- Windows compatibility; no new dependencies.
- No application live data or environment changes during development.
- Do not change scoring or required evidence/reviewer/scenario roles.
- 180s warning, 300s blocked detection; heartbeat does not reset substantive progress.
- Two attempts maximum per stage; no automatic retry of mutating app jobs.
- Keep existing API submission idempotency and detailed responses by default.

## Review Focus

- Completed artifact changed or symlink escaped: reject resume.
- A live heartbeat without progress: show blocked after threshold.
- Coordinator/worker restart near save: never automatically repeat a mutation.
- Failed or obsolete async browser request: retain original error and avoid stale navigation updates.
- Concurrent journal updates: reject stale revisions without erasing accepted independent work.

### Task 1: Durable Work journal and safe local artifacts

**Files:** review_runs.py, tools/review_run.py, test_review_runs.py, test_review_run_cli.py.
**Interfaces:** ReviewRunStore(db_path).create/list/get/update; atomic_json(path,value), verify_artifacts(root,records), CLI file arguments.

- [ ] Write lifecycle/dependency, stale-heartbeat, restart, revision, retry, invalidation and artifact integrity tests. Run them and verify failure from missing behavior.
- [ ] Implement journal transitions and atomic artifact CLI. Run tests to green.
- [ ] Commit implementation and ledger result.

### Task 2: Bounded durable in-app jobs

**Files:** background_jobs.py, web_server.py, test_background_jobs.py, test_review_reliability_api.py.
**Interfaces:** JobManager(db_path).submit(key,operation,callback), get/list, report_progress; detached JSON handler capture returns original HTTP body/status.

- [ ] Write failed/interrupted/replayed/capacity job tests and real HTTP slow-handler responsiveness tests; observe failure.
- [ ] Implement single worker and restart reconciliation; add journal/job routes and async AI handler dispatch. Add compact agent submission receipt opt-in.
- [ ] Verify original submission tests and new fault-injection tests; commit.

### Task 3: Browser and MCP visibility

**Files:** static/review_progress.js, static/index.html, static/app.js, bakingmoney_mcp_server.py, test_review_progress.js.
**Interfaces:** awaitJob(fetch,response,onProgress), render progress using textContent; MCP GET/POST journal and job status routes.

- [ ] Write asynchronous success/error/interrupted/navigation and poll-budget tests; observe failure.
- [ ] Update heavy browser actions and company detail progress panel. Expose exact status routes through MCP.
- [ ] Run Node tests and MCP/API tests; commit.

### Task 4: Operational adoption and full verification

**Files:** docs/work-review-operations.md, docs/agent-scenario-api.md, docs/methodology/BakingMoney_Work_Review_Operations.md, README.md.

- [ ] Document stage/role/input/artifact protocol, supervisor limitations and recovery after uncertain save; include short CLI commands.
- [ ] Run Python suite with bounded subprocess deadlines and Node suite, record all failures, perform fresh whole-branch review and fix substantive findings.
- [ ] Publish feature branch and PR against upstream main via GitHub connector. Identify project-source document update in final response. Do not merge or restart the live app.

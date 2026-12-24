# Review handoffs implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prepare exact administrative dispatch records and check completed files without narrowing analytical work.

**Architecture:** Extend the local `tools/review_prepare.py` CLI with dispatch and handoff reports. Reuse existing startup, file identity, JSON and immutable publication checks. Keep journal writes, scheduling, analytical validators and archive acceptance in the existing workflow.

**Tech Stack:** Python standard library, existing BakingMoney validation helpers and unittest.

**Spec:** The approved narrow scope in `docs/work-review-preparation.md`, supplemented by the four-change implementation below.

## Global constraints

- Preserve full current mandatory reading, source discovery, independent roles and analytical gates.
- Preserve one finalized variable set and five actual independent scenario authors.
- No model/network/IB/database calls, dispatch, journal mutations, submission or save from the local helper.
- No new scheduler, generic conversion adapter, financial defaults or semantic verification reuse.
- Keep original outputs, exact pins, explicit missing observations and existing archive/stage requirements.
- Keep the ten canonical methodology files and deployed feature contracts unchanged; supporting instructions explain the optional local commands.

## Review focus

- A stale or edited dispatch dependency must prevent a completed-file handoff.
- Expected outputs must not overwrite inputs, contracts or dispatch records.
- Additional findings and companion files must be retained without rewriting their contents.
- Output structure checks must never imply substantive validation, authorship, reading or archive completion.
- Overhead must remain local and bounded by supplied files, with no new per-file journal events.

## Task 1: Administrative dispatch readiness

**Files:** `review_preparation.py`, `test_review_handoffs.py`.

**Interfaces:** `dispatch_report(root, plan) -> dict`; plan binds run/role, requirements, observed capabilities, all ten methodology files, full role input, supporting contracts and expected output paths/formats. Result retains the complete plan and explicit scope limitations.

- [x] Write and run failing tests for correct pins, startup mismatch, missing methodology/contracts, invalid roles and output/input collisions.
- [x] Implement local checks with no analytical transformations or generated analytical instructions.
- [x] Run preparation, handoff and startup tests; commit.

## Task 2: Completed-file handoff

**Files:** `review_preparation.py`, `test_review_handoffs.py`.

**Interfaces:** `handoff_report(root, plan) -> dict`; plan pins the dispatch report and all original completed outputs. Recheck dispatch inputs, require expected files, parse declared JSON/text, retain additional files and expose hashes/byte sizes without completing a stage.

- [x] Write and run failing tests for changed input, missing output, malformed JSON, extra findings, collisions and exact CLI replay.
- [x] Implement handoff plus both CLI operations using existing immutable publication.
- [x] Run all affected suites and full Python discovery; record baseline failures separately.

## Task 3: Operating guidance and final review

**Files:** `AGENTS.md`, `docs/work-review-preparation.md`, `docs/project-sources.md`.

**Interfaces:** Existing full output contracts are supplied before dispatch. Ready authors take priority over optional packaging; archive verification still precedes stage completion. Existing measurement events record invocation milestones without per-file events.

- [x] Document exact plan shapes, limitations, output contract sources, handoff procedure and minimal measurement policy.
- [x] Compare unchanged canonical source bytes; inspect diff and run relevant regression checks.
- [x] Request one independent whole-branch review and address findings. Publish the exact validated tree as a PR.

## Execution record

Pre-flight: Task 2 consumes Task 1's complete `plan` and file receipts. CLI publication consumes each report's `files` list for collision protection. No schema conversion or journal interface change is required.

Ruling: Execute directly under the user's explicit implementation authorization; no additional plan approval is needed. Use PowerShell commands and this record for the skill's shell bookkeeping in this Windows workspace.

Task 1: baseline preparation/measurements/startup 31 tests passed. New dispatch tests failed for the missing operation, then all 13 dispatch/preparation tests passed. Tests include one file read per operation and no false reading or analytical approval claim.

Task 2: new handoff tests failed for the absent operation/CLI. After implementation, 23 dispatch/handoff/preparation tests passed, including strict JSON, additional originals, stale dependency rejection, exact replay and the existing 100-character journal run-ID limit. A broader 44-test preparation/measurement/startup run also passed before the final run-ID test was added. Full discovery is in progress.

Task 3: supporting guidance now supplies existing full contract references and documents ready-author priority plus invocation-level measurements. All ten canonical source files remain untouched. Local helper formats do not pretend to be new server capability features.

Final review: one independent read-only whole-branch review found a Windows output alias/file-directory collision (Important) and growing per-output set copies (Minor). Fix pass adds portable flat output/report names, existing-file identity collision checks and a fixed protected-input snapshot. New collision regressions failed before the fix; all 27 focused preparation/handoff tests pass afterward, with the hard-link creation test skipped because this host denies link creation. The identity guard is present but that OS-specific scenario could not be exercised end-to-end here.

Final: Ruling: live integrations, actual agent independence, analytical quality equivalence and end-to-end speed were outside this local helper review. Preserve existing gates and claim none of those outcomes from structural checks. Cost: any speed or analytical-quality benefit still needs empirical evaluation.

Full discovery before the collision fix ran 1,189 tests with two existing alerts UI failures, the existing Windows symlink-privilege error and one skip. All three failures/errors reproduced on untouched base 3c3c1eb in the same environment.

Final verification: 49 focused tests ran successfully (one host hard-link skip). Full Python discovery ran 1,194 tests in 143.163 seconds: the same two baseline alerts UI failures, the same Windows symlink-privilege error and two skips. No new failure was observed. Failing baseline names: `test_alert_detail_view_elements_exist`, `test_earnings_review_navigation_uses_internal_view_state_without_hash`, and `test_path_escape_and_symlink_are_rejected` (WinError 1314). Python compile and `git diff --check` pass. All ten canonical source files are byte-unchanged from base.

Synthetic overhead observation on this Windows host: for a 1,000,040-byte artificial input and 500,044 bytes of artificial outputs, ten warmed in-process repeats had median dispatch 0.0355 seconds and handoff 0.0555 seconds. Five dispatch CLI process repeats had median 0.1959 seconds including startup. This is not a company workload, model timing, quality comparison or end-to-end speed improvement.

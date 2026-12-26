# Corrective recovery validation — 25 December 2026

## Evidence and root causes

Read-only MCP inspection of Work `UBER_20261225_ezcater_targeted_1014` revision156,
News `uber-ezcater-closing-options-20261216` revision26 and live valuation
v24 / ID1014 confirmed the reported failure. The existing archive has ten canonical
methodology hashes. The run retains those same ten plus `research_cutoff` and
`news_revision11`. PR131 incorrectly compared these complete maps for equality.

Scenario A's historical first attempt had analytical progress. The second legacy
`start` (lease `d42737aa-a9e5-4a75-9eca-1ed047c16fe0`, agent
`/root/uber_pr131_a`) reserved a waiting host, but contract rejection consumed its
last apparent attempt. The archived blocker says no analytical authors activated
and the held host was stopped. It is a coordinator report, not the original bound
host-control receipt. No genuine original receipt proving never-activation was
located in the available managed records. Accordingly no live release is justified
by this inspection; the remaining blocker is positive independent host provenance,
not merely software deployment or an absence of output.

Original pilot records retrieved:
- Blocker JSON:6382 bytes, SHA256 `44722c7d11842617d5aab227b76ce38c96f40197995cb9a0defe82a69ff728b8`.
- Corrected readiness JSON:9406 bytes, SHA256 `4119d15372f46205a9f9c76923dbb570e548d0ce991cde1badbabaea4238c963`.
- Legacy C retention receipt:6014 bytes, SHA256 `670da78415da8bafbc74b127098ea4c7e06bac8b9a96f22b884e168290715603`.

## Implemented behavior

- Separate exact ten-file canonical validation from full invocation dependencies.
  Preserve complete original maps and existing wire names; reject changed/missing
  canonical pins, declared contextual changes and wrong archive/run/baseline.
- Explicit `reserve -> immutable contract -> activate` author lifecycle.
  A reservation receives no analytical assignment and consumes no execution.
  Activation durably consumes one of two before host dispatch. Unknown/lost
  delivery remains held and cannot authorize repeat dispatch.
- Conservative legacy `start` remains compatible. Only positive never-activation
  evidence plus independent local administrator approval can reclassify its single
  waiting invocation. Approval is a local-only helper operation in the existing
  operations DB; archive JSON cannot approve itself through HTTP/MCP.
- Preserve monotonic invocation ordinals, complete historical attempts, failures,
  timestamps, author/lease, original hashes and explicit reconciliation records.
  Consumed execution counts survive narrow/global input invalidation. Waiting
  reservations cannot bypass release through retry/invalidation; analytical
  blockers and execution evidence prevent refund.
- Existing archive locking, immutable contracts/companions, original file checksums,
  independent readbacks, bundle verification and analytical acceptance remain.
  No new scheduler, dispatch mechanism, timeout extension, retry loop or valuation
  write was added. Existing activities use the prior conservative protocol.
- Backup allowlist includes the new immutable approval table. V2 export/import
  retains approvals and the existing restored-run reconciliation hold.

## Tests and independent review

Windows, Python3.12, disposable SQLite databases/archives and loopback HTTP only.
The local test dependency directory supplies existing optional IB client imports.
No real model, company analysis, valuation mutation or broker call was launched.

| Check | Result |
| --- | --- |
| Final focused Python: reservations, PR131 core/HTTP, journal, backup | 63 passed;32.370s |
| Graph/inspector and News reader JavaScript | 39 passed |
| Full Python discovery | 1262 run;1257 passed,2 skipped,2 failures,1 error;183.463s |
| Full JavaScript | 464 run;462 passed,2 failures |
| Exact-main baseline reproduction of all failures | Same failures reproduced at base tree `56e5c8f748852a5fed0625701f1124da3e78d140` |
| Independent code review | Findings fixed;final reviewer reported no outstanding production findings |
| Whitespace | `git diff --check` passed |

The full Python run loaded the then-current16 new reservation tests; two extra
negative pin/baseline cases were subsequently added and are included in the final
63-test focused run. No production Python behavior changed after full discovery.
The graph asset cache key was advanced and the final39 UI tests rerun.

Existing unrelated failures, reproduced on exact main:
- `test_alerts_feature.AlertsUiStructureTests.test_alert_detail_view_elements_exist`.
- `test_alerts_feature.AlertsUiStructureTests.test_earnings_review_navigation_uses_internal_view_state_without_hash`.
- `test_evaluation_archive.ArchiveTests.test_path_escape_and_symlink_are_rejected`:
  Windows symlink privilege error1314.
- `test_linear_v2_ui.js`: score walkthrough and stale asset-version assertions.

New fixtures reproduce ten canonical plus two contextual hashes, successful and
duplicate registration, missing/mismatched canonical keys, changed context,
wrong baseline/run identity, never-activated cancellation and legacy attempt2
recovery, genuine exhaustion, uncertain/committed activation, untrusted uploaded
proof, analytical failure, invalidation bypasses, lost acknowledgments, concurrent
duplicate requests and interrupted recovery. They preserve five accepted C
originals while resuming only A and prove that the second actual execution
exhausts the budget. Existing PR131 tests cover partial archiving, host loss,
checksums, missing companions and exact restored bundle dependencies.

Entry-point validation exercises the actual named `record_work_review_event`
and generic MCP handlers, real request serialization/route checks and disposable
HTTP server for reservation, registration, independent dependency GETs and
activation. This tests the code we deploy, not a mocked success response. It does
not establish deployed remote-tunnel or external Work-host reliability.

The independent reviewer found and verified fixes for reservation invalidation,
changed-input counter reset, analytical-blocker release, receipt provenance and
backup schema compatibility. The final reviewer independently reran the MCP,
negative pin/baseline and full approval/backup/restore cases successfully.

Reproduction:
```powershell
python -m unittest test_review_reservations_http test_review_recovery test_review_recovery_http test_review_runs test_evaluation_backup
node --test test_work_review_graph.js test_work_review_graph_dom.js test_news_monitor_reader.js
python -m unittest discover
# Run all existing test_*.js using node --test.
```

## Completed scenario C survived independently

Fresh GETs retrieved all five exact managed originals and locally verified every
SHA256 and size independently from prior upload acknowledgments:240292 bytes
total. No reconstruction, model run or reapproval was performed.

| Original | Bytes | SHA256 |
| --- | ---: | --- |
| `scenario_c_raw.json` | 2340 | `56b6ef8a7683002aa629892d9cab97e470bdf3ad32df059bd780f07c2f9d34fc` |
| `scenario_c_financials.json` | 26240 | `13019678bbfdf8d3774363a08ac6aa809579873af3bc360a5f9f672ca17e178a` |
| `scenario_c_companion.json` | 167995 | `37d3d7a3d450e4307570ca9ebeb9bb6c0451a64efccc123359ff44d5d0f8a85d` |
| `scenario_c.md` | 36072 | `81c21965e378ead0f13938e521b62f9da5f9bf37caddbc5db35c94a972817368` |
| `scenario_c_handoff.json` | 7645 | `7322a8bc7ee8a3fb3174cea46ddb05aedc64b347f31eb25bd8012e13c3c14f3a` |

Final read-only live confirmation: Work156 remains blocked; scenario A remains
attempt2 on its original lease; C remains completed on
`a759bbaf-b139-44f7-b570-f7c6ff7f1134`; News26 remains blocked; selected
valuation remains v24 / ID1014. No record or input pin was migrated.

## Runtime/storage assessment

One synthetic loopback observation (not a benchmark or production guarantee):
reservation14.3ms; activation32.8ms including dependency revalidation;
local approval12.4ms; cancellation19.2ms. Contract registration plus independent
readbacks of the input and ten tiny synthetic documents took366.1ms; that includes
the existing PR131 archive/readback work, not solely this correction.

The observed approval JSON was2047 bytes, retained original state4151 bytes,
disposition4112 bytes, excluding SQLite pages, journal rows and archived host
receipts. Costs grow with the existing contract/context size. Activation rereads
dependencies; large real evidence packages can cost materially more. Shared
archive files are reused by identity and there is no second archive. Human proof
verification and real-host/tunnel latency were not measured. No speed or analytical
quality improvement is claimed.

## Deployment and exact Project Source updates

Do not merge as part of this task. After a separately approved merge:
1. Take the existing verified application/operations/archive backup, pull matching
   code and helper, restart BakingMoney and its MCP bridge. The approval table is
   created automatically in the operations DB; no attempt-counter SQL repair or
   live valuation migration is needed. Use the upgraded code for v2 restore.
2. Confirm `review_reservations_v1` through capabilities alongside the five
   previously adopted features. Existing journal/generic MCP tool schemas suffice;
   no new named tool or connector configuration is required. Refresh discovery if
   stale and use a hard browser refresh for the updated graph asset.
3. Replace exactly three supporting ChatGPT Project Source attachments from the
   deployed commit: `docs/work-review-recovery.md`,
   `docs/work-review-preparation.md`, `docs/project-sources.md`.
   All ten canonical files, `evaluation-archive.md` and other supporting files
   are unchanged. Keep original company evidence and pin history.
4. Only after deployment, explicitly adopt reserve/contract/activate for subsequent
   eligible invocations. For the same UBER pilot, obtain genuine bound host-control
   never-activation evidence and independent local administrator approval before
   requesting legacy reconciliation. If unavailable, hold the existing A stage;
   this PR grants no extra analytical execution. Retain accepted C's exact originals
   and still-valid gates. Do not restart UBER or another company automatically.

This change cannot preserve bytes never archived, authenticate an external host
receipt without independent local verification, or demonstrate that Work's
external transport disconnection itself is fixed.

## Follow-up review corrections — 26 December 2026

Two additional review findings were reproduced using disposable HTTP fixtures:
failed committed activation could be retried without confirming host termination;
terminal challenge disposition could strand a reserved lease in a closed journal.
The new tests failed on the previous PR head before applying the fixes.

Failed/blocked committed work now requires explicit host-stop confirmation before
retry or narrow/global invalidation. Failure classification alone proves no host
termination. The execution budget remains consumed. Terminal challenge decisions
now reject any waiting reservation, including one marked failed or blocked, until
the existing independently approved cancellation procedure reconciles its lease.

Follow-up validation: 92 focused Python tests passed (43.648s), covering reservation,
archive/core/HTTP, journal, workflow, challenge and backup behavior; 39 graph/News
UI tests passed. The two new HTTP tests exercise unknown dispatch hold, unchanged
revision/lease after rejection, confirmed-stop bounded retry, both terminal
challenge decisions and all three waiting states, then successful closure after
audited reconciliation. No full-suite rerun was performed for this follow-up;
the full-suite results above describe the initial PR validation.

Current main added only PR133 startup-health files; none overlap this PR. No live
review, News, archive, input pin or valuation was modified by these corrections.
The Project Source replacement list and live UBER host-evidence blocker are unchanged.
An isolated combination with main `382dd77f16e839d52fc62e6247ef25100c0514a5`
passed all 119 focused Python and startup tests (44.186s). The three imported
startup-health files were verified against their exact Git blob hashes. This
integration test did not merge or modify the PR's base branch.

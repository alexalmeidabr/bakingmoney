# Legacy validation-only recovery — 26 December 2026

## Problem and scope

The META Dutch smart-glasses review retained its original complete challenger and
impact outputs but was explicitly blocked before complete administrative handoff.
It predates durable output contracts. Existing `recover_output` correctly rejects
an invocation without its registered bundle and recoverable failure record; normal
completion correctly rejects a blocked stage. A restart/new run, changed pins,
attempt refund or fabricated host stop is not a valid recovery.

A separate helper defect also applies today's expanded feature requirements when
rechecking a historical dispatch, even though its exact frozen capability and
requirement files are unchanged. The old error says four features while checking
six. The fix scopes current-feature enforcement to fresh dispatch; historical
handoff still revalidates every original byte, complete input, contract and output.

This PR adds an explicitly disclosed legacy validation checkpoint. It does not
retroactively assert a pre-dispatch output contract or claim independent analysis
completed. A genuine original terminal host receipt, full manifest, matching
historical dependency map and independent local approval are mandatory. The
same run/lease/agent/attempt resumes validation only, with the entire prior state
retained and no execution credit change. New authors keep reserve/contract/activate.

## Trust and archive boundaries

- The controller evidence must positively establish stopped/completed state for
  the exact original invocation. Not-found/running/unknown, coordinator narratives,
  mismatched host bindings and never-activated assertions are rejected.
- The identified administrator independently verifies provenance locally. An
  uploaded JSON file cannot approve itself through HTTP/MCP. The server verifies
  identities and bytes, not real-world provenance or financial conclusions.
- Approval uses the existing operations table with a distinct purpose tag. It
  cannot authorize a never-activated release/refund. Backups preserve the approval,
  exact binding and existing restored-run hold.
- The server checks every archived dependency/output, the original dispatch and
  plan, all ten canonical files, full role input, and complete current structural
  handoff. Modern dispatches cannot skip their output contracts and use legacy
  recovery. Analytical failures and missing/corrupt bytes remain blocked.
- Ordinary completion separately requires all originals/companions and the new
  manifest. Five independent scenario authors, source/economic checks, final dry
  run, explicit save approval and saved-version readback remain unchanged.
- The graph exposes the legacy checkpoint and current integrity lookup without
  calling it a tracked bundle or a new author execution.

## Validation

All automated fixtures use temporary databases/archives, synthetic analysis rows
and mocked model/IB boundaries. No live Work/News/valuation/archive/settings/trade
record was changed, and no paid model/broker request was made.

| Check | Result |
| --- | --- |
| Original helper regression before fix | Failed on frozen four-feature dispatch with the observed feature error |
| Missing legacy continuation before implementation | Failed: explicit legacy validation path absent |
| Modern-dispatch bypass negative regression | Failed before adding the old-capability eligibility check; passes with it |
| Legacy graph integrity control before UI fix | Failed: no integrity button for legacy checkpoint |
| Final focused Python | 155 tests passed, 33.037 seconds |
| Focused graph/News JavaScript | 55 tests passed, 1.650 seconds |
| Final full Python discovery | 1314 tests, 1310 passed, 2 skipped, 2 baseline Alerts failures; 132.407 seconds |
| Final full JavaScript | 485 tests, 483 passed, 2 failures; 2.617 seconds |
| Whitespace / compilation | `git diff --check` and changed Python compilation passed |
| Canonical methodology files | All ten Git identities unchanged; no historical company pin migration |

The focused HTTP test exercises real loopback requests, actual helper uploads and
independent GETs, the local approval CLI, the actual named MCP journal handler,
exact event replay, preserved invocation identity/budget, restore of exact old
originals, separate completion with complete receipts, and unchanged valuation-row
count. A second real HTTP test verifies full backup/import with retained approval
and restored-run hold. A second interruption and explicit post-restore continuation
reuse the immutable checkpoint without replacing the original prior state or
consuming/refunding an author execution. Negative tests cover unapproved uploaded proof, false stop,
wrong/unknown host, changed context, obsolete revision/binding, missing companions,
corruption after approval, analytical failures and modern invocations.

Full-suite failures reproduced on unchanged pinned main
`8479717a9278384ad8e4a31669ee2bed10447d6e`:

- `test_alerts_feature.AlertsUiStructureTests.test_alert_detail_view_elements_exist`.
- `test_alerts_feature.AlertsUiStructureTests.test_earnings_review_navigation_uses_internal_view_state_without_hash`.
- `test_http_concurrency.ConcurrentHTTPTests.test_conflicting_save_is_409_then_exact_replay_returns_original_version`:
  an initial full run (1313 tests; 3 failures, 2 skipped) hit this intermittent
  existing resource-admission race. It reproduced in 2 of 5 isolated baseline
  repetitions, passed in isolation on this PR, and passed in the final full run.
  No concurrency implementation change is included here.
- `test_linear_v2_ui.js`: score walkthrough weighted-contribution assertion and
  cached asset-version assertion; both reproduce on unchanged main.

The restored local META source-file handoff checks also completed structurally
with the patched helper, without changing original files or contacting/mutating
the live application. The resulting reports are new private coordinator artifacts,
not recovered historical author handoffs or analytical acceptance. This confirms
the helper compatibility fix; it does not supply missing terminal host evidence.

## Deployment and limitation

Pull matching code/helper and restart app/MCP. Confirm the additional read-only
`legacy_output_recovery_version: review_legacy_output_v1` capability field and
existing six features. Replace exactly three supporting Project attachments:
`work-review-recovery.md`, `work-review-preparation.md`, `project-sources.md`.
Canonical sources, historical pins and `evaluation-archive.md` do not change.
The existing named journal/recovery tools suffice; no new connector tool name.

Follow the complete legacy procedure in `docs/work-review-recovery.md` only after
independent baseline/source and host-evidence checks. Deployment creates no live
approval, reconciliation, new run or financial result. Genuine terminal host
evidence that is unavailable remains a real blocker; this code cannot manufacture
it or establish that a disappeared controller path stopped.

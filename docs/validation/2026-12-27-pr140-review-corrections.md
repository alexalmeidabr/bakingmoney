# PR 140 review corrections — 27 December 2026

Reviewed parent: `d9608087c5918529a8e78606074a5e96077c884b`.
The parent tree matches the clean tested checkout. Development and tests used
isolated temporary databases, archives and synthetic host controllers only.

## Corrected behavior

1. Host delivery acknowledgements reconcile metadata even if validation has since
   raised a material finding, the run completed, or a restore hold appeared. The
   receipt must still match the exact current binding, committed dispatch, archived
   bytes, controller schema and CAS/replay rules. Recording it leaves blockers,
   stage statuses, terminal state, finished time and restore requirements intact.
   New dispatches and analytical actions retain their original holds.
2. An evidence amendment can explicitly bind multiple open evidence findings via
   blocker_ids. The exact ordered list must also be archived in its manifest.
   Every covered blocker links to one amendment and one execution allowance; all
   evidence roles and descendants rebuild as before. After fresh full evidence
   preflight, each explicit disposition records its originating amendment, current
   evidence revision and preflight lease/input/artifact binding. Unrelated findings
   remain open. Empty, duplicate, unknown, mixed-category, ambiguous and mismatched
   groups reject atomically. Legacy single-blocker events/manifests remain valid.

## Regression verification

- Before correction, the new acknowledgement tests reproduced rejection after a
  new evidence finding and under terminal/restore state races. The multi-finding
  test reproduced the missing grouped amendment path. The correction tests then
  passed, including genuine complete reserve/contract/activate/bundle transitions.
- Six new tests cover those paths, malformed receipt rejection, invalid groups and
  the existing guarded HTTP event route. The test-only evidence helper was
  extracted from the existing integration test; all original assertions remain.
- Focused command: `python -m pytest -q --tb=short` with the continuation,
  orchestrator, journal, reservations, recovery, legacy recovery, workflow, HTTP,
  handoff, reliability, compact-status, preflight, archive-transfer and
  transfer-helper test files. Result: **185 passed; 127 subtests passed**.
- Additional focused unittest run: **68 passed**.
- Complete command: `python -m pytest -q --tb=no`.
  Result: **1,376 passed; two skipped; two failed; 642 subtests passed**.
  The failures are the same inherited Alerts assertions documented and reproduced
  on unchanged main during initial PR validation:
  `test_alerts_feature.py::AlertsUiStructureTests::test_alert_detail_view_elements_exist`
  and `test_alerts_feature.py::AlertsUiStructureTests::test_earnings_review_navigation_uses_internal_view_state_without_hash`.
- `python -m compileall -q review_continuation.py review_runs.py`,
  `git diff --check` and byte comparisons of all ten canonical methodology files
  against the reviewed parent passed. No browser assets changed.

The limits remain two amendments, two stage executions per evidence revision and
44 tracked author executions. Existing consumed counters, pins and originals are
not refunded, reset or migrated. The updated operational document describes the
optional grouped form and acknowledgement semantics. It is not a replacement of
canonical methodology or historical policy/archive bytes.

No live GOOGL or other company records, host controls, models, trades, settings,
server processes or adopted Project Sources were changed. Deployment and explicit
policy adoption are separate from this code correction. The economic-contract
coverage and explicit pinned-run compatibility work remains the separate follow-up.

# Prepared Work reviews and execution runtime

## Behavior and compatibility

Opening or replacing a review creates an administrative journal before any
analytical execution. Such a review now displays **Prepared — awaiting start**
and **Execution runtime: Not started** in the company header, graph outcome and
review selector. The completed administrative preparation card can remain visible
without implying an analytical start. Polling still detects a later start.

The full, compact and list/summary projections add `execution_status`,
`execution_started_at` and `execution_elapsed_seconds`. Execution starts from the
earliest recorded stage start/activation or analytical activity start, including
explicitly running coordinator research. A completed standalone administrative
intake or waiting reservation does not start it. The clock stops at the existing
recorded final validation/readback or cancellation endpoint. Missing timestamps
remain unknown; a historical save receipt alone cannot establish execution time.

Existing lifecycle `status` and creation-based `elapsed_seconds` remain intact.
There is no schema migration, historical rewrite, journal event, dispatch,
acceptance transfer or pin change from reading these projections. Retried and
retired original starts remain available. Exact leases with a pre-existing
formally approved never-activation disposition are excluded from the execution
clock without changing their original timestamps or counters. No new approval,
host-stop assertion or execution refund is introduced.

Old review history, abandonment links, archive receipts and the separately
preserved DCF challenge intake are not migrated, merged, dispatched or removed.
No live review, News publication, valuation, trade, setting or database was
changed during this implementation. All tests use disposable synthetic data.
All ten canonical source files and both continuation/replacement policy documents
remain byte-identical to the base release. Only the supporting runtime guide
changes. Updated script URLs invalidate cached graph/header assets.

## Initial PR validation

Base: main `92b78845545f9cfe8a4f2bbb6485d043b2480248`, tree
`0fd9b41f7f5f2bf2055364f6179fd896fa527f6c`. The clean local starting tree was
verified equal to this deployed-source tree before branching.

The original idle-status/runtime reproductions failed before implementation:
11 Python tests and 3 JavaScript cases. Separate historical-graph-gap,
coordinator-research and never-activation cases also failed before their fixes.
The final regression set includes 16 new synthetic Python cases, 3 new renderer/
polling cases and added actual-HTTP activation/replacement assertions.

| Check | Result |
| --- | --- |
| Clean-base full Python suite | 1,420 passed, 3 pre-existing failures, 2 skipped; 649 subtests |
| Final full Python suite | 1,437 passed, the same 2 Alerts failures, 2 skipped; 649 subtests; 183.44 s |
| Final focused Python journal/history/replacement/reservation/HTTP/economic-save checks | 114 passed; 37 subtests |
| Focused JavaScript graph/polling/replacement/News checks | 62 passed |
| Full JavaScript suite | 494 passed, the same 2 pre-existing failures |
| Python compilation and whitespace checks | Passed |
| Canonical and operational policy byte comparison | All unchanged |

The baseline Python failures were:

- `test_alerts_feature.AlertsUiStructureTests.test_alert_detail_view_elements_exist`
- `test_alerts_feature.AlertsUiStructureTests.test_earnings_review_navigation_uses_internal_view_state_without_hash`
- `test_http_concurrency.ConcurrentHTTPTests.test_conflicting_save_is_409_then_exact_replay_returns_original_version`

The unchanged full JavaScript failures are in `test_linear_v2_ui.js`:

- `score walkthrough substitutes saved ranges and shows weighted contributions and the final sum`
- `updated entry page requests new score renderer and styles instead of cached unversioned assets`

The HTTP conflict/replay test is the already documented response-cleanup timing
failure, observed on the clean base as well. This change does not modify that
admission path, Alerts or the Linear renderer, or weaken their assertions.

Execution runtime is journal wall time after recorded work starts, including
subsequent coordination and waiting. It does not claim host CPU/model time,
agent reading or that a committed activation reached an external host. Existing
host-measurement evidence and analytical gates retain their meanings.

## Code review corrections

The activity clock now uses the first explicit running event, retaining unknown
timings for completed-only analytical records and leaving never-running
cancellations prepared. It ignores synthetic `started_at` values assigned on
direct cancellation/completion without rewriting their originals.

Closed activity evidence is projected through the original closing event's
revision, including carry-forward statuses on partial progress events. Original
work with a start after the terminal timestamp produces unknown elapsed time;
late archival work cannot start or modify the closed clock, even with backward
timestamps. Imported partial activity history stays readable and unknown.

Ten additional synthetic regressions cover cancelled pending authors,
completed-only authors/challenges, stage and activity clock rollback, backwards
post-close timestamps, post-close starts of previously pending activities,
synthetic block timestamps, backwards progress and missing imported origin events.
The original review examples and the additional progress/history-gap cases failed
before their matching corrections. Reads preserve original rows and journals.

| Post-review check | Result |
| --- | --- |
| Focused Python journal/history/challenge/recovery/HTTP/save checks | 137 passed; 42 subtests |
| Full Python suite | 1,447 passed, the same 2 Alerts failures, 2 skipped; 649 subtests; 172.98 s |
| Full JavaScript suite | 494 passed, the same 2 Linear failures |
| Compilation, whitespace, canonical/policy byte checks | Passed; source/policy bytes unchanged |

The reviewed cases run through actual disposable journal transitions and full,
list/summary and compact projections. No legacy activity timestamp is edited,
no host state or start is invented, and no existing analytical, archive,
reservation, recovery, submission or save gate is relaxed.

# Archive transfer and compact status validation — 2026-12-26

Base: `8479717a9278384ad8e4a31669ee2bed10447d6e` (main, PR 137 merged).
Review corrections build on PR head `c9f5f5d2bd4841f4ce0876983e70bd73e93f1228`.
Development and tests used isolated temporary databases, archives and servers.
No live BakingMoney records, agents, settings or processes were changed/restarted.

## Focused checks

- Focused archive/recovery/workflow/preflight/reservations suite: **144 passed**, including binary/CRLF and
  empty originals, full byte readback, receipt corruption, wrong offsets/end
  flags, whole-file corruption, immutable replay/conflict, partial batch receipts,
  envelope bounds, every-entry ownership, compact revision replay/conflict,
  missing-artifact completion rejection and non-mutating compact projections.
- Eight additional regression tests cover later missing/changed originals,
  flushing full byte/count groups before the next read, readback failure during
  an error flush, exact owner binding during that flush, activity health at the
  same observation time, historical retirement, incomplete snapshot rejection,
  and matching GET/event projections. The two reported defects were reproduced
  by failing regressions before production fixes, then the suite passed.
- Independent follow-up review found no remaining issue in the scoped fixes;
  its ten focused tests passed.
- Compilation and `git diff --check` passed.
- All ten actual canonical methodology hashes equal the pinned-main files.

Observed synthetic transport counts, with actual loopback archive readback:

| Fixture | Upload requests | Independent byte-readback requests |
| --- | ---: | ---: |
| Twenty small originals fitting one batch | 1 | 1 |
| 6,327,296-byte binary original | 7 | 7 |
| Exact replay of the completed binary original | 1 | 7 |

A synthetic journal with 500 dependency receipts and 100 history messages was
201,468 JSON bytes in full and 2,217 in compact form (98.9% smaller). This is a
mechanical projection example, not a live-company runtime or ChatGPT quota claim.
The originals, separate readbacks and complete analytical requirements remain.

## Full suites and baseline failures

`python -m pytest -q`: **1,333 passed, two skipped, three failed**. The two Alerts
failures were already reproduced in a detached checkout of the exact base above:

- `test_alerts_feature.py::AlertsUiStructureTests::test_alert_detail_view_elements_exist`
- `test_alerts_feature.py::AlertsUiStructureTests::test_earnings_review_navigation_uses_internal_view_state_without_hash`
- `test_database_monitoring.py::DashboardHTTPTests::test_conflicting_save_is_409_then_exact_replay_returns_original_version`

The third failure is an inherited concurrency test's intermittent resource-release
race: replay can see HTTP 409 instead of 200 immediately after a prior response.
The exact Dashboard case was repeated on unchanged pinned main: one pass, then
the same failure on the second attempt. Its parent concurrency case reproduced
the same pass/fail sequence on that baseline; the full baseline concurrency file
also had an eleven-pass run. No concurrency implementation changes are included.

Baseline `test_alerts_feature.py`: 156 passed and the same two failures. Existing
warnings concern pytest plugin/collection metadata and a deliberate duplicate-ZIP
fixture. No production code changed after the full-suite run started.

The earlier `node --test test_*.js` run: **482 passed, two failed**. The unchanged
`test_linear_v2_ui.js` reproduces both failures on pinned main:

- `score walkthrough substitutes saved ranges and shows weighted contributions and the final sum`
- `updated entry page requests new score renderer and styles instead of cached unversioned assets`

No UI assets or Linear/Alerts behavior are changed in this PR.
JavaScript was not rerun for these helper/projection-only corrections.

## Merged PR 138 compatibility

Applied the complete corrected patch using a three-way merge in a separate
checkout at main `cbde9411903e9a3cbd43eaea610f8a84c4b869aa` (PR 138 merged).
It applies cleanly, including the overlapping optional capability declaration.
Combined-state transport, MCP/recovery/reservations and legacy recovery
unit/HTTP checks: **87 passed**. These checks cover that pinned main;
recheck if either branch changes.

Existing recovery helpers and all default route responses are unchanged. New
transport/status operations are explicitly opt-in. Opening this PR neither
deploys the change nor switches the active GOOGL workflow. Deployment/tool refresh
instructions are in [archive-transfer-performance.md](../archive-transfer-performance.md).

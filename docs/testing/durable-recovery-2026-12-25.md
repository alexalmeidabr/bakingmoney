# Durable Work recovery validation — 25 December 2026

Scope: exact original-output preservation and administrative recovery through the
existing archive/journal. No production evaluation, external model, IB connection,
company replay, valuation write or Project migration was used for regression tests.
Live MCP was read only for the four affected runs and archived blocked reports;
their exact returned byte lengths/SHA-256 were independently checked locally.

## Verified behavior

- Complete verified bundle survives loss of all original workspace files and is
  restored byte-for-byte, including CRLF/Unicode. No reconstruction or author rerun.
- A completed analytical stage remains completed after another worker loses its
  host; unfinished validation resumes on the original invocation/attempt only.
- Partial file sets, incomplete chunks, empty output, source companion omissions,
  checksum mismatch and changed dependency bytes cannot become complete bundles.
- Host loss between final-file publication and archive-manifest commit reconciles
  an identical explicit upload; unregistered orphan bytes are not called preserved.
- Duplicate checkpoints are idempotent. Concurrent recovery attempts allow one
  revision winner, one conflict and exactly one unchanged author attempt.
- Current and historical invocation output names are reserved; consumers can pin
  predecessor originals without invalidating the producer or its exact contract replay.
- Existing immutable archive roles reconcile without rewriting; new component
  files can retain the required `scenarios`/`core_evidence` roles.
- Infrastructure failures recover from blocked or failed states. Analytical
  activity blockers cannot be overwritten by later infrastructure declarations or
  bypassed by generic status resets. Missing artifacts and stalls remain distinct.
- GET recovery inventory is read only; POST to that path cannot mutate a journal.
- Synthetic HTTP tests retain a single valuation row; archive recovery has no
  valuation-submission or agent-dispatch path. Existing exact-save replay tests
  also ran in full discovery.

## Regression results

Python 3.12.10, synthetic temporary databases/archives, mocked external boundaries:

- Initial PR full Python discovery: **1,227 tests**, 153.547s, **2 failures, 1 error,
  2 skips**. All three failures/errors reproduced on untouched PR129 main in the
  same environment: `test_alerts_feature.AlertsUiStructureTests.test_alert_detail_view_elements_exist`,
  `test_alerts_feature.AlertsUiStructureTests.test_earnings_review_navigation_uses_internal_view_state_without_hash`,
  and `test_evaluation_archive.ArchiveTests.test_path_escape_and_symlink_are_rejected`
  (Windows symlink creation privilege 1314). No new failure was introduced.
- PR130 merged during validation. Its 14 files do not overlap this feature;
  integrated their exact merged bytes. The local baseline tree equals remote main
  `6e08aa1830b2b68d31f65415913ae275907d2df2` tree
  `cb8c19dcc3b1d3b9b035b540b9612c70cea26cc8`.
- On the combined PR130 baseline, **197 focused Python tests** passed in 29.038s,
  with one host-limited hard-link skip. Coverage includes recovery, preparation,
  handoffs, measurements, journals, workflow/HTTP, archive/backup, MCP, startup,
  News and the changed PR130 paper operations/diagnostics/snapshot/API suites.
- Combined full JavaScript run: **456 tests, 454 passed, 2 failed**. Both reproduce
  on untouched main: `test_linear_v2_ui.js` “score walkthrough substitutes saved
  ranges and shows weighted contributions and the final sum” (line 157) and
  “updated entry page requests new score renderer and styles instead of cached
  unversioned assets” (line 177). New recovery inspector and News tests pass.
- Python compilation and `git diff --check` pass. The ten canonical methodology
  sources are unchanged. Baseline checkout bytes were verified against GitHub.

Independent read-only review found output-path ownership, failed-infrastructure
recovery and existing-role reconciliation defects; the fix pass also found
producer/consumer replay, analytical activity blocker reset and read-only routing
edges. Each was reproduced by a failing test, corrected, and checked again.
The independent re-review reported no remaining blocking findings in the reviewed
paths and separately passed its then-current 18 recovery unit/HTTP cases. Final
root tests additionally cover retained completed stages, concurrent recovery and
partial chunk loss (21 recovery unit/HTTP tests in the final suite).

## Synthetic overhead

Ten local in-process adapter/disk samples, each with a fresh temporary archive and
journal, a 1 MiB artificial complete input and 0.5 MiB artificial output:

| Median measurement | Observed value |
| --- | ---: |
| Register dependencies/contract | 0.06684 s |
| Preserve original outputs + independent readback/checkpoint | 0.08302 s |
| Restore dependencies/originals + identity recheck | 0.05332 s |
| Original/dependency bytes | 1,572,916 |
| Registered archive bytes including bundle manifest | 1,574,255 |
| Added bundle manifest bytes | 1,339 |
| Total operations SQLite file size (not incremental cost) | 24,576 bytes |
| Adapter requests across register/preserve/restore | 27 |

These exclude HTTP latency, Python startup, host/model time and real company
research; they are not end-to-end speed or analytical-quality claims. JSON metadata
and actual journal event size grow with receipt count. Existing archive GETs
integrity-read the whole file per chunk; large multi-chunk source files cost more.
No routine per-file measurement telemetry or extra model call was introduced.

Rollout and remaining limitations are in `docs/work-review-recovery.md`. The
external Work transport failure itself is not fixed or independently reproduced.

## Independent-review fix pass

Three subsequently reproduced P2 findings are corrected:

- Additional output files are checked against all current/historical invocation
  owners before any helper upload. The server requires the exact `output_binding`
  for reserved destinations and checks it before each new chunk. Contract commits
  and publication share the archive lock before SQLite, preventing claim/write
  races. Existing immutable byte/role replay remains supported.
- After infrastructure failure between transfer and checkpoint, the same failed
  stage/activity may reconcile its full verified bundle without changing failed
  status, classification, timestamps, author or attempt. Explicit recovery remains
  separate; analytical failures and incomplete/invalid bundles cannot bypass gates.
- Historical inspectors show only recorded checkpoints, without querying current
  attempt recovery. Current inspectors reject responses with different bindings,
  including a lease superseded while the request was in flight.

The original triggers failed before the fixes and passed afterward. Additional
controls cover a claim arriving after helper preflight, publication/claim lock
ordering, and protection of analytical failures. The dedicated recovery unit/HTTP
suite now runs **27 tests successfully**; graph/News UI checks run **34 successfully**.
Independent read-only fix review passed **67 Python tests and 34 JavaScript tests**
and reported no remaining blocker in these changes. No live data or valuation was
changed. Manual MCP instructions now include `output_binding` for each output chunk.

Final fix-pass full discovery on the integrated PR130 baseline ran **1,245 Python
tests in 164.237s: 2 failures, 1 error, 2 skips**. Only the same two named Alerts
UI failures and Windows archive-symlink privilege error above remain. Full
JavaScript discovery ran **458 tests: 456 passed, 2 failed**, with only the same
two `test_linear_v2_ui.js` baseline failures above. Python compilation and
`git diff --check` pass. The ten canonical methodology files remain unchanged.

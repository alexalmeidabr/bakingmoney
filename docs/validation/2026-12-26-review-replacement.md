# Review abandonment and replacement validation

Base: merged main `22be7e13c6ce7ab97c51a403dfdae7bd083612d4` (PR139,
including PR138). Local exact snapshot: `a8ed5dc`. Development uses a separate
worktree, disposable databases/archives and mocked broker/model boundaries.
No live company, review, archive, valuation, trade, settings or host was changed.

## Behavior

Explicit confirmation preserves the original review with an unverified worker
termination disposition and atomically creates a distinct linked empty journal.
Current Base and ten source hashes are validated; original pins/states/leases,
attempt counts, outputs and separate intake remain intact. No author executes
and no acceptance transfers. Late old journal/archive/News/Work submissions are
fenced. The UI preserves pending request identity and uses GET-only uncertain
delivery reconciliation, including after reload onto the replacement journal.
Normal stop/refund, analytical, economic, dry-run and user save approval gates
remain. See `docs/review-replacement.md` for protocol and trust boundaries.

## Verification

| Check | Result |
| --- | --- |
| Final full Python discovery | 1,347 tests: 1,343 passed, two skipped, two baseline Alerts failures; 140.818 seconds |
| Corrected full JavaScript | 493 tests: 491 passed, two baseline Linear failures; 2.871 seconds |
| Focused corrections and News | 17 Python tests passed |
| Final replacement/HTTP/MCP | 16 Python tests passed after the final MCP annotation change |
| Final replacement/graph UI | 34 JavaScript tests passed after the final explanatory text change |
| Earlier combined recovery/News/submission checks | 99 Python tests passed |
| Independent corrected-head review | Approved; 11 Python and 34 JavaScript tests passed; both independent race/ordering reproductions now reject stale work |
| Compilation / whitespace | Changed Python compilation, JavaScript syntax checks and `git diff --check` passed |
| Canonical methodology | All ten canonical source bytes equal the exact merged base |

New tests exercise atomic rollback, competing replacements, idempotent exact
event replay and changed-event conflicts, current source/Base enforcement,
original state preservation, old-event/archive publication rejection, normal
submission validation and unchanged saved-version count, real backup/import and
restore hold, in-flight submission serialization, exact News writer race,
immutable journal succession despite later historical activity, UI consent,
navigation, lost acknowledgement and company-scoped pending reconciliation.

The independent review found three issues in the first implementation. All were
fixed before publication with regressions: News checks abandonment inside its
writer transaction; current journal selection uses stable insertion order;
pending reconciliation is reachable independently of which journal is selected.
Its follow-up approved corrected implementation `6c8ce42`. Subsequent changes
only mark the new MCP action as destructive and clarify a persistent UI label;
the corresponding focused Python/UI checks passed again.

## Existing baseline failures

Both Alerts failures reproduced on the unchanged exact merged-base worktree:

- `test_alerts_feature.AlertsUiStructureTests.test_alert_detail_view_elements_exist`
- `test_alerts_feature.AlertsUiStructureTests.test_earnings_review_navigation_uses_internal_view_state_without_hash`

Both JavaScript failures reproduced in the unchanged baseline's
`test_linear_v2_ui.js` (eight pass, two fail):

- `score walkthrough substitutes saved ranges and shows weighted contributions and the final sum`
- `updated entry page requests new score renderer and styles instead of cached unversioned assets`

No Alerts, Linear, rating, allocation, broker or financial-model implementation
is changed. The previous intermittent concurrency failure did not occur in the
corrected full Python run. No deployment or real abandonment/restart is tested
or performed by this development task.

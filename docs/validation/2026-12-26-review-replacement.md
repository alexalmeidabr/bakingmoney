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

## Follow-up correction — 27 December 2026

The user-requested code review identified three additional gaps, corrected on
this same PR with a separate seven-test HTTP regression suite:

1. A real Work save could commit before its separate journal save receipt. The
   new API predicate reads actual committed versions and external sets under
   the existing archive/operations ordering and refuses abandonment. Work IDs
   persist atomically in the existing saved preview JSON; legacy unbound results
   are conservatively checked by original Base and recorded commit time. No
   historical data/pins are rewritten. Exact save replay and original archive
   version verification remain usable after the refusal.
2. An optional News review ID could be omitted to bypass the publication fence.
   The writer transaction now checks immutable story history and requires a
   current explicit binding after an abandoned link, while preserving old exact
   replay and unrelated stories. Regression includes a preexisting lineage gap.
3. Null/empty replacement IDs reached the creation helper's UUID fallback. IDs
   are now validated before mutation, preserving the requested/replayed identity.

All original failure cases reproduced against published head `300bff9` before
production fixes. The initial six regression methods failed there (including
multiple invalid-ID subcases); all seven final regression methods pass, including
positive compatibility with an older unbound external set. The earlier 11-test
pre-fix command also discovered five imported HTTP fixture tests; the final module
uses a namespace import so it does not duplicate those fixtures in discovery.

Post-fix combined recovery/News/submission/economic/MCP checks: **132 Python tests
passed**; unchanged replacement/graph UI: **42 JavaScript tests passed**.
Final full-suite and independent follow-up review results are recorded below.

Final follow-up validation: **1,354 Python tests: 1,350 passed, two skipped and
only the same two baseline Alerts failures; 136.305 seconds**. No other failures
occurred. JavaScript production files are unchanged by this correction; all 42
focused replacement/graph tests pass. Independent follow-up review approved the
production corrections and ran all 18 replacement/safeguard/HTTP tests
successfully. Compilation, whitespace and all ten unchanged canonical hashes
were verified again. No live review, source attachment, valuation, archive,
worker, trade or setting was modified by these tests or by publication.

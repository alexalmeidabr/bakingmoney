# Approved PR140 / PR141 integration corrections

The joint review used PR140 `94f017c847b56c86a1291d107b3175eac2ccde7d` and PR141
`4a546f1cdf2db29ab504af3e24594578507f443f`. Three new regressions reproduced the
saved-amendment gap, actionable recovery hints after abandonment, and six-feature
deployment wording. Alex approved correcting these before either PR merges.

## Resulting behavior

- PR140 checks actual committed Work versions and external sets before evidence
  amendment, inside archive-lock then operations-writer order. Missing checker or
  unavailable database holds without changing revisions, attempts or allowance.
  Work saves use the same lock order, validate their review ID and retain it in
  the actual commit. Exact save replay/readback remain available.
- PR141 consumes the same saved-result/submission guard, without a duplicated
  detector. Abandoned recovery GET/MCP responses expose status and lineage and
  return `historical_only` for every stage and activity. Verified bytes, missing
  originals, dependencies, leases and budgets remain fully visible and unchanged.
- Current deployment instructions discover all features and describe seven in
  combined deployment. Dated historical six-feature contracts remain historical.
  Explicit per-run continuation adoption remains required. Administrative
  abandonment is distinguished from ordinary cancellation/recovery and retains
  uncertain dispatches and unverified worker termination; new old-run
  acknowledgements cannot reopen it.

All ten canonical methodology files and the exact continuation-policy bytes are
unchanged. No historical run/source pins, schema, live valuation, host, review,
News story, unrelated challenge, setting or deployment changed.

## Validation

| Check | Result |
| --- | --- |
| Full combined Python, actual final code | 1,409 tests: 1,404 passed, 2 skipped, 3 verified pre-existing failures; 160.715 s |
| Focused combined recovery/News/submission/economic/MCP | 231 passed; 59.816 s |
| Original joint HTTP/MCP regression cases | All 17 passed, including the three earlier failing reproductions |
| New committed-save HTTP/MCP cases | All 8 passed |
| Legacy/activity historical inventory cases | Both passed |
| Independent code review | No new findings; 32 standalone and 39 combined focused checks passed |
| Standalone corrected PR140 full Python | 1,372 tests: 1,368 passed, 2 skipped, the same 2 inherited Alerts failures; 138.310 s |
| Full JavaScript | 491 / 493 passed; the same 2 verified baseline Linear assertions |
| Compilation, whitespace, canonical/policy byte checks | Passed |

The focused fixtures use real threaded HTTP handlers, stdio and HTTP MCP, real
legacy scenario validation/valuation commits, temporary databases/archives, and
explicitly synthetic role/controller records. They prove operational validation,
not real author independence, source truth, host-stop provenance or completion of
a financial evaluation. Existing full-suite tests retain the v2 economic and all
other analytical gates. No live evaluation or automatic author dispatch occurred.

## Pre-existing failures, kept separate

Two Alerts UI assertions and two JavaScript Linear UI assertions already failed
on the unchanged common main source during the preceding joint review. No UI
production file changed in these corrections.

The full corrected run additionally observed
`test_http_concurrency.ConcurrentHTTPTests.test_conflicting_save_is_409_then_exact_replay_returns_original_version`:
an immediate replay got HTTP409 resource busy after the first HTTP201 response.
The unchanged test was repeated naturally against unchanged common-main snapshot
`a8ed5dc5a5674828a79ce33664cf44b2371cd1af`: 9 of 50 failed identically. Corrected
code had 5 of 50 identical failures. These samples establish pre-existence, not a
performance improvement or guarantee about frequency.

Independent controlled actual-HTTP reproduction on baseline and corrected code
confirmed the cause: response bytes can reach the client before the handler's
`finally` releases the existing mutation resource. The first valuation is already
committed; replay during cleanup returns busy, and replay after cleanup returns
the same saved version ID without creating a duplicate. This request-cleanup
timing issue predates the corrections. No unrelated admission gate or test was
weakened, no production workaround was added, and the failing full-run result is
retained rather than replaced by retries until green.

## Integration and publication

PR141 is updated against corrected PR140; preferred merge order remains PR140
then PR141. The only substantive merge conflict was the shared web adapter,
resolved to one saved-result guard and the complete existing publication fences.
The full final web adapter was compared against both the verified original union
and corrected standalone PR140. Final published Git trees are compared exactly
with the validated local trees before branch updates. Branch changes use expected
head leases. Both PRs remain open; no merge or deployment is part of this work.

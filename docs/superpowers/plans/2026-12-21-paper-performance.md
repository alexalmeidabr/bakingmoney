# Paper preview performance implementation plan

**Goal:** Reduce serial broker waits while keeping the full allocation universe and existing trading checks.

**Design:** The existing IB owner thread runs at most six asynchronous symbol jobs. Contract details and price rules are scoped to one preparation; shared market-rule requests use one in-flight task per ID. Quote reuse requires evidence collected in this preparation within the configured maximum age. Execution still obtains and verifies fresh evidence before submission.

**Constraints:** No production database fixtures, live broker tests, relaxed limits or automatic trading. Keep IB throttling, exact account/contract identity, regular-hours, halt, bid/ask, cash, fee and revision checks. Do not cache across preparations or reconnects.

## Tasks
- [x] Add failing broker tests for bounded concurrency, metadata reuse, stale/invalid quote rejection and cancellation cleanup.
- [x] Implement operation progress/timings and async universe collection with cleanup on every exit.
- [x] Wire engine progress, revision cancellation, fresh evidence reuse and final validation.
- [x] Add dashboard stage counts, elapsed timing and safe final timing display.
- [x] Run isolated paper suites, full checks, controlled before/after benchmark and fresh review.
- [x] Prepare the verified change for focused PR publication.

## Validation and review focus
- Missing data must block only its symbol, without serial five-second waits.
- Stop/settings changes must cancel pending tasks and subscriptions before persistence.
- Shared rule futures must not overwrite ib_insync's request keyed by rule ID.
- Reused quotes must match exact contract and preparation, be real-time, unhalted and fresh.
- All async IB work stays on its owner loop; network requests retain existing throttling.
- Partial failures and stale callbacks must not overwrite a newer operation's progress.
- Benchmark uses mocked I/O and records request counts and timing, never a new live preview.

## Ledger
- Base main: 7a129c77666f81df9a1d7ac4b797a15db85e05d0.
- Implementing directly in an isolated checkout; user approved implementation and PR.
- Focused verification: 130 Python paper tests and 38 JavaScript dashboard tests passed.
- Full Python: 958 run, 954 passed, 1 skipped, 2 existing UI assertion failures and 1 Windows symlink privilege error. All three problematic tests reproduce on unchanged base.
- Full JavaScript: 396 run, 394 passed; both existing Linear v2 failures reproduce on unchanged base.
- Controlled benchmark: contract details 184 to 75; rule requests 109 to 1; quote streams 92 to 75. Mock adapter time 26.368s to 0.514s; real IB pacing and allocation computation are not modeled.
- Fresh review found an increment-band crossing during the rule await. Fixed and covered by a deterministic failing-then-passing regression. Added corresponding withdrawn-side and cancellation reason regressions, also verified failing then passing.
- Browser fixture verified stage counts and elapsed time with no broker connection. No real preview, trade, server restart or production database fixture was used.
- Production cache lifetime is exactly one preparation; actual execution continues to refresh and revalidate before dispatch.

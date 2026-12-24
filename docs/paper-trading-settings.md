# Paper trading settings and workflow feedback

Trading settings live in a dedicated dialog opened from the page header. The
execution mode, trade/cash limits and market/first-deployment safeguards remain
available without separating the workflow buttons from the plan. Cancel or Escape
discards edits; saving pauses execution and requires a fresh preview. The previous
Connection setup text panel is removed. Account verification and access errors
remain visible in the account badge and workflow notice.

Sync broker and Preview plan have durable server receipts keyed to each accepted
request. HTTP acceptance means queued, never completed. The worker records start
and completion times; failures, interruption, settings changes and restart must
not leave a stale Running label or allow an older completion to replace a newer
request. The page shows these statuses and times alongside preparation progress,
and retains completion after refresh without idle five-second polling.

New sessions use automatic hours. For each instrument, the broker's liquid-hours
calendar takes priority while open; otherwise manual execution may use a supported
extended trading-hours window. Scheduled execution retains its regular-hours-only
restriction. Holidays, early closes, daylight saving, missing schedules and the
existing unsupported weekend/EARLY restrictions remain enforced. Selection is
rechecked for current quotes and at dispatch; existing owned orders retain their
original native outside-RTH flag and durable session identity.

Automatic selection changes the policy for new plans, not broker authority:
orders still need fresh real-time bid/ask and halt evidence, valid ticks, finite
what-if commissions, position/cash/turnover limits and successful reconciliation.
Closed or unknown sessions block new orders; no market-order fallback is added.

Implementation scope: native HTML dialog, existing dashboard renderer and owner
worker, JSON control receipts without a new table, a shared broker-calendar
selector, and synthetic regression tests. No production settings, baseline or
orders are changed by development or tests.

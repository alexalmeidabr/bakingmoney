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
and retains completion history after refresh without idle five-second polling.

A successful sync receipt is historical, not a connection indicator. The sync
card separately shows the execution worker's current TWS connection and the full
local date/time of the last successful sync. Green Synced requires that receipt
to belong to the current connection and be at most five minutes old; older
receipts show Outdated. Restart, disconnect, unavailable worker or expired
connection evidence cannot keep an old sync green. The account badge describes
account configuration, not socket connectivity.

Connection observations stay in process memory, are produced only on the broker
owner thread, and expire after a 15-second worker heartbeat gap. Status requests
read copied metadata without calling IB or opening a connection. While visible,
the paused page reads status once per minute and ages the display locally every
15 seconds; cached connection evidence older than 75 seconds becomes unknown.
Hidden views stop both timers and refresh on return. Sync display age uses server
time plus elapsed browser time, rather than assuming matching machine clocks.
These are display freshness thresholds, not execution permissions or quote-age
limits. No automatic sync, reconnect, baseline acceptance or rearming is added.

Backup maintenance can defer owner-thread polling without reporting a socket
disconnect or clearing the session's sync association. Cached evidence still
expires normally while observation is unavailable. After maintenance, the same
connected session keeps its sync receipt; an actual disconnect still clears it.

Order explanations wrap within the Details column, including expanded text and
broker diagnostics. Expanded explanations remain open across status refreshes.

Preview completion receipts are also history. A green Ready preview must match
the current fully checked preview cycle and control revision, be at most five
minutes old, have eligible planned trades, and be bound to the currently observed
broker connection. Restart, disconnect, unavailable connection evidence, a new
explicit broker sync, execution or changed settings invalidate that display.
Full local completion date/time remains visible. Fresh all-blocked/empty previews
show No executable trades instead of a green success badge. Historical execution
cycles do not make an older preview look current merely because stale is false.

When Sync is recent, its workflow button becomes a muted Sync again action.
It remains available for an explicit broker refresh because socket connectivity
does not prove holdings are unchanged. Existing busy/permission guards still
apply. The same minute status checks and local aging timers update the label;
no extra polling, automatic sync or new execution authorization is introduced.
These are preview-display freshness rules, not a quote-freshness guarantee:
execution still rebuilds and validates the plan using current broker evidence.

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

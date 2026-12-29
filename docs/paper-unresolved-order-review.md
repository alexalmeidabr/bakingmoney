# Review an absent, unfilled paper order

An attempted API order can remain untransmitted in TWS, disappear from its local
session, and have no open/completed-order receipt. Absence does not prove a broker
cancellation. Automatic Sync must retain the unresolved intent and reservation.

The local desktop Paper Trading view provides **Review unresolved order** while
execution is paused. This is a new human disposition, never a broker cancellation,
an inferred fill, a database deletion or an automatic replay.

1. Review TWS Orders, Trades and Portfolio. Remove any remaining untransmitted
   copy in TWS before attesting; this workflow sends no broker instructions.
2. Select the exact symbol/reference/API ID and **Check broker evidence**.
3. Read the current holdings comparison and blockers. If eligible, explicitly
   confirm both acknowledgements and describe what you checked (10–1000 chars).
4. Choose **Record reviewed finding**. Execution stays paused. Sync broker, run
   a new preview and review that plan before any explicitly requested execution.

## Server checks

Both preparation and confirmation use two completed dedicated-broker snapshots,
separated by an event pump. Account/client binding, paused state, control revision,
no active cycle, original order identity, broker order
identities and execution identities must agree. The intent must be at least its
cancellation timeout old (minimum 120 seconds), have zero filled shares and no
stored or broker execution evidence. A matching or ambiguous broker receipt,
any working/untransmitted order, unreconciled execution, unknown baseline or
unexplained holdings difference blocks disposition. Validated fills of other
orders are added to the original holdings baseline, not mistaken for external
changes. No quote, fee, cash or trading-hours limit is relaxed.

A prior Stop & cancel may still be pending because the missing intent prevents
cancellation from completing. It does not prevent the read-only evidence check.
Checking and confirming never clear that stop flag; it remains part of the bound
control evidence. Working orders and execution/holdings mismatches still block
manual disposition. After explicit disposition, normal monitoring clears the
stop flag only when no unresolved orders remain. A new Stop, Pause or settings
change still invalidates the review before confirmation.

Evidence checks and manual findings have durable account/reference-bound operation
receipts. Their queued, running, completed, failed or interrupted outcome appears
inside the dialog, including HTTP/network failures that previously appeared only
in the page toast behind it. Later missing-order monitoring can update the pause
reason without replacing the check's failure. An uncertain request is never
retried automatically.

A completed evidence check is current only while status is available and its
account, order reference and revision match an unexpired review proposal. After
restart, changed controls or expiry, the dialog shows **Last checked: [date and
time] — check again** (or explicitly unavailable time), retaining the completed
receipt as history. An open dialog ages locally without extra broker requests;
expiry removes current eligibility and clears the acknowledgements. Failed and
interrupted check reasons remain visible independently of this history label.

A local SDK cancellation/rejection is not an authoritative order receipt. A
zero-fill terminal cache entry for this exact unchanged intent can be preserved
as a diagnostic during explicit review when the completed fresh broker queries
contain no matching receipt. Active, filled, untransmitted, what-if, conflicting
or unidentified cache entries cannot use this exception. The complete cached
diagnostic and its source must remain unchanged across preparation, confirmation
and the final persisted receipt. Its presence and meaning are shown in the review.

The review expires after 120 seconds and binds the order, account, revision,
baseline, complete original order/filled ledger and broker identity evidence.
New settings, Pause/Stop/restart, changed evidence or a different selection
invalidate it. Ordinary monitoring continues; an unchanged absent intent may
retain the same bounded proposal without acknowledging a checkpoint or granting
execution permission. Confirmation performs fresh broker checks and a final SQL
CAS after taking the writer lock. Permission is rechecked and the last broker
snapshot must still be at most 15 seconds old after that lock wait.

## Recorded outcome

After the dashboard reads back the matching saved review ID and order reference,
the review dialog closes and shows a confirmation on the main page. The next-step
message remains visible until a new preview is completed. A queued request alone
does not close the dialog; failed, interrupted or unknown outcomes stay available
for inspection, and no request is retried automatically.

The two checkboxes confirm separate facts: the user personally checked TWS Orders,
Trades and Portfolio and removed any untransmitted copy; and the user understands
that the manual finding releases the reservation without a broker cancellation
or order resend. Both remain required, initially unchecked, and invalidated by
changed or expired evidence. Only check them if their statements are true.

`REVIEWED_NOT_EXECUTED` is a distinct terminal **manual finding**. The original
reference, cycle slot, broker IDs, amounts and native diagnostic history remain.
The append-only `paper_order_resolutions` receipt stores the original row, user
attestation, both review phases' business evidence and hashes, timestamps and
`broker_terminal_receipt:false`. Current/history details expose that provenance.
Only this explicit acceptance releases the missing intent's reservation and
contract claim. Its original cycle remains abandoned. Any later order requires a
new plan and a new unique reference; the original is never transmitted or replayed.

Execution remains paused and a completed new Preview is enforced before manual
execution or schedule activation. The schema migrates the active-contract index
to recognize this additional disposition without changing original orders.
SQLite backups retain the new table with the rest of the journal.

If the original order or its executions later reappear, the engine records the
evidence and a durable conflict hold before ordinary field validation. Known
permanent IDs still match when completed responses omit their reference or API
IDs. Only the exact historical zero-fill local cache diagnostic explicitly
preserved in the manual receipt is exempt from reappearance detection. A fresh
broker receipt or any change to that diagnostic triggers the hold. It does not
silently accept the new state or resume trading; the hold survives restart and
needs separate investigation.

The two POST actions are local same-origin, CSRF protected, exact-account/revision
bound, owner-thread queued and excluded from MCP mutation routes. Confirmation
additionally requires explicit paper-trading permission, two literal true flags,
a matching review ID and explanation. A lost reply is reconciled from the saved
receipt; exact replay returns it without another write, changed replay conflicts.
Building/deploying this feature authorizes no live disposition. In particular it
does not automatically resolve the historical NU intent used to motivate it.

# Execute the validated paper preview

Manual **Execute action plan** consumes the exact completed Preview plan shown
at confirmation. It does not collect the full company quote universe or rebuild
Linear allocation. Preview still considers every company. Scheduled evaluations
retain their normal fresh-plan preparation.

## Validity and expiry

The server seals the preview's account, analysis/allocation fingerprint, rows,
targets, settings, original account snapshot and preview results. The browser
sends its exact `preview_id` with the account and confirmation revision. That
cycle is atomically changed from preview to active once; no replacement cycle
or implicit plan rebuild is permitted. Original estimates and checks remain
available alongside subsequent execution checks.

| Condition | Result |
| --- | --- |
| Five minutes after plan observation or completion, whichever is earlier | Expired; run Preview plan again. The exact expiry instant is excluded. |
| An earlier broker-reported session close | Expires at that close. A change of trading date or session also blocks execution. |
| Newer preview, Pause, Stop, settings change or app restart | Old confirmation is invalid. |
| Selected analysis, variables, overlays or allocation configuration change | Fingerprint mismatch; new preview required. |
| Account, nonzero holdings or actual cash change | New preview required after broker reconciliation. |
| NAV moves beyond the saved maximum price drift percentage | New preview required. Smaller movements use fresh NAV for sizing. |
| Snapshot recovery reconnects after preview | New preview required before manual admission. |
| Missing, incomplete, unsealed legacy or already consumed preview | Cannot execute; no automatic conversion or retry. |

Admission expiry is checked again inside the database transaction after lock
acquisition. Queueing a command or opening a dialog does not extend it. The
dashboard displays the expiry and disables Execute and open consent as it ages,
using server time plus elapsed browser time. Server checks remain authoritative.
Preview readiness also requires recent connection evidence bound to the completed
preview receipt. Losing or replacing that connection retires readiness and closes
open Execute confirmation; a subsequent sync cannot validate the old preview.
An ordinary broker sync does not by itself rebuild the allocation: its holdings,
cash and NAV must still pass the above comparison when Execute reconciles.
Changes in settled cash or available funds resize or block trades using the fresh
spendable amount; they do not themselves rebuild allocation targets.

The five-minute rule governs starting a cycle. Once explicitly started, its
ordinary bounded quote/spread retry windows, working-order timeouts, trading date
and exact original session continue to apply. Expiry never stops monitoring or
cancels a working order by itself, and never authorizes a replay. A row without
original session evidence cannot become executable merely because the session
later opens; request a new preview.

## What Execute refreshes

Only proposed trade rows enter bounded quote batches. When a protected reserve
is held in cash equivalents, execution also verifies the necessary holdings'
live bids to value that reserve after reconciliation. This does not rebuild
allocation or collect the company universe. A real-time unhalted quote
receipt can be reused on the same owner connection while its original timestamp
is within the saved quote age (at most ten seconds) and its broker-reported
session window still matches. Receipts are never redated. Expired, future,
delayed/frozen, halted or session-mismatched evidence is refreshed or blocked.
Contract/session details and price-rule checks remain active. Preview's consumed
quote retries stay attached to the row rather than receiving a new allowance.

Execution retains complete fresh account reconciliation, including positions,
cash, open/completed orders and executions. These reads establish safety and
are not replaced by the preview snapshot. Checks before and after broker what-if,
and reconciliation following dispatch, are retained. Current commission, live
spread and price drift, exact contracts, whole-share sizing, allocation and
position caps, minimum trades, protected reserve including the cash buffer,
[No Borrowing funding limits](paper-portfolio-balances.md#no-borrowing),
reservations and gross turnover must all pass again. Quantities and eligibility
can change; allocation targets and the plan's price basis stay fixed.

Paper permission, exact account/client binding, local-origin/token checks,
control revision fencing, durable write-ahead intents, cancellation acknowledgments
and uncertain-submission/no-replay protections remain unchanged. Broker writes
are never retried by preview reuse. No trading mutation is exposed through MCP.

## Regression coverage

`test_paper_validated_preview.py` covers exact reuse, no implicit allocation,
expiry boundaries and queue delay, session/date changes, changed inputs and
portfolio, control races, legacy previews, one-time consumption, fresh fees and
market protections. Adapter tests count subscriptions and prove only unsuitable
receipts are refreshed without redating. API/UI tests bind the exact ID, reject
missing IDs and invalidate consent on replacement or expiry. Existing execution,
working-order, retry and recovery policy tests use disposable journals and fake
brokers; no live account, orders or database is used.

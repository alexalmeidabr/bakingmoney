# Paper action-plan execution and monitoring

Alex requested a new PR implementing the paper-only executor and trade monitor after merging PR 92. Execute the current Linear v2 action plan without manual price triggers. Live profile remains read-only. Merge and activation are separate: ship disabled, require IB_PAPER_TRADING_ALLOWED=true, a verified exact DU paper account and local browser arming. Never activate or connect a user brokerage account during development.

## Architecture and interfaces

Use the existing project and shared company research with three isolated components: a durable journal/engine, an IB adapter on its own thread/client (default 21), and a local dashboard. A single switching connection would compromise isolation; executing within the browser would lose monitoring on tab close. Paper monitor runs in the app regardless of open tabs. Only one process owns an OS file lock; no lease takeover of an uncertain order. App restart and restore always pause submissions until reconciliation and explicit rearming. Store journal tables in bakingmoney.db so existing backups include them.

Engine journal records cycles with frozen plans, settings and input fingerprints, write-ahead order intents, permanent/order/ref IDs, states, fills keyed by execution ID, audit events and blocked reasons. Never resend a submitted/uncertain intent. Sales are considered first. Independent orders can use available working-order slots while earlier orders await fills. Reconcile open/completed orders, executions, positions and available cash on each monitor tick. An unresolved intent, manual open order, account mismatch, unknown position change, stale analysis/settings fingerprint or missing broker evidence pauses submissions. Cancelling leaves reservations until broker confirmation and does not undo fills.

### Adapter contract (`paper_broker.py`)

`PaperBroker(web)` is constructed and used on its single owning thread; all real IB calls are confined here. No actual user connection in tests. It provides:

- `account` exact configured paper ID; `allowed` bool from IB_PAPER_TRADING_ALLOWED, independent of UI state.
- `snapshot()` -> dict: account, nav, cash, settled_cash, available_funds, positions (dict keyed by string conid with symbol/conid/quantity/currency/sec_type), orders (normalized dicts), fills (normalized dicts), observed_at (UTC ISO). Include account/client_id on all broker orders/fills. Orders: ref, account, client_id, conid, symbol, side, quantity, filled, status, perm_id, order_id, limit_price. Fills: exec_id, ref, account, client_id, conid, quantity, cum_qty, price, commission, time. Preserve native status names; the engine maps them. Include external open orders; filter broker data to exact paper account only. Missing account cash/position completion or broker request failure raises.
- `plan(snapshot)` -> dict: account, fingerprint, rows (existing `linear_action_plan` rows), summary (existing summary), observed_at. Persist fresh paper positions and exact cash, qualify and obtain live quotes for all analyzed plan symbols, retain observations/contract selections by paper account, then rebuild Linear v2. Each row has `execution_contract` {conid,symbol,currency,sec_type} and `execution_quote` when available. Missing quotes stay explicitly blocked rather than inventing observations. No manual triggers or analysis reruns.
- `fingerprint()` -> hash of current selected analysis inputs and allocation/rating settings in one read transaction (ignore account position/cash changes caused by own fills).
- `quote(row, snapshot)` -> dict: conid,symbol,currency,sec_type,bid,ask,observed_at,live,halted,regular_hours,min_tick. Exact owned contract or persisted qualified conid, never symbol fallback for an owned position. Real-time bid/ask receipt events only; reject delayed/frozen/unknown timestamps and halts. Check IB liquidHours/timeZoneId and market-rule increments. No cached fallback.
- `preview_order(intent)` -> {commission: finite nonnegative USD number}; use whatIfOrder, no actual submission.
- `submit(intent)` -> normalized broker order. Intent includes account,client_id,ref,conid,symbol,side,quantity,limit_price. Require env permission, exact configured/bound DU account, correct client, regular hours and LMT DAY outsideRth=False. Never use live connection or generic trade endpoints.
- `cancel(order_record)` -> bool: only this executor's exact account/client/ref/conid order, never global cancel or manual orders. `pump(seconds)` and `close()` maintain/process IB events on owner thread.

## Execution policy

Long-only whole-share USD stocks/ETFs, SMART routing, marketable DAY limit orders. Default live spread limit 0.5%, quote age <=10 sec, plan/quote price drift <=1%, limit buffer 0.1%, tick-rule rounding. No repricing by default. Cancel unfilled orders after 120 sec and reconcile. No shorting, borrowing, FX conversion or derivatives. Preserve allocation caps, rating/extension/data blocks, minimum trades and reserve policy. Recompute quantity toward the plan target midpoint from actual broker holdings and current NAV. Cap equity buys at the Action Plan's funded share count. Apply [No Borrowing](paper-portfolio-balances.md#no-borrowing) to settled USD and verified proceeds. Projected sell proceeds and cash-equivalent securities are not spendable cash. Partial fills retain cash/share reservations.

Configurable limits include a minimum $300 trade (at least the current Action Plan minimum), max order 10% NAV, max position 10% NAV (and tighter plan caps), daily gross turnover 20% NAV. A separately enabled initial-cash deployment allowance can raise the first empty-account cycle to 100%. Daily turnover includes filled notional plus remaining committed notional. Keep a minimum $100 cash buffer inside the model reserve and deduct fees separately. Hold remains Hold with no user trigger prices.

### Missing real-time bid or ask

Preview and Execution both use these whole-number settings under **Market protection**.

| Setting | Default | Range |
|---|---:|---:|
| Missing quote retries | 3 extra requests | 0â€“5 |
| Seconds between quote retries | 2 seconds | 1â€“10 |
| Quote request timeout | 5 seconds | 1â€“10 |

Set retries to zero to disable them. The interval is a minimum delay. Each request gets a new subscription and needs fresh bid and ask receipts from that subscription. The timeout does not change the quote age limit. A halt, delayed or frozen feed, explicit subscription rejection, failed commission check or invalid contract cannot authorize a trade.

During plan preparation, other symbols can use the available market data slots while a retry waits. Allocation still requires the collection phase to finish. An exhausted symbol stays blocked. Preview and Execution check other rows during the delay and give due quote retries priority between rows. Preview records one final estimate or block per row and never submits.

Execution can submit the original row after a successful retry and all ordinary execution checks. If all working order slots are occupied, a missing quote from a batch request still counts. The delay starts when that request fails. Later monitoring passes and broker reconnects preserve the original deadline and retry allowance. The contract, trading date, session and session window must stay the same through snapshot recovery and any deferred checks. A retry expires 30 seconds after its due time, or sooner at session close or an existing spread deadline. Pause, Stop, settings changes and restart discard pending execution.

The initial collection and subsequent checks share one quote retry allowance per symbol for that plan. A missing side during a spread recheck cannot reset the spread or snapshot budgets. The monitor reports the attempt and missing sides during preparation, then shows the due time for queued execution rows. Expand the row for the final reason. The activity log records execution retries. No submission or cancellation is retried by this mechanism.

### Regular-hours spread checks

In Settings, open Market protection. The default spread limit applies in both sessions. An optional regular-hours limit overrides it only during broker-confirmed regular hours. Clearing that field restores the default. Both percentages must be between 0.01 and 1. No existing limit changes on upgrade.

Extra spread checks are off by default. Choose 0 to 5 additional checks per trade and a whole interval of 1 to 30 minutes (default 2). Preview never schedules a spread check. Confirming a run or schedule with this feature enabled allows a waiting trade to submit automatically when all checks pass. Pause stops further submissions. Closing the dashboard does not stop the server.

Only a wide spread before submission can schedule a spread check. Other rows proceed first. The monitor checks due rows when a working slot is available. A missed window of one full interval expires without catch-up. A new quote must belong to the same contract and regular session. Each attempt rechecks the frozen inputs, current broker evidence, quote, price drift, commission, cash, positions and turnover before the original row can be claimed once. Previous spread evidence stays in the journal. Stop, settings changes, restart or a failed reconciliation interrupt the cycle. No check can replay a submitted order or resume an interrupted cycle.

### Broker snapshot recovery

Under Market protection, **Broker snapshot retries** allows 0 to 3 extra reads (default 3). **Seconds between broker retries** allows 1 to 10 seconds (default 2). The interval is the wait before reconnecting. Connection and read time add to that delay. Setting retries to zero pauses on the first failure. These options are independent of spread checks.

Only a timeout or transport disconnect on a read-only account snapshot qualifies. Each attempt reconnects the dedicated paper client with a new SDK instance, invalidates the old connection status, and requests fresh positions, balances, open and completed orders and executions. Failed reconnects count against the same budget. The dashboard shows the cause and retry count. Activity records retries and reconciliation.

A successful reconciliation before submission requires a new quote, fee check, sizing, risk checks and another complete account read before a claim. The next row uses the latest reconciled balances and positions even when a new quote blocks the current row. A waiting row retains its consumed snapshot retries across all spread checks. The deadline for a spread check is the earlier of the regular session close and one full interval after its due time. At or after that deadline the engine cannot schedule another check, claim the row or send the order to TWS.

After submission the original journal claim stands. Missing orders and unverified fills still block execution. Snapshot recovery never replays broker writes, resolves uncertain outcomes by itself or retries the operator's manual review. Pause, Stop, settings changes and restart revoke pending recovery. If retries run out, execution stays paused. Review orders and fills, sync and preview again.

## Schedule and controls

User explicitly requested configurability. Settings: schedule_mode daily/interval, minutes_after_open (default 30; 0..300), interval_minutes (default 30; 15..240), monitor interval 5 sec, regular session only. Daily starts once in the 30-minute window following its configured offset; missed windows are not replayed. Interval mode uses daily slots after the configured offset. IB session hours govern actual orders, including holidays/early closes; use America/New_York with tzdata on Windows. The schedule never arms trading.

Dashboard: status/account/permission, schedule and limits editor, exact-account arming field, Preview, Enable/Resume, Run once, Reconcile, Pause, Stop and cancel. Show latest plan/cycle with blocked reasons, account snapshots, active/history orders, fills/fees and audit events, with pagination. Status requests pause when tab hidden; server monitoring continues. Local same-origin browser mutations with a per-process token; no trade-mutation MCP routes. Pause prevents new orders, Stop also requests cancellation of owned open orders, neither liquidates positions. Changing settings pauses and invalidates pending plans. Backup restore blocked while armed or unresolved orders exist; restored state paused.

## Verification

### Dashboard API contract

GET `/api/paper-trading?offset=0&limit=50` returns `{control:{state,reason,settings,account,last_snapshot,last_cycle_id},permission:{allowed,account,client_id,configured},cycles:[],orders:[],fills:[],events:[],offset,limit,total_orders,csrf_token?}`. Arrays are newest first. Cycle fields: id,state,created_at,plan,blocked. Order fields: id,cycle_id,ref,account,client_id,conid,symbol,side,quantity,limit_price,state,filled,perm_id,order_id,created_at,updated_at,reason. Fill fields: exec_id,ref,quantity,cum_qty,price,commission,time. Event fields: id,time,kind,message. `last_snapshot` has nav,cash,settled_cash,available_funds,observed_at. `csrf_token` is provided only for a local same-origin browser; a missing token disables mutations.

POST `/api/paper-trading/{preview,arm,run,reconcile,pause,stop,settings}` with JSON and `X-Paper-Token` header. `arm` and `run` body `{account:verified paper account,expected_revision:control revision shown at confirmation}`; settings body `{settings:patch}`; others `{}`. Returns HTTP 202 for queued preview/arm/run/reconcile/stop, 200 for pause/settings, 409 for conflicting state and 403 for missing local permission. Never automatically retry mutations. Settings names: schedule_mode, minutes_after_open, interval_minutes, min_trade_usd, max_order_pct, max_position_pct, daily_turnover_pct, initial_deployment_enabled, initial_turnover_pct, cash_buffer_usd, max_spread_pct, regular_max_spread_pct, spread_retries, spread_retry_minutes, snapshot_retries, snapshot_retry_seconds, quote_retries, quote_retry_seconds, quote_timeout_seconds, max_quote_age_seconds, max_price_drift_pct, limit_buffer_pct, order_timeout_seconds. Defaults and allowed bounds are engine-validated. Controls stay disabled until a successful status load provides a token; arm also requires permission.allowed and exact account confirmation.

Disposable SQLite databases, deterministic fake broker and clocks only. Cover wrong/live account, disabled gates, duplicate processes/cycles, partial fills/cancel races, uncertain submit/restart, external orders/position changes, reserve/fee/cap/rounding checks, stale quotes/plans, US DST and configurable schedule, local control access and backup restore. Run full Python/JS suite; independently review before new PR.

Primary references: https://ibkrcampus.com/campus/trading-lessons/python-placing-orders/ ; https://ib-insync.readthedocs.io/_modules/ib_insync/ib.html ; https://ibkrcampus.com/docs/tws-api/ref/contract-details . Broker documentation describes asynchronous/duplicate status reports and partial-fill execution records; reconciliation is required rather than blind retry.

## Review resolutions

Queued commands carry their enqueue-time control revision and are claimed atomically. A later Pause, Stop or settings update invalidates an older Enable before and after broker reconciliation. Known pre-dispatch validation failures become REJECTED and pause for review; exceptions after entering placeOrder remain UNCERTAIN and are never automatically resent. Reconciliation checks immutable order limit, quantity, contract/client/account and assigned broker IDs. Turnover uses verified execution notional plus remaining committed quantity; incomplete execution evidence is valued conservatively. All findings have regression coverage.

Native completed-order callbacks omit API client/order IDs. The adapter marks those IDs as missing only on completed evidence, merges live/completed records by permanent ID and reference, and retains supplied IDs and financial mismatch checks. The engine requires a matching durable permanent ID or verified execution identity before accepting missing completed IDs, and never overwrites known IDs with omissions. Regression tests invoke the real ib_insync completedOrder wrapper for fills and partial/unfilled cancellations, plus uncertain-submission recovery and identity conflicts.

Exclusive backup maintenance defers worker admission without journal writes, abandoned cycles or broker disconnection. The worker resumes after export using the same cycle and connection. Only admission denial is deferred; failures inside admitted engine/broker work still pause execution. Restore remains guarded and explicitly pauses restored state.

Manual execution update: see docs/paper-manual-execution.md. Run once is now Execute action plan now and can start one cycle from paused without enabling the schedule. The manual state returns to paused on completion and blocks restore. DU and DUR numeric account IDs are accepted with all profile/broker identity checks retained.

Current dashboard: docs/paper-dashboard-redesign.md supersedes the earlier panel layout and account-typing flow. Manual schedule mode disables automatic slots and arming; the browser confirms the identified account and sends its expected revision. The service rejects stale confirmations before queuing.

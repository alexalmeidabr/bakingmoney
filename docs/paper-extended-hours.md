# Manual extended-hours paper execution

Regular hours only remains the default. In Paper Trading, expand Execution mode,
select Manual only and Trading hours → Extended hours (manual), then save. Saving
pauses execution and invalidates earlier previews. Use Sync broker → Preview plan
→ Execute action plan; the final confirmation identifies the account and allowed
hours. A successful preview is an estimate, not a submitted order.

Extended mode permits whole-share USD stock limit orders on the verified paper
account using SMART routing, DAY time in force and `outsideRth=True`. It also
allows execution during regular hours. Automatic schedules cannot use this mode.
It does not change the live-account connection or disable TWS order precautions.

## Session boundaries

The supported policy is the extended session from 21:00 New York time on the
previous evening through 20:00 on the trading day, Sunday evening through Friday.
EARLY (20:00–21:00), Friday evening, Saturday and Sunday before 21:00 are excluded.
All times follow New York daylight saving. The instrument's actual IBKR
`tradingHours` further restricts this window: holidays, breaks and early closes
are respected. Missing or invalid hours block execution. A general clock window
is never substituted for missing broker hours.

The December 2026 IBKR extended-hours change allows DAY + Outside RTH on older
API versions, so this uses the installed ib_insync interface. It does not use
the retired OVERNIGHT route or enable the separate EARLY/24/7 sessions.
Actual availability in TWS Paper must still be checked after deployment; an
eligible calendar does not guarantee quotes, paper venue support or a fill.

## Execution and recovery

Live, fresh two-sided quotes, an unhalted market, spread and drift checks, tick
increments, No Borrowing cash checks, protected reserves, position/order/turnover limits and
commission checks remain required. The selected session is checked during quote
collection, preview and immediately before submission, including after what-if
requests. A session that closes during preparation cannot authorize dispatch.

Allowed hours and trade date are saved with each order. Reconciliation checks
the broker's Outside RTH flag against that durable intent, including completed
orders after reconnect/restart. Unknown submissions are never replayed.
Existing orders migrate as Regular. Changing the setting affects new orders;
existing orders retain their original allowed hours. Use Stop & cancel to cancel
owned open orders if needed.

Daily turnover follows the IBKR trading date: executions after 20:00 New York
time belong to the next weekday. It does not reset at midnight within one
extended session. Actual execution timestamps determine filled notional, while
unresolved commitments and fills awaiting receipts retain their reservation.
Missing execution timestamps conservatively continue consuming turnover.

## Validation and sources

Tests use temporary databases and mocked IB/model data only, covering session
boundaries, missing/closed calendars, daylight saving, midnight turnover,
native order flags, settings validation, session expiry, migration and restart
reconciliation. No production database, broker order or live connection is used.

IBKR documentation checked on 22 December 2026:

- [2026 API production release notes, 23x5 US Stock Exchange Hours](https://www.ibkrguides.com/releasenotes/prod-2026.htm)
- [TWS API: placing orders](https://www.interactivebrokers.com/docs/tws-api/doc/orders/place-order)

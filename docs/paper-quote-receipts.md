# Paper quote receipts, bounded refresh and execution clocks

## Fresh quotes with unchanged prices

ib_insync retains tickers by Python contract identity and suppresses a price/size
callback when both values equal its cached values. Reusing the contract after
cancel/resubscribe can therefore hide a new receipt from `pendingTickersEvent`.
Paper quote requests now use a private contract/ticker with the same qualified
identity. Only callbacks for that ticker can provide bid/ask receipt evidence.
The private subscription and SDK mappings are removed on exit, including failure
and cancellation. Existing cached prices, delayed data and unrelated callbacks
cannot supply fresh receipts.

Quote failures report missing sides and the returned market-data type. Existing
broker errors, halt, price, spread and session checks remain in force.

## Bounded proposed-trade refresh

The initial allocation still collects the full relevant universe with the
existing six-request concurrency bound. Preview and execution refresh candidate
rows in lookahead waves of at most six. What-if, account reconciliation, journal
claim and socket submission remain sequential on the broker owner thread.

Successful receipts may be reused only within the configured maximum quote age
(never above ten seconds). Their original receipt timestamp is retained and the
session is rechecked. An expired receipt requires another request. A failed wave
result is retained briefly (at most the quote timeout) to avoid serially repeating
the same six waits. New waves retry their rows; failures cannot authorize orders.
Pause/Stop/revision changes cancel pending wave work and clean its subscriptions.

An initial preview can still be slow when actual fresh data is unavailable. The
change removes false failures and overlapping waits; it does not promise a
specific production duration, increase freshness limits or authorize stale quotes.
The recorded Execute command/preparation trace is still not the entire subsequent
cycle duration. The cycle completion event is the authoritative end of the run.
Repeated account-subscription messages and System Monitor trace scope are separate
follow-up work; this change does not alter account balance acquisition or SQLite.

## Execution timestamps

The dedicated paper client's execution decoder normalizes IBKR's UTC
`YYYYMMDD-HH:MM:SS` format before ib_insync can apply the host's local timezone.
Explicitly zoned values are converted to UTC. This hook changes only the paper
client, not the SDK globally or the live-account connection.

Legacy timezone-less values require an explicit `IB_PAPER_TWS_TIMEZONE`, matching
TWS's operator timezone (for example `Europe/Madrid`, only if that is TWS's actual
setting). No timezone is guessed from the Windows clock. Unrecognized or ambiguous
timestamps preserve the execution identity, quantity and price, but expose time as
unknown; turnover continues charging unknown-time fills conservatively. Do not set
an arbitrary fixed offset to hide a discrepancy.

New fills persist `time_evidence` JSON containing the raw broker time, normalized
UTC time, source and callback receipt time. Receipt time is diagnostic evidence,
never a substitute for execution time. Existing fills migrate with null evidence;
their timestamps are not rewritten on replay/reconciliation. Any historical repair
requires verified broker evidence and an explicit, separately reviewed operation.
The migration adds a nullable column and keeps fill identity/deduplication and
commission updates intact. Deploy with the app stopped; older application versions
using positional fill inserts are not compatible with the new schema.

Each decoded Execution object retains its own raw clock evidence. Snapshot replay
prefers a newer requested observation over a cached first callback, while retaining
a verified cached clock if the newer report has unknown time. The chosen execution
time and raw proof always come from the same observation. Duplicate financial or
identity conflicts block reconciliation; cached commission evidence is retained
when a new query has no commission report. This resolves clocks before first
journal insertion and does not rewrite existing durable timestamps.

Tests exercise the real installed SDK callback/decoder with synthetic data and
temporary databases, as well as bounded concurrency and control-change cancellation.
They never connect to TWS, submit a broker order, read production data or call models.

Primary references:

- [ib_insync wrapper source](https://ib-insync.readthedocs.io/_modules/ib_insync/wrapper.html)
- [IBKR timestamp formats](https://www.interactivebrokers.com/docs/tws-api/doc/tws-settings/historical-date-format)
- [IBKR execution reports](https://www.interactivebrokers.com/docs/tws-api/doc/order-management/execution-details)

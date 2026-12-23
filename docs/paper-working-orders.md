# Multiple working paper orders

Paper execution can keep up to **five** distinct orders working at once by
default. `max_working_orders` is configurable from 1 to 10 under **Trade size &
cash**. Saving changes pauses execution and requires a new preview and explicit
execution confirmation. Setting 1 restores waiting for each order's outcome.

Submission remains serialized on the existing broker owner thread. The engine
does not wait for each fill before submitting the next eligible trade. A full
window waits for a verified fill, rejection or cancellation to release a slot.
Each order retains its own original timeout; requesting cancellation does not
release its slot or reservation before the broker acknowledges the outcome.

Outstanding buys reserve remaining whole shares at their limit price plus the
full estimated fee, in addition to the model's protected reserve and cash buffer.
Sizing checks fresh cash, settled cash and available funds. If broker balances
already reflect reservations, this extra subtraction is deliberately conservative
and may reduce trade size. Pending sell proceeds never finance buys. Existing
daily gross turnover accounting also reserves unresolved buy and sell notional.

Every dispatch still requires fresh real-time quote and session checks, what-if
commission evidence, a new broker reconciliation, unchanged inputs/settings and
a durable intent before the socket boundary. The one-active-order-per-contract
database constraint remains. Uncertain outcomes, external orders or holdings
mismatches pause further submission without replay. Pause stops new orders while
monitoring continues; Stop & cancel requests cancellation for all owned orders.
Restart always pauses and reconciles existing intents rather than resubmitting.

The cycle stays active after its final row is attempted while orders remain open.
The dashboard distinguishes waiting for a slot from monitoring submitted orders.
An illiquid limit order may stay unfilled until its timeout; it does not hold up
every later trade while other slots are available. Quote, cash, spread and other
blocked trades remain blocked, even when slots are available.

Validation uses temporary SQLite journals and mocked broker responses, including
partial fills, cancellation acknowledgement, cash/turnover limits, reconnect,
restart, Pause/Stop races and ambiguous submission outcomes. No real broker
orders are needed by these tests.

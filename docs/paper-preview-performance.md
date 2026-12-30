# Paper preparation performance

Manual Execute now consumes a validated preview instead of repeating universe
preparation and allocation. See [validity and refresh rules](paper-validated-preview.md).

Preparation retains all companies used by Linear v2. It overlaps at most six
symbol jobs on the existing IB owner loop; it does not use a thread pool or
disable ib_insync request throttling.

Each job obtains exact contract details once, receives real-time bid/ask and
halt evidence, and verifies the SMART price rule. Successful details and rules
are cached only for this preparation. Requests for the same market-rule ID
share one in-flight future. Failures are not cached for later symbols.

The preview's later checks may reuse quote evidence collected by this same
preparation only while it is within the saved quote-age limit. Regular hours
are checked again. Expired evidence triggers a new subscription. The actual
execution path still refreshes broker state and checks evidence before its
write-ahead record and socket dispatch.

Pause, Stop and settings changes invalidate preparation by control revision.
Outstanding quote tasks/subscriptions are cancelled and drained before leaving
the operation. Delayed data, invalid ticks, unknown halt state and unavailable
fees remain blocking conditions. A quote crossing a price-increment band while
the rule is awaited uses the final quote's increment.

## Completed orders and recovery

For a fully filled completed-order callback, TWS can send `totalQuantity=0`
and the executed total in `filledQuantity`. The adapter uses that explicit,
finite positive total only for `Filled` completed callbacks with a zero total.
It does not replace a nonzero original quantity or infer the original size of
a partially cancelled order. Reconciliation still checks the durable account,
contract, side, quantity, limit price and permanent/API identities, and requires
matching execution evidence.

Each accepted account snapshot stores signed execution totals by contract.
Retries compare the journal against that checkpoint, so an execution persisted
before an interrupted reconciliation is neither lost nor applied twice. Legacy
snapshots with executions require a one-time local holdings review. Their final
observation timestamp cannot prove whether earlier position callbacks included
a fill, so it is never used to infer execution inclusion. A holdings
mismatch never advances the snapshot/checkpoint. Duplicate execution receipts
and later commission updates do not change position totals.

Restart/reconnect can reconcile completed orders and refresh balances while
execution remains paused. Interrupted cycles are abandoned; recovery does not
resume them or resend an order. After deployment, use Sync broker, inspect the
reconciled order/fills and balances, then request a fresh preview before explicitly
confirming another execution. For legacy data, Sync broker offers **Review
holdings baseline** after validating order identities and execution evidence.
The dialog displays the paper account and current holdings. Acceptance fetches
fresh broker evidence and requires the same reviewed holdings, execution journal,
proposal ID and control revision. Changed evidence, Pause, Stop or settings changes
invalidate acceptance. The confirmed checkpoint leaves execution paused and does
not replay an abandoned cycle. Normal checkpoint mismatches cannot use this path.
Open orders continue to be monitored and can still be cancelled with Stop; the
holdings review is offered only after they resolve. Background monitoring preserves
the same review identifier while holdings and execution evidence remain unchanged.

The dashboard always shows the last pause reason while paused, including when
unresolved orders are monitored. Unsubmitted rows in an abandoned cycle show
`Not attempted`, and the cycle retains its original interruption reason across
later syncs/restarts. Older cycles without that reason use a neutral explanation.

## Progress and metrics

`control.preparation` reports stage, completed/total, elapsed seconds, status,
stage wall times and request/cache counters. Reports are throttled to four per
second except stage transitions and completion. The dashboard retains its
existing five-second polling while work is active and stops when manually idle.

Completed or interrupted cycle metrics are retained in
`current_plan.preparation_metrics`. The timings cover preparation, allocation
and preview trade checks; they exclude command queueing, initial connection and
the preceding broker-account reconciliation. They do not measure fills.

## Controlled comparison

Run `python tools/benchmark_paper_preparation.py` from a checkout with the base
commit in its history. It loads the baseline broker adapter and the new adapter
against independent temporary databases and mocked IB responses. Neither adapter
connects to TWS or submits an order. The allocation builder is a fixed fixture.

Sample on December 21, 2026: 75 companies, 17 proposed trades, 10ms metadata and
commission latency, normal quote/halt responses:

| Metric | Baseline | Optimized |
| --- | ---: | ---: |
| Contract-detail requests | 184 | 75 |
| Market-rule requests | 109 | 1 |
| Quote streams | 92 | 75 |
| Maximum overlapping streams | 1 | 6 |
| Adapter elapsed seconds | 26.368 | 0.514 |

These are mocked I/O measurements, not live performance promises. In particular,
the mock does not simulate IB's message pacing, subscriptions/entitlements,
network jitter, missing halt responses or real allocation computation. Request
throttling remains enabled in production. Real before/after timings must be
measured on a subsequent user-triggered preview.

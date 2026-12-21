# Paper preparation performance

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

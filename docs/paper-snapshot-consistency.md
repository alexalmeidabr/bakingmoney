# Position and execution snapshot consistency

TWS does not return positions, balances, open/completed orders and executions as
one atomic snapshot. A fill can arrive after the position request completed, or
an updated position can arrive before its execution report. Treating the first
inconsistent sample as an unexplained holdings change abandons a valid cycle.

Reconciliation takes three immediate completed snapshots for transient
holdings/execution discrepancies. When an owned working order or new execution
delta is involved, it allows additional reads in a five-second monotonic
settling budget, capped at 20 reads total. Between additional reads the owner
thread pumps broker events for up to 250ms without holding the action lock.
Existing request timeouts still bound each broker query. External-only position
changes retain the three-read limit. No new order is submitted between those reads. Accepted execution reports
remain durably deduplicated, while the paired positions/execution checkpoint
does not advance until the fresh snapshot agrees with the existing baseline and
the verified execution deltas. There is no blocking sleep, submission retry, inferred
fill, automatic baseline recovery or re-enabling of interrupted cycles.

Account/contract/order identity errors, external open orders, uncertain states
and missing orders remain hard failures. They take precedence over a concurrent
position discrepancy and do not enter the consistency retry. Legacy baseline
review retains its explicit confirmation flow. Persistent discrepancies still
pause execution after the bounded reads; a later successful sync does not resume
an abandoned cycle. Newer Pause, Stop and settings revisions supersede all reads.

The system monitor records `reconciliation_rechecks` so the frequency is visible
without interpreting a repeated broker read as a submitted order. Tests reproduce
both directions of the position/execution race using temporary journals and
mocked broker snapshots. They also retain the genuine-mismatch, unknown-fill,
identity, partial-fill, cash-reservation and control-interruption protections.

Failed transient checks retain the observation time, baseline position/execution
checkpoint, expected and reported shares per differing contract, and filled
quantities awaiting execution proof. The page labels these as values at the
interruption, distinct from current holdings. Earlier interruptions have no
reconstructed evidence. Revision changes during settling interrupt immediately.

Extended settling is reserved for explicit commands or executing states. Paused
background monitoring retains quick reads and preserves the original matching
interruption evidence; an explicit retry can record new evidence.

## Snapshot terminal output

The paper monitor continues to request fresh balances and execution history on
its existing schedule. Its dedicated IB client logs the first or changed
execution/commission report at INFO; identical historical execution reports and
unchanged commission repeats use DEBUG. Live execution callbacks remain at INFO,
and commission or realized-P&L corrections remain visible. Full report text is
retained at DEBUG. This changes logging only: every report still reaches the SDK
and the existing reconciliation, fill deduplication and event handlers.

Warning 2100 is expected only for a matching global account-unsubscribe message
received within two seconds of this client's explicit cancellation of its known
active paper-account subscription. Each cancellation permits one DEBUG message.
Late, unmatched, different-account or differently worded warnings keep their
original visibility, as do all other broker warnings and errors. The log cache
is bounded and cleared on disconnect. Shared loggers and other IB clients are
unchanged; no request, freshness check, retry budget or trading safeguard is
relaxed.

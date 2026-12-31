# Paper order submission diagnostics

Submission flags and broker messages are retained with each durable paper order.
The exact outgoing account/client/ref/conid/order ID, side, quantity, limit,
route, DAY/session flags, `transmit=True` and `whatIf=False` are recorded before
entering `placeOrder`. A successful local return is an attempted dispatch, not
proof of broker acceptance. What-if checks remain separate.

After the journal write, recheck permission and control cancellation before the
final, nonblocking check of quote freshness (including stricter configured ages),
marketability and the verified regular/extended session boundaries. A failure at
this point is proven not submitted; the original dispatch-intent evidence remains
recorded but no socket call or automatic replay occurs.

The dedicated broker observes correlated error, status and raw openOrder
callbacks for the lifetime of the connection, including messages arriving after
submit returns. Raw warningText is captured before it can be lost by the SDK's
Trade projection. Original SDK log entries and advanced rejection JSON are
retained as diagnostic text. Text fields are bounded by the existing 2,000
character diagnostic policy; each SDK log projection contains at most 50 entries.
Callbacks do not grant trading permission. A persistence failure stops the next
owner-thread dispatch guard. Only exact owned identities are associated with
order evidence; unrelated quote/preview/account messages are excluded.

Evidence is append-only in `paper_order_evidence`; repeated identical observations
are deduplicated. Read responses include the latest 50 events, original dispatch,
latest reported rejection (201/383) and latest other error, at most 53 events.
The full journal remains in SQLite. Plan/order details use plain text
and expandable technical evidence, including local timestamps and broker IDs.
Old orders have no invented historical submission evidence.

## Outcomes and reservations

- **Awaiting transmission**: explicit observed `transmit=False` on a nonterminal
  TWS order. Merely having no permanent ID, an ApiPending/PendingSubmit status,
  an outgoing transmit flag or a screenshot is insufficient for this API state.
- **Rejected - confirmation pending**: a correlated TWS rejection (201) or
  precautionary size-limit error (383) exists,
  but only local SDK order evidence is available. SDK error handling can mark
  orders Cancelled locally; that alone never releases cash or turnover.
- **Rejected**: the existing broker-query rejected/inactive evidence passed all
  identity, quantity, price, trading-session and fill reconciliation checks.
- **Outcome unknown**: missing broker history, a socket exception, a what-if
  response in place of execution evidence, or an unconfirmed local terminal state.

An independently validated, deduplicated full execution total can establish
Filled even when only a cached terminal status remains and the completed-order
query omits the order. The cached filled/cumQty fields alone cannot establish
that proof, and a what-if response remains invalid. Existing holdings/baseline,
execution identity and mismatch/settling checks still gate all further dispatch.

Untransmitted, rejection-pending and unknown orders remain active reservations,
retain their unique contract/cycle claims and pause further dispatch. They are
never automatically retransmitted, replaced or replayed. A definitive fresh
broker order/completion and deduplicated execution proof can reconcile the same
intent. A genuinely missing order remains held for manual reconciliation.

This change does not disable TWS precautions or relax quote freshness, halt,
spread, drift, ticks, cash, fee, turnover, identity, fill or holdings safeguards.
It does not retroactively establish why NU order 5021 was held in the December
28 incident. Existing uncertain orders require actual broker reconciliation.

## TWS size limit (383)

The order row and unresolved-order review show the recorded TWS error code and
message directly, outside the technical evidence disclosure. The diagnostic is
derived from the existing append-only journal, so an already-recorded error
remains visible across missing-history snapshots, restart and later status noise.
No error or historical outcome is invented when evidence is unavailable.
Recorded rejection callbacks take precedence over SDK log copies in later status
observations; SDK logs remain a fallback when no rejection callback was recorded.
Replaying an old status log does not make its rejection the latest broker error.

For example, TWS may block a 719-share GRAB order because its preset Size Limit
is 500. The row points to Global Configuration > Presets > Stocks (including any
symbol preset) > Precautionary Settings > Size Limit. Changing that setting is a
separate user action; the application does not bypass precautions, change limits,
split orders or resend an attempted order.

If the what-if request actually returns a correlated 383, that row is blocked
before execution even if its commission is usable. A clean what-if response does
not prove that TWS precautions will accept the real order; the API does not expose
the user's preset limit here, and no fixed 500-share limit is assumed.

When 383 arrives after dispatch, cache-only Cancelled/Inactive status and missing
history remain **Rejected - confirmation pending**, with cash, fees, turnover and
the original unique intent reserved. Broker identity, price, quantity, session,
execution and holdings checks remain mandatory. Fresh validated terminal evidence
can reconcile the original intent, and verified full executions still take
precedence over an old rejection diagnostic.
The open-order query uses its actual raw TWS callback's status and transmission
flags. The SDK can return a cached Trade still marked Cancelled after a local
383 even when the new callback reports Submitted or an untransmitted order.
Without matching fresh callback evidence, a returned terminal Trade remains
cache-only and cannot release an owned intent. Untracked cache-only orders also
hold execution. Completed-order and execution reconciliation remain unchanged.
Resolved orders retain the recorded error as history without unresolved-order
recovery instructions. Orders with reported fills point to ordinary broker
reconciliation; manual absence review remains unavailable for them.

If no authoritative receipt appears, check TWS Orders, Trades and Portfolio and
remove any untransmitted copy, then use Sync broker and Review unresolved order.
The existing timed evidence checks and both explicit acknowledgements remain
required. A manual finding preserves the original error, leaves execution paused
and requires a new preview; it is not a broker cancellation or automatic retry.

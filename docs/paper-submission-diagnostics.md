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
are deduplicated. Read responses include the latest 50 events and original
dispatch. The full journal remains in SQLite. Plan/order details use plain text
and expandable technical evidence, including local timestamps and broker IDs.
Old orders have no invented historical submission evidence.

## Outcomes and reservations

- **Awaiting transmission**: explicit observed `transmit=False` on a nonterminal
  TWS order. Merely having no permanent ID, an ApiPending/PendingSubmit status,
  an outgoing transmit flag or a screenshot is insufficient for this API state.
- **Rejected — confirmation pending**: a correlated TWS rejection (201) exists,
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

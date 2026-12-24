# Paper order-check diagnostics

Each new preview or execution cycle retains per-row `checks` evidence in its
existing cycle JSON. The public paper status includes these records, and the
Plan & orders Details disclosure shows the checked bid/ask, quote receipt time,
measured spread and frozen configured limit. This is the quote actually passed
to the order checks, rather than the earlier universe-collection quote.

The TWS simulated order response retains status, commission, minimum/maximum
commission, commission currency, warning text and margin fields. Failed broker
calls retain their exception text and available error code. Request-specific
API warning/error events are matched to the actual SDK-allocated what-if ID;
unrelated requests are excluded and listeners are removed on every exit. Up to
20 messages are retained per check. A usable nonnegative USD single estimate is
used as before. If that field is absent or exactly IBKR's unset-double sentinel,
a PreSubmitted/Submitted response may instead supply a complete USD range.
Both endpoints must be finite, nonnegative, set and ordered. The maximum is
reserved for sizing, cash checks and outstanding buy commitments. The minimum,
midpoint or an invented fee is never used. Missing/invalid endpoints, unknown
currency, rejected/unknown range response status, malformed/non-finite or
negative single estimates and request failures still block the order.
Warnings accompany both valid and invalid responses and are rendered as text.
The preview status is distinct from the real order's execution status.

Diagnostics use a small field allowlist. Strings are bounded at 2,000 characters;
non-finite numeric values are represented as strings so strict JSON remains
valid. IBKR's finite unset sentinel is retained for diagnosis and displayed as
not supplied. Existing numeric acceptance rules remain enforced. Numeric broker
validation errors now name the field instead of using the generic finite-number
message. Older cycles have no reconstructed diagnostic evidence.

The raw response is retained alongside commission_source and reserved_commission;
Details explicitly shows when the broker range maximum was reserved. This is a
conservative broker estimate, not a cap on actual fees. IBKR documents the legacy
Commission, MinCommission and MaxCommission fields at
https://interactivebrokers.github.io/tws-api/classIBApi_1_1OrderState.html .

No quote refresh, order retry, invented fee or limit relaxation is introduced. Broker disconnects/timeouts retain their hard
failure behavior, and control cancellation remains interruption. Quote freshness,
halt, session, price drift, ticks, cash, turnover, identity, reconciliation and
write-ahead dispatch safeguards remain active. Diagnostics are separate from
durable order intent fields and never authorize submission.

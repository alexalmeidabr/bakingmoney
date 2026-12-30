# Action Plan cash management

When `action_treat_cash_equivalents_as_cash` is enabled, Action Plan proposes
parking unused actual cash in the **first** comma-separated
`action_cash_equivalent_symbols` entry, currently SGOV. An analysis, rating or
scenario model for that instrument is not required. Additional entries identify
other cash-like holdings that can be released for stock purchases. Disabling
cash-equivalent treatment or clearing the list disables these recommendations.

The overlay runs after stock targets, triggers, whole-share sizing and funding.
It preserves every stock recommendation and keeps equity counts and funding
totals separate. Both trigger modes and Simulator use the same overlay.
Cash equivalents appear in the ordinary allocation table, without a separate
Cash Management summary area. The primary configured symbol is included as Hold
when no addition or reduction is needed; held secondary symbols remain visible
too. Rows use the standard Add/Trim amount labels and Action Detail title.
Action filters work normally: select All to see Hold rows. Rating filters do
not hide cash equivalents. Cash-equivalent rows remain visible when blocked,
including with Show non-executable stock recommendations off. The Target Gap shows the
planned cash requirement; a missing price leaves executable amounts and shares
at zero until sizing is possible. Refresh Trigger Prices includes these symbols;
Preview also qualifies and obtains live quotes for them even when not owned.
Missing or ambiguous quotes hold the row instead of inventing a price.
An owned holding with no usable price shows an unavailable market value, together
with the price-refresh warning, even when its action is Hold. Cash-equivalent
blockers and funding shortfalls remain visible as ordinary summary warnings,
including when a safety block prevents a row from being emitted.

**Analysis > Update Current Prices** includes configured cash-equivalent symbols
even without an analysis or holding. Normal TWS can supply their market prices
for the paper Action Plan. Qualified USD stock/ETF contract identities and price
provenance are stored in a separate instrument-reference cache, without account
balances, holdings or execution proofs. Reloading Action Plan or restarting the
app retains these references. Delayed, frozen and closing references remain
identified as such; retrieval time is not presented as an exchange tick time.
Known selected-trade times are retained even when old. A midpoint uses both
matching side times, without borrowing a Last time or a timestamp from a different
price. Invalid event timing cannot be promoted to freshness using receipt time.
When direct market data is unavailable, cash equivalents can use a historical
daily close after requalifying the same USD stock/ETF contract. This fallback
retains its bar period and historical source warning, with no invented intraday
tick time or executable bid/ask proof. Failed fallback preserves a previous
usable reference for the same contract.
An incompatible owned or selected contract cannot use the shared reference.

Alternatively, **Refresh Trigger Prices** in Action Plan obtains quotes from
the selected account's TWS/IB Gateway session. A failed refresh preserves any
previous usable quote for the same contract and reports the failure. A newly
qualified different contract cannot reuse the previous contract's reference.
**Refresh Action Plan** recalculates using saved observations and does not
contact TWS. Paper execution still needs its own fresh quotes, account identity,
positions, cash and settlement checks; the shared reference cannot authorize
orders or replace those checks.

New purchases use actual cash minus funded stock buys, fulfilled manual
reservations, the configured minimum raw-cash floor and the paper cash buffer
(at least $100). Configured paper settings are read without starting a worker or
changing settings. Whole shares and the normal minimum trade apply. Projected
stock-sale proceeds are not swept. Existing cash-equivalent holdings are not
counted as already available broker cash or purchased again. When planned stock
buys require those holdings, separate whole-share release rows are proposed in
configuration order, never exceeding owned whole shares. No row simultaneously
buys and sells a cash equivalent. Missing release prices or insufficient holdings
remain disclosed as a funding shortfall.

Planned executable stock-sale proceeds reduce the proposed SGOV release so the
same purchases are not funded by two liquidations. They are included in projected
uninvested cash, but never in the certified settled cash used to submit an order.
If a stock sale fails or settlement is delayed, normal cash checks may reduce or
block buys. A later plan reconciles the remaining requirement.

The normal row shows the action, funding, shares, current holding and target.
Internal funding diagnostics retain projected cash before fees and execution
constraints without adding a separate area to the page. A cash-like reserve may be held
in SGOV; cash management does not increase equity targets to use it up. Small
residuals, minimum trades, the buffer and commissions can leave real cash.

Paper Preview and Execute retain the existing account verification, limit-order,
fresh bid/ask, session, spread, drift, commission, settled-cash, duplicate-order,
retry, recovery, per-order and daily-turnover protections. Cash equivalents are
explicitly exempt from **equity position-size caps**, since their purpose is to
hold the cash-like allocation; configured identity and version must match the
plan before that exception is available. The per-order limit is retained, so a
large parking requirement can take more than one normal action-plan cycle.

Release orders precede stock buys. The executor waits for their terminal broker
evidence before checking the buys, including when a release is waiting for its
bounded quote or spread retry. Dependent rows are not consumed while waiting.
The executor still requires fresh settled funds. A
settlement delay can block buys until another preview/cycle. Parking runs last,
after working orders and quote/spread retries finish. Its fixed original budget
prevents failed stock trades from turning their intended funding into extra
cash-equivalent purchases. Orders use the existing journal and reconciliation;
uncertain submissions are never replayed. A later plan recalculates from verified
holdings and actual cash. This PR places no orders and changes no saved settings.

Reserve protection uses current reconciled cash-equivalent quantities and
contract-matched live bids, again after the final broker reconciliation. Sold or
sell-committed holdings cannot protect cash. Missing, stale, halted or mismatched
prices never reduce the required cash reserve. Original plan values are not used
as evidence that SGOV is still held.

Manual price triggers do not apply to cash-management rows. The detail view
explains this and omits the trigger editor in Action Plan and Simulator. New
trigger writes for currently configured cash-management symbols are rejected.
Previously saved preferences remain stored for history and can still be deleted;
they do not authorize a cash-management trade or silently override its funding.

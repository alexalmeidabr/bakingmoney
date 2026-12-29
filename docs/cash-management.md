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
Cash-management rows have their own explanation and appear with Add/Trim filters;
rating filters do not hide them. Refresh Trigger Prices includes these symbols;
Preview also qualifies and obtains live quotes for them even when not owned.
Missing or ambiguous quotes hold the row instead of inventing a price.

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

The cash section shows purchases, releases and projected uninvested cash before
fees and paper execution constraints. A strategic cash-like reserve may be held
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
evidence before checking the buys, and still requires fresh settled funds. A
settlement delay can block buys until another preview/cycle. Parking runs last,
after working orders and quote/spread retries finish. Its fixed original budget
prevents failed stock trades from turning their intended funding into extra
cash-equivalent purchases. Orders use the existing journal and reconciliation;
uncertain submissions are never replayed. A later plan recalculates from verified
holdings and actual cash. This PR places no orders and changes no saved settings.

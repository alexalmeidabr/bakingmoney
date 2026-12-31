# Paper portfolio balances

Paper Trading uses the same account-scoped saved portfolio and cash calculation
as My Positions and the Action Plan. Its cards show portfolio value, actual cash,
cash-like holdings and cash-like available. The last figure adds actual cash to
configured cash equivalents such as SGOV. It includes securities that must first
be sold before their proceeds can fund a purchase. IBKR's margin-based
AvailableFunds remains in broker evidence and execution checks.

A Positions refresh requests a completed positions download and a new account
summary, including USD ledger balances. Summary rows are bound to their actual
request ID at the native SDK callback. Late callbacks from other requests still
reach the SDK but cannot enter the completed portfolio download. Repeated tags
within the current request retain the latest received value. The original callback
is restored on success, failure and cancellation. The refresh does not read the
SDK's cached
positions() or accountSummary() as fresh evidence. New summary subscriptions are
cancelled on completion or failure. The reader's position subscription continues
after a successful download. Missing completion, connection failure or missing
paper cash/portfolio value preserves the preceding saved portfolio and timestamp.

Accepted paper reconciliation publishes holdings and cash in one portfolio
transaction. This happens after the existing position/execution and order identity
checks. Rejected snapshots and unconfirmed legacy baselines do not publish.
Only the verified paper account is changed. Publication does not request prices,
run allocation or send orders. It retains contract-matched cached prices and their
original timestamps, recalculating market value for the accepted quantity.
Unpriced cash-equivalent holdings display Price unavailable on Paper Trading.
Identical idle snapshots do not rewrite the portfolio.

A slower Positions refresh cannot overwrite a portfolio saved after that refresh
began. It returns the newer saved portfolio with an explanation. Paper broker
snapshots record read_started_at before requesting positions or balances. A paper
publication cannot overwrite a portfolio saved after that read began, including
when its completion timestamp is later than the cache write. Missing start
timestamps leave the saved portfolio intact. Preview also refuses to overwrite a
different saved portfolio if its read began earlier or its start time is unknown.
Paper Trading displays the saved portfolio time separately from the broker
snapshot time. Cached valuations can still differ from the latest broker NAV.

## No Borrowing

Paper buys use the lowest of actual USD cash, broker AvailableFunds and settled
USD cash plus verified unsettled sales. Sale proceeds explain cash already on
the account. Buying power and unsold SGOV never increase the cash balance.

The engine matches fresh USD stock and ETF sale executions to the same paper
account, client, contract, order and permanent ID across the current trading
day's cycles. Only completed sales and the filled portion of confirmed
cancellations qualify. The gap between cash and settled cash must match the
sales or the remainder after purchases, accounting for commissions. Opening
cash plus sales less buys and all fees must match actual cash to a cent.
Missing proof leaves only settled funds eligible. Even on a day without sales,
the journal caps purchases while broker cash catches up with filled buys.
Spending proceeds also requires a successful broker WhatIf check without
warnings or request-specific error messages and fresh reconciliation before
dispatch. A purchase can shrink after that check. The order details show the
final budget, and the journal retains the earlier calculation.

The Action Plan includes the minimum USD buffer inside its reserve. Unsold
cash equivalents with verified bids may cover the portion above the raw cash
floor. Execution protects the larger of the remaining reserve and the buffer,
then deducts outstanding buys and fees separately. For example, a $204.28
uncovered reserve already includes a $100 buffer. With $1,444.45 eligible cash
and no commitments, $1,240.17 remains before the new order's fee.

Tests use temporary databases, native SDK callbacks with mocked socket methods,
and synthetic UI responses. They cover cached-versus-downloaded quantities,
timeout cleanup, late callbacks, both refresh/publication orderings, account
isolation, transaction rollback, shared cash totals and execution cash limits.

# Paper portfolio balances

Paper Trading uses the same account-scoped saved portfolio and cash calculation
as My Positions and the Action Plan. Its cards show portfolio value, actual cash,
cash-like holdings and cash-like available. The last figure adds actual cash to
configured cash equivalents such as SGOV. It includes securities that must first
be sold before their proceeds can fund a purchase. IBKR's margin-based
AvailableFunds remains in broker evidence and execution checks.

A Positions refresh requests a completed positions download and a new account
summary, including USD ledger balances. It does not read the SDK's cached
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
began. It returns the newer saved portfolio with an explanation. Preview also
refuses to overwrite a newer, different portfolio while collecting its quotes.
Paper Trading displays the saved portfolio time separately from the broker
snapshot time. Cached valuations can still differ from the latest broker NAV.

Execution continues to use the minimum of actual cash, settled cash and broker
AvailableFunds. Protected reserves, existing buy commitments, the extra cash
buffer and commissions still reduce each purchase. Unsold SGOV and large margin
capacity never replace these execution checks.

Tests use temporary databases, native SDK callbacks with mocked socket methods,
and synthetic UI responses. They cover cached-versus-downloaded quantities,
timeout cleanup, fills during refresh, account isolation, transaction rollback,
shared cash totals and execution cash limits.

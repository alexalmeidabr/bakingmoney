# Dual IBKR connections

Approved scope: retain the existing live IB_HOST/IB_PORT/IB_CLIENT_ID configuration and add an optional paper profile, each with a separate read-only IB session and worker. Bind accounts to their verified source; never fall back between profiles. The paper profile requires its exact IB_PAPER_ACCOUNT_ID from TWS, independently of its configured port. No order placement or trading enablement is included.

Existing single-profile installations retain their refresh behavior. When paper is enabled, Refresh updates the selected account's profile only. Discover / Refresh all checks both profiles independently and preserves unavailable accounts' caches. Return per-profile outcomes and distinguish connection failure from a successful refresh. Each profile may update all its managed accounts, but no other profile's accounts.

Show Live/Paper, connection state and last successful refresh in the account selector/status. Keep cached reads responsive. Reject duplicate endpoints, wrong account identity and account binding changes before any portfolio writes. Profile credentials stay in TWS; no secrets or user databases are used for tests.

Alternatives considered: a single switching connection would couple session failures; a separate installation would duplicate research. The approved approach is two profiles inside one project with independent workers.

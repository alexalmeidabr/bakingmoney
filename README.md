# bakingmoney

## Local UI MVP

Local web UI for IBKR positions + AI-powered analysis using standard-library `http.server` and vanilla HTML/CSS/JS.

### Run it

1. Start Trader Workstation (TWS) and make sure API access is enabled.
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Create a local `.env` file in the project root (this file is local-only and should not be committed).
   Example:
   ```env
   OPENAI_API_KEY=your_openai_api_key
   IB_HOST=127.0.0.1
   IB_PORT=7496
   IB_CLIENT_ID=7
   ```
4. (Optional) override or add environment variables in `.env` (or copy from `.env.example`):
   - `IB_HOST` (default `127.0.0.1`)
   - `IB_PORT` (default `7496`)
   - `IB_CLIENT_ID` (default `7`)
   - `IB_MARKET_DATA_TYPE` (default `3`, delayed data; use `1` for live)
   - `OPENAI_API_KEY` (required for Analysis generation)
   - `OPENAI_MODEL` (optional, default `gpt-5-mini`)
   - `OPENAI_TEMPERATURE` (optional, default `0.1`, clamped to `[0.0, 2.0]`; automatically omitted for GPT-5 family models)
   - `OPENAI_REASONING_EFFORT` (optional, default `medium`; allowed: `low`, `medium`, `high`)
5. Run:
   ```bash
   py web_server.py
   ```
6. Open:
   http://127.0.0.1:8080

### Live and paper TWS connections

Keep the existing `IB_HOST`, `IB_PORT` and `IB_CLIENT_ID` for live TWS. Add the following to your local `.env` to enable a second connection:

```dotenv
IB_PAPER_ENABLED=true
IB_PAPER_HOST=127.0.0.1
IB_PAPER_PORT=7497
IB_PAPER_CLIENT_ID=20
IB_PAPER_ACCOUNT_ID=YOUR_EXACT_PAPER_ACCOUNT_ID
```

Replace the account ID with the actual ID obtained independently from your **paper** TWS login; a port number does not prove account type. Restart BakingMoney and its MCP bridge after configuration changes. Enable socket clients in each TWS session and keep **Read-Only API checked**. BakingMoney also connects with `readonly=True`; this change adds no order placement or trading enablement. Credentials remain in TWS.

Open **My Positions → Discover / Refresh all** to check both profiles and register the paper portfolio, including a cash-only portfolio. **Refresh** updates the selected account's assigned profile. Accounts absent from a session retain their saved data. Profiles have independent workers, so an unavailable live session does not block a separate paper refresh. Both TWS sessions may run simultaneously on distinct endpoints; either may also be offline.

The selector shows the connection profile, last checked state and last successful portfolio refresh. Existing unbound cached accounts route to the legacy live profile until successfully verified and bound; `profile_verified` in the API distinguishes these from verified bindings. Paper requires an exact account match; mismatches and attempts to move a verified account between profiles are blocked before cache writes. Disabling paper preserves its data and prevents selected paper refreshes from using live TWS. Optional `IB_LIVE_ACCOUNT_IDS` pins the complete managed-account list for the live profile.

`GET /api/ib-connections` returns the last observed connection states without contacting TWS. `POST /api/ib-connections/refresh` checks each configured profile independently and returns per-profile results plus saved accounts. An HTTP 200 on this discovery endpoint means the check completed: inspect each profile's status for connection success. Cached portfolio reads remain available without TWS. Global analysis price/history requests continue using the live profile; account-specific portfolio and trigger-quote refreshes use the assigned profile. This does not bypass IBKR market-data subscription or sharing restrictions.

### Paper action-plan execution

Open **Paper Trading** for the execution dashboard. It evaluates the current Linear v2 action plan without manual price triggers and monitors orders independently of browser tabs. The existing live and paper portfolio readers remain read-only. Execution uses a separate paper-only client (default 21), requires the exact persisted `DU...` account, and starts paused after every app restart or restore.

Execution is **disabled by default**. After installing updated requirements (including `tzdata` on Windows), preserve your live port and configure:

```dotenv
IB_PAPER_ENABLED=true
IB_PAPER_ACCOUNT_ID=YOUR_EXACT_DU_PAPER_ACCOUNT_ID
IB_PAPER_TRADING_ALLOWED=false
IB_PAPER_EXECUTION_CLIENT_ID=21
```

Use **Preview** and **Reconcile** to inspect the paper plan before activation. To permit paper orders, explicitly change `IB_PAPER_TRADING_ALLOWED=true`, restart the app/MCP and reload the browser. Enable API order access only in the **paper** TWS session (uncheck its Read-Only API); keep the live TWS session read-only. In the local browser dashboard, click **Execute action plan** and confirm the displayed verified paper account for a single cycle. From paused, execution returns to paused when the cycle finishes; automatic trading remains off. **Enable schedule** separately authorizes scheduled evaluations. Neither the environment flag nor the schedule enables execution by itself. Trading mutations are not exposed through MCP. Local controls reject forwarded/proxied requests.

Choose **Manual only**, **Daily** or **Interval** in Execution mode and save. Manual mode disables scheduled evaluations; one-off execution remains available. Daily/Interval use a configurable offset after US market opening and interval length. Default: daily, 30 minutes after opening. Missed windows are not replayed. Broker liquid hours govern each actual order, including holidays/early closes. Order monitoring runs separately every few seconds and continues while paused or the browser is closed after a broker session is opened. **Execute action plan** also permits an additional evaluation while automatic trading is already enabled, without changing that mode. It respects regular hours and all execution limits; blocked trades are recorded rather than deferred for later automatic submission. Changing settings pauses execution and abandons unsent plan steps; preview and rearm after review.

MCP exposes the monitor through a read-only status tool; it receives no local browser control token and cannot enable trading, run cycles or cancel orders. Execution limits can leave residual allocation gaps for later evaluations.

Paper balances come from a fresh account download completed by `accountDownloadEnd`, including TWS's optional `$LEDGER-` field prefix. The executor accepts legacy `SettledCash` or current `SettledCashByDate`; dated balances are cumulative, and only the latest date on or before the current New York date is spendable. Future settlement amounts, incomplete downloads, conflicting settlement evidence, account resets and non-USD cash block execution. Missing-balance messages identify the absent fields and received tag/currency labels. Successful Sync/Preview updates the paused status message without enabling execution or overwriting a newer Pause command.

Only whole-share USD stocks/ETFs are supported. Orders are marketable DAY limits, one at a time, with regular-hours, fresh live quote, spread, price-drift, contract/tick-rule, portfolio cap, settled-cash, reserve and commission checks. Sales must fill and funds must be confirmed before buys. Foreign cash, missing USD evidence, external open orders and unsupported instruments block execution. SGOV/other cash-equivalent holdings are not treated as spendable USD or automatically liquidated. Default order and position caps are 10% NAV; daily gross turnover is 20%; a separate initial empty-account deployment option can permit up to 100%. A minimum extra $100 cash buffer is kept. No automatic repricing or market-order fallback; unfilled orders request cancellation after 120 seconds.

**Pause** prevents new submissions; **Stop and cancel** also requests cancellation of executor-owned orders and keeps monitoring acknowledgements and partial fills. Neither liquidates positions or cancels manual orders. Ambiguous submissions are journaled and never blindly resent. Missing history, corrections or manual holding changes require reconciliation and explicit rearming. Only one process can own execution for a database. Backup restore is blocked while enabled or orders remain unresolved; the journal is included in `bakingmoney.db` backups. The dashboard pages orders, fills, cycles and audit events. Read-only `GET /api/paper-trading/cycles/{id}` exposes the complete frozen cycle evidence; normal status responses keep plan projections compact.

### Run tests

From the project root:

```bash
pytest -q
```

### Endpoints

- `GET /` -> serves the single-page UI.
- `GET /api/positions` -> returns IBKR positions as JSON (`symbol`, `position`, `price`, `avgCost`, `changePercent`, `marketValue`, `unrealizedPnL`, `dailyPnL`, `currency`).
- `GET /api/analysis` -> list analyzed symbols (`symbol`, `expected_price`, `upside`, `overall_confidence`).
- `GET /api/analysis/{symbol}` -> detail for a symbol (`company_name`, `scenarios`, `key_variables`, assumptions + summary fields). Company name is resolved from IBKR contract details.
- `POST /api/analysis` with body `{"symbol":"MSFT"}` -> generates analysis via ChatGPT Thinking Mode and stores normalized rows.
- `POST /api/analysis/import-from-positions` -> imports symbols from current IBKR positions and generates analyses.
- `DELETE /api/analysis/{symbol}` -> removes analysis symbol and all child rows.
- `GET /api/configuration/prompts` -> gets saved/default prompt template used for analysis generation.
- `PUT /api/configuration/prompts` with body `{"templates":{"analysis_prompt_business_model":"...","analysis_prompt_key_variables":"...","analysis_prompt_scenarios":"..."}}` -> saves custom prompt templates (each validated for required variables).
- `POST /api/configuration/prompts/preview` with body `{"symbol":"MSFT"}` -> previews rendered template with runtime substitutions.
- `POST /api/configuration/prompts/reset` -> resets stored template back to built-in default.

### Database
Work-agent reviews use the [operational progress and recovery protocol](docs/work-review-operations.md). In-app AI actions return HTTP 202 with a durable job ID; poll `/api/jobs/{id}` for the original result. Work-agent scenario imports retain their existing validation/save path.


`bakingmoney.db` is created automatically with:

- `analysis_symbols(id INTEGER PK, symbol UNIQUE, company_name, current_price, expected_price, upside, overall_confidence, assumptions_text, business_model_text, business_summary_text, raw_ai_response, timestamps)`
- `analysis_scenarios(id INTEGER PK, analysis_symbol_id FK, scenario_name, price/cagr ranges, probability, timestamps)`
- `analysis_key_variables(id INTEGER PK, analysis_symbol_id FK, variable_text, variable_type, confidence, importance, timestamps)`
- `app_settings(key TEXT PK, value TEXT, updated_at TEXT)`

## Company News

The **News** tab displays external monitoring activity, story decisions, and agent handoffs without starting any reviews. See [the publisher contract and backup notes](docs/company-news.md).

## Evaluation archive

**Admin · Database Health** provides request and database timings, transaction and
lock-error metrics, worker activity, storage/backup status and seven days of local
history. See [database health monitoring](docs/database-health.md).

The backend supports simultaneous UI and ChatGPT Work/MCP requests. See
[HTTP concurrency and conflict handling](docs/http-concurrency.md) for request
admission, TWS ownership, safe saves and exclusive backup maintenance.

Company detail includes **Evaluation files**. [Archive, historical import and MCP instructions](docs/evaluation-archive.md) explain accepted document references and resumable uploads. New backups include the review operations database and evaluation files; legacy restores explicitly disclose missing history.

Paper Trading uses compact status cards, parameter help buttons and a displayed-account confirmation dialog. Browser status refreshes every five seconds during active work, once per minute for an armed idle schedule, and on demand while paused/idle. Pending orders are counted across all history pages. See docs/paper-dashboard-redesign.md.

## Backup and restore

See the [current backup and restore guide](docs/backup-restore.md) for disk-backed
streaming, shared 8 GiB compressed / 32 GiB expanded limits, validation and rollback.
The older limits in the pinned evaluation archive guide describe earlier releases;
its exact text is retained for historical offline Work-reference inspections.

## Optional private Wi-Fi mobile reader

For password-protected, read-only HTTPS access from a phone, see
[Windows and Android setup](docs/mobile-access.md). This separate listener is
disabled by default; desktop/MCP/IB startup remains unchanged. Install/restart
only when evaluation work is idle.

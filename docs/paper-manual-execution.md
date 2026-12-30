# Manual paper action-plan execution

## Request and discovered blockers

Alex requested a way to trigger paper trade actions manually after PR 93. The original Run once control required scheduled trading to be enabled first. A read-only live status check also identified that the verified paper account uses the DUR prefix; executor-only validation incorrectly accepted DU followed by digits only. The existing read-only profile already verified this account on the separate paper endpoint. No trading permissions or user settings were changed during development.

The default manual control executes the full eligible Linear v2 action plan once. It does not expose arbitrary orders, manual price triggers or individual row execution.

## Behavior

- Paper Trading shows **Execute action plan now** beside a separately named automatic-trading control. Both require exact account confirmation, local same-origin token, the environment permission and verified paper binding. Disabled controls explain their requirements.
- POST `/api/paper-trading/run` requires the exact configured `account`, `expected_revision` and `preview_id`. It consumes that completed, still-valid preview once and atomically enters `manual` state from paused. It uses the existing durable engine, limits and independent monitor. Active work prevents a second cycle from being queued. See [expiry and refresh rules](paper-validated-preview.md).
- `manual` permits only that cycle. It cannot create scheduled slots. After completion, including an empty/all-blocked plan, the executor pauses. Starting from already-enabled automatic mode preserves that mode. No mode is automatically enabled after restart, Stop, settings changes or restore.
- Stop/Pause/settings changes during plan preparation invalidate the request before manual authorization. Existing write-ahead intents, fresh quote/cash checks, sequential orders, uncertain-submission handling and cancellation acknowledgements are unchanged.
- Restore is blocked during manual execution, including before the first order. Backups continue to defer and resume monitoring through the existing maintenance gate.
- DU and DUR numeric paper IDs are accepted consistently in API, engine, adapter and browser. This syntax check does not replace persisted profile, exact managed-account, endpoint or client isolation.

## Disconnected TWS

When paper TWS is closed, expected connection-refused retry messages are kept
at DEBUG level rather than repeatedly printed in the terminal. The paper
connection status and operation failures remain available in the app. Automatic
reconnection uses the existing cadence; no trading is enabled by reconnecting.
Successful connections and unexpected connection errors retain their normal
logging. This applies only to the dedicated paper execution client and does not
change shared logger settings or hide errors from other broker clients.

## Verification

Use isolated databases, a fake broker and native callback fixtures. Reproduce rejected DUR IDs and the paused Run once/restore gaps before implementation. Cover one-off fill completion, return to paused without scheduling, regular-hours blocks, exact account/environment permission, Stop during plan preparation, restart, existing automatic mode, restore protection and browser request bodies/readiness. Run the full Python and JavaScript suites and obtain independent review before publishing the new PR. Do not merge or activate trading.

Validation completed: 847 Python discovered, 844 passed, 3 documented baseline skips; all 322 JavaScript tests passed; git diff --check passed. Independent review of all 13 changed files found no actionable defects and verified eight additional fake-broker interruption checks with zero submissions. Actual paper TWS execution and rendered browser behavior remain deployment checks. No live broker/model calls, orders, environment changes or user database mutations were made.

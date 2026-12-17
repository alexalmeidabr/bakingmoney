# Paper Trading dashboard redesign

## Requested behavior

Replace verbose technical status paragraphs and the Explicit paper controls panel with a compact account header, status cards, useful actions and notifications. Group execution settings, explain every parameter, offer Manual mode that disables scheduling, and stop five-second browser refreshes while idle. The already-verified paper account should be shown for confirmation rather than typed again.

## Implementation

- Account badge at the top right, five status/value cards, main execution toolbar and separate broker-data/status timestamps. Setup details and technical audit references remain available in collapsed sections. Remove the introductory executor/polling and browser-token paragraphs.
- Browser refresh: every five seconds only during pending orders, active cycles or queued/busy work. An armed idle schedule checks once per minute to detect new work. Paused/idle Manual mode has no recurring refresh; opening the view, returning from hidden, Refresh and commands fetch status. Read failures retry with bounded backoff. Hidden views abort requests and stop timers.
- Status supplies global activity counts independent of history pagination, so pending orders on another page keep live updates active.
- Trading mode supports Manual, Daily and Interval. Saving any settings already pauses execution; saving Manual mode also prevents schedule slots and refuses schedule activation at the engine. One-off execution remains available. Existing daily/interval settings and limits are preserved.
- Settings groups separate mode/timing, trade size/cash and advanced market/first-deployment parameters. Each parameter has a keyboard-operable information button and a plain-language explanation. Unsaved settings disable execution until saved.
- Execute/Enable fetch fresh status and open a named-paper-account confirmation dialog. Cancellation does not post. Approval is bound to the returned account/token and control revision; stale account/state rejects the approval. The API receives the exact configured account and expected_revision, which is checked atomically at service admission as well as by the existing worker revision fence. Origin and browser-token checks remain. No trading mutation is exposed through MCP.
- Success/progress use dismissible toasts; errors persist until dismissed or replaced. Required setup issues remain a short notice beside the controls.

## Verification

Use disposable stores and fake API/broker boundaries. Cover idle and active polling, global activity despite pagination, Manual slot/arming guards, one-off execution, confirmation cancellation and stale account/revision, keyboard help, network deadlines and hidden-tab recovery. Preserve the existing no-retry mutation behavior.

Visually inspect the actual HTML/CSS/JS with fabricated account data in an offline browser fixture. No user database or environment changes, broker calls or orders. The preview is isolated from the real dashboard; do not activate or merge automatically.

Independent review found a missing server-side confirmation revision check: another tab could Stop or save settings while a dialog was open. Regression coverage now checks stale confirmation rejection at the real API/service boundary and includes the original revision in the browser request, even without receiving the other tab's status update.

Explicit Stop and Pause always advance the control revision, including repeated clicks in an already-paused state, so they revoke older dialogs. Other background pauses retain their idempotent behavior.

Final validation: 853 Python tests discovered, 850 passed, 3 documented baseline skips; all 332 JavaScript tests passed; git diff --check passed. Independent review identified the stale-confirmation issue above; server-bound admission and repeated Stop/Pause revocation were reproduced and fixed with regression tests. Native Chrome offline-fixture inspection confirmed the desktop layout, help popover and opening/cancelling the account dialog. Narrow viewport and real TWS execution remain deployment checks. The production dashboard, database and environment were not changed.

Fresh PR review fixes: confirmation remains open during in-flight status polling, with approval visibly disabled until the read settles. Only a subsequent explicit approval submits; no action is retried automatically. The displayed Updated time now records successful status receipt and remains unchanged across failed reads; no successful receipt displays Not updated yet. Three new regression tests were reproduced failing and now pass, covering both Execute and Enable, outage/recovery timestamps and initial failure. Full JavaScript validation: 332 passed. Python and broker code were unchanged by this fix.

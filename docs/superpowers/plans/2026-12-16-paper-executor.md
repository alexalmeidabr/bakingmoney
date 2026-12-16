# Paper executor implementation plan

**Goal:** Automatically follow Linear v2 on the verified paper account and monitor every order, with execution disabled until locally enabled.
**Spec:** docs/paper-execution-design.md (user authorization: implement next PR; configurable evaluation schedule explicitly requested).
**Architecture:** Durable SQLite journal and engine; dedicated IB adapter/client/thread; local dashboard and guarded API.
**Constraints:** No user DB/secrets/broker/model calls in tests. Keep live connection read-only. No automatic activation, no generic MCP trading methods. Fail closed on uncertainty.

## Tasks

1. Journal, policy and scheduler (`paper_execution.py`, tests): write-ahead intents, deduplicated fills, settings, restart pause, process exclusion, configurable slots, whole-share/cash/cap guards. Tests RED before implementation.
2. IB adapter (`paper_broker.py`, tests): implement the exact adapter contract in the spec using existing paper binding, strict real-time prices/contracts, reconciliation, what-if, submit/cancel; no live fallback. Test every broker boundary with fakes.
3. Engine/service integration (`paper_execution.py`, `web_server.py`, `paper_trading_api.py`): reconcile, preview, arm, cycles, one order per step, cancellations and background loop; local token/origin checks; maintenance and restore boundaries.
4. Dashboard (`static/paper_trading.js`, styles, index, tests): schedule/limits, arming and control buttons, snapshots/cycles/orders/fills/events, safe polling and pagination.
5. Full verification, independent review, fixes, setup documentation and new PR. Do not merge or enable.

## Review focus

- Crash after write-ahead intent but before/after socket write never duplicates orders.
- Partial fill then cancel acknowledgement preserves real fills/reservations.
- Stopping, changing settings, reconnecting or restoring never restarts execution silently.
- Manual orders and account mismatches cannot be cancelled by this executor.
- Fresh plan inputs and broker cash, not anticipated proceeds, determine every buy.

## Completion and verification

Implementation tasks 1-4 completed. Independent whole-branch review identified three important defects and a turnover accounting issue; each was reproduced and fixed with regression tests. Final Python discovery: 836 tests, 833 passed, 3 skipped. Two skips explicitly mark unchanged main failures: test_evaluation_archive.ArchiveTests.test_path_escape_and_symlink_are_rejected (Windows privilege 1314) and test_alerts_feature.AlertsUiStructureTests.test_earnings_review_navigation_uses_internal_view_state_without_hash (obsolete PR 91 source assertion). The third is the existing CLI symlink skip. All 318 JavaScript tests pass. No actual broker/model calls or user databases/settings were used. Actual TWS integration/entitlements and rendered browser behavior remain post-deployment checks. New PR publication follows; do not merge or activate automatically.

Fresh PR 93 independent review found two additional Important issues: native completed-order callbacks omit API identity fields, and backup maintenance admission denial was treated as a broker failure. Both reproduced RED and fixed with seven regression tests, including real ib_insync wrapper callbacks, uncertain-fill recovery, explicit identity conflicts, actual ActivityGate export overlap and fail-closed behavior inside admitted work. Full validation above rerun after these changes.

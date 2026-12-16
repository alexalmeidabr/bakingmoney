# Dual IBKR Connections Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Read live and paper accounts concurrently without changing existing live configuration or mixing portfolio caches.

**Architecture:** Add validated profile settings and persistent account bindings. Keep the existing live connection compatibility interface and add a paper worker selected through explicit profile context. Extend portfolio refresh and quote refresh routing; add discovery/status and UI controls.

**Tech Stack:** Python 3.12, SQLite, ib_insync, unittest, Node test runner, vanilla JavaScript.

**Spec:** docs/superpowers/specs/2026-12-16-dual-ib-connections-design.md

## Global Constraints

- Existing IB_PORT=7496 remains unchanged; optional paper port defaults to 7497.
- All new connections use readonly=True; no trading methods are introduced.
- Only disposable databases and mocked IB boundaries in tests.
- Account routing never falls back to another profile.

## Review Focus

- Paper port accidentally points at a live session: reject exact account mismatch without writes.
- A cached real account is absent from both active sessions: preserve its holdings and balances.
- Slow live connection: paper refresh continues on its own worker.
- Empty paper portfolio with $117,000 cash: persist account and summary without clearing other accounts.
- Account changes during an outstanding UI refresh: do not paint another account's holdings.

### Task 1: Profile configuration and identity

**Files:** Create ib_connections.py and test_ib_connections.py; update web_server.py schema/settings.

**Interfaces:** IBProfile, profile_settings(...), validate_accounts(conn, profile, accounts), bind_accounts(conn, profile, accounts).

- [x] Write and run failing tests for default live settings, enabled paper, missing paper identity, duplicate endpoint and immutable bindings.
- [x] Implement profile configuration and additive SQLite migration.
- [x] Verify with `python -m unittest test_ib_connections -q`.

### Task 2: Independent workers, routing and discovery

**Files:** Modify web_server.py; create test_dual_ib_connections.py.

**Interfaces:** run_ib_profile(profile_id, callback), get_ib_connection(), refresh profile/account through existing positions handler; GET /api/ib-connections and POST /api/ib-connections/refresh.

- [x] Write and run failing tests for read-only sessions, distinct worker ownership, empty paper import, offline live, immutable caches, and quote refresh routing.
- [x] Implement per-profile worker/connection state and refresh outcomes; preserve legacy single-profile compatibility.
- [x] Verify new tests plus multi-account, market-data, quote and concurrency suites.

### Task 3: Account status and controls

**Files:** Modify static/portfolio_account_selector.js, static/app.js, static/index.html; extend JS tests; update README.md and .env.example.

**Interfaces:** account connection_profile/environment/status fields, separate Discover / Refresh all control, selection-safe response handling.

- [x] Write and run failing JS tests for environment/status labels and selection-safe refresh behavior.
- [x] Implement controls, statuses and setup instructions including exact paper account ID.
- [x] Run all Python and Node tests, inspect diff and review the whole change.
- [x] Publish the new branch and PR: https://github.com/alexalmeidabr/bakingmoney/pull/92.

## Verification

Independent review findings were reproduced and fixed: paper cannot claim a legacy live cache, switching accounts restores Refresh, and delayed retries remain bound to the original account. Final Python validation: 756 discovered, 753 passed, 3 skipped. Two skips explicitly mark unchanged main failures reproduced independently: test_evaluation_archive.ArchiveTests.test_path_escape_and_symlink_are_rejected (Windows privilege 1314), and test_alerts_feature.AlertsUiStructureTests.test_earnings_review_navigation_uses_internal_view_state_without_hash (obsolete PR91 source assertion). The third is the existing CLI symlink skip. All 302 Node tests pass. No real broker session, credentials or user database was used.

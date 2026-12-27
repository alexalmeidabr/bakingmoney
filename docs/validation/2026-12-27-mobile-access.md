# Secure mobile reader validation — 2026-12-27

Base: `main` at `7d7e05d2c3723f1a9868426ac0e14528b995d82f`.
All development used a separate checkout, disposable databases, synthetic company
records and fresh test-only certificates/passwords. No production database,
normal browser profile, live financial response, broker connection, paid model,
real firewall mutation, deployed server restart or evaluation interruption was
used. The optional gateway was never started on a LAN interface during development.

## Passing checks

| Check | Result |
| --- | --- |
| Focused Python security/startup/status/concurrency/MCP/database/backup suite | 99 tests passed after review corrections |
| Additional action-plan/simulation/submission/manual-execution compatibility modules | 94 tests passed |
| Focused company details, review/graph, News, navigation and portfolio JavaScript suite | 117 tests passed |
| Mocked Windows NetSecurity behavioral tests | Passed |
| Isolated headless Edge viewport test | Passed at 390, 844 and 1440 CSS pixels |
| Python compilation and `git diff --check` | Passed |

The focused Python suite comprises `test_mobile_access`, `test_mobile_backend`, `test_mobile_runtime_image`,
`test_start`, `test_company_news_http`, `test_http_concurrency`,
`test_database_monitoring`, `test_review_runs`, `test_bakingmoney_mcp_server` and
`test_backup_restore`. Security/TLS tests ran under Python 3.14 with the test-only
`cryptography` package. Existing application regression modules also ran under
Python 3.12 with the existing isolated IB dependencies. Runtime uses no new package.

The HTTPS tests cover successful/failed authentication, unauthenticated data
denial, cookie attributes, sign-out, session expiry, credential rotation,
disablement, login throttling, real TLS certificate verification, rejection of
plaintext HTTP, unexpected Host/Origin/source subnet, and absent backend
read-only acknowledgement. Mutation methods, MCP, admin, broker/trading, refresh,
configuration, backup, archive, recovery and jobs are denied even with a valid
session. Encoded paths, traversal, absolute targets, duplicate/unknown query
parameters and method-override headers cannot escape the policy. Credentials
and user headers are not forwarded, and gateway logs contain no request data.

Real application-handler tests verify allowed data reads with SQLite `mode=ro`
and `query_only=ON`, unchanged database file hashes, no initialization of an
absent operations DB, no TWS/model/job boundary calls, writable desktop
connections after the mobile context ends, and exclusion of private mobile
files from an ordinary backup. DPAPI encryption/readback and cleanup of the
temporary private-key load file are exercised with synthetic keys.

Firewall tests mock every networking/mutation cmdlet. They verify inspection and
WhatIf do not change rules, exact Private/subnet/local-address/executable/
interface/TCP-port/edge-traversal filters, refusal of Public/default-allow/broad
overlap/mismatched-subnet/wildcard configurations, and named-rule removal.

The viewport test performs browser form sign-in, checks navigation/read-only
controls, opens actual synthetic company details and the 18-node workflow,
tests native touch scrolling and information dialogs, navigates to portfolio
and News Monitor, checks no position cache is persisted, and records no
uncaught JavaScript exceptions or horizontal page overflow. Edge was used
because Chrome's Crashpad helper cannot start inside this managed executor.
The test uses an isolated profile and trusts only its fresh certificate's SPKI;
it never disables general TLS validation for users.

## Wider suites and unchanged baseline findings

The full JavaScript suite ran 496 tests: 494 passed and two failed. Both failures
also reproduce on unchanged `main` in `test_linear_v2_ui.js`: the Linear formula
walkthrough assertion and its expected asset-version string. They are outside
the mobile change.

The full existing Python suite and unchanged baseline each ran 1,435 tests,
with two failures, 32 errors and four skips. The final change ran in 283.238 s;
baseline ran in 280.484 s. Comparison of all 34 failure/error IDs found identical
sets: no new or resolved IDs. Findings include existing Windows socket/file
cleanup and symlink privilege limitations plus older Alerts UI source assertions.
The additional mobile modules were tested separately (18 tests after review corrections) because their
certificate-generation test dependency is installed in the Python 3.14 test
environment, while the existing isolated IB dependencies target Python 3.12.

## PR #144 review corrections

The Windows setup now probes the selected launcher's actual process image with
`GetModuleFileNameW`, using `-I -S` and a stdlib-only helper. The resulting image
is used both to audit overlapping rules and to create the scoped allow rule.
It does not rely on `sys.executable`, which remains the venv redirector path.
A new regression test creates a real temporary Windows venv, confirms the two
paths differ, runs setup with all NetSecurity cmdlets mocked and verifies both
the allow-rule program and refusal of a broad rule for the underlying image.
The test failed against the reviewed setup and passes after the fix. Both
runtime tests also passed independently under Python 3.12.

The gateway now uses a separate News-story ID pattern matching the existing
publisher's allowed characters and 100-character limit. Dotted IDs are accepted;
review-run IDs retain their existing restrictions. New tests reproduced desktop
200/mobile 403 for `synthetic.disclosure.v2` before the fix, and verify authenticated
HTTPS reads and backend read-only acknowledgements after the fix. Unauthenticated
reads, POSTs, artifact paths, traversal, unknown query keys and oversized/leading-dot
IDs remain denied. The isolated browser fixture also opens the dotted story
through News Monitor with the actual read-only backend.

After both corrections: 99 focused Python tests and 117 focused JavaScript
tests passed. The mobile/runtime subset comprises 18 passing tests. No real
firewall, live database, broker, evaluation or deployed process was changed.

## Deployment acceptance still required

Synthetic validation cannot verify the phone's user CA installation or actual
home Wi-Fi/firewall reachability. After approval and when evaluations are idle,
follow [the setup guide](../mobile-access.md), inspect the installed firewall
filters and verify Android certificate trust, sign-in/sign-out, read-only views
and disable/revoke from the real phone. No certificate warnings should be
bypassed. No deployment, restart, real rule or CA installation was performed by
this PR.

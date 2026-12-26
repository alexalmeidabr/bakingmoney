# Archive transfer and compact status validation — 2026-12-26

Base: `8479717a9278384ad8e4a31669ee2bed10447d6e` (main, PR 137 merged).
Development and tests used isolated temporary databases, archives and servers.
No live BakingMoney records, agents, settings or processes were changed/restarted.

## Focused checks

- Transport/status/MCP regression set: **18 passed**, including binary/CRLF and
  empty originals, full byte readback, receipt corruption, wrong offsets/end
  flags, whole-file corruption, immutable replay/conflict, partial batch receipts,
  envelope bounds, every-entry ownership, compact revision replay/conflict,
  missing-artifact completion rejection and non-mutating compact projections.
- Broader archive/recovery/workflow/preflight/reservations suite: **104 passed**.
- New endpoint/helper tests were run red before implementation, then green.
- Compilation and `git diff --check` passed.
- All ten actual canonical methodology hashes equal the pinned-main files.

Observed synthetic transport counts, with actual loopback archive readback:

| Fixture | Upload requests | Independent byte-readback requests |
| --- | ---: | ---: |
| Twenty small originals fitting one batch | 1 | 1 |
| 6,327,296-byte binary original | 7 | 7 |
| Exact replay of the completed binary original | 1 | 7 |

A synthetic journal with 500 dependency receipts and 100 history messages was
201,468 JSON bytes in full and 2,217 in compact form (98.9% smaller). This is a
mechanical projection example, not a live-company runtime or ChatGPT quota claim.
The originals, separate readbacks and complete analytical requirements remain.

## Full suites and baseline failures

`python -m pytest -q`: **1,324 passed, two skipped, two failed**. The two failures
were reproduced in a detached checkout of the exact base above:

- `test_alerts_feature.py::AlertsUiStructureTests::test_alert_detail_view_elements_exist`
- `test_alerts_feature.py::AlertsUiStructureTests::test_earnings_review_navigation_uses_internal_view_state_without_hash`

Baseline `test_alerts_feature.py`: 156 passed and the same two failures. Existing
warnings concern pytest plugin/collection metadata and a deliberate duplicate-ZIP
fixture. The latest focused run also includes two status projection/discovery
tests; no production code changed after the full-suite run started.

`node --test test_*.js`: **482 passed, two failed**. The unchanged
`test_linear_v2_ui.js` reproduces both failures on pinned main:

- `score walkthrough substitutes saved ranges and shows weighted contributions and the final sum`
- `updated entry page requests new score renderer and styles instead of cached unversioned assets`

No UI assets or Linear/Alerts behavior are changed in this PR.

## Parallel PR 138 compatibility

Applied the complete patch using a three-way merge in a separate checkout at
PR 138 head `39b9cbb4fa41c05620659719477b6e46d3f17dea`. It applies cleanly, including
the overlapping optional capability declaration. Combined-state transport,
MCP/recovery/reservations checks: **65 passed**. The separate legacy-recovery
unit/HTTP tests in that checkout: **14 passed**. These checks cover that pinned
head; recheck if either branch changes.

Existing recovery helpers and all default route responses are unchanged. New
transport/status operations are explicitly opt-in. Opening this PR neither
deploys the change nor switches the active GOOGL workflow. Deployment/tool refresh
instructions are in [archive-transfer-performance.md](../archive-transfer-performance.md).

# Infrastructure recovery validation

Base: main `4a9789f34df387b91c4ae3ae165e8bd9ad42176f` (merged PR147/146).
All repository bytes were verified against the GitHub recursive tree before edits.
Development and tests use an isolated checkout, temporary operations databases,
synthetic receipts, mocked analytical boundaries and loopback HTTP servers.
The live META journal was read only. No live archive bytes, valuation writes,
paid model calls, trading actions or app restarts were used.

## Historical META fixture

`tests/fixtures/meta_executor_interruption_20261228.json` preserves actual journal
events 72–74 from run `5595348d-c226-4039-b9a1-60228698c118`, Base983, observed in
the read-only revision89 snapshot. Revision73 records executor loss after evidence
and three first-pass variable reviews completed, with unknown local draft writes.
Revision74 records reconnection and inspection without re-executing completed
stages. The test replays the *ordering and observations* against synthetic stages
and archive receipts. It does not claim independent revalidation of META's research
or prove a new real recovery. Subsequent live review progress is not a fixture edit.

## Results

- 119 Python regressions passed across infrastructure, journal, measurements,
  continuation, correction, backup/restore, archive recovery/HTTP, reliability API
  and deployment preflight. The final focused infrastructure suite passes 18 tests,
  including an additional independent-process restart check.
- 84 Node tests passed across Work graph, DOM, company polling and News Monitor.
  The new DOM test checks visible dependency disclosure, timestamps, outcomes,
  persistent notices, downtime and the user pause control.
- An additional boundary sweep ran101 tests:86 tests in runtime, compact status,
  execution state, orchestration and correction-recovery suites passed. Two
  other modules contain15 tests and produced11 Windows errors:8 MCP subprocess
  pipe/select errors (`WinError10038`) and3 SQLite temporary-file cleanup errors
  (`WinError32`). The identical11 named errors reproduced on the unchanged,
  independently verified main snapshot. Those tests are not claimed as passing;
  a compatible-platform CI run remains required.
- Windows installer parsed successfully with the PowerShell AST parser. The task
  was **not installed**. OS registration, login/service behavior and reboot need
  deployment verification.
- `git diff --check` passed.

An initial broad Python run had one Windows stdout-decoding failure in an existing
CLI preflight test (CP1252 en dash read as UTF-8). Re-running with `PYTHONUTF8=1`
passed all119. No application encoding change was made.

## Safety coverage

| Case | Isolated evidence | Limit |
| --- | --- | --- |
| Work disconnected, app/MCP healthy | Structured synthetic original error creates one task and preserves completed stages/attempts | Synthetic provider receipt, not authenticated real host evidence |
| Stale heartbeat, analytical blocker, MCP-only outage, approval wait | None is auto-promoted to executor loss | Silent loss needs provider event adapter |
| Reconnection after several checks | Ready observation becomes needs_action, no automatic dispatch | Does not demonstrate reconnection/wake |
| Completed archived work retained | Same identities, originals and attempts; earliest pending Lead unchanged | Final independent analytical acceptance still required |
| Uncertain writes/host acknowledgments | Holds; local exact-event approval cannot bypass explicit host uncertainty | Genuine host reconciliation remains external |
| Both MCP/Work unavailable | Local supervisor works without either HTTP dependency | Requires the persistent DB/machine/disk |
| Scheduler/app process restart | Reconstructed stores and two separate supervisor processes preserve attempts and next check; no catch-up burst | Not an OS reboot test |
| Duplicate schedulers/notices | Concurrent CAS records one check; notices deduplicated and five-check exhaustion persists | No external push/email transport |
| User pause, cancel checks, run cancellation | No due tick while paused/closed; attempts remain | No worker termination inferred |
| Restore and approval boundary | Checks suspend; no save or restore reconciliation | Existing restore procedures remain mandatory |
| Continuation/save safety | Start/reserve/activate/retry/redispatch and bound/unbound Work submissions blocked during hold | Exactly-once automatic continuation is not implemented |
| Runtime | Recorded infrastructure interval excluded once while author state stays preserved | Host CPU time and pre-observation downtime stay unknown |

## External release gate

**Genuine end-to-end unattended recovery: NOT DEMONSTRATED.** No supported original
ChatGPT Work conversation host adapter was exposed. No fake production adapter,
queue, synthetic readiness report or MCP health check is offered as proof.
The required authenticated wake/filesystem/acknowledgment/continuation bridge and
external notification delivery are documented in `docs/infrastructure-recovery.md`.
Keep the PR a draft for the broader automatic-recovery objective until those
dependencies and a real supported-host E2E demonstration are reviewed.

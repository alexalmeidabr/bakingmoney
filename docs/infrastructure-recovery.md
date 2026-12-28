# Durable Work infrastructure recovery

## Feasibility and delivery status, 28 December 2026

This PR supplies durable scheduling and safety boundaries. **Unattended ChatGPT
Work continuation is not implemented or demonstrated.** No supported adapter
accessible here can wake the original Work conversation, attach its actual
executor, prove file read/write access and resume its coordinator exactly once.
A queue, mock, scheduler tick or healthy MCP response is not that demonstration.

| Mechanism investigated | Evidence | Limitation |
| --- | --- | --- |
| BakingMoney MCP | Real META journal readable during historical Work loss | Archive/journal contracts cannot wake a host |
| Accessible tool registry | Current shell tools and ChatGPT task creation/updates | No original-conversation Work wake/resume API; this computer's access proves nothing about META's executor |
| ChatGPT scheduled tasks | Official scheduled work and notifications; eligible paid recurring cadence at most hourly; exact starts may vary; project tasks cannot access uploaded project files | Creation here cannot target META by conversation ID; no verified executor/assignment reconciliation or exactly-once resume contract |
| Codex app-server | Documented thread/resume, turn/start, approvals and agent events | Resumes Codex-owned threads; not a documented importer/resumer for an existing ChatGPT Work conversation |
| Windows Task Scheduler | Persistent Python ticks independent of app/browser/Work | Machine, disk and login/service must remain available; cannot itself resume ChatGPT |

Sources checked: [ChatGPT scheduled tasks](https://help.openai.com/en/articles/10291617-scheduled-tasks-in-chatgpt)
and [Codex App Server](https://developers.openai.com/codex/app-server/).
These are conclusions from accessible supported interfaces, not a claim about
unexposed OpenAI internal capabilities. No live automation, review event, valuation,
trading action, app restart or META modification was performed by this PR.

## Implemented scope

The optional `review_infrastructure_recovery_v1` capability is reported separately
from existing adopted analytical features. No existing journal is migrated.

The existing event tool accepts `infrastructure_pause` with an archived original
Work tool error. `environment_offline` or `exec_server_disconnected`, environment
identity and tool-call identity are required. Stale heartbeat, MCP outage,
analytical findings and approval wait never create a task. Old free-text messages
are not reclassified. Receipt integrity does not authenticate a host or prove
worker termination.

There is **no automatic provider-error callback** in this PR. A still-connected
coordinator can report an actual observed error through MCP; completely silent
coordinator loss needs the missing external host event adapter. If actual error
output lacks required identities, preserve it and report the gap; never invent IDs.

One task is atomically persisted in the same journal/operations database, with
original run/Base/full input map, cutoff pin, checkpoint revision, completed
stages, outstanding invocation states, coordinator activities, blockers,
correction state and committed recovery dispatches. Unaccepted local writes stay
unknown unless inventoried in the observation; preserve that uncertainty in the
reason and original receipt. Completed stages, originals and budgets are untouched.
Subsequent outages retain earlier task history. Existing CAS/exact replay prevents
duplicate tasks and duplicate check commits.

The first check is due after 300 seconds, followed by 600, 1200, 2400 and 3600
second intervals, for five total checks. The external supervisor scans all due
active tasks without a UI list limit. Overlapping ticks commit one check; a missed
deadline gets one check after restart, not a burst of catch-up checks. No schedule
lives solely in the browser or temporary Work executor.

**The production default records `adapter_unavailable`.** It makes no host call,
file probe or repeated MCP health request. Other observation outcomes require
archived original evidence and grant no dispatch authority. Changed checkpoints
or uncertain operations hold for reconciliation; a ready report is
`ready_resume_unsupported`, never `resumed`. After bounded checks, a deduplicated
in-app action notice remains visible. This inbox is not email/push delivery.

User pause/cancel-check controls retain the hold and counters. Resume checks uses
the remaining budget; it cannot reset exhaustion. Closed, cancelled, abandoned,
restored and approval-boundary journals are suspended. No automatic abandonment,
replacement, host cancellation or restore reconciliation occurs.

Work Review shows status, last interruption, next check, attempt count, every
outcome, notices and blocking reason. Its header says **Paused - infrastructure
recovery**, preserving analytical stage states. Recorded infrastructure intervals
are excluded once from execution runtime; downtime is displayed separately.
These are server observations, not reconstructed outage or independent agent CPU
measurements. Stale heartbeats still do not pause runtime. Linked News Monitor
projections carry the same status; historical saved-version views do not acquire
the current review's task.

New starts/reservations/activation, retries, invalidation, recovery/correction
dispatches and Work submissions are held. Existing authors may deliver originals
and complete their ordinary gates; late outputs do not authorize a new assignment.
Acknowledgment reconciliation and archive transfer remain possible. No scheduler
path calls a model, creates an agent, resets counters, completes a stage, saves a
valuation or trades.

## Reporting an interruption

Archive the actual complete original tool-error bytes and independently read them
back. Its structured fields must establish `source: work_tool_error`, a supported
`code`, `environment_id` and `tool_call_id`. This is explicit coordinator intake,
not an authenticated provider receipt standard. Submit through the existing
`record_work_review_event` with a stable event ID and current revision:

```json
{"action":"infrastructure_pause","expected_revision":123,
 "event_id":"stable-original-observation-id",
 "reason":"Observed executor error; describe affected stage and uncertain writes",
 "observation":{"kind":"executor_unavailable","receipt":{
   "path":"original-work-error.json","sha256":"actual-64-character-digest","bytes":1234}}}
```

The placeholders above are documentation, not valid evidence. If actual original
bytes cannot establish the required facts, hold rather than manufacture a receipt.

## Deployment

No live scheduler is installed automatically; start.py is unchanged. After review
and deployment, inspect and run one tick using the deployment's Python and paths:

```powershell
python tools/review_supervisor.py --database C:\deployment\bakingmoney.operations.db --archive-root C:\deployment\Evaluations
```

Missing paths are rejected rather than creating a new operations database. Local
DB access keeps ticks independent of HTTP/MCP availability. Existing backup and
restore preserve journal tasks and the approval table; restored runs retain the
existing restore hold. For Windows, explicitly install the external scheduler:

```powershell
.\tools\install_review_supervisor.ps1 -Python C:\deployment\venv\Scripts\python.exe -Repository C:\deployment -Database C:\deployment\bakingmoney.operations.db -ArchiveRoot C:\deployment\Evaluations
```

The installer refuses to overwrite an existing named task. It registers a
one-minute trigger, ignores overlapping instances, and opens no terminal window.
Its limited interactive-account setup survives app/browser restarts but **requires
the user to stay logged in**. For reboot/logout survival, an operator must provision
an always-on service account/service scheduler with disk access and supervision.
Sleeping/offline PCs do not run it. Do not share SQLite over an arbitrary network
filesystem to create a second-host scheduler.

No new MCP tool refresh is required for additive generic journal events. The new
supporting document can be adopted explicitly for new infrastructure reporting.
The ten canonical files and current META pins are unchanged.

## Manual reconciliation remains explicit

There is no automatic-resume button. A human must reconnect the actual Work host
and independently verify genuine file write/read/readback, original run/Base/pins/
cutoff, lifetime budgets, all archived originals, incomplete local writes and exact
outstanding acknowledgments. An absent host or lost acknowledgment never proves
termination. Reconcile those findings through existing procedures first.

Prepare an exact `infrastructure_resolve` event with current revision, stable event
ID, exact task ID, operator, reason, archived evidence receipts, and explicit
`manual_reconciliation`, `writes_reconciled`, `assignments_reconciled` true fields.
It requires local operator approval of the unchanged exact event:

```powershell
python tools/review_supervisor.py --database C:\deployment\bakingmoney.operations.db --archive-root C:\deployment\Evaluations --run EXISTING_RUN --approve-resolution C:\recovery\exact-event.json
```

The local-only approval stores the event hash with a distinct purpose in the
existing durable approval table. There is no HTTP/MCP self-approval path. JSON and
flags do not verify provenance; the operator must do so independently. Submit the
unchanged event through the normal journal. Original identity, explicit host
uncertainty, completed-stage identity and full archived originals are rechecked.
This clears only the infrastructure hold, dispatches nothing and provides no
analytical acceptance/save approval. Ordinary reading, independent review, budget,
economic and final dry-run gates still apply. Read/reconcile an uncertain response
before any further operation; never resend under a fresh identity.

## Smallest missing bridge and release criteria

Keep this journal and external supervisor. Add one authenticated original Work
conversation host-control integration outside its temporary executor. It must:

1. Provide durable original conversation/environment identity and authenticated
   unavailable/ready events, independently of progress heartbeats.
2. Wake/reconnect that actual executor and return real file challenge write/read/
   readback evidence bound to the run, check and host.
3. Check original pins, baseline/cutoff, budgets, every accepted archived byte,
   incomplete writes and uncertain old dispatches before selecting the earliest
   eligible stage. Preserve all analytical gates.
4. Persist a unique continuation commitment before send, with queryable delivery/
   acknowledgment after a crash. Uncertain delivery must hold, not expire a lease
   and resend. Exactly-once continuation requires host cooperation.
5. Fence user pause/cancel/abandonment and approval boundaries. Recovery must never
   authorize a valuation save or trade.
6. Deliver actionable external notifications with deduplicated receipts if push/
   email is required. An in-app inbox alone does not provide external delivery.

This bridge is **not implemented/configured** here. An existing-chat ChatGPT task
is only a feasibility-pilot candidate if created inside that original conversation
with actual context/access. Test cadence, executor identity, missing project files
and acknowledgment semantics first. A replacement chat/new Codex thread is not the
original recovered conversation.

Before claiming unattended recovery, demonstrate a real outage, scheduled wake,
filesystem verification and same-journal continuation on a supported host, with
authentic archived receipts and no duplicate assignment, plus isolated safety
tests. This PR has no such E2E receipt and must not advertise that capability.

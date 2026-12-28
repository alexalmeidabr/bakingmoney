# Durable original outputs and Work environment recovery

For durable infrastructure scheduling outside the temporary Work executor, see
[infrastructure-recovery.md](infrastructure-recovery.md). It documents the current
missing original-conversation host adapter explicitly. Persisted schedules and
MCP health do not prove unattended host recovery or authorize continuation.

## Explicit abandonment and replacement

When the user explicitly chooses a fresh review, follow
[review-replacement.md](review-replacement.md). This is distinct from recovering
an original invocation: preserve the old journal/outputs and record termination
as unverified, fence late Work publications, then prepare a distinct empty linked
journal in one transaction. Never silently cancel, delete, reset/refund or carry
forward acceptance. The replacement dispatches no worker and grants no save
approval. Missing host-stop proof still blocks same-invocation recovery.


This procedure protects completed work from loss of the external Work workspace.
It does not fix or establish the infrastructure cause of `exec-server transport
disconnected; recovery timed out after 45s`, nor extend its timeout. It reuses the
managed evaluation archive, immutable files and transactional Work review journal.
There is no second archive, scheduler, agent retry loop or valuation submission.

## Evidence from affected runs

Live MCP read-only inspection on 25 December 2026 found:

| Existing run (observed revision) | Observed state | Recovery implication |
| --- | --- | --- |
| `META_20261225_dutch_targeted_983` (45) | Evidence and one full variable bundle archived; challenger/impact main JSON files survived without all source companions and checked handoffs. | Preserved files are not complete bundles. |
| `UBER_20261225_ezcater_targeted_1014` (149) | Scenario C's original five-file bundle accepted; A/B/D interrupted and E pending. Earlier variable recovery retained in history. | Retain C if dependencies remain valid; do not claim five authors completed. |
| `SPCX_20261224_spcx_targeted_1009` (155) | B's four originals plus addendum survived independent readback; coordinator handoff interrupted. A/C reported files but lacked full verified managed handoffs; D had no model and E was not launched. | Resume B's unfinished checks without rerunning its author; missing A/C originals cannot be reconstructed. |
| `NVDA_20261224_spcx_targeted_948` (175) | Earlier variable reassessments interrupted; later recovery retained all five models but reached three unresolved economic challenge findings. | Infrastructure recovery cannot clear the subsequent analytical blocker. |

The original archived blocked reports were retrieved, including NVDA
`NVDA_SpaceX_Formal_Recovery_2026-12-24_v37_ID948_BLOCKED.md` (21127 bytes,
SHA-256 `2f6d7a007e94a0c9f6e5aed31463d66de347e763d495eaf7e25b5fa86490d893`),
SPCX `SPCX_Formal_Recovery_2026-12-24_v19_ID1009_BLOCKED_02.md` (4176 bytes,
`ca0a02f614807ebc08752f5ae4dd690aa2b668a5724642e387fc97da329c07ad`),
UBER `UBER_Formal_Recovery_20261225_v24_ID1014_BLOCKED_rev148.md` (24747 bytes,
`0e47a226eec3f72afbf33952d246191680a2f7a92488d42c3e107ad05d072a87`),
META `META_Dutch_Executor_Blocker_20261225_v31_ID983.json` (1108 bytes,
`6e50c60f89c0a71a7b02f12468f258e9b3aa3bf089eab332daac22092808256e`).
These are observations of evolving records, not production regression fixtures.
No live review, News record, valuation, model, input pin or setting was changed.

## Separate preservation from approval

1. **File preserved:** managed archive registration and independent readback of
   exact original bytes, size and digest. A claimed local path, author message,
   incomplete upload or unregistered orphan is insufficient.
2. **Bundle verified:** all declared originals, companions, source receipts,
   manifests and handoffs match one immutable invocation contract and separate
   GET/hash/size verification. Do this before waiting for other authors.
3. **Analytical gate passed:** all existing complete independent role checks and
   ordinary journal completion succeed. Full reading/research breadth, original
   judgments, evidence/economic gates, one finalized variable set, five actual
   scenario authors, dry run and save approval remain mandatory.

## Register before dispatch, preserve immediately

Use the PR 129 complete-input `dispatch` preparation and full existing output
contracts. Require `review_recovery_v1` alongside the four previously adopted
features in independently declared startup requirements. Also require
`review_reservations_v1`. Reserve the real invocation using `reserve`, register
its output contract, and commit `activate` **before sending analytical work**.
A waiting host receives no analytical assignment. Legacy `start` remains
wire-compatible and conservatively consumes an execution; it must not be used
as a free waiting reservation. A journal start does not prove the host ran.

The contract binds symbol, run, base version, stage, attempt, lease/invocation,
real agent ID, complete role-input hash and original methodology hashes. Archive
all dependencies first: all ten complete method files, full role input, dispatch
plan/report, full existing output-contract references, baseline/source receipts
and explicitly referenced nested dependencies. The server requires the archived
JSON role input's canonical hash to match the invocation and checks declared
canonical methodology pins. It cannot infer missing nested dependencies or whether
the output list fully covers the analytical contract; coordinator review remains.

The managed archive must match the exact run, symbol, baseline and all ten
canonical methodology hashes. The invocation retains its **complete** dependency
map, including contextual hashes such as `research_cutoff` and `news_revision11`.
The legacy binding field named `methodology_hashes` still carries that complete
map; do not filter it to ten keys. Declared full invocation maps must match exactly;
contextual pins present in the archive must also match. Complete dependencies and
full bindings remain independently checked. This authorizes no active pin change.
Use unique flat names (archive limit: 120 characters), fresh destinations for each
generation and actual original hashes. Outputs are owned across current and
historical invocations. Declare **all** originals, companions, source receipts,
manifests and checked handoffs; never shorten the list to make a handoff pass.
Kinds: `output`, `companion`, `source_receipt`, `manifest`, `handoff`; an output
and a handoff are required. Additional unexpected findings must also be preserved.

Archive-plan JSON structure (replace every placeholder; include all dependencies
and outputs, not only the illustrative entries):

```json
{
  "version":"review_archive_plan_v1",
  "binding":{"run_id":"existing_run","symbol":"TICKER","base_version_id":123,
    "stage":"scenario_a","attempt":1,"lease_id":"actual-lease","agent_id":"actual-host-id",
    "input_hash":"actual-complete-input-digest","methodology_hashes":{"all ten files":"actual digests"}},
  "dependencies":[{"path":"scenario-input.json","sha256":"actual digest","bytes":123}],
  "outputs":[{"path":"scenario_a.json","kind":"output"},
    {"path":"scenario_a_financials.json","kind":"companion"},
    {"path":"source-receipts.json","kind":"source_receipt"},
    {"path":"scenario_a_handoff.json","kind":"handoff"}],
  "roles":{"scenario_a.json":"scenarios"}
}
```

Optional `roles` preserves intended archive component roles. Unspecified new files
use `other`, bundle manifests use `audit`; existing exact files retain their
immutable role. Receipt arrays remain `{path, sha256, bytes}`. For follow-up or
economic-challenger activities add `activity_id` to the binding, use that actual
ID as `lease_id`, and `attempt: 1`; historical retirement applies.
`review_recovery.binding()` builds this identity.

```powershell
python tools/review_recovery.py register --root C:\run --plan C:\run\archive-plan-a.json
python tools/review_recovery.py preserve --root C:\run --plan C:\run\archive-plan-a.json --files C:\run\finished-original-receipts.json
```

`--files` is an array of exact original receipts. The writer reads, uploads and
separately retrieves each original **before** proceeding to the next. Call with
an atomically finished subset immediately, then with the complete originals and
additional findings when the author finishes; never wait for the group. Workers
should preserve before reporting completion whenever they have archive access;
the coordinator promptly handles any remaining handoff.

Subset calls return `files_preserved`. Only the complete list produces a
content-addressed `bundle-<sha256>.json` in the same archive and an `output_bundle`
journal checkpoint. The manifest contains the entire binding, contract and every
supplied original receipt. Separate GETs check actual bytes independently from
upload acknowledgements; the server rereads dependencies and bundle files before
transactional checkpointing. Registered stages/activities cannot complete without
the bundle and every original output reference. Role validation/analytical approval
remain separate. Corrections use author-owned new generations and existing
invalidation rules, never rewritten originals or balancing assumptions.

HTTP is loopback-only. When unavailable from Work, issue equivalent existing
upload/read and journal operations through MCP. `output_contract` takes stage,
lease ID, optional activity ID, `dependencies`, `outputs`, event ID and revision;
`output_bundle` takes the manifest receipt. Transfer all chunks and independently
verify returned bytes. If neither route can transfer them, stop and record the
missing files. Administrative claims cannot recover inaccessible originals.

Every new original-output or bundle-manifest upload chunk must also include
`output_binding` containing the **complete exact binding object** from that
invocation's registered contract (including activity ID when applicable), alongside
the existing path, SHA-256, total bytes, offset, base64 content and archive role.
The matching helper supplies this automatically. For manual MCP, pass the same
field in `upload_evaluation_file.json_body`; never substitute a shortened binding
or a newer attempt. Dependency/legacy uploads remain unbound; exact registered
file replay retains its immutable identity and role. Pull the matching helper and
restart the matching app/MCP together.

The helper checks all supplied output names, including unexpected additional
files, before uploading any of the set. The server independently checks ownership
before each new chunk. Contract commits and archive publication share the existing
archive lock before SQLite, so a new claim cannot slip between checking ownership
and publishing bytes. A late conflicting claim aborts the upload without occupying
the other invocation's immutable destination.

## Deterministic fresh-session recovery

1. Stop further dispatch/retry. If MCP survives, block/fail the exact invocation
   with `failure_kind: infrastructure_interruption` and the real transport error.
   Preserve the last verified checkpoint. Never claim worker cancellation without
   confirmation. Coordinator observations use server time; host/tool times need
   archived receipts; unknown host/queue/read durations remain unknown.
2. Read `GET /api/review-runs/{run_id}/recovery` (MCP
   `get_work_review_recovery`). It checks archive bytes/bindings and reports each
   stage/activity's output state, analytical status, last progress, classified
   failure, preserved/missing/invalid files, dependencies and next action.
   Historical attempts remain historical. Legacy contracts are `untracked`, never
   inferred complete or silently migrated.
3. Prove actual fresh Work read/write access. Recheck live base/version, adopted
   original methods/features, evidence freshness and dependencies under the full
   methodology. Hash equality is not a continued-validity approval. Changed
   evidence/context/inputs require explicit invalidation at the earliest affected
   dependency, retaining all original generations and pins.
4. Retrieve originals into a fresh private directory:

   ```powershell
   python tools/review_recovery.py restore --run existing_run --stage scenario_a --root C:\fresh-run
   ```

   Add `--activity actual-id` for an activity. It fetches the complete manifest,
   originals/dependencies, checks bytes, publishes without replacement, then
   rechecks invocation pins. Identical restore is safe; conflicting destination
   bytes abort. No dispatch, stage completion or reconstruction occurs.
5. After confirmed old-worker stop and independent retrieval, record
   `action: recover_output`, current revision, stage/lease and optional activity ID,
   `worker_stopped: true` and a reason. It resumes only unfinished validation on
   the same invocation without consuming another author attempt. It cannot clear
   analytical failure, complete a gate or authorize a save. Completed still-valid
   gates remain completed. Duplicate calls cannot start another author. Existing
   bounded retries apply to truly missing/invalid work.

   If infrastructure failure was recorded after originals transferred but before
   the bundle checkpoint committed, reconcile `output_bundle` on that same failed
   invocation first. All original file, manifest, input and ownership checks still
   apply. This administrative checkpoint preserves failed status, classification,
   author/attempt and timestamps; only the separate explicit recovery event can
   resume validation. Analytical failures cannot use this exception.
6. Preserve five actual scenario authors and every remaining gate. If a save was
   uncertain, reconcile its submission hash/saved-version readback using existing
   replay protection. Recovery never submits a valuation or creates a new version.

## Waiting reservations and bounded execution

### Untracked legacy originals: validation-only reconciliation

This separate path applies only to tracked author invocations whose **original
frozen dispatch predates** `review_recovery_v1`/`review_reservations_v1`. They have
an original lease/author/input hash, are explicitly blocked/failed, and have no
reservation, durable output contract or output bundle. Modern invocations cannot
skip contract registration and later claim this exception. Analytical failures,
changed inputs, incomplete prior gates and restored-run holds remain blocked.

This is not retrospective registration of a pre-dispatch contract. A new
`review_legacy_output_v1` manifest inventories existing exact originals and a
current checked structural handoff. Its separately named journal checkpoint
preserves the full prior invocation state and old failure/timing records. It
never creates an author, changes its lease/attempt/agent/input/methodology pins,
refunds an execution, sets a financial decision or completes a role. No missing
original or host evidence may be reconstructed.

1. Recheck the live baseline, original run pins, current deployment readiness and
   source freshness without repinning historical work. Capabilities must expose
   `legacy_output_recovery_version: review_legacy_output_v1` alongside the six
   existing features. Retrieve the exact original dispatch report, its original
   plan if recorded, all complete dependencies, every original/companion and
   additional finding. Generate a **newly dated coordinator handoff** using the
   ordinary `handoff` helper. Its historical feature check is read-only and does
   not authorize new dispatch. Keep original generations and acceptance separate.
2. Obtain the genuine original host-controller terminal receipt independently.
   It must contain `receipt_source: host_controller`, the full exact invocation
   `binding`, matching `host_agent_id`, stable nonempty `host_event_id`, and
   `state: stopped` or `completed`. `not_found`, `unknown`, a coordinator narrative
   or an absence of output is insufficient. A never-activated declaration
   contradicts this executed-output path. If the controller cannot supply genuine
   bound evidence, **hold**. Normal fresh reserve/contract/activate does not
   require this exceptional recovery evidence at startup.
3. Inventory and archive the complete explicit preservation plan:

   ```json
   {
     "version":"review_legacy_archive_plan_v1",
     "binding":{"run_id":"existing_run","symbol":"TICKER","base_version_id":123,
       "stage":"variable_challenger","attempt":1,"lease_id":"original-lease",
       "agent_id":"original-host","input_hash":"original-canonical-hash",
       "methodology_hashes":{"complete original dependency map":"original digest"}},
     "dispatch":{"path":"original-dispatch.json","sha256":"actual digest","bytes":123},
     "dependencies":[{"path":"every-complete-original-dependency","sha256":"actual digest","bytes":123}],
     "files":[{"path":"original.json","sha256":"actual digest","bytes":123},
       {"path":"current-checked-handoff.json","sha256":"actual digest","bytes":123}],
     "handoff":{"path":"current-checked-handoff.json","sha256":"actual digest","bytes":123},
     "host_receipt":{"path":"original-host-terminal.json","sha256":"actual digest","bytes":123}
   }
   ```

   Replace every placeholder and include **all** originals, companions, source
   receipts, manifests, errata and unexpected findings. `dependencies` includes
   all ten original canonical files, complete role input, exact original dispatch,
   every file in its inventory and its original plan if recorded. The handoff
   lists exactly every original in `files` except itself. If a CLI handoff records
   a `plan_file`, preserve that exact plan in `dependencies` too. A handoff is an
   administrative coordinator artifact, never a recovered author original.

   ```powershell
   python tools/review_recovery.py legacy-manifest --root C:\recovery --plan C:\recovery\legacy-plan.json
   ```

   The helper uploads and independently retrieves each original before proceeding
   to the next, writes a content-addressed `legacy-validation-<sha>.json`, and
   checks unchanged invocation pins again. It creates no journal contract, stage
   transition or local approval. An interrupted or uncertain operation is read
   and reconciled, never automatically repeated with a new event identity.
4. Prepare the exact event with `action: recover_legacy_output`, current
   `expected_revision`, stable `event_id`, original `stage`/`lease_id`, returned
   manifest receipt, `worker_stopped: true`, recoverable `failure_kind` and a
   substantive `reason`. An identified local BakingMoney administrator must
   independently verify the host evidence's origin and that it proves terminal
   state for that invocation. Schema/checksum checks do not prove provenance.

   ```powershell
   python tools/review_recovery.py approve-legacy --database C:\deployment\bakingmoney.operations.db --archive-root C:\deployment\Evaluations --operator actual-verifier --run existing_run --stage variable_challenger --event C:\recovery\exact-event.json
   ```

   Use actual configured paths. This command is local-only; there is no HTTP/MCP
   approval action. It checks every archived dependency and output, reruns the
   full structural handoff from those bytes, verifies the host receipt binding
   and records an immutable purpose-tagged approval in the existing operations
   database. It shares the existing archive-lock/SQLite transaction order.
   Approval cannot approve itself from uploaded JSON and cannot release/refund a
   waiting reservation. Backups preserve the approval and existing restore hold.
5. Submit the unchanged exact event through the existing journal tool or:

   ```powershell
   python tools/review_recovery.py recover-legacy --run existing_run --event C:\recovery\exact-event.json
   ```

   The server independently rechecks original bytes, full input/role/lease/map,
   local approval, handoff and still-completed predecessor gates. It records
   `legacy_output_recovery`, preserves `prior_state`, and resumes **validation
   only** on the same invocation without consuming/refunding an execution. Exact
   event replay is idempotent. No host is dispatched and no historical reading
   or duration is reconstructed. The normal named recovery GET reports
   `legacy_originals_verified` / `resume_validation_only`; `restore` can retrieve
   these originals into a fresh private directory without overwriting files.
   If validation itself is interrupted again, reconcile any restored-run hold
   first, then use a new explicit recovery event with the current revision and
   the **same immutable manifest**. All byte/approval/stop checks run again;
   append-only validation-resumption records preserve the first checkpoint and
   original prior state. Neither replay nor another interruption dispatches an
   author or grants execution credit.
6. Complete the ordinary substantive role/evidence checks separately. A later
   `complete` event must retain every original/companion, checked handoff and the
   legacy manifest. Missing/corrupt bytes block completion again. All source,
   independence, financial, five-author, economic, dry-run and approval gates
   remain mandatory. New material evidence requires explicit eligible affected
   reassessment under the unchanged budget and normal reserve/activate protocol.

No deployment or test of this code reconciles a live META/other-company review.
The existing source judgments and any separate challenge intake retain their
own scope. In particular, a real recovery remains held when genuine terminal host
evidence is unavailable, even after its research files have been recovered.

For tracked analytical author stages, record `reserve` with a stable `event_id`,
current `expected_revision`, real waiting `agent_id` and complete `input_hash`.
Dependencies must already be complete. The returned `attempt` is an immutable,
monotonic invocation ordinal, not a refunded or reset counter. `execution_attempts`
is the consumed analytical budget (limit two). Reservation alone consumes none.
Register the entire immutable contract using the returned lease and full binding.
Then record `activate` with that lease and a stable `activation_id` before giving
the host its analytical assignment. Activation commits one execution even when
the dispatch acknowledgment is lost. Reserved hosts cannot publish analytical
outputs. Activities retain their existing conservative protocol; these new
reservation actions do not apply to activities or system/coordinator stages.

Use `tools/review_recovery.py reserve|activate|cancel-reservation|reconcile-reservation
--run ID --event exact-event.json`. The same events work through the existing
`record_work_review_event` MCP tool. Keep the original event bytes, event ID and
revision when reconciling a lost acknowledgment. Exact replay is idempotent;
different content under the same ID conflicts. A committed activation does not
authorize sending the assignment twice. Query/reconcile the host by its recorded
identity and activation ID; if delivery remains uncertain, **hold**, never repeat
automatically. These operations dispatch and cancel no host themselves.

Release requires positive evidence of never-activation and terminal host stop:

1. Retrieve the genuine original host-controller receipt independently. It must
   identify the exact full invocation binding, host agent, terminal `state: stopped`,
   `activation_state: never_activated`, stable `host_event_id` and
   `receipt_source: host_controller`. Archive the original bytes. If the available
   controller format cannot supply these facts, stop; do not manufacture a receipt
   or replace it with a coordinator's recollection.
2. Archive a `review_reservation_stop_v1` wrapper containing the exact `binding`,
   `host_stopped: true`, `activation_state: never_activated` and `host_receipt`
   (`path`, `sha256`, `bytes`). Read both originals back independently.
3. An identified **local BakingMoney administrator** must independently establish
   that the host receipt is genuine and proves waiting-only termination. JSON
   schema/hash checks prove integrity, not host provenance. Run locally against
   the existing deployment's operations database and managed archive:

   ```powershell
   python tools/review_recovery.py approve-stop --database C:\deployment\bakingmoney.operations.db --archive-root C:\deployment\evaluation-archive --operator actual-verifier --run ID --stage scenario_a --event release-event.json
   ```

   Use the actual configured paths, not these examples. The event contains the
   wrapper `proof` receipt, `worker_stopped: true` and a substantive `reason`.
   Local approval is immutable in `work_review_stop_approvals` inside the existing
   operations database, with binding, evidence, verifier, reason and server time.
   There is no HTTP/MCP approval action. Ordinary archive uploads cannot approve
   themselves. This is a human verification trust boundary, not cryptographic
   host attestation; unavailable or ambiguous original host evidence remains blocked.
4. Submit `cancel_reservation` for a modern waiting reservation, or
   `reconcile_reservation` for a legacy waiting-only `start`, with exact current
   revision, stable event ID, stage, lease, proof, reason and `worker_stopped: true`.
   The server rechecks bytes, binding and local approval. Activation commitments,
   analytical failures, output artifacts/bundles, archived contracted outputs,
   execution/dispatch measurements and substantive legacy progress reject release.
   Existing modern reservations are never refunded after activation. Legacy
   reconciliation reclassifies only that proven waiting invocation; all earlier
   starts remain conservatively consumed. A second reconciliation cannot refund
   it again. The complete original state, failures, timestamps, author/lease and
   attempt remain in history, alongside an explicit disposition and local approval.

Do not use retry or invalidation to bypass a waiting reservation. Invalidation,
including genuine input changes, retains consumed executions; a changed dependency
does not grant a third execution. Waiting reservations must first be explicitly
reconciled. Existing completed, still-valid stages are untouched by release.
Marking a committed activation `failed` does not confirm that its host stopped.
Explicitly confirm terminal host stop (`worker_stopped: true`) before retry or
narrow/global invalidation of failed or blocked committed work. Keep uncertain
dispatches held. A terminal challenge decision (`no_change` or `supplement_only`)
requires all waiting reservations to be reconciled first, including reservations
marked blocked or failed; otherwise closing the journal would strand their leases.
Approval, activation and recovery use the existing SQLite transactions and journal
CAS/replay rules. On an interrupted transaction, inspect current state and replay
the exact original request; there is no retry loop or automatic dispatch.

### UBER pilot observation, 25 December 2026

Read-only inspection used Work `UBER_20261225_ezcater_targeted_1014` revision 156,
News `uber-ezcater-closing-options-20261216` revision 26, valuation v24 / ID1014.
The archive's ten canonical hashes matched the run's ten plus `research_cutoff`
and `news_revision11`. Whole-map comparison incorrectly rejected registration.
Scenario A's second legacy start reserved `/root/uber_pr131_a`, lease
`d42737aa-a9e5-4a75-9eca-1ed047c16fe0`; its contract was rejected and it was blocked.
The archived blocker JSON (6382 bytes, SHA-256
`44722c7d11842617d5aab227b76ce38c96f40197995cb9a0defe82a69ff728b8`)
reports zero activated authors and stopped waiting workers. These are coordinator
statements, not the original independently verifiable bound host-control receipt.
No such original was located in the available managed records. Thus the corrective
code enables safe reconciliation **if genuine evidence is supplied**, but does not
establish this live reservation's eligibility. Do not release it from absence of
outputs alone. No live run, News record, input pin or valuation was changed here.
Scenario C's five exact originals remain retained; no retrospective contract or
analytical rerun is needed or authorized for its still-valid accepted work.

## Failure classes and display

`infrastructure_interruption`, `missing_artifacts`, `analytical_validation` and
`stall` are distinct declarations. Elapsed time and last progress are recorded
when blocked; a timeout alone proves neither an actual stall nor cancellation.
Declaring a stall before the no-progress threshold is rejected. Historical
unclassified events remain unclassified.

Work Review shows failure, elapsed time, last confirmed progress and recorded
bundle checkpoint. **Check durable recovery** shows fresh integrity, missing and
invalid files and next action. News Monitor reads failures from explicitly linked
journals without rewriting publisher decisions or historical News revisions.
News details link to the same full inventory. Stored checkpoint timestamps mean
prior verification; normal polling never hashes all model/source bytes. Linked
execution is separate from historical publisher content.

Historical inspectors show recorded checkpoints without requesting the current
attempt's recovery inventory. A current inspector accepts a response only when
its full binding still matches the inspected invocation; a superseding lease or
input/method change requires refreshing the graph.

## Safety, overhead, rollout and limitations

Contracts/checkpoints are immutable per invocation; journal changes use existing
revision compare-and-swap and exact event replay. Files/chunks retain immutable
names and exact replay; interruption can reconcile identical chunks or orphaned
final files when original bytes are available. No operation automatically retries.
Read/reconcile uncertain results before an explicit repeat. No external worker is
automatically launched or cancelled. Restored journals retain `reconcile_restore`.

Added cost: one contract and bundle checkpoint per invocation, a small manifest
of receipts, separate byte readbacks and SHA-256 checks. Shared dependencies are
physically stored once per existing run/name. Full files are retained, never
summarized. Existing 1 MiB chunks, 256 MiB/file and backup-size limits apply;
archive GETs integrity-check a full file before returning a chunk, so large files
incur repeated reads. Synthetic measurements belong in the PR validation report;
they do not establish end-to-end speed or analytical quality.

No software can preserve bytes never transferred off a lost host. Inaccessible
originals remain missing; no retrospective contracts/measurements are invented
for affected runs. The app/archive disk must survive or be restored using existing
verified backups. The coordinator must enumerate full dependencies/companions,
inspect unexpected findings and keep every independent analytical gate.

Rollout: pull code/helper, restart the app and MCP bridge, refresh tools for the
new named GET; add this supporting source and updated preparation instructions to
the Project and require `review_recovery_v1` for new adoption. The ten canonical
analytical methodology files are unchanged. Existing reviews retain original pins;
adopt contracts explicitly at a new invocation boundary after compatibility and
dependency checks, never by relabeling historical individual files as bundles.

## Optional explicit blocker continuation

[review-continuation.md](review-continuation.md) defines a separately adopted,
archived operational supplement for typed blockers and bounded material evidence
amendments. Its recorded allowances preserve consumed executions and originals;
ordinary retry/invalidation and journals without that adoption retain the rules
above. Adoption changes no canonical methodology or economic contract. Its
optional recovery helper requires a real trusted host adapter; planning/status
alone cannot resume a stopped ChatGPT conversation or satisfy analytical gates.


### Combined continuation and administrative abandonment

Ordinary cancellation/retry/invalidation/amendment cannot retire an uncertain
committed recovery dispatch. Explicit user-authorized administrative abandonment
is separately fenced: it preserves that dispatch, all original outputs, attempts
and historical pins, and worker termination remains unverified. Abandoned
journals reject all new events, including acknowledgements, and recovery GET
retains integrity inventories with `historical_only` next actions. No host-stop
proof, budget refund or analytical acceptance is inferred.

Actual committed Work versions/external sets hold both amendment and replacement
until save/readback reconciliation, even when the journal save receipt is missing.
The shared check and Work submission use archive-lock then operations-writer order.
Discover all current features (seven in combined deployment); continuation requires
explicit adoption, while dated historical feature/source contracts stay unchanged.

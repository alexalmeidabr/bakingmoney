# Phase 1 supervised Work reviews

New isolated full work requires [fresh_review_v1](fresh-review.md) at creation,
separate full_intent, a fresh specification and independent policy readback.
Use the isolated context declaration for each assignment. Keep all five
authors, the actual context receipt, a single audit, the adjudicated seal and
exhaustive lineage. The exact local proposal binds the seal and mapping.
Preserve existing journals and separate targeted and scenario-only workflows.

BakingMoney prepares and tracks work. ChatGPT Work still performs the research,
independent reviews, lead adjudication, five forecasts and economic challenge.
This path makes no direct OpenAI API requests. It has no scheduler that can
wake a disconnected chat. A trusted host or the user must resume Work.

## Replacing an unfinished review

Follow [review-replacement.md](review-replacement.md) only with explicit
authorization to abandon the old journal and prepare a new supervised
read-only one. Require `work_supervisor.read_only_replacement = true` in
addition to the matching supervisor and replacement versions. Use
`replace_work_review_run` with `replacement.supervised = true` and
`replacement.save_required = false`. Verify the linked journal and continue
the startup checks on that ID. Do not call create again. Preparation alone
does not authorize dispatch. The old review keeps its original mode and pins.

## Start a new run

1. Deploy the application and bridge together. Verify the capability response
   includes `work_supervisor.version = work_supervisor_v1`. Run the usual
   startup and source checks. Keep every analytical reading obligation.
2. Use `create_work_review_run` with the usual full request, ten deployed
   document hashes and any contextual dependencies. Add `supervised: true`
   **only for a new run**. Use `save_required: false` for pilots and challenges.
   Use an archive-compatible symbol and run ID. Both must start with a
   letter or digit and avoid reserved Windows device names.
   Leave the option out for the existing workflow. Existing pins, journals and
   valuations are unchanged. This first version covers full new-version
   proposals. Scenario-only overlays use the existing workflow.
3. Create the normal managed evaluation archive with the same symbol, run ID,
   latest Base and canonical hashes. Use a distinct ID even on systems with
   case-sensitive filenames. The server checks existing archive metadata
   before opening a supervised journal and checks the journal before
   creating a new archive. If mandatory documents already exist, the server
   checks their spelling, receipts and actual contents before opening the
   journal. An incompatible manifest cannot be overwritten. A supervised
   run ID stays reserved for that company even after closure. Choose a
   distinct, archive-compatible ID for any replacement.
   Follow the separate explicit adoption
   procedures for continuation, evidence correction and economic review v2.
   The server records separate `supporting_hashes` for the deployed
   `work-review-preflight.md`, `agentic-review-provenance.md` and
   `economic-review.md`. These checks accept LF and CRLF line endings.
   The original archive receipts still bind the exact bytes. Older supervised
   journals without those pins use the deployed supporting documents for
   validation. This leaves the ten canonical hashes and existing records intact.
   No policy is implicitly adopted. An active supervised run requires bound
   Work submissions. A completed supervised run also fences unbound submissions
   targeting its Base. Start a distinct authorized review for new work.
4. Read `supervision` on the existing full, compact or recovery response.
   The queue is recomputed from one journal revision. Eligible independent
   stages may run concurrently subject to actual host capacity. Reserve them
   one at a time against fresh revisions. Each group shares the same frozen
   role input. Keep independent agents isolated from peer answers. An activated
   author cannot switch to a different role in the same independent group on
   a later attempt. This includes switching between research and verification.
   A reservation released before activation does not count as an execution.

New challenges, news and company updates require the [targeted review policy](targeted-review.md).
Adopt it before dispatch. Preserve the intake and the later verified comparison
as separate decisions. The queue holds A–E until a final verified edit remains.
Use the decision ID for context and preview, and verify the actual aggregate
before the economic audit. Finish a no-change outcome in the same journal.
No targeted journal can save or become a full review by replacement.

An existing supervised v1 challenge without targeted admission records its disposition once. Before accepting it,
the server verifies the current Base and the archive's run and methodology
pins, checks for a committed save and reads the three reviewers' archived
outputs and the disposition artifacts again. Each reviewer must record a
separate nonblank report. Renaming a copy or reformatting an identical JSON
object or array does not establish a separate review. Reviewers may agree on
the disposition. Retain each original assessment and its reasoning.
Contracted reports must be declared outputs. A copy of the common input,
an incoming handoff or a contracted dependency cannot serve as the reviewer's
report. Archive a nonblank disposition document as well. Blank text and
empty JSON records do not count as evidence for either requirement.
Copies of the pinned methodology, supporting contracts or adopted policies
also cannot serve as a review or disposition.
A recorded handoff from another selected reviewer or a dependency containing
a peer answer invalidates the first pass. For contracted reviewers, the server
also reads the complete bundle manifest and original dependencies. Reviewers
recorded before a stage is assigned retain their activity ID and a null stage
in the binding. Use that ID for both `activity_id` and `lease_id`.
An active infrastructure hold prevents a decision. Resolve outstanding
analytical findings before closing with `no_change` or `supplement_only`.
Replay the original event
ID and unchanged payload if the response was lost. After `re_evaluate`, keep
the review open through the validated dry run. A second disposition cannot
close an unfinished re-evaluation.

## Prepare and preserve

Run these commands from the BakingMoney checkout on the server computer.
The helper uses the local BakingMoney HTTP origin. Set `--api` for a different
loopback port. Work with only MCP can use the existing archive and journal
tools with equivalent explicit receipts.

```powershell
python tools/review_control.py plan RUN_ID
python tools/review_control.py transfer RUN_ID --root RUN_FOLDER --file prepare.json
python tools/review_control.py transfer RUN_ID --root RUN_FOLDER --file checkpoint.json
```

All files in one transfer use distinct portable filenames directly inside the
run folder. Match the exact spelling and case of every reserved output.
The archive reserves `manifest.json` and `evaluation-index.json` in all
letter cases. Keep the filenames of all ten methodology files and every
role contract available for their original documents, even before upload.
Use separate filenames for reports, outputs and attachments.
Each local transfer needs a slot for its generated report
within the 500-file limit. Count adopted policies, amendments and economic
contract files in the dependency limit. Identical pins count once.
Plan at most 499 outputs including companions.
The restore helper checks the 500-file dependency and output limits
separately and rejects name collisions across both groups and the manifest.
Use a fresh name for each generation. Supply real receipts with
exact `path`, `sha256` and `bytes`. Never reconstruct missing originals.

- Both transfer specifications contain `run_id`, `stage`, `action`, a stable
  `event_id`, integer `expected_revision` and a new `report` filename.
- For `prepare_assignment`, supply a real waiting `agent_id`, the complete
  `review_dispatch_v1` object as `dispatch`, an explicit `additional` array
  of other pinned role dependencies and a `kinds` map from each planned
  filename to its archive contract kind. Include at least an output and a
  handoff. Plan every mandatory companion. The helper validates the files,
  checks output kinds, exact archive spelling, JSON dependencies, pinned input
  hashes and peer assignments before uploading. It compares dependencies with
  peer originals in memory on the coordinator computer. Keep those originals
  out of each author's folder. After that check, the helper downloads any
  missing adopted dependencies and refuses to overwrite differing local bytes.
  Reserve methodology and role contract filenames for those exact documents,
  including when supplying additional files for a different role.
  The helper generates the dispatch report,
  transfers the originals and checks a separate download. The server repeats
  the peer check under lock, verifies the role input and expands common
  and adopted dependencies, then commits the reservation and output contract
  in one journal revision. Direct journal callers supply `role_input`, full
  `dependencies` including the named role contract and `outputs` with path
  and kind. Role inputs require a JSON filename. The extension is
  case-insensitive, but every receipt must use the original spelling.
  Preserve the returned contract and dispatch report receipt.
- Check the complete package, real agent readiness and mandatory reading
  instructions. Commit the existing `activate` event once with the exact
  lease and unique activation ID before sending analytical work through
  Work. An activation consumes a slot. It does not prove host delivery.
- Preserve finished originals promptly with the bound transfer tool even
  when a companion is outstanding. For `checkpoint_assignment`, supply the
  exact contract `binding` and a `handoff` object with version
  `review_handoff_v1`, the dispatch receipt in `dispatch` and all producer
  receipts in `outputs`. The helper rechecks the original report, preserves
  the files with their binding and reads back the server-generated bundle.
  The helper checks the dispatch receipt recorded at preparation, the role
  input, every local dependency and all contracted producer outputs before it
  writes the audit report. Older assignments without a separate dispatch pin
  still require the plan's files to match the contract.
  Direct events take the exact `lease_id` and `files`. A bundle cannot pass an
  analytical gate. Use the existing independent validation and `complete`
  events with every original, including the handoff report.
- Retain the original evidence agent output objects, full reviewer objects,
  and each scenario author's separate raw response and economic model as JSON.
  Both first-pass researchers need the same JSON object containing exactly
  `symbol`, `as_of` (YYYY-MM-DD) and a nonempty `source_manifest` with unique
  source IDs. Supply the complete source metadata required by evidence preflight,
  including document identity, URL, publication and check dates, status and,
  for accessible sources, the source type and boolean primary designation.
  The helper and server check these fields before research and require the
  full Core Evidence Pack schema before verification, even when a missing
  section would leave no unmatched claims.
  Use the pinned company symbol. Keep additional instructions and
  supporting documents in the assignment dependencies. At reservation and
  activation, the verifier's research input and both first-pass outputs must
  match the original assignments. When an author record repeats findings,
  draft evidence, claims or audit coverage outside its output, both copies
  must agree. Flat and nested evidence reports may omit optional identity
  fields. If present, `role`, author `run_id`, `input_hash` and `binding`
  must agree with the assignment. The review ID belongs in `binding.run_id`.
  An explicit first-pass attestation must be true.
  Preserve the original source metadata in
  the final manifest, including the boolean primary-source designation.
  The three variable
  reviewers must receive the score-blind packet for the pinned company and
  version, with the saved predecessor IDs, texts, types and categories and
  the same evidence pack as the verifier and successful evidence preflight.
  The common scenario input includes `core_evidence_pack`, `key_variables`,
  `removed_variables` and `base_case`. If supplied, `symbol`, `base_version_id`
  and `work_review_run_id` must match the journal exactly. Use integers for
  predecessor IDs, including removals. A singular ID must agree with the
  sole ID in the predecessor list. Before reserving each scenario author
  and again at activation, the supervisor checks these inputs against the
  archived evidence preflight, blind review Base, variable packet and lead
  decision. It compares the blind predecessor list with the saved rows again
  in case they changed under the same version ID. It checks each original
  variable review against its assignment and requires a complete score-blind
  review for every predecessor. It reruns the variable preflight with those
  IDs and compares any recorded methodology, issues and support preview with
  the result. Short and long names for the same claim or direction must agree
  when both are present. The unresolved issue count
  must be an integer. A mismatch stops the assignment before it uses an
  execution. Before variable and scenario work, the server reads the original
  verifier report and checks that every claim is supported. An explicit
  verifier input hash must match the current assignment, including inside
  a nested report or correction request. A standalone
  preflight receipt must match the source manifest hash, pack, agents and
  counts of sources, claims and findings. The lead must disclose at least as
  many gaps as the auditor identified across distinct coverage topics.
  Keep the assembler's claim ledger tied to the original draft. Each entry
  needs the draft wording, kind, period, units, source locator and source
  detail. Include the calculation for derived facts. Lead edits to the
  final evidence pack do not change this original ledger.
  Every recorded verifier finding needs a unique ID and a description,
  including findings in a correction assessment. When the request is archived with
  the response, the server recalculates the receipt from the proof and
  compares the submitted verifier output with the original. Lead decisions must address the predecessor IDs in the
  original blind review input. A final-set hash alone cannot start scenarios.
  Additional adopted contracts still apply.
  Preserve normal lead, preflight and independent challenge records. Archive
  the complete `review_provenance.lead` object as JSON at the lead stage,
  either directly or inside the provenance record. When using an output
  contract, declare that record as an `output`. The existing economic v2
  lineage format remains supported on runs that explicitly adopted it.
  Submitted decisions must agree with the archived lead decisions. If
  a document includes both a direct lead record and a nested one, they
  must agree. The same applies to preflight requests recorded under both
  `request` and `payload`. If a combined record repeats request fields at
  the top level, they must match the nested request. Keep repeated result
  fields consistent with the response. A standalone packet cannot carry a failed
  preflight result. Omit both request fields for a standalone record. A null
  request or a variable request without its paired response is invalid.

  After economic v2 adoption, rebuild the affected stages under their fresh
  contracts before assigning dependent work. A prior proposal and its decision
  remain in the journal. They cannot authorize a save under the new contract.
  Include the recorded
  `economic_contract_adoption` marker and the same explicit `asset_inventory`
  as the frozen Base in every scenario input. Use declared JSON outputs for
  the full lead lineage and paired variable preflight. Handoffs cannot supply
  missing gate decisions. The same rule applies to the paired evidence
  preflight after correction. JSON output extensions are case-insensitive.

  Each scenario agent’s `raw_response` must be unambiguous JSON with unique
  keys. It must match the archived response. Numeric fields in frozen inputs
  and financial models cannot be replaced with JSON booleans.

## Verifier dispatch

Before assigning a new verifier use [the source capture and correction
procedure](verifier-dispatch.md). Check the adopted supplement and the host's
ability to return exact stop evidence. Include the accepted binding in the
verdict. A missing field in an earlier flat verdict can be reconciled only
at intake from its exact supervised bundle. Do not edit historical reports.

## Interruptions and corrections

Read the current run, archive recovery plan and actual saved results first.
If a transfer response is lost, inspect its exact event and manifest. An exact
journal replay is idempotent. A partial upload can be resumed with unchanged
bytes. Never infer dispatch failure from a timeout, missing measurement or
stale heartbeat. Recover an intact bundle for validation before considering
another execution. The queue is advisory and does not attest to host state.
It displays current execution counts, pinned bytes and receipt-backed timings.
Missing measurements stay unknown. Keep recording real invocation milestones.
Host and tool times need readable, nonempty archived evidence. Coordinator
observations still use server time. If execution evidence arrives for a
waiting reservation, follow `reconcile_delivery` even after local stop approval.
Check the original host and journal before proceeding. Do not activate,
resend or release the reservation on conflicting evidence. This includes
activity records showing work by the same author on the same stage and
input, even if the stage itself has no host-start measurement.

For a material evidence amendment, follow the explicitly adopted
`review-continuation.md` policy. Use the original integer Base ID in the
manifest. The proposed pack must follow the Core Evidence Pack schema.
Supply at least one web source. Use YYYY-MM-DD for the release and source
dates, all on or before the original cutoff. Every claim needs nonblank text.
Administrative notes and changes to whitespace
alone cannot establish a factual change. Reordering a list or repeating an
existing fact within the same section leaves the execution allowance unchanged.
Each cited source must have nonblank archived content, both for amendments
and for bounded corrections. Empty JSON records, methodology files, adopted
policies, review contracts, verifier inputs, research inventories and evidence
packs cannot serve as source evidence. This includes retired inputs and packs
from earlier corrections and amendments. A verifier's verdict cannot serve as
source evidence, even under another filename. Keep the underlying source
material separate from those documents.
Before retiring a generation, the server
rechecks its archived originals and the adopted policy. Shared files cannot
include a peer answer that a new independent author must be isolated from.

At policy adoption and before committing an amendment or correction, the
server checks that mandatory files fit within the dependency limit and that
every JSON dependency parses. Use Markdown filenames for policy documents.
Keep room for additional instructions, supporting files and local transfer
reports. The new research inventory must retain
the first prior pack's `as_of` date. Keep any findings open until the fresh
independent evidence work and preflight succeed. At resolution, the server
reads the current evidence bundles and checks the preflight response against
the verifier's candidate and verdict. Restore damaged originals before retrying.

For blocker classification and resolution, supply at least one nonempty
archived record. Resolution also rechecks the original blocker files.
The same content requirement applies to evidence supplied for infrastructure
checks and manual resolution. Both local approval and the recorded resolution
recheck the original readiness observations. Restore damaged originals before
proceeding.

For a confirmed executor outage, follow `infrastructure-recovery.md`.
Keep the original interruption receipt in the same managed archive.
Use unambiguous JSON with each field recorded once.
Manual resolution verifies both again at local approval and when the
journal records the resolution, even if no stage has completed. Authors
may still deliver originals during the pause. Both checks include bundles
and completed work received after the interruption, alongside the original
checkpoint.
A scheduled check cannot dispatch authors or authorize publication. While
the infrastructure hold is active, new assignments and Work submissions
remain blocked. For a waiting reservation, follow the reconciliation step
in the queue and recovery plan before checking activation. Manual resolution
also rechecks the archived inputs of unfinished assignments and recorded
activity artifacts, even before an output bundle is sealed. After manual
reconciliation, the original approval and
readback requirements still apply.
The coordinator history records reservations and checkpoints separately from
analytical completion. Cancelled reviews retain their history and have no
assignments to resume.

Before cancelling a supervised review, reconcile each waiting reservation,
including any marked blocked or failed. Follow the verified never-activation
procedure in `work-review-recovery.md` and use `cancel_reservation` only after
local approval of the original host evidence. This approval immediately
blocks activation of that lease, even before the journal records the release.
When the plan shows `cancel_reservation`, submit the approved release event.
If the archive contains a reserved output before activation, reconcile the
original worker and archive before either activation or release. A waiting
assignment that lacks a newly adopted policy, amendment or economic contract
needs verified release and fresh preparation. Never change its contract in
place. A pending peer can still have a required input after a release, retry
or explicit change. Check that input before preparing or activating a peer.
If the pins disagree, reconcile them before committing any execution.
An activated worker requires the separate stop procedure below. Both
procedures recheck the archive generation, Base and methodology pins when
recording the stop and again before retiring the assignment. No
author output is due before activation. Reconcile an `archive_verified`
milestone on a waiting assignment before activation or release. Empty JSON
placeholders cannot establish receipt-backed timings.
A recorded host start counts as a fresh
progress signal in both the assignment list and the workflow graph.

When releasing an unactivated reservation, the runtime calculation also
retires its associated historical activities. Time spent paused after release
stays excluded until work resumes.

Use the exact correction coordinator ID without surrounding whitespace at
policy adoption. The coordinator must be distinct from both research authors
and the original and replacement verifiers, including activated authors
from retired attempts. A reservation released without activation does not
count as authorship. The fresh verifier must also be distinct from every
recorded correction coordinator host, including hosts that rejected delivery.
The helper and server check this before activation. Previously recorded
identities remain unchanged. A conflicting identity holds approval and publication.

After explicit policy adoption, a verifier bundle containing a supported
correction request enters the existing bounded correction workflow. Its limits,
amendment scope, independence, preflight and host reconciliation rules remain
in force. The existing corrector includes current economic and amendment
dependencies. Subsequent author contracts include the original correction
source files alongside the correction manifest. Identical receipts count once.
Only the declared verifier JSON output can start a supervised
correction. The filename extension is case-insensitive. Each finding needs a
nonempty description. Each requested finding ID and claim path must identify
one record in the verifier's findings and checks respectively. The corrected
preflight must retain the current authors and the original verifier's checks
and reasoning before the journal can mark it complete.
A wording correction must preserve every unrelated
claim and source anchor, including the distinction between booleans and numbers.
An assessment that still requests correction stays on hold even if its outcome
says `accepted`. Inspect the original verdict before any further work.
Handoff summaries and attachments do not initiate corrections.
A verifier can archive the bound report directly or inside the `output`
of the matching `claim_verifier` author record. Keep the full invocation
binding and correction request inside that report. A flat verdict cannot
contain a second verdict in `output`. Any repeated checks,
findings or decisions in the surrounding record must agree with it.

When retiring a correction's dependent activities, use `activity:<id>` in
`host_stops` if an activity ID duplicates a stage name. Keep the stage
receipt under the stage name. Each receipt must bind its own invocation.
The corrected assignment retains the candidate manifest separately from
these stop receipts.
Existing unambiguous activity IDs remain supported. Include stop receipts
for affected agents recorded as blocked or failed as well as running agents.
Reconcile active system tasks without a host identity before correction.
Supply each activity stop once. The server rejects unused aliases and
unverified validator receipts before they can enter the journal. It rechecks
archived originals before retiring a generation for correction and before
committing either correction or continuation dispatch. Restore any damaged
originals before trying again. Keep recording real host acknowledgements
for existing dispatches during recovery.

For ordinary retry and invalidation, confirm that every affected worker
has stopped, including agents linked through dependencies and handoffs.
A waiting reservation's release approval covers only that reservation.
Finish or reconcile any associated running agents separately before release.
Without a trusted adapter, continue under supervision. If a host rejects
the correction or continuation assignment, its rejection stays in the
journal. The status reflects subsequent manual progress once the candidate
is recorded or evidence preflight starts. An unacknowledged dispatch
still requires reconciliation. Once evidence preflight has started for an accepted
correction, resume from the current journal. The helper and server decline a
late automatic continuation even if the original coordinator continued
manually. Existing delivery acknowledgements still require reconciliation.
Supervised recovery and correction host receipts require nonblank string
event IDs and exact invocation field types.

If an activated author has failed or blocked without a complete bundle, only
use `observe_terminal` after independently confirming a genuine host stop.
The operator event needs an archived `proof` receipt for a JSON record with
the exact binding, activation_id, host_agent_id, host_event_id,
receipt_source `host_controller` and state `stopped`. Archive identity alone
cannot establish authenticity. This records the stop without refunding an
attempt or approving a retry. Keep the original receipt readable. The server
rechecks it before retiring an activation without a complete bundle. The
host event ID must be a nonblank string, and the binding must preserve the
exact field types. Other uncertainty holds still apply.

Supervised uploads and bundle manifests must preserve the types of all
invocation fields, including integer attempt and Base IDs.

An author retry or direct invalidation without a replacement hash keeps the
original role input hash. To change it, explicitly
invalidate the affected stage with a reason and `new_input_hash`, preserving
the existing execution count and all amendment and correction requirements.

## Approval and publication

Complete the normal full economic review and submit a bound dry run with
`work_review_run_id`. Archive the complete JSON request and response. Include
both receipts in the scenario_validation completion artifacts and in
`proposal` under `request` and `preview`. When using an output contract, declare
the request and preview as JSON outputs and include them in the sealed
bundle. This is mandatory for adopted economic v2 runs. Earlier v1 contracts
can also reference the exact request pinned as a dependency. A handoff or
extra attachment cannot replace a declared record.
BakingMoney rechecks the Base, original
bundles, reviewer identities, ordered aggregate price midpoints, economic
models and recalculated preview. A read-only run ends here.

At proposal creation, approval and publication, the server reads the archived
receipts for every completed prerequisite, including evidence preflight, lead
adjudication and variable preflight. If files are missing or damaged, restore
the exact originals before continuing. Each variable reviewer must supply the
complete archived review, including the blind first pass and all records.
A nested copy of the original cannot justify changes to those records.

For `evidence_preflight`, preserve the successful JSON response with the
company, exact Core Evidence Pack and evidence provenance receipt. A combined
`payload` and `response` record must include the submitted evidence and proof.
Keep the combined record for the existing correction workflow.
For `variables_preflight`, retain the exact `key_variable_review_packet` as
JSON or pair it with the successful response under `request` and `response`.
The adopted economic v2 workflow still requires the pair. When using output
contracts, declare these records as JSON outputs. The supervisor checks them
against the proposal at validation, approval and publication.

Any explicit `binding` in a reviewer report, scenario author record, response,
economic model or independent challenge must match the current invocation.
For a correction, include the full binding, correction ID and corrected input hash.
If the accepted independent assessment omits `findings`, supply `findings: []`
in the evidence proof. Keep all checks and any actual findings unchanged.
Preserve the original assessment exactly as archived.

Inspect the proposal and all findings independently. On the local server
computer, use an interactive terminal and the normal application database
configuration. An operator event file has this shape.

```json
{
  "run_id": "RUN_ID",
  "stage": "scenario_validation",
  "action": "decide_proposal",
  "event_id": "unique-decision-id",
  "expected_revision": 42,
  "operator": "local operator",
  "outcome": "reject",
  "reason": "Describe the actual review decision",
  "proposal_id": "exact ID shown in supervision"
}
```

Run `python tools/review_control.py operator RUN_ID --file decision.json`.
Verify the displayed identity before entering the full ID. Choose `approve`
only for a reviewed exact proposal. The same command handles an authorized
stop observation using the relevant author stage and proof instead of proposal
and outcome. Local filesystem and database access are trusted administrator
privileges. Neither action is accepted over MCP or HTTP.

A rejection leaves the proposal preserved. Use ordinary authorized invalidation
and fresh affected gates for a revision. Approval alone never writes a valuation.
The supervised dry run includes `business_description` with the effective company
name, business model and summary. Check these values even if the request
inherits them from the Base. If an unsaved preview predates this field, retain
it and validate a fresh proposal through the normal approval process.
Start the save stage explicitly and submit the approved request changing only
`dry_run` to false. At approval and again under the submission lock, the server rechecks
the preview and the journal originals required for archive acceptance.
This includes retired work, activity evidence and host stop receipts from
earlier journal events. Restore missing originals before proceeding. It recalculates the preview inside the valuation write
transaction so a concurrent edit cannot change the inputs after validation.
Reconcile any uncertain commit before retrying. Complete save
and readback with explicit `saved_version_id` and `submission_hash` fields.
Both events must identify the same approved submission and committed version.
After save confirmation, the review shows “Saved - awaiting readback” until
readback starts. An analytical failure requires resolving the finding before
any recovery of a committed result.
Save confirmation, readback and repeat submissions check the stored preview,
forecast ranges, probabilities, assumptions and expected price against the
approval. They also compare the saved Core Evidence Pack, provenance,
key variables and removals, all five scenario responses and outlier flags
with the approved request. New supervised previews bind the predecessor rows,
the justifications that will be stored, the removed-variable snapshots and
each scenario pass's quality score. Changes to the Base before publication
require fresh validation and approval. After publication, verification uses
the approved change record even if an older Base row changes. Previously
committed previews without that record keep their original checks.
Keep the original managed archive available.
The server verifies its run, Base, generation and methodology pins before
trusting the request. A market-price refresh may still change CAGR. Reconcile a mismatch
against the original commit before proceeding. Never issue another valuation
to repair a receipt.

Accept the archive only after the supervised save and independent readback
are complete. Acceptance freezes the folder. Use the run ID from the approved
submission. Before acceptance, the server rechecks the saved analysis,
archive pins, current and retired stage records, activity artifacts, host
receipts and bundled originals, including the save and readback records.
It also verifies supplementary files in the manifest before freezing the
archive, even if no journal event references them. Each of the four selected
components must have content. For a reused component, provide a nonblank
text explanation in `continued_validity`. The coordinator remains responsible
for assessing the document and the reason for reuse.
This includes past and current interruption reports, readiness and resolution
evidence, validator stops, dispatch acknowledgements and adopted policies.
Restore any missing or damaged originals before retrying
acceptance. All ten methodology hashes must match. Additional archive
dependencies must match the journal, which may contain further contextual pins.

A supervised activity must name a known stage or leave it unassigned.
Upload and verify every file before recording it, including additional
attachments outside a bundle. The server checks those receipts during
the journal update. For accepted archives larger than 500 files, the system
records the receipts in groups of up to 500. Only the final group records
`archive-acceptance`. Repeating the same acceptance after a lost response
continues the trace without duplicating completed groups. If an unrelated
activity or event already uses a trace identifier, the system preserves that
entry and appends a numbered suffix to the trace identifier.

### Publication and recovery checks

Cancellation and replacement retain the supervised publication restriction
for the original Base. Removing the review ID or switching to an unsupervised
review cannot publish a rejected full proposal. A new full review that supplies
key variables on this Base must use supervision and obtain its own approval.
A read-only review on this Base can still preview proposals. Scenario-only
work remains available through the existing save-enabled workflow. A read-only
replacement can update its News Monitor story using the current review ID
and matching Base. Abandoned IDs remain ineligible.

Record the independent economic challenge as a completed agent activity in the
`economic_challenge` phase with its exact reviewer ID and input hash. An author
activated for any scenario attempt in this review cannot serve as its independent
economic challenger. A released reservation that never activated is exempt. Register
an activity output contract with the pinned `economic-review.md` dependency,
one JSON `output` and the required handoff.
Use the activity ID for both `activity_id` and `lease_id` when checkpointing
the bundle. Complete the activity with every original. Extra attachments
cannot replace the declared response. Unfinished independent reviews and
unresolved analytical findings, including coordinator and system findings,
hold approval and publication. This includes findings reported in an activity's
first update. A partial activity update inherits the recorded status. Supply
`failure_kind` only for a blocked or failed activity, with the reason in
the activity message. A later completion status cannot clear an analytical finding.
Preserve failed attempts in history through
the existing authorized invalidation and recovery procedures.

Only one independent economic challenge can be current. A second review
blocks publication even if the first already has approval. Reconcile any
uncertain save first. If nothing committed, resolve the findings, invalidate
`scenario_validation` under the normal safeguards and record a fresh
independent challenge. Repeat validation and obtain a new approval. Both
previous challenges remain in the journal.

Declare exactly one authoritative JSON `output` per author. For a verifier,
use this output for the verdict, including any correction assessment. For
each scenario, declare the raw response as `output` and exactly one JSON
economic model as `companion`. Preserve all supporting files under their proper
kinds. Ambiguous contracts block dispatch and proposal approval. Existing
dependencies are downloaded and checked against receipts and local bytes.
Keep peer outputs out of independent assignment inputs. The server checks
paths, file hashes and canonical JSON objects and arrays against current and
historical peers in each research, variable review and scenario group.
This includes handoffs and contracted inputs recorded for that author on
the same stage. Late handoffs remain in the journal and can block publication
even after approval. Before committing another author attempt, the server
rechecks handoffs recorded after earlier authors completed. Reformatting
a JSON response or changing its filename still triggers this check. A downstream
verifier can still receive the preceding research outputs. Check for paraphrases or embedded answers
manually because file identity alone cannot detect those.
If an interrupted or cancelled activity leaves a truncated JSON file, retire
the activity through the normal workflow. The same procedure applies to
a rejected original with duplicate keys or nonfinite numbers. Its path and
identical bytes remain excluded from peer inputs even when parsing is
impossible. Current JSON inputs still require strict parsing.

If the fresh correction verifier is interrupted after checkpointing, recover
only that invocation's complete bundle. A blocked verifier cannot release
the correction for continuation. If the verifier reports an analytical
failure after checkpointing, preserve the assessment and keep the finding
open for review. Reconcile any outstanding host
acknowledgement before recording the verdict. No new attempt is granted.

Before restarting analytical validation, the supervisor checks for a committed
save, verifies that the Base is still current and reopens the original archive
and any adopted continuation policy. If the Base changes after dispatch, record
the original host acknowledgement so delivery can still be reconciled.

The restore helper checks for journal changes after transfer. If the safe
next step has changed, follow the refreshed `next_action`. A result of
`restored_for_inspection` preserves the files without recommending validation.
For `reconcile_restore`, reconcile the restored journal. For
`reconcile_infrastructure`, resolve the existing infrastructure hold first.

Cancelled activities and unfinished activities on closed reviews remain
historical even with a complete bundle.
For a blocked activity, record its supported failure classification on that
activity. An unclassified failed activity requires inspection of the original
record. Never resume validation based on archive integrity alone.

If a verified stage bundle shows `classify_failure`, establish why the stage stopped.
Use the explicitly adopted continuation policy and `classify_blocker` to
record the supported classification. A complete archive alone does not
establish an infrastructure interruption or authorize a restart.

When the recovery plan shows `reconcile_delivery` for a committed validation
dispatch, retrieve its original host acknowledgement. Never resend it.
After acceptance, `await_validation` means the host still owes a result.
The execution clock resumes at the recorded acceptance unless that lease
has already stopped again. A held correction pauses the verifier interval.
Closing an interrupted operational activity clears that activity's hold.
After the next recorded work start, time between stages counts again
unless another hold applies. Analytical findings still require resolution.
These are journal times. Actual host execution time still requires host evidence.
If the same lease is interrupted again, `verify_validator_stop` means the
accepted validator may still be working. Before manual recovery or retirement,
obtain the actual terminal host receipt and archive it. Supply its file receipt
in `host_stops` keyed by the recovery dispatch ID. The host record must contain
the original binding and dispatch ID, `receipt_source` set to `host_controller`,
a nonblank `host_event_id`, `host_agent_id` matching the acknowledged validator
and `state` set to `stopped`. Preserve the existing lease for validation.
Never send the dispatch again. On a later interruption of the same lease,
keep the first verified stop receipt for that dispatch. Archive acceptance
and evidence amendment recheck the original validator and correction stop
files, including those outside the recent event list.
For a rejected dispatch, inspect the host record before continuing.
A verified output can still require `reconcile_delivery` for unresolved
host uncertainty or `resolve_blocker` for a material blocker. Clear the
recorded hold before resuming validation.
After readback delivery is acknowledged, check for unresolved blockers
even while the validator is running. Resolve each `recovery_started`
blocker with `resolve_blocker`, the blocker ID,
a reason and archived evidence once the interruption has been addressed.
Reconcile uncertain delivery first. Outstanding recovery blockers hold
proposal validation, publication and final readback closure.

Record the original host acknowledgement before completing a stage with a
pending validation dispatch. This includes save and readback. If the host
accepted validation and manual reconciliation is required, obtain the bound
terminal validator receipt first. Supply it in `host_stops` keyed by the
dispatch ID on `reconcile_save` or `reconcile_readback`. Reuse an existing
verified stop for that dispatch. Never resend the valuation.

Supervised save and readback completion require a readable managed archive
and verified artifact receipts. Include at least one nonblank record at
each step. Both steps recheck the archived approved
preview. Readback also rechecks the saved commit artifacts and any registered
save bundle. If the archive is unavailable, restore it
and retry the same event after checking the journal revision. The legacy
exception for reviews that predate archiving applies only to unsupervised runs.

If a save commits but its acknowledgement is lost, inspect the actual saved
version first. A committed version matching the approved submission hash
prevents cancellation or abandonment even if its preview names another run.
A preview that identifies the run or approved submission also protects the
commit if the database hash is missing. Readback and replay verify the saved
symbol, submission source, evidence timestamp and approved business description.
An edit to the Base after the commit cannot change that approved description.
Use the existing journal event endpoint with action reconcile_save,
stage save, the original lease_id, a stable event_id, expected_revision,
saved_version_id, submission_hash and archived artifacts. The server verifies
the company, original Base, committed result and approved submission before
completing that save invocation. This action preserves its attempt count and
failure history. It never submits a valuation or dispatches work. Then perform
the ordinary independent readback stage. Resolve any separate infrastructure
or analytical holds through their existing procedures.

If readback itself fails or blocks after a recorded commit, confirm the
interruption and inspect the saved version. For a classified infrastructure
interruption, stall or missing artifact, recover the required artifacts and
use `reconcile_readback` on stage `readback` with that invocation's lease,
a stable event ID, the current revision, the saved version ID, submission
hash and archived artifacts. The server reads the committed row again and
checks the approved submission. This works even after the second interruption.
It preserves prior failures and consumes no additional attempt. It cannot
override an analytical failure.

## Evidence and retry boundaries

An activity with a missing or contradictory stage label still counts when
its author and input hash match. Check its transfers for peer answers and
reconcile any execution evidence before dispatch. A different input alone
does not establish activation.

Corrections and amendments require source records. First-pass answers,
draft packs and verifier reports remain review material even when copied,
renamed, uploaded before sealing or retained from an earlier attempt.
For supervised runs, host start and finish require an archived original
JSON event from the host or tool. Provide the exact invocation `binding`
from review_recovery, a distinct nonblank `host_event_id`, the matching
`milestone` and `occurred_at`, and `receipt_source` of `host_controller`
for host receipts or `tool` for tool receipts. An inventory, a bare time
or a coordinator observation cannot establish a host event. Continue
recording coordinator observations for other milestones using server time.
The server checks archived bytes and binding. The operator must still
verify the producer. Never manufacture a receipt or retrofit an old one.
Unknown host times remain unavailable. Earlier unbound entries stay in
the journal and still warrant caution before dispatch.

For an analytical objection during save, invalidate scenario validation
or the affected upstream work, then obtain a new validated preview and
explicit approval. Retrying save alone cannot clear the finding. The
check includes dependencies and file handoffs through intermediate
activities, even without an explicit stage. After
commit, classify a readback finding with its original reason on the same
lease and resolve it with archived evidence under the adopted continuation
policy before retrying readback within the existing budget. Never submit a
new version to recover a readback.

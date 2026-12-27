# Bounded automatic evidence correction — review_evidence_correction_v1

This is an optional, explicitly adopted supplement to review_continuation_v1.
The original continuation policy bytes, canonical methodology pins, Base, cutoff,
save intent, execution baselines and lifetime counters remain unchanged. Adoption
requires this exact document in the immutable managed archive. No installation,
merge, source update or capability read adopts it for an existing review.

## Correction and acceptance

Use the existing events route with stable event_id and expected_revision. Adopt
with `adopt_evidence_correction`, policy_version, document receipt, coordinator_id
and reason. The actual acknowledged coordinator host must match this identity.
New verifier reports can include one explicit `correction_requests` entry
`{path, finding_id}`. Its full original `output_bundle` checkpoint automatically
queues correction in the same transaction. Old reports use the explicit finding
intake; no heuristic guesses a finding/path association.
`verification_finding` names the current evidence_verifier lease, archived complete
candidate, verifier report, finding_id and claim path. The report must belong to
the independently read-back output bundle and contain the unresolved exact check
and finding. This automatically queues a correction, rather than failing the run.
At most two correction cycles per run, with **no additional author executions**:
the existing two executions per evidence revision and total 44-author ceiling
apply. A correctable finding with no remaining execution is held for escalation.

The coordinator supplies `correction_candidate` with correction_id and an archived
manifest. Manifest fields: version `review_evidence_correction_candidate_v1`,
run_id, base_version_id, input_hashes, correction_id, candidate receipt, mode
(`wording` or `remove_immaterial`), rationale, sources (existing source-byte
receipts) and gap (null for wording; otherwise {id, detail, modeling_impact}).
The complete six-part candidate must pass structural readiness. It preserves
research input, source manifest and complete independent first passes exactly.
Only the selected claim text and its ledger entry may change, or that claim may
be removed with subsequent list indices/ledger paths rebound losslessly. Every
other pack value and ledger record remains identical. No new sources, missing
context or material factual change can use this narrow route. These require the
existing broader evidence_amendment route and its remaining approved allowance.

The original candidate, exact wording/anchors, original verifier finding/check,
source receipts, amendment rationale, new complete input hash and explicit gap
remain in correction history and every subsequent author contract. Only the
verifier and its dependency closure are invalidated; original independently
accepted assembler/auditor work remains because its exact research inputs and
outputs are unchanged. Dependent activities are retired by existing handoff rules.
Affected live/uncertain hosts must be positively reconciled; a boolean is not a
substitute for an exact terminal host-controller receipt. Waiting reservations
must be reconciled first. No counters are reset and no correction grants a new
evidence revision allowance.

The fresh verifier uses reserve → full immutable contract → committed activation.
It must have a distinct real identity from the coordinator and original evidence
authors. It checks **every** final claim and affected conclusion, including the
proposed correction's materiality, contrary evidence and remaining sufficiency.
It publishes a bound assessment in its full original bundle. Fields: version
`review_evidence_correction_assessment_v1`, binding, correction_id, input_hash,
outcome (`accepted`, `rejected`, `broader_review`), material_change (boolean),
contrary_evidence_removed (boolean), remaining_evidence_sufficient (boolean),
affected_conclusions_supported (boolean), rationale and checks (all final claim
paths, each with status and detail). Wording acceptance additionally requires
material_change false; removal requires all four safeguards to pass explicitly.
`correction_verification` independently reads this exact report and whole bundle.
Rejected or insufficient work is blocked, never coordinator approved. A second
cycle is allowed only on a fresh archived independent finding and remaining
original execution allowance. Repeating hashes/findings cannot loop or refill it.

Intake records transient host uncertainty separately from exhausted budgets and
independent analytical rejection. After `resolve_blocker` or a genuine
`recovery_dispatch_receipt` reconciles all host uncertainty, the server rechecks
the unchanged invocation, original archive and remaining execution allowance,
then requeues that same correction. The original hold and its resolution event
remain recorded. Reconciliation neither accepts evidence nor refunds an attempt;
independent rejection and exhausted budgets remain held.
If archive or saved-result readiness is unavailable, the genuine host receipt
or resolution still commits and continuation stays in a typed readiness hold.
`resume_evidence_correction` with the exact correction_id and reason can recheck
only that transient hold after recovery. The bounded host helper uses this action
before any new phase claim; it never resends an assigned phase or retries an
analytical rejection. Missing receipt/readiness evidence still holds work.

A recovery acknowledgement proves delivery, not validation-worker termination.
Before a correction or linked broader amendment retires that invocation, include
`host_stops[recovery_dispatch_id]` with an archived host-controller receipt naming
the exact original binding, dispatch_id, actual validator host_agent_id, stopped
state and host_event_id. The original author's stop cannot substitute for the
validator's. Verified terminal receipts remain available for later handoffs.

A rejected correction can be carried into an otherwise valid full material
amendment with archived manifest field `supersedes_correction` containing the
exact `correction_id` and a nonempty `reason`. This records an explicit generation
handoff and retains the original assessment. The rejected finding remains
`amendment_started`, holding downstream conclusions until the full fresh evidence
roles and matching preflight pass and its disposition is explicitly recorded.
It consumes the existing amendment allowance, without changing lifetime counters.
If the broader candidate still omits a proposed removed claim, its research gap
must be disclosed; restoring the claim through fresh full verification retains
the rejected proposal in history without imposing a no-longer-applicable gap.

Evidence preflight/freeze and all descendants remain gated until acceptance.
The normal full evidence preflight still runs and must preserve every correction
gap in evidence_provenance.lead.gaps, including its modeling impact. Its actual
server receipt must be archived and bound to the exact pack before journal
completion. No structural helper or archived receipt proves source truth.

## Automatic host boundary

`tools/review_corrector.py` drives queued correction and accepted continuation
automatically through a **configured trusted host adapter**. Without one it plans
only. This repository has no supported ChatGPT host execution API and installs no
imaginary adapter or wake-up service. The real coordinator must arrange
invocation/polling of the helper; a stopped conversation cannot
be awakened by a status endpoint. The adapter implements `status(binding)` and
`dispatch_evidence_correction(dispatch_id, assignment)`. The assignment includes
the full current journal and separately read-back mandatory original bytes. For
queued work its task is `correct`; after independent acceptance it is `continue`.
It carries all existing reading, analytical, dispatch and save restrictions.

Use `--execute --host-adapter trusted_module:create_adapter --watch` for at most
120 observations, two seconds apart. Once the independent assessment passes, the
same driver commits the continuation handoff without another user decision.
Exhausting observation time is a waiting state, not failed analysis. Reinvocation
reconciles journal state and never repeats an assigned phase.

`correction_dispatch` claims one phase with a unique claimant, archived complete
assignment and exact stopped-host evidence. It commits before contacting the
host. `correction_dispatch_receipt` records the exact controller acknowledgement.
Lost commit/acknowledgement holds; never resend an uncertain assignment. Rejected
delivery is escalated, not retried. Receipt reconciliation is allowed after a hold
or closure without reopening the review. Unresolved commitments hold cancellation,
retry, invalidation, amendment and replacement. No adapter call automatically
completes analysis, calls an in-app AI rerun or grants valuation-save approval.

The graph shows a correction task with original finding, attempt, artifacts,
new input hash and independent outcome. `Running – correcting evidence` describes
queued/recorded correction work; an unknown host, exhausted budget, material
uncertainty or infrastructure/protocol blocker displays Blocked with its reason.
Ordinary fail events on legacy clients keep their historical meanings.

## Deployment compatibility

Require review_evidence_correction_v1 and review_continuation_v1 capabilities and
matching exact supplemental policy digest, alongside all original pinned features.
The existing MCP event tool accepts these additive actions; refresh discovery to
see its updated description. Canonical methodology files are deliberately unchanged:
the complete evidence/variable/scenario/economic gates still apply. Add this
supporting policy to Project Sources when explicitly adopting the supplement.
Existing runs continue under their original policy unless explicitly adopted;
this change neither modifies nor resumes META_20261227_dutch_replacement_983.
Unfinished correction reviews require the correction-specific submission binding.
A completed read-only dry run awaiting approval remains protected at its same
Base. Completed history does not constrain an unrelated later-Base unbound review;
explicit historical bindings and the separate abandonment fence remain enforced.

The preserved META r95 report envelope is supported losslessly: all invocation
identity fields must match, evidence_revision must equal the current ordinal
(1 plus recorded material amendments), and lifetime_execution must match the
consumed counter. The original complete contract/bundle supplies the unchanged
methodology map. Unknown fields or mismatched identities/counters reject intake;
original report bytes are never normalized or rewritten.

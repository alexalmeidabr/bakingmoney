# Explicit bounded review continuation — review_continuation_v1

This optional operational policy is adopted with an immutable journal event and
an independently archived exact copy of this document. It supplements the old
two-execution rule only for explicitly recorded material evidence amendments.
It does not migrate canonical methodology, economic contracts, global input pins,
baseline, save intent, historical output meanings or a live deployment.

## Limits and invariants

- At most two evidence amendments per run. Each revision has at most two executions
  per tracked stage; attempts and consumed execution counts remain monotonic.
- At most 44 total tracked author executions, including executions before adoption.
  Legacy starts count conservatively. Uncertain activations remain consumed.
- Every amendment rebuilds assembler, omission auditor, verifier and all downstream
  stages. This policy introduces no selective factual or analytical verification reuse.
- A changed digest alone is insufficient. Supply archived old/proposed packs, exact
  changed claim paths/text, materiality explanations and primary-source receipts.
  The old pack must match the current verifier's archived complete input.
- Reconcile waiting reservations, confirm affected hosts stopped, retain original
  full contracts/bundles and archive pins. Adoption is explicit; old clients are
  unchanged. Global methodology/cutoff changes need a separately supported process.
- Starting an amendment does not resolve other economic/model/host blockers.
  Resolutions require recorded evidence, and never complete stages or grant saves.

## Existing events API

POST `/api/review-runs/{run_id}/events` with a stable event_id and current
expected_revision. Exact event replay is idempotent; changed replay conflicts.

`adopt_recovery_policy` requires policy_version `review_continuation_v1`, reason
and document `{path, sha256, bytes}` for these exact archived bytes. This is an
explicit operational supplement, including for existing runs; it changes no pin.

`classify_blocker` requires current stage/lease_id and blocker `{id, category,
owner, reason, remediation, completion_criteria, evidence}`. Evidence is a nonempty
list of archived receipts. Categories are infrastructure_interruption,
missing_artifacts, stall, analytical_validation, evidence_amendment,
unsupported_contract and host_uncertain. Blocker IDs/records are immutable.
Open blockers hold that stage and its descendants. Use separate records for
separate findings. No inferred category or automatic analytical clearance.

`resolve_blocker` requires blocker_id, reason and nonempty archived evidence.
The explicit lead disposition remains recorded; it does not mark a stage complete,
restart a host, or remove independent analytical validation requirements.

`evidence_amendment` requires either the original single blocker_id or an explicit
blocker_ids list of 1–500 distinct open evidence_amendment blockers, never both.
It also requires worker_stopped true, reason and manifest receipt. Manifest JSON has:
version `review_evidence_amendment_v1`, run_id, base_version_id, input_hashes
(the original complete map), prior_pack/proposed_pack receipts, and changes.
The grouped form additionally requires the exact same ordered blocker_ids list in
the archived manifest. Every listed finding binds to that one amendment; unrelated
findings remain open. The group consumes one amendment allowance, independent of
its finding count. Legacy single-blocker events/manifests remain supported without
rewriting or repinning originals.
Each change has path, prior/new exact text (null for additions/removals), reason,
and sources (nonempty source-byte receipts). Every changed factual claim must be
covered exactly once. Symbol/cutoff stay unchanged. These are proposals, not
verified facts. Full evidence roles, ordinary preflights and independent gates
remain mandatory. Include the manifest receipt in all new author contracts.
New author executions use reserve → complete contract → activate, never legacy start.
After the full fresh evidence preflight, resolve each covered finding explicitly.
Its resolution records the originating amendment, the current evidence revision,
and the preflight lease/input/artifact binding. These journal references record
which review supports the disposition; they do not certify factual correctness.

## Recovery host boundary

The optional tools/review_orchestrator.py adapter restores complete original
bundles and dependencies through separate byte readbacks. No host adapter means
read-only planning. A configured trusted host must supply genuine host_controller
receipts for the exact invocation and implement status(binding) and
resume_validation(dispatch_id, assignment). Confirmed terminal stop is required.
Archive the receipt; commit recovery_dispatch before contacting the host. A lost
acknowledgement holds the dispatch for host reconciliation and is never resent.
The helper resumes validation only, with full original reading obligations;
it never starts a replacement analytical author, completes a stage, chooses an
assumption, submits a valuation or saves. A validation worker must report its
actual milestones and use the existing analytical gates after recovery.

Up to three recovery dispatches per helper call, and only one per original lease.
A committed dispatch is not successful host execution. A status timer and these
endpoints do not wake a stopped ChatGPT conversation. A deployment needs a real
trusted host integration; none is silently configured or run on installation.

Unsupported economic representation remains blocked until the separate
economic-contract coverage and explicit pinned-run compatibility work is done.

## Dispatch events and operating the helper

`recovery_dispatch` requires current stage/lease_id, the deterministic dispatch_id
`recovery-` plus the canonical invocation-binding digest, a unique claimant_id,
reason and an archived host_receipt proving terminal stop. Use dispatch_id as the
stable event_id. Different helpers must use different claimant IDs: a competing
claim conflicts instead of treating exact event replay as delivery permission.
After a lost commit response or host acknowledgement, hold and inspect the
original commitment and actual host. Never repeat the host call automatically.

`recovery_dispatch_receipt` requires the same stage/lease/dispatch_id and an
archived exact host acknowledgement (receipt_source host_controller, binding,
dispatch_id, status accepted/rejected, host_event_id and validator_host_id).
Resolve committed uncertainty through that receipt before retry, invalidation,
amendment or cancellation can retire its binding. Missing controller evidence
remains held. JSON schemas and hashes prove integrity, not controller provenance;
only a trusted installed adapter should supply these receipts.

A receipt records delivery, rather than authorizing further work. A valid exact
receipt can therefore be reconciled after a new material blocker, run completion
or restore hold. All original receipt validation, CAS and replay checks still
apply. Recording it leaves blockers, stage status, terminal state, finished time
and restore-reconciliation requirements unchanged; it never reopens a review.

```text
python tools/review_orchestrator.py --api http://127.0.0.1:8080 --run EXISTING_RUN
python tools/review_orchestrator.py --api http://127.0.0.1:8080 --run EXISTING_RUN --execute --host-adapter trusted_local_host:create_adapter --max-dispatches 3
```

The first command plans only. The second requires your own trusted adapter,
explicitly configured for the actual execution host. The helper supplies the
complete original output contract, every dependency/output byte, original bundle
and operational policy. The host must enforce binding freshness, bound its own
RPC timeouts, retain mandatory reading and record actual validation milestones.
No adapter implementation is included for a ChatGPT host that exposes no supported
execution-control API. Never substitute simulated agent reading or an in-app AI
scenario rerun.

## Deployment and active runs

Merge/deploy/restart and MCP tool refresh are separate operations. This PR changes
no live process. The feature and exact policy digest are advertised in capabilities.
For new or existing journals, archive and read this policy, then explicitly adopt
it through the existing events route before dispatch. Original adopted canonical
hashes and all contextual pins remain exact. This is a recorded operational-policy
exception to the old lifetime two-execution ceiling, solely for bounded evidence
amendments; ordinary retries/invalidation never create an allowance.

Do not silently replace active Project Sources or claim that this operational
supplement supplies economic-contract compatibility. That remains the follow-up.

# Reconcile a blocked supervised dry run

Use this action only with explicit authorization for the existing run. Check
`GET /api/work-review/capabilities` for `validation_reconciliation_version`
equal to `review_validation_reconciliation_v1`. Deployment alone does nothing.

## Eligibility

Inspect the current full journal and archive. The review must be supervised
(`work_supervisor_v1`), full, read-only (`save_required: false`) and already
bound to the supported continuation policy. All analytical work must be
complete. The sole open blocker must be the original `unsupported_contract`
on this blocked `scenario_validation` lease. Its three evidence receipts must
identify the original request, preview and comparison diagnostic.

The diagnostic must identify the same run and stage, the uncommitted event ID
and revision of the rejected completion, the HTTP 409 error
`Archived preview differs from current dry run`, the delivered submission hash
and both original receipts. The registered checkpoint must precede that
rejection. The next committed event must classify the blocker. From the
checkpoint through the current revision, the journal must be contiguous and
the recorded events must match their stored digests. The checkpoint files
and blocker evidence must match the corresponding run records. If these
checks fail, keep the review blocked and investigate the original records.
`inspect_validation_reconciliation` prompts inspection only. Never reconstruct
a diagnostic, replace a file or resolve the blocker separately to qualify.

## One explicit event

Use `record_work_review_event` on the existing run, or
`POST /api/review-runs/{run_id}/events`. Provide exactly these fields.

| Field | Source |
| --- | --- |
| `action` | `reconcile_validation` |
| `stage` | `scenario_validation` |
| `expected_revision` | Current run revision |
| `event_id` | New stable ID for this action |
| `lease_id` | Original validation lease |
| `blocker_id` | Original open blocker ID |
| `manifest` | Exact validation checkpoint manifest receipt |
| `diagnostic` | Exact diagnostic receipt from the blocker |
| `reason` | Why this archived comparison is being reconciled |

Each receipt contains `path`, `sha256` and `bytes`. Send no model, proposal,
replacement result, approval or save instruction. After an uncertain reply,
read the journal first. An identical event replay is idempotent.

## Verification and readback

The server checks the current Base, absence of committed saves, archive,
contracts, original evidence, preflights, five author outputs, independent
economic challenge and other completion gates. It runs the deterministic
dry validator on the original request. A separate in-memory copy converts
integral floats in the safe integer range to integers only to reproduce the
delivered hash. Both distinct submission hashes must match independently and
every other result field must pass the normal exact preview comparison.
The server never dispatches authors or resubmits the archived request over HTTP.

On success verify one new revision, a resolved blocker, `dry_run_complete`,
unchanged attempts and pending save/readback. Inspect
`stages.scenario_validation.proposal.reconciliation` for both hashes, conversion
count, evidence references and timestamps. The original hold remains in total
elapsed time and is excluded from analytical duration. Missing measurements
stay unknown. A failed check leaves the journal blocked and unchanged.

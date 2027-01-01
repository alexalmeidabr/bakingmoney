# Work review startup and candidate readiness

For a new full re-evaluation declare fresh_review_v1 and follow
[fresh-review.md](fresh-review.md). Check the complete advertised contracts,
policy bytes, work_supervisor_v1, ten canonical method hashes and every other
adopted feature before dispatch. Stop on any mismatch. Use a single agreed
cutoff and independently verify the managed archive. A saved-list packet
cannot substitute for the run-local candidate input.

These checks prevent contract and reference rework before analytical dispatch.
They do not change evidence standards, required roles, probabilities, ratings,
allocation, trading or save authorization. They never start agents or an evaluation.

## Startup before substantial work

New challenge, news and update workflows declare `required_features` containing
`challenge_reviews_v1`, `company_review_history_v1` and `targeted_review_v1`.
Verify the advertised targeted policy bytes and follow [targeted review](targeted-review.md)
before assigning any work. Compare with the deployed
capabilities `features` list. Missing features fail startup even if new document
bytes were copied into an older running application. Historical requirements
without this optional declaration retain their original scope.

Read `GET /api/work-review/capabilities` (MCP: `get_work_review_capabilities`).
It reports the deployed capabilities version, economic-review version, policy,
candidate-check version, supported routes and SHA256 hashes of the ten deployed
methodology documents. It reads no analysis/operations database, initializes no
rollout marker, and calls neither a model nor IB. Missing documents return 503.

Declare requirements **from the adopted Project Sources**, independently of that
response. `requirements.json` contains `capabilities_version`,
`economic_review_version`, `policy_version`, `candidate_preflight_version`, and
`methodology_hashes`. Current versions are `work_review_capabilities_v1`,
`economic_review_v1`, `economic_safeguards_2026_12_17` and `evidence_candidate_v1`.  The economic version above is
the default. Select supported `economic_review_v2` and require
`economic_contract_coverage_v1` only for the explicitly authorized operating
extension. Follow [economic review](economic-review.md#effective-economic-contract).
Neither startup nor an installed document adopts a policy.
The hashes cover all ten canonical filenames in `economic_review.METHOD_FILES`.
They are exact file-byte hashes, including line endings; preserve adopted bytes.

```powershell
python tools/review_inputs.py startup --api http://127.0.0.1:8080 --file requirements.json
python tools/review_run.py create --api http://127.0.0.1:8080 --file run.json --requirements requirements.json
```

Both helpers fail closed on missing/unsupported versions, incomplete pins, or a
document mismatch. API `create` checks compatibility before POSTing and requires
the same ten canonical methodology pins in `run.json.input_hashes`; additional
research/cutoff pins remain allowed. An explicit existing `run_id` is first resolved
with GET and compared with its original complete create identity. An exact match
returns the journal unchanged, without requiring new documents, POSTing or launching
work. This reconciliation remains available for historical runs after deployment
drift; a changed identity or status-read error is never treated as a new run.
Local `--db` journals retain their existing
offline behavior and are not evidence of deployment compatibility. For MCP-driven
orchestration, perform the same comparison before creating the journal or dispatching
agents. The application cannot intercept external host agent launches: startup is
an orchestration requirement, not a new server-side analytical gate.

Do not manufacture requirements by copying an unreviewed deployment response. On a
mismatch, reconcile the actual adopted documents and deployed contract first; do
not silently migrate old run pins. Existing runs retain their original recovery,
invalidation and historical-continuation rules. Preserve the successful startup
receipt and deployment response as ordinary audit artifacts. Neither permits a save.

## Candidate check before the claim verifier

After the two independent first passes and lead reconciliation, prepare the **full**
`evidence_verifier_input(...)` from `evidence_provenance.py`:

- Original `research_input` with its source inventory, symbol and date.
- Exact normalized `core_evidence_pack` and complete `claims` ledger.
- Original `assembler` and `omission_auditor` structured outputs.
- Complete final `source_manifest`.

Send that object directly to
`POST /api/analysis/{symbol}/core-evidence/candidate-preflight`
(MCP: `preflight_evidence_candidate`), or use:

```powershell
python tools/review_inputs.py candidate --api http://127.0.0.1:8080 --symbol MU --file verifier_input.json
```

The endpoint has no database/model/IB access. It checks final claim coverage and
exact text, source IDs, bibliography membership for every anchor, dates, period/unit
and derivation fields, original inventory identities, assembler coverage and the
eight omission-audit topics/references. It reuses the full provenance validator's
source/claim/first-pass checks. A successful `candidate_receipt` says
`ready_for_independent_verification`, carries the complete `verifier_input_hash`,
and explicitly sets `evidence_verified: false`. Inputs are not rewritten. If pack
normalization is needed, do it explicitly and bind/check the resulting full input.

This detects missing IDs and bibliography entries, not whether a real source says
what a locator claims or two URLs contain identical disclosures. Mirrors still
require source-checked document identities. The verifier must reopen sources and
cover every final claim. A plausible but wrong locator can pass this structural
check. Keep original outputs unchanged when correcting a candidate; use new
filenames and a new full input hash for each revision.

After verification and lead resolutions, the ordinary three-role
`/core-evidence/preflight` remains mandatory. Its result, the economic context,
independent economic challenge and final Work-agent dry run remain separate gates.
A candidate receipt cannot replace any of them or become a save receipt.

## Separate validation timings

Use the existing journal `action: activity`, with `stage: scenario_validation`,
and optional immutable `phase`:

| Phase | Record the actual operation |
| --- | --- |
| `economic_challenge` | Real independent challenger invocation and targeted follow-ups |
| `payload_preparation` | Coordinator/system serialization, unit mapping, structural checks and contract adaptation |
| `final_dry_run` | Final resolved payload submission and inspection of its receipt |

Record `running` when work actually starts, progress as it occurs, and a terminal
status when it finishes. Continue using actual agent IDs, unique invocation/event
IDs, immutable hashes and published file receipts. Keep economic context discovery
distinct from a final dry run. Existing phase-less activities remain supported.

`workflow.phase_timings` reports invocation IDs, unfinished counts and summed elapsed
seconds for terminal invocations in each current phase. Missing measurements are
`not_recorded` with null seconds. An unfinished-only phase has null seconds too.
Cancelling a pending phase records its terminal status and finish time without a
start timestamp. It is no longer unfinished, but its duration stays null and the
inspector shows **Not recorded**. Phase totals sum only terminal invocations that
actually have a recorded start; cancellation after a start retains that measured span.
These are coordinator-recorded invocation spans, not CPU/model time. Concurrent
invocations can overlap; do not sum them as total critical-path time. Invalidated
invocations remain visible as history but are excluded from current phase totals.
Do not reconstruct historical reads or timings from dependency arrows or filenames.

The existing graph shows these activities with their labels and timings; this change
does not redesign it. Activity completion never completes `scenario_validation`,
proves independence, satisfies preflights, or permits saving. Continue ordinary
stage/lease, exact-replay, archive, authorized save and independent readback procedures.

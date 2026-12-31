# Mechanical preparation, execution measurements and quality risk controls

For [isolated full work](fresh-review.md), require fresh_review_v1, the exact
policy in contracts and the fresh role inputs. Keep the administrative record
outside every assignment. Use the checked host declaration and only verified
source captures and pinned methods. The variable and lead coverage rule below
uses run-local candidates in this route. Apply all ordinary reading, discovery,
handoff, measurement, objection and recovery gates. A preparation report cannot
prove isolation or authorize a dispatch.

For durable original-file publication and recovery after Work host loss, also
follow [work-review-recovery.md](work-review-recovery.md). Register complete
dependencies/output contracts before dispatch; preserve each finished original
immediately and independently read back its complete bundle. Local handoff
readiness, archive integrity and analytical approval remain distinct.

With `review_reservations_v1`, reserve tracked authors in a waiting-only state,
register the complete durable contract, then commit activation before giving
analytical assignments. Keep the full invocation dependency map, including context
hashes outside the ten canonical files. A reservation consumes no execution;
activation consumes one of two even if delivery is uncertain. Never repeat an
uncertain dispatch automatically or use invalidation to reset the budget. Follow
the recovery document's independent local approval and genuine host-evidence
procedure for a proven never-activated cancellation or legacy reconciliation.

23 December 2026 — first optimization tranche. This adds mechanical preparation
and honest measurements. It does not shorten role context, cache semantic
verification, change analytical assumptions, remove roles, increase host capacity
or change any financial, rating, allocation, trading or approval rule.

## Quality risk register

| Assessed risk | Preventive control | Detection and stop/fallback condition | Current disposition |
| --- | --- | --- | --- |
| **Highest: targeted verification misses an effect on an unchanged claim** | Require a complete current six-part candidate, source-byte/context dependencies and explicit carried-forward checks. String equality alone is insufficient. Preserve original generations and all final checks. | An ambiguous source/context change requires broader independent verification; any material unsupported claim blocks preflight/dry run. Replay the known MU omissions and RDDT disputes before adoption. | No new verification-reuse policy is implemented in this tranche. Existing methodology still governs every review. |
| **Medium: smaller role inputs omit a rule or source qualifier** | Generate briefs from pinned canonical sections; require a mandatory-rule coverage map, authoritative-source access and correct operation-specific schema. Do not silently drop active rules while moving historical text. | Missing section/hash/requirement fails package readiness. Blinded paired review must retain material factual/model coverage; quality regression rejects the optimization. | Context reduction and the proposed role catalog remain unadopted. This tranche retains current reading requirements. |
| **Medium: cached evidence becomes stale or loses context** | Pin original bytes, cutoff and publication identity; check freshness/superseding disclosures; keep retrieval observations distinct from factual identity. | Changed source bytes or material new disclosure invalidates affected work under existing rules; uncertain impact gets broader review. | No source cache or source-metadata hash relaxation is implemented. |
| **Medium: shared helpers correlate supposedly independent judgments** | Helpers may check bytes, bind explicitly supplied fields and calculate deterministic diagnostics; they cannot choose Base, margins, scores, multiples, probabilities or outlier decisions. | Preserve original author outputs and inspect transformations; prohibit silent defaulting/repair and peer-output exposure. | Implemented helper has no economic defaults, model generation, network/model calls or submission/save action. |
| **Medium: parallel work loses independence or skips dependencies** | Five actual scenario authors, three evidence roles and three blind variable reviewers remain. Respect evidence/Base/variable/context gates and known host slots; prioritize ready authors over optional competing work. | Record real host IDs and handoffs; missing role/changed input/unresolved material finding blocks downstream completion. | No scheduler, additional capacity or dependency relaxation is implemented. |
| **Medium: splitting Projects loses company context or forks methodology** | Keep evaluations/challenges/news in one company-analysis context and one versioned source release; transfer explicit baseline/run artifacts through MCP. | Startup rejects incompatible bytes/features; active ticker registry prevents competing evaluations; verify tool/model access before migration. | No Project moves, sharing/memory changes or new Projects are performed. |
| **Low: mechanical assembly changes or overwrites originals** | Require explicit path/SHA256/byte receipts; reject duplicate JSON keys, nonfinite JSON, duplicate/overriding bindings, output/input collisions and escaped paths; publish output without replacement. | Original bytes and bindings must match. Changed existing output requires a new generation name. Full server validation and independent judgment remain required. | Implemented and tested with synthetic files; no source truth is inferred. |
| **Measurement risk: supplied files/timestamps are mistaken for actual reading or compute time** | Label preparation-tool reads separately from agent reads, coordinator observations separately from receipt-reported times, and unknown spans as null. | Inspect raw markers/receipts. Clock-inconsistent intervals remain unknown, not zero. No historical read reconstruction. | Implemented as trace-only measurements and explicit UI wording; receipt semantics remain an analyst responsibility. |

Remaining risk is not zero. Successful schemas/identities do not establish equal
analysis quality. Speed targets must never become deadlines that truncate research,
findings or independent review. Later optimizations require separate approval and
the frozen-evidence paired validation plan; they are not enabled by these files.

## Startup and adoption

Follow the ten canonical hash/four-version startup protocol. When using this
tranche, independently declare `review_preparation_v1` and
`review_measurements_v1` in `requirements.json.required_features`, alongside the
other adopted required features. The app advertises both. Pull the matching code,
restart app/MCP and adopt the matching Project Sources before new dispatch.
Do not silently repin an active review or fabricate measurements for an old run.

## Local deterministic helper

`tools/review_prepare.py` reads local files only. It never uses network/model/IB
connections, opens an application database, dispatches agents, submits a preflight,
performs a dry run or saves a valuation. Its structural candidate check reuses
`validate_evidence_candidate`; the ordinary server candidate/final preflights,
independent source verification and final economic gate remain required.

Use a JSON plan file, a root directory and a fresh output name:

```powershell
python tools/review_prepare.py inventory --root C:\run --file inventory-plan.json --output inventory-checked.json
python tools/review_prepare.py candidate --root C:\run --file candidate-plan.json --output candidate-local.json
python tools/review_prepare.py assemble --root C:\run --file assembly-plan.json --output final-payload.json
```

Every receipt is exactly `{path, sha256, bytes}`, computed independently from the
original file or its published receipt. Relative input/output paths must remain
inside the root, including after resolving symlinks. Use portable flat names when
publishing through the existing managed archive; local subdirectory names are not
new archive path permissions.

Inventory plan:

```json
{"files":[{"path":"source.json","sha256":"<actual 64 lowercase hex characters>","bytes":123}]}
```

Candidate plan points to the exact full six-part verifier input, not a shortened
summary:

```json
{"candidate":{"path":"verifier-input.json","sha256":"<actual digest>","bytes":123}}
```

The resulting receipt says structure is ready for independent verification, never
that the facts are verified. Preserve its canonical input hash and original bytes.

Assembly is an explicit top-level binding operation. Prepare each field's complete
JSON value in its own pinned file; the helper does not infer a field from arbitrary
raw output, rewrite a review, fill omitted fields or automatically repair schema
or financial errors. Typed API adapters beyond these explicit bindings are not
implemented. Example plan shape (replace every placeholder):

```json
{
  "version":"review_assembly_v1",
  "literal_fields":{"dry_run":true,"mode":"new_version","base_version_id":123},
  "bindings":[
    {"field":"scenario_runs","source":{"path":"original-runs.json","sha256":"<actual digest>","bytes":123}}
  ]
}
```

The helper produces `final-payload.json` and
`final-payload.json.manifest.json`. The manifest preserves source/plan byte
identities and the canonical payload hash. Other modes produce a single bound
report. Existing identical output can be reconciled byte-for-byte; different
content requires a new generation name. A partially successful multi-file
publication does not authorize submission: rerun the exact plan to reconcile the
identical payload and finish its manifest, or report a conflicting file.

Standard output reports actual helper wall time using a monotonic timer, output
receipts, `reader: preparation_tool` in the manifest and
`agent_read_status: not_recorded`. Capture it in a uniquely named receipt file if
you need to publish that call's timing. This measures tool preparation, not agent
reading, source truth, reasoning or analytical completeness.

## Recorded execution measurements

Use existing `record_work_review_event` / `POST /api/review-runs/{run_id}/events`.
An additional `action: measurement` targets a real existing activity ID or the
exact current leased stage node ID returned in `workflow.nodes`. A pending
template stage is not a real invocation. A historical/superseded node cannot
receive new measurements; its already recorded measurements remain historical.

Record a unique `event_id`, exact current revision, `node_id`, `milestone` and
`source`. Supported milestones are:

- `dependencies_ready`, `dispatch_requested`, `host_started`, `host_finished`;
- `output_written`, `local_validated`, `archive_verified`, `delivered`.

These events never complete/start a stage, refresh worker progress, change input
pins, certify a review or authorize a save. Continue ordinary stage/lease and
activity progress events. Measurements after final completion can document
delivery/archive work without extending the completed analytical runtime.

For a contemporaneous coordinator observation, omit `occurred_at`: the server
records its clock as both the observed milestone and recording time.

```json
{"expected_revision":12,"event_id":"author-host-finish-observed-1","action":"measurement","node_id":"actual-author-invocation","milestone":"host_finished","source":"coordinator_observation"}
```

For an actual host/tool receipt, `source` is `host_receipt` or `tool_receipt`,
`occurred_at` is its UTC epoch timestamp, and `artifacts` must contain the verified
managed-archive receipt evidence. The server records `observed_at` separately.
It checks receipt existence/hash/bytes and timestamp shape/plausibility, not
whether the content really proves a host event. Source labels are declarations,
not an automated host integration or proof of independence. A stale/incorrect
receipt must not be used to fill a missing milestone.

Receipt times must be finite numbers no earlier than run creation and no more
than five minutes ahead of the server (clock-skew allowance). Earlier genuine
dependency/dispatch times that predate a target's creation can be reported only
from an actual archived receipt within this run. If the host exposes no receipt
or a marker was not captured, leave that measurement missing; do not infer it
from a stage start or reconstruct it from narrative notes.

Markers are immutable. Reconcile an uncertain request using the identical event
ID/body; changing a marker requires reporting the error and a new explicitly
identified invocation/measurement context rather than silently rewriting history.

The graph inspector displays:

| Interval | Required actual markers |
| --- | --- |
| Ready to dispatch | Dependencies ready → dispatch requested |
| Dispatch to host start | Dispatch requested → host started |
| Observed host span | Host started → host finished |
| Host finish to archive | Host finished → archive verified |
| Local validation to archive | Local validated → archive verified |
| Archive to delivery | Archive verified → delivered |

Missing pairs return `not_recorded` / null. Negative spans return
`clock_inconsistent` / null. Mixed observation/receipt sources are retained for
audit; do not present them as precise host-queue/model-active measurements without
checking the source clocks. Recorded intervals are not automatically additive,
and host span is not CPU/reasoning time. No agent file-read/token telemetry is
invented by this tranche.

## Rollout and validation boundary

Use temporary files/databases and mocked external boundaries for development.
Run the existing suites plus new pinned-file, immutable-output, lossless binding,
invalid-candidate, timestamp/receipt, closed-runtime, retirement and graph tests.
Do not use production evaluations as regression fixtures.

This tranche makes no measured end-to-end speed claim. A new company evaluation,
historical replay or dry run still needs the separately approved experiment.
Adoption retains the full existing role reading and independent analytical gates.

## Narrow administrative dispatch and completed-file handoffs

24 December 2026: optional local `dispatch` and `handoff` operations add file
readiness, early full output-contract references and handling of completed
originals. Full current reading, independent discovery, first-pass isolation,
one finalized variable set and five actual scenario authors remain required.
No shortened role brief, source-summary layer, scheduler, semantic cache or
conversion adapter is added.

These are local CLI formats, not new server capabilities. Use the matching helper
revision; the live capability response alone does not establish CLI support. The
ten canonical methodology files and server contracts are unchanged.

### Prepare a dispatch

Perform the existing live startup check before substantial dispatch. Pin the
actual response and requirements independently declared from the adopted release.
The local command compares those retained files; it cannot refresh observation
freshness, inspect journal dependencies, certify full input coverage or launch work.

```powershell
python tools/review_prepare.py dispatch --root C:\run --file dispatch-a-plan.json --output dispatch-a.json
```

Use the exact plan shape below, replacing all placeholders with actual receipts.
`methodology` requires **all ten complete adopted canonical files**, not the one
illustrative entry. All paths remain beneath `--root`.

```json
{
  "version": "review_dispatch_v1",
  "run_id": "EXISTING_RUN_ID",
  "role": "scenario_a",
  "requirements": {"path":"requirements.json","sha256":"<digest>","bytes":123},
  "capabilities": {"path":"observed-capabilities.json","sha256":"<digest>","bytes":123},
  "methodology": [
    {"path":"BakingMoney_Stock_Analysis_Methodology.md","sha256":"<digest>","bytes":123}
  ],
  "input": {"path":"scenario-input.json","sha256":"<digest>","bytes":123},
  "contracts": [
    {"path":"economic-review.md","sha256":"<digest>","bytes":123}
  ],
  "outputs": [
    {"path":"scenario_a.json","format":"json"},
    {"path":"scenario_a_financials.json","format":"json"},
    {"path":"scenario_a.md","format":"text"}
  ]
}
```

Supply the complete current role input object unchanged. Compare the returned
canonical `input_hash` with the actual invocation's journal/input binding. The
five scenario authors must receive the same complete input. Hash equality or a
dispatch report does not prove reading or independence. For required files
referenced inside that input, explicitly check/supply them through existing
inventory; the helper does not follow arbitrary nested references automatically.

The command checks all four declared required features, startup compatibility,
methodology bytes, pinned inputs/contracts and distinct safe output destinations.
Expected outputs and new dispatch/handoff report destinations use portable flat
managed-archive filenames (ASCII letters, digits, dot, underscore and hyphen, up
to 240 characters). Trailing dots/spaces, Windows device names, directories and
subdirectories are rejected. Existing hard-link aliases to protected files are
rejected by file identity. Input and contract receipts may still use safe relative
subdirectories; the output restriction does not shorten or filter their content.
It retains the complete plan and receipts, and reads each distinct file once per
operation with no cache between operations. The CLI pins the original plan file
and protects it, inputs and the report against expected-output collisions.

### Supply full existing output contracts before dispatch

This table states the **additional supporting reference** required by the local
operation. It is not an exhaustive reading list. Full canonical methodology and
all other current role-reading obligations remain authoritative.

| Existing role names | Full canonical output authority | Required additional contract |
| --- | --- | --- |
| `evidence_assembler`, `omission_auditor`, `evidence_verifier` | Core Evidence Pack methodology: original first passes, eight-topic audit, full claims/source manifest and verifier checks | [work-review-preflight.md](work-review-preflight.md) |
| `variable_evidence`, `variable_challenger`, `variable_impact`, `lead` | Key Variables methodology: complete predecessor coverage, blind reviews, bridges and one finalized set | [agentic-review-provenance.md](agentic-review-provenance.md) |
| `scenario_a` through `scenario_e` | Scenarios methodology and agent-scenario API: original responses, annual models, stresses, rationales and per-share reasoning | [economic-review.md](economic-review.md) |
| `economic_challenger` | Scenario methodology: all-five original models, actual aggregation context and final independent challenge | [economic-review.md](economic-review.md) |

Contracts must come from the matching adopted release. Their supplied pins do not
independently establish that the caller chose the right text. Include exact field
names, units, periods and companion requirements from the full accepted contract.
Existing examples illustrate structure, not suggested financial assumptions. No
partial schema or populated financial template is generated here. Preserve
unexpected findings, dissent, source additions, original narrative and gaps;
never coerce missing information to zero or discard findings outside a template.

### Check completed originals promptly

Historical `handoff` rechecks the exact original dispatch plan, requirements,
capability observation, ten methodology files, full contracts, complete role input
and every supplied original/companion. It retains that dispatch's feature set;
later feature adoption does not require rewriting historical files. This is a
read-only structural check, never permission to dispatch on obsolete features.
Fresh `dispatch` continues to require all currently adopted features. Changed
historical bytes, missing contracts, altered inputs and malformed outputs still
fail. For an explicitly blocked untracked pre-durability invocation, follow the
separate legacy validation-only reconciliation in `work-review-recovery.md`;
a successful handoff alone cannot reopen or complete its journal stage.

```powershell
python tools/review_prepare.py handoff --root C:\run --file handoff-a-plan.json --output handoff-a.json
```

```json
{
  "version": "review_handoff_v1",
  "dispatch": {"path":"dispatch-a.json","sha256":"<digest>","bytes":123},
  "outputs": [
    {"path":"scenario_a.json","sha256":"<digest>","bytes":123},
    {"path":"scenario_a_financials.json","sha256":"<digest>","bytes":123},
    {"path":"scenario_a.md","sha256":"<digest>","bytes":123},
    {"path":"additional_findings.json","sha256":"<digest>","bytes":123}
  ]
}
```

The helper rechecks the dispatch report, original plan where recorded and current
input/methodology/contract pins. Every expected output is required; all supplied
additional originals are retained. JSON receives strict syntax/finite-value
checking, text must decode as UTF-8, and binary companions receive identity checks.
Additional `.json` files are parsed too. Conflicting files, edited inputs and
malformed JSON are rejected without repairing or rewriting originals.
Additional original outputs use the same portable naming rule; use an explicit
mapping to flat original filenames rather than silently dropping a companion.

`files_ready_for_role_validation` is not passed role-schema or financial validation,
factual approval, author completion or archive verification. Run the existing full
role-specific structural and substantive checks, resolve findings, upload originals
and verify archive receipts before ordinary stage completion. Financial problems
return to their author; no balancing values or automatic economic repairs are
introduced. Missing expected files require explicit existing recovery/revision,
not removal from the declared contract to make a handoff pass.

### Coordinate ready work and measure useful milestones

Prioritize ready independent authors over optional packaging. After actual host
completion is confirmed, a free slot may run the next ready author while the
coordinator checks/archives finished originals. A free slot does not complete the
previous journal stage. Retain all dependencies and archive gates; the final
economic verdict still requires all five originals and actual context. No new
scheduler, capacity increase or research deadline is introduced.

Use the existing journal for available invocation-level `dependencies_ready`,
`dispatch_requested`, `host_started`, `host_finished`, `output_written`,
`local_validated`, `archive_verified` and `delivered` observations. Add no per-field
or routine per-file measurement events. Continue required stage/progress events.
Serialize journal mutations with current revisions and reconcile conflicts.
Coordinator observations use server time; actual host/tool timestamps require
archived receipt evidence. Leave absent markers unknown and separate validation,
archive and delivery from host time.

Reported helper elapsed time starts inside CLI main, excluding Python/import
startup; it is not model time or end-to-end review duration. File checks and
journal transport add overhead. Measure critical-path duration, format repairs
and handoff delay before claiming a benefit. Material evidence discovery is useful
analytical work even if it extends a review. These local checks establish neither
a speed gain nor equal analytical quality.

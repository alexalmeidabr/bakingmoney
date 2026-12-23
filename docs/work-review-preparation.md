# Mechanical preparation, execution measurements and quality risk controls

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

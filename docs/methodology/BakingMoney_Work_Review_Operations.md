# BakingMoney Work review operations

## Isolated full re-evaluation

Follow [fresh_review_v1](../fresh-review.md) for new full re-evaluations.
Confirm compatibility and adopt the policy before dispatch. The administrator
checks the selected and latest versions and retains history separately. Require
empty isolated contexts through discovery, three reviews, lead, A-E and the
economic audit. Use run-local IDs, full originals and the fresh preflight.
Under the same validation lease record fresh_aggregate, fresh_seal and only
then fresh_lineage. Submit the exact final preview after complete comparison.
A late omission holds publication. Follow the existing approval, committed-save,
readback and recovery rules. The saved-list procedure below applies to older
pinned and other authorized routes.
For fresh reviews the isolated role contract also takes precedence over saved-ID examples in supervisor and controller guidance. Require complete run-local coverage, hold a mismatched helper and keep all other gates.

**Workflow visibility update: 18 December 2026.** Follow [../work-review-graph.md](../work-review-graph.md) to record additional real agent invocations, coordinator/system operations and hash-bound file handoffs through the existing journal event endpoint. Existing stage/lease events and analytical gates remain mandatory. Publish generated Markdown and reusable outputs as they become available. Activity records supplement the journal; they never replace stage validation or save authorization. Older reviews retain their original recorded history and disclose missing activity/handoffs.

**Full v2 Work submissions.** The scoring rubric does not select the economic contract. Dry run and save require typed `economic_review` and bound financial identities and review records. Default to `economic_review_v1`. Only explicitly adopted operating `economic_review_v2` adds asset coverage. Financial-sector models stay on v1. Hold unsupported or conflicting cases. Only a tracked, server-verified original pre-rollout validation qualifies for the historical exception, without new certification. See [contract](../economic-review.md#effective-economic-contract) and [source adoption](../project-sources.md).

**Economic safeguards** (`economic_safeguards_2026_12_17`) remain mandatory. Follow startup and the applicable contract. Keep substantive coordinator review and independent challenge. Analysts verify source truth, independence and realism. Verify live settings and treat dated calibration and implementation as history. No change to scoring, aggregation, ratings, Linear or save authority.

Operational protocol, 8 December 2026. Apply alongside the analytical methodology. This protocol changes execution and recovery, not scoring, evidence standards, required independent roles, scenario probabilities, rating or allocation rules.

## Targeted challenge, news or update

Use [targeted review v1](../targeted-review.md) for new supervised, read-only
work. Follow [Challenge Review](BakingMoney_Challenge_Review_Methodology.md)
and retain the News Monitoring pilot with its targeted supplement. Verify
the exact ticker chat, cutoff, methodology and current saved case. Queue new
developments separately. Preserve triage, the three independent impact opinions
when required, three proposals, separate reconciler and lead disposition.

Keep intake and final decision separate. When changes remain plausible, complete
the normal independent evidence and variable stages below. Compare one verified
freeze by predecessor and field. A changed variable requires five independent
scenarios once, the server aggregate, actual independent model audit and final
dry run. If every edit falls away, record the reason and close without a valuation.
Hold unresolved findings or model-only issues. Never save read-only work.
Report actual milestones while work proceeds. Preserve historical single-decision
journals on their original contract.

## Begin and checkpoint a full review

For the first duration-optimization tranche, follow
[mechanical preparation and quality risk controls](../work-review-preparation.md).
Use pinned, lossless local preparation to catch structural problems before
dispatch, and record available execution milestones separately from stage spans.
Missing host/read/queue observations remain unknown. This does not shorten role
reading, reuse semantic verification, remove roles or replace any preflight.

Before substantial work, follow [../work-review-preflight.md](../work-review-preflight.md).
Read deployed capabilities and compare contract versions and all ten exact adopted
methodology hashes. Reconcile mismatches before dispatch; never silently change
historical pins. The API create helper requires `--requirements` and checks before
creating a run. Direct MCP orchestration must perform the same startup comparison.
Preserve the successful receipt as an audit artifact.

After the two evidence first passes and candidate reconciliation, check the complete
verifier input through `/core-evidence/candidate-preflight` before dispatching the
claim verifier. This is structural readiness, not evidence approval. Retain the full
candidate, claim ledger, original outputs, inventory and manifest in every invocation.
The independent verifier and final evidence preflight remain required.

Use the BakingMoney MCP connection to read the selected analysis and latest version. Pin the symbol, selected/latest base version ID, research cutoff and methodology hashes. Start one company per batch controller. Create a durable run with `POST /api/review-runs`, supplying a unique `run_id` (letters, digits, underscores or hyphens), `symbol`, `base_version_id`, `input_hashes` (named SHA256 digests) and `save_required` (true for an authorized save; false for a read-only pilot). Use the same ID to reconcile an uncertain create, rather than starting another review. The app rejects another active run for the same company and rejects a stale Base at creation. Closing a run does not terminate external agents.

Before delegating substantial work, verify the artifact folder is writable and a tiny script executes. Give each real agent its role, exact common inputs, input hashes and an output file contract. Write JSON or scripts through a file-editing tool, then invoke short commands. Never put a full evidence pack, reviewer JSON or a valuation bridge into a Windows command argument. Do not switch to a new unverified runtime merely to write a file.

Keep originals. Completed artifacts need JSON syntax, role/ID coverage and input-hash checks, plus the stage's substantive analytical checks. Compute SHA256 and byte size from the actual file. Use atomic writes (`tools/review_run.py` provides `atomic_json`) so partial output cannot be mistaken for a checkpoint. Paths in the run journal must be relative to the run directory, use forward slashes, and cannot escape through `..`, absolute paths or symlinks.

## Required stage journal

This table gives shared dependencies. Apply [fresh](../fresh-review.md) discovery, seal and lineage gates or the [targeted](../targeted-review.md) intake, proposals and final decision as required. Do not mark unused stages complete. No targeted scenarios until a verified edit survives.

| Stage | Required predecessors |
|---|---|
| `evidence_assembler`, `omission_auditor` | None; independent first passes |
| `evidence_verifier` | Both evidence first passes |
| `evidence_preflight` | Verifier |
| `variable_evidence`, `variable_challenger`, `variable_impact` | Evidence preflight; independent role reviews |
| `lead` | All three variable reviewers; one finalized set |
| `variables_preflight` | Lead |
| `scenario_a` through `scenario_e` | Successful preflight on the exact adjudicated set and all route gates, including the targeted comparison where applicable. Five real independent agents |
| `scenario_validation` | All five scenario agents; financial identities, final Base reconciliation and API dry run |
| `save` | Scenario validation; authorized save only |
| `readback` | Save; independently read the resulting version |

A read-only scenario review completes after validation. Targeted no-change and supplement closures retain their own terminal records without valuation. A saving run completes after readback. Completing a journal stage is an execution record, not proof of analytical truth. The existing evidence, key-variable and submission validators still apply. A key-variable-only pilot should not pretend to be a completed full review; retain its partial journal or explicitly close it with an explanation.

For each event, first read `GET /api/review-runs/{run_id}` and use its `revision` as `expected_revision`. Send events to `POST /api/review-runs/{run_id}/events`. Use a unique `event_id` and retain the exact event body when retrying an uncertain event; exact replay does not apply it twice. Do not reuse an event ID for different content.

Start example, in a JSON file or structured MCP body:

```json
{"expected_revision":0,"event_id":"assembler-start-1","stage":"evidence_assembler","action":"start","agent_id":"actual-agent-id","input_hash":"<64 lowercase hex characters>"}
```

The literal hash placeholder must be replaced with the real digest. A start returns a unique `lease_id` in the stage state. Include that token on every heartbeat, progress, completion, failure or block event; an obsolete worker cannot publish to a replacement's stage even if it refreshes the run revision. Record progress with `action: progress` and a new substantive `message`, such as a source checked or a completed financial identity. `heartbeat` records liveness only. A successful `complete` event includes `artifacts: [{"path":"assembler.json","sha256":"<actual digest>","bytes":1234}]`. Save completion also needs `saved_version_id` and the API receipt's `submission_hash`. A readback completion needs that same `saved_version_id`; the app checks its submission hash, company and pinned Base lineage against the recorded receipt. All mutation events use optimistic revisions; refresh after a 409 instead of overwriting siblings' updates.

## Monitor and recover

The lead should give the user a meaningful update about every 60 seconds while work is active. Ask workers for milestones when a stage runs for several minutes. Do not wait silently for every sibling to finish. Default monitoring thresholds are a warning after 180 seconds without substantive progress and blocked after 300 seconds, even if heartbeats continue. Thresholds can be set at run creation, based on measured stage needs; do not treat genuine ongoing research as failed merely because the whole stage takes several minutes.

Status is computed independently from persisted progress timestamps. A local supervisor can poll it even while a separate worker is stuck. It does not launch/cancel tools or guarantee a chat message can be delivered while ChatGPT itself is blocked. Use supported host cancellation before claiming a worker stopped. If a blocking tool cannot be cancelled, report the limitation and preserve the other artifacts. Never silently create a replacement for a possibly still running mutating worker.

Record `fail` or `block` with the specific error. Retry only the failed role, with a precise changed recovery action and a maximum of two attempts per stage. Retrying blocked work requires `worker_stopped: true` after the host actually confirms termination. Transient source reads can use bounded backoff; deterministic errors (206, malformed JSON, HTTP400, hash mismatch) must be corrected rather than repeated unchanged. Preserve independent first passes and use only the targeted analytical follow-up allowed by the methodology.

Before resuming, verify every accepted artifact digest against its file. Missing/changed output is not a valid checkpoint. If a stage input changes, stop affected workers, record `invalidate` at the earliest affected stage with the reason and `new_input_hash`, and rebuild it and its descendants. The replacement must start with that pinned hash. Independent unaffected siblings remain accepted; prior events remain in the journal. Changing global methodology/research pins requires `invalidate` with `stage: all` and genuinely changed `input_hashes`; a narrow stage cannot replace global pins while preserving incompatible evidence. Unchanged-input invalidation preserves the attempt budget. A journal is not permission to reuse stale evidence after a new filing or changed cutoff.

## Local helper

Use short commands. The helper uses a local checkpoint database with `--db`, or the app journal through loopback HTTP with `--api`. Do not maintain two independent journals for the same run. In ChatGPT Work, prefer direct MCP journal calls when local HTTP is restricted; the artifact helpers can still verify local files. No helper calls a model or starts an independent agent.

```powershell
python tools/review_run.py create --api http://127.0.0.1:8080 --file run.json --requirements requirements.json
python tools/review_run.py event --api http://127.0.0.1:8080 --run RUN_ID --root .\review-output --file event.json
python tools/review_run.py resume --api http://127.0.0.1:8080 --run RUN_ID --root .\review-output
python tools/review_run.py supervise --api http://127.0.0.1:8080 --run RUN_ID --timeout 600
```

The supervisor prints status at most ten seconds apart and exits with code 2 on blocked/failed work or its own deadline. It does not repeat analytical work or send messages to the user. Run it in a separate host process if it must observe a blocked tool. The coordinator remains responsible for user-facing updates and factual recovery decisions.

## Commit and reconcile

Preserve the exact validated full payload. Submit `dry_run: true` through the Work-agent endpoint, inspect it, then submit the identical analysis changing only `dry_run` when saving is authorized. `compact_receipt=1` is an optional query parameter that omits the large returned `analysis`; it does not change the submitted analysis or idempotency hash. Read the saved version separately through MCP and check the expected company, variable fields, evidence/provenance, actual retained runs, probabilities and expected price before recording readback completion.

If a save response is lost, reconcile the selected/latest version and persisted payload before retrying. The existing importer recognizes an identical saved payload; preserve the exact numeric/JSON representations because its submission replay hash remains representation-sensitive. Never re-run all agents or create a different save merely because a response was not visible. A stale-version 409 needs reconciliation; it is not a transient error to bypass.

## Separate in-app AI jobs

The app's own analysis creation, scenario reruns, recent-event checks and earnings watchpoint AI actions return HTTP202 with a job ID and `status_url`. Poll `GET /api/jobs/{id}`. One bounded worker executes those jobs; ordinary health/status requests remain on the HTTP loop. The browser automatically waits for the original final response. Repeated requests with the same `X-Request-ID` (or JSON `request_id` for MCP callers) reconcile the same job. Use a new key only for genuinely new work.

On server restart, unfinished jobs are marked interrupted and are never automatically repeated. A worker with no progress for five minutes is shown as blocked, not killed. It may still finish. Inspect any saved result before manually starting another job. Polling timeout or loss of a browser tab does not cancel a job. Each individual status read is bounded as well as the overall poll. The browser reconnects outstanding jobs on reload and offers Check status and Clear after reconciliation controls for terminal work; clearing does not start a new job. `GET /api/jobs?request_id=...` resolves a request whose acceptance response was lost. Existing Work-agent submissions remain synchronous validation/import operations; do not replace a Work review with the in-app AI job system.

Current [resource admission](../http-concurrency.md) permits unrelated writes and uses one dedicated TWS connection worker. Reconcile conflicts before retry. The following queue-wide exclusion and separate worker connection are historical. The current TWS worker owns the broker connection. Monitoring and reconciliation duties still apply.

 While an in-app AI job is queued/running, ordinary business edits/saves/restores are rejected with 409 so existing long-running calculations cannot delete a newer draft or race a backup restore. Journal/status reads and updates use a separate operations database and remain available. The worker uses its own IB client connection rather than sharing an event-loop-bound connection with the HTTP thread. Monitoring failures cannot enter the business analysis error path; a worker that loses durable bookkeeping stops accepting new work and requires reconciliation.

Company detail shows journal progress only for reviews whose coordinator reports it. An empty panel means no recorded run, not evidence that a hidden review is healthy or finished. Completed reviews remain visible as completed records. The application is a status store and in-app worker, not a remote supervisor for ChatGPT agents.

## Required managed evaluation archive

For new reviews, follow `docs/evaluation-archive.md` in the repository. Create
`POST /api/evaluations/{symbol}/{run_id}` with the same run ID, starting version,
original cutoff and methodology hashes before substantial work. Persist every finished
Markdown file and reusable artifact through `/files`, computing SHA256 and byte size from
actual bytes. Verify completed upload receipts before recording stage completion. For
archive-enabled runs the journal rejects completion if registered file hashes/sizes do
not match. Use portable flat filenames shared with the journal; keep corrected outputs
under new names. The local sync helper uploads an explicit mapping; use structured MCP
uploads if local HTTP is unavailable. Save ChatGPT checkpoints as an additional recovery copy.

After the valuation save and independent readback, upload the version-named full report,
Core Evidence Pack, finalized key-variable review, scenario results and audit artifacts.
For `new_version`, call `/accept` with the actual saved version ID, submission hash and
four component references. This foundation accepts base-version submissions only; for
`add_to_existing`, retain the files without publishing an accepted baseline. External
overlays are explicitly outside base-document coverage. Reused components require an accepted source and explicit continued-validity
explanation. Never accept blocked/partial work or select a baseline by timestamps. If
archiving fails after save, finish the archive without resaving the valuation. Reports
must distinguish analysis-save success from archive completion. A read-only pilot retains
its files but does not publish an accepted saved-version baseline.

Pre-existing reviews can continue under their original journal contract. Restored unfinished
runs have `restore_reconciliation_required`; verify the version, original pins, artifacts
and host-confirmed stopped workers, then record `reconcile_restore` with a reason and
`worker_stopped: true` before retrying stages. Closing is still allowed and does not cancel agents.

## Required economic artifacts — 17 December 2026

Pin `economic_safeguards_2026_12_17` and the actual updated methodology hashes for new full reviews using this revision. Do not retroactively label older reviews compliant. A resumed run retains its original pins unless changed through the existing full invalidation/recovery protocol; an upload of new instructions alone does not alter an in-flight run's accepted inputs.

Use the existing stages; this policy does not create unsupported API stage names. Preserve these portable flat files, or a manifest explicitly mapping equivalent names:

| Artifact | Stage and minimum content |
| --- | --- |
| `growth_trajectory.json` | Evidence: comparable periods, operating/revenue/profit/cash metrics, source locators, adjustments and limitations |
| `cash_reconciliation.json` | Evidence: reported/unadjusted/adjusted cash bridge, recurrence, investment/SBC treatment and normalization uncertainty |
| `base_recovery_review.json` | Lead: provisional annual Base, forecast-versus-trajectory gaps, recovery evidence/timing/funding, delayed-recovery calculations and falsifiers |
| `scenario_a_financials.json` through `scenario_e_financials.json` | Corresponding scenario stage: agent-owned annual Bear/Base/Bull operations, cash, debt/liquidity, claims, shares, valuation, equations and assumptions |
| `economic_challenge.json` | Scenario validation: independent challenger ID and input hashes; per-run and aggregate findings, persistence/delay tests, terminal cash/concentration and outlier review |
| `economic_gate_receipt.json` | Scenario validation: artifact manifest, scoped arithmetic results/tolerances, lead resolutions, final Base reconciliation and unresolved material count zero |

These are analytical companion artifact filenames, not individual top-level submission fields. New full v2 submissions must also carry the typed `economic_review` contract in [../economic-review.md](../economic-review.md). Preserve original companions and bind their lossless typed representation; do not rewrite raw agents. Cross-reference immutable companions in assumptions/reconciliation text and journal/archive receipts. Include the deployed financial-output contract in agent inputs from the start.

Before completing a stage, verify artifact syntax, real agent identity, source/model linkage, input hashes, byte size and SHA256, plus its substantive checks. Upload finished outputs through the supported managed evaluation archive and verify receipts where archive-enabled; read-only pilots retain files but cannot publish an accepted saved-version baseline. Persist original/corrected outputs separately. These files supplement the existing accepted component documents and do not introduce a fifth acceptance component.

If the economic gate identifies a changed input, invalidate the earliest affected stage using existing semantics and rerun affected work; preserve independent unaffected artifacts. A finding is not closed by rewriting an original agent response, removing a lower-valued run, or changing the target in submission JSON. Missing/failed role work must be reported, not relabeled as independent review. Keep route limits and required independent revalidation. Hold if correction would need another targeted group, exceed a budget or retune sealed work.

The coordinator must not complete `scenario_validation` or advance to authorized `save` while required economic artifacts or material resolutions are missing. The server enforces the typed numeric and bound-review contract; the coordinator remains responsible for source truth, real independence and economic realism. Dry run may be used diagnostically to inspect aggregation, but its success never closes an economic finding. Record separate `economic_challenge`, `payload_preparation` and `final_dry_run` activities as described in [../work-review-preflight.md](../work-review-preflight.md). Freeze the final resolved payload, validate it, then save the identical payload changing only `dry_run` when authorized; independently read back and finish archive acceptance. Archive failure after save is recovered without a second valuation save.

# BakingMoney v2 agentic-methodology reinforcement

**Full v2 Work submissions.** The scoring rubric does not select the economic contract. Dry run and save require typed `economic_review` and bound financial identities and review records. Default to `economic_review_v1`. Only explicitly adopted operating `economic_review_v2` adds asset coverage. Financial-sector models stay on v1. Hold unsupported or conflicting cases. Only a tracked, server-verified original pre-rollout validation qualifies for the historical exception, without new certification. See [contract](../economic-review.md#effective-economic-contract) and [source adoption](../project-sources.md).

**Economic safeguards** (`economic_safeguards_2026_12_17`) remain mandatory. Follow startup and the applicable contract. Keep substantive coordinator review and independent challenge. Analysts verify source truth, independence and realism. Verify live settings and treat dated calibration and implementation as history. No change to scoring, aggregation, ratings, Linear or save authority.

**Historical case and saved-list procedure.** Keep the common analytical and evidence gates. For [fresh reviews](../fresh-review.md) use run-local drivers without saved material until seal, all five authors and separate administrative lineage. [New targeted cases](../targeted-review.md) require the final comparison. Earlier prompts, company values and examples are historical, never a new launch or Project instruction update.

 Date: 7 December 2026. Decision specification for the paused company batch.

## Decision
The five-year-outcome scoring rubric and additive support formula do not need revision on the evidence from NBIS. The failure was execution/provenance: v38 saved a 29-variable set without promoting or explicitly superseding the separate 24-variable finalized shadow review; five scenario runs were real but did not receive the exact pack later saved, and the saved assumptions were paraphrased. The API's structural preflight was successful but cannot establish that the three reviewer roles or lead adjudication occurred. A fresh read-only NBIS reviewer rehearsal produced 29 records from each of three independent roles on one score-blind input hash, but 19 neutral-boundary disagreements and overlap/Base issues blocked finalization. No new scenarios or save followed.

## Before resuming new company saves

### 1. Clarify the Project/AGENTS orchestration rule
Add this exact intent to the BakingMoney Project instructions (the agent cannot silently edit the Project's uploaded source documents):

> For every full v2 company review, create one dated, source-checked Core Evidence Pack and reconciled provisional economic Base. Launch three independent, score-blind key-variable *reviewers* with the same input: evidence, challenger, and conditional financial impact. They review every saved predecessor but do not each create a final set. Preserve their separate records. The lead resolves material disagreements by evidence, records lineage and reasons, checks overlap and calibration, runs the Base-relative preflight, then freezes exactly one set. Stop before scenarios if the lead has not resolved material issues. Give five independent scenario agents the exact same frozen pack and variable set; preserve their raw outputs. Reconcile the aggregate Base with the scoring Base. Use the Work-agent dry run, inspect it, then save the identical payload except dry_run only when requested. Read back the stored version. Do not use the in-app legacy rerun as a substitute.

This resolves the apparent tension between “do not use multiple agents to generate competing key-variable sets” and the methodology's three independent *reviewer* roles. The existing ordinary in-app prompt may stay legacy; Work reviews must explicitly select the v2 rubric and route. A dedicated Work full-review instruction is safer than relying on an implicit mode in a dual-purpose saved prompt.

### 2. Add an auditable v2 submission contract
For a full v2 save, bind the following to the selected base_version_id and persist them with the resulting version (or a linked immutable review record):
- Input manifest: symbol, evidence as-of, canonical evidence-pack hash, provisional Base and hash, exact saved predecessor ID/text set, rubric version, redaction declaration (historical scores/rating absent from reviewer input).
- Three distinct role artifacts: reviewer role, run ID, input hash, full per-ID first-pass records and completion time. The financial reviewer gives conditional Importance, not a second likelihood score. The challenger scores independently before seeing the evidence reviewer's scores. A role label alone is not a reviewer record.
- Lead artifact: per-ID adjudication of material disputes (including crossed neutral threshold), wording/score/category/lineage changes, explicit source check, overlap disposition, one final-set hash, and an explicit unresolved-issue count of zero. A prior shadow draft must either be current and match or be explicitly superseded with a reason; never silently select a different score file.
- Five separate scenario run artifacts by default: agent run ID, the same evidence-pack hash and final-set hash, and the raw output. Preserve exactly the assumptions and prices/probabilities the agents returned; canonical JSON normalization is acceptable, editorial rewriting is not.
- Final Base reconciliation: named revenue, normalized owner cash, capital needs, net debt/cash and diluted shares for the provisional Base and each run/aggregate, with lead explanation of differences. A material changed hurdle sends the affected claims back to review.

Software can validate presence, schema, hashes, ID coverage, payload equivalence, stale bases, rubric tags, and unchanged dry-run-to-save fingerprints. It cannot prove an agent was genuinely independent or that a 2031 economic assumption is true; the lead must attest to those after reviewing evidence. The API should expose the manifest/reviewer/lead/run references on readback. A new version without them should be labeled unverified rather than treated as a fully audited v2 run.

### 3. Make the gate fail closed in the batch coordinator
The coordinator must stop *before* calling five scenario agents if any material reviewer disagreement, Base mismatch, missing or overlapping effect, or source-integrity issue remains unresolved. It must stop *before* saving if any required role artifact or shared hash is absent, if it substituted a different final set, if the raw agent JSON differs from the submitted run, or if the final Base diverges materially. A structural `ready_for_analyst_review` preflight response is necessary but not lead approval.

The Batch chat should print a compact gate receipt per company: selected version ID, evidence-pack hash, three reviewer run IDs and counts, lead final-set hash/dispute resolution, five scenario run IDs and retained count, preflight result, dry-run result, reconciliation, save result and readback. If a role is unavailable, state the actual number and hold the full-review save for an explicit exception; do not simulate runs.

### 4. Repair the NBIS rehearsal and certify one complete dry run
The current latest base is NBIS v38/ID939. The 24-variable shadow draft is tied to v37 and cannot be applied directly; its merges/removals are a candidate for lead review, not an automatic overwrite. Resolve the 19 neutral-boundary disputes and the impact review's wording/overlap issues against v38, validate the saved Q3 source link or replace it with a working primary source, and freeze one reviewed set with current IDs. Run the current-base preflight. Then give five genuinely independent scenario agents precisely that dated pack and final set, preserve raw runs, reconcile the Base, submit `dry_run:true`, and verify that the selected version remains ID939. No live NBIS successor is needed to certify the dry-run mechanics.

## Acceptance tests
| Test | Expected |
| --- | --- |
| Complete three-role, five-run NBIS read-only rehearsal with identical pinned hashes and resolved lead record | Preflight ready; API dry-run returns v2 support, five submitted runs, retained/outliers disclosed, agent probabilities, expected price; selected version stays ID939. |
| Missing evidence/challenger/impact record or one reviewer omits a predecessor | Gate rejects before scenarios. |
| Reviewer sees historical scores/rating or uses a different evidence hash | Gate rejects blind/common-input claim. |
| Unresolved crossed-neutral or Base/overlap challenge | Gate rejects final-set freeze. |
| Stale shadow draft or selected version changes | Gate rejects/restarts on latest base; no silent remapping. |
| Scenario agent receives changed pack/set; duplicate/simulated agent; raw output changed in payload | Gate rejects before API submission. |
| Material aggregate Base difference | Targeted variable reassessment, new preflight and affected scenario reruns before dry-run success where authorized. Hold if a seal, targeted group limit or budget prevents correction. |
| Save differs from validated dry run beyond dry_run | Reject; no new version. |

## File/prompt touch points
- Project instructions/AGENTS: explicit three-reviewer stage, one final set, five scenario stage and fail-closed receipts.
- `BakingMoney_Stock_Analysis_Methodology.md` and the shared/key-variable/scenario source files: clarify stage order and canonical pack/record requirements without changing the v2 scoring definition. These uploaded Project source documents need a clearly identified manual replacement after any local edit.
- Saved Work prompt or coordinator instruction: explicit v2 mode and role orchestration; leave ordinary in-app legacy default intact during the pending rating/allocation transition.
- BakingMoney server and Work-agent API documentation: v2 manifest, validation/readback and negative tests. Keep the API's existing 1–20 technical run capacity for legitimate exceptions; require five in the default coordinator gate.

**Historical decision (7 December):** rating and allocation calibration were separate later decisions. Both were subsequently approved on 16 December; the current references are [rating-v2.md](../rating-v2.md) and [linear-v2.md](../linear-v2.md). The provenance correction above remains a historical record.

## 17 December supplement: economic realism before submission

The historical NBIS decision above remains a record of the December 7 provenance correction. This supplement applies to new reviews pinned to the updated safeguards; it changes no scoring rubric or rating/allocation formula.

The full workflow now also requires sourced growth/cash history, an annual provisional Base with supported recovery assumptions, one lead-finalized variable set, five agent-owned annual financial models, and an independent final economic challenge. Give every role the same relevant artifacts/hashes and preserve its original response. The challenger must test actual scenario outputs, cash/financing/share identities, persistent weakness, terminal cash valuation, expected-value concentration and economic effects of outlier removal. The lead closes findings before save under the Shared methodology and Work Review Operations artifact contract.

Do not infer realism from a structural receipt, shared hashes or five-agent agreement. Do not replace current adverse trajectory with assumed normalization without evidence, timing, funding and falsifiers. Do not fix a high ranking by imposing a target or probability. Use the applicable typed contract in [economic-review.md](../economic-review.md), including the noncommitting context binding, typed financial models, independent challenge and final dry run/save/readback. The server validates numeric identities and bound review records; the coordinator still checks sources, real independence and economic realism. Preserve original companion artifacts through supported journal/archive routes and keep the aggregation algorithm unchanged.

Publishing updated source copies requires replacing the Project's attached files; saving a Library revision alone does not change uploaded instructions. Synchronize repository/saved-prompt copies through a reviewed change and pin the actual adopted documents. Preserve in-flight run pins and historical analyses.

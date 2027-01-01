# Work-agent scenario submission

For [fresh_review_v1](fresh-review.md), bind the supervised work_review_run_id
and fresh_review in the packet, proof and request. Use run-local driver_id fields
and the matching preflight. Omit historical IDs and removals from the analytical
request. Obtain the actual read-only context and seal the independent audit
before adding the separate fresh_lineage mapping. Only new_version is eligible.
Reproduce all five originals, model findings and aggregate before dry run and
again before an explicitly approved publication.

Before substantial dispatch, compare adopted contracts and methodology hashes with
`GET /api/work-review/capabilities`; see [work-review-preflight.md](work-review-preflight.md).
Candidate readiness is available before independent claim verification. Neither
startup nor candidate receipts replace the final evidence preflight, typed
economic review, independent challenge or final Work-agent dry run.

**Full v2 Work submissions.** The scoring rubric does not select the economic contract. Dry run and save require typed `economic_review` and bound financial identities and review records. Default to `economic_review_v1`. Only explicitly adopted operating `economic_review_v2` adds asset coverage. Financial-sector models stay on v1. Hold unsupported or conflicting cases. Only a tracked, server-verified original pre-rollout validation qualifies for the historical exception, without new certification. See [contract](economic-review.md#effective-economic-contract) and [source adoption](project-sources.md).

**Economic safeguards** (`economic_safeguards_2026_12_17`) remain mandatory. Follow startup and the applicable contract. Keep substantive coordinator review and independent challenge. Analysts verify source truth, independence and realism. Verify live settings and treat dated calibration and implementation as history. No change to scoring, aggregation, ratings, Linear or save authority.

## Economic safeguards: deployed enforcement and analyst obligations

For new full v2 reviews using `economic_safeguards_2026_12_17`, require both original companion financial artifacts and the applicable typed submission contract in [economic-review.md](economic-review.md). Supply its supported `economic_review` field in the final dry run/save. Do not invent journal stages, alter raw scenario responses or change probabilities to simulate compliance. Only the server-verified tracked historical-continuation path may preserve an original pre-deployment submission without the new typed review; its receipt does not claim new economic validation.

Current `review_provenance` validation checks shared hashes, roles, predecessor coverage, raw-output equivalence and supplied lead assertions. `final_base_reconciliation.consistent` and its explanation are not an annual financial-model validator. A successful dry run is structural/calculation validation, not an independent economic approval.

Before the resolved dry run/save, archive growth/cash history, annual models, recovery/downside/terminal checks, the independent economic challenge and lead resolutions. Obtain the noncommitting economic context and bind the typed contract to exact original model outputs, aggregation and independent challenge. The deployed server validates and persists numeric identities and bound records; source truth and economic realism remain analyst obligations. Continue exact dry-run-to-save equivalence, optimistic lineage checks and independent readback. Old versions remain readable with their original validation meaning.

This policy preserves five independent runs by default, median aggregation/outlier configuration and versioned probability rules. Any change to those algorithms, zero-equity scenario representation or rating/Linear formulas is a separate explicit code decision. Do not change them through documentation claims. Historical versions retain their original rubric and validation meaning; inspect the deployed model/settings for current rating/allocation behavior.

## Operational tracking and response size

Follow [Work review operations](methodology/BakingMoney_Work_Review_Operations.md) to create a pinned `/api/review-runs` journal, report stage/agent progress and resume verified artifacts. These records do not replace the evidence/provenance checks or authorize a save. `/api/jobs` tracks separate in-app AI actions; it does not generate Work-agent reviews.

An optional `?compact_receipt=1` omits the large `analysis` object from a successful import response; all calculation receipts and the saved `version_id` remain. The default response is unchanged. Independently read back `/api/analysis/{symbol}?version_id={saved_id}` after saving. Keep the exact validated request for recovery if a response is lost; identical imports already have replay protection.

In-app analysis creation, scenario reruns, recent-event checks and earnings watchpoint AI actions now return HTTP 202 with a job ID and status URL. Poll `/api/jobs/{id}` for its `result.status_code` and `result.data`. Supply a stable `request_id` in the JSON body (or `X-Request-ID` header) when reconciling an uncertain request. A server restart marks unfinished jobs interrupted; no mutation is repeated automatically. A blocked job may still finish, so inspect status and saved data before retrying.

`POST /api/analysis/{symbol}/agent-scenarios` imports independently prepared scenario runs. It does not call OpenAI or use BakingMoney's in-app AI worker. The symbol must already have an analysis; `base_version_id` is required and must belong to that symbol.

## Destinations

| mode | key_variables | Result |
| --- | --- | --- |
| `new_version` | Supplied: full analysis; omitted: scenario-only refresh with the base version's variables | Creates a new immutable analysis version with the submitted runs. The probability calculation depends on the versioned score rubric. Existing overlays remain attached to their original versions. |
| `add_to_existing` | Must be omitted | Creates a weighted external scenario set on the selected version and recalculates its final overlay in one transaction. Requires `title` and `external_weight`. The original internal scenarios remain intact. |

`scenario_runs` must contain 1-20 valid independent Bear/Base/Bull sets. Five is the Work conversation's default, not a hard API requirement. Each run needs `assumptions`, three named scenarios with positive ordered prices, and probabilities. The API applies the current validation, median outlier screen, median low/high aggregation, and mean retained probabilities. Legacy versions use the configured AI/backend probability blend. Explicit `five_year_outcome_v2_2026_12_07` versions use the retained agent probabilities without the legacy backend calculation. It persists every submitted run with the new version; for an external set, it stores the individual runs and outlier flags alongside the aggregate and recalculated overlay. API cardinality does not relax supervision. Fresh and scenario-triggering targeted reviews require all five independent authors. Never simulate an unavailable role.

## Versioned five-year outcome scoring

Before defining the provisional economic Base for a full v2 Work review, run
`POST /api/analysis/{symbol}/core-evidence/preflight` with the Core Evidence
Pack and its `evidence_provenance` record. Follow the three agent prompts and
the request contract in [Core Evidence Pack methodology](methodology/BakingMoney_Core_Evidence_Pack_Methodology.md).
Send the returned normalized pack and the same evidence record with the full
scenario dry run and save. The server revalidates both and requires the same
pack hash in the variable and scenario review trail. Version readback exposes
`evidence_provenance`, `evidence_provenance_receipt` and
`evidence_provenance_status`.

Legacy analysis versions are labeled `legacy_directional_v1` without changing their scores or decision calculations. A full v2 Work-agent review declares `"score_methodology": "five_year_outcome_v2_2026_12_07"` at submission level and on **each** variable. Confidence and conditional Importance must be 1-10 in 0.1 increments. This is a complete rescore of every retained variable, with predecessor IDs, specific justifications and removals on saved-list routes. For fresh work submit only run-local drivers through audit, then supply the separate exhaustive administrative mapping after seal. A scenario-only successor inherits its Base version's rubric; an existing external overlay cannot change it. Downgrades to legacy are rejected.

Fresh reviews follow the [isolated preflight and seal](fresh-review.md) and omit saved lineage and removals from the analytical packet. Both routes require exact preflight and final Base reconciliation. Stop on any conflict with a seal, targeted group limit or correction budget. The saved-list v2 submission also requires `key_variable_review_packet`: the exact complete packet sent to `/api/analysis/{symbol}/key-variables/preflight`, with `base_version_id` equal to the submitted Base, every predecessor accounted for, and no blocking issues. Its ordered claims, types, categories, scores, lineage and removals must match the submission. For a new version, `final_base_reconciliation` must contain `{"consistent": true, "explanation": "..."}` explaining why the finalized scenario Base still matches the economic Base used to score claims; a material discrepancy requires revised claims, preflight and scenario runs before that attestation. These checks validate structured assertions and cannot independently establish that the analyst's economic Base is correct.

Full v2 Work-agent reviews also require a `review_provenance` trail in the
dry run and save: three score-blind reviewer artifacts, one lead adjudication
record, exact common evidence/final-set hashes, and raw output for each
independent scenario run. See [the provenance contract](agentic-review-provenance.md).
The API structurally validates the trail and returns a compact receipt; it
cannot prove independent reasoning or the economic truth of the submissions.
Earlier v2 versions without the trail read back as `unverified`. Legacy and
scenario-only requests are not changed by this full-review requirement.

The response includes `score_methodology`, `support_calculation_version` and `support_preview` (`additive_support_v2_2026_12_07`). The support is an unbounded evidence index, not a probability or the legacy weighted confidence average. Legacy confidence averages and differences are null for a v2 analysis. Analysis and Positions show the new version's valuation, support and current [v2 rating](rating-v2.md); invalid required rating inputs yield `Pending data`. When v2 is active, Action Plan decisions use the latest analysis under [Linear v2](linear-v2.md), with `summary.decision_basis` set to `latest_analysis_linear_v2`. `pending_allocation_data_symbols` identifies incomplete or incompatible allocation inputs; the old calibration lists remain empty compatibility fields for v2. Legacy-only portfolios retain the legacy engine. In-app Re-run Scenarios on a v2 version is blocked; use this versioned Work-agent route.

Set `dry_run: true` to validate and calculate the submitted scenario set without writing. In `add_to_existing` mode, the preview's `scenario_set_expected_price` is for the *new set only*; the final weighted overlay price is returned after a committed submission. A current-price override is permitted for a new version; adding to an existing version uses its stored price. A revised key-variable set requires `new_version`.

The older-Base option is an API concurrency feature. It cannot override current supervised admission, a targeted comparison against the same Base or a read-only restriction. For `new_version`, preferably send `expected_latest_version_id` from the initial GET in both the dry run and the save. It is an optimistic concurrency check, separate from `base_version_id`: a deliberate review can use an older base while still asserting which version is currently latest. Older clients may omit it; the save then requires `base_version_id` to still be latest. If another version is saved before this request, the save returns HTTP 409 and creates nothing. Replaying an *identical* saved request returns its original `version_id` and saved preview with `already_saved: true`, even if settings or a newer version have changed. The request fingerprint ignores only `dry_run`; changes to any other field are a distinct submission. Run the same payload for dry run and save, changing only `dry_run`. Text resembling a broken UTF-8 decoding is rejected in either mode with the field path, before any write. The Work MCP bridge reads UTF-8 JSON-RPC bytes; restart the tunnel after updating that bridge.

An identical `add_to_existing` retry returns the previously saved external set with `already_saved: true`, without adding its weight again. A different external set is checked against the current total weight inside the save transaction. Both save modes return HTTP 409 if the selected version's price changes while the submission is being calculated; refresh the analysis and dry run again. A new version also checks inherited company, business, and key-variable text for encoding corruption before saving.

If the external set was subsequently edited, a retry returns its current scenarios, expected price, and total external weight. A manual scenario edit clears the original agent-run provenance, so the retry no longer presents the old agent assumptions or probability details as belonging to the edited set. The final overlay may be marked stale until recalculated.

For a full analysis with revised variables, `core_evidence_pack` is required: send the same factual pack prepared in Work chat for the agents. BakingMoney checks its structure and symbol, then records it with the new version. For scenario-only new versions and `add_to_existing` external sets, the pack is optional; when supplied, it is validated and stored with the new version or external set. When omitted, neither inherits the base version's pack. Explicit business-model and summary values must be nonblank, following the existing BakingMoney validator. The API does not independently verify the truth or freshness of facts in a supplied pack.

For `new_version` with a Core Evidence Pack, `core_evidence_generated_at` may be supplied as an ISO 8601 timestamp with a timezone, such as `2026-11-30T12:00:00Z`. It is rejected in other modes or without a pack.

Example:

```json
{
  "mode": "new_version",
  "base_version_id": 852,
  "expected_latest_version_id": 852,
  "dry_run": true,
  "current_price": 150.49,
  "core_evidence_pack": {
    "symbol": "NVDA",
    "as_of": "2026-11-30",
    "reporting_context": {
      "latest_reporting_period": "Q3 FY2027",
      "latest_release_date": "2026-11-17",
      "material_facts": ["Illustrative fact from the company filing."]
    },
    "guidance_and_outlook": [], "segment_and_operating_facts": [],
    "cash_flow_and_balance_sheet": [], "capital_structure_and_dilution": [],
    "material_recent_developments": [], "valuation_context": [],
    "sources": []
  },
  "key_variables": [
    {"variable": "A material five-year business outcome", "type": "Bullish",
     "driver_category": "Core Driver", "confidence": 5, "importance": 9,
     "source_variable_ids": [123], "justification": "Revised confidence after the latest filing."}
  ],
  "removed_variables": [
    {"source_variable_id": 124, "justification": "No longer a distinct material driver."}
  ],
  "scenario_runs": [
    {
      "symbol": "NVDA",
      "assumptions": "Five-year thesis and key constraints.",
      "scenarios": [
        {"name": "Bear", "price_low": 50, "price_high": 90, "probability": 30},
        {"name": "Base", "price_low": 185, "price_high": 301, "probability": 50},
        {"name": "Bull", "price_low": 450, "price_high": 630, "probability": 20}
      ]
    }
  ]
}
```

**Saved-list example.** Fresh work requires at least six distinct material drivers and reconciles every predecessor separately after seal. The example's single variable and predecessor IDs are illustrative; a full analysis must supply at least six material variables and account for **every** key variable in the selected base version. Each resulting row has `source_variable_ids` and `justification`. Use a single base row ID and an empty justification only if text, type, driver category, confidence and importance are all unchanged. Explain every modified row, including any change of type or category. Use an empty ID array and a reason for a new variable. For a split, repeat the predecessor ID on each resulting row and justify both. For a merge, list all predecessor IDs on the resulting row and justify the combination. Put deleted IDs and reasons in `removed_variables`; they are saved as snapshots outside the active table. The API rejects unknown IDs, missing dispositions, conflicting retained/deleted IDs, and missing reasons in both dry runs and saves. Legacy versions remain readable without backfilled reasons.

The analysis response provides `change_summary` for each key variable and removed variable, calculated from saved predecessor IDs and verified new-variable provenance. It lists changed text, Bullish/Bearish type, Core/Potential category, confidence and importance before the separate `justification`. For legacy rows without trustworthy lineage, it states that prior change details are unavailable rather than labeling them as additions. The app's review dialog displays this change summary before the explanation. For a changed variable, write the rationale for the specific change; avoid repeating the field changes in prose unless needed for clarity.

Legacy Confidence and Importance both accept 0.1 increments from 0 to 10; legacy Importance also affects backend scenario probability weights. For a full review, show the prior and proposed calculations with their rubric labels. If related Bull and Bear variables both change, explain the independent evidence for each and the combined effect. The earlier calibration hold was historical. Use the applicable v2 rating and Linear rules described above, with live settings. Keep both separate from forecasts.

### Chat report after a re-evaluation

After saving, read back the new version for `new_version`, or the updated overlay and its base version for `add_to_existing`. In the chat summary, show every materially changed, added or removed variable with its **Bullish/Bearish type** and Core/Potential category, its prior and final scores, the exact changed field(s), and the reason. For splits and merges, identify each predecessor; do not describe only the confidence delta when text, type, category or importance also changed. Include a compact **prior → new** table for effective Expected Price, Upside, Core Bull/Bear/Net Confidence and Potential Bull/Bear/Net Confidence. Use the values read back from BakingMoney, and show each version's current-price basis when it differs. Explain material changes in valuation assumptions and probabilities separately; do not attribute expected-price changes to key-variable scoring alone. For a read-only dry run, label the new values as a preview and do not imply that they were saved.

Manual prices are temporary. A successful direct IB market-data quote during Analysis price refresh replaces the manual price and recalculates the selected version's price-dependent metrics. A failed request or portfolio/historical fallback keeps the manual price.

## Delete one analysis version

`DELETE /api/analysis/{symbol}/versions/{version_id}` removes exactly the specified version and its scenarios, key variables, and pass records through database foreign keys. It returns the remaining analysis with the newly selected version. It refuses to remove the last version, a version used by saved edits, or a version referenced by another version's base or variable lineage (HTTP 409); a wrong symbol/version pair returns 404. It leaves remaining IDs and version numbers unchanged, so deleting version 8 while version 9 exists leaves a gap. Deleted version numbers are never reused by later saves. Back up the database before deleting a production version. `DELETE /api/analysis/{symbol}` is a different route that removes the entire symbol.

Manual key-variable saves and JSON imports use the same fields and validation. Drafts saved before change-review fields existed can still be edited in the app and rerun. Editing one preserves its legacy status and unknown lineage; the resulting version records that it came from a legacy draft rather than inventing predecessor IDs or reasons. The legacy continuation flag is accepted only for an existing pre-review draft of the same version. When copying a legacy draft for review or opening its JSON import template, `base_version_key_variables` supplies the saved row IDs as reference; map the draft rows to them explicitly before a reviewed import. New drafts and JSON imports must provide the complete review. The built-in full analysis receives the saved variable IDs and must provide the same review. Scenario-only new versions copy the saved variables unchanged and do not require new explanations. For `add_to_existing`, omit `key_variables` and `current_price`, and provide e.g. `"title": "Work analysis 2026-11-30"` and `"external_weight": 0.4`. You can include `core_evidence_pack` to record the agents' factual context with the external set. Existing external weights plus the new weight must not exceed 1.0.

## BakingMoney's own Re-run Scenarios action

This is the separate in-app legacy route. Never use it for Work submissions or to bypass a v2 restriction.

The existing `POST /api/analysis/{symbol}/rerun-scenarios` retains its default behavior: with `{"version_id": 852}`, it creates a new version. The in-app Re-run Scenarios controls now ask whether to create a new version or add the generated runs as a weighted external set on the selected version. The latter sends `{"version_id": 852, "destination": "add_to_existing", "external_title": "BakingMoney re-run 2026-11-30", "external_weight": 0.5}` for a 50% weight. The UI converts its percent input to a fraction before submission, including the 1% case. BakingMoney's own evidence generation and scenario passes still run, but no new version is created. The external set stores the generated evidence and pass records, and its overlay is recalculated in the same transaction. Saved key-variable edits require a new version, so the add-to-existing choice is rejected before AI generation.

When editing the title or weight of an external set in the UI, its stored pass/evidence provenance is preserved. Changing the scenario prices or probabilities clears provenance that no longer describes the edited values. The existing all-outlier fallback still aggregates all valid runs, but now reports them as retained. Probability inputs summing to 100 treat an individual value of `1` as 1%.

# Work-agent scenario submission

`POST /api/analysis/{symbol}/agent-scenarios` imports independently prepared scenario runs. It does not call OpenAI or change the existing BakingMoney rerun routes. The symbol must already have an analysis; `base_version_id` is required and must belong to that symbol.

## Destinations

| mode | key_variables | Result |
| --- | --- | --- |
| `new_version` | Supplied: full analysis; omitted: scenario-only refresh with the base version's variables | Creates a new immutable analysis version with the submitted runs and current BakingMoney probability calculation. Existing overlays remain attached to their original versions. |
| `add_to_existing` | Must be omitted | Creates a weighted external scenario set on the selected version and recalculates its final overlay in one transaction. Requires `title` and `external_weight`. The original internal scenarios remain intact. |

`scenario_runs` must contain 1–20 valid independent Bear/Base/Bull sets. Five is the Work conversation's default, not a hard API requirement. Each run needs `assumptions`, three named scenarios with positive ordered prices, and probabilities. The API applies the current validation, median outlier screen, median low/high aggregation, mean retained probabilities, and configured AI/backend probability blend. It persists every submitted run with the new version; for an external set, it stores the individual runs and outlier flags alongside the aggregate and recalculated overlay.

Set `dry_run: true` to validate and calculate the submitted scenario set without writing. In `add_to_existing` mode, the preview's `scenario_set_expected_price` is for the *new set only*; the final weighted overlay price is returned after a committed submission. A current-price override is permitted for a new version; adding to an existing version uses its stored price. A revised key-variable set requires `new_version`.

For a full analysis with revised variables, `core_evidence_pack` is required: send the same factual pack prepared in Work chat for the agents. BakingMoney checks its structure and symbol, then records it with the new version. For scenario-only new versions and `add_to_existing` external sets, the pack is optional; when supplied, it is validated and stored with the new version or external set. When omitted, neither inherits the base version's pack. Explicit business-model and summary values must be nonblank, following the existing BakingMoney validator. The API does not independently verify the truth or freshness of facts in a supplied pack.

For `new_version` with a Core Evidence Pack, `core_evidence_generated_at` may be supplied as an ISO 8601 timestamp with a timezone, such as `2026-11-30T12:00:00Z`. It is rejected in other modes or without a pack.

Example:

```json
{
  "mode": "new_version",
  "base_version_id": 852,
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
     "driver_category": "Core Driver", "confidence": 5, "importance": 9}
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

The example's single key variable is illustrative; full analysis must supply the six or more material variables required by the existing validator. For `add_to_existing`, omit `key_variables` and `current_price`, and provide e.g. `"title": "Work analysis 2026-11-30"` and `"external_weight": 0.4`. You can include `core_evidence_pack` to record the agents' factual context with the external set. Existing external weights plus the new weight must not exceed 1.0.

## BakingMoney's own Re-run Scenarios action

The existing `POST /api/analysis/{symbol}/rerun-scenarios` retains its default behavior: with `{"version_id": 852}`, it creates a new version. The in-app Re-run Scenarios controls now ask whether to create a new version or add the generated runs as a weighted external set on the selected version. The latter sends `{"version_id": 852, "destination": "add_to_existing", "external_title": "BakingMoney re-run 2026-11-30", "external_weight": 0.5}` for a 50% weight. The UI converts its percent input to a fraction before submission, including the 1% case. BakingMoney's own evidence generation and scenario passes still run, but no new version is created. The external set stores the generated evidence and pass records, and its overlay is recalculated in the same transaction. Saved key-variable edits require a new version, so the add-to-existing choice is rejected before AI generation.

When editing the title or weight of an external set in the UI, its stored pass/evidence provenance is preserved. Changing the scenario prices or probabilities clears provenance that no longer describes the edited values. The existing all-outlier fallback still aggregates all valid runs, but now reports them as retained. Probability inputs summing to 100 treat an individual value of `1` as 1%.

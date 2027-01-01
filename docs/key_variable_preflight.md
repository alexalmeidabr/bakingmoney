# Read-only key-variable preflight

`POST /api/analysis/{symbol}/key-variables/preflight` is a read-only check
available through the Work-agent HTTP/MCP bridge. It does not change company
variables, scenarios, ratings, allocation or prompt settings.

For formal Work readiness require the three complete reviews and lead adjudication before formal
preflight. Inspect and bind the receipt before releasing scenarios under the
appropriate route. Private checks, stored drafts and structural readiness
cannot replace those gates. [Fresh reviews](fresh-review.md) use an isolated
Base, full run-local driver coverage and the matching fresh packet instead of
the saved-ID shape and examples below. Never expose saved claims before seal.

## Saved-list and initial analysis inputs

The request must identify the latest saved `base_version_id` for an existing
company (or `null` for a new company). A mismatch returns HTTP 409. Submit
the complete proposed variable set (at least six distinct material claims).
For an existing company, each saved variable ID must occur as a predecessor
or in `removed_variables` with a reason. A retained claim may use
`source_variable_id` (one ID) or `source_variable_ids` (for mergers/splits,
with `lineage_reason`); a new claim uses no predecessor. A removed record is
`{"source_variable_id": 456, "justification": "Why it is no longer a distinct material claim."}`.
The
caller supplies a dated and manually reconciled common economic Base because
the app cannot extract structured owner-cash assumptions reliably from saved
free-text scenario narratives. The endpoint cannot verify that a supplied
metric is a truthful transcription of that narrative.

Example:

```json
{
  "symbol": "XYZ",
  "base_version_id": 42,
  "methodology_version": "five_year_outcome_v2_2026_12_07",
  "base_case": {
    "as_of": "2026-12-07",
    "metrics": {
      "replacement_cash": {"value": 15, "unit": "USD billion per year"}
    }
  },
  "key_variables": [{
    "source_variable_id": 123,
    "variable_text": "At comparable output, annual replacement cash is below $12B by 2031.",
    "variable_type": "Bullish",
    "driver_category": "Core Driver",
    "confidence": 6,
    "importance": 9,
    "score_methodology": "five_year_outcome_v2_2026_12_07",
    "review": {
      "base_relative_valuation": "above",
      "outcome_test": "Annual replacement below $12B by 2031 at comparable output.",
      "base_comparisons": [{
        "metric": "replacement_cash",
        "stated_base_value": 15,
        "operator": "<",
        "threshold": 12,
        "unit": "USD billion per year"
      }],
      "economic_effect_keys": ["replacement_owner_cash"],
      "confidence_reasoning": "New fleet observations weakly support the complete 2031 hurdle.",
      "value_bridge": "Lower annual cash replacement raises normalized owner FCF per diluted share.",
      "funding_and_dilution": "The higher owner cash is net of funded replacement and unchanged shares."
    }
  }]
}
```

The example illustrates one record; an actual company submission must include
at least six distinct material variables and, for saved lists, complete saved-ID disposition.

For a qualitative outcome, use `base_comparisons: []` with a substantive
`qualitative_base_difference` that says how five-year owner value differs
from Base. A Confidence of exactly 5 needs `neutral_basis` set to
`no_usable_evidence` or `balanced`. Variables sharing an
`economic_effect_keys` entry each need an `overlap_resolution` that
explains independent cash effects, mutually exclusive paths or a planned
consolidation. If numeric thresholds have an additional condition not
represented by `base_comparisons`, explain it in
`qualitative_base_difference`.

The response contains `status: needs_review`, blocking `issues` with
variable indices and source IDs, and `support_preview: null` until these
declarations are complete. When ready, the response returns
`ready_for_analyst_review` and the versioned additive support preview.
Readiness is **not approval or a save**: a lead analyst must verify the
evidence, the Base transcription, materiality, review explanations,
uncaptured overlap, and complete wording before using a set. Preflight
cannot semantically determine whether two different sentences count the
same economics, or whether a qualitative claim is genuinely above Base.
No current live score or legacy rating threshold can be replaced by this
preview.

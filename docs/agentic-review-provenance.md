# Full v2 Work-agent review provenance

## Fresh full reviews

For [fresh_review_v1](fresh-review.md), the saved-list shape and hash below
are replaced by the source-backed run-local packet, driver_id coverage and
the hash of {fresh_review, key_variables}. Bind the marker in the proof,
retain all three complete reviewer originals and the isolated lead's exact
freeze, and require five scenario agents. Record predecessor linkage only
after sealing the actual aggregate, audit and adjudication. Preserve all
other structural, evidence and analytical requirements. For explicitly adopted operating v2, the fresh
contract still controls the lead and author packets. Never add
`removed_variables` or saved variable IDs. Each scenario input contains exactly
`fresh_review`, `core_evidence_pack`, `base_case`, `key_variables` plus
`economic_contract_adoption` and `asset_inventory` for operating v2 only.
Keep all mandatory files, citations, manifests and originals as separate
dependencies. Preserve the fresh lead output, hash and all v2 checks.

## Saved-list provenance

A full `five_year_outcome_v2_2026_12_07` submission with revised key variables
now requires `review_provenance` in both the dry run and save. Scenario-only
successors and legacy submissions retain their existing API behavior. This
is a structural audit trail, not proof of analyst independence or economic truth.

The score-blind reviewer input is canonically constructed from the submitted
Core Evidence Pack, the preflight packet's `base_case`, the selected base
version's saved variable ID/text/type/category (without scores), symbol and
base version ID. Its SHA-256 is calculated over UTF-8 JSON with sorted keys,
compact separators and no ASCII escaping. `pack_hash` applies the same
canonical encoding to the exact submitted Core Evidence Pack.
`final_set_hash` hashes
`{"key_variables": payload["key_variables"], "removed_variables": [...]}`.
Use `agentic_review_provenance.canonical_hash` and
`blind_reviewer_input` to construct these values before submission.

```json
{
  "review_provenance": {
    "input_hash": "<sha256>",
    "pack_hash": "<sha256>",
    "final_set_hash": "<sha256>",
    "reviewers": [
      {
        "role": "evidence",
        "run_id": "independent-run-1",
        "input_hash": "<same score-blind input hash>",
        "blind_first_pass": true,
        "records": [
          {
            "source_variable_id": 123,
            "proposed_confidence": 5,
            "evidence_for": [],
            "evidence_against": [],
            "reasoning": "Evidence and missing evidence for the complete five-year outcome."
          }
        ]
      },
      {
        "role": "challenger",
        "run_id": "independent-run-2",
        "input_hash": "<same score-blind input hash>",
        "blind_first_pass": true,
        "records": ["<one structured record for every predecessor ID, same confidence/evidence fields>"]
      },
      {
        "role": "financial_impact",
        "run_id": "independent-run-3",
        "input_hash": "<same score-blind input hash>",
        "blind_first_pass": true,
        "records": [
          {
            "source_variable_id": 123,
            "proposed_importance": 8,
            "value_bridge": "Conditional funded owner cash to per-share value.",
            "reasoning": "Why this exact outcome is financially material."
          }
        ]
      }
    ],
    "lead": {
      "unresolved_issue_count": 0,
      "final_set_hash": "<same final set hash>",
      "base_reconciliation": "How the selected version and common economic Base agree.",
      "source_review_notes": "Source dates, links and material facts were checked.",
      "decisions": [
        {"source_variable_id": 123, "reasoning": "Evidence-based disposition of the claim."}
      ]
    },
    "scenario_agents": [
      {
        "run_id": "scenario-independent-1",
        "pack_hash": "<same evidence-pack hash>",
        "final_set_hash": "<same final set hash>",
        "raw_response": "{\"symbol\":\"XYZ\",\"assumptions\":\"...\",\"scenarios\":[...]}"
      }
    ]
  }
}
```

The example arrays are abbreviated. Every reviewer and lead decision must
cover **every saved predecessor ID exactly once**, including merged and
removed predecessors. The three role IDs must be distinct. Each scenario
agent artifact must match the corresponding submitted `scenario_runs` item
as parsed JSON, including its exact assumptions, ranges and probabilities.
Five scenario agents remain the default; fewer or more need a nonblank
`agent_availability_exception`. The Work coordinator must disclose the
actual number of agents and decide whether to continue; the server cannot
infer user communication from a string.

The validator rejects missing records, mismatched common inputs, changed
final variables, duplicate run IDs, unresolved lead issues and edited raw
scenario outputs. It cannot verify that a citation is true, that reviewers
were genuinely blind, that a reported decision resolves the economics, or
that the 2031 Base is plausible. The lead must do those checks before
asserting `unresolved_issue_count: 0`.

The dry-run response includes a compact `review_provenance_receipt`.
A saved version returns the full submitted artifact and receipt via
`GET /api/analysis/{symbol}`. Earlier v2 versions without this contract,
including NBIS v38, report `review_provenance_status: unverified`.
New structurally validated versions report `structurally_validated`.
Do not infer that the latter is an investment endorsement.

Submit the identical payload for dry run and save, changing only
`dry_run`. The existing submission fingerprint already enforces idempotent
retries; a changed artifact changes the fingerprint. Legacy rating and
allocation rules are unchanged.


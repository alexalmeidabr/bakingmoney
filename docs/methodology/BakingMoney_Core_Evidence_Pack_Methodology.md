# BakingMoney Core Evidence Pack methodology

Under [fresh_review_v1](../fresh-review.md), start with issuer identity, cutoff,
current public sources and neutral scope. Rebuild the business description,
operating and cash histories, source manifest and factual claims without earlier
packs, chats or judgments. Retain independent assembly, omission discovery,
source capture, verification, limitations, adverse evidence and successful
preflight. Keep the new provisional annual Base separate from observed facts.

**Economic safeguards update: 17 December 2026 — `economic_safeguards_2026_12_17`.** These are mandatory analytical requirements for reviews using this revision. They do not change score rubrics, scenario aggregation, rating/Linear formulas or save authorization. The deployed server requires the typed `economic_review_v1` contract in addition to the coordinator's substantive review; follow the current economic-review contract and Work review startup protocol. Historical calibration/implementation statements below remain dated context; verify the live model and settings rather than treating an old snapshot as current.

**Active server contract (alignment reviewed 22 December 2026):** new full v2 Work submissions must include the versioned `economic_review` contract in [../economic-review.md](../economic-review.md). The server enforces typed financial identities and bound review records in both dry run and save. Analysts remain responsible for source truth, real independence and economic realism. See the [Project Source adoption guide](../project-sources.md) for the current source set, compatibility check and historical-version rules.

## Required growth and cash trajectory — 17 December 2026

The assembler must prepare `growth_trajectory.json` and `cash_reconciliation.json` alongside the compact pack. These are review-artifact filenames, not new top-level API fields. Material factual conclusions must also appear in the existing pack fields/claim ledger, with primary anchors and derived calculations; a companion file cannot hide unsupported facts outside verification.

Normally collect eight comparable quarters and available annual history for each material business engine, latest guidance, and guidance revisions where relevant. Use the reliable available history when fewer comparable periods exist. Record period, units, metric definition, source/locator, reported versus derived status and missing/recast data. Distinguish:

- Activity/volume, price or take rate, gross revenue and economically retained revenue.
- Organic versus acquired/divested growth, currency, changing perimeter and mix.
- Margins, operating profit/EBITDA, operating cash, required investment and cash conversion.
- Reported outcomes, guidance and other forecasts; annual, year-to-date and standalone-quarter periods.

Classify trajectory as accelerating, stable, decelerating, declining or indeterminate, with comparable periods and counterevidence. Declining growth is distinct from declining revenue/profit. Seasonality, acquisitions entering the comparison period and a single weak quarter cannot alone establish durable deterioration. Do not label reported volume as organic when the issuer provides no comparable organic series. If necessary use a documented qualitative assessment rather than invented precision.

Reconcile operating cash to unadjusted FCF, adjusted FCF and a separately labeled owner-cash estimate for matching periods. List each material adjustment, cash/noncash classification, economic recurrence and basis for normalization. Repeated integration/acquisition costs require assessment, not automatic exclusion or automatic identical treatment. Include software/equipment investment, customer acquisition, working-capital timing, cash interest/taxes, minority cash, prepayments and SBC as relevant. Show ranges where normalized cash is uncertain; assumptions are not verified reported facts.

The omission auditor independently challenges missing periods, perimeter/currency explanations, margin/cash divergence and claimed nonrecurrence. Use the existing eight coverage topics: trajectory belongs within reporting/operations, and cash reconciliation within cash/funding/capital topics. Do not invent a ninth API topic. The verifier checks supporting factual claims, source periods, denominators and calculations. The lead records gaps and downstream modeling effects. Hypothesized recovery and target valuations belong in the provisional Base, not in the factual pack.

Apply this stage to full v2 Work reviews. One evidence assembler and one omission auditor take independent first passes. A third agent verifies the reconciled candidate against the sources. The lead reviews the sources, closes material findings, and freezes one common pack.

## Coordinator and agent prompts

Read the selected BakingMoney version for context and pin the company, symbol and research date. Build a source inventory from the issuer and regulator. Check the latest release, financial statements, footnotes, exhibits, guidance and material later announcements. Record stable document identities, accessible URLs and publication dates. Group mirrors of the same disclosure by document identity. Give each first-pass agent the same original source inventory with the symbol and research date. Keep prior scores, targets and the other agent's draft out of their inputs. Allow both to discover additional sources.

**Prompt for the evidence assembler.** Build the concise, thesis-neutral factual pack for this company as of the provided date. Open primary sources and check the latest filing and relevant exhibits. Tag each material entry as reported fact, management guidance, announced but unrealized, derived fact, or third-party context. For each entry return its exact wording, period, units, source ID, precise section/table locator, and a short source detail. For a derived fact record the calculation and cite the inputs. Include favorable and adverse evidence based on materiality to five-year per-share economics. Return `draft_pack`, `draft_claims`, `findings` and any newly located sources as structured output.

**Prompt for the independent omission auditor.** Start from the original source inventory and look for later or missing primary disclosures. Read the financial notes and exhibits directly. Independently check the eight coverage topics in the contract. For each provide a supported coverage disposition. Extract material facts, balances and discrepancies with period, units and source locations. Pay particular attention to economic cash generation, working capital, capex, contractual commitments, leases, debt maturities, prefunded warrants, convertibles, equity issuance, segment losses, acquisitions, and ownership interests where relevant. Return `coverage`, `findings` and newly located sources as structured output. The lead compares these findings with the assembler's draft.

The lead compares both first passes, opens material source passages, and incorporates supported findings. It assigns each issue a distinct disposition and records economically material gaps with their modeling impact. The pack is the factual input. The provisional economic Base is created separately after evidence preflight.

**Prompt for the claim verifier.** Review the exact candidate pack, its claim ledger, both first-pass outputs, and the final source manifest. Reopen the sources, check each claim's wording, date, period, units, denominator and attribution, and recompute factual derivations. Confirm assumptions and promotional statements are not stated as reported outcomes. Review flagged omissions and source freshness. For each claim return its path, status and reasoning. Mark missing support, contradictions and uncertainty explicitly. Return `checks` and `findings` as structured output.

Keep all three original structured outputs and real run IDs. The assembler and omission auditor should run independently. The verifier needs both first-pass outputs and the candidate it is asked to verify. If a claim or its anchor changes, have the verifier review the updated candidate and retain the resulting output. A material unknown may become a documented gap with its downstream effect. An unsupported material statement must be removed or corrected. Stop if a role is unavailable, the sources disagree on a material fact, or the verifier cannot support a material claim. Report the specific missing role or unresolved issue.

## Read-only evidence preflight

First check candidate readiness as described in [../work-review-preflight.md](../work-review-preflight.md).
Submit the complete six-part verifier input to `/core-evidence/candidate-preflight`
before the independent verifier starts. It checks structural references without
certifying facts or replacing the verifier. Preserve the exact full input and its
hash. Corrected candidates get new filenames and newly bound complete inputs.
The three-role evidence preflight below still applies after verification.

Send `{"core_evidence_pack": {...}, "evidence_provenance": {...}}` using
`POST /api/analysis/{symbol}/core-evidence/preflight` or the MCP preflight tool.
Use the returned normalized pack and the exact submitted evidence record in the later Work-agent dry run. The receipt checks structure and the consistency of the submitted record. The lead verifies the source content and relevance.

After a pass, record the pack hash. Build and reconcile the provisional five-year Base from clearly labeled assumptions. Send that Base and the frozen pack to the three score-blind key-variable reviewers. Send the same pack and frozen variable set to the five scenario agents. If a material disclosure changes the pack, recheck the affected claims, then revisit any affected Base, variables and scenarios before submission. For a scenario-only refresh, the coordinator can reuse the audited pack after checking for newer material disclosures. A full v2 Work submission requires the audited pack and its evidence record.

## API contract

The existing `core_evidence_pack` schema carries the compact factual summary. The top-level `evidence_provenance` object carries these fields.

| Field | Required content |
| --- | --- |
| `pack_hash` | SHA-256 of the normalized pack using `canonical_hash` in `agentic_review_provenance.py`. |
| `source_manifest` | Objects with `source_id`, `document_id`, `url`, `source_type`, `published_on`, `checked_on`, boolean `primary`, and `status` of `accessible`, `unavailable`, or `superseded`. Dates use YYYY-MM-DD. Every source in the pack requires a matching accessible entry and publication date. For reads and checks, use the pack's declared research cutoff. Record equivalent mirrors with the same document ID. |
| `research_source_ids` | IDs in the order given to the independent first-pass agents. Additional documents in the final manifest can come from either agent's research. |
| `claims` | One row per pack entry, indexed by JSON pointer. Include `path`, exact `text`, `kind`, `period`, `units`, and `anchors`. An anchor includes `source_id`, `location` and `source_detail`. Reporting period and release date each get their own row. |
| `agents` | One artifact per role with `role`, distinct `run_id`, `input_hash` and the original parsed JSON `output`. |
| `lead` | `pack_hash`, integer `unresolved_material_count` of zero, `resolutions` and explicit `gaps`. |

Claim kinds are `reported_fact`, `management_guidance`, `announced_unrealized`, `derived_fact` and `third_party_context`. Use `not applicable` for a genuinely inapplicable unit or period. Include `calculation` for derived facts. Reported facts and company guidance need at least one accessible primary anchor. For each source use the most precise locator that supports the whole claim.

Roles and output shape:

| `role` | Required artifact fields and output |
| --- | --- |
| `assembler` | `independent_first_pass: true`. Output has `draft_pack`, `draft_claims` covering that draft, and `findings`. |
| `omission_auditor` | `independent_first_pass: true`. Output has `coverage` and `findings`. Coverage rows have `topic`, `status` (`reviewed`, `gap`, `not_applicable`), and `detail`. Reviewed topics also list accessible `source_ids`. |
| `claim_verifier` | Output has `checks` (one `path`, `status`, and `detail` per final claim) and `findings`. Final `checks` must all be `supported`. |

Use all eight coverage topics:

- `reporting_and_guidance`
- `operations_and_segments`
- `cash_flow_and_capex`
- `funding_debt_and_leases`
- `capital_structure_and_dilution`
- `contracts_and_customers`
- `acquisitions_and_investments`
- `other_material_developments`

Each finding has an `id` and `detail`. Resolve every reported finding with a `finding_ref` of `role/id`, a `disposition` of `corrected`, `dismissed_with_evidence`, or `disclosed_gap`, and the supporting resolution `detail`. A disclosed gap references its `gap_id`. Gaps have `id`, `detail` and `modeling_impact`. Add `topic` for gaps from the coverage audit. Send empty arrays when there are no findings or gaps.

Use the Python helpers in `evidence_provenance.py` to calculate the hashes from the actual inputs:

1. First-pass agents both use `canonical_hash(evidence_research_input(pack, seed_manifest))`, with `seed_manifest` containing the original manifest entries in `research_source_ids` order.
2. The verifier uses `canonical_hash(evidence_verifier_input(research_input, pack, claims, assembler_output, auditor_output, final_manifest))`.
3. The lead and the evidence record use `canonical_hash(pack)`. The variable and scenario review provenance must use the same value.

The preflight returns the normalized pack and an `evidence_provenance_receipt`. The full Work-agent endpoint revalidates the inputs during dry run and save. A saved full v2 review exposes the artifact and receipt on version readback. For a full v2 review saved before this contract, readback shows `unverified` for evidence provenance.

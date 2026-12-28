# Explicit nonoperating-asset coverage and existing-review compatibility

Policy `economic_contract_coverage_v1` adds opt-in `economic_review_v2` for
operating companies. It supplements `docs/economic-review.md`; **every existing
v1 financial, source, role, funding, Base, stress, original-output and independent
challenge requirement remains** except the expressly expanded cash/asset bridge.
Financial-sector models retain v1; they cannot silently adopt this operating-only
extension. No prices, scenarios, asset values, dates, taxes or scores are inferred.

The original v1 contract, receipts, exact-save retries and historical meanings
remain available. Neither deployment nor capability discovery adopts this policy
for any run. The ten canonical methodology hashes are unchanged by this release.
This supporting document is separately pinned in each adopting run.

## Explicit adoption before new compatible work

Discover `economic_contract_coverage_v1`, supported `economic_review_v2` and this
exact document's SHA256 through `/api/work-review/capabilities`. The default
`economic_review_version` stays v1 for old clients. New startup requirements select
v2 and explicitly require this feature. GET
`/api/review-runs/{run_id}/economic-contract` (named MCP tool
`get_economic_contract_compatibility`) is a read-only plan, never approval.

Archive and separately retrieve/compare these exact policy bytes. Archive a JSON
manifest with **exactly**:

```
version: economic_contract_coverage_v1
run_id: existing current run
base_version_id: original Base
input_hashes: complete unchanged original map (including contextual pins)
from_version: economic_review_v1
to_version: economic_review_v2
document: {path, sha256, bytes} for these exact archived policy bytes
reason: explicit nonempty explanation and economic scope
revalidation_stages: [variable_evidence, variable_challenger, variable_impact,
  lead, variables_preflight, scenario_a, scenario_b, scenario_c, scenario_d,
  scenario_e, scenario_validation]
```

POST the existing events route with stable `event_id`, current
`expected_revision`, `action: adopt_economic_contract`, and the manifest receipt
as `manifest`. Server validation runs under archive-lock then operations-writer
order, reconciles actual committed results (even missing journal save receipts),
checks original identity/pins and policy bytes, holds restore/host uncertainty,
and rejects affected active/reserved authors or running activities. Closed,
abandoned and already-saved runs cannot change contracts. Exact event replay is
idempotent; a changed replay conflicts. Adopt only with user authorization for
this economic scope. No trusted external host or autonomous dispatch is installed.

Adoption records an immutable additive `economic_contract` entry. It does NOT
invalidate anything, clear a blocker, migrate a source/cutoff/Base, complete a
stage, refund an attempt, add an evidence amendment, approve analysis or authorize
a save. Old contracts, outputs and stage histories remain untouched. Reconcile
affected workers and explicitly invalidate/rebuild affected work using existing
rules. New inputs alone grant no execution allowance. If a genuine material fact
also changes (such as META's preferred issuance), use the existing bounded full
evidence-amendment route and remaining allowance, not a fictional contract reset.

Every new output contract after adoption includes the exact policy and adoption
manifest receipts in addition to the ten canonical methods and all other required
dependencies. Server-owned invocation metadata marks compatible registrations;
pre-adoption completed work cannot be relabeled. Preserve full reading, broad
discovery, three blind role reviews, one lead-finalized set, five actual scenario
authors, all independent analytical/archive gates and monotonic lifetime budgets.

## Submission and immutable provenance

Both economic context and final dry run/save identify `work_review_run_id` and
top-level `economic_contract_adoption` exactly as:

```
{event_id: recorded adoption event, manifest: exact receipt,
 contract_version: economic_review_v2}
```

Use `economic_review.version: economic_review_v2`; policy_version remains
`economic_safeguards_2026_12_17`. Existing-run v2 cannot silently downgrade. All
economic methodology hashes must equal the original ten run hashes. Context
binds this contract/adoption alongside the unchanged evidence/variables/runs and
actual aggregation. Obtain fresh context and a fresh independent challenge when
those inputs change. The context operation never saves or approves analysis.

The current three reviewers, lead, variable preflight and five scenarios need
fresh post-adoption compatible contracts and complete independently read-back
bundles. Preserve each whole reviewer object unchanged as submitted provenance.
Lead output contains `final_set_hash`, `key_variables`, `removed_variables` for
the exact final set. The variable-preflight output wraps its exact `request`
packet and actual `response`. These records complement, not replace, the ordinary
server preflight/revalidation. Every original scenario JSON and corresponding
typed financial model must be present unchanged in its author's bundle. All
scenario role input JSONs include the following identical complete fields (extra
full authorities/source references are welcome): `core_evidence_pack`,
`key_variables`, `removed_variables`, `base_case`, `asset_inventory`,
`economic_contract_adoption`. No reduced or competing factual inputs are allowed.

Final dry run runs inside a compatible running `scenario_validation` invocation.
Its successful receipt is then archived with the full resolved request and ordinary
stage completion. A save additionally requires completed validation, unchanged
payload except `dry_run`, and an already-authorized saving intent. Read-only
intent remains read-only. Unresolved factual, economic and infrastructure findings
hold context/dry run/save; resolving them is explicit and independent of adoption.
Exact already-committed saves retain their original retry/readback behavior.

## Asset inventory and units

All existing v1 amounts and shares keep their units (millions); prices remain per
traded unit. Holdings units have their own **explicit** economic definition, e.g.
one unit is the entire opening interest. This is not a forecast or a default.

`economic_review.asset_inventory` is a bounded list (at most100; explicitly empty
when no such assets) of exact objects:

```
{asset_id, description, unit, source_ids, opening_basis,
 operating_overlap_policy, valuation_method}
```

All text is nonempty, IDs unique and source IDs accessible in the independently
verified evidence manifest. `base_case.asset_inventory` in the score-blind Base
must be the exact same inventory. Reported book values are dated evidence, never
automatic fair values or cash. Ownership, partner restrictions, taxes, financing,
related guarantees/commitments, asset maturity, operating benefits already in
profit, material uncertainty and contrary evidence require substantive review.

Each model adds `opening.asset_units`, a map containing every inventory ID and
nonnegative initial units, and nonempty `asset_funding_notes`. Starting units and
unrestricted cash must reconcile to their source/forecast dates. No private asset
is inserted into opening cash to bypass this ledger.

## Annual source-backed flows

Every annual row adds `asset_flows`, exactly one object per inventory asset,
including assets with zero transactions. Exact fields:

```
asset_id, units_acquired, acquisition_cash, units_disposed, gross_proceeds,
disposal_tax, disposal_costs, cash_distribution, distribution_tax,
ongoing_funding, units_transferred_in, units_transferred_out, ending_units,
source_ids, accounting_scope, explanation
```

All numeric fields here are finite and nonnegative. `accounting_scope` is exactly
`outside_operating_profit_and_owner_cash`: receipts/uses cannot also inflate
capitalized operating profit, owner cash, acquisitions or another ledger.
`explanation` and source IDs are mandatory even for explicit zero assumptions.
Positive cash acquisitions require paired positive purchased units; transfers
represent noncash acquisitions. Sale proceeds require disposed ownership; a
distribution requires ownership. Do not invent a sale, tax refund or funding.

Annual `asset_transfers` is an explicit list (may be empty; at most100) of exact
`{id, from_asset_id, to_asset_id, units_out, units_in, transfer_value, source_ids,
explanation}` objects. IDs are unique, assets known and distinct, units and
transfer value positive. Transfers model actual assumed noncash contributions
or exchanges; their shared value is a disclosed valuation assumption, never cash
or operating profit. In/out totals must match the per-asset rows. A contribution
cannot create freely spendable sale proceeds or leave the contributed units
available for another sale. Counterparty rights and exchange values remain an
independent economic judgment.

The list order is the declared execution order. Cash purchases establish units
first; each noncash exchange then consumes units actually available from opening
ownership, purchases or earlier exchanges before crediting its received units.
Disposals consume the units left after those exchanges. A later receipt cannot
fund an earlier transfer; unfunded reciprocal cycles are rejected even when the
aggregate annual equations balance. Supply a realizable order for a funded
multi-step chain. Relative floating-point roundoff is tolerated, but no absolute
unit allowance may create ownership from zero.

The server validates:

```
ending_units = prior_units + units_acquired + units_transferred_in
               - units_disposed - units_transferred_out
asset_cash_net = sum(gross_proceeds + cash_distribution - acquisition_cash
  - disposal_tax - disposal_costs - distribution_tax - ongoing_funding)
cash_close = original v1 funded cash roll-forward + asset_cash_net
```

Each row supplies signed `asset_cash_net` and complete `asset_units_close` map;
both must equal these identities. Disposals/transfers cannot exceed available
ownership. Every interim liquidity, debt, preference, compensation, conversion
and share check still applies. Source/value assumptions do not become verified
facts merely because arithmetic closes.

## Terminal value and cash perimeter

The original `valuation` fields remain. Add explicit nonnegative `cash_value`
(at most funded closing cash), nonempty `cash_value_notes`, `other_claim_ids`,
and `nonoperating_assets`. Cash notes must justify which actual cash is valued,
which cash is already needed/capitalized in the operating basis and which is
excluded. There is no automatic free-cash addition or default zero judgment.

`nonoperating_assets` has one exact object per inventory asset, including fully
disposed assets and genuinely remaining obligations:

```
asset_id, remaining_units, value_per_unit_low, value_per_unit_high,
gross_value_low, gross_value_high, tax_low, tax_high,
realization_cost_low, realization_cost_high, related_claims_low,
related_claims_high, operating_overlap_low, operating_overlap_high,
net_value_low, net_value_high, claim_ids, source_ids, rationale,
funding_reconciliation
```

Remaining units equal actual modeled closing units. All fields are nonnegative
except net values, which may be negative for genuine residual obligations. Unit
values and net values are ordered. For each endpoint:

```
gross_value = remaining_units * value_per_unit
net_value = gross_value - tax - realization_cost - related_claims - operating_overlap
```

Overlap cannot exceed gross asset value. Claim IDs are distinct across assets and
`other_claim_ids`; positive related/other claims need IDs. Reconcile remaining
claims against amounts already funded in annual flows. `rationale`,
`funding_reconciliation` and source IDs are mandatory. The validator cannot infer
unlike prose describing the same liability or certify the selected fair value.

V2 common-value endpoints are:

```
enterprise/profit: profit * multiple - debt + cash_value - preferred
                   - other_claims + sum(net_asset_values)
equity/owner_cash: owner_cash * multiple + cash_value - preferred
                   - other_claims + sum(net_asset_values)
```

The original price conversion, positive formal outcomes, diagnostic-zero rules,
tolerances, actual raw scenario endpoints, valuation justifications and owner-cash
yield cross-checks remain. Negative ordinary claims, fictionally liquid private
assets, one-time income capitalized as recurring profit and balancing multiples
are not substitutes for this bridge. Fully sold units have zero gross terminal
asset value; the actual net receipts appear in annual cash once. A negative net
asset component cannot be silently clamped to zero.

The coherent original Base must additionally equal scoring Base metrics
`nonoperating_asset_value_low`, `nonoperating_asset_value_high`, `cash_value`,
each in model-currency millions. New asset/flow assumptions materially changing
Base or scored hurdles require the existing affected review/preflight/scenario
process; no semantic verification reuse is introduced.

## Independent challenge, historical integrity and META

V2 keeps all seven existing economic coverage scopes and adds exactly
`nonoperating_assets`, covering every original run and aggregate. Challenge the
source/value/ownership/flows, tax, remaining claims, operating overlap, cash
perimeter, concentration, linked funding and downside cases. Stress models use
the same complete v2 ledger and their actual opening holdings. All original
models, including outliers, remain in the exact challenge hash and receipts.

Successful receipts still say `identities_validated_review_recorded`: they certify
supplied numeric identities and recorded review work, not source truth, real
independence, forecast realism or calibrated probabilities. V1 fields cannot
silently carry v2 assets; downgrade/ignored-field attempts reject. Backup and
readback retain both original v1 records and additive v2 adoption/output history.

META's blocked review may use this policy only after matching deployment, exact
archive readback and explicit per-run adoption. Its original evidence, Base,
cutoff, authors, attempts, unresolved preferred-factual finding and financial
findings stay intact. Adoption alone resolves none of them and does not launch a
review or save a valuation. Its genuine preferred issuance correction still
requires the existing broader evidence amendment and fresh independent gates.

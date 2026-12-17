# Linear v2 allocation

Approved 16 December 2026. Model: `linear_v2_2026_12_16`. Scoring: `five_year_outcome_v2_2026_12_07`; support: `additive_support_v2_2026_12_07`.

## Formula and defaults

Let N(x;a,b) clamp (x-a)/(b-a) to 0..1. S is the clamped sum below. Raw confidence/support and saved scenarios remain unchanged.

| Component | Weight | Normalization |
| --- | ---: | --- |
| Expected-price five-year CAGR | 0.40 | N(E; reserve benchmark + minimum excess,25), initially 5.7..25% |
| Base-price five-year CAGR | 0.20 | N(B;0,20) |
| Core Net additive support | 0.25 | N(Core Net;-3,+3) |
| Bear midpoint resilience | 0.10 | 1-clamp(midpoint loss/80,0,1) |
| Signed Potential adjustment | 0.05 | clamp(Potential Net/2,-1,+1) |

Missing Potential contributes zero adjustment, with an explicit unavailable status; the Net stays null and weights are not renormalized. Neutral Core contributes half its component. Raw upside, legacy confidence quality and rating score multipliers do not modify the component sum. The manual Frontier assessment multiplies the score after eligibility checks, as described below. Each variable contributes `max(0,confidence-5)*importance/10` to its group, using a fixed divisor of 10.

Settings live in `linear_v2.*`, separately from legacy Action Plan and rating settings. General Configuration exposes `linear_settings_v2`, `linear_settings_v2_defaults` and `linear_model_version_v2`. Partial updates merge and validate before any other writes in the request. Weights must sum to 1; endpoints must increase; caps, reserve and numerical values are checked. The return floor is derived, never separately persisted.

## Eligibility and sizing

Use the latest analysis version, coherent effective scenarios/probabilities, and resolved sizing-price basis. Recompute the v2 rating on that SAME price before inclusion and sizing. Provenance includes the version ID, methodology, effective scenario source, original analysis-price basis and allocation-price basis. A coherent internal fallback can be used when an overlay is stale; malformed scenarios or incompatible/missing Core groups remain Pending data.

New purchases require Strong Buy/Buy/Speculative Buy under the calibrated rating model. Owned Holds may retain a target but cannot authorize additions. Unowned Holds and Sell/Strong Sell have no target. Return must be at least reserve benchmark + minimum equity excess CAGR; Base CAGR at least zero; Bear-midpoint loss at most 80%; score strictly above 0.30. At exactly 0.30, target weight is zero. A valid zero target on an owned Hold may imply an exit even though the analytical rating remains Hold.

Relative sizing is `max(0,S-0.30)^1.0`. Distribute available target capacity proportionally, iterating individual caps; then enforce the combined speculative constraint and redistribute within remaining limits. Capacity that cannot be used stays unallocated.

Individual target cap (% NAV) is `min(10,3/max(Bear-low loss fraction,0.10))`. Speculative Buy is also capped at 3% individually and 10% combined. These limits apply to target midpoints before reserve scaling; target bands and actual market weights can differ. The three-point loss budget is a sizing policy, not a guaranteed maximum possible loss or a joint-risk model.

## Reserve, pending exposure and execution

Dynamic Reserve retains probability-weighted scenario CAGR, which differs from CAGR of the expected price. Defaults: benchmark 3.7%, minimum excess 2%, full-attractiveness excess 5.5%, maximum reserve 80%; the shared saved minimum-reserve floor remains active. Opportunity is weighted by capped targets. V2 multiplies the capped pool by `1-reserve/100`, including underfilled pools, and never redistributes the result upward. Total unallocated target also includes capacity left by limits. Both figures are separately exposed; total cash can exceed the Dynamic Reserve maximum.

An invalid owned position is not sold: measured exposure is protected from redistribution, its target is unavailable/null, and its executable amounts are zero. If its weight cannot be measured, executable recommendations for the plan are blocked until resolved. Unreviewed owned symbols receive the same protection. A legacy-only universe retains the legacy engine; when v2 is active, incompatible legacy positions are pending rather than mixing support scales. Historical legacy reads remain available explicitly through `decision_only=True` and historical version detail.

Action Plan and Simulator share the same calculator, funding and manual-trigger execution path. Extra simulated cash changes NAV and cash once. Retain the shared 15% add/30% trim band settings, extension guardrail, minimum trade, whole-share constraints and funding priorities. V2 minimum-lot bootstrap cannot exceed the target midpoint; no forced minimum position can bypass risk limits. Pending positions do not generate proceeds or manual reservations. A later verified execution price is shown separately from the price used to derive the strategic target; manual triggers retain the existing target-based execution semantics.

Price returns exclude interim dividends. The model does not estimate realized portfolio compound return, covariance, maximum interim drawdown or joint scenario probabilities. Future total-return changes must update stock and reserve comparisons consistently.

## Migration and explanations

After merging and pulling this branch, v2 decisions become active when the latest analysis universe contains a v2 version. No research or historical settings are rewritten, no live app writes or broker orders are performed by this development change. Version-bound evidence and scenario probabilities remain intact. General Configuration separates v2 weights/ranges/caps from legacy controls and shared execution controls.

Action detail reports normalized components, signed contributions, eligibility gates, price/version basis, caps, group limit, reserve scale, final band and funding. Pending-data explanations never describe a null target as zero. Action Plan and Simulator tables show v2 support rather than empty legacy confidence means. Outdated manual calculations do not show executable amounts as current.

## Frontier Score multiplier (17 December 2026)

Policy identity: `linear_v2_frontier_allocation_independent_2026_12_17`. Manual company scores remain 0–5 (UI increments 0.5). Existing symbol scores apply immediately after deployment. Missing scores are neutral. When the return-above-reserve and purchase-rating-or-owned-Hold checks pass, apply `S_final = min(1, S * (1 + b/100 * F/5))`. The minimum-score, Base-return and Bear-loss checks govern allocation only and do not block Frontier. All allocation gates still use the original component score and inputs, so Frontier cannot create allocation eligibility. Pending data or a failed return-above-reserve or rating/ownership check receives no boost. An owned Hold can retain a boosted target but additions remain blocked. Coherent internal fallback remains valid when an external overlay is stale.

Use the existing shared `linear_frontier_optionality_max_boost_pct` setting: default 10%, allowed 0–20%; retain existing saved values, including the current 15%. No migration overwrites it. This shared setting remains in General Configuration under Legacy Linear / Shared Execution Settings and applies to Action Plan and Simulator through the same calculation.

The five component weights do not change. Relative sizing uses the final score above 0.30; individual/group/loss-budget caps and reserve still apply. A 15% score increase can produce a greater allocation-weight increase: 0.60 becomes 0.69, so raw weight rises from 0.30 to 0.39 (30%). Final targets also depend on normalization, caps and reserve. API and UI diagnostics show the original score, manual Frontier value, maximum, factor, status and final score, with the original eligibility gate value. Valuations, support and ratings retain their existing calculation.

NBIS regression example: with a $88.78 price basis, the original score 0.1394026108 becomes 0.1603130024 at Frontier 5 and maximum boost 15%. Base CAGR −0.02996%, Bear loss 87.5610% and original score below 0.30 still fail allocation, giving zero allocation weight and target. This changes the displayed score while preserving allocation eligibility.

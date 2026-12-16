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

Missing Potential contributes zero adjustment, with an explicit unavailable status; the Net stays null and weights are not renormalized. Neutral Core contributes half its component. Neither raw upside, legacy confidence quality, rating score multipliers nor the manual Frontier assessment modifies S. Each variable contributes `max(0,confidence-5)*importance/10` to its group, using a fixed divisor of 10.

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

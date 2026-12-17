# Frontier Score in Linear v2: prior behavior and integration decision

Status: draft for discussion, 17 December 2026. This document prepares the requested integration; the formula, maximum boost and activation policy are awaiting Alex's decision. This PR changes documentation only.

Source baseline: `e6ce9fa34438243383f9f66d94c640e8194db720`. Active model confirmed through read-only `GET /api/configuration/general`: `linear_v2_2026_12_16`.

## What the previous methodology actually did

Frontier Score was introduced by [PR #33](https://github.com/alexalmeidabr/bakingmoney/pull/33), merged 6 September 2026. It was a manual company-level optionality assessment used to increase the Linear allocation score. It did not revise key-variable confidence, Bear/Base/Bull prices, scenario probabilities, Expected Price or the analytical rating.

| Aspect | Verified legacy behavior |
| --- | --- |
| Input | Manual score F from 0 to 5; UI choices in steps of 0.5. Backend accepts any finite numeric value in that range. |
| Neutral state | Missing, null or blank becomes 0, with multiplier 1. There was no negative Frontier penalty. |
| Persistence | One mutable row per symbol in `analysis_frontier_optionality`, with score, notes and timestamps. It is not stored as an immutable attribute of each analysis version. |
| Editing | Company Detail dropdown autosaves the score through `POST /api/analysis/{symbol}/frontier-optionality`. Existing notes survive a score-only save; the notes editor is absent. |
| Maximum boost | `linear_frontier_optionality_max_boost_pct`: source default 10%, validated range 0–20%. The saved legacy setting read on 17 December 2026 is 15%; this is a current retained setting, not proof it had always been 15%. |
| Calculation point | After normal weighted score, penalties, rating bonus, negative-return guardrails and minimum-score check; before allocation weights, stock caps and Dynamic Reserve. |
| Formula | `m = 1 + (maximum_boost_pct / 100) * (F / 5)`; `S_after = clamp(S_before * m, 0, 1)`. |
| Diagnostics | Before/after score, Frontier score, multiplier, applied flag and blocked reason. |

At the original 10% default, F=2.5 gives a 5% relative score increase and F=5 gives 10%. At the currently retained 15% setting, those increases are 7.5% and 15%. These are relative changes to the score, not percentage-point increases in portfolio weight.

The helper blocks the boost when F is zero, the score entering the helper is zero, the rating is Sell/Strong Sell, Expected CAGR or Upside is missing/non-positive, the Final Scenario overlay is stale, or maximum boost is zero. A score already at 1 cannot increase further.

Hold and high Extension Risk could still receive a score boost; separate execution guardrails blocked additions when applicable. Individual caps, Dynamic Reserve, funding and whole-share constraints continued to apply after sizing. The boost can change relative targets and hence the opportunity mix entering reserve calculations; it does not bypass the reserve policy.

### Threshold and sizing effects

The old minimum-score check uses `S < T`, then applies Frontier, then sizes with `max(0,S_after-T)^p`. A score strictly below T becomes zero and cannot be revived. A score exactly equal to a positive T can receive a positive allocation weight after Frontier. This boundary behavior comes from the code ordering; it should not be carried into v2 unintentionally.

The retained legacy allocation power is 1.9. For example, with S=0.60, T=0.30 and a 15% full-score boost, allocation weight grows by `(0.39/0.30)^1.9 = 1.6462`, approximately 64.6%, before normalization, caps and reserve. A "15% score boost" was therefore not a 15% limit on sizing influence.

## Why it currently has no effect in v2

The [approved v2 policy](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/docs/linear-v2.md) explicitly excludes manual Frontier from S. The five components are Expected CAGR 40%, Base CAGR 20%, Core Net 25%, Bear resilience 10% and signed Potential Net 5%.

[evaluate_linear_v2](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/linear_model_v2.py) computes those components and the eligibility gates; [the v2 Action Plan path](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/web_server.py#L13762) calls that calculator and `allocate_linear_v2` without invoking the legacy Frontier helper. An existing model test also explicitly verifies that F=5 leaves the score unchanged.

The Company Detail input, persistence endpoint and legacy setting remain available. Keeping them does not mean they are part of the active formula.

The reviewed original PR and shared Common/Key Variables methodology do not establish an anchored, evidence-based 0–5 Frontier rubric. The implementation therefore establishes the arithmetic, but does not by itself resolve what warrants a 2 versus a 5. We should agree that meaning as part of integration.

## Integration choices to decide

All choices below are proposals. Existing five-year valuations, confidence scoring and rating calculations remain separate.

Let S be the current v2 score, T=0.30, p=1.0, F the manual score and b a proposed maximum boost expressed as a fraction. Let `m=1+b*F/5`. Eligibility must be evaluated using the original S and the current v2 gates before applying any Frontier preference.

| Choice | Proposed calculation | Implication |
| --- | --- | --- |
| A. Boost the full score | `S_frontier=min(1,S*m)`; size from `max(0,S_frontier-T)^p` for originally eligible rows only | Closest to the previous mechanism, but greatly amplifies relative sizing near T. Requires explicit before/after score explanations. |
| B. Boost allocation weight | `W_base=max(0,S-T)^p`; `W_frontier=W_base*m` for originally eligible rows only | Keeps the existing evidence-based Linear score and gates intact. The boost to raw allocation weight is bounded by b regardless of distance above T or the value of p. |
| C. Make Frontier a sixth weighted component | Add normalized F to the score and recalibrate all weights | Changes the meaning and calibration of S. Requires a new weight decision, neutral/missing treatment and a broader calibration study. |

Preliminary recommendation: evaluate B first. It expresses a limited manual preference among otherwise eligible companies, while retaining the calibrated Linear score. Label it as a Frontier sizing adjustment in the UI, and show both base and adjusted allocation weights. If the intended goal is specifically to change the displayed Linear score, A or C needs an explicit decision instead.

### Numerical comparison

Illustration only: F=5 and b=15%, using v2's T=0.30 and p=1.0. These are raw allocation weights, not final target percentages. For A, original eligibility is required even if its arithmetic would raise an ineligible score.

| Original S | Current weight | A: boosted score | A: weight after original gate | B: adjusted weight |
| ---: | ---: | ---: | ---: | ---: |
| 0.30 | 0.0000 | 0.3450 | 0.0000 | 0.0000 |
| 0.31 | 0.0100 | 0.3565 | 0.0565 | 0.0115 |
| 0.60 | 0.3000 | 0.6900 | 0.3900 | 0.3450 |
| 0.90 | 0.6000 | 1.0000 | 0.7000 | 0.6900 |

At S=0.31, A increases raw sizing weight by 465%; B increases it by 15%. At S=0.60, the changes are 30% and 15%. After portfolio normalization, caps and reserve, the target-weight effects can differ; a common multiplier across all eligible uncapped companies cancels out during proportional allocation.

## Decisions before implementation

1. Choose A, B or C and confirm whether Frontier should affect displayed Linear Score or only allocation preference.
2. Choose the v2 maximum boost, separately from the retained legacy setting. Compare 5%, 10% and 15% rather than silently importing 15%.
3. Define the assessment: what optionality does Frontier represent, and how is it distinct from upside already in scenario valuations and Potential Drivers? Agree score anchors, supporting rationale and review date. Beyond-five-year optionality is one possible scope, not an established historical rule.
4. Decide how to activate existing scores. They are mutable per-symbol inputs, so automatically applying them would immediately change live plans after deployment. Confirm reuse versus review/reconfirmation and how zero/unreviewed scores are labeled.
5. Preserve v2's coherent-internal-scenario fallback when an external overlay is stale. Decide Frontier's treatment explicitly rather than blindly copying the legacy stale-overlay block. Frontier must never turn Pending data into eligibility.

## Scope of the eventual implementation

Once the policy is chosen, add a versioned v2 setting and model identity, apply one common calculation to Action Plan and Simulator, and expose score/weight before and after the adjustment plus blocked reasons. Preserve the existing rating, return, Base, Bear-loss, ownership and score gates; individual, combined speculative and Bear-low loss-budget caps; reserve scaling; and execution constraints.

Validate score 0, missing score, disabled boost, intermediate scores and F=5; invalid inputs; below/equal/above threshold; score saturation; Pending data; Sell/Strong Sell; owned/unowned Hold; stale-overlay internal fallback; individual/group/loss caps; reserve and Action Plan/Simulator parity. Keep storage and backup compatibility, and record the applied Frontier value, policy version and price/version basis in calculation diagnostics.

Before activation, run a read-only comparison on one frozen company/price snapshot: current v2 versus the chosen formula at candidate maximum boosts. Report ranking changes, raw sizing weights, targets, concentration, reserve and cap effects. Do not equate illustrative arithmetic above with measured portfolio impact.

## Evidence and validation for this draft

- [Original Frontier PR #33](https://github.com/alexalmeidabr/bakingmoney/pull/33): introduction, formula, default, storage and UI behavior.
- [Legacy helper and guards](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/web_server.py#L13664), [legacy score ordering](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/web_server.py#L13851), and [allocation-weight calculation](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/web_server.py#L12909).
- [Score validation and persistence](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/web_server.py#L10039), [Company Detail UI](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/static/app.js#L5809), and [storage/configuration tests](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/test_frontier_optionality.py).
- [Legacy Frontier tests](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/test_linear_dynamic_reserve.py#L216) and [v2 model tests](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/test_linear_model_v2.py#L68).
- [Current v2 calculator](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/linear_model_v2.py), [approved policy](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/docs/linear-v2.md), and [shared technical methodology](https://github.com/alexalmeidabr/bakingmoney/blob/e6ce9fa34438243383f9f66d94c640e8194db720/docs/methodology/BakingMoney_Technical_Architecture_and_Calculations.md).
- Read-only live configuration on 17 December 2026 confirmed the active model, retained legacy maximum 15%, legacy allocation power 1.9, v2 threshold 0.30 and v2 allocation power 1.0.
- Arithmetic examples were independently recalculated in JavaScript, with assertions on the 0.60 example. Existing tests were inspected, not rerun; this documentation-only PR changes no runtime behavior.

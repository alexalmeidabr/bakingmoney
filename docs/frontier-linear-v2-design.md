# Frontier Score in Linear v2: prior behavior and integration decision

Status: implemented in PR 100 following the decision on 17 December 2026.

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

## Approved integration, 17 December 2026

Alex chose the full Linear Score multiplier with a 10% default and the existing 15% parameter retained. Existing manually entered symbol scores remain in use. Implementation and diagnostics are documented in [Linear v2 policy](linear-v2.md#frontier-score-multiplier-17-december-2026). All original allocation gates are evaluated before Frontier and cannot be rescued by the boost. The minimum score, Base return and Bear loss gates do not block the Frontier multiplier; the return-above-reserve and rating/ownership checks still apply. Internal scenario fallback remains supported.

No assessment rubric or score reconfirmation is required: the 0–5 score remains Alex's manual judgment. The existing parameter is shared rather than duplicated or migrated into another setting. Both Action Plan and Simulator use the same model implementation.

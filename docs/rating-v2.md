# Five-year outcome rating model v2

Approved 16 December 2026. Model version: `rating_v2_2026_12_16`.
Scoring rubric: `five_year_outcome_v2_2026_12_07`; support calculation: `additive_support_v2_2026_12_07`.

## Active rules

All gates in a row are required. Rule order is Strong Sell, Sell (either route), Strong Buy, Buy, Speculative Buy, then Hold.

| Rating | Expected-price CAGR | Core Net support | Extra support gate | Base-price CAGR | Bear midpoint loss limit |
| --- | --- | --- | --- | --- | --- |
| Strong Buy | >=15% | >=+1.5 | Core Bull >=2 | >=10% | 50% |
| Buy | >=10% | >=-1 | None | >=8% | 60% |
| Speculative Buy | >=15% | >=-2 | None | >=5% | 80% |
| Strong Sell | <=0% | <=-2 | Core Bear >=2 | — | — |
| Sell, nonpositive-return route | <=0% | Any | None | — | — |
| Sell, low-return route | <3.7% | <=-0.5 | Core Bear >=1 | — | — |
| Hold | Valid remaining analyses | — | — | — | — |

The 3.7% low-return threshold starts from the reserve benchmark observed during calibration. It is an independent rating setting, not a live link to allocation configuration. No minimum Potential score or number of Potential Drivers is required. Core support is Base-relative: a mild adverse deviation balance can coexist with attractive valuation.

## Inputs and meaning

The model uses one coherent effective scenario set and its effective expected price, including a valid final overlay if present. It recomputes CAGR from the current-price basis and terminal prices; saved rounded CAGR fields are not decision inputs. Probabilities come from the saved scenario set, never from current global probability-generation defaults.

```
expected-price CAGR = 100 * ((effective expected price / current price)^(1/5) - 1)
Base-price CAGR = 100 * ((Base midpoint / current price)^(1/5) - 1)
Bear terminal return = 100 * (Bear midpoint / current price - 1)
Core support contribution = max(0, confidence - 5) * importance / 10
Core Net support = Core Bull support - Core Bear support
```

A Bear loss limit of 60% means the Bear midpoint must retain at least 40% of today's value after five years. It is not a stop loss, maximum possible loss, maximum interim drawdown, or a loss probability. The low end of the range may be worse. Returns measure price appreciation and exclude interim dividends; verify total return before comparing a dividend payer with reserve yield in an execution decision.

No input is rounded before classification. Comparisons tolerate only 1e-10 of floating-point exponent/subtraction error; the low-return Sell test remains strict at its threshold. Effective expected price must agree with the probability-weighted scenario midpoints within storage precision (0.02 absolute price units or 1e-7 relative).

Missing Core groups, inconsistent support, stale overlays, incomplete/malformed scenarios, incompatible rubric, non-finite numbers or invalid prices yield **Pending data** and an explanation. Populated zero-support groups are valid. Missing Potential groups do not block classification. Zero terminal prices are valid total-loss outcomes. A usable current-price basis must be positive.

Ratings are derived on read; no historical scores, scenarios, probabilities or research records are rewritten. Changing v2 settings immediately recalculates displayed v2 ratings. Historical legacy versions retain their legacy evaluator and configuration.

## Configuration and explanations

`GET /api/configuration/general` exposes `rating_settings_v2`, `rating_settings_v2_defaults` and `rating_model_version_v2`. `PUT` accepts a partial `rating_settings_v2` object, merges with the saved configuration, validates finite numeric values and tier ordering, and persists only in the `rating_v2.*` app-settings namespace. Invalid v2 settings are rejected before writes to any other setting in that request. Legacy `rating_settings` is unchanged.

Analysis list/detail responses expose `rating`, `rating_status`, `rating_model_version` and `rating_details`. The details contain the price basis, support values, computed returns, complete model settings, missing inputs, and every candidate's gate values, thresholds, margins and pass/fail decisions. Hold is an explicit fallback for valid analyses; Pending data is not Hold.

The analysis detail page presents these in an expandable Rating criteria panel. Configuration has separate V2 and Legacy / Allocation controls. Restoring V2 defaults changes only its form controls until Save is clicked.

Work-agent submission previews expose `scenario_set_rating_preview`. For `add_to_existing`, this is explicitly an **external-set preview**, not the resulting blended overlay rating. Independently read the resulting analysis after saving for the effective rating. New-version previews are also marked as previews. Exact replay can return an original stored submission receipt while the independently read rating reflects current configuration; never silently rewrite an old receipt.

If the external scenario prices or probabilities were manually edited, replay returns the current set with `scenario_set_rating_preview: null` and `rating_status: invalidated_by_scenario_edit`. The immutable stored agent receipt is preserved. A rename or overlay-weight-only change preserves the preview, because it does not change this scenario set's per-share outcomes.

At the HTTP response boundary, non-finite numeric values are represented as JSON `null` so browsers can read Pending data and its diagnostics. The original stored values and in-memory validation inputs are not altered; incoming write validation remains strict.

## Linear v2 allocation

The approved [Linear v2 model](linear-v2.md) now uses the latest analysis version and recalculates the rating on its resolved sizing-price basis. Rating settings control purchase permission; the separate `linear_v2.*` settings control scores, targets and limits. Historical legacy reads still use the legacy evaluator, and legacy-only portfolios retain the legacy engine.

The v2 decision basis is `latest_analysis_linear_v2`; `pending_allocation_data_symbols` identifies incomplete or incompatible inputs. The prior calibration symbol lists remain empty compatibility fields for v2. An invalid owned position is protected from execution and redistribution; this is distinct from a valid zero target. Allocation-view ratings may differ from Analysis when their price bases differ, and both bases are exposed.

## Calibration status

The defaults are an approved initial cross-sectional calibration, not backtested optimal parameters or guaranteed return forecasts. The independent Python/JavaScript tests use synthetic inputs and temporary databases. The original 75-company export remains outside the repository; it is not checked in as user data or used for live regression writes.

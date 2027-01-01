# BakingMoney technical architecture, functionality and calculations

**Full v2 Work submissions.** The scoring rubric does not select the economic contract. Dry run and save require typed `economic_review` and bound financial identities and review records. Default to `economic_review_v1`. Only explicitly adopted operating `economic_review_v2` adds asset coverage. Financial-sector models stay on v1. Hold unsupported or conflicting cases. Only a tracked, server-verified original pre-rollout validation qualifies for the historical exception, without new certification. See [contract](../economic-review.md#effective-economic-contract) and [source adoption](../project-sources.md).

**Economic safeguards** (`economic_safeguards_2026_12_17`) remain mandatory. Follow startup and the applicable contract. Keep substantive coordinator review and independent challenge. Analysts verify source truth, independence and realism. Verify live settings and treat dated calibration and implementation as history. No change to scoring, aggregation, ratings, Linear or save authority.

## Economic safeguards implementation boundary — 17 December 2026

`economic_safeguards_2026_12_17` requires annual operating/owner-cash/financing models, trajectory/recovery and downside tests, terminal cash cross-checks and a resolved independent economic challenge. These analytical requirements do not alter any expected-value arithmetic, confidence support, probability aggregation, rating, Linear score, allocation or Frontier optionality formula/settings. Treat dated implementation/calibration snapshots below as historical and verify the live deployment.

The deployed full-v2 Work-agent boundary requires the applicable typed economic contract in both dry run and save. It validates annual owner-cash, cash/debt/share and applicable capital identities; evidence/model/context bindings; coherent Base metrics; challenge coverage and recorded material resolutions. The version stores `economic_review`, `economic_review_receipt` and its status, exposed by independent GET and preserved through backup/restore. See [economic-review.md](../economic-review.md) for the exact contract, tolerances, receipt scope and narrowly verified historical-continuation exception. Mathematical consistency and recorded review do not establish source truth or forecast realism.

**Reviewed:** 3 December 2026

**Initial source revision:** [alexalmeidabr/bakingmoney, 3538ec1](https://github.com/alexalmeidabr/bakingmoney/tree/3538ec1d829e0e39edb3c1b1d50413dc95bc3567); subsequent updates through the key-variable calibration PR are documented below.

**Settings:** General Configuration snapshot from the initial review. These values can change in the application.
**Scope:** implemented code, including the legacy Action Plan response and the current Linear Allocation calculation.

## 1. Architecture and execution

BakingMoney is a local Python application. The HTTP server in web_server.py binds to **127.0.0.1:8080** and serves static/index.html, static/app.js, CSS, and a JSON API. Its main dependencies are ib_insync and python-dotenv. It uses Interactive Brokers (IBKR/TWS) for account summaries, holdings, contract qualification, market quotes and historical bars; OpenAI for structured company analysis, evidence gathering, earnings watchpoints and recent-event checks; and a local SQLite file, bakingmoney.db, for persistence. Uploaded earnings documents are stored under uploads/. Backup packages are stored under backups/. Environment variables in .env configure IB and OpenAI connections, models, timeouts and optional performance logging.

The separate bakingmoney_mcp_server.py is a transport bridge from an MCP client through a secure tunnel to the local HTTP API. It does not compute valuations or allocations. The local server has no multi-user identity/permissions layer. A running TWS session and valid OpenAI credentials are needed for their respective live workflows; cached data supports some read and calculation paths without them.

| Layer | Main responsibility |
| --- | --- |
| Browser | Portfolio, Analysis, scenarios, Action Plan, Simulator, Earnings, Alerts and Configuration screens; calls JSON routes. |
| HTTP server | Request handling, input validation, workflow orchestration, account selection, persistence, calculations, backup. |
| Analysis service | Confidence aggregation, expected price, upside and input validation. |
| Price service | Quote identity, timestamp/source ranking, fallback and manual trigger evaluation. |
| Momentum service | Deterministic daily-bar momentum and extension risk. |
| SQLite | Account caches, versioned analyses, scenario overlays, drafts, settings, triggers, simulation and review history. |

**Flow:** IBKR market/account data → account-specific caches; AI prompts and structured outputs → validated versioned analysis; optional external scenario overlay → effective valuation/rating; latest analysis + selected account holdings/quotes + settings → legacy and Linear Action Plan; manual triggers or simulation inputs → separate execution projections. Plan calculations do **not** place broker orders.

## 2. Functionality and data model

SQLite connections use row dictionaries and enable foreign keys. Startup creates and migrates tables, including the transition to account-specific caches and contract-specific quote observations. Monetary and scores are SQLite REAL, timestamps are TEXT, and structured scenarios, prompts, evidence and diagnostics use JSON TEXT. There is no ORM.

| Area | Tables / keys | Purpose |
| --- | --- | --- |
| IBKR | ib_accounts(account_id); positions_cache(account_id, symbol); portfolio_summary_cache(account_id) | Per-account holdings, quantity/cost/value, price source/timestamps, NAV and cash measures. |
| Analysis history | analysis_roots(symbol unique); analysis_versions(root_id, version_number unique); analysis_version_scenarios(version_id, name unique); analysis_version_key_variables; analysis_version_scenario_passes | Versioned company model/summary, current and expected prices, CAGRs, assumptions, evidence, scenario probabilities, variables and per-pass validation/telemetry. |
| Legacy analysis | analysis_symbols, analysis_scenarios, analysis_key_variables | Retained for compatibility/migration; current analysis detail is versioned under analysis_roots. |
| Edits and valuation | analysis_key_variable_edits, analysis_business_model_edits, analysis_business_summary_edits (one draft per root); analysis_external_scenarios(version_id); analysis_final_scenario_overlays(version_id unique); analysis_frontier_optionality(symbol) | Saved draft inputs, separately weighted external scenario sets, recalculated overlay with is_stale flag, optionality score/notes. |
| Prices/momentum | action_plan_price_observations(account_id, symbol, contract_key); action_plan_contract_selections(account_id, symbol); analysis_momentum_snapshots(symbol) | Last saved observation per instrument identity, qualified contract selection and deterministic momentum components. |
| Execution/simulation | manual_execution_triggers(account_id, symbol); action_plan_simulations(id, account_id); action_plan_simulation_triggers(simulation_id, symbol) | Real-plan triggers; named per-account hypothetical extra cash and independent triggers. |
| Earnings/alerts | earnings_calendar_entries; earnings_review_symbols; earnings_reviews; earnings_watchpoint_sets; earnings_watchpoints; earnings_review_watchpoints; earnings_review_documents; earnings_review_watchpoint_results; earnings_release_schedule; earnings_release_calendar_exclusions; thesis_review_alerts; recent_event_checks | Fiscal release calendar, saved thesis snapshot, generated watchpoints, documents/results, dated recent-event alerts. |
| Configuration | app_settings(key, value, updated_at) | General, rating, probability, Action Plan and prompt settings, stored as strings and parsed on read. |

The app can create/delete an analysis, import symbols from holdings, edit business text/key variables, rerun scenarios into a **new version**, manage external scenarios, and recalculate a final overlay. Editing an external set marks the overlay stale; until recalculation, effective metrics use the internal version. Earnings review saves a fiscal-period thesis snapshot, documents and AI assessment of watchpoints. Event alerts save cutoff, evidence, affected variables and status. These AI classifications are generated/validated/stored, not deterministic numerical earnings forecasts.

The v2 backup export uses SQLite snapshots for the business and operations databases, a checksummed manifest, and the managed `Evaluations/` archive; the environment file is optional. Backup import changes local database state and optionally restores .env when explicitly requested. Actual private holdings, database rows and credentials are outside this document.

## 3. Analysis, scenarios and rating

### Confidence

The weighted confidence arithmetic below describes legacy versions. Tagged five-year-outcome v2 versions instead sum `max(0, confidence - 5) * importance / 10` in each group and expose separate additive support points; their legacy confidence fields remain null. See [rating-v2.md](../rating-v2.md) for v2 rating inputs and validation.

Key variables are Bullish or Bearish, Core Driver or Potential Driver. Confidence and Importance both accept 0.1 increments from 0 to 10. For any group with positive total importance:

**Weighted confidence = Σ(confidence × importance) / Σimportance.**

Compute Core Bull, Core Bear, Potential Bull and Potential Bear independently. **Core net = Core Bull − Core Bear; Potential net = Potential Bull − Potential Bear.** Also compute combined Bull/Bear across both categories and overall weighted confidence. Missing/zero-weight groups return null; the Linear score later treats a missing net as zero. The bullish Potential Driver count is a separate rating gate. Confidence scores are analyst/AI assessments of outcomes, not market-derived statistical probabilities.

### AI generation and scenario passes

The following settings describe the dated in-app implementation. Preserve the financial checks. Work reviews use the subscription workflow and cannot invoke in-app generation as a substitute. Tagged five-year v2 uses retained author probabilities under [the submission contract](../agent-scenario-api.md). The backend blend and weighted means below are legacy. Verify current settings separately and keep rating and allocation cues away from independent forecasts.

The workflow qualifies the company via IBKR, resolves an initial price, then applies configured prompts to generate: business model/summary → at least six key variables → Core evidence pack → Bear/Base/Bull price ranges, probabilities and assumptions. OpenAI calls use structured JSON validation and store evidence and telemetry. The live settings run **five scenario passes** with outlier filtering. Valid scenarios require three unique names, positive low/high prices with low ≤ high, probabilities approximately summing to one and midpoint order Bear ≤ Base ≤ Bull. Pass probabilities are normalized.

With at least three valid runs, a pass is flagged when its Base midpoint differs from the across-run median by more than **40%**, or its mean relative deviation across Bear/Base/Bull midpoints exceeds **30%**. If filtering would remove all valid runs, all remain. The aggregate takes the **median low and median high independently** for each named scenario, the mean of retained probabilities (then normalizes), and assumptions from the highest-quality retained run. A one-pass result is used directly.

### Backend and final probabilities

The backend model sums **confidence × importance** as evidence separately by sign. Core evidence has factor 1. Potential evidence uses one factor for both signs: if median Potential confidence across all Potential variables is below 3, factor=0; otherwise **factor=min(0.25, 0.25×median confidence/10×median importance/10)**. Thus B=Core Bull sum+factor×Potential Bull sum; R=Core Bear sum+factor×Potential Bear sum. If B+R≤0, use Bear/Base/Bull **20/60/20**. Otherwise:

- bull_share=B/(B+R), bear_share=R/(B+R), imbalance=|bull_share−bear_share|.
- Base%=base_max−imbalance×(base_max−base_min), bounded to 0–100.
- Bull%=(100−Base%)×bull_share; Bear%=(100−Base%)×bear_share.

Live base_max/base_min are **60%/35%**. Source mode **hybrid** blends AI and backend scenario probabilities by normalized weights, live **0.70/0.30**; ai and backend modes use one source, with fallback if AI is absent. Percent probabilities are normalized, rounded to two decimals, and any remainder is assigned to the largest. Final probabilities replace the generated scenario probabilities before storage and expected-value calculation. These evidence *sums* differ from the four weighted confidence *means* used for rating and allocation.

### Valuation arithmetic and external overlay

For each scenario, **mid=(low+high)/2**. With probability expressed as a fraction:

**Expected price = Σ(probability×mid).**  
**Upside% = 100×(expected price/current price−1).**  
**CAGR%(target, current) = 100×((target/current)^(1/5)−1)** for positive prices.

The app records low/mid/high scenario CAGRs. The main expected CAGR is **CAGR(expected price, current price)**. A legacy helper averages scenario CAGRs, but current analysis and overlays calculate CAGR from expected price. **Dynamic Reserve** instead uses **Σ(probability×CAGR(scenario midpoint, current price))**. This is a different return measure and can produce a different number.

Each external scenario set has a weight 0–1, three named scenarios and probabilities summing to 1 or 100. On explicit overlay recalculation, total external weight must be ≤1 and internal residual weight is 1−Σexternal weights. For each name, independently blend low, high **and probability**: **final field = residual×internal field + Σ(external weight×external field)**. Normalize probabilities, recompute midpoints, expected price, expected CAGR and upside. Because prices and probabilities are both blended, the final expected price need not equal a simple weighted average of already computed expected prices. A stale overlay is ignored for effective valuation and allocation.

### Versioned ratings and historical legacy thresholds

**December 16, 2026:** v2 analysis ratings use the separate `rating_v2_2026_12_16` model and `rating_v2.*` settings described in [rating-v2.md](../rating-v2.md). Evaluation order is Strong Sell, either Sell route, Strong Buy, Buy, Speculative Buy, Hold. Effective valuation and scenario risk must describe one coherent five-year set. Invalid required data yields Pending data. The separately calibrated [Linear v2 model](../linear-v2.md) uses the latest analysis and ratings on its sizing-price basis, with a separate `linear_v2.*` configuration. The legacy formulas below remain the reference for historical versions and legacy-only portfolios; they must not consume additive support points.

The evaluation order is Strong Buy → Buy → Strong Sell → Sell → Speculative Buy → Hold. The main gates use Core means/net; Speculative Buy has additional Potential gates. Upside is percent; confidence and net differences are on the 0–10 scale.

| Legacy rating | Historical gate |
| --- | --- |
| Strong Buy | Upside ≥60%, Core net ≥1, Core Bull ≥5.7 |
| Buy | Upside ≥30%, Core net ≥0.25, Core Bull ≥5.2 |
| Strong Sell | Upside ≤5%, Core net ≤−1, Core Bear ≥5.7 |
| Sell | Upside ≤15%, Core net ≤−0.30, Core Bear ≥5.2 |
| Speculative Buy | Upside ≥75%, Core net ≥−0.15, either Core or Potential net ≥0.10 with corresponding Bull ≥4.7, plus Potential Bull ≥5 and ≥3 bullish Potential Drivers |
| Hold | All remaining cases; low-conviction threshold is 4.2 |

The returned auxiliary confidence difference is combined Bull−Bear, but the decisive rating gates use Core/Potential as above. Rating is separate from target sizing; it affects allocation penalties/bonuses and the buy-action guardrail.

## 4. Portfolio and price selection

Account selection isolates holdings and account summary. For cash, use cached actual_cash, then USD ledger cash, settled cash, total cash, then zero. If enabled, configured cash equivalents (live **SGOV**) add their absolute market value: **cash-like available=actual cash+cash-equivalent value**. These symbols are excluded from equity candidates. Portfolio value prefers positive IBKR NetLiquidation, then absolute position values+known cash, then positions only with a warning. **Current position weight%=100×|quantity×sizing price|/portfolio value**. P&L% prefers IBKR's provided unrealized percentage; otherwise **100×unrealized P&L/|average cost×quantity|**. Cost basis is |average cost×quantity|.

The Action Plan quote resolver selects positive observations with matching account, symbol and **contract identity**. An owned position requires its exact contract key; unowned symbols use an account/symbol qualified stock contract. Ambiguous or incompatible candidates are excluded. Rank primarily by reliable market timestamp; streaming live/delayed retrieval time may serve as a proxy if exchange time is absent; then market-time presence, source quality, bid/ask availability and retrieval tie break. A saved analysis price is a labeled fallback. If no positive price is available, execution is blocked pending a refresh. Saved, delayed, frozen and more-than-five-minute-old observations produce warnings. **The five-minute age is a warning, not an execution cutoff.**

For a current side-specific manual trigger quote, ask is used for buys and bid for sells when matching recent bid/ask evidence exists. Trigger verification has its own checks and does not change the historical valuation scenario.

## 5. Legacy Linear Allocation reference

For current v2 behavior, follow [linear-v2.md](../linear-v2.md): latest analysis, coherent effective scenarios, rating on the sizing-price basis, v2 components and eligibility, Frontier, caps, reserve and funding. The formulas and dated live settings in this section describe the legacy engine and must not consume additive v2 support.

The Action Plan endpoint computes **both** a legacy bucket action_plan and a separate **linear_action_plan**. The current Linear view uses the latter. Some old bucket/automatic-trigger settings still appear in configuration and legacy API diagnostics; they are not the Linear target formula. Manual execution triggers are independent of the legacy automatic trigger diagnostics.

### Step 1: five normalized components

For CAGR, upside, Core net and Potential net, **range(x, minimum, full)=clamp((x−minimum)/(full−minimum),0,1)**. The fifth component is:

**quality=clamp(0.55×Core Bull/10+0.25×Potential Bull/10+0.20×(1−max(Core Bear,Potential Bear)/10),0,1)**,

with unavailable component confidence treated as zero. Normalize the five setting weights by their sum. **Raw Linear score = weighted sum of the five components.** Live weights in CAGR/upside/Core/Potential/quality order are **10/40/45/4/1**. Live minimum→full ranges are **5.5→20% CAGR**, **25→120% upside**, **0→1.5 Core net**, **−0.2→1.5 Potential net**.

Apply independent multiplicative penalties, factor Π(1−penalty), when Core net, upside or Potential net falls below its configured threshold, for Hold if enabled, and for Speculative Buy. Apply a Strong Buy/Buy bonus if enabled, factor 1+bonus. Negative expected CAGR or upside can zero the score under their enabled guardrails. A score **strictly below live 0.30** becomes zero. Without a Frontier boost, exactly 0.30 gives zero allocation weight; a legacy Frontier boost can raise that boundary score before sizing. Frontier Optionality 0–5 can subsequently multiply a positive post-threshold score by **1+(max boost%/100)×score/5**, capped at one; it requires positive expected CAGR/upside, nonstale overlay and a non-Sell rating.

### Step 2: relative targets and caps

**Allocation weight=max(0, final score−minimum threshold)^allocation power** (live 1.9). **Uncapped midpoint=target total×stock weight/Σstock weights** (live target total 100%). When risk caps are enabled, use the strictest of live **20% max single stock**, **0.5% when Core net<0**, **2.5% when Core net<0.3**, and a progressive high Core Bear cap. The latter starts at Bear confidence 6 and reaches a 5% limit at confidence 9, interpolating from the uncapped target. Redistribute capped excess iteratively among still-uncapped positive-weight stocks; target can remain unallocated if caps bind everywhere.

Before reserve, **Target Low=midpoint×(1−add tolerance)** and **Target High=midpoint×(1+trim tolerance)**; live tolerances are 15%/30%.

### Step 3: Dynamic Reserve

For each stock, compute **scenario-weighted CAGR=Σscenario probability×CAGR(scenario midpoint/current price)**. **Excess CAGR=scenario-weighted CAGR−benchmark yield**. **Attractiveness=clamp((excess−minimum excess)/(full excess−minimum excess),0,1)**. Take the pre-reserve target-midpoint-weighted mean attractiveness across stocks as portfolio opportunity score. Then:

**Reserve%=minimum reserve+(1−opportunity score)×(maximum reserve−minimum reserve).**

Live benchmark/minimum/full excess are **3.7%/2%/5.5%**; min/max reserve **0%/80%**. If pre-reserve target sum exceeds **100−Reserve%**, uniformly scale all stock targets and bands by (100−Reserve%)/pre-reserve target sum; never scale upward. This sets final target bands and the dollar reserve.

### Step 4: action and amount

An owned Sell/Strong Sell or zero target suggests Sell. Otherwise below final Target Low suggests Add, above Target High suggests Trim, inside suggests Hold; an unavailable weight yields Undetermined. An enabled rating guardrail turns a proposed Add for a non-Buy rating into Watch / Rating Guardrail. High Extension Risk can turn an allowed Add into Watch / Extended. A near earnings release produces a **display-only** warning.

**Add raw amount=max(0, portfolio value×target midpoint/100−market value).**  
**Trim raw amount=max(0, market value−portfolio value×Target High/100).**  
Sell exits owned whole shares. Convert a raw amount to **floor(amount/current price)** shares with Decimal tolerance; cap trims to owned whole shares. A fractional holding warns and only its whole-share portion can be suggested. Live minimum executable amount is **$300**; below-minimum and sub-one-share suggestions are nonexecutable.

### Step 5: funding

**Projected cash before buys=cash-like available+executable sell/trim proceeds.**  
**Buy budget=max(0, projected cash−portfolio value×Dynamic Reserve%/100).**

For each eligible Add, priority **=0.50×Linear score+0.20×min(desired amount/portfolio value/0.05,1)+0.20×normalized CAGR score+0.10×normalized Core net score**. Sort by priority, Linear score, expected CAGR, upside and symbol. Assign min(desired shares, floor(remaining budget/price)) whole shares, apply minimum trade and subtract funded amount. Report desired versus executable action and funded/unfunded demand. If positive budget funds no ordinary buy, a bootstrap path can fund minimum-lot candidates.

### Manual execution and simulation

A buy trigger is met at price **≤ trigger**. A sell/trim trigger uses configured at_or_above or at_or_below. Trigger status can be eligible, waiting, price_unavailable or no_manual_trigger. Waiting/unavailable blocks proposed execution. If a waiting buy reserves cash, calculate **gap=max(0, portfolio value×target midpoint/100−owned shares×buy trigger price)**; floor(gap/trigger price) shares, multiply planned amount by reserve percentage, provided it meets the minimum trade. Fill requests by priority up to post-reserve budget; fulfilled reservation reduces immediate buy funding. The response shows requested, fulfilled, unfulfilled, current-cash and projected-proceeds portions.

A named simulation belongs to one IBKR account. It may add hypothetical USD cash and has independent triggers; its calculation adds this cash **once** to derived portfolio value, actual cash and available cash-like funds, leaving real caches untouched. It recalculates from current holdings/analysis/settings when requested, rather than freezing a historical portfolio. Its with- and without-trigger plans share the base allocation calculation.

### Legacy bucket plan, still calculated by the API

The older action_plan array is computed alongside linear_action_plan. Its candidate inclusion and cash-equivalent treatment are shared. It is useful for understanding older response fields, but its bucket targets, score breakdown and automatic triggers are **not** the current Linear target.

For a candidate, normalize upside between action_upside_zero_score and action_upside_full_score and Core net between action_core_diff_zero_score and action_core_diff_full_score. Core Bear confidence reduces a risk modifier linearly from 1 at its start threshold to 0.5 at its full threshold. **Core score=upside score×Core conviction score×Core risk modifier.** Potential contribution is gated by minimum upside, Potential Bull confidence and Potential net; when eligible, normalized Potential net gives a bounded potential component. A separate allocation score is the normalized weighted sum of upside, Core and Potential scores, multiplied by **1−(1−Core risk modifier)×allocation risk penalty strength**. Bucket-sizing score follows the analogous bucket-sizing weights/penalty. A weighted eligible count is either a bounded interpolation of bucket-sizing score or a binary 1 for positive score if weighted counts are disabled.

With dynamic bucket sizing enabled, each Strong Buy/Buy/Speculative Buy/Hold bucket target is **min(weighted eligible count, max effective count)×weight per effective stock**, capped by its max bucket target. If raw equity targets exceed **100%−minimum cash target**, compress buckets proportionally to their current amount times their configured compression weight, repeating until within capacity. A stock's preliminary target is **effective bucket target×company bucket score/total scores in that bucket**. Fixed mode instead uses configured bucket targets and can add the legacy Potential bonus. Apply the strictest rating/single-stock/negative-Core cap; form rating-specific target bands, including an absolute minimum width. An optional post-cap redistribution path applies to the legacy plan. The legacy execution layer applies its own cash funding and whole-share constraints.

Under the live allocation-based legacy trigger mode, an owned holding's price at a target weight t (fraction) is obtained by solving the weight equation: **trigger base=t×(portfolio value−current market value)/(shares×(1−t))**. Anchor Add to Target Low and Trim to Target High. A multiplier derived from stored Momentum and Extension Risk moves that base within configured minimum/maximum multipliers; unowned starter buys use current price as fallback. The legacy decision checks rating, target-band status, trigger price, trigger quality, momentum and extension. Its alternative required-upside mode (when allocation-based triggers are disabled) uses **expected price/(1+required upside ratio)**, with required upside adjusted for underweight, overweight and quality. These automatic trigger calculations do not populate Linear trigger prices; the latter are null compatibility fields. The separately saved **manual execution triggers** described above are the active with-trigger layer for Linear.

## 6. Momentum and extension

The deterministic momentum service uses IBKR regular-hours daily TRADES bars, default **1 Y**, and QQQ as benchmark. It derives 20/60/120-bar returns, benchmark-relative returns, 50/200-bar averages and 50-day slope, recent highs, volume ratios, 20-bar ATR and positive-return consistency. Each metric is linearly scaled between fixed weak/strong anchors; missing metrics usually take neutral 0.5.

| Component | Weighted inputs |
| --- | --- |
| Trend | 0.30 price/SMA50, 0.25 price/SMA200, 0.25 SMA50/SMA200, 0.20 SMA50 slope |
| Relative strength | 0.25 relative 20-bar, 0.45 relative 60-bar, 0.30 relative 120-bar |
| Volume | 0.55 recent/older mean volume, 0.45 up/down volume; neutral if unavailable |
| Price structure | 0.50 distance from 52-week high, 0.30 from 3-month high, 0.20 positive-return consistency |

**Momentum (0–5)=5×(0.35×trend+0.25×relative strength+0.20×volume+0.20×price structure).**  
**Extension Risk (0–5)=5×(0.40×scaled price/SMA50+0.35×scaled 20-bar return+0.25×scaled ATR%).**

Both are clamped 0–5. At least 200 bars means OK, fewer valid bars Partial, missing close Error. Live high-extension guardrail threshold is **4** and can defer an Add. Momentum does not directly enter the five-component Linear score.

The fixed 0→1 scaling anchors, in the same order as each component above, are: Trend **−10→10%, −20→20%, −10→10%, −5→5%**; relative strength **−10→10%, −15→15%, −20→20%**; volume ratios **0.75→1.50, 0.70→1.50**; distance from highs **−50→0%, −25→0%**, with consistency already 0–1; Extension Risk **10→30% above SMA50, 15→40% 20-bar return, 4→12% ATR/current close**. Outside an anchor range the component clamps to 0 or 1. The 20/60/120 return is 100×(latest close/prior close−1); relative return subtracts the benchmark return over the same bar count. ATR is the mean of the last 20 true ranges, where true range is the maximum of high−low and distances to the previous close.

## 7. Configuration behavior and historical inventory

The inventory below records the earlier reviewed configuration snapshot. Current
v2 settings are separately exposed as `rating_settings_v2` and
`linear_settings_v2`, with their respective defaults and model version fields.
Use the rating v2 and Linear v2 documents and a read-only live configuration
response for current decisions; do not treat this dated inventory as exhaustive.

General settings are stored as app_settings strings, read with type checking/default fallback and validated on write. Prompt template settings are separately stored for business model, key variables, Core evidence, scenarios, recent-event candidate/check and earnings watchpoint generation/analysis. They shape **future** AI output, not past saved versions. Environment settings choose IB host/port/client ID, OpenAI key/model/reasoning/temperature/timeouts and performance logging. Quote wait settings affect acquisition time/opportunity, not formula coefficients.

The full live inventory below allows reproduction of the November 2026 settings. **Linear** keys and shared cash/inclusion/minimum-trade settings affect the current target or execution; **legacy action_ bucket/automatic-trigger** keys affect a separately returned plan. Merely being present in the API does not mean a key affects Linear Allocation.

#### IB acquisition and scenario generation

| Setting key | Live value |
| --- | --- |
| ib_price_wait_seconds | 10 |
| ib_delayed_price_extra_wait_seconds | 5 |
| scenario_multi_pass_enabled | true |
| scenario_pass_count | 5 |
| scenario_outlier_filter_enabled | true |

#### Rating thresholds (affect rating and its Linear modifiers)

| Setting key | Live value |
| --- | --- |
| min_conviction_hold_threshold | 4.2 |
| strong_buy_min_upside | 60 |
| strong_buy_min_diff | 1 |
| strong_buy_min_bullish_confidence | 5.7 |
| buy_min_upside | 30 |
| buy_min_diff | 0.25 |
| buy_min_bullish_confidence | 5.2 |
| speculative_buy_min_upside | 75 |
| speculative_buy_min_diff | 0.1 |
| speculative_buy_min_bullish_confidence | 4.7 |
| speculative_buy_min_core_diff_floor | -0.15 |
| speculative_buy_min_potential_bullish_confidence | 5 |
| speculative_buy_min_bullish_potential_drivers | 3 |
| strong_sell_max_upside | 5 |
| strong_sell_max_diff | -1 |
| strong_sell_min_bearish_confidence | 5.7 |
| sell_max_upside | 15 |
| sell_max_diff | -0.3 |
| sell_min_bearish_confidence | 5.2 |

#### Probability model (affects valuation and downstream allocation)

| Setting key | Live value |
| --- | --- |
| probability_source_mode | hybrid |
| hybrid_ai_weight | 0.7 |
| hybrid_backend_weight | 0.3 |
| backend_base_max_probability | 60 |
| backend_base_min_probability | 35 |

**Shared inputs:** inclusion affects the candidate universe, cash-equivalent settings affect cash and equity candidate membership, minimum cash affects reserve floor, and minimum trade controls executable size. Some inclusion switches also drive the legacy plan.

#### Shared Action Plan inputs

| Setting key | Live value |
| --- | --- |
| action_min_cash_unallocated_target | 0 |
| action_include_current_positions | true |
| action_include_strong_buy | true |
| action_include_buy | true |
| action_include_speculative_buy | true |
| action_include_hold_only_if_owned | true |
| action_include_sell_only_if_owned | true |
| action_min_executable_trade_amount | 300 |
| action_treat_cash_equivalents_as_cash | true |
| action_cash_equivalent_symbols | SGOV |

**Linear inputs:** ranges and five weights determine the score; penalty/bonus/optionality keys modify it; threshold/power determine relative capital; cap/band/reserve/guardrail keys shape targets and execution. The compatibility target_band_tolerance and high_bearish_confidence_threshold values are retained for older saved configurations; the distinct add/trim tolerances and min/max bearish thresholds are the active live keys.

#### Linear scoring, reserve, caps and execution

| Setting key | Live value |
| --- | --- |
| linear_allocated_target_total_pct | 100 |
| linear_reserve_benchmark_yield_pct | 3.7 |
| linear_min_equity_excess_cagr_pct | 2 |
| linear_full_attractiveness_equity_excess_cagr_pct | 5.5 |
| linear_max_reserve_pct | 80 |
| linear_min_expected_cagr | 5.5 |
| linear_full_expected_cagr | 20 |
| linear_min_upside | 25 |
| linear_full_upside | 120 |
| linear_min_core_net | 0 |
| linear_full_core_net | 1.5 |
| linear_min_potential_net | -0.2 |
| linear_full_potential_net | 1.5 |
| linear_expected_cagr_weight | 10 |
| linear_upside_weight | 40 |
| linear_core_confidence_weight | 45 |
| linear_potential_confidence_weight | 4 |
| linear_confidence_quality_weight | 1 |
| linear_min_score_threshold | 0.3 |
| linear_score_allocation_power | 1.9 |
| linear_zero_target_if_expected_cagr_negative | true |
| linear_zero_target_if_upside_negative | true |
| linear_max_single_stock_pct | 20 |
| linear_target_band_tolerance_pct | 15 |
| linear_add_band_tolerance_pct | 15 |
| linear_trim_band_tolerance_pct | 30 |
| linear_enable_risk_caps | true |
| linear_negative_core_net_cap_pct | 0.5 |
| linear_low_core_net_threshold | 0.3 |
| linear_low_core_net_cap_pct | 2.5 |
| linear_high_bearish_confidence_threshold | 7.5 |
| linear_high_bearish_confidence_min_threshold | 6 |
| linear_high_bearish_confidence_max_threshold | 9 |
| linear_high_bearish_confidence_cap_pct | 5 |
| core_confidence_penalty_threshold | 0.35 |
| core_confidence_penalty | 0.04 |
| upside_penalty_threshold | 35 |
| upside_penalty | 0.02 |
| potential_confidence_penalty_threshold | 0 |
| potential_confidence_penalty | 0.01 |
| hold_rating_penalty_enabled | true |
| hold_rating_penalty | 0.02 |
| speculative_buy_rating_penalty | 0.15 |
| linear_rating_bonus_enabled | true |
| linear_strong_buy_rating_bonus | 0.03 |
| linear_buy_rating_bonus | 0.02 |
| linear_frontier_optionality_max_boost_pct | 15 |
| linear_block_buy_actions_for_hold_rating | true |
| linear_high_extension_guardrail_enabled | true |
| linear_high_extension_risk_threshold | 4 |
| linear_release_date_warning_days | 30 |

**Legacy inputs:** these remain exposed in the general configuration and are used by the separately calculated bucket Action Plan or automatic trigger diagnostics. Their values do not enter the five-component Linear target formula.

#### Legacy bucket and automatic-trigger configuration

| Setting key | Live value |
| --- | --- |
| action_bucket_strong_buy_target | 45 |
| action_bucket_buy_target | 35 |
| action_bucket_speculative_buy_target | 10 |
| action_bucket_hold_target | 10 |
| action_bucket_cash_target | 0 |
| action_bucket_sell_target | 0 |
| action_bucket_strong_sell_target | 0 |
| action_use_dynamic_bucket_sizing | true |
| action_use_weighted_eligible_count | false |
| action_redistribute_post_cap_excess | true |
| action_weighted_count_min_score | 0.15 |
| action_weighted_count_full_score | 0.75 |
| action_weighted_count_max_contribution | 1 |
| action_max_potential_score_contribution | 0.2 |
| action_allocation_upside_weight | 0.6 |
| action_allocation_core_weight | 0.3 |
| action_allocation_potential_weight | 0.1 |
| action_allocation_risk_penalty_strength | 0.6 |
| action_bucket_sizing_upside_weight | 0.55 |
| action_bucket_sizing_core_weight | 0.35 |
| action_bucket_sizing_potential_weight | 0.1 |
| action_bucket_sizing_risk_penalty_strength | 0.5 |
| action_strong_buy_weight_per_effective_stock | 8 |
| action_strong_buy_max_effective_count | 20 |
| action_strong_buy_max_bucket_target | 75 |
| action_strong_buy_compression_weight | 0.1 |
| action_buy_weight_per_effective_stock | 5 |
| action_buy_max_effective_count | 12 |
| action_buy_max_bucket_target | 45 |
| action_buy_compression_weight | 1.5 |
| action_speculative_buy_weight_per_effective_stock | 1.5 |
| action_speculative_buy_max_effective_count | 4 |
| action_speculative_buy_max_bucket_target | 7.5 |
| action_speculative_buy_compression_weight | 1.8 |
| action_hold_weight_per_effective_stock | 2 |
| action_hold_max_effective_count | 12 |
| action_hold_max_bucket_target | 10 |
| action_hold_compression_weight | 2.5 |
| action_allow_manual_include_exclude | false |
| action_upside_zero_score | 10 |
| action_upside_full_score | 100 |
| action_core_diff_zero_score | 0 |
| action_core_diff_full_score | 2 |
| action_core_bearish_penalty_start | 5 |
| action_core_bearish_penalty_full | 8 |
| action_max_potential_bonus_weight | 2 |
| action_potential_diff_minimum | 1 |
| action_potential_diff_full_score | 2 |
| action_potential_bullish_confidence_minimum | 4.5 |
| action_potential_bonus_upside_minimum | 30 |
| action_max_single_stock_weight | 100 |
| action_max_strong_buy_stock_weight | 15 |
| action_max_buy_stock_weight | 6 |
| action_max_speculative_buy_stock_weight | 3 |
| action_max_negative_core_weight | 2 |
| action_max_very_negative_core_weight | 1 |
| action_min_target_weight_to_show | 1 |
| action_band_lower_multiplier | 1 |
| action_band_upper_multiplier | 1.2 |
| action_target_band_lower_multiplier | 0.8 |
| action_target_band_upper_multiplier | 1.2 |
| action_speculative_band_lower_multiplier | 1 |
| action_speculative_band_upper_multiplier | 1.3 |
| action_min_absolute_band_width | 1 |
| action_strong_add_below_target_multiplier | 1 |
| action_strong_trim_above_target_multiplier | 1.5 |
| action_min_trade_gap_percent | 1 |
| action_starter_buy_max_initial_weight | 1 |
| action_use_allocation_based_triggers | true |
| action_momentum_add_max_raise | 0.08 |
| action_momentum_add_max_lower | 0.1 |
| action_extension_add_max_lower | 0.1 |
| action_momentum_trim_max_raise | 0.15 |
| action_momentum_trim_max_lower | 0.1 |
| action_extension_trim_max_lower | 0.15 |
| action_min_trigger_multiplier | 0.75 |
| action_max_trigger_multiplier | 1.25 |
| action_add_required_upside | 30 |
| action_strong_add_required_upside | 30 |
| action_starter_buy_required_upside | 30 |
| action_trim_remaining_upside | 10 |
| action_sell_remaining_upside | 1 |
| action_starter_buy_base_required_upside | 0.25 |
| action_add_base_required_upside | 0.3 |
| action_strong_add_base_required_upside | 0.4 |
| action_hold_extra_add_required_upside | 0.5 |
| action_trim_remaining_upside_threshold | 0.1 |
| action_sell_remaining_upside_threshold | 0 |
| action_underweight_discount_max | 0.1 |
| action_quality_discount_max | 0.1 |
| action_overweight_penalty_max | 0.15 |
| action_low_quality_penalty_max | 0.15 |
| action_trigger_min_required_upside | 0.1 |
| action_trigger_max_required_upside | 0.8 |
| action_strong_trim_gap_threshold | 0.25 |
| action_redistribute_capped_excess | false |
| action_allow_bucket_underallocation | true |
| action_show_unallocated_bucket_amount | true |

### Important current-vs-default distinction

Code defaults are used when saved settings are missing/invalid. The recorded minimum Linear Score was **0.30** as of December 3, 2026; verify saved settings before each review. Similarly, code default rating thresholds differ from the live values above. Record configuration, account, analysis version, effective overlay freshness and price provenance when reproducing any result.

## 8. Source and verification map

| Topic | Repository source (the historical review originated in PR #65) |
| --- | --- |
| Server, environment, settings and database | [web_server.py](https://github.com/alexalmeidabr/bakingmoney/blob/main/web_server.py) |
| Confidence, expected price and upside | [analysis_service.py](https://github.com/alexalmeidabr/bakingmoney/blob/main/analysis_service.py) |
| Probability, scenarios, external overlay | [web_server.py](https://github.com/alexalmeidabr/bakingmoney/blob/main/web_server.py) |
| Cash summary, allocation and funding | [web_server.py](https://github.com/alexalmeidabr/bakingmoney/blob/main/web_server.py) |
| Quotes and triggers | [action_plan_prices.py](https://github.com/alexalmeidabr/bakingmoney/blob/main/action_plan_prices.py) |
| Momentum | [momentum_service.py](https://github.com/alexalmeidabr/bakingmoney/blob/main/momentum_service.py) |

This is a source review plus a read-only live settings check, not a test against a particular private portfolio. No analysis, settings, positions or orders were modified.

**December 17, 2026 Frontier integration:** Linear v2 applies the manually entered 0–5 Frontier Score as a multiplier when the return-above-reserve and rating/ownership checks pass: `min(1,S*(1+max_boost_pct/100*F/5))`. The existing shared `linear_frontier_optionality_max_boost_pct` retains its saved value (15% when read on December 17), with source default 10%. Missing scores are neutral. Action Plan and Simulator share this policy; diagnostics identify it as `linear_v2_frontier_allocation_independent_2026_12_17`. See [Linear v2](../linear-v2.md) for sizing effects and guards.

The score threshold, minimum Base CAGR and maximum Bear loss remain allocation gates and are evaluated before Frontier. They no longer block the Frontier multiplier. A boosted score does not rescue failed allocation eligibility.

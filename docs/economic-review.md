# Economic review contract v1

For [fresh_review_v1](fresh-review.md), the common Base and driver coverage
come from new evidence. Include the fresh marker in the context. The isolated
challenger receives fresh_validation.audit_input with all actual cases and
the reproduced server context. Preserve the lead adjudication before opening
the saved comparison. The final mapped preview must reproduce that exact
economic review. Both supported versions retain their existing adoption rules.
For fresh scenario JSON under either version, use only the [fresh role fields](agentic-review-provenance.md#fresh-full-reviews). Preserve every separate dependency and companion.

## Effective economic contract

**Full v2 Work submissions.** The scoring rubric does not select the economic contract. Dry run and save require typed `economic_review` and bound financial identities and review records. Default to `economic_review_v1`. Only explicitly adopted operating `economic_review_v2` adds asset coverage. Financial-sector models stay on v1. Hold unsupported or conflicting cases. Only a tracked, server-verified original pre-rollout validation qualifies for the historical exception, without new certification.

**Economic safeguards** (`economic_safeguards_2026_12_17`) remain mandatory. Follow startup and the applicable contract. Keep substantive coordinator review and independent challenge. Analysts verify source truth, independence and realism. Verify live settings and treat dated calibration and implementation as history. No change to scoring, aggregation, ratings, Linear or save authority.

For `/api/analysis/{symbol}/agent-scenarios`, keep the full sector-specific
capital model, probability rules, Frontier and portfolio allocation unchanged.
Follow [startup](work-review-preflight.md) and [source adoption](project-sources.md).
For the operating extension only, require user authority, feature support,
explicit v2 startup selection, exact
policy archive and independent readback, the matching event, manifest, marker
and revalidations under [the operating extension](economic-review-v2.md).
For fresh reviews adopt that extension, if applicable, before discovery. Never mix contracts or downgrade.
Neither a capability nor adoption grants an execution, release or save.
The [original validation exception](#legacy-continuation) requires the tracked
original journal and checkpoint. A date alone cannot establish eligibility.

Receipts describe the saved internal baseline, not a later external overlay or
an edited scenario set. Do not present an internal receipt as validation of
different effective blended prices.

The receipt says `identities_validated_review_recorded`. It does **not** certify
source truth, independent thinking, forecast realism or calibrated probabilities.
Missing models, incompatible inputs, unfunded identities, missing challenge
coverage and unresolved material findings reject before a successful submission.

## Workflow

1. Prepare the audited evidence, provisional Base, three score-blind reviews,
   one finalized variable set and five original independent scenario runs under
   the existing methodology. Each scenario agent produces its own annual models.
2. Obtain `POST /api/analysis/{symbol}/economic-review/context` using the full
   structural submission. This read-only endpoint forces noncommit mode even
   when the body has `dry_run: false`. It validates existing structural evidence
   and reviewer provenance, and returns **only bindings**, not save approval.
   Its `save_permitted` is always false and status is `economic_context_only`.
   MCP exposes `get_economic_review_context` and the generic allowlisted route.
3. Use the returned `economic_review_context` verbatim as `economic_review.context`.
   It binds symbol, Base version, evidence, final variables, scoring Base,
   original run hashes/IDs, actual retained/outlier results and aggregate prices
   and probabilities. Price refreshes do not change operating model identities.
4. Finalize the growth/cash, annual models, rationale and stress artifacts. Have
   the independent economic challenger review these **actual inputs**, using
   `economic_review.challenge_input_hash(review)` before adding `challenge`.
   Record lead resolutions and reconcile the scoring Base to one coherent
   modeled Base. Archive original companion files and hashes using existing
   evaluation/archive routes; do not rewrite agent output after the fact.
5. Submit the full `economic_review` with the final `dry_run: true` payload,
   inspect the receipt and stop for read-only work. For a save, require
   authorization and all gates, including exact local approval under supervision.
   Submit the identical request changing **only**
   `dry_run`. If evidence/models/aggregation change, get fresh context and
   economic challenge. A context-only call is never the final dry run.
6. Independently GET the saved version. Read back the contract, receipt and
   status; finish ordinary managed-archive acceptance. Do not resave merely
   because an archive upload failed.

The JSON field `economic_context_only` does not bypass submission validation;
the context operation is a separate, explicitly noncommitting server route.

## Root contract

| Field | Content |
| --- | --- |
| `version` | `economic_review_v1` by default, or `economic_review_v2` only with the operating extension above |
| `policy_version` | `economic_safeguards_2026_12_17` |
| `currency`, `price_currency` | Three-letter model and traded-price currency codes |
| `units` | `millions`: monetary amounts and share counts use millions; prices use per-share/traded-unit currency |
| `context` | Exact result from the context operation; do not invent hashes |
| `methodology_hashes` | SHA256 of each of the ten actual adopted Project Source files, by canonical filename; use those pinned to the run |
| `growth_trajectory` | Comparable reported/guided periods, metric definitions, source IDs, classifications and limitations |
| `cash_reconciliation` | Historical/normalized cash or regulated-capital reconciliation described below |
| `scenario_models` | One financial model per original scenario run, in exact run order, including excluded runs |
| `base_anchor_run_id`, `base_reconciliation_notes` | One coherent model's Base reconciled with provisional scoring Base; explain peer/aggregate differences |
| `forecast_rationales` | One record per run and Base metric: `revenue`, `profit`, `owner_cash` |
| `downside_tests` | Structured funded sensitivities; see deterioration rule below |
| `challenge` | Independent final challenge, source-backed coverage/findings, lead resolutions and actual outlier dispositions |

All numbers must be finite JSON numbers, not booleans. Model identities use
absolute tolerance 0.01 for millions/prices, 0.000001 for million shares, and
relative tolerance 1e-8. These are server constants, not client-loosened limits.
Sources must be accessible IDs from the existing evidence manifest. Hashes
prove consistency of supplied inputs, not that the source facts are true.

### Comparable history and cash normalization

`growth_trajectory.periods` contains unique `{period_end, kind, frequency,
metrics, source_ids}` records. `period_end` is ISO YYYY-MM-DD; `kind` is
`reported` or `guidance`; `frequency` is `quarterly`, `annual` or `ytd`.
Each of `activity`, `net_revenue`, `operating_profit`, `owner_cash` has
`{value, units}`. An unavailable value is null with a nonempty `limitation`;
never invent an organic series, normalized cash or comparable period.

Supply `comparability_notes`, `trajectory_assessment`, and `classifications`
for the four metrics, each one of `accelerating`, `stable`, `decelerating`,
`declining`, `indeterminate`. Fewer than eight reported quarterly periods
requires `limitations`. Annual and YTD periods do not count as eight quarters.
Reviewer/source checks remain responsible for comparability and classification.

`cash_reconciliation` requires `model_type`, `period`, `source_ids` and
`sbc_treatment`, plus `normalized_annual_owner_cash` and `normalization_notes`.
The annual normalized estimate must match every model's opening owner cash.
Its notes must distinguish source period, seasonality, recurring adjustments,
annualization assumptions and uncertainty; a nine-month cash figure is not
automatically an annual run rate. For `operating`, give `operating_cash_flow`, `required_capex`,
`unadjusted_fcf`, `adjusted_fcf`, `owner_cash`, `adjustments`, `owner_adjustments`.
Each adjustment has unique `id`, signed `amount`, `recurrence` (recurring,
nonrecurring or uncertain), `explanation`, and `source_ids`. The server verifies:

```
unadjusted_fcf = operating_cash_flow - required_capex
adjusted_fcf = unadjusted_fcf + sum(adjustments.amount)
owner_cash = unadjusted_fcf + sum(owner_adjustments.amount)
```

For `financial`, use `net_income`, `noncash_sbc`, `capital_retained`,
`sbc_offset_cash`, `other_owner_costs`, `owner_cash` and `capital_basis`:
`owner_cash = net_income + noncash_sbc - capital_retained - sbc_offset_cash - other_owner_costs`.
Do not force bank operating cash flow into an industrial FCF definition.

### Annual financial models

Each model has `run_id`, `run_hash` matching context, `model_type`
(`operating` or `financial`), `funding_notes`, `opening`, and exactly three
named `scenarios` (`Bear`, `Base`, `Bull`). All models must use the cash
reconciliation's model type. `opening` supplies integer `year`, `cash`,
`debt`, `preferred`, `shares`, `profit`, `revenue`, `owner_cash`; a financial
model also supplies `common_equity`. These are economic starting balances,
with source/assumption distinctions explained in the model/archived research.

Each scenario has five consecutive `years` and `valuation`. Required yearly
numeric fields are:

```
year, revenue, profit, owner_cash, other_owner_costs,
debt_issued, debt_repaid, debt_converted,
preferred_issued, preferred_redeemed, preferred_converted, preferred_close,
conversion_shares, conversion_price,
equity_issued_shares, equity_issue_price,
new_awards_shares, sbc_offset_shares, sbc_offset_price, sbc_offset_cash,
buyback_shares, buyback_price,
common_distributions, preferred_dividends, acquisitions, tra_payments, other_cash_uses,
cash_close, debt_close, shares_close, minimum_cash
```

For operating models, `profit` is the specified operating/EBITDA basis before
the following cash deductions; additionally provide `cash_interest`, `cash_taxes`,
`capex`, `recurring_cash_costs`, `working_capital`. Owner cash subtracts those
five fields, `other_owner_costs` and `sbc_offset_cash` from profit. Working
capital may release cash; other cost/financing/share fields are nonnegative.
Do not subtract cash items twice from an OCF-based starting metric.

For financial models, `profit` is net income before preferred dividends;
provide `noncash_sbc`, `capital_retained`, `required_capital`, `other_equity_uses`,
`common_equity_close`. Owner cash uses the capital formula above. Common
equity grows by net income, noncash SBC, common issuance and converted claims,
less common buybacks/distributions, preferred dividends, SBC offset cash and
other equity uses. It must meet required common capital. Cash means freely
available holding-company/equity liquidity after required capital retention,
not customer deposits or other restricted bank liquidity.

For both model types the server verifies these roll-forwards:

```
debt_close = prior debt + debt_issued - debt_repaid - debt_converted
preferred_close = prior preferred + preferred_issued - preferred_redeemed - preferred_converted
shares_close = prior shares + equity_issued_shares + conversion_shares
               + new_awards_shares - sbc_offset_shares - buyback_shares
cash_close = prior cash + owner_cash + debt_issued - debt_repaid
             + equity_issued_shares * equity_issue_price
             + preferred_issued - preferred_redeemed
             - buyback_shares * buyback_price
             - common_distributions - preferred_dividends - acquisitions - tra_payments - other_cash_uses
sbc_offset_cash = sbc_offset_shares * sbc_offset_price
conversion_shares = (debt_converted + preferred_converted) / conversion_price
```

Offsets may not exceed new awards in this contract. Existing awards must be
accounted for in opening shares where applicable. Partial cash offsets leave
the unoffset awards as dilution, rather than charging equivalent dilution
twice. Positive transactions require positive execution/conversion prices.
Cash must cover minimum liquidity in **every** year; debt/preferred cannot
go negative, and shares must stay positive. Cash used for incremental buybacks
cannot also fund debt paydown or SBC offsets.

### Terminal prices and a coherent Base

`valuation` has `level` (enterprise/equity), `basis` (profit/owner_cash/book_value),
positive ordered `multiple_low`, `multiple_high`, nonnegative `other_claims`,
positive `fx_rate`, `shares_per_traded_unit`, `justification`, `cash_cross_check`.
FX converts model currency to traded-price currency; the traded-unit factor
converts ordinary-share value to the ADR or other traded unit.

Enterprise valuation is operating-profit based. Common value subtracts net
debt, remaining preferred principal and other claims from enterprise value.
Operating profit cannot use an equity-level multiple: the validator rejects
that combination rather than allowing operating earnings to bypass net debt.
Equity-level operating owner cash subtracts remaining preferred and other claims.
Financial equity valuation uses common book value, or profit/owner cash after
preferred dividends, and does not subtract ordinary bank funding debt again.
Terminal value per closing share, after FX and traded-unit conversion, must
match the original submitted low/high endpoints. The receipt independently
calculates owner-cash multiples where cash is positive.

The provisional `key_variable_review_packet.base_case.metrics` must have
`revenue`, `profit`, `owner_cash`, `shares` and either `net_debt` (operating)
or `common_equity` (financial), using `{value, unit}`. Money uses e.g.
`USD million`; shares use `million shares`. These must numerically equal
the selected `base_anchor_run_id` model's terminal Base. A coherent original
model is required; unrelated favorable medians are not a synthetic Base.
Explain peer and API aggregate differences in `base_reconciliation_notes`.
Materially changed scoring hurdles still require affected reviewer/preflight
and scenario follow-up under the analytical methodology.

Every `forecast_rationales` row identifies `run_id`, `metric`, `source_ids`,
`mechanism`, `timing`, `funding`, `contrary_evidence`, `falsifier`. The server
requires complete records; analysts judge the evidence, timing and plausibility.
Required profit growth after one/two flat years is calculated in the receipt
when positive endpoints permit that calculation.

### Structured downside tests

If net revenue, operating profit or owner cash is classified as decelerating
or declining, every run needs both `persistent_weakness` and `delayed_recovery`
records in `downside_tests`. Each has `run_id`, `kind`, `financial_model`,
`price_low`, `price_high`, `interpretation`. The stress model keeps that run's
actual opening balances and type, but has one named `Bear` scenario with the
same five-year numeric cash/funding/valuation contract. It need not copy the
submitted Bear's outcomes; reviewers must explain economic severity and
distribution coverage. A persistent-weakness test must have weaker terminal
profit or owner cash than Base; delayed recovery must have weaker first-year
profit or owner cash. Relabeling Base or changing only its multiple is insufficient.
Stable/improving paths may use an empty tests list
with the coverage review explaining why that is appropriate.

Diagnostic residual common value can be zero (limited liability); diagnostic
zero prices do not silently become valid formal scenario submissions. The
existing scenario importer requires positive prices. If a credible formal
scenario needs zero common value/restructuring, stop and resolve that explicit
contract/model limitation, rather than inventing a tiny positive target.

### Independent challenge and findings

`challenge` has `reviewer_id` distinct from model run authors,
`independent_of_model_authors: true`, `input_hash`, `lead_id`,
integer `unresolved_material_count: 0`, `coverage`, `findings`, and
`outlier_dispositions`. `input_hash` canonically hashes all root review
fields **except** `challenge`; a model/history/context change invalidates it.
The whole contract, including all final review records, is separately bound
by the saved submission and receipt hashes.

Exactly one coverage record is required for each of:

```
trajectory_recovery, owner_cash, funding_dilution, persistent_weakness,
terminal_value, concentration, aggregate_outliers
```

Each names every original `run_id` and `aggregate` in `run_ids` and provides
`source_ids`, `assessment`, `sensitivity`, `resolution`. Findings have unique
`id`, `detail`, `sensitivity`, `resolution`, `source_ids`, and disposition
`corrected`, `dismissed_with_evidence` or `quantified_uncertainty`. Uncertainty
is not automatically disqualifying, but needs quantified modeling consequences.
Every original run's ordered outlier disposition contains its `run_id`, actual
boolean `retained`, and a reasoned `resolution`. Statistical distance alone
does not establish that a severe economic downside should disappear.

## Persistence, deployment and compatibility

`economic_review` and `economic_review_receipt` are stored in the version's
existing immutable raw response, and exposed by independent analysis GET.
They therefore travel in normal database backups/restores; no side file or
new database is needed. The receipt includes context/model hashes, terminal
cash/debt/shares, stress outputs, delayed-recovery requirements, scenario
contributions, fixed tolerances and its limited validation scope.

Old versions remain readable with `economic_review_status: not_reviewed_under_contract`.
Scenario-only updates and external overlays retain their existing contract,
and cannot attach an economic receipt pretending to describe a full review.
Legacy scoring versions retain legacy semantics. A full v2 request cannot
silently omit the new contract. Original exact saved retries return their
stored result before current validation, preserving idempotent recovery.

<a id="legacy-continuation"></a>

Pre-existing pinned reviews are not silently migrated. The server initializes
an internal, backup-preserved `economic_review_rollout_at` once. To finish a
tracked run created before that deployment boundary, the caller may explicitly
provide `economic_review_legacy_run_id` and `economic_review_legacy_reason`
instead of `economic_review`. The server verifies the real operations journal,
matching company/Base, nonterminal/noncancelled status, completed scenario
validation, no pending restore reconciliation, and save authorization recorded
on the run. Scenario validation must have completed **before deployment** and
match its original persisted completion event and lease. The immutable managed
archive must predate deployment, have exactly the original journal pins, and
contain the full original submission (`.json` or `.json.gz`) and successful
dry-run receipt listed in that accepted validation event. Archive digests/sizes
are checked against the event, and both documents must bind to the exact
original submission fingerprint. Only `dry_run` and the two explicit legacy
selector/reason fields are excluded when comparing the continuation request.
All evidence, variables, scenarios and other analysis fields must match.

The server checks persisted event history, not just GET's last 100 events.
Changed/revalidated analysis inputs after the accepted checkpoint revoke
eligibility; stage status or age alone is never sufficient. Checkpoint JSON
and gzip inflation are bounded to 16 MiB per artifact. Missing, mismatched,
unverifiable or unsuccessful historical proof requires the new full economic
contract instead of an inferred exemption. Newly created/fictitious runs
cannot use this continuation path.
The receipt says `grandfathered_original_pins`, preserves actual run hashes
and reason, the original submission hash, completion event and verified artifact
references, and expressly does not claim new economic validation. This is
an explicit historical continuation, not a way to label old research newly audited.

No live model or IB call is needed for this validator. Tests use synthetic
fixtures, temporary databases and mocked service boundaries. The synthetic
fixture helper is for tests only and must never generate company forecasts.

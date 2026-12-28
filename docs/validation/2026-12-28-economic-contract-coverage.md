# Economic asset coverage and existing-review compatibility validation

Base: current main `4a9789f34df387b91c4ae3ae165e8bd9ad42176f`.
All code and assertions ran in isolated source copies, temporary databases and
loopback HTTP/stdio-MCP fixtures. No live company review, source attachment,
valuation, broker, setting or model service was modified or called.

## Scope and safeguards

Opt-in `economic_review_v2` adds explicit nonoperating holdings, annual purchases,
sales, distributions, taxes, costs, ongoing funding, matched noncash contributions,
remaining ownership and terminal net asset value/operating overlap. It retains
all existing funded identities, positive formal-price rules, source provenance,
coherent Base, actual outliers and independent challenge checks; an eighth scope
requires explicit asset coverage. Equity owner-cash and enterprise profit retain
their distinct debt treatment, with explicitly justified actual cash inclusion.

`economic_contract_coverage_v1` provides immutable CAS adoption using exact
archived policy/manifest bytes and the original complete run/Base/pin map. Actual
committed saves are reconciled under archive-then-operations lock order. Adoption
does not mutate stages, histories, attempts, blockers, saving intent or original
contracts. Fresh compatible invocations and complete original reviewer/scenario
model bundles are required; registering a contract cannot relabel an old author.
Read-only intent, unresolved findings, host uncertainty and restore holds remain.
Final save must match the archived successful dry run, changing only `dry_run`.

The named read-only MCP compatibility tool, startup negotiation, persisted
adoption marker, version readback and backup/restore are covered. V1 remains the
default and supported historical contract. The ten canonical methodology files
and existing continuation/correction policy bytes are byte-identical to main.
No v2 financial-sector support or automatic migration/dispatch is claimed.

## Tests

- **29 new tests passed** across `test_economic_assets`,
  `test_economic_contract_compatibility`, `test_economic_contract_submission` and
  `test_economic_contract_http` (9.361s on the recorded run). Cases cover separate
  unsold assets, funded partial sale and tax/cost effects, noncash contributions,
  over-disposal/free purchases, duplicated claims, gross/net/ownership identity
  errors, negative net asset components, fake cash, ignored/downgraded v2 fields,
  source/Base/challenge mismatches, unchanged original outputs, exact dry-run/save
  equivalence, real save/readback/retry, read-only save refusal, malformed proof,
  full original-pin preservation and a handwritten META-style blocked-lead
  lifetime-counter snapshot. HTTP/MCP tests use the real tool protocol and API,
  including a committed result without journal save receipt and backup restore.
- **244 existing regressions passed** (53.262s): `test_economic_review`,
  `test_agent_scenario_submission`, `test_work_review_preflight`,
  `test_review_preparation`, `test_review_handoffs`,
  `test_review_reservations_http`, `test_review_recovery`,
  `test_review_continuation`, `test_review_correction`,
  `test_review_saved_results_http`, `test_review_replacement_http`,
  `test_backup_restore`, `test_evaluation_backup`, `test_bakingmoney_mcp_server`,
  `test_mcp_http`.
- After the final startup-negotiation adjustment, **38 startup/handoff/HTTP checks
  passed** (7.755s). After relocating the additive event hook to keep infrastructure
  guards ahead of adoption, all **9 adoption tests passed** again (0.380s).
- Python compilation and `git diff --check` passed.

These are targeted suites and scoped repeat checks, not a claim that full
repository discovery ran. Test numeric fixtures are synthetic and never company
forecasts. Validator success does not certify facts, real independent authors,
fair value, forecast quality or investment merit.

## Review correction: unfunded circular transfers

The review reproduced a full successful dry run with zero opening ownership and
no cash acquisitions, using reciprocal exchanges to manufacture 200 million of
sale receipts. The correction validates each declared exchange in list order
against ownership already available, then validates sales against the remaining
units. Later receipts cannot fund earlier exchanges. Only relative rounding is
allowed when consuming units; an absolute tolerance cannot seed an unowned asset.

Eight added tests cover reciprocal cycles in either order (both retained units
and sale cash), an unrelated owned holding, funded multi-step chains and sales,
cash-purchase-funded chains, reuse before a later receipt, tiny-unit bootstrap
attempts and valid decimal splits. The complete synthetic original-output,
independent-stage and archive path now rejects the reproduced final dry run;
its rejected preview cannot authorize a save and the temporary database retains
only its original version. The focused run reproduced failures before the fix
and all eight tests passed after it.

After the correction, **281 tests passed** (70.180s): all **37 new-contract tests**
(including those eight regressions) and the **244 existing regressions** listed
above. Python compilation and `git diff --check` also passed.

The supporting v2 policy now explicitly defines transfer execution order. Its
discovered SHA256 changes accordingly; callers must archive and read the matching
deployed bytes. No canonical methodology file or existing run pin was changed.

## Parallel recovery PR148

An isolated combination used PR148 head
`553b270e4ddc6bfc66c95dba06c0feedbe2283f4` and this change. All five shared
paths (`review_runs.py`, `review_recovery.py`, `review_saved_results.py`,
`review_status.py`, `work_review_preflight.py`) merged cleanly with Git's actual
three-way file merge. **47 combined new-contract/infrastructure tests passed**
(11.488s). The PR148 changes are not included in this branch; it targets main
independently. Recheck if either branch changes before merging.

## Rollout

Merge and deploy the reviewed matching app/MCP code. Add supporting Project Source
`docs/economic-review-v2.md`, replace `docs/project-sources.md`, and refresh tools
for `get_economic_contract_compatibility`. Select v2 and its explicit feature in
new startup requirements only when adopting it. Existing reviews, including META,
still need exact policy/archive readback, explicit per-run adoption, outstanding
finding resolution and all affected fresh analytical gates. Deployment does not
resume META, migrate its pins, approve a save or resolve its preferred factual
amendment. No canonical ten-file replacement is required for this PR.

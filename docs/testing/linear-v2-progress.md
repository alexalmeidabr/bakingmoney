# Implementation ledger: docs/superpowers/plans/2026-12-16-linear-v2.md

Baseline: all remote-main blobs match; 48 focused Python tests pass. Existing full-suite baseline issues are recorded in rating-v2-2026-12-16.md and will be checked against this base.

Tasks: pure model/settings; application/configuration/execution; UI; validation/review/PR.

Task 1 complete: ten pure model tests failed before implementation, then passed. Literal score, neutral/signed/missing support, coherent price basis, total-loss scenarios and bounded allocation covered.

Task 2 complete: ten synthetic/temporary-DB integration tests cover configuration isolation, latest v2 routing, same-price rating, pending exposure, unknown exposure blocking, Hold permission, reserve scaling, simulator cash and minimum lots. Combined focused Python suite: 56 passed. The previous rating-v2 test asserting allocation never changes with rating settings was updated for the now-authorized migration; explicit legacy analysis reads remain unchanged.

Task 3 complete: separate v2 form and explanations, raw support in both shared allocation tables, v2 decision status, reserve/cap residual display. Three new DOM tests failed before implementation then passed; complete JS suite: 275 passed.

Ruling: v2 minimum-lot bootstrap must not exceed the target midpoint. Legacy bootstrap behaviour is preserved; the approved v2 policy has no forced minimum position, and rounding must not defeat its caps.

Ruling: the shared legacy reserve helper scaled only when the capped pool exceeded deployable equity. V2 explicitly multiplies its entire capped pool by 1 - reserve/100, including underfilled pools, matching the approved offline comparison. Legacy reserve semantics remain unchanged.

Calibration reconciliation: production calculator matches all 75 approved scores and all 75 targets to 1e-8 using the frozen price bases and saved settings. Equity 95.7115092601%, total unallocated 4.2884907399%. The private export and reconciliation script remain outside Git.

Full suite comparison: 737 feature tests versus 717 unchanged-base tests. Both have the same single source-text navigation assertion failure and Windows symlink-privilege error, plus one skip. Dependency gaps from the first run were resolved from cached packages in the isolated test dependency directory; no live app environment was changed.

Final review: independent read-only whole-branch reviewer, range 9066bb9..56c1636. No Critical findings. Fixed evidence-version mismatch in regular/manual details, displayed-support sorting, and complete price/rubric/scenario provenance. All reproduced in failing tests and then passed. Simulator evidence is also pinned to the row version, including a newer latest-version race.

Final: Ruling: support sorting and omitted price/rubric/scenario provenance were regraded from Minor to Important because comparison and interpretation are part of the approved financial decision interface. Both were fixed in the one review-fix pass; no deferred findings.

Final validation: 218 focused Python tests and 278 JavaScript tests pass; final full discovery runs 738 versus 717 baseline, with exactly the same one failure, one Windows permission error and one skip. Compilation, JS syntax and diff checks pass. Final offline reconciliation remains 75/75 scores and targets to 1e-8.

Review scope rulings: live visual rendering is covered by DOM behaviour tests rather than a live-app session (remaining risk: visual styling); production evidence quality is surfaced by validated inputs/Pending data rather than new issuer research (risk: saved assumptions); financial calibration follows the user's approved proposal, without claiming optimality (risk: future returns); broker execution remains outside a recommendation-only application change (risk: actual fills); deployment awaits PR merge/pull (risk: environment differences); private export reconciliation was performed by the implementing agent, not the reviewer, and its export is kept outside Git (risk: no second independent reproduction of that private input). No additional permissions or scope expansion were inferred.

# Economic-review validation — 17 December 2026

Validated against main `5a744745757f3f702ea320a357cccc4f9a6aed03`, which includes
Frontier PRs 100 and 101. No live company evaluation/save, model call, IB call,
user database, credential or configuration was used as a fixture. The local
test snapshot was obtained through the GitHub connector after direct Git
checkout encountered a certificate-chain error; changed files are committed
on top of the original main tree, not the local snapshot's synthetic commit.

The final regression command passed **158 tests**:

```bash
python -m unittest test_economic_review test_agent_scenario_submission test_bakingmoney_mcp_server test_backup_restore test_evaluation_archive test_evaluation_backup test_review_runs test_review_reliability_api test_key_variable_review_preflight test_rating_v2_integration test_linear_v2_integration test_http_concurrency -q
```

Coverage includes finite numbers/types, normalization, coherent numeric Base,
annual cash/debt/preferred/share identities, SBC offsets and conversion,
interim liquidity/common capital, source/run/context hashes, history frequency,
mandatory funded deterioration sensitivities, terminal price identities,
reviewer coverage, unresolved findings, actual outlier dispositions, missing
contract fail-closed behavior, noncommitting HTTP/MCP context, independent
readback, exact retries, backup preservation and tracked legacy continuation.
Operating and financial-sector synthetic models both pass. No tests prescribe
a target price or a particular real company's probability distribution.

`git diff --check` and Python compilation of changed modules also passed.
One earlier broad run hit a concurrent exact-replay timing failure (409 after
the first response); the same test passed in isolation and in the final full
run. Concurrency/retry/lock behavior was not changed to conceal that observation.

The backend receipt certifies supplied identities and recorded review work.
It cannot establish that the facts, independence attestations, terminal
multiples, forecast plausibility or probabilities are correct. Independent
economic judgment and evidence checks remain required.

## Independent-review fixes

The two reported defects were reproduced as failing regressions against PR
head `3703da1`: changed forecasts could reuse a grandfathered journal, and
operating profit could be valued directly as equity without deducting debt.

Legacy continuation now verifies the original predeployment completion event,
matching immutable archive pins/artifacts, the original full submission and
its successful dry-run receipt. It compares the exact original payload
fingerprint and reads complete event history. Missing proof, changed evidence
or scenarios, altered pins, postdeployment revalidation, tampered files and
failed receipts reject. Valid gzip checkpoints and exact save retries/readback
remain covered. The valuation compatibility matrix now requires operating
profit to use enterprise value while preserving valid owner-cash and financial
equity valuation bases.

After the fixes the same regression command above passed **168 tests**.
An independent re-review reran all **27 focused economic-review tests**,
including both original reproductions for preview/save, and found no new
concrete defects within the fixes' scope. Python compilation and
`git diff --check` also passed. All fixtures remained isolated and synthetic.

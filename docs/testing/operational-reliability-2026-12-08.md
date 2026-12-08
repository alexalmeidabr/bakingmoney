# Operational reliability verification

Validated in an isolated checkout based on upstream main `1e5acb363e30fab894f3f6ce29d891a67bc4730a`. No live company review, paid model call, IB connection or application database mutation was used.

## Results

- Core Python regression selection: 194 discovered tests; 188 passed, six skipped, zero failures/errors. Includes all scenario submission, evidence/provenance-adjacent packet, shadow draft, scoring preview, analysis service, OpenAI request telemetry, MCP, launcher and new operational tests. Some inherited fixture tests run under the review-fix classes as well.
- New fault injections cover worker/token replacement, unchanged retry budget, global-input invalidation, heartbeat without progress, restart, queue capacity, persistence failure, two-company transaction/progress isolation, thread-affine IB ownership, edit/restore admission, bodyless earnings actions, submission receipt/readback binding and compact responses.
- Full JavaScript test selection passes; explicit `test_*.js` arguments are required because bare Node discovery does not discover this repository's naming convention. Includes async response/error preservation, bounded hung polls, reload recovery, navigation A-to-B, and uncertain replay keys.
- Python compile and git whitespace checks pass.

Six environment skips: five existing loopback HTTP fixtures fail with sandbox Windows error 10013, and creating a symlink is unavailable. These tests remain in the repository and should run without skips in an unrestricted environment:

1. `test_agent_scenario_submission.AgentScenarioSubmissionTests.test_v2_work_agent_http_dry_run_save_and_independent_get`
2. `test_key_variable_review_preflight.KeyVariablePreflightTests.test_work_agent_http_mcp_round_trip_in_isolated_database`
3. `test_key_variable_review_drafts.KeyVariableShadowDraftTests.test_work_agent_http_mcp_create_get_revise_and_read_back`
4. `test_start.HealthContractTests.test_bakingmoney_health_endpoint_identifies_the_server`
5. `test_start.HealthContractTests.test_loopback_json_probe_ignores_proxy_environment`
6. `test_review_run_cli.ArtifactTest.test_symlink_cannot_escape`

Bare full Python discovery and an all-module attempt did not finish within a 180-second development deadline; they produced no complete test result. This is not reported as a green full suite. The bounded core selection above provides the concrete completed evidence. The first untouched baseline already showed the loopback errors before feature implementation.

## Independent review and fix pass

A fresh read-only whole-branch review identified bodyless earnings request compatibility, obsolete worker completion, mixed-generation invalidation, draft/save/restore races, business/monitoring SQLite contention, IB loop ownership, lost worker admission, stale browser navigation, interrupted-key recovery and unbounded individual polls. They were addressed in one fix pass with reproducing regression tests.

The implementation deliberately uses a separate operations database and defers business mutation requests while app jobs are active, rather than making every existing HTTP/SQLite handler concurrently writable. Work-agent analytical orchestration remains external. Journal state is not proof that an agent was independent or a financial conclusion was true.

Existing path checks reject traversal and pre-existing symlink escapes. Concurrent malicious replacement of filesystem paths and Windows junction behavior were not independently exercised. No live IB/model smoke test was performed. These are explicit limits, not claims of verified behavior.

## Reproduction

```powershell
python -m unittest test_review_runs test_review_run_cli test_background_jobs test_review_reliability_api test_reliability_review_fixes
python -m unittest test_agent_scenario_submission test_key_variable_review_preflight test_key_variable_review_drafts test_key_variable_scoring_preview test_analysis_service test_web_server_openai_tools test_scenario_generation_telemetry test_bakingmoney_mcp_server test_start
python -m unittest discover -v
python -c "import glob,subprocess; subprocess.run(['node','--test','--test-concurrency=1',*glob.glob('test_*.js')],check=True)"
```

Run the full suite in an unrestricted test environment using temporary databases and mocked external boundaries. Do not use the live portfolio or a paid full re-evaluation as a smoke test.

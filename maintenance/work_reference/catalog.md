# BakingMoney bridge reference

**Offline review only.** This view does not change discovery, grant access or replace the full guide.
Check the actual deployed tools before use. Hold the affected path if a required operation is missing.

## Generic tool and write boundary

`call_bakingmoney_api` is separate and marked destructive. It accepts both reads and writes.
It checks the method, exact path and allowed query keys. Its free-form query schema
does not grant extra keys. Each handler decides which keys apply. Never use generic
access to bypass a missing permission. Confirm write scope, especially deletes,
configuration changes, restores and exports. GET with refresh can contact a provider.

Keep the [guide](../../docs/BakingMoney_MCP_Documentation.md) alongside this view.
Its route notes, validation, examples, body and transport limits, refresh procedure
and write cautions remain in sections 3–8. Examples confer no authority.
The older counts, partial tables and verification story in sections 2–4 and 9
are historical. Local discovery and mock requests do not certify handlers.

<!-- BEGIN BRIDGE CATALOG -->
**108 tools** · 107 named endpoints · 1 generic tool · 20 query keys

| Named tool | Method | Route template |
| --- | --- | --- |
| `get_system_monitor` | `GET` | `/api/admin/system-monitor` |
| `get_work_review_capabilities` | `GET` | `/api/work-review/capabilities` |
| `preflight_evidence_candidate` | `POST` | `/api/analysis/{symbol}/core-evidence/candidate-preflight` |
| `get_news_monitor` | `GET` | `/api/company-news` |
| `list_company_news` | `GET` | `/api/company-news/{symbol}` |
| `get_company_news_story` | `GET` | `/api/company-news/{symbol}/stories/{story_id}` |
| `read_company_news_artifact` | `GET` | `/api/company-news/{symbol}/stories/{story_id}/artifacts/{agent_id}/{filename}` |
| `record_company_news_scan` | `POST` | `/api/company-news/{symbol}/scan/{scan_id}` |
| `record_company_news_story` | `POST` | `/api/company-news/{symbol}/stories/{story_id}` |
| `list_evaluations` | `GET` | `/api/evaluations/{symbol}` |
| `get_evaluation` | `GET` | `/api/evaluations/{symbol}/{run_id}` |
| `create_evaluation` | `POST` | `/api/evaluations/{symbol}/{run_id}` |
| `upload_evaluation_file` | `POST` | `/api/evaluations/{symbol}/{run_id}/files` |
| `read_evaluation_file` | `GET` | `/api/evaluations/{symbol}/{run_id}/files/{filename}` |
| `upload_evaluation_batch` | `POST` | `/api/evaluations/{symbol}/{run_id}/files-batch` |
| `read_evaluation_batch` | `POST` | `/api/evaluations/{symbol}/{run_id}/read-batch` |
| `accept_evaluation` | `POST` | `/api/evaluations/{symbol}/{run_id}/accept` |
| `list_work_review_runs` | `GET` | `/api/review-runs` |
| `get_work_review_run` | `GET` | `/api/review-runs/{run_id}` |
| `get_work_review_recovery` | `GET` | `/api/review-runs/{run_id}/recovery` |
| `get_economic_contract_compatibility` | `GET` | `/api/review-runs/{run_id}/economic-contract` |
| `create_work_review_run` | `POST` | `/api/review-runs` |
| `record_work_review_event` | `POST` | `/api/review-runs/{run_id}/events` |
| `replace_work_review_run` | `POST` | `/api/review-runs/{run_id}/replace` |
| `list_background_jobs` | `GET` | `/api/jobs` |
| `get_background_job` | `GET` | `/api/jobs/{job_id}` |
| `get_positions` | `GET` | `/api/positions` |
| `get_ib_accounts` | `GET` | `/api/ib-accounts` |
| `get_ib_connections` | `GET` | `/api/ib-connections` |
| `get_paper_trade_monitor` | `GET` | `/api/paper-trading` |
| `refresh_ib_connections` | `POST` | `/api/ib-connections/refresh` |
| `list_analyses` | `GET` | `/api/analysis` |
| `get_analysis` | `GET` | `/api/analysis/{symbol}` |
| `create_analysis` | `POST` | `/api/analysis` |
| `delete_analysis` | `DELETE` | `/api/analysis/{symbol}` |
| `delete_analysis_version` | `DELETE` | `/api/analysis/{symbol}/versions/{version_id}` |
| `import_analyses_from_positions` | `POST` | `/api/analysis/import-from-positions` |
| `rerun_all_analysis_scenarios` | `POST` | `/api/analysis/rerun-scenarios` |
| `refresh_analysis_prices` | `POST` | `/api/analysis/refresh-prices` |
| `update_analysis_momentum` | `POST` | `/api/analysis/momentum/update` |
| `import_analysis_key_variables` | `POST` | `/api/analysis/{symbol}/key-variables/import` |
| `preflight_analysis_core_evidence` | `POST` | `/api/analysis/{symbol}/core-evidence/preflight` |
| `get_economic_review_context` | `POST` | `/api/analysis/{symbol}/economic-review/context` |
| `preflight_analysis_key_variables` | `POST` | `/api/analysis/{symbol}/key-variables/preflight` |
| `list_key_variable_review_drafts` | `GET` | `/api/analysis/{symbol}/key-variables/review-drafts` |
| `get_key_variable_review_draft` | `GET` | `/api/analysis/{symbol}/key-variables/review-drafts/{draft_id}` |
| `create_key_variable_review_draft` | `POST` | `/api/analysis/{symbol}/key-variables/review-drafts` |
| `revise_key_variable_review_draft` | `PUT` | `/api/analysis/{symbol}/key-variables/review-drafts/{draft_id}` |
| `save_analysis_key_variables` | `POST` | `/api/analysis/{symbol}/key-variables` |
| `save_analysis_business_model` | `POST` | `/api/analysis/{symbol}/business-model` |
| `save_analysis_business_summary` | `POST` | `/api/analysis/{symbol}/business-summary` |
| `save_analysis_frontier_optionality` | `POST` | `/api/analysis/{symbol}/frontier-optionality` |
| `rerun_analysis_scenarios` | `POST` | `/api/analysis/{symbol}/rerun-scenarios` |
| `submit_agent_scenarios` | `POST` | `/api/analysis/{symbol}/agent-scenarios` |
| `list_external_scenarios` | `GET` | `/api/analysis/versions/{version_id}/external-scenarios` |
| `create_external_scenario` | `POST` | `/api/analysis/versions/{version_id}/external-scenarios` |
| `update_external_scenario` | `PUT` | `/api/analysis/versions/{version_id}/external-scenarios/{scenario_id}` |
| `delete_external_scenario` | `DELETE` | `/api/analysis/versions/{version_id}/external-scenarios/{scenario_id}` |
| `recalculate_final_scenario` | `POST` | `/api/analysis/versions/{version_id}/final-scenario/recalculate` |
| `get_action_plan` | `GET` | `/api/action-plan` |
| `get_action_plan_detail` | `GET` | `/api/action-plan/{symbol}` |
| `list_simulations` | `GET` | `/api/action-plan-simulations` |
| `create_simulation` | `POST` | `/api/action-plan-simulations` |
| `get_simulation` | `GET` | `/api/action-plan-simulations/{simulation_id}` |
| `update_simulation` | `PUT` | `/api/action-plan-simulations/{simulation_id}` |
| `delete_simulation` | `DELETE` | `/api/action-plan-simulations/{simulation_id}` |
| `duplicate_simulation` | `POST` | `/api/action-plan-simulations/{simulation_id}/duplicate` |
| `get_simulation_action_plan` | `GET` | `/api/action-plan-simulations/{simulation_id}/action-plan` |
| `get_simulation_action_plan_detail` | `GET` | `/api/action-plan-simulations/{simulation_id}/action-plan/{symbol}` |
| `list_simulation_triggers` | `GET` | `/api/action-plan-simulations/{simulation_id}/triggers` |
| `get_simulation_trigger` | `GET` | `/api/action-plan-simulations/{simulation_id}/triggers/{symbol}` |
| `save_simulation_trigger` | `PUT` | `/api/action-plan-simulations/{simulation_id}/triggers/{symbol}` |
| `delete_simulation_trigger` | `DELETE` | `/api/action-plan-simulations/{simulation_id}/triggers/{symbol}` |
| `list_manual_execution_triggers` | `GET` | `/api/manual-execution-triggers` |
| `get_manual_execution_trigger` | `GET` | `/api/manual-execution-triggers/{symbol}` |
| `save_manual_execution_trigger` | `PUT` | `/api/manual-execution-triggers/{symbol}` |
| `delete_manual_execution_trigger` | `DELETE` | `/api/manual-execution-triggers/{symbol}` |
| `refresh_manual_execution_quotes` | `POST` | `/api/manual-execution-quotes/refresh` |
| `list_earnings_reviews` | `GET` | `/api/earnings-review` |
| `add_earnings_review_symbol` | `POST` | `/api/earnings-review/symbols` |
| `list_earnings_calendar` | `GET` | `/api/earnings-review/calendar` |
| `create_earnings_calendar_entry` | `POST` | `/api/earnings-review/calendar` |
| `save_earnings_calendar_entry_post` | `POST` | `/api/earnings-review/calendar/{entry_id}` |
| `save_earnings_calendar_entry` | `PUT` | `/api/earnings-review/calendar/{entry_id}` |
| `delete_earnings_calendar_entry` | `DELETE` | `/api/earnings-review/calendar/{entry_id}` |
| `get_earnings_review_symbol` | `GET` | `/api/earnings-review/{symbol}` |
| `create_earnings_review` | `POST` | `/api/earnings-review/{symbol}` |
| `get_earnings_review` | `GET` | `/api/earnings-review/{symbol}/{review_id}` |
| `delete_earnings_review` | `DELETE` | `/api/earnings-review/{symbol}/{review_id}` |
| `generate_earnings_watchpoints` | `POST` | `/api/earnings-review/{symbol}/{review_id}/generate-watchpoints` |
| `analyse_earnings_watchpoints` | `POST` | `/api/earnings-review/{symbol}/{review_id}/analyse-watchpoints` |
| `list_earnings_review_documents` | `GET` | `/api/earnings-review/{symbol}/{review_id}/documents` |
| `upload_earnings_review_document` | `POST` | `/api/earnings-review/{symbol}/{review_id}/documents` |
| `delete_earnings_review_document` | `DELETE` | `/api/earnings-review/{symbol}/{review_id}/documents/{document_id}` |
| `download_earnings_review_document` | `GET` | `/api/earnings-review/{symbol}/{review_id}/documents/{document_id}/download` |
| `get_prompt_configuration` | `GET` | `/api/configuration/prompts` |
| `save_prompt_configuration` | `PUT` | `/api/configuration/prompts` |
| `preview_prompt_configuration` | `POST` | `/api/configuration/prompts/preview` |
| `reset_prompt_configuration` | `POST` | `/api/configuration/prompts/reset` |
| `get_general_configuration` | `GET` | `/api/configuration/general` |
| `save_general_configuration` | `PUT` | `/api/configuration/general` |
| `list_alerts` | `GET` | `/api/alerts` |
| `get_alert` | `GET` | `/api/alerts/{alert_id}` |
| `save_alert_status` | `PUT` | `/api/alerts/{alert_id}/status` |
| `check_recent_alert_events` | `POST` | `/api/alerts/check-recent-events` |
| `export_backup` | `GET` | `/api/backup/export` |
| `import_backup` | `POST` | `/api/backup/import` |

| Allowed query key |
| --- |
| `account_id` |
| `compact_receipt` |
| `development` |
| `download` |
| `execution_modes` |
| `hours` |
| `include_env` |
| `include_workflow` |
| `limit` |
| `offset` |
| `ownership` |
| `q` |
| `refresh` |
| `request_id` |
| `restore_env` |
| `revision` |
| `status` |
| `summary` |
| `symbol` |
| `version_id` |
<!-- END BRIDGE CATALOG -->

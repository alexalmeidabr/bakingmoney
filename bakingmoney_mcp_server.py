"""MCP bridge for BakingMoney's implemented local HTTP API routes."""

from __future__ import annotations

import http.client
import json
import base64
import re
import sys
from typing import Any
from urllib.parse import urlencode


SERVER_INFO = {"name": "bakingmoney", "version": "2.0.0"}
S = r"[A-Za-z0-9._-]+"
N = r"[0-9]+"
ROUTES = {
    "GET": [r"/api/(?:positions|ib-accounts|analysis|action-plan|manual-execution-triggers|earnings-review|earnings-review/calendar|configuration/prompts|configuration/general|alerts|backup/export)", rf"/api/analysis/{S}", rf"/api/analysis/{S}/key-variables/review-drafts(?:/{N})?", rf"/api/analysis/versions/{N}/external-scenarios", rf"/api/action-plan/{S}", r"/api/action-plan-simulations(?:/[A-Za-z0-9._/-]+)?", rf"/api/manual-execution-triggers/{S}", rf"/api/earnings-review/{S}(?:/{N}(?:/documents(?:/{N}/download)?)?)?", rf"/api/alerts/{N}"],
    "POST": [r"/api/(?:action-plan-simulations(?:/[A-Za-z0-9._/-]+)?|manual-execution-quotes/refresh|analysis|analysis/rerun-scenarios|analysis/refresh-prices|analysis/momentum/update|analysis/import-from-positions|earnings-review/symbols|earnings-review/calendar|configuration/prompts/preview|configuration/prompts/reset|alerts/check-recent-events|backup/import)", rf"/api/analysis/versions/{N}/(?:external-scenarios|final-scenario/recalculate)", rf"/api/analysis/{S}/(?:core-evidence/preflight|key-variables(?:/import|/preflight|/review-drafts)?|business-model|business-summary|frontier-optionality|rerun-scenarios|agent-scenarios)", rf"/api/earnings-review/calendar/{N}", rf"/api/earnings-review/{S}(?:/{N}/(?:generate-watchpoints|analyse-watchpoints|documents))?"],
    "PUT": [r"/api/action-plan-simulations(?:/[A-Za-z0-9._/-]+)?", rf"/api/manual-execution-triggers/{S}", r"/api/configuration/(?:prompts|general)", rf"/api/analysis/{S}/key-variables/review-drafts/{N}", rf"/api/analysis/versions/{N}/external-scenarios/{N}", rf"/api/alerts/{N}/status", rf"/api/earnings-review/calendar/{N}"],
    "DELETE": [r"/api/action-plan-simulations(?:/[A-Za-z0-9._/-]+)?", rf"/api/manual-execution-triggers/{S}", rf"/api/analysis/versions/{N}/external-scenarios/{N}", rf"/api/analysis/{S}/versions/{N}", rf"/api/analysis/{S}", rf"/api/earnings-review/calendar/{N}", rf"/api/earnings-review/{S}/{N}(?:/documents/{N})?"],
}
ROUTES['GET'] += [r'/api/review-runs(?:/[A-Za-z0-9_-]+)?', r'/api/jobs(?:/[A-Za-z0-9_-]+)?']
ROUTES['POST'] += [r'/api/review-runs(?:/[A-Za-z0-9_-]+/(?:events|replace))?']
ROUTES['POST'] += [rf'/api/analysis/{S}/economic-review/context']
ROUTES['GET'] += [r'/api/ib-connections']
ROUTES['GET'] += [r'/api/work-review/capabilities']
ROUTES['GET'] += [r'/api/review-runs/[A-Za-z0-9_-]+/recovery']
ROUTES['GET'] += [r'/api/review-runs/[A-Za-z0-9_-]+/economic-contract']
ROUTES['GET'] += [r'/api/admin/(?:database-health|system-monitor)']
ROUTES['POST'] += [rf'/api/analysis/{S}/core-evidence/candidate-preflight']
ROUTES['GET'] += [r'/api/paper-trading', r'/api/paper-trading/cycles/[a-f0-9]{32}']
ROUTES['POST'] += [r'/api/ib-connections/refresh']
ROUTES['GET'] += [rf'/api/evaluations/{S}(?:/{S}(?:/files/{S})?)?']
ROUTES['POST'] += [rf'/api/evaluations/{S}/{S}(?:/files|/accept|/files-batch|/read-batch)?']
ROUTES['GET'] += [r'/api/company-news', rf'/api/company-news/{S}(?:/stories/{S}(?:/artifacts/{S}/{S})?)?']
ROUTES['POST'] += [rf'/api/company-news/{S}/(?:scan|stories)/{S}']
ROUTES = {method: [re.compile(pattern) for pattern in patterns] for method, patterns in ROUTES.items()}
QUERY_KEYS = {"hours", "account_id", "refresh", "ownership", "execution_modes", "version_id", "include_env", "restore_env", "symbol", "compact_receipt", "request_id", "offset", "limit", "download", "revision", "status", "include_workflow", "summary", "development", "q"}

# One exact API operation per named MCP tool. Paths are checked by call_api's
# allowlist as well, so an argument cannot turn a named tool into another route.
ENDPOINTS = [
    ('get_system_monitor', 'GET', '/api/admin/system-monitor'),
    ('get_work_review_capabilities', 'GET', '/api/work-review/capabilities'),
    ('preflight_evidence_candidate', 'POST', '/api/analysis/{symbol}/core-evidence/candidate-preflight'),
    ("get_news_monitor", "GET", "/api/company-news"),
    ("list_company_news", "GET", "/api/company-news/{symbol}"),
    ("get_company_news_story", "GET", "/api/company-news/{symbol}/stories/{story_id}"),
    ("read_company_news_artifact", "GET", "/api/company-news/{symbol}/stories/{story_id}/artifacts/{agent_id}/{filename}"),
    ("record_company_news_scan", "POST", "/api/company-news/{symbol}/scan/{scan_id}"),
    ("record_company_news_story", "POST", "/api/company-news/{symbol}/stories/{story_id}"),
    ("list_evaluations", "GET", "/api/evaluations/{symbol}"),
    ("get_evaluation", "GET", "/api/evaluations/{symbol}/{run_id}"),
    ("create_evaluation", "POST", "/api/evaluations/{symbol}/{run_id}"),
    ("upload_evaluation_file", "POST", "/api/evaluations/{symbol}/{run_id}/files"),
    ("read_evaluation_file", "GET", "/api/evaluations/{symbol}/{run_id}/files/{filename}"),
    ("upload_evaluation_batch", "POST", "/api/evaluations/{symbol}/{run_id}/files-batch"),
    ("read_evaluation_batch", "POST", "/api/evaluations/{symbol}/{run_id}/read-batch"),
    ("accept_evaluation", "POST", "/api/evaluations/{symbol}/{run_id}/accept"),
    ("list_work_review_runs", "GET", "/api/review-runs"),
    ("get_work_review_run", "GET", "/api/review-runs/{run_id}"),
    ("get_work_review_recovery", "GET", "/api/review-runs/{run_id}/recovery"),
    ("get_economic_contract_compatibility", "GET", "/api/review-runs/{run_id}/economic-contract"),
    ("create_work_review_run", "POST", "/api/review-runs"),
    ("record_work_review_event", "POST", "/api/review-runs/{run_id}/events"),
    ("replace_work_review_run", "POST", "/api/review-runs/{run_id}/replace"),
    ("list_background_jobs", "GET", "/api/jobs"),
    ("get_background_job", "GET", "/api/jobs/{job_id}"),
    # Portfolio, analysis, and action plan
    ("get_positions", "GET", "/api/positions"),
    ("get_ib_accounts", "GET", "/api/ib-accounts"),
    ("get_ib_connections", "GET", "/api/ib-connections"),
    ("get_paper_trade_monitor", "GET", "/api/paper-trading"),
    ("refresh_ib_connections", "POST", "/api/ib-connections/refresh"),
    ("list_analyses", "GET", "/api/analysis"),
    ("get_analysis", "GET", "/api/analysis/{symbol}"),
    ("create_analysis", "POST", "/api/analysis"),
    ("delete_analysis", "DELETE", "/api/analysis/{symbol}"),
    ("delete_analysis_version", "DELETE", "/api/analysis/{symbol}/versions/{version_id}"),
    ("import_analyses_from_positions", "POST", "/api/analysis/import-from-positions"),
    ("rerun_all_analysis_scenarios", "POST", "/api/analysis/rerun-scenarios"),
    ("refresh_analysis_prices", "POST", "/api/analysis/refresh-prices"),
    ("update_analysis_momentum", "POST", "/api/analysis/momentum/update"),
    ("import_analysis_key_variables", "POST", "/api/analysis/{symbol}/key-variables/import"),
    ("preflight_analysis_core_evidence", "POST", "/api/analysis/{symbol}/core-evidence/preflight"),
    ("get_economic_review_context", "POST", "/api/analysis/{symbol}/economic-review/context"),
    ("preflight_analysis_key_variables", "POST", "/api/analysis/{symbol}/key-variables/preflight"),
    ("list_key_variable_review_drafts", "GET", "/api/analysis/{symbol}/key-variables/review-drafts"),
    ("get_key_variable_review_draft", "GET", "/api/analysis/{symbol}/key-variables/review-drafts/{draft_id}"),
    ("create_key_variable_review_draft", "POST", "/api/analysis/{symbol}/key-variables/review-drafts"),
    ("revise_key_variable_review_draft", "PUT", "/api/analysis/{symbol}/key-variables/review-drafts/{draft_id}"),
    ("save_analysis_key_variables", "POST", "/api/analysis/{symbol}/key-variables"),
    ("save_analysis_business_model", "POST", "/api/analysis/{symbol}/business-model"),
    ("save_analysis_business_summary", "POST", "/api/analysis/{symbol}/business-summary"),
    ("save_analysis_frontier_optionality", "POST", "/api/analysis/{symbol}/frontier-optionality"),
    ("rerun_analysis_scenarios", "POST", "/api/analysis/{symbol}/rerun-scenarios"),
    ("submit_agent_scenarios", "POST", "/api/analysis/{symbol}/agent-scenarios"),
    ("list_external_scenarios", "GET", "/api/analysis/versions/{version_id}/external-scenarios"),
    ("create_external_scenario", "POST", "/api/analysis/versions/{version_id}/external-scenarios"),
    ("update_external_scenario", "PUT", "/api/analysis/versions/{version_id}/external-scenarios/{scenario_id}"),
    ("delete_external_scenario", "DELETE", "/api/analysis/versions/{version_id}/external-scenarios/{scenario_id}"),
    ("recalculate_final_scenario", "POST", "/api/analysis/versions/{version_id}/final-scenario/recalculate"),
    ("get_action_plan", "GET", "/api/action-plan"),
    ("get_action_plan_detail", "GET", "/api/action-plan/{symbol}"),
    # Simulations
    ("list_simulations", "GET", "/api/action-plan-simulations"),
    ("create_simulation", "POST", "/api/action-plan-simulations"),
    ("get_simulation", "GET", "/api/action-plan-simulations/{simulation_id}"),
    ("update_simulation", "PUT", "/api/action-plan-simulations/{simulation_id}"),
    ("delete_simulation", "DELETE", "/api/action-plan-simulations/{simulation_id}"),
    ("duplicate_simulation", "POST", "/api/action-plan-simulations/{simulation_id}/duplicate"),
    ("get_simulation_action_plan", "GET", "/api/action-plan-simulations/{simulation_id}/action-plan"),
    ("get_simulation_action_plan_detail", "GET", "/api/action-plan-simulations/{simulation_id}/action-plan/{symbol}"),
    ("list_simulation_triggers", "GET", "/api/action-plan-simulations/{simulation_id}/triggers"),
    ("get_simulation_trigger", "GET", "/api/action-plan-simulations/{simulation_id}/triggers/{symbol}"),
    ("save_simulation_trigger", "PUT", "/api/action-plan-simulations/{simulation_id}/triggers/{symbol}"),
    ("delete_simulation_trigger", "DELETE", "/api/action-plan-simulations/{simulation_id}/triggers/{symbol}"),
    # Execution triggers and quotes
    ("list_manual_execution_triggers", "GET", "/api/manual-execution-triggers"),
    ("get_manual_execution_trigger", "GET", "/api/manual-execution-triggers/{symbol}"),
    ("save_manual_execution_trigger", "PUT", "/api/manual-execution-triggers/{symbol}"),
    ("delete_manual_execution_trigger", "DELETE", "/api/manual-execution-triggers/{symbol}"),
    ("refresh_manual_execution_quotes", "POST", "/api/manual-execution-quotes/refresh"),
    # Earnings review
    ("list_earnings_reviews", "GET", "/api/earnings-review"),
    ("add_earnings_review_symbol", "POST", "/api/earnings-review/symbols"),
    ("list_earnings_calendar", "GET", "/api/earnings-review/calendar"),
    ("create_earnings_calendar_entry", "POST", "/api/earnings-review/calendar"),
    ("save_earnings_calendar_entry_post", "POST", "/api/earnings-review/calendar/{entry_id}"),
    ("save_earnings_calendar_entry", "PUT", "/api/earnings-review/calendar/{entry_id}"),
    ("delete_earnings_calendar_entry", "DELETE", "/api/earnings-review/calendar/{entry_id}"),
    ("get_earnings_review_symbol", "GET", "/api/earnings-review/{symbol}"),
    ("create_earnings_review", "POST", "/api/earnings-review/{symbol}"),
    ("get_earnings_review", "GET", "/api/earnings-review/{symbol}/{review_id}"),
    ("delete_earnings_review", "DELETE", "/api/earnings-review/{symbol}/{review_id}"),
    ("generate_earnings_watchpoints", "POST", "/api/earnings-review/{symbol}/{review_id}/generate-watchpoints"),
    ("analyse_earnings_watchpoints", "POST", "/api/earnings-review/{symbol}/{review_id}/analyse-watchpoints"),
    ("list_earnings_review_documents", "GET", "/api/earnings-review/{symbol}/{review_id}/documents"),
    ("upload_earnings_review_document", "POST", "/api/earnings-review/{symbol}/{review_id}/documents"),
    ("delete_earnings_review_document", "DELETE", "/api/earnings-review/{symbol}/{review_id}/documents/{document_id}"),
    ("download_earnings_review_document", "GET", "/api/earnings-review/{symbol}/{review_id}/documents/{document_id}/download"),
    # Settings, alerts, and backup
    ("get_prompt_configuration", "GET", "/api/configuration/prompts"),
    ("save_prompt_configuration", "PUT", "/api/configuration/prompts"),
    ("preview_prompt_configuration", "POST", "/api/configuration/prompts/preview"),
    ("reset_prompt_configuration", "POST", "/api/configuration/prompts/reset"),
    ("get_general_configuration", "GET", "/api/configuration/general"),
    ("save_general_configuration", "PUT", "/api/configuration/general"),
    ("list_alerts", "GET", "/api/alerts"),
    ("get_alert", "GET", "/api/alerts/{alert_id}"),
    ("save_alert_status", "PUT", "/api/alerts/{alert_id}/status"),
    ("check_recent_alert_events", "POST", "/api/alerts/check-recent-events"),
    ("export_backup", "GET", "/api/backup/export"),
    ("import_backup", "POST", "/api/backup/import"),
]
ENDPOINT_BY_NAME = {name: (method, template) for name, method, template in ENDPOINTS}
PATH_PARAMETER = re.compile(r"\{([a-z_]+)\}")
NUMERIC_PARAMETERS = {"version_id", "scenario_id", "simulation_id", "entry_id", "review_id", "draft_id", "document_id", "alert_id"}


def endpoint_tool(name: str, method: str, template: str) -> dict[str, Any]:
    params = PATH_PARAMETER.findall(template)
    properties: dict[str, Any] = {
        key: {"type": "integer", "minimum": 1} if key in NUMERIC_PARAMETERS else {"type": "string", "pattern": r"^[A-Za-z0-9._-]+$"}
        for key in params
    }
    properties["query"] = {"type": "object", "properties": {key: {"type": "string"} for key in QUERY_KEYS}, "additionalProperties": False}
    if method in {"POST", "PUT"}:
        properties["json_body"] = {"description": "JSON request body; shape depends on the API operation"}
        properties["body_base64"] = {"type": "string", "description": "Base64 binary or multipart body for uploads"}
        properties["content_type"] = {"type": "string", "description": "Required with body_base64"}
    return {
        "name": name,
        "description": f"{method} {template}. Calls BakingMoney's local API and returns its status and response." + (
            " Opt-in bounded transfer: json_body.files has 1-32 ordinary upload chunks, at most 1 MiB decoded total and 1.5 MB JSON. Every entry retains its exact output_binding when required. Partial failure reports receipts and failed_index; reconcile before retrying. Upload acknowledgements do not replace separate read_evaluation_batch byte readback. See docs/archive-transfer-performance.md."
            if name == "upload_evaluation_batch" else
            " Read-only independent archive-byte retrieval. json_body.files has 1-32 entries with exact path, sha256, bytes, offset and limit; summed limits at most 1 MiB. Verify returned bytes independently and retain complete originals. Does not pass analytical or recovery gates. See docs/archive-transfer-performance.md."
            if name == "read_evaluation_batch" else
            " Fresh full re-evaluations require fresh_review_v1, separate full_intent, a fresh specification and supervised=true at creation. Follow docs/fresh-review.md."
            " Optional supervised=true at creation only enables work_supervisor_v1 for full new-version Work proposals. New challenges, news and updates require review_kind=challenge, targeted_review_v1 identity, supervised=true and save_required=false. See docs/targeted-review.md. Use prepare_assignment and checkpoint_assignment via the journal. Local approval required before save. See docs/work-supervisor.md."
            if name == "create_work_review_run" else
            " Use query.summary=1 for opt-in compact status; omit it for full contracts, events, recovery and analytical inputs. A status summary never replaces full mandatory reading. See docs/archive-transfer-performance.md."
            if name == "get_work_review_run" else
            " Read-only compatibility plan for explicitly adopted economic_contract_coverage_v1 / economic_review_v2. Archive/read exact policy and adoption manifest; record adopt_economic_contract through the existing CAS event tool. Does not migrate pins, clear blockers, reset budgets, dispatch or authorize saves. See docs/economic-review-v2.md."
            if name == "get_economic_contract_compatibility" else
            " Fresh journals require adopt_fresh_review, isolated fresh_discovery and fresh_candidates. Record fresh_aggregate, fresh_seal and then fresh_lineage before final dry run. Hold fresh_omission. See docs/fresh-review.md."
            " Targeted journals require adopt_targeted_review, targeted_screen, targeted_intake, applicable targeted_reconcile and targeted_final. Preserve holds. Never dispatch scenarios without a verified five decision. See docs/targeted-review.md."
            " Supervised verifier dispatch supports adopt_verifier_dispatch after correction adoption. See docs/verifier-dispatch.md for source_captures, exact binding, read-only supplements and mandatory host stop evidence."
            " With review_validation_reconciliation_v1 and separate authorization, reconcile_validation can close a blocked supervised read-only preview using the original lease, blocker and checkpoint. See docs/validation-reconciliation.md. Never redispatch or save."
            " New supervised runs support reconcile_save with the original lease, approved submission hash, actual saved_version_id and archived artifacts after a lost commit reply. This verifies the actual saved result without submitting a valuation. For a classified interrupted readback use reconcile_readback on its own lease with the same saved identity and readback artifacts. Independent economic challenges require a verified activity bundle with one declared JSON output. See docs/work-supervisor.md. Optional economic_contract_coverage_v1 adds adopt_economic_contract with an archived exact policy/adoption manifest and fresh affected gates; see docs/economic-review-v2.md. It does not migrate pins, refund attempts, resolve blockers, dispatch or authorize saves. Optional explicitly adopted review_evidence_correction_v1 supports adopt_evidence_correction, verification_finding, correction_candidate, correction_verification, transient-only resume_evidence_correction and exclusive correction_dispatch/correction_dispatch_receipt events. Archive exact docs/evidence-correction.md bytes and explicitly adopt before use; no extra executions, self-approval, silent pin migration or built-in ChatGPT host adapter. Optional explicitly adopted review_continuation_v1 events classify/resolve blockers, record bounded evidence amendments and commit host recovery dispatches; see docs/review-continuation.md. They do not complete analytical gates or change historical/global pins. Optional query.compact_receipt=1 returns compact status after the same validation/commit. Keep the stable event_id and expected_revision; event_receipt.current_revision is current status, not the original replayed event revision. Work review graphs also support action: activity with a unique invocation ID, kind (agent/coordinator/system), real agent_id/input_hash for workers, status, task, immutable inputs and append-only artifact receipts. Optional immutable phase is economic_challenge, payload_preparation or final_dry_run with stage scenario_validation. Read workflow.nodes for source IDs and exact hash/byte-bound handoffs. Record child agents and follow-ups as separate invocations. Continue existing stage/lease events; activity cannot complete stages or authorize saves. See docs/work-review-graph.md."
            if name == "record_work_review_event" else
            " Preserve isolated full intent and fresh specification on any fresh_review_v1 replacement."
            " Explicit user-authorized abandonment only. json_body requires stable event_id, expected_revision, reason, acknowledge_unverified_workers:true and replacement:{run_id,symbol,base_version_id,input_hashes,review_kind,save_required:false}. Only with explicit Phase 1 authorization and work_supervisor.read_only_replacement=true, add replacement.supervised=true to prepare a new supervised read-only journal. With targeted_review_v1 use separate intake for new challenges. Replacing an independent full review after targeted work requires fresh replacement.full_intent (intent=full, authorization_id, reason) and supervision. Atomically preserves the unfinished unsaved old review as abandoned and prepares a distinct journal. Does not stop workers, transfer analytical acceptance, dispatch agents or save a valuation. Lost reply: GET old run and its linked replacement; never blindly resend. See docs/review-replacement.md."
            if name == "replace_work_review_run" else
            " Every new story revision requires news_summary (at most 600 UTF-8 bytes: what happened, attribution and uncertainty) and decision_summary (at most 500 UTF-8 bytes: why this decision, including the concrete blocker when blocked/failed). Keep both concise and readable. Put execution progress, error codes, hashes and recovery instructions in execution_log (at most 12000 UTF-8 bytes); legacy summary/reason are log-only. Preserve the factual event summary on workflow-only updates; update the decision explanation when its reason changes. Read the current revision before publishing a full replacement snapshot. See docs/company-news.md."
            if name == "record_company_news_story" else ""),
        "inputSchema": {"type": "object", "properties": properties, "required": params, "additionalProperties": False},
        "annotations": {"readOnlyHint": method == "GET" or name in {
                            "preflight_analysis_core_evidence", "preflight_analysis_key_variables", "preflight_evidence_candidate",
                            "read_evaluation_batch"},
                        "destructiveHint": method == "DELETE" or name in {"import_backup", "reset_prompt_configuration", "replace_work_review_run"}},
    }


def call_endpoint(name: str, arguments: dict[str, Any], *, port: int = 8080) -> dict[str, Any]:
    method, template = ENDPOINT_BY_NAME[name]
    values = dict(arguments)
    for key in PATH_PARAMETER.findall(template):
        value = values.pop(key, None)
        if key in NUMERIC_PARAMETERS:
            if type(value) is not int or value < 1:
                raise ValueError(f"{key} must be a positive integer")
        elif not isinstance(value, str) or not re.fullmatch(S, value):
            raise ValueError(f"{key} must be a valid path segment")
        template = template.replace("{" + key + "}", str(value))
    if set(values) - {"query", "json_body", "body_base64", "content_type"}:
        raise ValueError("Unsupported endpoint arguments")
    return call_api({"method": method, "path": template, **values}, port=port)


TOOLS = [
    *(endpoint_tool(*endpoint) for endpoint in ENDPOINTS),
    {
        "name": "call_bakingmoney_api",
        "description": (
            "Call BakingMoney's local API. GET routes: /api/positions, /api/ib-accounts, "
            "/api/analysis[/{symbol}], /api/analysis/versions/{id}/external-scenarios, "
            "/api/action-plan[/{symbol}], /api/action-plan-simulations[/...], "
            "/api/manual-execution-triggers[/{symbol}], /api/earnings-review[/calendar|/{symbol}/...], "
            "/api/configuration/prompts, /api/configuration/general, /api/alerts[/{id}], "
            "/api/backup/export, /api/review-runs[/{id}], /api/jobs[/{id}]. "
            "POST /api/review-runs creates a checkpoint and /api/review-runs/{id}/events records progress. "
            "In-app AI POST operations return HTTP 202 with a job ID; poll /api/jobs/{id}. "
            "POST, PUT and DELETE support the corresponding analysis, "
            "simulation, trigger, earnings review, configuration, alert and backup routes "
            "implemented by BakingMoney; see the app's web_server.py for exact paths and bodies. "
            "Supply an exact /api path and method; query is a separate object. POST and PUT may "
            "change data; DELETE removes data. Use json_body for JSON, or body_base64 plus "
            "content_type for binary and multipart uploads. Backup export excludes .env by default. "
            "Responses over 3 MB and requests over 5 MB exceed bridge limits."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "method": {"type": "string", "enum": ["GET", "POST", "PUT", "DELETE"]},
                "path": {"type": "string", "description": "Exact /api/... route without query or URL"},
                "query": {"type": "object", "additionalProperties": {"type": "string"}},
                "json_body": {"description": "JSON request body"},
                "body_base64": {"type": "string"},
                "content_type": {"type": "string"},
            },
            "required": ["method", "path"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": True},
    },
]


def api_get(path: str) -> dict[str, Any]:
    connection = http.client.HTTPConnection("127.0.0.1", 8080, timeout=30)
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        payload = response.read(1_048_577)
        if len(payload) > 1_048_576:
            raise RuntimeError("BakingMoney response exceeded 1 MiB")
        text = payload.decode("utf-8", errors="replace")
        if response.status < 200 or response.status >= 300:
            raise RuntimeError(f"BakingMoney returned HTTP {response.status}: {text[:500]}")
        return json.loads(text)
    finally:
        connection.close()


def call_api(arguments: dict[str, Any], *, port: int = 8080) -> dict[str, Any]:
    method, path = arguments.get("method"), arguments.get("path")
    if not isinstance(method, str) or not isinstance(path, str):
        raise ValueError("method and path must be strings")
    if ".." in path or "//" in path or not any(
        pattern.fullmatch(path) for pattern in ROUTES.get(method, [])
    ):
        raise ValueError(f"Unsupported BakingMoney route: {method} {path}")
    query = arguments.get("query", {})
    if not isinstance(query, dict) or not set(query) <= QUERY_KEYS or not all(
        isinstance(value, str) and len(value) <= 200 for value in query.values()
    ):
        raise ValueError("Unsupported query parameters")
    if path == "/api/backup/export" and "include_env" not in query:
        query = {**query, "include_env": "0"}
    if query:
        path += "?" + urlencode(query)
    if "json_body" in arguments and "body_base64" in arguments:
        raise ValueError("Supply one body format")
    body = None
    headers = {"Accept": "application/json"}
    if "json_body" in arguments:
        body = json.dumps(arguments["json_body"], ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif "body_base64" in arguments:
        encoded, mime = arguments["body_base64"], arguments.get("content_type")
        if not isinstance(encoded, str) or not isinstance(mime, str) or not re.fullmatch(
            r"[A-Za-z0-9.+-]+/[A-Za-z0-9.+-]+(?:;[ A-Za-z0-9=._-]+)?", mime
        ):
            raise ValueError("Binary request requires base64 body and valid content_type")
        body = base64.b64decode(encoded, validate=True)
        headers["Content-Type"] = mime
    if body is not None and len(body) > 5_000_000:
        raise ValueError("Request exceeds the 5 MB bridge limit")
    if method == "GET" and body is not None:
        raise ValueError("GET does not accept a body")
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=90)
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        payload = response.read(3_000_001)
        if len(payload) > 3_000_000:
            raise ValueError("Response exceeds the 3 MB bridge limit")
        result: dict[str, Any] = {"status_code": response.status}
        mime = response.getheader("Content-Type", "")
        if "json" in mime:
            result["data"] = json.loads(payload)
        else:
            result["content_type"] = mime
            result["body_base64"] = base64.b64encode(payload).decode("ascii")
        return result
    finally:
        connection.close()


def result_for(request: dict[str, Any], *, api_port: int = 8080) -> dict[str, Any] | None:
    request_id = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}

    if request_id is None:
        return None

    if method == "initialize":
        requested_version = params.get("protocolVersion", "2025-03-26")
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": requested_version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = params.get("name")
        if name == "call_bakingmoney_api" or name in ENDPOINT_BY_NAME:
            try:
                arguments = params.get("arguments") or {}
                data = call_api(arguments, port=api_port) if name == "call_bakingmoney_api" else call_endpoint(name, arguments, port=api_port)
                return {"jsonrpc": "2.0", "id": request_id, "result": {
                    "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                    "structuredContent": data, "isError": data["status_code"] >= 400}}
            except Exception as exc:
                return {"jsonrpc": "2.0", "id": request_id, "result": {
                    "content": [{"type": "text", "text": str(exc)}], "isError": True}}
        return error_response(request_id, -32602, f"Unknown tool: {name}")

    return error_response(request_id, -32601, f"Method not found: {method}")


def error_response(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def main() -> None:
    # The tunnel speaks UTF-8 JSON-RPC bytes. Windows text-mode stdin may use
    # a legacy code page and silently corrupt non-ASCII analysis narratives.
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
            response = result_for(request)
        except Exception as exc:
            response = error_response(None, -32700, f"Parse error: {exc}")
        if response is not None:
            sys.stdout.write(json.dumps(response, separators=(",", ":")) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()

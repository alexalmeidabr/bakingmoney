# BakingMoney MCP: Functionality and Usage

## Isolated full re-evaluation

Verify fresh_review_v1 with get_work_review_capabilities. Use the existing
create_work_review_run and record_work_review_event tools with the
[fresh review policy](fresh-review.md). Require explicit adoption, fresh
candidate inputs, the isolated lead and all five originals. The independent
audit follows the real aggregate and precedes separate predecessor reconciliation.
An unavailable contract holds dispatch. No automatic migration or publication.

## Mechanical preparation and execution measurements

Follow `work-review-preparation.md`. The local `tools/review_prepare.py` helper
checks pinned files, complete candidate structure and explicit lossless JSON
bindings; it never submits or saves. Capabilities advertise
`review_preparation_v1` and `review_measurements_v1`; require both when adopting
this tranche. All independent review and existing compatibility gates remain.

The existing event tool accepts `action: measurement`, an exact current workflow
`node_id`, `milestone` and `source`. Coordinator observations use server time.
Host/tool-reported times require `occurred_at` and archived evidence `artifacts`;
observed and reported times are distinct. These trace-only events never complete
a stage or certify agent reading. The Work Review inspector displays available
intervals; missing data and inconsistent clocks stay unknown.

## User challenges and company review history

Follow `BakingMoney_Challenge_Review_Methodology.md`. Create challenge journals
with `review_kind: challenge`, `save_required: false` and optional same-company
`parent_run_id`. Record `action: challenge_decision`, `decision` (`no_change`,
`supplement_only`, `re_evaluate`), evidence-backed `reason`, three completed
reviewer activity IDs in `reviewers`, and archived disposition `artifacts`.
Material findings keep the run open for automatic analytical continuation to
final dry run; saving still requires approval. These events never launch agents.
Use normal stage/lease and activity events for actual runtime progress.

GET `/api/review-runs?symbol=RDDT&summary=1&limit=100` lists bounded company
history including reviews without saved versions. GET the selected run for its
full graph and evidence links. Summary history does not assert saved-version
provenance; `version_id` retains that separate verified query. Via MCP, use the
generic API tool for the optional `summary` query if the named tool lacks it.
Capabilities expose `challenge_reviews_v1` and `company_review_history_v1` in
`features`; declare these independently in startup `required_features`.

## Work review startup and candidate readiness

Use `get_work_review_capabilities` (`GET /api/work-review/capabilities`) before
substantial new dispatch. Compare its versions and ten methodology hashes with
independently adopted requirements. Use `preflight_evidence_candidate`
(`POST /api/analysis/{symbol}/core-evidence/candidate-preflight`) on the complete
verifier input before claim verification. Both are read-only and neither replaces
the final three-role evidence preflight or typed economic review. See
[work-review-preflight.md](work-review-preflight.md) for exact helper commands,
receipts, mismatch handling and separate validation phase activities. Restart the
app/tunnel and refresh MCP tool discovery after deploying these new routes.

**Active server contract (alignment reviewed 22 December 2026):** new full v2 Work submissions must include the versioned `economic_review` contract in [economic-review.md](economic-review.md). The server enforces typed financial identities and bound review records in both dry run and save. Analysts remain responsible for source truth, real independence and economic realism. See the [Project Source adoption guide](project-sources.md) for the current source set, compatibility check and historical-version rules.

**Economic safeguards update: 17 December 2026 — `economic_safeguards_2026_12_17`.** These are mandatory analytical requirements for reviews using this revision. They do not change score rubrics, scenario aggregation, rating/Linear formulas or save authorization. The deployed server requires the typed economic_review_v1 contract in addition to the coordinator substantive review; follow the current economic-review contract and Work review startup protocol. Historical calibration/implementation statements below remain dated context; verify the live model and settings rather than treating an old snapshot as current.

## Economic safeguards transport boundary — 17 December 2026

Work reviews using `economic_safeguards_2026_12_17` must archive the trajectory, annual owner-cash/financing models and independent economic-gate artifacts described in the methodology. Use the supported review journal and managed evaluation archive routes available in the deployed server. Discover current route capabilities rather than relying on this document's dated operation count. The bridge transports requests; it does not judge sustainable growth, cash normalization, financing feasibility or terminal multiples.

The deployed Work-agent endpoint requires the supported typed `economic_review` field for new full v2 submissions. Follow [economic-review.md](economic-review.md), obtain the noncommitting context binding, and retain independent economic challenge, original artifact receipts and final dry run/save/readback. No new journal stage or fifth acceptance component is introduced. Numeric/record validation does not establish source truth or economic realism. Only the server-verified tracked historical-continuation path can retain its original pre-deployment contract; do not present that exception as new validation. Never use an in-app rerun to bypass these safeguards.

**Implementation reviewed:** 29 November 2026  
**Bridge:** `bakingmoney_mcp_server.py`  
**Scope:** Local BakingMoney HTTP API exposed through the BakingMoney MCP connection

## 1. What the connection does

The BakingMoney MCP bridge lets an MCP client, including ChatGPT, call BakingMoney's local HTTP API. It exposes **69 named operations** and a generic `call_bakingmoney_api` operation. The named operations cover the implemented portfolio, analysis, scenario, action plan, simulator, execution trigger, earnings review, configuration, alert, and backup routes.

The bridge is a thin transport layer. It does not independently calculate forecasts or obtain market data. It forwards a validated request to BakingMoney at `127.0.0.1:8080` and returns the application's response. The HTTP server, local computer, and secure MCP tunnel must be running for remote ChatGPT calls to work.

```mermaid
flowchart LR
  A["ChatGPT MCP client"] --> B["Secure MCP tunnel"]
  B --> C["Local MCP bridge"]
  C --> D["BakingMoney HTTP API"]
```

The tunnel configuration starts the Python bridge on its `main` channel. The bridge communicates with the tunnel over line-delimited JSON-RPC on standard input/output and with BakingMoney over local HTTP. The `initialize`, `ping`, `tools/list`, and `tools/call` MCP methods are implemented. The bridge reports `listChanged: false`; it does not send a dynamic tool-list-change notification.

## 2. Tool discovery and naming

`tools/list` returns **70 tools**: 69 named endpoint tools plus `call_bakingmoney_api`. Each named tool fixes an HTTP method and a path template, so the caller supplies only path variables, an optional query object, and, for POST/PUT, a body. The generic tool accepts an exact method and API path.

Tool definitions are generated from one endpoint catalog. Their descriptions state the method and route, but do **not** provide detailed request-body schemas. For POST/PUT operations, consult the underlying BakingMoney API handler or a known working application request before writing data. The MCP interface accepts JSON bodies as `json_body`; binary and multipart payloads use `body_base64` together with `content_type`.

The local implementation's named-tool catalog is below. The tools made available to a particular conversation may reflect an earlier approved or cached connection snapshot. In the conversation used to verify NBIS, the generic tool and two original read tools were visible, and the generic tool successfully returned the analysis; the other named tools were not visible in that conversation.

## 3. Complete named-tool catalog

Paths in braces are parameters supplied as tool arguments. For example, `get_analysis` takes `symbol: "NBIS"` and requests `GET /api/analysis/NBIS`. Positive numeric IDs are supplied as JSON integers; symbols are path segments such as `NBIS`.

### Portfolio, analysis, and action plan

| Tool | Method | API route |
| --- | --- | --- |
| `get_positions` | `GET` | `/api/positions` |
| `get_ib_accounts` | `GET` | `/api/ib-accounts` |
| `list_analyses` | `GET` | `/api/analysis` |
| `get_analysis` | `GET` | `/api/analysis/{symbol}` |
| `create_analysis` | `POST` | `/api/analysis` |
| `delete_analysis` | `DELETE` | `/api/analysis/{symbol}` |
| `import_analyses_from_positions` | `POST` | `/api/analysis/import-from-positions` |
| `rerun_all_analysis_scenarios` | `POST` | `/api/analysis/rerun-scenarios` |
| `refresh_analysis_prices` | `POST` | `/api/analysis/refresh-prices` |
| `update_analysis_momentum` | `POST` | `/api/analysis/momentum/update` |
| `import_analysis_key_variables` | `POST` | `/api/analysis/{symbol}/key-variables/import` |
| `save_analysis_key_variables` | `POST` | `/api/analysis/{symbol}/key-variables` |
| `save_analysis_business_model` | `POST` | `/api/analysis/{symbol}/business-model` |
| `save_analysis_business_summary` | `POST` | `/api/analysis/{symbol}/business-summary` |
| `save_analysis_frontier_optionality` | `POST` | `/api/analysis/{symbol}/frontier-optionality` |
| `rerun_analysis_scenarios` | `POST` | `/api/analysis/{symbol}/rerun-scenarios` |
| `list_external_scenarios` | `GET` | `/api/analysis/versions/{version_id}/external-scenarios` |
| `create_external_scenario` | `POST` | `/api/analysis/versions/{version_id}/external-scenarios` |
| `update_external_scenario` | `PUT` | `/api/analysis/versions/{version_id}/external-scenarios/{scenario_id}` |
| `delete_external_scenario` | `DELETE` | `/api/analysis/versions/{version_id}/external-scenarios/{scenario_id}` |
| `recalculate_final_scenario` | `POST` | `/api/analysis/versions/{version_id}/final-scenario/recalculate` |
| `get_action_plan` | `GET` | `/api/action-plan` |
| `get_action_plan_detail` | `GET` | `/api/action-plan/{symbol}` |

### Action Plan Simulator

| Tool | Method | API route |
| --- | --- | --- |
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

### Execution triggers and quotes

| Tool | Method | API route |
| --- | --- | --- |
| `list_manual_execution_triggers` | `GET` | `/api/manual-execution-triggers` |
| `get_manual_execution_trigger` | `GET` | `/api/manual-execution-triggers/{symbol}` |
| `save_manual_execution_trigger` | `PUT` | `/api/manual-execution-triggers/{symbol}` |
| `delete_manual_execution_trigger` | `DELETE` | `/api/manual-execution-triggers/{symbol}` |
| `refresh_manual_execution_quotes` | `POST` | `/api/manual-execution-quotes/refresh` |

### Earnings review and calendar

| Tool | Method | API route |
| --- | --- | --- |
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

### Configuration, alerts, and backup

| Tool | Method | API route |
| --- | --- | --- |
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

### Route notes

- The **analysis detail** response contains a version history, selected version, its scenarios and key variables, and, when present, external scenarios and the final blended overlay. `version_id` in the query selects a version; omitting it selects the current version. For the displayed final scenario, use `final_scenario_overlay` when present and current, rather than assuming `version.scenarios` is the final blend.
- **Simulations** are account-specific saved what-if plans. A simulation can be created, retrieved, updated, duplicated, or deleted. It has its own triggers and action-plan results. The simulation handler supports the exact paths listed above, including per-symbol action-plan details.
- **Manual execution triggers** are separate from simulation triggers. Quote refresh accepts a JSON object with a `symbols` array of 1–25 symbols and may depend on a live TWS/IBKR connection.
- **Earnings document upload** requires `multipart/form-data`, a file part named `file`, and a `document_type` field. The bridge accepts the complete multipart body as base64; it does not construct multipart boundaries or parts for the caller.
- **Backup export** produces a ZIP. The bridge forces `include_env=0` unless the caller explicitly supplies `include_env`; restoring `.env` on import requires explicit `restore_env=1`. Backup import changes the local database and may restore environment configuration. The bridge's size limits can make ordinary backups too large for this MCP path.
- The POST and PUT calendar save tools call the same underlying calendar save handler through different HTTP methods; both routes exist in the application.

## 4. Arguments and validation

### Named tools

| Argument | Applies to | Meaning |
| --- | --- | --- |
| Path arguments, such as `symbol`, `version_id`, `review_id`, `simulation_id` | Paths containing braces | Required. Numeric IDs must be positive JSON integers. Other segments must match letters, digits, `.`, `_`, or `-`. |
| `query` | Any named operation | Optional object of string values; only the keys in the next table are accepted. |
| `json_body` | POST and PUT | JSON payload, serialized as UTF-8 with `Content-Type: application/json`. |
| `body_base64` and `content_type` | POST and PUT | Alternative to `json_body` for binary or multipart data. Base64 must be valid; MIME type is required. |

The bridge rejects a named tool's unexpected arguments. It also validates the resulting path against the method-specific route allowlist. A request cannot use path traversal (`..`) or a doubled slash (`//`). For GET, a body is rejected. `json_body` and `body_base64` cannot be supplied together. Each query value must be a string of at most 200 characters.

### Allowed query keys

| Key | Typical use |
| --- | --- |
| `account_id` | Select an Interactive Brokers portfolio account for account-specific views. |
| `refresh` | Request a refreshed positions view; may contact IBKR. |
| `ownership` | Request the ownership-only cached positions view when applicable. |
| `execution_modes` | Select action-plan mode; simulations accept `both` when supplied. |
| `version_id` | Select a specific analysis version on an analysis detail GET. |
| `include_env` | Explicitly include `.env` in a backup export; default through MCP is `0`. |
| `restore_env` | Explicitly restore `.env` during backup import; default is `0`. |

The bridge permits these keys globally, but each HTTP handler decides which keys it actually uses. Passing a key to a route that ignores it does not add functionality.

### Generic API tool

`call_bakingmoney_api` accepts `method` (`GET`, `POST`, `PUT`, or `DELETE`), an exact `path` beginning with `/api/`, optional `query`, and optional body fields. It uses the same allowlist, input validation, transport, and size limits as the named tools. It is useful when a named tool is unavailable in the client's current tool snapshot. It is deliberately marked as potentially destructive because one tool can select a write or delete route.

## 5. Examples

These are **tool arguments**, not commands to run in a terminal. Examples containing writes illustrate shapes only and should be checked against the current application schema before use.

### Read the current NBIS five-year analysis

Named tool `get_analysis`:

```json
{"symbol":"NBIS"}
```

Equivalent generic call:

```json
{"method":"GET","path":"/api/analysis/NBIS"}
```

Look in `data.analysis.version.scenarios` for BakingMoney's own scenarios and `data.analysis.version.key_variables` for the variables. When an external blend exists, inspect `data.analysis.final_scenario_overlay.scenarios`, its expected price, and `is_stale`. The version has an analysis timestamp and stored current price; neither implies a live quote.

### Read a specific analysis version

```json
{"method":"GET","path":"/api/analysis/NBIS","query":{"version_id":"854"}}
```

Query values are strings even when they represent IDs. In contrast, a named tool's **path** ID, such as `version_id` in `list_external_scenarios`, is an integer.

### Read a portfolio action plan for one account

```json
{"method":"GET","path":"/api/action-plan","query":{"account_id":"YOUR_ACCOUNT_ID","execution_modes":"both"}}
```

### Read a simulation's action plan

Named tool `get_simulation_action_plan`:

```json
{"simulation_id":12,"query":{"account_id":"YOUR_ACCOUNT_ID"}}
```

### Save an alert status

Named tool `save_alert_status`:

```json
{"alert_id":123,"json_body":{"status":"Reviewed"}}
```

The application accepts `New`, `Reviewed`, or `Dismissed` for this field.

### Refresh manual execution quotes

Named tool `refresh_manual_execution_quotes`:

```json
{"query":{"account_id":"YOUR_ACCOUNT_ID"},"json_body":{"symbols":["NBIS","NVDA"]}}
```

## 6. Response format and errors

For a successful JSON API request, the MCP tool returns both text content and structured content with this shape:

```json
{"status_code":200,"data":{"...":"application response"}}
```

For a non-JSON response within the bridge limit, it returns:

```json
{"status_code":200,"content_type":"application/octet-stream","body_base64":"..."}
```

The bridge preserves the HTTP status. HTTP responses of 400 or higher set the MCP `isError` flag, while their JSON error body is normally available in `data`. Local validation failures, connection failures, timeouts, and oversized responses instead produce an MCP error text result. Unknown tool names produce a JSON-RPC error.

The underlying API determines domain-specific error messages, such as an unknown symbol, missing review ID, invalid request body, unavailable portfolio account, or disconnected TWS. A `207` response may be used for an alert check with partial errors; it is below 400 and is not marked as an MCP error by the bridge.

### Current transport limits

| Limit | Bridge behavior |
| --- | --- |
| Request body | Rejects bodies over **5,000,000 bytes** after JSON encoding or base64 decoding. |
| Response body | Rejects responses over **3,000,000 bytes** before JSON parsing or base64 encoding. |
| Query value | Rejects non-string values or strings over **200 characters**. |
| HTTP connection | Connects to `127.0.0.1:8080` with a **90-second** timeout. |

Large analysis responses, document downloads, and backup ZIPs may exceed the response limit. Backup imports may exceed the request limit. The tool catalog advertises these routes, but the bridge is **not** a reliable bulk-file transfer mechanism for payloads above those limits. Binary results are base64 encoded in the MCP result and are not automatically saved as files.

## 7. Operational setup and refresh

1. Start the BakingMoney application API on the computer running the bridge. Its expected local address is `127.0.0.1:8080`.
2. Start or restart the Secure MCP Tunnel with the BakingMoney tunnel configuration. The configured command launches the bridge Python script from the BakingMoney virtual environment.
3. When the tool definitions change, refresh the **MCP app's discovered tools** in ChatGPT's app/tool controls, review newly discovered actions, and save/enable them if prompted. Reloading a web page alone does not rescan the server. The exact control depends on the account/workspace interface.
4. Test a read such as `get_analysis` with `NBIS`, or use `call_bakingmoney_api` with `GET /api/analysis/NBIS` if the named tool has not appeared in that conversation.

The tool list may be a snapshot for a conversation. A new conversation is a clean way to verify newly approved tools, although an existing conversation may continue to use tools it already has. The local script reports `listChanged: false`, so the client is not notified automatically of changes to its tool inventory.

## 8. Data access and caution for write operations

- GET tools are annotated `readOnlyHint: true`. This describes the HTTP method; a GET with `refresh=1` can still initiate a market-data refresh in BakingMoney.
- DELETE tools are annotated as destructive. `import_backup` and `reset_prompt_configuration` are also marked destructive. Other POST/PUT tools are mutations or operations that may start calculation, external data retrieval, or AI work.
- `save_general_configuration`, prompt edits, trigger edits, scenario edits, analysis deletion, document deletion, and backup import can materially change the user's local application state. Read the current object and identify the target version/account before changing it.
- The generic tool can call both read and write routes and is annotated as destructive for its entire schema. Client approval or permissions may therefore differ from a dedicated GET tool.
- The bridge listens only to the local application over loopback. Remote access is provided by the configured secure tunnel; the bridge code itself does not implement user authentication. Access and approval depend on the tunnel and the ChatGPT app/plugin configuration.
- `include_env=1` can put local environment secrets into an exported ZIP. The MCP bridge defaults it to `0`; use the application backup workflow for larger archives or sensitive restore operations.

## 9. Coverage and verification status

The endpoint catalog was compared against the application's `do_GET`, `do_POST`, `do_PUT`, `do_DELETE`, and simulation dispatch code. A local dispatch check exercised **all 69 named operations** with mocked HTTP calls and confirmed that each resulting method/path matches the bridge allowlist. `tools/list` locally returned **70 tools**. This verifies bridge routing, **not** every underlying HTTP handler or every payload schema.

A real MCP read through the connected generic tool returned NBIS analysis version 36 with scenarios and key variables. At that time, the conversation's visible connected tool list contained the generic tool and the two original read tools. The newly named tools should be verified in a conversation after the app's tool refresh; their availability in any given client is determined by its connection snapshot and permissions.

## 10. Source of truth for future changes

This document reflects the bridge and the application routes reviewed on the date above. The endpoint catalog and tool schemas are defined in `bakingmoney_mcp_server.py`; request-body validation and response contents are implemented in BakingMoney's `web_server.py` and its service modules. When an application route or body contract changes, update the bridge catalog/allowlist as needed, retest dispatch, restart the tunnel, and refresh the connected app's tool list.

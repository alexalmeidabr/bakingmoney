# Company News Monitor

For new valuation handoffs apply [targeted review v1](targeted-review.md)
alongside the separately adopted News Monitoring pilot. Pin the exact story
revision before assessment and use a stable underlying event ID across reports.
Record development, model action and next milestone separately. Link decisions
back to the same story and Base. Progress updates with the targeted review ID
must preserve the title, factual summary, sources and material timestamp.
For a later disclosure omit the old link and assess the new revision separately.
The read-only journal cannot establish Model Updated.

Open **News** on a saved company. The tab reads records supplied by an authorized external monitor using the existing BakingMoney MCP bridge. It does not call an AI model, search websites, start a Work chat, change valuation data or approve a save. No records are seeded at installation, and Recent Events alerts are not imported as monitored stories.

The list distinguishes last successful coverage from the latest failed/partial attempt; story development is independent of the model decision. A stable story ID groups repeat coverage; only the publisher can decide whether a report belongs to that story. Reported/confirmed/inferred/disputed source labels describe what the publisher established, not an app-verification claim.

## Publisher contract

Use the narrow MCP tools below (equivalent JSON HTTP routes). Complete source coverage before posting an `ok` scan; use `partial` or `failed` to record gaps without advancing the last-success display. Read back writes and reconcile uncertainty before retrying. Do not copy prompts, credentials, private reasoning or raw third-party article bodies into handoffs. Store only approved review artifacts actually passed between steps.

| MCP tool | Route |
|---|---|
| `list_company_news` | GET `/api/company-news/{symbol}?status=watching&offset=0&limit=30` |
| `get_company_news_story` | GET `/api/company-news/{symbol}/stories/{story_id}?revision=1` |
| `read_company_news_artifact` | GET `/api/company-news/{symbol}/stories/{story_id}/artifacts/{agent_id}/{filename}?revision=1` |
| `record_company_news_scan` | POST `/api/company-news/{symbol}/scan/{scan_id}` |
| `record_company_news_story` | POST `/api/company-news/{symbol}/stories/{story_id}` |

POST requires `application/json`. Scan body: `checked_at` (time zone required), `status` (`ok`, `partial`, `failed`), optional bounded `note`. Replay the same scan ID with identical data; do not overwrite old results.

Story body: a unique `event_id`, `expected_revision` (0 to create), `title`, **`news_summary`**, **`decision_summary`**, `development` (`developing`, `resolved`, `closed`), `status` (`new`, `reviewing`, `covered`, `immaterial`, `watching`, `no_change`, `awaiting_approval`, `updated`, `blocked`, `failed`). Optional: `execution_log`, legacy `summary`/`reason`, `material_at` (retain on workflow-only updates), `next_check`, `base_version_id`, `saved_version_id` and `review_run_id` for validated lineage. An `updated` publisher status is not a save operation; requires a matching saved version and completed journal readback. Supply full replacement snapshots; previous revisions are immutable. Re-read following a 409 and do not overwrite newer activity.

## News and decision summaries

Every new revision must supply both nonempty reader fields, including progress-only revisions. The server rejects omissions, blanks and oversized text with a field-specific HTTP 400. Historical exact-event replays remain idempotent. Refresh MCP tool discovery after deployment to see the revised `record_company_news_story` instructions; old clients also receive the actionable server error.

- `news_summary`: at most 600 UTF-8 bytes, normally one or two short sentences describing **what happened**: company/action, material dates or amounts, attribution and uncertainty. Distinguish reports, negotiations and projections from signed/closed events. Preserve the factual event on execution-only updates. Do not replace it with a description of the review.
- `decision_summary`: at most 500 UTF-8 bytes, normally one or two short sentences explaining **why this decision**. For blocked/failed stories, name the concrete obstacle in ordinary language and its implication. For watch/no-change stories, explain why the news does not justify a modeled change; for awaiting approval, say what awaits approval. Update it when the reason changes. Do not merely repeat the status label or claim a model change before verified save/readback.
- `execution_log`: optional, at most 12000 UTF-8 bytes. Put tool errors, recovery instructions, hashes, pins, counts, technical checkpoints and progress here. Legacy `summary`, `reason`, and `next_check` are retained in the collapsed **Execution log**, together with lineage, live interruption details, agent flow and revision history. The header and both news lists use only the two reader fields. Sources remain directly available.

Example for a blocked story: `news_summary: "The company completed an acquisition and assumed employee stock options."`, `decision_summary: "Review blocked by an error linking its recovery records; the financial assessment must resume before any valuation change can be validated."`. Technical error codes belong in `execution_log`. These are publisher-authored summaries; structural validation does not certify source truth or analytical quality.

## Existing stories

`news_summary_corrections.json` supplies concise editorial summaries for the 14 legacy story snapshots inspected on December 26, 2026. This is a read-time presentation correction, not a financial re-evaluation or database rewrite. Each correction is bound to the exact symbol/story ID, revision, title, old summary, decision status and development state; a later or different snapshot cannot inherit its decision explanation. The original progress, decision details, timestamps, sources, artifacts, journal pins and immutable revision history remain available. No review is resumed and no live valuation is changed.

Explicit publisher reader fields take priority. Other legacy snapshots show the recorded title and an honest missing-explanation notice, with the original prose available in the log. No heuristic or AI invents missing news or blockers. Dashboard text search uses the same displayed news and decision text (including exact legacy corrections), rather than technical progress strings.

## Source and agent records

- `sources`: objects with `url`, `label`, `evidence` and optional `published_at`. Each source has its own evidence classification.
- `agents`: only actual steps, each with a stable `id`, `label`, `stage`, `state` (`running`, `completed`, `blocked`, `failed`, `stopped`), optional `summary`, `started_at`, `ended_at`. Group parallel steps with the same stage label. An optional `inputs` list names upstream `agent_id` and `artifact_names` actually received; edges must exist and cannot form cycles.
- An optional `artifacts` list on a step contains `name` and exact UTF-8 `content`. Accepted extensions: `.md`, `.json`, `.txt`; max 256 KiB/file and 2 MiB per HTTP record. A filename under the same story and agent ID is immutable across revisions, even if a temporary snapshot omits it. Use a new filename or a distinct agent ID for a different output; keep any artifacts that visible downstream nodes still reference. Input bindings record the original revision and SHA-256. Reads use that revision and expose byte count and SHA-256. Markdown previews use a non-executing subset; downloading preserves the exact handoff. Large evaluation deliverables still belong in the existing evaluation archive.

The news tables use the existing operations database and credential-free backup package. Use an app version that recognizes the news tables to restore such a package. News records do not create or replace Work journal stages or archive receipts.


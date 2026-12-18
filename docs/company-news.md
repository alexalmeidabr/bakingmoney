# Company News Monitor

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

Story body: a unique `event_id`, `expected_revision` (0 to create), `title`, `summary`, `development` (`developing`, `resolved`, `closed`), `status` (`new`, `reviewing`, `covered`, `immaterial`, `watching`, `no_change`, `awaiting_approval`, `updated`, `blocked`, `failed`). Optional: `reason`, `material_at` (retain on workflow-only updates), `next_check`, `base_version_id`, `saved_version_id` and `review_run_id` for validated lineage. An `updated` publisher status is not a save operation; requires a matching saved version and completed journal readback. Supply full replacement snapshots; previous revisions are immutable. Re-read following a 409 and do not overwrite newer activity.

- `sources`: objects with `url`, `label`, `evidence` and optional `published_at`. Each source has its own evidence classification.
- `agents`: only actual steps, each with a stable `id`, `label`, `stage`, `state` (`running`, `completed`, `blocked`, `failed`, `stopped`), optional `summary`, `started_at`, `ended_at`. Group parallel steps with the same stage label. An optional `inputs` list names upstream `agent_id` and `artifact_names` actually received; edges must exist and cannot form cycles.
- An optional `artifacts` list on a step contains `name` and exact UTF-8 `content`. Accepted extensions: `.md`, `.json`, `.txt`; max 256 KiB/file and 2 MiB per HTTP record. A filename under the same story and agent ID is immutable across revisions, even if a temporary snapshot omits it. Use a new filename or a distinct agent ID for a different output; keep any artifacts that visible downstream nodes still reference. Input bindings record the original revision and SHA-256. Reads use that revision and expose byte count and SHA-256. Markdown previews use a non-executing subset; downloading preserves the exact handoff. Large evaluation deliverables still belong in the existing evaluation archive.

The news tables use the existing operations database and credential-free backup package. Use an app version that recognizes the news tables to restore such a package. News records do not create or replace Work journal stages or archive receipts.

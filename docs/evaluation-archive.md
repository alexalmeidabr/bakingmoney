# Evaluation files and accepted documents

Optional bounded batches and compact Work status are documented in
[archive-transfer-performance.md](archive-transfer-performance.md). Existing
single-file routes, full responses and all acceptance/recovery gates remain.

For immediate per-invocation preservation and fresh Work session recovery, follow
[work-review-recovery.md](work-review-recovery.md). It uses this same managed
archive and journal; historical artifacts and acceptance semantics are unchanged.

BakingMoney stores private files beside its database in `Evaluations/<TICKER>/<RUN_ID>/`.
Stable run IDs exist before a valuation is saved; no version is invented for blocked work.
The company detail screen's **Evaluation files** section lists downloads, work in progress,
historical imports and the accepted components for the version being viewed.

Each folder contains an atomic `manifest.json`: company, starting version, original cutoff,
methodology hashes, immutable file receipts, archive status, and (after acceptance) the saved
version, submission hash and component references. `evaluation-index.json` is a derived company
index, rebuilt from the manifests. Files are immutable; use a new filename for corrected work.
An accepted folder is frozen. A newer unfinished review never replaces an accepted baseline.
When another valuation has been saved without an accepted archive, the API reports no current
coverage; it does not pretend an older archive supports the new version.

Accepted coverage in this foundation applies to the saved **base-version submission**
(`new_version`). `add_to_existing` files can be retained as work/history, but external overlay
composition has no accepted-document protocol yet. The API declares `coverage_scope: base_version`,
suppresses `current_accepted` when weighted external sets exist, and the UI explicitly warns
that base documents do not cover those overlays. GET rechecks archived company/hash/Base bindings
against the currently loaded database. After a legacy restore with reused numeric IDs, unmatched
archives remain downloadable as unverified history, never current coverage.

## HTTP and MCP workflow

The generic MCP bridge and six named operations expose these routes. Use JSON bodies, never
machine filesystem paths. Restart the tunnel and refresh the ChatGPT app's tools after deployment.

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/evaluations/{symbol}` | Index, all evaluations, latest saved version and current accepted references |
| POST | `/api/evaluations/{symbol}/{run_id}` | Create or reconcile pinned archive |
| GET | `/api/evaluations/{symbol}/{run_id}` | Manifest and file receipts |
| POST | `/api/evaluations/{symbol}/{run_id}/files` | Upload one replay-safe chunk |
| GET | `/api/evaluations/{symbol}/{run_id}/files/{filename}` | Verified chunk read, or browser download |
| POST | `/api/evaluations/{symbol}/{run_id}/accept` | Bind verified components to a real saved version |

Create body:
```json
{"base_version_id":948,"research_cutoff":"2026-12-13T10:00:00Z","methodology_hashes":{"common":"<actual SHA256>"}}
```
The starting version must be latest at creation. `historical: true` allows copying files linked
to an existing older company version; it does not accept or recalculate that analysis.
If the original historical record gives only a calendar date, send it unchanged as ISO
`YYYY-MM-DD` (for example, `"research_cutoff":"2026-12-08"`). The archive records
`research_cutoff_precision: "date"` and displays **date only**; it never invents a time or
timezone. Use the original timezone-qualified timestamp when one was recorded. New evaluations
still require a timezone-qualified timestamp. A date alone does not establish a run or version
mapping: verify the original ticker, run ID and starting/saved versions before importing.

Upload body:
```json
{"path":"report.md","role":"report","sha256":"<whole-file SHA256>","total_bytes":1234,"offset":0,"content_base64":"<chunk bytes>"}
```
Upload chunks are at most 1 MiB; the JSON envelope is at most 1.5 MB. Files are at most 256 MiB.
Repeat the exact chunk if a response was lost. A completed receipt contains path, SHA256, byte
size, role, `uploaded_bytes` and `complete: true`. Partial bytes are private staging and not
included in backups. Supported roles: `report`, `core_evidence`, `key_variable_review`,
`scenarios`, `audit`, `other`. Keep original filenames where portable; for nested agent output,
choose a unique flat archive filename and record its original path in the report. Accepted
stage files should use the same flat filename in the Work journal. UTF-8 Markdown and JSON,
original scripts, source files and ZIPs can all be preserved; content is not executed.

Read query: `offset=0&limit=1048576`; response includes base64 bytes and `next_offset`.
Browser links use `download=1`. All reads verify the complete file's digest.

Acceptance body:
```json
{"saved_version_id":949,"submission_hash":"<saved submission SHA256>","components":{
  "report":{"run_id":"RUN_ID","path":"report.md","sha256":"<actual SHA256>"},
  "core_evidence":{"run_id":"RUN_ID","path":"core_evidence_pack.md","sha256":"<actual SHA256>"},
  "key_variable_review":{"run_id":"RUN_ID","path":"key_variable_review.md","sha256":"<actual SHA256>"},
  "scenarios":{"run_id":"RUN_ID","path":"scenarios.json","sha256":"<actual SHA256>"}}}
```
Accept only after independent analysis readback. The server verifies company, real saved version,
stored submission hash, starting-version lineage and artifact hashes/roles. There is one accepted
archive per saved version. Reused components must come from an accepted evaluation of the same
ticker and include `continued_validity` explaining why they still apply. The server checks
identity and storage integrity; the coordinator remains responsible for substantive validity.
Saving a valuation and finishing its archive are separate: retry document uploads/acceptance
without submitting another valuation. Read-only and blocked reviews remain unaccepted.

## Copy existing files and automate Work uploads

The app cannot directly browse files in another ChatGPT account or chat runtime. Download the
saved files/checkpoints or materialize them in that Work chat, verify their contents, then use
the HTTP/MCP upload route. Keep the originals in ChatGPT. Never infer accepted baselines from
filename dates, folder timestamps or agent confidence alone.

`python tools/evaluation_archive.py inventory --source <folder>` reports Markdown, JSON and ZIP
paths, sizes and hashes. Build an explicit mapping, then run:

```text
python tools/evaluation_archive.py sync --source <folder> --mapping mapping.json --api http://127.0.0.1:8080
```
Mapping example (fill real metadata and digests):
```json
{"evaluations":[{"symbol":"NVDA","run_id":"NVDA_20261208_full_948","base_version_id":948,
"research_cutoff":"2026-12-08T10:00:00Z","historical":true,"files":[{
"source":"NVDA_Full_Reevaluation_2026-12-08_v37.md","path":"report.md","role":"report","sha256":"<actual SHA256>"}]}]}
```
The sync command copies bytes through the app API, preserves sources, checks mapping digests,
resumes exact chunks and is safe to rerun. It never saves a valuation or accepts historical
work. For live stage outputs, use `historical: false`, the same pinned run ID, and extend the
mapping as files finish. When local HTTP is restricted, use the equivalent structured MCP calls.
The updated Work protocol makes these uploads required; arbitrary chat files are not magically
copied without the coordinator submitting their bytes.

## Backup and restore

Version 2 packages include the main SQLite snapshot, operations SQLite snapshot (if present),
all registered evaluation files/manifests/index, optional `.env` and tunnel identity, and a
SHA256/size inventory. Export waits for the bounded in-app AI worker to be idle. Requests are
admitted exclusively through the existing HTTP maintenance gate. Export and restore share
limits of **8 GiB compressed**, **32 GiB expanded** (including the manifest), 50,000 ZIP
entries and a 16 MiB manifest. ZIP64 is supported. Existing version 1/2 backups remain
compatible; larger packages require this version on the restoring computer too.

Export builds a ZIP in a private temporary file and sends it in bounded 1 MiB reads only
after validation and size checks. Restore receives the declared upload in bounded 1 MiB
reads into a private temporary file, then performs the existing staged validation and
installation. Export enforces the compressed cap as bytes are written, including ZIP
metadata. Upload and download socket operations have a 60-second timeout; total transfer
duration may exceed that. A timed-out upload returns HTTP 408 without starting restore,
and timed-out downloads close without appending an error document to the partial ZIP.
Temporary ZIP files close on success, validation failure, I/O failure and
client disconnect. Interrupted downloads cannot be used as backups. Allow sufficient free
space in the OS temporary directory for the ZIP and export's staged snapshots/archive;
restore also needs room under `backups` for extracted files and the pre-restore safety copy.

Supported browsers stream export directly to a chosen file; other browsers use the native
download manager. Neither path builds the entire ZIP as a JavaScript Blob. Native download
requests are not proof of completion: check the browser's download result. Restore uploads
the selected File directly. Streamed downloads require a ZIP response with a body before
opening the destination; any failed transfer aborts the destination. The MCP bridge retains
its smaller transport limits; use the local Backup & Restore screen for large packages.

Restore validates the full package, artifact checksums and accepted-version lineage before
replacement. An archive for a deleted historical analysis is retained with a warning and
cannot supply current coverage. It retains a pre-restore safety folder and a durable rollback marker. A failed
installation rolls back; a process crash is rolled back at next server startup. Leave the app
stopped while manually inspecting safety copies. Restored in-app jobs become interrupted;
unfinished Work runs require `action: reconcile_restore` with expected revision, a reason and
`worker_stopped: true` after verifying files, version pins and actual host worker status.
Blocked stages then follow their original retry/invalidation rules; nothing restarts automatically.

Legacy backups still restore, preserve existing local journal/archive, and display a warning
that those items were absent and their references need reconciliation. Backups exported before
this feature cannot recover missing artifacts or missing old-PC journals. Source files that
remain only in ChatGPT need importing before BakingMoney's backup can protect them.

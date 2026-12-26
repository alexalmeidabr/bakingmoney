# Bounded archive transfers and compact status

These are optional transport operations. Existing single-file routes and full
Work responses remain the default. They use the same immutable managed archive,
per-entry output ownership guard, archive lock and journal validation. They do
not create agents, complete analytical stages, authorize recovery, change pins,
accept an archive or save a valuation. No database or active-run migration exists.

## Discover and adopt separately from an active review

`GET /api/work-review/capabilities` advertises `archive_transfer.version:
evaluation_transfer_v1` and `compact_status.version: review_status_v1`, including
bounds and endpoints. These are optional capabilities, not new mandatory
methodology features. The ten canonical methodology files/hashes are unchanged.
Keep existing requirements and historical contracts exactly as recorded.

An open PR changes no deployed process. Do not deploy/restart app or MCP while
GOOGL (or another live author) is running merely to adopt this improvement.
After a separately scheduled deployment, restart app/MCP and refresh tool
discovery for the two new named tools. The generic MCP API tool can use the same
routes with the updated bridge. Old clients can continue unchanged.

## Archive transfers

| Method | Route | Meaning |
| --- | --- | --- |
| POST | `/api/evaluations/{symbol}/{run_id}/files-batch` | Upload up to 32 ordinary file chunks |
| POST | `/api/evaluations/{symbol}/{run_id}/read-batch` | Separately retrieve actual stored bytes with whole-file integrity checking |

Both bodies contain only `files`, an ordered array of 1–32 entries. Uploads use
the existing fields: `path`, `sha256` (whole-file), `total_bytes`, `offset`,
`content_base64`, optional `role` (default `other`), and the exact `output_binding`
when required. Every chunk rechecks the existing ownership guard under the same
lock as a single-file upload; one valid entry never authorizes other entries.

Total decoded upload bytes are at most **1 MiB per batch**, and the JSON request
is at most **1,500,000 bytes**. Individual files retain the existing 256 MiB cap.
Envelopes and byte bounds are checked before any entry writes. Publication is
ordered and **not atomic across entries**. A later identity/ownership conflict
returns HTTP 400/404/409 with `receipts` for the successful prefix, `failed_index`
(zero-based) and `request_complete: false`. Later entries are not attempted.
On a lost response or I/O/transport failure, outcome may be uncertain: reconcile
the manifest and independently read back before retrying exact chunks. There is
no automatic retry, overwrite or rollback of earlier durable originals.

Successful upload responses contain `version`, `request_complete: true` and
ordered `receipts`. A chunk receipt's `complete` describes that **file**, not
analytical completion. Partial uploads remain private staging, just as before.

Read entry example:

```json
{"files":[{"path":"original.json","sha256":"<whole-file digest>","bytes":1234,"offset":0,"limit":1234}]}
```

Every entry requires that exact identity plus integer `offset` and `limit`.
Limits must be 1–1,048,576 bytes, and their **sum** at most 1 MiB. The response has
`version` and ordered `files`, each with the registered receipt, `offset`,
`next_offset`, `complete` and actual `content_base64`. Empty files use `limit: 1`
and return zero bytes. A corrupt file or mismatched expected identity fails the
read. No upload acknowledgement, digest cache or file listing substitutes for
this separate read. Full-file integrity is still checked on every range read.

Use the named MCP tools `upload_evaluation_batch` and `read_evaluation_batch`, or
the generic API tool. Keep binary request/results in an execution callback and
print concise verified receipts instead of dumping base64 into conversation.
This changes transport presentation only: retain full originals and complete
reading, independent discovery, analytical verification and archive gates.

## Optional helper

`tools/evaluation_transfer.py` preserves only explicitly supplied finished
originals in an **existing pinned archive**. It packs small files into bounded
batches, uses 1 MiB chunks for large files, compares separately returned bytes
with the local originals and recomputes whole-file digests. It returns compact
path/hash/byte receipts only after readback succeeds. It stops on any error;
earlier durable groups remain available for reconciliation. It never writes
local originals or creates/changes a run, contract, bundle, pin or archive.

A full group is uploaded and independently read back before the next local file
is opened. If a later original is missing, changed or unreadable, any pending
validated originals are preserved/read back before the local error is re-raised.
The bad file is never uploaded or skipped, and later files are not processed.
An ownership, transfer or readback failure during that flush propagates with
the original local error as context; it never becomes a preservation success or
an automatic retry.

```text
python tools/evaluation_transfer.py --api http://127.0.0.1:8080 --symbol GOOGL --run EXISTING_RUN --root ORIGINALS --files finished-files.json --binding existing-binding.json
```

`finished-files.json` is an array of exact `path`, `sha256`, `bytes` objects.
`--binding` supplies the unchanged existing invocation binding for owned outputs;
omit only where the existing archive ownership rules allow it. Optional `--roles`
supplies explicit path-to-role JSON. The CLI accepts local loopback only. Its
`preserve_files(prefix, root, files, request, output_binding=..., roles=...)`
function also accepts a request callback that translates the same bodies to MCP.
Do not silently fall back/replay after an error on an older deployment; discover
capabilities before opting in. Existing recovery helpers remain unchanged.

Do not delay a finished author's preservation while waiting to fill a batch or
for another author. Existing contracts, companion requirements, administrative
handoffs and `output_bundle` verification still apply after transfer. A
`files_preserved` result is not stage completion, independence or source truth.

For a 6.33 MB original, 1 MiB chunks require seven uploads plus seven readbacks,
versus 25 of each at 256 KiB. Twenty small originals fitting one batch need one
upload plus one independent readback. These are request-count improvements;
they do not guarantee end-to-end analytical runtime or a ChatGPT quota change.

## Compact Work responses

- `GET /api/review-runs/{run_id}?summary=1` returns `run.view: review_status_v1`.
- `POST /api/review-runs/{run_id}/events?compact_receipt=1` returns the same
  projection **after all existing validation and the normal commit**. The body,
  stable `event_id`, original `expected_revision` and exact-replay behavior are
  unchanged. `event_receipt.current_revision` is the current snapshot revision,
  including on replay; it is not the historical event's committed revision.

The projection contains run identity, baseline, complete input hashes, revision,
status, thresholds, times, stage/activity states, leases, real author identities,
attempt/execution counters, input hashes, health, warning age and current messages.
`detail_url` links to the full record. It omits bulky event/attempt history,
output contracts, dependency lists, artifacts, measurements and duplicate graph
data. It changes no stored record. Omit the query flag for the original full
response (including failures/conflicts); no existing consumer is switched.

Activity status comes from the full snapshot's normalized workflow nodes at the
same server observation time. Stalled activity health and historical retirement
markers are retained: `historical`, `retired_at`, and, for a superseded pending or
running activity, its original `recorded_status`. Superseded is not proof of host
termination. The projection requires those normalized nodes when activities
exist; it does not invent activity health or reconstruct missing timings.

Use compact responses for progress display and event acknowledgements only.
Fetch full detail for complete contracts, dispatch, recovery, measurements,
handoffs, analytical inputs and any decision requiring omitted evidence. No
mandatory reading is removed and no historical measurements are reconstructed.

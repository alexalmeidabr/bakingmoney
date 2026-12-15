# Concurrent UI and Work requests

The local backend serves HTTP requests with `ThreadingHTTPServer`. A slow UI
request, TWS refresh, archive upload, or Work evaluation request no longer occupies
the only HTTP handler. Each database connection stays on the thread that created
it. In-app model jobs still use the existing bounded, serialized AI worker.

## Admission and conflicts

Cached reads, health, job/review status, evidence/variable preflights and Work dry
runs can execute while other requests or AI jobs run. Business writes reserve their
company or resource while handling the request. Queued and running AI jobs reserve
their affected companies and configuration. Admission and AI enqueue share a short
mutex, so an edit cannot slip through a check immediately before a conflicting
job starts. Jobs for multiple companies reserve those named companies; unrelated
companies, simulations, triggers and cached UI views remain available.

HTTP 409 means an actual conflict: an overlapping edit of the same resource,
pending work on that company, stale saved-version/price checks, a changed review
revision, an existing active review, or exclusive backup maintenance. Reconcile
the existing result before retrying a mutation. Exact Work-submission and AI
request-key replay protections are preserved. No request is automatically replayed.
Momentum updates reserve their requested symbols for the full fetch and commit;
a request without an explicit symbol list reserves all momentum snapshots. A
concurrent update to the same snapshot receives 409, while other symbols may
continue. This prevents an older calculation from replacing a newer result.

Backup export/import requires an idle AI worker and no other active HTTP request,
including reads of archive files. While maintenance runs, new requests receive
409. This protects coherent snapshots and prevents Windows file replacement with
open database/file handles. SQLite backup and validation connections are closed
explicitly. Backup remains synchronous.

## TWS and database writes

All application TWS sequences run on one dedicated worker, including requests
originating from the UI, MCP or the AI worker. That worker owns its asyncio event
loop and IB connection (`IB_CLIENT_ID`). Whole quote sequences are serialized so
market-data mode changes and event subscriptions cannot interfere. The queue holds
at most 16 waiting operations. Nested TWS helpers execute directly on the owner
thread. Results and exceptions are returned to the original caller; in-flight work
is never timed out and silently resubmitted. `IB_AI_CLIENT_ID` is no longer used.
When the queue is full or the worker has stopped, refresh routes return a
structured HTTP 503; rejected operations never enter the queue.

Existing refresh response shapes remain synchronous: a caller waits for its own
refresh, while unrelated HTTP requests run concurrently. A second TWS operation
may wait for the dedicated worker. Cached views and Work validation/saves do not
wait for that queue.

Price refreshes collect quotes before opening write transactions. Each company's
short update reserves that company and checks its captured latest version, current
price and manual-price state. A company edited/saved during the fetch is reported
as skipped, rather than overwriting the new data. Other companies can still update.
Recent-event batches commit each company before the next company's model calls,
so SQLite's writer is not held across external I/O. Work saves retain their
transactional latest-version, price and exact-submission checks.

## Verification

`test_http_concurrency.py` uses real loopback requests, disposable databases and
gated fake TWS/model calls. It exercises cached/status/preflight reads and a Work
save during a blocked price refresh, a Work save during an unrelated UI AI job,
a UI price edit during another company's Work save, same-company conflicts,
exact replay, stale-refresh skips, exclusive backup admission and TWS ownership.
No live database, environment secrets, paid models or live TWS calls are used.

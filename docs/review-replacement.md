# Abandon an unfinished review and prepare a fresh one

Use this explicit user decision when recovery cannot establish the old host's
terminal state or the user wants a fresh review. Keep normal recovery when exact
valid originals can resume. Abandonment is an administrative disposition, not
analytical completion, host cancellation, never-activation proof or a refund.

The Company details **Work review** toolbar offers **Abandon and start new
review** for an unfinished unsaved review. The dialog requires a reason and an
acknowledgement that external worker termination remains unverified. It shows
the latest saved Base and lets the user choose a full or challenge review. It
keeps old history and separate challenge intake. Nothing happens just by opening
the dialog. A saved-version historical view cannot offer this mutation.

Confirmation atomically closes the old journal and creates a distinct linked
journal. The new journal has the current server's ten source pins, latest Base,
fresh pending stages and `save_required:false`. Historical pins, original leases,
attempts, stage states, receipts, dissent and archive bytes stay unchanged. No
stage acceptance transfers. A replacement has its own execution budget; the old
budget is retained in history without reset/refund. This explicit decision is
not an automatic way to retry an author or resolve an analytical finding.

The new journal dispatches no host or app AI job. Use **Copy Work continuation
prompt**, provide/confirm the intended scope in Work and verify actual adopted
source bytes and all normal readiness gates before any independent author starts.
It does not automatically launch or incorporate a separate pending challenge.
Normal evidence, variable, five-author, economic, dry-run and explicit user save
approval requirements remain. Preparing the journal authorizes no valuation,
rating, trade or settings change.

## HTTP / MCP

`POST /api/review-runs/{old_run_id}/replace`, exposed by
`replace_work_review_run` and the generic MCP API route, requires:

```json
{
  "event_id":"stable-unique-event",
  "expected_revision":53,
  "reason":"User explicitly chooses a fresh independent review",
  "acknowledge_unverified_workers":true,
  "replacement":{
    "run_id":"distinct-new-run",
    "symbol":"META",
    "base_version_id":983,
    "input_hashes":{"each of the ten current canonical filenames":"actual digest"},
    "review_kind":"full",
    "save_required":false
  }
}
```

These are illustrative identifiers only; never use them against a real company
without the user's explicit abandonment/replacement instruction. The handler
checks latest Base and complete current hashes before mutation. The operations
transaction closes the old active slot, inserts the new journal and stores the
exact event. Failure rolls back both; competing replacements cannot both win.
Existing/closed/saved runs and reused replacement IDs cannot be replaced.
The replacement ID must be an explicit nonempty valid string; null/empty values
are rejected before either journal changes. The server never generates an ID
that differs from the frozen replacement request.

The API also checks the actual committed valuation and external-set records,
not just the journal's save stage. A successful save whose response/journal
receipt was lost must be reconciled on the existing review. Its exact save
replay, readback and archive acceptance remain available; abandonment returns
HTTP409 without fencing it. New bound Work saves atomically retain the review
ID in the existing saved preview JSON. No database schema or historical-row
migration is required. Older unbound Work results from this Base committed
since the review started (or with uncertain attribution/time) conservatively
hold replacement for reconciliation. Preexisting external sets and known
results bound to other reviews do not become this review's save.

The response contains `abandoned` and `replacement`. The old record remains
`status:cancelled`, `review_outcome:abandoned`, with a durable `abandonment`
including `worker_termination:unverified`, reason, event identity and replacement
ID. The new record has both `parent_run_id` and `replaces_run_id`. Company history,
full GET and opt-in compact status retain this lineage. No host-stop receipt or
local recovery approval is fabricated or required for this distinct operation.
Existing strict same-invocation recovery/stop/refund safeguards are unchanged.
Ordinary cancellation, retry, invalidation and amendment still require genuine
acknowledgement reconciliation for unresolved committed dispatches. Explicitly
authorized administrative abandonment is a distinct publication-fencing action: it
preserves the unresolved dispatch, original attempts and unverified worker status.
The abandoned journal rejects new acknowledgements too; recovery inventories
remain readable with historical-only actions, never a suggestion to dispatch.

The exact event/body can be reconciled idempotently; reusing its ID with changed
content conflicts. An uncertain reply must be checked through the old full GET
and exact linked replacement. The UI stores the exact body in session storage
before POST and offers GET-only reconciliation after a lost response/reload.
It never automatically resends or invents a new replacement after uncertainty.

## Publication fence

- Abandoned journals reject all new stage, activity and measurement events.
  Exact prior event replay remains read-only reconciliation.
- Their managed archives remain readable/downloadable, while new uploads
  (including batches and immutable upload replays) and acceptance are rejected.
- New News publications cannot claim the abandoned journal's lineage or drop
  that lineage to bypass the fence. The check examines the story's immutable
  history inside its writer transaction, including intermediate snapshots that
  omitted the optional ID. A previously affected story needs an explicit current
  review/Base binding for new publication. Old exact event replay remains a
  read-only reconciliation; unrelated stories retain their existing behavior.
- After a company has an abandoned review, every Work-agent submission and
  economic-context request must name `work_review_run_id` for its current
  journal and matching Base. An unbound or old/cancelled ID is rejected before
  validation/save/exact-save-replay. This prevents a stale old request from
  publishing without an execution binding. Unaffected companies keep existing
  compatibility. A current completed read-only journal remains usable for the
  ordinary separately authorized save workflow while no newer review exists.
- Submission and replacement use the same archive-lock/operations-transaction
  order. A submission already committing finishes before abandonment, or the
  abandonment commits first and the stale submission is rejected. This is a
  supported Work-route fence, not revocation of an external host's credentials
  or proof of its operating-system state. Arbitrary manual APIs retain their
  existing authorization semantics.

Backup/restore preserves both journals, event and original archive. The abandoned
record stays terminal and the fresh unfinished journal receives the existing
restore reconciliation hold. No automatic dispatch or worker-stop inference
occurs after restore.

## Deployment

Deploy app, MCP and static assets together and refresh discovery for the new
named tool. Optional capabilities report `review_replacement_version:
review_replacement_v1`. Discover the complete current feature set; combined
continuation/replacement deployment advertises seven features, including
`review_continuation_v1`. All ten canonical source hashes remain unchanged.
Continuation requires explicit per-run adoption of the exact supported policy. Adopt this supporting document and updated `work-review-recovery.md` and
`project-sources.md` when using this workflow. No active company, historical
record or old source attachment is changed by deployment.

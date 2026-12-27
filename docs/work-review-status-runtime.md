# Work Review presentation and execution time

Status reads project recorded activity; they never start, retry, terminate,
invalidate, amend or approve a review. All analytical and infrastructure gates
continue to use the original journal fields and transition checks.

## Presentation

The additive `presentation_status` / `presentation_label` fields are shared by
detail, compact status, review-list summaries and linked News Monitor execution
views. Existing `status`, `execution_status`, thresholds, leases and event meanings
remain compatible. A legacy `status: blocked` can therefore coexist with
`presentation_status: running_resolving_blockers`.

| State | Meaning |
| --- | --- |
| `prepared` | No execution is recorded; reservations and completed administrative intake do not start execution. |
| `running` | Execution is underway. Inter-stage coordination is part of the execution span. |
| `running_resolving_blockers` | Current agents/coordinator work is running while findings remain unresolved. |
| `running_progress_warning` | Running work has stale progress or heartbeat signals. This does not confirm an interruption, stop a timer or authorize a retry. |
| `blocked` | Recorded work cannot proceed and no work is running, or restore reconciliation is required. |
| `awaiting_approval` | The final validated dry-run stage is complete, awaiting a user decision. A completed read-only journal remains closed. |
| `completed`, `failed`, `cancelled`, `abandoned` | The corresponding recorded outcome; abandonment retains unverified worker termination. |

Warnings take priority over the running/remediation label, but never hide
`unresolved_blockers`. That separate list includes reasons, stage associations
and affected downstream stages. Resolved infrastructure findings do not reappear
as current factual blockers. A fresh recorded host-start milestone is a progress
signal; readiness/dispatch/file handoffs do not prove source reading or acceptance.

News decision badges retain the publisher's decision. Linked Work status and
current findings appear separately; the execution log retains recorded failures.

## Clocks

- `elapsed_seconds` retains its existing journal-age behavior for API compatibility.
- `total_elapsed_seconds` displays wall time from journal creation, including
  preparation, interruptions and waits. It freezes at closure, or a failure until
  explicit recovery work resumes. A later recovery includes the intervening wall time.
- `execution_elapsed_seconds` retains the first recorded execution origin and
  subtracts confirmed inactive/blocked intervals and approval waits. Parallel
  agents are represented as simultaneous states, never summed durations.
- A block/failure pauses execution only when no other work is running. Explicit
  running recovery activities and verified output recovery count as execution.
  An infrastructure-resolution event is a recorded coordinator recovery signal;
  it does not mark any author running or backdate the host's return.
- `execution_excluded_seconds`, `execution_clock_running`, `execution_time_quality`
  and `execution_time_note` explain the accounting. Stale signals do not pause it.

All lifecycle events are read in immutable revision order, using a small SQL
projection without loading archive contracts. Accounting is not based on the
public last-100-event tail. Retries/amendments retain previous execution time.
Terminal boundaries ignore subsequent archive events; graph durations freeze too.
No status read writes the journal or invents historical measurement events.

Recorded server observations cannot establish the exact actual host outage or
unrecorded recovery work before its first signal. Interruption-based historical
durations are explicitly **estimated**. Missing origins, incomplete event history,
missing closure times and inconsistent clocks produce **unavailable** execution
duration rather than a creation-time fallback. Unrecorded idle periods cannot be
deducted reliably; the reported execution span includes unpaused coordination.
These are lifecycle measurements, not inferred CPU, queue or agent-reading times.

Durations use zero-padded `HHh MMm SSs`. Hours do not wrap at 24 or 100.

## META regression provenance

`tests/fixtures/meta_review_revision75_presentation.json` is a reduced fixture for
`META_20261227_dutch_replacement_983` at revision 75, never a recovery artifact.
The read-only MCP request returned revision 77; its revision query does not select
historical snapshots. Events 76 and 77 only updated the current agents' progress,
heartbeat and message. The fixture removes those two updates and restores their
preceding recorded values, with revision/updated time from event 75. Its metadata
discloses that derivation and the omitted contracts/analytical content.

The isolated regression projects two running evidence agents, both unresolved
factual amendment blockers and resolved infrastructure blockers. It verifies the
header, selector, graph, linked News presentation, exclusion of the long pause,
read-only projection and unchanged analytical stage gate. Its historical execution
time is labelled estimated; it is not asserted to be an exact host runtime.

The Node renderer regression calls `tests/fixtures/project_meta_review.py`, which
uses a temporary database. Set `PYTHON` to the test virtualenv's Python executable
on Windows; the default executable is `python3`.

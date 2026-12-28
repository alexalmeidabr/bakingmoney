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

A classification suppresses only its specific recorded failure, matched by lease,
timestamp, cause and immutable event order. Later failures on the same lease remain
visible, even with identical timestamps/reasons. Missing evidence proves no match.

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
  Resolving an infrastructure blocker does not itself open an execution interval
  or resume the blocked invocation. Recovery activities contribute only within
  their explicitly recorded running intervals; activation or verified output
  recovery resumes the invocation without backdating the host's return.
- `execution_excluded_seconds`, `execution_clock_running`, `execution_time_quality`
  and `execution_time_note` explain the accounting. Stale signals do not pause it.

All lifecycle events are read in immutable revision order, using a small SQL
projection without loading archive contracts. Accounting is not based on the
public last-100-event tail. Retries/amendments retain previous execution time.
Retirement uses the original markers produced by the workflow's full dependency
and file-handoff closure, including activities with no explicit stage association.
Invalidating a validated candidate supersedes its approval wait. The clock stays
paused until recorded execution resumes, then includes ordinary interstage work
until a new validated candidate enters approval wait. Invalidating save packaging
alone or completing a short administrative task does not clear a valid approval wait.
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

## Operational coordinator and task graph

`workflow.coordinator` is an additive, read-only projection of the immutable
workflow event history. Linked News detail returns the identical projection in
`review_execution.coordinator`. Neither is a transition, analytical acceptance,
dispatch, host liveness check or completion receipt for an agent.

A committed, independently verified `recover_output` for a coordinator activity
resumes its recorded task state without requiring a second activity event. The
summary remains subject to ordinary stale-progress warnings. Failed verification
cannot publish recovery or an active summary, and no analytical stage is accepted
by this projection.

The **Workflow coordinator** summary has a recorded status, its reason and the
latest recorded coordination activity, including its event revision and time.
Only explicitly running, current coordinator activities produce **Active -
recorded task**; stale signals produce **Active - progress warning**, not an
inferred interruption. An explicit unresolved infrastructure failure produces
**Interrupted** when no coordinator task is running. Completed administrative
tasks or a reserved analytical author leave coordination **Waiting**. The
summary does not infer a live coordinator from ongoing analytical work. Missing,
incomplete or inconsistent historical event evidence is **Status not recorded**.
Recorded workflow closure establishes completed/cancelled/abandoned coordination;
a completed task cannot establish closure. Later archive trace events cannot
reopen that summary. The full lifecycle projection is used, not the public
last-100-event tail. No historical measurement or journal entry is synthesized.

Operational activities retain their original IDs, statuses, durations, files,
history and arrows. They are labeled **Coordinator task** in a shared visual lane.
Collapsing the lane reduces its cards to labeled connection anchors with their
own status and information buttons; expanding reveals duration/file counts.
The original task endpoints remain in the graph even when compact, preserving
exact handoffs and alternating task-to-agent-to-task dependencies without cycles
or invented transfers. Inspectors still expose original task descriptions,
progress, duration, attempts, files and archive checks. Panning, expanded view and
previous-attempt controls retain their existing behavior.

News task expansion handles the browser's iterable `NodeList` explicitly instead
of calling Array-only methods on it. Regression fixtures expose a NodeList-like
button collection without `.find`, and the combined mobile/desktop browser check
exercises collapse and expansion in both Work Review and News Monitor while
preserving information controls, coordinator status and graph connections.

## Integration with optional mobile access (PR #144)

The status/runtime and coordinator changes were checked together with PR #144
at `ad074692187e455be63e89a803204064512a6a21`. The sole overlapping file is
`review_runs.py`. Its three-way merge from main `7d7e05d` is clean and retains
both the lifecycle/coordinator projections and the mobile request-local read-only
database guard, including the prohibition on schema initialization by mobile reads.

The combined supported Python sweep ran 336 tests: 335 passed and one platform
skip. The full JavaScript sweep ran 517 tests: 515 passed and the same two known
Linear UI assertions failed as on unchanged main. The browser-only NodeList bug
was reproduced before its one-line correction; eight coordinator-state regressions
now use a browser-like collection without Array.find and pass. Isolated headless
Edge checks passed at 390/844/1440 widths, including native touch scrolling,
read-only portfolio/company/News access and coordinator task collapse/expansion
in both Work Review and News Monitor. A completed synthetic administrative task
coexists with an ongoing review and a Waiting coordinator summary in both views.
No live review, source pins, archive, valuation, broker, firewall or deployed
process was changed by these integration checks.

The tracked `lead` stage is labeled **Analytical Lead review** and
`scenario_validation` is **Analytical validation**. They remain analytical stages
with the original kind/status fields and gates. Hiding coordinator/system steps
now leaves these analytical review stages visible. They are never counted as
running operational coordinator tasks.

News graphs use the same summary component and lane styles. The optional `kind`
field (`agent`, `coordinator`, `system`) supports explicit roles on future News
actor records. Existing records remain unchanged: an explicit coordinator role
in their stage or leading `Coordinator —` label is displayed as a coordinator
task, never as the overall coordinator. Undeclared/ambiguous roles are not guessed
from general task wording. News task artifacts and their original revision pins
remain accessible. A historical News revision does not borrow the current linked
coordinator status: it displays unavailable status instead of inventing a past
snapshot. Historical Work Review views use their own captured revision and pins.

`tests/fixtures/meta_review_revision87_coordinator.json` is a reduced display
fixture, not a recovery artifact. The read-only MCP response was revision 92.
Only the verifier's subsequent dependencies-ready measurement (88), activation
(89), dispatch measurement (90), host-start observation (91) and progress (92)
were rolled back. The fixture restores its exact reservation update from 86,
retains output-contract event 87, and excludes later measurements/activation.
It therefore contains the completed original administrative task, completed
evidence authors, an ongoing blocked review and the reserved Evidence Verifier.
Full analytical contracts/source payloads are intentionally omitted. Tests check
the actual production projection, unchanged stored data and analytical gates,
and the rendered summary/lane. No running review was modified or interrupted.

## Responsive graph direction

Work Review, Company News and News Monitor display dependency ranks from left
to right at viewport widths of 1024 CSS pixels and above. Parallel agents stack
within each column, with coordinator tasks grouped in an aligned upper lane.
Below 1024 pixels, ranks flow from top to bottom and coordinator task groups
stack above their analytical peers. This includes typical phone landscape sizes.
Graph overflow remains inside the existing scrollable, draggable viewport.

Both renderers share arrow routing and breakpoint observation. Arrows attach to
the right/left edges on desktop and bottom/top edges on mobile. Resizing changes
the CSS layout and redraws arrows without replacing cards, closing dialogs or
resetting view controls. Observer listeners are released on navigation. Status,
dependencies, file pins, previous attempts and analytical gates are unchanged.

The focused Node graph/News suites cover direction changes, scroll retention,
listener cleanup and existing controls. The optional isolated browser check is
`node tools/test_workflow_graph_browser.cjs` (Node 22+ and Chrome; set
`BAKINGMONEY_TEST_CHROME` for another Chromium executable). It checks actual
layout/arrow geometry across the breakpoint, coordinator controls, expanded
view, page overflow and horizontal dragging using synthetic records only.
`--serve` opens the same synthetic fixture for manual inspection.

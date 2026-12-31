# Work review graph

Company Details → Work Review defaults to **Company reviews**, showing the current review or the latest recorded review even when no analysis version was saved. The run selector lists up to 100 recent company reviews, including completed, cancelled, no-change and approval-pending outcomes. **Follow latest review** discovers newly reported work while the section is open. An explicit historical selection stays pinned. Legacy closed challenge records remain available without rewriting their recorded status.

**Viewed version** remains a separate provenance view: it matches the run's saved result, never merely its starting Base. The API checks the saved submission hash and Base lineage; restored/unmatched bindings are labeled unverified history. **Active review** remains available explicitly. Company history summaries contain no file/artifact payloads; the browser reads the selected full graph separately.

The open, visible company-history graph refreshes every five seconds during running work and checks for new work every fifteen seconds when idle or completed. It pauses when collapsed, backgrounded or navigated away. The coordinator must publish actual starts, milestones and completions promptly; the app cannot observe unreported host agents or launch them from a graph read.

Challenge dispositions use `action: challenge_decision` with the exact three completed reviewer activity IDs, shared inputs, evidence-backed reason and archived disposition files. No-change/supplement decisions close honestly without a saved version or fabricated full stages. Material findings keep the journal open for automatic analytical continuation; a read-only final dry run records **Awaiting approval**. See [Challenge Review methodology](methodology/BakingMoney_Challenge_Review_Methodology.md).

If work is invalidated after saving, the producing attempt remains discoverable for that version. A frozen view preserves its original stages, agents, file references and input pins before invalidation; later restarted agents appear under Active review. Completed Viewed version provenance views do not poll. Older journals without a frozen view show the retained save receipt and disclose that the earlier graph was not captured. Existing readback mutations still require the current live save receipt; a historical display cannot satisfy that gate.

Cards distinguish agents, coordinator work and system steps. **Hide coordinator & system steps** keeps the agent view compact. Any connection routed through hidden work remains a dashed dependency; it is never promoted to a direct file transfer. **Show previous attempts** includes preserved failed/invalidated work. Stage retries and invalidations retain original node identities, outputs and progress messages going forward. Pre-deployment journals may lack earlier attempts, detailed invocations and transferred-file information. Those gaps are disclosed rather than reconstructed as facts.

Solid arrows are recorded handoffs with immutable filename, SHA-256 and byte-size references. Dashed arrows show required sequencing. The ⓘ button displays task, agent ID, timing, progress history, input hash, received files and outputs. Markdown is displayed as a safe heading/paragraph/code subset; JSON is formatted as text. Raw HTML and executable content are never run. Text previews are limited to 2 MB; original downloads remain available for other types and larger files. The archive verifies the original bytes. An additional list exposes files without known individual ownership.

Drag the graph background or a card with the primary mouse button (or pen) to pan the viewport in either direction. A grab/grabbing cursor indicates the interaction. The ⓘ buttons and arrows remain clickable, and scrollbars, wheel/trackpad scrolling, keyboard scrolling and native touch scrolling remain available. Refreshing or expanding the same review preserves both scroll axes within the available scroll bounds; selecting a different review, mode or viewed version starts at the top left. Dragging only changes the viewport, never the recorded graph or card positions.

Automatic updates for the same view wait until a held drag ends, then apply only the latest update while retaining the final pan position. Changing the review, display mode or version, or navigating away, cancels the drag and discards deferred updates immediately.

The coordinator summary explains when all recorded coordinator tasks belong to
previous attempts. **Show previous coordinator tasks** reveals just those recorded
task cards, including their information icons and original files, without showing
other historical analytical attempts. **Show previous attempts** still reveals all
historical work. Previous coordinator tasks remain labeled **Previous** and never
change the coordinator's recorded status or count as current running work. When
there are no visible task cards, the empty collapse/expand control is omitted.

## Scenario validation

The **Scenario validation** card shows elapsed time for the whole stage. Its
clock can start before the first task. Expand the group to see the recorded
tasks for that attempt, each with its own clock and original details.

- **Prepare models and aggregate** collects the five original models.
- **Independent model audit** checks those models and their aggregate. It is
  separate from a user challenge that initiates a company review.
- **Final dry run** validates the proposed submission.

Phase clocks count recorded running intervals and exclude time spent blocked.
**Not recorded** means there was no measured interval. The details retain wall
time, including holds. While a phase is running, the active count includes that
work once. A late stage heartbeat or progress update has its own label. A
warning on the active task or a supervisor hold remains visible when the group
is collapsed. Linked company reviews in News use the same phase names and status.

The graph groups only activities that the recorded events tie to the current
validation attempt. Older records with no phase binding keep their individual
cards. Read-only reviews omit unused pending save and readback cards. Recorded
attempts, handoffs, files and original task names remain available.
Cancelled and abandoned reviews show the last reported activity. Closing the
journal provides no proof that an external worker stopped.

## Recording real invocations

Work Review opens at Actual size (100%) so cards remain readable. Fit graph
optionally fits the desktop canvas to the available width and graph height;
Actual size restores 100%, and Zoom in and Zoom out allow closer inspection.
Mobile retains readable vertical rows and native scrolling. The chosen zoom survives progress refreshes
for the same view. Coordinator task cards remain in the flow. Overall recorded
status and task/history controls are available under the collapsed **Coordinator
details** control in the graph header, without a duplicate summary card taking
space in the canvas. Completed cards have a light-green background; warning,
blocked and failed states retain their distinct colors.

Select a card to highlight it and all directly incoming/outgoing arrows. Select
another card to change the selection; select the same card or the canvas
background to clear it. Focus a card and press Enter or Space to select it,
or Escape to clear. Selection survives Work Review progress refreshes and
resizing, and resets when navigating to another review. Inspectors and graph
panning retain their existing actions. Card state colors remain visible under
the selection outline. The same selection controls are available in News flows.

Execution runtime and total elapsed time appear at the upper right of the graph
header, outside the scrolling canvas. Panning and zooming do not move or scale
the clocks. Duplicate review-status and generic timing/stale-worker notices are
omitted here; the review header, individual worker states and unresolved blockers
retain their existing meanings. No status, runtime or coordinator liveness is
inferred by the layout.

The inspector also displays explicit execution measurements from
`action: measurement`, with coordinator observations distinct from archived
host/tool-reported timestamps. Ready/dispatch/host/validation/archive/delivery
intervals remain unknown if required markers are missing or clocks conflict.
These timings do not change analytical stage status, completed runtime or worker
liveness. File handoffs are not proof of agent reading. Follow
[preparation and measurement controls](work-review-preparation.md).

Completed run timers stop at the final analytical stage; later trace writes do
not extend them. Retired unfinished attempts display **Superseded**, preserve
their original recorded status and stop accumulating stale-worker health.
Older retired attempts without a trustworthy end time show **Not recorded**.
See [runtime semantics and duration assessment](work-review-runtime-and-performance.md)
for the compatibility rules and measured quality-preserving opportunities.

Record economic challenge, payload preparation and final dry run separately using
the optional immutable activity `phase` in [work-review-preflight.md](work-review-preflight.md).
Each uses `stage: scenario_validation`; these are not new journal stages.
`workflow.phase_timings` distinguishes missing recordings from measured elapsed
invocation spans. It does not infer actual file reads, model time or critical-path
duration, and it cannot complete analytical gates.

Use the existing MCP **record_work_review_event** or `POST /api/review-runs/{run_id}/events`. Continue all existing stage/lease events and gates. Activity events supplement them; they cannot complete stages, satisfy analytical preflights, change ratings, authorize saving or certify an independent agent. Record the actual agent ID obtained from the host, never an invented or simulated worker. Use distinct invocation IDs for follow-ups, child agents and replacement attempts. Do not duplicate a stage's worker as another agent; record finer work only when it is a separate invocation/operation.

Read the journal's `revision`, then send:

```json
{
  "expected_revision": 12,
  "event_id": "challenge-start-1",
  "action": "activity",
  "activity": {
    "id": "economic-challenger-1",
    "label": "Economic challenge",
    "kind": "agent",
    "stage": "scenario_validation",
    "agent_id": "/root/actual-agent-id-from-host",
    "input_hash": "<actual 64-character SHA256>",
    "status": "running",
    "task": "Independently challenge the five annual financial models.",
    "depends_on": ["<scenario node ID returned by GET>"],
    "inputs": [{
      "node_id": "<source node ID returned by GET>",
      "artifacts": [{"path": "scenario_a_financials.json", "sha256": "<actual SHA256>", "bytes": 1234}]
    }]
  }
}
```

Replace every placeholder, byte size and ID with observed values. Source node IDs are returned under `workflow.nodes`; a legacy stage node ID includes its execution lease, so an old attempt cannot be mistaken for its replacement. All referenced files must already be published outputs of that source. `depends_on` is optional sequencing information and does not claim file transfer; a stage source must have a real recorded execution lease, not a pending placeholder. Stage association positions additional work before that stage's completion node; self-referential/cyclic associations are rejected.

Update only status, message and append-only output receipts using the same activity ID. Identity, task, input hash, dependencies and received files are immutable. Valid states: `pending`, `running`, `completed`, `failed`, `blocked`, `cancelled`; finished invocations are immutable. Use a new ID for targeted follow-up. Every event retains optimistic revision and exact event-ID replay protections. A stale/invalidated invocation is historical. Trace status reports recorded progress; it does not prove a host worker stopped.

Restoring an unfinished review marks current running invocations blocked. Activity updates and new handoffs remain blocked until the review's explicit restore reconciliation verifies artifacts and host-confirmed stopped workers. Completed checkpoints remain available, and exact replay of an already recorded event does not publish new progress or clear the restore flag. Handoff matching uses the file's path, SHA-256 and byte size; extra metadata in an existing stage receipt, such as its archive role, is preserved without changing the file identity.

Upload generated Markdown and reusable artifacts as soon as available. Record their verified receipts as `artifacts` while running, then mark the invocation completed after substantive checks. Archive-enabled runs reject mismatched receipts. Completion of a detailed activity never completes its parent stage. The coordinator must log coordinator operations and individual system checks the stage journal does not distinguish, including the independent economic challenge, structural validation, final dry run and readback follow-ups.

Archive acceptance automatically records a distinct system card after the real acceptance succeeds, including its published files. If tracing fails, acceptance remains successful and the receipt includes `workflow_trace_warning`; reconcile the trace without saving another valuation. Supplemental activity events remain available after journal completion for this post-save work. They never reopen a terminal review or change its result.

The graph reads once for its summary, refreshes active work only while the disclosure is open, pauses on navigation/background tabs, backs off on errors and stops on completed/cancelled work. Browser reads request only one matching run: `version_id=<saved ID>&limit=1&include_workflow=1` or `status=active&limit=1&include_workflow=1`. The list endpoint omits the duplicate workflow projection by default; individual-run GET still includes it. Filtering happens before limiting, so older producing runs remain discoverable. Opening or refreshing the graph never launches models, agents, IB calls or valuation saves.

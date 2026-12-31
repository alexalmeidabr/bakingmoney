# Work review execution baseline

The baseline is a read-only projection of an existing full review journal. The
optional capture commands below write ordinary v1 journal events. They preserve
the run's adopted policies, full inputs, independent work, attempts, objections,
originals, dry-run checks and local approval requirements. Timing coverage
does not determine any analytical decision. Never replay a company to fill a gap.

## Read and compare

Open **Scenario validation** in the Work Review graph and inspect **Review
baseline**. For the full comparison record, run the following against the local
server with the matching build. Use one read per run.

```powershell
.\venv\Scripts\python.exe -I -B .\tools\review_control.py baseline $RunId
```

The full journal exposes `workflow.execution_baseline` with format
`review_baseline_v1`. Compact status and the durable journal retain their
existing formats. Preserve the run ID, revision, review kind and mode when
comparing results. Keep receipts and role identities in their existing archives.

| Field | Interpretation |
| --- | --- |
| `setup_seconds`, `validation_to_readback_seconds` | Creation to the first main stage start, and validation finish to completed readback. The latter remains unknown on a read-only review. |
| `through_validation_seconds` | First recorded main stage start through completed scenario validation. Includes earlier attempts. Excludes setup activities, never-activated reservations and subsequent approval, save and readback. This is wall time, so pauses inside the window remain visible. |
| `covered_stage_seconds` | Union of the 15 main stage intervals through validation. Overlap counts once. Nested activities add no time to this total. |
| `outside_stage_seconds` | Remainder of that window. Missing, reversed, out-of-window or retired stage intervals leave coverage and gaps unknown. |
| `groups` | Research, verification, evidence preflight, blind reviews, lead and variable gate, scenarios and validation. Each group reports first start to last finish, union and first to last start. |
| `validation_phases` | Current attempts and separately timed completions per phase. Seconds cover the union of running intervals for measured completions inside validation. A block closes the interval until a recorded restart. A block alone cannot establish a start. The original graph retains failed, cancelled and superseded attempts. |
| `missing_phase_timings` | Labels without a timed completion. An accepted preview cannot supply a missing activity. |
| `primary_authors` | Counts across 11 current author stages. A host span requires two supervisor-bound receipts in clock order. The independent economic review is a separate validation activity. |
| `volume` | Recorded dependency references, bytes with multiplicity and distinct bytes by digest, declared outputs and complete bundle entries including companions. Counts use current main stages and validation activities. Incomplete runs report only recorded work. |
| `execution_seconds`, `excluded_seconds` | Existing whole-run server accounting, kept separate from the comparison window. |

Null means unknown. A measured zero is valid. Start spread and gaps cannot
establish queueing, capacity or wasted time. Bytes and elapsed intervals do
not measure reading, reasoning, tokens or subscription consumption.

## Record contemporaneous observations

Confirm the applicable preparation, measurement and supervision capabilities
and the existing run's pins first. For a fresh, authorized assignment append
`--measure` to the normal `review_control.py transfer` commands, or to the
existing read-only `subscription_controller.py launch` command. Use the same
private folder, original specification and role as usual. This option adds
server observations and journal revisions. It adds no model calls.

| Observation | Witness |
| --- | --- |
| `dependencies_ready` | Transfer confirmed the reserved contract after the checks on complete pinned dependencies. |
| `dispatch_requested` | The subscription controller flushed the turn request to the host. A reservation or activation alone supplies no time. |
| `output_written` | The fresh controller wrote the complete set of new contracted output files. Existing originals and reconciliation do not qualify. |
| `local_validated` | Transfer checked the structural handoff, identity and original files. Analytical acceptance remains separate. |
| `archive_verified` | Transfer verified file readback, checkpoint and the archived manifest. |
| `delivered` | The coordinator witnessed receipt by the intended consumer. Record explicitly, even when the archive is already verified. |

For a boundary seen directly by Work, use the existing measurement event
with `source=coordinator_observation` and no timestamp. The local equivalent
is `review_control.py observe $RunId --file observation.json`. Supply the exact
current node ID and a fresh event ID for each observation.

```json
{"run_id":"example","expected_revision":42,"event_id":"delivery-1","node_id":"stage:scenario_a:actual-lease","milestone":"delivered"}
```

Use the [supervised receipt rules](work-supervisor.md) for host starts and
finishes. Only archived original records with the matching source, invocation,
time and distinct host event IDs qualify. The coordinator helper cannot write
host timestamps. Tool times likewise require actual archived receipts.

## Time the three validation activities

While the current validation lease is running, start and complete each actual
activity separately using ordinary `activity` events. Use one activity ID per
invocation. The local `observe` command accepts the following alternate file
shape. Replace example values with the current lease, revision and identity.
Use `kind=coordinator` with real agent ID and input hash for coordinator work.
Use `system` only for an actual system operation.

```json
{"run_id":"example","expected_revision":91,"event_id":"dry-start-1","lease_id":"actual-lease","activity":{"id":"dry-1","stage":"scenario_validation","phase":"final_dry_run","label":"Validate complete request","kind":"system","status":"running"}}
```

| Phase | Start and completion boundaries |
| --- | --- |
| `payload_preparation` | Start before assembling the validation payload. Finish after checking the assembled inputs. |
| `economic_challenge` | Use the actual independent agent activity with its real identity, input hash, full contract and checkpoint. Complete it once with all verified originals. Never create a second timer for this agent. |
| `final_dry_run` | Start before the actual dry-run submission. Complete after inspecting the response and preserving required evidence. |

```json
{"run_id":"example","expected_revision":92,"event_id":"dry-finish-1","lease_id":"actual-lease","activity":{"id":"dry-1","status":"completed"}}
```

Retain required artifacts on completion. Use the normal blocker, failure and
recovery procedures for interrupted work. Inspect missing phase timings before
closing validation. Leave missed observations unknown. Never manufacture a
completion, substitute an activity for a stage gate or repeat a submission.

Serialize writes using current revisions. Before checkpointing, the helper
can make up to two read-only checks after a lost observation reply. It advances
only over its own exact event on the same lease. If the revision is unchanged,
the observation can remain missing. If the journal is unavailable or another
writer intervenes, reconcile before continuing. Never resend an uncertain
assignment. The normal progress and heartbeat requirements still apply.

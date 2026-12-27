# Work review runtime fixes and duration assessment

## Runtime semantics

An open journal is an administrative lifecycle record; it does not prove that
analytical execution has started. Full GET, list (including summary) and compact
event/status responses additionally expose `execution_status`,
`execution_started_at` and `execution_elapsed_seconds`. When no execution is
recorded, the UI shows **Prepared — awaiting start** and **Execution runtime:
Not started**, even if a completed administrative preparation/intake activity is
visible. Existing lifecycle `status` and creation-based `elapsed_seconds` keep
their meanings for compatibility; neither is used as the new execution clock.

Execution starts at the earliest recorded stage start/committed activation,
agent activity start, stage-bound activity start, or activity explicitly recorded
as running (including coordinator research). An activity retains that start after
completion. A waiting reservation and a standalone completed administrative
intake/preparation observation do not start it.
An existing formally approved never-activation disposition excludes its exact
historical lease from this clock while retaining the original timestamp and
execution accounting. This projection grants no stop approval or counter refund.
This is journal elapsed execution time, including subsequent coordination and
waiting, not host CPU/model time or proof that a dispatch reached its host.
Recorded host milestones and unknown host/queue/read durations remain separate.
Missing or inconsistent historical start timestamps produce **Not recorded**;
creation time is never substituted. Original starts retained in attempt history
survive retry/invalidation, and a distinct replacement starts with its own
pending execution clock.

Activity start evidence comes from its first explicit running event in journal
order. The activity recorder also assigns `started_at` on direct completion or
cancellation; those synthetic timestamps do not prove execution. A never-running
pending/cancelled activity leaves the review prepared, while completed-only
analytical records retain unknown start/runtime values. No original field changes.

For closed journals, immutable event revisions determine which activity updates
preceded closure. Later archive/checker updates cannot start or alter closed
execution, even when wall-clock timestamps move backwards. A recorded original
start after the terminal timestamp remains visible with an unknown duration;
it is never discarded as late work or converted to zero. Missing imported
activity-origin events remain readable with unknown execution timing.

These are read-only projections of existing records. No schema migration,
historical timestamp rewrite, source-pin change, worker dispatch or acceptance
transfer is performed. Separate challenge intake remains in its original journal
and archive; observing a prepared replacement does not incorporate or start it.

Completed journals stop elapsed time at their final stage: `scenario_validation`
for read-only runs and `readback` for saves. Cancellation records its own journal
end time. Later archive/trace writes do not extend that interval. Old completed
journals use the already recorded final-stage finish; an old closed journal with
no trustworthy end timestamp reports an unknown duration rather than using the
latest trace update as a fabricated end.

Retry/invalidation records `retired_at` on prior stage attempts and dependent
activities. Their graph durations stop at completion or retirement. Unfinished
historical nodes display **Superseded**, with the original `recorded_status`
preserved. Retirement is a journal event, not certification that an external
worker completed or was cancelled. Old retired nodes lacking an end timestamp
show **Not recorded** and do not accumulate warning/blocked health.

Multi-run assumptions now contain a labeled narrative for every retained run.
They describe differing author paths, not a fictional aggregate operating model.
Excluded originals remain in pass provenance. Single-run narratives, numeric
aggregation, probability selection, outlier filtering and historical saved text
retain their existing meanings. The change applies to newly calculated results;
exact saved-request replay continues returning the original stored result.

## What the pilot measured

The 22 December 2026 read-only full-review pilot took **79.30 minutes** from
journal creation to final validation. These nonoverlapping intervals include
coordination, transport, archive waiting and actual analytical work:

| Interval | Minutes | Interpretation |
| --- | ---: | --- |
| Journal creation to final evidence preflight | 34.77 | Includes source-status reconciliation, candidate repairs and early reviews that exposed omissions |
| Final evidence preflight to variable preflight | 9.56 | Targeted reassessment, lead adjudication, frozen variable set |
| Variable preflight to last scenario archived | 19.39 | Five actual authors scheduled in two batches, plus handoffs |
| Last scenario archived to final validation | 15.58 | Final assembly, exact context, independent economic challenge, final dry run |

The economic-challenge invocation was **11.69 minutes**. Recorded payload
preparation was **2.13 minutes**, with an explicitly unmeasured initial interval
after a rejected recording attempt. The final submission/inspection phase was
**52.86 seconds**; its actual API round trip was **2.017 seconds**. The API call
was about **0.04%** of tracked wall time. These are not CPU/model times or a
controlled comparison with the previous architecture. No token, cost or file-read
telemetry was collected. Summed parallel stage durations are not elapsed time.

## Improvements that preserve analytical quality

1. **Prevent avoidable input revisions first.** Prepare the dated source inventory
   and confirm availability before freezing its metadata. Use the existing
   startup/candidate checks with the exact canonical hash helpers. Complete the
   omission coverage and source-backed opening-balance reconciliation before
   scoring/scenarios: current versus noncurrent tax claims, refundable deposits,
   compensation, recurring ecosystem/service costs, capital creditors and share
   count assumptions. The pilot required multiple candidate generations and
   targeted reviewer follow-ups when these inputs were incomplete. This is a
   preparation improvement, not permission to skip independent source reopening.
2. **Standardize mechanical assembly.** A follow-up file-based preparation helper
   can derive manifests, exact workflow node IDs, portable names, unit mappings,
   run/model hashes and local numeric diagnostics from the original files. It
   should report incomplete records before dispatch and preserve each original
   generation. Do not recreate large JSON packets in chat or infer handoff IDs.
   Structural checks cannot verify source semantics or replace the final server
   gates. Separating immutable document identity from dated availability checks
   could reduce metadata-only invalidation, but needs a separately tested
   provenance-contract change; silently editing frozen inventories is unsafe.
3. **Overlap mechanical work with completed authors.** Validate identities and
   upload each finished author's original artifacts while other authors continue.
   Assemble the manifest incrementally. This was partly used in the pilot and
   should become a standard helper rather than repeated ad hoc commands. Obtain
   final context only after the actual retained aggregate is known; run the final
   independent challenge on those exact complete inputs. Precompute tables for
   the challenger without treating arithmetic as an economic endorsement.
4. **Consider additional host agent capacity.** Four available host slots included
   the coordinator, allowing only three authors at once. The original author
   stage span was **18.64 minutes**, versus **10.50 minutes** for the longest
   individual recorded author span. Extra slots could avoid the second batch.
   The difference is an illustrative scheduling opportunity, not a promised
   saving: spans include handoff/archive time, and added concurrency may change
   latency. Application HTTP threads and the serialized in-app AI worker do not
   control this external Work-host limit. Keep all five actual authors with
   identical frozen inputs and no peer-output access.
5. **Measure transport before adding infrastructure.** Record local preparation,
   serialization, upload and API round trips separately from reviewer spans. A
   future batch-upload transport may reduce many small round trips, but must keep
   independent filenames, per-file digest/byte receipts, idempotency and partial
   failure reconciliation. Publish a stage only after its required files are
   verified. The current pilot does not justify changing SQLite, removing numeric
   validation or shortening analytical reasoning to optimize a two-second call.

Start with input preparation and repeatable mechanical tooling. No measured
end-to-end speedup is claimed by this PR; its implemented changes correct trace
and narrative accuracy. The duration recommendations above are follow-up work,
not features silently enabled in the application or new Project Source rules.

## Acceptance criteria for a duration experiment

Compare several full reviews at equivalent scope and evidence freshness. Record
the same boundaries before/after, including rework and coordinator time. Retain
three independent evidence roles, three blind variable reviewers, one lead-set
of variables, five actual scenario authors and the independent final economic
challenge. Keep source reopening, material finding dispositions, funded annual
models, downside/delay sensitivities, outlier scrutiny, exact context binding,
final dry run and authorized-save/readback protections.

A faster run is acceptable only if material source/model coverage, completeness,
independent review, unresolved-finding gates and archive integrity are maintained.
Use the same model/reasoning configuration; do not obtain a speed result by
reducing review depth, sharing peer drafts, hiding uncertainty or simulating
independent agents. Reuse unchanged *verified* artifacts only with their exact
input pins and continued-validity checks; new primary evidence still requires
affected research and review. Report outcome variability and limits rather than
promising a fixed target from one pilot.

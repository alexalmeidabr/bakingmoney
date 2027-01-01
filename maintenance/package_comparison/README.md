# Phase 2C.3 offline package comparison

Use a clean checkout with the pinned document bytes and Python 3.12. No service,
database, customer data, worker, trading connection, credentials or paid API
is needed. No runtime code imports this directory.

```sh
python -B -X utf8 -S -m unittest -q test_package_comparison
python -B -X utf8 -S -m maintenance.package_comparison.run --retain
python -B -X utf8 -S -m maintenance.package_comparison.run --verify PATH_PRINTED_ON_STDERR
```

The second command creates a new private temporary directory and prints a
summary. Keep the directory, including incomplete files on failure. Without
`--retain` the files are temporary. Use a short temporary root on Windows.
A different reviewer should run the third command in a clean process on a
separate copy, compare its report digest with the original, inspect decisions
and reproduce from the fixtures. Use only a trusted, stationary local copy.
Verification opens fixed paths within that directory. It never writes to the
supplied directory. It independently checks both decisions, rejections,
bindings, limitations, deterministic byte counts and coverage. Nonnegative
local timings are checked for shape only. Compare the digest through a
separate trusted channel to detect alterations to those observations.

## What is compared

The reference is the tree merged in #197, reader 194. The active service is
unchanged. The reference fixture generator verifies the #196 seed files, then
expands the *fictional* request with a complete structural candidate, both
discovery records, history companions, two cited captures, a bound verdict,
an annual Base, three blind reviews of six variables, a lead decision and a
separate checked preflight. It rebinds the five models, including the excluded
fifth, actual fixture context, notes and challenge after expansion. These are
test records. Identity flags, proposed approval and budget examples are inert.
They cannot attest to a real person's independence, reading, or judgment.
The financial model keeps the capital bridge. The paired controller's generic
cash companion is a separate arithmetic example only.

The expanded request also passes the evidence and full review provenance
validators. Check the lead identity across the fresh decision and challenge,
distinct challenger, submitted raw author bytes, current verifier binding,
score-blind reviewer packet and exact freeze in addition to the economic
identity checks. The admin directory retains the full evidence preflight and
the fictional verifier state. Recreate its binding from the research cutoff,
role input, isolation declaration, source captures and startup pins as
applicable. Fresh dispatch uses the closed neutral receipt. Preserve the plan
separately. Recalculate both preflight responses and verify that the
challenger's separate frozen input matches all five scenario assignments.
Targeted edit cases also bind a fictional decision ID, the baseline,
reconciliation, exact changes and frozen bytes. The two early-exit probes
distinguish covered intake from a supplement requiring substantive text.
These probes use static records. No journal, witness, reservation or
execution is implied.
The ten v2 scenario draft checks warn that the closed assignment has no
inline source manifest. Preserve those warnings per role in private custody.
Check the manifest separately during economic validation, without adding a
field to the frozen inputs or asserting that a human read the source.

* `spec.py` fixes the original destinations, expected responses and six
  ordered manifest digests before B is built. Changes require independent
  review of the affected records. The runner has no option to update pins.
* `A` contains all prior inputs plus both ready-made economic files.
  `B` retains the same inputs and constructs the two files only from the
  assignment, request and response. The challenger input is the original
  wrapper or fresh object, as appropriate. All other originals are retained.
  Both preparations use the existing dispatch and handoff readers. No dispatch
  is sent. Each role directory is an offline file preparation workspace.
* `admin`, `private` and each `-support` directory hold separate custody
  records, private structural checks and supporting originals. No additional
  authority to deliver files follows. The comparison inventory records every
  occurrence, its order, digest, length, parent plan or case, audience and
  purpose. Per-role plans bind the original inputs. Support records retain
  their own bytes and declared source dependencies. The challenger gets all
  five sets of originals, models and notes for inspection.
* `inspection` contains B's blank guides alone. Check the original #197
  template against its approved sentinels. Only the two capture receipts
  are then bound to these fixtures. Check every source locator against the
  inspected bytes. Nothing is added to worker inputs, signed records, approved
  plans, operational receipts, archives or the Project. Two external text
  sources remain held by the Git-only index. They are never fabricated.
* `A-copy` and `B-copy` are separately opened copies. Recompute file bytes,
  ordered pins, closed plan, role input, candidate readiness, handoff,
  assembly and economic bindings. A final inventory pass detects changes
  after preparation. A failed candidate cannot replace A. Only two independently
  rechecked A copies qualify for fallback. Shared or reference damage holds
  both. If the final batch check fails, reopen every A and B pair before
  distinguishing candidate-only drift. Independent replay of an already
  issued report rejects any later drift. No automatic retry or state change
  is possible.

## Reading the result

`report.json` holds all manifests, expected and actual decisions and reasons.
Follow each probe's source case to the two complete inventories. File probes
use separate disposable retrievals of the excluded role and its support
records. The original three-file handoff stays intact. The separately
recomputed supplementary handoff records each additional file. Untrusted
paths are checked as plan values, never created. The 501-item list is a
receipt-only boundary test. Hard-link checks use a native link in the
disposable directory when permitted. The reader checks both names and
their actual bytes only after confirming a closed, regular two-link pair.
Copies for independent replay must preserve native hard links. A permission denial is preserved as
`link-denied.txt` and `synthetic-stat`, with a deliberate two-link stat
passed through the metadata guard. That outcome leaves native link testing
open. The final pass replays every probe before reporting a match. Never
interpret a missing archive receipt as a successful read.

The revised preflight and identity records change all six pinned inventories.
Replay old batches with the original code revision. Keep their results
separate from the corrected comparisons.

Gate probes exercise real screening, lineage, financial identity and
challenge validators plus conservative, synthetic custody rules. They
are comparisons of static eligibility or holds, outside any journal.
No timing or host event is manufactured. All outcomes must agree with the
predeclared expectation. Even identical unsafe answers fail. Deliberate
negative cases stay in the report. A fallback or hold caused by unexpected
damage fails the run. A matching run is evidence of mechanical parity in
these cases only. It does not approve any review, release or change of route.

Byte counts are per case, including all retained copies in that side's
input inventory. Repeated bytes count each occurrence after the first
byte-identical supplied item within a case. Do not subtract these from
the required inventory. Count locally reconstructed economic files, guide
files and mechanical receipts separately. The second retrieval and adverse
probes are outside the supplied byte counts. Local preparation includes
writing, generating any new files and building dispatch and handoff receipts.
Verification includes copying and reopening both trees. Fixture generation,
the one-time guide index, final inventory and probe costs are separate.
Operator interventions count only manual actions during a successful
unattended invocation. Report failures and any interventions outside that
invocation separately. No host duration, billing, token, reading, quality
or end-to-end benefit can be inferred.

A merge, adoption, deployment, experiment, final Phase 2C acceptance and
Phase 2D each remain separate decisions. Reverting this change removes
only the offline comparison and its tests.

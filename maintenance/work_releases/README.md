# Work release continuity · Phase 2B.4

This directory contains test evidence for the compatibility reader. Keep it
outside Project Sources, dispatch inputs and review archives. The deployed #193 reader
uses the unchanged #189 documents captured at #192. See the [release record](phase-2b4.md)
for the proposed coordinated transition. The intermediate document commit
is an immutable source reference only. Never deploy it alone.

## Scope of the inventory

The [catalog](../../review_release_catalog.json) uses immutable Git commits.
Each row holds the Git hashes and only the Windows overrides for that same
commit. The length table indexes exact bytes by SHA-256. The accompanying
`originals.tar.xz` has one member per digest, with no executable content.
It is an offline reference. Runtime code reads the pinned catalog and verifies
the run's own files. It has no path to load a substitute from the collection.

| First-parent snapshots | Purpose |
| --- | --- |
| #102, #107, #113, #117, #121 | Inventory of earlier canonical and supporting files and checkout rules. No dispatch compatibility inferred. |
| #124 | First preparation and handoff cohort in this reader. |
| #140, #145, #149 | Continuation, evidence correction and economic extension. |
| #152, #159, #184 | Supervised journals, verifier dispatch and validation reconciliation. |
| #186 | Targeted review and revised canonical and supporting documents. |
| #189, #192 | Fresh review and the verified baseline for the #193 reader. |
| #194 | New methods and role contracts, with LF for all six new policy inputs. |

The 16 snapshots cover the ten canonical paths, three role contracts and
six explicitly adopted policy files as they became available. A matching
set identifies possible releases. It cannot determine a unique deployment
date, prove reading or supply a missing adoption. Generic historical cutoffs
come from the original archive. Compare an independently known cutoff
exactly. Routed work must also match its journal cutoff. Additional contextual
pins remain opaque and unchanged.

| Exact adopted policy | Git and #194 Windows bytes | Earlier Windows bytes |
| --- | ---: | ---: |
| review-continuation.md | 8,872 | 9,011 |
| economic-review-v2.md | 14,597 | 14,861 |

Use one coherent release for both policies and the original methods. Each adoption retains its own
exact receipt, request fingerprint and original event. The economic extension
also requires the original manifest and revalidation plan. Only the three role
contracts use the existing supporting digest rule. Legacy journals without
that separate map require an unambiguous original map from all ten pins.
All archived dependencies keep their exact sizes, hashes and paths.

## Verification

Run the following from the repository root with the project interpreter.

```sh
python -B -m unittest test_review_releases test_work_review_preflight test_review_handoffs
python -B -m maintenance.work_reference.build
python -B -m unittest test_work_reference
```

With the full Git history available, run `python -B -m maintenance.work_releases.build`
in a disposable clean checkout to reproduce the collection. Inspect the diff.
The builder uses a temporary index and checkout per commit. It never refreshes
the approved reader digest. Compare member names, lengths and exact content if
compression changes between platforms.

The [passage comparison](../work_reference/changes.tsv) and [source list](../work_reference/sources.tsv)
describe the changes from #193. Check both with the full-history transition
command. All 99 duties retain their scope, owner and acceptance checks.
Use the normal Git merge commit so the document anchor remains reachable
from the released history.

A new declaration of canonical methods must match the installed release, including
an unsupervised request or replacement. Exact replays stay on the original journal.
The transfer command checks the live response before writing new dependencies.
An older supervised transfer needs both its own verified release and a compatible
live reader. A saved handoff can be inspected without permission to dispatch.
Recovery and correction claims require intact adoption records. A late host
acknowledgement can still be recorded during a hold.

## Inspect earlier unsupervised reviews

Run `python -B -m maintenance.work_releases.inspect_history --help` from the
repository root. This command checks historical file identity only. It opens
an existing operations journal read-only and never extracts archive members.
Supply the exact run ID and revision. Select reports by their registered
filenames. With no reports it checks only the original document set and
journal identity, including adoption history. For example, in PowerShell

```powershell
python -B -m maintenance.work_releases.inspect_history `
  --journal $operationsPath --archive $evaluationsPath `
  --run-id $runId --revision $revision --report $dispatchName `
  --bundle $zipName $zipSha256 $zipByteCount
```

Omit `--bundle` for direct originals. For a checkpoint, supply one audit ZIP
whose exact receipt occurs in the journal, an original activity or completion
event and the managed manifest. The command checks event fingerprints and
compares the journal and manifest again after reading the selected reports.
Inspect independent copies separately. The ten methods and three guides must
form a complete set directly or in one checkpoint. Identical direct copies
are allowed. A flat journal dependency must remain registered and intact.
Members need exact root names,
sizes and SHA-256 values. The reader rejects duplicate or unsafe paths, links,
conflicting originals and unrecognized layouts. It never searches by basename
or digest. Limits are 16 MiB per file, 2,048 members or inputs, 64 MiB total
expanded ZIP data and 128 MiB of inputs per report.

This profile covers read-only journals without supervision or an adopted
workflow route. Methods and adopted policies must agree with one catalog
snapshot from #124 through #184. The three guides must match the Git bytes
at #117, including the earlier preflight. Every selected dispatch must still
declare challenge reviews, company history, preparation and measurements.
Each report retains its actual feature list and startup receipt. The only
directory mapping allowed is the complete ten-file `adopted_sources/` layout
to directly registered canonical names in the same archive.

Repeat `--report` for other records. A matched report requires every input,
the separately pinned original plan and the complete regenerated receipt.
An input match with a missing plan stays on hold. Unverified context pins,
agent reading, author identity, host state, output acceptance, economic
findings and approvals remain separate. This cannot start or resume work,
change any execution budget, authorize delivery or enable a save.

| Exit | Meaning |
| --- | --- |
| 0 | The selected inspection passed. Unselected records remain unverified. |
| 1 | At least one selected report is on hold. Check its unresolved receipts. |
| 2 | The journal, archive, document set or command arguments require attention. |

## Rollback rehearsal

1. Preserve the earlier and current checkouts, original database, archive,
   exact documents and discovery responses. Work on disposable copies only.
2. Run the compatibility tests in separate LF and Windows checkouts. Compare
   original pins, cutoff, manifest and event, counters, holds and save intent.
   Confirm that a known old handoff can be inspected and cannot serve as new
   startup. Attempt an eligible synthetic assignment only through the usual
   supervisor gates. Test missing and damaged originals, mixed sets, unsupported
   versions, stale features and a reader limited to an earlier release.
3. Before any real rollback, verify every admitted set with the proposed
   reader and matching sources. A successful old startup alone is insufficient.
   Pause affected work if any admitted journal requires the newer reader.
   Retain that reader and correct forward. Never revert a database, remove an
   archive, recreate an adoption, refund an execution or transfer an approval.

Run `python -B -m maintenance.work_releases.rehearse` in a clean,
full-history candidate checkout. Deployment and Project publication require
separate approval. No automatic execution or company replay follows.

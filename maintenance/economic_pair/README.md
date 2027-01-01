# Phase 2C.1 · Offline economic file comparison

From the repository root, use the normal Python environment.

```sh
python -B -m maintenance.economic_pair.compare
python -B -m maintenance.economic_pair.compare --retain
python -B -m unittest -v test_economic_pair
```

Use either of the first two commands for the JSON report. They exit successfully
only if all six examples match on both attempts. Use `--retain` to preserve the
report, both reference copies, candidate files and independent readbacks in a
new temporary directory for inspection, including any incomplete evidence on
failure. The command prints the directory to stderr. Without that option the
synthetic files are discarded on exit. The third command runs regression checks,
including deliberately invalid cases. No command needs a service,
database, credentials, historical records or an analyst. There is no input
path argument, dispatch, submission, save, change to startup or Project update.
All generated files live under private temporary directories.

## Fixed scope

The wrapper and fresh routes each cover operating v1, financial v1 and
explicitly opted-in operating v2. Each case has a fictional TEST company,
an agreed cutoff, six drivers, five complete three-path economic models
and an independently specified aggregate. The four retained runs have
identical outcomes. The excluded fifth run remains in the context. Operating
v1 also includes a funded stress on that run. V2 holds a separate asset
and carries the synthetic policy and adoption bindings.

These are economic input fixtures. Other workflow fields only supply the
dependencies needed by this comparison. The examples cannot certify a
complete dispatch package, an actual adoption event or a financial conclusion.

## Two paths

A. `reference.py` builds the original economic objects with the existing
synthetic model helper and validates them with the current model contract.
The fresh reference uses `fresh_validation.audit_input`. The wrapper follows
the existing private checker. The tests pass both forms through that checker.
`baseline.json` freezes exact names, lengths and SHA-256 digests of all
three parents and both expected files for each example. The comparison
cannot refresh these pins. Investigate any drift before considering a
separate reviewed baseline change.

B. The candidate receives only the verified bytes of `assignment.json`,
`request.json` and `response.json`. Its input has no completed challenge,
prior context or fresh material. It appends the returned context verbatim
to the ordered economic object to create `economic-before.json`.
For `challenge-work.json` the wrapper orders the economic review before
the complete source manifest. The fresh form appends the ordered six
fields in `FRESH_FIELDS` and the manifest as `fresh_material`.
The fresh form binds the whole audit input. The wrapper binds the
review for challenge and the whole wrapper for the private input.
These filenames are local comparison labels. They introduce no new
required attachments for a fresh review.

All nested fields and lists keep their supplied order, including unreferenced
source entries. The fixed serializer uses Python JSON numbers, UTF-8 without
BOM, unescaped Unicode, two spaces of indentation, one space after each
colon, LF and one final newline. Duplicate fields and nonfinite numbers
are invalid. There is no attempt to infer a missing order or recover an
alternate numeric spelling from parsed data. Even if canonical hashes
coincide, any raw change fails.

## Reading the result

- **match** requires two builds in separate directories. Each pair is
  closed, reopened, checked, copied to a separate location and read
  independently against the reference bytes, ordered types and receipts.
  Both candidates and readbacks are checked again after the second write.
  With `--retain`, recheck all successful cases and the reference copies
  for any fallback after the last case, before issuing the batch result.
- **fallback** rejects a candidate-only difference or interrupted write.
  Both copies of all five original records must pass reinspection. The report describes
  eligibility only. It never switches an active operation to another path.
- **hold** blocks both paths on a reference fault or loss of shared integrity.
  A change to the shared manifest across cases holds the whole batch.
  Never repair originals or retry an uncertain assignment.

The report lists each completed independent copy, both input bindings,
reference verification, and the parent and pair sizes. Use the final status
even when a prior attempt passed. Differences identify the rejected digest,
first changed byte (zero based) and, when available, the ordered field path.
The retained report is created exclusively and read back before success.
Local elapsed time includes preparation and verification of both attempts,
excluding the final batch check. It measures no host, model or reading time.
File sizes cannot establish savings. Retain the report for the decision.
Reverting this PR removes only offline files and tests.

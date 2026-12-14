# Historical date-only cutoff implementation plan

**Goal:** Preserve real date-only cutoff precision for historical archive imports.

**Architecture:** Validate the cutoff shape in EvaluationArchive.create without changing its input or the stored value. The existing HTTP and backup adapters use the same manifest. Render the date-only marker in the archive UI.

**Tech stack:** Python standard library, existing HTTP adapter, JavaScript and Node tests.

**Spec:** docs/superpowers/specs/2026-12-14-historical-date-only-cutoff.md

- [x] Add failing archive, HTTP and UI tests for explicit historical dates, malformed dates, date-only live rejection, unsupported implicit flags, and unchanged pins on replay.
- [x] Implement date-only validation and the precision marker. Do not change timestamps or acceptance logic.
- [x] Expose the recorded precision in Evaluation files and update archive documentation.
- [x] Verify the archive suites, actual SHOP artifact bytes in an isolated historical import/export/restore fixture, and available repository regression suites.

Verification: 26 focused Python archive tests and all 267 JavaScript tests passed.
A disposable SHOP fixture used the actual recovered report, audit and checkpoint;
all three digests matched after export and restore. The full Python regression run
had one existing earnings-review navigation assertion failure, reproduced on the
unmodified base commit. No live app, database, or valuation was changed.

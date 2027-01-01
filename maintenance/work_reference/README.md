# Offline Work references · Phase 2B.4

The [bridge catalog](catalog.md) answers which operations the bridge exposes.
The [duty index](index.md) points reviewers to the owner, applicable contract,
evidence, stop conditions, and acceptance check for each responsibility.
Both are engineering review material. Keep them out of Project Sources,
dispatch plans and review archives. No change to a methodology or permission
takes effect here.

## Reproduce the checks

From the repository root with Python 3.12 or the project interpreter, run

```sh
python -B -m maintenance.work_reference.build
python -B -m unittest test_work_reference
```

The first command checks the derived passages in all ten complete files and
compares both views byte for byte. `--write` replaces
only the two Markdown views here. It cannot update the review baseline.
No application process, database, network, model, broker or Git history is needed.
The tests substitute a mock at the HTTP connection for every named route.
The tests also rebuild under two hash seeds with socket, database and
subprocess access blocked inside each builder.

## Bridge safety

Keep the [MCP guide](../../docs/BakingMoney_MCP_Documentation.md) alongside
the catalog. Its route notes, validation, examples, body and transport limits,
refresh procedure and write cautions remain in sections 3–8. Examples confer
no permission. The reviewed count and delimited tables follow the registry. Preserve the
dated verification story as historical evidence. Check discovery before use.

The generic tool can change or delete data. It checks the method, exact path
and allowed query keys. The free-form query schema grants no extra keys.
Each handler decides which keys apply. Never use generic access to bypass
a missing permission. Confirm write scope, especially deletes, configuration
changes, restores and exports. Keep backup secrets excluded. A GET request
with refresh can contact a provider. The builder never rewrites these notes.

## How to inspect an obligation

1. Locate a source key in [baseline.tsv](baseline.tsv). It records the reviewed
   Git bytes and, where different, the observed Windows bytes. Compare the
   actual file without converting line endings.
2. Find the inclusive source line in [coverage.tsv](coverage.tsv). Each part
   of the source belongs to one contiguous range, including examples, tables,
   code, dated sections and exceptions. Mixed ranges point to several duties.
   Read the surrounding section and check its prior location in
   [changes.tsv](changes.tsv). The index cannot substitute for either source.
3. Inspect the corresponding D numbers in the index or [duties.tsv](duties.tsv).
   Each has one owner location, a role, readers, trigger, route, version,
   evidence, stop condition, control to inspect and acceptance criterion.
   Reverse references show all the retained locations. Inspect the entire
   source span when assigning qualifications to individual duties.
4. Verify the control and challenge the judgment separately. A function can
   check a declared identity without establishing research quality or actual
   isolation. An example in the guide grants no authority to run it.

The inventory covers the ten canonical files, nine recurring supporting
documents and fourteen surrounding references reviewed in December. It also
covers AGENTS.md, the supplied Project text, the News Monitoring pilot text,
fresh and targeted policies, validation reconciliation, observability, news,
workflow presentation, operator setup, HTTP concurrency, the bridge and the
five CLI helpers. D57 includes all six redirected JSON output sites.
D01–D57 retain the proposal's identifiers. D58–D99 split out additional
obligations and exceptions. Current means active in the specified scope.
Conditional requires the named trigger. Historical retains original meaning.
Operator-only identifies the accountable operator. None reduces mandatory reading.

## Resolve the scope before using a reference

| Question | Where to check | Boundary to preserve |
| --- | --- | --- |
| What authorizes work? | D01–D04, D75, D83 | User authority sets scope. Check current server support independently. The original journal and exact archive govern existing work. Hold conflicts without replacing the original. |
| Which economic version? | D34–D38, D58 | The five-year scoring rubric and workflow policy do not select an economic version. The dated v1 notices in all ten files describe the default. Check the supported and selected version, adoption and marker. Only explicit operating v2 adoption adds the asset bridge. For fresh work this precedes discovery. Financial models retain v1. The pre-rollout exception needs original server proof. |
| Does preflight authorize a freeze? | D08, D09, D29–D32, D65 | Keep the earlier 7 December pilot ordering in its historical scope. A private draft check or stored draft cannot replace three complete formal reviews and adjudication. Work Operations places formal preflight of that exact set after the lead. Hold a failure. |
| Whose variables? | D10, D11, D31, D32, D42, D67, D99 | Apply the fresh override through the sealed audit. Only administration then maps historical lineage. The older score-blind packet and saved-list examples describe their own route. A new issuer has no predecessor. |
| Does a challenge trigger scenarios? | D12–D18, D68, D82, D92 | The targeted amendment to News Monitoring sections 2–5 retains coverage, notification and independence. The extra trigger for a Core evidence change affecting a modeled assumption belongs to older records. Use the verified final comparison for new cases. Intake alone cannot open A–E. |
| What happens after uncertain delivery? | D43, D45–D49, D51 | Read the journal and reconcile the original identity first. Repeating an identical reconciliation event is idempotent. Never redispatch an uncertain assignment or rerun completed analysis. |
| Which Base is valid? | D01, D02, D17, D51 | Reconcile selected and latest versions. Keep supervised admission strict. The scenario API’s older-Base option for a new version uses a separate latest-version precondition. Do not infer permission from API support. |
| How many authors? | D33, D66, D85 | General API cardinality and a historical availability exception cannot reduce the required supervised group. Preserve all originals including excluded cases. |
| Can a correction grant another attempt? | D25, D45, D69, D89, D95 | A private check, factual correction and a separately adopted material amendment have different limits. Preserve pending host acknowledgements, original counters and linked objections. |
| Which settings or counts apply? | D05, D55, D56, D62, D74, D76, D96 | Keep historical calibration and verification claims dated. Use actual settings and discovery. Check concurrent resource admission against the HTTP concurrency guide, including where an older operations note described a single-threaded listener. |
| Does local preparation ensure archive acceptance? | D06, D44, D90, D98 | The helper allows some longer names. The managed archive enforces its own 120-character limit, naming rules, ownership and independent byte checks. |

## Baseline and review boundary

The document snapshot is `80acd87e8e59feea74f05083665a00563bcf0a18`.
Retain this ancestor in Git. Its document and control links are reference
points only. Install the complete approved release. The guide now includes
the 38 previously undocumented named routes and 13 missing query keys.
Exactly one generic tool remains separate. Discovery and mock routing
cannot establish handler behavior, permission or deployment.

With Git history present, compare [sources.tsv](sources.tsv) and the two
directions of the passage map with `python -B -m maintenance.work_reference.transition`.
Every line outside those edits must still match in order. Changed passages
use inclusive ranges and retain the original duties. Unchanged external
text still requires the separate checks below. See the [release record](../work_releases/phase-2b4.md)
for the scope of each change and outstanding decisions.

The first two paragraphs of the effective economic contract in
[economic review](../../docs/economic-review.md) supply the ten standalone
notices. The bridge registry supplies the machine-generated catalog.
Run `python -B -m maintenance.work_reference.excerpts` for the read-only check.
Use its `--write` only in a disposable candidate, then inspect the entire diff,
rebuild the inventory and renew independent review for changed guides.

[reviewed.tsv](reviewed.tsv) records the current mapping for change detection.
It is an engineering comparison, never a human approval or a run pin. It binds
the source inventory, pinned revision, canonical file set, exact role assignments
and each duty’s fields, resolved version, locations and referenced Python block.
A mismatch requires investigation. Compare both
directions, first from each original to its retained locations, then from every
index claim to its authority. Record any changes to scope, roles, triggers,
evidence, budgets, exceptions or stops. Preserve the earlier baseline in Git.
Only after explicit review of intended differences should maintainers update
the affected comparison rows using `inventory.review_hashes` and rebuild.
The independent Work reader checked the candidate against the originals.
Keep human release approval separate.

The two `@` entries represent extracted text outside Git. Their fingerprints
cover UTF-8 text with LF between lines and no trailing newline. The Project
text runs from COMPANY REVIEWS through the final Phase 2A paragraph. The
18 December 2026 pilot runs from the title through the final acceptance note.
Pass independent copies of these exact **text snapshots** via `--project PATH`
and `--pilot PATH` to check them. The default check identifies them as
unchecked. Never infer attached file identity from an extracted text match.
The release owner must verify the actual attachments, including the pilot,
before analytical use.

The [compatibility reader](../work_releases/README.md) retains the earlier
Windows policy bytes for their original cohorts. Both policies use LF for
new admissions in this candidate. Keep startup and release checks separate
from coverage verification.

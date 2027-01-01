# Stored key-variable shadow drafts

A stored draft is separate from bounded private author feedback. Neither supplies formal reviews, adjudication, preflight or approval. Keep the records and their own limits separate. The migration and preview descriptions below document the original draft release. Use the recorded rubric on saved versions and verify live settings.

These HTTP/MCP endpoints store **only** separate review packets. They do
not write `analysis_version_key_variables`, `analysis_key_variable_edits`,
scenarios, rating inputs, or allocation inputs. The company-details page
continues to show the saved legacy analysis. The current five-year scoring
rubric and additive calculation remain preview-only.

## API

For symbol `XYZ`:

| Action | Path | Result |
| --- | --- | --- |
| Create | `POST /api/analysis/XYZ/key-variables/review-drafts` | New revision 1 for the latest saved Base version; returns 201. |
| List | `GET /api/analysis/XYZ/key-variables/review-drafts` | Metadata for all revisions, newest first. |
| Read | `GET /api/analysis/XYZ/key-variables/review-drafts/{draft_id}` | Full stored packet and its original preflight result. |
| Revise | `PUT /api/analysis/XYZ/key-variables/review-drafts/{draft_id}` | Appends a revision and returns its new ID. Send `expected_revision` with the full new packet. |

Send the same complete, tagged packet used for
`POST /api/analysis/XYZ/key-variables/preflight`. See
[preflight packet schema](key_variable_preflight.md). The packet must
refer to the latest saved `base_version_id` and account for each saved
variable through a successor or a justified removal. One draft chain
exists per saved Base version and scoring methodology. A repeat create
returns 409; use PUT to revise. A stale expected revision or a newer
live Base also returns 409. Historical revisions remain readable and
are marked `stale_base: true` after the live Base advances. They cannot
be edited against the old version.

Each revision records the full packet, scoring and support calculation
version, preflight status/issues, created time, Base version ID and
revision number. A packet with review issues can be stored as
`needs_review`; its support preview is null. A packet with no
automatically detected issues is `ready_for_analyst_review`, which
**does not mean final approval**. The analyst must verify the Base
transcription, evidence, causal independence and per-share impact.
Neither status promotes a shadow score into the live analysis.

The records live in the main SQLite database and are included in the
normal full-database backup and restore. Deleting a live analysis or
saved version cascades to its attached review drafts. Export a backup
before deleting analysis history that needs to be retained.

## Historical migration boundary for these drafts

Legacy Confidence/Importance still drive scenario probabilities,
ratings and allocation. Do not copy new scores into legacy variable
fields or change the existing rating thresholds based on a shadow
review. A later migration must explicitly decide how these scores
become live, including scenario and portfolio calculations.

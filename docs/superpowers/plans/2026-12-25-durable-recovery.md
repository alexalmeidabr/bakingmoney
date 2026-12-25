# Durable Work output recovery implementation plan

Goal: retain exact original outputs and dependencies through loss of the Work host.
Architecture: reuse the managed evaluation files and transactional review journal.
Register a per-invocation output contract before dispatch, preserve files as they
finish, independently read the archive, then checkpoint the complete bundle.
Recovery never dispatches, approves analysis, changes pins or saves valuations.

- [x] Add synthetic failure tests against temporary archives and journals.
- [x] Add immutable contract/bundle journal events, bounded recovery and classified failures.
- [x] Extend existing archive tooling for immediate preserve, readback and exact restore.
- [x] Expose read-only recovery inventory through HTTP/MCP and existing workflow views.
- [x] Run regressions, measure synthetic overhead and obtain independent review.

Review focus: incomplete companions; changed pins/retired attempts; archive corruption;
uncertain transport replay; concurrent recovery and existing valuation replay safety.
Existing mandatory full reading, discovery, independence, five authors, evidence,
economic and approval gates remain authoritative. No production regression fixtures.

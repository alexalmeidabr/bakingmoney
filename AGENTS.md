# BakingMoney development and Work reviews

For full company reviews, read `docs/methodology/BakingMoney_Work_Review_Operations.md` alongside the analytical methodology provided by the project. Create and maintain a pinned Work review journal through MCP; preserve real agent IDs and immutable artifact/input hashes. Keep the defined evidence roles, one lead-finalized variable set and five independent scenario agents. Use short file-based commands, give meaningful progress updates, detect stale workers and resume only verified outputs. The journal does not replace analytical preflights or authorize a save.

Never substitute an in-app AI scenario rerun for the Work-agent submission workflow. Use dry_run first, save only when authorized, then read back. If a response is uncertain, reconcile it before retrying. Do not restart all company analysis to recover a failed artifact writer. Report unavailable status endpoints while the operational PR is not deployed; do not fabricate a tracked run or claim an external worker was cancelled without host confirmation.

For development, test using isolated temporary databases and mocked model/IB boundaries. Do not use the user's live database, environment secrets, paid model calls or live company saves as regression fixtures. Keep app AI jobs serialized in the bounded worker; preserve transaction, latest-version and exact-replay protections.

For new Work reviews, follow `docs/evaluation-archive.md`: upload completed artifacts to the managed company/run archive, verify receipts before completing journal stages, and bind accepted component references only after independent saved-version readback. Archive failure after save is recovered without creating another valuation.

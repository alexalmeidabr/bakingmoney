# Evaluation archive

Approved direction: retain evaluation folders per ticker and stable run ID, a company index of accepted component references, historical copying, automatic Work uploads, and backup/restore coverage. The purpose is to preserve evaluation reasoning and provide a verifiable baseline for later partial reviews.

## Approach
Use app-managed `Evaluations/<TICKER>/<RUN_ID>/` files with atomic JSON manifests and a generated company index. The app/API manages metadata; timestamps never select accepted documents. Files are immutable after registration, uploaded in replay-safe bounded chunks through MCP. Temporary uploads are not accepted artifacts. An accepted evaluation names an existing saved version, submission hash and component references; reused components need an explicit continued-validity explanation. Reads verify hashes. Latest accepted and latest unfinished are separate; an index for an older saved version must not be presented as coverage of a newer one.

Alternatives: storing only chat links leaves recovery dependent on external accounts; storing everything in the business database inflates valuation transactions. Files plus explicit manifests meet the approved hierarchy and keep the database model stable.

## Scope
This PR provides storage, list/read/download API and company UI, repeatable explicit-mapping historical import, a Work upload helper and workflow instructions, and a versioned backup containing both databases and archive. Actual bulk migration into the user's live installation follows deployment; this PR tests it with isolated fixtures. Partial valuation algorithms are deferred.

## Recovery and compatibility
Archive completion is separate from saving a valuation: failed uploads are retried without resaving. Backups stage and verify all files and references before replacing data, retain a pre-restore safety bundle, and roll back failed installs. Restored active jobs are interrupted and review stages require reconciliation. Legacy backups remain supported with explicit missing-data warnings and preserved local history. No restored journal proves a saved version exists. Local secrets remain optional. All development uses temporary data and mocked model/IB boundaries.

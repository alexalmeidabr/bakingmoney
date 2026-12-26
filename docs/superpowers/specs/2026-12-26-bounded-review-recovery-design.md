# Blocker classification and bounded review continuation

User-approved scope: implement the first of the two proposed corrective PRs.
Economic representation and compatibility changes to the economic contract are
reserved for the follow-up. Develop against isolated fixtures; change no live run.

## Approach

Extend the existing CAS journal and immutable archive rather than create a new
workflow engine or raise/refund ordinary retry counters. New behavior requires
explicit adoption of the archived operational policy `review_continuation_v1`.
Canonical methodology, global pins, baseline, save intent and historical outputs
remain unchanged. Existing clients retain their original two-execution rules.

Record exact-invocation blockers with category, owner, explanation, remediation,
completion criteria and archived evidence. Open blockers prevent their stage and
its descendants from starting/completing. Infrastructure recovery never resolves
an analytical blocker. Explicit resolutions require archived evidence and do not
complete stages or bypass validators.

A supported evidence amendment records actual claim changes between archived
prior and proposed packs, source receipts and a reason; a changed hash alone is
insufficient. Up to two amendments per run, two executions per stage per evidence
revision and 44 total tracked author executions (including pre-adoption history).
Preserve monotonic attempts and consumed execution counts; new allowances have
explicit historical baselines. Rebuild all three evidence roles and descendants;
no new semantic verification reuse. Require the amendment manifest in subsequent
complete author contracts. Block amendments after save, while hosts are uncertain,
or when global pins change. Preserve unrelated challenge activities.

Recovery uses exact bundles and complete pinned contracts, independently reads
original archive bytes, confirms stop through a trusted host adapter, commits a
stable dispatch identity before asking that host to resume validation, and holds
uncertain acknowledgements without redispatch. Default operation is read-only
planning; automatic execution is opt-in and bounded to three dispatches per call.
No adapter is assumed to exist, no ChatGPT wake-up is claimed, and no new author,
analytical completion or valuation save is performed by the recovery dispatcher.

## Alternatives

Unlimited retries permit loops and conceal failures. A new review run discards
lineage and evades budgets. A separate scheduler would duplicate CAS/ownership
and still lack a host. Existing journal events plus an optional host adapter keep
the scope reviewable and retain existing safeguards.

## Verification

Synthetic GOOGL-shaped cases cover late claims after two verifier executions,
unsupported-contract and model findings remaining open, unchanged-input rejection,
missing/corrupt originals, stale revisions/leases, replay, budget exhaustion,
confirmed and uncertain host stop, and lost dispatch acknowledgement. Run focused
journal/archive/recovery suites and the complete Python suite; disclose baseline
failures. Compare all ten canonical methodology hashes with the base commit.

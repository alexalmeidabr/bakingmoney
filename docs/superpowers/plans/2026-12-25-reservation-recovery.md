# Correct canonical pin scope and reservation accounting

Goal: preserve complete invocation pins and separate waiting reservations from
analytical execution commitments, using the existing journal/archive/HTTP/MCP path.

- Reproduce the ten canonical plus two contextual pins and the rejected second
  reservation through synthetic HTTP fixtures; keep all live UBER operations read-only.
- Validate canonical identities separately while retaining complete wire bindings.
- Add explicit reserve/activate/cancel/reconcile events with immutable history,
  conservative legacy accounting, exact replay/CAS and archived stop evidence.
- Preserve the two-execution budget, activation uncertainty, durable output and
  independent analytical gates; retain completed scenario C without re-execution.
- Update the helper, supporting Project instructions, capability discovery and tests.
- Run regressions and independent review; open a focused PR without merging.

Legacy eligibility requires positive bound host evidence, never absence of output
or an inferred timestamp. No counter reset or live pilot migration is authorized.

# Joint review correction: committed saves hold evidence amendment

The joint PR140/PR141 review reproduced an amendment resetting journal stages
after a real Work valuation committed but before its journal receipt arrived.
The same reproduction failed against standalone PR140.

The amendment now calls the shared actual-result detector while holding the
archive lock and operations writer transaction, before changing any stage,
attempt or amendment allowance. Missing validation capability or an unreadable
database fails closed. Bound versions, external sets and conservatively
ambiguous legacy saves require reconciliation. Exact save replay stays usable.

Standalone PR140 also serializes Work submissions through the same lock order,
validates their review binding and retains it in the actual valuation commit.
PR141 consumes these shared guards instead of maintaining another detector.
No schema, historical pin, canonical methodology or operational policy bytes
change. No real company, host, valuation, setting or live process was touched.

Initial validation: 82 existing focused regressions and 8 new actual threaded
HTTP/stdio-MCP regressions passed. The new cases cover new versions, external
sets, unbound legacy saves, missing/unreadable validation, bad binding rejection,
a save-first race, a dropped save response and normal bounded continuation.
Their inputs and controller/role records are explicitly synthetic fixtures;
they do not certify real authors, source truth or analytical acceptance.

The final combined validation is recorded with the corrected PR141 integration.

Standalone full validation: `python -m unittest discover` ran 1,372 tests in
138.310 seconds: 1,368 passed, 2 skipped, and only the same 2 inherited Alerts UI
assertions failed. Both baseline failures were independently reproduced on
unchanged main during the preceding joint review. Compilation and whitespace
checks passed; all ten canonical sources and the policy bytes stayed exact.

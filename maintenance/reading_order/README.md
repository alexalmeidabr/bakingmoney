# Phase 2D.1 · Inspect a change in reference order

**Recommendation — stop before a reader pilot.** A repeated task exists, but
the available evidence does not establish avoidable errors or delays from
reading the manual in published order. No assignments or live requests are
part of this check. Do not copy these fixtures or this report into a Project,
a review folder, an adoption record or a worker prompt.

## Why these two sections?

An operator checking progress needs the named status route in
[§3](../../docs/BakingMoney_MCP_Documentation.md#L103) and the query rules in
[§4](../../docs/BakingMoney_MCP_Documentation.md#L253). Global allowance of a
query key cannot establish its effect. For example, the
[compact status contract](../../docs/archive-transfer-performance.md#L113)
limits summary views to progress. A decision about a handoff still needs the
complete record. The [bridge tests](../../test_bakingmoney_mcp_server.py)
cover summary transport and an unknown key.

[PR #139](https://github.com/alexalmeidabr/bakingmoney/pull/139) describes
repeated full responses. [#192](https://github.com/alexalmeidabr/bakingmoney/pull/192)
found missing catalog entries. [#194](https://github.com/alexalmeidabr/bakingmoney/pull/194)
brought the manual into alignment. These records concern payload size and
documentation drift. They contain no paired lookup times or recurring errors
attributable to section order in the corrected manual. A hypothetical bad query
is not an observed incident. Require evidence of a current, repeated burden
before considering the proposed workload. Never replay a company to obtain it.

## Reproduce in a clean checkout

Use Python 3.12 from the repository root with a short, private temporary
directory. No package installation, running app, database, external credentials,
Git history or network access is required.

```sh
python -B -X utf8 -S -m unittest -v test_reading_order
python -B -X utf8 -S -m maintenance.reading_order.check
python -B -X utf8 -S -m maintenance.reading_order.check --verify PATH_TO_COPY
```

The second command prints the location of a new retained inspection directory.
Keep the original and the printed report digest. Have another reviewer copy the
whole directory into separate private storage, run the third command on that
copy in a clean process with identical checkout bytes and compare digests. Use
only stationary, trusted directories. The verifier reads fixed filenames. It
does not repair or write to the copy. A nonzero exit holds the comparison.
Keep incomplete files for diagnosis. Never use a partial or damaged pair.

## What to inspect

* The reference is the tree merged by #198 with release reader 194. Check
  the independent pins for both reference tables before using their contents.
  Changing a source and regenerating the tables requires a new review. The
  [reviewed source inventory](../work_reference/baseline.tsv) and the existing
  [authority checks](../role_materials/authority.py) bind the ten canonical
  documents, three role contracts and six policies. Each inspection folder
  also includes the full compact status reference. Inclusion does not adopt
  either policy route. The two external sources remain held.
* The complete 30,567-byte manual retains its filename in each inspection
  folder. Lines 1–102 and 286–401 remain first and last. A points to
  103–252 then 253–285. B reverses only those two pointers. Each navigation
  file includes the complete mapping from pointer to lines, byte count and
  digest. Inspection requires no access to the other copy. The four exact
  byte ranges include whitespace, headings and route notes. No reassembly
  or reordering of the manual itself occurs. Check the registry against
  107 ordered named method/path triples, the generic tool with its destructive
  annotation, and all 20 query keys. Live permissions remain unverified.
* Inspect the inert status lookup, blank response fields, allowed search and
  reopen rights, and the same reserved output name. There is no response.
  Only `navigation.json` and its dependent `handoff.json` differ.
  The tests include independent Git-byte handoff digests. Approved Windows
  checkout variants retain their own byte receipts.
* `comparison.json` keeps the evidence outside both views. Follow the duty
  rows to their authority, audience, stop rule and acceptance criterion.
  D05 covers registry parity, D07 full reading, D75 authorization and D76
  operator permissions. Conditional and historical rows keep their own scope.
  Inspect every expected and observed rejection. The 14 probes include
  missing text, stale pins, a duplicate pointer, changed access, output drift,
  private content, truncated references, aliases and receipt damage.
  Both views must pass before any staging writes. Even two identical damaged
  copies must fail. Review changes to the layout pin independently.

**Limitations.** Access settings describe fictional records. They cannot
establish actual host isolation, discovery, reader attention, quality or
savings. A skipped native hard-link test leaves that filesystem unverified.
Require a real rejection on an affected Windows path before use. Preserve
the private v2 warnings and separate source-manifest checks from #198.
Any reader pilot needs separate authorization. The current workflow and
all earlier pins, histories, holds and execution budgets remain unchanged.

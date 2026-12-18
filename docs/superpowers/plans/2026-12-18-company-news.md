# Company News Monitor Implementation Plan

> **For agentic workers:** Implement and verify each task before publishing.

**Goal:** Read-only company monitoring tab with source and agent handoff inspection.

**Architecture:** Append-only, optimistic-revision story snapshots and timestamped scan receipts in the operations SQLite database. Dedicated HTTP/MCP routes; browser renders only publisher-recorded executions.

**Tech Stack:** Python SQLite, existing HTTP/MCP bridge, plain JS/CSS/SVG.

**Spec:** docs/superpowers/specs/2026-12-18-company-news-design.md

- [ ] Add failing store/contract tests for failed coverage, revision races, invalid dependencies, cross-company isolation, and exact artifacts; implement and rerun.
- [ ] Add scoped HTTP/MCP adapters, backup schema recognition, synthetic restore/API checks.
- [ ] Add failing tab/view tests; implement company navigation, list, status filters, selected story history, expandable flow graph and safe previews; run alongside existing UI regression tests.
- [ ] Verify diff and publish unmerged PR; do not activate or dry-run monitoring.

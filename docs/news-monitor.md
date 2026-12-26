# News Monitor dashboard

Both the global feed and company News list show `news_summary` (the event) and
`decision_summary` (why this decision, including the concrete blocker). The shared
detail reader repeats these summaries above sources. A collapsed **Execution log**
holds progress, technical decision details, next-check instructions, journal links,
interruption details, agent flow and revision history. See [the publisher contract](company-news.md)
for required future fields and the exact-snapshot presentation corrections for
existing stories. Reads never mutate the original records or valuations.

Add News Monitor to the left navigation. Hide the Alerts menu button with `hidden`, retaining its view, routes, logic and navigation support. Keep the company News tab.

The dashboard reads the current followed companies from saved analysis roots, then aggregates each story's latest revision from the existing News store. Show a paginated feed ordered by latest recorded update, company/decision/development/text filters, global summary cards and per-company last successful/latest attempted scan coverage. Missing successful scans mean unconfirmed coverage, not an absence of news. Failed/partial attempts do not replace the last successful scan. Empty databases return an honest empty dashboard without writes or model/broker calls.

GET `/api/company-news` is the read-only dashboard endpoint. It returns compact story summaries/source references, global totals, filtered result count and scan coverage; agent artifacts remain on existing scoped detail endpoints. Global totals remain explicitly labeled when filtering the feed. Deleted/unfollowed companies are excluded. Filter values and pagination are bounded, and equal timestamps use stable symbol/story-ID ordering.

Reuse the company News story reader for sources, revision history, agent graph and artifact previews in the monitor. Navigation records news-story screens so browser Back/Forward works; returning to the feed preserves its filters/page. Close readers and abort dashboard requests on navigation. Read once on entry/Refresh/filter submit; the dashboard never launches a scan or polls every five seconds.

Saved analysis symbols outside the publisher API's grammar remain in coverage, labeled as unsupported for News reporting. They can be filtered without breaking other companies' results. Opening a story records its browser navigation entry as soon as the reader shell appears, so Back works while the detail request is still loading.

Regression coverage uses isolated temporary stores/HTTP fixtures and browser DOM doubles. It covers latest revisions, followed/deleted companies, global versus filtered totals, stable pagination, failed scans, unsupported symbols, shared reader cleanup, browser history and delayed requests. No schema migration is required.


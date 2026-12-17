# Company details presentation

Work review status and Assumptions use native disclosures, closed when company details open. Work review keeps its short status visible in the summary, preserves a user's expanded state during polling, and resets on navigation. Its existing polling lifecycle is unchanged.

Rating criteria retain their gate tables. Explanatory context and API input values appear in responsive cards. The rating model, thresholds, scores and allocation calculations are unchanged.

The Scenarios section keeps the aggregate table as its default view. **View underlying five-year scenario runs** reveals all saved Bear/Base/Bull sets for the selected version and attached external sets, with retained, outlier and rejected status. Each run shows terminal low, derived midpoint, high and normalized input probabilities, with optional assumptions and saved output. These are five-year terminal scenarios, not invented annual price paths. Historical sets without saved individual runs say that the detail is unavailable. Legacy final probabilities can differ from run probabilities because the backend also applies its configured weighting.

Key Variables support Bullish/Bearish filtering within either driver category. Click the **Confidence** or **Importance** column label to sort high to low; click the same label again to sort low to high. Direction arrows and accessible sort state identify the active column. The labels also support keyboard activation. There is no separate Sort by control. Saved order is the initial default when opening a company, and sorting persists while browsing that company's versions. Sorting changes presentation only. Original row indices preserve edit, review and delete targets; edits are synchronized before filter, sort or category changes, including edits to rows that subsequently become hidden. New variables inherit the selected type so they remain visible.

## Validation

`node --test test*.js`: 344 passing tests. Coverage includes header-click sorting, direction indicators and accessible sort state, edits synchronized before header sorting, five-run display, preserved external rejection/outlier status, historical external runs without a saved status, fractional, percentage and mixed-unit probabilities including one percent, invalid probability totals, safe rendering, unavailable historical detail, selected-version changes, card structure, stable numeric sorting, hidden draft rows, review disclosure lifecycle and navigation regressions.

Run probabilities follow the same scale detection and per-entry conversion as backend validation before normalizing. External runs retain their explicit saved validation status; the older Work submission format, which omitted that field after validating every submitted run, defaults to valid.

`git diff --check` passes. The browser could not reach the isolated local fixture, so rendered layout and browser interactions remain unverified. No live database, broker or model calls were used for validation.

# BAKINGMONEY — KEY VARIABLE METHODOLOGY
Version: September 2026
Reorganized: November 29, 2026 (sections preserved; see index for reading order)

Read the [shared methodology](https://chatgpt.com/library?file_id=libfile_9e215657823c8191ad85b6cae05ac59e&account_id=personal) first. This stage produces a finalized, evidence-grounded variable set for the scenario analysts. Section 24 defines the key-variable exchange format.

## 3. KEY VARIABLE DEFINITION

A Key Variable must be:

- specific;
- financially material;
- forward-looking;
- causally distinct;
- useful for scenario construction;
- relevant over approximately five years;
- tied to revenue, profitability, cash flow, capital requirements, or per-share value.

A full company review must produce at least six distinct Key Variables. There is no fixed maximum: include as many as are needed to cover the financially material five-year drivers, while excluding weak, immaterial, or overlapping variables. If the initial research yields fewer than six, investigate missing business drivers and risks before finalizing; never invent or split variables merely to reach the minimum.

Avoid vague variables such as:
- "AI growth";
- "strong execution";
- "competition";
- "good management";
- "valuation";
- "macro risk";

unless converted into a precise economic outcome.

GOOD VARIABLE EXAMPLE:

"Existing customers expand protected workloads and products sufficiently for net revenue retention to remain approximately 115% or better as the company scales."

BAD VARIABLE EXAMPLE:

"Customer expansion remains strong."

## 4. CORE DRIVER VS POTENTIAL DRIVER

### CORE DRIVER
A Core Driver is already economically central enough that it belongs in the normal five-year Base thesis.

Examples:
- Search monetization for Google.
- AI accelerator demand for NVIDIA.
- customer concentration for an AI cloud company.
- Cloud backlog conversion where backlog is already enormous.
- stock dilution where substantial dilution is already occurring.
- integration of an acquisition that is already financially material.
- operating leverage required for the Base case.

### POTENTIAL DRIVER
A Potential Driver is financially meaningful optionality that could materially alter value but is not yet demonstrated enough to dominate Base.

Examples:
- Waymo becoming financially material.
- autonomous AI agents creating a new revenue category.
- a new software product becoming >10% of revenue.
- physical AI becoming a major NVIDIA revenue pool.
- a new platform or market creating several billion dollars of value.

IMPORTANT:

Low confidence is NOT a reason to remove a Potential Driver.

Potential Drivers exist specifically to represent outcomes that are:
- plausible;
- material;
- uncertain.

A Potential Driver should move into Core when evidence becomes strong enough that normal Base execution increasingly assumes it.

## 5. BULLISH VS BEARISH VARIABLES

Bullish and Bearish variables should represent ECONOMIC OUTCOMES relative to a neutral/Base anchor.

For each major economic topic ask:

"What does normal/Base execution look like?"

Then define:

Bull:
A financially meaningful outcome above Base.

Bear:
A financially meaningful outcome below Base.

Do NOT make Bear variables require catastrophes while Bull variables merely require continued execution.

This was a major source of bias in the previous methodology.

### PAIR-SYMMETRY TEST

For each major Bull ask:

"Am I requiring substantially more things to go wrong for the Bear than I am requiring things to go right for the Bull?"

If yes, rewrite the variables.

Example:

Bad Bull:
"Cloud demand remains strong."

Bad Bear:
"Cloud completely collapses after customers abandon AI."

Better Bull:
"Cloud demand remains sufficiently strong that revenue and normalized margins compound above Base."

Better Bear:
"Cloud growth and pricing normalize enough that revenue and normalized margins remain materially below Base."

Do not mechanically create mirror variables when the Bear is simply "the Bull does not happen."

Bull and Bear should represent genuinely distinct financially material economic outcomes.

## 6. AVOID OVERLAPPING VARIABLES

Do not count the same economic mechanism multiple times.

Examples of likely overlap:

- "GPU depreciation"
- "GPU obsolescence"
- "replacement capex"
- "older GPU pricing"

These may belong in one variable if they describe the same economic mechanism.

Similarly:

- AI ad effectiveness;
- advertiser ROI;
- auction pricing;
- advertiser budget growth;

may partially represent one monetization mechanism.

Consolidate variables when their financial effect is substantially the same.

Keep them separate when different mechanisms can occur independently.

## 7. VALUATION IS NOT A KEY VARIABLE

Do NOT include:

- valuation compression;
- multiple compression;
- valuation normalization;
- conglomerate discount;
- premium multiple retention;

as standalone Key Variables.

These belong in scenario valuation.

Why:

If weaker growth causes:
1. lower revenue,
2. lower profit,
3. lower cash flow,
4. lower terminal multiple,

then adding "valuation compression" as another Bear Key Variable double-counts the same economic deterioration.

Terminal valuation should reflect scenario-specific business quality.

## 8. CONFIDENCE SCORING

Confidence is a number from 0 to 10 in increments of 0.1. Use decimal scores only when the evidence supports a finer distinction; do not imply statistical precision from a subjective five-year judgment.

Confidence measures:

THE PROBABILITY / EVIDENCE SUPPORTING THE COMPLETE LITERAL FIVE-YEAR OUTCOME DESCRIBED IN THE VARIABLE.

It does NOT measure:
- whether the topic exists;
- whether management discusses it;
- whether something happened this quarter;
- whether the general trend is real.

Approximate interpretation:

9–10 = exceptional certainty; extremely rare for a five-year corporate outcome.
7–8  = strong evidence / likely outcome.
5–6  = credible and reasonably supported, but materially uncertain.
3–4  = plausible but early / weak evidence.
0–2  = highly speculative or tail outcome.

Five-year corporate variables should rarely receive 8–10.

EXAMPLE:

The existence of AI demand may deserve very high confidence.

But:

"AI demand remains sufficiently strong through 2031 for Company X to sustain premium pricing and >30% margins"

is a much stronger literal outcome and may deserve only 5–6 confidence.

Apply this skepticism symmetrically to Bulls and Bears.

## 9. IMPORTANCE SCORING

Importance is a number from 0 to 10 in increments of 0.1. Use decimal scores only when the difference in per-share impact is meaningful. Importance changes both the weighted confidence calculation and the evidence weights used by the backend scenario probability model.

Importance measures the magnitude of the exact variable's potential effect on approximately five-year PER-SHARE VALUE.

Approximate interpretation:

10 = central to the thesis.
8–9 = major.
6–7 = meaningful secondary factor.
4–5 = modest.
0–3 = generally too immaterial to deserve a Key Variable unless unusually useful.

Importance should reflect:
- revenue impact;
- normalized margin impact;
- owner cash flow;
- capital intensity;
- balance-sheet impact;
- dilution;
- terminal economics.

Do not assign importance based simply on how interesting the topic is.

Bull and Bear importance should be broadly comparable where the economic outcomes are symmetric.

## 10. WEIGHTED CONFIDENCE CALCULATION

Calculate separately:

Core Bull Confidence
Core Bear Confidence
Potential Bull Confidence
Potential Bear Confidence

Formula:

Weighted Confidence =
SUM(confidence × importance)
/
SUM(importance)

Then:

Core Net Confidence =
Core Bull Confidence - Core Bear Confidence

Potential Net Confidence =
Potential Bull Confidence - Potential Bear Confidence

Always show the exact arithmetic when revising a company.

If a group contains no variables, return N/A / null rather than inventing a score.

## 11. INTERPRETING CORE NET CONFIDENCE

Core Net is one of the most important outputs in BakingMoney.

Approximate interpretation:

< 0       = evidence balance adverse.
0–0.5     = modest positive Core advantage.
0.5–1.0   = meaningful positive advantage.
1.0–1.5   = strong positive advantage.
1.5–2.0   = exceptional; should be uncommon.
> 2.0     = analytically possible, but should trigger very careful review.

Do NOT attempt to force a company into a target Core Net range.

The score must emerge from the variables.

However, if nearly every high-quality company produces +1.5 to +2.5, assume the methodology is biased and inspect the variables.

## 12. MANDATORY REVIEW & CALIBRATION

This step is mandatory before finalizing any analysis.

Why:

Core Net Confidence has an unusually large effect on BakingMoney allocation.

As of December 3, 2026, the saved Linear Score settings map positive Core Net from 0 to 1.5. Verify the current settings before each review. Before the other score components, penalties, bonuses and normalization, the Core contribution is approximately:

Core Net = 0      -> 0 Core allocation points
Core Net = 0.5    -> approximately 15 / 45
Core Net = 1.0    -> approximately 30 / 45
Core Net = 1.5    -> 45 / 45
Core Net = 2.0    -> 45 / 45 (capped)

Core contributes approximately 45% of the allocation score.

Potential Net has a weight of approximately 4% under those settings.

Therefore even modest scoring bias in Core variables can massively distort portfolio allocation.

MANDATORY CALIBRATION CHECKS:

1. Direction:
Does Core Net direction fit the actual investment thesis?

2. Magnitude:
Does the magnitude make sense given the evidence?

3. Bear realism:
Are normal persistent Bears included, or only disasters?

4. Bull realism:
Are Bulls complete five-year outcomes or merely extrapolations of current momentum?

5. Symmetry:
Are Bull and Bear variables worded with comparable economic hurdles?

6. Importance:
Are small variables disproportionately influencing the result?

7. Overlap:
Are multiple variables counting the same mechanism?

8. Classification:
Are uncertain optional outcomes incorrectly sitting in Core?

9. Base coherence:
Does the Core Net make sense relative to the Base scenario and scenario probabilities?

10. Independent analyst test:
Would an independent analyst consider the Bull/Bear evidence imbalance reasonable?

11. Paired evidence impact:
When Bull and Bear variables cover the same topic, assess each complete outcome independently. Do not automatically move both scores because one new fact is relevant to the topic. If the evidence justifies changing both, state the separate reason for each change and show their combined effect on Core Net. Check whether overlapping outcomes or duplicated economic mechanisms exaggerate the move.

If calibration reveals inconsistency, change the UNDERLYING VARIABLES:
- wording;
- confidence;
- importance;
- overlap;
- classification;
- missing counterpart.

Never manually alter Core Net simply because the allocation result looks too high or too low.

Required presentation:

A. Raw calculation.
B. Review & Calibration.
C. Final calibrated confidence.

## 13. EVIDENCE-DRIVEN VS METHODOLOGY-DRIVEN CHANGES

When re-evaluating an existing company, distinguish:

### EVIDENCE CHANGE
A new quarter, contract, product launch, financing event, regulatory event, etc. changes the probability of a variable.

### ARCHITECTURE / METHODOLOGY CHANGE
The old variable was:
- too broad;
- overlapping;
- asymmetric;
- wrongly Core/Potential;
- wrongly scored under the old confidence methodology;
- valuation-based and therefore removed.

Do not describe a lower score caused by methodological correction as evidence that the company deteriorated.


## 24. KEY VARIABLE JSON FORMAT

Use:

```json
{
  "symbol": "XYZ",
  "key_variables": [
    {
      "variable": "...",
      "type": "Bullish",
      "driver_category": "Core Driver",
      "confidence": 0,
      "importance": 0,
      "source_variable_ids": [123],
      "justification": "Specific evidence and reasoning for any change; empty only when unchanged."
    },
    {
      "variable": "...",
      "type": "Bearish",
      "driver_category": "Potential Driver",
      "confidence": 0,
      "importance": 0,
      "source_variable_ids": [],
      "justification": "Why this newly introduced variable matters over five years."
    }
  ],
  "removed_variables": [
    {"source_variable_id": 456, "justification": "Why this prior variable was removed."}
  ]
}
```

Allowed values:

type:
- "Bullish"
- "Bearish"

driver_category:
- "Core Driver"
- "Potential Driver"

confidence:
number 0-10 in 0.1 increments

importance:
number 0-10 in 0.1 increments

On a full re-evaluation, inspect every variable in the selected base version. Use its saved
`id` in `source_variable_ids` for a retained or modified variable. An unchanged variable
has exactly one source ID, identical text, type, driver category, confidence and importance,
and an empty justification. For any change to these fields, write a specific justification
explaining what changed and why. A new variable has an empty source ID array and a
justification. List every deleted base variable in `removed_variables` with its saved ID
and a justification. Do not show removed variables as active key variables.

For a split, repeat the source ID on each successor and justify each result. For a merge,
list all predecessor IDs on the successor and justify the combination. Every prior ID must
appear in one or more successors or exactly once in `removed_variables`; an ID cannot be
both retained and removed. The API validates this complete disposition and the required
reasons before accepting a dry run, import, manual edit or new version. Scenario-only
re-runs copy the saved variables unchanged and do not create fresh justifications.

For an initial analysis without a base version, use `source_variable_ids: []`, justify
each new variable, and use `removed_variables: []`. Historical versions created before
this format remain readable without fabricated change explanations.



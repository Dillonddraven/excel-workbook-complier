# Independent review of version 0.7

Claude Opus, Claude Sonnet and GPT Sol contributed the calculation, metric and dependency modules respectively. GPT Astra and Claude Fable proposed failure cases independently and then voted on one another's proposals in separate reviews. The votes concern specific fixes. Neither reviewer certified the entire release. The integrated safeguards have [regression tests](../tests/test_release_review.py).

| Astra proposal | Fable vote | Decision |
| --- | --- | --- |
| A1 · Block generated results from reads and overrides | Accept with required fix | Check rectangles, including absent followers and cross-sheet range reads. Block uncertain sheets if the extent is malformed or exceeds the region budget. |
| A2 · Bound scenario magnitudes | Modify | Validate percentages, direct overrides and moved values. Reject underflow, overflow and unchanged sensitivity moves. |
| A3 · Detect tiny cache differences | Modify | Narrow the allowance near zero, preserve solver tolerance and allow a bounded residue after cancellation. |

| Fable proposal | Astra vote | Decision |
| --- | --- | --- |
| F1 · Prevent generated outputs from becoming financial inputs | Modify | Share the region guard. Withhold those operands and mark consumers partial. No speculative edges to an anchor. |
| F2 · Recover references hidden in function openers | Accept with guard | Keep the static endpoint, split the range operator and function token, preserve source offsets and flag dynamic extent. |
| F3 · Stop treating unit IDs as years | Modify | Require a time heading for bare years down column A. Retain gaps and duplicates for review, and reset at block boundaries. |

Additional tests cover negative expense conventions, text formula results, declared currency, cache-only changes, output preservation, dashboard escaping and parity between regular and bounded report publication. The [fictional property model](../examples/property.py) supplies known errors and scenario effects for an end-to-end check.

These checks exercise a restricted engine. They do not establish parity with every Excel version, locale, financial convention or workbook size. See [calculation limits](calculation.md) and [report deployment guidance](report.md).

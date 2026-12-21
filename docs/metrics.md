# Financial metrics

`metrics.analyze_metrics(compilation, calculated)` returns JSON-safe `metrics`
and `checks`. It reads only the IR and the calculation results.

## Recognition

- A label must equal a known alias after case, spacing and unit notes such as
  `(USD)` or `(in thousands)` are removed. `Revenue growth` is not revenue.
- Layouts: labels in column A with a period header row, or periods in column A
  with two or more metric headers. Bare years down the first column require a time heading such as Year or Period. A gap or non-period ends the block.
- Periods: years, `FY24`, quarters, months, dates, with optional `A/E/B/F/P` tags.
- Values are numeric inputs or computed results. A formula without a computed
  value is reported as `null`. Text results and generated array or data-table values are unavailable for arithmetic. Saved formula values are never operands.

## Checks

| Code | Meaning |
| --- | --- |
| `identity_<metric>` | Gross profit, NOI, EBITDA, net income, balance sheet, cash, cash after debt service, free cash flow |
| `cash_rollforward` | Beginning cash equals the previous period's ending cash |
| `formula_unverified`, `cache_mismatch` | No computed value, or it differs from the cache |
| `inconsistent_units` | One metric changes currency, scale or percent format on a sheet |
| `duplicate_period`, `period_sequence`, `mixed_period_type` | Header problems |
| `duplicate_metric`, `cross_sheet_mismatch` | One metric, period and unit, different values |

`fail` is used only for gross profit, NOI, balance sheet and cash identities.
EBITDA, net income, cash flow after debt service and free cash flow depend on
definitions, so a difference there is `review`. Differing or partly declared
units are `review` and are not compared. The tolerance is an absolute 0.01.

## Limits

- English aliases only. Unlisted wording is ignored, not guessed.
- Identity operands must be on one sheet. There are no three-statement links.
- No currency or scale conversion. Scale is read from row labels and from
  single-cell titles or header corner cells.
- DSCR is recognized but not recomputed.
- Side-by-side scenario columns and two-row period headers are not interpreted.
- Stacked scenarios on one sheet may produce `duplicate_metric` reviews.
- An absolute 0.01 tolerance can flag rounded presentations, and is coarse for
  statements stated in millions.
- Missing an operand row means no identity check, not a pass.

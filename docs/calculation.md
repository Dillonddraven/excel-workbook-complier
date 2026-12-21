# Restricted calculation

`calculate` recomputes supported formulas with decimal arithmetic, compares the results with the values saved in the workbook and measures numeric what-if scenarios. It never runs macros, Python `eval`, external links or add-ins. Use Excel for authoritative results.

```python
from workbook_compiler import compile_workbook
from workbook_compiler.calculation import calculate, sensitivity_scenarios

book = compile_workbook("demo-output/finance.xlsx")
report = calculate(book, {"Higher rate": {"Inputs!B2": "0.08"}})
print(report["results"]["Summary!B2"])
print(report["scenarios"][0]["outputs"]["Summary!B2"]["delta"])

# Move each input down and up by 10%, one at a time.
cases = sensitivity_scenarios(book, ["Inputs!B2", "Inputs!B4"], "10")
sensitivity = calculate(book, cases)["scenarios"]
```

Keys are the exact worksheet name, `!` and an uppercase address without dollar signs or added quotes. The calculation result is JSON-safe. Numbers are strings with up to 15 significant digits. Dates are Excel serial numbers.

## Read the results

| Status | Meaning | `value` |
| --- | --- | --- |
| `ok` | Calculated | Number, text, `TRUE` or `FALSE` |
| `error` | Excel would return this error | Error code such as `#DIV/0!` |
| `unsupported` | Outside the subset, or depends on such a cell | null |
| `cycle` | In a circular reference, or depends on one | null |
| `limit` | Work budget exhausted, or depends on such a cell | null |

`IFERROR` catches Excel errors. It does not hide the last three statuses. Only the selected branch of `IF`, `CHOOSE` or `IFERROR` is evaluated, so an unsupported or circular branch that is not selected has no effect.

`mismatch` is true when a calculated value differs from the saved one in type or beyond tolerance. Let s be the larger absolute value. The allowance is the greater of `s × 1e-11` and `min(1e-9, s × 1e-7)`. IRR, XIRR and RATE results and their dependents use `s × 1e-7`. An exact zero after cancellation can allow residual noise up to the tracked operand magnitude times 1e-14, capped at 1e-9 (1e-7 for iterative results). The mismatch flag is always false when `cached` is null or the status is not `ok` or `error`. Read it together with `status`: false does not prove a match.

Scenarios accept finite decimal strings for existing numeric cells that have no formula. Numbers must be zero or within the normal finite double range. Sensitivity generation also rejects moves that leave the input unchanged. Generated array and data-table regions cannot be overridden or read, even at missing positions. An unknown region blocks reads of its sheet. Invalid overrides raise `InputError`, including blank cells, text and percent signs. `delta` is the scenario value minus the base recalculation, not minus the saved value. It is null unless both are numbers.

## Read the trees

Every node has `type`, `start` and `end`. Offsets index the analyzed `Formula.expression`. A tree is null when the grammar is not supported.

| `type` | Other fields |
| --- | --- |
| `number`, `text`, `boolean`, `error` | `value` |
| `missing` | None. An explicitly empty argument |
| `reference` | `text`, `sheet`, `first`, `last`, `named` |
| `unary` | `op` (`-`, `+` or postfix `%`), `operand` |
| `binary` | `op`, `left`, `right` |
| `call` | `name`, `supported`, `args` |
| `array` | `rows` |
| `unsupported` | `text`, `reason` |

Parentheses widen the span of their contents instead of adding a node.

## Supported functions

- Math: ABS, SIGN, SQRT, EXP, LN, LOG, LOG10, POWER, INT, TRUNC, ROUND, ROUNDUP, ROUNDDOWN, MOD
- Aggregates: SUM, PRODUCT, MIN, MAX, AVERAGE, COUNT, COUNTA, SUMPRODUCT
- Logic: IF, IFERROR, IFNA, CHOOSE, AND, OR, NOT, TRUE, FALSE, NA, ISERROR, ISNUMBER, ISTEXT, ISBLANK
- Finance: PMT, IPMT, PPMT, PV, FV, NPER, RATE, CUMIPMT, CUMPRINC, NPV, XNPV, IRR, XIRR, MIRR, EFFECT, NOMINAL, FVSCHEDULE, SLN, SYD

## Limitations

- Lookups, SUMIF and its relatives, date and text functions, DB, DDB, volatile functions, structured and external references, range unions and intersections, implicit intersection and array arithmetic are unsupported. Array formulas, data tables and the cells they fill are also unsupported.
- IRR, XIRR and RATE return a result only when the cash flows change sign once, which guarantees a single rate. The guess does not affect it. Excel can report `#NUM!` for a poor guess where this engine finds the rate.
- XNPV and XIRR reject blank or non-numeric cells in a series. XNPV rejects negative rates. Payment functions reject rates at or below -100% and payment types other than 0 and 1.
- Text that might be a date, percentage, currency or grouped number is not converted. Ordering two different strings is unsupported because it depends on locale.
- Decimal arithmetic can differ from Excel's binary arithmetic at INT, MOD and rounding boundaries. Workbook settings for iterative calculation and precision as displayed are ignored.
- One call accepts 100 scenarios with up to 1,000 inputs each. Work budgets cover the base run and all scenarios separately. Expressions are capped at 64 levels of nesting and a tree height of 200, so a chain of more than about 200 operators is unsupported.
- Reports can contain hidden inputs and formula text. Treat them as sensitive.

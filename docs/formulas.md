# Formula tracing

Use a trace to answer two questions. Which inputs appear in this calculation? Which formulas directly reference this input? Trace any worksheet cell, including cells in hidden sheets or outside tables. Quoting the entire location in the shell protects dollar signs and spaces.

```sh
python examples/finance_trace.py
uwc demo-output/finance.xlsx --trace 'Summary!B5'
uwc demo-output/finance.xlsx --bounded --trace 'Cash Flows!B4'
uwc demo-output/finance.xlsx --output demo-output/finance.json
```

The first command builds an example. The next traces XNPV to the annual rate, cash flows and dates. Starting from a single cash flow shows both XIRR and XNPV as direct dependents. The final command writes the full audit. Normal workbook validation exit codes still apply, so a trace can be present even if the workbook has no detected tables. The bounded worker supports text traces. The container wrapper always emits JSON.

Use the [financial review report](report.md) for syntax trees and graph analysis. A computed range end such as `B2:INDEX(C2:C10,3)` retains the static endpoint and marks the trace partial.

## Use the Python API

```python
from workbook_compiler import compile_workbook, trace_formula

book = compile_workbook("demo-output/finance.xlsx")
print(trace_formula(book, "Summary!B5"))
payment = next(f for f in book.formulas
               if f.source.sheet == "Summary" and f.source.cell == "B2")
for token in payment.tokens:
    print(token.start, token.end, token.kind, token.text)
for call in payment.financial_calls:
    for arg in call.arguments:
        print(call.name, arg.role, payment.expression[arg.start:arg.end])
for ref in payment.references:
    print(payment.tokens[ref.token_index].text, ref.sheet, ref.first, ref.last)
```

The audit adds `formulas` and `raw.defined_names` to IR 1.0. Each formula carries a source worksheet and cell. The original text, attributes and cached value stay in the raw cell. Joining the token texts reconstructs the analyzed expression. Offsets count Python characters, including the leading equals sign, starting at zero with an exclusive end. A function token includes the opening parenthesis. Argument spans include whitespace. Explicitly empty slots retain their position. Nested calls have their own spans.

The lexer uses openpyxl and annotates financial argument roles for **NPV, XNPV, IRR, XIRR, MIRR, PMT, IPMT, PPMT, PV, FV, RATE, NPER, CUMIPMT, CUMPRINC, EFFECT, NOMINAL, FVSCHEDULE, SLN, SYD, DB and DDB**. Other functions such as SUM and IF still expose tokens and static references. The argument labels describe positions without checking arity, period conventions, rate units or financial correctness.

## Read the evidence

- Each reference points back to a token by zero-based index. Its sheet and inclusive first and last addresses form a rectangle. Whole rows and columns remain compact. The original spelling, sheet quotes and dollar signs remain available in the token. A trace walks occupied cells inside ranges. It follows both branches of conditional formulas and flags cycles and repeated visits.
- An unqualified defined name can resolve to one absolute sheet-qualified cell or rectangle. Sheet names are matched case-insensitively. A local definition shadows a workbook definition. LET and LAMBDA bindings disable name resolution in that formula. For supported shared formulas the compiler translates the anchor to the follower location. Offsets then refer to the translated expression and `shared_origin` points to the anchor.
- Check `limitations` and `formula_trace_partial` for unresolved names, structured references, external workbooks, multi-sheet spans, broken references, dynamic addresses such as INDIRECT or OFFSET and unsupported syntax. A lexer failure leaves raw evidence intact. Formula text inside a quoted string does not create a reference. Static analysis cannot prove which cells Excel actually reads, expand spilled arrays, validate cache freshness or discover dependencies hidden in custom functions.
- By default the compiler admits 250,000 tokens across a workbook. Set `Limits(formula_tokens=...)` to tune this limit. Formula analysis caps input at 8,192 characters plus the leading equals sign, 128 opening square brackets per formula and a cumulative character budget based on `Limits.expanded_bytes`. Skipped formulas carry warnings. Text walks cap recursion at 32 levels, range scanning at 500,000 positions, and detail output at 500 lines or 128,000 characters. The summary shows up to 20 direct dependents. A truncation marker indicates omitted input detail.
- Treat traces as sensitive. They can include hidden inputs, literal values and source formulas. No formula is evaluated and no external resources are fetched.

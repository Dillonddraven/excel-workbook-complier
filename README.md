# Excel Workbook Compiler

[![QA](https://github.com/Dillonddraven/excel-workbook-complier/actions/workflows/qa.yml/badge.svg)](https://github.com/Dillonddraven/excel-workbook-complier/actions/workflows/qa.yml)

Turn XLSX and read-only XLSM workbooks into typed records, CSV files and a JSON audit with a source cell for every value. The `uwc` command and Python library run offline after installation. Excel is optional.

Version 0.9.0 adds [Power Automate draft generation](docs/flow-compiler.md). The optional `uwf` CLI lets an agent propose an attachment intake or pipeline workflow and surface guardrail questions. A local operator reviews each export. The CLI never deploys or enables a flow.

Version 0.8.0 introduced a [report compiler](docs/report-compiler.md) for models and a [workbook selection guide](docs/workbook-selection.md) covering sheet filters, signed shocks, banner dates and summary fields.

Version 0.7.0 introduced an offline [financial review dashboard](docs/report.md). Trace a payment to its inputs, spot formula changes, check financial identities and compare the effects of different scenarios. [Download the demo and walkthrough](https://github.com/Dillonddraven/excel-workbook-complier/releases/tag/v0.7.0).

## Quick start

From the repository root with Python 3.11 or newer installed, run the included example.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
uwc fixtures/dev/dispatch.xlsx --output audit.json --csv-dir tables
```

Open `audit.json` to inspect the three detected tables, warnings and source references. For a workbook of your own, use a fresh output folder. The following command withholds uncertain layouts and writes a reviewable audit.

```sh
uwc input.xlsx --strict-layout --bounded --output review.json
```

Exit code 1 means the audit contains errors. Inspect `findings` and `parsed.deferred` before loading any records. The bounded worker requires POSIX. For unfamiliar files see [container isolation](docs/operations.md#isolated-audits).

## Prepare a Power Automate draft

```sh
python -m pip install '.[flows]'
uwf init mail-pipeline --out intake.flow.json
uwf check intake.flow.json
```

Use `mail` to store Outlook attachments in SharePoint, `pipeline` for a manual Azure Data Factory start, `scheduled` for a recurring start or `mail-pipeline` for a start after successful saves. The owner can supply private configuration at export. See the [operator and agent guide](docs/flow-compiler.md) for synthetic simulations, prompted overrides and the Dataverse draft format.

## Build a themed PDF and HTML report

The optional `uwr` command combines selected Excel ranges and native chart series, PowerPoint content, Word excerpts, Power BI definitions, exported data and images. A model can inspect source selections, emit a JSON plan, check its references and render the same content with different branding. PDF generation needs the native libraries for WeasyPrint, including Pango.

```sh
python -m pip install '.[reports]'
python examples/report_demo.py
uwr inspect demo-output/briefing/Operations.xlsx demo-output/briefing/Regions.pptx
uwr check demo-output/briefing/plan.json
uwr build demo-output/briefing/plan.json --theme demo-output/briefing/navy.json --out demo-output/first-report
```

Open `report.pdf` or `report.html` from the new directory. The accompanying `manifest.json` records data selections and warnings. See the [report plan and model workflow](docs/report-compiler.md) for Power BI coverage and format limits.

## Review a financial model

Generate a fictional property model and a prior version, then compile the report into a fresh directory. On Windows, omit `--bounded`.

```sh
python examples/property.py
uwc demo-output/Parkview.xlsx --bounded --report demo-output/review --compare demo-output/Original.xlsx --scenarios demo-output/scenarios.json
```

Open `demo-output/review/audit-report.html` locally. Select `Operations!E4` to see why reported income is $5,000 too high. Follow the links to the prior year's expenses and the affected cash flow. Under Scenarios, choose Higher rate to see annual debt service increase by $11,481.12.

A successful compilation can include failed accounting checks. Inspect the findings and calculation coverage before using the results. Reports can expose hidden workbook data. Keep them private.

- [Report files, API and operating limits](docs/report.md)
- [Dependencies and pattern flags](docs/graph.md)
- [Financial metrics and checks](docs/metrics.md)
- [Recalculation, syntax trees and scenarios](docs/calculation.md)
- [Independent review and cross-votes](docs/review-0.7.md)

## Trace a financial calculation

Try a fictional loan and cash-flow model. The example creates a workbook inside `demo-output`.

```sh
python examples/finance_trace.py
uwc demo-output/finance.xlsx --trace 'Summary!B3'
uwc demo-output/finance.xlsx --trace 'Inputs!B2'
```

The first trace follows annual payments through the monthly payment formula. The second lists formulas that reference the interest rate. To inspect tokens, argument positions and cell references for every formula, omit `--trace` and use `--output audit.json`.

```text
Summary!B3  =B2*12  [uncached]
  Summary!B2  =PMT(AnnualRate/12,Inputs!B3,-Inputs!B4)  [uncached]
    PMT  rate=AnnualRate/12, nper=Inputs!B3, pv=-Inputs!B4
    AnnualRate -> Inputs!B2
    Inputs!B2 = 0.06
    Inputs!B3 = 36
    Inputs!B4 = 12000
```

The trace and default audit inspect static references. Only the extended report requests recalculation. Linked workbooks stay closed. See the [supported functions and limits](docs/formulas.md).

## Development setup

From the repository root, use Python 3.11 or newer. The examples below use Python 3.12.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev,pandas]'
python examples/demo.py
python examples/approval.py
uwc fixtures/dev/dispatch.xlsx --bounded --timeout 30 --output demo-output/bounded.json
uwc fixtures/dev/dispatch.xlsx --output demo-output/full.json --csv-dir demo-output/tables
python -m pytest -q
python -m mypy src
python -m ruff check .
python -m evaluation.run
```

For just the library and CLI use `python -m pip install .`. The demo uses only core dependencies. It creates `demo-output/audit.json`, three CSV files and an in-memory SQLite database. It prints the closing quantity, its original address and four review warnings. The output folder is disposable. Install the optional pandas extra to enable `dataframe`.

For input from other people, use the optional POSIX `--bounded` audit worker. This starts an isolated Python interpreter in a private temporary directory. It limits wall time, CPU time and audit output size. Only Linux applies an address-space ceiling. It inherits the caller's user and filesystem privileges. Use stronger OS isolation for an upload service. This mode supports one optional schema file and either a JSON audit or a text trace.

The CLI emits JSON to stdout by default. Add `--schema path/to/schema.json` for **one contract applied to every detected table**. Use a Python selector for heterogeneous workbooks. Exit status 0 means no error findings. Status 1 means a compilation with validation errors was still exported. Status 2 means input, configuration, argument or I/O failure. Check warnings even after a successful exit. Use a fresh output directory per run, as the CLI replaces matching filenames and leaves unrelated files in place. The CLI checks for collisions with the workbook, schema and other destinations before publishing. It replaces each file atomically. Multiple files do not share one transaction.

## Read a value and inspect the evidence

```python
from pathlib import Path
from workbook_compiler import Schema, compile_workbook

stock = Schema.load(Path("examples/dispatch.json"))
result = compile_workbook(
    "fixtures/dev/dispatch.xlsx",
    schema=lambda t: stock if any(c.label == "Stock / Open" for c in t.columns) else None,
)
for finding in result.findings:
    print(finding.severity, finding.code, finding.location)
value = result.normalized[0].records[0]["closing"]
assert value.value == 5
assert result.raw.lookup(value.ref).lexical == "5"
print(result.raw.sha256, value.ref.sheet, value.ref.cell)  # Dispatch D4
```

For a two-row or two-column table, check `ambiguous_orientation` before using the records. If you already know the orientation, import `Labels` from `workbook_compiler.structure` and pass `strategies=(Labels(),)` for a header row or `strategies=(Labels(True),)` for a header column.

Inspect `result.parsed.tables` for ranked layout proposals, header paths, original row roles and inferred column profiles. `result.parsed.metadata` holds occupied cells outside parsed tables. `result.parsed.relationships` lists candidate equal identifier domains. There are no automatic joins. The source file remains the authoritative archive.

## Apply and approve a mapping

A schema is a named, versioned sequence of fields. Each field has a canonical identifier, an expected kind and optional aliases, uniqueness, unit and currency constraints. Supported kinds are `text`, `number`, `boolean`, `date`, `time` and `duration`. Fields are required by default. `required=false` permits absence and null values. A numeric field can specify `"total_tolerance": "0.01"` for absolute reconciliation tolerance in the stored units. Exact equality is the default. Each subtotal uses the units and currencies in its own group. A grand total across mixed units remains unchecked. Matching folds case and separators, retaining currency and percent markers. A hierarchical label uses the entire path joined by ` / `. Canonical matches are one-to-one. Unknown columns remain available under generated keys. Ambiguity and drift produce errors. Values retain source types, scale and units.

```python
from pathlib import Path
from workbook_compiler import Registry, compile_workbook
from workbook_compiler.extensions.finance import STATEMENT

path = Path("fixtures/dev/statement.xlsx")
first = compile_workbook(path, schema=STATEMENT)
table, = first.parsed.tables
print([(i, c.label, c.profile) for i, c in enumerate(table.columns)])
# After checking both columns, persist the complete approved mapping.
registry = Registry(Path("demo-output/approvals.sqlite"))
registry.approve("sample-ledger", table, STATEMENT, {"line_item": 0, "amount": 1})
options = dict(schema=STATEMENT, registry=registry, source="sample-ledger")
assert compile_workbook(path, **options).valid
changed = compile_workbook("fixtures/dev/statement-v2.xlsx", **options)
assert any(f.code == "schema_drift" for f in changed.findings)
assert not changed.normalized[0].bindings
```

Run the demo first to create the directory. The caller supplies a stable identity per dataset, such as a trusted feed name. For multiple tables pass `source=lambda t: ...` with unique identities per schema. Approval indexes are zero-based in parsed column order. Each approval appends a revision, and the newest binding set takes effect atomically. Inspect `registry.history("sample-ledger", "statement")` for the ordered decisions. Pass `reviewer`, `rationale` and `expected_revision` to `approve` to document review and reject stale updates. Use revision 0 for an initial approval. A stale write raises `workbook_compiler.registry.ApprovalConflict`. Review the new signature before retrying. Compiled datasets record the applied source identity and revision. Opening a v0.1 database migrates the existing approvals to revision 1 and archives its old table. Back up the database first and avoid running different versions against the same file. Omitted fields remain unbound. On drift inspect the new headers, types and units before approving again. Never derive approval authority from uploaded contents.

## Choose an output

|Function in `workbook_compiler.outputs`|Result and trade-off|
|---|---|
|`audit(result)`|Versioned JSON string containing raw, parsed, normalized and findings. Decimal and duration values become strings, dates and times use ISO text, and the kind and original lexical representation disambiguate values.|
|`write_csv(dataset, Path(...))`|Quoted UTF-8 values only. Blanks and empty text can coincide. Dangerous formula-like text receives an apostrophe prefix.|
|`dataframe(dataset)`|Optional pandas DataFrame with object columns, preserving Python Decimal values.|
|`write_sqlite(result, connection)`|Append one observation per record and field to a fixed table, including digest, location, row role, kind and JSON scalar. Caller controls transactions and deduplication.|

Row projections include inferred totals. Explicit Excel totals rows remain in metadata. Filter using `dataset.roles` before aggregating. Check `result.valid` and review findings before loading downstream tables. Warnings can indicate a provisional orientation or an unverified formula. Validation alone cannot certify that an inferred structure is correct.

## Learn and reproduce

- [Architecture, contracts and decisions](docs/architecture.md) includes a sequence diagram, extension example and debugging walkthrough.
- [Release 0.2 results](docs/release-0.2.md) and [adversarial QA votes](docs/review.md) cover the previous release.
- [Baseline evaluation report](docs/evaluation.md) defines the measured denominators and explains failures. [Machine-readable results](evaluation/results.json) include source hashes.
- [Limitations, security and roadmap](docs/operations.md) explains support boundaries and follow-up work.
- [Study guide](docs/questions.md) and [separate answers](docs/answers.md) build from tracing one value to redesigning the system.
- [Synthetic development generator](tests/synthetic.py) can recreate development inputs with `python -m tests.synthetic`. Pytest never reads the held-out corpus. Leave the frozen evaluation inputs intact for reproducible scoring.

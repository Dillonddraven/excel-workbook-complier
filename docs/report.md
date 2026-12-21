# Reviewing a workbook

Run `uwc model.xlsx --report review` and open `review/audit-report.html` in a browser with JavaScript enabled. The dashboard works from disk without a server or internet connection. Use a new output directory under a trusted parent on every run. The original workbook stays unchanged.

## Walkthrough

1. **Overview** shows review candidates, frequently referenced cells and calculation coverage. Follow a source address into Trace.
2. **Trace** shows direct inputs, direct users, a [syntax tree](calculation.md), the original formula and saved and computed values. Search by exact sheet name and uppercase A1 address, such as `Financing!B5`. Follow links one step at a time. Check [partial coverage](graph.md) before relying on an empty list.
3. **Patterns** groups formulas by relative references. Inspect outliers, hardcoded replacements, cycles, connected components, sheet consumers and terminal outputs. A legitimate period boundary can trigger a flag.
4. **Assumptions** lists possible inputs identified from references, labels and financial argument positions. Embedded numeric expressions may represent conventions such as months per year. Verify each one.
5. **Financials** attaches periods, units and cell references to [recognized metrics](metrics.md). A missing check means the operands may be absent. Inspect both failures and reviews.
6. **Calculation** compares supported results with Excel caches. An unavailable comparison cannot establish agreement. Confirm consequential numbers in the source application.
7. **Scenarios** compares each case to the recalculated base. Use `--scenarios cases.json` to supply inputs. Only numeric source cells can be overridden. Bars show absolute movements in stored units. Compare like units.
8. **Changes** compares `--compare earlier.xlsx` against the current input by sheet name and coordinate. Cell changes, structural changes and changed recalculated results are separate. Inserting rows or renaming a sheet may produce many changes. A result comparison requires a formula at that coordinate in both files.

The scenario file is a UTF-8 JSON object with 1 to 20 named cases, 1 to 100 decimal strings per case and a total size up to 64 KiB. Duplicate keys are rejected.

```json
{"Higher rate":{"Financing!B3":"0.075"},"Lower rate":{"Financing!B3":"0.055"}}
```

## Automation

```python
from pathlib import Path
from workbook_compiler import compile_workbook
from workbook_compiler.report import build_report, read_scenarios, write_report

folder = Path("demo-output")
report = build_report(
    compile_workbook(folder / "Parkview.xlsx"),
    baseline=compile_workbook(folder / "Original.xlsx"),
    scenarios=read_scenarios(folder / "scenarios.json"),
)
write_report(report, folder / "python-review")
print([row for row in report["checks"] if row["status"] == "fail"])
```

Report version 1 writes one JSON file for each key below. Preserve numeric strings when importing. The embedded dashboard contains a subset for interactive use.

| Files without the .json extension | Contents |
| --- | --- |
| summary, workbook, cells | Source fingerprint, original evidence, findings and cell lookup |
| tables, layout, lineage | Normalized records, layout decisions and per-field source references |
| formulas, syntax-trees, dependency-graph | Tokens and spans, parsed structure, relationships and coverage |
| assumptions, anomalies | Candidates with evidence and confidence |
| financial-metrics, checks | Periods, units, source amounts and reconciliation results |
| recalculation, sensitivity, comparison | Base results, scenarios and version differences |

## Deployment limits

Exit status 0 or 1 reflects validity of the current base audit. A failed identity, unsupported formula or incomplete graph can occur with status 0. Automation should separately evaluate checks, partial reasons, result statuses and missing coverage. Status 2 indicates a command or processing failure.

The report caps current formula count times the number of runs including the base at 250,000. Each scenario reruns the model. Large ranges and long chains can exhaust calculation work limits. Compare fewer scenarios or reduce the source model when coverage is incomplete. The final directory is limited to 128 MB including the HTML. On POSIX, `--bounded` also limits intermediate JSON to 64 MB, CPU time to 20 seconds and wall time to 30 seconds by default. See [operations](operations.md) for platform limits. The isolated container command only produces a default audit.

Treat the whole directory as sensitive. Hidden sheets, source formulas, metadata, baseline values and scenario inputs can be included. Keep it outside public repositories.

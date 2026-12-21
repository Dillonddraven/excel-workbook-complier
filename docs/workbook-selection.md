# Selecting workbook data

## Read-only XLSM and sheet selection

```python
from workbook_compiler import compile_workbook

rates = compile_workbook("Stress.xlsm", sheets=("IRD", "MSR Data"))
balances = compile_workbook("Portfolio.xlsx", exclude_sheets=("Instructions", "Review"))
```

The CLI accepts repeated `--sheet NAME` and `--exclude-sheet NAME` options, including with `--bounded`, `--trace` and `--report`. A comparison uses the same selection on both sides.

Names match case-insensitively. Worksheet order and the scope of local defined names follow the original workbook. Unknown names, conflicting selections and an empty result are errors. Omitted worksheet cells are skipped before parsing, profiling and tracing. Workbook-wide ZIP, shared string and sheet-count limits still apply. A reference to a skipped sheet remains unresolved. Include dependency sheets when you need recalculation. Sheet selection is for efficiency. Workbook-level names, metadata and package member names can still reveal information about omitted sheets.

A file labeled `.xlsm` can contain a VBA project. The reader leaves the binary untouched and records a warning. No macro or external workbook runs. Values populated by VBA may be stale. Macro packages disguised as XLSX remain rejected. The isolated stdin wrapper continues to assume XLSX.

## Signed columns

The key and alias matchers keep a leading sign on numeric labels, including Unicode minus. The text labels `-75`, `+75` and `75` remain three distinct keys. Simple positive Excel number formats beginning with an explicit plus also retain that sign. An ordinary positive number with General formatting has no recoverable plus sign. For named bindings use fields such as `Field("down_75", "number", aliases=("-75",))`. A matched pair of signed headings with numeric observations supplies orientation evidence.

## Right-hand summaries

```python
from workbook_compiler import Field, KeyValueBlock, Schema, compile_workbook

schema = Schema(
    "position", "1",
    (Field("assets", "number", ("Gross assets",)), Field("equity", "number")),
    block=KeyValueBlock("CPDM Summary", "G12:K15", value_offset=4),
)
result = compile_workbook("Portfolio.xlsx", schema=schema, sheets=("CPDM Summary",))
if result.valid:
    equity = result.normalized[0].records[0]["equity"]
    print(equity.value, equity.ref)
```

A block schema selects a single record in place of layout inference. Match field aliases against labels anywhere in the specified rectangle. Each value is on the same row. An offset of 4 maps a label in G to K. Omit the offset to accept exactly one occupied cell to the right before the next matching label or the block boundary. Multiple candidates, duplicate matches and missing required fields produce errors. Other occupied cells remain in metadata. Headers and values carry separate source references. Pass the schema directly, since a table selector runs after layout inference. Normalized observations retain stored values, including formula caches under the usual warnings.

An equivalent schema file for `uwc --schema position.json` or an Excel source in a report plan is shown below.

```json
{
  "name": "position",
  "version": "1",
  "block": {"sheet": "CPDM Summary", "bounds": "G12:K15", "value_offset": 4},
  "fields": [
    {"name": "assets", "kind": "number", "aliases": ["Gross assets"]},
    {"name": "equity", "kind": "number"}
  ]
}
```

## Banner dates

```python
from workbook_compiler import banner_metadata

for item in banner_metadata(rates, "IRD", before_row=12):
    print(item.kind, item.text, item.value, item.ref, item.value_ref)
```

The helper looks for English “As of” and “Week of” labels, either with the date in the same cell or next to a date on the right. Without an explicit cutoff, it scans through the first table header row, or the first 12 rows if no table was inferred. An explicit `before_row` is exclusive. It recognizes ISO, US month/day/year and common English month names. Unrecognized text is retained for review. Formula-built or generated banner values are skipped.

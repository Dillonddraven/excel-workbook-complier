# Release 0.3.0

This release improves extraction from everyday Excel files. It adds a conservative review mode and a disposable Linux container for local audits.

## What changed

- Worksheet table declarations determine boundaries before inference. Adjacent tables remain separate, and trailing empty template rows no longer become records. The original rectangle stays in `raw.sheets[].excel_tables`. Occupied cells in an explicit Excel totals row are kept in metadata because Excel supports multiple aggregation functions. Headerless tables require review. Duplicate parts, overlapping declarations and ranges beyond the grid budget are rejected.
- A uniform, non-default style across text headings gives that orientation additional weight when the next two populated records use different styles. This is a heuristic. An inline-string cell with no string element is blank. A stored empty string remains text.
- `--strict-layout` and `strict_layout=True` withhold weak candidates and near-tied orientations. Review `parsed.deferred` for bounds and proposals. Their occupied cells stay in metadata, and the run returns a validation error even when other tables are usable. Existing unclassified regions remain outside tables.
- The wire version remains 1.0 with additive fields. Strict consumers should allow the new arrays and the `excel_table` strategy. Check approved mappings after upgrade because corrected boundaries and strategies may require reapproval.

## Verification

The local Python 3.12 suite passed 169 tests. Type checking, lint, dependency consistency, both examples and frozen evaluations passed. A dependency audit of the seven installed core and optional runtime packages reported no known vulnerabilities at the time of the check.

Six local workbooks covered 18 sheets and 4,917 populated cells. The secondary reader agreed on all populated values and coordinates. All 6,057 observations across 850 records in 23 tables resolved to their source positions, including blanks. The default worker and in-process audits matched exactly. Review warnings remained. These are consistency checks on a convenience sample, without independent labels for all table boundaries. Private inputs, identities and output files are excluded.

A separate synthetic sheet with 10,000 records and five columns produced matching audits in both modes. The worker peaked at about 401 MiB of resident memory on macOS arm64. This is one measurement, with no guarantee of performance on other layouts.

### Frozen synthetic evaluation

The original and fresh samples from 0.2 are now both regression cases. The default results match 0.2.1 for every case, count and finding. Across 16 workbooks, default mode recovered all 16 expected tables, 105 expected body positions and 31 expected mappings. It also emitted one extra table from a block of notes. Strict mode emitted 14 correct tables and no extras, holding back two genuine tables and the notes block. All 170 populated cells remained accounted for in both modes.

See the [original results](../evaluation/regression-0.3.0.json) and [second sample](../evaluation/fresh-0.3.0.json). Each file includes strict-mode counts. Reproduce these checks in an installed development checkout.

```sh
python -m pytest -q
python -m ruff check .
python -m mypy src
python -m evaluation.check_release
python -m evaluation.run --fresh --strict-layout
python -m evaluation.check_workbooks --bounded fixtures/dev/*.xlsx
```

The last command is for trusted local files. It uses openpyxl for comparison and reports counts only. Exact comparisons may flag unsupported differences such as expanded shared formulas. The [operations guide](operations.md) covers isolated execution and limits.

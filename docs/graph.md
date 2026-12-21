# Review workbook dependencies

```python
from workbook_compiler import compile_workbook
from workbook_compiler.graph import analyze_graph

graph = analyze_graph(compile_workbook("model.xlsx"))
print(graph["dependents"].get("Inputs!B2", []))
print(graph["partial_reasons"])
```

The graph is JSON-serializable. Cell IDs use the actual worksheet name followed by `!` and the A1 address, including for hidden sheets. If a sheet name contains an exclamation mark, split at the last one.

| Field | What it reports |
| --- | --- |
| `precedents` | Cells referenced by each formula. Repeated references are deduplicated. |
| `dependents` | The inverse edges, including direct users of stored values and explicitly named blank cells. |
| `influence` | The number of distinct direct dependents per graph vertex. |
| `cycles` | Sets of mutually reachable formula cells, including single-cell self-references. Each set is sorted by cell ID. Its order does not represent an edge-by-edge path. |
| `fingerprints` | Hashes of the available token streams with relative A1 axes represented as offsets from their formula cells. |
| `partial`, `partial_reasons` | Formulas with incomplete static dependencies and the reasons. |
| `review_partial` | Sheets where a malformed or over-budget generated output footprint prevented constant review. |
| `anomalies` | Local deviations use `formula_pattern_outlier` or `hardcoded_replacement`, with neighboring formulas as evidence. |
| `assumptions` | Candidate numeric inputs with a value, inferred financial role, confidence and source evidence. |

## Dependency coverage

The graph retains single-cell references even when the referenced position is empty. A multi-cell rectangle is represented by its occupied cells. The parser carries whole rows and columns as bounds, and the graph scans the narrower of two occupied-cell slices sorted by row and column. Each formula can scan up to 25,000 range candidates. A workbook can scan up to 500,000 candidates and add up to 100,000 range-derived edges. An exceeded budget marks the affected formula in `partial_reasons`. Explicit single-cell references still appear after a range budget is exhausted. Treat influence counts and cycle coverage as incomplete when `partial` has entries.

The graph inherits parser limitations for dynamic addresses, indirect or unresolved defined names, structured references, external workbooks, multi-sheet spans and unsupported syntax. Static references may include branches Excel would skip. For generated array and data-table formulas the graph marks the anchor and direct consumers of multi-cell output regions partial and excludes cached values in known output footprints from constant review. This includes reads of positions missing from the worksheet XML. An invalid extent or more than 256 multi-cell regions makes coverage uncertain for the sheet. The graph does not reconstruct spill output dependencies. Raw formulas without a token stream carry a partial reason and have no fingerprint.

## Formula patterns

A relative cell, row or column reference is normalized against the formula cell. Anchors, explicit sheet targets, defined name targets, reference shapes, literals and operators stay in the fingerprint. Function spelling is case-insensitive. Formatting spaces around operators are removed, while spaces used for reference intersection are preserved. Fingerprints measure copied patterns and do not test algebraic equivalence.

The reviewer checks up to four contiguous comparable formula cells in each direction along a row and column. A candidate needs at least three matching peers and a 75% local majority. A majority on both sides supports medium confidence. One-sided evidence is low confidence and common summary labels can suppress it. Blank cells and formulas with unresolved syntax break the comparison. Replacements are flagged for stored numeric, Boolean, date or time values. A model may legitimately contain an exception, starting balance or manual override at a flagged cell.

## Financial assumptions

The reviewer considers stored numeric values with evidence from a recognized adjacent financial label or from selected argument positions of financial functions. A directly supplied argument corroborated by a compatible nearby label receives high confidence. A direct financial argument or a recognized label with a known dependent can support medium confidence. Literal scaling, a partial source formula, or a label alone on an input-oriented sheet supports low confidence. Conflicting roles supported by financial usage are reported as ambiguous. Evidence includes formula and argument names, label locations or direct dependent IDs as available.

The heuristics do not trace financial roles through chains of intermediate formulas. They do not treat range-valued cash flow or date arguments as assumptions, and they do not extract embedded numeric literals from formulas.

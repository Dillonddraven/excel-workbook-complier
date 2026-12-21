"""Bounded static workbook dependencies and model review evidence."""

from __future__ import annotations

import hashlib
import json
import re
from bisect import bisect_left
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TypedDict

from openpyxl.utils import column_index_from_string, coordinate_to_tuple

from .generated import GENERATED_TYPES as _GENERATED_TYPES
from .generated import Footprint
from .graph_review import Anomaly, Assumption, find_anomalies, find_assumptions
from .model import Compilation, Formula, FormulaReference, Sheet


class Graph(TypedDict):
    precedents: dict[str, list[str]]
    dependents: dict[str, list[str]]
    cycles: list[list[str]]
    terminal_formulas: list[str]
    sheet_consumers: dict[str, list[str]]
    components: list[list[str]]
    fingerprints: dict[str, str]
    partial: list[str]
    partial_reasons: dict[str, list[str]]
    influence: dict[str, int]
    review_partial: list[str]
    anomalies: list[Anomaly]
    assumptions: list[Assumption]


_RANGE_SCAN_LIMIT = 500_000
_FORMULA_RANGE_SCAN_LIMIT = 25_000
_RANGE_EDGE_LIMIT = 100_000
_GENERATED_SCAN_LIMIT = 500_000


@dataclass
class _SheetIndex:
    rows: list[tuple[int, int, str]]
    columns: list[tuple[int, int, str]]

    @classmethod
    def build(cls, sheet: Sheet) -> _SheetIndex:
        rows = sorted(
            (cell.row, cell.column, f"{sheet.name}!{addr}")
            for addr, cell in sheet.cells.items()
            if cell.occupied
        )
        return cls(rows, sorted((col, row, key) for row, col, key in rows))

    def query(
        self, first: str, last: str
    ) -> tuple[list[tuple[int, int, str]], int, int, int, int]:
        top, left = coordinate_to_tuple(first)
        bottom, right = coordinate_to_tuple(last)
        row_start = bisect_left(self.rows, (top,))
        row_stop = bisect_left(self.rows, (bottom + 1,))
        col_start = bisect_left(self.columns, (left,))
        col_stop = bisect_left(self.columns, (right + 1,))
        if row_stop - row_start <= col_stop - col_start:
            return self.rows, row_start, row_stop, left, right
        return self.columns, col_start, col_stop, top, bottom


_AXIS = re.compile(r"(\$?[A-Z]{1,3})?(\$?[1-9][0-9]*)?")


def _axis(axis: str | None, origin: int, *, column: bool = False) -> int | None:
    if axis is None:
        return None
    absolute = axis.startswith("$")
    value = axis.removeprefix("$")
    number = column_index_from_string(value) if column else int(value)
    # An absolute coordinate is positive. The paired flag in _endpoint
    # distinguishes it from a positive relative offset.
    return number if absolute else number - origin


def _endpoint(
    address: str, row: int, col: int
) -> tuple[bool, int | None, bool, int | None]:
    match = _AXIS.fullmatch(address)
    assert match is not None  # The formula parser already validated this reference.
    c, r = match.groups()
    return (
        bool(r and r.startswith("$")),
        _axis(r, row),
        bool(c and c.startswith("$")),
        _axis(c, col, column=True),
    )


def _reference_key(
    ref: FormulaReference, kind: str, text: str, row: int, col: int
) -> tuple[object, ...]:
    if kind == "defined_name":
        return kind, text.casefold(), ref.sheet, ref.first, ref.last
    _, bang, area = text.rpartition("!")
    return (
        kind,
        ref.sheet if bang else None,
        tuple(_endpoint(end, row, col) for end in area.upper().split(":")),
    )


def _fingerprint(formula: Formula) -> str:
    """Hash the parsed expression with references relative to its source cell."""
    row, col = coordinate_to_tuple(formula.source.cell)
    refs = {ref.token_index: ref for ref in formula.references}
    tokens: list[tuple[object, ...]] = []
    for i, token in enumerate(formula.tokens):
        if token.kind == "whitespace":
            if 0 < i < len(formula.tokens) - 1:
                left, right = formula.tokens[i - 1], formula.tokens[i + 1]
                # Spaces between possible reference expressions can be Excel's
                # intersection operator. Formatting around operators is immaterial.
                if (i - 1 in refs or left.kind.endswith("_close")) and (
                    i + 1 in refs
                    or right.kind in {"paren_open", "function", "financial_function"}
                ):
                    tokens.append(("intersection",))
            continue
        if i in refs:
            tokens.append(_reference_key(refs[i], token.kind, token.text, row, col))
        else:
            value = token.text if token.kind == "text" else token.text.upper()
            tokens.append((token.kind, value))
    payload = json.dumps(tokens, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def _cycles(
    precedents: dict[str, list[str]], dependents: dict[str, list[str]]
) -> list[list[str]]:
    """Find strongly connected formula components without Python recursion."""
    visited: set[str] = set()
    finished: list[str] = []
    for node in precedents:
        if node in visited:
            continue
        visited.add(node)
        stack: list[tuple[str, Iterator[str]]] = [(node, iter(precedents[node]))]
        while stack:
            source, parents = stack[-1]
            parent = next(parents, None)
            if parent is None:
                finished.append(source)
                stack.pop()
            elif parent in precedents and parent not in visited:
                visited.add(parent)
                stack.append((parent, iter(precedents[parent])))

    visited.clear()
    cycles = []
    for node in reversed(finished):
        if node in visited:
            continue
        visited.add(node)
        pending = [node]
        component = []
        while pending:
            current = pending.pop()
            component.append(current)
            for dependent in dependents.get(current, ()):
                if dependent not in visited:
                    visited.add(dependent)
                    pending.append(dependent)
        if len(component) > 1 or node in precedents[node]:
            cycles.append(sorted(component))
    return sorted(cycles)


def _groups(
    precedents: dict[str, list[str]], dependents: dict[str, list[str]]
) -> list[list[str]]:
    """Weak components, including isolated formulas, without joining on labels."""
    groups = []
    visited: set[str] = set()
    for start in precedents:
        if start in visited:
            continue
        pending = [start]
        visited.add(start)
        group = []
        while pending:
            key = pending.pop()
            group.append(key)
            for peer in precedents.get(key, []) + dependents.get(key, []):
                if peer not in visited:
                    visited.add(peer)
                    pending.append(peer)
        groups.append(sorted(group))
    return sorted(groups, key=lambda group: -len(group))


def analyze_graph(result: Compilation) -> Graph:
    """Build JSON-safe dependencies and review findings from compiled evidence."""
    sheets = {sheet.name: sheet for sheet in result.raw.sheets}
    formulas = {f"{f.source.sheet}!{f.source.cell}": f for f in result.formulas}
    raw_formulas = {
        f"{sheet.name}!{addr}": cell.formula_attributes.get("t", "")
        for sheet in sheets.values()
        for addr, cell in sheet.cells.items()
        if cell.formula is not None
    }
    precedents: dict[str, list[str]] = {}
    dependents: dict[str, list[str]] = {}
    fingerprints: dict[str, str] = {}
    partial: dict[str, list[str]] = {}
    indexes: dict[str, _SheetIndex] = {}
    footprints = {s.name: Footprint(s) for s in sheets.values()}
    generated: dict[str, set[str] | None] = {}
    remaining = _GENERATED_SCAN_LIMIT
    for s in sheets.values():
        fp = footprints[s.name]
        if fp.unknown:
            generated[s.name] = None
        elif fp.areas:
            targets = {
                f"{s.name}!{a}"
                for a, c in s.cells.items()
                if c.occupied and fp.contains(c.row, c.column)
            }
            remaining -= len(targets)
            generated[s.name] = targets if remaining >= 0 else None
    scans_left, edges_left = _RANGE_SCAN_LIMIT, _RANGE_EDGE_LIMIT
    for key in sorted(raw_formulas.keys() | formulas.keys()):
        formula = formulas.get(key)
        reasons = set(formula.limitations if formula else ("missing_formula_analysis",))
        if raw_formulas.get(key) in _GENERATED_TYPES:
            reasons.add("generated_formula_outputs")
        inputs: set[str] = set()
        if formula:
            if formula.tokens:
                fingerprints[key] = _fingerprint(formula)
            elif not reasons:
                reasons.add("missing_formula_tokens")
            ranges = set()
            # Keep explicit cell references even when range expansion runs out.
            for ref in formula.references:
                top, left = coordinate_to_tuple(ref.first)
                bottom, right = coordinate_to_tuple(ref.last)
                if footprints[ref.sheet].intersects(left, top, right, bottom):
                    reasons.add("generated_formula_outputs")
                if ref.first == ref.last:
                    inputs.add(f"{ref.sheet}!{ref.first}")
                else:
                    ranges.add((ref.sheet, ref.first, ref.last))
            formula_scans_left = _FORMULA_RANGE_SCAN_LIMIT
            for sheet, first, last in sorted(ranges):
                if sheet not in indexes:
                    indexes[sheet] = _SheetIndex.build(sheets[sheet])
                rows, start, stop, low, high = indexes[sheet].query(first, last)
                count = min(stop - start, scans_left, formula_scans_left)
                scans_left -= count
                formula_scans_left -= count
                if count < stop - start:
                    reasons.add("range_scan_limit")
                for index in range(start, start + count):
                    _, axis, target = rows[index]
                    if low <= axis <= high and target not in inputs:
                        if not edges_left:
                            reasons.add("range_edge_limit")
                            break
                        inputs.add(target)
                        edges_left -= 1
        precedents[key] = sorted(inputs)
        for target in precedents[key]:
            dependents.setdefault(target, []).append(key)
        if reasons:
            partial[key] = sorted(reasons)
    affected: dict[str, set[str]] = {s: set() for s in sheets}
    for key, f in formulas.items():
        for ref in f.references:
            if ref.sheet != f.source.sheet:
                affected[ref.sheet].add(key)
    return {
        "components": _groups(precedents, dependents),
        "terminal_formulas": sorted(precedents.keys() - dependents.keys()),
        "sheet_consumers": {name: sorted(ids) for name, ids in affected.items()},
        "precedents": precedents,
        "dependents": dict(sorted(dependents.items())),
        "cycles": _cycles(precedents, dependents),
        "fingerprints": fingerprints,
        "partial": list(partial),
        "partial_reasons": partial,
        "influence": {
            key: len(dependents.get(key, ()))
            for key in sorted(precedents.keys() | dependents.keys())
        },
        "review_partial": sorted(
            sheet for sheet, cells in generated.items() if cells is None
        ),
        "anomalies": find_anomalies(result, fingerprints, partial, generated),
        "assumptions": find_assumptions(result, dependents, partial, generated),
    }

"""Readable, bounded dependency walks over the same evidence as the JSON audit."""

import re
from collections.abc import Iterator

from openpyxl.utils import coordinate_to_tuple

from .model import Compilation, FormulaReference, Ref, Sheet, address


def _display(value: object) -> str:
    # Escape control characters in workbook text sent to a terminal.
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in str(value))


def _label(ref: Ref) -> str:
    name = _display(ref.sheet)
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9.]*", name):
        name = "'" + name.replace("'", "''") + "'"
    return f"{name}!{ref.cell}"


def _target(sheets: dict[str, Sheet], location: str) -> Ref:
    name, sep, coord = location.rpartition("!")
    if name.startswith("'") and name.endswith("'"):
        name = name[1:-1].replace("''", "'")
    sheet = next((s for s in sheets if s.casefold() == name.casefold()), None)
    if (
        not sep
        or not sheet
        or not re.fullmatch(r"\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}", coord)
    ):
        raise ValueError("Expected an existing worksheet and cell, e.g. Summary!B5")
    cell = coord.upper().replace("$", "")
    row, col = coordinate_to_tuple(cell)
    if row > 1048576 or col > 16384:
        raise ValueError("Trace location outside Excel grid")
    return Ref(sheet, cell)


def _contains(ref: FormulaReference, row: int, col: int) -> bool:
    top, left = coordinate_to_tuple(ref.first)
    bottom, right = coordinate_to_tuple(ref.last)
    return top <= row <= bottom and left <= col <= right


class _Truncated(Exception):
    pass


def trace_formula(result: Compilation, location: str) -> str:
    """Follow static inputs and list direct dependents, even for a non-formula input."""
    sheets = {s.name: s for s in result.raw.sheets}
    target = _target(sheets, location)
    formulas = {f.source: f for f in result.formulas}
    lines = ["Static references only. Formula caches may be stale."]
    seen: set[Ref] = set()
    active: set[Ref] = set()
    work = 500_000
    output = 128_000

    def emit(line: str) -> None:
        nonlocal output
        output -= len(line) + 1
        if output < 0 or len(lines) >= 500:
            raise _Truncated
        lines.append(line)

    def members(area: FormulaReference) -> Iterator[Ref]:
        nonlocal work
        if area.first == area.last:
            yield Ref(area.sheet, area.first)
            return
        cells = sheets[area.sheet].cells
        top, left = coordinate_to_tuple(area.first)
        bottom, right = coordinate_to_tuple(area.last)
        size = (bottom - top + 1) * (right - left + 1)
        work -= min(size, len(cells))
        if work < 0:
            raise _Truncated
        if size <= len(cells):
            keys = (
                address(r, c)
                for r in range(top, bottom + 1)
                for c in range(left, right + 1)
            )
        else:
            keys = (
                a
                for a, c in cells.items()
                if top <= c.row <= bottom and left <= c.column <= right
            )
        for key in keys:
            if key in cells and cells[key].occupied:
                yield Ref(area.sheet, key)

    def visit(ref: Ref, depth: int) -> None:
        prefix = "  " * depth
        label = prefix + _label(ref)
        if ref in seen:
            emit(label + (" [cycle]" if ref in active else " [shown above]"))
            return
        if depth > 32:
            emit(label + " [depth limit]")
            return
        seen.add(ref)
        cell = sheets[ref.sheet].cells.get(ref.cell)
        formula = formulas.get(ref)
        if not formula:
            value = (
                "[blank]" if not cell or cell.value is None else _display(cell.value)
            )
            emit(f"{label} = {value}")
            return
        active.add(ref)
        expr = formula.expression or (cell.formula if cell else "") or ""
        cached = (
            "uncached"
            if cell is None or cell.value is None
            else "cached " + _display(cell.value)
        )
        emit(f"{label}  {_display(expr)}  [{cached}]")
        if formula.shared_origin:
            emit(prefix + "  Shared from " + _label(formula.shared_origin))
        for call in formula.financial_calls:
            parts = [
                a.role + "=" + (_display(expr[a.start : a.end].strip()) or "[omitted]")
                for a in call.arguments
            ]
            emit(prefix + "  " + call.name + "  " + ", ".join(parts))
        if formula.limitations:
            emit(prefix + "  Partial trace: " + ", ".join(formula.limitations))
        for area in formula.references:
            token = formula.tokens[area.token_index]
            if token.kind == "defined_name":
                destination = _label(Ref(area.sheet, area.first))
                if area.first != area.last:
                    destination += ":" + area.last
                emit(prefix + "  " + _display(token.text) + " -> " + destination)
            elif area.first != area.last:
                emit(
                    prefix
                    + "  "
                    + _display(formula.tokens[area.token_index].text)
                    + " [occupied cells]"
                )
            for child in members(area):
                visit(child, depth + 1)
        active.remove(ref)

    try:
        visit(target, 0)
    except _Truncated:
        lines.append("[Trace truncated. See the JSON audit for all static ranges.]")
    row, col = coordinate_to_tuple(target.cell)
    users = [
        f.source
        for f in result.formulas
        if any(a.sheet == target.sheet and _contains(a, row, col) for a in f.references)
    ]
    labels = ", ".join(_label(u) for u in users[:20]) or "none found"
    if len(users) > 20:
        labels += f" (+{len(users) - 20} more)"
    lines.append("Direct dependents: " + labels)
    if any(f.limitations for f in result.formulas):
        lines.append(
            "Some dependencies could not be resolved. See formula_trace_partial in the audit."
        )
    return "\n".join(lines)

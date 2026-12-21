"""Explicit, label-anchored summaries and dated banner evidence."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

from .generated import Footprint
from .ingest import InputError, Limits, bounds
from .model import (
    Book,
    Cell,
    Column,
    Compilation,
    Finding,
    Parsed,
    Ref,
    Row,
    Table,
    address,
)
from .schema import Schema
from .semantics import observe, profile


def parse_block(
    book: Book, schema: Schema, issues: list[Finding], limits: Limits
) -> Parsed:
    spec = schema.block
    if not spec:
        raise ValueError("Missing block definition")
    sheet = next(
        (s for s in book.sheets if s.name.casefold() == spec.sheet.casefold()), None
    )
    if not sheet:
        raise InputError(f"Block sheet {spec.sheet!r} is absent or filtered")
    left, top, right, bottom = bounds(spec.bounds)
    if (
        not (1 <= left < right <= 16384 and 1 <= top <= bottom <= 1048576)
        or (bottom - top + 1) * (right - left + 1) > limits.grid
    ):
        raise InputError("Invalid block bounds or grid limit exceeded")
    rows: dict[int, list[Cell]] = {}
    for cell in sheet.cells.values():
        if cell.occupied and top <= cell.row <= bottom and left <= cell.column <= right:
            rows.setdefault(cell.row, []).append(cell)
    columns = []
    values = []
    used: set[Ref] = set()
    area = f"{address(top, left)}:{address(bottom, right)}"
    where = f"{sheet.name}!{area}"
    for r, row in sorted(rows.items()):
        row.sort(key=lambda c: c.column)
        anchors = [
            c
            for c in row
            if c.formula is None
            and isinstance(c.value, str)
            and any(f.matches(c.value) for f in schema.fields)
        ]
        for i, anchor in enumerate(anchors):
            label = str(anchor.value).strip()
            start = anchor.column
            stop = anchors[i + 1].column if i + 1 < len(anchors) else right + 1
            loc = Ref(sheet.name, address(r, start))
            if spec.value_offset is not None:
                target = start + spec.value_offset
            else:
                candidates = [c.column for c in row if start < c.column < stop]
                if len(candidates) != 1:
                    issues.append(
                        Finding(
                            "ambiguous_block_value",
                            f"{label} has {len(candidates)} possible values. Set value_offset or narrow the range.",
                            f"{sheet.name}!{loc.cell}",
                            "error",
                        )
                    )
                    continue
                target = candidates[0]
            if target >= stop:
                issues.append(
                    Finding(
                        "invalid_block_offset",
                        f"{label} would cross another label or the block boundary",
                        f"{sheet.name}!{loc.cell}",
                        "error",
                    )
                )
                continue
            ref = Ref(sheet.name, address(r, target))
            value = observe(sheet.cells.get(ref.cell), ref)
            columns.append(
                Column(label, (label,), (loc,), profile(label, [value], issues, where))
            )
            values.append(value)
            used.update((ref, loc))
    tables: tuple[Table, ...] = ()
    if columns:
        tables = (
            Table(
                sheet.name,
                area,
                "key_value",
                tuple(columns),
                (Row(tuple(values), "detail"),),
            ),
        )
    else:
        issues.append(
            Finding(
                "no_tables",
                "No unambiguous key-value pairs in schema block",
                where,
                "error",
            )
        )
    metadata = tuple(
        Ref(s.name, a)
        for s in book.sheets
        for a, c in s.cells.items()
        if c.occupied and Ref(s.name, a) not in used
    )
    return Parsed(tables, metadata)


@dataclass(frozen=True)
class Banner:
    kind: str
    text: str
    value: date | str | None
    ref: Ref
    value_ref: Ref | None


_MARKER = re.compile(r"\b(as\s+of|week\s+of)\b\s*[:–—-]?\s*", re.I)
_DATE = re.compile(
    r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}/\d{1,2}/\d{4}|[a-z]+\s+\d{1,2},?\s+\d{4}|\d{1,2}[- ][a-z]+[- ]\d{4})\b",
    re.I,
)


def _date(value: str) -> date | str | None:
    match = _DATE.search(value)
    if match:
        token = match[0].replace(",", "")
        for fmt in (
            "%Y-%m-%d",
            "%Y/%m/%d",
            "%m/%d/%Y",
            "%B %d %Y",
            "%b %d %Y",
            "%d %B %Y",
            "%d %b %Y",
            "%d-%b-%Y",
        ):
            try:
                return datetime.strptime(token, fmt).date()
            except ValueError:
                pass
    return value.strip() or None


def dated_banner(first: Cell, second: Cell) -> bool:
    """Two-part preamble with an explicit time label and a recognizable date."""
    if first.formula is not None or second.formula is not None:
        return False
    if not isinstance(first.value, str) or not _MARKER.fullmatch(first.value.strip()):
        return False
    return isinstance(second.value, date) or (
        isinstance(second.value, str) and isinstance(_date(second.value), date)
    )


def banner_metadata(
    result: Compilation, sheet: str | None = None, *, before_row: int | None = None
) -> tuple[Banner, ...]:
    """Return labeled date evidence above the first table, or a chosen row."""
    found = []
    sheets = [
        s
        for s in result.raw.sheets
        if sheet is None or s.name.casefold() == sheet.casefold()
    ]
    if not sheets:
        raise ValueError("Unknown banner sheet")
    if before_row is not None and before_row < 1:
        raise ValueError("before_row must be positive")
    for tab in sheets:
        generated = Footprint(tab)
        tops = [
            bounds(t.bounds)[1] for t in result.parsed.tables if t.sheet == tab.name
        ]
        # Inspect the first header row too in case the parser folded in a title.
        stop = before_row if before_row is not None else min(tops) + 1 if tops else 13
        rows: dict[int, list[Cell]] = {}
        for c in tab.cells.values():
            if c.row < stop and c.occupied:
                rows.setdefault(c.row, []).append(c)
        for r, row in sorted(rows.items()):
            row.sort(key=lambda c: c.column)
            for i, c in enumerate(row):
                if (
                    c.formula is not None
                    or generated.contains(r, c.column)
                    or not isinstance(c.value, str)
                ):
                    continue
                m = _MARKER.search(c.value)
                if m is None:
                    continue
                kind = "as_of" if m[1].lower().startswith("as") else "week_of"
                ref = Ref(tab.name, address(r, c.column))
                value = _date(c.value[m.end() :])
                value_ref = ref if value is not None else None
                if value is None and i + 1 < len(row):
                    neighbor = row[i + 1]
                    v = neighbor.value
                    if (
                        neighbor.formula is None
                        and not generated.contains(r, neighbor.column)
                        and (
                            isinstance(v, date)
                            or isinstance(v, str)
                            and _DATE.search(v)
                        )
                    ):
                        value = (
                            v.date()
                            if isinstance(v, datetime)
                            else v
                            if isinstance(v, date)
                            else _date(v)
                        )
                        value_ref = Ref(tab.name, address(r, neighbor.column))
                found.append(Banner(kind, c.value, value, ref, value_ref))
    return tuple(found)

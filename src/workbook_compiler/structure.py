"""Geometry, strategy dispatch and source-preserving table assembly."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Protocol

from .blocks import dated_banner
from .ingest import InputError, Limits
from .ingest import bounds as merge_bounds
from .model import (
    Book,
    Cell,
    Column,
    DeferredLayout,
    Finding,
    Parsed,
    Position,
    Proposal,
    Ref,
    Row,
    Sheet,
    Table,
    address,
)
from .semantics import evidence, observe, profile, relationships


@dataclass(frozen=True)
class Region:
    sheet: Sheet
    top: int
    left: int
    bottom: int
    right: int
    anchors: dict[Position, Position]

    def position(self, i: int, j: int, transpose: bool = False) -> Position:
        return (
            (self.top + j, self.left + i)
            if transpose
            else (self.top + i, self.left + j)
        )

    def shape(self, transpose: bool = False) -> Position:
        h, w = self.bottom - self.top + 1, self.right - self.left + 1
        return (w, h) if transpose else (h, w)

    def at(
        self, i: int, j: int, transpose: bool = False, merged: bool = False
    ) -> Cell | None:
        p = self.position(i, j, transpose)
        return self.sheet.cells.get(address(*(self.anchors.get(p, p) if merged else p)))


@dataclass(frozen=True)
class Layout:
    score: float
    transpose: bool = False
    depth: int = 1
    reason: str = "custom"
    before_penalty: float | None = None


class Strategy(Protocol):
    name: str

    def propose(self, region: Region) -> Layout | None: ...


def _groups(points: list[Position], axis: int) -> list[list[Position]]:
    result: list[list[Position]] = []
    last = -2
    for p in sorted(points, key=lambda x: x[axis]):
        if p[axis] > last + 1:
            result.append([])
        result[-1].append(p)
        last = p[axis]
    return result


def _regions(
    sheet: Sheet, anchors: dict[Position, Position], reserved: set[Position]
) -> list[Region]:
    points = [
        (c.row, c.column)
        for c in sheet.cells.values()
        if c.occupied and (c.row, c.column) not in reserved
    ]
    regions = []
    for band in _groups(points, 0):
        for strip in _groups(band, 1):
            for block in _groups(strip, 0):
                rows, cols = zip(*block)
                top, bottom, left, right = min(rows), max(rows), min(cols), max(cols)
                if left == right:
                    continue
                counts = Counter(rows)
                pairs: dict[int, list[int]] = {}
                for r, c in block:
                    if counts[r] == 2:
                        pairs.setdefault(r, []).append(c)
                while top < bottom:
                    if counts[top] == 1:
                        top += 1
                        continue
                    if top in pairs and bottom - top >= 2:
                        a, b = sorted(pairs[top])
                        if dated_banner(
                            sheet.cells[address(top, a)], sheet.cells[address(top, b)]
                        ):
                            top += 1
                            continue
                    break

                if top < bottom:
                    # A title can bridge otherwise separated strips or overhang the body.
                    for body in _groups([p for p in block if p[0] >= top], 1):
                        body_rows, body_cols = zip(*body)
                        if min(body_cols) < max(body_cols) and min(body_rows) < max(
                            body_rows
                        ):
                            regions.append(
                                Region(
                                    sheet,
                                    min(body_rows),
                                    min(body_cols),
                                    max(body_rows),
                                    max(body_cols),
                                    anchors,
                                )
                            )
    return regions


def _sections(region: Region, issues: list[Finding]) -> list[Region]:
    """Split page-like repetitions before a repeated heading can bias orientation."""
    for transpose in (False, True):
        h, w = region.shape(transpose)
        if h < 3:
            continue

        def labels(i: int) -> tuple[str, ...]:
            result = []
            for j in range(w):
                c = region.at(i, j, transpose)
                if (
                    not c
                    or c.formula
                    or not isinstance(c.value, str)
                    or not c.value.strip()
                ):
                    return ()
                result.append(c.value.strip().casefold())
            return tuple(result)

        first = labels(0)
        if not first or len(set(first)) < 2:
            continue
        repeats = [i for i in range(2, h) if labels(i) == first]
        if not repeats:
            continue
        starts = [0, *repeats]
        ends = [*repeats, h]
        sections = [(a, b) for a, b in zip(starts, ends, strict=True) if a + 1 < b]
        # The same field has to be numeric on both sides of every boundary.
        if not sections or not any(
            all(
                (c := region.at(i, j, transpose)) is not None
                and isinstance(c.value, Decimal)
                for a, b in sections
                for i in (a + 1, b - 1)
            )
            for j in range(w)
        ):
            continue
        where = f"{region.sheet.name}!{address(region.top, region.left)}"
        if region.anchors and any(
            region.position(i, j, transpose) in region.anchors
            for i in range(h)
            for j in range(w)
        ):
            issues.append(
                Finding(
                    "possible_repeat",
                    "Review repeated labels in a merged region",
                    where,
                )
            )
            return [region]
        issues.append(
            Finding(
                "repeated_header",
                "Review repeated sections. Trailing labels without data remain in metadata.",
                where,
            )
        )
        return [
            Region(
                region.sheet,
                *region.position(a, 0, transpose),
                *region.position(b - 1, w - 1, transpose),
                region.anchors,
            )
            for a, b in sections
        ]
    return [region]


def _record_shape(label: str) -> str:
    return re.sub(r"[A-Za-z]", "x", re.sub(r"[0-9]", "9", label.strip()))


def _metadata(region: Region) -> bool:
    """Require repeated key-like labels and avoid suppressing mixed record grids."""
    h, w = region.shape()
    if w != 2 or h < 2:
        return False
    hints = 0
    for i in range(h):
        a, b = region.at(i, 0), region.at(i, 1)
        if not a or not b or not isinstance(a.value, str) or a.formula or b.formula:
            return False
        text = a.value.strip()
        hints += bool(
            text.endswith(":")
            or re.fullmatch(r"[a-z]+(?: +[a-z]+)? +(?:by|on|at)", text, re.I)
        )
    return hints >= 2 and hints * 2 >= h


def _stacked(region: Region, transpose: bool) -> bool:
    """Look for two text tiers followed by a sustained type boundary."""
    h, w = region.shape(transpose)
    if h < 4 or w < 2:
        return False
    parents = []
    changed = 0
    descriptive = 0
    for j in range(w):
        a, b = region.at(0, j, transpose), region.at(1, j, transpose)
        if (
            not a
            or not b
            or a.formula
            or b.formula
            or not isinstance(a.value, str)
            or not isinstance(b.value, str)
        ):
            return False
        parent, leaf = a.value.strip(), b.value.strip()
        if not parent or not leaf:
            return False
        parents.append(parent.casefold())
        samples = [
            c.value
            for i in range(2, min(h, 10))
            if (c := region.at(i, j, transpose)) and c.value is not None
        ]
        # Explicit field roles can have the same shape as short identifiers.
        role_label = leaf.casefold() in {
            "id",
            "identifier",
            "code",
            "key",
            "name",
            "number",
        }
        if (
            not role_label
            and len(samples) >= 2
            and all(
                isinstance(v, str) and _record_shape(v) == _record_shape(leaf)
                for v in samples
            )
        ):
            return False
        if (
            len(samples) >= 2
            and len({type(v) for v in samples}) == 1
            and not isinstance(samples[0], str)
        ):
            if leaf.casefold() in {
                "unknown",
                "unavailable",
                "n/a",
                "none",
                "pending",
                "missing",
                "null",
                "-",
            }:
                return False
            changed += 1
            if len(parent) <= 3 and len(leaf) > len(parent) and leaf.isalpha():
                descriptive += 1
    repeated = len(set(parents)) < w
    return changed >= 2 and (repeated or descriptive >= 2)


def _merged_tier(region: Region, t: bool, i: int, w: int) -> str | None:
    """A spanning label alone cannot justify consuming a body record."""
    parents = [region.at(i, j, t, True) for j in range(w)]
    spanning = {id(a) for a, b in zip(parents, parents[1:]) if a is not None and a is b}
    if not spanning:
        return None
    occupied = [
        (j, c) for j in range(w) if (c := region.at(i + 1, j, t)) and c.occupied
    ]
    if not occupied or any(c.formula or c.storage == "e" for _, c in occupied):
        return None
    anchored = any(
        p is not None and p is region.at(i + 1, j, t, True)
        for j, p in enumerate(parents)
    )
    if len(occupied) < 2:
        # A single stored child can itself span multiple subcolumns.
        j, child = occupied[0]
        if not (
            anchored
            and isinstance(child.value, str)
            and id(parents[j]) in spanning
            and j + 1 < w
            and region.at(i + 1, j + 1, t, True) is child
        ):
            return None
    numeric = [(j, c.value) for j, c in occupied if not isinstance(c.value, str)]
    if numeric:
        # Only promote a numeric tier with strong, independent calendar evidence.
        years = [
            v
            for j, v in numeric
            if id(parents[j]) in spanning
            and isinstance(v, Decimal)
            and 1900 <= v <= 2100
            and v == int(v)
        ]
        if (
            anchored
            and len(years) == len(numeric) >= 2
            and len(set(years)) == len(years)
        ):
            return "year_tier"
        return None
    if not anchored:
        # A value below a stand-alone parent may already be a record.
        if any(id(parents[j]) not in spanning for j, _ in occupied):
            return "uncertain_body"
        return "unanchored_tier"
    return "merged"


def _close_scores(a: Layout, b: Layout) -> bool:
    if abs(a.score - b.score) < 0.08:
        return True
    return (
        a.before_penalty is not None
        and b.before_penalty is not None
        and abs(a.before_penalty - b.before_penalty) < 0.08
    )


def _styled_header(region: Region, transpose: bool) -> bool:
    """Look for a uniform heading style absent from two populated records."""
    h, w = region.shape(transpose)
    if h < 3:
        return False
    styles = {c.style for j in range(w) if (c := region.at(0, j, transpose))}
    if len(styles) != 1 or 0 in styles:
        return False
    for i in (1, 2):
        body = [
            c.style
            for j in range(w)
            if (c := region.at(i, j, transpose)) and c.occupied
        ]
        if len(body) < 2 or not styles.isdisjoint(body):
            return False
    return True


def _heading(cell: Cell) -> str:
    text = str(cell.value).strip()
    if (
        isinstance(cell.value, Decimal)
        and cell.value > 0
        and cell.number_format.lstrip().startswith(("+", '"+"', r"\+"))
    ):
        return "+" + text
    return text


def _shock_axis(region: Region, t: bool, first: list[Cell | None]) -> bool:
    """A matched pair of explicitly signed headings with numeric observations."""
    if len(first) < 3 or not first[0] or not isinstance(first[0].value, str):
        return False
    signed = set()
    for j, c in enumerate(first[1:], 1):
        if not c or c.formula:
            continue
        label = _heading(c).replace("−", "-").casefold()
        if not re.fullmatch(r"[+-]\d+(?:\.\d+)?\s*(?:bps?|%)?", label):
            continue
        if not any(
            (v := region.at(i, j, t)) and (isinstance(v.value, Decimal) or v.formula)
            for i in range(1, min(8, region.shape(t)[0]))
        ):
            continue
        if ("-" if label[0] == "+" else "+") + label[1:] in signed:
            return True
        signed.add(label)
    return False


class Labels:
    def __init__(self, transpose: bool = False):
        self.transpose = transpose
        self.name = "columns" if transpose else "rows"

    def propose(self, region: Region) -> Layout | None:
        t = self.transpose
        h, w = region.shape(t)
        first = [region.at(0, j, t) for j in range(w)]
        text = sum(isinstance(c.value, str) for c in first if c)
        if not text:
            return None
        depth = 1
        reason = "single"
        for i in range(min(4, h - 2)):
            tier = _merged_tier(region, t, i, w)
            if tier is None:
                break
            if tier == "uncertain_body":
                reason = tier
                break
            if reason in ("single", "merged"):
                reason = tier
            depth += 1
        if reason == "single" and _stacked(region, t):
            depth = 2
            reason = "unmerged_type_boundary"
        leaves = [region.at(depth - 1, j, t, True) for j in range(w)]
        coverage = (
            sum(
                isinstance(c.value, str)
                or (reason == "year_tier" and isinstance(c.value, Decimal))
                for c in leaves
                if c
            )
            / w
        )
        # A consistent type down each field is evidence for this orientation.
        homogeneous = 0.0
        for j in range(w):
            kinds = Counter(
                type(c.value)
                for i in range(depth, min(h, depth + 32))
                if (c := region.at(i, j, t)) and c.value is not None
            )
            if kinds and max(kinds.values()) * 2 > kinds.total():
                homogeneous += max(kinds.values()) / kinds.total()
        score = coverage * 0.55 + 0.35 * homogeneous / w + (0.25 if depth > 1 else 0)
        # Multi-character words and unit annotations favor descriptive headings
        # over short record identifiers. Never use dictionary order or float noise.
        labels = [c.value.strip() for c in leaves if c and isinstance(c.value, str)]
        if labels:
            descriptive = sum(bool(re.search(r"[^\W\d_]{3}", v)) for v in labels)
            score += 0.16 * descriptive / len(labels)
            score += 0.12 * any(any(evidence(v)) for v in labels)
        if (
            depth == 1
            and len(labels) == w
            and all(labels)
            and _styled_header(region, t)
        ):
            score += 0.35
            reason = "styled_header"
        if depth == 1 and _shock_axis(region, t, first):
            score = max(1.20, score)
            reason = "signed_axis"
        before_penalty = round(score, 6)
        if h == depth + 1 and w > 2:
            score -= 0.09
        return Layout(round(score, 6), t, depth, reason, before_penalty)


DEFAULT: tuple[Strategy, ...] = (Labels(), Labels(True))


def _aggregate_axis(region: Region, layout: Layout) -> bool:
    """Two or more numeric details with a final labeled total in the same field."""
    t = layout.transpose
    h, w = region.shape(t)
    if h - layout.depth < 3:
        return False
    last = region.at(h - 1, 0, t)
    if not last or str(last.value).strip().casefold() not in {
        "total",
        "grand total",
        "subtotal",
        "sub-total",
        "sub total",
    }:
        return False
    return any(
        all(
            (c := region.at(i, j, t)) and isinstance(c.value, Decimal)
            for i in range(layout.depth, h)
        )
        for j in range(1, w)
    )


def _assemble(
    reg: Region,
    layout: Layout,
    strategy: str,
    issues: list[Finding],
    proposals: tuple[Proposal, ...],
) -> Table:
    t, d = layout.transpose, layout.depth
    h, w = reg.shape(t)
    if not 1 <= d < h:
        raise ValueError("Strategy produced invalid header depth")
    name = reg.sheet.name
    bounds = f"{address(reg.top, reg.left)}:{address(reg.bottom, reg.right)}"
    location = f"{name}!{bounds}"
    rows = []
    for i in range(d, h):
        vals = []
        for j in range(w):
            pos = reg.position(i, j, t)
            ref = Ref(name, address(*pos))
            if pos in reg.anchors and pos != reg.anchors[pos]:
                issues.append(
                    Finding(
                        "merged_body",
                        "No imputation across merged body cells",
                        f"{name}!{ref.cell}",
                    )
                )
            vals.append(observe(reg.at(i, j, t), ref))
        token = str(vals[0].value).strip().casefold()
        role: Literal["detail", "subtotal", "total"] = (
            "subtotal"
            if re.fullmatch(r"sub[ -]?total", token)
            else "total"
            if token in ("grand total", "total")
            else "detail"
        )
        rows.append(Row(tuple(vals), role))
    columns = []
    seen = set()
    for j in range(w):
        path, headers = [], []
        for i in range(d):
            p = reg.position(i, j, t)
            ref = Ref(name, address(*reg.anchors.get(p, p)))
            if ref in headers:
                continue
            headers.append(ref)
            c = reg.at(i, j, t, True)
            if c and c.value is not None and str(c.value).strip():
                path.append(_heading(c))
            elif i == d - 1:
                issues.append(
                    Finding(
                        "missing_header", "Missing leaf label", f"{name}!{ref.cell}"
                    )
                )
        label = " / ".join(path)
        if label.casefold() in seen:
            issues.append(Finding("duplicate_header", label, location))
        seen.add(label.casefold())
        observations = [r.values[j] for r in rows if r.role == "detail"]
        columns.append(
            Column(
                label,
                tuple(path),
                tuple(headers),
                profile(label, observations, issues, f"{location} [{j + 1}]"),
            )
        )
    return Table(name, bounds, strategy, tuple(columns), tuple(rows), proposals)


def _declared(
    sheet: Sheet,
    anchors: dict[Position, Position],
    remaining: int,
    issues: list[Finding],
) -> tuple[list[Region], set[Position]]:
    """Reserve full Excel ranges before inferring any neighboring regions."""
    reserved: set[Position] = set()
    regions = []
    for definition in sheet.excel_tables:
        left, top, right, bottom = merge_bounds(definition.bounds)
        area = (bottom - top + 1) * (right - left + 1)
        if len(reserved) + area > remaining:
            raise InputError("Declared table area exceeds grid limit")
        where = f"{sheet.name}!{definition.bounds}"
        last = top
        for row in range(top, bottom + 1):
            for col in range(left, right + 1):
                pos = (row, col)
                if pos in reserved or pos in anchors:
                    raise InputError("Overlapping Excel table or merge")
                reserved.add(pos)
                cell = sheet.cells.get(address(row, col))
                if row <= bottom - definition.total_rows and cell and cell.occupied:
                    last = row
        if not definition.header_rows:
            issues.append(
                Finding(
                    "headerless_table",
                    "Retained as metadata for review",
                    where,
                    "error",
                )
            )
            continue
        if definition.total_rows:
            issues.append(
                Finding(
                    "excel_totals_row",
                    "Excel totals retained separately as metadata",
                    where,
                )
            )
        if last == top:
            issues.append(
                Finding("empty_table", "No populated records in declared table", where)
            )
            continue
        regions.append(Region(sheet, top, left, last, right, anchors))
    return regions, reserved


def parse(
    book: Book,
    issues: list[Finding],
    strategies: Sequence[Strategy] = DEFAULT,
    limits: Limits = Limits(),
    *,
    strict_layout: bool = False,
) -> Parsed:
    tables, metadata, deferred = [], [], []
    remaining = limits.grid
    label_budget = limits.expanded_bytes
    for sheet in book.sheets:
        anchors: dict[Position, Position] = {}
        for area in sheet.merges:
            left, top, right, bottom = merge_bounds(area)
            area_size = (bottom - top + 1) * (right - left + 1)
            remaining -= area_size
            anchor = sheet.cells.get(address(top, left))
            if anchor:
                label_budget -= len(str(anchor.value)) * area_size
                if label_budget < 0:
                    raise InputError("Merged text exceeds budget")
            if remaining < 0:
                raise InputError("Merged area exceeds grid limit")
            for r in range(top, bottom + 1):
                for c in range(left, right + 1):
                    if (r, c) in anchors:
                        raise InputError("Overlapping merged ranges")
                    anchors[r, c] = (top, left)
        used: set[str] = set()
        declared, reserved = _declared(sheet, anchors, remaining, issues)
        remaining -= len(reserved)
        candidates = declared.copy()
        for reg in _regions(sheet, anchors, reserved):
            h, w = reg.shape()
            remaining -= h * w
            if remaining < 0:
                raise InputError("Candidate area exceeds grid limit")
            if reserved and any(
                reg.position(i, j) in reserved for i in range(h) for j in range(w)
            ):
                issues.append(
                    Finding(
                        "overlapping_region",
                        "Review cells around Excel tables",
                        f"{sheet.name}!{address(reg.top, reg.left)}",
                        "error",
                    )
                )
                continue
            candidates.extend(
                _sections(reg, issues) if strategies is DEFAULT else [reg]
            )
        for index, reg in enumerate(candidates):
            where = f"{sheet.name}!{address(reg.top, reg.left)}"
            explicit = index < len(declared) and strategies is DEFAULT
            if not explicit and strategies is DEFAULT and _metadata(reg):
                issues.append(
                    Finding(
                        "likely_metadata",
                        "Repeated key-value labels. Retained outside tables.",
                        where,
                    )
                )
                continue
            options = (
                [("excel_table", Layout(1.0, reason="excel_table"))]
                if explicit
                else [
                    (s.name, option)
                    for s in strategies
                    if (option := s.propose(reg)) is not None
                ]
            )
            options.sort(key=lambda pair: -pair[1].score)
            if not options or options[0][1].score < 0.5:
                issues.append(
                    Finding("unclassified", "Insufficient header evidence", where)
                )
                continue
            # A numeric total provides a reviewable alternative to treating the
            # entire series as a single record. Never overrule a custom strategy.
            if strategies is DEFAULT and len(options) == 2:
                winner, alternative = options[0][1], options[1][1]
                if reg.shape(winner.transpose)[
                    0
                ] - winner.depth == 1 and _aggregate_axis(reg, alternative):
                    options.reverse()
                if (
                    _aggregate_axis(reg, options[0][1])
                    and reg.shape(options[1][1].transpose)[0] - options[1][1].depth == 1
                ):
                    issues.append(
                        Finding(
                            "aggregate_orientation",
                            "Prefer a checkable total over a single record. Review the alternative.",
                            where,
                        )
                    )
            strategy, layout = options[0]
            if layout.score < 0.75:
                issues.append(
                    Finding(
                        "weak_header",
                        "Provisional layout with limited header evidence",
                        where,
                    )
                )
            ambiguous = len(options) > 1 and _close_scores(layout, options[1][1])
            if ambiguous:
                issues.append(
                    Finding(
                        "ambiguous_orientation",
                        f"Provisional selection of {strategy}",
                        where,
                    )
                )
            if layout.reason in {
                "unmerged_type_boundary",
                "uncertain_body",
                "unanchored_tier",
                "year_tier",
            }:
                issues.append(
                    Finding(
                        "inferred_header_depth",
                        f"Review header depth {layout.depth} ({layout.reason})",
                        where,
                    )
                )
            proposals = tuple(
                Proposal(n, opt.score, opt.transpose, opt.depth, opt.reason)
                for n, opt in options
            )
            if strict_layout and (ambiguous or layout.score < 0.75):
                area = f"{address(reg.top, reg.left)}:{address(reg.bottom, reg.right)}"
                deferred.append(DeferredLayout(sheet.name, area, proposals))
                issues.append(
                    Finding(
                        "layout_review",
                        "Withheld until layout is reviewed",
                        f"{sheet.name}!{area}",
                        "error",
                    )
                )
                continue
            table = _assemble(reg, layout, strategy, issues, proposals)
            label_budget -= sum(len(col.label) for col in table.columns) * len(
                table.rows
            )
            if label_budget < 0:
                raise InputError("Projected header text exceeds budget")
            tables.append(table)
            used.update(ref.cell for col in table.columns for ref in col.headers)
            used.update(v.ref.cell for row in table.rows for v in row.values)
        leftovers = [
            Ref(sheet.name, a)
            for a, cell in sheet.cells.items()
            if cell.occupied and a not in used
        ]
        if leftovers:
            issues.append(
                Finding(
                    "outside_tables",
                    f"{len(leftovers)} occupied cells retained as metadata",
                    sheet.name,
                )
            )
            metadata.extend(leftovers)
    if not tables:
        issues.append(
            Finding("no_tables", "No supported tables detected", book.name, "error")
        )
    return Parsed(
        tuple(tables), tuple(metadata), relationships(tables), tuple(deferred)
    )

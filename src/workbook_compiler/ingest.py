"""Read a bounded, transitional OOXML subset. No extraction, evaluation or link traversal."""

from __future__ import annotations

import hashlib
import posixpath
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from xml.etree.ElementTree import Element, ParseError
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring
from openpyxl.styles.numbers import BUILTIN_FORMATS, is_date_format, is_timedelta_format
from openpyxl.utils import coordinate_to_tuple, range_boundaries
from openpyxl.utils.datetime import MAC_EPOCH, WINDOWS_EPOCH, from_excel, from_ISO8601

from .model import Book, Cell, DefinedName, ExcelTable, Finding, Sheet, Value, address

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


class InputError(ValueError):
    """Invalid, unsupported or over-budget source."""


@dataclass(frozen=True)
class Limits:
    file_bytes: int = 16_000_000
    expanded_bytes: int = 48_000_000
    parts: int = 1000
    sheets: int = 100
    cells: int = 150_000
    grid: int = 500_000
    text: int = 65_536
    merges: int = 5000
    formula_tokens: int = 250_000


def bounds(area: str) -> tuple[int, int, int, int]:
    left, top, right, bottom = range_boundaries(area)
    if left is None or top is None or right is None or bottom is None:
        raise InputError("Expected a bounded cell range")
    return left, top, right, bottom


def _text(node: Element | None) -> str:
    if node is None:
        return ""
    return "".join(
        t.text or ""
        for t in node.findall(NS + "t") + node.findall(NS + "r/" + NS + "t")
    )


def _decode(
    raw: str | None, kind: str, strings: list[str], fmt: str, mac: bool
) -> Value:
    if raw is None:
        return None
    if kind == "s":
        if not raw.isdecimal():
            raise InputError("Invalid shared string index")
        return strings[int(raw)]
    if kind in ("inlineStr", "str", "e"):
        return raw
    if kind == "b" and raw in ("0", "1", "true", "false"):
        return raw in ("1", "true")
    if kind == "d":
        if not re.fullmatch(
            r"(?:[0-9]{4}-[0-9]{2}-[0-9]{2}T?)?(?:[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:[.][0-9]{1,3})?)?)?Z?",
            raw,
        ):
            raise InputError("Unsupported ISO date")
        return from_ISO8601(raw)
    if kind != "n":
        raise InputError(f"Unsupported cell type {kind!r}")
    if len(raw) > 512 or not re.fullmatch(
        r"[+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[Ee][+-]?[0-9]+)?", raw
    ):
        raise InputError("Invalid or oversized numeric literal")
    value = Decimal(raw)
    if not value.is_finite() or abs(value.adjusted()) > 308:
        raise InputError("Out-of-range numeric value")
    if is_date_format(fmt):
        return from_excel(
            float(value),
            MAC_EPOCH if mac else WINDOWS_EPOCH,
            timedelta=is_timedelta_format(fmt),
        )
    return value


def _excel_tables(
    sheet: Element, part: str, xml: Callable[[str], Element], seen: set[str]
) -> tuple[ExcelTable, ...]:
    """Read each local table definition at most once. Never follow external targets."""
    nodes = sheet.findall(NS + "tableParts/" + NS + "tablePart")
    if not nodes:
        return ()
    directory, filename = posixpath.split(part)
    targets = {}
    for rel in xml(f"{directory}/_rels/{filename}.rels"):
        if rel.get("TargetMode", "Internal") != "Internal":
            continue
        if not rel.get("Type", "").endswith("/table"):
            continue
        rid = rel.attrib["Id"]
        if rid in targets:
            raise InputError("Duplicate table relationship")
        targets[rid] = posixpath.normpath(
            posixpath.join(directory, rel.attrib["Target"])
        ).lstrip("/")
    tables = []
    for node in nodes:
        target = targets[node.attrib[REL]]
        if not target.startswith("xl/tables/") or target in seen:
            raise InputError("Invalid or repeated table part")
        seen.add(target)
        table = xml(target)
        area = table.attrib["ref"]
        if table.tag != NS + "table" or len(area) > 32:
            raise InputError("Invalid table declaration")
        left, top, right, bottom = bounds(area)
        headers = int(table.get("headerRowCount", "1"))
        totals = int(table.get("totalsRowCount", "0"))
        if not (
            1 <= left <= right <= 16384
            and 1 <= top <= bottom <= 1048576
            and headers in (0, 1)
            and totals in (0, 1)
            and headers + totals <= bottom - top + 1
        ):
            raise InputError("Invalid table range or row count")
        tables.append(ExcelTable(area, headers, totals))
    return tuple(tables)


def _select(
    names: list[str], include: Sequence[str] | None, exclude: Sequence[str]
) -> set[str]:
    folded = {s.casefold() for s in names}
    if len(folded) != len(names):
        raise InputError("Duplicate worksheet")

    def requested(items: Sequence[str]) -> set[str]:
        if isinstance(items, (str, bytes)) or not all(
            isinstance(s, str) and s for s in items
        ):
            raise InputError("Use a sequence of sheet names")
        values = {s.casefold() for s in items}
        if values - folded:
            raise InputError(f"Unknown worksheet: {sorted(values - folded)}")
        return values

    selected = folded if include is None else requested(include)
    omitted = requested(exclude)
    if include is not None and selected & omitted:
        raise InputError("Sheet is both included and excluded")
    if not selected - omitted:
        raise InputError("Select at least one worksheet")
    return selected - omitted


def _read(
    data: bytes,
    name: str,
    limits: Limits,
    issues: list[Finding],
    include: Sequence[str] | None = None,
    exclude: Sequence[str] = (),
) -> Book:
    with ZipFile(BytesIO(data)) as archive:
        parts = archive.namelist()
        if (
            len(parts) > limits.parts
            or len(set(parts)) != len(parts)
            or sum(i.file_size for i in archive.infolist()) > limits.expanded_bytes
        ):
            raise InputError("Oversized or duplicate ZIP members")
        binary = any(p.lower().endswith("vbaproject.bin") for p in parts)

        def xml(part: str) -> Element:
            if part.lower().endswith(".bin"):
                raise InputError("Binary part cannot be read as XML")
            return fromstring(archive.read(part), forbid_dtd=True)

        types = xml("[Content_Types].xml")
        macros = [
            t.get("ContentType", "").lower()
            for t in types
            if "macroenabled" in t.get("ContentType", "").lower()
        ]
        if binary or macros:
            if not name.lower().endswith(".xlsm") or any(
                t != "application/vnd.ms-excel.sheet.macroenabled.main+xml"
                for t in macros
            ):
                raise InputError(
                    "Macro-enabled input requires a read-only .xlsm workbook"
                )
            issues.append(
                Finding(
                    "macros_ignored",
                    "Read-only XLSM. VBA is ignored and never executed.",
                    name,
                )
            )
        root = xml("xl/workbook.xml")
        props = list(xml("docProps/core.xml")) if "docProps/core.xml" in parts else []
        settings = root.find(NS + "workbookPr")
        mac = settings is not None and settings.get("date1904") in ("1", "true")
        rels = {}
        for rel in xml("xl/_rels/workbook.xml.rels"):
            if rel.get("TargetMode") == "External":
                issues.append(
                    Finding("external_link", "External relationship ignored", name)
                )
                continue
            rid = rel.attrib["Id"]
            if rid in rels:
                raise InputError("Duplicate relationship")
            rels[rid] = posixpath.normpath(
                posixpath.join("xl", rel.attrib["Target"])
            ).lstrip("/")
        styles = "xl/styles.xml"
        formats = ["General"]
        if styles in parts:
            style = xml(styles)
            codes = dict(BUILTIN_FORMATS)
            codes.update(
                {
                    int(n.attrib["numFmtId"]): n.attrib["formatCode"]
                    for n in style.findall(NS + "numFmts/" + NS + "numFmt")
                }
            )
            formats = [
                codes.get(int(x.get("numFmtId", "0")), "")
                for x in style.findall(NS + "cellXfs/" + NS + "xf")
            ] or formats
        strings = (
            [_text(s) for s in xml("xl/sharedStrings.xml").findall(NS + "si")]
            if "xl/sharedStrings.xml" in parts
            else []
        )
        sheets: list[Sheet] = []
        remaining = limits.cells
        budget = limits.expanded_bytes
        seen = set()
        sheet_nodes = root.findall(NS + "sheets/" + NS + "sheet")
        if not 0 < len(sheet_nodes) <= limits.sheets:
            raise InputError("Unsupported workbook namespace or sheet count")
        titles = [node.attrib["name"] for node in sheet_nodes]
        selected = _select(titles, include, exclude)
        if len(selected) != len(titles):
            issues.append(
                Finding(
                    "sheets_filtered",
                    f"Selected {len(selected)} of {len(titles)} sheets. References to omitted sheets are unresolved.",
                    name,
                    "info",
                )
            )
        for node in sheet_nodes:
            title = node.attrib["name"]
            if not title or len(title) > 255:
                raise InputError("Invalid worksheet name")
            part = rels[node.attrib[REL]]
            if not part.startswith("xl/worksheets/"):
                raise InputError("Unsupported worksheet part")
            if part in seen:
                raise InputError("Duplicate worksheet")
            seen.add(part)
            if title.casefold() not in selected:
                continue
            sheet = xml(part)
            if sheet.tag != NS + "worksheet":
                raise InputError("Only worksheets supported")
            cells = {}
            hidden = []
            for row in sheet.findall(NS + "sheetData/" + NS + "row"):
                if row.get("hidden") in ("1", "true"):
                    hidden.append(int(row.attrib["r"]))
                for item in row.findall(NS + "c"):
                    remaining -= 1
                    key = item.attrib["r"]
                    if not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}", key):
                        raise InputError("Invalid coordinate")
                    r, c = coordinate_to_tuple(key)
                    if row.get("r") and int(row.attrib["r"]) != r:
                        raise InputError("Cell contradicts row position")
                    if (
                        remaining < 0
                        or key in cells
                        or not (1 <= r <= 1048576 and 1 <= c <= 16384)
                        or address(r, c) != key
                    ):
                        raise InputError("Cell limit, duplicate or invalid coordinate")
                    kind = item.get("t", "n")
                    idx = int(item.get("s", "0"))
                    if not 0 <= idx < len(formats):
                        raise InputError("Invalid style index")
                    fmt = formats[idx]
                    if kind == "inlineStr":
                        inline = item.find(NS + "is")
                        raw = _text(inline) if inline is not None else None
                    else:
                        raw = item.findtext(NS + "v") or None
                    f = item.find(NS + "f")
                    formula = "=" + (f.text or "") if f is not None else None
                    if len(fmt) > 1024 or len(raw or "") > limits.text:
                        raise InputError("Format or value exceeds text limit")
                    budget -= len(fmt)
                    value = _decode(raw, kind, strings, fmt, mac)
                    budget -= len(value) if isinstance(value, str) else 0
                    if (
                        max(len(str(value)), len(formula or "")) > limits.text
                        or budget < 0
                    ):
                        raise InputError("Text limit exceeded")
                    where = f"{title}!{key}"
                    if f is not None:
                        issues.append(
                            Finding(
                                "formula_uncached"
                                if value is None
                                else "formula_cached",
                                "Formula retained without evaluation. Cache may be stale.",
                                where,
                            )
                        )
                    if kind == "e":
                        issues.append(
                            Finding("excel_error", str(value), where, "error")
                        )
                    if not fmt:
                        issues.append(
                            Finding(
                                "unknown_format", "Unrecognized number format", where
                            )
                        )
                    if (
                        not mac
                        and kind == "n"
                        and raw
                        and is_date_format(fmt)
                        and not is_timedelta_format(fmt)
                        and 60 <= Decimal(raw) < 61
                    ):
                        issues.append(
                            Finding(
                                "excel_leap_day",
                                "Excel serial 60 has no Gregorian date",
                                where,
                                "error",
                            )
                        )
                    cells[key] = Cell(
                        r,
                        c,
                        value,
                        raw,
                        kind,
                        idx,
                        fmt,
                        formula,
                        dict(f.attrib) if f is not None else {},
                    )
            if sum(1 for _ in sheet.iter(NS + "c")) != len(cells):
                raise InputError("Unsupported cells outside sheetData rows")
            merges = tuple(
                n.attrib["ref"]
                for n in sheet.findall(NS + "mergeCells/" + NS + "mergeCell")
            )
            if len(merges) > limits.merges:
                raise InputError("Merge count exceeded")
            for area in merges:
                if len(area) > 32:
                    raise InputError("Invalid merged range")
                left, top, right, bottom = bounds(area)
                if not (1 <= left <= right <= 16384 and 1 <= top <= bottom <= 1048576):
                    raise InputError("Invalid merged range")
            columns = tuple(
                (int(n.attrib["min"]), int(n.attrib["max"]))
                for n in sheet.findall(NS + "cols/" + NS + "col")
                if n.get("hidden") in ("1", "true")
            )
            sheets.append(
                Sheet(
                    title,
                    node.get("state", "visible"),
                    cells,
                    merges,
                    tuple(hidden),
                    columns,
                    _excel_tables(sheet, part, xml, seen),
                )
            )
        names: list[DefinedName] = []
        for definition in root.findall(NS + "definedNames/" + NS + "definedName"):
            if (
                len(names) >= limits.cells
                or len(definition.attrib["name"]) > 255
                or len(definition.text or "") > limits.text
            ):
                raise InputError("Defined name limit exceeded")
            scope = None
            if "localSheetId" in definition.attrib:
                index = int(definition.attrib["localSheetId"])
                if not 0 <= index < len(titles):
                    raise InputError("Invalid defined name scope")
                scope = titles[index]
                if scope.casefold() not in selected:
                    continue
            names.append(
                DefinedName(definition.attrib["name"], scope, definition.text or "")
            )
        return Book(
            name,
            hashlib.sha256(data).hexdigest(),
            "1904" if mac else "1900",
            {p.tag.split("}")[-1]: p.text or "" for p in props},
            archive.read(styles).decode("utf-8-sig") if styles in parts else "",
            tuple(parts),
            tuple(sheets),
            tuple(names),
        )


def ingest(
    path: Path,
    issues: list[Finding],
    limits: Limits = Limits(),
    *,
    sheets: Sequence[str] | None = None,
    exclude_sheets: Sequence[str] = (),
) -> Book:
    with path.open("rb") as stream:
        data = stream.read(limits.file_bytes + 1)
    if len(data) > limits.file_bytes:
        raise InputError("Input file too large")
    try:
        return _read(data, path.name, limits, issues, sheets, exclude_sheets)
    except InputError:
        raise
    except (
        BadZipFile,
        ZlibError,
        DefusedXmlException,
        ParseError,
        LookupError,
        ValueError,
        InvalidOperation,
        TypeError,
        OverflowError,
        RuntimeError,
        EOFError,
    ) as exc:
        raise InputError(
            f"Invalid or unsupported workbook ({type(exc).__name__})"
        ) from exc

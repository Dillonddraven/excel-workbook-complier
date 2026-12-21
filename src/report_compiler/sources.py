"""Read local data into named selections. Never resolve external document links."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from workbook_compiler import Schema, banner_metadata, compile_workbook
from workbook_compiler.calculation import calculate
from workbook_compiler.generated import Footprint
from workbook_compiler.ingest import bounds
from workbook_compiler.model import address
from workbook_compiler.structure import _heading

LIMIT = 32_000_000


def local(root: Path, relative: str) -> Path:
    base = root.resolve()
    path = (base / relative).resolve()
    if not relative or Path(relative).is_absolute() or not path.is_relative_to(base):
        raise ValueError(f"Expected a relative path inside {root.name}")
    return path


def read(path: Path, limit: int = LIMIT) -> bytes:
    if not path.is_file():
        raise ValueError(f"Expected a regular file: {path.name}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path.name} exceeds the {limit} byte limit")
    return data


def decode(raw: bytes | str) -> Any:
    def unique(pairs: list) -> dict:
        result: dict = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key {key!r}")
            result[key] = value
        return result

    def invalid(key: str) -> None:
        raise ValueError(f"Invalid number {key}")

    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)


def checked_zip(raw: bytes) -> ZipFile:
    z = ZipFile(io.BytesIO(raw))
    items = z.infolist()
    if (
        len(items) > 3000
        or len(set(z.namelist())) != len(items)
        or sum(i.file_size for i in items) > 120_000_000
        or any(
            i.flag_bits & 1 or i.filename.lower().endswith("vbaproject.bin")
            for i in items
        )
    ):
        raise ValueError("Oversized, ambiguous, encrypted or macro-enabled package")
    return z


def picture(raw: bytes) -> bytes:
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG"]) as src:
        if src.width * src.height > 16_000_000:
            raise ValueError("Image exceeds 16 megapixels")
        img = ImageOps.exif_transpose(src).convert("RGBA")
        img.thumbnail((2200, 2200))
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()


@dataclass
class Source:
    name: str
    sha256: str
    tables: dict[str, list[list[Any]]] = field(default_factory=dict)
    texts: dict[str, str] = field(default_factory=dict)
    images: dict[str, bytes] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    sheets: dict[str, dict[str, Any]] = field(default_factory=dict)
    regions: dict[str, Footprint] = field(default_factory=dict)
    ranges: list[str] = field(default_factory=list)
    hidden: list[str] = field(default_factory=list)
    signed: set[str] = field(default_factory=set)
    locations: dict[str, dict[str, str]] = field(default_factory=dict)

    def table(self, key: str) -> list[list[Any]]:
        if key in self.tables:
            return self.tables[key]
        name, _, ref = key.rpartition("!")
        if name not in self.sheets:
            raise ValueError(f"Unknown table or sheet {key!r} in {self.name}")
        left, top, right, bottom = bounds(ref)
        if (
            not (1 <= left <= right <= 16384 and 1 <= top <= bottom <= 1048576)
            or (right - left + 1) * (bottom - top + 1) > 20000
        ):
            raise ValueError("Use an ordered Excel range of at most 20,000 cells")
        if self.regions[name].intersects(left, top, right, bottom):
            raise ValueError(f"Generated or uncertain cells in {key}")
        rows = []
        for r in range(top, bottom + 1):
            row = []
            for c in range(left, right + 1):
                cell = address(r, c)
                value = self.sheets[name].get(cell)
                if isinstance(value, ValueError):
                    raise ValueError(f"{name}!{cell} is unavailable ({value})")
                row.append(value)
            rows.append(row)
        return rows

    def headers(
        self, key: str, values: list[Any], transpose: bool = False
    ) -> list[str]:
        labels = [str(x).strip() if x is not None else "" for x in values]
        if key not in self.tables and self.signed:
            sheet, _, area = key.rpartition("!")
            col, row, _, _ = bounds(area)
            for i, v in enumerate(labels):
                addr = address(
                    row + i if transpose else row, col if transpose else col + i
                )
                if f"{sheet}!{addr}" in self.signed:
                    labels[i] = "+" + v
        return labels

    def inventory(self) -> dict:
        tables: dict[str, Any] = {}
        for key in [*self.ranges, *self.tables]:
            try:
                if key in self.tables:
                    rows = self.tables[key]
                else:
                    name, _, ref = key.rpartition("!")
                    left, top, right, bottom = bounds(ref)
                    rows = self.table(
                        f"{name}!{address(top, left)}:{address(min(top + 2, bottom), min(left + 11, right))}"
                    )
                tables[key] = [
                    [str(v)[:120] if v is not None else None for v in row[:12]]
                    for row in rows[:3]
                ]
                if rows and key not in self.tables:
                    tables[key][0] = [v[:120] for v in self.headers(key, rows[0][:12])]
            except ValueError as e:
                tables[key] = str(e)
        return dict(
            file=self.name,
            sha256=self.sha256,
            tables=tables,
            text={k: v[:250] for k, v in self.texts.items()},
            images=list(self.images),
            hidden_sheets=self.hidden,
            warnings=self.warnings,
        )


def workbook(
    path: Path,
    src: Source,
    *,
    sheets: list[str] | None = None,
    exclude_sheets: list[str] | None = None,
    schema: Schema | None = None,
) -> None:
    if schema and not schema.block:
        raise ValueError("Report source schemas require a key-value block")
    book = compile_workbook(
        path, sheets=sheets, exclude_sheets=exclude_sheets or (), schema=schema
    )
    src.warnings.extend(
        f.detail
        for f in book.findings
        if f.code in {"macros_ignored", "sheets_filtered"}
    )
    if book.raw.sha256 != src.sha256:
        raise ValueError("Workbook changed while reading")
    results = calculate(book)["results"]
    for sheet in book.raw.sheets:
        if sheet.state != "visible":
            src.hidden.append(sheet.name)
            continue
        cells: dict[str, Any] = {}
        src.sheets[sheet.name] = cells
        src.regions[sheet.name] = Footprint(sheet)
        coords = []
        for addr, cell in sheet.cells.items():
            if not cell.occupied:
                continue
            coords.append((cell.row, cell.column))
            key = f"{sheet.name}!{addr}"
            val: Any = cell.value
            if cell.formula is not None:
                calc = results.get(key, {})
                if calc.get("status") != "ok":
                    val = ValueError(calc.get("status", "uncomputed"))
                else:
                    val = calc["value"]
                    if not calc.get("kind") and val not in ("TRUE", "FALSE", None):
                        val = Decimal(val)
                    if calc.get("mismatch"):
                        src.warnings.append(
                            f"{key} differs from saved value. Recalculation used."
                        )
            elif cell.storage == "e":
                val = ValueError(str(val))
            if isinstance(val, Decimal) and val > 0 and _heading(cell).startswith("+"):
                src.signed.add(key)
            cells[addr] = val
        if coords:
            rr, cc = zip(*coords, strict=True)
            src.ranges.append(
                f"{sheet.name}!{address(min(rr), min(cc))}:{address(max(rr), max(cc))}"
            )
            for t in sheet.excel_tables:
                key = f"{sheet.name}!{t.bounds}"
                if key not in src.ranges:
                    src.ranges.append(key)
        if sheet.hidden_rows or sheet.hidden_columns:
            src.warnings.append(
                f"{sheet.name} has hidden rows or columns. Explicit ranges include them."
            )

    for item in banner_metadata(book):
        if item.ref.sheet not in src.sheets:
            continue
        key = f"banners.{item.ref.sheet}"
        src.tables.setdefault(
            key, [["Kind", "Value", "Label cell", "Value cell"]]
        ).append(
            [
                item.kind,
                item.value,
                item.ref.cell,
                item.value_ref.cell if item.value_ref else None,
            ]
        )
    if schema:
        if not book.normalized or any(
            f.code
            in {
                "missing_field",
                "ambiguous_mapping",
                "ambiguous_block_value",
                "invalid_block_offset",
            }
            for f in book.findings
        ):
            raise ValueError("Incomplete or ambiguous summary block")
        dataset = book.normalized[0]
        row = dataset.records[0]
        amounts = []
        names = []
        src.locations["summary"] = {}
        for spec in schema.fields:
            if spec.name not in row:
                if spec.required:
                    raise ValueError(f"Missing field {spec.name}")
                continue
            ref = row[spec.name].ref
            value = src.table(f"{ref.sheet}!{ref.cell}")[0][0]
            if spec.required and value in (None, ""):
                raise ValueError(f"Missing summary value {spec.name}")
            if (
                value is not None
                and spec.kind == "number"
                and not isinstance(value, Decimal)
            ):
                raise ValueError(f"Expected numeric value for {spec.name}")
            src.locations["summary"][spec.name] = f"{ref.sheet}!{ref.cell}"
            names.append(spec.name)
            amounts.append(value)
        src.tables["summary"] = [names, amounts]


def slides(raw: bytes, src: Source) -> None:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    def walk(shapes: Any) -> Any:
        for shape in shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from walk(shape.shapes)
            else:
                yield shape

    deck = Presentation(io.BytesIO(raw))
    for n, slide in enumerate(deck.slides, 1):
        prefix = f"slide.{n}"
        counts: dict[str, int] = {}
        paragraphs = []
        for shape in walk(slide.shapes):
            if shape.has_text_frame and shape.text.strip():
                paragraphs.append(shape.text.strip().replace("\v", "\n"))
                continue
            if shape.has_table:
                kind = "table"
            elif shape.has_chart:
                kind = "chart"
            elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                kind = "image"
            else:
                continue
            counts[kind] = counts.get(kind, 0) + 1
            key = f"{prefix}.{kind}.{counts[kind]}"
            if kind == "table":
                src.tables[key] = [
                    [cell.text for cell in row.cells] for row in shape.table.rows
                ]
            elif kind == "image":
                try:
                    src.images[key] = picture(shape.image.blob)
                except (ValueError, OSError, KeyError):
                    src.warnings.append(f"{key} is not a readable embedded PNG or JPEG")
            else:
                try:
                    chart = shape.chart
                    categories = [cat.label for cat in chart.plots[0].categories]
                    series = list(chart.series)
                    values = [list(s.values) for s in series]
                    if (
                        len(chart.plots) != 1
                        or not categories
                        or not values
                        or any(len(v) != len(categories) for v in values)
                    ):
                        raise ValueError
                    src.tables[key] = [
                        [
                            "Category",
                            *[
                                s.name or f"Series {i + 1}"
                                for i, s in enumerate(series)
                            ],
                        ],
                        *[
                            [label, *[v[j] for v in values]]
                            for j, label in enumerate(categories)
                        ],
                    ]
                    src.warnings.append(f"{key} uses the slide's saved chart snapshot")
                except (
                    ValueError,
                    AttributeError,
                    IndexError,
                    TypeError,
                    NotImplementedError,
                ):
                    src.warnings.append(
                        f"{key} has no supported categorical chart snapshot"
                    )
        if paragraphs:
            src.texts[prefix + ".text"] = "\n".join(paragraphs)


def load_source(
    path: Path,
    *,
    sheets: list[str] | None = None,
    exclude_sheets: list[str] | None = None,
    schema: Schema | None = None,
) -> Source:
    ext = path.suffix.lower()
    if (sheets is not None or exclude_sheets or schema) and ext not in {
        ".xlsx",
        ".xlsm",
    }:
        raise ValueError("Sheet filters and block schemas require an Excel source")
    if path.is_dir() or ext in {".pbix", ".pbit", ".pbip", ".pbir", ".bim"}:
        from .powerbi import powerbi

        return powerbi(path)
    raw = read(path)
    src = Source(path.name, hashlib.sha256(raw).hexdigest())
    if ext in {".xlsx", ".xlsm"}:
        from .excel_charts import read_charts

        workbook(path, src, sheets=sheets, exclude_sheets=exclude_sheets, schema=schema)
        read_charts(raw, src)
    elif ext in {".pptx", ".docx"}:
        with checked_zip(raw):
            pass
        if ext == ".pptx":
            slides(raw, src)
        else:
            from docx import Document

            doc = Document(io.BytesIO(raw))
            src.texts["body"] = "\n".join(p.text for p in doc.paragraphs if p.text)
            for i, t in enumerate(doc.tables, 1):
                src.tables[f"table.{i}"] = [
                    [c.text for c in row.cells] for row in t.rows
                ]
    elif ext in {".txt", ".md"}:
        src.texts["body"] = raw.decode("utf-8-sig")
    elif ext in {".png", ".jpg", ".jpeg"}:
        src.images["image"] = picture(raw)
    elif ext in {".csv", ".tsv"}:
        reader = csv.reader(
            io.StringIO(raw.decode("utf-8-sig"), newline=""),
            delimiter="," if ext == ".csv" else "\t",
            strict=True,
        )
        rows = []
        count = 0
        for row in reader:
            count += max(1, len(row))
            if count > 150_000:
                raise ValueError("CSV exceeds 150,000 cells")
            rows.append(row)
        src.tables["data"] = rows
    else:
        raise ValueError(f"Unsupported source {path.name}")
    return src

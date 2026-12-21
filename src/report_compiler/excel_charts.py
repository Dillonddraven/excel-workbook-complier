"""Resolve categorical chart series against their local worksheet references."""

from __future__ import annotations

import io
import re
from typing import Any
from xml.etree.ElementTree import Element, ParseError
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring

from .sources import Source

NS = {"c": "http://schemas.openxmlformats.org/drawingml/2006/chart"}


def _vector(src: Source, node: Element, field: str) -> list[Any]:
    ref = node.findtext(f"c:{field}/*/c:f", namespaces=NS)
    if not ref or "!" not in ref:
        raise ValueError("No direct cell reference")
    sheet, area = ref.rsplit("!", 1)
    if sheet.startswith("'") and sheet.endswith("'"):
        sheet = sheet[1:-1].replace("''", "'")
    rows = src.table(f"{sheet}!{area}")
    if len(rows) > 1 and len(rows[0]) > 1:
        raise ValueError("Series spans multiple rows and columns")
    return [x for row in rows for x in row]


def read_charts(raw: bytes, src: Source) -> None:
    # The workbook reader has already validated the package and its part limits.
    remaining = 50000
    with ZipFile(io.BytesIO(raw)) as z:
        for member in sorted(z.namelist()):
            matched = re.fullmatch(r"xl/charts/chart(\d+)\.xml", member)
            if not matched:
                continue
            key = f"chart.{matched[1]}"
            try:
                root = fromstring(z.read(member), forbid_dtd=True)
                runs = root.findall("c:chart/c:plotArea/*/c:ser", NS)
                if not 1 <= len(runs) <= 20:
                    raise ValueError("No supported series")
                labels = _vector(src, runs[0], "cat")
                remaining -= len(labels) * (len(runs) + 1)
                if remaining < 0:
                    src.warnings.append(
                        "Excel chart extraction stopped at 50,000 cells"
                    )
                    return
                header = ["Category"]
                columns = [labels]
                for i, run in enumerate(runs, 1):
                    if _vector(src, run, "cat") != labels:
                        raise ValueError("Series use different categories")
                    name = run.findtext("c:tx/c:v", namespaces=NS)
                    if run.find("c:tx/*/c:f", NS) is not None:
                        name = str(_vector(src, run, "tx")[0])
                    header.append(name or f"Series {i}")
                    columns.append(_vector(src, run, "val"))
                src.tables[key] = [
                    header,
                    *[list(row) for row in zip(*columns, strict=True)],
                ]
            except (ParseError, ValueError, IndexError) as exc:
                src.warnings.append(f"{key} skipped. {exc}")

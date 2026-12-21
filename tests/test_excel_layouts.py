"""Regression cases built from layout patterns, with invented values only."""

import json
import os
import sys
from zipfile import ZipFile

import pytest
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.worksheet.table import Table

from workbook_compiler import InputError, Limits, compile_workbook
from workbook_compiler.cli import main
from workbook_compiler.model import Ref
from workbook_compiler.structure import Labels

from .synthetic import matrix


def save(tmp_path, ranges, **options):
    book = Workbook()
    sheet = book.active
    sheet.append(["Item", "Units", "Town", "Beds"])
    sheet.append(["Bolt", 7, "Port", 3])
    sheet.append(["Nut", 4])
    for i, area in enumerate(ranges):
        sheet.add_table(Table(displayName=f"Batch_{i}", ref=area, **options))
    path = tmp_path / "tables.xlsx"
    book.save(path)
    return path


def test_adjacent_tables_trim_padding_keep_source(tmp_path):
    path = save(tmp_path, ["A1:B90", "C1:D90"])
    result = compile_workbook(path, strict_layout=True)
    assert result.valid and not result.parsed.metadata
    assert [d.bounds for d in result.raw.sheets[0].excel_tables] == ["A1:B90", "C1:D90"]
    assert [t.bounds for t in result.parsed.tables] == ["A1:B3", "C1:D2"]
    assert all(t.strategy == "excel_table" for t in result.parsed.tables)
    assert result.normalized[0].records[1]["units"].value == 4
    assert result.normalized[1].records[0]["beds"].ref == Ref("Sheet", "D2")
    with pytest.raises(InputError, match="grid"):
        compile_workbook(path, limits=Limits(grid=359))


def test_declared_and_inferred_can_coexist(tmp_path):
    result = compile_workbook(save(tmp_path, ["A1:B3"]))
    assert [t.bounds for t in result.parsed.tables] == ["A1:B3", "C1:D2"]
    assert len(result.normalized) == 2


def test_excel_totals_stay_separate_from_detail(tmp_path):
    result = compile_workbook(save(tmp_path, ["A1:D3"], totalsRowCount=1))
    assert result.normalized[0].roles == ("detail",)
    assert {r.cell for r in result.parsed.metadata} == {"A3", "B3"}
    assert any(f.code == "excel_totals_row" for f in result.findings)


def test_headerless_never_consumes_first_record(tmp_path):
    result = compile_workbook(save(tmp_path, ["A1:D3"], headerRowCount=0))
    assert not result.valid and not result.normalized
    assert len(result.parsed.metadata) == 10
    assert any(f.code == "headerless_table" for f in result.findings)


def test_reject_overlap(tmp_path):
    with pytest.raises(InputError, match="Overlapping"):
        compile_workbook(save(tmp_path, ["A1:B3", "B1:D2"]))


@pytest.mark.parametrize(
    "change", ["external", "duplicate", "out_of_bounds", "doctype"]
)
def test_invalid_declarations(tmp_path, change):
    path = save(tmp_path, ["A1:D3"])
    altered = tmp_path / "bad.xlsx"
    with ZipFile(path) as src, ZipFile(altered, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name.endswith("sheet1.xml.rels") and change == "external":
                data = data.replace(b"Target=", b'TargetMode="External" Target=')
            if name.endswith("sheet1.xml") and change == "duplicate":
                start = data.index(b"<tablePart ")
                data = data.replace(
                    b"</tableParts>",
                    data[start : data.index(b"</tableParts>")] + b"</tableParts>",
                )
            if name.endswith("table1.xml") and change == "out_of_bounds":
                data = data.replace(b"A1:D3", b"A1:XFE3")
            if name.endswith("table1.xml") and change == "doctype":
                data = b"<!DOCTYPE table>" + data
            dst.writestr(name, data)
    with pytest.raises(InputError):
        compile_workbook(altered)


def test_missing_inline_string_is_blank(tmp_path):
    path = matrix(
        tmp_path / "padded.xlsx",
        [["Product", "Amount", ""], ["Bolt", 4, ""], ["Nut", 3, ""]],
    )
    result = compile_workbook(path)
    assert result.raw.sheets[0].cells["C1"].value is None
    assert result.parsed.tables[0].bounds == "A1:B3"


@pytest.mark.parametrize("flip", [False, True])
def test_styled_headers_beat_mixed_percentages(tmp_path, flip):
    rows = [
        ["Region", "Margin", "Cost", "Count"],
        ["Northern", 0.04, 3, 1],
        ["Eastern", 0.1, 4, 2],
    ]
    book = Workbook()
    sheet = book.active
    for row in zip(*rows, strict=True) if flip else rows:
        sheet.append(row)
    for i in range(1, 5):
        cell = sheet.cell(i, 1) if flip else sheet.cell(1, i)
        cell.font = Font(bold=True)
    for i in (2, 3):
        cell = sheet.cell(2, i) if flip else sheet.cell(i, 2)
        cell.number_format = "0%"
    path = tmp_path / "styled.xlsx"
    book.save(path)
    result = compile_workbook(path, strict_layout=True)
    assert result.valid
    (table,) = result.parsed.tables
    assert table.proposals[0].reason == "styled_header"
    assert table.proposals[0].transpose is flip
    assert [c.label for c in table.columns] == rows[0]
    assert table.columns[1].profile.percent_scales == (100,)


def test_deferred_layout_does_not_escape_or_hide_other_data(tmp_path):
    path = matrix(
        tmp_path / "review.xlsx",
        [
            ["Phase", "Start", None, "Part", "Units", "Cost"],
            ["Owner", "Taylor", None, "A", 1, 4],
            ["Team", "South", None, "B", 2, 7],
        ],
    )
    result = compile_workbook(path, strict_layout=True)
    assert not result.valid
    assert [d.table_id for d in result.normalized] == ["Data!D1:F3"]
    (candidate,) = result.parsed.deferred
    assert candidate.bounds == "A1:B3" and len(candidate.proposals) == 2
    assert len(result.parsed.metadata) == 6
    assert any(
        f.code == "layout_review" and f.location == "Data!A1:B3"
        for f in result.findings
    )
    reviewed = compile_workbook(path, strategies=(Labels(),), strict_layout=True)
    assert reviewed.valid and len(reviewed.normalized) == 2


@pytest.mark.parametrize(
    "bounded",
    [
        False,
        pytest.param(
            True, marks=pytest.mark.skipif(os.name != "posix", reason="POSIX")
        ),
    ],
)
def test_strict_cli(tmp_path, monkeypatch, bounded):
    path = matrix(
        tmp_path / "notes.xlsx",
        [["Phase", "Start"], ["Owner", "Taylor"], ["Team", "South"]],
    )
    output = tmp_path / "audit.json"
    argv = ["uwc", str(path), "--strict-layout", "--output", str(output)]
    csv_dir = tmp_path / "csv"
    argv.extend(["--bounded"] if bounded else ["--csv-dir", str(csv_dir)])
    monkeypatch.setattr(sys, "argv", argv)
    assert main() == 1
    result = json.loads(output.read_text())
    assert len(result["parsed"]["deferred"][0]["proposals"]) == 2
    assert not result["normalized"] and not list(csv_dir.glob("*.csv"))

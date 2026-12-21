import csv
import json
import sqlite3
from datetime import datetime
from decimal import Decimal
from itertools import product
from zipfile import ZipFile

import pytest

from workbook_compiler import Field, InputError, Limits, Schema, compile_workbook
from workbook_compiler.extensions.finance import STATEMENT
from workbook_compiler.model import Ref
from workbook_compiler.outputs import audit, dataframe, write_csv, write_sqlite
from workbook_compiler.structure import Layout

from .synthetic import DEV, matrix


def codes(result):
    return {i.code for i in result.findings}


def test_dispatch():
    res = compile_workbook(DEV / "dispatch.xlsx")
    assert [t.bounds for t in res.parsed.tables] == ["B2:D5", "F2:G4", "B8:C11"]
    sheet = res.raw.sheets[0]
    assert sheet.hidden_rows == (4,) and sheet.hidden_columns == ((4, 4),)
    assert sheet.cells["C2"].style and sheet.cells["C12"].number_format == "0.00"
    assert [c.path for c in res.parsed.tables[0].columns] == [
        ("Item ID",),
        ("Stock", "Open"),
        ("Stock", "Close"),
    ]
    assert res.parsed.tables[0].columns[2].headers == (
        Ref("Dispatch", "C2"),
        Ref("Dispatch", "D3"),
    )
    assert res.parsed.metadata == (Ref("Dispatch", "B1"),)
    assert sheet.cells["C11"].formula == "=SUM(C9:C10)"
    assert res.normalized[2].records[-1]["quantity"].value is None
    assert {"formula_uncached", "unchecked_total"} <= codes(res)


def test_mixed():
    result = compile_workbook(DEV / "mixed.xlsx")
    assert {"mixed_units", "mixed_currencies"} <= codes(result)
    assert result.normalized[0].records[0]["due"].value == datetime(2024, 4, 1)
    assert result.raw.sheets[1].state == "hidden"
    assert result.raw.epoch == "1904"


def test_missing_duplicate():
    result = compile_workbook(DEV / "irregular.xlsx")
    assert {"missing_header", "duplicate_header", "mixed_types"} <= codes(result)
    assert result.normalized[0].keys == ("part", "field_2", "score", "score_2")
    assert result.normalized[0].records[1]["score_2"].value is None
    assert result.normalized[0].records[1]["score"].value == "n/a"


def test_subtotals(tmp_path):
    res = compile_workbook(DEV / "statement.xlsx", schema=STATEMENT)
    assert res.valid and res.normalized[0].roles == (
        "detail",
        "detail",
        "subtotal",
        "detail",
        "total",
    )
    assert sum(i.code == "total_matches" for i in res.findings) == 2
    path = matrix(
        tmp_path / "bad.xlsx",
        [["Account", "Balance (USD)"], ["A", 2], ["A", 3], ["Total", 9]],
    )
    result = compile_workbook(path, schema=STATEMENT)
    assert not result.valid and {"total_mismatch", "duplicate_value"} <= codes(result)


def test_contract_type_and_unit(tmp_path):
    contract = Schema(
        "load",
        "1",
        (
            Field("mass", "number", ("Mass (kg)",), unit="kg"),
            Field("price", "number", currency="USD"),
        ),
    )
    result = compile_workbook(DEV / "mixed.xlsx", schema=contract)
    assert {"unit_mismatch", "currency_mismatch"} <= codes(result)
    path = matrix(
        tmp_path / "types.xlsx",
        [["Name", "Mass (kg)", "Price"], ["x", "abc", 5], ["y", None, 6]],
    )
    assert {"wrong_type", "missing_value"} <= codes(
        compile_workbook(path, schema=contract)
    )


@pytest.mark.parametrize(
    ("row", "col", "flip", "hide", "order"),
    list(product((1, 8), (1, 4), (False, True), (False, True), ((0, 1, 2), (2, 0, 1)))),
)
def test_invariant_values(tmp_path, row, col, flip, hide, order):
    source = [["Part", "Count", "Mass (kg)"], ["R", 6, 9], ["S", 1, 4], ["T", 3, 10]]
    rows = [[r[i] for i in order] for r in source]
    path = matrix(
        tmp_path / "mutant.xlsx", rows, row=row, col=col, transpose=flip, hidden=hide
    )
    result = compile_workbook(path)
    assert len(result.normalized) == 1
    assert [
        {k: v.value for k, v in record.items()}
        for record in result.normalized[0].records
    ] == [
        {"part": "R", "count": 6, "mass_kg": 9},
        {"part": "S", "count": 1, "mass_kg": 4},
        {"part": "T", "count": 3, "mass_kg": 10},
    ]
    for record in result.normalized[0].records:
        for v in record.values():
            assert result.raw.lookup(v.ref).value == v.value


@pytest.mark.parametrize("path", list(DEV.glob("*.xlsx")), ids=lambda p: p.stem)
def test_partition_and_provenance(path):
    result = compile_workbook(path)
    refs = set(result.parsed.metadata)
    for table, ds in zip(result.parsed.tables, result.normalized, strict=True):
        refs.update(ref for c in table.columns for ref in c.headers)
        for record in ds.records:
            assert len(record) == len(table.columns)
            for v in record.values():
                refs.add(v.ref)
                cell = result.raw.lookup(v.ref)
                assert (cell.value if cell else None) == v.value
    assert all(
        Ref(s.name, a) in refs
        for s in result.raw.sheets
        for a, c in s.cells.items()
        if c.occupied
    )


def test_adapters(tmp_path):
    path = matrix(
        tmp_path / "x.xlsx", [["Item", "Cost"], ["  +unsafe", 2.1], ["@name", 4]]
    )
    result = compile_workbook(path)
    ds = result.normalized[0]
    assert (
        json.loads(audit(result))["raw"]["sheets"][0]["cells"]["B2"]["value"] == "2.1"
    )
    write_csv(ds, tmp_path / "out.csv")
    with (tmp_path / "out.csv").open() as stream:
        assert list(csv.reader(stream))[1:] == [["'  +unsafe", "2.1"], ["'@name", "4"]]
    with sqlite3.connect(":memory:") as db:
        write_sqlite(result, db)
        assert db.execute(
            "SELECT field,cell FROM observations WHERE record_no=1 ORDER BY field"
        ).fetchall() == [("cost", "B3"), ("item", "A3")]


def test_dataframe():
    pytest.importorskip("pandas")
    ds = compile_workbook(DEV / "statement.xlsx", schema=STATEMENT).normalized[0]
    assert dataframe(ds).iloc[0].to_dict() == {
        "line_item": "Services",
        "amount": Decimal(40),
    }


def test_plugin_and_abstention(tmp_path):
    class TwoRows:
        name = "two_rows"

        def propose(self, region):
            return Layout(2, depth=2)

    path = matrix(tmp_path / "x.xlsx", [["X", "Y"], ["A", "B"], [1, 2]])
    assert compile_workbook(path, strategies=(TwoRows(),)).normalized[0].keys == (
        "x_a",
        "y_b",
    )
    assert "no_tables" in codes(compile_workbook(path, strategies=()))


@pytest.mark.parametrize(
    "limits",
    [
        Limits(file_bytes=20),
        Limits(expanded_bytes=50),
        Limits(parts=1),
        Limits(cells=4),
        Limits(grid=3),
        Limits(text=2),
        Limits(merges=1),
    ],
)
def test_limits(limits):
    with pytest.raises(InputError):
        compile_workbook(DEV / "dispatch.xlsx", limits=limits)


def rewrite(path, part, change):
    with ZipFile(DEV / "dispatch.xlsx") as src, ZipFile(path, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            dst.writestr(name, change(data) if name == part else data)
    return path


@pytest.mark.parametrize(
    "payload", [b"not xml", b'<!DOCTYPE w [<!ENTITY x "ref">]><w>&x;</w>']
)
def test_untrusted(tmp_path, payload):
    with pytest.raises(InputError):
        compile_workbook(
            rewrite(tmp_path / "bad.xlsx", "xl/workbook.xml", lambda _: payload)
        )


def test_malformed(tmp_path):
    path = tmp_path / "corrupt.xlsx"
    path.write_bytes(b"broken")
    with pytest.raises(InputError):
        compile_workbook(path)
    with pytest.raises(InputError):
        compile_workbook(
            rewrite(
                path,
                "xl/worksheets/sheet1.xml",
                lambda x: x.replace(b"B1:D1", b"B1:XFD1048576"),
            )
        )


def test_cached_formula(tmp_path):
    path = rewrite(
        tmp_path / "cache.xlsx",
        "xl/worksheets/sheet1.xml",
        lambda x: x.replace(b"</f><v />", b"</f><v>9</v>").replace(
            b"</f><v></v>", b"</f><v>9</v>"
        ),
    )
    result = compile_workbook(path)
    assert "formula_cached" in codes(result)
    c = result.raw.sheets[0].cells["C11"]
    assert c.value == 9 and c.formula == "=SUM(C9:C10)"


def test_relationship_candidate():
    (candidate,) = compile_workbook(DEV / "dispatch.xlsx").parsed.relationships
    assert candidate.label == "item id" and candidate.distinct_values == 2
    assert candidate.members == (("Dispatch!B2:D5", 0), ("Dispatch!B8:C11", 0))


def test_ambiguous_text_and_numeric_abstention(tmp_path):
    a = matrix(tmp_path / "text.xlsx", [["Alpha", "Beta"], ["Gamma", "Delta"]])
    assert "ambiguous_orientation" in codes(compile_workbook(a))
    b = matrix(tmp_path / "nums.xlsx", [[1, 2], [3, 4]])
    result = compile_workbook(b)
    assert len(result.parsed.metadata) == 4 and "no_tables" in codes(result)


def test_dangerous_parts(tmp_path):
    path = tmp_path / "macro.xlsx"
    path.write_bytes((DEV / "statement.xlsx").read_bytes())
    with ZipFile(path, "a") as z:
        z.writestr("xl/vbaProject.bin", b"dummy")
    with pytest.raises(InputError):
        compile_workbook(path)


def test_shared_string_input(tmp_path):
    path = tmp_path / "shared.xlsx"
    from xml.etree.ElementTree import fromstring, tostring

    from workbook_compiler.ingest import NS

    def replace(data):
        root = fromstring(data)
        cell = root.find(f".//{NS}c[@r='B1']")
        cell.remove(cell.find(NS + "is"))
        cell.set("t", "s")
        from xml.etree.ElementTree import SubElement

        SubElement(cell, NS + "v").text = "0"
        return tostring(root)

    rewrite(path, "xl/worksheets/sheet1.xml", replace)
    with ZipFile(path, "a") as z:
        z.writestr(
            "xl/sharedStrings.xml",
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><r><t>Plant </t></r><r><t>7</t></r></si></sst>',
        )
    cell = compile_workbook(path).raw.sheets[0].cells["B1"]
    assert cell.value == "Plant 7" and cell.lexical == "0"


def test_last_sparse_record(tmp_path):
    path = matrix(
        tmp_path / "sparse.xlsx", [["Item", "Count"], ["Nut", 3], ["Bolt", None]]
    )
    result = compile_workbook(path)
    assert (
        len(result.normalized[0].records) == 2
        and result.normalized[0].records[-1]["count"].value is None
    )


def test_cli(tmp_path, monkeypatch):
    import sys

    from workbook_compiler.cli import main

    for path, rc in [
        (DEV / "statement.xlsx", 0),
        (matrix(tmp_path / "empty.xlsx", []), 1),
        (tmp_path / "bad.xlsx", 2),
    ]:
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "uwc",
                str(path),
                "--output",
                str(tmp_path / "out.json"),
                "--csv-dir",
                str(tmp_path / "csv"),
            ],
        )
        assert main() == rc
    assert (tmp_path / "csv/table-1.csv").exists()


def test_excel_error_and_ambiguous_symbol(tmp_path):
    path = matrix(
        tmp_path / "bad.xlsx", [["Item", "Cost ($)"], ["A", "#DIV/0!"], ["B", 4]]
    )
    result = compile_workbook(path)
    assert not result.valid and {"excel_error", "ambiguous_currency"} <= codes(result)


def test_temporal_values_and_invalid_serial(tmp_path):
    from datetime import time, timedelta

    from openpyxl import Workbook

    path = tmp_path / "dates.xlsx"
    w = Workbook()
    w.active.append(["Name", "Clock", "Elapsed", "Day"])
    w.active.append(["abc", time(10, 5), timedelta(hours=30), 60])
    w.active["D2"].number_format = "yyyy-mm-dd"
    w.save(path)
    res = compile_workbook(path)
    assert res.raw.sheets[0].cells["B2"].value == time(10, 5)
    assert res.raw.sheets[0].cells["C2"].value == timedelta(hours=30)
    assert "excel_leap_day" in codes(res)
    assert json.loads(audit(res))["valid"] is False

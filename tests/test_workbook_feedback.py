import json
import os
import sys
from datetime import date
from zipfile import ZipFile

import pytest
from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName

from workbook_compiler import (
    Field,
    InputError,
    KeyValueBlock,
    Limits,
    Schema,
    banner_metadata,
    compile_workbook,
)
from workbook_compiler.calculation import calculate
from workbook_compiler.cli import main
from workbook_compiler.outputs import audit
from workbook_compiler.schema import key
from workbook_compiler.worker import bounded_audit


@pytest.fixture
def model(tmp_path):
    wb = Workbook()
    intro = wb.active
    intro.title = "Instructions"
    for i in range(90):
        intro.append(["review", i])
    intro.defined_names.add(DefinedName("HiddenName", attr_text="Instructions!$B$2"))
    sheet = wb.create_sheet("IRD")
    sheet.append(["Scenario", "-75", "+75", "75"])
    sheet.append(["Baseline", 1, 2, 3])
    sheet.append(["Change", 4, 5, 6])
    sheet.defined_names.add(DefinedName("Rate", attr_text="'IRD'!$C$2"))
    cross = wb.create_sheet("Report")
    cross["B1"] = "Week of"
    cross["C1"] = date(2026, 12, 21)
    cross.append(["Line", "Amount"])
    cross.append(["Interest", "=IRD!C2*2"])
    cross.append(["Fee", 5])
    cp = wb.create_sheet("CPDM Summary")
    cp["A1"] = "Separate table"
    cp["G11"] = "As of 2026-06-30"
    cp["G12"] = "Gross assets"
    cp.merge_cells("G12:J12")
    cp["K12"] = 450
    cp["G13"] = "Liabilities"
    cp["K13"] = 150
    cp["G14"] = "Equity"
    cp["K14"] = 300
    cp["G15"] = "Duration"
    cp["K15"] = 8
    cp["A16"] = "Week of 1/1/2020"
    tab = wb.create_sheet("FDIC Rates")
    tab["A1"] = "Deposit rates as of June 30, 2026"
    tab.append(["Name", "Rate"])
    tab.append(["CD", 0.05])
    tab.append(["Savings", 0.04])
    file = tmp_path / "sample.xlsx"
    wb.save(file)
    return file


def macro_copy(model):
    path = model.with_suffix(".xlsm")
    with ZipFile(model) as src, ZipFile(path, "w") as dest:
        for name in src.namelist():
            raw = src.read(name)
            if name == "[Content_Types].xml":
                raw = raw.replace(
                    b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                    b"application/vnd.ms-excel.sheet.macroEnabled.main+xml",
                )
            dest.writestr(name, raw)
        dest.writestr("xl/vbaProject.bin", b"opaque binary payload")
    return path


def test_macro_is_never_read_or_copied(model, monkeypatch):
    path = macro_copy(model)
    before = path.read_bytes()
    original = ZipFile.open

    def guard(self, name, *args, **kwargs):
        assert not str(name).lower().endswith(".bin")
        return original(self, name, *args, **kwargs)

    monkeypatch.setattr(ZipFile, "open", guard)
    res = compile_workbook(path, sheets=("IRD",))
    assert any(i.code == "macros_ignored" for i in res.findings)
    assert res.raw.sheets[0].cells["B3"].value == 4
    assert path.read_bytes() == before and "opaque binary" not in audit(res)


def test_filters_skip_cells_scope_and_cross_sheet_calculation(model):
    with pytest.raises(InputError):
        compile_workbook(model, limits=Limits(cells=35))
    result = compile_workbook(model, sheets=("Report", "ird"), limits=Limits(cells=35))
    assert [s.name for s in result.raw.sheets] == ["IRD", "Report"]
    assert [(n.scope, n.name) for n in result.raw.defined_names] == [("IRD", "Rate")]
    assert calculate(result)["results"]["Report!B3"]["value"] == "4"
    partial = compile_workbook(model, exclude_sheets=("Instructions", "IRD"))
    assert "unknown_sheet" in partial.formulas[0].limitations
    assert calculate(partial)["results"]["Report!B3"]["status"] == "unsupported"
    assert any(f.code == "sheets_filtered" for f in partial.findings)


@pytest.mark.parametrize(
    "kw",
    [
        {"sheets": "IRD"},
        {"sheets": []},
        {"sheets": ["missing"]},
        {"exclude_sheets": ["typo"]},
        {"sheets": ["IRD"], "exclude_sheets": ["ird"]},
    ],
)
def test_invalid_scope(model, kw):
    with pytest.raises(InputError):
        compile_workbook(model, **kw)


@pytest.mark.skipif(os.name != "posix", reason="POSIX worker")
def test_bounded_sheet_options(model, monkeypatch):
    path = macro_copy(model)
    res = compile_workbook(path, sheets=("IRD",))
    assert bounded_audit(path, sheets=("IRD",)) == (audit(res), res.valid)
    dest = model.with_suffix(".json")
    monkeypatch.setattr(
        sys,
        "argv",
        ["uwc", str(path), "--bounded", "--sheet", "IRD", "--output", str(dest)],
    )
    assert main() == 0
    assert json.loads(dest.read_text()) == json.loads(audit(res))


def test_signed_shocks_between_columns_and_bindings(model):
    result = compile_workbook(model, sheets=("IRD",))
    assert result.normalized[0].keys == ("scenario", "-75", "+75", "75")
    contract = Schema(
        "stress",
        "1",
        (Field("up", "number", ("+75",)), Field("down", "number", ("-75",))),
    )
    result = compile_workbook(model, schema=contract, sheets=("IRD",))
    record = result.normalized[0].records[0]
    assert record["up"].value == 2 and record["down"].value == 1
    assert key("Shock / −75") == "shock_-75"
    assert key(" -75 bps ") != "+75_bps"
    assert key("Pending - fees") == "pending_fees"


def test_numeric_sign_format(tmp_path):
    wb = Workbook()
    sheet = wb.active
    sheet.append(["Shock", -75, 75])
    for cell in ["B1", "C1"]:
        sheet[cell].number_format = "+0;-0;0"
    sheet.append(["A", 50, 60])
    sheet.append(["B", 40, 60])
    path = tmp_path / "numeric.xlsx"
    wb.save(path)
    assert compile_workbook(path).normalized[0].keys == ("shock", "-75", "+75")


def test_key_value_block_schema_paths_and_lineage(model):
    schema = Schema(
        "summary",
        "1",
        (
            Field("assets", "number", ("Gross assets",)),
            Field("liabilities", "number"),
            Field("equity", "number"),
            Field("duration", "number"),
        ),
        block=KeyValueBlock("CPDM Summary", "G12:K15"),
    )
    result = compile_workbook(model, schema=schema, sheets=("CPDM Summary",))
    assert result.valid
    row = result.normalized[0].records[0]
    assert list(row) == ["assets", "liabilities", "equity", "duration"]
    assert row["assets"].ref.cell == "K12" and row["assets"].value == 450
    assert result.parsed.tables[0].columns[0].headers[0].cell == "G12"
    assert {r.cell for r in result.parsed.metadata} == {"A1", "G11", "A16"}
    assert [item.value for item in banner_metadata(result)] == [date(2026, 6, 30)]
    with pytest.raises(InputError):
        compile_workbook(model, schema=schema, sheets=["Report"])


def test_json_block_ambiguous_and_explicit_offset(tmp_path):
    path = tmp_path / "b.xlsx"
    wb = Workbook()
    wb.active.append(["Balance", "USD", 200])
    wb.save(path)
    schema = {
        "name": "balance",
        "version": "1",
        "fields": [{"name": "balance", "kind": "number"}],
        "block": {"sheet": "Sheet", "bounds": "A1:C1"},
    }
    file = tmp_path / "schema.json"
    file.write_text(json.dumps(schema))
    result = compile_workbook(path, schema=Schema.load(file))
    assert not result.valid and any(
        i.code == "ambiguous_block_value" for i in result.findings
    )
    schema["block"]["value_offset"] = 2
    file.write_text(json.dumps(schema))
    assert (
        compile_workbook(path, schema=Schema.load(file))
        .normalized[0]
        .records[0]["balance"]
        .value
        == 200
    )


def test_banner_dates_and_refs(model):
    result = compile_workbook(model, sheets=("FDIC Rates", "Report"))
    week = banner_metadata(result, "Report")[0]
    assert (week.kind, week.value, week.ref.cell, week.value_ref.cell) == (
        "week_of",
        date(2026, 12, 21),
        "B1",
        "C1",
    )
    rate = banner_metadata(result, "FDIC Rates")[0]
    assert (rate.kind, rate.value, rate.ref.cell) == ("as_of", date(2026, 6, 30), "A1")
    assert not banner_metadata(result, before_row=1)


def test_read_only_source_to_pdf(model, tmp_path):
    pytest.importorskip("weasyprint")
    pdf = pytest.importorskip("pypdf")
    pytest.importorskip("jsonschema")
    from report_compiler.render import build

    macro = macro_copy(model)
    config = {
        "name": "summary",
        "version": "1",
        "block": {"sheet": "CPDM Summary", "bounds": "G12:K15", "value_offset": 4},
        "fields": [
            {"name": "assets", "kind": "number", "aliases": ["Gross assets"]},
            {"name": "equity", "kind": "number"},
        ],
    }
    (tmp_path / "fields.json").write_text(json.dumps(config))
    plan = {
        "version": 1,
        "title": "Capital position",
        "sources": {
            "m": {
                "path": macro.name,
                "sheets": ["CPDM Summary"],
                "schema": "fields.json",
            }
        },
        "sections": [
            {
                "title": "Snapshot",
                "blocks": [
                    {
                        "type": "table",
                        "title": "Balances",
                        "source": "m",
                        "select": "summary",
                    },
                    {
                        "type": "table",
                        "title": "Reporting period",
                        "source": "m",
                        "select": "banners.CPDM Summary",
                    },
                ],
            }
        ],
    }
    path = tmp_path / "report.json"
    path.write_text(json.dumps(plan))
    before = macro.read_bytes()
    manifest = build(path, tmp_path / "pdf")
    assert manifest["sources"]["m"]["locations"]["summary"] == {
        "assets": "CPDM Summary!K12",
        "equity": "CPDM Summary!K14",
    }
    content = (tmp_path / "pdf/report.html").read_text()
    assert "450" in content and "2026-06-30" in content
    assert "opaque binary" not in content and "Instructions" not in content
    assert (
        "2026-06-30"
        in pdf.PdfReader(tmp_path / "pdf/report.pdf").pages[2].extract_text()
    )
    assert macro.read_bytes() == before


def test_date_banner_above_signed_axis(tmp_path):
    file = tmp_path / "shocks.xlsx"
    w = Workbook()
    tab = w.active
    tab.title = "IRD"
    tab["B1"] = "Week of"
    tab["C1"] = date(2026, 6, 29)
    tab.append(["Exposure", "-75", "Base", "+75"])
    tab.append(["North", 94, 100, 105])
    tab.append(["South", 116, 120, 122])
    tab.append(["Total", "=B3+B4", "=C3+C4", "=D3+D4"])
    w.save(file)
    result = compile_workbook(file)
    assert result.normalized[0].keys == ("exposure", "-75", "base", "+75")
    assert result.parsed.tables[0].bounds == "A2:D5"
    assert {x.cell for x in result.parsed.metadata} == {"B1", "C1"}
    assert banner_metadata(result)[0].value == date(2026, 6, 29)

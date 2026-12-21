"""Adversarial regression cases from review. Inputs are independent of the benchmark."""

import sys

import pytest

from workbook_compiler import compile_workbook
from workbook_compiler.cli import main

from .synthetic import matrix


@pytest.mark.parametrize("transpose", [True, False])
def test_repeated_sections(tmp_path, transpose):
    header = ["Code", "Rate", "Cost"]
    rows = [header, ["A", 3, 2], ["B", 5, 8], header, ["C", 8, 12], ["D", 9, 5]]
    path = matrix(tmp_path / "sections.xlsx", rows, transpose=transpose)
    result = compile_workbook(path)
    assert [len(t.rows) for t in result.parsed.tables] == [2, 2]
    assert [
        [v.value for v in r.values] for t in result.parsed.tables for r in t.rows
    ] == [rows[i] for i in (1, 2, 4, 5)]
    assert all([c.label for c in t.columns] == header for t in result.parsed.tables)
    assert "repeated_header" in {f.code for f in result.findings}


def test_repeated_text_is_not_a_separator(tmp_path):
    path = matrix(
        tmp_path / "words.xlsx",
        [["Name", "City"], ["Red", "Pine"], ["Name", "City"], ["Blue", "River"]],
    )
    result = compile_workbook(path)
    assert len(result.parsed.tables) == 1 and "repeated_header" not in {
        f.code for f in result.findings
    }


@pytest.mark.parametrize("transpose", [False, True])
def test_first_observation_is_missing_text(tmp_path, transpose):
    rows = [
        ["Part", "Count", "Count"],
        ["AB", "Unknown", "Unavailable"],
        ["BA", 4, 6],
        ["BB", 8, 7],
    ]
    path = matrix(tmp_path / "mixed.xlsx", rows, transpose=transpose)
    result = compile_workbook(path)
    (table,) = result.parsed.tables
    assert [c.label for c in table.columns] == rows[0]
    assert [[v.value for v in r.values] for r in table.rows] == rows[1:]
    assert {"mixed_types", "duplicate_header"} <= {f.code for f in result.findings}


@pytest.mark.parametrize("collision", ["hardlink", "same_csv", "schema", "csv_symlink"])
def test_cli_preserves_sources(tmp_path, monkeypatch, collision):
    path = matrix(
        tmp_path / "source.xlsx", [["Name", "Count"], ["Red", 2], ["Blue", 3]]
    )
    schema = tmp_path / "schema.json"
    schema.write_text(
        '{"name":"example","version":"1","fields":[{"name":"count","kind":"number"}]}'
    )
    files = [path, schema]
    before = [p.read_bytes() for p in files]
    output = tmp_path / "out.json"
    csv_path = tmp_path / "table-1.csv"
    if collision == "hardlink":
        output.hardlink_to(path)
    if collision == "same_csv":
        output = csv_path
    if collision == "schema":
        output = schema
    if collision == "csv_symlink":
        csv_path.symlink_to(path)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "uwc",
            str(path),
            "--schema",
            str(schema),
            "--output",
            str(output),
            "--csv-dir",
            str(tmp_path),
        ],
    )
    assert main() == 2
    assert [p.read_bytes() for p in files] == before
    if collision in ("same_csv", "csv_symlink"):
        assert not output.exists()


@pytest.mark.parametrize("transpose", [True, False])
def test_trailing_repetition(tmp_path, transpose):
    rows = [["Asset", "Units"], ["A", 3], ["B", 6], ["Asset", "Units"]]
    result = compile_workbook(
        matrix(tmp_path / "tail.xlsx", rows, row=4, col=2, transpose=transpose)
    )
    (table,) = result.parsed.tables
    assert [c.label for c in table.columns] == rows[0]
    assert len(result.parsed.metadata) == 2 and len(table.rows) == 2
    assert table.proposals[0].transpose == transpose


def test_preflight_preserves_previous_audit_when_csv_collides(tmp_path, monkeypatch):
    source = matrix(
        tmp_path / "data.xlsx", [["Label", "Count"], ["Red", 3], ["Blue", 4]]
    )
    output = tmp_path / "report.json"
    output.write_text("prior")
    csv = tmp_path / "table-1.csv"
    csv.hardlink_to(source)
    original = source.read_bytes()
    monkeypatch.setattr(
        sys,
        "argv",
        ["uwc", str(source), "--output", str(output), "--csv-dir", str(tmp_path)],
    )
    assert main() == 2
    assert output.read_text() == "prior" and source.read_bytes() == original


def test_repeated_header_does_not_cross_merges(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    path = tmp_path / "merged.xlsx"
    for row in [["Code", "Size"], ["A", 3], ["B", 5], ["Code", "Size"], ["C", 4]]:
        wb.active.append(row)
    wb.active.merge_cells("A2:A3")
    wb.save(path)
    result = compile_workbook(path)
    assert len(result.parsed.tables) == 1
    assert "possible_repeat" in {f.code for f in result.findings}

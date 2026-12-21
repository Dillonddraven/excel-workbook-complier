import pytest

from workbook_compiler import compile_workbook
from workbook_compiler.structure import Labels

from .synthetic import matrix


@pytest.mark.parametrize("transpose", [False, True])
@pytest.mark.parametrize(
    "parent", [["Vehicle", "MPH", "RPM"], ["Vehicle", "Reading", "Reading"]]
)
def test_stacked_measurements(tmp_path, transpose, parent):
    book = matrix(
        tmp_path / "units.xlsx",
        [parent, ["Key", "Velocity", "Revolutions"], ["C-8", 9, 350], ["C-9", 8, 320]],
        row=5,
        col=3,
        transpose=transpose,
    )
    res = compile_workbook(book)
    (table,) = res.parsed.tables
    assert [c.path for c in table.columns] == list(
        zip(parent, ["Key", "Velocity", "Revolutions"], strict=True)
    )
    assert table.proposals[0].transpose == transpose
    assert table.proposals[0].depth == 2
    assert any(f.code == "inferred_header_depth" for f in res.findings)
    assert table.rows[0].values[1].value == 9
    assert table.rows[0].values[1].ref.cell == ("E6" if transpose else "D7")


@pytest.mark.parametrize(
    "labels", [("Created by", "Signed by"), ("Site:", "Supervisor:")]
)
def test_metadata_abstention(tmp_path, labels):
    book = matrix(
        tmp_path / "notes.xlsx", [[labels[0], "May"], [labels[1], "Alex"], ["Date:", 4]]
    )
    result = compile_workbook(book)
    assert not result.parsed.tables and len(result.parsed.metadata) == 6
    assert "likely_metadata" in {f.code for f in result.findings}
    assert compile_workbook(book, strategies=(Labels(),)).parsed.tables


def test_real_text_table_and_mixed_first_record(tmp_path):
    text = matrix(
        tmp_path / "labels.xlsx",
        [["Staff", "City"], ["Taylor", "Dublin"], ["Sam", "Cork"]],
    )
    assert len(compile_workbook(text).parsed.tables) == 1
    book = matrix(
        tmp_path / "measurements.xlsx",
        [
            ["Product", "Width", "Height"],
            ["A", "Pending", "Unknown"],
            ["B", 3, 4],
            ["C", 4, 5],
        ],
    )
    res = compile_workbook(book)
    assert not res.parsed.tables[0].proposals[0].transpose
    assert [c.label for c in res.parsed.tables[0].columns] == [
        "Product",
        "Width",
        "Height",
    ]
    assert res.parsed.tables[0].proposals[0].depth == 1
    assert res.parsed.tables[0].rows[0].values[1].value == "Pending"

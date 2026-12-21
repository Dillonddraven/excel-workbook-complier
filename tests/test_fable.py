"""Regressions for the final independent Fable review."""

import pytest
from openpyxl import Workbook

from workbook_compiler import Field, Schema, compile_workbook

from .synthetic import DEV, matrix


def codes(result):
    return {f.code for f in result.findings}


@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize("first", [["John", "Smith", 31], ["10cm", "20cm", 2]])
def test_merged_field_preserves_first_record(tmp_path, flip, first):
    rows = [["Name", None, "Age"], first, ["Ann", "Lee", 28], ["Bo", "Chen", 40]]
    book = Workbook()
    for r in zip(*rows, strict=True) if flip else rows:
        book.active.append(r)
    book.active.merge_cells("A1:A2" if flip else "A1:B1")
    path = tmp_path / "merged.xlsx"
    book.save(path)
    result = compile_workbook(path)
    (table,) = result.parsed.tables
    assert [c.label for c in table.columns] == ["Name", "Name", "Age"]
    assert len(table.rows) == 3 and [v.value for v in table.rows[0].values] == first
    assert "duplicate_header" in codes(result)
    assert table.rows[0].values[0].ref.cell == ("B1" if flip else "A2")


@pytest.mark.parametrize("flip", [False, True])
def test_merged_text_only_requires_review(tmp_path, flip):
    book = Workbook()
    rows = [
        ["Name", None, "City"],
        ["John", "Smith", "Oslo"],
        ["Ann", "Lee", "York"],
        ["Bo", "Chen", "Rio"],
    ]
    for row in zip(*rows, strict=True) if flip else rows:
        book.active.append(row)
    book.active.merge_cells("A1:A2" if flip else "A1:B1")
    path = tmp_path / "names.xlsx"
    book.save(path)
    result = compile_workbook(path)
    assert [[v.value for v in r.values] for r in result.parsed.tables[0].rows] == rows[
        1:
    ]
    assert "inferred_header_depth" in codes(result)
    assert "inferred_header_depth" not in codes(compile_workbook(DEV / "dispatch.xlsx"))


def money(tmp_path, header, formats, expected, total=4):
    book = Workbook()
    for row in [["Item", header], ["A", 1], ["B", 2], ["Total", total]]:
        book.active.append(row)
    for i, fmt in enumerate(formats, 2):
        book.active[f"B{i}"].number_format = fmt
    path = tmp_path / "money.xlsx"
    book.save(path)
    schema = Schema(
        "accounts", "1", (Field("amount", "number", (header,), currency=expected),)
    )
    return compile_workbook(path, schema=schema)


@pytest.mark.parametrize(
    ("header", "fmt", "code"),
    [
        ("Amount (USD)", '"$"#,##0.00', "USD"),
        ("Amount (CAD)", '"$"0', "CAD"),
        ("Amount (EUR)", "[$€-407]0", "EUR"),
        ("Amount", "[$USD] 0", "USD"),
        ("Amount (JPY)", "¥0", "JPY"),
        ("Amount (GBP)", "£0", "GBP"),
    ],
)
def test_symbol_and_compatible_code(tmp_path, header, fmt, code):
    result = money(tmp_path, header, [fmt] * 3, code)
    assert codes(result).isdisjoint(
        {
            "mixed_currencies",
            "ambiguous_currency",
            "currency_mismatch",
            "unchecked_total",
        }
    )
    assert "total_mismatch" in codes(result) and not result.valid
    assert result.parsed.tables[0].columns[1].profile.currencies == (code,)
    assert money(tmp_path, header, [fmt] * 3, code, total=3).valid


@pytest.mark.parametrize(
    ("header", "formats"),
    [
        ("Amount", ['"$"0'] * 3),
        ("Amount", ['"USD"0', '"$"0', '"USD"0']),
        ("Amount (USD)", ['"€"0'] * 3),
        ("Amount (USD)", ['"CAD"0'] * 3),
        ("Amount (USD)", ['"¥"0'] * 3),
    ],
)
def test_lone_or_conflicting_symbol_never_borrows_a_code(tmp_path, header, formats):
    result = money(tmp_path, header, formats, "USD")
    assert {"currency_mismatch", "unchecked_total"} <= codes(result)
    assert not result.valid


@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize("n", [3, 4, 5, 6])
def test_one_record_ambiguous_both_ways(tmp_path, flip, n):
    labels = ["Name", "Score", "Grade", "Rank", "Level", "Units"][:n]
    rows = [labels, ["Alice", *range(1, n)]]
    result = compile_workbook(matrix(tmp_path / "short.xlsx", rows, transpose=flip))
    assert "ambiguous_orientation" in codes(result)
    assert len(result.parsed.tables[0].proposals) == 2


@pytest.mark.parametrize("flip", [False, True])
def test_explicit_orientation_still_controls_one_record(tmp_path, flip):
    from workbook_compiler.structure import Labels

    rows = [["Name", "Score", "Grade"], ["Alice", 5, 7]]
    result = compile_workbook(
        matrix(tmp_path / "one.xlsx", rows, transpose=flip), strategies=(Labels(flip),)
    )
    (table,) = result.parsed.tables
    assert [c.label for c in table.columns] == rows[0]
    assert [[v.value for v in r.values] for r in table.rows] == rows[1:]
    assert "ambiguous_orientation" not in codes(result)


def test_reconciliation_without_contract(tmp_path):
    book = Workbook()
    for row in [["Item", "Amount (USD)"], ["A", 1], ["B", 2], ["Total", 4]]:
        book.active.append(row)
    for pos in ("B2", "B3", "B4"):
        book.active[pos].number_format = '"$"#,##0.00'
    path = tmp_path / "bad.xlsx"
    book.save(path)
    result = compile_workbook(path)
    assert not result.valid and "total_mismatch" in codes(result)
    assert result.raw.sheets[0].cells["B2"].number_format == '"$"#,##0.00'


@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize("deep", [False, True])
def test_anchored_year_headings(tmp_path, flip, deep):
    rows = [
        ["Site", "Visits", None],
        *[[None, "Actual", None]] * int(deep),
        [None, 2024, 2025],
        ["Hill", 3, 4],
        ["River", 6, 8],
    ]
    w = Workbook()
    for line in zip(*rows, strict=True) if flip else rows:
        w.active.append(line)
    w.active.merge_cells(
        start_row=1,
        start_column=1,
        end_row=1 if flip else 2 + deep,
        end_column=2 + deep if flip else 1,
    )
    for i in range(1, 2 + deep):
        w.active.merge_cells(
            start_row=2 if flip else i,
            end_row=3 if flip else i,
            start_column=i if flip else 2,
            end_column=i if flip else 3,
        )
    path = tmp_path / "years.xlsx"
    w.save(path)
    result = compile_workbook(path)
    (table,) = result.parsed.tables
    assert table.columns[0].path == ("Site",)
    assert table.columns[1].path == (
        ("Visits", "Actual", "2024") if deep else ("Visits", "2024")
    )
    assert len(table.rows) == 2 and table.rows[0].values[0].value == "Hill"
    assert [[v.value for v in r.values] for r in result.parsed.tables[0].rows] == rows[
        2 + int(deep) :
    ]
    assert "inferred_header_depth" in codes(result)


def test_locale_is_not_currency(tmp_path):
    res = money(tmp_path, "Amount", ["[$-409]#,##0.00"] * 3, "USD")
    assert res.parsed.tables[0].columns[1].profile.currencies == ()
    assert "currency_mismatch" in codes(res)


def test_row_specific_compatible_symbols(tmp_path):
    result = money(tmp_path, "Amount ($)", ['"USD"0', '"CAD"0', '"USD"0'], "USD")
    assert {"currency_mismatch", "mixed_currencies", "unchecked_total"} <= codes(result)
    assert result.parsed.tables[0].columns[1].profile.currencies == ("CAD", "USD")

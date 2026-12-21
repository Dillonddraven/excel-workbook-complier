import json

from openpyxl import Workbook

from workbook_compiler.compiler import compile_workbook
from workbook_compiler.metrics import analyze_metrics

USD = '"USD"#,##0.00'
YEARS = ["2024", "2025", "2026"]


def run(tmp_path, sheets, calculated=None, formats=None):
    book = Workbook()
    book.remove(book.worksheets[0])
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
        for line in sheet.iter_rows(min_row=2, min_col=2):
            for cell in line:
                cell.number_format = USD
    for ident, fmt in (formats or {}).items():
        name, addr = ident.split("!")
        book[name][addr].number_format = fmt
    path = tmp_path / "book.xlsx"
    book.save(path)
    result = analyze_metrics(compile_workbook(path), calculated or {})
    json.dumps(result)
    return result


def computed(value, **extra):
    return {
        "value": value,
        "status": "ok",
        "cached": None,
        "mismatch": False,
    } | extra


def checks(result, code):
    return {c["cell"]: c["status"] for c in result["checks"] if c["code"] == code}


def statement(noi):
    return [
        ["Line item", *YEARS],
        ["Revenue", 100, 110, 120],
        ["Operating expenses", 40, 45, 50],
        ["Net operating income", *noi],
    ]


def test_noi_uses_computed_values_and_never_the_cache(tmp_path):
    result = run(
        tmp_path,
        {"P&L": statement(["=B2-B3", "=C2-C3", "=D2-D3"])},
        {
            "P&L!B4": computed("60", mismatch=True, cached="99"),
            "P&L!C4": computed("66"),
            "P&L!D4": computed(None, status="unsupported", cached="70"),
        },
    )
    assert checks(result, "identity_noi") == {
        "P&L!B4": "pass",
        "P&L!C4": "fail",
        "P&L!D4": "review",
    }
    assert checks(result, "cache_mismatch") == {"P&L!B4": "review"}
    assert checks(result, "formula_unverified") == {"P&L!D4": "review"}
    found = {m["cell"]: m for m in result["metrics"]}
    assert found["P&L!D4"]["value"] is None
    assert found["P&L!B2"] == {
        "cell": "P&L!B2",
        "metric": "revenue",
        "period": "2024",
        "value": "100",
        "unit": "USD",
        "detail": "numeric input",
    }


def test_labels_match_exactly(tmp_path):
    rows = [
        ["Line item", *YEARS],
        ["Revenue growth", 1, 2, 3],
        ["Revenue (excluding fees)", 1, 2, 3],
        ["Revenue (in thousands)", 1, 2, 3],
    ]
    result = run(tmp_path, {"S": rows})
    assert {m["cell"][:3] for m in result["metrics"]} == {"S!B", "S!C", "S!D"}
    assert {m["cell"][-1] for m in result["metrics"]} == {"4"}
    assert result["metrics"][0]["unit"] == "USD thousands"


def test_mismatched_units_are_not_compared(tmp_path):
    result = run(
        tmp_path,
        {"S": statement([60, 65, 70])},
        formats={"S!C3": '"EUR"#,##0.00'},
    )
    assert checks(result, "identity_noi") == {
        "S!B4": "pass",
        "S!C4": "review",
        "S!D4": "pass",
    }
    assert checks(result, "inconsistent_units") == {"S!C3": "review"}


def test_negative_expense_presentation(tmp_path):
    rows = statement([60, 65, 71])
    rows[2] = ["Operating expenses", -40, -45, -50]
    result = run(tmp_path, {"S": rows})
    assert checks(result, "identity_noi") == {
        "S!B4": "pass",
        "S!C4": "pass",
        "S!D4": "review",
    }


def test_balance_sheet_and_cash_rollforward(tmp_path):
    rows = [
        ["Account", *YEARS],
        ["Total assets", 100, 120, 130],
        ["Total liabilities", 60, 70, 80],
        ["Total equity", 40, 50, 49],
        ["Beginning cash", 5, 8, 12],
        ["Net change in cash", 3, 2, 1],
        ["Ending cash", 8, 10, 13],
    ]
    result = run(tmp_path, {"BS": rows})
    assert checks(result, "identity_total_assets") == {
        "BS!B2": "pass",
        "BS!C2": "pass",
        "BS!D2": "fail",
    }
    assert set(checks(result, "identity_ending_cash").values()) == {"pass"}
    assert checks(result, "cash_rollforward") == {"BS!C5": "pass", "BS!D5": "fail"}


def test_metrics_as_columns(tmp_path):
    rows = [
        ["Year", "Revenue", "Operating expenses", "NOI"],
        [2024, 100, 40, 60],
        [2025, 110, 45, 1],
    ]
    result = run(tmp_path, {"S": rows})
    assert checks(result, "identity_noi") == {"S!D2": "pass", "S!D3": "fail"}


def test_period_and_cross_sheet_warnings(tmp_path):
    first = [["Line item", "2024", "2026", "2026"], ["Revenue", 1, 2, 2]]
    second = [["Line item", "2024", "Q1 2025"], ["Revenue", 9, 2]]
    result = run(tmp_path, {"A": first, "B": second})
    assert checks(result, "period_sequence") == {"A!C1": "review"}
    assert checks(result, "duplicate_period") == {"A!D1": "review"}
    assert checks(result, "mixed_period_type") == {"B!C1": "review"}
    assert checks(result, "cross_sheet_mismatch") == {"B!B2": "review"}


def test_numeric_data_row_is_not_a_period_header(tmp_path):
    rows = [
        ["Line item", *YEARS],
        ["Square feet", 2000, 2001, 2002],
        ["Revenue", 1, 2, 3],
    ]
    result = run(tmp_path, {"S": rows})
    assert [m["period"] for m in result["metrics"]] == YEARS


def test_currency_in_heading_with_plain_and_symbol_formats(tmp_path):
    rows = [["Property USD", *YEARS], *statement([60, 65, 70])[1:]]
    formats = {f"P!{col}{i}": "General" for i in range(2, 5) for col in "BCD"}
    formats["P!C3"] = '"$"#,##0'
    result = run(tmp_path, {"P": rows}, formats=formats)
    assert {p["unit"] for p in result["metrics"]} == {"USD"}
    assert set(checks(result, "identity_noi").values()) == {"pass"}

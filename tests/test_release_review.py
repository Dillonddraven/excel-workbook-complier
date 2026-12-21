"""Reproductions for 0.7 cross-voting, independent of the frozen benchmarks."""

from decimal import Decimal

import pytest
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

from workbook_compiler import InputError
from workbook_compiler.calculation import calculate, sensitivity_scenarios
from workbook_compiler.graph import analyze_graph
from workbook_compiler.metrics import analyze_metrics

from .test_calculation import build, with_cache
from .test_metrics import run


@pytest.mark.parametrize("cache", [150, 999, None])
@pytest.mark.parametrize("array", [True, False])
def test_generated_followers_are_not_inputs(tmp_path, cache, array):
    cells = {
        "A1": "Period",
        "B1": "2024",
        "C1": "2025",
        "A2": "Revenue",
        "B2": 100,
        "C2": 200,
        "A3": "Cost of goods sold",
        "B3": 40,
        "C3": 50,
        "A4": "Gross profit",
        "C4": cache,
        "E4": "=C4*2",
        "E5": "=IFERROR(SUM(C4:D4),0)",
        "E6": "=C2+3",
    }

    def setup(book):
        book.active["B4"] = (
            ArrayFormula("B4:C4", "=B2:C2-B3:C3")
            if array
            else DataTableFormula(ref="B4:C4", r1="C2")
        )
        book.create_sheet("Other")["A1"] = "=S!C4+1"

    result = build(tmp_path, cells, setup)
    reports = calculate(result, {"move": {"S!C2": "300"}})
    for values in (reports["results"], reports["scenarios"][0]["outputs"]):
        for key in ("S!E4", "S!E5", "Other!A1"):
            assert values[key]["status"] == "unsupported"
        assert values["S!E6"]["status"] == "ok"
    assert "S!E4" in analyze_graph(result)["partial"]
    with pytest.raises(InputError):
        calculate(result, {"bad": {"S!C4": "1"}})
    data = analyze_metrics(result, reports["results"])
    if cache is not None:
        assert next(m for m in data["metrics"] if m["cell"] == "S!C4")["value"] is None
        assert (
            next(
                m
                for m in data["checks"]
                if m["cell"] == "S!C4" and m["code"] == "identity_gross_profit"
            )["status"]
            == "review"
        )


def test_missing_array_bounds_fail_closed(tmp_path):
    result = build(
        tmp_path, {"A1": ArrayFormula("A1:B1", "=D1:E1"), "B1": 12, "C1": "=B1+3"}
    )
    result.raw.sheets[0].cells["A1"].formula_attributes.pop("ref")
    assert calculate(result)["results"]["S!C1"]["status"] == "unsupported"
    assert analyze_graph(result)["review_partial"] == ["S"]


@pytest.mark.parametrize(
    "text", ["1e9999", "1e9999999", "1e99999999999999999999999", "1e-400", "1e-900000"]
)
def test_extreme_scenarios_fail_closed(tmp_path, text):
    result = build(tmp_path, {"A1": 100, "A2": "=A1+1"})
    with pytest.raises(InputError):
        calculate(result, {"extreme": {"S!A1": text}})
    with pytest.raises(InputError):
        sensitivity_scenarios(result, ["S!A1"], text)


def test_uncalculable_shock(tmp_path):
    result = build(tmp_path, {"A1": 0, "A2": 1e200})
    with pytest.raises(InputError):
        sensitivity_scenarios(result, ["S!A1"], "1")
    with pytest.raises(InputError):
        sensitivity_scenarios(result, ["S!A2"], "1e200")


def test_small_cache_differences_and_cancellation(tmp_path):
    book = build(
        tmp_path,
        {
            "A1": "=1E-10",
            "A2": "=1E-10",
            "A3": "=0.1+0.2-0.3",
            "A4": "=0",
            "A5": "=1/3",
        },
    )
    vals = ["0", "-1E-10", "5.55E-17", "1E-10", "0.33333333333333331"]
    cached = with_cache(
        book, {f"A{i}": (Decimal(v), "n") for i, v in enumerate(vals, 1)}
    )
    rows = calculate(cached)["results"]
    assert {k for k, v in rows.items() if v["mismatch"]} == {"S!A1", "S!A2", "S!A4"}


@pytest.mark.parametrize("rhs", ["INDEX(C2:C10,3)", "OFFSET(B2,3,0)"])
def test_reference_returning_range_preserves_endpoint(tmp_path, rhs):
    book = build(
        tmp_path,
        {
            "E2": f"=SUM(B2:{rhs})",
            "E3": f"=SUM(B3:{rhs.replace('2', '3').replace('10', '11')})",
            "E4": f"=SUM('New Sheet'!$B2:{rhs})",
        },
        lambda b: b.create_sheet("New Sheet"),
    )
    graph = analyze_graph(book)
    assert "S!B2" in graph["precedents"]["S!E2"]
    assert "New Sheet!B2" in graph["precedents"]["S!E4"]
    assert all(
        "dynamic_reference" in reasons for reasons in graph["partial_reasons"].values()
    )
    assert graph["fingerprints"]["S!E2"] == graph["fingerprints"]["S!E3"]
    for f in book.formulas:
        assert f.expression == book.raw.lookup(f.source).formula
        assert all(t.text == f.expression[t.start : t.end] for t in f.tokens)
    assert all(
        v["status"] == "unsupported" for v in calculate(book)["results"].values()
    )


@pytest.mark.parametrize("year", [2001, "2001"])
def test_year_like_identifiers_do_not_start_financial_periods(tmp_path, year):
    rows = [
        ["Unit", "Revenue", "Operating expenses", "NOI"],
        [year, 100, 40, 60],
        [2002, 120, 50, 70],
        [],
        ["Sq ft", "Beds", "Baths", "Floor"],
        [1950, 3, 2, 4],
    ]
    assert run(tmp_path, {"Data": rows}) == {"metrics": [], "checks": []}


def test_across_periods_end_at_table_boundary(tmp_path):
    rows = [
        ["Year", "Revenue", "Operating expenses", "NOI"],
        [2024, 100, 40, 60],
        [2026, 120, 50, 70],
        [2026, 110, 45, 65],
        [],
        [1950, 3, 2, 4],
    ]
    result = run(tmp_path, {"Data": rows})
    assert len(result["metrics"]) == 9
    assert {(c["cell"], c["code"]) for c in result["checks"]} >= {
        ("Data!A3", "period_sequence"),
        ("Data!A4", "duplicate_period"),
    }


def test_negative_deduction_reversal_requires_review(tmp_path):
    rows = [
        ["Period", "2024", "2025"],
        ["Revenue", 100, 100],
        ["Cost of goods sold", -40, -40],
        ["Gross profit", 60, 140],
    ]
    assert [c["status"] for c in run(tmp_path, {"IS": rows})["checks"]] == [
        "pass",
        "review",
    ]


def test_numeric_text_formula_is_not_financial_amount(tmp_path):
    book = build(
        tmp_path, {"A1": "Period", "B1": "2025", "A2": "Revenue", "B2": '="100"'}
    )
    assert (
        analyze_metrics(book, calculate(book)["results"])["metrics"][0]["value"] is None
    )

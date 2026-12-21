import json
import operator
import random
import time
from dataclasses import replace
from decimal import Decimal

import pytest
from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.formula import ArrayFormula

from examples.finance_trace import make_model
from workbook_compiler import compile_workbook
from workbook_compiler.calculation import calculate, sensitivity_scenarios
from workbook_compiler.ingest import InputError

OPERATIONS = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
}


def build(tmp_path, cells, setup=None):
    book = Workbook()
    book.active.title = "S"
    for key, value in cells.items():
        book.active[key] = value
    if setup:
        setup(book)
    path = tmp_path / "calc.xlsx"
    book.save(path)
    return compile_workbook(path)


def with_cache(result, caches):
    """Stand in for values Excel would have saved. openpyxl cannot write them."""
    (sheet, *rest) = result.raw.sheets
    cells = dict(sheet.cells)
    for key, (value, storage) in caches.items():
        lexical = str(value)
        cells[key] = replace(cells[key], value=value, lexical=lexical, storage=storage)
    raw = replace(result.raw, sheets=(replace(sheet, cells=cells), *rest))
    return replace(result, raw=raw)


def evaluate(tmp_path, formula, cells=None):
    out = calculate(build(tmp_path, {**(cells or {}), "Z99": formula}))
    json.dumps(out)
    row = out["results"]["S!Z99"]
    return row["value"] if row["status"] in ("ok", "error") else row["status"]


DATA = {
    "A1": 10,
    "A2": 20,
    "A3": "text",
    "A5": True,
    "A6": 30,
    "B1": 1,
    "B2": 2,
    "B3": 3,
    "C1": "=1/0",
    "D1": "5",
}


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        # Excel precedence: prefix minus before ^, and ^ from left to right.
        ("=-2^2", "4"),
        ("=0-2^2", "-4"),
        ("=2^3^2", "64"),
        ("=2^-1", "0.5"),
        ("=-5%", "-0.05"),
        ("=200*10%+1", "21"),
        ("=1+2*3-4/2", "5"),
        ("=(1+2)*3", "9"),
        ("=--3", "3"),
        ("=1&2+3", "15"),
        ("=1+1=2", "TRUE"),
        ("=0.1+0.2=0.3", "TRUE"),
        ("=1/3*3=1", "TRUE"),
        ("=1.1-1-0.1", "0"),
        ("=1/3", "0.333333333333333"),
        ("=1E+300*1E+300", "#NUM!"),
        ("=0^0", "#NUM!"),
        ("=0^-1", "#DIV/0!"),
        ("=1/0", "#DIV/0!"),
        ("=#N/A+1/0", "#N/A"),
        ("=1/0+#N/A", "#DIV/0!"),
        ('="a""b"&TRUE', 'a"bTRUE'),
        ('="abc"="ABC"', "TRUE"),
        ('="a">5', "TRUE"),
        ('="x"+1', "#VALUE!"),
        ("=D1+1", "6"),
        ("=TRUE+1", "2"),
        # References and blanks.
        ("=A4", "0"),
        ('=A4&""', ""),
        ('=A4=""', "TRUE"),
        ("=A4=0", "TRUE"),
        # Aggregates skip non-numbers in ranges but convert typed-in arguments.
        ("=SUM(A1:A6)", "60"),
        ('=SUM(A1:A6,"2",TRUE)', "63"),
        ("=SUM(A:A)", "60"),
        ("=SUM(A3)", "0"),
        ("=SUM(1,,2)", "3"),
        ("=AVERAGE(A1:A6)", "20"),
        ("=AVERAGE(A3:A4)", "#DIV/0!"),
        ("=COUNT(A1:C6)", "6"),
        ("=COUNTA(A1:A6)", "5"),
        ("=MIN(A1:A6)", "10"),
        ("=MAX(A3:A4)", "0"),
        ("=PRODUCT(B1:B3)", "6"),
        ("=SUM({1,2;3,4})", "10"),
        ("=SUM(C1,1)", "#DIV/0!"),
        ("=SUMPRODUCT(A1:A3,B1:B3)", "50"),
        ("=SUMPRODUCT(A1:A3,B1:B2)", "#VALUE!"),
        # Control flow only reads the selected branch.
        ("=IF(A1>5,B2,C1)", "2"),
        ("=IF(FALSE,1)", "FALSE"),
        ("=IF(TRUE,,1)", "0"),
        ("=SUM(IF(TRUE,B1:B3,0))", "6"),
        ('=IF(TRUE,1,INDIRECT("A1"))', "1"),
        ("=IFERROR(C1,7)", "7"),
        ("=IFERROR(EXP(1000),7)", "7"),
        ("=IFERROR(1E+300^9999,7)", "7"),
        ("=IFNA(C1,7)", "#DIV/0!"),
        ("=IFNA(NA(),7)", "7"),
        ("=CHOOSE(2,C1,5)", "5"),
        ("=CHOOSE(3,1,5)", "#VALUE!"),
        ("=AND(B1:B3,TRUE)", "TRUE"),
        ("=OR(FALSE,0)", "FALSE"),
        ("=AND(A3:A4)", "#VALUE!"),
        ("=NOT(A4)", "TRUE"),
        ("=ISERROR(C1)", "TRUE"),
        ("=ISBLANK(A4)", "TRUE"),
        # Rounding works on 15 digits, half away from zero.
        ("=ROUND(2.5,0)", "3"),
        ("=ROUND(-2.5,0)", "-3"),
        ("=ROUND(1.0049999999999999,2)", "1.01"),
        ("=ROUND(1234,-2)", "1200"),
        ("=ROUNDUP(1.21,1)", "1.3"),
        ("=ROUNDDOWN(-1.29,1)", "-1.2"),
        ("=TRUNC(-1.9)", "-1"),
        ("=INT(-1.5)", "-2"),
        ("=MOD(-3,2)", "1"),
        ("=MOD(3,-2)", "-1"),
        ("=MOD(3,0)", "#DIV/0!"),
        ("=SQRT(-1)", "#NUM!"),
        ("=LN(0)", "#NUM!"),
        ("=LOG(8,2)", "3"),
        ("=ABS(-4)+SIGN(-4)", "3"),
    ],
)
def test_spreadsheet_semantics(tmp_path, formula, expected):
    assert evaluate(tmp_path, formula, DATA) == expected


@pytest.mark.parametrize(
    "formula",
    [
        '=INDIRECT("A1")',
        "=IFERROR(VLOOKUP(1,A1:B3,2),0)",
        "=TODAY()",
        "=[1]Other!A1",
        "=UnknownName+1",
        "=A1:A3+1",
        "=A1:A3 B1",
        "=SUM((A1,B1))",
        '="1/2/2024"+1',
        '="a"<"b"',
        "=(-8)^(1/3)",
        "=IRR({-100,230,-132})",
        "=PMT(0.1)",
        "=IFERROR(FOO(1),0)",
        "=" + "+".join(["1"] * 400),
    ],
)
def test_unsupported_is_never_an_error_or_a_guess(tmp_path, formula):
    assert evaluate(tmp_path, formula, DATA) == "unsupported"


@pytest.mark.parametrize(
    ("formula", "expected", "tolerance"),
    [
        # Published Excel documentation examples.
        ("=PMT(8%/12,10,10000)", "-1037.03", "0.01"),
        ("=PMT(8%/12,10,10000,0,1)", "-1030.16", "0.01"),
        ("=PMT(6%/12,18*12,0,50000)", "-129.08", "0.01"),
        ("=PV(0.08/12,12*20,500,,0)", "-59777.15", "0.01"),
        ("=FV(0.06/12,10,-200,-500,1)", "2581.40", "0.01"),
        ("=NPER(0.12/12,-100,-1000,10000,1)", "59.6738657", "0.0000001"),
        ("=NPER(0.12/12,-100,-1000)", "-9.57859404", "0.0000001"),
        ("=RATE(4*12,-200,8000)", "0.0077", "0.0001"),
        ("=IPMT(0.1/12,1,3*12,8000)", "-66.67", "0.01"),
        ("=IPMT(0.1,3,3,8000)", "-292.45", "0.01"),
        ("=PPMT(0.1/12,1,2*12,2000)", "-75.62", "0.01"),
        ("=PPMT(0.08,10,10,200000)", "-27598.05", "0.01"),
        ("=CUMIPMT(0.09/12,30*12,125000,13,24,0)", "-11135.23", "0.01"),
        ("=CUMPRINC(0.09/12,30*12,125000,13,24,0)", "-934.1071", "0.0001"),
        ("=NPV(0.1,-10000,3000,4200,6800)", "1188.44", "0.01"),
        ("=IRR({-70000,12000,15000,18000,21000})", "-0.021", "0.001"),
        ("=IRR({-70000,12000,15000,18000,21000,26000})", "0.087", "0.001"),
        ("=MIRR({-120000,39000,30000,21000,37000,46000},10%,12%)", "0.126", "0.001"),
        ("=EFFECT(0.0525,4)", "0.0535427", "0.0000001"),
        ("=NOMINAL(0.053543,4)", "0.05250032", "0.00000001"),
        ("=FVSCHEDULE(1,{0.09,0.11,0.1})", "1.33089", "0.00000001"),
        ("=SLN(30000,7500,10)", "2250", "0"),
        ("=SYD(30000,7500,10,1)", "4090.91", "0.01"),
        (
            "=XIRR({-10000,2750,4250,3250,2750},{39448,39508,39751,39859,39904})",
            "0.373362535",
            "0.00000001",
        ),
        (
            "=XNPV(0.09,{-10000,2750,4250,3250,2750},{39448,39508,39751,39859,39904})",
            "2086.65",
            "0.01",
        ),
        ("=PMT(0,10,1000)", "-100", "0"),
        ("=NPER(0,-100,1000)", "10", "0"),
        ("=RATE(10,-100,1000)", "0", "0"),
        ("=FV(1E-40,10,-100)", "1000", "0"),
    ],
)
def test_finance(tmp_path, formula, expected, tolerance):
    actual = Decimal(evaluate(tmp_path, formula))
    assert abs(actual - Decimal(expected)) <= Decimal(tolerance)


@pytest.mark.parametrize("kind", [0, 1])
def test_payment_identities(tmp_path, kind):
    parts = f"0.01,4,24,9000,-500,{kind}"
    total = f"0.01,24,9000,-500,{kind}"
    cells = {
        "A1": f"=IPMT({parts})+PPMT({parts})-PMT({total})",
        "A2": f"=FV(0.01,24,PMT({total}),9000,{kind})",
        "A3": f"=PV(0.01,24,PMT({total}),-500,{kind})",
        "A4": f"=RATE(24,PMT({total}),9000,-500,{kind})",
        "A5": f"=NPER(0.01,PMT({total}),9000,-500,{kind})",
    }
    results = calculate(build(tmp_path, cells))["results"]
    assert [r["value"] for r in results.values()] == ["0", "-500", "9000", "0.01", "24"]


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("=IRR({1,2,3})", "#NUM!"),
        ("=IRR({-1,0})", "#NUM!"),
        ("=PMT(0.1,0,1)", "#NUM!"),
        ("=NPER(0,0,5)", "#NUM!"),
        ("=IPMT(0.1,5,4,100)", "#NUM!"),
        ("=NPV(-1,5)", "#DIV/0!"),
        ("=MIRR({1,2},0.1,0.1)", "#DIV/0!"),
        ("=XIRR({-1,2},{50,40})", "#NUM!"),
        ("=XNPV(0.1,{-1,2},{50})", "#NUM!"),
        ("=SLN(1,1,0)", "#DIV/0!"),
        ("=PMT(1/0,1,1)", "#DIV/0!"),
        ("=RATE(1E+200,-1,10)", "limit"),
        ("=CUMIPMT(0.1,1E+12,1,1,1E+12,0)", "limit"),
    ],
)
def test_finance_boundaries(tmp_path, formula, expected):
    assert evaluate(tmp_path, formula) == expected


def test_tree_shape_and_spans(tmp_path):
    formula = "=PMT(Rate/12, 36,-'Q 1'!$A$1,,1)*(1+2%)&Tbl[Col]"

    def setup(book):
        book.create_sheet("Q 1")["A1"] = 5
        book.defined_names.add(DefinedName("Rate", attr_text="'Q 1'!$A$1"))

    result = build(tmp_path, {"A1": formula}, setup)
    out = calculate(result)
    tree = out["trees"]["S!A1"]
    assert (tree["type"], tree["op"]) == ("binary", "&")
    assert tree["right"] | {"start": 0, "end": 0} == {
        "type": "unsupported",
        "text": "Tbl[Col]",
        "reason": "structured_reference",
        "start": 0,
        "end": 0,
    }
    call, growth = tree["left"]["left"], tree["left"]["right"]
    assert formula[call["start"] : call["end"]] == "PMT(Rate/12, 36,-'Q 1'!$A$1,,1)"
    assert formula[growth["start"] : growth["end"]] == "(1+2%)"
    assert call["supported"] and call["name"] == "PMT"
    kinds = ["binary", "number", "unary", "missing", "number"]
    assert [a["type"] for a in call["args"]] == kinds
    rate = call["args"][0]["left"]
    assert (rate["sheet"], rate["first"], rate["last"]) == ("Q 1", "A1", "A1")
    assert rate["named"] and not call["args"][2]["operand"]["named"]
    assert out["results"]["S!A1"]["status"] == "unsupported"


def test_cycles_propagate_and_are_not_caught(tmp_path):
    cells = {
        "A1": "=B1+1",
        "B1": "=C1",
        "C1": "=A1+D1",
        "D1": 4,
        "E1": "=IFERROR(A1,0)",
        "F1": "=F1",
        "G1": "=IF(D1=4,1,G1)",
        "H1": "=SUM(D1:D9)",
        "D9": "=H1",
    }
    results = calculate(build(tmp_path, cells))["results"]
    assert {k for k, v in results.items() if v["status"] == "cycle"} == {
        "S!A1",
        "S!B1",
        "S!C1",
        "S!E1",
        "S!F1",
        "S!H1",
        "S!D9",
    }
    assert results["S!A1"]["value"] is None
    assert results["S!G1"]["value"] == "1"


def test_unsupported_and_errors_propagate_differently(tmp_path):
    cells = {"A1": "=NOW()", "A2": "=A1+1", "A3": "=#REF!", "A4": "=A3+1", "A5": "=1"}
    rows = calculate(build(tmp_path, cells))["results"]
    assert [(r["value"], r["status"]) for r in rows.values()] == [
        (None, "unsupported"),
        (None, "unsupported"),
        ("#REF!", "error"),
        ("#REF!", "error"),
        ("1", "ok"),
    ]


def test_cache_comparison(tmp_path):
    formulas = {
        "A1": "=1/3",
        "A2": "=1+1",
        "A3": "=1/0",
        "A4": "=1/0",
        "A5": '="5"',
        "A6": "=1=1",
        "A7": "=NOW()",
        "A8": "=2+2",
        "A9": "=XIRR({-10000,2750,4250,3250,2750},{39448,39508,39751,39859,39904})",
        "A10": "=1000000000*1",
    }
    caches = {
        "A1": (Decimal("0.33333333333333331"), "n"),
        "A2": (Decimal(3), "n"),
        "A3": ("#DIV/0!", "e"),
        "A4": (Decimal(1), "n"),
        "A5": (Decimal(5), "n"),
        "A6": (True, "b"),
        "A7": (Decimal(46000), "n"),
        "A9": (Decimal("0.373362535"), "n"),
        "A10": (Decimal("1000000001"), "n"),
    }
    rows = calculate(with_cache(build(tmp_path, formulas), caches))["results"]
    wrong = {k for k, v in rows.items() if v["mismatch"]}
    assert wrong == {"S!A2", "S!A4", "S!A5", "S!A10"}
    assert rows["S!A8"]["cached"] is None
    assert rows["S!A7"] == {
        "value": None,
        "status": "unsupported",
        "cached": "46000",
        "mismatch": False,
    }


def test_example_model_and_scenarios(tmp_path):
    path = tmp_path / "finance.xlsx"
    make_model(path)
    result = compile_workbook(path)
    out = calculate(
        result,
        {
            "Higher rate": {"Inputs!B2": "0.12"},
            "Nothing owed": {"Inputs!B4": "0", "Cash Flows!B2": "100"},
            "Same": {},
        },
    )
    json.dumps(out)
    payment = Decimal(out["results"]["Summary!B2"]["value"])
    assert round(payment, 2) == Decimal("365.06")
    higher, nothing, same = out["scenarios"]
    assert higher["name"] == "Higher rate" and higher["inputs"] == {"Inputs!B2": "0.12"}
    moved = higher["outputs"]["Summary!B2"]
    assert Decimal(moved["delta"]) == Decimal(moved["value"]) - payment > 0
    assert higher["outputs"]["Summary!B4"]["delta"] == "0"
    assert nothing["outputs"]["Summary!B2"]["value"] == "0"
    assert nothing["outputs"]["Summary!B4"] == {
        "value": "#NUM!",
        "delta": None,
        "status": "error",
    }
    assert {o["delta"] for o in same["outputs"].values()} == {"0"}
    assert out["results"] == calculate(result)["results"]


def test_sensitivity_scenarios(tmp_path):
    result = build(tmp_path, {"A1": 200, "A2": 3, "B1": "=A1*A2"})
    cases = sensitivity_scenarios(result, ["S!A1", "S!A2"], "5")
    assert cases["S!A1 -5%"] == {"S!A1": "190"}
    deltas = [
        s["outputs"]["S!B1"]["delta"] for s in calculate(result, cases)["scenarios"]
    ]
    assert deltas == ["-30", "30", "-30", "30"]
    for percent in ("0", "-5", "x", "NaN"):
        with pytest.raises(InputError):
            sensitivity_scenarios(result, ["S!A1"], percent)


@pytest.mark.parametrize(
    "inputs",
    [
        {"S!B1": "1"},
        {"S!C1": "1"},
        {"S!D1": "1"},
        {"S!a1": "1"},
        {"s!A1": "1"},
        {"A1": "1"},
        {"No!A1": "1"},
        {"S!A1": "NaN"},
        {"S!A1": "Infinity"},
        {"S!A1": "1e400"},
        {"S!A1": "1e9999999999999999999"},
        {"S!A1": ""},
        {"S!A1": "=2"},
        {"S!A1": "5%"},
    ],
)
def test_scenario_inputs_are_strict(tmp_path, inputs):
    result = build(tmp_path, {"A1": 1, "B1": "=A1", "C1": "words"})
    with pytest.raises(InputError):
        calculate(result, {"bad": inputs})


def test_array_formula_results_are_not_sources(tmp_path):
    cells = {"A1": 1, "A2": 2, "B2": 4, "C1": "=SUM(B1:B2)"}

    def setup(book):
        book.active["B1"] = ArrayFormula("B1:B2", "=A1:A2*2")

    result = build(tmp_path, cells, setup)
    out = calculate(result)
    assert out["trees"]["S!B1"]["type"] == "binary"
    assert {r["status"] for r in out["results"].values()} == {"unsupported"}
    with pytest.raises(InputError):
        calculate(result, {"x": {"S!B2": "9"}})


def test_shared_text_dates_and_sheet_names(tmp_path):
    from datetime import date

    def setup(book):
        sheet = book.create_sheet("O'Brien! 1")
        sheet["A1"] = date(2024, 1, 2)
        sheet["A2"] = "=A1-S!A1"

    out = calculate(build(tmp_path, {"A1": date(2024, 1, 1)}, setup))
    assert out["results"]["O'Brien! 1!A2"]["value"] == "1"


def test_long_chain_and_running_totals(tmp_path):
    # Reversed order forces every formula to wait for the next one.
    cells = {f"A{i}": f"=A{i + 1}+1" for i in range(1, 5000)} | {"A5000": 1}
    out = calculate(build(tmp_path, cells))
    assert out["results"]["S!A1"]["value"] == "5000"


def test_work_limit_is_explicit(tmp_path, monkeypatch):
    monkeypatch.setattr("workbook_compiler.calculation.BASE_WORK", 200)
    cells = {f"A{i}": i for i in range(1, 501)}
    cells |= {"B1": "=1+1", "B2": "=SUM(A1:A500)", "B3": "=IFERROR(B2,0)"}
    rows = calculate(build(tmp_path, cells))["results"]
    assert [r["status"] for r in rows.values()] == ["ok", "limit", "limit"]


def test_expensive_powers_and_deep_trees_are_bounded(tmp_path):
    started = time.monotonic()
    cells = {
        "A1": "=1.0000001^1E+15",
        "A2": "=EXP(1E+300)",
        "A3": "=" + "(" * 60 + "1" + ")" * 60,
        "A4": "=" + "(" * 70 + "1" + ")" * 70,
        "A5": "=" + "-" * 150 + "1",
        "A6": "=" + "IF(TRUE," * 60 + "1" + ")" * 60,
        "A7": "=" + "+".join(["1"] * 190),
    }
    out = calculate(build(tmp_path, cells))
    json.dumps(out, indent=1)
    values = [r["value"] for r in out["results"].values()]
    assert values == ["#NUM!", "#NUM!", "1", None, "1", "1", "190"]
    assert time.monotonic() - started < 5


def test_random_arithmetic_matches_floats(tmp_path):
    rng = random.Random(7)
    cells, expected = {}, {}

    def expression(depth):
        if not depth:
            digit = rng.randint(1, 9)
            return str(digit), float(digit)
        name = rng.choice("+-*/")
        (left, a), (right, b) = expression(depth - 1), expression(depth - 1)
        value = None
        if a is not None and b is not None and (name != "/" or b):
            value = OPERATIONS[name](a, b)
        return f"({left}{name}{right})", value

    for i in range(1, 101):
        text, value = expression(3)
        cells[f"A{i}"] = "=" + text
        expected[f"S!A{i}"] = value
    rows = calculate(build(tmp_path, cells))["results"]
    for key, value in expected.items():
        if value is None:
            assert rows[key]["value"] == "#DIV/0!"
        else:
            assert float(rows[key]["value"]) == pytest.approx(value, rel=1e-9, abs=1e-9)

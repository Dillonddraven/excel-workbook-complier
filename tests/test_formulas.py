import json
import os
import sys
from zipfile import ZipFile

import pytest
from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName

from examples.finance_trace import make_model
from workbook_compiler import Limits, compile_workbook, trace_formula
from workbook_compiler.cli import main
from workbook_compiler.model import Ref
from workbook_compiler.outputs import audit
from workbook_compiler.worker import bounded_audit

from .synthetic import DEV, matrix


def test_finance_trace(tmp_path):
    path = tmp_path / "finance.xlsx"
    make_model(path)
    result = compile_workbook(path)
    assert result.valid
    payment, annual, irr, npv = result.formulas
    assert payment.source == Ref("Summary", "B2")
    assert payment.financial_calls[0].name == "PMT"
    assert annual.references[0].first == "B2"
    assert irr.financial_calls[0].name == "XIRR"
    assert [a.role for a in npv.financial_calls[0].arguments] == [
        "rate",
        "values",
        "dates",
    ]
    assert [(r.sheet, r.first, r.last) for r in npv.references] == [
        ("Inputs", "B2", "B2"),
        ("Cash Flows", "B2", "B5"),
        ("Cash Flows", "A2", "A5"),
    ]
    assert all(not f.limitations for f in result.formulas)
    assert all(result.raw.lookup(f.source).value is None for f in result.formulas)
    assert len(json.loads(audit(result))["formulas"]) == 4
    trace = trace_formula(result, "summary!$b$3")
    assert "PMT  rate=AnnualRate/12, nper=Inputs!B3, pv=-Inputs!B4" in trace
    assert "AnnualRate -> Inputs!B2" in trace and "Inputs!B4 = 12000" in trace
    assert "Direct dependents: Summary!B4, Summary!B5" in trace_formula(
        result, "'Cash Flows'!B4"
    )


def test_nested_roles_and_source_spans(tmp_path):
    expr = '= IF(TRUE,  NPV( 5%,SUM(B2:B3,2),-B4), PMT(1.25E-2,12,-C2,,1))&"A99""B42"'
    result = compile_workbook(matrix(tmp_path / "nested.xlsx", [[expr]]))
    (f,) = result.formulas
    assert f.expression == expr
    assert all(expr[t.start : t.end] == t.text for t in f.tokens)
    assert [t.text for t in f.tokens if t.kind == "financial_function"] == [
        "NPV(",
        "PMT(",
    ]
    assert {
        "operator-prefix",
        "operator-postfix",
        "logical",
        "number",
        "text",
        "whitespace",
    } <= {t.kind for t in f.tokens}
    assert [f.tokens[r.token_index].text for r in f.references] == ["B2:B3", "B4", "C2"]
    assert [
        [(a.role, expr[a.start : a.end]) for a in c.arguments]
        for c in f.financial_calls
    ] == [
        [("rate", " 5%"), ("value1", "SUM(B2:B3,2)"), ("value2", "-B4")],
        [("rate", "1.25E-2"), ("nper", "12"), ("pv", "-C2"), ("fv", ""), ("type", "1")],
    ]
    assert not result.parsed.tables


def test_quoted_sheet_and_hidden_inputs(tmp_path):
    book = Workbook()
    s = book.create_sheet("O'Brien ! 1")
    s.sheet_state = "hidden"
    s["B2"] = "=A1+5"
    book.active["D2"] = "=_xlfn.xirr('O''Brien ! 1'!$B2:B$8,A2:A8)"
    path = tmp_path / "quoted.xlsx"
    book.save(path)
    result = compile_workbook(path)
    assert result.formulas[0].financial_calls[0].name == "XIRR"
    assert result.formulas[0].references[0].sheet == s.title
    assert "'O''Brien ! 1'!A1 = [blank]" in trace_formula(result, "Sheet!D2")
    assert "Sheet!D2" in trace_formula(result, "'O''Brien ! 1'!B2")


def test_name_scope_and_shadowing(tmp_path):
    book = Workbook()
    book.defined_names.add(DefinedName("RateInput", attr_text="Sheet!$C$9"))
    book.active["A1"] = "=rateinput"
    other = book.create_sheet("Local")
    other.defined_names.add(DefinedName("RateInput", attr_text="Sheet!$D$1:$D$3"))
    other["A1"] = "=SUM(RATEINPUT)"
    other["B1"] = "=LET(RateInput,7,RateInput)"
    path = tmp_path / "scope.xlsx"
    book.save(path)
    a, b, c = compile_workbook(path).formulas
    assert a.references[0].first == "C9"
    assert b.references[0].last == "D3"
    assert not c.references and c.limitations


@pytest.mark.parametrize(
    ("operand", "reason"),
    [
        ('INDIRECT("D1")', "dynamic_reference"),
        ("OFFSET(C2,0,1)", "dynamic_reference"),
        ("'[Other.xlsx]Sheet'!C1", "external_workbook"),
        ("Table1[Net]", "structured_reference"),
        ("RateInput", "name_or_expression"),
        ("XFE1", "outside_grid_or_name"),
        ("Missing!C1", "unknown_sheet"),
        ("First:Last!A1", "multi_sheet_reference"),
        ("#REF!", "broken_reference"),
    ],
)
def test_unsupported_retains_known_inputs(tmp_path, operand, reason):
    result = compile_workbook(matrix(tmp_path / "partial.xlsx", [[f"=B5+{operand}"]]))
    (f,) = result.formulas
    assert f.references[0].first == "B5"
    assert all(r.first != "D1" for r in f.references)
    assert f.limitations == (reason,)
    assert any(
        i.code == "formula_trace_partial" and i.location == "Data!A1"
        for i in result.findings
    )


@pytest.mark.parametrize("expr", ["=SUM(A1", "=B2)", '="missing', "=C3#"])
def test_unsupported_syntax_is_local(tmp_path, expr):
    result = compile_workbook(matrix(tmp_path / "broken.xlsx", [[expr, "=C3"]]))
    first, second = result.formulas
    assert result.raw.lookup(first.source).formula == expr
    assert (
        first.limitations == ("unsupported_formula",)
        and second.references[0].first == "C3"
    )


def test_cycle_and_sparse_ranges(tmp_path):
    result = compile_workbook(
        matrix(
            tmp_path / "sparse.xlsx",
            [["=SUM(B:B)", "=A1+A1"], [None, 4], ["=SUM(2:2)"]],
        )
    )
    first, _, last = result.formulas
    assert first.references[0].last == "B1048576" and last.references[0].last == "XFD2"
    trace = trace_formula(result, "Data!A1")
    assert "[cycle]" in trace and "Data!B2 = 4" in trace
    assert "Direct dependents: Data!A1, Data!A3" in trace_formula(result, "Data!B2")


def test_shared_relative_absolute_and_cached(tmp_path):
    path = matrix(tmp_path / "base.xlsx", [["=A2+$C$2", "=D1", "=D2"]])
    actual = tmp_path / "shared.xlsx"
    with ZipFile(path) as src, ZipFile(actual, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name.endswith("sheet1.xml"):
                data = data.replace(
                    b"<f>A2+$C$2</f>", b'<f t="shared" si="2" ref="A1:B1">A2+$C$2</f>'
                )
                data = data.replace(b"<v />", b"<v></v>").replace(
                    b"<f>D1</f><v></v>", b'<f t="shared" si="2"/><v>7</v>'
                )
                data = data.replace(b"<f>D2</f>", b'<f t="shared" si="9"/>')
            dst.writestr(name, data)
    result = compile_workbook(actual)
    master, copy, orphan = result.formulas
    assert copy.shared_origin == master.source
    assert copy.expression == "=B2+$C$2"
    assert result.raw.lookup(copy.source).formula == "="
    assert result.raw.lookup(copy.source).value == 7
    assert "[cached 7]" in trace_formula(result, "Data!B1")
    assert not orphan.tokens and orphan.limitations == ("missing_formula_body",)


def test_token_budget(tmp_path):
    result = compile_workbook(
        matrix(tmp_path / "limit.xlsx", [["=A2", "=B2"]]),
        limits=Limits(formula_tokens=2),
    )
    assert result.formulas[0].expression == "=A2"
    assert result.formulas[1].limitations == ("token_limit",)
    assert result.raw.sheets[0].cells["B1"].formula == "=B2"


def test_cli_trace(tmp_path, monkeypatch):
    out = tmp_path / "trace.txt"
    args = [
        "uwc",
        str(DEV / "dispatch.xlsx"),
        "--output",
        str(out),
        "--trace",
        "Dispatch!C11",
    ]
    monkeypatch.setattr(sys, "argv", args)
    assert main() == 0
    previous = out.read_text()
    assert "Dispatch!C10 = 7" in previous
    for target in [
        "NoSheet!A1",
        "A1",
        "Dispatch!XFE1",
        "Dispatch!A0",
        "Dispatch!A1:B2",
    ]:
        args[-1] = target
        assert main() == 2 and out.read_text() == previous


@pytest.mark.skipif(os.name != "posix", reason="POSIX worker")
def test_bounded_finance(tmp_path):
    path = tmp_path / "model.xlsx"
    make_model(path)
    result = compile_workbook(path)
    assert bounded_audit(path) == (audit(result), result.valid)
    assert bounded_audit(path, trace="Summary!B5") == (
        trace_formula(result, "Summary!B5"),
        result.valid,
    )

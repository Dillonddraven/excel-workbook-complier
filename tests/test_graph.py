import json
from dataclasses import replace
from zipfile import ZipFile

import pytest
from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.worksheet.worksheet import Worksheet

from workbook_compiler import Limits, compile_workbook
from workbook_compiler import graph as graph_module
from workbook_compiler.graph import analyze_graph

from .synthetic import matrix


def test_sparse_cross_sheet_edges_and_components(tmp_path):
    workbook = Workbook()
    summary = workbook.active
    assert isinstance(summary, Worksheet)
    summary.title = "Summary"
    inputs = workbook.create_sheet("O'Brien ! 1")
    inputs.sheet_state = "hidden"
    inputs["B4"] = 37
    inputs["B1048576"] = 21
    inputs["B3"].number_format = "0.00"
    inputs["B7"] = "=Summary!A1"
    summary["A1"] = "=SUM('o''brien ! 1'!B:B)+'O''Brien ! 1'!B4+B1"
    summary["B1"] = "=A1+C1"
    summary["C1"] = "=C1"
    summary["D1"] = "=C1+D1"
    summary["E1"] = "=A20"
    workbook.defined_names.add(DefinedName("Manual", attr_text="'O''Brien ! 1'!$B$4"))
    summary["F1"] = "=Manual+9"
    path = tmp_path / "graph.xlsx"
    workbook.save(path)

    graph = analyze_graph(compile_workbook(path))
    assert graph["precedents"]["Summary!A1"] == [
        "O'Brien ! 1!B1048576",
        "O'Brien ! 1!B4",
        "O'Brien ! 1!B7",
        "Summary!B1",
    ]
    assert graph["precedents"]["Summary!E1"] == ["Summary!A20"]
    assert graph["dependents"]["Summary!A20"] == ["Summary!E1"]
    assert graph["dependents"]["O'Brien ! 1!B4"] == ["Summary!A1", "Summary!F1"]
    assert graph["influence"]["O'Brien ! 1!B4"] == 2
    assert graph["influence"]["Summary!F1"] == 0
    assert graph["cycles"] == [
        ["O'Brien ! 1!B7", "Summary!A1", "Summary!B1"],
        ["Summary!C1"],
        ["Summary!D1"],
    ]
    assert graph["partial"] == []
    assert json.loads(json.dumps(graph, allow_nan=False)) == graph


@pytest.mark.parametrize(
    ("budget", "reason"),
    [
        ("_FORMULA_RANGE_SCAN_LIMIT", "range_scan_limit"),
        ("_RANGE_SCAN_LIMIT", "range_scan_limit"),
        ("_RANGE_EDGE_LIMIT", "range_edge_limit"),
    ],
)
def test_expansion_budget_keeps_explicit_edges_and_reports_partial(
    tmp_path, monkeypatch, budget, reason
):
    path = matrix(
        tmp_path / "limits.xlsx",
        [
            ['=SUM(C:C)+B2+INDIRECT("A9")', "=A2", 4],
            ["=SUM(C:C)+B2", 12, 7],
            ["=SUM(E:E)", None, 8],
        ],
    )
    monkeypatch.setattr(graph_module, budget, 1)
    graph = analyze_graph(compile_workbook(path))
    assert "Data!B2" in graph["precedents"]["Data!A1"]
    assert "Data!B2" in graph["precedents"]["Data!A2"]
    assert "Data!C1" in graph["precedents"]["Data!A1"]
    assert "Data!C3" not in graph["precedents"]["Data!A1"]
    assert graph["partial"] == ["Data!A1", "Data!A2"]
    assert graph["partial_reasons"]["Data!A1"] == ["dynamic_reference", reason]
    assert graph["partial_reasons"]["Data!A2"] == [reason]
    assert graph["precedents"]["Data!A3"] == []


def test_missing_formula_analysis_and_token_budget(tmp_path):
    path = matrix(tmp_path / "missing.xlsx", [["=B1", "=A1"]])
    result = compile_workbook(path, limits=Limits(formula_tokens=2))
    graph = analyze_graph(result)
    assert graph["partial_reasons"] == {"Data!B1": ["token_limit"]}
    assert graph["precedents"] == {"Data!A1": ["Data!B1"], "Data!B1": []}
    assert list(graph["fingerprints"]) == ["Data!A1"]
    assert graph["cycles"] == []
    graph = analyze_graph(replace(result, formulas=()))
    assert graph["partial_reasons"] == {
        "Data!A1": ["missing_formula_analysis"],
        "Data!B1": ["missing_formula_analysis"],
    }


def test_long_cycle_uses_iterative_traversal(tmp_path):
    size = 1300
    path = matrix(
        tmp_path / "chain.xlsx",
        [[f"=A{row + 1}"] for row in range(1, size)] + [["=A1"]],
    )
    graph = analyze_graph(compile_workbook(path))
    assert graph["cycles"] == [sorted(f"Data!A{row}" for row in range(1, size + 1))]


def test_relative_fingerprints_preserve_anchors_references_and_literals(tmp_path):
    workbook = Workbook()
    sheet = workbook.active
    assert isinstance(sheet, Worksheet)
    sheet.title = "Summary"
    workbook.create_sheet("Other ! 1")
    workbook.create_sheet("Another")
    formulas = {
        "C10": "=SUM(C$2,$B5,$A$1,C:C,1:1,'Other ! 1'!C5)&\"A5\"",
        "D10": "=sum( D$2, $B5, $A$1, D:D, 1:1, 'other ! 1'!D5 ) & \"A5\"",
        "E10": "=SUM(E2,$B5,$A$1,E:E,1:1,'Other ! 1'!E5)&\"A5\"",
        "F10": '=SUM(F$2,$B5,$A$1,F:F,1:1,Another!F5)&"A5"',
        "G10": "=SUM(G$2,$B5,$A$1,G:G,1:1,'Other ! 1'!G5)&\"a5\"",
        "H10": "=SUM(H$2,$B5,$A$1,H:H,$1:$1,'Other ! 1'!H5)&\"A5\"",
        "I10": "=SUM(I1:I4 I3:I5)",
        "J10": "=SUM(J1:J4   J3:J5)",
        "K10": "=SUM(K1:K4,K3:K5)",
        "L10": "=L1",
        "M10": "=Summary!M1",
        "C11": "=SUM(C$2,$B6,$A$1,C:C,2:2,'Other ! 1'!C6)&\"A5\"",
    }
    for addr, expression in formulas.items():
        sheet[addr] = expression
    path = tmp_path / "fingerprints.xlsx"
    workbook.save(path)
    equal = analyze_graph(compile_workbook(path))["fingerprints"]
    base = equal["Summary!C10"]
    assert equal["Summary!D10"] == equal["Summary!C11"] == base
    assert all(equal[f"Summary!{col}10"] != base for col in "EFGH")
    assert equal["Summary!I10"] == equal["Summary!J10"] != equal["Summary!K10"]
    assert equal["Summary!L10"] != equal["Summary!M10"]


@pytest.mark.parametrize("transpose", [False, True])
def test_local_pattern_outlier_and_numeric_replacement(tmp_path, transpose):
    cells: list[list[str | int]]
    if transpose:
        cells = [[f"=G{r}-{'H' if r == 12 else 'J'}{r}"] for r in range(10, 14)]
        cells.append([45000])
        outlier, replacement = "C12", "C14"
    else:
        cells = [["=C5-C8", "=D5-D8", "=E5-E7", "=F5-F8", 45000]]
        outlier, replacement = "E10", "G10"
    graph = analyze_graph(
        compile_workbook(matrix(tmp_path / "pattern.xlsx", cells, row=10, col=3))
    )
    findings = {a["cell"]: a for a in graph["anomalies"]}
    assert set(findings) == {f"Data!{outlier}", f"Data!{replacement}"}
    flagged = findings[f"Data!{outlier}"]
    assert flagged["code"] == "formula_pattern_outlier"
    assert flagged["confidence"] == "medium"
    assert "3 of" in flagged["detail"]
    hardcode = findings[f"Data!{replacement}"]
    assert hardcode["code"] == "hardcoded_replacement"
    assert hardcode["confidence"] == "low"
    assert ("column" if transpose else "row") in hardcode["detail"]


def test_patterns_use_contiguous_peers_and_respect_summary_labels(tmp_path):
    path = matrix(
        tmp_path / "boundary.xlsx",
        [
            ["Jan", "Feb", "Mar", "Total", None, None, None],
            ["=A8", "=B8", "=C8", "=SUM(A2:C2)", None, 99, None],
            [None, None, None, None, None, None, None],
            ["=A9", "=B9", "=UNKNOWN", "=D9", 98, None, None],
        ],
    )
    graph = analyze_graph(compile_workbook(path))
    assert graph["anomalies"] == []
    assert graph["partial"] == ["Data!C4"]


def test_assumptions_show_explicit_and_label_evidence(tmp_path):
    workbook = Workbook()
    inputs = workbook.active
    assert isinstance(inputs, Worksheet)
    inputs.title = "Inputs"
    for row in [
        ["Annual rate (decimal)", 0.06],
        ["Months", 36],
        ["Principal", 12000],
        ["Tax rate", 0.2],
        ["Inflation rate", 0.025],
        ["Record count", 415],
    ]:
        inputs.append(row)
    inputs["D1"] = 0.08
    inputs["D2"] = 123
    inputs["D3"] = 0.125
    summary = workbook.create_sheet("Summary")
    summary["A1"] = "=PMT(Inputs!B1/12,Inputs!B2,-Inputs!B3)"
    summary["A2"] = "=XNPV(Inputs!D1,Inputs!D2:D3,Inputs!E2:E3)"
    summary["A3"] = "=100*(1-Inputs!B4)"
    summary["A4"] = "=PMT(ROUND(Inputs!D3,2),12,100)"
    path = tmp_path / "assumptions.xlsx"
    workbook.save(path)

    graph = analyze_graph(compile_workbook(path))
    assumptions = {a["cell"]: a for a in graph["assumptions"]}
    assert set(assumptions) == {
        "Inputs!B1",
        "Inputs!B2",
        "Inputs!B3",
        "Inputs!B4",
        "Inputs!B5",
        "Inputs!D1",
    }
    assert assumptions["Inputs!B1"]["role"] == "interest_rate"
    assert assumptions["Inputs!B1"]["confidence"] == "low"
    assert "literal scaling" in assumptions["Inputs!B1"]["detail"]
    assert assumptions["Inputs!B2"]["role"] == "periods"
    assert assumptions["Inputs!B2"]["confidence"] == "high"
    assert assumptions["Inputs!B2"]["value"] == "36"
    assert "Summary!A1" in assumptions["Inputs!B2"]["detail"]
    assert assumptions["Inputs!B3"]["role"] == "principal"
    assert assumptions["Inputs!B4"]["confidence"] == "medium"
    assert assumptions["Inputs!B5"]["confidence"] == "low"
    assert assumptions["Inputs!D1"]["role"] == "discount_rate"
    assert assumptions["Inputs!D1"]["confidence"] == "medium"


def test_conflicting_financial_roles_are_low_confidence(tmp_path):
    graph = analyze_graph(
        compile_workbook(
            matrix(
                tmp_path / "ambiguous.xlsx",
                [["=NPV(B1,10,20)+PMT(5%,B1,100)", 0.05]],
            )
        )
    )
    (assumption,) = graph["assumptions"]
    assert assumption["role"] == "ambiguous"
    assert assumption["confidence"] == "low"
    assert "discount_rate" in assumption["detail"] and "periods" in assumption["detail"]


def test_shared_formula_followers_have_the_translated_pattern(tmp_path):
    original = matrix(tmp_path / "base.xlsx", [["=A2+$C$2", "=B2+$C$2"]])
    amended = tmp_path / "shared.xlsx"
    with ZipFile(original) as source, ZipFile(amended, "w") as target:
        for part in source.namelist():
            content = source.read(part)
            if part == "xl/worksheets/sheet1.xml":
                content = content.replace(
                    b"<f>A2+$C$2</f>", b'<f t="shared" ref="A1:B1" si="1">A2+$C$2</f>'
                ).replace(b"<f>B2+$C$2</f>", b'<f t="shared" si="1"/>')
            target.writestr(part, content)
    graph = analyze_graph(compile_workbook(amended))
    assert graph["partial"] == []
    assert graph["precedents"] == {
        "Data!A1": ["Data!A2", "Data!C2"],
        "Data!B1": ["Data!B2", "Data!C2"],
    }
    assert graph["fingerprints"]["Data!A1"] == graph["fingerprints"]["Data!B1"]


def test_generated_cached_values_are_not_reported_as_hardcodes(tmp_path, monkeypatch):
    book = Workbook()
    sheet = book.active
    assert isinstance(sheet, Worksheet)
    sheet.title = "Inputs"
    sheet["G9"] = ArrayFormula("G9:G10", "=A1:A2")
    sheet["G10"] = 0.05
    sheet["C10"] = "=C5-C8"
    sheet["D10"] = "=D5-D8"
    sheet["E10"] = "=E5-E8"
    sheet["F10"] = "=F5-F8"
    sheet["C12"] = "=NPV(G10,100)"
    path = tmp_path / "array.xlsx"
    book.save(path)
    result = compile_workbook(path)

    graph = analyze_graph(result)
    assert graph["partial_reasons"] == {
        "Inputs!G9": ["generated_formula_outputs"],
        "Inputs!C12": ["generated_formula_outputs"],
    }
    assert graph["dependents"]["Inputs!G10"] == ["Inputs!C12"]
    assert graph["anomalies"] == graph["assumptions"] == graph["review_partial"] == []

    monkeypatch.setattr(graph_module, "_GENERATED_SCAN_LIMIT", 1)
    graph = analyze_graph(result)
    assert graph["review_partial"] == ["Inputs"]
    assert graph["anomalies"] == graph["assumptions"] == []

import json
import os
import sys
from dataclasses import replace
from decimal import Decimal

import pytest
from openpyxl import Workbook

from examples.property import build_demo
from workbook_compiler.cli import main
from workbook_compiler.comparison import compare_workbooks
from workbook_compiler.report import (
    build_report,
    dashboard,
    read_scenarios,
    write_report,
)

from .test_calculation import build, with_cache


def test_report_end_to_end(tmp_path, monkeypatch):
    build_demo(tmp_path)
    book = tmp_path / "Parkview.xlsx"
    prior = tmp_path / "Original.xlsx"
    report = tmp_path / "new"
    scenarios = tmp_path / "scenarios.json"
    inputs = [book, prior, scenarios]
    before = [p.read_bytes() for p in inputs]
    args = [
        "uwc",
        str(book),
        "--compare",
        str(prior),
        "--scenarios",
        str(scenarios),
        "--report",
        str(report),
    ]
    monkeypatch.setattr(sys, "argv", args)
    assert main() == 0
    assert [p.read_bytes() for p in inputs] == before
    data = {p.stem: json.loads(p.read_text()) for p in report.glob("*.json")}
    assert len(data) == 16 and data["summary"]["formulas"] == 19
    assert data["syntax-trees"]["Operations!E4"]["right"]["first"] == "D3"
    assert data["dependency-graph"]["sheet_consumers"]["Financing"] == [
        f"Operations!{col}5" for col in "BCDEFG"
    ]
    assert {a["cell"] for a in data["anomalies"]} == {"Operations!E4", "Operations!G4"}
    assert {a["value"] for a in data["assumptions"] if a["cell"] == "Financing!B6"} == {
        "0.0725/12",
        "30*12",
    }
    assert [r["cell"] for r in data["checks"] if r["status"] == "fail"] == [
        "Operations!E4"
    ]
    assert len(data["comparison"]["changes"]) == 4
    assert "Operations!B5" in {r["cell"] for r in data["comparison"]["outputs"]}
    assert Decimal(
        data["sensitivity"][0]["outputs"]["Operations!B5"]["delta"]
    ).quantize(Decimal(".01")) == Decimal("11481.12")
    assert data["sensitivity"][1]["outputs"]["Operations!B5"]["delta"].startswith("-")
    original = {p.name: p.read_bytes() for p in report.iterdir()}
    assert main() == 2
    assert original == {p.name: p.read_bytes() for p in report.iterdir()}
    if os.name == "posix":
        second = tmp_path / "limited"
        args[-1] = str(second)
        args.append("--bounded")
        assert main() == 0
        assert original == {p.name: p.read_bytes() for p in second.iterdir()}


def test_comparison_keeps_cache_distinct(tmp_path):
    first = build(tmp_path, {"A1": "=SUM(B2:B3)", "B2": 1, "B3": 5})
    second = with_cache(first, {"A1": (Decimal("6"), "n")})
    changes = compare_workbooks(first, second)["changes"]
    assert len(changes) == 1 and changes[0]["fields"] == ["cache"]
    assert not compare_workbooks(first, first)["changes"]
    sheets = second.raw.sheets
    second = replace(
        second, raw=replace(second.raw, sheets=(replace(sheets[0], hidden_rows=(2,)),))
    )
    assert (
        compare_workbooks(first, second)["structure"][0]["subject"] == "S / hidden_rows"
    )


def test_report_escapes_workbook_text_and_marks_unsupported(tmp_path):
    payload = '</script><script>document.title="untrusted"</script>'
    result = build(tmp_path, {"A1": payload, "B1": "=NOW()", "B2": "=1/0"})
    report = build_report(result)
    html = dashboard(report)
    assert payload not in html
    assert html.count("</script>") == 2
    assert "default-src 'none'" in html and "__SCRIPT_HASH__" not in html
    assert report["recalculation"]["S!B1"]["status"] == "unsupported"
    assert report["recalculation"]["S!B2"]["status"] == "error"
    assert report["comparison"] is None and not report["sensitivity"]


@pytest.mark.parametrize(
    "text",
    [
        "[]",
        "{}",
        '{"a":{}}',
        '{"n":{"a":"3","a":"5"}}',
        '{"a":{"X!A1":1}}',
        " " * 65537,
    ],
)
def test_bad_scenario_files(tmp_path, text):
    p = tmp_path / "scenario.json"
    p.write_text(text)
    with pytest.raises(ValueError):
        read_scenarios(p)


def test_budget_interruption_no_partial_bundle(tmp_path):
    report = build_report(build(tmp_path, {"A1": 1, "A2": "=A1*2"}))
    with pytest.raises(ValueError, match="budget"):
        write_report(report, tmp_path / "out", max_bytes=300)
    assert not (tmp_path / "out").exists() and not list(tmp_path.glob(".uwc-*"))


def test_validation_errors_export_review(tmp_path, monkeypatch):
    path = tmp_path / "no-table.xlsx"
    Workbook().save(path)
    out = tmp_path / "review"
    monkeypatch.setattr(sys, "argv", ["uwc", str(path), "--report", str(out)])
    assert main() == 1
    assert (out / "audit-report.html").exists()
    assert not json.loads((out / "summary.json").read_text())["valid"]


def test_invalid_override_never_publishes(tmp_path, monkeypatch):
    build_demo(tmp_path)
    path = tmp_path / "scenarios.json"
    out = tmp_path / "review"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "uwc",
            str(tmp_path / "Parkview.xlsx"),
            "--report",
            str(out),
            "--scenarios",
            str(path),
        ],
    )
    for source, value in [
        ("Financing!B3", "1e-400"),
        ("Financing!B5", "30"),
        ("Missing!A1", "40"),
    ]:
        path.write_text(json.dumps({"bad": {source: value}}))
        assert main() == 2
        assert not out.exists()

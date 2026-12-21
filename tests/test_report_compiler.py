"""End-to-end checks against real Office packages and synthetic Power BI parts."""

import io
import json
import sys
from decimal import Decimal
from zipfile import ZipFile

import pytest

pytest.importorskip("weasyprint")
pytest.importorskip("pypdf")
pytest.importorskip("pptx")
pytest.importorskip("docx")
pytest.importorskip("jsonschema")

from jsonschema import Draft202012Validator
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from pptx.util import Inches
from pypdf import PdfReader

from examples.report_demo import create, save
from report_compiler.charts import chart, display, graph
from report_compiler.cli import main
from report_compiler.render import Report, build
from report_compiler.sources import decode, load_source
from report_compiler.spec import SCHEMA, validate


@pytest.fixture
def demo(tmp_path):
    create(tmp_path)
    return tmp_path


def plan(blocks, **kwargs):
    return {
        "version": 1,
        "title": "Briefing",
        "sources": {"input": "data.csv"},
        "sections": [{"title": "Results", "blocks": blocks}],
        **kwargs,
    }


@pytest.mark.parametrize("theme", ["navy", "plum"])
def test_report_pdf_links_and_provenance(demo, theme):
    out = demo / "out"
    original = {f: f.read_bytes() for f in demo.rglob("*") if f.is_file()}
    result = build(demo / "plan.json", out, theme_path=demo / (theme + ".json"))
    assert all(p.read_bytes() == data for p, data in original.items())
    pdf = PdfReader(out / "report.pdf")
    assert result == json.loads((out / "manifest.json").read_text())
    assert len(pdf.pages) == result["pages"] >= 6
    assert len(pdf.outline) >= 5
    assert pdf.pages[1].get("/Annots")
    assert set(pdf.named_destinations) >= {
        "s1",
        "s2",
        "s3",
        "ex1",
        "ex6",
        "ref1",
        "ref5",
        "sources",
    }
    assert pdf.get_destination_page_number(pdf.named_destinations["s1"]) == 2
    assert ("Northline" if theme == "navy" else "Westbridge") in pdf.pages[
        0
    ].extract_text()
    assert (
        abs(float(pdf.pages[0].mediabox.width) - (595 if theme == "navy" else 612)) < 1
    )
    text = " ".join(page.extract_text() for page in pdf.pages)
    for phrase in (
        "29.9%",
        "398",
        "119",
        "96.8%",
        "Dispatch.On time",
        "collection window",
        "Fictional data",
        "Operations.xlsx",
    ):
        assert phrase in text
    assert result["sources"]["trading"]["selected"] == ["Performance!A1:E7", "chart.1"]
    assert len(result["warnings"]) == 2
    html = (out / "report.html").read_text()
    assert "<script" not in html and '<svg role="img"' in html
    assert 'href="#ex6"' in html
    with pytest.raises(ValueError, match="new output"):
        build(demo / "plan.json", out)


def test_sources(demo):
    data = load_source(demo / "Operations.xlsx")
    assert data.table("chart.1")[-1] == ["Jun", 398, 279]
    assert data.table("Performance!D7:E7")[0][0] == 119
    assert data.inventory()["tables"]["chart.1"][0] == [
        "Category",
        "Revenue",
        "Expenses",
    ]
    deck = load_source(demo / "Regions.pptx")
    assert deck.table("slide.1.chart.1")[1] == ["North", 420.0]
    assert "42%" in deck.texts["slide.1.text"]
    assert "North depot" in load_source(demo / "Field notes.docx").texts["body"]


def test_cli_model_roundtrip(demo, monkeypatch, capsys):
    monkeypatch.chdir(demo)

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["uwr", *args])
        assert main() == 0
        return json.loads(capsys.readouterr().out)

    schema = run("schema")
    Draft202012Validator.check_schema(schema)
    assert schema == SCHEMA
    names = [
        "Operations.xlsx",
        "Operations.Report",
        "Regions.pptx",
        "Field notes.docx",
        "Service.csv",
    ]
    assert len(run("inspect", *names)) == 5
    doc = run("draft", *names)
    validate(doc)
    save(demo / "draft.json", doc)
    assert run("check", "draft.json")["ok"]
    assert run("build", "draft.json", "--out", "new")["pages"] > 3
    monkeypatch.setattr(sys, "argv", ["uwr", "build", "draft.json", "--out", "new"])
    assert main() == 2
    assert not json.loads(capsys.readouterr().err)["ok"]


@pytest.mark.parametrize("suffix", ["pbix", "pbit"])
def test_legacy_power_bi_layout_and_measures(tmp_path, suffix):
    path = tmp_path / ("report." + suffix)
    config = {
        "name": "v1",
        "singleVisual": {
            "visualType": "lineChart",
            "projections": {"Y": [{"queryRef": "Fact.Sales"}]},
        },
    }
    layout = {
        "sections": [
            {
                "displayName": "Sales",
                "visualContainers": [{"config": json.dumps(config)}],
            }
        ]
    }
    data = {
        "model": {
            "tables": [
                {
                    "name": "Fact",
                    "measures": [
                        {"name": "Sales", "expression": ["SUM(", "Fact[Amount])"]}
                    ],
                }
            ]
        }
    }
    with ZipFile(path, "w") as z:
        z.writestr("Report/Layout", json.dumps(layout).encode("utf-16-le"))
        z.writestr("DataModelSchema", json.dumps(data).encode("utf-16-le"))
        z.writestr("DataModel", b"never read these values")
    src = load_source(path)
    assert src.table("pages")[1] == ["Sales", 1]
    assert src.table("visuals")[1] == ["Sales", "v1", "lineChart", "Fact.Sales"]
    assert src.table("measures")[1] == ["Fact", "Sales", "SUM(\nFact[Amount])"]
    assert "metadata only" in src.warnings[0]
    save(tmp_path / "model.bim", data)
    assert (
        load_source(tmp_path / "model.bim").tables["measures"] == src.tables["measures"]
    )


def test_powerbi_folder_project_modern_package_and_fingerprint(demo):
    folder = demo / "Operations.Report"
    save(demo / "data.pbip", {"artifacts": [{"report": {"path": "Operations.Report"}}]})
    a = load_source(demo / "data.pbip")
    assert a.sha256 == load_source(folder / "definition.pbir").sha256
    assert [row[0] for row in a.table("pages")[1:]] == ["Trading", "Service"]
    with ZipFile(demo / "test.pbix", "w") as z:
        for path in folder.rglob("*.json"):
            z.write(path, "Report/" + path.relative_to(folder).as_posix())
    assert load_source(demo / "test.pbix").tables == a.tables
    save(folder / "definition/pages/pages.json", {"pageOrder": ["service", "overview"]})
    assert load_source(folder).sha256 != a.sha256
    assert load_source(folder).table("pages")[1][0] == "Service"


def test_pptx_embedded_images_tables_and_logo(tmp_path):
    buf = io.BytesIO()
    Image.new("RGB", (60, 30), "green").save(buf, "PNG")
    (tmp_path / "logo.png").write_bytes(buf.getvalue())
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.shapes.add_picture(buf, 0, 0)
    table = slide.shapes.add_table(2, 2, 0, 0, Inches(3), Inches(3)).table
    table.cell(0, 0).text = "Region"
    table.cell(1, 0).text = "North"
    deck.save(tmp_path / "a.pptx")
    src = load_source(tmp_path / "a.pptx")
    assert src.table("slide.1.table.1")[1][0] == "North"
    assert (
        src.images["slide.1.image.1"]
        == load_source(tmp_path / "logo.png").images["image"]
    )
    block = {
        "type": "image",
        "source": "input",
        "select": "slide.1.image.1",
        "title": "Photo",
        "alt": "Green",
    }
    save(
        tmp_path / "plan.json",
        plan([block], sources={"input": "a.pptx"}, theme={"logo": "logo.png"}),
    )
    build(tmp_path / "plan.json", tmp_path / "out")
    assert (tmp_path / "out/report.html").read_text().count(
        "data:image/png;base64,"
    ) == 2
    assert len(PdfReader(tmp_path / "out/report.pdf").pages[2].images) == 1


def test_reject_unverified_calculations_and_hidden_sheets(tmp_path):
    wb = Workbook()
    s = wb.active
    s.append(["Label", "Amount"])
    s.append(["Loan", "=NOW()"])
    wb.create_sheet("Private").sheet_state = "hidden"
    wb.save(tmp_path / "data.xlsx")
    src = load_source(tmp_path / "data.xlsx")
    assert src.hidden == ["Private"]
    with pytest.raises(ValueError, match="unsupported"):
        src.table("Sheet!A1:B2")
    for key in ["Sheet!B3:A1", "Private!A1", "Sheet!A1:Z20000", "Sheet!B:B"]:
        with pytest.raises(ValueError):
            src.table(key)


@pytest.mark.parametrize("name", ["../data.csv", "/etc/hosts", "link.csv"])
def test_path_limits(tmp_path, name):
    (tmp_path / "link.csv").symlink_to(tmp_path.parent / "out.csv")
    block = {"type": "table", "title": "Values", "source": "input", "select": "data"}
    with pytest.raises(ValueError, match="relative path"):
        Report(plan([block], sources={"input": name}), tmp_path).render()


@pytest.mark.parametrize(
    "changes",
    [
        {"version": 2},
        {"contents": "yes"},
        {"sources": {"bad id": "file.csv"}},
        {"theme": {"accent": "red;display:none"}},
        {"theme": {"font": "x</style>"}},
        {"theme": {"page": "a3"}},
        {"sections": []},
        {"unknown": True},
    ],
)
def test_validation(changes):
    with pytest.raises(ValueError):
        validate(plan([{"type": "text", "text": "hello"}], **changes))


def test_escape_and_transpose(tmp_path):
    (tmp_path / "data.csv").write_text("Month,April,May\nRevenue,40,45\n")
    malicious = '</style><script>alert("oops")</script>'
    b = {
        "type": "chart",
        "title": malicious,
        "kind": "line",
        "source": "input",
        "select": "data",
        "x": "Month",
        "y": ["Revenue"],
        "transpose": True,
    }
    html, _ = Report(
        plan(
            [b, {"type": "text", "text": malicious}],
            contents=False,
            sources_index=False,
        ),
        tmp_path,
    ).render()
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "<nav>" not in html and "#ref1" not in html
    assert "April" in html and "May" in html


@pytest.mark.parametrize("raw", ['{"a":1,"a":2}', '{"a":NaN}', '{"a":-Infinity}'])
def test_ambiguous_json(raw):
    with pytest.raises(ValueError):
        decode(raw)


@pytest.mark.parametrize("text", ["A,B\na\n", "A,A\n1,2\n", ",B\n1,2\n", "A,B\n"])
def test_no_partial_publication(tmp_path, text):
    (tmp_path / "data.csv").write_text(text)
    save(
        tmp_path / "p.json",
        plan([{"type": "table", "title": "T", "source": "input", "select": "data"}]),
    )
    with pytest.raises(ValueError, match=r"sections\[0\].blocks\[0\]"):
        build(tmp_path / "p.json", tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_invalid_powerbi(tmp_path):
    with ZipFile(tmp_path / "empty.pbix", "w") as z:
        z.writestr("DataModel", b"unreadable")
    with pytest.raises(ValueError, match="No supported"):
        load_source(tmp_path / "empty.pbix")


def test_multipage_table_and_pagination(tmp_path):
    (tmp_path / "data.csv").write_text(
        "Label,Value\n" + "".join(f"Item {n},{n}\n" for n in range(120))
    )
    save(
        tmp_path / "plan.json",
        plan(
            [
                {"type": "table", "title": "List", "source": "input", "select": "data"},
                {"type": "page_break"},
                {"type": "text", "text": "Final note"},
            ]
        ),
    )
    build(tmp_path / "plan.json", tmp_path / "out")
    pdf = PdfReader(tmp_path / "out/report.pdf")
    assert "Final note" in pdf.pages[-2].extract_text()
    assert "Item 119" in pdf.pages[-3].extract_text()
    assert all("Label" in p.extract_text() for p in pdf.pages[2:-2])


def test_visual_limits_and_signed_values():
    rows = [{"x": "North", "y": -150}, {"x": "South", "y": 75}]
    b = {"kind": "bar", "title": "Growth", "x": "x", "y": ["y"]}
    assert "-100" in chart(rows, b, ["#000000"])
    assert display(Decimal("-21"), "usd") == "−$21.00"
    assert display("0.175", "percent") == "17.5%"
    assert "North" in graph(
        rows, {"title": "test", "left": "x", "right": "y"}, ["#333333"]
    )
    for bad in (None, "NaN", "1e401", "not numeric"):
        with pytest.raises(ValueError):
            chart([{"x": "abc", "y": bad}], b, ["#000000"])


def test_report_selects_numeric_positive_format(tmp_path):
    wb = Workbook()
    s = wb.active
    s.append(["Scenario", -75, 75, 75])
    s["C1"].number_format = "+0;-0;0"
    s.append(["Net", 110, 210, 310])
    path = tmp_path / "signed.xlsx"
    wb.save(path)
    src = load_source(path)
    assert src.inventory()["tables"]["Sheet!A1:D2"][0] == [
        "Scenario",
        "-75",
        "+75",
        "75",
    ]
    block = {
        "type": "table",
        "title": "Rates",
        "select": "Sheet!A1:D2",
        "source": "input",
        "columns": ["-75", "+75"],
    }
    html, _ = Report(plan([block], sources={"input": "signed.xlsx"}), tmp_path).render()
    assert "<td>110</td><td>210</td>" in html

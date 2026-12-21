"""Generate safe fictional inputs, a report plan, and two swappable themes."""

import json
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def create(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    book = Workbook()
    sheet = book.active
    sheet.title = "Performance"
    sheet.append(["Month", "Revenue", "Expenses", "Profit", "Margin"])
    for i, (month, sales, cost) in enumerate(
        zip(
            ["Jan", "Feb", "Mar", "Apr", "May", "Jun"],
            [310, 326, 322, 354, 371, 398],
            [234, 242, 253, 260, 268, 279],
            strict=True,
        ),
        2,
    ):
        sheet.append([month, sales, cost, f"=B{i}-C{i}", f"=D{i}/B{i}"])
    trend = LineChart()
    trend.add_data(
        Reference(sheet, min_col=2, max_col=3, min_row=1, max_row=7),
        titles_from_data=True,
    )
    trend.set_categories(Reference(sheet, min_col=1, min_row=2, max_row=7))
    sheet.add_chart(trend, "G2")
    book.save(root / "Operations.xlsx")
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "The North region accounted for 42% of June shipments."
    data = CategoryChartData()
    data.categories = ["North", "South", "East", "West"]
    data.add_series("Shipments", [420, 270, 180, 130])
    slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(2), Inches(8), Inches(4), data
    )
    deck.save(root / "Regions.pptx")
    doc = Document()
    doc.add_paragraph(
        "The North depot moved its collection window to 4 p.m. in May. The team will track missed pickups and overtime for another quarter before extending the change."
    )
    doc.save(root / "Field notes.docx")
    definition = root / "Operations.Report" / "definition"
    save(
        root / "Operations.Report" / "definition.pbir",
        {
            "version": "4.0",
            "datasetReference": {"byPath": {"path": "../Operations.SemanticModel"}},
        },
    )
    save(definition / "pages/pages.json", {"pageOrder": ["overview", "service"]})
    for slug, title, kind, measure in [
        ("overview", "Trading", "lineChart", "Finance.Revenue"),
        ("service", "Service", "card", "Dispatch.On time"),
    ]:
        page = definition / "pages" / slug
        save(page / "page.json", {"name": slug, "displayName": title})
        save(
            page / "visuals" / "main" / "visual.json",
            {
                "name": slug + "01",
                "visual": {
                    "visualType": kind,
                    "query": {
                        "queryState": {
                            "Values": {"projections": [{"queryRef": measure}]}
                        }
                    },
                },
            },
        )
    (root / "Service.csv").write_text(
        "Month,On time,Target\nApr,0.934,0.95\nMay,0.952,0.95\nJun,0.968,0.95\n"
    )
    save(
        root / "navy.json",
        {
            "brand": "Northline Logistics",
            "primary": "#132F46",
            "ink": "#192F3B",
            "accent": "#16A28E",
            "footer": "Internal review    /    Fictional data",
            "page": "A4",
        },
    )
    save(
        root / "plum.json",
        {
            "brand": "Westbridge Group",
            "primary": "#492543",
            "accent": "#C9744D",
            "footer": "Management briefing    /    Fictional data",
            "page": "Letter",
            "font": "Liberation Serif",
        },
    )
    ops = {"source": "trading", "select": "Performance!A1:E7"}
    save(
        root / "plan.json",
        {
            "version": 1,
            "title": "First-half operating review",
            "date": "January – June 2026",
            "subtitle": "Revenue, regional shipments and on-time service across four distribution regions.",
            "sources": {
                "trading": "Operations.xlsx",
                "deck": "Regions.pptx",
                "notes": "Field notes.docx",
                "bi": "Operations.Report",
                "service": "Service.csv",
            },
            "sections": [
                {
                    "title": "Revenue and profitability",
                    "blocks": [
                        {
                            "type": "text",
                            "text": "June profit was $43,000 higher than January profit. March was the only month when profit declined. Amounts are in thousands of US dollars.",
                        },
                        {
                            "type": "metrics",
                            **ops,
                            "items": [
                                {
                                    "label": "June revenue",
                                    "row": 6,
                                    "column": "Revenue",
                                    "format": "integer",
                                },
                                {
                                    "label": "June profit",
                                    "row": 6,
                                    "column": "Profit",
                                    "format": "integer",
                                },
                                {
                                    "label": "June margin",
                                    "row": 6,
                                    "column": "Margin",
                                    "format": "percent",
                                },
                            ],
                        },
                        {
                            "type": "chart",
                            "source": "trading",
                            "select": "chart.1",
                            "title": "Revenue and expenses by month",
                            "kind": "line",
                            "x": "Category",
                            "y": ["Revenue", "Expenses"],
                            "unit": "USD thousands",
                        },
                        {
                            "type": "table",
                            **ops,
                            "title": "Monthly operating results",
                            "formats": {
                                "Revenue": "integer",
                                "Expenses": "integer",
                                "Profit": "integer",
                                "Margin": "percent",
                            },
                        },
                    ],
                },
                {
                    "title": "Regional distribution",
                    "blocks": [
                        {
                            "type": "excerpt",
                            "source": "deck",
                            "select": "slide.1.text",
                            "title": "Regional briefing",
                        },
                        {
                            "type": "chart",
                            "source": "deck",
                            "select": "slide.1.chart.1",
                            "title": "June shipments by region",
                            "kind": "bar",
                            "x": "Category",
                            "y": ["Shipments"],
                        },
                        {"type": "heading", "title": "Collection windows"},
                        {"type": "excerpt", "source": "notes", "select": "body"},
                        {
                            "type": "bullets",
                            "items": [
                                "Compare missed pickups before and after the schedule change.",
                                "Review overtime by depot before approving a wider rollout.",
                            ],
                        },
                    ],
                },
                {
                    "title": "Service reliability",
                    "blocks": [
                        {
                            "type": "text",
                            "text": "On-time deliveries exceeded the 95% target in May and June. June finished 1.8 percentage points above target.",
                        },
                        {
                            "type": "table",
                            "source": "service",
                            "select": "data",
                            "title": "Quarterly service review",
                            "formats": {"On time": "percent", "Target": "percent"},
                        },
                        {
                            "type": "callout",
                            "title": "Reading the data",
                            "text": "Service rates come from the exported values. The Power BI inventory below identifies which visuals and fields to check when refreshing the next report.",
                        },
                        {
                            "type": "table",
                            "source": "bi",
                            "select": "visuals",
                            "title": "Power BI visual inventory",
                            "columns": ["Page", "Type", "Fields"],
                        },
                        {
                            "type": "graph",
                            "source": "bi",
                            "select": "visuals",
                            "title": "Which fields feed each page?",
                            "left": "Fields",
                            "right": "Page",
                        },
                    ],
                },
            ],
        },
    )


if __name__ == "__main__":
    create(Path("demo-output/briefing"))

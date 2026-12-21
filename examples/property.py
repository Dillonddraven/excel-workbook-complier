"""Create two fictional models with known review cases and a rate sensitivity file."""

import json
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

USD = '"USD"#,##0.00'


def make_model(path: Path, *, previous: bool = False) -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "Operations"
    sheet.append(["Property · USD", "2024", "2025", "2026", "2027", "2028", "2029"])
    for name in [
        "Revenue",
        "Operating expenses",
        "Net operating income",
        "Debt service",
        "Cash flow after debt service",
    ]:
        sheet.append([name])
    for j in range(2, 8):
        col = get_column_letter(j)
        sheet[f"{col}2"] = 310000 + 20000 * j
        sheet[f"{col}3"] = 95000 + 5000 * j
        sheet[f"{col}4"] = f"={col}2-{col}3"
        sheet[f"{col}5"] = "=Financing!$B$5*12"
        sheet[f"{col}6"] = f"={col}4-{col}5"
    if not previous:
        sheet["E4"] = "=E2-D3"
        sheet["G4"] = 320000
        sheet["F3"] = 128000
    loan = book.create_sheet("Financing")
    loan.append(["Terms", "Base case"])
    loan.append(["Loan principal", 1500000])
    loan.append(["Interest rate (decimal)", 0.06 if previous else 0.065])
    loan.append(["Loan term in months", 300])
    loan.append(["Monthly payment", "=-PMT(B3/12,B4,B2)"])
    loan.append(["Quoted payment", "=-PMT(0.0725/12,30*12,B2)"])
    for tab in book:
        tab.freeze_panes = "B2"
        tab.column_dimensions["A"].width = 35
        for cell in tab[1]:
            cell.fill = PatternFill("solid", fgColor="10393A")
            cell.font = Font(bold=True, color="FFFFFF")
            if cell.column > 1:
                tab.column_dimensions[cell.column_letter].width = 21
        for row in tab.iter_rows(min_row=2, min_col=2):
            for cell in row:
                cell.number_format = USD
                cell.font = Font(color="006E60" if cell.data_type == "f" else "225BAA")
    loan["B3"].number_format = "0.0000"
    loan["B4"].number_format = "0"
    book.save(path)


def build_demo(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    make_model(folder / "Parkview.xlsx")
    make_model(folder / "Original.xlsx", previous=True)
    scenarios = {
        "Higher rate": {"Financing!B3": "0.075"},
        "Lower rate": {"Financing!B3": "0.055"},
        "Revenue shock": {"Operations!D2": "350000"},
    }
    (folder / "scenarios.json").write_text(
        json.dumps(scenarios, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    build_demo(Path("demo-output"))

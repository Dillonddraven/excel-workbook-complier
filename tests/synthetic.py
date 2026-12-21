"""Development fixtures. These inputs and their expected outcomes use no parser code."""

from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils.datetime import MAC_EPOCH

DEV = Path(__file__).resolve().parents[1] / "fixtures" / "dev"


def matrix(path, rows, *, row=1, col=1, transpose=False, hidden=False):
    w = Workbook()
    sheet = w.active
    sheet.title = "Data"
    for r, line in enumerate(zip(*rows, strict=True) if transpose else rows, row):
        for c, v in enumerate(line, col):
            if v is not None:
                sheet.cell(r, c, v)
    if hidden:
        sheet.row_dimensions[row + 1].hidden = True
        sheet.column_dimensions["B"].hidden = True
    w.save(path)
    return path


def generate():
    DEV.mkdir(parents=True, exist_ok=True)
    w = Workbook()
    s = w.active
    s.title = "Dispatch"
    s["B1"] = "Plant 7"
    s.merge_cells("B1:D1")
    for row in [
        [None, "Item ID", "Stock", None, None, "City", "Bins"],
        [None, None, "Open", "Close", None, "York", 2],
        [None, "X-1", 8, 5, None, "Reno", 4],
        [None, "X-2", 10, 9],
    ]:
        s.append(row)
    s.merge_cells("B2:B3")
    s.merge_cells("C2:D2")
    s["C2"].font = Font(bold=True)
    s.row_dimensions[4].hidden = True
    s.column_dimensions["D"].hidden = True
    s["B8"] = "Item ID"
    s["C8"] = "Quantity"
    s["B9"] = "X-1"
    s["C9"] = 2
    s["B10"] = "X-2"
    s["C10"] = 7
    s["B11"] = "Total"
    s["C11"] = "=SUM(C9:C10)"
    s["C12"].number_format = "0.00"
    w.save(DEV / "dispatch.xlsx")

    matrix(
        DEV / "statement.xlsx",
        [
            ["Account", "Balance (USD)"],
            ["Services", 40],
            ["Subscriptions", 60],
            ["Subtotal", 100],
            ["Other", 3],
            ["Total", 103],
        ],
    )
    matrix(
        DEV / "statement-v2.xlsx",
        [["Description", "Balance (USD)"], ["Services", 40], ["Subscriptions", 60]],
    )
    matrix(
        DEV / "irregular.xlsx",
        [
            ["Part", None, "Score", "Score"],
            ["A", "flat", 2, 3],
            ["B", "round", "n/a", None],
            ["C", "hex", 7, 9],
        ],
        hidden=True,
    )
    matrix(
        DEV / "rotated.xlsx",
        [["Part", "Quantity", "Weight (kg)"], ["A", 7, 8], ["B", 12, 3]],
        transpose=True,
    )
    w = Workbook()
    w.epoch = MAC_EPOCH
    s = w.active
    for values in [
        ["Name", "Mass (kg)", "Price", "Due"],
        ["A", 1, 2, datetime(2024, 4, 1)],
        ["B", 4, 8, datetime(2024, 4, 2)],
    ]:
        s.append(values)
    s["B3"].number_format = '0 "lb"'
    s["C2"].number_format = '"USD" 0.00'
    s["C3"].number_format = '"EUR" 0.00'
    w.create_sheet("Footnotes").sheet_state = "hidden"
    w["Footnotes"]["C9"] = "Estimated"
    w.save(DEV / "mixed.xlsx")


if __name__ == "__main__":
    generate()

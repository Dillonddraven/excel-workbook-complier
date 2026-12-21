"""Build a fictional loan and cash-flow workbook and follow its formulas."""

from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName

from workbook_compiler import compile_workbook, trace_formula


def make_model(path: Path) -> None:
    model = Workbook()
    inputs = model.active
    inputs.title = "Inputs"
    inputs.append(["Assumption", "Value"])
    inputs.append(["Annual rate (decimal)", 0.06])
    inputs.append(["Months", 36])
    inputs.append(["Principal", 12000])
    model.defined_names.add(DefinedName("AnnualRate", attr_text="Inputs!$B$2"))
    cash = model.create_sheet("Cash Flows")
    cash.append(["Date", "Net cash flow"])
    for year, amount in enumerate([-12000, 4200, 4800, 5100], 2025):
        cash.append([date(year, 1, 1), amount])
    summary = model.create_sheet("Summary")
    summary.append(["Measure", "Value"])
    summary.append(["Monthly payment", "=PMT(AnnualRate/12,Inputs!B3,-Inputs!B4)"])
    summary.append(["Annual payments", "=B2*12"])
    summary.append(["Return", "=XIRR('Cash Flows'!B2:B5,'Cash Flows'!A2:A5)"])
    summary.append(
        ["Present value", "=XNPV(AnnualRate,'Cash Flows'!B2:B5,'Cash Flows'!A2:A5)"]
    )
    model.save(path)


if __name__ == "__main__":
    output = Path(__file__).resolve().parents[1] / "demo-output" / "finance.xlsx"
    output.parent.mkdir(exist_ok=True)
    make_model(output)
    result = compile_workbook(output)
    print(trace_formula(result, "Summary!B3"))
    print(trace_formula(result, "Summary!B5"))

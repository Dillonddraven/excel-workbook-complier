import json
from decimal import Decimal

from openpyxl import Workbook

from workbook_compiler import compile_workbook
from workbook_compiler.outputs import audit


def test_vertical_slice(tmp_path):
    path = tmp_path / "inventory.xlsx"
    book = Workbook()
    for row in [["Item", "Quantity"], ["Pin", 5], ["Bolt", 7], ["Total", 12]]:
        book.active.append(row)
    book.save(path)
    result = compile_workbook(path)
    assert result.valid
    assert result.parsed.tables[0].bounds == "A1:B4"
    obs = result.normalized[0].records[1]["quantity"]
    assert obs.value == Decimal(7)
    assert result.raw.lookup(obs.ref).lexical == "7"
    assert json.loads(audit(result))["ir_version"] == "1.0"
    assert "total_matches" in {f.code for f in result.findings}

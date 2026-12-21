from decimal import Decimal

import pytest
from openpyxl import Workbook

from workbook_compiler import Field, Registry, Schema, compile_workbook

from .synthetic import matrix


def codes(res):
    return {f.code for f in res.findings}


@pytest.mark.parametrize("right", [False, True])
def test_title_outside_table(tmp_path, right):
    rows = [
        ["Report"],
        [None, "Item", "Amount"],
        [None, "A", 2],
        [None, "B", 3],
        [None, "Total", 999],
    ]
    if right:
        rows = [
            [None, None, "Report"],
            ["Item", "Amount"],
            ["A", 2],
            ["B", 3],
            ["Total", 999],
        ]
    res = compile_workbook(matrix(tmp_path / "title.xlsx", rows))
    assert not res.valid and "total_mismatch" in codes(res)
    assert res.parsed.tables[0].bounds == ("A2:B5" if right else "B2:C5")
    assert res.parsed.metadata[0].cell == ("C1" if right else "A1")


@pytest.mark.parametrize("flip", [True, False])
def test_aggregate_signal(tmp_path, flip):
    path = matrix(
        tmp_path / "sum.xlsx",
        [["ID", "Q1"], ["Team A", 2], ["Team L", 3], ["Total", 999]],
        transpose=flip,
    )
    res = compile_workbook(path)
    assert not res.valid and "total_mismatch" in codes(res)
    assert res.parsed.tables[0].proposals[0].transpose == flip
    assert res.normalized[0].roles == ("detail", "detail", "total")


@pytest.mark.parametrize("fmt", ['0.0"%"', r"0.0\%"])
def test_percent_scale_drift(tmp_path, fmt):
    w = Workbook()
    for row in [["Item", "Share"], ["A", 0.1], ["B", 0.2], ["Total", 0.3]]:
        w.active.append(row)
    for cell in ("B2", "B3", "B4"):
        w.active[cell].number_format = "0.0%"
    path = tmp_path / "scale.xlsx"
    w.save(path)
    schema = Schema("allocations", "1", (Field("share", "number", unit="%"),))
    registry = Registry(tmp_path / "approval.db")
    original = compile_workbook(path, schema=schema)
    assert original.valid and "total_matches" in codes(original)
    registry.approve("feed", original.parsed.tables[0], schema, {"share": 1})
    w.active["B3"].number_format = fmt
    w.save(path)
    res = compile_workbook(path, schema=schema, registry=registry, source="feed")
    assert {"schema_drift", "unchecked_total"} <= codes(res)
    assert not res.valid and "total_matches" not in codes(res)
    assert res.raw.sheets[0].cells["B3"].value == Decimal("0.2")


def test_sparse_column_after_title_is_preserved(tmp_path):
    path = matrix(
        tmp_path / "sparse.xlsx",
        [["Title"], [None, "Item", "Count"], [None, "A", 2, "rare"], [None, "B", 4]],
    )
    result = compile_workbook(path)
    (table,) = result.parsed.tables
    assert table.bounds == "B2:D4"
    assert any(
        o.ref.cell == "D3" and o.value == "rare" for r in table.rows for o in r.values
    )


@pytest.mark.parametrize("flip", [True, False])
def test_one_record_with_total_is_ambiguous(tmp_path, flip):
    path = matrix(
        tmp_path / "wide.xlsx",
        [["Label", "Red", "Blue", "Total"], ["Box", 4, 8, 12]],
        transpose=flip,
    )
    result = compile_workbook(path)
    # The same matrix can be a summary with one measure. Surface the choice.
    assert "aggregate_orientation" in codes(result) and "total_matches" in codes(result)
    assert len(result.parsed.tables[0].proposals) == 2


def test_total_as_field_in_multiple_records(tmp_path):
    rows = [["Item", "Q1", "Q2", "Total"], ["A", 1, 2, 3], ["B", 4, 5, 9]]
    res = compile_workbook(matrix(tmp_path / "wide.xlsx", rows))
    assert res.normalized[0].keys == ("item", "q1", "q2", "total")
    assert res.normalized[0].roles == ("detail", "detail")


@pytest.mark.parametrize("fmt", ["0.00%", r"0\%", '0"%"'])
def test_uniform_percent_column(tmp_path, fmt):
    w = Workbook()
    for row in [["Product", "Share (%)"], ["A", 1], ["B", 2], ["Total", 3]]:
        w.active.append(row)
    for key in ("B2", "B3", "B4"):
        w.active[key].number_format = fmt
    path = tmp_path / "uniform.xlsx"
    w.save(path)
    res = compile_workbook(path)
    assert "total_matches" in codes(res) and "mixed_units" not in codes(res)
    assert res.normalized[0].records[0]["share"].percent_scale == (
        100 if fmt == "0.00%" else 1
    )


def test_approved_percentage_precision_and_literal_total(tmp_path):
    w = Workbook()
    for row in [["Product", "Share (%)"], ["A", 0.25], ["B", 0.5], ["Total", 0.75]]:
        w.active.append(row)
    for key in ("B2", "B3", "B4"):
        w.active[key].number_format = "0.00%"
    path = tmp_path / "allocation.xlsx"
    w.save(path)
    schema = Schema(
        "allocations", "1", (Field("share", "number", ("Share (%)",), unit="%"),)
    )
    registry = Registry(tmp_path / "approval.db")
    (table,) = compile_workbook(path, schema=schema).parsed.tables
    registry.approve("feed", table, schema, {"share": 1})
    opts = dict(schema=schema, registry=registry, source="feed")
    w.active["B3"].number_format = "0%"
    w.save(path)
    assert {"approved_mapping", "total_matches"} <= codes(
        compile_workbook(path, **opts)
    )
    w.active["B4"].number_format = '0.0"%"'
    w.save(path)
    assert "unchecked_total" in codes(compile_workbook(path, **opts))
    for key in ("B2", "B3"):
        w.active[key].number_format = '0"%"'
    w.save(path)
    assert "schema_drift" in codes(compile_workbook(path, **opts))


def test_adjacent_table_title_bridge(tmp_path):
    path = matrix(
        tmp_path / "pair.xlsx",
        [
            [None, None, "Report"],
            ["ID", "Count", None, "Item", "Size"],
            ["A", 2, None, "Red", 3],
            ["B", 4, None, "Blue", 5],
        ],
    )
    res = compile_workbook(path)
    assert [t.bounds for t in res.parsed.tables] == ["A2:B4", "D2:E4"]


@pytest.mark.parametrize("total", [5, 999])
def test_aggregate_control_no_unit_bonus(tmp_path, total):
    path = matrix(
        tmp_path / "control.xlsx",
        [["ID", "Q1"], ["Team A", 2], ["Team B", 3], ["Total", total]],
    )
    res = compile_workbook(path)
    assert ("total_matches" if total == 5 else "total_mismatch") in codes(res)


@pytest.mark.parametrize("transpose", [True, False])
def test_short_identifier_heading_with_same_shape(tmp_path, transpose):
    rows = [
        ["Product", "Sales", "Sales"],
        ["ID", "East", "West"],
        ["AB", 2, 4],
        ["CD", 8, 10],
    ]
    res = compile_workbook(matrix(tmp_path / "groups.xlsx", rows, transpose=transpose))
    (table,) = res.parsed.tables
    assert [c.path for c in table.columns] == [
        ("Product", "ID"),
        ("Sales", "East"),
        ("Sales", "West"),
    ]
    assert len(table.rows) == 2 and table.rows[0].values[0].value == "AB"

import sqlite3

import pytest
from openpyxl import Workbook

from workbook_compiler import Field, Registry, Schema, compile_workbook
from workbook_compiler.extensions.finance import STATEMENT
from workbook_compiler.registry import ApprovalConflict, signature

from .synthetic import DEV, matrix


def test_concurrent_approval_and_history(tmp_path):
    registry = Registry(tmp_path / "review.db")
    path = DEV / "statement.xlsx"
    (table,) = compile_workbook(path).parsed.tables
    args = ("monthly", table, STATEMENT, {"line_item": 0, "amount": 1})
    assert registry.approve(*args, reviewer="Analyst A", expected_revision=0) == 1
    with pytest.raises(ApprovalConflict):
        Registry(registry.path).approve(
            *args, reviewer="Analyst B", expected_revision=0
        )
    assert (
        registry.approve(
            *args,
            reviewer="Analyst B",
            expected_revision=1,
            rationale="Confirmed source",
        )
        == 2
    )
    assert [r.reviewer for r in registry.history("monthly", "statement")] == [
        "Analyst A",
        "Analyst B",
    ]
    opts = dict(registry=registry, source="monthly", schema=STATEMENT)
    (ds,) = compile_workbook(path, **opts).normalized
    assert (ds.approval_revision, ds.approval_source) == (2, "monthly")
    drift = compile_workbook(DEV / "statement-v2.xlsx", **opts)
    assert drift.normalized[0].approval_revision is None and not drift.valid


def test_legacy_migration(tmp_path):
    (table,) = compile_workbook(DEV / "statement.xlsx").parsed.tables
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE approvals(source,schema_name,signature,bindings)")
        db.execute(
            "INSERT INTO approvals VALUES (?,?,?,?)",
            ("a", "statement", signature(table, STATEMENT), '{"amount":1}'),
        )
    assert Registry(path).lookup("a", table, STATEMENT) == (False, {"amount": 1})
    assert len(Registry(path).history("a", "statement")) == 1


def test_scoped_currency_totals(tmp_path):
    w = Workbook()
    for row in [
        ["Item", "Amount"],
        ["Books", 3],
        ["Subtotal", 3],
        ["Cards", 7],
        ["Subtotal", 7],
        ["Total", 10],
    ]:
        w.active.append(row)
    for i, unit in enumerate(["USD", "USD", "EUR", "EUR", "USD"], 2):
        w.active[f"B{i}"].number_format = f'"{unit}" 0.00'
    path = tmp_path / "groups.xlsx"
    w.save(path)
    result = compile_workbook(path)
    assert [f.location for f in result.findings if f.code == "total_matches"] == [
        "Sheet!B3",
        "Sheet!B5",
    ]
    assert any(
        f.code == "unchecked_total" and f.location == "Sheet!B6"
        for f in result.findings
    )


def test_explicit_tolerance(tmp_path):
    path = matrix(
        tmp_path / "rounding.xlsx",
        [["Item", "Price"], ["Alpha", 2.005], ["Beta", 1], ["Total", 3.01]],
    )
    assert not compile_workbook(path).valid
    contract = Schema("a", "1", (Field("price", "number", total_tolerance="0.005"),))
    res = compile_workbook(path, schema=contract)
    assert res.valid and any(f.code == "within_tolerance" for f in res.findings)
    for bad in ("-1", "NaN", "Infinity", "1e9"):
        with pytest.raises(ValueError):
            Field("price", "number", total_tolerance=bad)


def test_simultaneous_writers_only_one_wins(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    registry = Registry(tmp_path / "concurrent.db")
    (table,) = compile_workbook(DEV / "statement.xlsx").parsed.tables
    ready = Barrier(4)

    def save(index):
        ready.wait(timeout=5)
        try:
            return registry.approve(
                "catalog",
                table,
                STATEMENT,
                {"amount": 1},
                expected_revision=0,
                reviewer=f"reviewer {index}",
            )
        except ApprovalConflict:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(save, range(4)))
    assert results.count(1) == 1 and results.count(None) == 3
    assert len(registry.history("catalog", "statement")) == 1

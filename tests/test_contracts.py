import pytest
from openpyxl import Workbook

from workbook_compiler import Field, Registry, Schema, compile_workbook
from workbook_compiler.extensions.finance import STATEMENT


def save(path, labels):
    w = Workbook()
    for row in [labels, ["A", 4], ["B", 8]]:
        w.active.append(row)
    w.save(path)
    return path


def test_approval_drift_and_reapproval(tmp_path):
    db = tmp_path / "registry.db"
    path = save(tmp_path / "a.xlsx", ["Ledger", "Amount USD"])
    table = compile_workbook(path).parsed.tables[0]
    Registry(db).approve("team-a", table, STATEMENT, {"line_item": 0, "amount": 1})

    def run():
        return compile_workbook(
            path, schema=STATEMENT, registry=Registry(db), source="team-a"
        )

    assert run().valid and run().normalized[0].keys == ("line_item", "amount")
    save(path, ["Description", "Amount USD"])
    result = run()
    assert not result.valid and not result.normalized[0].bindings
    assert any(f.code == "schema_drift" for f in result.findings)
    Registry(db).approve(
        "team-a", result.parsed.tables[0], STATEMENT, {"line_item": 0, "amount": 1}
    )
    assert run().valid
    with pytest.raises(ValueError):
        Registry(db).approve("bad", table, STATEMENT, {"line_item": 1, "amount": 1})


def test_colliding_aliases(tmp_path):
    schema = Schema(
        "a", "1", (Field("item", "text", ("Label",)), Field("code", "text", ("Label",)))
    )
    res = compile_workbook(save(tmp_path / "a.xlsx", ["Label", "Code"]), schema=schema)
    assert not res.valid
    assert res.normalized[0].bindings == {}
    assert res.normalized[0].keys == ("label", "code_2")
    assert sum(i.code == "ambiguous_mapping" for i in res.findings) == 2


def test_unit_symbols_survive_mapping_comparison():
    assert not Field("rate", "number").matches("Rate %")
    assert not Field("cost", "number", ("Cost $",)).matches("Cost €")
    assert Field("rate", "number", ("Rate (%)",)).matches("Rate %")


def test_malformed_schema(tmp_path):
    for text in ("null", '{"fields": [5]}', '{"fields": [{"aliases":"abc"}]}'):
        path = tmp_path / "contract.json"
        path.write_text(text)
        with pytest.raises(ValueError):
            Schema.load(path)


def test_selected_schema_and_duplicate_approval_identity(tmp_path):
    from .synthetic import DEV

    schema = Schema("city", "1", (Field("city", "text"), Field("bins", "number")))
    result = compile_workbook(
        DEV / "dispatch.xlsx",
        schema=lambda table: schema if table.columns[0].label == "City" else None,
    )
    assert result.valid and [d.schema for d in result.normalized] == [
        None,
        "city@1",
        None,
    ]
    with pytest.raises(ValueError, match="distinct"):
        compile_workbook(
            DEV / "dispatch.xlsx",
            schema=schema,
            registry=Registry(tmp_path / "m.db"),
            source="fixed",
        )

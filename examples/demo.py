"""Compile the synthetic shipping workbook and inspect the closing count."""

import sqlite3
from pathlib import Path

from workbook_compiler import Schema, compile_workbook
from workbook_compiler.outputs import audit, write_csv, write_sqlite

ROOT = Path(__file__).resolve().parents[1]


def main():
    out = ROOT / "demo-output"
    out.mkdir(exist_ok=True)
    schema = Schema.load(ROOT / "examples" / "dispatch.json")
    result = compile_workbook(
        ROOT / "fixtures" / "dev" / "dispatch.xlsx",
        schema=lambda t: (
            schema if any(c.label == "Stock / Open" for c in t.columns) else None
        ),
    )
    (out / "audit.json").write_text(audit(result), encoding="utf-8")
    for i, ds in enumerate(result.normalized, 1):
        print(ds.table_id, ds.keys, ds.roles)
        write_csv(ds, out / f"table-{i}.csv")
    with sqlite3.connect(":memory:") as db:
        write_sqlite(result, db)
        print(
            "SQLite observations",
            db.execute("SELECT count(*) FROM observations").fetchone()[0],
        )
    obs = result.normalized[0].records[0]["closing"]
    print(
        "Closing",
        obs.value,
        "from",
        obs.ref,
        "lexical value",
        result.raw.lookup(obs.ref).lexical,
    )
    for finding in result.findings:
        print(finding.severity, finding.code, finding.location)
    print("Audit and CSV files in", out)
    return 0 if result.valid else 1


if __name__ == "__main__":
    raise SystemExit(main())

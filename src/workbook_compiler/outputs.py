import csv
import json
import sqlite3
from dataclasses import asdict
from datetime import date, time, timedelta
from decimal import Decimal
from pathlib import Path

from .model import Compilation, Dataset


def scalar(v: object) -> str:
    if isinstance(v, (date, time)):
        return v.isoformat()
    if isinstance(v, (Decimal, timedelta)):
        return str(v)
    raise TypeError(type(v).__name__)


def audit(result: Compilation) -> str:
    return json.dumps(
        {**asdict(result), "valid": result.valid},
        default=scalar,
        ensure_ascii=False,
        indent=2,
        allow_nan=False,
    )


def dataframe(dataset: Dataset):
    import pandas as pd

    return pd.DataFrame(
        [{k: v.value for k, v in row.items()} for row in dataset.records],
        columns=list(dataset.keys),
        dtype=object,
    )


def _safe(v: object) -> object:
    if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + v
    return v


def write_csv(dataset: Dataset, path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
        writer.writerow(map(_safe, dataset.keys))
        for row in dataset.records:
            writer.writerow(_safe(row[k].value) for k in dataset.keys)


def write_sqlite(result: Compilation, db: sqlite3.Connection) -> None:
    """Caller owns the transaction. Fixed identifiers and parameterized values."""
    db.execute("""CREATE TABLE IF NOT EXISTS observations(
        digest TEXT, table_id TEXT, record_no INTEGER, role TEXT, field TEXT,
        kind TEXT, value_json TEXT, sheet TEXT, cell TEXT)""")
    db.executemany(
        "INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?)",
        (
            (
                result.raw.sha256,
                ds.table_id,
                i,
                ds.roles[i],
                k,
                v.kind,
                json.dumps(v.value, default=scalar),
                v.ref.sheet,
                v.ref.cell,
            )
            for ds in result.normalized
            for i, row in enumerate(ds.records)
            for k, v in row.items()
        ),
    )

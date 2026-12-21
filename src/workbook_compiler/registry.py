"""Caller-controlled identities separate an approved mapping from any particular file."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from .model import Table
from .schema import Schema


def signature(table: Table, schema: Schema) -> str:
    config = asdict(schema)
    if config.get("block") is None:
        config.pop("block", None)
    # Preserve the v0.1 signature for fields with the default exact comparison.
    for field in config["fields"]:
        if field["total_tolerance"] == "0":
            del field["total_tolerance"]
    return json.dumps(
        [
            config,
            table.strategy,
            [
                [c.path, c.profile.kind, c.profile.units, c.profile.currencies]
                + ([c.profile.percent_scales] if c.profile.percent_scales else [])
                for c in table.columns
            ],
        ],
        sort_keys=True,
    )


@dataclass(frozen=True)
class Revision:
    number: int
    reviewer: str
    rationale: str
    timestamp: str
    signature: str
    bindings: dict[str, int]


class ApprovalConflict(ValueError):
    """The expected revision is no longer current."""


class Registry:
    def __init__(self, path: Path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS revisions (
                source TEXT NOT NULL, schema_name TEXT NOT NULL, number INTEGER NOT NULL,
                reviewer TEXT NOT NULL, rationale TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP,
                signature TEXT NOT NULL, bindings TEXT NOT NULL,
                PRIMARY KEY(source,schema_name,number))""")
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='approvals'"
            ).fetchone():
                db.execute("""INSERT INTO revisions
                    SELECT source,schema_name,1,'legacy','Imported v0.1 approval',CURRENT_TIMESTAMP,
                    signature,bindings FROM approvals""")
                db.execute("ALTER TABLE approvals RENAME TO archived_approvals")

    def history(self, source: str, schema_name: str) -> tuple[Revision, ...]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                """SELECT number,reviewer,rationale,created,signature,bindings FROM revisions
                WHERE source=? AND schema_name=? ORDER BY number""",
                (source, schema_name),
            )
            return tuple(
                Revision(row[0], row[1], row[2], row[3], row[4], json.loads(row[5]))
                for row in rows
            )

    def approve(
        self,
        source: str,
        table: Table,
        schema: Schema,
        bindings: dict[str, int],
        *,
        reviewer: str = "local",
        rationale: str = "",
        expected_revision: int | None = None,
    ) -> int:
        """Append an approval. Use expected_revision=0 for an initial decision."""
        if (
            not source
            or not reviewer.strip()
            or not bindings
            or bindings.keys() - {f.name for f in schema.fields}
            or len(set(bindings.values())) != len(bindings)
            or any(
                type(i) is not int or not 0 <= i < len(table.columns)
                for i in bindings.values()
            )
        ):
            raise ValueError(
                "Invalid source, reviewer, target or repeated column in approval"
            )
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT COALESCE(MAX(number),0) FROM revisions WHERE source=? AND schema_name=?",
                (source, schema.name),
            ).fetchone()[0]
            if expected_revision is not None and current != expected_revision:
                raise ApprovalConflict(
                    f"Expected revision {expected_revision}, found {current}"
                )
            db.execute(
                """INSERT INTO revisions(source,schema_name,number,reviewer,rationale,signature,bindings)
                VALUES(?,?,?,?,?,?,?)""",
                (
                    source,
                    schema.name,
                    current + 1,
                    reviewer,
                    rationale,
                    signature(table, schema),
                    json.dumps(bindings, sort_keys=True),
                ),
            )
            return current + 1

    def resolve(
        self, source: str, table: Table, schema: Schema
    ) -> tuple[bool, dict[str, int] | None, int | None]:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                """SELECT signature,bindings,number FROM revisions WHERE source=? AND schema_name=?
                ORDER BY number DESC LIMIT 1""",
                (source, schema.name),
            ).fetchone()
        if row is None:
            return False, None, None
        if row[0] != signature(table, schema):
            return True, None, row[2]
        return False, json.loads(row[1]), row[2]

    def lookup(
        self, source: str, table: Table, schema: Schema
    ) -> tuple[bool, dict[str, int] | None]:
        drift, bindings, _ = self.resolve(source, table, schema)
        return drift, bindings

"""Two reviewers, one stale update and a new source layout, using a scratch registry."""

from pathlib import Path
from tempfile import TemporaryDirectory

from workbook_compiler import Registry, compile_workbook
from workbook_compiler.extensions.finance import STATEMENT
from workbook_compiler.registry import ApprovalConflict

DEV = Path(__file__).resolve().parents[1] / "fixtures" / "dev"


def main():
    with TemporaryDirectory() as temp:
        registry = Registry(Path(temp) / "example.db")
        source = "shop"
        args = dict(schema=STATEMENT, source=source, registry=registry)
        path = DEV / "statement.xlsx"
        (table,) = compile_workbook(path).parsed.tables
        mapping = {"line_item": 0, "amount": 1}
        registry.approve(
            source,
            table,
            STATEMENT,
            mapping,
            reviewer="A",
            expected_revision=0,
            rationale="Verified USD column",
        )
        try:
            registry.approve(
                source, table, STATEMENT, mapping, reviewer="B", expected_revision=0
            )
        except ApprovalConflict as exc:
            print("Stale review blocked", exc)
        approved = compile_workbook(path, **args)
        print("Applied revision", approved.normalized[0].approval_revision)
        changed = compile_workbook(DEV / "statement-v2.xlsx", **args)
        print("Drift", [f.code for f in changed.findings])
        assert approved.valid and not changed.valid
        assert len(registry.history(source, STATEMENT.name)) == 1


if __name__ == "__main__":
    main()

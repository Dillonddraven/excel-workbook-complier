from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

from .formulas import analyze_formulas
from .ingest import Limits, ingest
from .model import Compilation, Finding, Table
from .normalize import normalize
from .registry import Registry
from .schema import Schema
from .structure import DEFAULT, Strategy, parse
from .validate import check_contract, reconcile

Selector = Callable[[Table], Schema | None]
Identity = Callable[[Table], str]


def compile_workbook(
    path: str | Path,
    *,
    schema: Schema | Selector | None = None,
    registry: Registry | None = None,
    source: str | Identity | None = None,
    strategies: Sequence[Strategy] = DEFAULT,
    limits: Limits = Limits(),
    strict_layout: bool = False,
) -> Compilation:
    issues: list[Finding] = []
    raw = ingest(Path(path), issues, limits)
    parsed = parse(raw, issues, strategies, limits, strict_layout=strict_layout)
    datasets = []
    used = set()
    for table in parsed.tables:
        contract = schema(table) if callable(schema) else schema
        bindings = None
        revision = None
        identity = None
        if registry is not None and contract:
            identity = source(table) if callable(source) else source
            if not identity or (identity, contract.name) in used:
                raise ValueError(
                    "Registry requires a distinct, stable source per table and schema"
                )
            used.add((identity, contract.name))
            drift, bindings, revision = registry.resolve(identity, table, contract)
            if drift:
                issues.append(
                    Finding(
                        "schema_drift",
                        "Approval withheld. Review and reapprove.",
                        table.id,
                        "error",
                    )
                )
                bindings = {}
                revision = None
            elif bindings is not None:
                issues.append(Finding("approved_mapping", identity, table.id, "info"))
        dataset = normalize(table, issues, contract, bindings)
        if revision is not None:
            dataset = replace(
                dataset, approval_source=identity, approval_revision=revision
            )
        datasets.append(dataset)
        reconcile(table, issues, dataset, contract)
        if contract:
            check_contract(dataset, contract, issues)
    formulas = analyze_formulas(raw, issues, limits)
    return Compilation(raw, parsed, tuple(datasets), tuple(issues), formulas=formulas)

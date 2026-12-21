from dataclasses import dataclass
from decimal import Decimal, localcontext

from .model import Dataset, Finding, Table, Value
from .schema import Schema
from .semantics import evidence, resolve_currencies


@dataclass
class _Sum:
    count: int = 0
    complete: bool = True
    amount: Decimal = Decimal(0)

    tags: tuple[frozenset[str], frozenset[str], int | None] | None = None

    def add(
        self, value: Value, tags: tuple[frozenset[str], frozenset[str], int | None]
    ) -> None:
        if self.tags is not None and self.tags != tags:
            self.complete = False
        self.tags = tags
        if isinstance(value, Decimal):
            self.amount += value
            self.count += 1
        else:
            self.complete = False


def reconcile(
    table: Table, issues: list[Finding], dataset: Dataset, schema: Schema | None
) -> None:
    tolerances = (
        {
            f.name: Decimal(f.total_tolerance)
            for f in schema.fields
            if f.name in dataset.bindings
        }
        if schema
        else {}
    )
    # Two running sums keep repeated subtotals and grand totals linear.
    # Allow the entire supported decimal exponent and mantissa range.
    with localcontext() as context:
        context.prec = 1200
        for j, col in enumerate(table.columns[1:], 1):
            group, all_rows = _Sum(), _Sum()
            units, currencies = evidence(col.label)
            tolerance = tolerances.get(dataset.keys[j], Decimal(0))
            for row in table.rows:
                obs = row.values[j]
                tags = (
                    frozenset(units + obs.units),
                    frozenset(resolve_currencies(currencies + obs.currencies)),
                    obs.percent_scale,
                )
                if row.role == "detail":
                    group.add(obs.value, tags)
                    all_rows.add(obs.value, tags)
                    continue
                scope = group if row.role == "subtotal" else all_rows
                group = _Sum()
                where = f"{obs.ref.sheet}!{obs.ref.cell}"
                if (
                    not scope.count
                    or not scope.complete
                    or not isinstance(obs.value, Decimal)
                    or tags != scope.tags
                    or tags[2] is None
                    or len(tags[0]) > 1
                    or len(tags[1]) > 1
                    or bool(tags[1] & set("$¥£"))
                ):
                    issues.append(
                        Finding(
                            "unchecked_total",
                            "Requires complete, comparable numeric values",
                            where,
                        )
                    )
                elif abs(obs.value - scope.amount) > tolerance:
                    issues.append(
                        Finding(
                            "total_mismatch",
                            f"Expected {scope.amount}, found {obs.value}",
                            where,
                            "error",
                        )
                    )
                else:
                    issues.append(
                        Finding(
                            "total_matches"
                            if obs.value == scope.amount
                            else "within_tolerance",
                            f"Sum {scope.amount} across {scope.count} details, tolerance {tolerance}",
                            where,
                            "info",
                        )
                    )


def check_contract(dataset: Dataset, schema: Schema, issues: list[Finding]) -> None:
    for field in schema.fields:
        if field.name not in dataset.bindings:
            if field.required:
                issues.append(
                    Finding("missing_field", field.name, dataset.table_id, "error")
                )
            continue
        seen = set()
        for role, row in zip(dataset.roles, dataset.records, strict=True):
            if role != "detail":
                continue
            obs = row[field.name]
            where = f"{obs.ref.sheet}!{obs.ref.cell}"
            if obs.value is None or obs.value == "":
                if field.required:
                    issues.append(Finding("missing_value", field.name, where, "error"))
                continue
            if field.kind != obs.kind:
                issues.append(
                    Finding(
                        "wrong_type",
                        f"{field.name} expects {field.kind}, got {obs.kind}",
                        where,
                        "error",
                    )
                )
            if field.unique and obs.value in seen:
                issues.append(Finding("duplicate_value", field.name, where, "error"))
            seen.add(obs.value)
            units, currencies = evidence(dataset.bindings[field.name])
            for label, expected, found in [
                ("unit", field.unit, set(units + obs.units)),
                (
                    "currency",
                    field.currency,
                    set(resolve_currencies(currencies + obs.currencies)),
                ),
            ]:
                if expected and found != {expected}:
                    issues.append(
                        Finding(
                            f"{label}_mismatch",
                            f"Expected {expected}, observed {sorted(found)}",
                            where,
                            "error",
                        )
                    )

from collections import Counter

from .model import Dataset, Finding, Table
from .schema import Schema, key


def match(table: Table, schema: Schema, issues: list[Finding]) -> dict[str, int]:
    candidates = {
        f.name: [i for i, c in enumerate(table.columns) if f.matches(c.label)]
        for f in schema.fields
    }
    uses = Counter(i for indexes in candidates.values() for i in indexes)
    approved = {}
    for name, indexes in candidates.items():
        if not indexes:
            continue
        if len(indexes) != 1 or uses[indexes[0]] != 1:
            issues.append(
                Finding(
                    "ambiguous_mapping",
                    f"{name}: candidate indexes {indexes}",
                    table.id,
                    "error",
                )
            )
        else:
            approved[name] = indexes[0]
    return approved


def normalize(
    table: Table,
    issues: list[Finding],
    schema: Schema | None = None,
    approved: dict[str, int] | None = None,
) -> Dataset:
    bindings = (
        approved
        if approved is not None
        else match(table, schema, issues)
        if schema
        else {}
    )
    by_index = {i: name for name, i in bindings.items()}
    reserved = {key(f.name) for f in schema.fields} if schema else set()
    keys = []
    suffix: Counter[str] = Counter()
    for j, column in enumerate(table.columns):
        if j in by_index:
            keys.append(by_index[j])
            continue
        base = key(column.label) or f"field_{j + 1}"
        name = base
        while name in reserved:
            suffix[base] += 1
            name = f"{base}_{suffix[base] + 1}"
        reserved.add(name)
        keys.append(name)
        if schema:
            issues.append(
                Finding(
                    "unmapped_field", f"Retained column {j + 1} as {name}", table.id
                )
            )
    return Dataset(
        table.id,
        schema.id if schema else None,
        tuple(keys),
        tuple(dict(zip(keys, row.values, strict=True)) for row in table.rows),
        tuple(row.role for row in table.rows),
        {name: table.columns[i].label for name, i in bindings.items()},
    )

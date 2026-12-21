"""Coordinate-based comparisons. Never guess row or sheet identities."""

from dataclasses import asdict
from decimal import Decimal

from .model import Cell, Compilation


def _source(cell: Cell | None, formula: str | None) -> dict | None:
    if cell is None:
        return None
    return {
        "value": cell.value,
        "kind": type(cell.value).__name__,
        "type": cell.storage,
        "formula": formula,
        "attributes": cell.formula_attributes,
        "format": cell.number_format,
    }


def _expressions(book: Compilation) -> dict[str, str]:
    return {
        f"{f.source.sheet}!{f.source.cell}": f.expression
        for f in book.formulas
        if f.tokens
    }


def compare_workbooks(before: Compilation, after: Compilation) -> dict:
    """Compare decoded values and formula sources independently of their caches."""
    old = {s.name: s for s in before.raw.sheets}
    new = {s.name: s for s in after.raw.sheets}
    a, b = _expressions(before), _expressions(after)
    changes = []
    for name in sorted(old.keys() | new.keys()):
        left = old[name].cells if name in old else {}
        right = new[name].cells if name in new else {}
        for addr in sorted(left.keys() | right.keys()):
            key = f"{name}!{addr}"
            x, y = left.get(addr), right.get(addr)
            prev = _source(x, a.get(key, x.formula if x else None))
            curr = _source(y, b.get(key, y.formula if y else None))
            if prev == curr:
                continue
            if not prev:
                fields = ["added"]
            elif not curr:
                fields = ["removed"]
            else:
                fields = [k for k in prev if prev[k] != curr[k]]
                if prev["formula"] is not None and curr["formula"] is not None:
                    # Encoded type and decoded kind also describe the saved result.
                    cache_fields = {"value", "kind", "type"}
                    if cache_fields.intersection(fields):
                        fields = [
                            "cache",
                            *(k for k in fields if k not in cache_fields),
                        ]
            changes.append(
                {"cell": key, "fields": fields, "before": prev, "after": curr}
            )
    structural = []

    def record(key: str, left_value: object, right_value: object) -> None:
        if left_value != right_value:
            structural.append(
                {"subject": key, "before": left_value, "after": right_value}
            )

    record("worksheet_order", list(old), list(new))
    record("date_epoch", before.raw.epoch, after.raw.epoch)
    record(
        "defined_names",
        [asdict(n) for n in before.raw.defined_names],
        [asdict(n) for n in after.raw.defined_names],
    )
    for name in sorted(old.keys() & new.keys()):
        for attr in (
            "hidden_rows",
            "hidden_columns",
            "merges",
            "state",
            "excel_tables",
        ):
            v1, v2 = getattr(old[name], attr), getattr(new[name], attr)
            if attr == "excel_tables":
                v1, v2 = [asdict(t) for t in v1], [asdict(t) for t in v2]
            record(f"{name} / {attr}", v1, v2)
    return {
        "baseline": before.raw.name,
        "baseline_sha256": before.raw.sha256,
        "current": after.raw.name,
        "current_sha256": after.raw.sha256,
        "added_sheets": sorted(new.keys() - old.keys()),
        "removed_sheets": sorted(old.keys() - new.keys()),
        "structure": structural,
        "changes": changes,
    }


def changed_outputs(before: dict, after: dict) -> list[dict]:
    """Track changes to computed outcomes, even with unchanged formula text."""
    rows = []
    for key in sorted(before.keys() & after.keys()):
        first, second = before[key], after[key]
        if all(first.get(k) == second.get(k) for k in ("status", "value", "kind")):
            continue
        delta = None
        if first["status"] == second["status"] == "ok" and not (
            first.get("kind") or second.get("kind")
        ):
            try:
                delta = str(Decimal(second["value"]) - Decimal(first["value"]))
            except ArithmeticError:
                pass
        rows.append(
            {
                "cell": key,
                "before": first["value"],
                "after": second["value"],
                "from_status": first["status"],
                "to_status": second["status"],
                "delta": delta,
            }
        )
    return rows

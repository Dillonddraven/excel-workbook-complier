"""Conservative, descriptive inference. No currency or unit conversions."""

import re
from datetime import date, time, timedelta
from decimal import Decimal

from .model import (
    Cell,
    Finding,
    Kind,
    Observation,
    Profile,
    Ref,
    Relationship,
    Table,
    Value,
)

CURRENCY = re.compile(
    r"(?<![A-Za-z])(?:USD|CAD|EUR|GBP|JPY|INR|AUD|CHF|CNY|NZD)(?![A-Za-z])|[€£¥$]", re.I
)
UNIT = re.compile(
    r"(?<![A-Za-z])(?:kg|mg|g|km|cm|mm|m|ml|L|lb|oz|kWh|hours?|pcs)(?![A-Za-z])|%"
)


def kind_of(value: object) -> Kind:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, Decimal):
        return "number"
    if isinstance(value, date):
        return "date"
    if isinstance(value, time):
        return "time"
    if isinstance(value, timedelta):
        return "duration"
    return "unknown" if value is None else "text"


_SYMBOL_CODES = {"$": {"USD", "CAD", "AUD", "NZD"}, "¥": {"JPY", "CNY"}, "£": {"GBP"}}


def resolve_currencies(tokens: tuple[str, ...]) -> tuple[str, ...]:
    """Resolve a single observation and its header. Never infer from another row."""
    tags = {"EUR" if value == "€" else value for value in tokens}
    codes = tags - _SYMBOL_CODES.keys()
    if len(codes) == 1:
        code = next(iter(codes))
        for symbol, compatible in _SYMBOL_CODES.items():
            if code in compatible:
                tags.discard(symbol)
    return tuple(sorted(tags))


def evidence(text: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    return tuple(sorted(set(UNIT.findall(text)))), resolve_currencies(
        tuple(s.upper() for s in CURRENCY.findall(text))
    )


def _percent_scale(fmt: str) -> int | None:
    """Keep display scaling separate from unit tokens. Abstain on mixed sections."""
    if "%" not in fmt:
        return 1
    clean = re.sub(r'"[^"]*"|\\.|_.|\*.', "", fmt)
    numeric = clean.split(";")[:3]
    counts = {section.count("%") for section in numeric if re.search(r"[0#?]", section)}
    if counts == {1}:
        return 100
    if not counts or counts == {0}:
        return 1
    return None


def observe(cell: Cell | None, ref: Ref) -> Observation:
    if cell is None:
        return Observation(None, ref, "unknown")
    kind: Kind = "error" if cell.storage == "e" else kind_of(cell.value)
    fmt = re.sub(r"\[\$([^\]-]*)(?:-[^\]]+)?\]", r"\1", cell.number_format)
    literals = " ".join(re.findall(r'"([^"]+)"', fmt))
    markers = " ".join(re.findall(r"[€£¥$%]|[A-Z]{3}", fmt))
    tokens = (
        str(cell.value) if kind == "text" and re.search(r"\d", str(cell.value)) else ""
    )
    units, currencies = evidence(" ".join([tokens, literals, markers]))
    return Observation(
        cell.value,
        ref,
        kind,
        units,
        currencies,
        _percent_scale(fmt) if kind == "number" else 1,
    )


def profile(
    label: str, values: list[Observation], issues: list[Finding], location: str
) -> Profile:
    kinds = {v.kind for v in values} - {"unknown", "error"}
    kind: Kind = "mixed" if len(kinds) > 1 else next(iter(kinds), "unknown")
    units, currencies = evidence(label)
    units = tuple(sorted(set(units).union(*(v.units for v in values))))
    if values:
        currencies = tuple(
            sorted(
                {
                    token
                    for v in values
                    for token in resolve_currencies(currencies + v.currencies)
                }
            )
        )
    if kind == "mixed":
        issues.append(Finding("mixed_types", str(sorted(kinds)), location))
    if len(units) > 1:
        issues.append(Finding("mixed_units", str(units), location))
    if len(currencies) > 1:
        issues.append(Finding("mixed_currencies", str(currencies), location))
    if set(currencies) & set("$¥£"):
        issues.append(
            Finding(
                "ambiguous_currency", "Currency symbol alone is insufficient", location
            )
        )
    words = set(re.findall("[a-z]+", label.casefold()))
    meaning = next(
        (
            m
            for m in ("identifier", "date", "quantity", "name")
            if m in words or (m == "identifier" and "id" in words)
        ),
        None,
    )
    scales = tuple(sorted({v.percent_scale or 0 for v in values if v.kind == "number"}))
    if len(scales) > 1 or 0 in scales:
        issues.append(
            Finding(
                "ambiguous_percent_scale",
                "Conflicting or unsupported display scaling",
                location,
                "error",
            )
        )
    return Profile(kind, units, currencies, meaning, scales if scales != (1,) else ())


def relationships(tables: list[Table]) -> tuple[Relationship, ...]:
    """Index equal identifier domains, without joining or asserting a foreign key."""
    groups: dict[tuple[str, Kind, frozenset[Value]], list[tuple[str, int]]] = {}
    for table in tables:
        for j, col in enumerate(table.columns):
            if col.profile.meaning != "identifier" or col.profile.kind not in (
                "text",
                "number",
            ):
                continue
            domain = frozenset(
                row.values[j].value for row in table.rows if row.role == "detail"
            )
            if None in domain or len(domain) < 2:
                continue
            groups.setdefault(
                (col.label.casefold(), col.profile.kind, domain), []
            ).append((table.id, j))
    return tuple(
        Relationship(label, tuple(members), len(domain))
        for (label, _, domain), members in groups.items()
        if len({table_id for table_id, _ in members}) > 1
    )

"""Conservative financial statement metric recognition and identity checks.

Labels match a closed alias list exactly. Values come from numeric inputs or from
calculated results; cached formula values are never used. See docs/metrics.md.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation

from .generated import Footprint
from .model import Cell, Compilation, Ref, Sheet, address
from .semantics import evidence, observe, resolve_currencies

_ALIASES = {
    "revenue": "revenue|revenues|total revenue|total revenues|net revenue|"
    "operating revenue|total operating revenue|sales|net sales|total sales",
    "effective_gross_income": "effective gross income|egi",
    "cost_of_goods_sold": "cost of goods sold|cost of sales|cost of revenue|cogs",
    "gross_profit": "gross profit",
    "operating_expenses": "operating expenses|operating expense|"
    "total operating expenses|opex",
    "total_expenses": "expenses|total expenses",
    "noi": "net operating income|noi",
    "ebitda": "ebitda",
    "operating_income": "operating income|ebit",
    "depreciation_amortization": "depreciation and amortization|d and a",
    "interest_expense": "interest expense",
    "income_taxes": "income taxes|income tax expense|provision for income taxes",
    "net_income": "net income|net earnings|net profit",
    "debt_service": "debt service|annual debt service|total debt service",
    "dscr": "dscr|debt service coverage ratio",
    "cash_flow_after_debt_service": "cash flow after debt service",
    "cash": "cash|cash and cash equivalents",
    "current_assets": "current assets|total current assets",
    "current_liabilities": "current liabilities|total current liabilities",
    "total_assets": "total assets",
    "total_liabilities": "total liabilities",
    "total_equity": "total equity|total shareholders equity|"
    "total stockholders equity|shareholders equity|stockholders equity",
    "total_liabilities_and_equity": "total liabilities and equity|"
    "total liabilities and shareholders equity|"
    "total liabilities and stockholders equity",
    "operating_cash_flow": "operating cash flow|cash flow from operations|"
    "cash flow from operating activities|cash from operating activities|"
    "net cash from operating activities|net cash provided by operating activities",
    "investing_cash_flow": "investing cash flow|cash flow from investing activities|"
    "cash from investing activities|net cash from investing activities|"
    "net cash used in investing activities",
    "financing_cash_flow": "financing cash flow|cash flow from financing activities|"
    "cash from financing activities|net cash from financing activities|"
    "net cash used in financing activities",
    "fx_effect_on_cash": "effect of exchange rate changes on cash|fx effect on cash",
    "net_change_in_cash": "net change in cash|net increase in cash|"
    "net change in cash and cash equivalents",
    "beginning_cash": "beginning cash|beginning cash balance|opening cash|"
    "cash at beginning of period|cash at beginning of year",
    "ending_cash": "ending cash|ending cash balance|closing cash|"
    "cash at end of period|cash at end of year",
    "capital_expenditures": "capital expenditures|capex",
    "free_cash_flow": "free cash flow",
}
ALIASES = {a: metric for metric, text in _ALIASES.items() for a in text.split("|")}


@dataclass(frozen=True)
class _Identity:
    target: str
    terms: tuple[tuple[int, str], ...]
    strict: bool = True
    optional: tuple[tuple[int, str], ...] = ()


# Non-strict identities depend on a definition that varies between statements,
# so a difference is "review", never "fail".
_IDENTITIES = (
    _Identity("gross_profit", ((1, "revenue"), (-1, "cost_of_goods_sold"))),
    _Identity("noi", ((1, "revenue"), (-1, "operating_expenses"))),
    _Identity(
        "ebitda", ((1, "operating_income"), (1, "depreciation_amortization")), False
    ),
    _Identity("net_income", ((1, "revenue"), (-1, "total_expenses")), False),
    _Identity("total_assets", ((1, "total_liabilities"), (1, "total_equity"))),
    _Identity(
        "total_liabilities_and_equity",
        ((1, "total_liabilities"), (1, "total_equity")),
    ),
    _Identity("total_assets", ((1, "total_liabilities_and_equity"),)),
    _Identity(
        "net_change_in_cash",
        (
            (1, "operating_cash_flow"),
            (1, "investing_cash_flow"),
            (1, "financing_cash_flow"),
        ),
        optional=((1, "fx_effect_on_cash"),),
    ),
    _Identity("ending_cash", ((1, "beginning_cash"), (1, "net_change_in_cash"))),
    _Identity(
        "cash_flow_after_debt_service", ((1, "noi"), (-1, "debt_service")), False
    ),
    _Identity(
        "free_cash_flow",
        ((1, "operating_cash_flow"), (-1, "capital_expenditures")),
        False,
    ),
)

_NOTE = re.compile(
    r"\(\s*(?:loss|usd|eur|gbp|cad|aud|\$|€|£|(?:\$|usd)?\s*(?:000s?|k|mm?)|"
    r"(?:(?:usd|\$)\s+)?(?:in\s+)?(?:thousands|millions|billions))\s*\)"
)
_SCALES = (
    ("thousands", re.compile(r"\bthousands?\b|(?<![\d,.])000s\b|\$\s?000\b|\$k\b")),
    ("millions", re.compile(r"\bmillions?\b|\$mm?\b")),
    ("billions", re.compile(r"\bbillions?\b")),
)
_DISPLAY_SCALE = re.compile(r"[0#?],+(?![0#?,])")
_PERIOD = re.compile(
    r"(?:(?P<fy>FY)\s?(?P<fyear>\d{4}|\d{2})|(?P<q>Q[1-4])[\s-]?(?P<qyear>\d{4})|"
    r"(?P<year>(?:19|20)\d{2})(?:[\s-]?(?P<yq>Q[1-4]))?|"
    r"(?P<month>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[\s-]"
    r"(?P<myear>\d{4}))\s?(?P<tag>[AEBFP])?",
    re.IGNORECASE,
)
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_HEADER_WORDS = re.compile(
    r"^$|\b(?:account|line item|metric|period|year|fiscal|statement|balance sheet|"
    r"cash flows?|usd|description)\b"
)
_EXTRA_HEADERS = {"total", "notes", "note", "variance", "change", "cagr", "average"}
_UNUSABLE = ("unsupported", "error", "cache", "unknown", "cycle", "fail", "uncomputed")
_TOLERANCE = Decimal("0.01")


@dataclass(frozen=True)
class _Period:
    name: str
    kind: str
    order: int | None
    tag: str = ""


@dataclass(frozen=True)
class _Point:
    sheet: str
    block: int
    cell: str
    metric: str
    period: _Period
    value: Decimal | None
    currency: tuple[str, ...]
    scale: tuple[str, ...]
    percent: bool
    unit: str
    detail: str

    @property
    def id(self) -> str:
        return f"{self.sheet}!{self.cell}"


def _label(text: object) -> str:
    if not isinstance(text, str):
        return ""
    s = text.casefold().replace("&", " and ").replace("’", "").replace("'", "")
    s = _NOTE.sub(" ", s)
    s = re.sub(r"^\s*(?:less|plus)\s*:", "", s).strip().rstrip(":")
    return " ".join(s.split())


def _decimal(value: object) -> Decimal | None:
    if not isinstance(value, (str, Decimal)):
        return None
    try:
        number = Decimal(value)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _value(cell: Cell, ident: str, calculated: dict) -> tuple[Decimal | None, str]:
    if cell.formula is not None:
        item = calculated.get(ident) or {}
        status = str(item.get("status", "")).casefold()
        if item.get("kind") == "text":
            return None, "text formula result"
        number = _decimal(item.get("value"))
        if number is None or any(word in status for word in _UNUSABLE):
            return None, f"formula not computed ({status or 'absent'}); cache not used"
        return number, "computed formula"
    if cell.storage != "e" and isinstance(cell.value, Decimal):
        return cell.value, "numeric input"
    return None, "not a numeric value"


def _period(cell: Cell, ident: str, calculated: dict) -> _Period | None:
    value = cell.value
    if cell.formula is not None:
        value = _value(cell, ident, calculated)[0]
    if isinstance(value, date):
        day = value.isoformat()[:10]
        return _Period(day, "date", None)
    if isinstance(value, Decimal):
        if value == value.to_integral_value() and 1900 <= value <= 2100:
            return _Period(str(int(value)), "year", int(value))
        return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    match = _PERIOD.fullmatch(text)
    if not match:
        return None
    tag = (match["tag"] or "").upper()
    if match["fyear"]:
        year = int(match["fyear"])
        return _Period(text, "fiscal_year", year + 2000 if year < 100 else year, tag)
    quarter = match["q"] or match["yq"]
    if quarter:
        year = int(match["qyear"] or match["year"])
        return _Period(text, "quarter", year * 4 + int(quarter[1]), tag)
    if match["month"]:
        month = _MONTHS.index(match["month"].casefold())
        return _Period(text, "month", int(match["myear"]) * 12 + month, tag)
    return _Period(text, "year", int(match["year"]), tag)


def _scales(text: str) -> tuple[str, ...]:
    low = text.casefold()
    return tuple(name for name, pattern in _SCALES if pattern.search(low))


def _point(
    sheet: Sheet,
    block: int,
    cell: Cell,
    metric: str,
    period: _Period,
    label: str,
    context: str,
    calculated: dict,
) -> _Point:
    addr = address(cell.row, cell.column)
    ident = f"{sheet.name}!{addr}"
    value, detail = _value(cell, ident, calculated)
    seen = observe(cell, Ref(sheet.name, addr))
    # Cell value text is irrelevant here; only the format and labels declare units.
    currency = seen.currencies
    _, declared = evidence(f"{label} {context}")
    notes = [detail]
    currency = resolve_currencies(currency + declared)
    if len(currency) > 1:
        notes.append("conflicting currencies")
    # A row label overrides the sheet heading for scale.
    scale = _scales(label) or _scales(context)
    percent = "%" in cell.number_format
    if scale and _DISPLAY_SCALE.search(cell.number_format):
        scale += ("display-scaled",)
        notes.append("label scale and display-scaling format may double count")
    if metric == "dscr":
        unit = "percent" if percent else "ratio"
    elif percent:
        unit = "percent"
    else:
        unit = " ".join(["/".join(currency) or "unknown", *scale])
    return _Point(
        sheet.name,
        block,
        addr,
        metric,
        period,
        value,
        currency,
        scale,
        percent,
        unit,
        "; ".join(notes),
    )


def _check(cell: str, code: str, status: str, detail: str) -> dict[str, str]:
    return {"cell": cell, "code": code, "status": status, "detail": detail}


def _header(
    row: dict[int, Cell], sheet: str, calculated: dict
) -> dict[int, _Period] | None:
    """A period header: column A is not a metric and the rest name periods."""
    title = _label(row[1].value) if 1 in row else ""
    if title in ALIASES:
        return None
    periods = {}
    for col, cell in row.items():
        if col == 1:
            continue
        found = _period(cell, f"{sheet}!{address(cell.row, col)}", calculated)
        if found:
            periods[col] = found
        elif _label(cell.value) not in _EXTRA_HEADERS:
            return None
    if not periods:
        return None
    header_like = bool(_HEADER_WORDS.search(title))
    if len(periods) == 1:
        only = next(iter(periods))
        return periods if header_like and isinstance(row[only].value, str) else None
    # Bare numbers could be data, so require a header label or a year sequence.
    if any(not isinstance(row[c].value, (str, date)) for c in periods):
        years = [p.order for p in periods.values()]
        sequence = all(
            a is not None and b is not None and b - a == 1
            for a, b in zip(years, years[1:])
        )
        if not (header_like and sequence):
            return None
    return periods


def _period_checks(
    sheet: str, row: int, periods: dict[int, _Period], *, vertical: bool = False
) -> list[dict[str, str]]:
    checks = []
    seen: set[tuple[str, int | None, str, str]] = set()
    previous: _Period | None = None
    for col, p in sorted(periods.items()):
        cell = f"{sheet}!{address(col, 1) if vertical else address(row, col)}"
        key = (p.kind, p.order, p.tag, p.name if p.order is None else "")
        if key in seen:
            checks.append(
                _check(cell, "duplicate_period", "review", f"{p.name} repeats")
            )
        elif previous and previous.kind != p.kind:
            detail = f"{previous.name} and {p.name} are different period types"
            checks.append(_check(cell, "mixed_period_type", "review", detail))
        elif previous and previous.order is not None and p.order is not None:
            if p.order - previous.order != 1:
                detail = f"{previous.name} to {p.name} is not consecutive"
                checks.append(_check(cell, "period_sequence", "review", detail))
        seen.add(key)
        previous = p
    return checks


def _extract(
    sheet: Sheet, calculated: dict
) -> tuple[list[_Point], list[dict[str, str]]]:
    footprint = Footprint(sheet)
    rows: dict[int, dict[int, Cell]] = {}
    for cell in sheet.cells.values():
        if cell.occupied:
            if cell.formula is None and footprint.contains(cell.row, cell.column):
                cell = replace(cell, value=None, formula="=")
            rows.setdefault(cell.row, {})[cell.column] = cell
    points: list[_Point] = []
    checks: list[dict[str, str]] = []
    periods: dict[int, _Period] = {}
    columns: dict[int, tuple[str, str]] = {}  # Metrics across, periods down.
    titles: list[str] = []
    context = ""
    block = 0
    down: dict[int, _Period] = {}
    allow_years = False
    previous_row = 0

    def close_columns() -> None:
        if down:
            checks.extend(_period_checks(sheet.name, 1, down, vertical=True))
            down.clear()

    for r in sorted(rows):
        if r != previous_row + 1:
            close_columns()
            columns = {}
            periods = {}
            titles.clear()
        previous_row = r
        row = dict(sorted(rows[r].items()))
        header = _header(row, sheet.name, calculated)
        if header:
            close_columns()
            periods, columns, block = header, {}, r
            corner = str(row[1].value) if 1 in row else ""
            context = " ".join([*titles, corner])
            titles.clear()
            checks += _period_checks(sheet.name, r, header)
            continue
        first = row.get(1)
        across = {
            col: (ALIASES[_label(c.value)], str(c.value))
            for col, c in row.items()
            if col > 1 and _label(c.value) in ALIASES
        }
        if len(across) >= 2 and (not first or _label(first.value) not in ALIASES):
            close_columns()
            allow_years = bool(
                first
                and re.search(
                    r"\b(?:year|years|fiscal|fy|period|date)\b", _label(first.value)
                )
            )
            periods, columns, block = {}, across, r
            context = " ".join([*titles, str(first.value) if first else ""])
            titles.clear()
            continue
        if columns:
            if not first:
                columns = {}
                close_columns()
                continue
            ident = f"{sheet.name}!{address(r, 1)}"
            period = _period(first, ident, calculated)
            if period and (period.kind != "year" or allow_years):
                down[r] = period
                for col, (metric, label) in columns.items():
                    if col in row:
                        points.append(
                            _point(
                                sheet,
                                block,
                                row[col],
                                metric,
                                period,
                                label,
                                context,
                                calculated,
                            )
                        )
            else:
                columns = {}
                close_columns()
            continue
        metric_name = ALIASES.get(_label(first.value)) if first else None
        if first and metric_name and periods:
            for col in sorted(row.keys() & periods.keys()):
                period = periods[col]
                if col in row:
                    points.append(
                        _point(
                            sheet,
                            block,
                            row[col],
                            metric_name,
                            period,
                            str(first.value),
                            context,
                            calculated,
                        )
                    )
        elif len(row) == 1 and first and isinstance(first.value, str):
            titles[:] = [first.value[:512]]
    close_columns()
    return points, checks


Index = dict[tuple[str, _Period], list[_Point]]


def _index(points: list[_Point]) -> Index:
    found: Index = {}
    for p in points:
        found.setdefault((p.metric, p.period), []).append(p)
    return found


def _find(
    local: Index, wide: Index, metric: str, period: _Period
) -> list[_Point] | None:
    return local.get((metric, period)) or wide.get((metric, period))


def _pick(found: list[_Point]) -> _Point | None:
    """Repeated rows are usable only if they agree."""
    return found[0] if len({(p.value, p.unit) for p in found}) == 1 else None


def _unit_problem(used: list[_Point]) -> str:
    if any(p.percent for p in used):
        return "percent format on an amount"
    if any(len(p.currency) > 1 or "display-scaled" in p.scale for p in used):
        return "ambiguous units"
    if len({p.currency for p in used}) > 1:
        return "currencies differ or are partly unspecified"
    if len({p.scale for p in used}) > 1:
        return "scales differ or are partly unspecified"
    return ""


def _compare(
    target: _Point,
    terms: list[tuple[int, _Point]],
    code: str,
    strict: bool,
) -> dict[str, str]:
    used = [target, *(p for _, p in terms)]
    formula = " ".join(f"{'+' if s > 0 else '-'} {p.id}" for s, p in terms)
    note = f"{target.period.name}: {target.id} = {formula.removeprefix('+ ')}"
    problem = _unit_problem(used)
    if problem:
        return _check(target.id, code, "review", f"{note}; {problem}")
    if any(p.value is None for p in used):
        return _check(target.id, code, "review", f"{note}; a value is unavailable")
    actual = target.value
    assert actual is not None
    values = [(s, p.value) for s, p in terms if p.value is not None]
    expected = sum((s * v for s, v in values), Decimal(0))
    difference = actual - expected
    note += f"; expected {expected}, found {actual}, difference {difference}"
    if any(s < 0 and v < 0 for s, v in values):
        # Deductions are sometimes presented as negative numbers.
        signed = sum((abs(v) * s if s < 0 else v for s, v in values), Decimal(0))
        if abs(actual - signed) <= _TOLERANCE:
            return _check(
                target.id, code, "pass", f"{note}; matches with negative deductions"
            )
        return _check(target.id, code, "review", f"{note}; verify sign convention")
    if abs(difference) <= _TOLERANCE:
        return _check(target.id, code, "pass", note)
    return _check(target.id, code, "fail" if strict else "review", note)


def _identity_checks(points: list[_Point]) -> list[dict[str, str]]:
    """Operands share one sheet and period; the same header block wins."""
    checks = []
    wide = _index(points)
    blocks: dict[int, list[_Point]] = {}
    for p in points:
        blocks.setdefault(p.block, []).append(p)
    local = {block: _index(items) for block, items in blocks.items()}
    endings: dict[tuple[str, int | None], list[_Point]] = {}
    for p in points:
        if p.metric == "ending_cash":
            endings.setdefault((p.period.kind, p.period.order), []).append(p)
    for target in points:
        near = local[target.block]
        for rule in _IDENTITIES:
            if rule.target != target.metric:
                continue
            terms = list(rule.terms)
            # Effective gross income is the NOI top line when a statement has it.
            if rule.target == "noi" and _find(
                near, wide, "effective_gross_income", target.period
            ):
                terms[0] = (1, "effective_gross_income")
            code = f"identity_{rule.target}"
            found = [(s, _find(near, wide, m, target.period)) for s, m in terms]
            if any(f is None for _, f in found):
                continue
            found += [
                (s, f)
                for s, m in rule.optional
                if (f := _find(near, wide, m, target.period))
            ]
            picked = [(s, _pick(f)) for s, f in found if f]
            usable = [(s, p) for s, p in picked if p]
            if len(usable) != len(picked):
                detail = "operand rows repeat with different values or units"
                checks.append(_check(target.id, code, "review", detail))
                continue
            strict = rule.strict and not (
                rule.target == "noi"
                and _find(near, wide, "cost_of_goods_sold", target.period)
            )
            checks.append(_compare(target, usable, code, strict))
        order = target.period.order
        if target.metric == "beginning_cash" and order is not None:
            earlier = endings.get((target.period.kind, order - 1))
            prior = _pick(earlier) if earlier else None
            if prior:
                # Actual, budget and estimate columns may meet here.
                strict = prior.period.tag == target.period.tag
                checks.append(
                    _compare(target, [(1, prior)], "cash_rollforward", strict)
                )
    return checks


def analyze_metrics(result: Compilation, calculated: dict) -> dict:
    """Return recognized metrics with evidence, and checks, as JSON-safe data."""
    everything: list[_Point] = []
    checks: list[dict[str, str]] = []
    metrics: list[dict[str, str | None]] = []
    for sheet in result.raw.sheets:
        points, found = _extract(sheet, calculated)
        checks += found
        checks += _identity_checks(points)
        everything += points
        first: dict[str, _Point] = {}
        for p in points:
            cell = sheet.cells[p.cell]
            label = f"{p.metric} {p.period.name}"
            if cell.formula is not None:
                if p.value is None:
                    detail = f"{label}: {p.detail}"
                    checks.append(_check(p.id, "formula_unverified", "review", detail))
                elif (calculated.get(p.id) or {}).get("mismatch"):
                    detail = f"{label}: computed value differs from the cache"
                    checks.append(_check(p.id, "cache_mismatch", "review", detail))
            base = first.setdefault(p.metric, p)
            if (base.currency, base.scale, base.percent) != (
                p.currency,
                p.scale,
                p.percent,
            ):
                detail = f"{label} is {p.unit}; {base.id} is {base.unit}"
                checks.append(_check(p.id, "inconsistent_units", "review", detail))
    seen: dict[tuple[str, _Period, str], _Point] = {}
    for p in everything:
        metrics.append(
            {
                "cell": p.id,
                "metric": p.metric,
                "period": p.period.name,
                "value": None if p.value is None else str(p.value),
                "unit": p.unit,
                "detail": p.detail,
            }
        )
        if p.value is None:
            continue
        base = seen.setdefault((p.metric, p.period, p.unit), p)
        if base.value is not None and abs(base.value - p.value) > _TOLERANCE:
            code = (
                "duplicate_metric" if base.sheet == p.sheet else "cross_sheet_mismatch"
            )
            detail = (
                f"{p.metric} {p.period.name}: {p.value} here, {base.value} at {base.id}"
            )
            checks.append(_check(p.id, code, "review", detail))
    return {"metrics": metrics, "checks": checks}

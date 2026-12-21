"""Conservative local pattern and financial input heuristics for the static graph."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections import Counter
from datetime import date, time, timedelta
from decimal import Decimal
from typing import TypedDict

from .model import Cell, Compilation, Formula, Position, Sheet, address


class Anomaly(TypedDict):
    cell: str
    code: str
    detail: str
    confidence: str


class Assumption(TypedDict):
    cell: str
    value: str
    role: str
    confidence: str
    detail: str


_REVIEW_RADIUS = 4
_RANGE_LIMITS = {"range_scan_limit", "range_edge_limit"}
_EDGE_LABEL = re.compile(
    r"\b(?:sub\s*total|total|variance|vs\.?|opening|closing|beginning|ending|"
    r"balance forward|actuals?|budget|forecast|ytd|ltm|ttm)\b",
    re.I,
)


def _pattern(
    index: dict[Position, tuple[str, Cell]],
    cell: Cell,
    actual: str | None,
    usable: dict[str, str],
    dr: int,
    dc: int,
) -> tuple[bool, int, str] | None:
    peers: list[list[tuple[str, str]]] = [[], []]
    for direction, side in zip((-1, 1), peers, strict=True):
        for offset in range(1, _REVIEW_RADIUS + 1):
            row = cell.row + dr * direction * offset
            col = cell.column + dc * direction * offset
            entry = index.get((row, col))
            if entry is None or (fingerprint := usable.get(entry[0])) is None:
                break
            side.append((entry[0], fingerprint))
    if len(peers[0]) + len(peers[1]) < 3:
        return None
    counts = Counter(f for side in peers for _, f in side)
    expected, count = counts.most_common(1)[0]
    if actual == expected or count < 3 or count * 4 < counts.total() * 3:
        return None
    adjacent = [bool(side and side[0][1] == expected) for side in peers]
    if not any(adjacent):
        return None
    bilateral = all(any(f == expected for _, f in side) for side in peers)
    if not bilateral:
        # A recognizable period/summary boundary is weak evidence for an override.
        for offset in range(1, _REVIEW_RADIUS + 1):
            entry = index.get((cell.row - dc * offset, cell.column - dr * offset))
            if entry and isinstance(entry[1].value, str):
                if _EDGE_LABEL.search(entry[1].value[:160]):
                    return None
                break
            if entry and entry[1].occupied:
                break
    sources = [key for key, f in reversed(peers[0]) if f == expected]
    sources.extend(key for key, f in peers[1] if f == expected)
    axis = "row" if dc else "column"
    evidence = f"{count} of {counts.total()} neighboring {axis} formulas share a relative pattern"
    return bilateral, count, f"{evidence} ({', '.join(sources)})."


def find_anomalies(
    result: Compilation,
    fingerprints: dict[str, str],
    partial: dict[str, list[str]],
    generated: dict[str, set[str] | None],
) -> list[Anomaly]:
    usable = {
        key: digest
        for key, digest in fingerprints.items()
        if _RANGE_LIMITS.issuperset(partial.get(key, ()))
    }
    findings: list[Anomaly] = []
    if not usable:
        return findings
    for sheet in result.raw.sheets:
        index = {
            (cell.row, cell.column): (f"{sheet.name}!{addr}", cell)
            for addr, cell in sheet.cells.items()
            if cell.occupied
        }
        cached = generated.get(sheet.name, ())
        for key, cell in index.values():
            if cell.formula is not None:
                if key not in usable:
                    continue
                code = "formula_pattern_outlier"
            elif (
                cached is not None
                and key not in cached
                and isinstance(cell.value, (Decimal, bool, date, time, timedelta))
            ):
                code = "hardcoded_replacement"
            else:
                continue
            patterns = [
                pattern
                for dr, dc in ((0, 1), (1, 0))
                if (pattern := _pattern(index, cell, usable.get(key), usable, dr, dc))
                is not None
            ]
            if patterns:
                bilateral, _, detail = max(patterns, key=lambda p: (p[0], p[1]))
                findings.append(
                    {
                        "cell": key,
                        "code": code,
                        "detail": detail,
                        "confidence": "medium" if bilateral else "low",
                    }
                )
    return sorted(findings, key=lambda finding: finding["cell"])


_LABEL_ROLES = {
    "discount_rate": r"discount rate|hurdle rate|wacc|weighted average cost of capital",
    "interest_rate": r"interest rate|annual rate|nominal rate|effective rate|apr|apy",
    "growth_rate": r"growth rate|revenue growth|sales growth|terminal growth",
    "inflation_rate": r"inflation( rate)?|cpi assumption",
    "tax_rate": r"tax rate|effective tax|corporate tax rate",
    "exchange_rate": r"fx rate|exchange rate",
    "margin": r"gross margin|operating margin|ebitda margin|profit margin",
    "principal": r"principal|loan amount|loan balance|initial investment",
    "periods": r"months|number of periods|nper|loan term|term (in )?(months|years)",
    "asset_cost": r"asset cost|purchase price|acquisition cost|initial cost",
    "salvage_value": r"salvage( value)?|residual value|scrap value",
    "useful_life": r"useful life|asset life|lifespan",
    "unit_price": r"unit price|price per unit|average selling price",
    "capital_expenditure": r"capex assumption|capital expenditure assumption",
    "payment": r"monthly payment|annual payment|periodic payment",
    "rate": r"rate assumption|annualized rate",
    "present_value": r"present value",
    "future_value": r"future value",
}
_LABEL_PATTERNS = {
    role: re.compile(rf"\b(?:{pattern})\b") for role, pattern in _LABEL_ROLES.items()
}
_INPUT_SHEET = re.compile(r"\b(?:inputs?|assumptions?|drivers?|parameters?)\b")
_ARG_ROLES = {
    "rate": "rate",
    "finance_rate": "finance_rate",
    "reinvest_rate": "reinvestment_rate",
    "nominal_rate": "interest_rate",
    "effect_rate": "interest_rate",
    "nper": "periods",
    "pmt": "payment",
    "pv": "present_value",
    "fv": "future_value",
    "principal": "principal",
    "cost": "asset_cost",
    "salvage": "salvage_value",
    "life": "useful_life",
    "guess": "guess_rate",
}
_SIMPLE_PREFIX = re.compile(r"\s*[+-]?\s*")
_SCALE = re.compile(r"\s*[*/]\s*(?:[0-9]+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?\s*")


def _financial_evidence(formula: Formula) -> list[tuple[str, str, str, bool]]:
    """Find scalar references occupying an argument or a simple unit conversion."""
    if not formula.financial_calls or not formula.references:
        return []
    expr = formula.expression
    refs = tuple((formula.tokens[ref.token_index], ref) for ref in formula.references)
    starts = [token.start for token, _ in refs]
    source = f"{formula.source.sheet}!{formula.source.cell}"
    records = []
    for call in formula.financial_calls:
        for arg in call.arguments:
            role = _ARG_ROLES.get(arg.role)
            if role is None:
                continue
            idx = bisect_left(starts, arg.start)
            if idx == len(refs) or starts[idx] >= arg.end:
                continue
            if idx + 1 < len(refs) and starts[idx + 1] < arg.end:
                continue
            token, ref = refs[idx]
            if ref.first != ref.last or token.end > arg.end:
                continue
            prefix, suffix = expr[arg.start : token.start], expr[token.end : arg.end]
            if not _SIMPLE_PREFIX.fullmatch(prefix):
                continue
            scaled = bool(suffix.strip())
            if scaled and not _SCALE.fullmatch(suffix):
                continue
            if call.name in {"NPV", "XNPV"} and arg.role == "rate":
                role = "discount_rate"
            detail = f"{source} uses it in {call.name} {arg.role}"
            if scaled:
                detail += " with literal scaling"
            records.append((f"{ref.sheet}!{ref.first}", role, detail, scaled))
    return records


def _labels(sheet: Sheet, cell: Cell) -> list[tuple[str, str]]:
    labels = []
    # In a row of model inputs, the label may precede a few numeric periods.
    for dr, dc in ((0, 1), (1, 0)):
        for offset in range(1, _REVIEW_RADIUS + 1):
            row, col = cell.row - dr * offset, cell.column - dc * offset
            if row < 1 or col < 1:
                break
            addr = address(row, col)
            previous = sheet.cells.get(addr)
            if previous is None or not previous.occupied:
                break
            if previous.formula is None and previous.storage != "e":
                if isinstance(previous.value, str):
                    label = previous.value[:160].strip()
                    words = re.sub(r"[^\w]+", " ", label.lower().replace("_", " "))
                    for role, pattern in _LABEL_PATTERNS.items():
                        if pattern.search(words):
                            labels.append(
                                (
                                    role,
                                    f"label {label!r} at {sheet.name}!{addr}",
                                )
                            )
                elif dc and isinstance(previous.value, Decimal):
                    continue
            break
    return labels


_ROLE_REFINEMENTS = {
    "rate": {"discount_rate", "finance_rate", "interest_rate", "reinvestment_rate"},
    "present_value": {"principal"},
}


def _summarize_roles(roles: set[str]) -> set[str]:
    return {
        role
        for role in roles
        if not roles.intersection(_ROLE_REFINEMENTS.get(role, ()))
    }


def find_assumptions(
    result: Compilation,
    dependents: dict[str, list[str]],
    partial: dict[str, list[str]],
    generated: dict[str, set[str] | None],
) -> list[Assumption]:
    # Keep representative evidence per input and role regardless of fan-out.
    evidence: dict[str, dict[str, tuple[str, bool]]] = {}
    for formula in result.formulas:
        source = f"{formula.source.sheet}!{formula.source.cell}"
        incomplete = not _RANGE_LIMITS.issuperset(partial.get(source, ()))
        for target, role, detail, scaled in _financial_evidence(formula):
            weak = scaled or incomplete
            uses = evidence.setdefault(target, {})
            if role not in uses or (uses[role][1] and not weak):
                uses[role] = (detail, weak)

    findings: list[Assumption] = []
    for sheet in result.raw.sheets:
        cached = generated.get(sheet.name, ())
        if cached is None:
            continue
        is_input_sheet = bool(_INPUT_SHEET.search(sheet.name.lower().replace("_", " ")))
        for addr, cell in sheet.cells.items():
            if cell.formula is not None or not isinstance(cell.value, Decimal):
                continue
            key = f"{sheet.name}!{addr}"
            if key in cached:
                continue
            users = dependents.get(key, [])
            financial = evidence.get(key, {})
            if not financial and not users and not is_input_sheet:
                continue
            labels = _labels(sheet, cell)
            label_roles = {role for role, _ in labels}
            roles = _summarize_roles(set(financial) | label_roles)
            if not roles:
                continue
            if len(roles) > 1:
                if not financial:
                    continue
                role, confidence = "ambiguous", "low"
            else:
                (role,) = roles
                strong_usage = any(not weak for _, weak in financial.values())
                confidence = (
                    "high"
                    if role in label_roles and strong_usage
                    else "medium"
                    if strong_usage or (labels and users and not financial)
                    else "low"
                )
            details = [
                f"{detail} [{r}]" for r, (detail, _) in sorted(financial.items())
            ]
            details.extend(detail for _, detail in dict.fromkeys(labels))
            if role == "ambiguous":
                details.append("competing roles: " + ", ".join(sorted(roles)))
            elif not financial and users:
                details.append("referenced by " + ", ".join(users[:3]))
            elif not financial:
                details.append("input-oriented worksheet name")
            findings.append(
                {
                    "cell": key,
                    "value": str(cell.value),
                    "role": role,
                    "confidence": confidence,
                    "detail": ". ".join(details) + ".",
                }
            )
    return sorted(findings, key=lambda finding: finding["cell"])

"""Lossless formula tokens and static worksheet references. Never evaluate formulas."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from openpyxl.formula.tokenizer import Token, Tokenizer, TokenizerError
from openpyxl.formula.translate import Translator, TranslatorError
from openpyxl.utils import coordinate_to_tuple

from .ingest import Limits, bounds
from .model import (
    Argument,
    Book,
    Cell,
    FinancialCall,
    Finding,
    Formula,
    FormulaReference,
    FormulaToken,
    Ref,
    address,
)

# Positional roles in Excel's stored (English) formula syntax. Optional arguments
# remain absent unless the formula explicitly supplies an empty slot.
_ROLES = {
    "NPV": "rate value1",
    "XNPV": "rate values dates",
    "IRR": "values guess",
    "XIRR": "values dates guess",
    "MIRR": "values finance_rate reinvest_rate",
    "PMT": "rate nper pv fv type",
    "IPMT": "rate per nper pv fv type",
    "PPMT": "rate per nper pv fv type",
    "PV": "rate nper pmt fv type",
    "FV": "rate nper pmt pv type",
    "RATE": "nper pmt pv fv type guess",
    "NPER": "rate pmt pv fv type",
    "CUMIPMT": "rate nper pv start_period end_period type",
    "CUMPRINC": "rate nper pv start_period end_period type",
    "EFFECT": "nominal_rate npery",
    "NOMINAL": "effect_rate npery",
    "FVSCHEDULE": "principal schedule",
    "SLN": "cost salvage life",
    "SYD": "cost salvage life per",
    "DB": "cost salvage life period month",
    "DDB": "cost salvage life period factor",
}
_CELL = r"\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}"
_AREA = re.compile(
    rf"{_CELL}(?::{_CELL})?|\$?[A-Za-z]{{1,3}}:\$?[A-Za-z]{{1,3}}|\$?[1-9][0-9]{{0,6}}:\$?[1-9][0-9]{{0,6}}"
)


_Names = dict[tuple[str | None, str], FormulaReference | None]


def _names(book: Book, sheets: dict[str, str]) -> _Names:
    # Relative names are sensitive to the active cell. Only resolve a single
    # absolute, sheet-qualified address or rectangle. A local name shadows a global.
    names: _Names = {}
    for item in book.defined_names:
        key = (item.scope, item.name.casefold())
        text = item.expression
        area = text.rpartition("!")[2]
        if (
            key in names
            or len(text) > 600
            or "!" not in text
            or not re.fullmatch(
                r"\$[a-zA-Z]{1,3}\$[0-9]+(?::\$[a-zA-Z]{1,3}\$[0-9]+)?", area
            )
        ):
            names[key] = None
            continue
        result = _reference(text, "", sheets, 0)
        names[key] = result if isinstance(result, FormulaReference) else None
    return names


def _reference(
    text: str, current: str, sheets: dict[str, str], index: int
) -> FormulaReference | str:
    qualifier, bang, area = text.rpartition("!")
    sheet = current
    if bang:
        if qualifier.startswith("'") and qualifier.endswith("'"):
            qualifier = qualifier[1:-1].replace("''", "'")
        if "[" in qualifier:
            return "external_workbook"
        if ":" in qualifier:
            return "multi_sheet_reference"
        if qualifier.casefold() not in sheets:
            return "unknown_sheet"
        sheet = sheets[qualifier.casefold()]
    if "[" in area:
        return "structured_reference"
    if not _AREA.fullmatch(area):
        return "name_or_expression"
    # Keep whole columns and rows as rectangles, including empty positions.
    left, top, right, bottom = _bounds_expanded(area)
    if max(left, right) > 16384 or max(top, bottom) > 1048576:
        return "outside_grid_or_name"
    return FormulaReference(
        index,
        sheet,
        address(min(top, bottom), min(left, right)),
        address(max(top, bottom), max(left, right)),
    )


def _bounds_expanded(area: str) -> tuple[int, int, int, int]:
    first, colon, last = area.upper().replace("$", "").partition(":")
    if colon and first.isalpha():
        return bounds(f"{first}1:{last}1048576")
    if colon and first.isdigit():
        return bounds(f"A{first}:XFD{last}")
    return bounds(area)


@dataclass
class _Call:
    name: str
    start: int
    argument_start: int
    arguments: list[Argument]

    def finish_argument(self, end: int) -> None:
        roles = _ROLES[self.name].split()
        i = len(self.arguments)
        if i < len(roles):
            role = roles[i]
        elif self.name == "NPV":
            role = f"value{i}"
        else:
            role = f"argument{i + 1}"
        self.arguments.append(Argument(role, self.argument_start, end))
        self.argument_start = end + 1


def _analyze(
    source: Ref,
    expression: str,
    sheets: dict[str, str],
    names: _Names,
    origin: Ref | None,
    remaining: int,
) -> Formula:
    # Tokenizer scans the remaining expression at every square bracket.
    # Bound that work on structured-reference-heavy and malformed input.
    if expression.count("[") > 128:
        return Formula(source, limitations=("token_limit",))
    lexer = Tokenizer(expression)
    if lexer.token_stack or not expression[1:].strip():
        raise TokenizerError("Incomplete expression")
    if len(lexer.items) + 1 > remaining:
        return Formula(source, limitations=("token_limit",))
    tokens = [FormulaToken("equals", "=", 0, 1)]
    refs = []
    calls = []
    limitations = []
    stack: list[_Call | None] = []
    # Local bindings may shadow names in the workbook.
    if any(
        t.type == Token.FUNC
        and str(t.value).upper().split(".")[-1] in ("LET(", "LAMBDA(")
        for t in lexer.items
    ):
        names = {}
    pos = 1
    for item in lexer.items:
        value = str(item.value)
        kind = (item.subtype if item.type == Token.OPERAND else item.type).lower()
        if item.type == Token.WSPACE:
            # openpyxl reduces an entire run of spaces/newlines to one character.
            end = pos
            while end < len(expression) and expression[end] in " \n":
                end += 1
            value = expression[pos:end]
            kind = "whitespace"
        if not expression.startswith(value, pos):
            raise TokenizerError("Token position mismatch")
        end = pos + len(value)
        if item.subtype in (Token.OPEN, Token.CLOSE):
            kind = (item.type + "_" + item.subtype).lower()
        if item.subtype == Token.OPEN:
            call = None
            if item.type == Token.FUNC:
                kind = "function"
                # openpyxl can combine a static endpoint and a range-returning
                # call into a single opener, as in B2:INDEX(...).
                if ":" in value:
                    prefix, _, tail = value.rpartition(":")
                    limitations.append("dynamic_reference")
                    endpoint = _reference(prefix, source.sheet, sheets, len(tokens))
                    if isinstance(endpoint, FormulaReference) and re.fullmatch(
                        r"[A-Za-z_][A-Za-z0-9_.]*\(", tail
                    ):
                        refs.append(endpoint)
                        split = pos + len(prefix)
                        tokens.append(FormulaToken("cell", prefix, pos, split))
                        tokens.append(
                            FormulaToken("range_operator", ":", split, split + 1)
                        )
                        pos = split + 1
                        value = tail
                name = value[:-1].upper().removeprefix("_XLFN.")
                if not re.fullmatch(r"[A-Z_][A-Z0-9_.]*", name):
                    limitations.append("unresolved_function")
                if name in _ROLES:
                    kind = "financial_function"
                    call = _Call(name, pos, end, [])
                if name in {"INDIRECT", "OFFSET"}:
                    limitations.append("dynamic_reference")
            stack.append(call)
        elif item.subtype == Token.CLOSE:
            call = stack.pop()
            if call:
                call.finish_argument(pos)
                calls.append(
                    FinancialCall(call.name, call.start, end, tuple(call.arguments))
                )
        elif item.type == Token.SEP:
            kind = "separator"
            if stack and stack[-1] is not None:
                stack[-1].finish_argument(pos)
        elif item.subtype == Token.RANGE:
            ref = _reference(value, source.sheet, sheets, len(tokens))
            key = value.casefold()
            target = names.get((source.sheet, key), names.get((None, key)))
            if isinstance(ref, str) and target is not None:
                kind = "defined_name"
                refs.append(replace(target, token_index=len(tokens)))
            elif isinstance(ref, str):
                kind = ref
                limitations.append(ref)
            else:
                refs.append(ref)
                kind = "range" if ":" in value.rsplit("!", 1)[-1] else "cell"
        elif item.subtype == Token.ERROR and value == "#REF!":
            limitations.append("broken_reference")
        tokens.append(FormulaToken(kind, value, pos, end))
        pos = end
    if len(tokens) > remaining:
        return Formula(source, limitations=("token_limit",))
    if pos != len(expression):
        raise TokenizerError("Incomplete token stream")
    return Formula(
        source,
        tuple(tokens),
        tuple(refs),
        tuple(sorted(calls, key=lambda c: c.start)),
        tuple(dict.fromkeys(limitations)),
        origin,
    )


def _shared(source: Ref, anchor: tuple[str, Cell]) -> tuple[str, Ref]:
    addr, cell = anchor
    if (cell.formula or "").count("[") > 128:
        raise TranslatorError("Too many brackets")
    area = cell.formula_attributes.get("ref", "")
    if len(area) > 32 or not _AREA.fullmatch(area):
        raise TranslatorError("Invalid shared range")
    left, top, right, bottom = bounds(area)
    for a in (addr, source.cell):
        row, col = coordinate_to_tuple(a)
        if not (top <= row <= bottom and left <= col <= right):
            raise TranslatorError("Outside shared range")
    return Translator(cell.formula, origin=addr).translate_formula(source.cell), Ref(
        source.sheet, addr
    )


def analyze_formulas(
    book: Book, issues: list[Finding], limits: Limits
) -> tuple[Formula, ...]:
    """Analyze every formula, including hidden sheets and cells outside tables."""
    sheets = {s.name.casefold(): s.name for s in book.sheets}
    names = _names(book, sheets)
    results = []
    remaining = limits.formula_tokens
    characters = limits.expanded_bytes
    for sheet in book.sheets:
        anchors: dict[str, tuple[str, Cell] | None] = {}
        for addr, cell in sheet.cells.items():
            attrs = cell.formula_attributes
            if (
                attrs.get("t") == "shared"
                and "si" in attrs
                and cell.formula
                and cell.formula != "="
            ):
                key = attrs["si"]
                anchors[key] = (addr, cell) if key not in anchors else None
        for addr, cell in sheet.cells.items():
            if cell.formula is None:
                continue
            source = Ref(sheet.name, addr)
            expression = cell.formula
            origin = None
            attrs = cell.formula_attributes
            try:
                anchor = (
                    anchors.get(attrs.get("si", ""))
                    if expression == "=" and attrs.get("t") == "shared"
                    else None
                )
                size = len(anchor[1].formula or "") if anchor else len(expression)
                characters -= size
                if remaining < 2 or characters < 0 or size > 8193:
                    info = Formula(source, limitations=("token_limit",))
                elif expression == "=" and not anchor:
                    info = Formula(source, limitations=("missing_formula_body",))
                else:
                    if anchor:
                        expression, origin = _shared(source, anchor)
                    info = _analyze(
                        source, expression, sheets, names, origin, remaining
                    )
            except (TokenizerError, TranslatorError, IndexError, ValueError):
                info = Formula(source, limitations=("unsupported_formula",))
            remaining -= len(info.tokens)
            results.append(info)
            if info.limitations:
                issues.append(
                    Finding(
                        "formula_trace_partial",
                        ", ".join(info.limitations),
                        f"{source.sheet}!{addr}",
                    )
                )
    return tuple(results)

"""Restricted decimal evaluation of parsed formulas. Never executes workbook code.

Values computed here are evidence for review, not a replacement for Excel. Anything
outside the implemented subset is reported as ``unsupported`` instead of guessed.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import (
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from functools import partial
from typing import Any, TypeAlias

from openpyxl.utils import coordinate_to_tuple

from . import calc_finance as finance
from .calc_ast import Node, ParseError, parse
from .calc_finance import ONE, ZERO, ExcelError, Unsupported
from .generated import Footprint
from .ingest import InputError
from .model import Cell, Compilation, Formula, Ref, address

MAX_SCENARIOS = 100
MAX_INPUTS = 1000
BASE_WORK = 5_000_000
SCENARIO_WORK = 10_000_000  # Shared by all scenarios in one call.
_LARGEST = Decimal("1.7976931348623157E+308")
_SMALLEST = Decimal("2.2250738585072014E-308")
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d{1,4})?", re.ASCII)
_DISPLAY = Context(prec=15, rounding=ROUND_HALF_EVEN)


def _context() -> Context:
    return Context(
        prec=50,
        rounding=ROUND_HALF_EVEN,
        Emin=-9999,
        Emax=9999,
        traps=[DivisionByZero, InvalidOperation, Overflow],
    )


@dataclass(frozen=True)
class _Error:
    code: str


@dataclass(frozen=True)
class _Area:
    sheet: str
    top: int
    left: int
    bottom: int
    right: int

    @property
    def single(self) -> bool:
        return self.top == self.bottom and self.left == self.right


@dataclass(frozen=True)
class _Array:
    rows: tuple[tuple[_Scalar, ...], ...]


@dataclass(frozen=True)
class _Missing:
    """An explicitly empty argument, which Excel treats as zero or an empty string."""


_Scalar: TypeAlias = Decimal | str | bool | _Error | None
_Value: TypeAlias = _Scalar | _Area | _Array | _Missing


class _Need(Exception):
    """Evaluation must wait for other formula cells."""

    def __init__(self, refs: list[Ref]) -> None:
        self.refs = refs


class _Blocked(Exception):
    """A required value has no trustworthy result. IFERROR must not hide this."""

    def __init__(self, status: str) -> None:
        self.status = status


@dataclass(frozen=True)
class _Outcome:
    status: str
    value: _Scalar = None
    iterative: bool = False
    cancellation: Decimal = ZERO


def _snap(value: Decimal) -> Decimal:
    """Excel compares and rounds numbers at 15 significant digits."""
    return _DISPLAY.plus(value)


def _text(value: _Scalar) -> str | None:
    """Canonical text for output. Not Excel number formatting."""
    if value is None:
        return None
    if isinstance(value, _Error):
        return value.code
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, str):
        return value
    value = _snap(value)
    if value == 0:
        return "0"
    if -7 <= value.adjusted() <= 20:
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    return str(value.normalize(_DISPLAY))


def _source_value(cell: Cell | None) -> _Scalar:
    if cell is None or cell.value is None:
        return None
    if cell.storage == "e":
        return _Error(str(cell.value).upper())
    if cell.storage == "n" and cell.lexical is not None:
        # Dates and durations keep their exact serial here.
        return Decimal(cell.lexical)
    if isinstance(cell.value, (bool, str)):
        return cell.value
    raise Unsupported("iso_date")


def _number(value: _Scalar) -> Decimal:
    if isinstance(value, _Error):
        raise ExcelError(value.code)
    if value is None:
        return ZERO
    if isinstance(value, bool):
        return ONE if value else ZERO
    if isinstance(value, Decimal):
        return value
    text = value.strip(" ")
    if len(text) <= 64 and _NUMBER.fullmatch(text):
        return +Decimal(text)
    if any(c.isdigit() for c in text):
        # Excel may read this as a date, percentage, currency or grouped number.
        raise Unsupported("locale_text_number")
    raise ExcelError("#VALUE!")


def _logical(value: _Scalar) -> bool:
    if isinstance(value, str):
        if value.upper() in ("TRUE", "FALSE"):
            return value.upper() == "TRUE"
        raise ExcelError("#VALUE!")
    return _number(value) != 0


def _concat(value: _Scalar) -> str:
    if isinstance(value, _Error):
        raise ExcelError(value.code)
    if isinstance(value, Decimal) and value:
        if not -4 <= value.adjusted() <= 14:
            raise Unsupported("number_to_text")
    return _text(value) or ""


def _compare(op: str, left: _Scalar, right: _Scalar) -> bool:
    for side in (left, right):
        if isinstance(side, _Error):
            raise ExcelError(side.code)

    def blank(other: _Scalar) -> _Scalar:
        if isinstance(other, bool):
            return False
        return "" if isinstance(other, str) else ZERO

    left = blank(right) if left is None else left
    right = blank(left) if right is None else right

    def rank(value: _Scalar) -> int:
        return 2 if isinstance(value, bool) else 1 if isinstance(value, str) else 0

    order = rank(left) - rank(right)
    if order == 0:
        if isinstance(left, str) and isinstance(right, str):
            order = int(left.lower() != right.lower())
            if order and op not in ("=", "<>"):
                raise Unsupported("text_collation")
        elif isinstance(left, bool) and isinstance(right, bool):
            order = int(left) - int(right)
        else:
            a, b = _snap(_number(left)), _snap(_number(right))
            order = (a > b) - (a < b)
    return {
        "=": order == 0,
        "<>": order != 0,
        "<": order < 0,
        "<=": order <= 0,
        ">": order > 0,
        ">=": order >= 0,
    }[op]


def _power(base: Decimal, exponent: Decimal) -> Decimal:
    if base == 0:
        if exponent == 0:
            raise ExcelError("#NUM!")
        if exponent < 0:
            raise ExcelError("#DIV/0!")
    if base < 0 and exponent != int(exponent):
        raise Unsupported("fractional_power_of_negative")
    return base**exponent


def _arithmetic(op: str, a: Decimal, b: Decimal) -> Decimal:
    if op in "+-":
        total = a + b if op == "+" else a - b
        # Excel also collapses residue left by nearly equal binary doubles.
        return ZERO if abs(total) < max(abs(a), abs(b)) * Decimal("1e-15") else total
    if op == "*":
        return a * b
    if op == "/":
        if b == 0:
            raise ExcelError("#DIV/0!")
        return a / b
    return _power(a, b)


def _round(value: Decimal, digits: Decimal, mode: str) -> Decimal:
    value, places = _snap(value), int(digits)
    if value == 0 or places >= 15 - value.adjusted():
        return value
    if places < -308:
        places = -309
    return value.quantize(Decimal(1).scaleb(-places), rounding=mode)


def _mod(a: Decimal, b: Decimal) -> Decimal:
    if b == 0:
        raise ExcelError("#DIV/0!")
    if abs(a / b) >= Decimal("1e12"):
        raise Unsupported("mod_quotient")
    whole = _snap(a / b).to_integral_value(rounding=ROUND_FLOOR)
    return _arithmetic("-", a, b * whole)


def _log(value: Decimal, base: Decimal) -> Decimal:
    if value <= 0 or base <= 0:
        raise ExcelError("#NUM!")
    if base == 1:
        raise ExcelError("#DIV/0!")
    return value.log10() if base == 10 else value.ln() / base.ln()


def _sqrt(value: Decimal) -> Decimal:
    if value < 0:
        raise ExcelError("#NUM!")
    return value.sqrt()


def _sln(cost: Decimal, salvage: Decimal, life: Decimal) -> Decimal:
    if life == 0:
        raise ExcelError("#DIV/0!")
    return (cost - salvage) / life


# Functions whose arguments are all single numbers: minimum, maximum, implementation.
_NUMERIC: dict[str, tuple[int, int, Callable[..., Decimal]]] = {
    "ABS": (1, 1, abs),
    "SIGN": (1, 1, lambda x: Decimal((x > 0) - (x < 0))),
    "SQRT": (1, 1, _sqrt),
    "EXP": (1, 1, lambda x: x.exp()),
    "LN": (1, 1, lambda x: _log(x, Decimal(1).exp())),
    "LOG": (1, 2, lambda x, base=Decimal(10): _log(x, base)),
    "LOG10": (1, 1, lambda x: _log(x, Decimal(10))),
    "POWER": (2, 2, _power),
    "INT": (1, 1, lambda x: _snap(x).to_integral_value(rounding=ROUND_FLOOR)),
    "TRUNC": (1, 2, lambda x, digits=ZERO: _round(x, digits, ROUND_DOWN)),
    "ROUND": (2, 2, lambda x, digits: _round(x, digits, ROUND_HALF_UP)),
    "ROUNDUP": (2, 2, lambda x, digits: _round(x, digits, ROUND_UP)),
    "ROUNDDOWN": (2, 2, lambda x, digits: _round(x, digits, ROUND_DOWN)),
    "MOD": (2, 2, _mod),
    "PMT": (3, 5, finance.pmt),
    "PV": (3, 5, finance.pv),
    "FV": (3, 5, finance.fv),
    "NPER": (3, 5, finance.nper),
    "IPMT": (4, 6, finance.ipmt),
    "PPMT": (
        4,
        6,
        lambda rate, per, nper, *rest: (
            -finance.ipmt(rate, per, nper, *rest) + finance.pmt(rate, nper, *rest)
        ),
    ),
    "CUMIPMT": (6, 6, partial(finance.cumulative, False)),
    "CUMPRINC": (6, 6, partial(finance.cumulative, True)),
    "EFFECT": (2, 2, finance.effect),
    "NOMINAL": (2, 2, finance.nominal),
    "SLN": (3, 3, _sln),
    "SYD": (4, 4, finance.syd),
}
_AGGREGATES = {"SUM", "PRODUCT", "MIN", "MAX", "AVERAGE", "COUNT", "COUNTA"}
# Other functions control evaluation or read ranges: minimum and maximum arguments.
_SPECIAL = {
    "IF": (2, 3),
    "IFERROR": (2, 2),
    "IFNA": (2, 2),
    "CHOOSE": (2, 255),
    "AND": (1, 255),
    "OR": (1, 255),
    "NOT": (1, 1),
    "TRUE": (0, 0),
    "FALSE": (0, 0),
    "NA": (0, 0),
    "ISERROR": (1, 1),
    "ISNUMBER": (1, 1),
    "ISTEXT": (1, 1),
    "ISBLANK": (1, 1),
    "SUMPRODUCT": (1, 255),
    "NPV": (2, 255),
    "XNPV": (3, 3),
    "IRR": (1, 2),
    "XIRR": (2, 3),
    "MIRR": (3, 3),
    "RATE": (3, 6),
    "FVSCHEDULE": (2, 2),
}
SUPPORTED_FUNCTIONS = frozenset({*_NUMERIC, *_AGGREGATES, *_SPECIAL})


class _Budget:
    def __init__(self, units: int) -> None:
        self.left = units

    def charge(self, units: int = 1) -> None:
        if units > self.left:
            raise _Blocked("limit")
        self.left -= units


class _Grid:
    """Source cells plus a sparse index, shared by every run."""

    def __init__(self, result: Compilation) -> None:
        self.sheets = {s.name: s.cells for s in result.raw.sheets}
        self.columns: dict[str, dict[int, list[int]]] = {}
        self.order: dict[str, list[int]] = {}
        for name, cells in self.sheets.items():
            columns: dict[int, list[int]] = {}
            for cell in cells.values():
                if cell.occupied:
                    columns.setdefault(cell.column, []).append(cell.row)
            for rows in columns.values():
                rows.sort()
            self.columns[name] = columns
            self.order[name] = sorted(columns)
        self.trees: dict[Ref, Node | None] = {}
        for formula in result.formulas:
            self.trees[formula.source] = self._tree(formula)
        self.blocked = {
            f.source
            for f in result.formulas
            if self.trees[f.source] is None or self._array(f.source)
        }

        self.footprints = {s.name: Footprint(s) for s in result.raw.sheets}

    def _tree(self, formula: Formula) -> Node | None:
        if not formula.tokens:
            return None
        try:
            return parse(formula, SUPPORTED_FUNCTIONS)
        except ParseError:
            return None

    def _array(self, ref: Ref) -> bool:
        # Array formulas change scalar semantics and may spill into other cells.
        cell = self.sheets[ref.sheet][ref.cell]
        return cell.formula_attributes.get("t") in ("array", "dataTable")

    def occupied(self, area: _Area, budget: _Budget) -> list[tuple[int, int]]:
        order = self.order[area.sheet]
        found: list[tuple[int, int]] = []
        for col in order[
            bisect_left(order, area.left) : bisect_right(order, area.right)
        ]:
            rows = self.columns[area.sheet][col]
            low, high = bisect_left(rows, area.top), bisect_right(rows, area.bottom)
            budget.charge(1 + high - low)
            found += [(row, col) for row in rows[low:high]]
        return sorted(found) if area.left != area.right else found


@dataclass
class _Run:
    """One recalculation with optional replacements for numeric source cells."""

    grid: _Grid
    budget: _Budget
    inputs: dict[Ref, Decimal] = field(default_factory=dict)
    done: dict[Ref, _Outcome] = field(default_factory=dict)
    iterative: bool = False
    cancellation: Decimal = ZERO

    def execute(self) -> dict[Ref, _Outcome]:
        for root in self.grid.trees:
            self._resolve(root)
        return self.done

    def _resolve(self, root: Ref) -> None:
        """Depth-first search on an explicit stack, so long chains cannot overflow."""
        path: list[tuple[Ref, list[Ref]]] = [(root, [root])]
        active: dict[Ref, int] = {}
        while path:
            ref, pending = path[-1]
            while pending and pending[-1] in self.done:
                pending.pop()
            if ref not in active and ref not in self.done:
                active[ref] = len(path) - 1
                pending.clear()
            if ref in self.done:
                active.pop(ref, None)
                path.pop()
                continue
            if pending:
                target = pending[-1]
                if target in active:
                    for member, _ in path[active[target] :]:
                        self.done[member] = _Outcome("cycle")
                else:
                    path.append((target, []))
                continue
            try:
                self.done[ref] = self._evaluate(ref)
            except _Need as need:
                pending.extend(reversed(need.refs))

    def _evaluate(self, ref: Ref) -> _Outcome:
        self.iterative = False
        self.cancellation = ZERO
        tree = self.grid.trees[ref]
        if tree is None or ref in self.grid.blocked:
            return _Outcome("unsupported")
        try:
            value = self._scalar(self._eval(tree))
            if value is None:
                value = ZERO
            if isinstance(value, Decimal):
                if abs(value) > _LARGEST:
                    value = _Error("#NUM!")
                elif abs(value) < _SMALLEST:
                    value = ZERO
            if isinstance(value, str) and len(value) > 32767:
                value = _Error("#VALUE!")
        except ExcelError as error:
            value = _Error(error.code)
        except Unsupported:
            return _Outcome("unsupported")
        except _Blocked as blocked:
            return _Outcome(blocked.status)
        except RecursionError:
            return _Outcome("limit")
        status = "error" if isinstance(value, _Error) else "ok"
        return _Outcome(status, value, self.iterative, self.cancellation)

    def _read(self, area: _Area) -> list[tuple[int, int, _Scalar]]:
        """Read occupied cells in row order, or report every missing dependency."""
        if self.grid.footprints[area.sheet].intersects(
            area.left, area.top, area.right, area.bottom
        ):
            raise _Blocked("unsupported")
        if area.single:
            self.budget.charge()
            positions = [(area.top, area.left)]
        else:
            positions = self.grid.occupied(area, self.budget)
        found: list[tuple[int, int, _Scalar]] = []
        needed = []
        status = None
        cells = self.grid.sheets[area.sheet]
        for row, col in positions:
            ref = Ref(area.sheet, address(row, col))
            if ref in self.grid.trees:
                outcome = self.done.get(ref)
                if outcome is None:
                    needed.append(ref)
                elif outcome.status not in ("ok", "error"):
                    status = status or outcome.status
                else:
                    self.iterative |= outcome.iterative
                    found.append((row, col, outcome.value))
            elif ref in self.inputs:
                found.append((row, col, self.inputs[ref]))
            else:
                found.append((row, col, _source_value(cells.get(ref.cell))))
        if needed:
            raise _Need(needed)
        if status:
            raise _Blocked(status)
        return found

    def _scalar(self, value: _Value) -> _Scalar:
        if isinstance(value, _Missing):
            return None
        if isinstance(value, _Area):
            if not value.single:
                raise Unsupported("range_as_scalar")
            return self._read(value)[0][2]
        if isinstance(value, _Array):
            raise Unsupported("array_as_scalar")
        return value

    def _eval(self, node: Node) -> _Value:
        self.budget.charge()
        kind = node["type"]
        if kind == "number":
            return +Decimal(node["value"])
        if kind in ("text", "boolean"):
            return node["value"]
        if kind == "error":
            raise ExcelError(node["value"])
        if kind == "missing":
            return _Missing()
        if kind == "reference":
            top, left = coordinate_to_tuple(node["first"])
            bottom, right = coordinate_to_tuple(node["last"])
            return _Area(node["sheet"], top, left, bottom, right)
        if kind == "array":
            return _Array(tuple(tuple(map(self._constant, r)) for r in node["rows"]))
        if kind == "unsupported":
            raise Unsupported(node["reason"])
        value = self._operate(kind, node)
        if isinstance(value, Decimal) and abs(value) > _LARGEST:
            raise ExcelError("#NUM!")
        return value

    def _operate(self, kind: str, node: Node) -> _Value:
        try:
            if kind == "call":
                return self._call(node["name"], node["args"])
            if kind == "unary":
                value = self._scalar(self._eval(node["operand"]))
                if node["op"] == "+":
                    return value
                number = _number(value)
                return -number if node["op"] == "-" else number / 100
            return self._binary(node)
        except DivisionByZero:
            raise ExcelError("#DIV/0!") from None
        except (Overflow, InvalidOperation):
            raise ExcelError("#NUM!") from None

    def _constant(self, node: Node) -> _Scalar:
        try:
            return self._scalar(self._eval(node))
        except ExcelError as error:
            return _Error(error.code)

    def _binary(self, node: Node) -> _Scalar:
        # Operator chains lean left. Walk that spine without recursion.
        spine = []
        while node["type"] == "binary":
            spine.append(node)
            node = node["left"]
        self.budget.charge(len(spine))
        value = self._scalar(self._eval(node))
        for step in reversed(spine):
            op = step["op"]
            # Evaluate the left operand's errors first, as Excel does.
            if isinstance(value, _Error):
                raise ExcelError(value.code)
            right = self._scalar(self._eval(step["right"]))
            if op == "&":
                value = _concat(value) + _concat(right)
                if len(value) > 32767:
                    raise ExcelError("#VALUE!")
            elif op in ("+", "-", "*", "/", "^"):
                lhs, rhs = _number(value), _number(right)
                value = _arithmetic(op, lhs, rhs)
                # Allow floating-point cancellation noise only at the final sum.
                if step is spine[0] and op in {"+", "-"} and value == 0:
                    self.cancellation = max(abs(lhs), abs(rhs))
                if abs(value) > _LARGEST:
                    raise ExcelError("#NUM!")
            else:
                value = _compare(op, value, right)
        return value

    def _values(self, value: _Value) -> list[tuple[int, int, _Scalar]]:
        """Cells at zero-based offsets. Blank positions in ranges are omitted."""
        if isinstance(value, _Area):
            return [
                (r - value.top, c - value.left, v)
                for r, c, v in self._read(value)
                if v is not None
            ]
        if isinstance(value, _Array):
            return [
                (r, c, v) for r, row in enumerate(value.rows) for c, v in enumerate(row)
            ]
        return [(0, 0, self._scalar(value))]

    def _numbers(self, value: _Value) -> list[Decimal]:
        """Ranges contribute only numbers. Typed-in arguments are converted."""
        if not isinstance(value, (_Area, _Array)):
            return [_number(self._scalar(value))]
        found = []
        for _, _, item in self._values(value):
            if isinstance(item, _Error):
                raise ExcelError(item.code)
            if isinstance(item, Decimal):
                found.append(item)
        return found

    def _strict(self, value: _Value) -> list[Decimal]:
        """Paired series where a skipped cell would silently misalign the data."""
        items = self._values(value)
        rows, cols = _shape(value)
        if len(items) != rows * cols:
            raise Unsupported("blank_in_series")
        for _, _, item in items:
            if isinstance(item, _Error):
                raise ExcelError(item.code)
            if not isinstance(item, Decimal):
                raise Unsupported("non_numeric_series")
        return [_number(item) for _, _, item in items]

    def _call(self, name: str, args: list[Node]) -> _Value:
        if name in _NUMERIC:
            low, high, function = _NUMERIC[name]
            self._arity(args, low, high)
            numbers = [_number(self._scalar(self._eval(a))) for a in args]
            if name in ("CUMIPMT", "CUMPRINC"):
                self.budget.charge(max(0, int(numbers[4] - numbers[3])) * 10)
            return function(*numbers)
        if name in _AGGREGATES:
            self._arity(args, 1, 255)
            return self._aggregate(name, args)
        if name not in _SPECIAL:
            raise Unsupported("function")
        self._arity(args, *_SPECIAL[name])
        if name in ("TRUE", "FALSE"):
            return name == "TRUE"
        if name == "NA":
            raise ExcelError("#N/A")
        if name == "IF":
            if _logical(self._scalar(self._eval(args[0]))):
                return self._branch(args[1])
            return self._branch(args[2]) if len(args) == 3 else False
        if name == "CHOOSE":
            index = int(_number(self._scalar(self._eval(args[0]))))
            if not 1 <= index < len(args):
                raise ExcelError("#VALUE!")
            return self._branch(args[index])
        if name in ("IFERROR", "IFNA"):
            value = self._constant(args[0])
            if isinstance(value, _Error) and (name != "IFNA" or value.code == "#N/A"):
                return self._branch(args[1])
            return value
        if name.startswith("IS"):
            value = self._constant(args[0])
            if name == "ISERROR":
                return isinstance(value, _Error)
            if name == "ISNUMBER":
                return isinstance(value, Decimal)
            return isinstance(value, str) if name == "ISTEXT" else value is None
        if name == "NOT":
            return not _logical(self._scalar(self._eval(args[0])))
        if name in ("AND", "OR"):
            return self._junction(name, args)
        return self._series(name, args)

    def _arity(self, args: list[Node], low: int, high: int) -> None:
        if not low <= len(args) <= high:
            raise Unsupported("argument_count")

    def _branch(self, node: Node) -> _Value:
        value = self._eval(node)
        return ZERO if isinstance(value, _Missing) else value

    def _junction(self, name: str, args: list[Node]) -> bool:
        found = []
        for arg in args:
            value = self._eval(arg)
            direct = not isinstance(value, (_Area, _Array))
            for _, _, item in self._values(value):
                if direct or not isinstance(item, str):
                    found.append(_logical(item))
        if not found:
            raise ExcelError("#VALUE!")
        return all(found) if name == "AND" else any(found)

    def _aggregate(self, name: str, args: list[Node]) -> Decimal:
        if name in ("COUNT", "COUNTA"):
            count = 0
            for arg in args:
                try:
                    value = self._eval(arg)
                except ExcelError as error:
                    value = _Error(error.code)
                direct = not isinstance(value, (_Area, _Array))
                for _, _, item in self._values(value):
                    if name == "COUNTA" or isinstance(item, Decimal):
                        count += 1
                    elif direct and not isinstance(item, _Error):
                        try:
                            _number(item)
                            count += 1
                        except ExcelError:
                            pass
            return Decimal(count)
        numbers = [n for arg in args for n in self._numbers(self._eval(arg))]
        if name == "AVERAGE":
            if not numbers:
                raise ExcelError("#DIV/0!")
            return sum(numbers, ZERO) / len(numbers)
        if not numbers:
            return ZERO
        if name == "SUM":
            return sum(numbers, ZERO)
        if name == "PRODUCT":
            product = ONE
            for number in numbers:
                product *= number
            return product
        return min(numbers) if name == "MIN" else max(numbers)

    def _series(self, name: str, args: list[Node]) -> Decimal:
        values = [self._eval(arg) for arg in args]
        if name == "SUMPRODUCT":
            return self._sumproduct(values)
        if name == "NPV":
            rate = _number(self._scalar(values[0]))
            return finance.npv(rate, [n for v in values[1:] for n in self._numbers(v)])
        if name == "FVSCHEDULE":
            total = _number(self._scalar(values[0]))
            for _, _, item in self._values(values[1]):
                if isinstance(item, (str, bool)):
                    raise ExcelError("#VALUE!")
                total *= 1 + _number(item)
            return total
        if name == "XNPV":
            rate = _number(self._scalar(values[0]))
            return finance.xnpv(rate, *self._dated(values[1], values[2]))
        if name == "MIRR":
            finance_rate, reinvest = (_number(self._scalar(v)) for v in values[1:])
            return finance.mirr(self._numbers(values[0]), finance_rate, reinvest)
        # The unique root is independent of the guess, but errors in it still count.
        self.iterative = True
        guess = {"IRR": 1, "XIRR": 2, "RATE": 5}[name]
        if len(values) > guess:
            _number(self._scalar(values[guess]))
        if name == "IRR":
            flows = self._numbers(values[0])
            self.budget.charge(len(flows) * finance.ROOT_PASSES)
            return finance.irr(flows)
        if name == "XIRR":
            flows, days = self._dated(values[0], values[1])
            self.budget.charge(len(flows) * finance.ROOT_PASSES * 4)
            return finance.xirr(flows, days)
        numbers = [_number(self._scalar(v)) for v in values[:5]]
        self.budget.charge(max(1, int(numbers[0])) * finance.ROOT_PASSES)
        return finance.rate(*numbers)

    def _dated(self, flows: _Value, dates: _Value) -> tuple[list[Decimal], list[int]]:
        amounts, days = self._strict(flows), self._strict(dates)
        if len(amounts) != len(days):
            raise ExcelError("#NUM!")
        if any(not 0 <= d < 2958466 for d in days):
            raise ExcelError("#NUM!")
        return amounts, [int(d) for d in days]

    def _sumproduct(self, values: list[_Value]) -> Decimal:
        if len({_shape(v) for v in values}) != 1:
            raise ExcelError("#VALUE!")
        columns = []
        for value in values:
            column = {}
            for r, c, item in self._values(value):
                if isinstance(item, _Error):
                    raise ExcelError(item.code)
                # Text and logical values count as zero.
                if isinstance(item, Decimal):
                    column[r, c] = item
            columns.append(column)
        total = ZERO
        for key, product in columns[0].items():
            for column in columns[1:]:
                product *= column.get(key, ZERO)
            total += product
        return total


def _shape(value: _Value) -> tuple[int, int]:
    if isinstance(value, _Area):
        return value.bottom - value.top + 1, value.right - value.left + 1
    if isinstance(value, _Array):
        return len(value.rows), len(value.rows[0])
    return 1, 1


def _matches(outcome: _Outcome, cached: _Scalar) -> bool:
    """Compare types exactly and numbers within double or solver precision."""
    value = outcome.value
    if isinstance(value, Decimal) and isinstance(cached, Decimal):
        relative = Decimal("1e-7" if outcome.iterative else "1e-11")
        absolute = Decimal("1e-7" if outcome.iterative else "1e-9")
        size = max(abs(value), abs(cached))
        cancellation = (
            min(absolute, outcome.cancellation * Decimal("1e-14"))
            if value == 0
            else ZERO
        )
        return abs(value - cached) <= max(
            size * relative, min(absolute, size * Decimal("1e-7")), cancellation
        )
    return type(value) is type(cached) and value == cached


def _key(ref: Ref) -> str:
    return f"{ref.sheet}!{ref.cell}"


def _validated_number(text: str) -> Decimal:
    if not isinstance(text, str) or len(text) > 64 or not _NUMBER.fullmatch(text):
        raise InputError("Expected a finite decimal string")
    number = Decimal(text)
    if number and not _SMALLEST <= number.copy_abs() <= _LARGEST:
        raise InputError("Scenario number outside supported range")
    return number if number else ZERO


def _inputs(grid: _Grid, values: dict[str, str]) -> dict[Ref, Decimal]:
    """Validate replacements strictly. A typo must not look like a zero impact."""
    if len(values) > MAX_INPUTS:
        raise InputError("Too many scenario inputs")
    parsed = {}
    for key, text in values.items():
        name, _, cell_name = key.rpartition("!")
        cell = grid.sheets.get(name, {}).get(cell_name)
        if (
            cell is None
            or cell.formula is not None
            or cell.storage != "n"
            or cell.lexical is None
            or grid.footprints[name].contains(cell.row, cell.column)
        ):
            raise InputError(f"Scenario input is not a numeric source cell: {key!r}")
        parsed[Ref(name, cell_name)] = _validated_number(text)
    return parsed


def sensitivity_scenarios(
    result: Compilation, keys: list[str], percent: str = "10"
) -> dict[str, dict[str, str]]:
    """Move each numeric source down and up by a percentage, one at a time."""
    if _validated_number(percent) <= 0:
        raise InputError("Sensitivity percentage must be a positive number")
    percent = percent.lstrip("+")
    scenarios: dict[str, dict[str, str]] = {}
    with localcontext(_context()):
        grid = _Grid(result)
        for key in keys:
            (ref,) = _inputs(grid, {key: "0"})
            value = _number(_source_value(grid.sheets[ref.sheet][ref.cell]))
            for sign in ("-", "+"):
                moved = value * (1 + Decimal(sign + percent) / 100)
                output = _text(moved) or "0"
                if _validated_number(output) == _snap(value):
                    raise InputError("Sensitivity move too small or input is zero")
                scenarios[f"{key} {sign}{percent}%"] = {key: output}
    return scenarios


def calculate(
    result: Compilation, scenarios: dict[str, dict[str, str]] | None = None
) -> dict[str, Any]:
    """Recalculate every formula, compare caches and measure numeric scenarios.

    Raises ``InputError`` when a scenario does not name numeric source cells.
    """
    scenarios = scenarios or {}
    if len(scenarios) > MAX_SCENARIOS:
        raise InputError("Too many scenarios")
    with localcontext(_context()):
        grid = _Grid(result)
        replacements = {name: _inputs(grid, v) for name, v in scenarios.items()}
        base = _Run(grid, _Budget(BASE_WORK)).execute()
        results = {}
        for ref, outcome in base.items():
            try:
                cached = _source_value(grid.sheets[ref.sheet][ref.cell])
                known = cached is not None
            except Unsupported:
                cached, known = str(grid.sheets[ref.sheet][ref.cell].lexical), False
            checked = known and outcome.status in ("ok", "error")
            results[_key(ref)] = {
                "value": _text(outcome.value),
                **({"kind": "text"} if isinstance(outcome.value, str) else {}),
                "status": outcome.status,
                "cached": _text(cached),
                "mismatch": checked and not _matches(outcome, cached),
            }
        budget = _Budget(SCENARIO_WORK)
        reports = []
        for name, inputs in replacements.items():
            outputs = {}
            for ref, outcome in _Run(grid, budget, inputs).execute().items():
                before, after = base[ref].value, outcome.value
                delta = None
                if isinstance(before, Decimal) and isinstance(after, Decimal):
                    delta = _text(_snap(after) - _snap(before))
                outputs[_key(ref)] = {
                    "value": _text(after),
                    "delta": delta,
                    "status": outcome.status,
                }
            reports.append(
                {"name": name, "inputs": dict(scenarios[name]), "outputs": outputs}
            )
    return {
        "trees": {_key(ref): tree for ref, tree in grid.trees.items()},
        "results": results,
        "scenarios": reports,
    }

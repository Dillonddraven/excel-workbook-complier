"""Version 1 intermediate representation. Coordinates are one-based."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, time, timedelta
from decimal import Decimal
from typing import Literal, TypeAlias

from openpyxl.utils import get_column_letter

Value: TypeAlias = str | Decimal | bool | date | time | timedelta | None
Kind: TypeAlias = Literal[
    "text", "number", "boolean", "date", "time", "duration", "error", "unknown", "mixed"
]
Position: TypeAlias = tuple[int, int]


def address(row: int, col: int) -> str:
    return f"{get_column_letter(col)}{row}"


@dataclass(frozen=True)
class Ref:
    sheet: str
    cell: str


@dataclass(frozen=True)
class Finding:
    code: str
    detail: str
    location: str
    severity: Literal["warning", "error", "info"] = "warning"


@dataclass(frozen=True)
class Cell:
    row: int
    column: int
    value: Value
    lexical: str | None
    storage: str
    style: int
    number_format: str
    formula: str | None = None
    formula_attributes: dict[str, str] = field(default_factory=dict)

    @property
    def occupied(self) -> bool:
        return self.value is not None or self.formula is not None


@dataclass(frozen=True)
class ExcelTable:
    bounds: str
    header_rows: int
    total_rows: int


@dataclass(frozen=True)
class Sheet:
    name: str
    state: str
    cells: dict[str, Cell]
    merges: tuple[str, ...]
    hidden_rows: tuple[int, ...]
    hidden_columns: tuple[tuple[int, int], ...]
    excel_tables: tuple[ExcelTable, ...] = ()


@dataclass(frozen=True)
class DefinedName:
    name: str
    scope: str | None
    expression: str


@dataclass(frozen=True)
class Book:
    name: str
    sha256: str
    epoch: str
    properties: dict[str, str]
    styles_xml: str
    parts: tuple[str, ...]
    sheets: tuple[Sheet, ...]
    defined_names: tuple[DefinedName, ...] = ()

    def lookup(self, ref: Ref) -> Cell | None:
        return next(s for s in self.sheets if s.name == ref.sheet).cells.get(ref.cell)


@dataclass(frozen=True)
class Observation:
    value: Value
    ref: Ref
    kind: Kind
    units: tuple[str, ...] = ()
    currencies: tuple[str, ...] = ()
    percent_scale: int | None = 1


@dataclass(frozen=True)
class Profile:
    kind: Kind
    units: tuple[str, ...]
    currencies: tuple[str, ...]
    meaning: str | None
    percent_scales: tuple[int, ...] = ()


@dataclass(frozen=True)
class Column:
    label: str
    path: tuple[str, ...]
    headers: tuple[Ref, ...]
    profile: Profile


@dataclass(frozen=True)
class Row:
    values: tuple[Observation, ...]
    role: Literal["detail", "subtotal", "total"]


@dataclass(frozen=True)
class Proposal:
    strategy: str
    score: float
    transpose: bool
    depth: int
    reason: str


@dataclass(frozen=True)
class Table:
    sheet: str
    bounds: str
    strategy: str
    columns: tuple[Column, ...]
    rows: tuple[Row, ...]
    proposals: tuple[Proposal, ...] = ()

    @property
    def id(self) -> str:
        return f"{self.sheet}!{self.bounds}"


@dataclass(frozen=True)
class Relationship:
    """Same identifier label and same distinct domain. A candidate only."""

    label: str
    members: tuple[tuple[str, int], ...]
    distinct_values: int


@dataclass(frozen=True)
class DeferredLayout:
    sheet: str
    bounds: str
    proposals: tuple[Proposal, ...]


@dataclass(frozen=True)
class Parsed:
    tables: tuple[Table, ...]
    metadata: tuple[Ref, ...]
    relationships: tuple[Relationship, ...] = ()
    deferred: tuple[DeferredLayout, ...] = ()


@dataclass(frozen=True)
class Dataset:
    table_id: str
    schema: str | None
    keys: tuple[str, ...]
    records: tuple[dict[str, Observation], ...]
    roles: tuple[str, ...]
    bindings: dict[str, str] = field(default_factory=dict)
    approval_source: str | None = None
    approval_revision: int | None = None


@dataclass(frozen=True, slots=True)
class FormulaToken:
    kind: str
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class FormulaReference:
    token_index: int
    sheet: str
    first: str
    last: str


@dataclass(frozen=True)
class Argument:
    role: str
    start: int
    end: int


@dataclass(frozen=True)
class FinancialCall:
    name: str
    start: int
    end: int
    arguments: tuple[Argument, ...]


@dataclass(frozen=True)
class Formula:
    source: Ref
    tokens: tuple[FormulaToken, ...] = ()
    references: tuple[FormulaReference, ...] = ()
    financial_calls: tuple[FinancialCall, ...] = ()
    limitations: tuple[str, ...] = ()
    shared_origin: Ref | None = None

    @property
    def expression(self) -> str:
        return "".join(token.text for token in self.tokens)


@dataclass(frozen=True)
class Compilation:
    raw: Book
    parsed: Parsed
    normalized: tuple[Dataset, ...]
    findings: tuple[Finding, ...]
    ir_version: str = "1.0"
    formulas: tuple[Formula, ...] = ()

    @property
    def valid(self) -> bool:
        return not any(f.severity == "error" for f in self.findings)

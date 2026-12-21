"""Bounded, iterative parser from existing formula tokens to a JSON-safe tree."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from .model import Formula

Node = dict[str, Any]

# Excel admits 64 levels of nesting. The height cap also bounds long operator chains
# so that consumers can walk or serialize a tree recursively.
MAX_NESTING = 64
MAX_HEIGHT = 200

# Unlike most languages, prefix minus binds tighter than ^, and ^ associates left.
_INFIX = {"=": 1, "<>": 1, "<": 1, "<=": 1, ">": 1, ">=": 1, "&": 2}
_INFIX |= {"+": 3, "-": 3, "*": 4, "/": 4, "^": 5}
_PREFIX = 7


class ParseError(ValueError):
    """The token stream is outside the supported grammar."""


@dataclass
class _Frame:
    """One open parenthesis, call, array or the formula itself."""

    kind: str
    start: int
    name: str = ""
    operands: list[tuple[Node, int]] = field(default_factory=list)
    operators: list[tuple[str, int, int]] = field(default_factory=list)
    done: list[tuple[Node, int]] = field(default_factory=list)
    rows: list[list[Node]] = field(default_factory=list)
    want: bool = True  # An operand must come next.
    separated: bool = False

    def push(self, node: Node, height: int) -> None:
        if not self.want:
            raise ParseError("intersection")
        self.operands.append((node, height))
        self.want = False

    def reduce(self, precedence: int) -> None:
        while self.operators and self.operators[-1][1] >= precedence:
            op, level, start = self.operators.pop()
            right, height = self.operands.pop()
            if level == _PREFIX:
                node = {"type": "unary", "op": op, "operand": right}
            else:
                left, other = self.operands.pop()
                height = max(height, other)
                start = left["start"]
                node = {"type": "binary", "op": op, "left": left, "right": right}
            if height >= MAX_HEIGHT:
                raise ParseError("nesting_limit")
            self.operands.append(
                (node | {"start": start, "end": right["end"]}, height + 1)
            )

    def finish(self) -> tuple[Node, int]:
        if self.want or not self.operands:
            raise ParseError("syntax")
        self.reduce(0)
        if len(self.operands) != 1:
            raise ParseError("syntax")
        self.want = True
        return self.operands.pop()

    def finish_argument(self, pos: int) -> None:
        if self.want and not self.operators:
            self.done.append(({"type": "missing", "start": pos, "end": pos}, 1))
        else:
            self.done.append(self.finish())


def _number(text: str) -> str:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ParseError("syntax") from None
    if not value.is_finite() or (value and abs(value.adjusted()) > 308):
        raise ParseError("number_range")
    return text


def _leaf(kind: str, text: str) -> Node | None:
    if kind == "number":
        return {"type": "number", "value": _number(text)}
    if kind == "text":
        return {"type": "text", "value": text[1:-1].replace('""', '"')}
    if kind == "logical":
        return {"type": "boolean", "value": text.upper() == "TRUE"}
    if kind == "error":
        return {"type": "error", "value": text.upper()}
    return None


def parse(formula: Formula, supported: frozenset[str]) -> Node:
    """Build a tree. Each operand keeps offsets into ``formula.expression``.

    Unresolvable operands become ``unsupported`` leaves. Unknown grammar raises
    ``ParseError`` because guessing a structure could silently change a result.
    """
    refs = {r.token_index: r for r in formula.references}
    stack = [_Frame("root", 0)]
    for i, token in enumerate(formula.tokens):
        kind, text, top = token.kind, token.text, stack[-1]
        span = {"start": token.start, "end": token.end}
        if kind in ("equals", "whitespace"):
            continue
        if kind in ("function", "financial_function", "paren_open", "array_open"):
            if not top.want:
                raise ParseError("intersection")
            if len(stack) > MAX_NESTING:
                raise ParseError("nesting_limit")
            name = text[:-1].upper().removeprefix("_XLFN.")
            shape = {"paren_open": "paren", "array_open": "array"}.get(kind, "call")
            stack.append(_Frame(shape, token.start, name))
        elif kind == "separator":
            if top.kind not in ("call", "array"):
                raise ParseError("syntax")
            top.finish_argument(token.start)
            top.separated = True
            if top.kind == "array" and text == ";":
                top.rows.append([n for n, _ in top.done])
                top.done = []
        elif kind in ("func_close", "paren_close", "array_close"):
            stack.pop()
            if not stack or kind != {"call": "func_close"}.get(
                top.kind, top.kind + "_close"
            ):
                raise ParseError("syntax")
            if top.kind == "paren":
                node, height = top.finish()
                # Parentheses are not nodes, so widen the span to include them.
                node = node | {"start": top.start, "end": token.end}
            else:
                if top.separated or not top.want or top.operators:
                    top.finish_argument(token.start)
                height = 1 + max((h for _, h in top.done), default=0)
                values = [n for n, _ in top.done]
                if top.kind == "call":
                    node = {
                        "type": "call",
                        "name": top.name,
                        "supported": top.name in supported,
                        "args": values,
                    }
                else:
                    rows = [*top.rows, values]
                    if not rows[0] or len({len(r) for r in rows}) != 1:
                        raise ParseError("syntax")
                    node = {"type": "array", "rows": rows}
                node |= {"start": top.start, "end": token.end}
            if height > MAX_HEIGHT:
                raise ParseError("nesting_limit")
            stack[-1].push(node, height)
        elif kind.startswith("operator-"):
            if text == "%" and not top.want:
                # Postfix binds to its operand, before any pending prefix sign.
                operand, height = top.operands.pop()
                if height >= MAX_HEIGHT:
                    raise ParseError("nesting_limit")
                node = {"type": "unary", "op": "%", "operand": operand}
                node |= {"start": operand["start"], "end": token.end}
                top.operands.append((node, height + 1))
            elif top.want and text in ("+", "-"):
                top.operators.append((text, _PREFIX, token.start))
            elif not top.want and text in _INFIX:
                top.reduce(_INFIX[text])
                top.operators.append((text, _INFIX[text], token.start))
                top.want = True
            else:
                raise ParseError("reference_operator" if text == "," else "syntax")
        elif i in refs:
            ref = refs[i]
            top.push(
                {
                    "type": "reference",
                    "text": text,
                    "sheet": ref.sheet,
                    "first": ref.first,
                    "last": ref.last,
                    "named": kind == "defined_name",
                }
                | span,
                1,
            )
        else:
            leaf = _leaf(kind, text)
            if leaf is None and text.endswith("!#REF!"):
                leaf = {"type": "error", "value": "#REF!"}
            top.push(
                (leaf or {"type": "unsupported", "text": text, "reason": kind}) | span,
                1,
            )
    if len(stack) != 1:
        raise ParseError("syntax")
    return stack[0].finish()[0]

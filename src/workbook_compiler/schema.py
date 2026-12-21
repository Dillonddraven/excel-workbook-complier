"""Trusted configuration, independent of the spreadsheet vocabulary."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Literal, TypeAlias, get_args

Expected: TypeAlias = Literal["text", "number", "boolean", "date", "time", "duration"]


def key(label: str) -> str:
    def component(text: str) -> str:
        text = text.strip().casefold().replace("−", "-")
        sign = text[0] if re.match(r"^[+-]\s*(?:\d|\.\d)", text) else ""
        return sign + re.sub(r"[\W_]+", "_", text).strip("_")

    return "_".join(filter(None, map(component, label.split(" / "))))


def _alias(label: str) -> tuple[str, tuple[str, ...]]:
    # Punctuation folding must not erase measurement or currency markers.
    return key(label), tuple(re.findall(r"[%$€£¥]", label))


@dataclass(frozen=True)
class Field:
    name: str
    kind: Expected
    aliases: tuple[str, ...] = ()
    required: bool = True
    unique: bool = False
    unit: str | None = None
    currency: str | None = None
    total_tolerance: str = "0"

    def __post_init__(self) -> None:
        if (
            not isinstance(self.name, str)
            or self.kind not in get_args(Expected)
            or not self.name.isidentifier()
            or not key(self.name)
        ):
            raise ValueError("Invalid canonical field or type")
        if isinstance(self.aliases, str) or not all(
            isinstance(a, str) and key(a) for a in self.aliases
        ):
            raise ValueError("Empty field alias")
        if (
            not isinstance(self.total_tolerance, str)
            or not re.fullmatch(r"[0-9]{1,18}(?:[.][0-9]{1,18})?", self.total_tolerance)
            or (self.kind != "number" and Decimal(self.total_tolerance) != 0)
        ):
            raise ValueError(
                "total_tolerance must be a nonnegative decimal string for a numeric field"
            )
        if type(self.required) is not bool or type(self.unique) is not bool:
            raise ValueError("required and unique must be booleans")

    def matches(self, label: str) -> bool:
        source = _alias(label)
        return any(source == _alias(a) for a in (self.name, *self.aliases))


@dataclass(frozen=True)
class KeyValueBlock:
    """Find field labels in an area and their values on the same row."""

    sheet: str
    bounds: str
    value_offset: int | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.sheet, str)
            or not self.sheet
            or not isinstance(self.bounds, str)
            or len(self.bounds) > 32
        ):
            raise ValueError("Expected a worksheet and bounded rectangle")
        if self.value_offset is not None and (
            type(self.value_offset) is not int or self.value_offset < 1
        ):
            raise ValueError("value_offset must be a positive column offset")


@dataclass(frozen=True)
class Schema:
    name: str
    version: str
    fields: tuple[Field, ...]
    block: KeyValueBlock | None = None

    def __post_init__(self) -> None:
        if (
            (self.block is not None and not isinstance(self.block, KeyValueBlock))
            or not isinstance(self.name, str)
            or not isinstance(self.version, str)
            or not self.name
            or not self.version
            or not self.fields
            or len({key(f.name) for f in self.fields}) != len(self.fields)
        ):
            raise ValueError("A named version and distinct fields are required")

    @property
    def id(self) -> str:
        return f"{self.name}@{self.version}"

    @classmethod
    def load(cls, path: Path) -> Schema:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("fields"), list):
            raise ValueError("Expected a schema object with a fields array")
        if data.get("block") is not None:
            if not isinstance(data["block"], dict):
                raise ValueError("Expected a block object")
            data["block"] = KeyValueBlock(**data["block"])
        fields = []
        for spec in data.pop("fields"):
            if not isinstance(spec, dict):
                raise ValueError("Each field must be an object")
            aliases = spec.pop("aliases", [])
            if not isinstance(aliases, list):
                raise ValueError("aliases must be an array")
            fields.append(Field(aliases=tuple(aliases), **spec))
        return cls(fields=tuple(fields), **data)

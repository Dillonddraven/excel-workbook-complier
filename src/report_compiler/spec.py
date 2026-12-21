"""A closed JSON grammar shared by the CLI, model tooling and renderer."""

from __future__ import annotations

from typing import Any


def obj(props: dict, *required: str) -> dict:
    return {
        "type": "object",
        "properties": props,
        "required": list(required),
        "additionalProperties": False,
    }


def string(limit: int = 120) -> dict:
    return {"type": "string", "minLength": 1, "maxLength": limit, "pattern": r"\S"}


def array(items: dict, limit: int) -> dict:
    return {"type": "array", "items": items, "minItems": 1, "maxItems": limit}


def choice(*values: str) -> dict:
    return {"enum": list(values)}


TEXT = string(12000)
LABEL = string()
BOOL = {"type": "boolean"}
COLOR = {"type": "string", "pattern": "^#[a-fA-F0-9]{6}$"}
THEME = obj(
    {
        "brand": string(54),
        "primary": COLOR,
        "accent": COLOR,
        "ink": COLOR,
        "palette": array(COLOR, 8),
        "font": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9 -]{0,50}$"},
        "logo": string(260),
        "footer": string(60),
        "page": choice("A4", "Letter"),
    }
)
FORMAT = choice("plain", "integer", "number", "percent", "usd", "eur", "gbp")
SELECT = {"source": LABEL, "select": string(300)}
DATA = {**SELECT, "transpose": BOOL}
BLOCKS: dict[str, dict] = {}


def block(kind: str, fields: dict, *required: str) -> None:
    BLOCKS[kind] = obj({"type": {"const": kind}, **fields}, "type", *required)


block("text", {"text": TEXT}, "text")
block("heading", {"title": LABEL}, "title")
block("callout", {"title": LABEL, "text": TEXT}, "text")
block("bullets", {"items": array(string(1000), 40)}, "items")
block("page_break", {})
block("excerpt", {**SELECT, "title": LABEL}, "source", "select")
block(
    "image",
    {**SELECT, "title": LABEL, "alt": string(500)},
    "source",
    "select",
    "title",
    "alt",
)
block(
    "table",
    {
        **DATA,
        "title": LABEL,
        "columns": array(LABEL, 10),
        "formats": {"type": "object", "additionalProperties": FORMAT},
    },
    "source",
    "select",
    "title",
)
block(
    "chart",
    {
        **DATA,
        "title": LABEL,
        "kind": choice("line", "bar"),
        "x": LABEL,
        "y": array(LABEL, 4),
        "unit": string(30),
    },
    "source",
    "select",
    "title",
    "kind",
    "x",
    "y",
)
block(
    "metrics",
    {
        **DATA,
        "items": array(
            obj(
                {
                    "label": string(45),
                    "column": LABEL,
                    "row": {"type": "integer", "minimum": 1},
                    "format": FORMAT,
                },
                "label",
                "column",
                "row",
            ),
            4,
        ),
    },
    "source",
    "select",
    "items",
)

block(
    "graph",
    {**DATA, "title": LABEL, "left": string(25), "right": string(25)},
    "source",
    "select",
    "title",
    "left",
    "right",
)

SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    **obj(
        {
            "version": {"const": 1},
            "title": string(140),
            "subtitle": string(320),
            "date": string(60),
            "theme": THEME,
            "contents": BOOL,
            "figure_index": BOOL,
            "sources_index": BOOL,
            "sources": {
                "type": "object",
                "maxProperties": 30,
                "propertyNames": {"pattern": "^[A-Za-z][A-Za-z0-9_-]{0,48}$"},
                "additionalProperties": {
                    "oneOf": [
                        string(300),
                        obj(
                            {
                                "path": string(300),
                                "sheets": array(LABEL, 100),
                                "exclude_sheets": array(LABEL, 100),
                                "schema": string(300),
                            },
                            "path",
                        ),
                    ]
                },
            },
            "sections": array(
                obj(
                    {
                        "title": LABEL,
                        "blocks": array({"oneOf": list(BLOCKS.values())}, 80),
                    },
                    "title",
                    "blocks",
                ),
                60,
            ),
        },
        "version",
        "title",
        "sources",
        "sections",
    ),
}


def validate(plan: dict, theme: Any = None) -> None:
    from jsonschema import Draft202012Validator

    if theme is not None:
        err = next(Draft202012Validator(THEME).iter_errors(theme), None)
        if err:
            raise ValueError(f"theme {err.json_path}: {err.message[:250]}")
    for error in Draft202012Validator(SCHEMA).iter_errors(plan):
        if error.validator == "oneOf" and isinstance(error.instance, dict):
            kind = error.instance.get("type")
            if isinstance(kind, str) and kind in BLOCKS:
                issue = next(
                    Draft202012Validator(BLOCKS[kind]).iter_errors(error.instance)
                )
                raise ValueError(
                    f"{error.json_path}{issue.json_path[1:]}: {issue.message[:250]}"
                )
        raise ValueError(f"{error.json_path}: {error.message[:250]}")

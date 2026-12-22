"""Closed plan grammar. Plans contain connector identifiers, never credentials."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

KINDS = ("mail", "pipeline", "scheduled", "mail-pipeline")
HINTS = (
    "personal",
    "financial",
    "regulated",
    "external",
    "production",
    "sensitive",
    "untrusted",
)
EXTENSIONS = (
    "pdf",
    "csv",
    "xlsx",
    "docx",
    "pptx",
    "txt",
    "png",
    "jpg",
    "jpeg",
    "xlsm",
    "zip",
)
CLASSIFICATIONS = ("unspecified", "public", "internal", "confidential", "restricted")
MAX_PLAN = 65536


def obj(fields: dict, required: tuple[str, ...] | None = None) -> dict:
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields if required is None else required),
        "additionalProperties": False,
    }


def string(pattern: str, limit: int = 128) -> dict:
    return {
        "type": "string",
        "minLength": 1,
        "maxLength": limit,
        "pattern": "^" + pattern + "$",
    }


def choices(values: tuple[str, ...]) -> dict:
    return {"type": "string", "enum": list(values)}


def array(item: dict, count: int, minimum: int = 0) -> dict:
    return {
        "type": "array",
        "items": item,
        "uniqueItems": True,
        "minItems": minimum,
        "maxItems": count,
    }


def integer(low: int, high: int) -> dict:
    return {"type": "integer", "minimum": low, "maximum": high}


NAME = string(r"[A-Za-z0-9][A-Za-z0-9 _().-]{0,79}", 80)
EMAIL = string(
    r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}@[A-Za-z0-9][A-Za-z0-9-]*(?:\.[A-Za-z0-9][A-Za-z0-9-]*)*\.[A-Za-z]{2,63}",
    254,
)
CONNECTION = string(r"[a-z][a-z0-9]*_[a-z0-9_]+")
RESOURCE = string(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
DESTINATION = obj(
    {
        "site": string(
            r"https://[a-z0-9][a-z0-9-]*\.sharepoint\.com/(?:sites|teams)/[A-Za-z0-9_-]+",
            200,
        ),
        "folder": string(
            r"/[A-Za-z0-9][A-Za-z0-9 _.-]*(?:/[A-Za-z0-9][A-Za-z0-9 _.-]*)*", 240
        ),
    }
)
PIPELINE = obj(
    {
        "subscription": string(r"[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}"),
        "group": RESOURCE,
        "factory": string(r"[A-Za-z0-9][A-Za-z0-9-]{1,61}[A-Za-z0-9]"),
        "name": RESOURCE,
    }
)


def mail(plan: dict) -> bool:
    return plan["kind"] in {"mail", "mail-pipeline"}


def pipeline(plan: dict) -> bool:
    return plan["kind"] != "mail"


def grammar(kind: str) -> dict:
    connectors = {"approvals": CONNECTION}
    guards = {
        "classification": choices(CLASSIFICATIONS),
        "approver": {"anyOf": [EMAIL, {"const": ""}]},
    }
    fields: dict[str, Any] = {
        "version": {"const": 1},
        "kind": {"const": kind},
        "name": NAME,
        "environment": choices(("sandbox", "production")),
        "concerns": array(choices(HINTS), len(HINTS)),
    }
    if kind in {"mail", "mail-pipeline"}:
        connectors.update(outlook=CONNECTION, sharepoint=CONNECTION)
        fields["sharepoint"] = DESTINATION
        guards.update(
            senders={"oneOf": [array(EMAIL, 20), {"const": ["*"]}]},
            extensions=array(choices(EXTENSIONS), 8, 1),
            max_mb=integer(1, 25),
            max_files=integer(1, 20),
        )
    if kind != "mail":
        connectors["factory"] = CONNECTION
        fields["pipeline"] = PIPELINE
    if kind == "scheduled":
        fields["every_hours"] = integer(1, 168)
    fields["connections"] = obj(
        connectors, tuple(k for k in connectors if k != "approvals")
    )
    fields["guards"] = obj(guards, ())
    return obj(fields, tuple(k for k in fields if k not in {"guards", "concerns"}))


SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "oneOf": [grammar(k) for k in KINDS],
}


def template(kind: str) -> dict:
    p: dict[str, Any] = {
        "version": 1,
        "kind": kind,
        "name": {
            "mail": "Intake to SharePoint",
            "pipeline": "Run pipeline",
            "scheduled": "Scheduled pipeline",
            "mail-pipeline": "Intake then pipeline",
        }[kind],
        "environment": "sandbox",
        "concerns": [],
        "guards": {"classification": "unspecified", "approver": ""},
        "connections": {"approvals": "demo_sharedapprovals"},
    }
    if mail(p):
        p["sharepoint"] = {
            "site": "https://example.sharepoint.com/sites/Review",
            "folder": "/Shared Documents/Intake",
        }
        p["connections"].update(
            outlook="demo_sharedoffice365", sharepoint="demo_sharedsharepointonline"
        )
        p["guards"].update(
            senders=[], extensions=["pdf", "xlsx", "csv"], max_mb=5, max_files=5
        )
    if pipeline(p):
        p["pipeline"] = {
            "subscription": "00000000-0000-0000-0000-000000000000",
            "group": "demo-group",
            "factory": "demo-factory",
            "name": "ImportFiles",
        }
        p["connections"]["factory"] = "demo_sharedazuredatafactory"
    if kind == "scheduled":
        p["every_hours"] = 24
    return p


def _unique(pairs: list[tuple[str, Any]]) -> dict:
    data: dict[str, Any] = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("Duplicate JSON key")
        data[key] = value
    return data


def read(path: Path) -> dict:
    if not path.is_file():
        raise ValueError("Choose a regular JSON file")
    with path.open("rb") as f:
        raw = f.read(MAX_PLAN + 1)
    if len(raw) > MAX_PLAN:
        raise ValueError("JSON file exceeds 64 KiB")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("Invalid UTF-8 JSON") from None
    if not isinstance(data, dict):
        raise ValueError("Expected an object")
    return data


def validate(data: dict, schema: dict) -> None:
    from jsonschema import Draft202012Validator

    error = next(Draft202012Validator(schema).iter_errors(data), None)
    if error:
        # Never echo unknown keys, user-supplied values, or connector errors.
        path = ".".join(map(str, error.absolute_path)) or "root"
        raise ValueError(
            f"Invalid {path} ({error.validator}). Check the schema. Do not supply secrets."
        )

    def clean(v: Any) -> None:
        if isinstance(v, str) and (
            not v.isascii() or not v.isprintable() or v != v.strip()
        ):
            raise ValueError(
                "Only printable ASCII without surrounding whitespace is supported"
            )
        if isinstance(v, str) and re.search(
            r"(?i)(?:^|[ _-])(?:bearer |sk-(?:proj-)?[a-z0-9]{16}|gh[pousr]_|github_pat_|eyj[a-z0-9_-]{12,}\.|AKIA[A-Z0-9]{16})",
            v,
        ):
            raise ValueError(
                "Potential credential in plan. Use only logical connection references."
            )
        if isinstance(v, float):
            raise ValueError("Use whole numbers")
        if isinstance(v, dict):
            for value in v.values():
                clean(value)
        if isinstance(v, list):
            for value in v:
                clean(value)

    clean(data)


def normalize(data: dict) -> dict:
    kind = data.get("kind")
    if kind not in KINDS:
        raise ValueError("Choose mail, pipeline, scheduled or mail-pipeline")
    validate(data, grammar(kind))
    defaults = template(kind)["guards"]
    plan = {
        **data,
        "concerns": data.get("concerns", []),
        "guards": {**defaults, **data.get("guards", {})},
    }
    g = plan["guards"]
    if mail(plan):
        if any(
            part.endswith((".", " "))
            for part in plan["sharepoint"]["folder"].split("/")
        ):
            raise ValueError("Invalid SharePoint path segment")
        g["senders"] = [s.lower() for s in g["senders"]]
        if len(set(g["senders"])) != len(g["senders"]):
            raise ValueError("Duplicate senders")
    if g["approver"] and "approvals" not in plan["connections"]:
        raise ValueError("Provide an approvals connection reference for the approver")
    if len(set(plan["connections"].values())) != len(plan["connections"]):
        raise ValueError("Each connector needs a distinct logical reference")
    return plan


def placeholders(p: dict) -> list[str]:
    required = set(p["connections"])
    if not p["guards"]["approver"]:
        required.discard("approvals")
    missing = [
        f"connections.{key}"
        for key in sorted(required)
        if p["connections"][key].startswith("demo_")
    ]
    if mail(p) and p["sharepoint"]["site"].startswith("https://example."):
        missing.append("sharepoint.site")
    if (
        pipeline(p)
        and p["pipeline"]["subscription"] == "00000000-0000-0000-0000-000000000000"
    ):
        missing.append("pipeline.subscription")
    return missing


def sensitive_name(p: dict) -> bool:
    names = [p["name"]]
    if mail(p):
        names.extend(p["sharepoint"].values())
    if pipeline(p):
        names.extend(p["pipeline"].values())
    return bool(
        re.search(
            "payroll|bank|medical|patient|customer|invoice|identity|passport|salary|private|confidential|restricted|financial|tax|employee|prod(?:uction)?(?:$|[^a-z])",
            " ".join(names),
            re.I,
        )
    )

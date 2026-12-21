"""Model-facing CLI. Print only JSON, including diagnostics."""

import argparse
import csv
import json
import sys
from pathlib import Path
from zipfile import BadZipFile

from .render import build
from .sources import load_source
from .spec import SCHEMA


def draft(paths: list[Path], title: str) -> dict:
    if len(paths) > 30:
        raise ValueError("Choose at most 30 input files")
    plan: dict = {"version": 1, "title": title, "sources": {}, "sections": []}
    for i, path in enumerate(paths, 1):
        rel = path.resolve().relative_to(Path.cwd()).as_posix()
        src = load_source(path)
        key = f"source{i}"
        plan["sources"][key] = rel
        blocks = []
        for name in [*src.ranges, *src.tables]:
            try:
                data = src.table(name)
            except ValueError:
                continue
            if not 2 <= len(data) <= 1001 or not 1 <= len(data[0]) <= 10:
                continue
            headers = src.headers(name, data[0])
            if (
                not all(headers)
                or len(set(headers)) != len(headers)
                or any(len(r) != len(headers) for r in data)
            ):
                continue
            blocks.append(
                {"type": "table", "source": key, "select": name, "title": name[:120]}
            )
        for name, content in src.texts.items():
            if content and len(content) <= 30000:
                blocks.append({"type": "excerpt", "source": key, "select": name})
        for name in src.images:
            blocks.append(
                {
                    "type": "image",
                    "source": key,
                    "select": name,
                    "title": name,
                    "alt": name,
                }
            )
        if not blocks:
            blocks.append(
                {
                    "type": "callout",
                    "text": "Select a smaller range or provide a supported source.",
                }
            )
        plan["sections"].append({"title": src.name[:120], "blocks": blocks[:10]})
    return plan


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inspect local sources and compile a report plan"
    )
    cmds = parser.add_subparsers(dest="command", required=True)
    cmds.add_parser("schema")
    inspect = cmds.add_parser("inspect")
    inspect.add_argument("files", type=Path, nargs="+")
    design = cmds.add_parser("draft")
    design.add_argument("files", type=Path, nargs="+")
    design.add_argument("--title", default="Report")
    for cmd in ("check", "build"):
        sub = cmds.add_parser(cmd)
        sub.add_argument("plan", type=Path)
        sub.add_argument("--theme", type=Path)
        if cmd == "build":
            sub.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        result: object
        if args.command == "schema":
            result = SCHEMA
        elif args.command == "inspect":
            result = [load_source(path).inventory() for path in args.files]
        elif args.command == "draft":
            result = draft(args.files, args.title)
        else:
            manifest = build(
                args.plan, getattr(args, "out", None), theme_path=args.theme
            )
            result = {
                "ok": True,
                "sources": list(manifest["sources"]),
                "warnings": manifest["warnings"],
            }
            if args.command == "build":
                result.update(directory=str(args.out), pages=manifest["pages"])
        print(json.dumps(result, indent=2))
        return 0
    except ImportError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": f"Install the reports extra with python -m pip install '.[reports]'. {exc}",
                }
            ),
            file=sys.stderr,
        )
        return 2
    except (
        csv.Error,
        OSError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        RecursionError,
        ArithmeticError,
        BadZipFile,
    ) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2

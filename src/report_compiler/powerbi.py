"""Structural Power BI imports only. No model execution or network calls."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .sources import Source, checked_zip, decode, local, read


def _files(path: Path) -> tuple[dict[str, Any], str]:
    ext = path.suffix.lower()
    if ext in {".pbix", ".pbit"}:
        raw = read(path, 128_000_000)
        parts = {}
        with checked_zip(raw) as z:
            for name in z.namelist():
                if name == "Report/Layout":
                    parts["report.json"] = decode(z.read(name))
                elif name == "DataModelSchema":
                    parts["model.bim"] = decode(z.read(name))
                elif name.startswith("Report/definition/") and name.endswith(
                    ("/page.json", "/visual.json", "/pages.json")
                ):
                    parts[name.removeprefix("Report/")] = decode(z.read(name))
        return parts, hashlib.sha256(raw).hexdigest()
    if ext == ".bim":
        raw = read(path)
        return {"model.bim": decode(raw)}, hashlib.sha256(raw).hexdigest()
    if ext == ".pbip":
        project = decode(read(path))
        reports = [
            item["report"]["path"] for item in project["artifacts"] if "report" in item
        ]
        if len(reports) != 1:
            raise ValueError("Select one Power BI report folder")
        path = local(path.parent, reports[0])
    if path.is_file() and path.suffix.lower() == ".pbir":
        path = path.parent
    if not path.is_dir():
        raise ValueError("Missing Power BI report directory")
    root = path.resolve()
    paths = ["report.json", "model.bim", "definition/pages/pages.json"]
    for pattern in (
        "definition/pages/*/page.json",
        "definition/pages/*/visuals/*/visual.json",
    ):
        for match in root.glob(pattern):
            paths.append(match.relative_to(root).as_posix())
            if len(paths) > 2000:
                raise ValueError("Too many Power BI definition files")
    digest = hashlib.sha256()
    parts = {}
    total = 0
    for name in sorted(paths):
        p = local(root, name)
        if p.is_file():
            raw = read(p, 8_000_000)
            total += len(raw)
            if total > 32_000_000:
                raise ValueError("Power BI metadata exceeds 32 MB")
            digest.update(name.encode() + b"\0" + hashlib.sha256(raw).digest())
            parts[name] = decode(raw)
    return parts, digest.hexdigest()


def _refs(data: Any) -> str:
    found = []

    def visit(node: Any) -> None:
        if isinstance(node, list):
            for v in node:
                visit(v)
        if isinstance(node, dict):
            for key, value in node.items():
                if key in {"queryRef", "nativeQueryRef"} and isinstance(value, str):
                    found.append(value)
                else:
                    visit(value)

    visit(data)
    return ", ".join(dict.fromkeys(found))


def powerbi(path: Path) -> Source:
    files, digest = _files(path)
    source = Source(path.name, digest)
    source.warnings.append(
        "Power BI metadata only. Supply exported CSV or XLSX for values. No DAX execution or refresh."
    )
    pages: list[list[Any]] = [["Page", "Visual count"]]
    visuals = [["Page", "Visual", "Type", "Fields"]]
    measures = [["Table", "Measure", "Expression"]]

    def add_page(title: str, items: list) -> None:
        pages.append([title, len(items)])
        for v in items:
            spec = v.get("visual", v.get("singleVisual", {}))
            visuals.append(
                [
                    title,
                    v.get("name", ""),
                    spec.get(
                        "visualType", "group" if "visualGroup" in v else "unknown"
                    ),
                    _refs(spec),
                ]
            )

    if "report.json" in files:
        for section in files["report.json"].get("sections", []):
            configs = []
            for container in section.get("visualContainers", []):
                config = container.get("config", {})
                configs.append(decode(config) if isinstance(config, str) else config)
            add_page(section.get("displayName", section.get("name", "")), configs)
    order = files.get("definition/pages/pages.json", {}).get("pageOrder", [])
    ranks = {name: i for i, name in enumerate(order)}
    paths = [p for p in files if p.endswith("/page.json")]
    visuals_by_page: dict[str, list] = {}
    for item in sorted(files):
        if item.endswith("/visual.json"):
            visuals_by_page.setdefault(item.split("/visuals/")[0], []).append(
                files[item]
            )
    for p in sorted(
        paths, key=lambda name: (ranks.get(files[name].get("name"), len(order)), name)
    ):
        page = files[p]
        add_page(
            page.get("displayName", page.get("name", "")),
            visuals_by_page.get(p.rsplit("/", 1)[0], []),
        )
    model = files.get("model.bim", {})
    for table in model.get("model", model).get("tables", []):
        for measure in table.get("measures", []):
            expr = measure.get("expression", "")
            measures.append(
                [
                    table["name"],
                    measure["name"],
                    "\n".join(expr) if isinstance(expr, list) else expr,
                ]
            )
    for key, rows in zip(
        ("pages", "visuals", "measures"), (pages, visuals, measures), strict=True
    ):
        if len(rows) > 1:
            source.tables[key] = rows
    if not source.tables:
        raise ValueError(
            "No supported Power BI layout or measures. Provide a PBIR report folder, model.bim or exported CSV."
        )
    return source

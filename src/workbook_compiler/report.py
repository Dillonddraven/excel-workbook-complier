"""Build a self-contained report. Output is published only after all files succeed."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import asdict
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory

from .comparison import changed_outputs, compare_workbooks
from .model import Compilation
from .outputs import scalar


def _object(pairs: list[tuple[str, object]]) -> dict:
    obj: dict = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate key in scenario file")
        obj[key] = value
    return obj


def read_scenarios(path: Path) -> dict[str, dict[str, str]]:
    with path.open("rb") as src:
        raw = src.read(65537)
    if len(raw) > 65536:
        raise ValueError("Scenario file exceeds 64 KiB")
    try:
        scenarios = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    except RecursionError as exc:
        raise ValueError("Excessive JSON nesting") from exc
    if not isinstance(scenarios, dict) or not 1 <= len(scenarios) <= 20:
        raise ValueError("Supply a JSON object with 1 to 20 named scenarios")
    for name, inputs in scenarios.items():
        if (
            not name.strip()
            or len(name) > 100
            or not isinstance(inputs, dict)
            or not 1 <= len(inputs) <= 100
            or any(not isinstance(v, str) for v in inputs.values())
        ):
            raise ValueError(
                "Use a short scenario name and 1 to 100 decimal string overrides"
            )
    return scenarios


def build_report(
    result: Compilation,
    *,
    baseline: Compilation | None = None,
    scenarios: dict[str, dict[str, str]] | None = None,
) -> dict:
    """Run extended analysis separately from the backward-compatible default audit."""
    from .calculation import calculate
    from .graph import analyze_graph
    from .literals import embedded_assumptions
    from .metrics import analyze_metrics

    if len(result.formulas) * (1 + len(scenarios or {})) > 250_000:
        raise ValueError("Too many formula results. Reduce the scenario count.")
    graph = analyze_graph(result)
    calc = calculate(result, scenarios)
    finance = analyze_metrics(result, calc["results"])
    comparison = compare_workbooks(baseline, result) if baseline else None
    if comparison is not None and baseline is not None:
        comparison["outputs"] = changed_outputs(
            calculate(baseline)["results"], calc["results"]
        )
    expressions = {
        f"{f.source.sheet}!{f.source.cell}": f.expression
        for f in result.formulas
        if f.tokens
    }
    cells = {}
    for s in result.raw.sheets:
        for a, c in s.cells.items():
            if not c.occupied:
                continue
            key = f"{s.name}!{a}"
            cells[key] = {"formula": expressions.get(key, c.formula), "value": c.value}
    summary = {
        "report_version": 1,
        "name": result.raw.name,
        "sha256": result.raw.sha256,
        "sheets": [s.name for s in result.raw.sheets],
        "valid": result.valid,
        "cells": len(cells),
        "tables": len(result.parsed.tables),
        "formulas": len(result.formulas),
    }
    lineage = [
        {
            "table": d.table_id,
            "fields": d.keys,
            "rows": [
                [f"{v.ref.sheet}!{v.ref.cell}" for v in r.values()] for r in d.records
            ],
        }
        for d in result.normalized
    ]
    return {
        "summary": summary,
        "workbook": {
            **asdict(result.raw),
            "findings": [asdict(i) for i in result.findings],
        },
        "tables": [asdict(t) for t in result.normalized],
        "layout": asdict(result.parsed),
        "formulas": [asdict(f) for f in result.formulas],
        "syntax-trees": calc["trees"],
        "dependency-graph": {
            k: v for k, v in graph.items() if k not in ("assumptions", "anomalies")
        },
        "assumptions": [*embedded_assumptions(result), *graph["assumptions"]],
        "anomalies": graph["anomalies"],
        "financial-metrics": finance["metrics"],
        "checks": finance["checks"],
        "recalculation": calc["results"],
        "sensitivity": calc["scenarios"],
        "comparison": comparison,
        "lineage": lineage,
        "cells": cells,
    }


def _json(obj: object) -> str:
    return json.dumps(
        obj, default=scalar, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    )


def dashboard(report: dict) -> str:
    # Treat all source material as data. There are no dynamic HTML or URL sinks.
    view = {
        k: v
        for k, v in report.items()
        if k not in {"tables", "workbook", "layout", "lineage", "formulas"}
    }
    view["findings"] = report["workbook"]["findings"]
    data = (
        _json(view)
        .replace("<", r"\u003c")
        .replace(">", r"\u003e")
        .replace("&", r"\u0026")
    )
    template = (
        files("workbook_compiler")
        .joinpath("dashboard.html")
        .read_text(encoding="utf-8")
    )
    code = template.split("<script>")[1].split("</script>")[0]
    digest = base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
    return template.replace("__SCRIPT_HASH__", digest).replace("__AUDIT_DATA__", data)


def write_report(
    report: dict, directory: Path, *, max_bytes: int = 128_000_000
) -> None:
    """Publish a complete directory to a fresh destination in a trusted parent."""
    if directory.exists() or directory.is_symlink():
        raise ValueError("Report directory already exists. Choose a fresh destination.")
    directory.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with TemporaryDirectory(prefix=".uwc-", dir=directory.parent) as scratch:
        stage = Path(scratch) / "report"
        stage.mkdir(mode=0o700)
        remaining = max_bytes
        for name in (
            "summary",
            "workbook",
            "tables",
            "layout",
            "formulas",
            "syntax-trees",
            "dependency-graph",
            "assumptions",
            "anomalies",
            "financial-metrics",
            "checks",
            "recalculation",
            "sensitivity",
            "comparison",
            "lineage",
            "cells",
            "audit-report",
        ):
            html = name == "audit-report"
            blob = (dashboard(report) if html else _json(report[name])).encode("utf-8")
            remaining -= len(blob)
            if remaining < 0:
                raise ValueError("Report exceeds output budget")
            (stage / (name + (".html" if html else ".json"))).write_bytes(blob)
        if os.path.lexists(directory):
            raise ValueError("Report destination appeared during compilation")
        stage.rename(directory)

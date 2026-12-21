"""Reproducible scoring. Run from the repository with python -m evaluation.run."""

import hashlib
import json
import platform
from collections import Counter
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from workbook_compiler import Schema, compile_workbook

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "fixtures" / "heldout"
EVAL = ROOT / "evaluation"
REPEATS = 15


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def matches(cell, expected):
    if cell is None:
        return False
    if isinstance(expected, str) and expected.startswith("="):
        return cell.formula == expected
    if type(expected) in (int, float):
        return isinstance(cell.value, Decimal) and cell.value == Decimal(str(expected))
    return type(cell.value) is type(expected) and cell.value == expected


def score(*, fresh=False, strict_layout=False):
    data = DATA.parent / "fresh" if fresh else DATA
    manifest = "fresh.sha256" if fresh else "frozen.sha256"
    for line in (EVAL / manifest).read_text().splitlines():
        checksum, path = line.split()
        if checksum != digest(ROOT / path):
            raise ValueError("Changed evaluation manifest or schema")
    truth = json.loads((data / "truth.json").read_text())
    schema = Schema.load(EVAL / "schema.json")
    counts = Counter()
    findings = Counter()
    cases = {}
    durations = []
    for name, spec in truth.items():
        path = data / f"{name}.xlsx"
        if spec["sha256"] != digest(path):
            raise ValueError(f"Changed fixture {name}")
        res = compile_workbook(path, schema=schema, strict_layout=strict_layout)
        if strict_layout:
            counts["deferred"] += len(res.parsed.deferred)
        expected = {t[0]: t[1:] for t in spec["tables"]}
        tables = {
            t.bounds: (t, d)
            for t, d in zip(res.parsed.tables, res.normalized, strict=True)
        }
        counts["tables_expected"] += len(expected)
        counts["tables_detected"] += len(tables)
        counts["tables_correct"] += len(tables.keys() & expected.keys())
        headers_wrong = []
        mapping_errors = []
        counts["files"] += 1
        counts["files_valid"] += int(res.valid)
        counts["files_exact_bounds"] += int(tables.keys() == expected.keys())
        cells = res.raw.sheets[0].cells
        accounted = {r.cell for r in res.parsed.metadata}
        for t, ds in tables.values():
            accounted.update(r.cell for c in t.columns for r in c.headers)
            for row in ds.records:
                for obs in row.values():
                    counts["emitted"] += 1
                    accounted.add(obs.ref.cell)
                    src = res.raw.lookup(obs.ref)
                    if (
                        obs.ref.sheet == "Source"
                        and res.raw.sha256 == spec["sha256"]
                        and (src.value if src else None) == obs.value
                    ):
                        counts["resolvable"] += 1
        for addr, value in spec["cells"].items():
            counts["occupied"] += 1
            counts["raw_extracted"] += int(matches(cells.get(addr), value))
            counts["preserved"] += int(
                addr in accounted and matches(cells.get(addr), value)
            )
        expected_bindings = set()
        predicted_bindings = {
            (a, j, k)
            for a, (_, ds) in tables.items()
            for j, k in enumerate(ds.keys)
            if k in ds.bindings
        }
        for a, (labels, keys, body) in expected.items():
            expected_bindings.update((a, j, k) for j, k in enumerate(keys) if k)
            pair = tables.get(a)
            columns = [c.label for c in pair[0].columns] if pair else []
            if columns == labels:
                counts["exact_headers"] += 1
            else:
                headers_wrong.append(
                    {"bounds": a, "observed": columns, "expected": labels}
                )
            for i, addresses in enumerate(body):
                for j, addr in enumerate(addresses.split()):
                    counts["expected_body"] += 1
                    if not pair:
                        continue
                    ds = pair[1]
                    if i >= len(ds.records) or j >= len(ds.keys):
                        continue
                    v = ds.records[i][ds.keys[j]]
                    if v.ref.sheet == "Source" and v.ref.cell == addr:
                        counts["correct_position"] += 1
                        expected_value = spec["cells"].get(addr)
                        if expected_value is None:
                            ok = v.value is None
                        else:
                            ok = (
                                matches(res.raw.lookup(v.ref), expected_value)
                                and res.raw.lookup(v.ref).value == v.value
                            )
                        counts["correct_body"] += int(ok)
        counts["mapping_expected"] += len(expected_bindings)
        counts["mapping_emitted"] += len(predicted_bindings)
        counts["mapping_correct"] += len(expected_bindings & predicted_bindings)
        for item in sorted(predicted_bindings ^ expected_bindings):
            mapping_errors.append(
                ["extra" if item in predicted_bindings else "missing", *item]
            )
        findings.update(f.code for f in res.findings)
        cases[name] = {
            "extra_tables": sorted(tables.keys() - expected.keys()),
            "missing_tables": sorted(expected.keys() - tables.keys()),
            "headers": headers_wrong,
            "mapping_errors": mapping_errors,
            "findings": [[f.code, f.location] for f in res.findings],
        }
        for _ in range(REPEATS):
            start = perf_counter_ns()
            compile_workbook(path, schema=schema, strict_layout=strict_layout)
            durations.append((perf_counter_ns() - start) / 1e6)
    return {
        "environment": {
            "python": platform.python_version(),
            "os": platform.system(),
            "machine": platform.machine(),
            "openpyxl": version("openpyxl"),
            "defusedxml": version("defusedxml"),
        },
        "counts": dict(sorted(counts.items())),
        "findings": dict(sorted(findings.items())),
        "timing": {
            "warm_runs": len(durations),
            "median_ms": round(median(durations), 3),
            "p95_ms": round(
                sorted(durations)[(95 * len(durations) + 99) // 100 - 1], 3
            ),
            "files_per_second": round(len(durations) * 1000 / sum(durations), 1),
        },
        "cases": cases,
        "source_hashes": {
            str(p.relative_to(ROOT)): digest(p)
            for p in sorted((ROOT / "src" / "workbook_compiler").rglob("*.py"))
        },
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--fresh", action="store_true", help="Score the separate v0.2 synthetic cases"
    )
    parser.add_argument(
        "--strict-layout",
        action="store_true",
        help="Measure the cost of withholding uncertain candidates",
    )
    args = parser.parse_args()
    print(
        json.dumps(score(fresh=args.fresh, strict_layout=args.strict_layout), indent=2)
    )

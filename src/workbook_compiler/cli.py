import argparse
import os
import sys
import tempfile
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

from .compiler import compile_workbook
from .outputs import audit, write_csv
from .report import build_report, read_scenarios, write_report
from .schema import Schema
from .trace import trace_formula
from .worker import Budget, bounded_audit


def _preflight(inputs: list[Path], outputs: list[Path]) -> None:
    identities = set()
    names = set()
    for path in inputs + outputs:
        canonical = os.path.normcase(str(path.resolve()))
        if sys.platform == "darwin":
            canonical = canonical.casefold()
        if canonical in names:
            raise ValueError(f"Conflicting input/output paths: {path}")
        names.add(canonical)
        if path.exists():
            if not path.is_file():
                raise ValueError("Expected a regular file")
            info = path.stat()
            identity = (info.st_dev, info.st_ino)
            if identity in identities:
                raise ValueError(f"Conflicting input/output files: {path}")
            identities.add(identity)


def _publish(path: Path, write: Callable[[Path], object]) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        staging = Path(stream.name)
    try:
        write(staging)
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Read XLSX or XLSM into an audit document and optional table projections"
    )
    parser.add_argument(
        "--version",
        action="version",
        version="%(prog)s " + version("universal-workbook-compiler"),
    )
    parser.add_argument("workbook", type=Path)
    parser.add_argument("--schema", type=Path)
    parser.add_argument(
        "--sheet",
        action="append",
        dest="sheets",
        help="Include one worksheet. Repeat for more.",
    )
    parser.add_argument(
        "--exclude-sheet",
        action="append",
        dest="exclude_sheets",
        default=[],
        help="Omit one worksheet. Repeat for more.",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--csv-dir", type=Path)
    parser.add_argument(
        "--bounded",
        action="store_true",
        help="Run in a resource-limited POSIX subprocess",
    )
    parser.add_argument("--timeout", type=float, help="Wall seconds for --bounded")
    parser.add_argument(
        "--strict-layout",
        action="store_true",
        help="Withhold weak or tied layouts for review and return status 1",
    )
    parser.add_argument(
        "--trace",
        metavar="SHEET!CELL",
        help="Show formula inputs and direct dependents as text instead of the audit",
    )
    parser.add_argument(
        "--report",
        type=Path,
        metavar="NEW_DIR",
        help="Publish an offline dashboard and analysis files in a new directory",
    )
    parser.add_argument(
        "--compare",
        type=Path,
        metavar="BASELINE.xlsx",
        help="Compare the current workbook against an older version",
    )
    parser.add_argument(
        "--scenarios",
        type=Path,
        metavar="INPUTS.json",
        help="Recalculate named scenarios with numeric overrides",
    )
    args = parser.parse_args()
    if (args.compare or args.scenarios) and not args.report:
        parser.error("--compare and --scenarios require --report")
    if args.report and (args.output or args.csv_dir or args.trace is not None):
        parser.error(
            "--report publishes a directory. Use output, CSV and trace options separately."
        )
    if args.bounded and args.csv_dir:
        parser.error("--bounded does not support CSV export")
    if args.timeout is not None and not args.bounded:
        parser.error("--timeout requires --bounded")
    try:
        inputs = [args.workbook] + ([args.schema] if args.schema else [])
        outputs = [args.output] if args.output else []
        inputs.extend(p for p in (args.compare, args.scenarios) if p)
        _preflight(inputs, outputs)
        if args.report and os.path.lexists(args.report):
            raise ValueError(
                "Report directory already exists. Choose a fresh destination."
            )
        if args.bounded:
            budget = (
                Budget(seconds=args.timeout) if args.timeout is not None else Budget()
            )
            payload, valid = bounded_audit(
                args.workbook,
                args.schema,
                budget=budget,
                trace=args.trace,
                report=bool(args.report),
                sheets=args.sheets,
                exclude_sheets=args.exclude_sheets,
                baseline=args.compare,
                scenarios=args.scenarios,
                strict_layout=args.strict_layout,
            )
        else:
            schema = Schema.load(args.schema) if args.schema else None
            result = compile_workbook(
                args.workbook,
                schema=schema,
                strict_layout=args.strict_layout,
                sheets=args.sheets,
                exclude_sheets=args.exclude_sheets,
            )
            if args.report:
                baseline = (
                    compile_workbook(
                        args.compare,
                        sheets=args.sheets,
                        exclude_sheets=args.exclude_sheets,
                    )
                    if args.compare
                    else None
                )
                scenarios = read_scenarios(args.scenarios) if args.scenarios else None
                bundle = build_report(result, baseline=baseline, scenarios=scenarios)
                write_report(bundle, args.report)
                return 0 if result.valid else 1
            payload = (
                trace_formula(result, args.trace)
                if args.trace is not None
                else audit(result)
            )
            valid = result.valid
        if args.report:
            import json

            write_report(json.loads(payload), args.report)
            return 0 if valid else 1
        if args.csv_dir:
            csv_paths = [
                args.csv_dir / f"table-{i}.csv"
                for i in range(1, len(result.normalized) + 1)
            ]
            _preflight(inputs, outputs + csv_paths)
            args.csv_dir.mkdir(exist_ok=True, parents=True)
        if args.output:
            _publish(args.output, lambda p: p.write_text(payload, encoding="utf-8"))
        else:
            print(payload)
        if args.csv_dir:
            for target, ds in zip(csv_paths, result.normalized, strict=True):
                _publish(target, lambda p: write_csv(ds, p))
        return 0 if valid else 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"uwc: {exc}", file=sys.stderr)
        return 2

import argparse
import os
import sys
import tempfile
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

from .compiler import compile_workbook
from .outputs import audit, write_csv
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
        description="Compile XLSX to an audit document and optional table projections"
    )
    parser.add_argument(
        "--version",
        action="version",
        version="%(prog)s " + version("universal-workbook-compiler"),
    )
    parser.add_argument("workbook", type=Path)
    parser.add_argument("--schema", type=Path)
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
    args = parser.parse_args()
    if args.bounded and args.csv_dir:
        parser.error("--bounded does not support CSV export")
    if args.timeout is not None and not args.bounded:
        parser.error("--timeout requires --bounded")
    try:
        inputs = [args.workbook] + ([args.schema] if args.schema else [])
        outputs = [args.output] if args.output else []
        _preflight(inputs, outputs)
        if args.bounded:
            budget = (
                Budget(seconds=args.timeout) if args.timeout is not None else Budget()
            )
            payload, valid = bounded_audit(
                args.workbook,
                args.schema,
                budget=budget,
                trace=args.trace,
                strict_layout=args.strict_layout,
            )
        else:
            schema = Schema.load(args.schema) if args.schema else None
            result = compile_workbook(
                args.workbook, schema=schema, strict_layout=args.strict_layout
            )
            payload = (
                trace_formula(result, args.trace)
                if args.trace is not None
                else audit(result)
            )
            valid = result.valid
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

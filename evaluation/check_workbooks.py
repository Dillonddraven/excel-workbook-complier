"""Compare trusted local workbooks with openpyxl without writing any cell values."""

import argparse
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from workbook_compiler import compile_workbook
from workbook_compiler.model import Ref
from workbook_compiler.outputs import audit
from workbook_compiler.worker import bounded_audit


def check(path: Path, *, bounded: bool = False) -> Counter:
    result = compile_workbook(path)
    if bounded and bounded_audit(path) != (audit(result), result.valid):
        raise ValueError("Worker output differs")
    counts = Counter(
        files=1,
        sheets=len(result.raw.sheets),
        tables=len(result.parsed.tables),
        valid=int(result.valid),
        metadata=len(result.parsed.metadata),
    )
    accounted = set(result.parsed.metadata)
    for table, dataset in zip(result.parsed.tables, result.normalized, strict=True):
        accounted.update(ref for column in table.columns for ref in column.headers)
        if len(dataset.keys) != len(set(dataset.keys)) or len(dataset.keys) != len(
            table.columns
        ):
            raise ValueError("Duplicate or missing dataset keys")
        for row in dataset.records:
            counts["records"] += 1
            if tuple(row) != dataset.keys:
                raise ValueError("Record keys differ from dataset")
            for obs in row.values():
                cell = result.raw.lookup(obs.ref)
                if obs.value != (cell.value if cell else None):
                    raise ValueError("Observation differs from raw cell")
                accounted.add(obs.ref)
                counts["observations"] += 1

    # A second reader gives an independent check on coordinates and decoding.
    book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    try:
        if book.sheetnames != [sheet.name for sheet in result.raw.sheets]:
            raise ValueError("Worksheet order or names differ")
        for ws, sheet in zip(book, result.raw.sheets, strict=True):
            occupied = {a for a, c in sheet.cells.items() if c.occupied}
            if any(Ref(sheet.name, a) not in accounted for a in occupied):
                raise ValueError("Occupied cells absent from tables and metadata")
            ws.reset_dimensions()
            for row in ws:
                for entry in row:
                    if entry.value is None:
                        continue
                    occupied.discard(entry.coordinate)
                    cell = sheet.cells.get(entry.coordinate)
                    if cell is None:
                        raise ValueError("Missing raw cell")
                    expected = entry.value
                    observed = cell.formula if entry.data_type == "f" else cell.value
                    if type(expected) in (int, float):
                        if not isinstance(observed, Decimal) or float(
                            expected
                        ) != float(observed):
                            raise ValueError("Numeric value differs")
                    elif type(expected) is not type(observed) or expected != observed:
                        raise ValueError("Text, formula or typed value differs")
                    counts["occupied"] += 1
            if occupied:
                raise ValueError("Extra occupied cells")
    finally:
        book.close()
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument(
        "--bounded", action="store_true", help="Also compare the POSIX audit"
    )
    args = parser.parse_args()
    totals = Counter()
    for i, path in enumerate(args.paths, 1):
        try:
            totals.update(check(path, bounded=args.bounded))
        except Exception as exc:
            raise SystemExit(
                f"Workbook {i} failed comparison ({type(exc).__name__})"
            ) from None
    print(json.dumps(dict(totals), sort_keys=True))

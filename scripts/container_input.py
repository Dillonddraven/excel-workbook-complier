"""Read one workbook from stdin in a disposable container. No host mounts."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from workbook_compiler import InputError, Limits
from workbook_compiler.worker import bounded_audit


def main() -> int:
    limit = Limits().file_bytes
    data = sys.stdin.buffer.read(limit + 1)
    if len(data) > limit:
        print("uwc: input file too large", file=sys.stderr)
        return 2
    try:
        with TemporaryDirectory() as scratch:
            path = Path(scratch) / "input.xlsx"
            path.write_bytes(data)
            payload, valid = bounded_audit(path, strict_layout=True)
        print(payload)
        return 0 if valid else 1
    except (OSError, InputError) as exc:
        print(f"uwc: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

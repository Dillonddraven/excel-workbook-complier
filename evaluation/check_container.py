"""Exercise the built Linux image using only synthetic input."""

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from workbook_compiler import compile_workbook
from workbook_compiler.outputs import audit


def run(path, expected):
    proc = subprocess.run(
        ["scripts/isolated-audit", str(path)], capture_output=True, timeout=60
    )
    if proc.returncode != expected:
        raise RuntimeError(
            f"Expected {expected}, got {proc.returncode}: {proc.stderr!r}"
        )
    if expected == 2:
        assert not proc.stdout and b"rejected" in proc.stderr
        return
    reference = json.loads(audit(compile_workbook(path, strict_layout=True)))
    reference["raw"]["name"] = "input.xlsx"
    assert json.loads(proc.stdout) == reference


if __name__ == "__main__":
    run(Path("fixtures/dev/mixed.xlsx"), 0)
    run(Path("fixtures/dev/dispatch.xlsx"), 1)
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "invalid.xlsx"
        path.write_bytes(b"invalid")
        run(path, 2)
        with ZipFile(path, "w", ZIP_DEFLATED) as archive:
            with archive.open("padding", "w") as stream:
                for _ in range(49):
                    stream.write(bytes(1_000_000))
        run(path, 2)
    print("Verified isolated success, review, invalid and expansion cases")

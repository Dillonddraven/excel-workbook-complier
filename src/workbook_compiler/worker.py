"""Bounded POSIX subprocess. The worker sends an audit or plain text trace."""

import json
import math
import os
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .compiler import compile_workbook
from .ingest import InputError
from .outputs import audit
from .schema import Schema
from .trace import trace_formula


@dataclass(frozen=True)
class Budget:
    seconds: float = 30
    cpu_seconds: int = 20
    output_bytes: int = 64_000_000
    memory_bytes: int = 768_000_000

    def __post_init__(self) -> None:
        if (
            not math.isfinite(self.seconds)
            or self.seconds <= 0
            or any(
                type(v) is not int or v < 1
                for v in (self.cpu_seconds, self.output_bytes, self.memory_bytes)
            )
        ):
            raise ValueError("Resource limits must be positive and finite")


def bounded_audit(
    path: Path,
    schema: Path | None = None,
    *,
    budget: Budget = Budget(),
    strict_layout: bool = False,
    trace: str | None = None,
    sheets: Sequence[str] | None = None,
    exclude_sheets: Sequence[str] = (),
    report: bool = False,
    baseline: Path | None = None,
    scenarios: Path | None = None,
) -> tuple[str, bool]:
    """Run the installed package with private scratch space, no inherited stdin or secrets."""
    if os.name != "posix":
        raise InputError("The bounded worker requires POSIX")
    cmd = [
        sys.executable,
        "-I",
        "-m",
        "workbook_compiler.worker",
        str(path.resolve()),
        str(schema.resolve()) if schema else "",
        str(budget.cpu_seconds),
        str(budget.output_bytes),
        str(budget.memory_bytes),
        "1" if strict_layout else "0",
        json.dumps([sheets, exclude_sheets]),
    ]
    if report:
        if trace is not None:
            raise ValueError("Choose a trace or a report")
        cmd.extend(
            [
                "report",
                str(baseline.resolve()) if baseline else "",
                str(scenarios.resolve()) if scenarios else "",
            ]
        )
    elif trace is not None:
        cmd.extend(["trace", trace])
    with (
        tempfile.TemporaryDirectory(prefix="uwc-") as tmp,
        tempfile.TemporaryFile(dir=tmp) as result,
    ):
        try:
            run = subprocess.run(
                cmd,
                cwd=tmp,
                env={
                    "TMPDIR": tmp,
                    "OPENBLAS_NUM_THREADS": "1",
                    "OMP_NUM_THREADS": "1",
                },
                stdin=subprocess.DEVNULL,
                stdout=result,
                stderr=subprocess.DEVNULL,
                timeout=budget.seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise InputError("Worker wall time exceeded") from exc
        if run.returncode not in (0, 10):
            reason = {
                2: "input or schema rejected",
                3: "output budget exceeded",
                4: "resource setup failed",
                5: "memory exhausted",
            }
            raise InputError(
                "Worker "
                + reason.get(
                    run.returncode, f"failed or hit resource limit ({run.returncode})"
                )
            )
        result.seek(0)
        data = result.read(budget.output_bytes + 1)
        if not data or len(data) > budget.output_bytes:
            raise InputError("Invalid worker output size")
        return data.decode("utf-8"), run.returncode == 0


def _worker() -> int:
    import resource

    path, schema, cpu, output, memory, strict, selection, *options = sys.argv[1:]
    ceilings = {
        resource.RLIMIT_CPU: int(cpu),
        resource.RLIMIT_FSIZE: int(output),
        resource.RLIMIT_CORE: 0,
    }
    if sys.platform.startswith("linux"):
        ceilings[resource.RLIMIT_AS] = int(memory)
    try:
        for key, value in ceilings.items():
            hard = resource.getrlimit(key)[1]
            cap = value if hard == resource.RLIM_INFINITY else min(value, hard)
            resource.setrlimit(key, (cap, cap))
    except (ValueError, OSError):
        return 4
    try:
        sheets, exclude_sheets = json.loads(selection)
        res = compile_workbook(
            Path(path),
            schema=Schema.load(Path(schema)) if schema else None,
            strict_layout=strict == "1",
            sheets=sheets,
            exclude_sheets=exclude_sheets,
        )
        if options and options[0] == "report":
            from .report import _json, build_report, read_scenarios

            baseline = (
                compile_workbook(
                    Path(options[1]), sheets=sheets, exclude_sheets=exclude_sheets
                )
                if options[1]
                else None
            )
            scenarios = read_scenarios(Path(options[2])) if options[2] else None
            data = _json(
                build_report(res, baseline=baseline, scenarios=scenarios)
            ).encode("utf-8")
        else:
            data = (trace_formula(res, options[1]) if options else audit(res)).encode(
                "utf-8"
            )
        if len(data) > int(output):
            return 3
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
        return 0 if res.valid else 10
    except MemoryError:
        return 5
    except (ValueError, OSError, KeyError, TypeError):
        return 2


if __name__ == "__main__":
    raise SystemExit(_worker())

import json
import os

import pytest

from workbook_compiler import InputError, compile_workbook
from workbook_compiler.outputs import audit
from workbook_compiler.worker import Budget, bounded_audit

from .synthetic import DEV, matrix

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX worker")


def test_equivalent():
    path = DEV / "dispatch.xlsx"
    payload, valid = bounded_audit(path)
    assert valid and json.loads(payload) == json.loads(audit(compile_workbook(path)))


def test_worker_reports_invalid_and_rejected(tmp_path):
    blank = matrix(tmp_path / "empty.xlsx", [])
    payload, valid = bounded_audit(blank)
    assert not valid and json.loads(payload)["findings"][0]["code"] == "no_tables"
    blank.write_bytes(b"bad")
    with pytest.raises(InputError, match="rejected"):
        bounded_audit(blank)


def test_worker_deadline_and_output():
    with pytest.raises(InputError, match="output budget"):
        bounded_audit(DEV / "dispatch.xlsx", budget=Budget(output_bytes=100))
    with pytest.raises(InputError, match="wall time"):
        bounded_audit(DEV / "dispatch.xlsx", budget=Budget(seconds=0.00001))
    with pytest.raises(ValueError):
        Budget(seconds=float("nan"))


def test_bounded_cli_no_partial_write(tmp_path, monkeypatch):
    import sys

    from workbook_compiler.cli import main

    path = DEV / "dispatch.xlsx"
    dest = tmp_path / "audit.json"
    dest.write_text("previous audit")
    monkeypatch.setattr(
        sys,
        "argv",
        ["uwc", str(path), "--bounded", "--timeout", "0.00001", "--output", str(dest)],
    )
    assert main() == 2
    assert dest.read_text() == "previous audit"
    monkeypatch.setattr(
        sys, "argv", ["uwc", str(path), "--bounded", "--output", str(dest)]
    )
    assert main() == 0
    assert json.loads(dest.read_text())["raw"]["name"] == path.name


def test_supplied_schema_worker(tmp_path):
    contract = tmp_path / "check.json"
    contract.write_text(
        '{"name":"demo","version":"1","fields":[{"name":"absent","kind":"number"}]}'
    )
    payload, valid = bounded_audit(DEV / "statement.xlsx", contract)
    assert not valid and any(
        f["code"] == "missing_field" for f in json.loads(payload)["findings"]
    )

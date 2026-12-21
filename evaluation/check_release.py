"""Check documentation, benchmark snapshots and deterministic summaries before release."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .run import ROOT, score


def verify() -> None:
    for file in (ROOT / "README.md", *(ROOT / "docs").glob("*.md")):
        for link in re.findall(r"\]\(([^)]+)\)", file.read_text(encoding="utf-8")):
            if "://" not in link and not (file.parent / link.split("#")[0]).exists():
                raise ValueError(f"Broken link in {file.name}: {link}")
    for label, fresh in (("regression", False), ("fresh", True)):
        reference = json.loads(
            (Path(__file__).parent / f"{label}-0.2.1.json").read_text()
        )
        measured = score(fresh=fresh)
        for field in ("source_hashes", "counts", "cases", "findings"):
            if measured[field] != reference[field]:
                raise ValueError(f"Review changes to {label} {field}")
        print(f"Verified {label} cases, counts, findings and package hashes")


if __name__ == "__main__":
    verify()

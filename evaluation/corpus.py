"""Sequestered evaluation source and hand-labeled expectations. No compiler imports."""

import hashlib
import json
from pathlib import Path

from openpyxl import Workbook

BASE = Path(__file__).resolve().parents[1] / "fixtures" / "heldout"
# Each table is (bounds, ordered header labels, expected field per column,
# ordered body coordinates). Blank field means no canonical match.
CASES = {
    "parcel": (
        {
            "C4": ["Barcode", "Pieces", "Mass (kg)"],
            "C5": ["0005", 3, 2.5],
            "C6": ["0009", 8, 9],
            "C7": ["Total", 11, "=SUM(E5:E6)"],
            "H4": ["Hub", "Pieces"],
            "H5": ["Zed", 11],
        },
        [
            (
                "C4:E7",
                ["Barcode", "Pieces", "Mass (kg)"],
                ["code", "count", "weight"],
                ["C5 D5 E5", "C6 D6 E6", "C7 D7 E7"],
            ),
            ("H4:I5", ["Hub", "Pieces"], ["", "count"], ["H5 I5"]),
        ],
    ),
    "reservoir": (
        {
            "A1": ["Sensor", "Morning", None],
            "A2": [None, "Depth", "Temp"],
            "A3": ["R1", 4, 12],
            "A4": ["R2", 7, 18],
            "A7": ["Memo only"],
        },
        [
            (
                "A1:C4",
                ["Sensor", "Morning / Depth", "Morning / Temp"],
                ["code", "depth", "temperature"],
                ["A3 B3 C3", "A4 B4 C4"],
            )
        ],
    ),
    "roster": (
        {
            "B2": ["Badge", "S-6", "S-7", "S-8"],
            "B3": ["Shifts", 2, 3, 4],
            "B4": ["Active", True, True, False],
        },
        [
            (
                "B2:E4",
                ["Badge", "Shifts", "Active"],
                ["code", "count", "enabled"],
                ["C2 C3 C4", "D2 D3 D4", "E2 E3 E4"],
            )
        ],
    ),
    "events": (
        {
            "A1": ["Session", "Present"],
            "A2": ["Am", 14],
            "A3": ["Pm", 12],
            "A6": ["Badge", "Zone"],
            "A7": ["B3", "North"],
            "A8": ["B4", "South"],
        },
        [
            ("A1:B3", ["Session", "Present"], ["", "count"], ["A2 B2", "A3 B3"]),
            ("A6:B8", ["Badge", "Zone"], ["code", ""], ["A7 B7", "A8 B8"]),
        ],
    ),
    "notes": (
        {
            "A1": ["Draft", "internal"],
            "A2": ["Prepared by", "Sam"],
            "A3": ["Reviewed by", "Pat"],
        },
        [],
    ),
    "panels": (
        {
            "B2": ["Panel", "V", "A"],
            "B3": ["Tag", "Voltage", "Current"],
            "B4": ["Q1", 120, 4],
            "B5": ["Q2", 122, 3],
        },
        [
            (
                "B2:D5",
                ["Panel / Tag", "V / Voltage", "A / Current"],
                ["code", "volts", "amps"],
                ["B4 C4 D4", "B5 C5 D5"],
            )
        ],
    ),
    "batches": (
        {
            "B2": ["Barcode", "Pieces", "Notes"],
            "B3": ["T19", 4, "OK"],
            "B4": ["T23", None, "Awaiting"],
            "B5": ["T28", 9, None],
        },
        [
            (
                "B2:D5",
                ["Barcode", "Pieces", "Notes"],
                ["code", "count", ""],
                ["B3 C3 D3", "B4 C4 D4", "B5 C5 D5"],
            )
        ],
    ),
    "returns": (
        {
            "A2": ["Barcode", "Pieces", "Pieces"],
            "A3": ["A3", 9, 5],
            "A4": ["A4", 11, 7],
        },
        [
            (
                "A2:C4",
                ["Barcode", "Pieces", "Pieces"],
                ["code", "", ""],
                ["A3 B3 C3", "A4 B4 C4"],
            )
        ],
    ),
}


def generate(base=BASE, cases=CASES):
    from openpyxl.utils import coordinate_to_tuple, get_column_letter

    manifest = {}
    base.mkdir(parents=True, exist_ok=True)
    for name, (blocks, truth) in cases.items():
        w = Workbook()
        s = w.active
        s.title = "Source"
        cells = {}
        for origin, row in blocks.items():
            r, start = coordinate_to_tuple(origin)
            for c, v in enumerate(row, start):
                if v is not None:
                    cells[f"{get_column_letter(c)}{r}"] = v
                    s.cell(r, c, v)
        if name == "reservoir":
            s.merge_cells("B1:C1")
            s.merge_cells("A1:A2")
        if name == "batches":
            s.row_dimensions[3].hidden = True
            s.column_dimensions["D"].hidden = True
        path = base / f"{name}.xlsx"
        w.save(path)
        manifest[name] = {
            "cells": cells,
            "tables": truth,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    (base / "truth.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    generate()

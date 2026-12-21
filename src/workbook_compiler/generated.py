"""Rectangle guards for generated cells, including cells absent from sheetData."""

from .ingest import bounds
from .model import Sheet

GENERATED_TYPES = {"array", "dataTable"}


class Footprint:
    def __init__(self, sheet: Sheet):
        self.unknown = False
        self.areas: list[tuple[int, int, int, int]] = []
        for cell in sheet.cells.values():
            if cell.formula_attributes.get("t") not in GENERATED_TYPES:
                continue
            area = cell.formula_attributes.get("ref", "")
            try:
                if not area or len(area) > 32:
                    raise ValueError
                lft, top, right, bottom = bounds(area)
                if not (
                    1 <= top <= cell.row <= bottom <= 1048576
                    and 1 <= lft <= cell.column <= right <= 16384
                ):
                    raise ValueError
                # Single-cell anchors are already marked as unsupported formulas.
                if top != bottom or lft != right:
                    if len(self.areas) >= 256:
                        raise ValueError
                    self.areas.append((lft, top, right, bottom))
            except ValueError:
                self.unknown = True
                return

    def intersects(self, left: int, top: int, right: int, bottom: int) -> bool:
        if self.unknown:
            return True
        for x, y, end_x, end_y in self.areas:
            if x <= right and y <= bottom and left <= end_x and top <= end_y:
                return True
        return False

    def contains(self, row: int, col: int) -> bool:
        return self.intersects(col, row, col, row)

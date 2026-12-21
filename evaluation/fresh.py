"""Separate internal acceptance sample, frozen before scoring the revised compiler."""

from .corpus import BASE, generate

CASES = {
    "directories": (
        {
            "B3": ["Badge", "Department"],
            "B4": ["Dan", "Support"],
            "B5": ["Anna", "Labs"],
            "B6": ["Lee", "Field"],
        },
        [("B3:C6", ["Badge", "Department"], ["code", ""], ["B4 C4", "B5 C5", "B6 C6"])],
    ),
    "scales": (
        {
            "C2": ["Sensor", "Mass (kg)", "Pieces"],
            "C3": ["G-40", 12.5, 8],
            "C4": ["G-41", 5.5, 3],
            "C5": ["Subtotal", 18, 11],
            "C6": ["G-70", 8, 4],
            "C7": ["Total", 26, 15],
        },
        [
            (
                "C2:E7",
                ["Sensor", "Mass (kg)", "Pieces"],
                ["code", "weight", "count"],
                ["C3 D3 E3", "C4 D4 E4", "C5 D5 E5", "C6 D6 E6", "C7 D7 E7"],
            )
        ],
    ),
    "registrations": (
        {
            "A1": ["North building"],
            "B2": ["Badge", "Active"],
            "B3": ["A14", False],
            "B4": ["A19", True],
            "B5": ["B62", True],
        },
        [
            (
                "B2:C5",
                ["Badge", "Active"],
                ["code", "enabled"],
                ["B3 C3", "B4 C4", "B5 C5"],
            )
        ],
    ),
    "signals": (
        {
            "A1": ["Sensor", "Day", "Day"],
            "A2": ["Serial", "Minimum", "Maximum"],
            "A3": ["L03", 3, 6],
            "A4": ["L19", 0, 8],
        },
        [
            (
                "A1:C4",
                ["Sensor / Serial", "Day / Minimum", "Day / Maximum"],
                ["", "", ""],
                ["A3 B3 C3", "A4 B4 C4"],
            )
        ],
    ),
    "receipt": (
        {
            "C4": ["Issued on", "Friday"],
            "C5": ["Signed by", "Alex"],
            "C6": ["Checked by", "Lee"],
        },
        [],
    ),
    "two_lists": (
        {
            "A1": ["Badge", "Shifts", None, "Barcode", "Pieces"],
            "A2": ["XY", 2, None, "B0", 6],
            "A3": ["XZ", 5, None, "B1", 0],
        },
        [
            ("A1:B3", ["Badge", "Shifts"], ["code", "count"], ["A2 B2", "A3 B3"]),
            ("D1:E3", ["Barcode", "Pieces"], ["code", "count"], ["D2 E2", "D3 E3"]),
        ],
    ),
    "small_map": (
        {
            "A1": ["Region", "Central"],
            "A2": ["Owner", "Kim"],
            "A3": ["Status", "Active"],
        },
        [],
    ),
    "sessions": (
        {
            "B4": ["Badge", "P-11", "P-12", "P-13"],
            "B5": ["Shifts", 1, None, 7],
            "B6": ["Active", True, False, True],
        },
        [
            (
                "B4:E6",
                ["Badge", "Shifts", "Active"],
                ["code", "count", "enabled"],
                ["C4 C5 C6", "D4 D5 D6", "E4 E5 E6"],
            )
        ],
    ),
}

if __name__ == "__main__":
    generate(BASE.parent / "fresh", CASES)

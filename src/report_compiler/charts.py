"""Vector charts use only escaped labels and finite numeric coordinates."""

from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from html import escape


def number(value: object) -> Decimal:
    try:
        n = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"Expected a number, found {str(value)[:50]!r}") from None
    if not n.is_finite() or (n and abs(n.adjusted()) > 100):
        raise ValueError("Expected a finite number in the supported range")
    return n


def display(value: object, fmt: str = "plain") -> str:
    if value is None or value == "":
        return "—"
    if fmt == "plain":
        return str(value)
    n = number(value)
    if fmt == "percent":
        return f"{n:.1%}"
    symbol = {"usd": "$", "eur": "€", "gbp": "£"}.get(fmt, "")
    digits = 0 if fmt == "integer" else 2
    return ("−" if n < 0 else "") + symbol + f"{abs(n):,.{digits}f}"


def chart(rows: list[dict], block: dict, colors: list[str]) -> str:
    series = block["y"]
    if len(set(series)) != len(series) or len(colors) < len(series):
        raise ValueError("Use unique series and at least one palette color per series")
    size = len(rows)
    if not 1 <= size <= 60:
        raise ValueError("Charts need 1 to 60 data rows")
    labels = [str(row[block["x"]]) for row in rows]
    if any(len(x) > 20 or not x.strip() or x == "None" for x in labels):
        raise ValueError("Use short nonempty axis labels (20 characters or fewer)")
    values = [[float(number(row[name])) for row in rows] for name in series]
    low = min(0, min(map(min, values)))
    high = max(0, max(map(max, values)))
    if low == high:
        high = 1
    raw = (high - low) / 4
    scale = 10 ** math.floor(math.log10(raw))
    step = next(x for x in (1, 2, 2.5, 5, 10) if x * scale >= raw) * scale
    first, last = math.floor(low / step), math.ceil(high / step)
    step_x = 620 / size

    def y(value: float) -> float:
        return 195 - (value / step - first) * 174 / (last - first)

    pieces = [
        f'<svg role="img" aria-label="{escape(block["title"])}" viewBox="0 0 730 218" xmlns="http://www.w3.org/2000/svg">'
    ]
    for tick in range(first, last + 1):
        value = tick * step
        pos = y(value)
        label = (
            f"{value:,.6g}"
            if abs(value) >= 1e7 or 0 < abs(value) < 0.001
            else f"{value:,.6f}".rstrip("0").rstrip(".")
        )
        if len(label) > 10:
            label = f"{value:.2e}"
        pieces.append(
            f'<path d="M88 {pos}H708" stroke="{("#97a8b0" if tick == 0 else "#dce3e7")}"/><text x="78" y="{pos + 4}" text-anchor="end">{label}</text>'
        )
    stride = max(1, math.ceil((max(map(len, labels)) * 8 + 15) / step_x))
    for i in range(0, size, stride):
        pos = max(88, min(708 - len(labels[i]) * 4, 88 + (i + 0.5) * step_x))
        pieces.append(
            f'<text x="{pos}" y="215" text-anchor="middle">{escape(labels[i])}</text>'
        )
    legend = []
    for j, name in enumerate(series):
        color = colors[j]
        legend.append(f'<span><i style="background:{color}"></i>{escape(name)}</span>')
        points = [(88 + (i + 0.5) * step_x, y(v)) for i, v in enumerate(values[j])]
        if block["kind"] == "line":
            coords = " ".join(f"{a:.3f},{b:.3f}" for a, b in points)
            pieces.append(
                f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="3.5" stroke-linejoin="round"/>'
            )
            for x, pos in points:
                pieces.append(
                    f'<circle cx="{x}" cy="{pos}" r="4" fill="{color}" stroke="white" stroke-width="1.5"/>'
                )
        else:
            width = step_x * 0.68 / len(series)
            for x, pos in points:
                x += width * (j - len(series) / 2)
                pieces.append(
                    f'<rect x="{x}" y="{min(pos, y(0))}" width="{width * 0.91}" height="{abs(pos - y(0))}" fill="{color}"/>'
                )
    pieces.append("</svg>")
    return (
        '<div class="legend">'
        + "".join(legend)
        + f"<small>{escape(block.get('unit', ''))}</small></div>"
        + "".join(pieces)
    )


def graph(rows: list[dict], block: dict, colors: list[str]) -> str:
    """A two-column relationship map from explicit pairs, with shared nodes."""

    def name(v: object) -> str:
        if v is None or not str(v).strip() or len(str(v)) > 25:
            raise ValueError("Graph labels must be nonempty and at most 25 characters")
        return str(v)

    pairs = list(
        dict.fromkeys((name(r[block["left"]]), name(r[block["right"]])) for r in rows)
    )
    left = list(dict.fromkeys(a for a, _ in pairs))
    right = list(dict.fromkeys(b for _, b in pairs))
    count = max(len(left), len(right))
    if count > 9 or len(pairs) > 24:
        raise ValueError("Graph supports up to 9 nodes per side and 24 distinct edges")
    height = count * 54

    def positions(labels: list[str]) -> dict[str, float]:
        return {s: (i + 0.5) * height / len(labels) + 32 for i, s in enumerate(labels)}

    a, b = positions(left), positions(right)
    parts = [
        f'<svg role="img" aria-label="{escape(block["title"])}" viewBox="0 0 730 {height + 40}" xmlns="http://www.w3.org/2000/svg">'
    ]
    for source, target in pairs:
        parts.append(
            f'<path d="M280 {a[source]} C365 {a[source]} 365 {b[target]} 450 {b[target]}" stroke="{colors[0]}" fill="none" stroke-width="2"/>'
        )
    for x, side, nodes in [(0, "left", a), (450, "right", b)]:
        parts.append(
            f'<text font-weight="bold" x="{x + 12}" y="21">{escape(block[side])}</text>'
        )
        for label, pos in nodes.items():
            parts.append(
                f'<rect x="{x}" y="{pos - 19}" width="280" height="38" fill="#eef3f6" rx="5"/><text x="{x + 12}" y="{pos + 5}">{escape(label)}</text>'
            )
    return "".join(parts) + "</svg>"

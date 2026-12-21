"""Build one escaped HTML document for both browser and paged PDF output."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from html import escape
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from workbook_compiler import Schema

from .charts import chart, display, graph
from .sources import Source, decode, load_source, local, picture, read
from .spec import validate

DEFAULT = {
    "brand": "Report",
    "primary": "#153B47",
    "accent": "#52C1A1",
    "ink": "#182E35",
    "font": "DejaVu Sans",
    "page": "A4",
    "footer": "",
}


def uri(data: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(data).decode()


def _text_on(bg: str) -> str:
    components = [int(bg[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [
        x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in components
    ]
    return "#ffffff" if 0.2126 * r + 0.7152 * g + 0.0722 * b < 0.179 else "#000000"


def _rows(src: Source, b: dict) -> tuple[list[str], list[dict]]:
    table = src.table(b["select"])
    if not table or any(len(row) != len(table[0]) for row in table):
        raise ValueError("Choose a rectangular dataset with a header")
    if b.get("transpose"):
        table = [list(row) for row in zip(*table, strict=True)]
    keys = src.headers(b["select"], table[0], b.get("transpose", False))
    if len(table) < 2 or not keys or not all(keys) or len(set(keys)) != len(keys):
        raise ValueError("Choose a range with unique nonempty headers and data rows")
    return keys, [dict(zip(keys, row, strict=True)) for row in table[1:]]


def _table(keys: list[str], rows: list[dict], b: dict) -> str:
    cols = b.get("columns", keys)
    fmt = b.get("formats", {})
    if (
        len(cols) > 10
        or len(set(cols)) != len(cols)
        or set(cols) - set(keys)
        or set(fmt) - set(cols)
    ):
        raise ValueError(
            "Select up to 10 unique existing columns and format only selected columns"
        )
    if len(rows) > 1000:
        raise ValueError("Use at most 1,000 rows per displayed table")
    cells = []
    for row in [None, *rows]:
        line = []
        tag = "th" if row is None else "td"
        for col in cols:
            style = fmt.get(col, "plain")
            val = col if row is None else display(row[col], style)
            if len(val) > 1000:
                raise ValueError("Table cell exceeds 1,000 characters")
            css = ' class="num"' if style != "plain" else ""
            line.append(f"<{tag}{css}>{escape(val)}</{tag}>")
        cells.append("<tr>" + "".join(line) + "</tr>")
    return (
        "<table><thead>"
        + cells[0]
        + "</thead><tbody>"
        + "".join(cells[1:])
        + "</tbody></table>"
    )


class Report:
    def __init__(self, plan: dict, root: Path, theme: dict | None = None):
        validate(plan, theme)
        self.plan = plan
        self.theme = {
            **DEFAULT,
            **(theme if theme is not None else plan.get("theme", {})),
        }
        self.colors = self.theme.get(
            "palette",
            [self.theme["primary"], self.theme["accent"], "#CB7136", "#665A9A"],
        )
        self.sources: dict[str, Source] = {}
        self.refs: dict[str, list[str]] = {}
        self.figures: list[tuple[str, str, str]] = []
        self.uses: list[dict] = []
        self.root = root
        if sum(len(s["blocks"]) for s in plan["sections"]) > 300:
            raise ValueError("Limit the report to 300 blocks")

    def block(self, b: dict, location: str) -> str:
        kind = b["type"]
        title = escape(b.get("title", ""))
        text = escape(b.get("text", ""))
        if kind == "heading":
            return f"<h3>{title}</h3>"
        if kind == "text":
            return f"<p>{text}</p>"
        if kind == "callout":
            return f"<aside><b>{title}</b><p>{text}</p></aside>"
        if kind == "bullets":
            return (
                "<ul>" + "".join(f"<li>{escape(x)}</li>" for x in b["items"]) + "</ul>"
            )
        if kind == "page_break":
            return '<div class="break"></div>'
        name = b["source"]
        key = b["select"]
        if name not in self.plan["sources"]:
            raise ValueError(f"Unknown source {name}")
        if name not in self.sources:
            config = self.plan["sources"][name]
            if isinstance(config, str):
                config = {"path": config}
            schema = (
                Schema.load(local(self.root, config["schema"]))
                if "schema" in config
                else None
            )
            self.sources[name] = load_source(
                local(self.root, config["path"]),
                sheets=config.get("sheets"),
                exclude_sheets=config.get("exclude_sheets"),
                schema=schema,
            )
        src = self.sources[name]
        selections = self.refs.setdefault(name, [])
        if key not in selections:
            selections.append(key)
        self.uses.append({"block": location, **b})
        n = list(self.refs).index(name) + 1
        label = f"[{n}] {escape(src.name)} · {escape(key)}"
        if self.plan.get("sources_index", True):
            label = f'<a href="#ref{n}">{label}</a>'
        cite = f'<div class="cite">{label}</div>'
        if kind == "excerpt":
            content = src.texts[key]
            if len(content) > 30000:
                raise ValueError("Select a shorter excerpt")
            return f"<aside><b>{title}</b><p>{escape(content)}</p>{cite}</aside>"
        if kind == "image":
            body = f'<img alt="{escape(b["alt"])}" src="{uri(src.images[key])}">'
        else:
            keys, rows = _rows(src, b)
            if kind == "metrics":
                tiles = []
                for item in b["items"]:
                    val = rows[item["row"] - 1][item["column"]]
                    if val is None or val == "":
                        raise ValueError("Metric refers to an empty cell")
                    shown = display(val, item.get("format", "plain"))
                    if len(shown) > 36:
                        raise ValueError("Use a shorter metric value")
                    tiles.append(
                        f'<div class="metric">{escape(item["label"])}<b>{escape(shown)}</b></div>'
                    )
                return '<div class="metrics">' + "".join(tiles) + "</div>" + cite
            if kind == "chart":
                body = chart(rows, b, self.colors)
            elif kind == "graph":
                body = graph(rows, b, self.colors)
            else:
                body = _table(keys, rows, b)
        anchor = f"ex{len(self.figures) + 1}"
        tag = "Table" if kind == "table" else "Figure"
        num = 1 + sum(t.startswith(tag) for _, t, _ in self.figures)
        tag += f" {num}"
        self.figures.append((anchor, tag, title))
        cls = "data" if kind == "table" else "visual"
        return f'<figure id="{anchor}" class="{cls}"><div class="tag">{tag}</div><figcaption>{title}</figcaption>{body}{cite}</figure>'

    def render(self) -> tuple[str, dict]:
        plan = self.plan
        theme = self.theme
        links = []
        parts = []
        used = 0
        self.refs.clear()
        self.figures.clear()
        self.uses.clear()
        for n, section in enumerate(plan["sections"], 1):
            title = escape(section["title"])
            links.append(f'<a href="#s{n}"><span>{n:02}</span>{title}</a>')
            parts.append(
                f'<section id="s{n}"><div class="kicker">Section {n:02}</div><h2>{title}</h2>'
            )
            for i, b in enumerate(section["blocks"], 1):
                loc = f"sections[{n - 1}].blocks[{i - 1}]"
                try:
                    fragment = self.block(b, loc)
                except (KeyError, IndexError, ValueError) as e:
                    raise ValueError(
                        f"{loc} ({b['type']}): invalid selection or data: {e}"
                    ) from e
                used += len(fragment)
                if used > 24_000_000:
                    raise ValueError("Report exceeds the 24 million character limit")
                parts.append(fragment)
            parts.append("</section>")
        manifest: dict[str, Any] = {
            "version": 1,
            "sources": {},
            "blocks": self.uses,
            "warnings": [],
        }
        appendix = []
        for n, (name, selections) in enumerate(self.refs.items(), 1):
            src = self.sources[name]
            manifest["sources"][name] = {
                "file": src.name,
                "sha256": src.sha256,
                "selected": selections,
                "locations": {
                    k: v for k, v in src.locations.items() if k in selections
                },
            }
            manifest["warnings"].extend(f"{name}: {w}" for w in src.warnings)
            appendix.append(
                f'<div class="source" id="ref{n}"><b>[{n}] {escape(src.name)}</b><p>{escape(" · ".join(selections))}</p><code>SHA-256 &nbsp;{src.sha256}</code></div>'
            )
        if appendix and plan.get("sources_index", True):
            links.append('<a href="#sources"><span>+</span>Sources</a>')
            parts.append(
                '<section id="sources"><div class="kicker">Appendix</div><h2>Sources</h2>'
                + "".join(appendix)
                + "</section>"
            )
        index = ""
        if plan.get("contents", True):
            index = (
                '<nav><div class="kicker">Report guide</div><h2>Contents</h2>'
                + "".join(links)
            )
            if plan.get("figure_index", True) and self.figures:
                index += "<h3>Figures and tables</h3>" + "".join(
                    f'<a class="entry" href="#{a}"><span>{tag}</span>{t}</a>'
                    for a, tag, t in self.figures
                )
            index += "</nav>"
        css = files("report_compiler").joinpath("report.css").read_text(encoding="utf8")
        css = css.replace("PAGE_SIZE", theme["page"]).replace(
            "PAGE_HEIGHT", "297mm" if theme["page"] == "A4" else "279.4mm"
        )
        variables = "".join(
            f"--{k}:{theme[k]};" for k in ("primary", "accent", "ink", "font")
        )
        cover = _text_on(theme["primary"])
        logo = ""
        if theme.get("logo"):
            data = picture(read(local(self.root, theme["logo"])))
            logo = f'<img class="logo" src="{uri(data)}" alt="">'
        motif = "".join(
            f'<path d="M -10 {225 + 9 * i} C 225 {220 - i * 3}, 420 {25 + i * 15}, 820 {10 + 8 * i}" fill="none" stroke="{theme["accent"]}" stroke-width="2"/>'
            for i in range(23)
        )
        heading = escape(plan["title"])
        size = 38 if len(heading) < 55 else 26 if len(heading) < 95 else 20
        html = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<title>{heading}</title><style>:root{{{variables}--cover:{cover}}}{css}</style>
<body><main><header class="cover"><div class="running">{escape(theme["footer"])}</div>{logo}<div class="brand">{escape(theme["brand"])}</div>
<div class="cover-copy"><h1 style="font-size:{size}pt">{heading}</h1>
<div class="subtitle">{escape(plan.get("subtitle", ""))}</div><div class="date">{escape(plan.get("date", ""))}</div></div>
<div class="cover-bottom"><div class="foot">{escape(theme["footer"])}</div><svg aria-hidden="true" class="motif" viewBox="0 0 800 240" preserveAspectRatio="none" xmlns="http://www.w3.org/2000/svg">{motif}</svg></div>
</header>{index}{"".join(parts)}</main></body></html>"""
        return html, manifest


def build(
    plan_path: Path, output: Path | None = None, *, theme_path: Path | None = None
) -> dict:
    """Check a plan in memory, optionally publishing to a new directory."""
    raw = read(plan_path, 1_000_000)
    plan = decode(raw)
    theme = decode(read(theme_path, 64000)) if theme_path else None
    if output and os.path.lexists(output):
        raise ValueError("Choose a new output directory")
    report = Report(plan, plan_path.parent, theme)
    html, manifest = report.render()
    manifest["plan_sha256"] = hashlib.sha256(raw).hexdigest()
    manifest["theme"] = report.theme
    if output is None:
        return manifest
    from weasyprint import HTML
    from weasyprint.urls import URLFetcher

    document = HTML(
        string=html,
        url_fetcher=URLFetcher(allowed_protocols=["data"], fail_on_errors=True),
    ).render()
    manifest["pages"] = len(document.pages)
    if len(document.pages) > 250:
        raise ValueError("Report exceeds 250 pages")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as scratch:
        stage = Path(scratch) / "report"
        stage.mkdir(mode=0o700)
        (stage / "report.html").write_text(html, encoding="utf8")
        document.write_pdf(stage / "report.pdf")
        (stage / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )
        if os.path.lexists(output):
            raise ValueError("Output directory appeared during build")
        stage.rename(output)
    return manifest

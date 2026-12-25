"""Markdown and charts, both made on the server."""

from __future__ import annotations

import re
from html import escape

from markdown_it import MarkdownIt

# No raw HTML, and no links or images: a file could talk a model into making one that carries private text away.
ANSWERS = (
    MarkdownIt("commonmark", {"html": False})
    .enable("table")
    .disable(["link", "image", "autolink", "html_inline", "html_block"])
)
# Our own docs may link, and only between themselves.
DOCS = MarkdownIt("commonmark", {"html": False}).enable("table").disable(["image", "html_inline", "html_block"])


def answer_html(text: str) -> str:
    return ANSWERS.render(text)


def doc_html(text: str) -> str:
    """One of our own docs. Logos, screenshots and diagrams for GitHub are marked, and left out here."""
    return DOCS.render(re.sub(r"<!-- github -->.*?<!-- /github -->\n?", "", text, flags=re.DOTALL))


def nice(top: float) -> int:
    """A round, even axis maximum, so that the middle line is a whole number too."""
    if top <= 4:
        return 4
    size = 10 ** (len(str(int(top))) - 1)
    return next(int(size * m) for m in (1, 2, 4, 6, 8, 10) if size * m >= top and size * m > 1)


def columns(days: list[str], series: list[tuple[str, str, list[int]]], width: int = 720, height: int = 200) -> str:
    """Stacked columns, one per day. series is (name, css class, values), bottom first."""
    left, bottom, top = 36, 22, 8
    peak = nice(max((sum(v[i] for _, _, v in series) for i in range(len(days))), default=0))
    plot = height - bottom - top
    band = (width - left) / max(len(days), 1)
    bar = min(24.0, band * 0.7)
    out = [f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" aria-label="Requests per day">']
    for tick in (0, peak / 2, peak):
        y = top + plot * (1 - tick / peak)
        out.append(
            f'<line class="{"axis" if tick == 0 else "grid"}" x1="{left}" x2="{width}" y1="{y:.1f}" y2="{y:.1f}"/>'
        )
        out.append(f'<text class="tick" x="{left - 6}" y="{y + 4:.1f}" text-anchor="end">{tick:g}</text>')
    every = max(1, len(days) // 7)
    for i, day in enumerate(days):
        x = left + band * i + (band - bar) / 2
        tip = escape(day + "\n" + "\n".join(f"{n}: {v[i]}" for n, _, v in series), quote=True)
        out.append(
            f'<g data-tip="{tip}"><rect class="hit" x="{left + band * i:.1f}" y="{top}" width="{band:.1f}" height="{plot}"/>'
        )
        y = top + float(plot)
        shown = [(c, v[i]) for _, c, v in series if v[i]]
        for n, (css, value) in enumerate(shown):
            h = plot * value / peak
            y -= h
            last = n == len(shown) - 1
            size = max(h - (0 if n == 0 else 2), 1)  # a 2px gap parts the segments
            r = min(4.0, size, bar / 2) if last else 0
            d = (
                f"M{x:.1f} {y + size:.1f}V{y + r:.1f}q0 -{r:.1f} {r:.1f} -{r:.1f}h{bar - 2 * r:.1f}"
                f"q{r:.1f} 0 {r:.1f} {r:.1f}V{y + size:.1f}Z"
            )
            out.append(f'<path class="{css}" d="{d}"/>')
        out.append("</g>")
        if (len(days) - 1 - i) % every == 0:
            out.append(
                f'<text class="tick" x="{x + bar / 2:.1f}" y="{height - 6}" text-anchor="middle">{day[5:]}</text>'
            )
    return "".join([*out, "</svg>"])


def meter(share: float, label: str) -> str:
    """How much is used, 0 to 1."""
    share = min(max(share, 0), 1)
    css = "critical" if share >= 0.95 else "warning" if share >= 0.8 else "s1"
    fill = f'<rect class="{css}" width="{200 * share:.1f}" height="8" rx="4"/>' if share else ""
    return (
        f'<svg class="meter" viewBox="0 0 200 8" preserveAspectRatio="none" role="img" aria-label="{escape(label)}">'
        f'<rect class="track" width="200" height="8" rx="4"/>{fill}</svg>'
    )

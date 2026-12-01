"""Inline SVG graphics for the top of the report: fuel gauge, readiness ring, sparklines.

These are drawn as SVG strings so the dashboard paints instantly, without waiting for Plotly.
Hover text uses SVG <title> elements (native tooltips). Every function returns Markup, so the
templates insert it as-is.
"""

from __future__ import annotations

import math

import pandas as pd
from markupsafe import Markup
from markupsafe import escape as esc

from .theme import ACCENT, MUTED, STATUS


def _pt(cx: float, cy: float, r: float, pct: float) -> tuple[float, float]:
    a = math.pi * (1 - pct / 100)
    return cx + r * math.cos(a), cy - r * math.sin(a)


def _arc(cx, cy, r, p0, p1) -> str:
    x0, y0 = _pt(cx, cy, r, p0)
    x1, y1 = _pt(cx, cy, r, p1)
    return f"M{x0:.2f},{y0:.2f} A{r},{r} 0 0 1 {x1:.2f},{y1:.2f}"


def fuel_gauge(now: float, prev: float | None) -> str:
    cx, cy, r = 110, 104, 84
    zones = [(0, 15, "critical"), (15, 40, "serious"), (40, 60, "warning"), (60, 100, "good")]
    gap = 0.8
    track = "".join(
        f'<path d="{_arc(cx, cy, r, a + gap, b - gap)}" stroke="{STATUS[k]}" stroke-opacity=".22" '
        f'stroke-width="14" fill="none"/>' for a, b, k in zones)
    fill = "".join(
        f'<path d="{_arc(cx, cy, r, a + gap, min(b, now) - gap)}" stroke="{STATUS[k]}" stroke-width="14" fill="none"/>'
        for a, b, k in zones if now > a + 2 * gap)
    ticks = "".join(
        f'<line x1="{_pt(cx, cy, r - 12, p)[0]:.1f}" y1="{_pt(cx, cy, r - 12, p)[1]:.1f}" '
        f'x2="{_pt(cx, cy, r - 18, p)[0]:.1f}" y2="{_pt(cx, cy, r - 18, p)[1]:.1f}" stroke="var(--muted)" stroke-width="1.5"/>'
        for p in (25, 50, 75))

    def needle(p: float, cls: str) -> str:
        x, y = _pt(cx, cy, r - 22, p)
        return f'<line class="{cls}" x1="{cx}" y1="{cy}" x2="{x:.1f}" y2="{y:.1f}"/>'

    ghost = ""
    if prev is not None:
        ghost = f'<g><title>Yesterday {prev:.0f}%</title>{needle(prev, "needle ghost")}</g>'
    hx, hy = _pt(cx, cy, r - 30, 50)
    return Markup(f'<svg class="gauge" viewBox="0 0 220 122" role="img" aria-label="Health tank {now:.0f}% full'
            f'{f", yesterday {prev:.0f}%" if prev is not None else ""}">'
            f'{track}{fill}{ticks}'
            f'<text x="{cx - r}" y="{cy + 16}" class="gl" text-anchor="middle">E</text>'
            f'<text x="{cx + r}" y="{cy + 16}" class="gl" text-anchor="middle">F</text>'
            f'<text x="{hx:.0f}" y="{hy + 4:.0f}" class="gl" text-anchor="middle">½</text>'
            f'{ghost}<g><title>Today {now:.0f}%</title>{needle(now, "needle")}</g>'
            f'<circle cx="{cx}" cy="{cy}" r="6" class="hub"/></svg>')


def ring(score: float, level: str) -> str:
    r, c = 42, 2 * math.pi * 42
    return Markup(f'<svg class="ring" viewBox="0 0 104 104" role="img" aria-label="Readiness {score:.0f} of 100">'
            f'<circle cx="52" cy="52" r="{r}" stroke="var(--surface-2)" stroke-width="10" fill="none"/>'
            f'<circle cx="52" cy="52" r="{r}" stroke="{STATUS.get(level, ACCENT)}" stroke-width="10" fill="none" '
            f'stroke-linecap="round" stroke-dasharray="{c * score / 100:.1f} {c:.1f}" transform="rotate(-90 52 52)"/>'
            f'<text x="52" y="58" text-anchor="middle" class="ringv">{score:.0f}</text></svg>')


W, H, PAD = 220, 52, 4
_CLIP = 0


def _scale(vals, lo, hi, top=PAD, bot=H - PAD):
    span = (hi - lo) or 1.0
    return [bot - (v - lo) / span * (bot - top) for v in vals]


def spark_line(s: pd.Series, color: str, unit: str = "", fmt: str = "{:.0f}", band: tuple | None = None,
               ref: float | None = None, ref_label: str = "", in_band: str | None = None, band_pad: float = 0.0) -> str:
    """in_band: colour the line takes while inside `band` (done with a clip path, so crossings are exact).
    band_pad: widen the drawn band by this many px on each side."""
    s = s.dropna()
    if len(s) < 2:
        return Markup('<div class="spark empty">not enough data</div>')
    extra = [v for v in (band or ()) if v is not None] + ([ref] if ref is not None else [])
    lo, hi = min([s.min(), *extra]), max([s.max(), *extra])
    pad = (hi - lo) * 0.08 or 1
    lo, hi = lo - pad, hi + pad
    n = len(s)
    xs = [PAD + i * (W - 2 * PAD) / (n - 1) for i in range(n)]
    ys = _scale(s.values, lo, hi)
    parts = []
    clip = ""
    if band and None not in band:
        y1, y0 = _scale([band[1], band[0]], lo, hi)
        y1, y0 = y1 - band_pad, y0 + band_pad
        parts.append(f'<rect x="0" y="{y1:.1f}" width="{W}" height="{max(1, y0 - y1):.1f}" fill="{STATUS["good"]}" fill-opacity=".16"/>')
        if in_band:
            global _CLIP
            _CLIP += 1
            clip = f"band{_CLIP}"
            parts.append(f'<clipPath id="{clip}"><rect x="-5" y="{y1:.1f}" width="{W + 10}" height="{max(1, y0 - y1):.1f}"/></clipPath>')
    if ref is not None:
        (yr,) = _scale([ref], lo, hi)
        parts.append(f'<line x1="0" x2="{W}" y1="{yr:.1f}" y2="{yr:.1f}" stroke="{MUTED}" stroke-dasharray="3 3" stroke-width="1">'
                     f'<title>{esc(ref_label)}</title></line>')
    pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys, strict=True))
    area = f"{xs[0]:.1f},{H} {pts} {xs[-1]:.1f},{H}"
    parts.append(f'<polygon points="{area}" fill="{color}" fill-opacity=".12"/>')
    parts.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
    if clip:
        parts.append(f'<polyline points="{pts}" fill="none" stroke="{in_band}" stroke-width="2.5" stroke-linejoin="round" '
                     f'stroke-linecap="round" clip-path="url(#{clip})"/>')
    step = (W - 2 * PAD) / max(n - 1, 1)
    for x, (d, v) in zip(xs, s.items(), strict=True):  # wide invisible hit targets for hover
        parts.append(f'<rect x="{x - step / 2:.1f}" y="0" width="{step:.1f}" height="{H}" fill="transparent">'
                     f'<title>{d:%a %b %d}: {fmt.format(v)} {esc(unit)}</title></rect>')
    end_c = in_band if clip and band[0] <= s.iloc[-1] <= band[1] else color
    parts.append(f'<circle cx="{xs[-1]:.1f}" cy="{ys[-1]:.1f}" r="4" fill="{end_c}" stroke="var(--surface)" stroke-width="2"/>')
    return Markup(f'<svg class="spark" viewBox="0 0 {W} {H}" preserveAspectRatio="none">{"".join(parts)}</svg>')


def spark_bars(s: pd.Series, color: str | list[str], unit: str = "", fmt: str = "{:.0f}", ref: float | None = None,
               ref_label: str = "", label_fmt: str = "%a %b %d", lo: float = 0.0,
               labels: list[str] | None = None) -> str:
    """labels: per-bar hover text that replaces the formatted value."""
    if s.dropna().empty:
        return Markup('<div class="spark empty">not enough data</div>')
    vals = s.fillna(lo).values
    hi = max([*vals, ref or 0]) * 1.08 or 1
    n = len(s)
    slot = (W - 2 * PAD) / n
    bw = max(2.0, slot - 3)
    cols = color if isinstance(color, list) else [color] * n
    parts = []
    for i, ((d, v), c) in enumerate(zip(s.items(), cols, strict=True)):
        x = PAD + i * slot + (slot - bw) / 2
        if pd.isna(v):
            parts.append(f'<rect x="{x:.1f}" y="{H - 3}" width="{bw:.1f}" height="2" fill="{MUTED}" opacity=".4">'
                         f'<title>{d:{label_fmt}}: no data</title></rect>')
            continue
        (y,) = _scale([v], lo, hi, top=PAD, bot=H)
        h = max(2.0, H - y)
        parts.append(f'<path d="M{x:.1f},{H} V{H - h + 2:.1f} q0,-2 2,-2 h{bw - 4:.1f} q2,0 2,2 V{H} Z" fill="{c}">'
                     f'<title>{d:{label_fmt}}: {esc(labels[i]) if labels else fmt.format(v) + " " + esc(unit)}</title></path>')
    if ref is not None:
        (yr,) = _scale([ref], lo, hi, top=PAD, bot=H)
        parts.append(f'<line x1="0" x2="{W}" y1="{yr:.1f}" y2="{yr:.1f}" stroke="var(--text-2)" stroke-dasharray="3 3" stroke-width="1">'
                     f'<title>{esc(ref_label)}</title></line>')
    return Markup(f'<svg class="spark" viewBox="0 0 {W} {H}" preserveAspectRatio="none">{"".join(parts)}</svg>')

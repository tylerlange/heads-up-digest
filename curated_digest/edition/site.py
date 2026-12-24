"""The render stage. Stored cards plus a theme in, a dict of files out.

R3: a renderer must not fetch, judge or deliver. This reads the manifest and
the stored cards from one edition directory and nothing else: no writer runs,
no network is touched, no file is written. publish.py delivers the result.

One HTML file per screen, plain links (a paper-like display's browser repaints
whole pages cleanly and scrolls badly). Block markup is generated here with
stable class names; a theme supplies page skeletons (string.Template files),
theme.css and, optionally, edition.js. See theme/README.md for the contract.

The pages work with no script at all (R55: no external request, one same-origin script). One
first-party file, edition.js, is an enhancement: it records an answer in place.
Every page names it with a script tag and a meta Content-Security-Policy that
allows scripts from this origin only, both added to the finished page here, so a
theme needs no placeholder. No page has inline script or an event handler attribute, and
nothing from a card is ever put in script.

The same script turns pages (swipe, prefetch), checks `stamp.json` for a
newer build and reports dwell time. For that every page's `<html>` tag carries
`data-edition-date`, `data-page` and `data-page-hash`, and `stamp.json` lists the
same hashes, so the script reads data and never text from a card.

An `ask` block renders its answers to `<answers_base>/<token>/<answer id>`
when a live token exists, and as plain text otherwise. A live answer is a
one-button POST form, so one tap records (a link would need a second page load
on the confirm page). The renderer never mints; it is handed a lookup function.
The end page's feedback is one toggle ask per channel (see `_feedback`).
A screen with `react` ends in one compact "More like this" / "Not for me" row
(see `_react`), a one-tap form like any ask, drawn only when answers are on.

With answers enabled, every page ends with a decorative 1x1 image that
reports the page load to `<answers_base>/v/<edition date>/<page slug>`.

R29/R31: card text is untrusted. Every piece of it goes through `_e`, and a
url is re-checked here even though card.validate already rejected a bad one,
because the stored file is read back from disk. Nothing from a card is ever
emitted as markup.
"""
import dataclasses
import functools
import hashlib
import itertools
import html
import json
import math
import re
from datetime import date as _date, datetime
from pathlib import Path
from string import Template
from typing import NamedTuple

from . import answers as answersmod
from . import card as cardmod
from .channels import ACCENTS, LEGACY_ACCENT_RE

SKELETONS = ("home.html", "screen.html", "end.html")
NUM_RE = re.compile(r"[+\-\u2212]?[$\u20ac\u00a3]?\d[\d,]*(\.\d+)?\s?(%|pt|bp|x|[kKmMbB])?")
TOKEN_RE = re.compile(r"[0-9a-f]{32}")
# Stored cards were validated against the channel's own limits at build time;
# the renderer only needs to bound what it will read back.
READ_LIMITS = {"max_screens": 6, "max_blocks_per_screen": 200,
               "max_chars_per_screen": 50_000}


class ThemeError(ValueError):
    """The theme is missing a file or uses a placeholder the renderer does
    not provide."""


def _e(text) -> str:
    return html.escape(str(text), quote=True)


def _lines(text) -> str:
    return "<br>".join(_e(ln) for ln in text.split("\n"))


def _href(url):
    """An escaped url, or None if it is not plain http(s)."""
    return _e(url) if cardmod.URL_RE.fullmatch(url or "") else None


def _tone(tone) -> str:
    """A class for a card's tone, from the closed set only."""
    return f" tone-{tone}" if tone in cardmod.TONES else ""


def _row(i) -> str:
    """A list row is one block. A linked row is a single anchor around the
    whole text, so the entire row is the tap target."""
    href = _href(i.url) if i.url else None
    if href is None:
        return f'<span class="row">{_e(i.text)}</span>'
    return (f'<a class="row" href="{href}" rel="noopener noreferrer">'
            f'{_e(i.text)}</a>')


ARROWS = {"up": "\u25b2", "down": "\u25bc", "flat": "\u2013"}


def _dir_cls(d) -> str:
    return f"dir-{d}" if d in cardmod.DIRS else ""


def _ct(tone) -> str:
    """The colour class of a chart, from the closed set only. A chart is
    neutral (black) unless its producer states `good` or `bad`; the direction of
    the numbers never picks a colour."""
    return f"ct-{tone}" if tone in cardmod.CHART_TONES else "ct-neutral"


def _chip(d, text, label=None, tone=None) -> str:
    """Arrow glyph plus text; the arrow carries direction without colour.
    `d` was stated by the card's producer and is never guessed from `text`.
    Colour comes from `tone`, not from `d`."""
    lab = f' <span class="chip-label">{_e(label)}</span>' if label else ""
    return (f'<span class="chip {_ct(tone)} {_dir_cls(d)}"><span class="chip-arrow" aria-hidden="true">'
            f'{ARROWS.get(d, "")}</span> {_e(text)}{lab}</span>')


def _n(v) -> str:
    """A coordinate: the renderer formats every number it draws."""
    out = f"{round(float(v), 2):.2f}".rstrip("0").rstrip(".")
    return "0" if out in ("-0", "") else out


def _label_num(v) -> str:
    """A number shown as text: 2 decimals at most, thousands separators."""
    out = f"{round(float(v), 2):,.2f}".rstrip("0").rstrip(".")
    return "0" if out in ("-0", "") else out


def _trend(values) -> str:
    """A series' own direction, computed from the numbers (last vs first)."""
    return "up" if values[-1] > values[0] else "down" if values[-1] < values[0] else "flat"


def _spark_svg(values, w, h, pad, cls, label, *, dot=4.5, decor=False, stretch=False) -> str:
    """The small sparkline of a quotes row: one polyline in a fixed viewBox,
    last point marked, no axes, no text. Card text reaches the SVG only through
    `_e` in aria-label. The full chart of a `spark` block is `_spark_chart`.
    A tinted area under the line (a dotted start-value line was tried and
    dropped at the design gate: five stacked rows of hairlines read as noise).
    `decor` is for the front page's mini trends (tile.trend): the row already
    states the fact in text, so the svg is hidden from readers and carries no
    label. `stretch` is for a sparkline that grows with its row (quotes): the plot is stretched
    to its box (preserveAspectRatio="none"), so the last point is a round-capped stroke of no
    length that the stylesheet keeps round, not a circle that would be drawn as an ellipse."""
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    n = len(values)
    pts = []
    for i, v in enumerate(values):
        x = pad + (w - 2 * pad) * i / (n - 1)
        y = h / 2 if hi == lo else pad + (h - 2 * pad) * (1 - (v - lo) / span)
        pts.append((x, y))
    line = " ".join(f"{_n(x)},{_n(y)}" for x, y in pts)
    base = _n(h - pad)
    area = f"{line} {_n(pts[-1][0])},{base} {_n(pts[0][0])},{base}"
    aria = (' aria-hidden="true"' if decor else
            f' role="img" aria-label="{_e(f"{label}: from {_label_num(values[0])} to {_label_num(values[-1])}")}"')
    end = f"{_n(pts[-1][0])},{_n(pts[-1][1])}"
    mark = (f'<polyline class="spark-pip-halo" points="{end} {end}"/><polyline class="spark-pip" points="{end} {end}"/>'
            if stretch else f'<circle class="spark-dot" cx="{_n(pts[-1][0])}" cy="{_n(pts[-1][1])}" r="{dot}"/>')
    fit = ' preserveAspectRatio="none"' if stretch else ""
    return (f'<svg class="{cls}" viewBox="0 0 {w} {h}"{fit}{aria} focusable="false">'
            f'<polygon class="spark-area" points="{area}"/>'
            f'<polyline class="spark-line" points="{line}"/>{mark}</svg>')


def _quotes(b) -> str:
    rows = []
    for i in b.items:
        chips = "".join(_chip(c.dir, c.text, c.label, c.tone) for c in i.changes)
        spark = (_spark_svg(i.spark, 120, 48, 6,
                              f"spark q-spark {_ct(i.tone)} {_dir_cls(_trend(i.spark))}", i.name,
                              stretch=True)
                 if i.spark else "")
        rows.append(
            f'<li class="q{" q-nospark" if not spark else ""}">'
            f'<span class="q-name">{_e(i.name)}</span>'
            f'<span class="q-value">{_e(i.value)}</span>'
            + (f'<span class="q-changes">{chips}</span>' if chips else "")
            + spark + "</li>")
    # 4 or more rows use the compact band.
    cls = "b-quotes q-compact" if len(b.items) >= 4 else "b-quotes"
    if len(b.items) >= 4 and not any(i.changes for i in b.items):
        cls += " q-bare"     # its rows are shorter, so the stylesheet lets them grow less
    return f'<ul class="{cls}">{"".join(rows)}</ul>'


RW_SPARK = (72, 26, 3)


def _date_cell(label) -> str:
    """A dated row's left column: the first word over the rest ("Sat" over "20 Dec")."""
    day, _, date = label.partition(" ")
    return (f'<span class="rw-date"><span class="rw-day">{_e(day)}</span>'
            f'<span class="rw-num">{_e(date)}</span></span>')


def _rows_block(b) -> str:
    """The `rows` block: a stack of status lines, each a small-caps label over a
    sentence with an optional tag at the right. `tone` is the closed set (strong,
    quiet): strong is a bold sentence, quiet a regular one. A row whose `goto` the
    renderer matched to a page (`href`) is one link, and its tag has a full line: that is
    something to tap. Every other tag is dashed and inert, so a row without a page
    to go to reads as plain text. An `accent` adds the front index's colour bar at
    the left; a `trend` is a small sparkline in the tag's place; a dated block swaps
    each label for a left date column."""
    out = []
    for i in b.items:
        cls = "rw" + (f" rw-{i.tone}" if i.tone in cardmod.ROW_TONES else "")
        bar = ""
        if i.accent in cardmod.ROW_ACCENTS:
            cls += f" rw-acc tile-{i.accent}"
            bar = '<span class="rw-bar" aria-hidden="true"></span>'
        if i.trend:
            tail = _spark_svg(i.trend, *RW_SPARK, "spark rw-spark", i.label, dot=3)
        else:
            tail = f'<span class="rw-tag">{_e(i.tag)}</span>' if i.tag else ""
        if b.dated:
            cls += " rw-dated"
            body = f'{_date_cell(i.label)}<span class="rw-body"><span class="rw-text">{_e(i.text)}</span></span>'
        else:
            body = (f'<span class="rw-body"><span class="rw-label">{_e(i.label)}</span>'
                    f'<span class="rw-text">{_e(i.text)}</span></span>')
        inner = f"{bar}{body}{tail}"
        href = _e(i.href) if i.href and _SAFE_PAGE.fullmatch(i.href) else None
        out.append(f'<li><a class="{cls}" href="{href}">{inner}</a></li>' if href
                   else f'<li><div class="{cls}">{inner}</div></li>')
    return f'<ul class="b-rows">{"".join(out)}</ul>'


_SAFE_PAGE = re.compile(r"[a-z0-9][a-z0-9-]*\.html(?:#[a-z0-9-]+)?")


BAR_W, BAR_H, BAR_PAD = 180, 36, 3


def _bar_row(it, lo, hi, base, unit) -> str:
    """One bar in its own SVG, all rows on the block's shared scale (lo, hi).
    The value is a text cell beside the svg, not drawn at the bar end, so a
    label can never collide with a bar; every bar is the same height and the
    zero line is always drawn."""
    x0, x1 = BAR_PAD, BAR_W - BAR_PAD
    span = (hi - lo) or 1.0
    px = lambda v: x0 + (x1 - x0) * (v - lo) / span
    zero = px(0)
    end = px(it.value)
    left, right = min(zero, end), max(zero, end)
    wid = max(right - left, 3.0)  # a zero value still leaves a visible stub
    if it.value >= 0:
        right = left + wid
    else:
        left = right - wid
    tone = _bar_tone(it.tone)
    cls = f"bar-rect {tone}".strip()
    if it.value < 0:
        cls += " bar-neg"
    parts = [f'<rect class="{cls}" x="{_n(left)}" y="7" width="{_n(right - left)}" height="{BAR_H - 14}"/>']
    if it.value < 0:  # hatching survives greyscale: white stripes inside the bar
        x = left + 4
        while x + 3 < right - 2:
            parts.append(f'<rect class="bar-gap" x="{_n(x)}" y="10" width="3" height="{BAR_H - 20}"/>')
            x += 8
    parts.append(f'<line class="bar-zero" x1="{_n(zero)}" y1="0" x2="{_n(zero)}" y2="{BAR_H}"/>')
    if base is not None:
        bx = px(base)
        parts.append(f'<line class="bar-base" x1="{_n(bx)}" y1="1" x2="{_n(bx)}" y2="{BAR_H - 1}"/>')
    shown = it.text if it.text is not None else (
        _label_num(it.value) + (f" {unit}" if unit else ""))
    aria = f"{it.label}: {shown}"
    return (f'<li class="bar"><span class="bar-label">{_e(it.label)}</span>'
            f'<svg class="bar-svg" viewBox="0 0 {BAR_W} {BAR_H}" preserveAspectRatio="none" '
            f'role="img" aria-label="{_e(aria)}" focusable="false">{"".join(parts)}</svg>'
            f'<span class="bar-value" aria-hidden="true">{_e(shown)}</span></li>')


def _bar_tone(tone) -> str:
    """A class for a bar's tone, from the closed set only (plus neutral)."""
    return f"tone-{tone}" if tone in cardmod.BAR_TONES else ""


def _bar_axis(lo, hi) -> str:
    """A closing row that names the zero line, so the reader can tell what
    the bars are measured from. No viewBox: the "0" sits at a percentage of the
    width, so it stays aligned with the stretched bars and is never stretched."""
    span = (hi - lo) or 1.0
    zero = 100 * (BAR_PAD + (BAR_W - 2 * BAR_PAD) * (0 - lo) / span) / BAR_W
    return ('<li class="bar bar-axis" aria-hidden="true"><span class="bar-label"></span>'
            '<svg class="bar-axis-svg" height="22" focusable="false">'
            f'<text class="bar-axis-text" x="{_n(zero)}%" y="17" text-anchor="middle">0</text></svg>'
            '<span class="bar-value"></span></li>')


def _bars(b) -> str:
    vals = [i.value for i in b.items]
    if b.baseline is not None:
        vals.append(b.baseline)
    lo, hi = min(0, min(vals)), max(0, max(vals))
    head = ""
    if b.title or b.unit:
        if b.title:
            unit = f' <span class="chart-unit">({_e(b.unit)})</span>' if b.unit else ""
            text = f'{_e(b.title)}{unit}'
        else:
            text = f'<span class="chart-unit">In {_e(b.unit)}</span>'
        head = f'<p class="chart-title">{text}</p>'
    rows = "".join(_bar_row(i, lo, hi, b.baseline, b.unit) for i in b.items)
    return (f'<div class="b-bars">{head}<ul class="bar-list">{rows}'
            f'{_bar_axis(lo, hi)}</ul></div>')


# The spark chart's height is the theme's to choose, not the width's. Three
# SVGs sit side by side in a grid: a left strip with the axis labels, the plot
# (stretched across the width and the height with preserveAspectRatio="none",
# every stroke non-scaling) and a right strip with the last value. Text lives only
# in the strips, an overlay with no viewBox and an x-label row, never in the
# stretched plot, and every vertical position of it is a percentage of the chart
# height (plus a 5px offset to the baseline), so the chart can grow to fill
# spare screen height and the labels stay on their marks.
SPARK_VW, SPARK_VH = 300, 100   # the plot's own units; stretched to the grid cell
SPARK_TOP, SPARK_BOTTOM = 8, 92
SPARK_PX = 150                  # the chart's budgeted height (see _geom); the theme lets it grow to twice this
SPARK_MAX_PX = 2 * SPARK_PX     # theme.css .spark-big max-height
SPARK_XROW = 22                 # px, the row of start and end labels when given


SPARK_TICK_LEN = 4              # An x tick mark, in plot units up from the axis
SPARK_LABEL_GAP = 18            # % of the width an x tick label keeps from the end labels and from each other
SPARK_NOTE_GAP = 25             # % of the width; a band label this close to the mark label is dropped
SPARK_CHAR_PCT = 4.5            # A 16px label character as % of the plot width, estimated for a 360px phone
SPARK_PAD_PCT = 2               # Clear space kept between two labels, same unit


def _spark_px(at, n) -> float:
    """The plot x (in viewBox units) of a position along the series."""
    return 4 + (SPARK_VW - 8) * at / (n - 1)


def _spark_pct(at, n) -> float:
    """The same position as a percentage of the chart's width, for the
    overlay and the x-label row (no viewBox, so they are positioned by percent)."""
    return _spark_px(at, n) / SPARK_VW * 100


SPARK_HATCH = 6                 # Px between the band's 45-degree hatch lines
SPARK_HIGH_PCT = 45             # A label whose stretch of line reaches the top 45% of the plot goes to the bottom
SPARK_NOTE_LOW = 14             # A bottom label's baseline, % up from the plot's bottom edge (just above the axis)


def _spark_line_top(pts, a_pct, b_pct) -> float:
    """The smallest y (plot units, 0 at the top) the polyline reaches between
    two x positions given as % of the width; interpolated at the ends, vertices
    between them counted."""
    a, b = sorted((a_pct / 100 * SPARK_VW, b_pct / 100 * SPARK_VW))
    a, b = max(a, pts[0][0]), min(b, pts[-1][0])
    if a > b:   # the stretch is past the line's ends: the nearest point
        a = b = min(max(a, pts[0][0]), pts[-1][0])
    def at(x):
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if x0 <= x <= x1:
                return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
        return pts[-1][1]
    return min([at(a), at(b)] + [py for px, py in pts if a <= px <= b])


def _spark_line_span(pts, a_pct, b_pct):
    """The smallest and largest y (plot units, 0 at the top) the polyline
    reaches between two x positions given as % of the width. The same walk as
    `_spark_line_top`, with both ends of it."""
    a, b = sorted((a_pct / 100 * SPARK_VW, b_pct / 100 * SPARK_VW))
    a, b = max(a, pts[0][0]), min(b, pts[-1][0])
    if a > b:
        a = b = min(max(a, pts[0][0]), pts[-1][0])
    def at(x):
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if x0 <= x <= x1:
                return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
        return pts[-1][1]
    ys = [at(a), at(b)] + [py for px, py in pts if a <= px <= b]
    return min(ys), max(ys)


# Where the "usual <value>" label goes. Boxes are in plot units, taken as
# about 1px per unit (the plot is at least 96px tall, so a taller chart only adds
# clearance): a 16px label is 13 above its baseline and 4 below it, plus a pad.
SPARK_USUAL_ABOVE_DY, SPARK_USUAL_BELOW_DY = -6, 19   # baseline offsets from the usual line, px
SPARK_TEXT_UP, SPARK_TEXT_DOWN, SPARK_TEXT_PAD = 13, 4, 2
SPARK_USUAL_CLEAR = 6           # The least gap, plot units, between the usual label and the data line to count as clear
SPARK_LEFT_DX = 6               # A left-end label's inset from the plot's left edge, px
# A left-end label's width, % of the plot width, is its text plus the inset; the
# inset in % is taken as SPARK_LEFT_DX / 3 (a 360px phone's plot is about 300px wide
# less the strips, so 6px is about 2%).
SPARK_MARK_LINE_PCT = 1.5       # Half the width, % of the plot width, a mark's vertical rule keeps clear
SPARK_GUTTER_LINES = 34         # Height, px, of the two-line "usual / value" label in the right strip
# The y box of a band or mark label, plot units: [top, bottom] note, i.e. y="4%" dy="12"
# (baseline 16) or y=86% dy="-4" (baseline 82, SPARK_NOTE_LOW 14 up from the plot's foot).
SPARK_NOTE_Y = {False: (3, 20), True: (69, 86)}


def _spark_usual_place(pts, uy, text, obstacles):
    """Choose where the "usual" label goes, deterministically. Candidates, in
    order, are above and below the dashed line at the plot's right end, then at its
    left end. Each is scored by its gap to the data line over the label's x span (the
    line's whole y-range there, so a line crossing the label counts as touching it)
    and is valid only if it stays inside the plot (0 to SPARK_BOTTOM, above the x
    labels), keeps SPARK_USUAL_CLEAR units from the line and clears `obstacles`
    (x0, x1 in % of the width, y0, y1 in plot units: the mark and band labels, the
    mark's rule and the band). The valid side with the larger gap wins, above on a
    tie; the left end is tried only when neither right-end side is valid. When no
    candidate is valid, returns None: the label goes in the right strip instead
    (`_spark_usual_gutter`), which is outside the plot and so never out of bounds.
    Returns (x, dx, anchor, dy) or None."""
    w = len(text) * SPARK_CHAR_PCT
    def cand(left, dy):
        x0, x1 = (0, w + SPARK_LEFT_DX / 3) if left else (100 - w, 100)
        y0, y1 = uy + dy - SPARK_TEXT_UP, uy + dy + SPARK_TEXT_DOWN
        lo, hi = _spark_line_span(pts, x0, x1)
        gap = max(y0 - hi, lo - y1)
        ok = y0 >= 0 and y1 <= SPARK_BOTTOM and gap >= SPARK_USUAL_CLEAR and all(
            not (x0 < ox1 and ox0 < x1) or y0 >= oy1 + SPARK_TEXT_PAD or y1 <= oy0 - SPARK_TEXT_PAD
            for ox0, ox1, oy0, oy1 in obstacles)
        return ok, gap, (("0", SPARK_LEFT_DX, "start") if left else ("100", 0, "end")), dy
    for left in (False, True):
        good = [c for c in (cand(left, dy) for dy in (SPARK_USUAL_ABOVE_DY, SPARK_USUAL_BELOW_DY)) if c[0]]
        if good:
            c = max(good, key=lambda c: c[1])   # max keeps the first (above) on a tie
            return c[2][0], c[2][1], c[2][2], c[3]
    return None


def _spark_usual_gutter(uy, ly):
    """The offset (px from the usual line to the top of the two-line label) in
    the right strip that keeps the label off the last value's own text (`ly`, plot
    units): centred on the line if that clears, else above, else below, else the one
    with the most room. Every option is first clamped so the whole box stays inside
    the chart (0 to 100), so the result is never out of bounds."""
    lo_t, hi_t = math.ceil(-uy), math.floor(100 - SPARK_GUTTER_LINES - uy)   # whole px
    def gap(t):
        return max(uy + t - (ly + 9), (ly - 9) - (uy + t + SPARK_GUTTER_LINES))
    opts = [min(max(t, lo_t), hi_t) for t in (-SPARK_GUTTER_LINES // 2, -SPARK_GUTTER_LINES - 4, 4)]
    for t in opts:
        if gap(t) >= SPARK_TEXT_PAD:
            return t
    return max(opts, key=gap)


def _nice_step(span) -> float:
    """The smallest 1, 2, 2.5, 5 or 10 times a power of ten that is at least a
    quarter of `span`: the tick step of an axis that carries about four intervals."""
    want = span / 4
    exp = math.floor(math.log10(want))
    for m in (1, 2, 2.5, 5, 10):
        step = m * 10 ** exp
        if step >= want * (1 - 1e-9):
            return step
    return 10 ** (exp + 1)


def _nice_range(lo, hi):
    """`lo` and `hi` widened to whole multiples of a nice step, so the axis labels
    read as round numbers (536.8 reads 540). A flat series is returned as it is."""
    if hi <= lo:
        return lo, hi
    step = _nice_step(hi - lo)
    places = max(0, 1 - math.floor(math.log10(step)))
    nlo = round(math.floor(lo / step + 1e-9) * step, places)
    nhi = round(math.ceil(hi / step - 1e-9) * step, places)
    return min(nlo, lo), max(nhi, hi)       # the snap tolerance never leaves a point off the scale


def _spark_mid(lo, hi):
    """The scale's midpoint, rounded to the precision of the end labels (a
    17.5 between 14 and 21 reads 18, a 17.05 between 14 and 20.1 reads 17.1, half
    up). The gridline is drawn at the rounded value, so the label sits on its line."""
    places = max(len(t.split(".")[1]) if "." in t else 0 for t in (_label_num(lo), _label_num(hi)))
    q = 10 ** places
    return math.floor((lo + hi) / 2 * q + 0.5) / q


def _spark_chart(b) -> str:
    """The `spark` block's chart. A left axis with the low and high of the
    scale labelled at its two ends, a baseline, the line with its last point
    marked and labelled, an optional dashed `usual` reference line labelled
    "usual <value>" at its right end, and optional `x_start` / `x_end` labels under
    the ends. Every stroke is 2px or more and black or the tone colour; meaning
    rests on position and text, not colour. Numbers are formatted here; card text
    reaches the SVG only as escaped text.
    A tinted area under the line and a hairline at the scale's midpoint with
    its own label, always; and the optional `x_ticks` (marks on the bottom axis,
    labels in the x row), `band` (a shaded, dash-edged x range) and `mark` (a solid
    vertical rule), each with a label in the overlay or the x row. Text still never
    sits in the stretched plot."""
    vals = list(b.values)
    scale = vals + ([b.usual] if b.usual is not None else [])
    lo, hi = _nice_range(min(scale), max(scale))
    span = (hi - lo) or 1.0
    top, bottom = SPARK_TOP, SPARK_BOTTOM
    lo_t, hi_t, last_t = _label_num(lo), _label_num(hi), _label_num(vals[-1])
    mid = _spark_mid(lo, hi)
    mid_t = _label_num(mid)
    # One test for the line, the tick and the label: the rounded midpoint must sit
    # strictly inside the scale (a sub-precision span rounds it outside) and say
    # something the end labels do not.
    # A `usual` line is the chart's reference; a second, arbitrary level beside it
    # reads as two references (design gate 2026-12-13), so no midpoint then.
    show_mid = b.usual is None and lo < mid < hi and mid_t not in (hi_t, lo_t)
    y = lambda v: (top + bottom) / 2 if hi == lo else top + (bottom - top) * (1 - (v - lo) / span)
    n = len(vals)
    pts = [(_spark_px(i, n), y(v)) for i, v in enumerate(vals)]
    line = " ".join(f"{_n(px)},{_n(py)}" for px, py in pts)
    area = f"{line} {_n(pts[-1][0])},{bottom} {_n(pts[0][0])},{bottom}"
    lx, ly = pts[-1]
    # left strip: tick marks and the scale's ends (percent y, 5px down to the baseline)
    lw = 10 * max(len(lo_t), len(hi_t), len(mid_t) if show_mid else 0) + 14
    left = []
    if hi == lo:   # a flat series has one level: one label, on the line
        left.append(f'<text class="spark-tick" x="{lw - 8}" y="50%" dy="5" text-anchor="end">{_e(hi_t)}</text>')
    else:
        for yy, t, v in ((top, hi_t, hi), (bottom, lo_t, lo)):
            left.append(f'<line class="spark-axis" x1="{lw - 5}" y1="{yy}%" x2="{lw}" y2="{yy}%"/>')
            # When the last point is this end of the scale, its own
            # label already says the number at the same height; the axis keeps only the tick.
            if not (vals[-1] == v and last_t == t):
                left.append(f'<text class="spark-tick" x="{lw - 8}" y="{yy}%" dy="5" text-anchor="end">{_e(t)}</text>')
        my = y(mid)   # the rounded midpoint, a hair off the plot's middle at most
        if show_mid:
            left.append(f'<line class="spark-axis" x1="{lw - 5}" y1="{_n(my)}%" x2="{lw}" y2="{_n(my)}%"/>')
            left.append(f'<text class="spark-tick" x="{lw - 8}" y="{_n(my)}%" dy="5" '
                        f'text-anchor="end">{_e(mid_t)}</text>')
    # plot, bottom to top: gridline, band, area, axes, usual, ticks, mark, line, dot
    plot = []
    if show_mid:
        plot.append(f'<line class="spark-grid" x1="0" y1="{_n(y(mid))}" '
                    f'x2="{SPARK_VW}" y2="{_n(y(mid))}"/>')
    over = []   # overlay text, positioned by percent
    band, mark = b.band, b.mark
    gutter = ""
    obstacles = []   # (x0 %, x1 %, y0, y1) the usual label must clear: band and mark labels, the band, the mark's rule
    if band:
        obstacles.append((_spark_pct(band["from"], n), _spark_pct(band["to"], n), 0, bottom))
        x1, x2 = _spark_px(band["from"], n), _spark_px(band["to"], n)
        plot.append(f'<rect class="spark-band" x="{_n(x1)}" y="0" width="{_n(x2 - x1)}" height="{bottom}"/>')
        plot.append(f'<line class="spark-band-edge" x1="{_n(x1)}" y1="0" x2="{_n(x1)}" y2="{bottom}"/>')
        plot.append(f'<line class="spark-band-edge" x1="{_n(x2)}" y1="0" x2="{_n(x2)}" y2="{bottom}"/>')
    plot.append(f'<polygon class="spark-area" points="{area}"/>')
    hatch = ""
    if band:   # A hatch under the plot, in px (the plot is stretched, so it cannot hold one)
        hid = "spark-hatch-" + hashlib.sha1(repr((b.values, band, n)).encode()).hexdigest()[:8]
        h1, h2 = _spark_pct(band["from"], n), _spark_pct(band["to"], n)
        hatch = ('<svg class="spark-hatch" aria-hidden="true" focusable="false">'
                 f'<defs><pattern id="{hid}" width="{SPARK_HATCH}" height="{SPARK_HATCH}" '
                 f'patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
                 f'<line class="spark-hatch-line" x1="0" y1="0" x2="0" y2="{SPARK_HATCH}"/></pattern></defs>'
                 f'<rect x="{_n(h1)}%" y="0" width="{_n(h2 - h1)}%" height="{bottom}%" fill="url(#{hid})"/></svg>')
    plot += [f'<line class="spark-axis" x1="1" y1="{top}" x2="1" y2="{bottom}"/>',
             f'<line class="spark-axis" x1="0" y1="{bottom}" x2="{SPARK_VW}" y2="{bottom}"/>']
    if b.usual is not None:
        uy = y(b.usual)
        plot.append(f'<line class="spark-usual" x1="0" y1="{_n(uy)}" x2="{SPARK_VW}" y2="{_n(uy)}"/>')
    for t in b.x_ticks or ():
        tx = _n(_spark_px(t["at"], n))
        plot.append(f'<line class="spark-xtick" x1="{tx}" y1="{bottom - SPARK_TICK_LEN}" x2="{tx}" y2="{bottom}"/>')
    if mark:
        mx = _n(_spark_px(mark["at"], n))
        plot.append(f'<line class="spark-mark" x1="{mx}" y1="0" x2="{mx}" y2="{bottom}"/>')
    plot.append(f'<polyline class="spark-line" points="{line}"/>')
    # a zero-length line with a round cap is a dot that no stretching can squash
    plot.append(f'<line class="spark-dot" x1="{_n(lx)}" y1="{_n(ly)}" x2="{_n(lx)}" y2="{_n(ly)}"/>')
    # band and mark labels sit inside the plot, in the overlay. A mark label
    # hangs off its rule on the side with room; a band label is centred on its band
    # but kept inside the plot. Each goes at the top, or at the bottom just above the
    # axis when the line runs through the top SPARK_HIGH_PCT of the plot anywhere
    # under the label (a label on the line is unreadable). A band label is dropped
    # when the mark label is on the same side and within 25% of the width or would
    # overlap it (estimated extents).
    def note(x_attr, text, anchor, high, dx=0):
        yy = f'y="{100 - SPARK_NOTE_LOW}%" dy="-4"' if high else 'y="4%" dy="12"'
        dxa = f' dx="{dx}"' if dx else ""
        return (f'<text class="spark-note" x="{x_attr}%" {yy}{dxa} text-anchor="{anchor}">'
                f'{_e(text)}</text>')
    mark_pct = _spark_pct(mark["at"], n) if mark else None
    mark_ext = mark_high = None
    if mark:
        mw = len(mark["label"]) * SPARK_CHAR_PCT
        right_side = mark_pct > 70 or mark_pct + SPARK_PAD_PCT + mw > 100
        mark_ext = ((mark_pct - SPARK_PAD_PCT - mw, mark_pct) if right_side
                    else (mark_pct, mark_pct + SPARK_PAD_PCT + mw))
        mark_high = _spark_line_top(pts, *mark_ext) < SPARK_HIGH_PCT
    if band and band.get("label"):
        bw = min(len(band["label"]) * SPARK_CHAR_PCT, 100)
        centre = (_spark_pct(band["from"], n) + _spark_pct(band["to"], n)) / 2
        centre = min(max(centre, bw / 2), 100 - bw / 2)
        band_high = _spark_line_top(pts, centre - bw / 2, centre + bw / 2) < SPARK_HIGH_PCT
        clash = mark and band_high == mark_high and (
            abs(centre - mark_pct) <= SPARK_NOTE_GAP
            or (centre - bw / 2 < mark_ext[1] + SPARK_PAD_PCT
                and centre + bw / 2 > mark_ext[0] - SPARK_PAD_PCT))
        if not clash:
            over.append(note(_n(centre), band["label"], "middle", band_high))
            obstacles.append((centre - bw / 2, centre + bw / 2) + SPARK_NOTE_Y[band_high])
    if mark:
        over.append(note(_n(mark_pct), mark["label"], "end" if right_side else "start", mark_high,
                         -4 if right_side else 4))
        obstacles.append(mark_ext + SPARK_NOTE_Y[mark_high])
        obstacles.append((mark_pct - SPARK_MARK_LINE_PCT, mark_pct + SPARK_MARK_LINE_PCT, 0, bottom))
    if b.usual is not None:
        # Above or below the dashed line, at its right end unless that is crowded
        # (it used to sit on the side the series' last third was farther from, which put
        # it on the data line when the line crossed there).
        utext = f"usual {_label_num(b.usual)}"
        uyv = y(b.usual)
        place = _spark_usual_place(pts, uyv, utext, obstacles)
        if place:
            ux, udx, uanchor, udy = place
            udxa = f' dx="{udx}"' if udx else ""
            over.insert(0, f'<text class="spark-note" x="{ux}%" y="{_n(uyv)}%" dy="{udy}"{udxa} '
                           f'text-anchor="{uanchor}">{_e(utext)}</text>')
        else:   # crowded everywhere in the plot: two lines in the right strip, beside the line's end
            gt = _spark_usual_gutter(uyv, ly)
            gutter = (f'<text class="spark-note spark-usual-gutter" x="6" y="{_n(uyv)}%" dy="{gt + 13}">usual</text>'
                      f'<text class="spark-note spark-usual-gutter" x="6" y="{_n(uyv)}%" dy="{gt + 30}">'
                      f'{_e(_label_num(b.usual))}</text>')
    over = ('<svg class="spark-over" aria-hidden="true" focusable="false">' + "".join(over) + '</svg>'
            if over else "")
    rw = 10 * max(len(last_t), len(_label_num(b.usual)) if gutter else 0, 5 if gutter else 0) + 16
    right = f'<text class="spark-last" x="6" y="{_n(ly)}%" dy="5">{_e(last_t)}</text>' + gutter
    xrow = ""
    if b.x_start or b.x_end or b.x_ticks:
        xs = f'<text class="spark-x" x="0" y="17">{_e(b.x_start)}</text>' if b.x_start else ""
        xe = (f'<text class="spark-x" x="100%" y="17" text-anchor="end">{_e(b.x_end)}</text>'
              if b.x_end else "")
        # A tick label keeps clear of the end labels and of the one before it (the
        # tick mark itself stays, it is in the plot). At least 18% of the width
        # from each, and never overlapping their estimated extent: a 7-character end
        # label is about a third of a 360px phone's plot.
        ext = lambda label: len(label) * SPARK_CHAR_PCT
        kept, xt = [], ""
        for t in sorted(b.x_ticks or (), key=lambda t: t["at"]):
            half = ext(t["label"]) / 2
            # the label's centre keeps its estimated extent inside the plot (a tick
            # at either end of the series would otherwise hang off the chart)
            c = min(max(_spark_pct(t["at"], n), half), 100 - half) if half < 50 else 50
            if b.x_start and (c < SPARK_LABEL_GAP or c - half < ext(b.x_start) + SPARK_PAD_PCT):
                continue
            if b.x_end and (100 - c < SPARK_LABEL_GAP or c + half > 100 - ext(b.x_end) - SPARK_PAD_PCT):
                continue
            if any(c - k < max(SPARK_LABEL_GAP, half + kh + SPARK_PAD_PCT) for k, kh in kept):
                continue
            kept.append((c, half))
            xt += f'<text class="spark-x" x="{_n(c)}%" y="17" text-anchor="middle">{_e(t["label"])}</text>'
        xrow = (f'<svg class="spark-xrow" height="{SPARK_XROW}" aria-hidden="true" '
                f'focusable="false">{xs}{xt}{xe}</svg>')
    aria = (f"{b.label}: from {_label_num(vals[0])} to {_label_num(vals[-1])}, "
            f"low {lo_t}, high {hi_t}"
            + (f", usual {_label_num(b.usual)}" if b.usual is not None else "")
            + (f", {b.x_start} to {b.x_end}" if b.x_start and b.x_end else "")
            + (f", band {band['label']}" if band and band.get("label") else "")
            + (f", mark {mark['label']}" if mark else ""))
    cls = f"spark spark-big {_ct(b.tone)} {_dir_cls(b.dir or _trend(vals))}"
    svg = lambda cls_, inner, extra="": (f'<svg class="{cls_}"{extra} aria-hidden="true" '
                                         f'focusable="false">{inner}</svg>')
    return (f'<div class="{cls}" role="img" aria-label="{_e(aria)}">'
            + svg("spark-strip spark-left", "".join(left), f' width="{lw}"')
            + hatch
            + svg("spark-plot", "".join(plot),
                  f' viewBox="0 0 {SPARK_VW} {SPARK_VH}" preserveAspectRatio="none"')
            + over
            + svg("spark-strip spark-right", right, f' width="{rw}"')
            + xrow + '</div>')


def _spark_block(b) -> str:
    chip = _chip(b.dir, b.text, tone=b.tone) if b.dir and b.text else (
        f'<span class="chip {_ct(b.tone)}">{_e(b.text)}</span>' if b.text else "")
    return (f'<figure class="b-spark"><figcaption class="spark-head">'
            f'<span class="spark-label">{_e(b.label)}</span>{chip}</figcaption>'
            f'{_spark_chart(b)}</figure>')


# Marked text: a paragraph with a role is a "part" (the role, and a figure, in a margin
# beside the prose), a key paragraph is a full-width field, a doubt a part with a striped
# edge. The estimate below (_marked_geom) measures what the theme draws; the numbers
# are in theme.css under "Marked text" and tests.test_edition_fit pins them.
PART_MARGIN = {False: 84, True: 82}    # the role column, on a wide and on a narrow phone
PART_GAP = {False: 10, True: 8}
PART_PROSE = {False: 17, True: 16}     # a part's prose; a key is 19px bold, 18px narrow
KEY_SIZE = {False: 19, True: 18}
ROLE_PX = 16
ROLE_LINE_PX = 19.2                    # 16px at line-height 1.2
DOUBT_INSET_PX = 20                    # the doubt's striped edge and its clearance, left of the role
FIGURE_SIZES = (28, 22, 20, 16)


def _marked(b) -> bool:
    return isinstance(b, cardmod.Text) and b.role is not None


def _role_word_px(word) -> float:
    return _tw(word, ROLE_PX, True)


def _role_lines(role, width) -> int:
    """Lines the role takes in `width`px; a word wider than that does not fit
    (the theme then puts the role on a line of its own, above the prose)."""
    space = _tw(" ", ROLE_PX, True)
    lines, x = 1, 0.0
    for word in role.split():
        w = _role_word_px(word)
        if x and x + space + w > width:
            lines, x = lines + 1, 0.0
        x += (space if x else 0) + w
    return lines


def _role_wide(b, narrow) -> bool:
    """The role has a word wider than its column, so it goes above the prose."""
    room = PART_MARGIN[narrow] - (DOUBT_INSET_PX if b.mark == "doubt" else 0)
    return any(_role_word_px(w) > room for w in b.role.split())


def _figure_size(figure, narrow) -> int:
    """The largest size, from 28px (22px over five characters), at which the figure
    fits the column on one line."""
    sizes = FIGURE_SIZES[(1 if len(figure) > 5 else 0):]
    return next((s for s in sizes if 1.05 * _tw(figure, s, True) <= PART_MARGIN[narrow]),
                sizes[-1])


def _marked_text(b, marks) -> str:
    sup = "".join(f'<sup class="src-mark">[{int(n)}]</sup>' for n in marks)
    prose = f'<p class="b-text">{_lines(b.text)}{sup}</p>'
    role = f'<h2 class="part-role">{_e(b.role)}</h2>'
    if b.mark == "key":
        return f'<section class="b-key">{role}{prose}</section>'
    num = ""
    if b.figure:
        num += (f'<span class="part-fig fig-{_figure_size(b.figure, False)} '
                f'fig-n{_figure_size(b.figure, True)}">{_e(b.figure)}</span>')
    if b.caption:
        num += f'<span class="part-cap">{_e(b.caption)}</span>'
    cls = "b-part" + (" b-doubt" if b.mark == "doubt" else "")
    cls += "".join(f" role-wide{s}" for s, n in (("", False), ("-n", True)) if _role_wide(b, n))
    cls += "" if num else " part-solo"
    return (f'<section class="{cls}"><div class="part-side">{role}'
            + (f'<div class="part-num">{num}</div>' if num else "") + f'</div>{prose}</section>')


# Counts: one row a count, blocks done and to go against a target line every row shares.
# The plot (blocks and the line) is stretched to the page width with non-scaling strokes;
# the text is an overlay positioned in percent, like the spark. Row heights are fixed in
# px, so the estimate (_counts_px) is exact.
COUNT_VW = 368                  # the plot's viewBox width; a 412px page is 368px of content
COUNT_TOP_PX = 22               # the first row's "target" label
COUNT_ROW_PX = 80               # a row: the header line, then the blocks
COUNT_STACK_PX = 22             # a stretch label that does not fit beside the count has a line
COUNT_HEAD_Y, COUNT_BLOCK_Y, COUNT_BLOCK_H = 25, 36, 36
COUNT_ZONE, COUNT_PITCH, COUNT_MIN_PITCH = 92, 21.4, 7.5   # past the line: width, block pitch, narrowest pitch
COUNT_TIGHT_PX = 324            # the narrowest content width, for deciding what fits beside what


def _count_beyond(it) -> int:
    """Blocks drawn past the line: the stretch, or with none the blocks done above the target
    (as many as the default zone holds; the number says the rest)."""
    if it.stretch:
        return it.stretch - it.target
    return min(max(it.count - it.target, 0), int((COUNT_ZONE - 6) / COUNT_PITCH))


def _count_stacked(it) -> bool:
    """The stretch label does not fit on the count's line (at the narrowest page)."""
    if not it.stretch:
        return False
    left = (_tw(it.label, 19, True) + 12 + 1.04 * _tw(str(it.count), 30, True) + 6
            + _tw(f"of {it.target}", 19, True))
    return left + 14 + _tw(f"stretch {it.stretch}", 16) > COUNT_TIGHT_PX


def _count_row_px(b, i) -> float:
    return ((COUNT_TOP_PX if i == 0 else 0) + COUNT_STACK_PX * _count_stacked(b.items[i])
            + COUNT_ROW_PX)


def _counts_px(b) -> float:
    return sum(_count_row_px(b, i) for i in range(len(b.items)))


def _count_line_x(b) -> tuple:
    """(the target line's x, the pitch of the blocks past it), in plot units. The line
    leaves room for the most blocks any row draws past it, at a pitch of at most 21.4 and,
    past four blocks, at least 7.5 where the widest target allows (never a zone under the
    default: the "stretch n" label sits in it)."""
    most = max(_count_beyond(it) for it in b.items)
    if not most:
        return COUNT_VW - 14, COUNT_PITCH
    zone = COUNT_ZONE
    if most > (COUNT_ZONE - 6) / COUNT_PITCH:
        zone = max(min(COUNT_MIN_PITCH * most + 6,
                       COUNT_VW - 7 * max(it.target for it in b.items) - 10), COUNT_ZONE)
    return COUNT_VW - zone, min(COUNT_PITCH, (zone - 6) / most)


def _counts_block(b) -> str:
    line, beyond_pitch = _count_line_x(b)
    rows = []
    for i, it in enumerate(b.items):
        top = COUNT_TOP_PX if i == 0 else 0
        stacked = _count_stacked(it)
        y0 = top + COUNT_STACK_PX * stacked
        h = _count_row_px(b, i)
        by = y0 + COUNT_BLOCK_Y
        pitch = (line - 6) / it.target
        gap = 3 if pitch >= 7 else 1.5
        plot = []
        for k in range(it.target):
            x = 1 + k * pitch
            if k < it.count:
                plot.append(f'<rect class="count-done" x="{_n(x)}" y="{by}" width="{_n(pitch - gap)}" '
                            f'height="{COUNT_BLOCK_H}"/>')
            else:   # the 2px outline is drawn inside the block's box
                plot.append(f'<rect class="count-todo" x="{_n(x + 1)}" y="{by + 1}" '
                            f'width="{_n(pitch - gap - 2)}" height="{COUNT_BLOCK_H - 2}"/>')
        n_beyond = _count_beyond(it)
        done_beyond = min(it.count, it.stretch or it.count) - it.target
        for k in range(n_beyond):
            x = line + 6 + k * beyond_pitch
            gap_b = 3 if beyond_pitch >= 7 else 1.5
            if k < done_beyond:
                plot.append(f'<rect class="count-done" x="{_n(x)}" y="{by}" '
                            f'width="{_n(beyond_pitch - gap_b)}" height="{COUNT_BLOCK_H}"/>')
            else:   # blocks too narrow for a dashed outline have a fine solid one
                fine = " count-fine" if beyond_pitch < 9 else ""
                plot.append(f'<rect class="count-more{fine}" x="{_n(x + 1)}" y="{by + 1}" '
                            f'width="{_n(beyond_pitch - gap_b - 2)}" height="{COUNT_BLOCK_H - 2}"/>')
        plot.append(f'<line class="count-line" x1="{_n(line)}" y1="{21 if i == 0 else 0}" '
                    f'x2="{_n(line)}" y2="{h}"/>')
        base = y0 + COUNT_HEAD_Y
        over = (f'<text class="count-head" x="0" y="{base}"><tspan class="count-label">'
                f'{_e(it.label)}</tspan><tspan class="count-n" dx="12">{it.count}</tspan>'
                f'<tspan class="count-of" dx="6">of {it.target}</tspan></text>')
        if it.stretch:
            over += (f'<text class="count-stretch" x="100%" y="{base - 22 if stacked else base}" '
                     f'text-anchor="end">stretch {it.stretch}</text>')
        if i == 0:
            lx = line / COUNT_VW * 100
            edge = line + 26 > COUNT_VW   # "target" would leave the page
            over += (f'<text class="count-target" x="{_n(100 if edge else lx)}%" y="15" '
                     f'text-anchor="{"end" if edge else "middle"}">target</text>')
        aria = f"{it.label}: {it.count} of {it.target}" + (f", stretch {it.stretch}" if it.stretch else "")
        rows.append(
            f'<div class="count-row" role="img" aria-label="{_e(aria)}">'
            f'<svg class="count-plot" height="{h}" viewBox="0 0 {COUNT_VW} {h}" '
            f'preserveAspectRatio="none" aria-hidden="true" focusable="false">{"".join(plot)}</svg>'
            f'<svg class="count-over" height="{h}" aria-hidden="true" focusable="false">{over}</svg></div>')
    return f'<div class="b-counts">{"".join(rows)}</div>'


# Columns: a column chart (one column a value) with value labels on the largest and the last
# column, a dashed "usual" line, a strip right of the columns and up to two notes: a rule
# at a position with a title and a line of text beside it. One note may stand on a column
# and one ahead of the last, in the strip. Everything is laid out here, in px at the
# narrowest page (COLUMNS_W) and drawn in percent, so a wider page only gains room, never
# loses it. The page's own grid is: a top row (notes and the value labels' room, fixed px),
# the plot (96px at least, growing into spare height to 300px), an x row (fixed px).
COLUMNS_W = 324                 # content width of a 360px page, the narrowest the theme is built for
COLUMNS_NOTE_LINE = 19          # a note's line, px
COLUMNS_LABEL_ZONE = 22         # room above the plot for the value labels
COLUMNS_PLOT_MIN = 96
COLUMNS_XROW = 22
COLUMNS_PLOT_PX = 150           # the budgeted plot height (as the spark's); the theme lets it grow
COLUMNS_PLOT_TIGHT_PX = 104     # the same on a tight page: a chart keeps the counts it explains on its page
COLUMNS_BAR_MAX = 40            # px, the widest column (two columns are not two slabs)


@dataclasses.dataclass(frozen=True)
class _ColumnsLayout:
    n_pitch: float              # one column's width, px at COLUMNS_W
    right: float                # where the columns end, px at COLUMNS_W
    top_px: int                 # height of the row above the plot
    xrow_px: int                # height of the x row, 0 for none
    notes: tuple                # ("title"|"text", lines, x, anchor, y baselines...) see below
    rules: tuple                # (x px, y top px in the top row, at value) per note
    labels: tuple               # (text, anchor, x px, y %, dy px)
    xlabels: tuple              # (text, anchor, x px, y px, bold)
    usual: tuple | None         # (y %, label x px, label above the line)
    ahead_x: float | None


def _break_lines(text, width, size, bold=False) -> list:
    """`text` as the lines it breaks into in `width`px: at spaces, a word wider than a line
    broken between characters."""
    lines, cur = [], ""
    for word in text.split():
        while _tw(word, size, bold) > width:
            k = 1
            while k < len(word) and _tw(word[:k + 1], size, bold) <= width:
                k += 1
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(word[:k])
            word = word[k:]
        probe = f"{cur} {word}" if cur else word
        if cur and _tw(probe, size, bold) > width:
            lines.append(cur)
            cur = word
        else:
            cur = probe
    return lines + [cur] if cur else lines


def _note_lines(note, width) -> list:
    """(text, bold) lines of a note: its title in bold, then its text."""
    return ([(t, True) for t in _break_lines(note.title, width, 16, True)]
            + [(t, False) for t in _break_lines(note.text or "", width, 16)])


def _note_px(lines) -> float:
    return max((_tw(t, 16, bold) for t, bold in lines), default=0.0)


def _note_column(at) -> int:
    """The column a note at a position along the values stands on: the nearest one."""
    return int(at + 0.5)


@functools.lru_cache(maxsize=512)
def _columns_layout(b) -> _ColumnsLayout:
    vals, n, W = b.values, len(b.values), float(COLUMNS_W)
    vmax = max(max(vals), b.usual or 0) or 1.0
    pct = lambda v: 100 * (1 - v / vmax)                  # a value's top edge, % down the plot
    notes = b.notes or ()
    ahead = next((k for k in notes if k.at > n - 1), None)
    past = next((k for k in notes if k.at <= n - 1), None)
    ulabel = _label_num(b.usual) if b.usual is not None else None
    usual_w = max(_tw("usual", 16, True), _tw(ulabel, 16, True)) if ulabel else 0.0
    strip = (usual_w + 12 if ulabel else 6) + (26 if ahead else 0)
    right, x0 = W - strip, 2.0
    pitch = (right - x0) / n
    cx = lambda at: x0 + (at + 0.5) * pitch
    # The notes: lines, side, rows. A note ahead is right-aligned above its rule in the
    # strip; a past one sits beside its rule, on the side where its text takes fewer lines.
    a_x = a_lines = None
    if ahead:
        a_lines = _note_lines(ahead, W - 8)
        lo = right + (usual_w + 14 if ulabel else 10)
        a_x = min(max(cx(n - 1) + (ahead.at - (n - 1)) * pitch, lo), W - 3)
    p_x = p_lines = p_side = None
    if past:
        p_x = cx(_note_column(past.at))
        room_r = (a_x - 8 if a_x is not None else W) - (p_x + 7)
        room_l = p_x - 7
        opts = [(len(_note_lines(past, max(r, 30))), s, r, _note_lines(past, max(r, 30)))
                for s, r in (("r", room_r), ("l", room_l))]
        _, p_side, _, p_lines = min(opts, key=lambda o: (o[0], o[1] != "r"))
    la, lp = len(a_lines or ()), len(p_lines or ())
    a_w = _note_px(a_lines) if a_lines else 0.0
    side_by_side = False
    if past and ahead:
        p_end = p_x + 7 + _note_px(p_lines) if p_side == "r" else p_x - 7
        side_by_side = p_end + 8 <= min(W - a_w, a_x - 3)
    if past and ahead and not side_by_side:
        rows_h, a_top, p_top = (la + lp) * COLUMNS_NOTE_LINE, 3, 3 + la * COLUMNS_NOTE_LINE
    else:
        rows_h, a_top, p_top = max(la, lp) * COLUMNS_NOTE_LINE, 3, 3
    band = rows_h + 8 if (past or ahead) else 0
    note_out, rules = [], []
    if past:
        base = p_top + 14
        for t, bold in p_lines:
            note_out.append((t, bold, p_x, "start" if p_side == "r" else "end", base))
            base += COLUMNS_NOTE_LINE
        rules.append((p_x, p_top, past.at))
    if ahead:
        base = a_top + 14
        for t, bold in a_lines:
            note_out.append((t, bold, W, "end", base))
            base += COLUMNS_NOTE_LINE
        rules.append((a_x, a_top + la * COLUMNS_NOTE_LINE + 2, ahead.at))
    # Value labels: the largest (the last, on a tie) and the last column, above their column.
    # Each tries a few places beside its column and keeps the one that needs the least lift:
    # clear of the rules, the other label, the usual label and the usual line, and above
    # any taller column under it. Positions are (anchor % down the plot, dy px) so a label
    # keeps its offset as the plot grows; they are judged at the plot's minimum height.
    big = max(range(n), key=lambda k: (vals[k], k))
    pc = [pct(v) for v in vals]
    k_px = COLUMNS_PLOT_MIN / 100
    uy = pct(b.usual) if b.usual is not None else None
    placed, labels = [], []
    obstacles = [(x - 4, x + 4) for x, _, _ in rules]       # a rule is a full-height obstacle
    for k in sorted({big, n - 1}):
        text = _label_num(vals[k])
        w = _tw(text, 16, True)
        c = cx(k)
        spans = (("middle", c, c - w / 2, c + w / 2), ("start", c - 8, c - 8, c - 8 + w),
                 ("end", c + 8, c + 8 - w, c + 8), ("start", c + 4, c + 4, c + 4 + w),
                 ("end", c - 4, c - 4 - w, c - 4), ("start", c + 12, c + 12, c + 12 + w),
                 ("end", c - 12, c - 12 - w, c - 12))
        best = None
        for order, (anchor, x, lo, hi) in enumerate(spans):
            if (lo < 0 or hi > W or lo >= c + pitch / 2 or hi <= c - pitch / 2   # stays over its column
                    or any(lo < o_hi and hi > o_lo for o_lo, o_hi in obstacles)):
                continue
            under = [j for j in range(n) if x0 + j * pitch < hi and x0 + (j + 1) * pitch > lo]
            at, dy = min((pc[j] for j in under), default=pc[k]), -6   # above the tallest column under it
            for _ in range(3):                               # then up past what it would touch
                lines = [(a, d - 19) for p_lo, p_hi, a, d in placed
                         if lo < p_hi + 6 and hi > p_lo - 6 and abs(at * k_px + dy - (a * k_px + d)) < 18]
                if uy is not None and at * k_px + dy - 20 <= uy * k_px <= at * k_px + dy + 4:
                    lines.append((uy, -6))                   # not on the dashed line: above it
                up = [m for m in lines if m[0] * k_px + m[1] < at * k_px + dy]
                if not up:
                    break
                at, dy = min(up, key=lambda m: m[0] * k_px + m[1])
            base = at * k_px + dy
            if ulabel and hi > right + 4 and abs(base - uy * k_px) < 30:
                continue                                      # not on the usual label
            if any(lo < p_hi + 6 and hi > p_lo - 6 and abs(base - (a * k_px + d)) < 18
                   for p_lo, p_hi, a, d in placed):
                continue
            lift = pc[k] * k_px - 6 - base
            if best is None or (lift, order) < best[0]:
                best = ((lift, order), anchor, x, lo, hi, at, dy)
        _, anchor, x, lo, hi, at, dy = best or (None, *spans[0], pc[k], -6)
        placed.append((lo, hi, at, dy))
        labels.append((text, anchor, x, at, dy))
    top_px = band + max(COLUMNS_LABEL_ZONE, int(16 - min(d + a * k_px for _, _, a, d in placed)))
    # The x row: the first label at the left edge, the highlight's under its columns; they
    # take two lines when they would touch.
    xl, xrow = [], 0
    hl = b.highlight_label
    if b.x_start:
        xl.append((b.x_start, "start", 0.0, 17, False))
        xrow = COLUMNS_XROW
    if hl:
        first = n - (b.highlight or n)
        centre = (x0 + first * pitch + right) / 2
        half = _tw(hl, 16, True) / 2
        centre = min(max(centre, half), W - half)
        touch = b.x_start and centre - half < _tw(b.x_start, 16) + 10
        xl.append((hl, "middle", centre, 39 if touch else 17, True))
        xrow = max(xrow, COLUMNS_XROW * (2 if touch else 1))
    usual = None
    if ulabel:
        usual = (pct(b.usual), right + 6, pct(b.usual) > 70)
    return _ColumnsLayout(pitch, right, top_px, xrow, tuple(note_out), tuple(rules),
                          tuple(labels), tuple(xl), usual, a_x)


def _columns_px(b, tight=False) -> float:
    """The chart's height budget: the plot at COLUMNS_PLOT_PX (less on a tight page), the rows
    around it exact."""
    lay = _columns_layout(b)
    return lay.top_px + (COLUMNS_PLOT_TIGHT_PX if tight else COLUMNS_PLOT_PX) + lay.xrow_px


def _columns_block(b) -> str:
    lay = _columns_layout(b)
    vals, n, W = b.values, len(b.values), float(COLUMNS_W)
    vmax = max(max(vals), b.usual or 0) or 1.0
    x = lambda px: _n(px / W * 100)                       # a layout x as percent of the width
    y = lambda v: _n(100 * (1 - v / vmax))
    plot = []
    bar_w = min(lay.n_pitch * 0.74, COLUMNS_BAR_MAX)
    first_hi = n - (b.highlight or n)
    for k, v in enumerate(vals):
        cxk = 2.0 + (k + 0.5) * lay.n_pitch
        cls = "col-bar col-hi" if k >= first_hi else "col-bar"
        plot.append(f'<rect class="{cls}" x="{x(cxk - bar_w / 2)}%" y="{y(v)}%" '
                    f'width="{_n(bar_w / W * 100)}%" height="{_n(100 - float(y(v)))}%"/>')
    plot.append('<line class="col-axis" x1="0" y1="100%" x2="100%" y2="100%"/>')
    over = []
    if b.usual is not None:
        uy, lx, above = lay.usual
        plot.append(f'<line class="col-usual" x1="0" y1="{_n(uy)}%" x2="{x(lay.right)}%" '
                    f'y2="{_n(uy)}%"/>')
        d1, d2 = (-23, -5) if above else (5, 23)
        over.append(f'<text class="col-note" x="{x(lx)}%" y="{_n(uy)}%" dy="{d1}">usual</text>')
        over.append(f'<text class="col-note" x="{x(lx)}%" y="{_n(uy)}%" dy="{d2}">'
                    f'{_e(_label_num(b.usual))}</text>')
    notes = b.notes or ()
    for (rx, top, at) in lay.rules:
        end = 0.0 if at > n - 1 else float(y(vals[_note_column(at)]))
        plot.append(f'<line class="col-rule" x1="{x(rx)}%" y1="0" x2="{x(rx)}%" y2="{_n(end)}%"/>'
                    if at <= n - 1 else
                    f'<line class="col-rule" x1="{x(rx)}%" y1="0" x2="{x(rx)}%" y2="100%"/>')
    for text, anchor, lx, ly, dy in lay.labels:
        over.append(f'<text class="col-value" x="{x(lx)}%" y="{_n(ly)}%" dy="{dy}" '
                    f'text-anchor="{anchor}">{_e(text)}</text>')
    top = []
    for text, bold, tx, anchor, base in lay.notes:
        dx = ' dx="7"' if anchor == "start" and tx < W - 1 else ' dx="-7"' if tx < W - 1 else ""
        top.append(f'<text class="col-note{" col-note-title" if bold else ""}" x="{x(tx)}%" '
                   f'y="{base}"{dx} text-anchor="{anchor}">{_e(text)}</text>')
    for (rx, ry, at) in lay.rules:
        top.append(f'<line class="col-rule" x1="{x(rx)}%" y1="{ry}" x2="{x(rx)}%" y2="{lay.top_px}"/>')
    xrow = ""
    if lay.xrow_px:
        xs = "".join(
            f'<text class="col-x{" col-x-bold" if bold else ""}" x="{x(lx)}%" y="{ly}" '
            f'text-anchor="{anchor}">{_e(text)}</text>' for text, anchor, lx, ly, bold in lay.xlabels)
        xrow = (f'<svg class="columns-xrow" height="{lay.xrow_px}" aria-hidden="true" '
                f'focusable="false">{xs}</svg>')
    aria = (f"{b.label}: {n} columns, from {_label_num(vals[0])} to {_label_num(vals[-1])}, "
            f"largest {_label_num(max(vals))}"
            + (f", usual {_label_num(b.usual)}" if b.usual is not None else "")
            + "".join(f", {k.title}" + (f", {k.text}" if k.text else "") for k in notes))
    return (f'<figure class="b-columns"><figcaption class="spark-head">'
            f'<span class="spark-label">{_e(b.label)}</span></figcaption>'
            f'<div class="columns-big" role="img" aria-label="{_e(aria)}">'
            f'<svg class="columns-top" height="{lay.top_px}" aria-hidden="true" focusable="false">'
            f'{"".join(top)}</svg>'
            f'<svg class="columns-plot" aria-hidden="true" focusable="false">'
            f'{"".join(plot)}{"".join(over)}</svg>{xrow}</div></figure>')


# Dots, sets and days: three data graphics for a deterministic writer (never a model).
#
# dots is a time series: one mark a dated value, dates left to right, the value going up, with
# an optional accent mark for the last point (now) or small outlined blocks at a value (sets)
# in a column right of the history, and a note. The writer gives every point its date and the
# renderer alone draws the axes, so time cannot end up on the vertical one. sets is a label,
# some small outlined blocks and a text, a row each. days is one bar a day, low to high, white
# below a mark and the accent above it, with a sky glyph and a chance.
#
# All of it is server-side SVG and HTML with no script. Positions along an axis are percents
# of the plot, sizes are px, so a wider page only gains room. What cannot be left to the page
# (the value range and ticks, which marks touch, where a month label or a set line stands) is
# worked out here once, for the narrowest page (DOTS_W) and the compact plot height, and a
# wider or taller plot never loses room. The plot shrinks from a comfortable height to a
# compact one on a tight page (fit-tight) and grows into spare height; every other height is
# fixed px, so the estimates (_dots_px, _sets_px, _days_px) are measured against Chrome by
# tests.test_edition_graphics.
DOTS_W = 324                    # content width of a 360px page, the narrowest the theme is built for
DOTS_PLOT_MIN = {False: 92, True: 58}         # the history's height before it grows, normal and tight page
DOTS_PLOT_MIN_SETS = {False: 116, True: 84}   # the same with set lines (a tight plot may take 90 or 96 to spare their texts a push)
DOTS_SETS_TRY = (90, 96)
DOTS_PUSH_OK = 2                # a set text pushed less than this (px) is not worth a taller plot
DOTS_MARK, DOTS_NOW = 10, 12    # mark and now-mark diameter, px; with its outline (the two
DOTS_MARK_STROKE, DOTS_NOW_STROKE = 1.5, 2   # strokes, theme.css) a mark is 14px at most
DOTS_INSET = 8                  # the time axis runs this far inside the plot: a whole end mark, clear of the column rule
DOTS_SB_W, DOTS_SB_H = 24, 9    # a block of the standalone sets graphic
DOTS_SET_BLOCK, DOTS_SET_BLOCK_NARROW, DOTS_SET_GAP = 10, 6, 2   # a set line's blocks, px
DOTS_COL_MAX = 0.64             # the right column's share of the room right of the value labels
DOTS_AXIS_PX = {False: 22, True: 21}    # the month row, normal and tight page: 2px baseline, 4px ticks, labels below
DOTS_LINE_PX = 19               # a line of 16px text in a note or a set's text
DOTS_TEXT_PAD = 3               # the browser's box round a run of 16px text is this much taller than its lines
DOTS_TITLE_PX, DOTS_SUB_PX = 22.8, 20
DOTS_PLOT_TOP = {False: 4, True: 2}   # the plot's margin above
DOTS_NOTE_GAP = {False: 4, True: 2}   # the note under the plot, margin above
DOTS_AFTER_PX = {False: 2 + 5, True: 2 + 3}   # a dots block under another: a 2px rule and padding
DOTS_TICKS_MAX, DOTS_TICK_GAP = 4, 18   # value ticks: at most, and the least px between two
DOTS_MIN_SPAN = 0.2             # without set lines the ticks span at least this share of the largest value
DOTS_COVER = 0.75               # 3 or 4 ticks are preferred while they cover this share of their range
DOTS_TICK_LABEL = 10            # the room (px) a tick label needs above and below the ticks: its half height
DOTS_SAME_PX = 1                # marks on one date this close in height (px) are set side by side
DOTS_LABEL_GAP = 6              # px kept between two month labels
DOTS_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _dots_ticks(vmin, vmax, usable, want=0.0) -> tuple:
    """Evenly spaced ticks t0..t1 that enclose [vmin, vmax]: every one a multiple of a base
    b (1, 2 or 5 times a power of ten; below 1 only for a span under 2), the step 1, 2, 3 or 4
    times b, 2 to 4 of them, at least DOTS_TICK_GAP px apart when t0..t1 fills `usable` px.
    The one that covers the data best ((vmax - vmin) / (t1 - t0)) wins, but 3 or 4 ticks that
    cover at least DOTS_COVER of it come first; a larger base breaks a tie. `want` is a span
    the ticks should reach (a small span would exaggerate): those under 0.9 of it only win when
    nothing reaches it, and it counts as the data's span for the coverage."""
    span = max(vmax - vmin, 1e-9)
    top = math.ceil(math.log10(max(abs(vmax), span))) + 1
    bases = [m * 10.0 ** e for e in range(-2, top + 1) for m in (1, 2, 5)
             if m * 10.0 ** e >= 1 or span < 2]
    found = []
    for base in bases:
        for k, back in itertools.product((1, 2, 3, 4), range(4)):
            step = k * base
            t0 = math.floor(vmin / base + 1e-9) * base - back * base   # at or below the data
            if t0 < 0 <= vmin:
                continue
            n = max(2, math.ceil((vmax - t0) / step - 1e-9) + 1)
            if n > DOTS_TICKS_MAX:
                continue
            t1 = t0 + (n - 1) * step
            found.append((min(1.0, max(vmax - vmin, want) / (t1 - t0)), n, base,
                          step * usable / (t1 - t0), t0, step, t1 - t0 >= 0.9 * want))
    found = [f for f in found if f[6]] or found
    ok = [f for f in found if f[3] >= DOTS_TICK_GAP - 1e-9] or found
    good = [f for f in ok if f[1] >= 3 and f[0] >= DOTS_COVER - 1e-9]
    cov, n, base, _, t0, step, _ = max(good or ok, key=lambda f: (f[0], f[2], f[1]))
    return tuple(round(t0 + i * step, 9) for i in range(n))


def _dots_axis(b, hc, pad_px=0.0) -> tuple:
    """(lo, hi, ticks): round ticks (_dots_ticks) that enclose every point and set value, and
    a range of those plus only the room, in px at the compact height `hc`, that an end mark or
    a text centred on an end value (`pad_px`) or a tick label needs. The room is outside the
    ticks."""
    vals = [p.value for p in b.points] + [s.value for s in b.sets]
    vmin, vmax = min(vals), max(vals)
    if vmax - vmin < 1e-6:  # one value, or too close for ticks to tell apart
        half = max(abs(vmax) * 0.1, 1.0)
        vmin, vmax = max(vmin - half, 0.0), vmax + half
    elif vmax - vmin < 0.04:
        vmin = max((vmin + vmax) / 2 - 0.02, 0.0)
        vmax = vmin + 0.04
    room = min(max(pad_px, (DOTS_NOW + DOTS_NOW_STROKE) / 2 + 1, DOTS_TICK_LABEL), 0.3 * hc)
    # the ticks do not depend on the room more than through the px a gap has
    want = 0.0 if b.sets else DOTS_MIN_SPAN * vmax      # without set lines a small span would exaggerate
    ticks = _dots_ticks(vmin, vmax, hc - 2 * room, want)
    span = ticks[-1] - ticks[0]
    pad = span * room / (hc - 2 * room)
    return ticks[0] - pad, ticks[-1] + pad, ticks


def _dots_cluster(xs, now, width=None) -> list:
    """The horizontal offset of each mark of a group (px), so marks that coincide sit side by side
    and never touch: order kept, each cluster spread by the least that stops the outlines
    touching and centred on the true positions; the now mark keeps its place and the cluster moves
    round it; a cluster is kept inside the plot (`width`, when given)."""
    n = len(xs)
    full = lambda k: (DOTS_NOW + DOTS_NOW_STROKE if k == now else DOTS_MARK + DOTS_MARK_STROKE)
    need = lambda a, b: (full(a) + full(b)) / 2 + 1
    order = sorted(range(n), key=lambda k: (xs[k], k))
    # blocks of marks that touch, merged until no two blocks do: [members, left edge of the first centre]
    blocks = []
    for k in order:
        blocks.append([[k], xs[k]])
        while len(blocks) > 1:
            a, b = blocks[-2], blocks[-1]
            end = a[1] + _dots_pack(a[0], need)[-1]
            if b[1] - end >= need(a[0][-1], b[0][0]) - 1e-9:
                break
            members = a[0] + b[0]
            offs = _dots_pack(members, need)
            if now in members:
                start = xs[now] - offs[members.index(now)]
            else:
                start = sum(xs[m] - o for m, o in zip(members, offs)) / len(members)
            blocks[-2:] = [[members, start]]
    dx = [0.0] * n
    for members, start in blocks:
        offs = _dots_pack(members, need)
        if width is not None and len(members) > 1:
            lo_ = full(members[0]) / 2
            hi_ = width - full(members[-1]) / 2
            if start < lo_:
                start = lo_
            if start + offs[-1] > hi_:
                start = max(lo_, hi_ - offs[-1])
        for m, o in zip(members, offs):
            dx[m] = start + o - xs[m]
    return dx


def _dots_pack(members, need) -> list:
    """Offsets from the first mark's centre of marks side by side, in order."""
    offs = [0.0]
    for a, b in zip(members, members[1:]):
        offs.append(offs[-1] + need(a, b))
    return offs


def _dots_nudge(xs, ys, dates, now, width) -> list:
    """The sideways offset of every mark (px). A mark stands on its date and value; only marks
    on one date at the same height (within DOTS_SAME_PX) are set side by side by _dots_cluster,
    by the least that stops their outlines touching and never past a mark of another date."""
    n = len(xs)
    dx = [0.0] * n
    seen = set()
    for i in range(n):
        if i in seen:
            continue
        grp = [j for j in range(i, n) if dates[j] == dates[i] and abs(ys[j] - ys[i]) <= DOTS_SAME_PX]
        seen.update(grp)
        if len(grp) < 2:
            continue
        k = grp.index(now) if now in grp else None
        offs = _dots_cluster([xs[j] for j in grp], k, width)
        if k is None:     # one block, moved as a whole to stay between its neighbours
            pos = [xs[j] + o for j, o in zip(grp, offs)]
            near = [xs[m] for m in range(n) if m not in grp and dates[m] != dates[i]
                    and abs(ys[m] - ys[i]) < DOTS_NOW + DOTS_NOW_STROKE]
            left = max([x for x in near if x < xs[i]], default=-math.inf)
            right = min([x for x in near if x > xs[i]], default=math.inf)
            if max(pos) - min(pos) < right - left - 0.02:
                shift = max(left + 0.01 - min(pos), 0.0) or min(right - 0.01 - max(pos), 0.0)
                offs = [o + shift for o in offs]
        for j, o in zip(grp, offs):
            dx[j] = o
    return dx


def _dots_spread(cs, hs, top, bottom, gap=2) -> list:
    """Centres of lines `hs` tall that stand at `cs` (px, top down), moved apart by the least
    that leaves `gap` between them (order kept) and kept between `top` and `bottom`."""
    n = len(cs)
    need = lambda a, b: (hs[a] + hs[b]) / 2 + gap

    def offs(members):
        out = [0.0]
        for a, b in zip(members, members[1:]):
            out.append(out[-1] + need(a, b))
        return out
    blocks = [[[i], cs[i]] for i in sorted(range(n), key=lambda i: (cs[i], i))]
    while True:
        for blk in blocks:    # a block's start stays where its lines fit inside the plot
            o = offs(blk[0])
            lo_ = top + hs[blk[0][0]] / 2
            blk[1] = max(lo_, min(blk[1], bottom - hs[blk[0][-1]] / 2 - o[-1]))
        for k in range(len(blocks) - 1):
            a, b = blocks[k], blocks[k + 1]
            if b[1] - (a[1] + offs(a[0])[-1]) < need(a[0][-1], b[0][0]) - 1e-9:
                members = a[0] + b[0]
                o = offs(members)
                blocks[k:k + 2] = [[members, sum(cs[m] - x for m, x in zip(members, o)) / len(members)]]
                break
        else:
            break
    out = [0.0] * n
    for members, start in blocks:
        for m, x in zip(members, offs(members)):
            out[m] = start + x
    return out


@dataclasses.dataclass(frozen=True)
class _SetLine:
    label: str
    count: int
    done: bool
    bw: int                     # a block's width, px
    lab_w: float                # the label, with its gap (0: none)
    text: tuple                 # the text's lines
    fixed: float                # x of the text
    h: float                    # the line's height, px
    ypct: float = 0.0           # where its value stands, percent of the plot
    dy: float = 0.0             # the blocks' push from there (only when blocks would touch), px
    ty: float = 0.0             # the text's push from there that keeps texts apart, px


@dataclasses.dataclass(frozen=True)
class _DotsLayout:
    lw: int                     # value labels' column, px
    rw: int                     # right column (the now text or the set lines), px; 0 for none
    hw: float                   # history width at the narrowest page, px
    hc: float                   # plot height at the compact tier, px (and the smallest)
    hn: float                   # plot height at the normal tier, px
    lo: float
    hi: float
    ticks: tuple                # (value, text)
    xpct: tuple                 # per point: percent along the time axis (inside the inset)
    ypct: tuple                 # per point: percent down the plot
    nudge: tuple                # per point: dx from its true place, px
    months: tuple               # (text, percent, dx px)
    month_ticks: tuple          # percent
    now_dy: float               # the now text's push, px
    lines: tuple                # _SetLine
    gap: float = 0.0


def _dots_ord(s) -> int:
    return _date(int(s[:4]), int(s[5:7]), int(s[8:])).toordinal()


def _dots_dlabel(s) -> str:
    return f"{DOTS_MONTHS[int(s[5:7]) - 1]} {int(s[8:])}"


def _dots_set_lines(b, lw) -> tuple:
    """(rw, lines): each set's line (a label, its blocks side by side, the text) and the
    column they take; the texts wrap when that would pass DOTS_COL_MAX of the room."""
    room = DOTS_W - lw
    lines = []
    for s in b.sets:
        bw = DOTS_SET_BLOCK_NARROW if s.count > 4 else DOTS_SET_BLOCK
        lab = _tw(s.label, 14, True) + 6 if s.label else 0.0
        fixed = 8 + lab + s.count * (bw + DOTS_SET_GAP) - DOTS_SET_GAP + 6
        lines.append([s, bw, lab, fixed, [s.text]])
    col = lambda: max(f + max(_tw(t, 16, True) for t in tx) + 4 for _, _, _, f, tx in lines)
    if col() > DOTS_COL_MAX * room:
        for ln in lines:
            ln[4] = _break_lines(ln[0].text, max(DOTS_COL_MAX * room - ln[3] - 4, 40), 16, True)
    rw = math.ceil(col())
    return rw, tuple(
        _SetLine(s.label, s.count, s.done, bw, lab, tuple(tx), fixed,
                 max(DOTS_SET_BLOCK, len(tx) * DOTS_LINE_PX + DOTS_TEXT_PAD)) for s, bw, lab, fixed, tx in lines)


def _dots_place(b, lines, hc, lo, hi) -> list:
    """Per set: (true centre, blocks' centre, text's centre) in px at the compact height. Blocks
    stand at their value and move only where they would touch; each text centres on its blocks
    and moves, split evenly, only where texts would touch."""
    cs = [(hi - s.value) / (hi - lo) * hc for s in b.sets]
    blocks = _dots_spread(cs, [19 if ln.label else DOTS_SET_BLOCK for ln in lines], 0, hc, 1)
    texts = _dots_spread(blocks, [ln.h for ln in lines], 0, hc, DOTS_SET_GAP)
    return list(zip(cs, blocks, texts))


@functools.lru_cache(maxsize=512)
def _dots_layout(b) -> _DotsLayout:
    lw, lines, rw = 30, (), 0
    for _ in range(4):    # the value labels' width depends on the ticks, which depend on the height
        if b.sets:
            rw, lines = _dots_set_lines(b, lw)
        elif b.now:
            rw = math.ceil(_tw(b.now.text, 16, True)) + 14
        need = sum(ln.h for ln in lines) + DOTS_SET_GAP * max(len(lines) - 1, 0) + 8
        base = DOTS_PLOT_MIN_SETS if b.sets else DOTS_PLOT_MIN
        pad = max([(DOTS_LINE_PX + DOTS_TEXT_PAD) / 2 + 1 if b.now else 0] + [ln.h / 2 + 1 for ln in lines])
        tries = [max(base[True], need)] + [max(c, need) for c in DOTS_SETS_TRY if b.sets]
        for hc in dict.fromkeys(sorted(tries)):    # the smallest compact height that needs no push
            lo, hi, ticks = _dots_axis(b, hc, pad)
            if not lines or max(abs(t - c) for c, _, t in _dots_place(b, lines, hc, lo, hi)) < DOTS_PUSH_OK:
                break
        else:
            hc = tries[0]
            lo, hi, ticks = _dots_axis(b, hc, pad)
        hn = max(base[False], need, hc)
        texts = [_label_num(t) + (f" {b.unit}" if k == len(ticks) - 1 else "") for k, t in enumerate(ticks)]
        want = math.ceil(max(_tw(t, 14, True) for t in texts)) + 12
        if want == lw:
            break
        lw = want
    Y = lambda v: (hi - v) / (hi - lo) * 100
    hw = DOTS_W - lw - rw
    hin = hw - 2 * DOTS_INSET
    ts = [_dots_ord(p.date) for p in b.points]
    t0, t1 = ts[0], max(ts[-1], _dots_ord(b.end) if b.end else 0)
    X = (lambda t: (t - t0) / (t1 - t0) * 100) if t1 > t0 else (lambda t: 50.0)
    xpct = tuple(X(t) for t in ts)
    ypct = tuple(Y(p.value) for p in b.points)
    n = len(ts)
    nudge = tuple(_dots_nudge([DOTS_INSET + x * hin / 100 for x in xpct], [y * hc / 100 for y in ypct],
                              [p.date for p in b.points], n - 1 if b.now else None, hw))
    months, mticks = _dots_months(b, t0, t1, X, hw, hin)
    now_dy = 0.0
    if b.now:
        c = ypct[-1] * hc / 100
        half = (DOTS_LINE_PX + DOTS_TEXT_PAD) / 2
        now_dy = min(max(c, half), hc - half) - c
    if lines:
        lines = tuple(dataclasses.replace(ln, ypct=Y(s.value), dy=m - c, ty=t - c)
                      for ln, s, (c, m, t) in zip(lines, b.sets, _dots_place(b, lines, hc, lo, hi)))
    return _DotsLayout(lw, rw, hw, hc, hn, lo, hi,
                       tuple((t, tx) for t, tx in zip(ticks, texts)), xpct, ypct, nudge, months, mticks,
                       now_dy, lines)


def _dots_months(b, t0, t1, X, hw, hin) -> tuple:
    """(labels, ticks): a label ("Oct") centred on a month's visible span of the time axis and
    kept inside the plot, on every month, every 2nd or every 3rd and so on counted back from
    the newest, by the smallest step whose labels all stay clear of each other; a tick at each
    month boundary inside, kept short so no label is crossed. With fewer than two labels the two ends of the
    axis are labelled with their dates instead."""
    d0, d1 = _date.fromordinal(t0), _date.fromordinal(t1)
    spans, bounds = [], []
    y, m = d0.year, d0.month
    while (y, m) <= (d1.year, d1.month):
        start = _date(y, m, 1).toordinal()
        nxt = _date(y + (m == 12), m % 12 + 1, 1).toordinal()
        spans.append((DOTS_MONTHS[m - 1], X((max(start, t0) + min(nxt, t1)) / 2)))
        if t0 < start < t1:
            bounds.append(X(start))
        y, m = y + (m == 12), m % 12 + 1

    def place(cands):
        """The labels at their clamped places, or None when two touch."""
        out, taken = [], []
        for text, pct in cands:
            cx, half = DOTS_INSET + pct * hin / 100, _tw(text, 14, True) / 2
            c = min(max(cx, half), hw - half)
            if any(c - half < b_ + DOTS_LABEL_GAP and a_ - DOTS_LABEL_GAP < c + half for a_, b_ in taken):
                return None
            taken.append((c - half, c + half))
            out.append((text, pct, c - cx))
        return out, taken
    labels, taken = (), []
    for step in range(1, len(spans) + 1):
        got = place(spans[::-1][::step])
        if got:
            labels, taken = tuple(reversed(got[0])), got[1]
            break
    if len(labels) < 2:
        ends = [(_dots_dlabel(b.points[0].date), 0.0), (_dots_dlabel(b.end or b.points[-1].date), 100.0)]
        cands = ends[:1] if t1 == t0 or ends[0][0] == ends[1][0] else ends[::-1]
        labels, taken = (), []
        while cands:
            got = place(cands)
            if got:
                labels, taken = tuple(reversed(got[0])), got[1]
                break
            cands = cands[:1]
    return labels, tuple(bounds)


def _dots_px(b, vw, tight=False, after_dots=False) -> float:
    """A dots block's height: the title and line, the plot at its smallest, the month row and a
    note under it."""
    lay = _dots_layout(b)
    w = vw - 2 * _side(vw)
    h = DOTS_TITLE_PX * _wrap(b.title, w, 19, True)
    if b.sub:
        h += DOTS_SUB_PX * _wrap(b.sub, w, 16)
    h += DOTS_PLOT_TOP[tight] + (lay.hc if tight else lay.hn) + DOTS_AXIS_PX[tight]
    if b.note:
        h += DOTS_NOTE_GAP[tight] + DOTS_LINE_PX * _wrap(b.note, w, 16)
    return h + (DOTS_AFTER_PX[tight] if after_dots else 0)


def _dots_aria(b) -> str:
    out = [f"{b.title} ({b.unit})",
           ", ".join(f"{_dots_dlabel(p.date)}: {_label_num(p.value)}" for p in b.points)]
    if b.now:
        out.append(f"now {_label_num(b.points[-1].value)}, {b.now.text}")
    for s in b.sets:
        out.append(f"{s.label + ': ' if s.label else ''}{s.count} block{'s' * (s.count != 1)} at "
                   f"{_label_num(s.value)}{', done' if s.done else ''}, {s.text}")
    if b.note:
        out.append(b.note)
    return ". ".join(out)


def _dots_mark(shape, x, y, dx, d, cls) -> str:
    """One mark: a nested svg at x and y percent of the plot, so the offset in px stays in px
    as the plot grows."""
    r = d / 2
    if shape == "square":
        m = f'<rect class="{cls}" x="{_n(dx - r)}" y="{_n(-r)}" width="{d}" height="{d}"/>'
    else:
        m = f'<circle class="{cls}" cx="{_n(dx)}" cy="0" r="{_n(r)}"/>'
    return f'<svg x="{_n(x)}%" y="{_n(y)}%">{m}</svg>'


def _dots_text(lines, x, dy, *, cls) -> str:
    """Lines of 16px text starting at x, centred on dy px, on a white box that hides the
    gridlines under them."""
    h = len(lines) * DOTS_LINE_PX
    top = dy - h / 2
    w = max(_tw(t, 16, True) for t in lines) + 6
    spans = "".join(f'<tspan x="{_n(x)}" y="{_n(top + 14.5 + k * DOTS_LINE_PX)}">{_e(t)}</tspan>'
                    for k, t in enumerate(lines))
    return (f'<rect class="gfx-mask" x="{_n(x - 3)}" y="{_n(top)}" width="{_n(w)}" height="{h}"/>'
            f'<text class="{cls}">{spans}</text>')


def _dots_side(b, lay, grid) -> str:
    """The right column: the now text or the set lines, each at the height of its value."""
    out = [grid]
    if b.sets:
        out.append('<line class="dots-vs" x1="1" y1="0" x2="1" y2="100%"/>')
    if b.now:
        out.append(f'<svg y="{_n(lay.ypct[-1])}%">{_dots_text([b.now.text], 8, lay.now_dy, cls="dots-t")}</svg>')
    for ln in lay.lines:
        bl = "".join(
            f'<rect class="dots-sb{" dots-done" if ln.done else ""}" '
            f'x="{_n(8 + ln.lab_w + k * (ln.bw + DOTS_SET_GAP) + 1)}" y="{_n(ln.dy - DOTS_SET_BLOCK / 2 + 1)}" '
            f'width="{ln.bw - 2}" height="{DOTS_SET_BLOCK - 2}"/>' for k in range(ln.count))
        lab = (f'<text class="dots-tl" x="8" y="{_n(ln.dy + 5)}">{_e(ln.label)}</text>' if ln.label else "")
        out.append(f'<svg y="{_n(ln.ypct)}%">{lab}{bl}{_dots_text(ln.text, ln.fixed, ln.ty, cls="dots-t")}</svg>')
    return (f'<div class="dots-col"><svg class="dots-sp" width="{lay.rw}" height="0" aria-hidden="true" '
            f'focusable="false"></svg><svg class="dots-side" width="{lay.rw}" aria-hidden="true" '
            f'focusable="false">{"".join(out)}</svg></div>')


def _dots_block(b) -> str:
    lay = _dots_layout(b)
    ypos = lambda v: (lay.hi - v) / (lay.hi - lay.lo) * 100
    grid = "".join(f'<line class="dots-g" x1="0" y1="{_n(ypos(t))}%" x2="100%" y2="{_n(ypos(t))}%"/>'
                   for t, _ in lay.ticks)
    back = [grid]
    if b.now:
        back.append(f'<line class="dots-ref" x1="0" y1="{_n(lay.ypct[-1])}%" x2="100%" y2="{_n(lay.ypct[-1])}%"/>')
    last = len(b.points) - 1
    marks = [_dots_mark(b.shape, lay.xpct[i], lay.ypct[i], lay.nudge[i], DOTS_MARK, "dots-m")
             for i in range(len(b.points)) if not (b.now and i == last)]
    if b.now:
        marks.append(_dots_mark(b.shape, lay.xpct[last], lay.ypct[last], lay.nudge[last], DOTS_NOW,
                                "dots-m dots-now"))
    yl = "".join(f'<text class="dots-tl" x="{lay.lw - 8}" y="{_n(ypos(t))}%" dy="5" text-anchor="end">{_e(tx)}</text>'
                 for t, tx in lay.ticks)
    mt = "".join(f'<line class="dots-mt" x1="{_n(p)}%" y1="2" x2="{_n(p)}%" y2="6"/>' for p in lay.month_ticks)
    ml = "".join(f'<text class="dots-tl" x="{_n(p)}%" dx="{_n(dx)}" y="18" text-anchor="middle">'
                 f'{_e(t)}</text>' for t, p, dx in lay.months)
    hidden = 'aria-hidden="true" focusable="false"'
    spacer = lambda w: f'<svg class="dots-sp" width="{w}" height="0" {hidden}></svg>'
    body = (f'<div class="dots-body">'
            f'<svg class="dots-min dots-min-n" width="0" height="{_n(lay.hn)}" {hidden}></svg>'
            f'<svg class="dots-min dots-min-t" width="0" height="{_n(lay.hc)}" {hidden}></svg>'
            f'<div class="dots-col"><svg class="dots-sp" width="{lay.lw}" height="0" {hidden}></svg>'
            f'<svg class="dots-yl" width="{lay.lw}" {hidden}>{yl}</svg></div>'
            f'<div class="dots-hist"><svg class="dots-full" {hidden}>{"".join(back)}</svg>'
            f'<svg class="dots-in" {hidden}>{"".join(marks)}</svg></div>'
            + (_dots_side(b, lay, grid) if lay.rw else "") + '</div>')
    xrow = (f'<div class="dots-xrow">{spacer(lay.lw)}<div class="dots-hist">'
            f'<svg class="dots-full" {hidden}><line class="dots-ax" x1="0" y1="1" x2="100%" y2="1"/></svg>'
            f'<svg class="dots-in" {hidden}>{mt}{ml}</svg></div>' + (spacer(lay.rw) if lay.rw else "")
            + '</div>')
    cls = "b-dots dots-sets" if b.sets else "b-dots"
    return (f'<section class="{cls}"><h2 class="dots-title">{_e(b.title)}</h2>'
            + (f'<p class="dots-sub">{_e(b.sub)}</p>' if b.sub else "")
            + f'<div class="dots-plot" role="img" aria-label="{_e(_dots_aria(b))}">{body}{xrow}'
            + (f'<p class="dots-note">{_e(b.note)}</p>' if b.note else "") + '</div></section>')


# Sets: a label, count small outlined blocks and a text, a row each. When the widest label, the
# widest run of blocks and the widest text fit one line at the narrowest page they stand in three
# aligned columns; otherwise each item takes two lines (the label, then the blocks with the text
# at the right, the blocks narrowed to fit).
SETS_LINE_PX, SETS_GAP_PX, SETS_COL_GAP = {False: 20, True: 19}, 1, 10
SETS_BLOCK_GAP = 3


def _sets_wide(b) -> bool:
    """Every item on one line at the narrowest page."""
    lab = max(_tw(i.label, 16) for i in b.items)
    blk = max(i.count for i in b.items) * (DOTS_SB_W + SETS_BLOCK_GAP) - SETS_BLOCK_GAP
    txt = max(_tw(i.text, 16, True) for i in b.items)
    return lab + blk + txt + 2 * SETS_COL_GAP <= DOTS_W


def _sets_block_w(item, text_w) -> int:
    """A block's width in the two-line form: as wide as the line left of the text allows."""
    room = DOTS_W - text_w - SETS_COL_GAP
    return int(max(10, min(DOTS_SB_W, (room - (item.count - 1) * SETS_BLOCK_GAP) / item.count)))


def _sets_px(b, vw, tight=False) -> float:
    line = SETS_LINE_PX[tight]
    if _sets_wide(b):
        return line * len(b.items) + SETS_GAP_PX * (len(b.items) - 1)
    w = vw - 2 * _side(vw)
    return sum(line * _wrap(i.label, w, 16) + line for i in b.items) + 6 * (len(b.items) - 1)


def _sets_svg(count, width) -> str:
    rects = "".join(f'<rect class="dots-sb" x="{k * (width + SETS_BLOCK_GAP) + 1}" y="1" '
                    f'width="{width - 2}" height="{DOTS_SB_H - 2}"/>' for k in range(count))
    return (f'<svg class="sets-k" width="{count * (width + SETS_BLOCK_GAP) - SETS_BLOCK_GAP}" '
            f'height="{DOTS_SB_H}" aria-hidden="true" focusable="false">{rects}</svg>')


def _sets_block(b) -> str:
    aria = "; ".join(f"{i.label}: {i.count} block{'s' * (i.count != 1)}, {i.text}" for i in b.items)
    if _sets_wide(b):
        cells = "".join(f'<span class="sets-l">{_e(i.label)}</span>{_sets_svg(i.count, DOTS_SB_W)}'
                        f'<span class="sets-t">{_e(i.text)}</span>' for i in b.items)
        return f'<div class="b-sets sets-wide" role="img" aria-label="{_e(aria)}">{cells}</div>'
    rows = "".join(
        f'<div class="sets-it"><span class="sets-l">{_e(i.label)}</span><div class="sets-r">'
        f'{_sets_svg(i.count, _sets_block_w(i, _tw(i.text, 16, True)))}'
        f'<span class="sets-t">{_e(i.text)}</span></div></div>' for i in b.items)
    return f'<div class="b-sets" role="img" aria-label="{_e(aria)}">{rows}</div>'


# Days: a row a day. A glyph for the sky, the day, an optional chance (a column when any day
# has one of 20 or more) and a bar from low to high on one scale: white under the mark, the
# accent over it, the mark a dashed line drawn only when it lies inside the range the days
# span. A day with no low is a tick at the high. The numbers stand outside the bar's ends and
# the scale keeps room for them. Two forms: full (a 44px row, a 36px glyph, a 24px bar) and
# compact (30px, 28px, 18px), used where days share the page with other items.
DAYS_DH = {"full": 44, "tight": 34, "compact": 30}
DAYS_SKY_PX = {"full": 40, "tight": 40, "compact": 32}
DAYS_DLS = (40, 48, 56, 64, 72)
DAYS_CHANCE_PX = 46
DAYS_GAP_PX = 4
DAYS_KEY_PX = 20
DAYS_BORDER_PX = 2
DAYS_FONT = {"full": (18, 20, 18), "compact": (17, 17, 17)}    # day, high, low/chance


def _day_ink(form) -> tuple:
    return DAYS_FONT["compact" if form == "compact" else "full"]


@dataclasses.dataclass(frozen=True)
class _DaysLayout:
    dl: int
    wet: bool
    wn: float
    lo: int
    hi: int
    pl: float                   # percent of the plot kept clear left and right of the scale
    pr: float
    mark_in: bool               # the mark lies inside the range: its line and key are drawn


def _days_layout(b, form) -> _DaysLayout:
    f_day, f_hi, f_lo = _day_ink(form)
    dl = next((c for c in DAYS_DLS if c >= max(_tw(i.label, f_day, True) for i in b.items) + 6),
              DAYS_DLS[-1])
    wet = any((i.chance or 0) >= 20 for i in b.items)
    cols = 3 + wet
    wn = DOTS_W - dl - DAYS_SKY_PX[form if form == "compact" else "full"] \
        - (DAYS_CHANCE_PX if wet else 0) - DAYS_GAP_PX * (cols - 1)
    vals = [i.high for i in b.items] + [i.low for i in b.items if i.low is not None]
    lo, hi = min(vals), max(vals)
    lm = max((_tw(str(i.low), f_lo) + 9 for i in b.items if i.low is not None), default=4.0)
    rm = max(_tw(str(i.high), f_hi, True) + 10 for i in b.items)
    return _DaysLayout(dl, wet, wn, lo, hi, lm / wn * 100, rm / wn * 100,
                       bool(b.mark and lo < b.mark.value < hi))


def _days_x(lay, t) -> float:
    span = (lay.hi - lay.lo) or 1
    return lay.pl + (t - lay.lo) / span * (100 - lay.pl - lay.pr)


def _days_key(b, lay) -> bool:
    return lay.mark_in


def _days_px(b, form="full", tight=False) -> float:
    lay = _days_layout(b, form)
    dh = DAYS_DH["compact" if form == "compact" else "tight" if tight else "full"]
    return DAYS_BORDER_PX + dh * len(b.items) + (DAYS_KEY_PX if _days_key(b, lay) else 0)


SKY_CLOUD = "#a8a8a8"


def _sun(cx, cy, r) -> str:
    rays = "".join(f'<path d="M{cx} {cy - r - 3}v-3.5" transform="rotate({a} {cx} {cy})"/>'
                   for a in range(0, 360, 45))
    return f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="#fff"/>{rays}'


def _cloud(dy=0) -> str:
    return (f'<path fill="{SKY_CLOUD}" d="M10 {29 + dy}a6 6 0 0 1 0-12 8 8 0 0 1 15-2 7 7 0 0 1 2 14z"/>')


SKY_GLYPHS = {
    "sunny": _sun(18, 18, 8),
    "mostly-sunny": _sun(16, 15, 7) + f'<path fill="{SKY_CLOUD}" d="M19 32a4.5 4.5 0 0 1 0-9 6 6 0 0 1 11-1 5 5 0 0 1 1 10z"/>',
    "partly-sunny": _sun(23, 12, 6) + _cloud(3),
    "cloudy": _cloud(),
    "rain": _cloud(-7) + '<path d="M11 26l-2 7M18 26l-2 7M25 26l-2 7"/>',
    "snow": _cloud(-7) + '<path d="M11 25v9M7 27.25l8 4.5M15 27.25l-8 4.5M25 25v9M21 27.25l8 4.5M29 27.25l-8 4.5"/>',
    "storms": _cloud(-8) + '<path fill="#000" d="M20 22l-6 8h5l-3 6 8-9h-5z"/>',
    "fog": _cloud(-9) + '<path d="M6 24h24M9 29h18M6 34h24"/>',
    "ice": _cloud(-7) + '<path d="M10 26l-2 7M26 26l-2 7M18 25v9M14 27.5l8 4M22 27.5l-8 4"/>',
}


def _sky_svg(sky, size) -> str:
    return (f'<svg class="days-sky" width="{size}" height="{size}" viewBox="0 0 36 36" fill="none" '
            f'stroke="#000" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" '
            f'aria-hidden="true" focusable="false">{SKY_GLYPHS[sky]}</svg>')


def _days_aria(b) -> str:
    out = []
    for i in b.items:
        s = f"{i.label}: {i.sky.replace('-', ' ')}, high {i.high}"
        if i.low is not None:
            s += f", low {i.low}"
        if i.chance is not None and i.chance >= 20:
            s += f", {i.chance} percent chance"
        out.append(s)
    if b.mark:
        out.append(f"{b.mark.text}: {b.mark.value}")
    return ". ".join(out)


def _day_num(lay, mark_x, x, value, cls, size, bold, anchor) -> tuple:
    """A temperature beside its bar's end: `x` percent, 5px (6 for the high) clear of it. Returns
    the markup and whether the mark's dashed line would touch it (the row then breaks the line
    round the number; the box is judged wider than the text so a font a little wider is safe)."""
    w = _tw(str(value), size, bold) * 1.15
    dx = 6 if anchor == "start" else -5
    text = (f'<text class="{cls}" x="{dx}" y="0" text-anchor="{anchor}" '
            f'dominant-baseline="central">{value}</text>')
    px = x * lay.wn / 100
    span = (px + dx - 4, px + dx + w + 4) if anchor == "start" else (px + dx - w - 4, px + dx + 4)
    hit = mark_x is not None and span[0] <= mark_x * lay.wn / 100 <= span[1]
    return f'<svg x="{_n(x)}%" y="50%">{text}</svg>', hit


def _days_block(b, form="full") -> str:
    lay = _days_layout(b, form)
    mark_x = _days_x(lay, b.mark.value) if lay.mark_in else None
    sky_px = 28 if form == "compact" else 36
    f_hi, f_lo = _day_ink(form)[1:]
    rows = []
    for it in b.items:
        hx = _days_x(lay, it.high)
        parts, nums, hit = [], [], False
        bar_h = 18 if form == "compact" else 24
        y = f'y="{-bar_h // 2}" height="{bar_h}"'
        if it.low is None:
            parts.append(f'<svg y="50%"><rect class="days-pin" x="{_n(hx)}%" {y} width="6" '
                         f'transform="translate(-3 0)"/></svg>')
        else:
            lx = _days_x(lay, it.low)
            m = b.mark.value if b.mark else None
            cut = it.low if m is None else min(max(m, it.low), it.high)    # white up to here, accent after
            cx = _days_x(lay, cut)
            segs = ""
            if cut > it.low:
                segs += f'<rect class="days-w" x="{_n(lx)}%" {y} width="{_n(cx - lx)}%"/>'
            if cut < it.high:
                segs += f'<rect class="days-a" x="{_n(cx)}%" {y} width="{_n(hx - cx)}%"/>'
            parts.append(f'<svg y="50%">{segs}<rect class="days-o" x="{_n(lx)}%" {y} '
                         f'width="{_n(hx - lx)}%"/></svg>')
            svg, h = _day_num(lay, mark_x, lx, it.low, "days-lo", f_lo, False, "end")
            nums.append(svg)
            hit = hit or h
        svg, h = _day_num(lay, mark_x, hx, it.high, "days-hi", f_hi, True, "start")
        nums.append(svg)
        hit = hit or h
        if mark_x is not None:
            m = _n(mark_x)
            parts.insert(0, f'<svg y="50%"><line class="days-fz" x1="{m}%" y1="-50%" x2="{m}%" y2="-15"/>'
                            f'<line class="days-fz" x1="{m}%" y1="15" x2="{m}%" y2="50%"/></svg>' if hit else
                            f'<line class="days-fz" x1="{m}%" y1="0" x2="{m}%" y2="100%"/>')
        parts += nums
        chance = (f'<em class="days-c">{it.chance}%</em>' if (it.chance or 0) >= 20 else
                  '<em class="days-c"></em>') if lay.wet else ""
        rows.append(f'<div class="days-row"><b class="days-d">{_e(it.label)}</b>'
                    f'{_sky_svg(it.sky, sky_px)}{chance}'
                    f'<div class="days-p"><svg class="days-pl" aria-hidden="true" focusable="false">'
                    f'{"".join(parts)}</svg></div></div>')
    key = ""
    if mark_x is not None:
        px = mark_x * lay.wn / 100
        half = _tw(b.mark.text, 14, True) / 2
        anchor, x = (("start", "0") if px - half < 0 else ("end", "100%") if px + half > lay.wn
                     else ("middle", f"{_n(mark_x)}%"))
        key = (f'<div class="days-key"><svg class="days-pl" aria-hidden="true" focusable="false">'
               f'<text class="days-kt" x="{x}" y="15" text-anchor="{anchor}">{_e(b.mark.text)}</text>'
               f'</svg></div>')
    cls = f"b-days days-dl-{lay.dl}" + (" days-wet" if lay.wet else "") \
        + (" days-compact" if form == "compact" else "")
    return (f'<div class="{cls}" role="img" aria-label="{_e(_days_aria(b))}">{"".join(rows)}{key}</div>')


# Panels and hills: two blocks that carry small pictures (card.Picture). A deterministic writer's
# only; the bytes were validated as a PNG (card._picture) and are embedded as a data: URI the
# renderer builds from them, so a page needs no second file to read offline and no policy beyond
# the one every page has (it names no img-src), and publish.py stays text only. Nothing of the card
# is ever written as markup: every string goes through _e, every number through _n.

def _data_uri(pic) -> str:
    return "data:image/png;base64," + pic.b64


# Panels: 1 or 2 stacked, each a 3px black border round a flat pale ground over a white floor
# (a black rule above it), the picture standing at the left (up to 62% of the width, fitted to the
# height) and the figure, caption and lines right-aligned in the other 38%. Panels share the
# page's free height: each is PANEL_MIN_PX at least (tight tier: PANEL_MIN_TIGHT_PX) and grows to
# PANEL_MAX_PX (a lone panel to PANEL_MAX_ONE_PX) and no further, so a short page ends with room
# below it rather than a stretched panel. The figure shrinks to the text column (theme.css reads
# --em, set by the pn-e<n> class in quarter ems). A panel's text is never clipped: the column's min-height is the panel's, and one taller
# than PANEL_MAX_PX has no cap (pn-grow).
PANEL_MIN_PX, PANEL_MIN_TIGHT_PX = 220, 208
PANEL_MAX_PX, PANEL_MAX_ONE_PX = 304, 360
PANEL_GAP_PX, PANEL_GAP_TIGHT_PX = 9, 6
PANEL_BORDER_PX = 3
PANEL_TEXT_SHARE = 0.38           # theme.css .pn-txt width; the picture takes at most the rest (62%)
PANEL_PAD = (10, 12, 48, 4)       # the text column's padding: top, right, bottom (the 40px floor and 8), left
PANEL_FIG_MAX_PX, PANEL_FIG_MIN_PX, PANEL_FIG_LEAD = 82, 24, 0.9
PANEL_CAP_PX, PANEL_CAP_LEAD, PANEL_CAP_GAP = 19, 1.2, 7
PANEL_LINE_PX, PANEL_LINE_LEAD, PANEL_LINES_GAP = 17, 1.25, 8
PANEL_EM_STEPS = 24               # pn-e1 .. pn-e24: the figure's width in quarter ems


def _panel_text_w(vw) -> float:
    """Width in px of the text column's content (what theme.css leaves inside the padding)."""
    inner = vw - 2 * _side(vw) - 2 * PANEL_BORDER_PX
    return inner * PANEL_TEXT_SHARE - PANEL_PAD[1] - PANEL_PAD[3]


def _fig_steps(figure) -> int:
    """The figure's width as a count of quarter ems, rounded up (bold digits), for pn-e<n>."""
    em = sum(_em(c, True) for c in figure) * FIT_WIDTH_MARGIN
    return max(1, min(PANEL_EM_STEPS, math.ceil(em * 4)))


def _panel_fig_px(figure, vw) -> int:
    """The font size theme.css gives the figure: the column's width over its width in ems, at most
    82px and at least 24px."""
    return int(max(PANEL_FIG_MIN_PX, min(PANEL_FIG_MAX_PX, _panel_text_w(vw) / (_fig_steps(figure) / 4))))


def _panel_text_px(p, vw) -> float:
    """The height of a panel's own content: what it needs, not what the page gives it."""
    w = _panel_text_w(vw)
    h = PANEL_PAD[0] + PANEL_PAD[2] + 2 * PANEL_BORDER_PX
    if p.figure:
        h += _panel_fig_px(p.figure, vw) * PANEL_FIG_LEAD
    if p.caption:
        h += PANEL_CAP_GAP + PANEL_CAP_PX * PANEL_CAP_LEAD * _wrap(p.caption, w, PANEL_CAP_PX, True)
    if p.lines:
        h += PANEL_LINES_GAP + sum(PANEL_LINE_PX * PANEL_LINE_LEAD * _wrap(x, w, PANEL_LINE_PX, True)
                                   for x in p.lines)
    return h


def _panel_grows(p) -> bool:
    """True when the text needs more than a panel's tallest height at either phone size."""
    return any(_panel_text_px(p, vw) > PANEL_MAX_PX for vw, _ in FIT_VIEWPORTS)


def _panels_px(b, vw, tight=False) -> float:
    floor = PANEL_MIN_TIGHT_PX if tight else PANEL_MIN_PX
    gap = PANEL_GAP_TIGHT_PX if tight else PANEL_GAP_PX
    return (sum(max(floor, _panel_text_px(p, vw)) for p in b.items) + gap * (len(b.items) - 1))


def _panels_block(b) -> str:
    out = []
    for p in b.items:
        txt = ""
        if p.figure:
            txt += f'<p class="pn-fig pn-e{_fig_steps(p.figure)}">{_e(p.figure)}</p>'
        if p.caption:
            txt += f'<p class="pn-cap">{_e(p.caption)}</p>'
        if p.lines:
            txt += '<p class="pn-lines">' + "".join(f"<span>{_e(x)}</span>" for x in p.lines) + "</p>"
        cls = f"pn pn-{p.ground}" + (" pn-grow" if _panel_grows(p) else "")
        out.append(f'<figure class="{cls}"><div class="pn-art"><span class="pn-floor"></span>'
                   f'<img class="pn-img" src="{_e(_data_uri(p.picture))}" alt="{_e(p.picture.alt)}" '
                   f'width="{p.picture.width}" height="{p.picture.height}"></div>'
                   f'<div class="pn-txt">{txt}</div></figure>')
    return f'<div class="b-panels pn-n{len(b.items)}" role="group">{"".join(out)}</div>'


# Hills: a row per series, each a hill under a thick black line from the first point to the last,
# time left to right by date and ending at HILL_XEND percent of the width, a dashed line from there
# up to a goal flag at the right edge (no line when the last value is at the goal: the flag then
# stands at the point's height), the picture on the line at the last point, the first and last
# value printed and the first and last date under the baseline. The scale is per row: the lowest
# value sits 0.5 of the value range above the baseline (room for the first value's label inside
# the hill) and the top is the highest of the values and the goal, with 25% more above it when
# the row has a picture. The text at the top left has a band of its own, HILL_TOP_PX, above the
# plot, so no hill can reach it. Rows are fixed heights by count and tier (HILL_ROW_PX): three
# rows, the title and the pager fit 412 x 714. The shape is one svg in a 100 x 100 box
# (preserveAspectRatio none, strokes non-scaling), the pictures, flag and labels another in
# percent and px, as the dots block does.
HILL_TOP_PX, HILL_DATES_PX = 56, 22
HILL_ROW_PX = {False: {1: 216, 2: 200, 3: 168}, True: {1: 216, 2: 190, 3: 158}}
HILL_GAP_PX = {False: 6, True: 4}
HILL_XEND = 62.0                 # percent of the width where the line ends
HILL_FLAG_X = 97.5               # percent: the pole
HILL_POLE_PX, HILL_FLAG_W, HILL_FLAG_H = 46, 52, 26
HILL_BASE_ROOM, HILL_PIC_ROOM = 0.5, 0.25
HILL_PIC_MAX_H, HILL_PIC_MAX_W, HILL_PIC_MIN_H = 100, 90, 28
HILL_INSIDE_MIN_PX = 30          # depth under the last point that holds its label inside the hill
HILL_NARROW_W = 324              # the plot's width at 360px, the narrowest the theme is built for
HILL_FLAG_FILL = "#f7c325"
HILL_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _hill_row_px(n, tight=False) -> int:
    return HILL_ROW_PX[bool(tight)][n]


def _hills_px(b, tight=False) -> float:
    n = len(b.items)
    return _hill_row_px(n, tight) * n + HILL_GAP_PX[bool(tight)] * (n - 1)


def _hill_date(iso, year) -> str:
    d = _date.fromisoformat(iso)
    return f"{HILL_MONTHS[d.month - 1]} {d.day}" + (f" {d.year}" if year else "")


@dataclasses.dataclass(frozen=True)
class _HillGeom:
    xs: tuple            # percent of the width, per point
    ys: tuple            # percent of the plot's height from its top, per point
    goal_y: float        # where the flag's pole stands
    reached: bool        # the last value is at or above the goal: no dashed line


def _hill_geom(h) -> _HillGeom:
    days = [_date.fromisoformat(p.date) for p in h.points]
    span = (days[-1] - days[0]).days
    xs = tuple(HILL_XEND * (d - days[0]).days / span for d in days)
    vals = [p.value for p in h.points]
    reached = vals[-1] >= h.goal
    lo, hi = min(vals), max(vals) if reached else max(max(vals), h.goal)
    rng = (hi - lo) or max(abs(hi) * 0.1, 1.0)
    base = lo - HILL_BASE_ROOM * rng
    if h.picture:
        hi += HILL_PIC_ROOM * (hi - base)
    ys = tuple(100 - (v - base) / (hi - base) * 100 for v in vals)
    return _HillGeom(xs, ys, ys[-1] if reached else 100 - (h.goal - base) / (hi - base) * 100, reached)


def _hill_pic_size(h, g, plot_px) -> tuple:
    """(width, height) in px of the picture: as tall as the room above the last point allows, up to
    100px, and not into the text at the top left when that is as wide as the picture's reach."""
    pic = h.picture
    text_w = max(_tw(h.label, 18, True),
                 (_tw(h.figure, 32, True) + (6 + _tw(h.figure_text, 18, True) if h.figure_text else 0))
                 if h.figure else 0)
    ground = plot_px * g.ys[-1] / 100           # px of plot above the point
    room = ground + HILL_TOP_PX - 2
    ar = pic.width / pic.height
    ht = min(HILL_PIC_MAX_H, HILL_PIC_MAX_W / ar, room)
    if HILL_XEND / 100 * HILL_NARROW_W - ht * ar / 2 < text_w + 6:
        ht = min(ht, ground - 2)                # the text is in the way: stay below it
    ht = max(HILL_PIC_MIN_H, ht)
    return ht * ar, ht


def _hill_aria(h, year) -> str:
    out = [h.label + (f": {h.figure}" + (f" {h.figure_text}" if h.figure_text else "") if h.figure else "")]
    first, last = h.points[0], h.points[-1]
    out.append(f"{_label_num(first.value)} on {_hill_date(first.date, year)}, "
               f"{_label_num(last.value)} on {_hill_date(last.date, year)}, goal {_label_num(h.goal)}")
    if h.picture:
        out.append(h.picture.alt)
    return ". ".join(out)


def _hill_row(h, row_px) -> str:
    g = _hill_geom(h)
    plot = row_px - HILL_TOP_PX - HILL_DATES_PX
    year = h.points[0].date[:4] != h.points[-1].date[:4]
    pts = [(x, y) for x, y in zip(g.xs, g.ys)]
    line = " ".join(f"{_n(x)},{_n(y)}" for x, y in pts)
    xn, yn = pts[-1]
    shape = (f'<polygon class="hl-fill" points="{line} {_n(xn)},100 0,100"/>'
             f'<polyline class="hl-line" points="{line}"/>'
             f'<line class="hl-base" x1="0" y1="100" x2="100" y2="100"/>')
    if not g.reached:
        shape += (f'<line class="hl-dash" x1="{_n(xn)}" y1="{_n(yn)}" x2="{_n(HILL_FLAG_X)}" '
                  f'y2="{_n(g.goal_y)}"/>')
    over = ""
    flag = _label_num(h.goal)
    fs = 16 if len(flag) <= 4 else 14 if len(flag) <= 5 else 12
    pole, fw, fh = HILL_POLE_PX, HILL_FLAG_W, HILL_FLAG_H
    over += (f'<svg x="{_n(HILL_FLAG_X)}%" y="{_n(g.goal_y)}%" overflow="visible">'
             f'<path class="hl-pole" d="M0 0V-{pole}"/>'
             f'<path class="hl-flag" d="M0 -{pole}h-{fw}l8 {fh // 2}l-8 {fh // 2}h{fw}z"/>'
             f'<text class="hl-ft-t" x="{-fw // 2 + 4}" y="{-pole + fh // 2 + fs * 0.36:.1f}" '
             f'text-anchor="middle" font-size="{fs}">{_e(flag)}</text></svg>')
    if h.picture:
        w, ht = _hill_pic_size(h, g, plot)
        over += (f'<svg x="{_n(xn)}%" y="{_n(yn)}%" overflow="visible"><image '
                 f'href="{_e(_data_uri(h.picture))}" x="{_n(-w / 2)}" y="{_n(-ht + 2)}" '
                 f'width="{_n(w)}" height="{_n(ht)}" preserveAspectRatio="xMidYMax meet"/></svg>')
    over += (f'<text class="hl-v hl-v-in" x="8" y="100%" dy="-6">{_e(_label_num(h.points[0].value))}</text>')
    depth = plot * (100 - yn) / 100
    last = _e(_label_num(h.points[-1].value))
    if depth >= HILL_INSIDE_MIN_PX:
        over += f'<text class="hl-v hl-v-in" x="{_n(xn)}%" dx="-8" y="100%" dy="-6" text-anchor="end">{last}</text>'
    else:
        low = plot * yn / 100 + 22 > plot - 6
        y, dy = ("100%", -6) if low else (f"{_n(yn)}%", 22)
        over += f'<text class="hl-v" x="{_n(xn)}%" dx="8" y="{y}" dy="{dy}">{last}</text>'
    over += (f'<text class="hl-d" x="0" y="100%" dy="19">{_e(_hill_date(h.points[0].date, year))}</text>'
             f'<text class="hl-d" x="{_n(xn)}%" y="100%" dy="19" text-anchor="middle">'
             f'{_e(_hill_date(h.points[-1].date, year))}</text>')
    top = f'<span class="hl-label">{_e(h.label)}</span>'
    if h.figure:
        top += f'<span class="hl-fig">{_e(h.figure)}' + (
            f'<span class="hl-ft"> {_e(h.figure_text)}</span>' if h.figure_text else "") + "</span>"
    return (f'<figure class="hl" role="img" aria-label="{_e(_hill_aria(h, year))}">'
            f'<p class="hl-t">{top}</p><div class="hl-plot">'
            f'<svg class="hl-shape" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true" '
            f'focusable="false">{shape}</svg>'
            f'<svg class="hl-over" aria-hidden="true" focusable="false">{over}</svg></div></figure>')


def _hills_block(b) -> str:
    n = len(b.items)
    rows = "".join(_hill_row(h, _hill_row_px(n)) for h in b.items)
    return f'<div class="b-hills hl-n{n}" role="group">{rows}</div>'


CHOSEN_GLYPH = "\u2713"     # A check means "chosen", nothing else
MARKED_GLYPH = "\u2717"     # The end page's marked button
NBSP = "\u00a0"
ROW_PX = 316                # 360 less the 22px side padding on both sides
BUTTON_GAP_PX = 6
BUTTON_CHROME_PX = 12       # 2px border and 4px padding each side
ROWS_CHROME_PX = 8          # two to a row: 2px border and 2px padding each side
GLYPH_EM = 1.116            # the check and the no-break space after it, in ems
FIT_MARGIN = 1.06           # headroom for a font a little wider than the one measured

# Advance widths in 1/1000 em of Liberation Sans Bold (Arial Bold's metrics) for
# ASCII 32 to 126, measured in headless Chrome. Roboto, the device's face, is no
# wider. Used only to decide a layout, never to size anything.
_BOLD_WIDTHS = (
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
    975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
    333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
    611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
)
_BOLD_OTHER = 650           # any other character, in 1/1000 em


def _label_px(label, px) -> float:
    """The estimated width of `label` in bold type of `px` px, with the
    check mark and its space (the chosen answer is the widest state)."""
    units = sum(_BOLD_WIDTHS[ord(c) - 32] if 32 <= ord(c) < 127 else _BOLD_OTHER
                for c in label)
    return (units / 1000 + GLYPH_EM) * px * FIT_MARGIN


def _fits(labels, column, px, chrome=BUTTON_CHROME_PX) -> bool:
    return all(_label_px(x, px) <= column - chrome for x in labels)


def _ask_layout(labels) -> str:
    """A class for how the answers lay out at 360px so no label is ever
    broken mid-phrase ("Ask / again"), from the measured widths above. Side by
    side when every label, as the chosen answer with its check, fits its
    equal-width column (16px type in four, 18px in fewer); otherwise whole
    buttons wrap two to a row (`ask-rows`, 16px, an odd last one across both)
    when every label fits half the width; only labels that do not fit even there
    stack one to a row (`ask-stack`)."""
    n = len(labels)
    column = (ROW_PX - BUTTON_GAP_PX * (n - 1)) / n
    if _fits(labels, column, 16 if n == 4 else 18):
        return ""
    if _fits(labels, (ROW_PX - BUTTON_GAP_PX) / 2, 16, ROWS_CHROME_PX):
        return " ask-rows"
    return " ask-stack"


def _ask(b, base, state) -> str:
    """`state` is ("open", token), ("answered", label) or None; `base` is
    the configured answers url or None (answers disabled). Only a validated
    token (32 hex) and a validated answer id are ever put in a form action, and
    both are escaped. An open answer is a form with one submit button
    (a native button, so it is focusable and announced as one).

    A check mark is the chosen answer and nothing else. A recommended
    answer (tone good) is said in a line under the question while the ask is
    open, and is not marked in the button; once the ask is answered the chosen
    answer is "check, no-break space, label" and every other is closed. The
    status slot above the buttons (`ask-slot`) has the same height in every
    state."""
    token = state[1] if state and state[0] == "open" else None
    live = bool(base and token and TOKEN_RE.fullmatch(token))
    # A switch ask that is answered and can still be changed: every answer stays a
    # live one-button form, the chosen one marked (`state` is
    # ("switchable", token, chosen answer id), see answers.ask_state).
    stoken = state[1] if state and state[0] == "switchable" else None
    switched = bool(base and stoken and TOKEN_RE.fullmatch(stoken))
    if switched:
        token = stoken
    answered = state[1] if state and state[0] == "answered" else None
    items = []
    for a in b.answers:
        cls = f"ask-answer{_tone(a.tone)}"
        if switched:
            chosen = a.id == state[2]
            action = _e(f"{base}/{token}/{a.id}")
            items.append(
                f'<li><form method="post" action="{action}" class="ask-form">'
                f'<button class="{cls}{" ask-answer-chosen" if chosen else ""}" type="submit" '
                f'aria-pressed="{"true" if chosen else "false"}">'
                f'{CHOSEN_GLYPH + NBSP if chosen else ""}{_e(a.label)}</button></form></li>')
        elif live:
            action = _e(f"{base}/{token}/{a.id}")
            items.append(f'<li><form method="post" action="{action}" class="ask-form">'
                         f'<button class="{cls}" type="submit">{_e(a.label)}</button>'
                         '</form></li>')
        elif answered is not None and a.label == answered:
            answered = None   # the first match is the one that was chosen
            items.append(f'<li><span class="{cls} ask-answer-chosen">'
                         f'{CHOSEN_GLYPH}{NBSP}{_e(a.label)}</span></li>')
        else:
            items.append(f'<li><span class="{cls} ask-answer-off">{_e(a.label)}</span></li>')
    # One status slot between the question and the buttons, reserved on every
    # ask, so a tap changes no height. Open: the recommendation, or empty.
    # Closed: "Answered" or "No longer open" (the chosen button names the answer).
    slot = ""
    if base:
        if switched:
            slot = "<b>Answered.</b> Tap another to change."
        elif live:
            rec = [a.label for a in b.answers if a.tone == "good"]
            if rec:
                slot = "Recommended: <b>" + _e(", ".join(rec)) + "</b>"
        else:
            slot = "<b>Answered</b>" if state and state[0] == "answered" else "<b>No longer open</b>"
        slot = f'<p class="ask-slot" aria-live="polite">{slot}</p>'
    layout = _ask_layout([a.label for a in b.answers])
    top, cls = "", "b-ask"
    if b.heading or b.lines:      # a boxed ask: heading, what it covers, then the question
        cls = "b-ask b-ask-box"
        if b.heading:
            top += f'<h2 class="b-heading ask-heading">{_e(b.heading)}</h2>'
        if b.lines:
            one = " ask-lines-one" if len(b.lines) == 1 else ""
            top += (f'<ul class="ask-lines{one}">'
                    + "".join(f"<li>{_e(x)}</li>" for x in b.lines) + "</ul>")
    if b.switch and (live or switched):
        cls += " b-switch"
    return (f'<section class="{cls}">{top}<p class="ask-text">{_e(b.text)}</p>{slot}'
            f'<ul class="ask-answers ask-n-{len(items)}{layout}">'
            f'{"".join(items)}</ul></section>')


# The row is the two 56px buttons and nothing else. It follows the story in flow,
# 12px under the last block, and keeps at least 24px from the pager (the mis-tap guard): the
# pager's own margin is 10px (4px tight), so the row pads 14px (20px tight) under itself.
# REACT_ROW_PX is the worst-case cost a writer budgets for a story that carries a reaction:
# 12 + 56 + 14 = 82px beyond the pager's existing margin. It is the single source the
# instance reads; the fit math (paginate) uses its parts. Measured in Chrome by
# test_edition_react.
REACT_ABOVE_PX = 12
REACT_BUTTON_PX = 56
REACT_BELOW_PX = {False: 14, True: 20}
REACT_ROW_PX = REACT_ABOVE_PX + REACT_BUTTON_PX + REACT_BELOW_PX[False]


def _react(react_id, base, state) -> str:
    """The reaction row at the end of a story screen: two plain outlined 56px
    buttons and nothing else (no question, no recommendation, no rule, no status slot).
    `state` is what answers.ask_state says about answers.react_ask(react_id):
    ("open", token) draws two one-tap forms, ("answered", label) the chosen answer
    as "check, label" and the other closed, and anything else draws nothing, so
    the page never shows a dead button. Without `base` (no answers_url) there is nothing
    to draw. State lives in the buttons themselves."""
    if not base or not state or state[0] not in ("open", "answered"):
        return ""
    ask = answersmod.react_ask(react_id)
    token = state[1] if state[0] == "open" else None
    live = bool(token and TOKEN_RE.fullmatch(token))
    if state[0] == "open" and not live:
        return ""
    chosen = state[1] if state[0] == "answered" else None
    items = []
    for a in ask.answers:
        if live:
            items.append(f'<li><form method="post" action="{_e(f"{base}/{token}/{a.id}")}" class="ask-form">'
                         f'<button class="ask-answer react-answer react-{a.id}" type="submit">{_e(a.label)}</button>'
                         '</form></li>')
        elif a.label == chosen:
            chosen = None
            items.append(f'<li><span class="ask-answer react-answer react-{a.id} ask-answer-chosen">'
                         f'{CHOSEN_GLYPH}{NBSP}{_e(a.label)}</span></li>')
        else:
            items.append(f'<li><span class="ask-answer react-answer react-{a.id} ask-answer-off">'
                         f'{_e(a.label)}</span></li>')
    return (f'<section class="b-react"><ul class="ask-answers ask-n-2 react-answers">'
            f'{"".join(items)}</ul></section>')


def _feedback(asks, base, token_for, date) -> str:
    """The end page's "not useful today" block. `asks` is
    answers.feedback_asks: one ask per channel, each with one answer. Each
    channel is its own form (its own token), so any number can be tapped. These
    asks are toggles: a flagged channel is a filled button "X label" that is
    still a form (a second tap clears it; `aria-pressed` says which state it is
    in). A flag whose token has expired, or whose handler may have run, is the
    same filled button with no form. With nothing open and nothing flagged it is
    one line."""
    items, live, done = [], 0, 0
    for _cid, ask in asks:
        st = token_for(date, answersmod.FEEDBACK_CHANNEL, ask) if token_for else None
        a = ask.answers[0]
        kind = st[0] if st else None
        token = st[1] if st and kind in ("open", "marked") and TOKEN_RE.fullmatch(st[1]) else None
        if token:
            live += 1
            done += kind == "marked"
            action = _e(f"{base}/{token}/{a.id}")
            marked = kind == "marked"
            cls = "ask-answer ask-answer-chosen" if marked else "ask-answer"
            text = f"{MARKED_GLYPH}{NBSP}{_e(a.label)}" if marked else _e(a.label)
            items.append(f'<li><form method="post" action="{action}" class="ask-form">'
                         f'<button class="{cls}" type="submit" '
                         f'aria-pressed="{"true" if marked else "false"}">{text}</button>'
                         '</form></li>')
        elif kind in ("marked", "answered"):
            done += 1
            items.append(f'<li><span class="ask-answer ask-answer-chosen">'
                         f'{MARKED_GLYPH}{NBSP}{_e(a.label)}</span></li>')
        else:
            items.append(f'<li><span class="ask-answer ask-answer-off">{_e(a.label)}</span></li>')
    if not live and not done:
        # A closed end-page ask is one line, not a question with dead buttons.
        return '<p class="ask-closed">Answers closed for this edition.</p>'
    hint = f'<p class="ask-hint">{_e(answersmod.FEEDBACK_HINT)}</p>' if live else ""
    return (f'<section class="b-ask b-feedback"><p class="ask-text">'
            f'{_e(answersmod.FEEDBACK_HEADING)}</p>{hint}'
            f'<ul class="ask-answers ask-grid">{"".join(items)}</ul></section>')


SOURCE_PREFIX_RE = re.compile(r"source:\s*", re.IGNORECASE)


BUTTON_CHARS = 12          # a closing link this short is the heavy button
LAYERS_BUTTON_CHARS = 28   # on a layers screen with a single link it may be this long


def _button_chars(blocks) -> int:
    """The longest closing link that is a button: 12 characters, or 28 when the screen has a
    layers block and this one link (the Read action is the page's one primary button)."""
    links = sum(isinstance(b, cardmod.Link) for b in blocks)
    return LAYERS_BUTTON_CHARS if links == 1 and any(isinstance(b, cardmod.Layers) for b in blocks) \
        else BUTTON_CHARS


def _is_source(b, last, limit=BUTTON_CHARS) -> bool:
    """A link block is a source unless it is the closing short-label button."""
    return isinstance(b, cardmod.Link) and not (last and len(b.text) <= limit)


def _chip_label(text) -> str:
    """The link label without a leading literal "Source: " (display only)."""
    out = SOURCE_PREFIX_RE.sub("", text, count=1) if SOURCE_PREFIX_RE.match(text) else text
    return out if out.strip() else text


@dataclasses.dataclass(frozen=True)
class _ReactRow:
    """Stands for a screen's reaction row while pages are measured and cut. It is
    the last thing on a screen, travels with the block before it like the closing
    button, and is never in a Page's blocks (the renderer draws the row from Page.react)."""
    id: str


def group_sources(blocks, closing=True):
    """(kept blocks with their paragraph markers, source list). `closing` is
    false for a page that is not the last of its screen: none of its blocks is
    the closing button.

    `kept` is a list of (index, marks) for non-source blocks; `sources` is a
    list of (link, number) in first-seen order, deduplicated by href. A source
    link immediately after a text block attaches to that block: with two or
    more distinct sources the paragraph gets "[n]" markers."""
    sources, seen, attach, kept = [], {}, {}, []
    last_i = len(blocks) - 1 - bool(blocks and isinstance(blocks[-1], _ReactRow))
    limit = _button_chars(blocks)
    for i, b in enumerate(blocks):
        if not _is_source(b, closing and i == last_i, limit):
            kept.append(i)
            continue
        key = b.url if _href(b.url) else None
        if key is not None and key in seen:
            n = seen[key]
        else:
            sources.append(b)
            n = len(sources)
            if key is not None:
                seen[key] = n
        if i > 0 and isinstance(blocks[i - 1], cardmod.Text):
            attach.setdefault(i - 1, [])
            if n not in attach[i - 1]:
                attach[i - 1].append(n)
        elif i > 1 and (i - 1) not in kept and isinstance(blocks[i - 2], cardmod.Text):
            # a second link after the same paragraph
            if n not in attach.setdefault(i - 2, []):
                attach[i - 2].append(n)
    return kept, sources, attach


def render_sources(sources) -> str:
    """One strip of chips for every source on the screen. Numbers appear
    only with two or more sources."""
    numbered = len(sources) > 1
    chips = []
    for n, b in enumerate(sources, 1):
        num = f'<span class="src-n">{n}</span> ' if numbered else ""
        label = f"{num}{_e(_chip_label(b.text))}"
        href = _href(b.url)
        if href is None:
            chips.append(f'<span class="src-chip">{label}</span>')
        else:
            chips.append(f'<a class="src-chip" href="{href}" '
                         f'rel="noopener noreferrer">{label}</a>')
    return f'<div class="b-sources"><span class="src-label">Sources</span>{"".join(chips)}</div>'


LAYERS_NAME = "layers"   # the details group: one layer open at a time (edition.js does it where `name` is unsupported)


def _layers(b) -> str:
    """A layers block as native disclosures, the first open. No script is needed to
    open or close one; every field is escaped like any other card text."""
    rows = "".join(
        f'<details class="layer" name="{LAYERS_NAME}"{" open" if k == 0 else ""}>'
        f'<summary class="layer-head"><span class="layer-text">'
        f'<span class="layer-name">{_e(it.label)}</span>'
        f'<span class="layer-gist">{_e(it.gist)}</span></span>'
        f'<span class="layer-mark" aria-hidden="true"></span></summary>'
        f'<div class="layer-body"><p>{_e(it.text)}</p></div></details>'
        for k, it in enumerate(b.items))
    return f'<div class="b-layers">{rows}</div>'


def render_block(b, *, answers_base=None, state=None, neutral=False,
                 last=True, marks=(), btn_limit=BUTTON_CHARS) -> str:
    """`neutral` drops a list's tones (a list next to an ask is not an alert),
    except `bad`: a failure is attention wherever it sits."""
    if isinstance(b, cardmod.Heading):
        return f'<h2 class="b-heading">{_e(b.text)}</h2>'
    if isinstance(b, cardmod.Text):
        if b.role is not None:
            return _marked_text(b, marks)
        mark = "".join(f'<sup class="src-mark">[{int(n)}]</sup>' for n in marks)
        return f'<p class="b-text">{_lines(b.text)}{mark}</p>'
    if isinstance(b, cardmod.ListBlock):
        tones = {i.tone for i in b.items}
        # A tone that every row shares carries no information: draw none (a failure is
        # always drawn).
        keep = not (len(b.items) > 1 and len(tones) == 1 and tones != {"bad"})
        rows = "".join(
            (f'<li class="{_tone(i.tone).strip()}">'
             if i.tone and keep and (not neutral or i.tone == "bad") else "<li>")
            + _row(i) + "</li>" for i in b.items)
        return f'<ul class="b-list">{rows}</ul>'
    if isinstance(b, cardmod.Figures):
        rows = "".join(
            f'<div class="fig{_tone(i.tone)}">'
            f'<dt class="fig-label">{_e(i.label)}</dt>'
            f'<dd class="fig-value">{_e(i.value)}</dd>'
            + (f'<dd class="fig-delta">{_chip(i.delta.dir, i.delta.text, tone=i.delta.tone)}</dd>' if i.delta else "")
            + (f'<dd class="fig-context">{_e(i.context)}</dd>' if i.context else "")
            + "</div>" for i in b.items)
        return f'<dl class="b-figures">{rows}</dl>'
    if isinstance(b, cardmod.Table):
        # A column whose every cell looks like a number is right-aligned and
        # never wraps. Layout only; nothing is inferred about meaning.
        num = [bool(b.rows) and all(NUM_RE.fullmatch(r[i].strip()) for r in b.rows)
               for i in range(len(b.columns))]
        cls = lambda i: ' class="num"' if num[i] else ""
        head = "".join(f"<th{cls(i)}>{_e(c)}</th>" for i, c in enumerate(b.columns))
        body = "".join("<tr>" + "".join(f"<td{cls(i)}>{_e(c)}</td>"
                                        for i, c in enumerate(r)) + "</tr>"
                       for r in b.rows)
        return (f'<table class="b-table"><thead><tr>{head}</tr></thead>'
                f"<tbody>{body}</tbody></table>")
    if isinstance(b, cardmod.Quote):
        src = f'<footer class="b-quote-source">{_e(b.source)}</footer>' if b.source else ""
        return f'<blockquote class="b-quote"><p>{_lines(b.text)}</p>{src}</blockquote>'
    if isinstance(b, cardmod.Link):
        # The heavy button is for a short label ("Read") closing a screen;
        # anything else (a source name mid-page) is a compact row.
        kind = "btn" if last and len(b.text) <= btn_limit else "src"
        href = _href(b.url)
        if href is None:
            return f'<p class="b-link"><span class="{kind}">{_e(b.text)}</span></p>'
        return (f'<p class="b-link"><a class="{kind}" href="{href}" '
                f'rel="noopener noreferrer">{_e(b.text)}</a></p>')
    if isinstance(b, cardmod.Ask):
        return _ask(b, answers_base, state)
    if isinstance(b, cardmod.Layers):
        return _layers(b)
    if isinstance(b, cardmod.Quotes):
        return _quotes(b)
    if isinstance(b, cardmod.Bars):
        return _bars(b)
    if isinstance(b, cardmod.Spark):
        return _spark_block(b)
    if isinstance(b, cardmod.Rows):
        return _rows_block(b)
    if isinstance(b, cardmod.Counts):
        return _counts_block(b)
    if isinstance(b, cardmod.Columns):
        return _columns_block(b)
    if isinstance(b, cardmod.Dots):
        return _dots_block(b)
    if isinstance(b, cardmod.Sets):
        return _sets_block(b)
    if isinstance(b, cardmod.Days):
        return _days_block(b)
    if isinstance(b, cardmod.Panels):
        return _panels_block(b)
    if isinstance(b, cardmod.Hills):
        return _hills_block(b)
    raise TypeError(f"unknown block {type(b).__name__}")


def _screen_file(cid, n) -> str:
    return f"{cid}-{n}.html"


def _nav(back, pos, nxt, next_label) -> str:
    """Back | Home | Next. On a channel's first screen Back would be Home,
    so `back` is None and the bar is two equal buttons, Home | Next. The page
    count lives in the header band only."""
    home = '<a class="nav-home" href="index.html">Home</a>'
    prev = f'<a class="nav-back" href="{_e(back)}">Back</a>' if back else ""
    cls = "nav" if back else "nav nav-2"
    return (f'<nav class="{cls}">{prev}{home}'
            f'<a class="nav-next" href="{_e(nxt)}">{_e(next_label)}</a></nav>')


THEME_COLOR = "#ffffff"
MANIFEST = "manifest.webmanifest"
ICON = "icon.svg"
# A plain page glyph: no text, so nothing from the edition title is embedded.
ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
    '<rect width="512" height="512" fill="#fff"/>'
    '<rect x="96" y="64" width="320" height="384" fill="none" stroke="#000" stroke-width="24"/>'
    '<path d="M148 150h216M148 220h216M148 290h216M148 360h140" '
    'stroke="#000" stroke-width="24"/></svg>\n')


def _manifest(title) -> str:
    """A web app manifest so "Add to Home screen" opens the edition full
    screen. `title` is the raw edition title; json.dumps does the escaping.
    start_url and scope are relative, so the site works under any path."""
    return json.dumps({
        "name": title, "short_name": title[:12],
        "start_url": "index.html", "scope": "./", "display": "standalone",
        "orientation": "portrait",
        "background_color": THEME_COLOR, "theme_color": THEME_COLOR,
        "icons": [{"src": ICON, "sizes": "any", "type": "image/svg+xml",
                   "purpose": "any"}],
    }, indent=2) + "\n"


def _head() -> str:
    """The `$head` placeholder: manifest, theme colour and icon links."""
    return (f'<link rel="manifest" href="{MANIFEST}">\n'
            f'<meta name="theme-color" content="{THEME_COLOR}">\n'
            f'<link rel="icon" href="{ICON}" type="image/svg+xml">')


def _fill(template: Template, name, **values) -> str:
    try:
        return template.substitute(**values)
    except (KeyError, ValueError) as e:
        raise ThemeError(f"{name}: {e}") from e


DATE_RE = re.compile(r"\d{4}-\d\d-\d\d")


SCRIPT = "edition.js"
DEFAULT_SCRIPT = Path(__file__).resolve().parent / "theme" / "default" / SCRIPT
# Scripts from this origin only, no plugins, no <base>. Nothing else is
# restricted, so the stylesheet, inline svg, the view beacon image, links and
# form posts (no form-action) behave as before.
CSP = "script-src 'self'; object-src 'none'; base-uri 'none'"


def _with_script(page, href) -> str:
    """The policy and the one script, last in the head so the policy
    precedes the script. Added here, not through a placeholder, so every theme
    gets them. A page with no `</head>` is left alone."""
    tags = (f'<meta http-equiv="Content-Security-Policy" content="{CSP}">\n'
            f'<script src="{_e(href)}" defer></script>\n')
    return page.replace("</head>", tags + "</head>", 1)


STAMP = "stamp.json"
_HTML_OPEN_RE = re.compile(r"<html\b")


def _with_stamp(page, date, slug):
    """The page's own date, name and content hash as data attributes on its
    `<html>` tag, which the script reads to tell whether a newer build exists.
    The hash covers the finished page as written here, before the attributes, so
    it changes exactly when the page's content does. Returns (page, hash), or
    (page, None) for a page with no `<html` (left alone, and not in the stamp)."""
    if not _HTML_OPEN_RE.search(page):
        return page, None
    digest = hashlib.sha256(page.encode("utf-8")).hexdigest()[:16]
    attrs = (f'<html data-edition-date="{date}" data-page="{_e(slug)}" '
             f'data-page-hash="{digest}"')
    return _HTML_OPEN_RE.sub(lambda m: attrs, page, 1), digest


def _with_seen(page, base, date, slug) -> str:
    """The view beacon, last in the body so it never delays the visible
    page. Added here, not through a theme placeholder, so every theme gets it.
    `slug` is the page's file name without `.html`. A page with no `</body>`
    is left alone."""
    if not base or not DATE_RE.fullmatch(str(date)):
        return page
    tag = (f'<img class="seen" src="{_e(f"{base}/v/{date}/{slug}")}" alt="" '
           'width="1" height="1" aria-hidden="true">\n')
    return page.replace("</body>", tag + "</body>", 1)


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _short_date(day) -> str:
    """"Sat 3 Jan" from an ISO date; the raw text if it is not one."""
    try:
        d = datetime.strptime(str(day), "%Y-%m-%d")
    except ValueError:
        return str(day)
    return f"{WEEKDAYS[d.weekday()][:3]} {d.day} {MONTHS[d.month - 1][:3]}"


def _built(stamp) -> str:
    """"Built Sat 06:00", in the offset the build recorded; fixed English day
    names, so the page never depends on the host locale."""
    try:
        t = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return ""
    return f"Built {WEEKDAYS[t.weekday()][:3]} {t:%H:%M}"


FRESH_MAX_CHARS = 40   # a warn line longer than this names no card (one line at 412px)


def _sat_out(e) -> bool:
    """The channel declared it has nothing today; it is not on the edition."""
    return e.get("status") == "sat_out"


def _not_ok(e) -> bool:
    """A card is not OK when its writer failed (stale or unavailable) or
    it is a placeholder a later step has not replaced. A channel that sat
    out is neither OK nor broken; it is not counted."""
    if _sat_out(e):
        return False
    return e.get("status") != "ok" or e.get("placeholder") is True


def freshness(manifest):
    """(text, ok) for the home page's one-line trust header. All OK reads
    "Built Sat 06:00 · 9 of 9 cards OK". With a failure the build time stays and
    the count is dropped: "Weather failed · built Sat 06:00", or "2 cards failed
    · built Sat 06:00" for two or more (a single name that would not fit one
    line is counted too: "1 card failed")."""
    chans = [e for e in manifest["channels"] if not _sat_out(e)]
    bad = [e for e in chans if _not_ok(e)]
    built = _built(manifest.get("built_at"))
    if not chans:
        return built, True
    if not bad:
        count = f"{len(chans)} of {len(chans)} cards OK"
        return (f"{built} \u00b7 {count}" if built else count), True
    tail = f" \u00b7 {built[:1].lower()}{built[1:]}" if built else ""
    if len(bad) == 1:
        named = f"{bad[0].get('title', bad[0].get('id'))} failed"
        if len(named + tail) + 2 <= FRESH_MAX_CHARS:    # +2 for the "! " marker
            return named + tail, False
    return f"{len(bad)} card{'s' if len(bad) > 1 else ''} failed{tail}", False


MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")


def _long_date(day) -> str:
    """"Saturday 3 January" from an ISO date; the raw text if it is not one."""
    try:
        d = datetime.strptime(str(day), "%Y-%m-%d")
    except ValueError:
        return str(day)
    return f"{WEEKDAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"


def _load(edition_dir: Path):
    """(manifest, {channel id: Card}). A stored card that cannot be read
    turns that channel unavailable on the page instead of failing the render
    (R36: shown, not hidden)."""
    manifest = json.loads((edition_dir / "edition.json").read_text("utf-8"))
    # The end-page ask is minted from the stored statuses, so it is
    # derived from them here too, before an unreadable card changes one.
    manifest["_stored_channels"] = [dict(e) for e in manifest["channels"]]
    cards = {}
    for e in manifest["channels"]:
        if e["status"] == "unavailable":
            continue
        try:
            c = cardmod.loads(
                (edition_dir / f"{e['id']}.json").read_text("utf-8"),
                channel_id=e["id"], **READ_LIMITS)
            # R36: the manifest and the stored card must agree, in both
            # directions. A sat_out entry needs a sit-out card with the same
            # reason; anything else never looks quiet.
            if e["status"] == "sat_out":
                if not isinstance(c, cardmod.SitOut) or c.reason != e.get("reason"):
                    raise cardmod.CardError("manifest says sat_out but the card does not")
                continue
            if isinstance(c, cardmod.SitOut):
                raise cardmod.CardError("stored card is a sit-out but the manifest says "
                                        + e["status"])
            cards[e["id"]] = c
        except (OSError, cardmod.CardError) as err:
            e["status"], e["error"] = "unavailable", f"stored card unreadable: {err}"
    return manifest, cards


def _accent(e) -> str:
    """A palette name from the closed set. Stored editions from before palette names hold
    `accent-N`; those map to the Nth palette colour."""
    a = e.get("accent")
    if a in ACCENTS:
        return a
    m = LEGACY_ACCENT_RE.fullmatch(a) if isinstance(a, str) else None
    return ACCENTS[int(m.group(1)) - 1] if m else ACCENTS[0]


READ_WORDS_PER_MIN = 230
DECLARED_READ_RE = re.compile(r"\b(\d{1,3}) min read\b", re.IGNORECASE)
# Fields that are not read aloud: structure, and what only the close page says.
_NOT_TEXT = frozenset({"sky", "shape", "type", "url", "tone", "dir", "id", "react", "react_then", "recap", "then",
                       "mark"})
SHOW_MINUTES_FROM = 3   # A shorter read shows no minutes (a column of "1 m" says nothing)
STAMPS = {"warn": "!", "bad": "\u00d7"}   # The attention stamp; a good tone gets none (a boxed "+" read as an expand button)


def _words(node) -> int:
    """Words in the readable text of a card part: every string field of every
    block, in order, skipping the structural ones (type, url, tone, dir, id)."""
    if isinstance(node, str):
        return len(node.split())
    if isinstance(node, (tuple, list)):
        return sum(_words(x) for x in node)
    if dataclasses.is_dataclass(node):
        return sum(_words(getattr(node, f.name)) for f in dataclasses.fields(node)
                   if f.name not in _NOT_TEXT)
    return 0   # numbers (sparkline values) and None are not words


def read_minutes(card) -> int:
    """A deterministic read time for the home page. A tile detail that
    declares one ("16 min read") wins; otherwise the words on the card's screens
    at 230 a minute, rounded up, never under 1."""
    m = DECLARED_READ_RE.search(card.tile.detail or "")
    if m and int(m.group(1)) >= 1:
        return int(m.group(1))
    return max(1, -(-_words(card.screens) // READ_WORDS_PER_MIN))


def _dek(card) -> str:
    """The lead's dek: the tile detail, unless it only states the read time the
    tag already carries ("16 min read")."""
    d = (card.tile.detail or "").strip()
    return "" if DECLARED_READ_RE.fullmatch(d) else d


def _inline_text(e, card):
    """The paragraphs a lead may carry on the front page in place of its detail line, or None
    (R88): the channel opted in (`inline`), it is healthy, and its card is one screen of plain
    paragraphs only (no role, figure, mark, ask, link, reaction row or chart) and nothing else."""
    if e.get("inline") is not True or e.get("lead") is not True or _not_ok(e) or len(card.screens) != 1:
        return None
    s = card.screens[0]
    if s.react or s.react_then or not s.blocks:
        return None
    if not all(isinstance(b, cardmod.Text) and b.role is None and b.figure is None
               and b.caption is None and b.mark is None for b in s.blocks):
        return None
    return [b.text for b in s.blocks]


def _row_fact(title, fact) -> str:
    """The row's name already sits above the fact, so a fact that begins
    with it ("Desk not prepared" under DESK) loses it: "Not prepared". Case is
    ignored; a name must be followed by a space or a colon and then a word character
    ("Desk - not ready" stays as it is); never stripped to nothing."""
    m = re.match(r"\s*" + re.escape(title.strip()) + r"(?:\s*:\s*|\s+)(\w.*)", fact, re.IGNORECASE | re.DOTALL)
    if not m:
        return fact
    rest = m.group(1).strip()
    return rest[:1].upper() + rest[1:]


# The front page's mini trends (tile.trend): w, h, pad of the viewBox.
ROW_SPARK = (72, 26, 4)
ROW_SPARK_PX, ROW_COMPACT_SPARK_PX = 72, 62   # the cell widths the stylesheet gives them
LEAD_SPARK = (96, 34, 4)


# Does a row's text fit beside its mini sparkline? The renderer cannot measure
# text, so it estimates it: a per-character width in em of the font size, in a few
# classes, for the theme's text at its two sizes. The constants are the widest member
# of each class measured in headless Chrome with the default theme (system-ui falling
# back to Noto Sans, the widest of the common Android and desktop UI fonts) and
# calibrated against 120 name and fact strings at 412px (6 to 35% over): the estimate was never
# below the rendered width (tests.test_edition.TestRowFit pins this when Chrome is
# present). It errs toward dropping the spark: the fact is the content.
_FACT_EM = ((" ", .27), ("ijl'.,:;!`\u2019\u00b7", .37), ("frt()[]-/\\{}\"_IJ\u2013\u2191\u2193\u00b0|", .55),
            ("mwMW@%\u2014&", 1.0), ("0123456789#$+<=>^~*?\u00d7", .65), ("ABCDEFGHKLNOPQRSTUVXYZ", .82),
            ("abcdeghknopqsuvxyz\u00e9", .66))
_NAME_EM = ((" ", .32), ("IJ'.,:;!`\u2019\u00b7()[]{}", .45), ("\"-/_?\u2013\u2191\u2193\u00b0|", .56),
            ("MW@%\u2014&", 1.06), ("0123456789#$+<=>^~*\u00d7", .70), ("ABCDEFGHKLNOPQRSTUVXYZ\u00c9", .87))
_EM_DEFAULT = 1.06   # a character in no class (CJK, emoji) is taken as wide


def _em_map(classes) -> dict:
    return {ch: em for chars, em in classes for ch in chars}


_FACT_MAP, _NAME_MAP = _em_map(_FACT_EM), _em_map(_NAME_EM)
ROW_NAME_PX, ROW_FACT_PX, ROW_MIN_PX = 16, 17, 16   # --size-small, the row fact, --size-small
ROW_STAMP_PX = 32          # the attention stamp before a name: 2px borders, 4px padding, a glyph, 6px margin
ROW_GAP_PX = 10            # the row grid's column gap
ROW_BAR_PX = 8
ROW_FIT_SLACK_PX = 8       # kept clear on top of the estimate
INDEX_WIDTH_PX = 412 - 2 * 22   # the page's content width at 412 (--side is 22px)
ROW_COMPACT_GAP_PX = 8     # between a compact row's name and fact
ROW_LINES = 2              # the roomy fact's clamp


def _text_px(text, table, size) -> float:
    return size * sum(table.get(ch, _EM_DEFAULT) for ch in text)


def _wrap_lines(text, width, table, size) -> int:
    """Lines a roomy fact takes at `width`px, breaking at spaces (a word wider than
    the line is broken anywhere, as `overflow-wrap: anywhere` does)."""
    width = max(width, 1.0)   # a non-positive width would never finish breaking a word
    space = _text_px(" ", table, size)
    lines, x = 1, 0.0
    for word in text.split():
        w = _text_px(word, table, size)
        if x and x + space + w > width:
            lines, x = lines + 1, 0.0
        elif x:
            x += space
        while w > width:
            lines, w = lines + 1, w - width
        x += w
    return lines


def _spark_fits(title, fact, stamp, mins_text, compact) -> bool:
    """Whether the row's mini sparkline may be drawn: only when the name and the
    fact still fit beside it at 412px as they fit without it. Compact rows put the name
    and the fact on one line; roomy rows give the fact ROW_LINES lines, and the spark
    may not add one."""
    cell = ROW_COMPACT_SPARK_PX if compact else ROW_SPARK_PX
    minw = ROW_GAP_PX + _text_px(mins_text, _FACT_MAP, ROW_MIN_PX) if mins_text else 0
    avail = INDEX_WIDTH_PX - ROW_BAR_PX - ROW_GAP_PX - ROW_GAP_PX - cell - minw - ROW_FIT_SLACK_PX
    name = _text_px(title.upper(), _NAME_MAP, ROW_NAME_PX) + (ROW_STAMP_PX if stamp else 0)
    if compact:
        return name + ROW_COMPACT_GAP_PX + _text_px(fact, _FACT_MAP, ROW_FACT_PX) <= avail
    bare = avail + ROW_GAP_PX + cell
    return (name <= avail
            and _wrap_lines(fact, avail, _FACT_MAP, ROW_FACT_PX)
            <= min(_wrap_lines(fact, bare, _FACT_MAP, ROW_FACT_PX), ROW_LINES))


def _lead_block(e, cards, inline=None) -> str:
    """The day's headline as one bordered block, one link to the channel's
    first page. A tone adds a stamp to the tag, nothing else. A tile `trend`
    adds a mini sparkline at the right of the dek line. With `inline` (headline, paragraphs)
    the block is a plain div that holds the channel's whole text in place of the dek line (R88):
    nothing in it leads anywhere, and it has no sparkline."""
    c = cards[e["id"]]
    cls = f"lead tile-{_e(_accent(e))}" + (_tone(c.tile.tone) if c.tile.tone in STAMPS else "")
    if c.tile.trend and not inline:
        cls += " lead--spark"
    mins = read_minutes(c)
    tag = _e(e["title"]) + (f" \u00b7 {mins} min" if mins >= SHOW_MINUTES_FROM else "")
    inner = (f'<span class="lead-tag">{tag}</span>'
             f'<span class="lead-fact">{_e(inline[0] if inline else c.tile.fact)}</span>')
    if inline:
        inner += "".join(f'<p class="lead-text">{_e(t)}</p>' for t in inline[1])
        return f'<div class="{cls} lead--inline">{inner}</div>'
    # The dek is dropped when it only states the read time the tag already carries.
    if _dek(c):
        inner += f'<span class="lead-detail">{_e(_dek(c))}</span>'
    if e["status"] == "stale":
        inner += f'<span class="lead-note">Not updated since {_e(e["stale_since"])}</span>'
    if c.tile.trend:   # Decoration of the stated fact, so hidden from readers
        inner += _spark_svg(c.tile.trend, *LEAD_SPARK, "spark lead-spark", None, dot=4, decor=True)
    return f'<a class="{cls}" href="{_e(_screen_file(e["id"], 1))}">{inner}</a>'


def _row_spark(e, c, compact) -> bool:
    """Whether a row draws its mini sparkline (tile.trend, and the text fits beside it)."""
    mins = read_minutes(c)
    return bool(c.tile.trend) and _spark_fits(
        e["title"], _row_fact(e["title"], c.tile.fact), c.tile.tone in STAMPS,
        f"{mins} m" if mins >= SHOW_MINUTES_FROM else "", compact)


def _index_row(e, cards, compact=False) -> str:
    """One channel as one row: accent bar, name over fact, read minutes.
    Attention is a stamp on the name. An unavailable channel is a dashed row
    with a note and no minutes; a stale one keeps its note (the warn treatment).
    A tile `trend` adds a mini sparkline cell before the minutes."""
    cls = f"row tile-{_e(_accent(e))}"
    name = f'<span class="row-name">{_e(e["title"])}</span>'
    bar = '<span class="row-bar" aria-hidden="true"></span>'
    if e["status"] == "unavailable":
        return (f'<div class="{cls} row-unavailable">{bar}<span class="row-body">{name}'
                '<span class="row-note">Unavailable</span></span></div>')
    c = cards[e["id"]]
    if c.tile.tone in STAMPS:
        cls += _tone(c.tile.tone)
    body = name + f'<span class="row-fact">{_e(_row_fact(e["title"], c.tile.fact))}</span>'
    if e["status"] == "stale":
        body += f'<span class="row-note">Not updated since {_e(e["stale_since"])}</span>'
    mins = read_minutes(c)
    cell = f'<span class="row-min">{mins} m</span>' if mins >= SHOW_MINUTES_FROM else ""
    spark = ""
    # A mini trend between the text and the minutes, only where the text fits beside it
    if _row_spark(e, c, compact):
        cls += " row--spark" + (" row--min" if cell else "")
        spark = _spark_svg(c.tile.trend, *ROW_SPARK, "spark row-spark", None, dot=3.5, decor=True)
    return (f'<a class="{cls}" href="{_e(_screen_file(e["id"], 1))}">{bar}'
            f'<span class="row-body">{body}</span>{spark}{cell}</a>')


# The most index rows the roomy two-line layout holds under a lead block at
# 412 x 714 without scrolling (measured: eight fit, nine overflow by 19px). One
# more row and the index switches to single-line rows. The "In brief" row
# counts like any other.
COMPACT_INDEX_ABOVE = 8

BRIEF_FILE = "brief.html"
BRIEF_TITLE = "In brief"
CONTINUED = "Continued"   # Under the title of a continuation page
BRIEF_ACCENT = "grey"


def _fyi(e, cards) -> bool:
    """A channel the reader need not look at today: its card says `fyi` and it is
    healthy. A stale, unavailable or placeholder entry is never fyi, whatever its card
    says (R36: a fault is never "doesn't need you"); it stays on the front page."""
    return (e["id"] in cards and cards[e["id"]].tile.fyi is True and not _not_ok(e))


def _briefed(chans, cards) -> list:
    """The fyi channels in edition order, the ones with an attention stamp first (R91)."""
    return sorted((e for e in chans if _fyi(e, cards)), key=lambda e: cards[e["id"]].tile.tone not in STAMPS)


def _brief_line(briefed, cards) -> str:
    """What the In brief row says: the channels' titles, or only the facts of its stamped items
    when there are any (the titles after them would cut the fact on a narrow phone)."""
    stamped = [_row_fact(e["title"], cards[e["id"]].tile.fact) for e in briefed
               if cards[e["id"]].tile.tone in STAMPS]
    return ", ".join(stamped or [e["title"] for e in briefed])


def _brief_tone(briefed, cards):
    """The stamp the In brief row carries: the strongest of its items', or None."""
    tones = {cards[e["id"]].tile.tone for e in briefed}
    return next((t for t in ("bad", "warn") if t in tones), None)


def _brief_row(briefed, cards) -> str:
    """The last index row, a link to the In brief page. The fact is the titles
    of the fyi channels; CSS clamps it like any fact. Neutral accent; when an item on
    that page carries a stamp, the row takes it and says that item's fact instead."""
    titles = _brief_line(briefed, cards)
    tone = _brief_tone(briefed, cards)
    return (f'<a class="row tile-{BRIEF_ACCENT}{_tone(tone) if tone else ""} row-brief" href="{BRIEF_FILE}">'
            '<span class="row-bar" aria-hidden="true"></span><span class="row-body">'
            f'<span class="row-name">{BRIEF_TITLE}</span>'
            f'<span class="row-fact">{_e(titles)}</span></span></a>')


# The front page's height, estimated like a card page so that a lead can carry its text (R88).
# Numbers are the default theme's (theme.css "Front page"); tests.test_edition_fit pins the
# estimate against Chrome. Like every estimate here it errs high.
LEAD_FACT_LINE_PX = 29.12      # 26px at 1.12
LEAD_FACT_MAX_LINES = 3        # the clamp
LEAD_TEXT_LINE_PX = 22.1       # 17px at 1.3
LEAD_TEXT_GAP_PX = 6           # between paragraphs
LEAD_CHROME_PX = 6 + 8 + 10 + 20 + 3 + 4 + 8   # borders, padding, tag, fact margin and padding, margin below
LEAD_STAMP_PX = 4              # the stamp before the tag is a little taller than the line
ROW_MIN_ROOMY_PX, ROW_MIN_COMPACT_PX = 56, 38
FRONT_SLACK_PX = 4          # kept clear below the estimate (FIT_SLACK_PX and a little more)


def _lead_inner_w(vw) -> float:
    return vw - 2 * _side(vw) - 6 - 2 * (10 if vw <= NARROW_PX else 12)


def _lead_inline_headline(e, card, paras):
    """The inline lead's headline: the screen title when it is not just the channel's name and
    takes two lines at most at both phone sizes, else the tile fact (which the block clamps at
    three lines)."""
    title = card.screens[0].title.strip()
    redundant = (title.casefold() in (e["title"].strip().casefold(), "today")
                 or title.casefold() in {f"{e['title'].strip().casefold()} {w}" for w in GENERIC_TITLE_WORDS})
    if title and not redundant and all(_wrap(title, _lead_inner_w(vw), 26, True) <= 2
                                       for vw, _vh in FIT_VIEWPORTS):
        return title
    return card.tile.fact


def _lead_inline_px(vw, e, card, headline, paras) -> float:
    w = _lead_inner_w(vw)
    lines = min(LEAD_FACT_MAX_LINES, _wrap(headline, w, 26, True))
    text = sum(LEAD_TEXT_LINE_PX * _wrap(t, w, 17) for t in paras) + LEAD_TEXT_GAP_PX * (len(paras) - 1)
    return (LEAD_CHROME_PX + LEAD_FACT_LINE_PX * lines + text
            + (LEAD_STAMP_PX if card.tile.tone in STAMPS else 0))


def _index_row_px(e, cards, compact, vw) -> float:
    """One index row's height at a phone `vw` wide, its top rule included."""
    stamp = 3 if (e["id"] in cards and cards[e["id"]].tile.tone in STAMPS) else 0
    if e["status"] == "unavailable" or e["id"] not in cards:
        return (50.8 if compact else 56) + 1
    c = cards[e["id"]]
    note = e["status"] == "stale"
    if compact:
        return max(ROW_MIN_COMPACT_PX, 6 + 19.2 + stamp + (20.4 if note else 0)) + 1
    mins = read_minutes(c)
    w = vw - 2 * _side(vw) - 8 - ROW_GAP_PX
    if mins >= SHOW_MINUTES_FROM:
        w -= ROW_GAP_PX + _tw(f"{mins} m", 16)
    if _row_spark(e, c, False):
        w -= ROW_GAP_PX + ROW_SPARK[0]
    fact = _row_fact(e["title"], c.tile.fact)
    lines = min(ROW_LINES, _wrap(fact, w, 17, True))
    return max(ROW_MIN_ROOMY_PX, 4 + 19.2 + stamp + 20.4 * lines + (21.4 if note else 0)) + 1


def _brief_row_px(titles, vw, compact) -> float:
    """Its height with a stamp or without: the 3px a stamp adds are always counted."""
    if compact:
        return max(ROW_MIN_COMPACT_PX, 6 + 19.2 + 3) + 1
    w = vw - 2 * _side(vw) - 8 - ROW_GAP_PX
    return max(ROW_MIN_ROOMY_PX, 4 + 19.2 + 3 + 20.4 * min(ROW_LINES, _wrap(titles, w, 17, True))) + 1


def _front_px(vw, fresh_ok, lead_px, rows, briefed_titles, compact, cards) -> float:
    """The front page's height at a phone `vw` wide: masthead, the lead block, the index
    (the rows, then the In brief row), the bottom margin."""
    index = sum(_index_row_px(e, cards, compact, vw) for e in rows)
    if briefed_titles:
        index += _brief_row_px(briefed_titles, vw, compact)
    # each row counts its rule above; the first has none, the index has one below: they cancel
    return (MASTHEAD_PX + (0 if fresh_ok else MASTHEAD_WARN_PX) + lead_px + index
            + TIERS[False]["bottom"])


class _Front(NamedTuple):
    lead: dict | None       # the lead entry
    inline: tuple | None    # (headline, paragraphs) when the lead carries its text, else None
    others: list            # the index rows' entries
    briefed: list
    compact: bool


def _front_plan(chans, cards, fresh_ok=True) -> _Front:
    """What the front page shows. The lead is the first `lead: true` entry with a tile detail,
    or one that may carry its text. A lead that opted in with `inline` and whose card is one
    screen of plain paragraphs has them drawn in its block in place of the detail line when the
    whole front page fits both phone sizes, with the normal index and then with the compact one
    (R88); a lead that does not fit is as any other, and one with no detail then is no lead."""
    briefed = _briefed(chans, cards)
    listed = [e for e in chans if not _fyi(e, cards)]
    for e in listed:
        if e.get("lead") is not True or e["id"] not in cards:
            continue
        others = [x for x in listed if x is not e]
        compact = len(others) + bool(briefed) > COMPACT_INDEX_ABOVE
        paras = _inline_text(e, cards[e["id"]])
        if paras:
            card = cards[e["id"]]
            headline = _lead_inline_headline(e, card, paras)
            titles = _brief_line(briefed, cards)
            for form in ([compact] if compact else [False, True]):
                if all(_front_px(vw, fresh_ok, _lead_inline_px(vw, e, card, headline, paras),
                                 others, titles, form, cards) <= vh - FRONT_SLACK_PX
                       for vw, vh in FIT_VIEWPORTS):
                    return _Front(e, (headline, paras), others, briefed, form)
        if _dek(cards[e["id"]]):
            return _Front(e, None, others, briefed, compact)
    return _Front(None, None, listed, briefed, len(listed) + bool(briefed) > COMPACT_INDEX_ABOVE)


def _front(chans, cards, fresh_ok=True, plan=None) -> str:
    """The front page: the lead block (when there is one), then an index
    of every other channel, in edition order. Above COMPACT_INDEX_ABOVE rows
    the index gets `index--compact` (one line per row, set here, no script).
    Fyi channels are not listed; one last row, "In brief", links to them, and
    counts toward the compact threshold. The lead is chosen among listed entries."""
    plan = plan or _front_plan(chans, cards, fresh_ok)
    out = _lead_block(plan.lead, cards, plan.inline) if plan.lead else ""
    rows = [_index_row(e, cards, plan.compact) for e in plan.others]
    if plan.briefed:
        rows.append(_brief_row(plan.briefed, cards))
    cls = "index" + (" index--compact" if plan.compact else "")
    return out + (f'<div class="{cls}">{"".join(rows)}</div>' if rows else "")


def _brief_item(e, cards, link=True) -> str:
    """One fyi channel on the In brief page, one link to its first screen (a plain block when
    the channel has no page, R89, R91; a warn or bad tone puts the stamp before the name):
    accent bar, the channel title, the tile fact on one line, the tile detail (two
    lines at most) when there is one. The fact loses a leading channel name as on a row."""
    c = cards[e["id"]]
    body = (f'<span class="brief-name">{_e(e["title"])}</span>'
            f'<span class="brief-fact">{_e(_row_fact(e["title"], c.tile.fact))}</span>')
    detail = (c.tile.detail or "").strip()
    if detail:
        body += f'<span class="brief-detail">{_e(detail)}</span>'
    tag, attrs = ("a", f' href="{_e(_screen_file(e["id"], 1))}"') if link else ("div", "")
    tone = _tone(c.tile.tone) if c.tile.tone in STAMPS else ""
    return (f'<{tag} class="brief-item tile-{_e(_accent(e))}{tone}"{attrs}>'
            f'<span class="brief-bar" aria-hidden="true"></span>'
            f'<span class="brief-body">{body}</span></{tag}>')


def _brief(briefed, cards, graphics=None) -> str:
    """The In brief page's items; a channel in `graphics` (id -> "full" | "compact") has its
    days block drawn under its item, and one whose card holds nothing else has no page to
    link to (`_brief_pageless`)."""
    out = []
    own = _brief_pageless(briefed, cards, graphics)
    for e in briefed:
        out.append(_brief_item(e, cards, link=e["id"] not in own))
        form = (graphics or {}).get(e["id"])
        if form:
            out.append(f'<div class="brief-graphic tile-{_e(_accent(e))}">'
                       f'{_days_block(_days_of(cards[e["id"]]), form)}</div>')
    return '<div class="brief">' + "".join(out) + "</div>"


GENERIC_TITLE_WORDS = ("today",)


def _doc_title(*parts) -> str:
    """The tab title, "Screen - Channel - Edition", with a segment dropped
    when it repeats the one before it (a screen named like its channel would read
    "Desk - Desk - Morning edition"). Comparison ignores case and edge space."""
    kept = []
    for p in parts:
        if not kept or p.strip().casefold() != kept[-1].strip().casefold():
            kept.append(p)
    return " - ".join(kept)


def _screen_parts(channel_title, screen):
    """One title, and the header band already names the channel. Returns
    (h1 text, blocks). The screen title is dropped when it is the
    channel title, the channel title plus a generic word, or just "Today"; the
    first block is then promoted to h1 if it is a heading. A kept title drops a
    first heading that repeats it."""
    blocks = list(screen.blocks)
    t, c = screen.title.strip().casefold(), channel_title.strip().casefold()
    redundant = (t == c or t == "today"
                 or t in {f"{c} {w}" for w in GENERIC_TITLE_WORDS})
    first = blocks[0] if blocks and isinstance(blocks[0], cardmod.Heading) else None
    if redundant:
        # Every screen keeps one h1: with no heading to promote, the channel title.
        return (first.text, blocks[1:]) if first else (channel_title, blocks)
    if first and first.text.strip().casefold() == t:
        blocks = blocks[1:]
    return screen.title, blocks


# Pages that fit. A card's screens are written against a character budget, which
# knows nothing about height: a chart, a wrapped heading, a sources strip or a 360px
# phone's narrower lines each change how tall a page is, so a 700 character screen
# could scroll and a 1400 one could fit. The renderer therefore measures. It estimates
# each block's height from the default theme's geometry at both phone sizes and moves
# whatever does not fit onto a continuation page, so no page scrolls. Like the
# row estimate it works from per-character advance widths of the widest common UI
# font (Noto Sans) measured in headless Chrome, and errs high: a page may split a line
# early, it must never overflow (tests.test_edition_fit pins both in Chrome).
FIT_VIEWPORTS = ((412, 714), (360, 740))   # CSS px (width, height): the sizes the theme is built for
FIT_SLACK_PX = 2             # kept clear below the estimate (fractional heights)
FIT_WIDTH_MARGIN = 1.01      # summed advances run a little over shaped text (kerning), so this is already high
NARROW_PX = 380              # the theme's narrow-phone rule: max-width 380px
HEAD_PX = 36                 # --band-height
H1_PAD_PX, H1_LINE_PX = 18, 28.75
KICKER_PX = 23               # the "Continued" line under a continuation page's title: 4px above, 16px, 11px below, less the title's own 8px below
NOTICE_PX = 52.8             # a stale channel's notice: 2px borders, 8px padding, one 16px line, 12px below
NAV_BORDER_PX = 4 + 56       # 2px borders, --pager-height (56, the tap target)
TIGHT_MAX_OVER_PX = 32       # a page this far over, or less, may take the tight tier (fit-tight)
# The tiers, in px: the gap under a block, the pager's margin, the clear space under
# the pager. A chart is 150px (the plot's own default height) in both, a columns chart
# COLUMNS_PLOT_TIGHT_PX in the tight one: it grows into spare height, it is never capped.
TIERS = {False: {"gap": 11, "nav": 10, "bottom": 24},
         True: {"gap": 6, "nav": 4, "bottom": 16}}


def _side(vw) -> int:
    """--side: 22px, 18px on a narrow phone."""
    return 18 if vw <= NARROW_PX else 22


def _prose(vw) -> int:
    """--size-prose: 18px, 17px on a narrow phone."""
    return 17 if vw <= NARROW_PX else 18

# Advance widths in 1/1000 em, ASCII 32 to 126, of Noto Sans regular and bold in
# headless Chrome (what `system-ui` resolves to there; Roboto, the device's face, is no wider).
_REG_WIDTHS = (
    260, 269, 408, 646, 572, 831, 732, 225, 300, 300, 551, 572, 268, 322, 268, 372,
    572, 572, 572, 572, 572, 572, 572, 572, 572, 572, 268, 268, 572, 572, 572, 434,
    899, 639, 650, 632, 730, 556, 519, 728, 741, 339, 273, 619, 524, 907, 760, 781,
    605, 781, 622, 549, 556, 731, 600, 930, 586, 566, 572, 329, 372, 329, 572, 444,
    281, 561, 615, 480, 615, 564, 344, 615, 618, 258, 258, 534, 258, 935, 618, 605,
    615, 615, 413, 479, 361, 618, 508, 786, 529, 510, 470, 380, 551, 380, 572,
)
_BOLD_TEXT_WIDTHS = (
    260, 286, 472, 646, 572, 901, 750, 266, 339, 339, 545, 572, 285, 322, 285, 413,
    572, 572, 572, 572, 572, 572, 572, 572, 572, 572, 285, 285, 572, 572, 572, 477,
    897, 690, 672, 637, 740, 560, 549, 724, 765, 389, 331, 664, 565, 943, 813, 796,
    628, 796, 660, 551, 579, 756, 650, 967, 667, 624, 579, 331, 413, 331, 572, 411,
    362, 604, 633, 514, 633, 591, 387, 633, 657, 305, 305, 620, 305, 982, 657, 619,
    633, 633, 454, 497, 434, 657, 569, 856, 578, 569, 488, 394, 551, 394, 572,
)
# Common non-ASCII characters (regular, bold); any other below U+0250 is a letter
# about as wide as "o", anything else (CJK, emoji) is taken as a full em and a bit.
_OTHER_WIDTHS = {
    "\N{RIGHT SINGLE QUOTATION MARK}": (175, 217), "\N{LEFT SINGLE QUOTATION MARK}": (175, 217),
    "\N{LEFT DOUBLE QUOTATION MARK}": (359, 445), "\N{RIGHT DOUBLE QUOTATION MARK}": (359, 445),
    "\N{HORIZONTAL ELLIPSIS}": (791, 855), "\N{EN DASH}": (500, 500),
    "\N{EM DASH}": (1000, 1000), "\N{MIDDLE DOT}": (268, 285), "\N{BULLET}": (376, 376),
    "\N{DEGREE SIGN}": (428, 428), "\N{MULTIPLICATION SIGN}": (572, 572),
    "\N{CHECK MARK}": (838, 838), "\N{BALLOT X}": (838, 838),
    "\N{RIGHTWARDS ARROW}": (1000, 1000), "\N{UPWARDS ARROW}": (500, 500),
    "\N{DOWNWARDS ARROW}": (500, 500), "\N{PLUS-MINUS SIGN}": (572, 572),
    "\N{NO-BREAK SPACE}": (260, 260), "\N{POUND SIGN}": (572, 572), "\N{EURO SIGN}": (572, 572),
    "\N{VULGAR FRACTION ONE HALF}": (771, 874), "\N{MINUS SIGN}": (584, 584),
    "\N{ALMOST EQUAL TO}": (549, 549),
}


def _em(ch, bold) -> float:
    o = ord(ch)
    if 32 <= o < 127:
        return (_BOLD_TEXT_WIDTHS if bold else _REG_WIDTHS)[o - 32] / 1000
    if ch in _OTHER_WIDTHS:
        return _OTHER_WIDTHS[ch][bold] / 1000
    return (0.7 if bold else 0.65) if o < 0x250 else 1.1


def _tw(text, size, bold=False) -> float:
    return size * FIT_WIDTH_MARGIN * sum(_em(c, bold) for c in text)


def _break(word, width, size, bold):
    """(extra lines, width left on the last one) of a word wider than a line."""
    lines, x = 0, 0.0
    for ch in word:
        cw = _tw(ch, size, bold)
        if x and x + cw > width:
            lines, x = lines + 1, 0.0
        x += cw
    return lines, x


BREAK_AFTER_RE = re.compile(r".+?[-\u2013\u2014](?=\w)|.+")   # a line may also end after a dash


def _wrap(text, width, size, bold=False) -> int:
    """Lines `text` takes in `width`px: break at spaces and after a dash, a piece wider
    than the line is broken anywhere (the theme sets overflow-wrap on every text
    block); a newline is a break, an empty line still takes one."""
    width = max(width, 1.0)
    space = _tw(" ", size, bold)
    total = 0
    for para in str(text).split("\n"):
        lines, x = 1, 0.0
        for word in para.split():
            for k, piece in enumerate(BREAK_AFTER_RE.findall(word)):
                w = _tw(piece, size, bold)
                if x and x + (space if k == 0 else 0) + w > width:
                    lines, x = lines + 1, 0.0
                elif x and k == 0:
                    x += space
                if w > width:     # broken between characters: a line holds whole ones
                    more, w = _break(piece, width, size, bold)
                    lines += more
                x += w
        total += lines
    return total


def _chip_px(c) -> float:
    # the arrow is 0.85em and the label semi-bold: measured at 0.94 of all-bold, so 0.95
    return 0.95 * _tw(f"{ARROWS.get(c.dir, '')} {c.text} {c.label}", 16, True)


def _chip_lines(chips, width, gap) -> int:
    lines, x = 1, 0.0
    for c in chips:
        w = _chip_px(c)
        if x and x + gap + w > width:
            lines, x = lines + 1, w
        else:
            x += (gap if x else 0) + w
    return lines


def _fig_px(f, width) -> float:
    inner = width - 36   # 2px borders and 12px padding each side, less a toned row's wider bar
    h = 6 + 18 + 20 * _wrap(f.label, inner, 16, True) + 37.4 * _wrap(f.value, inner, 34, True)
    if f.delta:
        h += 4 + 27
    if f.context:
        h += 20.8 * _wrap(f.context, inner, 16)
    return h


def _table_px(b, w) -> float:
    cols = len(b.columns)
    nat = [max(_tw(str(r[i]), 17) for r in (b.rows or ((),)) if i < len(r)) if b.rows else 0
           for i in range(cols)]
    nat = [max(n, _tw(str(b.columns[i]), 16, True), 1.0) for i, n in enumerate(nat)]
    cell = lambda i: max(w * nat[i] / sum(nat) - 8, 20.0)
    head = 18 + 20.8 * max(_wrap(c, cell(i), 16, True) for i, c in enumerate(b.columns))
    return head + sum(17 + 22.1 * max(_wrap(c, cell(i), 17) for i, c in enumerate(r))
                      for r in b.rows)


def _quotes_px(b, vw, w) -> float:
    compact, narrow = len(b.items) >= 4, vw <= 380
    total = 4 + max(len(b.items) - 1, 0)   # the panel's borders and the rules between rows
    for i in b.items:
        pad = 9 if narrow else (7 if compact else 13)
        if compact and not narrow:
            head = 26.4          # name and value share a line
        elif compact:
            head = 22.1 + 25.2
        else:
            head = 19.2 + 30.8
        gap = 12 if narrow and compact else 6 if compact else 14
        room = w - 28 - (80 if compact and not narrow and i.spark else 0)   # the spark spans both rows
        chg = ((0 if compact else 1) + 19.2 * _chip_lines(i.changes, room, gap)
               if i.changes else 0)
        total += pad + head + chg
    return total


def _sources_px(sources, w) -> float:
    numbered = len(sources) > 1
    x, row_h, total, rows = _tw("Sources", 16, True) + 8, 20.8, 0.0, 1
    first = True
    for n, s in enumerate(sources, 1):
        text = _chip_label(s.text)
        label = (f"{n} " if numbered else "") + text
        cap = w - 84 if first else w
        natural = _tw(label, 16, True) + 28
        cw = min(natural, cap)
        lines = _wrap(label, max(cw - 28, 1), 16, True)
        ch = max(44.0, 14 + 19.2 * lines)
        if x + cw > w and not first:
            total, x, row_h, rows = total + row_h, 0.0, 0.0, rows + 1
        first = False
        x += cw + 8
        row_h = max(row_h, ch)
    return total + row_h + 8 * (rows - 1)


RW_MIN_PX = 52            # a plain row's min-height
RW_LINK_MIN_PX = 56       # a linked row's
ROW_PAD_PX = 10            # 5px above and below
ROW_LABEL_PX = 19.2        # 16px at 1.2
ROW_TEXT_LINE_PX = 20.4    # 17px at 1.2
ROW_TAG_CHROME_PX = 16 + 4   # the tag's 8px side padding and 2px borders
ROW_TAG_GAP_PX = 10        # between the text column and the tag
ROWS_RULES_PX = 3          # 2px above the stack, 1px below


RW_BAR_PX = 8 + 10        # the accent bar and its column gap
RW_DATE_PX = 54 + 10      # the date column and its gap
RW_SPARK_PX = RW_SPARK[0]


def _row_px(i, w, dated=False) -> float:
    """One `rows` line at content width `w`: label, then the sentence in what the bar, the date
    column and the tag (or sparkline) leave."""
    tail = (RW_SPARK_PX + ROW_TAG_GAP_PX if i.trend else
            _tw(i.tag, 16, True) + ROW_TAG_CHROME_PX + ROW_TAG_GAP_PX if i.tag else 0)
    avail = w - tail - (RW_BAR_PX if i.accent else 0) - (RW_DATE_PX if dated else 0)
    lines = _wrap(i.text, avail, 17, i.tone != "quiet")
    return max(RW_LINK_MIN_PX if i.href else RW_MIN_PX,
               ROW_PAD_PX + (0 if dated else ROW_LABEL_PX) + ROW_TEXT_LINE_PX * lines)


def _rows_px(items, w, dated=False) -> float:
    """A `rows` stack: its lines, a 1px rule between each, the rules above and below."""
    return (sum(_row_px(i, w, dated) for i in items) + max(0, len(items) - 1) + ROWS_RULES_PX)


LAYER_HEAD_MIN = 56      # a closed row: a tap target with room (56px, as a list row)
LAYER_PAD = 12           # a closed head's padding, top and bottom together (6px each)
LAYER_OPEN_HEAD_MIN = 44 # the open layer's head: its label only, 44px
LAYER_OPEN_PAD = 6       # and only the top padding
LAYER_MARK_PX = 40       # the +/- box (32px) and the gap before it
LAYER_OPEN_INSET = 18    # an open layer's 8px accent bar and 10px padding
LAYER_BODY_PAD = {False: 12, True: 6}   # under an open layer's paragraph, by tier
LAYER_REACT_ABOVE_PX, LAYER_REACT_BELOW_PX = 4, 6   # the reaction row under layers, tight tier
LAYER_LABEL_SPACING = 0.8   # the label's letter-spacing, px a character (0.05em of 16px)
LAYER_FLOOR_CHARS = 80   # trimming never cuts a body below about this


def _layer_label_lines(it, room) -> int:
    """Lines of the capitals, spaced label; the spacing is taken off the room whole."""
    return _wrap(it.label.upper(), room - LAYER_LABEL_SPACING * len(it.label), 16, True)


def _layer_head_px(it, w) -> float:
    """A closed layer's head: the label over the wrapped gist, a 1px rule under it."""
    room = w - LAYER_MARK_PX
    return max(LAYER_HEAD_MIN, LAYER_PAD + 19.2 * _layer_label_lines(it, room)
               + 20.4 * _wrap(it.gist, room, 17, False)) + 1


def _layer_open_px(it, vw, w, tight=False) -> float:
    """The same layer open: the head is its label only, then the paragraph."""
    head = max(LAYER_OPEN_HEAD_MIN, LAYER_OPEN_PAD + 19.2 * _layer_label_lines(it, w - LAYER_OPEN_INSET - LAYER_MARK_PX))
    body = _prose(vw) * 1.35 * _wrap(it.text, w - LAYER_OPEN_INSET, _prose(vw)) + LAYER_BODY_PAD[tight]
    return head + body + 1


def _layers_px(b, vw, w, tight=False) -> float:
    """The block's height with its worst layer open: every other head closed. The thick
    rule on top is 2px."""
    closed = [_layer_head_px(it, w) for it in b.items]
    return 2 + sum(closed) + max(_layer_open_px(it, vw, w, tight) - c for it, c in zip(b.items, closed))


def _is_part(b) -> bool:
    return _marked(b) and b.mark != "key"


def _part_after(blocks, kept, i) -> bool:
    """Block `i` is a part directly under another part (the theme rules them apart)."""
    k = kept.index(i)
    return k > 0 and _is_part(blocks[i]) and _is_part(blocks[kept[k - 1]])


def _dots_after(blocks, kept, i) -> bool:
    """Block `i` is a dots block directly under another (the theme rules them apart)."""
    k = kept.index(i)
    return k > 0 and isinstance(blocks[i], cardmod.Dots) and isinstance(blocks[kept[k - 1]], cardmod.Dots)


def _marked_geom(b, vw, w, marks, gap, after_part):
    """(margin above, height, margin below) of a marked paragraph at a viewport `vw` wide:
    a key is a full-width field; a part is a role column beside the prose, as tall as the
    taller of the two, a doubt the same; a part under a part has a rule and 9px padding."""
    narrow = vw <= NARROW_PX
    text = b.text + "[1]" * marks
    if b.mark == "key":
        size = KEY_SIZE[narrow]
        return 0, (2 + 7 + ROLE_LINE_PX * _role_lines(b.role, w) + 3
                   + size * 1.25 * _wrap(text, w, size, True) + 9 + 2), gap
    margin, size = PART_MARGIN[narrow], PART_PROSE[narrow]
    room = margin - (DOUBT_INSET_PX if b.mark == "doubt" else 0)
    wide = _role_wide(b, narrow)
    num = 0.0
    if b.figure:
        num += 5 + 1.1 * _figure_size(b.figure, narrow)
    if b.caption:
        num += 2 + 18.4 * _wrap(b.caption, margin, 16)
    prose_w = w - margin - PART_GAP[narrow]
    if wide:   # the role above, then the figure beside the prose (or the prose across)
        across = w - DOUBT_INSET_PX * (b.mark == "doubt")
        top = 6 + ROLE_LINE_PX * _role_lines(b.role, across)
        h = top + max(num, size * 1.35 * _wrap(text, prose_w if num else across, size))
    else:
        h = max(3 + ROLE_LINE_PX * _role_lines(b.role, room) + num,
                size * 1.35 * _wrap(text, prose_w, size))
    return 0, h + (8 if after_part else 0), gap


def _geom(b, vw, *, answers, marks=0, tight=False, layers=False, after_part=False,
          after_dots=False):
    """(margin above, height, margin below) of one block at a viewport `vw` wide."""
    w = vw - 2 * _side(vw)
    size, tier = _prose(vw), TIERS[tight]
    gap, line = tier["gap"], _prose(vw) * 1.35
    if isinstance(b, cardmod.Heading):
        return 4, 22.8 * _wrap(b.text, w, 19, True), gap
    if isinstance(b, cardmod.Text):
        if b.role is not None:
            return _marked_geom(b, vw, w, marks, gap, after_part)
        return 0, line * _wrap(b.text + "[1]" * marks, w, size), gap
    if isinstance(b, cardmod.ListBlock):
        rows = sum(max(56.0, 24 + 23.4 * _wrap(("! " if i.tone in ("warn", "bad") else "") + i.text,
                                              w, 18)) + 1 for i in b.items)
        return 0, 1 + rows, gap
    if isinstance(b, cardmod.Figures):
        cols = [_fig_px(f, (w - 10) / 2 if len(b.items) > 1 else w) for f in b.items]
        rows = [max(cols[k:k + 2]) for k in range(0, len(cols), 2)]
        if len(cols) % 2:
            rows[-1] = _fig_px(b.items[-1], w)
        return 0, sum(rows) + 10 * (len(rows) - 1), gap
    if isinstance(b, cardmod.Table):
        return 0, _table_px(b, w), gap
    if isinstance(b, cardmod.Quote):
        h = line * _wrap(b.text, w - 20, size)
        if b.source:
            h += 4 + 21.6 * _wrap(b.source, w - 20, 16)
        return 0, h, gap
    if isinstance(b, cardmod.Link):
        return 0, max(56.0, 34 + 23.4 * _wrap(b.text, w - 32, 18, True)), gap
    if isinstance(b, _ReactRow):
        if tight and layers:    # under layers the tight tier also closes up the row (theme.css)
            return LAYER_REACT_ABOVE_PX, REACT_BUTTON_PX + LAYER_REACT_BELOW_PX, 0
        return REACT_ABOVE_PX, REACT_BUTTON_PX + REACT_BELOW_PX[tight], 0
    if isinstance(b, cardmod.Ask):
        n = len(b.answers)
        layout = _ask_layout([a.label for a in b.answers])
        rows = 1 if not layout else (-(-n // 2) if layout == " ask-rows" else n)
        if b.heading or b.lines:      # the box: 3px borders, 10px padding; question 18px at 1.3
            wi = w - 2 * (3 + 10)
            top = (22.8 * _wrap(b.heading, wi, 19, True) + 4 if b.heading else 0)
            top += sum(22.1 * _wrap(x, wi - (0 if len(b.lines) == 1 else 18), 17) + 2 for x in b.lines)
            return 0, (2 * (3 + 10) + top + 23.4 * _wrap(b.text, wi, 18) + 12
                       + 56 * rows + 6 * (rows - 1) + 2
                       + (22 if answers else 0)), gap     # the status slot, once it says something
        return 0, (27.5 * _wrap(b.text, w, 22) + 10 + (16 if answers else 0)
                   + 56 * rows + 6 * (rows - 1) + 12), gap
    if isinstance(b, cardmod.Layers):
        return 0, _layers_px(b, vw, w, tight), gap
    if isinstance(b, cardmod.Quotes):
        return 0, _quotes_px(b, vw, w), gap
    if isinstance(b, cardmod.Rows):
        return 0, _rows_px(b.items, w, b.dated), gap
    if isinstance(b, cardmod.Bars):
        head = 0.0
        if b.title or b.unit:
            head = 4 + 20.8 * _wrap(f"{b.title or 'In'} ({b.unit or ''})", w, 16, True)
        return 0, head + 30 * len(b.items) + 22, gap
    if isinstance(b, cardmod.Spark):
        chip = _tw(f"{ARROWS.get(b.dir, '')} {b.text}", 16, True) + 10 if b.text else 0
        x_row = 22 if (b.x_start or b.x_end or b.x_ticks) else 0
        return 0, 26 * _wrap(b.label, w - chip, 20, True) + 4 + SPARK_PX + x_row, gap
    if isinstance(b, cardmod.Counts):
        return 0, _counts_px(b), gap
    if isinstance(b, cardmod.Columns):
        return 0, 26 * _wrap(b.label, w, 20, True) + 4 + _columns_px(b, tight), gap
    if isinstance(b, cardmod.Dots):
        return 0, _dots_px(b, vw, tight, after_dots), gap
    if isinstance(b, cardmod.Sets):
        return 0, _sets_px(b, vw, tight), gap
    if isinstance(b, cardmod.Days):
        return 0, _days_px(b, "full", tight), gap
    if isinstance(b, cardmod.Panels):
        return 0, _panels_px(b, vw, tight), gap
    if isinstance(b, cardmod.Hills):
        return 0, _hills_px(b, tight), gap
    raise TypeError(f"unknown block {type(b).__name__}")


def _page_px(h1, blocks, closing, vw, *, answers, stale, tight=False, cont=False) -> float:
    """The height of a page (title `h1`, `blocks`) at a phone `vw` px wide, without the
    stretch that fills a short page to the screen."""
    w = vw - 2 * _side(vw)
    kept, sources, attach = group_sources(blocks, closing)
    multi = len(sources) > 1
    has_layers = any(isinstance(b, cardmod.Layers) for b in blocks)
    strip = (2, _sources_px(sources, w), TIERS[tight]["gap"]) if sources else None
    items = []
    for i in kept:
        b = blocks[i]
        if strip and isinstance(b, cardmod.Link):
            items.append(strip)
            strip = None
        items.append(_geom(b, vw, answers=answers, tight=tight, layers=has_layers,
                           marks=len(attach.get(i, ())) if multi else 0,
                           after_part=_part_after(blocks, kept, i),
                           after_dots=_dots_after(blocks, kept, i)))
    if strip:
        items.append(strip)
    flex = any(isinstance(blocks[i], (cardmod.Spark, cardmod.Columns, cardmod.Dots, cardmod.Days,
                                      cardmod.Panels, cardmod.Hills))
               for i in kept)   # a flex column: margins add
    main, prev = 0.0, None
    for mt, h, mb in items:
        main += (mt if prev is None else mt + prev if flex else max(mt, prev)) + h
        prev = mb
    main += prev or 0
    head = H1_PAD_PX + H1_LINE_PX * _wrap(h1, w, 25, True) if h1 else 4
    tier = TIERS[tight]
    return (HEAD_PX + (NOTICE_PX if stale else 0) + head + (KICKER_PX if cont else 0) + main
            + tier["nav"] + NAV_BORDER_PX + tier["bottom"])


def _fit_tier(h1, blocks, closing, *, answers, stale, cont=False):
    """How a page fits both phone sizes: False (as it is), True (needs the tight tier,
    fit-tight: less space between blocks, under the pager and in a chart) or None
    (does not fit). The tight tier is for a page that is a little over, not a mash."""
    def over(tight):
        return max(_page_px(h1, blocks, closing, vw, answers=answers, stale=stale,
                            tight=tight, cont=cont) - (vh - FIT_SLACK_PX)
                   for vw, vh in FIT_VIEWPORTS)
    normal = over(False)
    if normal <= 0:
        return False
    # A layers page takes the tight tier whenever that is enough, however far over it is
    # (the text is trimmed only after this); any other page only for a small overage.
    give = sum(COLUMNS_PLOT_PX - COLUMNS_PLOT_TIGHT_PX for b in blocks if isinstance(b, cardmod.Columns))
    # A page of dots or days blocks takes the tight tier the same way: their rows are built to
    # shrink to the compact height, so only a page that tier cannot hold is split.
    elastic = (cardmod.Layers, cardmod.Dots, cardmod.Days, cardmod.Panels, cardmod.Hills)
    limit = float("inf") if any(isinstance(b, elastic) for b in blocks) else TIGHT_MAX_OVER_PX + give
    if normal <= limit and over(True) <= 0:
        return True
    return None


def page_fits(channel_title, screen, closing=True, *, answers=False, stale=False) -> bool:
    """Whether `screen`, whole, is one page that fits (either tier)."""
    h1, blocks = _screen_parts(channel_title, screen)
    if screen.react and answers and closing and not stale:   # The row is part of the page
        blocks = blocks + [_ReactRow(screen.react)]
    return _fit_tier(h1, blocks, closing, answers=answers, stale=stale) is not None


SENTENCE_RE = re.compile(r"(?<=[.!?])(\s+)")
MAX_PAGES = 99    # per screen and per card: the page file name takes two digits (serve.SLUG_PATTERN)
CHARTS = (cardmod.Spark, cardmod.Bars, cardmod.Quotes, cardmod.Figures, cardmod.Counts,
          cardmod.Columns, cardmod.Dots, cardmod.Sets, cardmod.Days, cardmod.Panels, cardmod.Hills)
CAPTION_LINES = 3   # a paragraph this short under a chart stays with it


class Page(NamedTuple):
    """One page of a card screen. `h1` is the screen's own title, the same on
    every page of it; `cont` marks a continuation (a "Continued" line under the
    title); `tight` asks for the fit-tight tier; `closing` is true on the last page
    only (it alone may end in the closing button)."""
    title: str
    h1: str
    blocks: tuple
    closing: bool = True
    tight: bool = False
    cont: bool = False
    react: str | None = None     # Draw this story's reaction row after the blocks


def cap_pages(pages):
    """A card's pages (all its screens) as at most MAX_PAGES: what is past the last
    allowed page is merged into it (a runaway card overflows one page, it never loses text)."""
    if len(pages) <= MAX_PAGES:
        return pages
    tail = pages[MAX_PAGES - 1:]
    merged = tail[0]._replace(blocks=tuple(b for p in tail for b in p.blocks),
                              closing=tail[-1].closing, tight=False,
                              react=tail[-1].react)
    return pages[:MAX_PAGES - 1] + [merged]


def _units(blocks, closing):
    """Blocks that must share a page: a source link stays with the paragraph it
    supports (a leading one with the block after it), a heading with what follows it,
    the closing button with the block before it, a chart with a short paragraph under it."""
    out = []
    last = len(blocks) - 1
    limit = _button_chars(blocks)
    for i, b in enumerate(blocks):
        source = _is_source(b, closing and i == last, limit)
        if out and (source or (closing and i == last and isinstance(b, cardmod.Link))
                    or all(isinstance(x, cardmod.Link) for x in out[-1])):
            out[-1].append(b)        # the last case: a source with nothing before it
        else:
            out.append([b])
    joined = []
    for u in out:
        prev = joined[-1] if joined else None
        short = (isinstance(u[0], cardmod.Text) and not _marked(u[0])
                 and _wrap(u[0].text, 360 - 2 * _side(360), 17) <= CAPTION_LINES)
        if (prev and isinstance(prev[0], CHARTS) and short
                and not any(isinstance(x, cardmod.Text) for x in prev)):
            prev += u
        else:
            joined.append(u)
    merged, held = [], []
    for u in joined:
        if all(isinstance(b, cardmod.Heading) for b in u) and u is not joined[-1]:
            held += u              # a heading is never the last thing on a page
            continue
        merged.append(held + u)
        held = []
    if held:
        merged.append(held)
    return merged


def _cut_text(text, fits):
    """`text` as pieces that each pass `fits(piece, first)` (`first`: no piece
    before it): at sentence ends, and at a space when one sentence alone is too long.
    A piece that cannot fit is kept whole."""
    parts = SENTENCE_RE.split(text)
    sentences = ["".join(parts[i:i + 2]) for i in range(0, len(parts), 2)]
    pieces, cur = [], ""
    for sent in sentences:
        if cur and not fits((cur + sent).strip(), not pieces):
            pieces.append(cur.strip())
            cur = ""
        if not cur and not fits(sent.strip(), not pieces):          # one sentence too long: by words
            words = re.split(r"(\s+)", sent)
            for k in range(0, len(words), 2):
                w = "".join(words[k:k + 2])
                if cur and not fits((cur + w).strip(), not pieces):
                    pieces.append(cur.strip())
                    cur = ""
                cur += w
            continue
        cur += sent
    if cur.strip():
        pieces.append(cur.strip())
    return pieces or [text]


def _cut_rows(rows, fits):
    pieces, cur = [], []
    for r in rows:
        if cur and not fits(cur + [r], not pieces):
            pieces.append(cur)
            cur = []
        cur.append(r)
    return pieces + [cur] if cur else pieces


def _split_unit(unit, fits):
    """A unit that does not fit a page on its own, as smaller units: a text block at
    sentences, a list, table or rows stack by rows (a table keeps its columns), a chart apart from
    the paragraph under it. Anything else (a chart, a figure grid, an ask) is one piece
    and may overflow. Every piece is sized with what must travel with it: the leading
    headings and sources on the first, the sources and the closing button on the last (`fits` takes
    a list of blocks)."""
    unit = list(unit)
    lead = []
    while (len(unit) > 1 and isinstance(unit[0], (cardmod.Heading, cardmod.Link))
           and not all(isinstance(b, (cardmod.Heading, cardmod.Link)) for b in unit)):
        lead.append(unit.pop(0))      # leading headings and sources go with the first piece
    head, tail = unit[0], unit[1:]
    if isinstance(head, CHARTS):
        if tail and isinstance(tail[0], cardmod.Text):
            return [lead + [head]] + ([tail] if fits(tail) else _split_unit(tail, fits))
        return [lead + unit]
    if isinstance(head, cardmod.Text):
        mk = lambda t, first=True: (dataclasses.replace(head, text=t) if first else
                                    dataclasses.replace(head, text=t, figure=None, caption=None))
        cut, probe = _cut_text, lambda t: t.split()[0]
        src = head.text
    elif isinstance(head, cardmod.ListBlock):
        mk, cut, probe = (lambda r, first=True: cardmod.ListBlock(tuple(r))), _cut_rows, lambda r: r[:1]
        src = list(head.items)
    elif isinstance(head, cardmod.Table):
        mk, cut, probe = (lambda r, first=True: cardmod.Table(head.columns, tuple(r))), _cut_rows, lambda r: r[:1]
        src = list(head.rows)
    elif isinstance(head, cardmod.Rows):
        mk, cut, probe = (lambda r, first=True: cardmod.Rows(tuple(r), dated=head.dated)), _cut_rows, lambda r: r[:1]
        src = list(head.items)
    else:
        return [lead + unit]
    pieces = cut(src, lambda p, first: fits((lead if first else []) + [mk(p)]))
    if tail and not fits((lead if len(pieces) == 1 else []) + [mk(pieces[-1])] + tail) \
            and fits([mk(probe(pieces[-1]))] + tail):
        before = len(pieces) - 1       # the last piece is re-cut with the tail it carries
        pieces[-1:] = cut(pieces[-1], lambda p, first: fits(
            (lead if first and not before else []) + [mk(p)] + tail))
    subs = [[mk(p, k == 0)] for k, p in enumerate(pieces)]   # a figure stays on the first piece
    subs[0] = lead + subs[0]
    subs[-1] = subs[-1] + tail                       # sources and the closing button go last
    return subs


def _trim_body(text):
    """`text` one step shorter: the last sentence dropped, or, when it is one sentence,
    about a fifth of its words (ending in an ellipsis). None at the floor."""
    parts = SENTENCE_RE.split(text.strip())
    sentences = ["".join(parts[i:i + 2]).strip() for i in range(0, len(parts), 2)]
    if len(sentences) > 1 and len(" ".join(sentences[:-1])) >= LAYER_FLOOR_CHARS:
        return " ".join(sentences[:-1])
    words = text.rstrip("\u2026").split()
    keep = len(words) - max(2, len(words) // 5)
    cut = " ".join(words[:keep]).rstrip(" ,;:-")
    if keep < 1 or len(cut) < LAYER_FLOOR_CHARS:
        return None
    return cut.rstrip(".!?") + "\u2026"


def _trim_layers(blocks, fits):
    """A layers block that does not fit its page is trimmed, never split across pages:
    the tallest body loses its last sentence (a lone sentence loses its tail words and
    ends in an ellipsis), over and over, until `fits(blocks)` or every body is at the
    floor. Only the displayed text is cut; the stored card is whole. Returns the blocks."""
    blocks = list(blocks)
    k = next((i for i, b in enumerate(blocks) if isinstance(b, cardmod.Layers)), None)
    if k is None:
        return blocks
    while not fits(blocks):
        items = list(blocks[k].items)
        for j in sorted(range(len(items)), reverse=True,
                        key=lambda j: _layer_open_px(items[j], 360, 360 - 2 * _side(360))):
            shorter = _trim_body(items[j].text)
            if shorter is not None:
                items[j] = dataclasses.replace(items[j], text=shorter)
                break
        else:
            break
        blocks[k] = cardmod.Layers(tuple(items))
    return blocks


def paginate(channel_title, screen, *, answers=False, stale=False):
    """One card screen as [Page], the pages that each fit both phone sizes. A
    screen that fits is one page, as it is; a longer one is cut at paragraphs,
    sentences and rows, and every page keeps the screen's title."""
    h1, core = _screen_parts(channel_title, screen)
    # A reaction row (only when answers are on and the card is fresh: a stale
    # card's asks are never open) is the screen's last block, so
    # every cut below measures it with the last piece and a page that gains it splits.
    row = [_ReactRow(screen.react)] if screen.react and answers and not stale else []
    blocks = core + row
    kw = dict(answers=answers, stale=stale)
    page = lambda bl, closing=True, cont=False: Page(
        screen.title, h1, tuple(b for b in bl if not isinstance(b, _ReactRow)), closing,
        _fit_tier(h1, bl, closing, cont=cont, **kw) is True, cont,
        screen.react if row and closing else None)
    if _fit_tier(h1, blocks, True, **kw) is not None:
        return [page(blocks)]
    if any(isinstance(b, cardmod.Layers) for b in core):   # One page, whatever it costs the text
        blocks = _trim_layers(blocks, lambda bl: _fit_tier(h1, bl, True, **kw) is not None)
        core = [b for b in blocks if not isinstance(b, _ReactRow)]
        if _fit_tier(h1, blocks, True, **kw) is not None:
            return [page(blocks)]
        # Every body is at its floor and it still does not fit: still one page, in the tight
        # tier, rather than a split that would cut the block or overflow.
        return [Page(screen.title, h1, tuple(b for b in blocks if not isinstance(b, _ReactRow)), True, True,
                     False, screen.react if row else None)]
    final = blocks[-1] if blocks else None

    def fits(bl, cont):
        return _fit_tier(h1, bl, bool(bl) and bl[-1] is final, cont=cont, **kw) is not None

    pages, cur = [], []

    def place(sub):
        nonlocal cur
        if cur and fits(cur + list(sub), bool(pages)):
            cur = cur + list(sub)
        else:
            if cur:
                pages.append(cur)
            cur = list(sub)

    units = _units(list(core), True)
    if row:
        (units[-1].extend if units else units.append)(row)
    for unit in units:
        if cur and fits(cur + unit, bool(pages)):
            cur = cur + unit
        elif fits(unit, bool(pages) or bool(cur)):
            place(unit)
        else:
            for sub in _split_unit(unit, lambda bl: fits(bl, True)):
                place(sub)
    if cur:
        pages.append(cur)
    if len(pages) > MAX_PAGES:
        pages[MAX_PAGES - 1:] = [sum(pages[MAX_PAGES - 1:], [])]
    return [page(p, k == len(pages) - 1, k > 0) for k, p in enumerate(pages)]


def _brief_file(n) -> str:
    """The In brief page, `brief.html`, and `brief-2.html` and on when its items
    do not fit one page."""
    return BRIEF_FILE if n == 1 else f"brief-{n}.html"


BRIEF_CHROME_PX = HEAD_PX + 2 + 10 + NAV_BORDER_PX + 24   # band, padding, pager margin, pager, foot
BRIEF_STAMP_PX = 24   # the name line with the attention stamp before it
BRIEF_SLACK_PX = 1    # the rows are exact to 0.2px


def _brief_item_px(tile, vw, first) -> float:
    """One In brief item: the name (taller with a stamp) and the fact are one line each, the detail
    at most two (one on a narrow phone, so a row is as tall at 360 as at 412)."""
    h = 9 + (BRIEF_STAMP_PX if tile.tone in STAMPS else 17.6) + 22.1
    detail = (tile.detail or "").strip()
    if detail:
        h += 18.4 * (1 if vw <= NARROW_PX else min(2, _wrap(detail, vw - 2 * _side(vw) - 18, 16)))
    return max(48.0, h + (0 if first else 1))


def _days_of(card):
    """The days block an In brief item draws under itself: its card has exactly one screen and
    that screen exactly one days block. None for any other card."""
    if len(card.screens) != 1:
        return None
    found = [b for b in card.screens[0].blocks if isinstance(b, cardmod.Days)]
    return found[0] if len(found) == 1 else None


def _days_only(e, card) -> bool:
    """The card is one screen of nothing but its days block, so a page of its own would only
    repeat that graphic."""
    return (_days_of(card) is not None and len(card.screens[0].blocks) == 1
            and not card.screens[0].react and not _not_ok(e))


def _said_by_item(e, card) -> bool:
    """The card is one screen of plain text or unlinked list rows, and its title and every line
    are already the tile's fact or detail, each shown uncut at both phone sizes: a page of its
    own would be that item again on an empty page (R91)."""
    if len(card.screens) != 1 or card.screens[0].react or _not_ok(e):
        return False
    fact, detail = card.tile.fact, card.tile.detail or ""
    if any(_wrap(_row_fact(e["title"], fact), vw - 2 * _side(vw) - 18, 17 * 1.1) > 1
           or _wrap(detail, vw - 2 * _side(vw) - 18, 16) > 1 for vw, _ in FIT_VIEWPORTS):
        return False
    lines = [card.screens[0].title]
    for b in card.screens[0].blocks:
        if isinstance(b, cardmod.Text) and not (b.role or b.figure or b.caption or b.mark):
            lines.append(b.text)
        elif isinstance(b, cardmod.ListBlock) and not any(i.url for i in b.items):
            lines += [i.text for i in b.items]
        else:
            return False

    def norm(t):
        return " ".join(t.split()).rstrip(".").casefold()
    return {norm(t) for t in lines} <= {norm(fact), norm(detail)}


def _brief_pageless(items, cards, graphics) -> set:
    """The ids of one In brief page's items that get no page of their own: the graphic is drawn
    there in full or compact form and the card holds nothing else (R89), or the item already
    says all of the card (R91)."""
    return {e["id"] for e in items
            if ((graphics or {}).get(e["id"]) in ("full", "compact") and _days_only(e, cards[e["id"]]))
            or _said_by_item(e, cards[e["id"]])}


def _brief_graphics(items, cards) -> dict:
    """Which of one In brief page's items draw their days block, and in which form: id -> "full"
    or "compact". Every one in the full form when that fits both phone sizes (the block then
    takes the spare height), else in the compact one, else as many as fit in the compact form,
    in order; an item left out is the plain item that links to its own page."""
    cand = [e for e in items if _days_of(cards[e["id"]])]
    if not cand:
        return {}

    def fits(forms):
        return all(BRIEF_CHROME_PX + sum(_brief_item_px(cards[e["id"]].tile, vw, k == 0)
                                         for k, e in enumerate(items))
                   + sum(_days_px(_days_of(cards[i]), f) for i, f in forms.items())
                   <= vh - BRIEF_SLACK_PX for vw, vh in FIT_VIEWPORTS)
    for form in ("full", "compact"):
        forms = {e["id"]: form for e in cand}
        if fits(forms):
            return forms
    out = {}
    for e in cand:
        trial = {**out, e["id"]: "compact"}
        if fits(trial):
            out = trial
    return out


def _brief_pages(briefed, cards):
    """The fyi channels as lists, one per In brief page, each of which fits both
    phone sizes."""
    def fits(items):
        return all(BRIEF_CHROME_PX + sum(_brief_item_px(cards[e["id"]].tile, vw, k == 0)
                                         for k, e in enumerate(items)) <= vh - BRIEF_SLACK_PX
                   for vw, vh in FIT_VIEWPORTS)
    pages, cur = [], []
    for e in briefed:
        if cur and not fits(cur + [e]):
            pages.append(cur)
            cur = []
        cur.append(e)
    pages = pages + [cur] if cur else pages
    if len(pages) > 1:   # same page count, rows spread evenly rather than a lone row last
        q, r = divmod(len(briefed), len(pages))   # ceil(n / pages) rows first, then one fewer
        sizes = [q + (k < r) for k in range(len(pages))]
        at = [sum(sizes[:k]) for k in range(len(pages) + 1)]
        even = [briefed[at[k]:at[k + 1]] for k in range(len(pages))]
        if all(fits(pg) for pg in even):
            return even
    return pages


# The return panel. A channel with `return: true` is two screens: the first is
# the panel on Home (headline, optional line, rows) and the second the catch-up page,
# a normal page named <channel>-1.html. Home then holds both states in one file: the
# day's front page in `<div id="today" class="front">` and the panel after it, and
# CSS `:target` swaps them (no script): the panel shows until a link to `#today` is
# followed. Estimated like every other page, at both phone sizes; a panel that is
# too tall loses its last rows (the writer lists them most important first), then its line.
TODAY_ID = "today"
HOME_TODAY = f"index.html#{TODAY_ID}"
RET_NEXT_PX = 186          # what the catch-up page's Next button holds at 360 wide (about 214px less its padding)
MASTHEAD_PX = 65           # padding, date, freshness line, rule and margin (default theme)
MASTHEAD_WARN_PX = 10      # the dashed box a failed card gives the freshness line
PANEL_MARGIN_PX = 6 + 8
PANEL_PAD_PX = 8 + 10 + 6  # padding above and below and the 3px borders
PANEL_TAG_PX = 20          # the kicker: 16px at 1.25
PANEL_FACT_LINE_PX = 26.88  # 24px at 1.12, at most three lines
PANEL_FACT_MARGIN_PX = 2 + 4
PANEL_DEK_LINE_PX = 22.1   # 17px at 1.3
ROWS_AFTER_PX = 8
CHOICE_PX = 2              # the buttons' margin above
CHOICE_MIN_PX = 60
CHOICE_LABEL_PX, CHOICE_SUB_PX = 21.6, 19.2   # 18px and 16px at 1.2
CHOICE_CHROME_PX = 14 + 4  # padding and borders
CHOICE_GAP_PX = 8


def _return_panel_px(vw, fresh_ok, headline, dek, items, both) -> float:
    """The Home height with the return panel showing, at a phone `vw` px wide."""
    w = vw - 2 * 22
    inner = w - 6 - 2 * (10 if vw <= NARROW_PX else 12)
    fact = min(3, _wrap(headline, inner, 24, True)) * PANEL_FACT_LINE_PX + PANEL_FACT_MARGIN_PX
    line = PANEL_DEK_LINE_PX * _wrap(dek, inner, 17) if dek else 0
    rows = _rows_px(items, w) + ROWS_AFTER_PX if items else 0
    half = (w - CHOICE_GAP_PX) / 2 - 2 * 10 - 4 if both else w - 24
    label_lines = max(_wrap("Just today", half, 18, True),
                      _wrap("Catch up first", half, 18, True) if both else 1)
    choice = max(CHOICE_MIN_PX, CHOICE_LABEL_PX * label_lines + CHOICE_SUB_PX + CHOICE_CHROME_PX)
    return (MASTHEAD_PX + (0 if fresh_ok else MASTHEAD_WARN_PX) + PANEL_MARGIN_PX + PANEL_PAD_PX
            + PANEL_TAG_PX + fact + line + rows + CHOICE_PX + choice + TIERS[False]["bottom"])


def _return_fit(fresh_ok, headline, dek, items, both):
    """(dek, items) as the panel can show them at both phone sizes: the last rows
    go first, the line under the headline after them."""
    items = list(items)

    def fits(d, it):
        return all(_return_panel_px(vw, fresh_ok, headline, d, it, both) <= vh - FIT_SLACK_PX
                   for vw, vh in FIT_VIEWPORTS)
    while items and not fits(dek, items):
        items.pop()
    if not fits(dek, items):
        dek = None
    return dek, items


def _link_goto(screen, targets):
    """The screen with each row's `goto` turned into the `href` of that channel's first page
    (None when the channel has no page today)."""
    blocks = []
    for b in screen.blocks:
        if isinstance(b, cardmod.Rows):
            b = cardmod.Rows(tuple(dataclasses.replace(i, href=targets.get(i.goto) if i.goto else None)
                                   for i in b.items), dated=b.dated)
        blocks.append(b)
    return dataclasses.replace(screen, blocks=tuple(blocks))


def _return_home(e, card, fresh_ok, today_min, catch_min, catch_file) -> str:
    """The panel: kicker (the channel's title), the first screen's title as the
    headline, its optional line, its rows, then the two ways on. `catch_min` is None
    when the card has no second screen (no catch-up page, one button)."""
    screen = card.screens[0]
    dek = next((b.text for b in screen.blocks if isinstance(b, cardmod.Text)), None)
    rows = next(b for b in screen.blocks if isinstance(b, cardmod.Rows))
    dek, items = _return_fit(fresh_ok, screen.title, dek, rows.items, catch_min is not None)
    parts = [f'<span class="return-tag">{_e(e["title"])}</span>',
             f'<h2 class="return-fact">{_e(screen.title)}</h2>']
    if dek:
        parts.append(f'<p class="return-dek">{_e(dek)}</p>')
    head = f'<div class="return-head">{"".join(parts)}</div>'
    sub = f"about {today_min} min" if today_min else "the front page"
    today = (f'<a class="return-go return-primary" href="#{TODAY_ID}"><b>Just today</b>'
             f'<span>{_e(sub)}</span></a>')
    catch = (f'<a class="return-go" href="{_e(catch_file)}"><b>Catch up first</b>'
             f'<span>one page \u00b7 {catch_min} min</span></a>' if catch_min is not None else "")
    return (f'<section class="return tile-{_e(_accent(e))}">{head}'
            + (_rows_block(cardmod.Rows(tuple(items))) if items else "")
            + f'<div class="return-choice{"" if catch else " return-one"}">{today}{catch}</div>'
            "</section>")


def _home_links(page) -> str:
    """With a return panel every other link to Home opens the day's front page."""
    return page.replace('href="index.html"', f'href="{HOME_TODAY}"')


def _catch_minutes(card) -> int:
    """Minutes for the catch-up page alone (the card's second screen)."""
    return max(1, -(-_words(card.screens[1:]) // READ_WORDS_PER_MIN))


# ---- The close page ---------------------------------------------------------------------
# The last page of the edition (`end.html`): the asks that are still loose as one-tap rows,
# what the reader's taps set in motion, the channels they never opened and a link to the
# "Not useful today" page. Everything it knows about the reader's taps arrives from the answer
# service when the page loads (edition.js), so the static page says only what the build knew:
# the title is neutral ("Before you go") until the states are known, and never says "Closed"
# before then. Like a card page it must fit 412 x 714 and 360 x 740, so its height is estimated
# here and the rows, the "set in motion" lines and the unopened row are sized to it.
CLOSE_FILE = "end.html"
NOT_USEFUL_FILE = "not-useful.html"
NOT_USEFUL_LABEL = "Not useful today"
CLOSE_ROWS_MAX = 4                 # compact rows; the rest is "and N more"
CLOSE_THEN_MAX = 4                 # "set in motion" lines, whatever the room
CLOSE_BTN_PX = {1: 112, 2: 152, 3: 184}   # the answers column of a row by its number of answers (a link row has two's)
CLOSE_GAP_PX = 10                  # between a row's words and its answers
CLOSE_LEAD_PX = 20                 # the row's accent bar (8px) and the space after it (12px)
CLOSE_ANSWER_GAP_PX = 4
CLOSE_ANSWER_CHROME_PX = 8         # 2px border and 2px padding each side
CLOSE_BTN_H = 44                   # an answer's height (the least a target may be)
CLOSE_SWITCH_BTN_PX = 136          # the answers column of a row that can still be changed (.close-row.b-switch)
CLOSE_UNOPENED_BTN_PX = 116        # and of the unopened row
CLOSE_ROW_PAD_PX = 7               # 3px above and below the row, and its rule
CLOSE_NAME_PX, CLOSE_TEXT_PX = 19.2, 20.4   # a row's name line (16px) and each line of its words (17px)
CLOSE_MORE_PX = 44 + 10            # "and N more": a 44px target and the gap under it
CLOSE_UNOPENED_LINES = 2           # the unopened row's names, at most (the theme clamps the row, the script cuts the list)
CLOSE_BOX_PX = 6 + 6 + 4           # the box: 3px borders, 6px above and 4px below its content
CLOSE_BOX_SIDE_PX = 6 + 20         # its borders and side padding
CLOSE_WHEN_COL_PX = 84             # the left column that holds Today, Tonight or Tomorrow beside its lines
CLOSE_ITEM_GAP_PX = 4
CLOSE_GROUP_GAP_PX = 3             # above each when-group
CLOSE_GROUP_RULE_PX = 1 + 3        # the rule and padding above every group after the first
CLOSE_TITLE_SIZE, CLOSE_TITLE_LINE_PX = 24, 27.6
CLOSE_QUIET_SIZE, CLOSE_QUIET_LINE_PX, CLOSE_QUIET_GAP_PX = 17, 21.25, 6
CLOSE_TOP_PX = 4                   # padding above the title
CLOSE_LIST_GAP_PX = 10             # under the rows, the unopened row and the box
TITLE_NEUTRAL = "Before you go"
TITLE_CLOSED = "No questions today."
TITLE_PLAIN = "End of edition"     # answers are off: nothing was asked
QUIET_LINE = "Put it down."        # under a closed page's title
QUIET_CHANGE = "Rows with two buttons can still be changed until tonight."    # only when such a row is on the page
THEN_HEADING = "What your taps set in motion"
THEN_LABELS = {"today": "Today", "tonight": "Tonight", "tomorrow": "Tomorrow"}


class _CloseAsk(NamedTuple):
    e: dict            # the channel's manifest entry
    ask: cardmod.Ask
    file: str          # the page the ask sits on
    state: tuple       # ("open", token), ("switchable", token, answer id) or ("answered", label)
    title: str = ""    # the title of the page the ask sits on: the words of a row that links to it


def _close_asks(live, paged, date, answers_base, token_for) -> list:
    """The asks of this edition's cards that are still on the page as a question or as an
    answer: the ones `token_for` knows (a live token, or an answer already given). A channel
    that is stale, a placeholder or sat out has none (its asks are never open)."""
    out = []
    if not (answers_base and token_for):
        return out
    for e in live:
        if _not_ok(e):
            continue
        for n, page in enumerate(paged.get(e["id"], ()), 1):   # a channel with no page has no ask
            for b in page.blocks:
                if not isinstance(b, cardmod.Ask):
                    continue
                st = token_for(date, e["id"], b)
                if not st or st[0] not in ("open", "switchable", "answered"):
                    continue
                if st[0] != "answered" and not TOKEN_RE.fullmatch(str(st[1])):
                    continue
                out.append(_CloseAsk(e, b, _screen_file(e["id"], n), st, page.title or ""))
    seen, kept = set(), []     # two asks on one page that only make sense there are one "Open" row
    for c in out:
        if not _close_compact(c):
            if (c.file, _close_open(c)) in seen:
                continue
            seen.add((c.file, _close_open(c)))
        kept.append(c)
    return kept


def _close_btn_px(c) -> int:
    """The width of a compact row's answers column at its widest (while open or changeable)."""
    n = len(c.ask.answers)
    return CLOSE_SWITCH_BTN_PX if c.ask.switch and n == 2 else CLOSE_BTN_PX[n]


def _close_compact(c) -> bool:
    """A one-tap row: the ask has a recap, one to three answers, and every label fits its
    share of the answers column at 360 (a switch ask keeps its check in the chosen one)."""
    n = len(c.ask.answers)
    if not c.ask.recap or not 1 <= n <= 3:
        return False
    column = (_close_btn_px(c) - CLOSE_ANSWER_GAP_PX * (n - 1)) / n
    labels = [a.label for a in c.ask.answers]
    if c.ask.switch:     # the chosen one wears a check
        return all(_label_px("\u2713" + NBSP + x, 16) - GLYPH_EM * 16 * FIT_MARGIN * 2
                   <= column - CLOSE_ANSWER_CHROME_PX for x in labels)
    return all(_label_px(x, 16) - GLYPH_EM * 16 * FIT_MARGIN <= column - CLOSE_ANSWER_CHROME_PX
               for x in labels)


def _close_words(c) -> str:
    """The second line of a row: a compact row's recap; a row that links to its page names
    the page (its labels only make sense there)."""
    if _close_compact(c):
        return c.ask.recap
    return c.title or c.ask.text


def _close_words_px(c, vw) -> float:
    """The height of a row's words (channel name over the question) at `vw`."""
    col = (vw - 2 * _side(vw) - (_close_btn_px(c) if _close_compact(c) else CLOSE_BTN_PX[2])
           - CLOSE_GAP_PX - CLOSE_LEAD_PX)
    name = CLOSE_NAME_PX * _wrap(c.e["title"].upper(), col / 1.08, 16, True)    # the name wraps, never cut
    lines = _wrap(_close_words(c), col, 17, True)
    return name + CLOSE_TEXT_PX * (lines if _close_compact(c) else min(lines, 2))


def _close_row_px(c, vw) -> float:
    return max(CLOSE_BTN_H, _close_words_px(c, vw)) + CLOSE_ROW_PAD_PX


def _close_open(c) -> bool:
    return c.state[0] == "open"


def _close_pick(asks) -> list:
    """The asks the page keeps as rows, in edition order: up to CLOSE_ROWS_MAX, the ones still
    open before the ones already answered."""
    order = sorted(range(len(asks)), key=lambda i: (not _close_open(asks[i]), i))
    return sorted(order[:CLOSE_ROWS_MAX])


def _close_base_px(vw, title_lines) -> float:
    """What the page costs before its rows: the band, the top padding, the title, and below
    the content the pager with its margin and the clear space under it."""
    t = TIERS[False]
    return (HEAD_PX + CLOSE_TOP_PX + H1_PAD_PX + CLOSE_TITLE_LINE_PX * title_lines
            + t["nav"] + NAV_BORDER_PX + t["bottom"])


def _close_title_lines(vw) -> int:
    return max(_wrap(t, vw - 2 * _side(vw), CLOSE_TITLE_SIZE, True)
               for t in (TITLE_CLOSED, TITLE_NEUTRAL, "99 left to answer", TITLE_PLAIN))


def _close_unopened_px(vw) -> float:
    """The unopened row at its tallest: its names at CLOSE_UNOPENED_LINES, as in a row."""
    return (max(CLOSE_BTN_H, CLOSE_NAME_PX + CLOSE_TEXT_PX * CLOSE_UNOPENED_LINES)
            + CLOSE_ROW_PAD_PX + CLOSE_LIST_GAP_PX)


def _close_live_switch(c) -> bool:
    """A row with two or more buttons that can still be changed: a switch ask, drawn as
    buttons (not a link), whose token is not already answered and closed."""
    return bool(c.ask.switch and c.state[0] in ("open", "switchable") and _close_compact(c)
                and len(c.ask.answers) >= 2)


def _close_quiet_px(rows, vw) -> float:
    """The quiet line a closed page shows under its title (with its second sentence when a
    row can still be changed), at its tallest."""
    text = QUIET_LINE + (" " + QUIET_CHANGE if any(_close_live_switch(c) for c in rows) else "")
    return CLOSE_QUIET_LINE_PX * _wrap(text, vw - 2 * _side(vw), CLOSE_QUIET_SIZE) + CLOSE_QUIET_GAP_PX


def _close_room(rows, unopened, more) -> tuple:
    """(room left under the rows for the box at the tighter viewport, [per viewport room]):
    page height less what is fixed, what the rows take, the unopened row if it may appear,
    the "and N more" line if there is one."""
    rooms = []
    for vw, vh in FIT_VIEWPORTS:
        used = (_close_base_px(vw, _close_title_lines(vw))
                + sum(_close_row_px(c, vw) for c in rows) + (CLOSE_LIST_GAP_PX if rows else 0)
                + (_close_unopened_px(vw) if unopened else 0) + (CLOSE_MORE_PX if more else 0))
        rooms.append(vh - FIT_SLACK_PX - used - (_close_quiet_px(rows, vw) if rows else 0))
    return min(rooms), rooms


def _close_fit(asks, unopened) -> list:
    """The asks kept as rows: as many as the room holds up to CLOSE_ROWS_MAX, the open ones
    first, never fewer than one while there is one. What is left becomes "and N more"."""
    pick = _close_pick(asks)
    while len(pick) > 1:
        rows = [asks[i] for i in pick]
        more = len(pick) < len(asks) and any(_close_open(asks[i]) for i in range(len(asks))
                                             if i not in pick)
        if _close_room(rows, unopened, more)[0] >= 0:
            break
        drop = max(range(len(pick)), key=lambda k: (not _close_open(asks[pick[k]]), k))
        pick = pick[:drop] + pick[drop + 1:]
    return pick


def _close_forms(c, base) -> str:
    """The row's answers: one-tap forms while open (and, for a switch ask, while it can
    still be changed, the chosen one marked), else only the answer that was given."""
    st, items = c.state, []
    token = st[1] if st[0] in ("open", "switchable") else None
    answered = st[1] if st[0] == "answered" else None
    for a in c.ask.answers:
        if st[0] == "switchable":
            chosen = a.id == st[2]
            items.append(
                f'<li><form method="post" action="{_e(f"{base}/{token}/{a.id}")}" class="ask-form">'
                f'<button class="ask-answer{" ask-answer-chosen" if chosen else ""}" type="submit" '
                f'aria-pressed="{"true" if chosen else "false"}">'
                f'{CHOSEN_GLYPH + NBSP if chosen else ""}{_e(a.label)}</button></form></li>')
        elif st[0] == "open":
            items.append(f'<li><form method="post" action="{_e(f"{base}/{token}/{a.id}")}" class="ask-form">'
                         f'<button class="ask-answer" type="submit">{_e(a.label)}</button></form></li>')
        elif answered is not None and a.label == answered:
            answered = None
            items.append(f'<li><span class="ask-answer ask-answer-chosen">{CHOSEN_GLYPH}{NBSP}{_e(a.label)}</span></li>')
    if not items:   # answered with a label the card no longer offers: still say what stands
        items.append(f'<li><span class="ask-answer ask-answer-chosen">{CHOSEN_GLYPH}{NBSP}{_e(st[1])}</span></li>')
    return f'<ul class="ask-answers ask-n-{len(items)}">{"".join(items)}</ul>'


def _close_row(c, base) -> str:
    """One loose end. A compact row has the channel name over the question and the answers
    beside it; any other ask (no recap, four answers, labels that do not fit) is the same
    row as a link, "Open", to the page the ask sits on."""
    st = c.state
    token = st[1] if st[0] in ("open", "switchable") else None
    state = "open" if st[0] == "open" else "answered"
    attrs = (f' data-state="{state}"' + (f' data-token="{token}"' if token else "")
             + (" data-switch" if _close_live_switch(c) else ""))
    cls = f"close-row tile-{_e(_accent(c.e))} cb-{len(c.ask.answers) if _close_compact(c) else 2}"
    words = (f'<div class="close-lab"><b>{_e(c.e["title"])}</b>'
             f'<span>{_e(_close_words(c))}</span></div>')
    if _close_compact(c):
        cls += " b-switch" if c.ask.switch and st[0] != "answered" else ""
        return f'<li class="{cls}"{attrs}>{words}{_close_forms(c, base)}</li>'
    if st[0] == "open":
        cell = f'<span class="ask-answer close-go">Open ›</span>'
    else:
        cell = (f'<span class="ask-answer ask-answer-chosen close-go">{CHOSEN_GLYPH}{NBSP}'
                f'{_e(_label_of(c))}</span>')
    labels = "".join(f'<li data-answer="{_e(a.id)}">{_e(a.label)}</li>' for a in c.ask.answers)
    return (f'<li class="{cls} close-link"{attrs}><a class="close-a" href="{_e(c.file)}">'
            f'{words}{cell}</a><ul class="close-labels" hidden>{labels}</ul></li>')


def _label_of(c) -> str:
    """The label of the answer that stands, for a row that links to its page."""
    if c.state[0] == "answered":
        return c.state[1]
    return next((a.label for a in c.ask.answers if a.id == c.state[2]), c.state[2])


def _close_then(asks, reacts, date, base, token_for, cap) -> str:
    """"What your taps set in motion": every line an answer or a reaction could set going,
    grouped Today, Tonight, Tomorrow, each hidden until its answer is the one given (the
    script shows them as states arrive; a line the build already knows is given is drawn,
    up to `cap`, what the fit maths promises fits). The script then draws every line that is
    true now for as long as the page still fits. Empty when no answer has a line at all, and
    `hidden` as a whole when no line shows."""
    lines = []   # (when, text, token or None, answer id or None, shown now)

    def add(then, token, answer, shown):
        lines.append((then["when"], then["text"], token, answer, shown))

    for c in asks:
        st = c.state
        for a in c.ask.answers:
            if not a.then:
                continue
            then = {"when": a.then.when, "text": a.then.text}
            if st[0] == "answered":
                if a.label == st[1]:
                    add(then, None, None, True)
            else:
                add(then, st[1], a.id, st[0] == "switchable" and a.id == st[2])
    for e, screen in reacts:
        ask = answersmod.react_ask(screen.react)
        st = token_for(date, e["id"], ask) if token_for else None
        if not st or st[0] not in ("open", "answered") or not screen.react_then:
            continue
        for a in ask.answers:
            then = screen.react_then.get(a.id)
            if not then:
                continue
            if st[0] == "answered":
                if a.label == st[1]:
                    add(then, None, None, True)
            elif TOKEN_RE.fullmatch(str(st[1])):
                add(then, st[1], a.id, False)
    if not lines:
        return ""
    groups, shown_any, static = [], False, 0
    for when in cardmod.THEN_WHEN:
        mine = [ln for ln in lines if ln[0] == when]
        if not mine:
            continue
        items, shown = [], False
        for _w, text, token, answer, now in mine:
            now = now and static < cap       # what the build can promise fits (the script shows more)
            static += now
            attr = (f' data-token="{token}" data-answer="{_e(answer)}"' if token else "")
            items.append(f'<li{attr}{"" if now else " hidden"}>{_e(text)}</li>')
            shown = shown or now
        shown_any = shown_any or shown
        groups.append(f'<div class="then-group" data-when="{when}"{"" if shown else " hidden"}>'
                      f'<b>{THEN_LABELS[when]}</b><ul>{"".join(items)}</ul></div>')
    return (f'<section class="close-then" data-cap="{cap}"{"" if shown_any else " hidden"}>'
            f'<h2>{_e(THEN_HEADING)}</h2>{"".join(groups)}'
            f'<p class="then-more" hidden></p></section>')


def _close_then_cap(sources, whens, rooms) -> int:
    """How many "set in motion" lines the room under the rows holds, worst case. `sources`
    is one list of texts per ask or reaction that can set something going: each shows at
    most one line, so the worst page shows the n tallest sources, each under its group's
    label (at most one group per `when` in use), and the "and K more" line when some are
    left out. The box is not drawn at all when not even one line fits."""
    best = 0
    for n in range(1, min(len(sources), CLOSE_THEN_MAX) + 1):
        ok = True
        for (vw, _vh), room in zip(FIT_VIEWPORTS, rooms):
            w = vw - 2 * _side(vw) - CLOSE_BOX_SIDE_PX - CLOSE_WHEN_COL_PX   # inside the box, beside the when-word
            tall = sorted((max(CLOSE_TEXT_PX * _wrap(t, w, 17) for t in texts) for texts in sources),
                          reverse=True)
            head = CLOSE_NAME_PX * _wrap(THEN_HEADING.upper(), w, 16, True) + 4
            need = (CLOSE_BOX_PX + head + sum(t + CLOSE_ITEM_GAP_PX for t in tall[:n])
                    + min(n, whens) * CLOSE_GROUP_GAP_PX + max(min(n, whens) - 1, 0) * CLOSE_GROUP_RULE_PX
                    + (CLOSE_TEXT_PX if n < len(sources) else 0)    # the "and K more" line
                    + CLOSE_LIST_GAP_PX)
            ok = ok and need <= room
        if ok:
            best = n
    return best


def _close_unopened(listed, date, token_for) -> str:
    """The candidates for the "Not opened" row: each listed channel with a card, healthy, that
    has a not-worth-it toggle still unmarked. Hidden always; the script learns from the
    service which of them the reader never opened and fills the row in. A channel the reader
    briefed on (fyi), that sat out or that has no page (an inline lead, R88) is not here: it
    cannot have a view of its own. Empty when there is nothing to offer."""
    items = []
    for e in listed:
        if _not_ok(e):
            continue
        fb = dict(answersmod.feedback_asks([e]))
        ask = fb.get(e["id"])
        if ask is None:
            continue
        st = token_for(date, answersmod.FEEDBACK_CHANNEL, ask) if token_for else None
        if not st or st[0] != "open" or not TOKEN_RE.fullmatch(str(st[1])):
            continue
        items.append(f'<li data-channel="{_e(e["id"])}" data-token="{st[1]}" '
                     f'data-answer="{_e(ask.answers[0].id)}" data-title="{_e(e["title"])}"></li>')
    if not items:
        return ""
    return ('<div class="close-row close-unopened tile-grey" data-unopened hidden>'
            '<div class="close-lab"><b>No open recorded</b><span class="close-names"></span></div>'
            '<ul class="ask-answers ask-n-1"><li><button type="button" class="ask-answer close-less">'
            'Less of these</button></li></ul>'
            f'<ul class="close-cands" hidden>{"".join(items)}</ul></div>')


def _close_page(live, listed, cards, paged, manifest, answers_base, token_for,
                end_feedback, views) -> tuple:
    """(the close page's content for `$close`, whether the Not useful page is linked).
    See the section comment above."""
    date = manifest["date"]
    asks = _close_asks(live, paged, date, answers_base, token_for)
    reacts = [(e, s) for e in live if not _not_ok(e) for s in cards[e["id"]].screens
              if s.react and s.react_then and answers_base and token_for]
    unopened = (_close_unopened(listed, date, token_for)
                if (end_feedback and views and answers_base) else "")
    pick = _close_fit(asks, bool(unopened))
    rows = [asks[i] for i in pick]
    rest = [c for i, c in enumerate(asks) if i not in pick and _close_open(c)]
    room, rooms = _close_room(rows, bool(unopened), bool(rest))
    sources = [[a.then.text for a in c.ask.answers if a.then] for c in asks]
    sources += [[t["text"] for t in (s.react_then or {}).values()] for _e_, s in reacts]
    sources = [x for x in sources if x]
    whens = len({a.then.when for c in asks for a in c.ask.answers if a.then}
                | {t["when"] for _e_, s in reacts for t in (s.react_then or {}).values()})
    cap = _close_then_cap(sources, whens, rooms) if sources else 0
    if not answers_base:
        title, note = TITLE_PLAIN, ""
    elif asks:   # whether any is still open is only known from the service: neutral until then
        title, note = TITLE_NEUTRAL, ""
    else:
        title, note = TITLE_CLOSED, f'<p class="close-note">{_e(QUIET_LINE)}</p>'
    out = [f'<h1 class="screen-title close-title">{_e(title)}</h1><main class="close">']
    if answers_base and asks:   # shown by the script once every ask is answered
        sub = (f'<span class="close-quiet-sub" hidden> {_e(QUIET_CHANGE)}</span>'
               if any(_close_live_switch(c) for c in rows) else "")
        out.append(f'<p class="close-quiet" hidden>{_e(QUIET_LINE)}{sub}</p>')
    if rows:
        out.append('<ul class="close-rows">' + "".join(_close_row(c, answers_base) for c in rows) + "</ul>")
    if rest:
        first = rest[0]
        toks = " ".join(c.state[1] for c in rest)
        out.append(f'<a class="close-more" href="{_e(first.file)}" data-tokens="{toks}">'
                   f'and {len(rest)} more ›</a>')
    out.append(note)
    out.append(unopened)
    out.append(_close_then(asks, reacts, date, answers_base, token_for, cap))
    out.append("</main>")
    return "".join(out)



def render(edition_dir: Path, theme_dir: Path, *, answers_base=None,
           token_for=None, end_feedback=False, views=False) -> dict:
    """`answers_base` is edition.yaml's answers_url (None: answers disabled).
    `views` adds the view beacon to every page; it needs `answers_base`.
    `token_for(date, channel id, ask)` returns ("open", token),
    ("marked", token) (an end-page flag), ("answered", label) or None
    (answers.ask_state); it
    is not consulted for a stale channel, whose asks are never open."""
    edition_dir, theme_dir = Path(edition_dir), Path(theme_dir)
    try:
        skel = {n: Template((theme_dir / n).read_text("utf-8")) for n in SKELETONS}
        css = (theme_dir / "theme.css").read_text("utf-8")
        # A theme may bring its own edition.js; one without it gets the default's.
        js_path = theme_dir / SCRIPT
        js = (js_path if js_path.is_file() else DEFAULT_SCRIPT).read_text("utf-8")
    except OSError as e:
        raise ThemeError(f"theme {theme_dir}: {e}") from e
    # The stylesheet URL carries its content hash, so a reader that cached an
    # older theme.css never pairs new pages with old styles (seen on a phone).
    css_href = "theme.css?v=" + hashlib.sha256(css.encode("utf-8")).hexdigest()[:10]
    js_href = f"{SCRIPT}?v=" + hashlib.sha256(js.encode("utf-8")).hexdigest()[:10]
    manifest, cards = _load(edition_dir)
    # A channel that sat out is left off the edition entirely, so every
    # list below (grid, page order, counts) is built from the rest. The return
    # channel is in none of them either: it is the panel on Home and its catch-up page,
    # and only while it is fresh (a stale or unavailable one leaves no trace, so a broken
    # return channel can never hide the day's edition).
    chans = [e for e in manifest["channels"] if not _sat_out(e) and e.get("return") is not True]
    ret = next((e for e in manifest["channels"] if e.get("return") is True
                and e["status"] == "ok" and e["id"] in cards), None)
    if ret:
        try:
            cardmod.check_return(cards[ret["id"]])
        except cardmod.CardError:
            ret = None
    manifest["channels"] = chans   # freshness() filters sat_out itself too: defence in depth
    stored_channels = [e for e in manifest.pop("_stored_channels") if e.get("return") is not True]
    title, day = _e(manifest["title"]), _e(manifest["date"])
    files = {"theme.css": css, SCRIPT: js, MANIFEST: _manifest(manifest["title"]),
             ICON: ICON_SVG}
    head = _head()

    broken = [e for e in chans if e["status"] != "ok"]
    status = ""
    if broken:
        status = (f'<p class="status">{len(broken)} of {len(chans)} '
                  "channels not up to date</p>")
    fresh, fresh_ok = freshness(manifest)
    fresh_html = (f'<p class="freshness{"" if fresh_ok else " freshness-warn"}">'
                  f"{_e(fresh)}</p>")
    plan = _front_plan(chans, cards, fresh_ok)
    front = _front(chans, cards, fresh_ok, plan)
    tiles_class = f"tiles-n-{len(chans)}"
    if ret and not any(e["id"] in cards for e in chans):
        ret = None   # Nothing to go on to, so no panel to choose with
    live = [e for e in chans if e["id"] in cards]
    briefed = _briefed(live, cards)
    listed = [e for e in live if not _fyi(e, cards)]
    brief_pages = _brief_pages(briefed, cards)      # In brief is paged like a card
    brief_of = {e["id"]: _brief_file(k) for k, pg in enumerate(brief_pages, 1) for e in pg}
    brief_gfx = [_brief_graphics(pg, cards) for pg in brief_pages]
    # A channel whose whole card the front page or the In brief page already draws has no page
    # of its own (R88, R89, R91): nothing links to it and no chain passes through it.
    pageless = ({plan.lead["id"]} if plan.inline else set())
    for pg, gfx in zip(brief_pages, brief_gfx):
        pageless |= _brief_pageless(pg, cards, gfx)
    chain = [e for e in listed if e["id"] not in pageless]   # the listed channels that have pages
    if ret:
        # a row's `goto` is a channel id: its first page today (a briefed channel's is the In brief
        # page, the return channel's its catch-up page); a channel not in today's edition has none
        targets = {e["id"]: brief_of.get(e["id"]) or _screen_file(e["id"], 1) for e in live}
        if plan.inline:     # the lead's text is on the front page itself
            targets[plan.lead["id"]] = HOME_TODAY
        targets[ret["id"]] = _screen_file(ret["id"], 1)
        rcard = dataclasses.replace(cards[ret["id"]], screens=tuple(
            _link_goto(s, targets) for s in cards[ret["id"]].screens))
        has_catch = len(rcard.screens) > 1
        today_min = sum(read_minutes(cards[e["id"]]) for e in chans if e["id"] in cards)
        panel = _return_home(ret, rcard, fresh_ok, today_min,
                             _catch_minutes(rcard) if has_catch else None,
                             _screen_file(ret["id"], 1))
        front = f'<div id="{TODAY_ID}" class="front">{front}</div>{panel}'
        tiles_class += " has-return"
    files["index.html"] = _fill(
        skel["home.html"], "home.html", title=title, date=day,
        date_long=_e(_long_date(manifest["date"])), head=head,
        built=_e(_built(manifest.get("built_at"))), status=status,
        freshness=fresh_html,
        tiles=front,
        tiles_class=tiles_class, css=css_href)

    # The page chain is the listed channels that have pages (not an inline lead, R88), then the
    # In brief page (when any channel is fyi), then the end. A fyi channel's screens hang off the In brief page.
    # Each card screen becomes one or more pages that fit; counts and links follow.
    paged = {e["id"]: cap_pages([pg for s in cards[e["id"]].screens
                                 for pg in paginate(e["title"], s, answers=bool(answers_base),
                                                    stale=e["status"] == "stale")])
             for e in live if e["id"] not in pageless}
    if ret:   # The catch-up page is the card's second screen; the first is the panel
        paged[ret["id"]] = cap_pages([pg for s in rcard.screens[1:]
                                      for pg in paginate(ret["title"], s,
                                                         answers=bool(answers_base))])
    for e in [x for x in live if x["id"] not in pageless] + ([ret] if ret else []):
        card = cards[e["id"]]
        total = len(paged[e["id"]])
        is_ret = e is ret
        is_fyi = not is_ret and _fyi(e, cards)
        nxt_chan = None
        if is_ret:   # The catch-up page goes on to today's first page
            nxt_chan = chain[0] if chain else None
        elif not is_fyi:
            li = chain.index(e)
            nxt_chan = chain[li + 1] if li + 1 < len(chain) else None
        notice = ""
        if e["status"] == "stale":
            notice = (f'<p class="notice">Not updated since '
                      f'{_e(e["stale_since"])}</p>')
        def block(b, e=e, neutral=False, last=True, marks=(), btn_limit=BUTTON_CHARS):
            st = None
            if (isinstance(b, cardmod.Ask) and answers_base and token_for
                    and e["status"] == "ok"):
                st = token_for(manifest["date"], e["id"], b)
            return render_block(b, answers_base=answers_base, state=st,
                                neutral=neutral, last=last, marks=marks, btn_limit=btn_limit)

        def react_row(page, e=e):    # The reaction row, after the screen's content
            if not (page.react and answers_base and token_for and e["status"] == "ok"):
                return ""
            return _react(page.react, answers_base, token_for(
                manifest["date"], e["id"], answersmod.react_ask(page.react)))

        def body(blocks, closing, block=block):
            kept, sources, attach = group_sources(blocks, closing)
            multi = len(sources) > 1
            out, strip = [], render_sources(sources) if sources else ""
            for i in kept:
                b = blocks[i]
                near = blocks[max(i - 1, 0):i] + blocks[i + 1:i + 2]
                is_btn = isinstance(b, cardmod.Link)
                if is_btn and strip:  # the strip sits above a closing button
                    out.append(strip)
                    strip = ""
                out.append(block(b, neutral=any(isinstance(x, cardmod.Ask)
                                                for x in near),
                                 last=closing and i == len(blocks) - 1,
                                 marks=attach.get(i, ()) if multi else (),
                                 btn_limit=_button_chars(blocks)))
            return "".join(out) + strip

        for n, page in enumerate(paged[e["id"]], 1):
            closing = page.closing
            back = _screen_file(e["id"], n - 1) if n > 1 else (brief_of[e["id"]] if is_fyi else None)
            if n < total:
                nxt, label = _screen_file(e["id"], n + 1), "Next"
            elif nxt_chan:
                nxt = _screen_file(nxt_chan["id"], 1)
                label = f'{nxt_chan["title"]} \u203a'
                if is_ret:     # "Today's Briefing ›" when the button holds it, else the plain title
                    longer = f"Today\u2019s {label}"
                    label = longer if _tw(longer, 18, True) <= RET_NEXT_PX else label
            elif is_fyi or briefed:
                nxt, label = brief_of[e["id"]] if is_fyi else BRIEF_FILE, BRIEF_TITLE
            else:
                nxt, label = "end.html", "End"
            heading = f'<h1 class="screen-title">{_e(page.h1)}</h1>' if page.h1 else ""
            if page.cont:    # A continuation says so, under the title it shares
                heading += f'<p class="screen-cont">{CONTINUED}</p>'
            files[_screen_file(e["id"], n)] = _fill(
                skel["screen.html"], "screen.html", title=title, date=day, head=head,
                channel=_e(e["title"]), screen=_e(page.title), heading=heading,
                doc_title=_e(_doc_title(page.title, e["title"], manifest["title"])),
                accent=_e("accent-" + _accent(e) + (" fit-tight" if page.tight else "")),
                notice=notice,
                blocks=body(list(page.blocks), closing) + react_row(page),
                nav=_nav(back, f"{n} / {total}", nxt, label),
                position=f"{n} / {total}", css=css_href)

    if briefed:   # After the last listed channel, before the end
        for k, pg in enumerate(brief_pages, 1):
            back = (_screen_file(chain[-1]["id"], len(paged[chain[-1]["id"]])) if chain
                    else "index.html") if k == 1 else _brief_file(k - 1)
            nxt, label = ((_brief_file(k + 1), "Next") if k < len(brief_pages)
                          else ("end.html", "End"))
            count = f"{len(briefed)} item" + ("" if len(briefed) == 1 else "s")
            if len(brief_pages) > 1:
                count += f" \N{MIDDLE DOT} {k} / {len(brief_pages)}"
            name = _brief_file(k)
            if name in files:
                raise ThemeError(f"a channel's page file {name} is the In brief page's name")
            files[name] = _fill(
                skel["screen.html"], "screen.html", title=title, date=day, head=head,
                channel=_e(BRIEF_TITLE), screen=_e(BRIEF_TITLE),
                heading=f'<h1 class="screen-title brief-title">{_e(BRIEF_TITLE)}</h1>',
                doc_title=_e(_doc_title(BRIEF_TITLE, manifest["title"])),
                accent=_e("accent-" + BRIEF_ACCENT), notice="",
                blocks=_brief(pg, cards, brief_gfx[k - 1]),
                nav=_nav(back, count, nxt, label), position=count, css=css_href)

    fbs = answersmod.feedback_asks(stored_channels) if (end_feedback and answers_base) else []
    date = manifest["date"]
    if fbs:    # The "Not useful today" page: the feedback block, whole, on a page of its own
        files[NOT_USEFUL_FILE] = _fill(
            skel["screen.html"], "screen.html", title=title, date=day, head=head,
            channel=_e(NOT_USEFUL_LABEL), screen=_e(NOT_USEFUL_LABEL),
            heading=f'<h1 class="screen-title">{_e(NOT_USEFUL_LABEL)}</h1>',
            doc_title=_e(_doc_title(NOT_USEFUL_LABEL, manifest["title"])),
            accent=_e("accent-" + BRIEF_ACCENT), notice="",
            blocks=_feedback(fbs, answers_base, token_for, date),
            nav=(f'<nav class="nav nav-close"><a class="nav-back" href="{CLOSE_FILE}">Back</a>'
                 '<a class="nav-last" href="index.html">Home</a></nav>'),
            position=_e(_short_date(date)), css=css_href)
    close = _close_page(live, chain, cards, paged, manifest, answers_base, token_for,
                        end_feedback and bool(fbs), views)
    home = '<a class="nav-last" href="index.html">Home</a>'
    nav = (f'<nav class="nav nav-close nav-split"><a class="nav-side" href="{NOT_USEFUL_FILE}">'
           f'{_e(NOT_USEFUL_LABEL)} \u203a</a>{home}</nav>' if fbs
           else f'<nav class="nav nav-1">{home}</nav>')
    files[CLOSE_FILE] = _fill(skel["end.html"], "end.html", title=title, date=day,
                              date_long=_e(_long_date(manifest["date"])), head=head,
                              date_short=_e(_short_date(manifest["date"])), close=close, nav=nav, css=css_href,
                              feedback="", end_class="",   # kept for themes written before the close page
                              home='<a class="home" href="index.html">Home</a>')
    if ret:    # Today's Home is the front page, whatever page the link is on
        for name in list(files):
            if name.endswith(".html") and name != "index.html":
                files[name] = _home_links(files[name])
    if views and answers_base:    # Every page reports its own load
        for name in list(files):
            if name.endswith(".html"):
                files[name] = _with_seen(files[name], answers_base,
                                         manifest["date"], name[:-len(".html")])
    for name in list(files):               # Every page, answers or not
        if name.endswith(".html"):
            files[name] = _with_script(files[name], js_href)
    if DATE_RE.fullmatch(str(manifest["date"])):   # Pages carry their hash, one file lists them
        hashes = {}
        for name in list(files):
            if name.endswith(".html"):
                slug = name[:-len(".html")]
                files[name], digest = _with_stamp(files[name], manifest["date"], slug)
                if digest:
                    hashes[slug] = digest
        files[STAMP] = json.dumps({"date": manifest["date"], "pages": hashes},
                                  sort_keys=True) + "\n"
    return files

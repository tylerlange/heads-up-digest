"""The card, the contract between a channel's writer and the renderer.

A card is JSON, all text plain and never HTML:

  {"channel": "<id>", "generated_at": "<ISO 8601>",
   "tile": {"fact": "<one line>", "detail": "<optional second line>",
            "tone": "<optional: good | warn | bad | info>",
            "trend": [<optional: 2 to SPARK_MAX numbers>],
            "fyi": <optional bool>},
   "screens": [{"title": "<str>", "blocks": [<block>, ...]}, ...]}

An event-only channel may sit out a day instead. Its card is
`{"channel": "<id>", "generated_at": "<ISO 8601>", "sit_out": "<one line reason>"}`
and nothing else: a `tile` or `screens` beside `sit_out` rejects the card. The
reason is plain text on one line (at most TILE_LINE_MAX characters), for the
build log and the manifest; the edition shows nothing for that channel. It is
an explicit, validated declaration, so it is not a failure: a writer that
errors, or a card that does not validate, is still stale or unavailable (R36).
`validate` and `loads` return a `SitOut` for it and a `Card` otherwise. A
sit-out must also be fresh: build.build accepts one only when its `generated_at`
is from this build (within 26 hours before it, 10 minutes after), so an old
sit-out replayed by a stuck writer is a failure, not a quiet day (R36).

Blocks: heading, text, list, figures, table, quote, link, ask, quotes, bars,
spark, layers, rows, counts, columns, dots, sets, days, panels, hills (BLOCK_KEYS below is
the whole schema). `quotes`, `bars`, `spark`, `counts`, `columns`, `dots`, `sets`, `days`, `panels`
and `hills` are data
graphics (an instrument panel, bars, one trend line, rows of counts against a target, a
column chart, marks along a shared axis, small outlined blocks, a bar a day). Like `ask` they
are never accepted from a model (NOT_MODEL_BLOCKS): a deterministic writer
computes them. `rows` is a short stack of status lines, 1 to ROWS_MAX of
`{"label": <str>, "text": <str>, "tag": <optional str>, "tone": <optional
strong | quiet>, "goto": <optional channel id: the row links to its first page>,
"accent": <optional palette colour>, "trend": <optional 2 to
SPARK_MAX numbers, drawn in place of the tag>}` and may set `"dated": true` (the
label is "Day date", drawn as a left column); the return channel's two screens are built from it. It is
deterministic-only as well: what it states is a count or a state a script read. An `ask` is a question with 1 to 4 fixed answers:
`{"type": "ask", "id": "<item id>", "text": "<question>",
"answers": [{"id": "yes", "label": "Yes", "tone": "<optional>"}, ...]}`.
It is the only block that can lead to anything inbound, and it carries no
free text in either direction. An ask may add `switch` (a JSON true or false,
nothing else; default false): the reader may change their answer after a tap
(R62's one exception, see answers.py). Like the ask itself it is never accepted
from a model, and it is stored only when true.

`layers` is a display-only block: 2 to LAYERS_MAX entries of
`{"label": <=LAYER_LABEL_MAX, "gist": <=LAYER_GIST_MAX, "text": <=LAYER_TEXT_MAX}`, one
paragraph each, and at most one block per screen. The page draws each as a native
disclosure, the first open and at most one open at a time; the gist is the layer in
one line and stands alone, the text goes deeper. A model writer may emit it.

An ask may add `recap` (at most RECAP_MAX characters): the question as one
standalone line, for the close page's compact row (the `text` may lean on the
page it sits on). An answer may add `then`, `{"when": "today"|"tonight"|"tomorrow",
"text": "<at most THEN_MAX characters>"}`: what that answer sets in motion, said
only when the producer's code really does it, for the close page's "What your taps
set in motion". A screen's `react` may carry the same for its two answers:
`{"id": ..., "then": {"more": {...}, "less": {...}}}`. All three are
deterministic-writer only: ask blocks are never accepted from a model, and a model
reply that carries `recap` or `then` anywhere is refused by name (model_writer).

A `text` may add `role` (what the paragraph is, at most ROLE_MAX characters), and with
a role `figure` (one number, at most FIGURE_MAX), `caption` (what it is a figure
of, needs a figure, at most CAPTION_MAX) or `mark`: "key" (the paragraph the page
turns on, a full-width field) or "doubt" (a caveat, a striped edge); a mark takes no
figure. All four are optional and a model may write them; a text with none of them
is drawn and stored as it always was. All are one line.

A `counts` is 1 to COUNTS_MAX rows `{"label": <str>, "count": <int 0..999>, "target":
<int 1..40>, "stretch": <optional int, target < stretch <= 60>}`: blocks done and to
go against one shared target line. A `columns` is a column chart: `label`, `values` (2 to
COLUMNS_MAX numbers, none negative), and optionally `highlight` (the last n columns in
the accent), `highlight_label`, `usual` (a dashed reference), `x_start` and `notes`
(1 or 2 `{"at": <position along values, 0 the first column's centre>, "title",
"text"?}`; one at most inside the chart and one at most ahead of it, `at` past the last
column).

A `dots` is a time series: `title`, `unit`, optional `sub`, `shape` ("round" or "square") and
`note`, DOTS_POINTS_MIN to DOTS_POINTS_MAX `points` (`{"date": "YYYY-MM-DD", "value": <number,
0 or more>}`, dates valid and not descending, several on one date allowed), an optional `end`
(a date, the right end of the time axis, not before the last point), an optional `now`
(`{"text"}`: the last point as the larger accent mark with its text) and up to DOTS_SETS_MAX
`sets` (`{"label", "value", "count", "text", "done"?}`: `count` outlined blocks at a value in
the column right of the history, filled with the accent when done; not together with `now`).
Every point carries its date and the renderer alone draws the axes, so a writer cannot put time
on the vertical axis: time runs left to right and the value goes up, always.
A `sets` is 1 to SETS_MAX items `{"label", "count",
"text"}`: a label, `count` small outlined blocks and a short text. A `days` is
DAYS_MIN to DAYS_MAX items `{"label", "high", "low"?, "chance"?, "sky"}` (integers; `low` or
`chance` null or absent for none; `sky` one of DAYS_SKY), one bar a day from low to high,
and an optional `mark` (`{"value": <int>, "text"}`): the bar is white below it and the accent
above it, and the line is drawn only when the mark lies inside the range the days span.

A `panels` is a comic strip: 1 to PANELS_MAX stacked items `{"picture", "alt", "ground": "sky" |
"sand", "figure"?: <=PANEL_FIGURE_MAX, "caption"?: <=PANEL_CAPTION_MAX, "lines"?: 0 to
PANEL_LINES_MAX of <=PANEL_LINE_MAX}`: a picture standing on the floor at the left, the figure,
caption and lines right-aligned at the right.

A `hills` is 1 to HILLS_MAX rows `{"label": <=HILL_LABEL_MAX, "points": HILL_POINTS_MIN to
HILL_POINTS_MAX of {"date": "YYYY-MM-DD", "value": <number>} (dates not descending, the last after
the first), "goal": <number>, "figure"?: <=HILL_FIGURE_MAX, "figure_text"?: <=HILL_FIGURE_TEXT_MAX
(needs a figure), "picture"?, "alt"?}`: a hill drawn from the points under a goal flag, the
picture standing on the line at the last point.

A `picture` is the base64 of a PNG inside the card (no path, no url). It must decode, carry the
PNG signature and an IHDR with a width and height of PICTURE_PX_MIN to PICTURE_PX_MAX, and every
chunk up to IEND must have a good length and CRC, with at least one IDAT and nothing after IEND;
it is at most PICTURE_BYTES_MAX decoded, and a card's pictures total at most PICTURES_TOTAL_MAX.
Every picture needs a plain-text `alt` (at most ALT_MAX; a hills row takes `alt` only with a
picture). Any violation rejects the whole card (R31); the renderer embeds the bytes as a data: URI
it builds itself and never writes card text as markup.

A `spark` may add `x_ticks` (1 to 4 `{"at": <index>, "label": <str>}`),
`band` (`{"from": <index>, "to": <index>, "label": <optional str>}`, from < to) and
`mark` (`{"at": <number 0..len-1>, "label": <str>}`); labels are at most
XLABEL_MAX characters. A tile may add `trend` (2 to SPARK_MAX numbers), the mini
sparkline on the front page. All are optional and deterministic-writer only.

A tile may add `fyi` (a JSON true or false, nothing else): nothing in this
card needs the reader today. The renderer moves such a channel off the front
page onto an "In brief" page, unless the channel is stale or unavailable. Like
`trend` it is never accepted from a model: the instance sets it afterwards.

A screen may add `react`: `{"id": "<item key>"}` (REACT_ID_RE), the story this
screen is about. The build mints a "More like this" / "Not for me" pair for it and the
page draws one compact row at the end of the screen. Ids are unique within a card, a
screen with an `ask` block may not carry one (one question per screen), and like `fyi`
it is never accepted from a model: the instance attaches it after the model has written.

R31: a card is untrusted however it was made, because a writer may be a
script that read the open web or, later, a model. Validation is strict and
closed: an unknown key, an unknown block type, a wrong type, an over-limit
card or a control character rejects the whole card rather than being trimmed
to fit. The renderer (site.py) only ever sees a validated Card, and still
escapes every field and re-checks every url (R29).
"""
import base64
import binascii
import json
import math
import re
import struct
import zlib
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone

from .. import actions
from ..textclean import STRIP_RE

URL_RE = re.compile(r"https?://\S+")
# One line on a tile; a longer one would wrap the grid on a small screen.
TILE_LINE_MAX = 160
TITLE_MAX = 120
# An ask's id is also the item id the operator's handler receives, so it
# starts with a letter or digit (never reads as an option) and stays short.
ASK_ID_RE = re.compile(r"[a-z0-9][a-z0-9._:-]{0,63}")
ASK_TEXT_MAX = 300
# A screen's reaction key. The ask it mints is "react:<id>", so the longest key
# keeps the ask id inside ASK_ID_RE's 64 characters.
REACT_PREFIX = "react:"   # the minted ask id is REACT_PREFIX + id (answers.react_ask)
REACT_ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,47}")

# type -> (required keys, optional keys). Closed: anything else is rejected.
BLOCK_KEYS = {
    "heading": ({"text"}, set()),
    "text": ({"text"}, {"role", "figure", "caption", "mark"}),
    "list": ({"items"}, set()),
    "figures": ({"items"}, set()),
    "table": ({"columns", "rows"}, set()),
    "quote": ({"text"}, {"source"}),
    "link": ({"text", "url"}, set()),
    "ask": ({"id", "text", "answers"}, {"switch", "heading", "lines", "recap"}),
    "quotes": ({"items"}, set()),
    "bars": ({"items"}, {"title", "unit", "baseline"}),
    "layers": ({"items"}, set()),
    "spark": ({"label", "values"}, {"text", "dir", "tone", "usual", "x_start", "x_end",
              "x_ticks", "band", "mark"}),
    "rows": ({"items"}, {"dated"}),
    "counts": ({"items"}, set()),
    "columns": ({"label", "values"}, {"highlight", "highlight_label", "usual", "x_start",
                                      "notes"}),
    "dots": ({"title", "unit", "points"}, {"sub", "shape", "now", "sets", "note", "end"}),
    "sets": ({"items"}, set()),
    "days": ({"items"}, {"mark"}),
    "panels": ({"items"}, set()),
    "hills": ({"items"}, set()),
}
# Keys a model reply may not carry anywhere (model_writer.check_reply).
MODEL_REFUSED_KEYS = ("recap", "then")
# Blocks a model writer may not emit (model_writer.check_reply).
NOT_MODEL_BLOCKS = ("ask", "quotes", "bars", "spark", "rows", "counts", "columns", "dots", "sets",
                    "days", "panels", "hills")

# The `rows` block: short status lines, each a small-caps label over a sentence,
# with an optional tag at the right. Capped at six so a stack of them still fits
# a phone screen next to a headline.
ROWS_MAX = 6
ROW_LABEL_MAX, ROW_TEXT_MAX, ROW_TAG_MAX = 24, 90, 12
ROW_TONES = ("strong", "quiet")
GOTO_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
ASK_HEADING_MAX, ASK_LINE_MAX, ASK_LINES_MAX = 30, 90, 8
# A row's `accent` is a palette colour name, the same set a channel's accent takes.
ROW_ACCENTS = ("blue", "teal", "green", "olive", "orange", "brown", "purple", "magenta", "grey")

# Limits for the data graphics. Numbers are finite and bounded so the
# renderer's arithmetic can never overflow; text is short so rows never wrap.
DIRS = ("up", "down", "flat")
# What a chart's number means, apart from which way it moved. `dir` draws the
# arrow; `tone` picks the colour. A fall in resting heart rate is `down` and `good`;
# a fall in sleep is `down` and `bad`; a figure with no opinion is `neutral` (the
# default, drawn black), so red is only ever a stated alarm.
CHART_TONES = ("good", "bad", "neutral")
NUM_LIMIT = 1e12
QUOTES_MAX, BARS_MAX = 8, 8
SPARK_MIN, SPARK_MAX = 2, 60
NAME_MAX, VALUE_MAX, CHANGE_TEXT_MAX, CHANGE_LABEL_MAX = 40, 20, 16, 12
BAR_TEXT_MAX, UNIT_MAX, CHART_TITLE_MAX = 16, 12, 80
XLABEL_MAX = 14   # A spark's start and end x labels share one row
XTICKS_MAX = 4    # A spark's optional labelled ticks along the bottom axis
# A layers block: a few strips, each a label, a one-line gist and one paragraph.
LAYERS_MIN, LAYERS_MAX = 2, 4
LAYER_LABEL_MAX, LAYER_GIST_MAX, LAYER_TEXT_MAX = 24, 60, 420
RECAP_MAX = 60    # An ask's standalone one-line question, for the close page's compact row
THEN_MAX = 90     # What an answer sets in motion, one line on the close page
THEN_WHEN = ("today", "tonight", "tomorrow")   # In the order the close page groups them
REACT_ANSWER_IDS = ("more", "less")            # The two answers a reaction row mints (answers.REACT_ANSWERS)
# A text's marks: the role is a margin tag, so it stays short; the figure is one number
# that must not leave a 96px column.
ROLE_MAX, FIGURE_MAX, CAPTION_MAX = 14, 9, 28
TEXT_MARKS = ("key", "doubt")
COUNTS_MAX, COUNT_LABEL_MAX, COUNT_MAX, COUNT_TARGET_MAX, COUNT_STRETCH_MAX = 4, 12, 999, 40, 60
COLUMNS_MIN, COLUMNS_MAX = 2, 26
NOTE_TITLE_MAX, NOTE_TEXT_MAX, HIGHLIGHT_LABEL_MAX = 28, 34, 14
# dots, sets, days: the limits are the contract with the writers that emit them
DOTS_TITLE_MAX, DOTS_SUB_MAX, DOTS_UNIT_MAX, DOTS_NOTE_MAX = 44, 60, 4, 60
DOTS_POINTS_MIN, DOTS_POINTS_MAX, DOTS_NOW_TEXT_MAX = 2, 72, 10
DOTS_SETS_MAX, DOTS_SET_LABEL_MAX, DOTS_SET_TEXT_MAX, DOTS_SET_COUNT_MAX = 4, 6, 28, 8
DOTS_SHAPES = ("round", "square")
SETS_MAX, SETS_LABEL_MAX, SETS_TEXT_MAX = 5, 24, 12
DAYS_MIN, DAYS_MAX, DAY_LABEL_MAX, DAY_MARK_TEXT_MAX = 3, 7, 6, 14
# Pictures (panels and hills). A picture is a PNG inside the card, base64, validated chunk by chunk
# (R31); the caps keep a page light enough for a slow reader and the card inside the writer's size
# limit (channels.MAX_CARD_BYTES leaves room for PICTURES_B64_MAX).
PICTURE_PX_MIN, PICTURE_PX_MAX = 16, 1400
PICTURE_BYTES_MAX = 200 * 1024
PICTURES_TOTAL_MAX = 1024 * 1024        # decoded bytes of every picture in one card
PICTURE_B64_MAX = 4 * -(-PICTURE_BYTES_MAX // 3)   # the longest string worth decoding
PICTURES_B64_MAX = 4 * -(-PICTURES_TOTAL_MAX // 3)
ALT_MAX = 140
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_IEND = b"\x00\x00\x00\x00IEND\xaeB`\x82"
PANELS_MAX, PANEL_FIGURE_MAX, PANEL_CAPTION_MAX = 2, 5, 20
PANEL_LINES_MAX, PANEL_LINE_MAX = 3, 24
PANEL_GROUNDS = ("sky", "sand")
HILLS_MAX, HILL_LABEL_MAX, HILL_FIGURE_MAX, HILL_FIGURE_TEXT_MAX = 3, 12, 5, 8
HILL_POINTS_MIN, HILL_POINTS_MAX = 2, 40
DAY_TEMP_MIN, DAY_TEMP_MAX = -99, 150
DAYS_SKY = ("sunny", "mostly-sunny", "partly-sunny", "cloudy", "rain", "snow", "storms", "fog",
            "ice")


# What a line means, never how it looks: the theme decides the colour. Meaning
# must survive a greyscale display, so a tone only ever accompanies text that
# already says the same thing.
TONES = ("good", "warn", "bad", "info")


BAR_TONES = TONES + ("neutral",)


class CardError(ValueError):
    """The card is not acceptable; the message says which rule it broke."""


@dataclass(frozen=True)
class Tile:
    fact: str
    detail: str | None = None
    tone: str | None = None
    trend: tuple | None = None   # A mini sparkline on the front page
    fyi: bool = False            # Nothing here needs the reader; shown on the In brief page


@dataclass(frozen=True)
class Heading:
    text: str
    type: str = "heading"


@dataclass(frozen=True)
class Text:
    text: str
    role: str | None = None      # What the paragraph is; opens a two-column part
    figure: str | None = None    # One number in the margin under the role
    caption: str | None = None   # What the figure is of
    mark: str | None = None      # "key" or "doubt" (see TEXT_MARKS)
    type: str = "text"


@dataclass(frozen=True)
class ListItem:
    text: str
    url: str | None = None
    tone: str | None = None


@dataclass(frozen=True)
class ListBlock:
    items: tuple
    type: str = "list"


@dataclass(frozen=True)
class Delta:
    """A direction the producer states; the renderer never infers it.
    `tone` is separate from `dir` and defaults to neutral."""
    text: str
    dir: str
    tone: str = "neutral"


@dataclass(frozen=True)
class Figure:
    label: str
    value: str
    context: str | None = None
    tone: str | None = None
    delta: Delta | None = None


@dataclass(frozen=True)
class Figures:
    items: tuple
    type: str = "figures"


@dataclass(frozen=True)
class Table:
    columns: tuple
    rows: tuple
    type: str = "table"


@dataclass(frozen=True)
class Quote:
    text: str
    source: str | None = None
    type: str = "quote"


@dataclass(frozen=True)
class Link:
    text: str
    url: str
    type: str = "link"


@dataclass(frozen=True)
class Then:
    """What an answer sets in motion, and when: a line for the close page."""
    when: str
    text: str


@dataclass(frozen=True)
class Answer:
    id: str
    label: str
    tone: str | None = None
    then: Then | None = None


@dataclass(frozen=True)
class Ask:
    id: str
    text: str
    answers: tuple
    type: str = "ask"
    switch: bool = False
    heading: str | None = None   # a boxed ask: a small heading over its lines and the question
    lines: tuple = ()            # what the question is about, one short line each
    recap: str | None = None   # The question as a standalone line (close page); None: none given


@dataclass(frozen=True)
class Change:
    label: str
    text: str
    dir: str
    tone: str = "neutral"


@dataclass(frozen=True)
class Instrument:
    name: str
    value: str
    changes: tuple = ()
    spark: tuple | None = None
    tone: str = "neutral"   # The colour of the row's sparkline


@dataclass(frozen=True)
class Quotes:
    items: tuple
    type: str = "quotes"


@dataclass(frozen=True)
class BarItem:
    label: str
    value: float
    text: str | None = None
    tone: str | None = None


@dataclass(frozen=True)
class Bars:
    items: tuple
    title: str | None = None
    unit: str | None = None
    baseline: float | None = None
    type: str = "bars"


@dataclass(frozen=True)
class Spark:
    label: str
    values: tuple
    text: str | None = None
    dir: str | None = None
    tone: str = "neutral"
    usual: float | None = None   # A dashed reference line
    x_start: str | None = None   # What the first and last points are, e.g. "12 wk ago", "this wk"
    x_end: str | None = None
    # Plain dicts in the wire shape, so a stored card round-trips through
    # to_json: x_ticks [{"at", "label"}], band {"from", "to", "label"?}, mark {"at", "label"}.
    x_ticks: tuple | None = None
    band: dict | None = None
    mark: dict | None = None
    type: str = "spark"


@dataclass(frozen=True)
class Layer:
    label: str
    gist: str
    text: str


@dataclass(frozen=True)
class Layers:
    items: tuple
    type: str = "layers"


@dataclass(frozen=True)
class RowItem:
    label: str
    text: str
    tag: str | None = None
    tone: str | None = None   # strong | quiet: how loudly the line and its tag are drawn
    goto: str | None = None     # a channel id: the whole row links to that channel's first page
    href: str | None = None     # set by the renderer from `goto`, never read from a card
    accent: str | None = None   # a palette colour name: a bar at the left, as on the front index
    trend: tuple | None = None  # 2 to SPARK_MAX numbers: a small sparkline in place of the tag


@dataclass(frozen=True)
class Rows:
    items: tuple
    type: str = "rows"
    dated: bool = False   # the label is "Day date" and is drawn as a left column, day over date


@dataclass(frozen=True)
class CountItem:
    label: str
    count: int
    target: int
    stretch: int | None = None


@dataclass(frozen=True)
class Counts:
    items: tuple
    type: str = "counts"


@dataclass(frozen=True)
class Note:
    at: float                    # A position along the columns; 0 is the first one's centre
    title: str
    text: str | None = None


@dataclass(frozen=True)
class Columns:
    label: str
    values: tuple
    highlight: int | None = None          # The last n columns take the accent
    highlight_label: str | None = None
    usual: float | None = None
    x_start: str | None = None
    notes: tuple | None = None
    type: str = "columns"


@dataclass(frozen=True)
class DotsPoint:
    date: str                   # YYYY-MM-DD
    value: float


@dataclass(frozen=True)
class DotsNow:
    text: str                   # labels the last point


@dataclass(frozen=True)
class DotsSet:
    label: str
    value: float
    count: int
    text: str
    done: bool = False


@dataclass(frozen=True)
class Dots:
    title: str
    unit: str
    points: tuple
    sub: str | None = None
    shape: str = "round"
    now: DotsNow | None = None
    sets: tuple = ()
    note: str | None = None
    end: str | None = None
    type: str = "dots"


@dataclass(frozen=True)
class SetsItem:
    label: str
    count: int
    text: str


@dataclass(frozen=True)
class Sets:
    items: tuple
    type: str = "sets"


@dataclass(frozen=True)
class Day:
    label: str
    high: int
    sky: str
    low: int | None = None
    chance: int | None = None


@dataclass(frozen=True)
class DayMark:
    value: int
    text: str


@dataclass(frozen=True)
class Days:
    items: tuple
    mark: DayMark | None = None
    type: str = "days"


@dataclass(frozen=True)
class Picture:
    """A validated PNG: the base64 text as given (it is canonical), its size in px and its decoded
    byte count, with the plain-text alt."""
    b64: str
    alt: str
    width: int
    height: int
    size: int


@dataclass(frozen=True)
class Panel:
    picture: Picture
    ground: str
    figure: str | None = None
    caption: str | None = None
    lines: tuple = ()


@dataclass(frozen=True)
class Panels:
    items: tuple
    type: str = "panels"


@dataclass(frozen=True)
class Hill:
    label: str
    points: tuple          # DotsPoint, dates not descending
    goal: float
    figure: str | None = None
    figure_text: str | None = None
    picture: Picture | None = None


@dataclass(frozen=True)
class Hills:
    items: tuple
    type: str = "hills"


@dataclass(frozen=True)
class Screen:
    title: str
    blocks: tuple
    react: str | None = None   # The story key a reaction row is minted for
    # What each reaction sets in motion, {"more": {"when", "text"}, "less": {...}}, plain dicts in
    # the wire shape; None when the producer states nothing (close page).
    react_then: dict | None = None


@dataclass(frozen=True)
class Card:
    channel: str
    generated_at: str
    tile: Tile
    screens: tuple


@dataclass(frozen=True)
class SitOut:
    """A valid card that says the channel has nothing worth the reader's
    time today. Not a Card: it has no tile and no screens."""
    channel: str
    generated_at: str
    reason: str


def _fail(where, why):
    raise CardError(f"{where}: {why}")


def _obj(value, where, required, optional=()):
    if not isinstance(value, dict):
        _fail(where, "must be an object")
    missing = set(required) - set(value)
    if missing:
        _fail(where, f"missing {sorted(missing)}")
    extra = set(value) - set(required) - set(optional)
    if extra:
        _fail(where, f"unknown keys {sorted(extra)}")
    return value


def _str(value, where, *, required=True, multiline=False, limit=None):
    """Plain text. Controls, bidi and zero-width characters reject the card
    (the same set textclean strips elsewhere); a newline is allowed only in
    prose fields."""
    if not isinstance(value, str):
        _fail(where, "must be a string")
    probe = value.replace("\n", "") if multiline else value
    if STRIP_RE.search(probe):
        _fail(where, "contains a control character")
    if required and not value.strip():
        _fail(where, "must not be empty")
    if limit is not None and len(value) > limit:
        _fail(where, f"over {limit} characters")
    return value


def _tone(value, where):
    if value is not None and value not in TONES:
        _fail(where, f"must be one of {', '.join(TONES)}")
    return value


def _chart_tone(value, where):
    """Absent means neutral; anything outside the closed set is rejected."""
    if value is None:
        return "neutral"
    if value not in CHART_TONES:
        _fail(where, f"must be one of {', '.join(CHART_TONES)}")
    return value


def _bar_tone(value, where):
    """A bar's tone is the list tone set (good, warn, bad, info) plus neutral."""
    if value is not None and value not in BAR_TONES:
        _fail(where, f"must be one of {', '.join(BAR_TONES)}")
    return value


def _dir(value, where):
    if value not in DIRS:
        _fail(where, f"must be one of {', '.join(DIRS)}")
    return value


def _num(value, where):
    """A finite JSON number. A bool is not a number; NaN and infinity (which
    Python's json accepts) are rejected."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(where, "must be a number")
    # Compare magnitude first: math.isfinite overflows on a huge JSON integer.
    try:
        ok = abs(value) <= NUM_LIMIT and math.isfinite(value)
    except OverflowError:
        ok = False
    if not ok:
        _fail(where, f"must be finite and within {NUM_LIMIT:g}")
    return value


def _count(value, where, lo, hi):
    items = _list(value, where, nonempty=False)
    if not lo <= len(items) <= hi:
        _fail(where, f"needs {lo} to {hi} entries, has {len(items)}")
    return items


def _delta(raw, where):
    _obj(raw, where, {"text", "dir"}, {"tone"})
    return Delta(_str(raw["text"], f"{where}.text", limit=CHANGE_TEXT_MAX),
                 _dir(raw["dir"], f"{where}.dir"),
                 _chart_tone(raw.get("tone"), f"{where}.tone"))


def _quotes(raw, where):
    out = []
    for i, it in enumerate(_count(raw["items"], f"{where}.items", 1, QUOTES_MAX)):
        w = f"{where}.items[{i}]"
        _obj(it, w, {"name", "value"}, {"changes", "spark", "tone"})
        changes = []
        for j, c in enumerate(_count(it.get("changes", []), f"{w}.changes", 0, 2)):
            cw = f"{w}.changes[{j}]"
            _obj(c, cw, {"label", "text", "dir"}, {"tone"})
            changes.append(Change(
                _str(c["label"], f"{cw}.label", limit=CHANGE_LABEL_MAX),
                _str(c["text"], f"{cw}.text", limit=CHANGE_TEXT_MAX),
                _dir(c["dir"], f"{cw}.dir"),
                _chart_tone(c.get("tone"), f"{cw}.tone")))
        spark = it.get("spark")
        if spark is not None:
            spark = tuple(_num(v, f"{w}.spark[{k}]") for k, v in enumerate(
                _count(spark, f"{w}.spark", SPARK_MIN, SPARK_MAX)))
        out.append(Instrument(_str(it["name"], f"{w}.name", limit=NAME_MAX),
                              _str(it["value"], f"{w}.value", limit=VALUE_MAX),
                              tuple(changes), spark,
                              _chart_tone(it.get("tone"), f"{w}.tone")))
    return Quotes(tuple(out))


def _bars(raw, where):
    out = []
    for i, it in enumerate(_count(raw["items"], f"{where}.items", 1, BARS_MAX)):
        w = f"{where}.items[{i}]"
        _obj(it, w, {"label", "value"}, {"text", "tone"})
        text = it.get("text")
        out.append(BarItem(_str(it["label"], f"{w}.label", limit=NAME_MAX),
                           _num(it["value"], f"{w}.value"),
                           _str(text, f"{w}.text", limit=BAR_TEXT_MAX)
                           if text is not None else None,
                           _bar_tone(it.get("tone"), f"{w}.tone")))
    title, unit, base = raw.get("title"), raw.get("unit"), raw.get("baseline")
    return Bars(tuple(out),
                _str(title, f"{where}.title", limit=CHART_TITLE_MAX) if title is not None else None,
                _str(unit, f"{where}.unit", limit=UNIT_MAX) if unit is not None else None,
                _num(base, f"{where}.baseline") if base is not None else None)


def _rows(raw, where):
    out = []
    for i, it in enumerate(_count(raw["items"], f"{where}.items", 1, ROWS_MAX)):
        w = f"{where}.items[{i}]"
        _obj(it, w, {"label", "text"}, {"tag", "tone", "accent", "trend", "goto"})
        tag, tone, accent, trend = it.get("tag"), it.get("tone"), it.get("accent"), it.get("trend")
        goto = it.get("goto")
        if goto is not None and not (isinstance(goto, str) and GOTO_RE.fullmatch(goto)):
            _fail(f"{w}.goto", f"must match {GOTO_RE.pattern}")
        if tone is not None and tone not in ROW_TONES:
            _fail(f"{w}.tone", f"must be one of {', '.join(ROW_TONES)}")
        if accent is not None and accent not in ROW_ACCENTS:
            _fail(f"{w}.accent", f"must be one of {', '.join(ROW_ACCENTS)}")
        if trend is not None:
            trend = tuple(_num(v, f"{w}.trend[{k}]") for k, v in
                          enumerate(_count(trend, f"{w}.trend", SPARK_MIN, SPARK_MAX)))
        out.append(RowItem(_str(it["label"], f"{w}.label", limit=ROW_LABEL_MAX),
                           _str(it["text"], f"{w}.text", limit=ROW_TEXT_MAX),
                           _str(tag, f"{w}.tag", limit=ROW_TAG_MAX) if tag is not None else None,
                           tone, goto, None, accent, trend))
    dated = raw.get("dated", False)
    if not isinstance(dated, bool):
        _fail(f"{where}.dated", "must be true or false")
    return Rows(tuple(out), dated=dated)


def _spark_marks(raw, where, n):
    """The optional x_ticks, band and mark of a spark, as plain dicts in the
    wire shape. Positions are indices into `values` (a mark's may be fractional);
    labels share the x-label limit."""
    ticks = band = mark = None
    if raw.get("x_ticks") is not None:
        out = []
        for k, t in enumerate(_count(raw["x_ticks"], f"{where}.x_ticks", 1, XTICKS_MAX)):
            w = f"{where}.x_ticks[{k}]"
            _obj(t, w, {"at", "label"})
            at = t["at"]
            if isinstance(at, bool) or not isinstance(at, int) or not 0 <= at < n:
                _fail(f"{w}.at", f"must be an integer index from 0 to {n - 1}")
            out.append({"at": at, "label": _str(t["label"], f"{w}.label", limit=XLABEL_MAX)})
        ticks = tuple(out)
    if raw.get("band") is not None:
        w = f"{where}.band"
        _obj(raw["band"], w, {"from", "to"}, {"label"})
        b = raw["band"]
        for key in ("from", "to"):
            v = b[key]
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v < n:
                _fail(f"{w}.{key}", f"must be an integer index from 0 to {n - 1}")
        if b["from"] >= b["to"]:
            _fail(w, "from must be less than to")
        band = {"from": b["from"], "to": b["to"]}
        if b.get("label") is not None:
            band["label"] = _str(b["label"], f"{w}.label", limit=XLABEL_MAX)
    if raw.get("mark") is not None:
        w = f"{where}.mark"
        _obj(raw["mark"], w, {"at", "label"})
        m = raw["mark"]
        at = _num(m["at"], f"{w}.at")
        if not 0 <= at <= n - 1:
            _fail(f"{w}.at", f"must be from 0 to {n - 1}")
        mark = {"at": at, "label": _str(m["label"], f"{w}.label", limit=XLABEL_MAX)}
    return ticks, band, mark


def _spark(raw, where):
    text, d, usual = raw.get("text"), raw.get("dir"), raw.get("usual")
    xs, xe = raw.get("x_start"), raw.get("x_end")
    vals = tuple(_num(v, f"{where}.values[{k}]") for k, v in enumerate(
        _count(raw["values"], f"{where}.values", SPARK_MIN, SPARK_MAX)))
    ticks, band, mark = _spark_marks(raw, where, len(vals))
    return Spark(_str(raw["label"], f"{where}.label", limit=NAME_MAX), vals,
                 _str(text, f"{where}.text", limit=VALUE_MAX) if text is not None else None,
                 _dir(d, f"{where}.dir") if d is not None else None,
                 _chart_tone(raw.get("tone"), f"{where}.tone"),
                 _num(usual, f"{where}.usual") if usual is not None else None,
                 _str(xs, f"{where}.x_start", limit=XLABEL_MAX) if xs is not None else None,
                 _str(xe, f"{where}.x_end", limit=XLABEL_MAX) if xe is not None else None,
                 ticks, band, mark)


def _layers(raw, where):
    out = []
    for i, it in enumerate(_count(raw["items"], f"{where}.items", LAYERS_MIN, LAYERS_MAX)):
        w = f"{where}.items[{i}]"
        _obj(it, w, {"label", "gist", "text"})
        out.append(Layer(_str(it["label"], f"{w}.label", limit=LAYER_LABEL_MAX),
                         _str(it["gist"], f"{w}.gist", limit=LAYER_GIST_MAX),
                         _str(it["text"], f"{w}.text", limit=LAYER_TEXT_MAX)))
    return Layers(tuple(out))


def _int(value, where, lo, hi):
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        _fail(where, f"must be an integer from {lo} to {hi}")
    return value


def _counts(raw, where):
    out = []
    for i, it in enumerate(_count(raw["items"], f"{where}.items", 1, COUNTS_MAX)):
        w = f"{where}.items[{i}]"
        _obj(it, w, {"label", "count", "target"}, {"stretch"})
        target = _int(it["target"], f"{w}.target", 1, COUNT_TARGET_MAX)
        stretch = it.get("stretch")
        if stretch is not None:
            _int(stretch, f"{w}.stretch", target + 1, COUNT_STRETCH_MAX)
        out.append(CountItem(_str(it["label"], f"{w}.label", limit=COUNT_LABEL_MAX),
                             _int(it["count"], f"{w}.count", 0, COUNT_MAX), target, stretch))
    return Counts(tuple(out))


def _columns(raw, where):
    vals = tuple(_num(v, f"{where}.values[{k}]") for k, v in enumerate(
        _count(raw["values"], f"{where}.values", COLUMNS_MIN, COLUMNS_MAX)))
    if min(vals) < 0:
        _fail(f"{where}.values", "must not be negative")
    n = len(vals)
    hl, hl_label = raw.get("highlight"), raw.get("highlight_label")
    if hl is not None:
        _int(hl, f"{where}.highlight", 1, n)
    if hl_label is not None:
        if hl is None:
            _fail(f"{where}.highlight_label", "needs a highlight")
        _str(hl_label, f"{where}.highlight_label", limit=HIGHLIGHT_LABEL_MAX)
    usual, xs, raw_notes = raw.get("usual"), raw.get("x_start"), raw.get("notes")
    if usual is not None and _num(usual, f"{where}.usual") < 0:
        _fail(f"{where}.usual", "must not be negative")
    notes = None
    if raw_notes is not None:
        out = []
        for k, nt in enumerate(_count(raw_notes, f"{where}.notes", 1, 2)):
            w = f"{where}.notes[{k}]"
            _obj(nt, w, {"at", "title"}, {"text"})
            at = _num(nt["at"], f"{w}.at")
            if at < 0:
                _fail(f"{w}.at", "must not be before the first column")
            text = nt.get("text")
            out.append(Note(at, _str(nt["title"], f"{w}.title", limit=NOTE_TITLE_MAX),
                            _str(text, f"{w}.text", limit=NOTE_TEXT_MAX)
                            if text is not None else None))
        if len(out) == 2 and (out[0].at > n - 1) == (out[1].at > n - 1):
            _fail(f"{where}.notes", "at most one note inside the chart and one ahead of it")
        notes = tuple(out)
    return Columns(_str(raw["label"], f"{where}.label", limit=NAME_MAX), vals, hl, hl_label,
                   _num(usual, f"{where}.usual") if usual is not None else None,
                   _str(xs, f"{where}.x_start", limit=XLABEL_MAX) if xs is not None else None,
                   notes)


DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _date(value, where):
    """A calendar date, strictly YYYY-MM-DD (no other ISO form), as a date."""
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        _fail(where, "must be a date as YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError:
        _fail(where, "must be a real date")


def _dots(raw, where):
    points, prev = [], None
    for i, it in enumerate(_count(raw["points"], f"{where}.points", DOTS_POINTS_MIN, DOTS_POINTS_MAX)):
        w = f"{where}.points[{i}]"
        _obj(it, w, {"date", "value"})
        d = _date(it["date"], f"{w}.date")
        if prev is not None and d < prev:
            _fail(f"{w}.date", "must not be before the point above it")
        prev = d
        value = _num(it["value"], f"{w}.value")
        if value < 0:
            _fail(f"{w}.value", "must not be negative")
        points.append(DotsPoint(it["date"], value))
    end = raw.get("end")
    if end is not None and _date(end, f"{where}.end") < prev:
        _fail(f"{where}.end", "must not be before the last point")
    sets = []
    for i, it in enumerate(_count(raw.get("sets", []), f"{where}.sets", 0, DOTS_SETS_MAX)):
        w = f"{where}.sets[{i}]"
        _obj(it, w, {"label", "value", "count", "text"}, {"done"})
        done = it.get("done", False)
        if not isinstance(done, bool):
            _fail(f"{w}.done", "must be true or false")
        sets.append(DotsSet(_str(it["label"], f"{w}.label", required=False, limit=DOTS_SET_LABEL_MAX),
                            _num(it["value"], f"{w}.value"),
                            _int(it["count"], f"{w}.count", 1, DOTS_SET_COUNT_MAX),
                            _str(it["text"], f"{w}.text", limit=DOTS_SET_TEXT_MAX), done))
    now = None
    if raw.get("now") is not None:
        w = f"{where}.now"
        _obj(raw["now"], w, {"text"})
        if sets:
            _fail(w, "cannot be used together with sets")
        now = DotsNow(_str(raw["now"]["text"], f"{w}.text", limit=DOTS_NOW_TEXT_MAX))
    shape = raw.get("shape", "round")
    if shape not in DOTS_SHAPES:
        _fail(f"{where}.shape", f"must be one of {', '.join(DOTS_SHAPES)}")
    sub, note = raw.get("sub"), raw.get("note")
    return Dots(_str(raw["title"], f"{where}.title", limit=DOTS_TITLE_MAX),
                _str(raw["unit"], f"{where}.unit", limit=DOTS_UNIT_MAX), tuple(points),
                _str(sub, f"{where}.sub", limit=DOTS_SUB_MAX) if sub is not None else None,
                shape, now, tuple(sets),
                _str(note, f"{where}.note", limit=DOTS_NOTE_MAX) if note is not None else None,
                end)


def _sets(raw, where):
    out = []
    for i, it in enumerate(_count(raw["items"], f"{where}.items", 1, SETS_MAX)):
        w = f"{where}.items[{i}]"
        _obj(it, w, {"label", "count", "text"})
        out.append(SetsItem(_str(it["label"], f"{w}.label", limit=SETS_LABEL_MAX),
                            _int(it["count"], f"{w}.count", 1, DOTS_SET_COUNT_MAX),
                            _str(it["text"], f"{w}.text", limit=SETS_TEXT_MAX)))
    return Sets(tuple(out))


def _days(raw, where):
    out = []
    for i, it in enumerate(_count(raw["items"], f"{where}.items", DAYS_MIN, DAYS_MAX)):
        w = f"{where}.items[{i}]"
        _obj(it, w, {"label", "high", "sky"}, {"low", "chance"})
        high = _int(it["high"], f"{w}.high", DAY_TEMP_MIN, DAY_TEMP_MAX)
        low, chance = it.get("low"), it.get("chance")
        if low is not None:
            _int(low, f"{w}.low", DAY_TEMP_MIN, DAY_TEMP_MAX)
            if low > high:
                _fail(f"{w}.low", "must not be above the high")
        if chance is not None:
            _int(chance, f"{w}.chance", 0, 100)
        if it["sky"] not in DAYS_SKY:
            _fail(f"{w}.sky", f"must be one of {', '.join(DAYS_SKY)}")
        out.append(Day(_str(it["label"], f"{w}.label", limit=DAY_LABEL_MAX), high, it["sky"],
                       low, chance))
    mark = None
    if raw.get("mark") is not None:
        w = f"{where}.mark"
        _obj(raw["mark"], w, {"value", "text"})
        mark = DayMark(_int(raw["mark"]["value"], f"{w}.value", DAY_TEMP_MIN, DAY_TEMP_MAX),
                       _str(raw["mark"]["text"], f"{w}.text", limit=DAY_MARK_TEXT_MAX))
    return Days(tuple(out), mark)


def _picture(raw_b64, raw_alt, where) -> Picture:
    """A PNG given as base64 text and its alt. Strict: canonical base64, the PNG signature, a first
    chunk that is a whole IHDR, a width and height inside the limits, every chunk's length and CRC
    walked up to IEND, at least one IDAT, nothing after IEND, and a size within the cap. The image
    data is not decoded. Nothing is trimmed, fetched or re-encoded."""
    if not isinstance(raw_b64, str):
        _fail(f"{where}.picture", "must be a base64 string")
    if len(raw_b64) > PICTURE_B64_MAX:
        _fail(f"{where}.picture", f"over {PICTURE_BYTES_MAX // 1024} KB")
    try:
        data = base64.b64decode(raw_b64, validate=True)
    except (binascii.Error, ValueError):
        _fail(f"{where}.picture", "is not base64")
    if base64.b64encode(data).decode("ascii") != raw_b64:
        _fail(f"{where}.picture", "is not canonical base64")
    if len(data) > PICTURE_BYTES_MAX:
        _fail(f"{where}.picture", f"over {PICTURE_BYTES_MAX // 1024} KB")
    if len(data) < 33 + len(PNG_IEND) or not data.startswith(PNG_SIGNATURE):
        _fail(f"{where}.picture", "is not a PNG")
    length, kind = struct.unpack(">I4s", data[8:16])
    if length != 13 or kind != b"IHDR" or zlib.crc32(data[12:29]) != struct.unpack(">I", data[29:33])[0]:
        _fail(f"{where}.picture", "has no valid PNG header")
    pos, idat = 8, False
    while True:                       # every chunk: length, type, data, CRC, up to IEND and no further
        if pos + 12 > len(data):
            _fail(f"{where}.picture", "is a truncated PNG")
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        end = pos + 12 + n
        if end > len(data) or zlib.crc32(data[pos + 4:pos + 8 + n]) != struct.unpack(">I", data[end - 4:end])[0]:
            _fail(f"{where}.picture", "has a damaged PNG chunk")
        idat = idat or kind == b"IDAT"
        pos = end
        if kind == b"IEND":
            break
    if pos != len(data):
        _fail(f"{where}.picture", "has data after the PNG's end")
    if not idat:
        _fail(f"{where}.picture", "has no image data")
    width, height = struct.unpack(">II", data[16:24])
    if not (PICTURE_PX_MIN <= width <= PICTURE_PX_MAX and PICTURE_PX_MIN <= height <= PICTURE_PX_MAX):
        _fail(f"{where}.picture",
              f"must be {PICTURE_PX_MIN} to {PICTURE_PX_MAX} px each way, is {width} x {height}")
    return Picture(raw_b64, _str(raw_alt, f"{where}.alt", limit=ALT_MAX), width, height, len(data))


def _panels(raw, where):
    out = []
    for i, it in enumerate(_count(raw["items"], f"{where}.items", 1, PANELS_MAX)):
        w = f"{where}.items[{i}]"
        _obj(it, w, {"picture", "alt", "ground"}, {"figure", "caption", "lines"})
        if it["ground"] not in PANEL_GROUNDS:
            _fail(f"{w}.ground", f"must be one of {', '.join(PANEL_GROUNDS)}")
        figure, caption = it.get("figure"), it.get("caption")
        lines = _count(it.get("lines", []), f"{w}.lines", 0, PANEL_LINES_MAX)
        out.append(Panel(
            _picture(it["picture"], it["alt"], w), it["ground"],
            _str(figure, f"{w}.figure", limit=PANEL_FIGURE_MAX) if figure is not None else None,
            _str(caption, f"{w}.caption", limit=PANEL_CAPTION_MAX) if caption is not None else None,
            tuple(_str(x, f"{w}.lines[{k}]", limit=PANEL_LINE_MAX) for k, x in enumerate(lines))))
    return Panels(tuple(out))


def _hills(raw, where):
    out = []
    for i, it in enumerate(_count(raw["items"], f"{where}.items", 1, HILLS_MAX)):
        w = f"{where}.items[{i}]"
        _obj(it, w, {"label", "points", "goal"}, {"figure", "figure_text", "picture", "alt"})
        points, first, prev = [], None, None
        for k, pt in enumerate(_count(it["points"], f"{w}.points", HILL_POINTS_MIN, HILL_POINTS_MAX)):
            pw = f"{w}.points[{k}]"
            _obj(pt, pw, {"date", "value"})
            d = _date(pt["date"], f"{pw}.date")
            if prev is not None and d < prev:
                _fail(f"{pw}.date", "must not be before the point above it")
            first, prev = first or d, d
            points.append(DotsPoint(pt["date"], _num(pt["value"], f"{pw}.value")))
        if prev <= first:
            _fail(f"{w}.points", "the last date must be after the first")
        figure, text = it.get("figure"), it.get("figure_text")
        if text is not None and figure is None:
            _fail(f"{w}.figure_text", "needs a figure")
        pic = None
        if "picture" in it:
            if "alt" not in it:
                _fail(f"{w}.alt", "is required with a picture")
            pic = _picture(it["picture"], it["alt"], w)
        elif "alt" in it:
            _fail(f"{w}.alt", "needs a picture")
        out.append(Hill(_str(it["label"], f"{w}.label", limit=HILL_LABEL_MAX), tuple(points),
                        _num(it["goal"], f"{w}.goal"),
                        _str(figure, f"{w}.figure", limit=HILL_FIGURE_MAX) if figure is not None else None,
                        _str(text, f"{w}.figure_text", limit=HILL_FIGURE_TEXT_MAX)
                        if text is not None else None, pic))
    return Hills(tuple(out))


def _text(raw, where):
    """A paragraph and its optional marks: a role opens a part; a figure, a caption or a
    mark needs one; a caption needs a figure; a figure is for a part, not a mark."""
    role, figure, caption, mark = (raw.get(k) for k in ("role", "figure", "caption", "mark"))
    s = _str(raw["text"], f"{where}.text", multiline=True)
    if role is None:
        for k, v in (("figure", figure), ("caption", caption), ("mark", mark)):
            if v is not None:
                _fail(f"{where}.{k}", "needs a role")
        return Text(s)
    _str(role, f"{where}.role", limit=ROLE_MAX)
    if figure is not None:
        _str(figure, f"{where}.figure", limit=FIGURE_MAX)
    if caption is not None:
        if figure is None:
            _fail(f"{where}.caption", "needs a figure")
        _str(caption, f"{where}.caption", limit=CAPTION_MAX)
    if mark is not None:
        if mark not in TEXT_MARKS:
            _fail(f"{where}.mark", f"must be one of {', '.join(TEXT_MARKS)}")
        if figure is not None:
            _fail(f"{where}.figure", "not allowed with a mark")
    return Text(s, role, figure, caption, mark)


def _url(value, where):
    _str(value, where, limit=2000)
    if not URL_RE.fullmatch(value):
        _fail(where, "url must start with http:// or https://")
    return value


def _list(value, where, *, nonempty=True):
    if not isinstance(value, list):
        _fail(where, "must be an array")
    if nonempty and not value:
        _fail(where, "must not be empty")
    return value


def _block(raw, where):
    if not isinstance(raw, dict):
        _fail(where, "must be an object")
    kind = raw.get("type")
    if kind not in BLOCK_KEYS:
        _fail(where, f"unknown block type {kind!r}")
    required, optional = BLOCK_KEYS[kind]
    _obj(raw, where, required | {"type"}, optional)

    if kind == "text":
        return _text(raw, where)
    if kind == "heading":
        return Heading(_str(raw["text"], f"{where}.text"))
    if kind == "quote":
        src = raw.get("source")
        if src is not None:
            src = _str(src, f"{where}.source")
        return Quote(_str(raw["text"], f"{where}.text", multiline=True), src)
    if kind == "link":
        return Link(_str(raw["text"], f"{where}.text"), _url(raw["url"], f"{where}.url"))
    if kind == "ask":
        return _ask(raw, where)
    if kind == "quotes":
        return _quotes(raw, where)
    if kind == "bars":
        return _bars(raw, where)
    if kind == "spark":
        return _spark(raw, where)
    if kind == "layers":
        return _layers(raw, where)
    if kind == "rows":
        return _rows(raw, where)
    if kind == "counts":
        return _counts(raw, where)
    if kind == "columns":
        return _columns(raw, where)
    if kind == "dots":
        return _dots(raw, where)
    if kind == "sets":
        return _sets(raw, where)
    if kind == "days":
        return _days(raw, where)
    if kind == "panels":
        return _panels(raw, where)
    if kind == "hills":
        return _hills(raw, where)
    if kind == "list":
        items = []
        for i, it in enumerate(_list(raw["items"], f"{where}.items")):
            w = f"{where}.items[{i}]"
            if isinstance(it, str):
                items.append(ListItem(_str(it, w)))
                continue
            _obj(it, w, {"text"}, {"url", "tone"})
            url = it.get("url")
            items.append(ListItem(_str(it["text"], f"{w}.text"),
                                  _url(url, f"{w}.url") if url is not None else None,
                                  _tone(it.get("tone"), f"{w}.tone")))
        return ListBlock(tuple(items))
    if kind == "figures":
        figs = []
        for i, it in enumerate(_list(raw["items"], f"{where}.items")):
            w = f"{where}.items[{i}]"
            _obj(it, w, {"label", "value"}, {"context", "tone", "delta"})
            ctx = it.get("context")
            delta = it.get("delta")
            figs.append(Figure(_str(it["label"], f"{w}.label"),
                               _str(it["value"], f"{w}.value"),
                               _str(ctx, f"{w}.context") if ctx is not None else None,
                               _tone(it.get("tone"), f"{w}.tone"),
                               _delta(delta, f"{w}.delta") if delta is not None else None))
        return Figures(tuple(figs))
    # table
    cols = [_str(c, f"{where}.columns[{i}]")
            for i, c in enumerate(_list(raw["columns"], f"{where}.columns"))]
    rows = []
    for i, row in enumerate(_list(raw["rows"], f"{where}.rows", nonempty=False)):
        w = f"{where}.rows[{i}]"
        if len(_list(row, w, nonempty=False)) != len(cols):
            _fail(w, f"needs {len(cols)} cells")
        rows.append(tuple(_str(c, f"{w}[{j}]", required=False) for j, c in enumerate(row)))
    return Table(tuple(cols), tuple(rows))


def _then(raw, where) -> Then:
    """`{"when": today|tonight|tomorrow, "text": ...}`: one line, no newline."""
    _obj(raw, where, {"when", "text"})
    if raw["when"] not in THEN_WHEN:
        _fail(f"{where}.when", f"must be one of {', '.join(THEN_WHEN)}")
    return Then(raw["when"], _str(raw["text"], f"{where}.text", limit=THEN_MAX))


def _ask(raw, where) -> Ask:
    """Ids are matched with fullmatch (a `$` would admit a trailing
    newline); the answer id grammar is the one inline buttons use."""
    aid = _str(raw["id"], f"{where}.id", limit=64)
    if not ASK_ID_RE.fullmatch(aid):
        _fail(f"{where}.id", f"must match {ASK_ID_RE.pattern}")
    text = _str(raw["text"], f"{where}.text", limit=ASK_TEXT_MAX)
    raw_answers = _list(raw["answers"], f"{where}.answers")
    if len(raw_answers) > actions.MAX_ACTIONS:
        _fail(f"{where}.answers", f"{len(raw_answers)} answers, limit {actions.MAX_ACTIONS}")
    out = []
    for i, a in enumerate(raw_answers):
        w = f"{where}.answers[{i}]"
        _obj(a, w, {"id", "label"}, {"tone", "then"})
        if not isinstance(a["id"], str) or not actions.ACTION_ID_RE.fullmatch(a["id"]):
            _fail(f"{w}.id", f"must match {actions.ACTION_ID_RE.pattern}")
        if any(a["id"] == o.id for o in out):
            _fail(f"{w}.id", f"duplicate answer id {a['id']!r}")
        out.append(Answer(a["id"],
                          _str(a["label"], f"{w}.label", limit=actions.LABEL_MAX),
                          _tone(a.get("tone"), f"{w}.tone"),
                          _then(a["then"], f"{w}.then") if "then" in a else None))
    switch = raw.get("switch", False)
    if not isinstance(switch, bool):   # A real JSON bool; 0, 1, "true" and null are not
        _fail(f"{where}.switch", "must be true or false")
    heading, lines = raw.get("heading"), raw.get("lines")
    if heading is not None:
        heading = _str(heading, f"{where}.heading", limit=ASK_HEADING_MAX)
    if lines is not None and lines != []:   # [] is how a stored ask with no lines reads back
        lines = tuple(_str(x, f"{where}.lines[{k}]", limit=ASK_LINE_MAX)
                      for k, x in enumerate(_count(lines, f"{where}.lines", 1, ASK_LINES_MAX)))
    recap = _str(raw["recap"], f"{where}.recap", limit=RECAP_MAX) if "recap" in raw else None
    return Ask(aid, text, tuple(out), switch=switch, heading=heading, lines=lines or (),
               recap=recap)


def _react(raw, where) -> tuple:
    """A screen's `react` block, `{"id": ..., "then": {"more": ..., "less": ...}}` (`then`
    optional, each key optional); returns (id, then as plain dicts or None)."""
    _obj(raw, where, {"id"}, {"then"})
    rid = _str(raw["id"], f"{where}.id", limit=48)
    if not REACT_ID_RE.fullmatch(rid):
        _fail(f"{where}.id", f"must match {REACT_ID_RE.pattern}")
    then = None
    if "then" in raw:
        t = _obj(raw["then"], f"{where}.then", set(), REACT_ANSWER_IDS)
        if not t:
            _fail(f"{where}.then", "must name more, less or both")
        then = {}
        for k in REACT_ANSWER_IDS:
            if k in t:
                v = _then(t[k], f"{where}.then.{k}")
                then[k] = {"when": v.when, "text": v.text}
    return rid, then


def external_ask(raw, where="asks[0]") -> Ask:
    """An ask from outside any card, as `{"ask_id", "question", "answers"}`.
    It goes through the same rules as a card's ask (`_ask`): ask id and answer id
    grammars, the question and label length caps, 1..MAX_ACTIONS distinct
    answers. Raises CardError."""
    _obj(raw, where, {"ask_id", "question", "answers"})
    ask = _ask({"id": raw["ask_id"], "text": raw["question"], "answers": raw["answers"]}, where)
    if any(a.then for a in ask.answers):     # recap and then belong to a card's deterministic writer
        _fail(f"{where}.answers", "then is for a card's ask")
    return ask


def _size(block) -> int:
    """Characters a block puts on the screen, for the per-screen budget."""
    if isinstance(block, Text):
        return len(block.text) + len(block.role or "") + len(block.figure or "") \
            + len(block.caption or "")
    if isinstance(block, (Heading, Link)):
        return len(block.text)
    if isinstance(block, Quote):
        return len(block.text) + len(block.source or "")
    if isinstance(block, ListBlock):
        return sum(len(i.text) for i in block.items)
    if isinstance(block, Ask):
        return (len(block.text) + sum(len(a.label) for a in block.answers)
                + len(block.heading or "") + sum(len(x) for x in block.lines))
    if isinstance(block, Figures):
        return sum(len(i.label) + len(i.value) + len(i.context or "")
                   + (len(i.delta.text) if i.delta else 0) for i in block.items)
    if isinstance(block, Rows):
        return sum(len(i.label) + len(i.text) + len(i.tag or "") for i in block.items)
    if isinstance(block, Quotes):
        return sum(len(i.name) + len(i.value) + sum(len(c.text) + len(c.label) for c in i.changes)
                   for i in block.items)
    if isinstance(block, Bars):
        return (len(block.title or "") + len(block.unit or "")
                + sum(len(i.label) + len(i.text or "") for i in block.items))
    if isinstance(block, Layers):
        return sum(len(i.label) + len(i.gist) + len(i.text) for i in block.items)
    if isinstance(block, Spark):
        return (len(block.label) + len(block.text or "")
                + len(block.x_start or "") + len(block.x_end or "")
                + sum(len(t["label"]) for t in block.x_ticks or ())
                + len((block.band or {}).get("label", "")) + len((block.mark or {}).get("label", "")))
    if isinstance(block, Counts):
        return sum(len(i.label) for i in block.items)
    if isinstance(block, Columns):
        return (len(block.label) + len(block.highlight_label or "") + len(block.x_start or "")
                + sum(len(n.title) + len(n.text or "") for n in block.notes or ()))
    if isinstance(block, Dots):
        return (len(block.title) + len(block.sub or "") + len(block.unit) + len(block.note or "")
                + (len(block.now.text) if block.now else 0)
                + sum(len(s.label) + len(s.text) for s in block.sets))
    if isinstance(block, Sets):
        return sum(len(i.label) + len(i.text) for i in block.items)
    if isinstance(block, Days):
        return sum(len(i.label) for i in block.items) + (len(block.mark.text) if block.mark else 0)
    if isinstance(block, Panels):
        return sum(len(i.picture.alt) + len(i.figure or "") + len(i.caption or "")
                   + sum(len(x) for x in i.lines) for i in block.items)
    if isinstance(block, Hills):
        return sum(len(i.label) + len(i.figure or "") + len(i.figure_text or "")
                   + (len(i.picture.alt) if i.picture else 0) for i in block.items)
    return (sum(len(c) for c in block.columns)
            + sum(len(c) for r in block.rows for c in r))


def pictures(block) -> tuple:
    """The pictures a block carries."""
    if isinstance(block, Panels):
        return tuple(i.picture for i in block.items)
    if isinstance(block, Hills):
        return tuple(i.picture for i in block.items if i.picture)
    return ()


def stamp_time(stamp: str) -> datetime:
    """A validated `generated_at` as an aware datetime; a naive one is UTC."""
    t = datetime.fromisoformat(stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _header(obj, channel_id) -> str:
    """The channel id and timestamp checks every card shares, sit-out or not."""
    if obj["channel"] != channel_id:
        _fail("card.channel", f"is {obj['channel']!r}, expected {channel_id!r}")
    stamp = _str(obj["generated_at"], "card.generated_at", limit=64)
    try:
        datetime.fromisoformat(stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp)
    except ValueError:
        _fail("card.generated_at", "not an ISO 8601 timestamp")
    return stamp


def validate(obj, *, channel_id, max_screens, max_blocks_per_screen=12,
             max_chars_per_screen=1400) -> "Card | SitOut":
    if isinstance(obj, dict) and "sit_out" in obj:   # Closed, no tile or screens
        _obj(obj, "card", {"channel", "generated_at", "sit_out"})
        stamp = _header(obj, channel_id)
        return SitOut(channel_id, stamp,
                      _str(obj["sit_out"], "card.sit_out", limit=TILE_LINE_MAX))
    _obj(obj, "card", {"channel", "generated_at", "tile", "screens"})
    stamp = _header(obj, channel_id)

    t = _obj(obj["tile"], "card.tile", {"fact"}, {"detail", "tone", "trend", "fyi"})
    detail, trend = t.get("detail"), t.get("trend")
    fyi = t.get("fyi", False)
    if not isinstance(fyi, bool):   # A real JSON bool; 0, 1, "true" and null are not
        _fail("card.tile.fyi", "must be true or false")
    tile = Tile(_str(t["fact"], "card.tile.fact", limit=TILE_LINE_MAX),
                _str(detail, "card.tile.detail", limit=TILE_LINE_MAX)
                if detail is not None else None,
                _tone(t.get("tone"), "card.tile.tone"),
                tuple(_num(v, f"card.tile.trend[{k}]") for k, v in enumerate(
                    _count(trend, "card.tile.trend", SPARK_MIN, SPARK_MAX)))
                if trend is not None else None,
                fyi)

    raw_screens = _list(obj["screens"], "card.screens")
    if len(raw_screens) > max_screens:
        _fail("card.screens", f"{len(raw_screens)} screens, limit {max_screens}")
    screens = []
    for i, rs in enumerate(raw_screens):
        w = f"card.screens[{i}]"
        _obj(rs, w, {"title", "blocks"}, {"react"})
        title = _str(rs["title"], f"{w}.title", limit=TITLE_MAX)
        raw_blocks = _list(rs["blocks"], f"{w}.blocks")
        if len(raw_blocks) > max_blocks_per_screen:
            _fail(f"{w}.blocks", f"{len(raw_blocks)} blocks, limit {max_blocks_per_screen}")
        blocks = tuple(_block(b, f"{w}.blocks[{j}]") for j, b in enumerate(raw_blocks))
        if sum(isinstance(b, Layers) for b in blocks) > 1:
            _fail(w, "more than one layers block (one per screen)")
        chars = len(title) + sum(_size(b) for b in blocks)
        if chars > max_chars_per_screen:
            _fail(w, f"{chars} characters, limit {max_chars_per_screen}")
        react, react_then = _react(rs["react"], f"{w}.react") if "react" in rs else (None, None)
        if react and any(isinstance(b, Ask) for b in blocks):
            _fail(w, "react and an ask on one screen (one question per screen)")
        screens.append(Screen(title, blocks, react, react_then))
    if sum(p.size for sc in screens for b in sc.blocks for p in pictures(b)) > PICTURES_TOTAL_MAX:
        _fail("card", f"pictures total over {PICTURES_TOTAL_MAX // 1024} KB")
    seen, reacts = set(), set()
    for sc in screens:
        for b in sc.blocks:
            if isinstance(b, Ask):
                if b.id in seen:
                    _fail("card", f"duplicate ask id {b.id!r}")
                seen.add(b.id)
        if sc.react:
            if sc.react in reacts:
                _fail("card", f"duplicate react id {sc.react!r}")
            reacts.add(sc.react)
    for b_id in seen:   # The minted ask is "react:<id>"; a card's own ask may not take it
        if b_id.startswith(REACT_PREFIX) and b_id[len(REACT_PREFIX):] in reacts:
            _fail("card", f"ask id {b_id!r} collides with a react id")
    return Card(channel_id, stamp, tile, tuple(screens))


def check_return(card) -> None:
    """The extra shape of a return channel's card (channel key `return: true`),
    which the renderer lays out as two fixed pages. Raises CardError.

    Screen 1 is the panel on Home: its title is the headline, its blocks one optional
    `text` (the line under the headline) and then one `rows`. Screen 2, when there is
    one, is the catch-up page and is any blocks. No more than two screens, and no
    screen carries `react`."""
    if len(card.screens) > 2:
        _fail("card.screens", f"a return card has at most 2 screens, has {len(card.screens)}")
    kinds = [type(b) for b in card.screens[0].blocks]
    if kinds not in ([Rows], [Text, Rows]):
        _fail("card.screens[0]", "a return card's first screen is an optional text, then rows")
    for i, sc in enumerate(card.screens):
        if sc.react:
            _fail(f"card.screens[{i}]", "a return card's screens carry no react")


def loads(text, **kw) -> "Card | SitOut":
    try:
        obj = json.loads(text)
    except (ValueError, TypeError) as e:
        raise CardError(f"card is not valid JSON: {e}") from e
    return validate(obj, **kw)


def _clean(v):
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items() if x is not None}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    return v


def to_json(card: "Card | SitOut") -> str:
    if isinstance(card, SitOut):   # The stored form is the wire form
        card = {"channel": card.channel, "generated_at": card.generated_at,
                "sit_out": card.reason}
    else:
        card = asdict(card)
        if not card["tile"]["fyi"]:   # Stored only when set, so older cards round-trip unchanged
            del card["tile"]["fyi"]
        for sc in card["screens"]:    # The wire form is {"id": ...}, stored only when set
            for b in sc["blocks"]:    # `switch` likewise: older cards round-trip unchanged
                if b.get("type") == "ask" and not b.get("switch"):
                    b.pop("switch", None)
            then = sc.pop("react_then", None)
            if sc["react"]:
                sc["react"] = {"id": sc["react"], **({"then": then} if then else {})}
            for b in sc["blocks"]:    # an ask's heading and lines are stored only when set
                if b.get("type") == "ask":
                    for k in ("heading", "lines"):
                        if not b.get(k):
                            b.pop(k, None)
                if b.get("type") in ("panels", "hills"):
                    for it in b["items"]:    # a picture is {"picture": <base64>, "alt": <text>}
                        pic = it.pop("picture", None)
                        if pic:
                            it["picture"], it["alt"] = pic["b64"], pic["alt"]
                        if not it.get("lines"):
                            it.pop("lines", None)
    return json.dumps(_clean(card), indent=2, sort_keys=True, ensure_ascii=False) + "\n"

"""A check that reports several independent findings at once.

`shell` makes the first line of stdout the one item a check can report.
That is right for a disk check and wrong for a list: five new job postings or
three finished builds are five or three findings, each of which the reader may
want to act on separately (each gets a button). Folding them into one
headline makes them one item, one button, and one identity that changes
whenever any member of the set does.

The exit-code contract is unchanged, and so is how the command is run (the
`shell` source's fetch: config home as cwd, allowlisted environment, timeout,
output cap). Only exit 1's stdout differs: one JSON object per line,

    {"id": "...", "title": "...", "body": "...", "url": "https://...",
     "published": "2026-12-12T08:30:00Z", "media": "/abs/path/chart.png"}

`id` and `title` are required; `body`, `url`, `published` and `media` are
optional. `media` is the absolute path of a picture (.jpg, .jpeg, .png) or a
short silent clip (.mp4) to send as the item's own message (R87). It is only a
claim: nothing is read unless the task sets `media: <directory>`, and the
file must then pass media.load (inside that directory, a regular file, the
right magic bytes, small enough). Otherwise the item goes out as text.
`published` is an ISO 8601 date or date-time, when the thing itself
happened or was published (not when the check ran). It becomes the item's
`published_at`, which curation and the edition writer already show; one that
is malformed is dropped, not an error: a wrong date must not hide a finding. The id is the
item's identity for dedup and is what an action handler receives, so it must
be stable for as long as the condition lasts and carry whatever the handler
needs to find the thing again. Findings are states: one the check stops
emitting is forgotten, and its return alerts again.

Anything malformed (a line that is not an object, a missing field, a bad id, a
duplicate id, too many lines) raises SourceError: the check is broken, and it
is reported as broken rather than read as fewer findings (R36).
"""
import json
import re
import time
from datetime import datetime, timezone

from . import shell
from .base import Item, SourceError

FINDINGS_ARE_CURRENT = True
COMMAND_SOURCE = True
MEDIA_SOURCE = True       # R87: may attach a picture (the task must also opt in)
MAX_ITEMS = 50
ID_MAX = 200
MEDIA_PATH_MAX = 1000
TITLE_CHARS = shell.TITLE_CHARS
BODY_CHARS = shell.BODY_CHARS
# `YYYY-MM-DD`, or a date-time to the minute or second with an optional
# fraction and a `Z` or numeric offset (none means UTC). Nothing looser:
# fromisoformat alone would take `20261212`, week dates and more.
PUBLISHED_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})"
    r"(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})?)?$")
# Dates before this or more than a day past the fetch are wrong, not news.
PUBLISHED_MIN = 946684800          # 2000-01-01
FUTURE_SLACK = 86400


def fetch(command, **kw):
    return shell.fetch(command, **kw)


def valid_id(v) -> bool:
    """Printable (no control, format or bidi characters), no surrounding space,
    and not starting with `-`: the id reaches a handler as an argv element, and
    a leading dash is an option to most programs."""
    return (isinstance(v, str) and 0 < len(v) <= ID_MAX and v.isprintable()
            and v == v.strip() and not v.startswith("-"))


def parse_published(v, fetched_at) -> int | None:
    """An ISO 8601 string to epoch seconds UTC, else None. Strict, and a
    miss is silent because the field is optional: any non-string, any other
    shape, an impossible date, a year before 2000 or a time more than a day
    ahead of the fetch is dropped."""
    if not isinstance(v, str):
        return None
    m = PUBLISHED_RE.match(v)
    if not m:
        return None
    try:
        dt = datetime.fromisoformat(v.replace(" ", "T").replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    ts = int(dt.timestamp())
    return ts if PUBLISHED_MIN <= ts <= fetched_at + FUTURE_SLACK else None


def parse(raw, source_id, *, fetched_at=None):
    fetched_at = int(fetched_at or time.time())
    try:
        d = json.loads(raw)
    except (ValueError, TypeError) as e:
        raise SourceError(source_id, f"unreadable check result: {e}") from e
    if d.get("rc") != 1:
        return []

    lines = [ln for ln in (d.get("out") or "").splitlines() if ln.strip()]
    if not lines:
        raise SourceError(source_id, "check reported findings with no output")
    if len(lines) > MAX_ITEMS:
        raise SourceError(source_id, f"check reported {len(lines)} findings; "
                                     f"the limit is {MAX_ITEMS}")
    items, seen = [], set()
    for n, ln in enumerate(lines, 1):
        try:
            obj = json.loads(ln)
        except ValueError as e:
            raise SourceError(source_id, f"line {n} is not JSON: {e}") from e
        if not isinstance(obj, dict):
            raise SourceError(source_id, f"line {n} is not a JSON object")
        iid, title = obj.get("id"), obj.get("title")
        if not valid_id(iid):
            raise SourceError(source_id, f"line {n}: invalid id")
        if iid in seen:
            raise SourceError(source_id, f"line {n}: duplicate id")
        if not isinstance(title, str) or not title.strip():
            raise SourceError(source_id, f"line {n}: missing title")
        body, url = obj.get("body", ""), obj.get("url", "")
        if not isinstance(body, str) or not isinstance(url, str):
            raise SourceError(source_id, f"line {n}: body and url must be strings")
        media = obj.get("media", "")
        if not isinstance(media, str):
            raise SourceError(source_id, f"line {n}: media must be a string")
        seen.add(iid)
        items.append(Item(
            id=iid, source_id=source_id, url=url.strip(),
            title=" ".join(title.split())[:TITLE_CHARS],
            body=(body or title)[:BODY_CHARS],
            published_at=parse_published(obj.get("published"), fetched_at),
            fetched_at=fetched_at, media=media.strip()[:MEDIA_PATH_MAX]))
    return items

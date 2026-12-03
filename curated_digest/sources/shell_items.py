"""D44: a check that reports several independent findings at once.

`shell` makes the first line of stdout the one item a check can report (D32).
That is right for a disk check and wrong for a list: five new job postings or
three finished builds are five or three findings, each of which the reader may
want to act on separately (D43 puts a button on each). Folding them into one
headline makes them one item, one button, and one identity that changes
whenever any member of the set does.

The exit-code contract is unchanged, and so is how the command is run (the
`shell` source's fetch: config home as cwd, allowlisted environment, timeout,
output cap). Only exit 1's stdout differs: one JSON object per line,

    {"id": "...", "title": "...", "body": "...", "url": "https://..."}

`id` and `title` are required, `body` and `url` optional. The id is the
item's identity for dedup and is what an action handler receives, so it must
be stable for as long as the condition lasts and carry whatever the handler
needs to find the thing again. Findings are states (D37): one the check stops
emitting is forgotten, and its return alerts again.

Anything malformed (a line that is not an object, a missing field, a bad id, a
duplicate id, too many lines) raises SourceError: the check is broken, and it
is reported as broken rather than read as fewer findings (R36).
"""
import json
import time

from . import shell
from .base import Item, SourceError

FINDINGS_ARE_CURRENT = True
COMMAND_SOURCE = True
MAX_ITEMS = 50
ID_MAX = 200
TITLE_CHARS = shell.TITLE_CHARS
BODY_CHARS = shell.BODY_CHARS


def fetch(command, **kw):
    return shell.fetch(command, **kw)


def valid_id(v) -> bool:
    """Printable (no control, format or bidi characters), no surrounding space,
    and not starting with `-`: the id reaches a handler as an argv element, and
    a leading dash is an option to most programs."""
    return (isinstance(v, str) and 0 < len(v) <= ID_MAX and v.isprintable()
            and v == v.strip() and not v.startswith("-"))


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
        seen.add(iid)
        items.append(Item(
            id=iid, source_id=source_id, url=url.strip(),
            title=" ".join(title.split())[:TITLE_CHARS],
            body=(body or title)[:BODY_CHARS],
            published_at=None, fetched_at=fetched_at))
    return items

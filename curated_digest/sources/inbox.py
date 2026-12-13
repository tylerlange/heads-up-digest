"""D46: a directory other programs on this host write notifications into.

A producer used to hold the bot credential and call the chat API itself, which
put a secret in every script and a second, hand-rolled throttle next to the
engine's. This source inverts that: a producer writes one small JSON file and
the engine does the rest (curation, dedup, schedule, delivery, R14).

    <inbox_dir>/<source name>/<key>.json

A file is the CURRENT STATE of one condition, not a queued event. Writing it
opens or updates the item; deleting it, or setting `"state": "resolved"`,
resolves it. That is the shape D37 already handles (FINDINGS_ARE_CURRENT), so a
condition that clears and returns alerts again, and the engine never consumes
or deletes a producer's file. A queue would need consume-on-read, which means a
crash between read and delivery loses the message (R14).

File schema, a JSON object: `title` (required string), `body`, `link`
(http/https only, else dropped), `state` ("open" default | "resolved"),
`expires` (epoch seconds; in the past, the file counts as absent), `tier`
("act" default | "fyi", D57: a bundle with `show: act` withholds an fyi note;
anything but the exact string "fyi" is act). Unknown
fields are ignored. There is no urgency field: how loudly, how often and under
what heading a message is delivered belongs to the task that reads the
directory, so a producer cannot escalate itself (R25).

Identity is source + key (the file stem) + title, as a shell finding's is
source + headline (D32): an unchanged title is reported once, a changed one is
a new item and alerts again. Body changes alone do not re-alert.

The text is untrusted (any local process can write here) and is only ever
rendered, never obeyed: titles and bodies are stripped of control, bidi and
zero-width characters (textclean) and capped. Tasks reading an inbox should use
`model: verbatim:title` (D39) so no model sees it at all.

Failure visibility (R36). A source directory that does not exist is a producer
that has not written yet: zero items, not broken. A file that will not parse
does not take the source down; it becomes a visible "unreadable entry" item. A
directory holding more than MAX_ENTRIES files is a producer in a loop and
raises SourceError rather than flooding a phone.
"""
import json
import os
import re
import time

from .. import config, textclean
from .base import Item, SourceError, item_id

FINDINGS_ARE_CURRENT = True
# Addressed by a bare directory name, `id:` in the task file (task._parse_sources).
INBOX_SOURCE = True

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
MAX_ENTRIES = 50
MAX_FILE_BYTES = 8 * 1024
# A writer that does not use rename (a plain `echo > file`) is briefly
# half-written. Younger than this, a bad file is assumed to be mid-write and
# skipped silently; older, it is genuinely broken and is made visible.
SETTLE_SECONDS = 10
TITLE_CHARS = 200
BODY_CHARS = 2000
LINK_CHARS = 500


def valid_name(v) -> bool:
    return isinstance(v, str) and bool(NAME_RE.match(v))


def fetch(name, *, now=None, **_ignored):
    """Reads the directory into a JSON list of {key, data|error}. The etag and
    modified arguments every caller passes mean nothing for a directory."""
    if not valid_name(name):
        # Task loading rejects this already; checked again because the name
        # becomes a path, and one unchecked caller is a traversal.
        raise SourceError(str(name)[:60], "invalid inbox name")
    now = time.time() if now is None else now
    d = config.inbox_dir() / name
    try:
        entries = sorted(os.scandir(d), key=lambda e: e.name)
    except FileNotFoundError:
        return json.dumps([]).encode(), {}
    except OSError as e:
        raise SourceError(name, f"inbox unreadable: {e.strerror or e}") from e

    # Dotfiles and *.tmp are `notify`'s in-flight writes; only *.json counts.
    # Symlinks are skipped: the directory is writable by other programs and
    # must not be a way to make the engine read a file elsewhere.
    files = [e for e in entries
             if e.name.endswith(".json") and not e.name.startswith(".")
             and e.is_file(follow_symlinks=False)]
    if len(files) > MAX_ENTRIES:
        raise SourceError(name, f"inbox flooding: {len(files)} entries")

    out = []
    for e in files:
        key = e.name[:-len(".json")]
        try:
            st = e.stat(follow_symlinks=False)
        except OSError:
            continue                    # resolved between listing and reading
        try:
            if st.st_size > MAX_FILE_BYTES:
                raise ValueError("file over 8 KB")
            with open(e.path, "rb") as fh:
                data = json.loads(fh.read(MAX_FILE_BYTES + 1))
            if not isinstance(data, dict):
                raise ValueError("not a JSON object")
        except FileNotFoundError:
            continue                    # resolved between listing and reading
        except (OSError, ValueError) as ex:
            if now - st.st_mtime < SETTLE_SECONDS:
                continue                # probably mid-write; look again next run
            out.append({"key": key, "error": str(ex)[:80]})
            continue
        out.append({"key": key, "data": data})
    return json.dumps(out).encode(), {}


def _link(v) -> str:
    if not isinstance(v, str):
        return ""
    v = v.strip()
    if (len(v) > LINK_CHARS or not re.match(r"^https?://\S+$", v)
            or textclean.STRIP_RE.search(v)):
        return ""
    return v


def _tier(v) -> str:
    """D57: only the exact string `fyi` lowers an item. Anything else, absent,
    misspelt or the wrong type, is `act`, so a producer's typo shows a note
    rather than hiding one."""
    return "fyi" if v == "fyi" else "act"


def parse(raw, source_id, *, fetched_at=None):
    fetched_at = int(fetched_at or time.time())
    try:
        entries = json.loads(raw)
    except (ValueError, TypeError) as e:
        raise SourceError(source_id, f"unreadable inbox result: {e}") from e

    items = []
    for ent in entries:
        key = textclean.single_line(ent["key"], 60)
        title = body = link = ""
        tier = "act"
        err = ent.get("error", "unreadable")
        data = ent.get("data")
        if data is not None:
            t = data.get("title")
            title = textclean.single_line(t if isinstance(t, str) else "",
                                          TITLE_CHARS)
            if data.get("state", "open") == "resolved":
                continue
            exp = data.get("expires")
            if (isinstance(exp, int) and not isinstance(exp, bool)
                    and exp <= fetched_at):
                continue
            body = textclean.multi_line(
                data.get("body") if isinstance(data.get("body"), str) else "",
                BODY_CHARS)
            link = _link(data.get("link"))
            tier = _tier(data.get("tier"))
            err = "missing title"
        if data is None or not title:
            # Visible, not fatal: the producer wrote something, and silence
            # would read as "nothing to report" (R36).
            title = f"inbox: unreadable entry {key}"
            body = err
            link = ""
            tier = "act"
        items.append(Item(
            id=item_id(None, f"{source_id}/{key}", title), source_id=source_id,
            url=link, title=title, body=body or title, published_at=None,
            fetched_at=fetched_at, tier=tier))
    return items


# --- the producer side -------------------------------------------------------
# Lives next to the reader so the schema, the name rule and the size limit have
# one definition. Needs no credential and imports nothing that talks to a
# provider or a channel: a script that can write a file can notify.

class NotifyError(ValueError):
    """Bad input to `notify`; the CLI reports it and exits 2."""


def write_entry(source, key, *, title, body="", link="", expires=None,
                tier="act") -> str:
    """Atomically writes <inbox_dir>/<source>/<key>.json and returns the path.

    Temp file in the same directory then os.replace, so the reader sees the old
    file or the new one and never half of either. The temp name starts with a
    dot and ends in .tmp, both of which the reader skips."""
    _check_names(source, key)
    title = textclean.single_line(title, TITLE_CHARS)
    if not title:
        raise NotifyError("--title is required and must not be blank")
    doc = {"title": title}
    body = textclean.multi_line(body, BODY_CHARS)
    if body:
        doc["body"] = body
    if link:
        if not _link(link):
            raise NotifyError("--link must be an http(s) URL")
        doc["link"] = link.strip()
    if expires is not None:
        doc["expires"] = int(expires)
    if tier not in ("act", "fyi"):
        raise NotifyError("--tier must be act or fyi")
    if tier == "fyi":
        doc["tier"] = tier          # act is the default and is left out
    data = json.dumps(doc, ensure_ascii=False).encode("utf-8")
    if len(data) > MAX_FILE_BYTES:
        raise NotifyError(f"entry is {len(data)} bytes; the limit is {MAX_FILE_BYTES}")

    d = _source_dir(source, create=True)
    final = d / f"{key}.json"
    tmp = d / f".{key}.json.{os.getpid()}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, final)
    finally:
        tmp.unlink(missing_ok=True)
    return str(final)


def resolve_entry(source, key) -> bool:
    """Deletes the entry. Idempotent: True if a file was removed, False if
    there was none, because "resolve it" is satisfied either way."""
    _check_names(source, key)
    try:
        (_source_dir(source) / f"{key}.json").unlink()
        return True
    except FileNotFoundError:
        return False


def _check_names(source, key):
    # Same rule for both: the key is a file stem, and one that could contain a
    # separator or a dot-prefix would escape the directory or hide from the reader.
    for label, v in (("SOURCE", source), ("KEY", key)):
        if not valid_name(v):
            raise NotifyError(f"{label} {v!r} must match {NAME_RE.pattern}")


def _source_dir(source, create=False):
    root = config.inbox_dir()
    d = root / source
    if create:
        for p in (root, d):
            p.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(p, 0o700)      # mkdir's mode is masked by umask and skipped if it exists
    return d

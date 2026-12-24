"""The write stage and the edition store.

    <state dir>/edition/editions/<YYYY-MM-DD>/<channel>.json   one card each
    <state dir>/edition/editions/<YYYY-MM-DD>/edition.json     the manifest

The manifest is what the renderer reads to decide what to draw. A channel
whose writer or card failed is never dropped from it (R36): it is `stale`
(the last good card, marked with the date it dates from) or `unavailable`,
and carries the error text, so a broken channel cannot look like a quiet one.

A channel whose writer printed a valid sit-out card is `sat_out`, with its
`reason`: an explicit declaration that today has nothing worth the reader's time,
not a failure. The card is stored like any other so a re-render reads the same
decision, and the renderer leaves the channel off the edition entirely.
"""
import json
import os
import re
import tempfile
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

from . import card as cardmod
from . import channels as chan

DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def parse_date(value) -> str:
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        raise ValueError(f"date must be YYYY-MM-DD, got {value!r}")
    _date.fromisoformat(value)
    return value


def editions_root(cfg) -> Path:
    return cfg.root / "editions"


def atomic_write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def dates(cfg) -> list:
    root = editions_root(cfg)
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir()
                  if DATE_RE.fullmatch(p.name) and (p / "edition.json").is_file())


def latest_date(cfg):
    d = dates(cfg)
    return d[-1] if d else None


def read_manifest(cfg, day):
    try:
        return json.loads((editions_root(cfg) / day / "edition.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _last_good(cfg, channel, before, limits):
    """The newest stored card for `channel` from a date earlier than `before`,
    as (Card, date it dates from). A card that no longer validates is skipped:
    stale content must meet the same contract as fresh content (R31). A
    sit-out is skipped too; it is a decision for its day, not content, so a
    later failure falls back to the last real card and never to a sit-out."""
    root = editions_root(cfg)
    if not root.is_dir():
        return None
    for day in sorted((p.name for p in root.iterdir() if DATE_RE.fullmatch(p.name)),
                      reverse=True):
        path = root / day / f"{channel.id}.json"
        if day >= before or not path.is_file():
            continue
        try:
            c = cardmod.loads(path.read_text("utf-8"), channel_id=channel.id,
                              max_screens=channel.max_screens, **limits)
        except (OSError, cardmod.CardError):
            continue
        if isinstance(c, cardmod.SitOut):
            continue
        # A card carried forward keeps the date it was first written.
        entry = next((e for e in read_manifest(cfg, day).get("channels", [])
                      if e.get("id") == channel.id), {})
        since = entry.get("stale_since") if entry.get("status") == "stale" else None
        return c, since or day
    return None


SIT_OUT_MAX_AGE = timedelta(hours=26)       # a daily build, with slack
SIT_OUT_MAX_AHEAD = timedelta(minutes=10)   # clock skew


def _check_sit_out_fresh(c, now):
    """R36: a sit-out is accepted only if it was written for this build. A
    writer that is stuck replaying an old sit-out card (or a clock that is wrong)
    must not turn into a quiet day, so a stale or future stamp is a failure and
    takes the stale/unavailable path. A naive stamp or `now` is UTC."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    age = now - cardmod.stamp_time(c.generated_at)
    if age > SIT_OUT_MAX_AGE or age < -SIT_OUT_MAX_AHEAD:
        raise cardmod.CardError("sit_out generated_at is not from this build")


def build(date, *, cfg=None, now=None) -> dict:
    if cfg is None:
        cfg, errors = chan.load()
        if errors:
            raise errors[0]
    date = parse_date(date)
    now = now or datetime.now().astimezone()
    out = editions_root(cfg) / date
    limits = cfg.limits
    entries, summary = [], {"date": date, "ok": [], "stale": [], "unavailable": [],
                            "sat_out": [], "sat_out_reasons": {}, "errors": {}}

    for ch in cfg.channels:
        entry = {"id": ch.id, "title": ch.title, "accent": ch.accent,
                 "status": "ok", "stale_since": None, "error": None}
        if ch.lead:
            entry["lead"] = True
            if ch.inline:
                entry["inline"] = True
        if not ch.end_feedback:  # Left out of the end-page ask; stored only when false
            entry["end_feedback"] = False
        if ch.returns:      # Laid out as the Home panel and the catch-up page, stored only when set
            entry["return"] = True
        if ch.placeholder:  # Counts as not OK until a later step clears it
            entry["placeholder"] = True
        try:
            text = chan.WRITERS[ch.writer["type"]].run(ch.writer, cfg.edition_dir,
                                                         channel=ch, limits=limits)
            c = cardmod.loads(text, channel_id=ch.id, max_screens=ch.max_screens,
                              **limits)
            if isinstance(c, cardmod.SitOut):
                _check_sit_out_fresh(c, now)
            elif ch.returns:
                cardmod.check_return(c)
            atomic_write(out / f"{ch.id}.json", cardmod.to_json(c))
            if isinstance(c, cardmod.SitOut):   # Wins over a placeholder
                entry.update(status="sat_out", reason=c.reason)
                entry.pop("placeholder", None)
                summary["sat_out_reasons"][ch.id] = c.reason
        except (chan.WriterError, cardmod.CardError) as e:
            entry["error"] = str(e)
            summary["errors"][ch.id] = str(e)
            prior = _last_good(cfg, ch, date, limits)
            if prior:
                c, since = prior
                atomic_write(out / f"{ch.id}.json", cardmod.to_json(c))
                entry.update(status="stale", stale_since=since)
            else:
                entry["status"] = "unavailable"
        summary[entry["status"]].append(ch.id)
        entries.append(entry)

    manifest = {"title": cfg.title, "date": date,
                "built_at": now.isoformat(timespec="seconds"), "channels": entries}
    atomic_write(out / "edition.json",
                 json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return summary

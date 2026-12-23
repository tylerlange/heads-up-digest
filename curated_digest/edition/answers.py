"""The answers store. Tokens minted at build, and the append-only log.

The edition keeps its own SQLite file, `<state dir>/edition/answers.db`, and
does not use the engine ledger. The edition touches nothing of the
digest pipeline's ledger or store, and the answer service is a long-lived
process that should hold no handle on it: if it were compromised, the
worst reach is this one file, which holds questions and taps and no credentials.

  answer_tokens  one row per ask minted in a build: token (32 hex, random),
                 edition date, channel, ask id, ask text, the allowed answers
                 (JSON), created_at. The page the reader taps only ever names
                 the token and an answer id; everything else is read from this
                 row, never from the URL.
  answer_log     every request on a real token by an allowed caller,
                 append-only by trigger (as `actions` is for buttons), with the
                 outcome. Unknown tokens and refused logins get a stderr line
                 instead, so an unauthenticated caller cannot grow the table.
  token_state    the one small mutable table: a token's presence here means it
                 is spent. A row is inserted (`started`) BEFORE the handler
                 runs, so the handler runs at most once; it becomes `done` or
                 `recorded` after, and is deleted only when the handler exited
                 cleanly non-zero (it said it did not happen), which allows a
                 retry. A timeout, a crash, a killed service or a failed
                 write leaves `started`: spent, and shown as "may have run".

The end page can carry asks that no card declares, one per
channel, "Not useful today?", each with the one answer "<channel title>". A tap
flags that channel as not worth reading. Each is an ask like any other with its
own token, keyed (edition date, "_end", "not-worth-it:<channel id>"); the answer
id is the channel id. "_end" cannot collide with a card's ask: it is not a channel
id (channel ids start with a letter or digit), and a channel gets a button only
when its id also matches actions.ACTION_ID_RE, so it starts with a letter. A
recorded tap carries the edition date and the channel id, and `answers list
--json` returns them as `date`, `channel: "_end"`, `ask_id: "not-worth-it:<channel
id>"` and `answer: <channel id>`. The handler is run as `<handler> edition:_end
<channel id> not-worth-it`. Any number of channels may be flagged in an edition.
Rows from before the per-channel asks have `ask_id: "not-worth-it"` and `answer` a channel id or
"all-good" (one answer per edition); they stay readable. A viewed end page
with no flags means nothing was flagged.

These asks are toggles (the one exception to "one answer per token"): a tap on a
flagged channel clears the flag. Clearing deletes the token's `token_state` row
(the token is open again, so a later tap flags it again and runs the handler
again), appends one `cleared` row to `answer_log`, and runs NO handler: the
handler contract has no "unflag", so a handler that acts on a flag must read the
effective state from `answers list --json`. `listing` reports the effective
state: a flag that was cleared is left out (with `include_cleared`, the history
is returned, `cleared` rows included). Only a settled flag (`done`, `recorded`)
can be cleared; a flag whose handler may have run (`started`) stays spent.

Switch asks (the second exception to "one answer per token"): a card's `ask`
may carry `switch: true`, recorded in `answer_tokens.switch`. While such a
token is settled (`done`, `recorded`), unexpired and unretired, a different
offered answer changes the answer: `switch_reserve` moves the token's state row
to `started` with the new answer only if it is still settled with the old one
(the reservation is the lock, as for a first answer), the handler runs once with
the new answer, then `settle_switch` finishes. On `done`/`recorded` the new
answer stands, and a `cleared` row for the old answer is appended in the same
transaction, before the new row, so `listing` reports the effective answer. On
a clean non-zero exit (`failed`) the old answer, state and time are restored and
the old answer stays listed. Anything uncertain leaves `started`: spent, and not
switchable. The log stays append-only. A changed `switch` is a changed ask, so
an unanswered token is retired and reminted. `mint_external` asks stay one-use.

`views` is the reading signal: one row per page load of an edition page,
written by the answer service when the page's beacon image is fetched.

  views          at (epoch seconds), login (the proxy's Tailscale-User-Login,
                 or NULL when no identity is enforced), edition date, page
                 slug. Append-only by trigger, like answer_log. It records
                 only what the beacon sends: no address, no user agent, no
                 token. Read it with `edition views list --json`. The close
                 page reads the caller's own rows for one date through the
                 service's `o` route (`opened_pages`).

Asks that no card declares (an operator tool's own page) are minted by
`mint_external` under a channel id listed in `external_asks`, with the same rows,
rules and handler call as a card's ask.

`dwell` is the reading time: one row per stretch a page was visible, written
when the page's script sends its leaving beacon.

  dwell          at (epoch seconds), login, edition date, page slug, seconds
                 (an integer 0 to 600). Append-only by trigger. A row under 5
                 seconds is kept: it reads as "opened and moved on". Read it with
                 `edition dwell list --json`.

An ask is identified by (edition date, channel, ask id). Once any token for
that triple is spent, a build mints nothing for it and the page shows it as
answered; a changed ask before any answer retires the old token.
"""
import json
import os
import secrets
import sqlite3
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from . import build as buildmod
from . import card as cardmod
from .. import actions
from ..textclean import STRIP_RE

DEFAULT_TTL_HOURS = 36                     # a token older than this answers "expired"
TOKEN_KEEP = 30 * 86400                    # rows are pruned well after they stop working
OUTCOMES = ("started", "done", "failed", "uncertain", "recorded", "duplicate",
            "expired", "refused", "ignored", "invalid", "cleared")
DETAIL_MAX = 500
VIEW_DEDUPE_SECONDS = 10                   # An identical view inside this is not a new row
VIEWS_PER_HOUR_MAX = 600                   # A flood stops growing the table (one reader makes dozens a day)
DWELL_MAX_SECONDS = 600                    # The longest stretch a row can claim
DWELL_DEDUPE_SECONDS = 10                  # An identical (login, date, slug, seconds) inside this is not a new row
DWELLS_PER_HOUR_MAX = 600                  # A flood stops growing the table

FEEDBACK_CHANNEL = "_end"               # The pseudo-channel the end page's ask lives under
FEEDBACK_ASK_ID = "not-worth-it"        # the handler's third argument; the stored ask id is this + ":<channel id>"
FEEDBACK_TOGGLE_PREFIX = FEEDBACK_ASK_ID + ":"   # Ask ids that are toggles
FEEDBACK_ALL_GOOD = "all-good"          # No longer offered; old rows keep it, and no channel may take it as an id
FEEDBACK_TEXT = "Not useful today?"     # the question stored with each channel's token
FEEDBACK_HEADING = "Tap each one."   # the end page's one heading
FEEDBACK_HINT = "Tap again to undo."    # the line under it

SCHEMA = """
CREATE TABLE IF NOT EXISTS answer_tokens (
  token       TEXT PRIMARY KEY,
  date        TEXT NOT NULL,
  channel     TEXT NOT NULL,
  ask_id      TEXT NOT NULL,
  ask_text    TEXT NOT NULL,
  answers     TEXT NOT NULL,
  created_at  INTEGER NOT NULL,
  expires_at  INTEGER NOT NULL,
  retired_at  INTEGER,
  switch      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS token_state (
  token      TEXT PRIMARY KEY,
  answer_id  TEXT NOT NULL,
  state      TEXT NOT NULL CHECK (state IN ('started', 'done', 'recorded')),
  at         INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS answer_tokens_ask ON answer_tokens(date, channel, ask_id);
CREATE TABLE IF NOT EXISTS answer_log (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  at         INTEGER NOT NULL,
  token      TEXT,
  date       TEXT,
  channel    TEXT,
  ask_id     TEXT,
  answer_id  TEXT,
  login      TEXT,
  outcome    TEXT NOT NULL,
  detail     TEXT
);
CREATE INDEX IF NOT EXISTS answer_log_token ON answer_log(token, outcome);
CREATE TRIGGER IF NOT EXISTS answer_log_no_update BEFORE UPDATE ON answer_log
  BEGIN SELECT RAISE(ABORT, 'answer_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS answer_log_no_delete BEFORE DELETE ON answer_log
  BEGIN SELECT RAISE(ABORT, 'answer_log is append-only'); END;
CREATE TABLE IF NOT EXISTS views (
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  at     INTEGER NOT NULL,
  login  TEXT,
  date   TEXT NOT NULL,
  slug   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS views_key ON views(login, date, slug, at);
CREATE INDEX IF NOT EXISTS views_at ON views(at);
CREATE TRIGGER IF NOT EXISTS views_no_update BEFORE UPDATE ON views
  BEGIN SELECT RAISE(ABORT, 'views is append-only'); END;
CREATE TRIGGER IF NOT EXISTS views_no_delete BEFORE DELETE ON views
  BEGIN SELECT RAISE(ABORT, 'views is append-only'); END;
CREATE TABLE IF NOT EXISTS dwell (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  at       INTEGER NOT NULL,
  login    TEXT,
  date     TEXT NOT NULL,
  slug     TEXT NOT NULL,
  seconds  INTEGER NOT NULL CHECK (seconds BETWEEN 0 AND 600)
);
CREATE INDEX IF NOT EXISTS dwell_key ON dwell(login, date, slug, at);
CREATE INDEX IF NOT EXISTS dwell_at ON dwell(at);
CREATE TRIGGER IF NOT EXISTS dwell_no_update BEFORE UPDATE ON dwell
  BEGIN SELECT RAISE(ABORT, 'dwell is append-only'); END;
CREATE TRIGGER IF NOT EXISTS dwell_no_delete BEFORE DELETE ON dwell
  BEGIN SELECT RAISE(ABORT, 'dwell is append-only'); END;
"""


def db_path(cfg) -> Path:
    return cfg.root / "answers.db"


def connect(cfg, *, create=True):
    """A connection in autocommit mode (callers open transactions explicitly),
    or None when `create` is false and there is no database yet."""
    path = db_path(cfg)
    if not create and not path.is_file():
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))   # whatever the umask
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn):
    """Add columns an older database lacks. Idempotent; a second process that
    adds the same column first makes ours fail with "duplicate column name",
    which is the state we wanted."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(answer_tokens)")}
    if "switch" not in cols:
        try:
            conn.execute("ALTER TABLE answer_tokens ADD COLUMN switch INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError as e:
            if "duplicate column" not in str(e).lower():
                raise


def feedback_asks(channels):
    """The end page's asks for these manifest channel entries, in
    edition order: one per channel that has a card (not `unavailable`, and
    not `sat_out`: there is nothing on the edition to call not worth it) and has
    not opted out (manifest `end_feedback: false`). Each is an Ask with the
    one answer "<channel title>" (answer id = channel id) and ask id
    "not-worth-it:<channel id>". The same function mints and renders, so the
    page finds the token the build minted. A channel id that is not a valid
    answer id is left out (config load refuses such ids when the feedback is
    on). Returns [(channel id, Ask)]; empty when no channel qualifies."""
    out = []
    for e in channels:
        cid, title = e.get("id"), e.get("title")
        if (e.get("status") in ("unavailable", "sat_out") or e.get("end_feedback") is False
                or not isinstance(cid, str)
                or not isinstance(title, str) or not title.strip()
                or not actions.ACTION_ID_RE.fullmatch(cid) or cid == FEEDBACK_ALL_GOOD):
            continue
        out.append((cid, cardmod.Ask(
            f"{FEEDBACK_ASK_ID}:{cid}", FEEDBACK_TEXT,
            (cardmod.Answer(cid, title.strip()[:actions.LABEL_MAX]),))))
    return out


FEEDBACK_MAX_CHANNELS = 12    # Channel buttons the end page holds at 412 x 714


def feedback_overflow(channels) -> int:
    """How many channel buttons the end page has beyond what it fits
    (0 when it fits or there is nothing to ask)."""
    return max(0, len(feedback_asks(channels)) - FEEDBACK_MAX_CHANNELS)


REACT_PREFIX = cardmod.REACT_PREFIX
REACT_TEXT = "More like this?"     # stored with the token, never drawn on the page
REACT_ANSWERS = (cardmod.Answer("more", "More like this"), cardmod.Answer("less", "Not for me"))


def react_ask(react_id):
    """The ask minted and rendered for a screen's `react` key: ask id
    "react:<id>", answers `more` and `less`, no tone (nothing is recommended). The
    build and the page both call this, so the page finds the token the build
    minted. The handler is called as `<handler> edition:<channel> more|less react:<id>`
    (handler_item returns the ask id for every channel but `_end`)."""
    return cardmod.Ask(f"{REACT_PREFIX}{react_id}", REACT_TEXT, REACT_ANSWERS)


def handler_item(channel, ask_id) -> str:
    """The third argument the handler receives. For a card's ask it is the ask
    id; for the end page it is "not-worth-it" (the channel flagged is the second
    argument), the shape handlers have always been called with."""
    return ask_id.split(":", 1)[0] if channel == FEEDBACK_CHANNEL else ask_id


def _now() -> int:
    return int(time.time())


def _answers_json(ask) -> str:
    return json.dumps([{"id": a.id, "label": a.label, "tone": a.tone}
                       for a in ask.answers], sort_keys=True)


def _live_token(conn, date, channel, ask, now):
    """Newest unexpired, unretired token minted for exactly this ask text,
    answers and switch setting, or None."""
    row = conn.execute(
        "SELECT token FROM answer_tokens WHERE date=? AND channel=? AND ask_id=? "
        "AND ask_text=? AND answers=? AND switch=? AND expires_at > ? AND retired_at IS NULL "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (date, channel, ask.id, ask.text, _answers_json(ask), int(ask.switch),
         now)).fetchone()
    return row["token"] if row else None


def _spent(conn, date, channel, ask_id):
    """The spent token_state row (with its token's answers) for this ask's
    triple, whatever the text or TTL, or None."""
    return conn.execute(
        "SELECT s.answer_id, s.token, s.state, t.answers, t.expires_at, t.retired_at, "
        "t.switch "
        "FROM token_state s "
        "JOIN answer_tokens t ON t.token = s.token "
        "WHERE t.date=? AND t.channel=? AND t.ask_id=? ORDER BY s.at LIMIT 1",
        (date, channel, ask_id)).fetchone()


def _label(answers_json, answer_id) -> str:
    try:
        for a in json.loads(answers_json):
            if a.get("id") == answer_id:
                return str(a.get("label", answer_id))
    except (ValueError, AttributeError):
        pass
    return answer_id


def is_toggle(channel, ask_id) -> bool:
    """The end page's per-channel asks can be tapped again to clear them."""
    return channel == FEEDBACK_CHANNEL and ask_id.startswith(FEEDBACK_TOGGLE_PREFIX)


def ask_state(conn, date, channel, ask, *, now=None):
    """How the page should show this ask: ("answered", label), ("open", token),
    ("marked", token) (a toggle that is set and can still be tapped to clear it),
    ("switchable", token, answer id) (a switch ask that is settled, unexpired and
    unretired: the chosen answer, and the others still tap-able) or None (no
    longer open)."""
    at = now if now is not None else _now()
    spent = _spent(conn, date, channel, ask.id)
    if spent:
        if (is_toggle(channel, ask.id) and spent["state"] in ("done", "recorded")
                and spent["retired_at"] is None and spent["expires_at"] > at):
            return "marked", spent["token"]
        if (spent["switch"] and spent["state"] in ("done", "recorded")
                and spent["retired_at"] is None and spent["expires_at"] > at):
            return "switchable", spent["token"], spent["answer_id"]
        return "answered", _label(spent["answers"], spent["answer_id"])
    tok = _live_token(conn, date, channel, ask, at)
    return ("open", tok) if tok else None


def _mint_one(conn, cfg, date, channel, ask, at, counts):
    """Inside the caller's transaction: the token for one ask, counted in
    `counts`. Anything spent mints nothing (returns None); an identical live
    token is reused; a changed ask retires the old token and mints a new one."""
    if _spent(conn, date, channel, ask.id):
        counts["answered"] += 1
        return None
    live = _live_token(conn, date, channel, ask, at)
    if live:
        counts["reused"] += 1
        return live
    counts["retired"] += conn.execute(
        "UPDATE answer_tokens SET retired_at=? WHERE date=? AND channel=? "
        "AND ask_id=? AND retired_at IS NULL AND expires_at > ?",
        (at, date, channel, ask.id, at)).rowcount
    token = secrets.token_hex(16)
    conn.execute(
        "INSERT INTO answer_tokens(token, date, channel, ask_id, ask_text, "
        "answers, created_at, expires_at, switch) VALUES (?,?,?,?,?,?,?,?,?)",
        (token, date, channel, ask.id, ask.text, _answers_json(ask), at,
         at + cfg.answer_ttl_hours * 3600, int(ask.switch)))
    counts["minted"] += 1
    return token


def mint_for_build(cfg, date, channel_ids, *, now=None) -> dict:
    """Mint a token for every ask in the cards just stored for `channel_ids`
    (the channels that validated in this build; a stale card is never in the
    list). Per (date, channel, ask id): anything spent mints nothing; an
    identical live token is reused; a changed ask retires the old token and
    mints a new one. Returns counts."""
    at = now if now is not None else _now()
    counts = {"minted": 0, "reused": 0, "retired": 0, "answered": 0}
    wanted = []
    for ch in cfg.channels:
        if ch.id not in channel_ids:
            continue
        path = cfg.root / "editions" / date / f"{ch.id}.json"
        c = cardmod.loads(path.read_text("utf-8"), channel_id=ch.id,
                          max_screens=ch.max_screens, **cfg.limits)
        if isinstance(c, cardmod.SitOut):   # No card, so no asks
            continue
        wanted += [(ch.id, b) for s in c.screens for b in s.blocks
                   if isinstance(b, cardmod.Ask)]
        wanted += [(ch.id, react_ask(s.react)) for s in c.screens if s.react]
    if getattr(cfg, "end_feedback", False):
        wanted += [(FEEDBACK_CHANNEL, ask) for _cid, ask in
                   feedback_asks(buildmod.read_manifest(cfg, date).get("channels", []))]
    if not wanted:
        return counts
    conn = connect(cfg)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM answer_tokens WHERE created_at < ? AND token NOT IN "
                     "(SELECT token FROM token_state)", (at - TOKEN_KEEP,))
        for channel, ask in wanted:
            _mint_one(conn, cfg, date, channel, ask, at, counts)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    return counts


EXTERNAL_MAX_ASKS = 128                    # Asks in one mint-external call
EXTERNAL_MAX_BYTES = 256 * 1024            # Size of the asks file


def mint_external(cfg, date, channel, asks, *, now=None) -> dict:
    """Tokens for asks that no card declares, under a channel the operator
    listed in `external_asks`. `asks` are validated `card.Ask`s with distinct ids.
    Per (date, channel, ask id) exactly as `mint_for_build`, in one transaction.
    Returns {ask id: token, or None when that ask was already answered}.
    Raises ValueError (nothing minted) for an undeclared channel, too many asks
    or a repeated ask id. External asks are always one-use: `switch` is not
    part of their input (card.external_ask)."""
    if channel not in cfg.external_asks:
        raise ValueError(f"channel {channel!r} is not listed in external_asks")
    if not asks:
        raise ValueError("no asks")
    if len(asks) > EXTERNAL_MAX_ASKS:
        raise ValueError(f"{len(asks)} asks, limit {EXTERNAL_MAX_ASKS}")
    if len({a.id for a in asks}) != len(asks):
        raise ValueError("an ask id appears twice")
    at = now if now is not None else _now()
    counts = {"minted": 0, "reused": 0, "retired": 0, "answered": 0}
    conn = connect(cfg)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM answer_tokens WHERE created_at < ? AND token NOT IN "
                     "(SELECT token FROM token_state)", (at - TOKEN_KEEP,))
        out = {a.id: _mint_one(conn, cfg, date, channel, replace(a, switch=False), at, counts)
               for a in asks}
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    return out


def token_lookup(cfg):
    """A `(date, channel, ask) -> state` callable for the renderer, read only.
    It never creates the database, so rendering cannot mint."""
    conn = connect(cfg, create=False)

    def lookup(date, channel, ask):
        return None if conn is None else ask_state(conn, date, channel, ask)

    lookup.close = (conn.close if conn is not None else (lambda: None))
    return lookup


def state(conn, token):
    """The token_state row (it is spent), or None."""
    return conn.execute("SELECT * FROM token_state WHERE token=?", (token,)).fetchone()


def reserve(conn, token, answer_id, row, login, *, now=None) -> bool:
    """Spend the token before the handler runs. False when it is already
    spent: the caller must not run the handler."""
    at = now if now is not None else _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("INSERT INTO token_state(token, answer_id, state, at) "
                     "VALUES (?,?,'started',?)", (token, answer_id, at))
        record(conn, "started", token=token, row=row, answer_id=answer_id,
               login=login, now=at)
        conn.execute("COMMIT")
        return True
    except sqlite3.IntegrityError:
        conn.execute("ROLLBACK")
        return False
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def settle(conn, outcome, token, answer_id, row, login, detail, *, now=None):
    """Write the result after the handler. `done` and `recorded` keep the token
    spent; `failed` (a clean non-zero exit) releases it for a retry;
    `uncertain` leaves it spent as `started`. If this raises, the token stays
    spent, which is the safe side."""
    at = now if now is not None else _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if outcome in ("done", "recorded"):
            conn.execute("UPDATE token_state SET state=?, at=? WHERE token=?",
                         (outcome, at, token))
        elif outcome == "failed":
            conn.execute("DELETE FROM token_state WHERE token=? AND state='started'",
                         (token,))
        record(conn, outcome, token=token, row=row, answer_id=answer_id,
               login=login, detail=detail, now=at)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def switch_reserve(conn, token, old, new_answer, row, login, *, now=None) -> bool:
    """Reserve a change of answer before the handler runs. `old` is the
    token_state row the caller saw. True only when the token is still settled
    with that answer and state, and then it is `started` with the new answer; a
    racing tap that got there first leaves this one False (run no handler)."""
    at = now if now is not None else _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        n = conn.execute(
            "UPDATE token_state SET answer_id=?, state='started', at=? WHERE token=? "
            "AND answer_id=? AND state=? AND state IN ('done','recorded')",
            (new_answer, at, token, old["answer_id"], old["state"])).rowcount
        if not n:
            conn.execute("ROLLBACK")
            return False
        record(conn, "started", token=token, row=row, answer_id=new_answer,
               login=login, now=at)
        conn.execute("COMMIT")
        return True
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def settle_switch(conn, outcome, token, new_answer, old, row, login, detail, *, now=None):
    """Write the result of a change of answer. `done`/`recorded`: the new answer
    stands, and a `cleared` row for the old one precedes the new row, in one
    transaction. `failed`: the old answer, state and time are restored. `uncertain`:
    stays `started`. If this raises, the token stays `started`: spent."""
    at = now if now is not None else _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if outcome in ("done", "recorded"):
            conn.execute("UPDATE token_state SET state=?, at=? WHERE token=? AND state='started'",
                         (outcome, at, token))
            record(conn, "cleared", token=token, row=row, answer_id=old["answer_id"],
                   login=login, now=at)
        elif outcome == "failed":
            conn.execute("UPDATE token_state SET answer_id=?, state=?, at=? "
                         "WHERE token=? AND state='started'",
                         (old["answer_id"], old["state"], old["at"], token))
        record(conn, outcome, token=token, row=row, answer_id=new_answer,
               login=login, detail=detail, now=at)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def clear(conn, token, answer_id, row, login, *, now=None) -> bool:
    """Clear a settled flag on a toggle ask. Deletes the token's
    `token_state` row (so the token takes a new tap) and logs `cleared`, in one
    transaction. False when there was nothing settled to clear (another tap got
    there first, or the handler may have run), and nothing is written."""
    at = now if now is not None else _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        n = conn.execute("DELETE FROM token_state WHERE token=? AND state IN "
                         "('done','recorded')", (token,)).rowcount
        if not n:
            conn.execute("ROLLBACK")
            return False
        record(conn, "cleared", token=token, row=row, answer_id=answer_id,
               login=login, now=at)
        conn.execute("COMMIT")
        return True
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def record(conn, outcome, *, token=None, row=None, answer_id=None, login=None,
           detail=None, now=None):
    """Append one log row. `row` is the token's row when there is one."""
    assert outcome in OUTCOMES, outcome
    conn.execute(
        "INSERT INTO answer_log(at, token, date, channel, ask_id, answer_id, login, "
        "outcome, detail) VALUES (?,?,?,?,?,?,?,?,?)",
        (now if now is not None else _now(), token,
         row["date"] if row else None, row["channel"] if row else None,
         row["ask_id"] if row else None, answer_id,
         None if login is None else str(login)[:200], outcome,
         None if detail is None else str(detail)[:DETAIL_MAX]))


def listing(cfg, date=None, *, include_cleared=False) -> list:
    """Recorded answers (including failed attempts) as plain dicts, oldest first.
    The reading surface for other programs, so they never open the database.

    The effective state. A flag on a toggle ask (the end page) that was
    later cleared is left out, so a re-tap shows as a fresh row after it. With
    `include_cleared` the history is returned as it was logged: the flags and
    the `cleared` rows between them."""
    conn = connect(cfg, create=False)
    if conn is None:
        return []
    try:
        q = ("SELECT at, date, channel, ask_id, answer_id, outcome FROM answer_log "
             "WHERE outcome IN ('done','failed','uncertain','recorded','cleared')")
        args = ()
        if date:
            q, args = q + " AND date=?", (date,)
        out = []
        for r in conn.execute(q + " ORDER BY id", args):
            row = {"date": r["date"], "channel": r["channel"], "ask_id": r["ask_id"],
                   "answer": r["answer_id"], "outcome": r["outcome"],
                   "at": datetime.fromtimestamp(r["at"]).astimezone().isoformat(
                       timespec="seconds")}
            if r["outcome"] == "cleared" and not include_cleared:
                for i in range(len(out) - 1, -1, -1):      # drop the flag it cleared
                    o = out[i]
                    if ((o["date"], o["channel"], o["ask_id"]) ==
                            (row["date"], row["channel"], row["ask_id"])
                            and o["outcome"] in ("done", "recorded")):
                        del out[i]
                        break
                continue
            out.append(row)
        return out
    finally:
        conn.close()


def record_view(conn, *, login, date, slug, now=None) -> bool:
    """Append one page view. Returns False (and writes nothing) when the
    same (login, date, slug) was already recorded within VIEW_DEDUPE_SECONDS,
    or when the table has taken VIEWS_PER_HOUR_MAX rows in the last hour, so a
    reload storm cannot grow it. The check and the insert are one transaction."""
    at = now if now is not None else _now()
    # The header is client-supplied when no allowlist is set: strip control characters so a
    # stored login cannot carry a terminal escape into `views list`.
    login = None if login is None else (STRIP_RE.sub("", str(login))[:200] or None)
    conn.execute("BEGIN IMMEDIATE")
    try:
        dup = conn.execute(
            "SELECT 1 FROM views WHERE login IS ? AND date=? AND slug=? AND at > ? LIMIT 1",
            (login, date, slug, at - VIEW_DEDUPE_SECONDS)).fetchone()
        recent = conn.execute("SELECT COUNT(*) FROM views WHERE at > ?",
                              (at - 3600,)).fetchone()[0]
        if dup or recent >= VIEWS_PER_HOUR_MAX:
            conn.execute("ROLLBACK")
            return False
        conn.execute("INSERT INTO views(at, login, date, slug) VALUES (?,?,?,?)",
                     (at, login, date, slug))
        conn.execute("COMMIT")
        return True
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def opened_pages(conn, *, login, date) -> tuple:
    """(page slugs this login has a view of on `date`, sorted; epoch seconds of the
    first such view or None). The read side of `record_view`, for the close page's
    "Not opened" row and its read time: one reader's own views, nobody else's (a view
    with no recorded login is read only by a caller with none)."""
    login = None if login is None else (STRIP_RE.sub("", str(login))[:200] or None)
    rows = conn.execute("SELECT slug, MIN(at) AS first FROM views WHERE login IS ? AND date=? "
                        "GROUP BY slug ORDER BY slug", (login, date)).fetchall()
    return [r["slug"] for r in rows], (min(r["first"] for r in rows) if rows else None)


def views_listing(cfg, days=None, *, now=None) -> list:
    """Recorded page views as plain dicts, oldest first; `days` keeps only the
    last N days. The reading surface for other programs, as `listing` is for
    answers."""
    if days is not None and (isinstance(days, bool) or not isinstance(days, int)
                             or days < 1):
        raise ValueError(f"days must be a positive integer, got {days!r}")
    conn = connect(cfg, create=False)
    if conn is None:
        return []
    try:
        q, args = "SELECT at, login, date, slug FROM views", ()
        if days is not None:
            q, args = q + " WHERE at >= ?", ((now if now is not None else _now())
                                             - days * 86400,)
        return [{"date": r["date"], "page": r["slug"], "login": r["login"],
                 "at": datetime.fromtimestamp(r["at"]).astimezone().isoformat(
                     timespec="seconds")}
                for r in conn.execute(q + " ORDER BY id", args)]
    finally:
        conn.close()


def record_dwell(conn, *, login, date, slug, seconds, now=None) -> bool:
    """Append one reading-time row. Returns False (and writes nothing) when
    `seconds` is not an integer 0 to DWELL_MAX_SECONDS, when the same (login,
    date, slug, seconds) was recorded within DWELL_DEDUPE_SECONDS (a beacon sent
    twice), or when the table has taken DWELLS_PER_HOUR_MAX rows in the last
    hour. The check and the insert are one transaction."""
    if (isinstance(seconds, bool) or not isinstance(seconds, int)
            or not 0 <= seconds <= DWELL_MAX_SECONDS):
        return False
    at = now if now is not None else _now()
    login = None if login is None else (STRIP_RE.sub("", str(login))[:200] or None)
    conn.execute("BEGIN IMMEDIATE")
    try:
        dup = conn.execute(
            "SELECT 1 FROM dwell WHERE login IS ? AND date=? AND slug=? AND seconds=? "
            "AND at > ? LIMIT 1",
            (login, date, slug, seconds, at - DWELL_DEDUPE_SECONDS)).fetchone()
        recent = conn.execute("SELECT COUNT(*) FROM dwell WHERE at > ?",
                              (at - 3600,)).fetchone()[0]
        if dup or recent >= DWELLS_PER_HOUR_MAX:
            conn.execute("ROLLBACK")
            return False
        conn.execute("INSERT INTO dwell(at, login, date, slug, seconds) VALUES (?,?,?,?,?)",
                     (at, login, date, slug, seconds))
        conn.execute("COMMIT")
        return True
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def dwell_listing(cfg, days=None, *, now=None) -> list:
    """Recorded reading time as plain dicts, oldest first; `days` keeps only the
    last N days. Rows are `{date, page, login, at, seconds}`."""
    if days is not None and (isinstance(days, bool) or not isinstance(days, int)
                             or days < 1):
        raise ValueError(f"days must be a positive integer, got {days!r}")
    conn = connect(cfg, create=False)
    if conn is None:
        return []
    try:
        q, args = "SELECT at, login, date, slug, seconds FROM dwell", ()
        if days is not None:
            q, args = q + " WHERE at >= ?", ((now if now is not None else _now())
                                             - days * 86400,)
        return [{"date": r["date"], "page": r["slug"], "login": r["login"],
                 "at": datetime.fromtimestamp(r["at"]).astimezone().isoformat(
                     timespec="seconds"),
                 "seconds": r["seconds"]}
                for r in conn.execute(q + " ORDER BY id", args)]
    finally:
        conn.close()

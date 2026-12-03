"""D43: inline buttons, the one inbound path, and the protocol it speaks.

A task may declare `actions`. Each delivered item then carries one button per
action, and a tap comes back to `curated-digest callbacks`, which runs the
operator's handler with ids from this module's table, never with anything
Telegram sent.

The button's callback data is `<task code>|<action id>|<token>`:

  task code  6 hex of sha256(task id). A cross-check, not an authority: the
             token row names the task, and a code that disagrees with it is
             treated as an unknown token.
  action id  as declared in the task file (ACTION_ID_RE), at most 16 chars.
  token      8 random hex, minted per delivered item, mapped here to
             (task, source, item, title). Expires after TOKEN_TTL.

Worst case 6 + 1 + 16 + 1 + 8 = 32 bytes, inside Telegram's 64-byte limit
whatever the task id is. Callback data is parsed by one anchored regex; any
other shape is refused before the database is consulted.
"""
import hashlib
import re
import secrets
import sqlite3
import time

ACTION_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,15}$")
LABEL_MAX = 16
MAX_ACTIONS = 4
TOKEN_TTL = 14 * 86400          # a button older than this answers "expired"
TOKEN_KEEP = 60 * 86400         # rows are pruned well after they stop working
DUPLICATE_WINDOW = 24 * 3600    # a repeat tap inside this does not re-run
# Used with fullmatch only: `$` would also accept a trailing newline.
CALLBACK_RE = re.compile(r"([0-9a-f]{6})\|([a-z][a-z0-9_-]{0,15})\|([0-9a-f]{8})")
CALLBACK_MAX_BYTES = 64


def task_code(task_id: str) -> str:
    return hashlib.sha256(task_id.encode()).hexdigest()[:6]


def callback_data(task_id: str, action_id: str, token: str) -> str:
    data = f"{task_code(task_id)}|{action_id}|{token}"
    # Cannot fail for a validated action id; checked so a future change to the
    # format fails in tests rather than as a 400 from Telegram (and R14 holding
    # the digest back until someone notices).
    if len(data.encode()) > CALLBACK_MAX_BYTES or not CALLBACK_RE.fullmatch(data):
        raise ValueError(f"callback data out of format: {data!r}")
    return data


def parse_callback(data) -> tuple[str, str, str] | None:
    """(task code, action id, token), or None for anything else. Untrusted."""
    if not isinstance(data, str) or len(data.encode()) > CALLBACK_MAX_BYTES:
        return None
    m = CALLBACK_RE.fullmatch(data)
    return m.groups() if m else None


def _now() -> int:
    return int(time.time())


def mint_token(conn, task_id, source_id, item_id, title, *, now=None) -> str:
    """A fresh random token for one delivered item.

    Random rather than derived from the ids, so a button cannot be forged by
    someone who knows an item id (the sender allowlist is the first wall; this
    is the second). Minted before the send: a failed send leaves an unused
    row, which expires like any other. Inside a dry run it is rolled back with
    everything else (R46).
    """
    at = now if now is not None else _now()
    conn.execute("DELETE FROM action_tokens WHERE created_at < ?", (at - TOKEN_KEEP,))
    for _ in range(8):
        tok = secrets.token_hex(4)
        try:
            conn.execute(
                "INSERT INTO action_tokens(token, task_id, source_id, item_id, title, "
                "created_at) VALUES (?,?,?,?,?,?)",
                (tok, task_id, source_id, item_id, (title or "")[:300], at))
            return tok
        except sqlite3.IntegrityError:
            continue                # 32-bit collision with a live row: draw again
    raise RuntimeError("could not mint a unique action token")


def lookup_token(conn, token, code, *, now=None):
    """The token's row, or None when unknown, expired or not this task's."""
    at = now if now is not None else _now()
    row = conn.execute("SELECT * FROM action_tokens WHERE token=?", (token,)).fetchone()
    if row is None or at - row["created_at"] > TOKEN_TTL:
        return None
    if task_code(row["task_id"]) != code:
        return None
    return row


def already_done(conn, token, action_id, *, now=None) -> bool:
    at = now if now is not None else _now()
    return conn.execute(
        "SELECT 1 FROM actions WHERE token=? AND action_id=? AND outcome='done' AND at >= ?",
        (token, action_id, at - DUPLICATE_WINDOW)).fetchone() is not None


def record(conn, outcome, *, update_id=None, token=None, task_id=None, item_id=None,
           action_id=None, sender=None, detail=None, now=None) -> None:
    conn.execute(
        "INSERT INTO actions(at, update_id, token, task_id, item_id, action_id, sender, "
        "outcome, detail) VALUES (?,?,?,?,?,?,?,?,?)",
        (now if now is not None else _now(), update_id, token, task_id, item_id,
         action_id, None if sender is None else str(sender), outcome,
         None if detail is None else str(detail)[:500]))

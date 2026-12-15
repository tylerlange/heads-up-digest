"""`curated-digest callbacks`, the poller for inline-button taps.

This is the only inbound path, and it is deliberately narrow (the rule against
bidirectional chat still holds for everything else):

  - It asks Telegram for `callback_query` updates only. Text messages are
    never requested, and anything that is not a callback query is skipped.
  - A tap counts only from the configured chat and, when
    TELEGRAM_ALLOWED_USER_ID is set, from that user. Anything else is
    recorded as `ignored` and not answered.
  - Callback data is untrusted. It must match one anchored regex, and its
    token is looked up in the engine's own table. The handler is given the
    task, action and item ids from that row, never a field from the tap.
  - The action must still be declared by the task file as it is now.
  - The handler is the operator's program, run as an argv list (no shell)
    with the R32 allowlisted environment and a timeout. No model is involved.
  - One run is bounded by a time budget under the one-minute timer, and holds
    a lock, so runs never overlap. There is no daemon.

The getUpdates offset is persisted before a tap is handled: at most once. A tap
lost to a crash is visible (no answer on the phone, tap again); a handler run
twice is not. Repeat taps on a button that already succeeded are answered
"already done" for 24 hours without running the handler again.
"""
import fcntl
import json
import os
import shlex
import subprocess
import time
import unicodedata
from pathlib import Path

from . import actions, config, store
from .channels import telegram
from .sources import shell

HANDLER_ENV = "CURATED_DIGEST_ACTION_HANDLER"
BUDGET_SECONDS = 50         # a run, under the one-minute timer
POLL_SECONDS = 40           # Telegram long-poll per getUpdates call
HTTP_GRACE = 8              # socket timeout beyond the long poll
HANDLER_TIMEOUT = 30
ANSWER_CHARS = 60
# A long poll that returns at once with nothing (a proxy, a misbehaving API)
# must not turn the budget into a busy loop against Telegram.
MIN_CALL_SECONDS = 1.0
MAX_CALLS = 30
OFFSET_KEY = "telegram_update_offset"


def _get_offset(conn):
    r = conn.execute("SELECT value FROM kv WHERE key=?", (OFFSET_KEY,)).fetchone()
    return int(r["value"]) if r else None


def _set_offset(conn, value):
    conn.execute("INSERT INTO kv(key, value) VALUES (?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (OFFSET_KEY, str(int(value))))


def handler_argv(env=None) -> list | None:
    """The handler as an argv list. Split with shlex, never given to a shell; a
    relative program path is resolved against the config home."""
    raw = (env if env is not None else os.environ).get(HANDLER_ENV, "").strip()
    if not raw:
        return None
    argv = shlex.split(raw)
    prog = Path(argv[0]).expanduser()
    if not prog.is_absolute():
        prog = config.config_home() / prog
    return [str(prog), *argv[1:]]


def _handler_env() -> dict:
    # R32: the same allowlist as a shell check, plus where the instance lives.
    env = shell._env()
    env["CURATED_DIGEST_HOME"] = str(config.config_home())
    return env


def _first_line(text) -> str:
    for ln in (text or "").splitlines():
        ln = "".join(c for c in ln if unicodedata.category(c)[0] != "C").strip()
        if ln:
            return ln[:ANSWER_CHARS]
    return ""


def run_handler(argv, task_id, action_id, item_id, *, runner=subprocess.run,
                timeout=HANDLER_TIMEOUT) -> tuple[str, str]:
    """(outcome, answer text). outcome is `done` or `failed`."""
    try:
        p = runner([*argv, task_id, action_id, item_id], shell=False,
                   cwd=str(config.config_home()), env=_handler_env(),
                   stdin=subprocess.DEVNULL, capture_output=True, text=True,
                   timeout=timeout)
    except subprocess.TimeoutExpired:
        return "failed", "timed out"
    except OSError as e:
        return "failed", _first_line(f"handler could not run: {e.strerror or e}")
    first = _first_line(p.stdout)
    if p.returncode == 0:
        return "done", first or "done"
    return "failed", first or "failed"


class _Poller:
    def __init__(self, conn, api, tasks, chat_id, allowed_user, argv, runner, now):
        self.conn, self.api, self.tasks = conn, api, tasks
        self.chat_id, self.allowed_user = str(chat_id), allowed_user
        self.argv, self.runner, self.now = argv, runner, now
        self.taps, self.errors = [], []

    def answer(self, cq, text):
        try:
            self.api("answerCallbackQuery",
                     {"callback_query_id": str(cq.get("id", "")), "text": text}, 15)
        except telegram.DeliveryError as e:
            self.errors.append(str(e)[:200])

    def handle(self, update):
        cq = update.get("callback_query")
        if not isinstance(cq, dict):
            return                                   # not a tap; never handled
        uid = update.get("update_id")
        sender = (cq.get("from") or {}).get("id")
        chat = ((cq.get("message") or {}).get("chat") or {}).get("id")
        at = int(self.now())

        def rec(outcome, **kw):
            actions.record(self.conn, outcome, update_id=uid, sender=sender,
                           now=at, **kw)
            self.taps.append(outcome)

        if str(chat) != self.chat_id or (self.allowed_user
                                         and str(sender) != str(self.allowed_user)):
            rec("ignored", detail="sender not allowed")
            return
        parsed = actions.parse_callback(cq.get("data"))
        if parsed is None:
            rec("invalid", detail="malformed callback data")
            self.answer(cq, "expired")
            return
        code, action_id, token = parsed
        row = actions.lookup_token(self.conn, token, code, now=at)
        if row is None:
            rec("expired", token=token, action_id=action_id)
            self.answer(cq, "expired")
            return
        ids = dict(token=token, task_id=row["task_id"], item_id=row["item_id"],
                   action_id=action_id)
        task = self.tasks.get(row["task_id"])
        if task is None or action_id not in {a.id for a in task.actions}:
            rec("refused", detail="action not declared by the task", **ids)
            self.answer(cq, "not available")
            return
        if actions.already_done(self.conn, token, action_id, now=at):
            rec("duplicate", **ids)
            self.answer(cq, "already done")
            return
        if not self.argv:
            rec("refused", detail=f"{HANDLER_ENV} is not set", **ids)
            self.answer(cq, "not configured")
            return
        outcome, text = run_handler(self.argv, row["task_id"], action_id,
                                    row["item_id"], runner=self.runner)
        rec(outcome, detail=text, **ids)
        self.answer(cq, text)


def _lock(path):
    fh = open(path, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    return fh


def poll(conn, *, api=None, tasks=None, budget=BUDGET_SECONDS,
         runner=subprocess.run, clock=time.monotonic, now=time.time,
         sleep=time.sleep) -> dict:
    """One bounded run. Returns a summary; `error` is set when getUpdates failed."""
    store.ensure_schema(conn)
    vals = telegram.settings()
    token, chat_id = vals.get("TELEGRAM_BOT_TOKEN"), vals.get("TELEGRAM_CHAT_ID")
    if config.is_placeholder(token) or config.is_placeholder(chat_id):
        return {"action": "callbacks", "error": "TELEGRAM_BOT_TOKEN and "
                f"TELEGRAM_CHAT_ID must be set in {telegram.ENV_FILE}"}
    allowed = vals.get("TELEGRAM_ALLOWED_USER_ID")
    allowed = None if config.is_placeholder(allowed) else allowed
    if api is None:
        def api(method, fields, timeout):
            return telegram.call(token, method, fields, timeout)
    if tasks is None:
        from . import task as task_mod
        loaded, _errors = task_mod.load_all(config.tasks_dir())
        tasks = {t.id: t for t in loaded}

    p = _Poller(conn, api, tasks, chat_id, allowed, handler_argv(), runner, now)
    start, calls, seen = clock(), 0, 0
    while calls < MAX_CALLS:
        remaining = budget - (clock() - start)
        wait = int(min(POLL_SECONDS, remaining - HTTP_GRACE))
        if wait < 1:
            break
        fields = {"timeout": wait,
                  "allowed_updates": json.dumps(["callback_query"])}
        offset = _get_offset(conn)
        if offset is not None:
            fields["offset"] = offset
        began = clock()
        try:
            updates = api("getUpdates", fields, wait + HTTP_GRACE) or []
        except telegram.DeliveryError as e:
            return {"action": "callbacks", "calls": calls, "updates": seen,
                    "taps": p.taps, "error": str(e)[:300]}
        calls += 1
        for u in sorted((u for u in updates if isinstance(u, dict)
                         and isinstance(u.get("update_id"), int)),
                        key=lambda u: u["update_id"]):
            seen += 1
            _set_offset(conn, u["update_id"] + 1)    # at most once: before handling
            p.handle(u)
        if not updates and clock() - began < MIN_CALL_SECONDS:
            sleep(MIN_CALL_SECONDS)
    out = {"action": "callbacks", "calls": calls, "updates": seen, "taps": p.taps}
    if p.errors:
        out["answer_errors"] = p.errors
    return out


def main(budget=BUDGET_SECONDS) -> dict:
    from . import ledger
    lock = _lock(config.state_dir() / "callbacks.lock")
    if lock is None:
        return {"action": "callbacks", "busy": True}
    try:
        with ledger.connect() as conn:
            return poll(conn, budget=budget)
    finally:
        lock.close()

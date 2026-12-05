"""R37/R38/R39/R42b: is curated-digest actually working?

The hard part is the watchdog paradox. Telegram is the notification channel, so
if curated-digest dies, silence means either "nothing was worth sending" — the normal
outcome — or "the whole pipeline is dead". Those must not look the same.

The answer is an external dead-man's switch on a *different failure domain*:
a healthy tick pings an external dead-man's-switch service, which alerts by
email (or any route other than the delivery channel) if the ping stops.
Absence of the ping is the alarm, and email is deliberately the one thing the
Telegram consolidation does not absorb.

Nothing in this file calls a model. R42b: machine facts are deterministic, and
an alert about the pipeline being broken must still work when the pipeline is
broken.
"""
import os
import urllib.error
import urllib.request
from pathlib import Path

from . import config, store, task as taskmod

ENV_FILE = config.env_file("curated-digest.env", "CURATED_DIGEST_ENV")


def _ping_url() -> str | None:
    if os.environ.get("CURATED_DIGEST_HC_PING_URL"):
        return os.environ["CURATED_DIGEST_HC_PING_URL"]
    try:
        for line in ENV_FILE.read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "CURATED_DIGEST_HC_PING_URL":
                return v.strip().strip('"').strip("'") or None
    except OSError:
        pass
    return None


def _interval_seconds(schedule: str) -> int:
    p = taskmod.parse_schedule(schedule)
    return p["seconds"] if p["kind"] == "every" else 86400


def _stuck_tasks(conn) -> list[dict]:
    """Tasks whose newest unit is stuck. Only the newest: an older stuck unit
    that a later run superseded is history, not a current fault. Without this
    a stuck task was silent until stale_tasks fired after 3x its interval
    (D38)."""
    rows = conn.execute(
        """SELECT u.job_id, u.attempts, u.last_error FROM units u
           WHERE u.job_id LIKE 'task:%' AND u.status='stuck'
             AND u.rowid = (SELECT u2.rowid FROM units u2
                            WHERE u2.job_id=u.job_id
                            ORDER BY u2.created_at DESC, u2.rowid DESC LIMIT 1)
           ORDER BY u.job_id""").fetchall()
    return [{"task_id": r["job_id"][len("task:"):], "attempts": r["attempts"],
             "last_error": r["last_error"] or ""} for r in rows]


def _billing(conn) -> list[str]:
    """Task ids with a unit currently waiting on a billing wall. Nothing the
    harness does can clear this one, so it is reported rather than waited out
    silently."""
    rows = conn.execute(
        "SELECT DISTINCT job_id FROM units "
        "WHERE status='rate_limited' AND limit_kind='billing' ORDER BY job_id"
    ).fetchall()
    return [r["job_id"].removeprefix("task:") for r in rows]


def _inbox_orphans(tasks) -> list[str]:
    """D46: inbox directories holding entries that no loaded task reads. A
    producer writing into a name nobody delivers is the same silent failure as
    a typo in the task file, and from the producer's side it looks like it
    worked. Only a directory with a *.json counts: an empty one is a producer
    that resolved everything."""
    read = {s.locator for t in tasks for s in t.sources
            if getattr(s, "type", "") == "inbox"}
    root = config.inbox_dir()
    try:
        names = sorted(p.name for p in root.iterdir() if p.is_dir())
    except OSError:
        return []
    return [n for n in names if n not in read
            and any(not f.name.startswith(".") for f in (root / n).glob("*.json"))]


def check(conn, tasks) -> dict:
    """Machine facts only. No model, no judgment."""
    store.ensure_schema(conn)
    intervals, source_intervals = {}, {}
    owner = taskmod.bundle_of(tasks)
    for t in tasks:
        schedule = t.schedule
        if schedule == taskmod.BUNDLED:
            # D45: a member runs when its bundle does. One no bundle lists is
            # a task error (load_all), not a health fact.
            if t.id not in owner:
                continue
            schedule = owner[t.id].schedule
        try:
            intervals[t.id] = _interval_seconds(schedule)
        except Exception:
            continue        # a broken schedule is a task error, not a health fact
        for s in t.sources:
            # The most forgiving reader wins. A source read by both a 30m task
            # and a 6h one is only suspicious once even the slow reader should
            # have seen something; taking the fast one instead would trade a
            # few hours of detection lag for false alarms, and a false alarm
            # here costs more than a late true one (R16).
            source_intervals[s.id] = max(source_intervals.get(s.id, 0),
                                         intervals[t.id])
    return {
        "broken_sources": [dict(r) for r in store.broken_sources(conn)],
        "unchanged_sources": store.unchanged_sources(conn, source_intervals),
        "stale_tasks": store.stale_tasks(conn, intervals),
        "stuck_tasks": _stuck_tasks(conn),
        "billing": _billing(conn),
        "integrity": store.integrity(conn),
        "inbox_orphans": _inbox_orphans(tasks),
    }


def is_healthy(report: dict) -> bool:
    return (not report["broken_sources"]
            and not report.get("unchanged_sources")
            and not report["stale_tasks"]
            and not report.get("stuck_tasks")
            and not report.get("billing")
            and not report.get("inbox_orphans")
            and report["integrity"] == "ok")


def ping(url=None, timeout=10) -> bool:
    """Only ever called when the report is clean. Pinging on a run that found
    problems would tell the watchdog everything is fine while it is not."""
    url = url or _ping_url()
    if not url:
        return False
    try:
        urllib.request.urlopen(url, timeout=timeout).read()
        return True
    except (urllib.error.URLError, TimeoutError, OSError):
        # A failed ping is not a curated-digest failure. The watchdog notices a missing
        # ping on its own — that is the entire design.
        return False


def _span(seconds: int) -> str:
    """Days once there is a day to report, hours before that. "0d" reads like a
    rounding error in an alert that is claiming a feed has gone quiet."""
    return f"{seconds // 86400}d" if seconds >= 86400 else f"{seconds // 3600}h"


def conditions(report: dict) -> list[tuple[str, str]]:
    """(stable_key, human_line). The key must not contain anything that changes
    run to run, or every tick looks like a brand new condition and the
    throttle never engages."""
    out = []
    if report["integrity"] != "ok":
        out.append(("integrity", f"store integrity: {report['integrity']}"))
    for s in report["broken_sources"]:
        out.append((f"source:{s['source_id']}",
                    f"{s['source_id']}: {s['consecutive_failures']} failed "
                    f"fetches — {(s.get('last_error') or '')[:80]}"))
    for s in report.get("unchanged_sources", []):
        # The key names the source only. Putting the duration in it would mint
        # a brand new condition every tick and the throttle would never engage.
        out.append((f"unchanged:{s['source_id']}",
                    f"{s['source_id']}: unchanged for {_span(s['unchanged_for'])} "
                    f"— may have stopped publishing"))
    for t in report["stale_tasks"]:
        out.append((f"stale:{t}", f"{t}: no output for 3x its schedule"))
    for t in report.get("stuck_tasks", []):
        # Key is the task only; the attempt count and error text change.
        err = " ".join((t["last_error"] or "").split())[-80:]
        out.append((f"stuck:{t['task_id']}",
                    f"{t['task_id']}: stuck after {t['attempts']} attempts — {err}"))
    if report.get("billing"):
        # The provider is not recorded on the unit, so the key is generic; one
        # condition however many tasks are waiting on it.
        out.append(("billing:generic",
                    "model provider billing error (402): payment or quota needs "
                    f"attention; affected: {', '.join(report['billing'])}"))
    for n in report.get("inbox_orphans", []):
        out.append((f"inbox-orphan:{n}",
                    f"{n}: inbox entries but no task reads them"))
    for e in report.get("broken_tasks", []):
        out.append((f"task:{e[:40]}", f"unloadable task: {e[:120]}"))
    return out


def render_alert(report: dict, throttle=None) -> str | None:
    """A template, not a model (R42b). This has to work when things are broken,
    which is exactly when a model call is least likely to succeed.

    `throttle` is a callable (key) -> (send, hours_broken). Without one every
    condition is reported, which is what the tests want and what a one-off
    `curated-digest health` should do.
    """
    lines = []
    for key, text in conditions(report):
        if throttle is None:
            lines.append(f"• {text}")
            continue
        send, hours = throttle(key)
        if send:
            lines.append(f"• {text}" + (f" (ongoing {hours}h)" if hours else ""))
    if not lines:
        return None
    return "\n".join(["curated-digest needs attention"] + lines)

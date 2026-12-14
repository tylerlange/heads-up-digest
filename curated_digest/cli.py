"""H16/H18: the CLI. Verbs are run, status, pause, resume, requeue, plus job
definition and submission, task commands, `notify` (D46), instance setup (init, check), the
inline-button poller (callbacks, D43) and the edition site (D47)."""
import argparse
import json
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

from . import config, ledger, runner


def _age(ts):
    if not ts:
        return "-"
    d = int(time.time()) - int(ts)
    for n, u in ((86400, "d"), (3600, "h"), (60, "m")):
        if abs(d) >= n:
            return f"{d // n}{u}"
    return f"{d}s"


def cmd_define(a):
    with ledger.connect() as c:
        ledger.define_job(c, a.job_id, a.cmd, a.verify, a.cwd, a.kind,
                          a.reset_repo, a.timeout)
    print(f"job {a.job_id} defined")


def cmd_submit(a):
    with ledger.connect() as c:
        print(ledger.submit(c, a.job_id, a.run_id))


def cmd_run(a):
    if a.drain:                                     # D40
        res = runner.drain(budget_seconds=a.budget)
    else:
        res = runner.tick()
    print(json.dumps(res))
    return 0


def cmd_status(a):
    cfg = config.load()
    with ledger.connect() as c:
        counts = ledger.counts(c)
        print("paused" if runner.paused() else "active", "| " + "  ".join(
            f"{k}={v}" for k, v in counts.items() if v or k in ("pending", "running")))
        # H13a: waiting is shown as information, never as something to act on.
        for r in c.execute(
                "SELECT * FROM units WHERE status='rate_limited' "
                "ORDER BY resume_after").fetchall():
            when = time.strftime("%H:%M", time.localtime(r["resume_after"]))
            print(f"  waiting  {r['job_id']}/{r['run_id']}  "
                  f"{r['limit_kind']} until {when} (auto-resumes)")
        for r in c.execute(
                "SELECT * FROM units WHERE status IN ('stuck','failed') "
                "ORDER BY completed_at DESC LIMIT 20").fetchall():
            print(f"  NEEDS YOU  {r['job_id']}/{r['run_id']}  "
                  f"attempts={r['attempts']}  {(r['last_error'] or '')[:120]}")
        spent = c.execute("SELECT COALESCE(SUM(cost_usd),0) s FROM units").fetchone()["s"]
        if spent:
            print(f"  spend: ${spent:.2f} total "
                  f"(ceiling ${cfg['spend']['ceiling_usd_per_run']:.2f}/run)")


def _tasks_dir():
    from . import setup
    return str(setup.require_tasks_dir())


def cmd_task_list(a):
    from . import store, task
    tasks, errors = task.load_all(_tasks_dir())
    with ledger.connect() as c:
        store.ensure_schema(c)
        owner = task.bundle_of(tasks)
        for t in tasks:
            lr = store.last_run(c, t.id)
            due = task.is_due(t.schedule, lr, time.time(), window=t.window)
            # D45: a member is never due itself; say which bundle runs it.
            state = (f"in {owner[t.id].id}" if t.schedule == task.BUNDLED and t.id in owner
                     else "DUE" if due else "waiting")
            model = f"bundle of {len(t.members)}" if t.kind == "bundle" else t.model
            print(f"  {t.id:<24} {t.schedule:<16} {model:<28} {state}")
    # R9: broken tasks are surfaced, never silently skipped.
    for e in errors:
        print(f"  BROKEN  {e}")


def cmd_task_run(a):
    from . import dispatch, store, task
    tasks, errors = task.load_all(_tasks_dir())
    found = [t for t in tasks if t.id == a.task_id]
    if not found:
        print(json.dumps({"error": f"no such task: {a.task_id}",
                          "broken": [str(e) for e in errors]}))
        return 1

    t = found[0]
    if a.model:
        # R8 applies to an override exactly as it applies to the file: a bare
        # model name is refused rather than resolved against some default.
        if not task.valid_model(a.model):
            print(json.dumps(
                {"error": f"--model {a.model!r} must be 'provider:model' "
                         f"or {task.VERBATIM_MODEL!r}"}))
            return 2
        # In-memory only, for this one invocation. Nothing writes it back to
        # the YAML or to the store, so trying a model here cannot silently
        # become the model every scheduled run afterwards uses.
        t = replace(t, model=a.model)

    if t.kind == "bundle" and a.model:
        print(json.dumps({"error": "--model does not apply to a bundle; each "
                                   "member names its own (D45)"}))
        return 2

    from .providers import ProviderError, RateLimited
    try:
        with ledger.connect() as c:
            if t.kind == "bundle":
                # D45. Problems are reported in the message and by `check`;
                # they never stop the members that did load.
                members, problems = task.bundle_members(t, tasks)
                res = dispatch.run_bundle(c, t, members, problems=problems,
                                          dry_run=a.dry_run)
                if not a.dry_run:
                    # A member's runs are its bundle's, so R37's staleness
                    # check sees a member that stopped running.
                    for m in members:
                        if res["members"][m.id]["outcome"] != "rate_limited":
                            store.record_run(c, m.id)
            else:
                res = dispatch.run_task(c, t, dry_run=a.dry_run)
            if not a.dry_run:
                store.record_run(c, t.id)
    except RateLimited as e:
        # A traceback is an exit 1, which the harness counts as an ordinary
        # failure: three attempts, then stuck (D38). Report it through the
        # sidecar (H8) and exit EX_TEMPFAIL so the unit yields instead. Run by
        # hand there is no sidecar, so the JSON on stdout is the whole report.
        report = {"task": t.id, "outcome": "rate_limited",
                  "limit_kind": e.kind, "resume_after": e.resume_after}
        path = os.environ.get(runner.RESULT_ENV)
        if path:
            Path(path).write_text(json.dumps(report))
        print(json.dumps(report))
        return 75
    except ProviderError as e:
        # A missing or placeholder credential is a setup problem: say what to
        # fix instead of printing a traceback. Exit non-zero so the harness
        # still counts it as a failed run.
        print(json.dumps({"task": t.id, "outcome": "provider_error",
                          "error": str(e)[:500],
                          "fix": "run `bin/curated-digest check`"}))
        return 1
    if a.dry_run and res.get("artifact"):
        print(res["artifact"])
        # D43: the keyboard, as rows of labels. Callback data is never printed.
        for row in res.get("buttons") or ():
            print("  ".join(f"[{label}]" for label, _ in row))
        print("---")
    print(json.dumps({k: v for k, v in res.items() if k not in ("artifact", "buttons")}))
    return 0


def cmd_task_sent(a):
    """Read back what the digest actually said.

    The reason this subcommand exists rather than leaving people to open the
    sqlite file: an archive nobody can read at a glance is one nobody consults,
    and the whole point of keeping it is reviewing the voice after a prompt or
    criteria change.
    """
    from . import store
    with ledger.connect() as c:
        store.ensure_schema(c)
        rows = store.deliveries(c, task_id=a.task_id, limit=a.limit)

    if a.json:
        print(json.dumps([dict(r) for r in rows], indent=2))
        return 0
    if not rows:
        print("nothing delivered yet")
        return 0
    for r in rows:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["sent_at"]))
        print(f"--- {when}  {r['task_id']}  ({r['kind']})")
        print(r["body"])
        print()
    return 0


def cmd_dispatch(a):
    """Submit a harness unit for every task that is due.

    Deliberately does no work itself: the harness owns execution, so a task
    inherits crash-resume, rate-limit yielding and the pause flag for free.
    That is the whole reason the harness was built first.
    """
    from . import store, task
    tasks, errors = task.load_all(_tasks_dir())
    submitted = []
    with ledger.connect() as c:
        store.ensure_schema(c)
        swept = _sweep(c, tasks, errors)
        for t in tasks:
            job_id = f"task:{t.id}"
            ledger.define_job(
                c, job_id, f"{config.REPO}/bin/curated-digest task run {t.id}",
                cwd=str(config.REPO), timeout_s=1800)
            now = time.time()
            if not task.is_due(t.schedule, store.last_run(c, t.id), now,
                               window=t.window):
                continue
            # last_run is only recorded on success, so a unit that went stuck
            # leaves the task looking due on every tick and would be resubmitted
            # forever (D38). A stuck unit from this cycle holds the task until
            # the next occurrence; `requeue` (H14) is the human override.
            newest = c.execute(
                "SELECT status, created_at FROM units WHERE job_id=? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1", (job_id,)).fetchone()
            if (newest and newest["status"] == "stuck"
                    and newest["created_at"] >= task.cycle_start(t.schedule, now)):
                continue
            # Never queue a second unit for a task already waiting to run —
            # a rate-limited task would otherwise pile up one unit per tick.
            busy = c.execute(
                "SELECT 1 FROM units WHERE job_id=? AND status IN "
                "('pending','running','rate_limited')", (job_id,)).fetchone()
            if busy:
                continue
            # D40: urgent units claim before older digests in a drain.
            submitted.append({"task": t.id, "run_id": ledger.submit(
                c, job_id, priority=task.PRIORITY[t.urgency])})
    print(json.dumps({"submitted": submitted, "swept": swept,
                      "broken": [str(e) for e in errors]}))
    return 0


def _sweep(c, tasks, errors) -> int:
    """Retention runs here because this is the one verb that both runs every
    tick and already knows which task reads which source — the store cannot
    work that out on its own without importing the task layer.

    A task file that failed to load contributes no sources, so its feeds would
    look unread and its undelivered items would be swept while the only thing
    wrong is a typo someone has not fixed yet. Skipping the sweep entirely
    until every task loads costs nothing but disk; `curated-digest health` already
    reports the broken file, so this cannot hide indefinitely.
    """
    from . import store
    if errors:
        return 0
    readers = {}
    for t in tasks:
        for src in t.sources:
            readers.setdefault(src.id, []).append(t.id)
    return store.sweep_items(c, readers)


def cmd_init(a):
    from . import setup
    return setup.init(a.task, a.id)


def cmd_demo(a):
    from . import demo
    return demo.run()


def cmd_check(a):
    from . import setup
    r = setup.check()
    print(f"config home: {config.config_home()}\ntasks:       {config.tasks_dir()}\n"
          f"state:       {config.state_dir()}")
    for e in r.errors:
        print(f"ERROR  {e}")
    for w in r.warnings:
        print(f"WARN   {w}")
    print("OK" if r.ok else "FAILED")
    return 0 if r.ok else 1


def cmd_health(a):
    """R39: the tick calls this. A clean report pings the external watchdog;
    a dirty one alerts and deliberately does NOT ping, so the watchdog also
    fires if curated-digest is too broken to alert."""
    from . import health, store, task
    tasks, errors = task.load_all(_tasks_dir())
    with ledger.connect() as c:
        report = health.check(c, tasks)
    report["broken_tasks"] = [str(e) for e in errors]

    with ledger.connect() as c:
        store.ensure_schema(c)
        keys = {k for k, _ in health.conditions(report)}
        # A resolved condition forgets its history, so a recurrence later is
        # reported as new rather than folded into the old escalation.
        for row in c.execute("SELECT key FROM alerts").fetchall():
            if row["key"] not in keys:
                store.clear_alert(c, row["key"])
        throttle = ((lambda k: store.should_alert(c, k)) if a.notify else None)
        alert = health.render_alert(report, throttle)

    if alert and a.notify:
        from .channels import telegram as ch
        from .renderers import Artifact
        try:
            ch.send(Artifact(alert))
        except Exception as e:
            report["alert_error"] = str(e)[:200]

    # The ping is driven by the report, NEVER by whether an alert was sent.
    # Those came apart when a condition was throttled: `alert` is None between
    # repeats, which the old `elif not alert` read as healthy and pinged — so
    # during a real outage curated-digest told the dead-man's switch everything was fine,
    # which is the one thing the watchdog exists to prevent.
    if health.is_healthy(report):
        report["pinged"] = health.ping()

    print(json.dumps(report, default=str))
    return 0


def cmd_callbacks(a):
    """D43: answer inline-button taps for up to --budget seconds, then exit.
    Run by its own one-minute timer; a run that finds another holding the lock
    exits 0 at once."""
    from . import callbacks
    res = callbacks.main(budget=a.budget)
    print(json.dumps(res))
    return 1 if res.get("error") else 0


def cmd_notify(a):
    """D46: leave a notification in the inbox for a task to deliver. Writes a
    file and nothing else: no credential, no provider, no channel, which is the
    point of routing a script's alerts through here."""
    from .sources import inbox
    res = {"source": a.source, "key": a.key}
    try:
        if a.resolve:
            res.update(ok=True, action="resolved",
                       removed=inbox.resolve_entry(a.source, a.key))
        else:
            if a.title is None:
                raise inbox.NotifyError("--title is required (or use --resolve)")
            expires = a.expires
            if a.ttl is not None:
                if a.ttl <= 0:
                    raise inbox.NotifyError("--ttl must be positive")
                expires = int(time.time()) + a.ttl
            path = inbox.write_entry(a.source, a.key, title=a.title,
                                     body=a.body or "", link=a.link or "",
                                     expires=expires, tier=a.tier)
            res.update(ok=True, action="written", path=path)
    except inbox.NotifyError as e:
        res.update(ok=False, error=str(e))
        print(json.dumps(res))
        return 2
    print(json.dumps(res))
    return 0


def _edition_config():
    """(cfg, errors) for the edition commands; prints problems to stderr."""
    from .edition import channels
    cfg, errors = channels.load()
    for e in errors:
        print(f"ERROR  {e}", file=sys.stderr)
    return cfg, errors


def cmd_edition_build(a):
    """D47: write, store, render, publish. Exit 0 only if no channel is stale
    or unavailable; those still publish (R36: shown on the page, and here). A
    channel that sat out (D63) is an explicit decision, not a failure: it is
    listed with its reason in the summary and does not change the exit code."""
    from .edition import answers, build, publish, site
    cfg, errors = _edition_config()
    if cfg is None or errors:
        return 2
    try:
        day = build.parse_date(a.date or time.strftime("%Y-%m-%d"))
        summary = build.build(day, cfg=cfg)
        # D48: tokens only for cards that validated in this build, and only
        # when the site is actually published; --no-publish mints nothing.
        if not cfg.answers_url:
            summary["answers"] = "disabled"
        elif a.no_publish:
            summary["answers"] = "not minted (--no-publish)"
        else:
            summary["answers"] = answers.mint_for_build(cfg, day, summary["ok"])
        if not a.no_publish:
            lookup = answers.token_lookup(cfg)
            try:
                files = site.render(build.editions_root(cfg) / day, cfg.theme,
                                    answers_base=cfg.answers_url, token_for=lookup,
                                end_feedback=cfg.end_feedback, views=cfg.views)
            finally:
                lookup.close()
            publish.publish(files, cfg.site_dir)
            _warn_feedback_cap(cfg, day)
    except (ValueError, OSError, publish.PublishError) as e:
        print(f"ERROR  {e}", file=sys.stderr)
        return 2
    print(json.dumps(summary))
    return 1 if summary["stale"] or summary["unavailable"] else 0


def _warn_feedback_cap(cfg, day):
    """D70/D71: the end page holds twelve channel buttons. More overflow the
    screen, so say so (and carry on: the pages still work)."""
    from .edition import answers, build
    if not (cfg.end_feedback and cfg.answers_url):
        return
    channels = build.read_manifest(cfg, day).get("channels", [])
    over = answers.feedback_overflow(channels)
    if over:
        n = over + answers.FEEDBACK_MAX_CHANNELS
        print(f"WARN  the end page has {n} channel buttons, {over} more than the "
              f"{answers.FEEDBACK_MAX_CHANNELS} that fit the screen (D70). Set "
              "`end_feedback: false` in the channel file of any channel that should "
              "not be an answer.", file=sys.stderr)


def cmd_edition_render(a):
    """D47: re-render a stored edition. No writer runs, so a design change is
    tried without rebuilding content."""
    from .edition import answers, build, publish, site
    cfg, _errors = _edition_config()
    if cfg is None:
        return 2
    try:
        day = build.parse_date(a.date) if a.date else build.latest_date(cfg)
        if not day or day not in build.dates(cfg):
            print(f"ERROR  no stored edition for {a.date or 'any date'}", file=sys.stderr)
            return 2
        theme = Path(a.theme).expanduser() if a.theme else cfg.theme
        out = Path(a.out).expanduser() if a.out else cfg.site_dir
        lookup = answers.token_lookup(cfg)        # D48: finds tokens, never mints
        try:
            files = site.render(build.editions_root(cfg) / day, theme,
                                answers_base=cfg.answers_url, token_for=lookup,
                                end_feedback=cfg.end_feedback, views=cfg.views)
        finally:
            lookup.close()
        publish.publish(files, out)
        _warn_feedback_cap(cfg, day)
    except (ValueError, OSError, publish.PublishError) as e:
        print(f"ERROR  {e}", file=sys.stderr)
        return 2
    print(json.dumps({"date": day, "theme": str(theme), "out": str(out)}))
    return 0


def cmd_edition_check(a):
    from .edition import channels
    cfg, errors = channels.load()
    print(f"edition dir: {config.edition_dir()}")
    for e in errors:
        print(f"ERROR  {e}")
    if cfg:
        print(f"channels:    {', '.join(c.id for c in cfg.channels) or '-'}")
        print(f"answers:     {cfg.answers_url or 'disabled'}")
        if cfg.end_feedback:
            print("end page:    feedback ask on")
    print("OK" if not errors else "FAILED")
    return 0 if not errors else 1


def cmd_edition_answers_serve(a):
    """D48: the answer service. Loopback only unless told otherwise."""
    from .edition import serve
    cfg, _errors = _edition_config()
    if cfg is None:
        return 2
    try:
        srv = serve.make_server(cfg, bind=a.bind or serve.DEFAULT_BIND, port=a.port, prefix=a.prefix,
                                allow_non_loopback=a.allow_non_loopback)
    except (ValueError, OSError) as e:
        print(f"ERROR  {e}", file=sys.stderr)
        return 2
    if not cfg.answers_url:
        print("answers: answers_url is unset, so no page links here", file=sys.stderr)
    print(f"answers: listening on {srv.server_address[0]}:{srv.server_address[1]}"
          f"{srv.prefix}/ (handler: {'set' if srv.argv else 'none, recording only'}; "
          f"identity check: {'on' if srv.allowed else 'off'})", file=sys.stderr)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


def cmd_edition_answers_list(a):
    """D48: recorded answers, so other programs never open the database."""
    from .edition import answers, build
    cfg, _errors = _edition_config()
    if cfg is None:
        return 2
    try:
        rows = answers.listing(cfg, build.parse_date(a.date) if a.date else None,
                               include_cleared=a.include_cleared)
    except ValueError as e:
        print(f"ERROR  {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(rows))
    else:
        for r in rows:
            print(f"{r['date']}  {r['channel']}  {r['ask_id']}  {r['answer']}  "
                  f"{r['outcome']}  {r['at']}")
    return 0


def cmd_edition_answers_mint_external(a):
    """D72: one-tap tokens for asks that no card declares. Reads a JSON list of
    asks, validates them all as a card's asks are, and mints in one transaction.
    Prints {"<ask id>": "<token>" | null} (null: already answered). Exit 2 and
    nothing minted on any problem."""
    import sqlite3
    from .edition import answers, build, card
    cfg, _errors = _edition_config()
    if cfg is None:
        return 2

    def refuse(msg):
        print(f"ERROR  {msg}", file=sys.stderr)
        return 2

    try:
        day = build.parse_date(a.date)
    except ValueError as e:
        return refuse(e)
    if not cfg.answers_url:
        return refuse("answers_url is unset, so no tokens are minted")
    if a.channel not in cfg.external_asks:
        return refuse(f"channel {a.channel!r} is not listed in external_asks in edition.yaml")
    try:
        with open(Path(a.file).expanduser(), "rb") as f:
            raw = f.read(answers.EXTERNAL_MAX_BYTES + 1)
    except OSError as e:
        return refuse(f"cannot read {a.file}: {e}")
    if len(raw) > answers.EXTERNAL_MAX_BYTES:
        return refuse(f"{a.file} is over {answers.EXTERNAL_MAX_BYTES // 1024} KiB")
    try:
        items = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        return refuse(f"{a.file} is not JSON: {e}")
    if not isinstance(items, list) or not items:
        return refuse("the file must be a non-empty JSON list of asks")
    if len(items) > answers.EXTERNAL_MAX_ASKS:
        return refuse(f"{len(items)} asks, limit {answers.EXTERNAL_MAX_ASKS}")
    try:
        asks = [card.external_ask(it, f"asks[{i}]") for i, it in enumerate(items)]
        tokens = answers.mint_external(cfg, day, a.channel, asks)
    except (ValueError, OSError, sqlite3.Error) as e:      # card.CardError is a ValueError
        return refuse(e)
    print(json.dumps(tokens))
    return 0


def cmd_edition_dwell_list(a):
    """D73: recorded reading time, so other programs never open the database."""
    from .edition import answers
    cfg, _errors = _edition_config()
    if cfg is None:
        return 2
    try:
        rows = answers.dwell_listing(cfg, a.days)
    except ValueError as e:
        print(f"ERROR  {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(rows))
    else:
        for r in rows:
            print(f"{r['at']}  {r['date']}  {r['page']}  {r['seconds']}s  {r['login'] or '-'}")
    return 0


def cmd_edition_views_list(a):
    """D69: recorded page views, so other programs never open the database."""
    from .edition import answers
    cfg, _errors = _edition_config()
    if cfg is None:
        return 2
    try:
        rows = answers.views_listing(cfg, a.days)
    except ValueError as e:
        print(f"ERROR  {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(rows))
    else:
        for r in rows:
            print(f"{r['at']}  {r['date']}  {r['page']}  {r['login'] or '-'}")
    return 0


def cmd_edition_init(a):
    """Writes a fictional sample. Never overwrites a file that exists."""
    from .edition import sample
    root = config.edition_dir()
    wanted = {root / "edition.yaml": sample.EDITION_YAML}
    for cid, text in sample.CHANNELS.items():
        wanted[root / "channels" / f"{cid}.yaml"] = text
        wanted[root / "cards" / f"{cid}.json"] = sample.card_json(cid)
    for rel, text in sample.MODEL_CHANNEL.items():
        wanted[root / rel] = text
    for path, text in wanted.items():
        if path.exists():
            print(f"exists   {path}")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"created  {path}")
    return 0


def cmd_pause(a):
    config.pause_flag().write_text(f"{a.reason or 'manual'}\n")
    print("paused — no new work will be claimed; work in flight continues")


def cmd_resume(a):
    config.pause_flag().unlink(missing_ok=True)
    print("resumed")


def cmd_requeue(a):
    with ledger.connect() as c:
        print(f"requeued {ledger.requeue(c, a.job_id, a.run_id)}")


def cmd_events(a):
    with ledger.connect() as c:
        for r in c.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?",
                           (a.limit,)).fetchall():
            print(f"{_age(r['at']):>5} ago  {r['kind']:<16} "
                  f"{r['job_id'] or '-'}/{r['run_id'] or '-'}  {r['detail'] or ''}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="curated-digest", description="curated-digest harness")
    s = p.add_subparsers(dest="cmd", required=True)

    d = s.add_parser("define", help="define or update a job")
    d.add_argument("job_id")
    d.add_argument("cmd")
    d.add_argument("--verify", help="command whose output witnesses the side effect")
    d.add_argument("--cwd")
    d.add_argument("--kind", choices=["generic", "build"], default="generic")
    d.add_argument("--reset-repo", action="store_true",
                   help="discard uncommitted changes before each run (H5)")
    d.add_argument("--timeout", type=int, default=3600)
    d.set_defaults(fn=cmd_define)

    x = s.add_parser("submit", help="queue one run of a job")
    x.add_argument("job_id")
    x.add_argument("--run-id")
    x.set_defaults(fn=cmd_submit)

    rn = s.add_parser("run", help="one tick: reconcile, sweep, claim, execute")
    rn.add_argument("--drain", action="store_true",
                    help="keep claiming units until idle, paused, rate "
                         "limited or out of budget (D40)")
    rn.add_argument("--budget", type=int, default=420, metavar="SECONDS",
                    help="with --drain: claim no new unit after this long "
                         "(default 420, inside the 10 minute tick)")
    rn.set_defaults(fn=cmd_run)
    s.add_parser("status", help="counts by state").set_defaults(fn=cmd_status)

    pa = s.add_parser("pause", help="stop claiming new work")
    pa.add_argument("--reason")
    pa.set_defaults(fn=cmd_pause)

    s.add_parser("resume", help="clear the pause flag").set_defaults(fn=cmd_resume)

    rq = s.add_parser("requeue", help="return stuck/failed units to pending")
    rq.add_argument("--job-id")
    rq.add_argument("--run-id")
    rq.set_defaults(fn=cmd_requeue)

    t = s.add_parser("task", help="task files")
    ts = t.add_subparsers(dest="taskcmd", required=True)
    ts.add_parser("list", help="tasks, schedules, and which are due"
                  ).set_defaults(fn=cmd_task_list)
    tr = ts.add_parser("run", help="run one task end to end")
    tr.add_argument("task_id")
    tr.add_argument("--dry-run", action="store_true",
                    help="produce output, write no state (R46)")
    tr.add_argument("--model", metavar="PROVIDER:MODEL",
                    help="run against this model instead of the task's, for "
                         "this invocation only; never written back")
    tr.set_defaults(fn=cmd_task_run)

    tsent = ts.add_parser("sent", help="digests as they were actually delivered")
    tsent.add_argument("task_id", nargs="?")
    tsent.add_argument("-n", "--limit", type=int, default=10)
    tsent.add_argument("--json", action="store_true")
    tsent.set_defaults(fn=cmd_task_sent)

    s.add_parser("dispatch", help="queue a unit for every due task"
                 ).set_defaults(fn=cmd_dispatch)

    it = s.add_parser("init", help="create the config home, 0600 credential files, a task")
    it.add_argument("--task", metavar="TEMPLATE",
                    help="scaffold a task from templates/tasks/TEMPLATE.yaml")
    it.add_argument("--id", help="id (and file name) for the scaffolded task")
    it.set_defaults(fn=cmd_init)

    s.add_parser("check", help="validate config, tasks and credential files"
                 ).set_defaults(fn=cmd_check)
    s.add_parser("demo", help="run the pipeline once offline: fictional feed, stub "
                 "judge, no keys, nothing delivered").set_defaults(fn=cmd_demo)

    hl = s.add_parser("health", help="machine facts; pings the watchdog if clean")
    hl.add_argument("--notify", action="store_true",
                    help="send an alert to the channel when unhealthy")
    hl.set_defaults(fn=cmd_health)

    cb = s.add_parser("callbacks", help="answer inline-button taps (D43): "
                      "long-poll Telegram for callback queries, run the action "
                      "handler, exit")
    cb.add_argument("--budget", type=int, default=50, metavar="SECONDS",
                    help="stop polling after this long (default 50, under the "
                         "one-minute timer)")
    cb.set_defaults(fn=cmd_callbacks)

    nt = s.add_parser("notify", help="leave a notification in the inbox for a "
                      "task to deliver (D46); needs no credentials")
    nt.add_argument("source", metavar="SOURCE", help="inbox name a task reads")
    nt.add_argument("key", metavar="KEY", help="one condition; same key updates it")
    nt.add_argument("--title")
    nt.add_argument("--body")
    nt.add_argument("--link", help="http(s) URL")
    nt.add_argument("--tier", choices=("act", "fyi"), default="act",
                    help="fyi: a bundle with show: act withholds it (D57)")
    ex = nt.add_mutually_exclusive_group()
    ex.add_argument("--expires", type=int, metavar="EPOCH")
    ex.add_argument("--ttl", type=int, metavar="SECONDS")
    nt.add_argument("--resolve", action="store_true",
                    help="delete the entry (the condition cleared)")
    nt.set_defaults(fn=cmd_notify)

    ed = s.add_parser("edition", help="paged static site of per-channel cards (D47)")
    es = ed.add_subparsers(dest="editioncmd", required=True)
    eb = es.add_parser("build", help="run writers, store cards, render and publish; "
                       "exit 1 if any channel is stale or unavailable, 2 on config errors")
    eb.add_argument("--date", metavar="YYYY-MM-DD", help="edition date (default today)")
    eb.add_argument("--no-publish", action="store_true",
                    help="write and store cards only")
    eb.set_defaults(fn=cmd_edition_build)
    er = es.add_parser("render", help="re-render a stored edition; runs no writers")
    er.add_argument("--date", metavar="YYYY-MM-DD", help="default: the latest")
    er.add_argument("--theme", metavar="DIR", help="theme directory to try")
    er.add_argument("--out", metavar="DIR", help="publish here instead of site_dir")
    er.set_defaults(fn=cmd_edition_render)
    ea = es.add_parser("answers", help="the answer service and recorded answers (D48)")
    eas = ea.add_subparsers(dest="answerscmd", required=True)
    sv = eas.add_parser("serve", help="listen for taps on ask answers; loopback only "
                        "by default, meant to sit behind a reverse proxy")
    sv.add_argument("--bind", default=None, metavar="ADDR",
                    help="default: loopback")
    sv.add_argument("--port", type=int, default=8771)
    sv.add_argument("--prefix", metavar="PATH",
                    help="url path the proxy serves this under (default: from answers_url)")
    sv.add_argument("--allow-non-loopback", action="store_true",
                    help="permit a bind address that is not loopback")
    sv.set_defaults(fn=cmd_edition_answers_serve)
    ls = eas.add_parser("list", help="print recorded answers")
    ls.add_argument("--date", metavar="YYYY-MM-DD")
    ls.add_argument("--json", action="store_true")
    ls.add_argument("--include-cleared", action="store_true",
                    help="D71: also list flags that were cleared, and the clears")
    ls.set_defaults(fn=cmd_edition_answers_list)
    me = eas.add_parser("mint-external", help="D72: mint one-tap tokens for asks outside "
                        "any card, under a channel id listed in external_asks; prints "
                        '{"<ask id>": "<token>" | null}')
    me.add_argument("--date", required=True, metavar="YYYY-MM-DD")
    me.add_argument("--channel", required=True, metavar="ID")
    me.add_argument("--file", required=True, metavar="PATH",
                    help='JSON list of {"ask_id", "question", "answers": [{"id", "label"}]}')
    me.set_defaults(fn=cmd_edition_answers_mint_external)
    vw = es.add_parser("views", help="recorded page views (D69)")
    evs = vw.add_subparsers(dest="viewscmd", required=True)
    vl = evs.add_parser("list", help="print recorded page views, oldest first")
    vl.add_argument("--days", type=int, metavar="N", help="only the last N days")
    vl.add_argument("--json", action="store_true")
    vl.set_defaults(fn=cmd_edition_views_list)
    dw = es.add_parser("dwell", help="recorded reading time per page view (D73)")
    eds = dw.add_subparsers(dest="dwellcmd", required=True)
    dl = eds.add_parser("list", help="print recorded reading time, oldest first")
    dl.add_argument("--days", type=int, metavar="N", help="only the last N days")
    dl.add_argument("--json", action="store_true")
    dl.set_defaults(fn=cmd_edition_dwell_list)
    es.add_parser("check", help="validate edition.yaml and channel files"
                  ).set_defaults(fn=cmd_edition_check)
    es.add_parser("init", help="write a fictional sample edition; never overwrites"
                  ).set_defaults(fn=cmd_edition_init)

    ev = s.add_parser("events", help="recent ledger events")
    ev.add_argument("--limit", type=int, default=30)
    ev.set_defaults(fn=cmd_events)

    a = p.parse_args(argv)
    return a.fn(a) or 0


if __name__ == "__main__":
    sys.exit(main())

"""One task, end to end: source -> store -> curate -> render -> deliver.

This is where the seams meet, so it is also where the ordering rules matter
most. Two in particular:

  - state advances only after a send is confirmed (R14), so a Telegram outage
    costs a delay rather than a permanently lost finding
  - a source that has broken is reported, never silently treated as empty (R36)
"""
import dataclasses
import sys
import time

from . import actions, media as media_mod, store
from .channels import telegram as tg_channel
from .curate import curate
from .providers import ProviderError, RateLimited
from .renderers import Artifact, telegram as tg_renderer
from .sources import SOURCE_TYPES
from .sources.base import SourceError

# Reddit returns 429 for requests a second apart. Cheap insurance: a digest
# spanning several feeds is not in a hurry.
SOURCE_GAP_SECONDS = 5

RENDERERS = {"telegram": tg_renderer}
CHANNELS = {"telegram": tg_channel}


def run_task(conn, task, *, dry_run=False, now=None) -> dict:
    """Returns a summary dict. Raises RateLimited so the harness can yield the
    unit without consuming a retry — a quota wall is not a task failure."""
    now = now or time.time()
    store.ensure_schema(conn)

    if dry_run:
        # R46: a dry run produces real output and writes no state. Doing that
        # with a transaction rather than a flag threaded through every write
        # means there is no code path that can forget to honour it.
        conn.execute("BEGIN")
    try:
        result = _run(conn, task, dry_run, now)
    finally:
        if dry_run:
            conn.execute("ROLLBACK")
    return result


def _new_out(task, dry_run) -> dict:
    return {"task": task.id, "dry_run": dry_run, "new": 0, "judged": 0,
            "kept": 0, "reported": 0, "held_back": 0, "delivered": False,
            "outcome": "ok"}


def _run(conn, task, dry_run, now) -> dict:
    out = _new_out(task, dry_run)
    prepared = _prepare(conn, task, out, now)
    if prepared is None:
        return _maybe_report_broken(conn, task, out, dry_run)
    judged, kept, by_id, rows_by_id = prepared

    # --- render + deliver -------------------------------------------------
    renderer = RENDERERS[task.renderer]
    artifact = renderer.render(
        judged, by_id, heading=_heading(task, now), link=task.link,
        broken_sources=store.broken_sources(conn),
        label_sources=len(task.sources) > 1, bullet=task.bullet,
        actions=task.actions,
        button=_button_maker(conn, task, by_id) if task.actions else None,
        media=_media_resolver(task, by_id, out))

    if artifact is None:
        out["outcome"] = "silent"        # R26: the normal, correct outcome
        return out
    out["artifact"] = _preview(artifact)
    out["buttons"] = artifact.buttons

    if dry_run:
        out["outcome"] = "dry_run"
        return out

    # R88: an artifact may be only pictures; then there is no text to send.
    delivered = CHANNELS[task.channel].send(artifact) if artifact.body else True
    out["delivered"] = bool(delivered)

    # R14. This is the load-bearing line in the file: only a confirmed send
    # advances state. If send() raised or returned False we never get here, and
    # the finding survives to the next run.
    if delivered:
        # Archived before anything else, and inside the same confirmed-send
        # branch as mark_reported: an archive that can disagree with `reported`
        # about what went out is worse than no archive.
        if artifact.body:
            store.record_delivery(conn, task.id, artifact)

        # What the renderer *presented*, not what the curator kept. The digest
        # caps its tiers, so a run that keeps seven findings may show five —
        # marking all seven reported writes the other two off unseen, which is
        # the R14 failure moved from the delivery seam to the render seam. The
        # held-back items stay unreported and compete again next run; the cost
        # is re-judging them, and the alternative is losing them.
        reported = [rows_by_id[iid] for iid in artifact.rendered_ids
                    if iid in rows_by_id]
        store.mark_reported(conn, task.id, reported)
        out["reported"] = len(reported)
        # Pictures went out as their own messages and are settled one by one.
        out["held_back"] = (len({j.item_id for j in kept}) - len(reported)
                            - len(artifact.media))
        if artifact.media:
            sent, ok = _send_media(
                conn, CHANNELS[task.channel], artifact,
                lambda msg: (task.id, rows_by_id[msg.item_id]), out)
            out["reported"] += sent
            out["delivered"] = ok
            if not ok:
                out["outcome"] = "delivery_failed"
    else:
        out["outcome"] = "delivery_failed"
    return out


def _preview(artifact) -> str:
    """The dry-run text: the message, then each picture as `[picture: name]`
    with its caption. Nothing is uploaded (R46, R88)."""
    parts = [artifact.body] if artifact.body else []
    for m in artifact.media:
        labels = "  ".join(f"[{label}]" for row in m.buttons for label, _ in row)
        parts.append(f"[picture: {m.name}]\n{m.caption}" + (f"\n{labels}" if labels else ""))
    return "\n\n".join(parts)


def _media_resolver(task, by_id, out):
    """`item id -> checked file`, or None when the task sends no pictures.

    An item carries one only when the task opted in with `media:`, no model
    read it (`verbatim:title`), its source is one that may attach files, and
    the file passes media.load. Everything else is delivered as text with one
    log line (stderr, and `media_ignored` in the run summary) (R88)."""
    if not task.media or task.model != "verbatim:title":
        return None
    trusted = {s.id for s in task.sources
               if getattr(SOURCE_TYPES[s.type], "MEDIA_SOURCE", False)}

    def resolve(item_id):
        it = by_id.get(item_id)
        path = getattr(it, "media", "")
        if not path or it.source_id not in trusted:
            return None
        try:
            return media_mod.load(path, task.media)
        except media_mod.MediaRejected as e:
            line = f"media ignored for {item_id}: {e}"
            out.setdefault("media_ignored", []).append(line)
            print(line, file=sys.stderr)
            return None
    return resolve


def _send_media(conn, channel, artifact, who, out) -> tuple[int, bool]:
    """Send each picture message and settle its item as it is confirmed.

    R14 per message: an item advances only after its own message is confirmed,
    in its own savepoint with its archive row, so a later failure cannot take
    back an earlier success and a re-run never re-sends one. A refused or
    unreachable upload falls back once to the same caption and buttons as plain
    text; if that fails too the item stays unreported and is retried next run.
    The first message that fails both ways ends the loop (the API is likely
    down) and nothing here raises: the text and earlier pictures are already
    confirmed and recorded. `who(msg)` is (task id, stored row) for the item.
    At most media.MAX_PER_RUN are sent; the rest stay unreported for the next
    run. Returns (items settled, every attempted message confirmed)."""
    sent = 0
    if len(artifact.media) > media_mod.MAX_PER_RUN:
        out["media_deferred"] = len(artifact.media) - media_mod.MAX_PER_RUN
    for n, msg in enumerate(artifact.media[:media_mod.MAX_PER_RUN]):
        confirmed = False
        try:
            confirmed = bool(channel.send_media(msg))
        except Exception as e:      # noqa: BLE001 - fall back, never lose the rest
            out.setdefault("media_errors", []).append(
                f"{msg.item_id}: {type(e).__name__}")
        if not confirmed:
            try:
                confirmed = bool(channel.send(Artifact(
                    msg.caption, kind="html", title=artifact.title,
                    buttons=msg.buttons)))
            except Exception as e:  # noqa: BLE001
                out.setdefault("media_errors", []).append(
                    f"{msg.item_id} (text fallback): {type(e).__name__}")
        if not confirmed:
            out["media_unsent"] = len(artifact.media) - n
            return sent, False
        task_id, row = who(msg)
        conn.execute("SAVEPOINT media_delivered")
        try:
            store.record_delivery(
                conn, out["task"], Artifact(msg.caption, kind="html",
                                            title=artifact.title),
                kind="bundle" if out.get("kind") == "bundle" else "digest")
            store.mark_reported(conn, task_id, [row])
            conn.execute("RELEASE media_delivered")
        except Exception:
            conn.execute("ROLLBACK TO media_delivered")
            conn.execute("RELEASE media_delivered")
            raise
        sent += 1
        if out.get("kind") == "bundle":
            out["members"][task_id]["reported"] += 1
    return sent, True


def _prepare(conn, task, out, now):
    """Everything up to rendering: fetch, ingest, prefilter, enrich, curate,
    and settle rejections. Returns (judged, kept, items by id, rows by id), or
    None when there is nothing to judge (every source failed, or nothing new);
    `out["outcome"]` and `out["sources"]` say which. Shared by a single task
    and a bundle's members, so a member is curated exactly as it would
    be on its own."""
    # --- sources ----------------------------------------------------------
    # One failing source must not cost the digest the others (R35). Each is
    # fetched, recorded and reported independently; only if every source fails
    # does the run have nothing to work with.
    out["sources"] = {}
    for i, src in enumerate(task.sources):
        if i:
            # Reddit 429s on back-to-back requests. Pacing here rather than in
            # the RSS module keeps politeness a property of running a task,
            # not of the parser.
            time.sleep(SOURCE_GAP_SECONDS)
        out["sources"][src.id] = _fetch_source(conn, src, out)

    if all(v == "failed" for v in out["sources"].values()):
        out["outcome"] = "source_failed"
        return None

    # --- candidates + prefilter ------------------------------------------
    from .curate import prefilter
    # A state source's published date is an onset, not a recency: it must
    # neither age a standing fault out nor order it behind newer ones.
    states = tuple(s.id for s in task.sources
                   if getattr(SOURCE_TYPES[s.type], "FINDINGS_ARE_CURRENT", False))
    rows = store.candidates(conn, task.id, [s.id for s in task.sources],
                            by_fetch=states)
    candidates = prefilter(
        [_Row(r) for r in rows], max_age_days=task.max_age_days,
        include=list(task.include) or None, exclude=list(task.exclude) or None,
        now=now, state_sources=frozenset(states))

    # Reported so an empty run explains itself: "nothing new" and "everything
    # was older than max_age_days" look identical otherwise.
    out["unreported"] = len(rows)
    out["after_prefilter"] = len(candidates)
    if not candidates:
        return None

    # R19a: enrichment is deterministic and happens here, not inside curation.
    # Curation stays text-in/text-out with no network, which is what makes R20
    # achievable at all.
    candidates = _enrich(task, candidates)

    # --- curate -----------------------------------------------------------
    kept, judged, cost = curate(candidates, task.criteria, task.model)
    out.update(judged=len(judged), kept=len(kept), cost_usd=cost)

    by_id = {c.id: c for c in candidates}
    rows_by_id = {r["item_id"]: r for r in rows}

    # Rejected items are settled now; nothing can be lost by recording them,
    # and not recording them means paying to re-judge them forever (R22).
    # Rejection is a property of the item, not of one judgment: a bundled
    # release note yields several findings and may well keep one and drop two.
    # Marking it judged on the first `keep: false` writes it off before the kept
    # finding has been delivered, bypassing R14 for exactly the item it protects.
    kept_ids = {j.item_id for j in kept}
    rejected = [rows_by_id[iid] for iid in dict.fromkeys(j.item_id for j in judged)
                if iid not in kept_ids and iid in rows_by_id]
    if rejected:
        store.mark_judged(conn, task.id, rejected)
    return judged, kept, by_id, rows_by_id


def run_bundle(conn, bundle, members, *, problems=(), dry_run=False,
               now=None) -> dict:
    """Run each member up to rendering, deliver them as one message.

    Members keep their own sources, curation, model, dedup and buttons; the
    bundle only owns when and how they are delivered. R14 is unchanged and
    applies to the whole message: no member advances unless the one send was
    confirmed, and then each advances on exactly the items it showed.

    A member that fails is isolated (R35) and shown as a broken line, never
    dropped (R36). A member that hits a provider wall is held, not shown: the
    rest still goes out, and then RateLimited is raised so the harness retries
    the bundle once the wall lifts; the retry finds the members already
    delivered with nothing new and only the held one left to say.
    """
    now = now or time.time()
    store.ensure_schema(conn)
    if dry_run:
        conn.execute("BEGIN")           # R46, as in run_task
    try:
        result, walls = _run_bundle(conn, bundle, members, problems, dry_run, now)
    finally:
        if dry_run:
            conn.execute("ROLLBACK")
    if walls:
        # After the rollback, so a dry run still writes nothing.
        first = next(iter(walls.values()))
        raise RateLimited(f"held by a provider limit: {', '.join(walls)}",
                          first.kind,
                          max((w.resume_after or 0) for w in walls.values()) or None)
    return result


def _run_bundle(conn, bundle, members, problems, dry_run, now):
    out = {"task": bundle.id, "dry_run": dry_run, "kind": "bundle",
           "members": {}, "reported": 0, "delivered": False, "outcome": "ok"}
    sections, walls, shown = [], {}, set()
    act_only = getattr(bundle, "show", "all") == "act"
    withheld = {}                # member id -> rows of FYI-only items
    rmod = RENDERERS[bundle.renderer]
    for m in members:
        mout = _new_out(m, dry_run)
        out["members"][m.id] = mout
        try:
            prepared = _prepare(conn, m, mout, now)
        except RateLimited as e:
            mout["outcome"] = "rate_limited"
            walls[m.id] = e
            continue
        except Exception as e:      # noqa: BLE001 - R35: one member, not the message
            mout["outcome"] = "error"
            mout["error"] = f"{type(e).__name__}: {str(e)[:200]}"
            # The class only: an error's text can carry fetched or model
            # output, which must not reach the message unescaped or unjudged.
            sections.append(rmod.Section(
                key=m.id, title=rmod.section_title(m.heading),
                judgments=(), items_by_id={},
                broken=("not run: model error" if isinstance(e, ProviderError)
                        else f"not run: {type(e).__name__}",)))
            continue
        failed = [sid for sid, v in mout.get("sources", {}).items() if v == "failed"]
        shown |= set(failed)
        broken = tuple(_failed_line(conn, m, sid) for sid in failed)
        judged, by_id = (prepared[0], prepared[2]) if prepared else ((), {})
        if act_only and prepared:
            # An FYI finding is not shown. Its item is withheld only if no
            # kept finding of it is `act`; an item with an act finding is shown
            # (and settled) whole, as R14 has it. Injection flags still count.
            judged, rows = _act_only(
                prepared[0], by_id, prepared[3],
                {src.id for src in m.sources if src.type == "inbox"})
            if rows:
                withheld[m.id] = rows
                mout["withheld"] = len(rows)
        sections.append(rmod.Section(
            key=m.id, title=rmod.section_title(m.heading),
            judgments=tuple(judged), items_by_id=by_id,
            link=m.link, label_sources=len(m.sources) > 1, bullet=m.bullet,
            actions=m.actions, broken=broken,
            button=_button_maker(conn, m, by_id) if m.actions and by_id else None,
            media=_media_resolver(m, by_id, mout) if by_id else None))
        if prepared:
            out["members"][m.id]["_rows"] = prepared[3]

    rows_of = {mid: mo.pop("_rows", {}) for mid, mo in out["members"].items()}
    out["held"] = sorted(walls)
    artifact = rmod.render_bundle(
        sections, heading=_heading(bundle, now), problems=tuple(problems),
        link=getattr(bundle, "bundle_link", None),
        broken_sources=[b for b in store.broken_sources(conn)
                        if b["source_id"] not in shown])
    if artifact is None:
        out["outcome"] = "silent"        # R26: every member empty, no message
        if not dry_run:
            if act_only:
                _settle_withheld(conn, withheld, out)  # nothing to send, so done
        return out, walls
    out["artifact"] = _preview(artifact)
    out["buttons"] = artifact.buttons
    if dry_run:
        out["outcome"] = "dry_run"
        return out, walls

    # R88: pictures are separate messages after the text, so the text may be
    # empty. Withheld findings settle with the text when there are no pictures
    # (as before), else once every message is confirmed.
    if artifact.body:
        delivered = CHANNELS[bundle.channel].send(artifact)
        out["delivered"] = bool(delivered)
        if not delivered:
            out["outcome"] = "delivery_failed"     # R14: nobody advances
            return out, walls

        # R14 for several tasks at once: the archive and every member's state
        # move together, or none of them does.
        conn.execute("SAVEPOINT bundle_delivered")
        try:
            store.record_delivery(conn, bundle.id, artifact, kind="bundle")
            for mid, ids in artifact.sections:
                rows = rows_of.get(mid, {})
                reported = [rows[i] for i in ids if i in rows]
                store.mark_reported(conn, mid, reported)
                out["members"][mid]["reported"] = len(reported)
                out["reported"] += len(reported)
            if act_only and not artifact.media:
                _settle_withheld(conn, withheld, out)
            conn.execute("RELEASE bundle_delivered")
        except Exception:
            conn.execute("ROLLBACK TO bundle_delivered")
            conn.execute("RELEASE bundle_delivered")
            raise
    if artifact.media:
        sent, ok = _send_media(
            conn, CHANNELS[bundle.channel], artifact,
            lambda msg: (msg.key, rows_of[msg.key][msg.item_id]), out)
        out["reported"] += sent
        out["delivered"] = ok
        if not ok:
            out["outcome"] = "delivery_failed"     # R14: the rest retry next run
        elif act_only:
            _settle_withheld(conn, withheld, out)
    return out, walls


def _act_only(judged, by_id, rows_by_id, inbox_ids=frozenset()):
    """The judgments a `show: act` bundle hands its renderer, and the rows
    of items it withholds. FYI findings become `keep=False` (so the renderer and
    its verdict never see them); an item is withheld when it has kept findings,
    all FYI, and is present. Fail open: an item from an `inbox` source is
    shown unless its producer declared it `fyi`, and a tier the model
    failed to give is treated as `act`, so a notification is never withheld on
    a guess."""
    def fyi_only(j):
        if not j.keep:
            return False
        it = by_id.get(j.item_id)
        if it and it.source_id in inbox_ids:
            # An inbox item is withheld only when its producer declared
            # it `fyi`, whatever a model said; otherwise it is always shown.
            return getattr(it, "tier", "act") == "fyi"
        return j.tier != "act" and not j.tier_defaulted
    acting = {j.item_id for j in judged if j.keep and not fyi_only(j)}
    fyi = [j.item_id for j in judged if fyi_only(j)]
    rows = [rows_by_id[i] for i in dict.fromkeys(fyi)
            if i not in acting and i in by_id and i in rows_by_id]
    shown = tuple(dataclasses.replace(j, keep=False) if fyi_only(j) else j
                  for j in judged)
    return shown, rows


def _settle_withheld(conn, withheld, out):
    """R14: record withheld items only once the run is complete: after the
    send of the shown part was confirmed, or when there was nothing to send."""
    for mid, rows in withheld.items():
        store.mark_withheld(conn, mid, rows)
    out["withheld"] = sum(len(r) for r in withheld.values())   # only when act-only


def _failed_line(conn, task, source_id) -> str:
    """R36 inside a bundle: a source that failed this run is said, by name,
    under its member. Once a day is too rare to wait for the three failures
    the standalone report waits for."""
    st = store.source_state(conn, source_id)
    n = st["consecutive_failures"] if st else 1
    name = source_id.rsplit("/", 1)[-1] if "/" in source_id else "source"
    return f"{name} not working ({n} failed fetch{'es' if n != 1 else ''})"


def _button_maker(conn, task, by_id):
    """Callback data for an item's button, minting one token per item.

    Only item ids the renderer presents reach this, and the token row records
    the ids from our own store, so what a tap can later hand the action
    handler is fixed here, at send time, by the engine. Nothing the model
    wrote is involved: the curator's line is display text only (R31)."""
    tokens = {}

    def button(item_id, action_id):
        if item_id not in tokens:
            it = by_id[item_id]
            tokens[item_id] = actions.mint_token(
                conn, task.id, it.source_id, item_id, it.title)
        return actions.callback_data(task.id, action_id, tokens[item_id])
    return button


def _enrich(task, candidates):
    """Ask each source type to fill in context its listing format leaves out.
    Optional by design — a source without `enrich` needs nothing."""
    by_source = {s.id: SOURCE_TYPES[s.type] for s in task.sources}
    grouped, order = {}, []
    for c in candidates:
        grouped.setdefault(c.source_id, []).append(c)
        order.append(c.id)
    enriched = {}
    for sid, group in grouped.items():
        impl = by_source.get(sid)
        fn = getattr(impl, "enrich", None)
        try:
            result = fn(group) if fn else group
        except Exception:
            result = group          # never let enrichment cost us the digest
        for item in result:
            enriched[item.id] = item
    return [enriched[i] for i in order if i in enriched]


def _fetch_source(conn, src, out) -> str:
    impl = SOURCE_TYPES[src.type]
    headers = store.conditional_headers(conn, src.id)
    try:
        raw, resp = impl.fetch(src.locator, etag=headers.get("etag"),
                               modified=headers.get("modified"))
    except SourceError as e:
        store.record_failure(conn, src.id, e.reason)
        return "failed"

    if raw is None:
        # 304: unchanged. Cheapest possible outcome, unambiguous success — but
        # NOT evidence the feed is still alive, so it must not touch the clock
        # `unchanged_sources` reads. A feed that answers 304 forever is exactly
        # what a feed that quietly stopped publishing looks like (R36).
        store.record_success(conn, src.id, changed=False)
        return "unchanged"
    try:
        items = impl.parse(raw, src.id)
    except SourceError as e:
        store.record_failure(conn, src.id, e.reason)
        return "failed"
    store.record_success(conn, src.id, etag=resp.get("etag"),
                         last_modified=resp.get("last-modified"))
    if getattr(impl, "FINDINGS_ARE_CURRENT", False):
        # A check's findings are states, not events. One it stopped
        # reporting is resolved, so a recurrence must alert again.
        store.forget_resolved(conn, src.id, [it.id for it in items])
    out["new"] += store.ingest(conn, items)
    return "ok"


def _maybe_report_broken(conn, task, out, dry_run) -> dict:
    """R36/R38: a feed that has failed repeatedly is worth interrupting for,
    because from the outside a broken source and a quiet one look identical."""
    broken = store.broken_sources(conn)
    if not broken:
        out.setdefault("outcome", "ok")
        return out
    artifact = RENDERERS[task.renderer].render(
        [], {}, heading=_heading(task, time.time()), broken_sources=broken)
    if artifact is None or dry_run:
        return out
    try:
        out["delivered"] = CHANNELS[task.channel].send(artifact)
        if out["delivered"]:
            store.record_delivery(conn, task.id, artifact, kind="broken-sources")
    except Exception as e:                      # never let the alarm be fatal
        out["report_error"] = str(e)[:200]
    return out


def _heading(task, now) -> str:
    """`{date}` and `{time}`, both local.

    `{time}` exists because a date-only heading collided with itself: on 15 of
    23 days the Reddit task sent 2-4 messages all headed with the same date,
    indistinguishable in a notification list. A task that can deliver more than
    once a day should put the clock in its heading.
    """
    at = time.localtime(now)
    return (task.heading
            .replace("{date}", time.strftime("%b %-d", at))
            .replace("{time}", time.strftime("%H:%M", at)))


class _Row:
    """Adapts a stored row to the attribute shape curation expects, so the
    curator never learns that a store exists."""

    __slots__ = ("id", "source_id", "url", "title", "body", "published_at",
                 "fetched_at", "tier", "media")

    def __init__(self, r):
        self.id = r["item_id"]
        self.source_id = r["source_id"]
        self.url = r["url"]
        self.title = r["title"] or ""
        self.body = r["body"] or ""
        self.published_at = r["published_at"]
        self.fetched_at = r["fetched_at"]
        self.tier = r["tier"] or "act"
        self.media = r["media"] or ""

"""R6-R10: tasks. A task is a declarative YAML file, nothing more. Adding one
means adding a file — no code change, no new unit, no restart (R6).

R9 governs the shape of this whole module: a malformed task must fail loudly
AND in isolation. One typo'd file cannot be allowed to take the others down
with it, so `load_all` never raises — it collects failures the same way it
collects successes.
"""
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .sources import SOURCE_TYPES

ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
SCHEDULE_EVERY_RE = re.compile(r"^every (\d+)(m|h)$")
SCHEDULE_DAILY_RE = re.compile(r"^daily at (\d{2}):(\d{2})$")
WINDOW_RE = re.compile(r"^(\d{2}):(\d{2})-(\d{2}):(\d{2})$")
URGENCIES = ("digest", "urgent")
# `prompt` was removed. Named here so a task file that still says it gets
# a message that says what happened, not a generic "must be one of".
REMOVED_URGENCIES = ("prompt",)
# Claim order in a drain. Urgent ahead of digest, whatever their age.
PRIORITY = {"urgent": 10, "digest": 0}
# The one non-provider model spec. Items are delivered as their own title,
# no model call. Any other `verbatim:<x>` is an error rather than a guess.
VERBATIM_PREFIX = "verbatim:"
VERBATIM_MODEL = "verbatim:title"
# How a digest bullet is built. `line` is the curator's sentence alone, which
# suits news. `title+line` links the item's own title and puts the curator's
# line under it as the reason, for items whose title is the fact (a job
# posting) and must not be paraphrased by a model.
BULLETS = ("line", "title+line")

REQUIRED = ("id", "source", "criteria", "schedule", "model", "renderer",
            "channel", "urgency", "heading")
# R7 lists id/source/criteria/schedule/model/renderer/channel/urgency; heading
# is required too so a rendered message never has to invent a title.
OPTIONAL = ("link", "prefilter", "window", "bullet", "actions", "kind", "media")
KNOWN_KEYS = set(REQUIRED) | set(OPTIONAL)

# A bundle delivers several tasks as one message. It has no source,
# criteria or model of its own: its members keep all of that and only give up
# delivering on their own schedule.
KINDS = ("task", "bundle")
BUNDLE_REQUIRED = ("id", "kind", "members", "schedule", "renderer", "channel",
                   "urgency", "heading")
BUNDLE_OPTIONAL = ("window", "show", "link")
# What a bundle shows. `act` drops FYI findings for an operator who reads
# them elsewhere; they are settled, not held.
SHOWS = ("all", "act")
# A member's schedule. It is never due by itself; its bundle runs it.
BUNDLED = "bundled"


@dataclass(frozen=True)
class Source:
    """One feed. `id` is what the store keys etags, failure counts and
    already-reported records against, so it must be stable across edits to the
    task file — deriving it from list position would silently orphan state the
    moment a source is reordered or removed."""
    id: str
    type: str
    url: str
    command: str = ""           # `shell` sources only: the check to run
    inbox: str = ""             # `inbox` sources only: the directory name

    @property
    def locator(self) -> str:
        """What the source implementation is pointed at. A url for anything
        fetched over the network, a command for a `shell` check, a directory
        name for an `inbox`.

        Exists so `_fetch_source` stays free of `if src.type ==` branches: R2
        says adding a source type must not require changes elsewhere, and a
        dispatcher that special-cases one type has already broken that.
        """
        return self.command or self.inbox or self.url


@dataclass(frozen=True)
class Action:
    """One inline button. `id` reaches the operator's handler as an argv
    element and goes into callback data, so it is a short slug; `label` is
    only shown on the button."""
    id: str
    label: str


@dataclass(frozen=True)
class Task:
    id: str
    sources: tuple           # tuple[Source, ...] — one digest may span several
    criteria: str
    schedule: str               # raw string, as written
    model: str                  # "provider:model" or verbatim:title
    renderer: str               # "telegram"
    channel: str                # "telegram"
    urgency: str                # digest | urgent
    heading: str
    link: str | None = None
    window: str | None = None   # "HH:MM-HH:MM" local; outside it, never runs
    max_age_days: int | None = None
    include: tuple[str, ...] = field(default_factory=tuple)
    exclude: tuple[str, ...] = field(default_factory=tuple)
    bullet: str = "line"         # see BULLETS
    actions: tuple = ()          # tuple[Action, ...]; buttons per item
    media: str = ""              # R88: directory a shell-items item's picture must lie in
    path: str = ""               # file it came from
    kind: str = "task"           # task | bundle
    members: tuple = ()          # bundle only: member task ids, display order
    show: str = "all"            # bundle only: all | act
    bundle_link: tuple | None = None   # bundle only: (text, url) standing link; not `link`


class TaskError(Exception):
    """Carries enough to name the file and the reason without a traceback —
    this is reported to the reader, not just logged."""
    def __init__(self, path, reason):
        self.path = str(path)
        self.reason = reason
        super().__init__(f"{self.path}: {reason}")


def valid_model(spec) -> bool:
    """R8: no bare-model default. A bare name is an error, not something to
    fall back on — that fallback is exactly where cost silently accumulates.

    Lives here rather than inline in `load_task` so the `--model` override
    shares one rule with the schema. Two copies would drift, and the copy that
    drifts loosest is the one on the command line, where nothing reviews it.
    """
    if isinstance(spec, str) and spec.startswith(VERBATIM_PREFIX):
        return spec == VERBATIM_MODEL           # One allowed value
    return (isinstance(spec, str) and ":" in spec
            and not spec.startswith(":") and not spec.endswith(":"))


def _require(d: dict, key: str, path):
    if key not in d or d[key] in (None, ""):
        raise TaskError(path, f"missing required field: {key}")
    return d[key]


def load_task(path) -> Task:
    path = Path(path)
    with open(path) as fh:
        try:
            d = yaml.safe_load(fh) or {}
        except yaml.YAMLError as e:
            raise TaskError(path, f"invalid YAML: {e}")

    if not isinstance(d, dict):
        raise TaskError(path, "task must be a YAML mapping")

    # R9's isolation guarantee is only as good as this check: an unrecognised
    # key (a typo'd `critera:`) must fail loudly rather than be silently
    # dropped and quietly disable whatever it was meant to configure.
    kind = d.get("kind", "task")
    if kind not in KINDS:
        raise TaskError(path, f"kind {kind!r} must be one of {KINDS}")
    if kind == "bundle":
        return _load_bundle(path, d)

    unknown = set(d) - KNOWN_KEYS
    if unknown:
        raise TaskError(path, f"unknown field(s): {', '.join(sorted(unknown))}")

    for key in REQUIRED:
        _require(d, key, path)

    task_id = _check_id(path, d["id"])

    sources = _parse_sources(path, d["source"], task_id)

    model = d["model"]
    if not valid_model(model):
        if isinstance(model, str) and model.startswith(VERBATIM_PREFIX):
            raise TaskError(
                path, f"model {model!r}: the only verbatim model is "
                      f"{VERBATIM_MODEL!r}")
        raise TaskError(
            path, f"model {model!r} must be 'provider:model' "
                  f"or {VERBATIM_MODEL!r}")

    urgency = d["urgency"]
    if urgency in REMOVED_URGENCIES:
        raise TaskError(
            path, f"urgency {urgency!r} was removed; use 'digest' or "
                  f"'urgent'")
    if urgency not in URGENCIES:
        raise TaskError(path, f"urgency {urgency!r} must be one of {URGENCIES}")

    renderer = d["renderer"]
    channel = d["channel"]

    schedule = d["schedule"]
    if not isinstance(schedule, str):
        raise TaskError(path, "schedule must be a string")
    if schedule == BUNDLED:
        # Urgent never waits for a batch (R25, R42b), and a member's hours
        # are its bundle's, so a window here could only disagree with them.
        if urgency == "urgent":
            raise TaskError(path, "an urgent task is never bundled; give "
                                  "it its own schedule")
        if d.get("window") is not None:
            raise TaskError(path, "a bundled task has no window of its own; "
                                  "set it on the bundle")
    else:
        try:
            parse_schedule(schedule)
        except TaskError:
            raise TaskError(path, f"schedule {schedule!r} is not a recognised form")

    link = d.get("link")
    if link is not None and (not isinstance(link, str) or not re.match(r"^https?://", link)):
        raise TaskError(path, f"link {link!r} is not http(s)")
    # One footer link on a multi-source digest is a claim about every bullet,
    # and it is wrong for all but one source. Bullets carry their own links.
    if link is not None and len(sources) > 1:
        raise TaskError(path, "link is single-source only: a digest spanning "
                              f"{len(sources)} sources cannot footnote one url")

    window = d.get("window")
    if window is not None:
        if not isinstance(window, str) or not WINDOW_RE.match(window):
            raise TaskError(path, f"window {window!r} must be 'HH:MM-HH:MM'")
        try:
            parse_window(window)
        except TaskError as e:
            raise TaskError(path, e.reason)

    bullet = d.get("bullet", "line")
    if bullet not in BULLETS:
        raise TaskError(path, f"bullet {bullet!r} must be one of {BULLETS}")

    actions = _parse_actions(path, d.get("actions"))
    media = _parse_media(path, d.get("media"), sources, model)

    prefilter = d.get("prefilter") or {}
    if not isinstance(prefilter, dict):
        raise TaskError(path, "prefilter must be a mapping")
    pf_unknown = set(prefilter) - {"max_age_days", "include", "exclude"}
    if pf_unknown:
        raise TaskError(path, f"unknown prefilter field(s): {', '.join(sorted(pf_unknown))}")
    max_age_days = prefilter.get("max_age_days")
    if max_age_days is not None and not isinstance(max_age_days, int):
        raise TaskError(path, "prefilter.max_age_days must be an integer")
    include = tuple(prefilter.get("include") or ())
    exclude = tuple(prefilter.get("exclude") or ())

    return Task(
        id=task_id,
        sources=sources,
        criteria=str(d["criteria"]),
        schedule=schedule,
        model=model,
        renderer=str(renderer),
        channel=str(channel),
        urgency=urgency,
        heading=str(d["heading"]),
        link=link,
        window=window,
        max_age_days=max_age_days,
        include=include,
        exclude=exclude,
        bullet=bullet,
        actions=actions,
        media=media,
        path=str(path),
    )


def _check_id(path, task_id) -> str:
    if not isinstance(task_id, str) or not ID_RE.match(task_id):
        raise TaskError(path, f"id {task_id!r} is not filename-safe")
    # R15/state key off id, keyed by filename elsewhere — a mismatch here
    # silently orphans state under a stale id the next time the file is
    # renamed, so id and filename stem must always agree.
    if task_id != path.stem:
        raise TaskError(
            path, f"id {task_id!r} does not match filename {path.stem!r}")
    return task_id


def _load_bundle(path, d) -> Task:
    """`kind: bundle`. Only what delivery needs: when, where, under what
    heading, and which tasks in which order. Anything a member owns (source,
    criteria, model, actions) is refused here rather than ignored, so nobody
    edits a field that does nothing."""
    unknown = set(d) - set(BUNDLE_REQUIRED) - set(BUNDLE_OPTIONAL)
    if unknown:
        raise TaskError(path, f"field(s) not allowed on a bundle: "
                              f"{', '.join(sorted(unknown))} (members own them)")
    for key in BUNDLE_REQUIRED:
        _require(d, key, path)
    task_id = _check_id(path, d["id"])

    members = d["members"]
    if (not isinstance(members, list) or not members
            or not all(isinstance(m, str) and ID_RE.match(m) for m in members)):
        raise TaskError(path, "members must be a non-empty list of task ids")
    dup = sorted({m for m in members if members.count(m) > 1})
    if dup:
        raise TaskError(path, f"duplicate member(s): {', '.join(dup)}")
    if task_id in members:
        raise TaskError(path, "a bundle cannot contain itself")

    if d["urgency"] != "digest":
        raise TaskError(path, "a bundle's urgency must be 'digest': urgent is "
                              "never bundled")
    schedule = d["schedule"]
    try:
        if not isinstance(schedule, str) or schedule == BUNDLED:
            raise TaskError(path, "")
        parse_schedule(schedule)
    except TaskError:
        raise TaskError(path, f"schedule {schedule!r} is not a recognised form")
    window = d.get("window")
    if window is not None:
        if not isinstance(window, str) or not WINDOW_RE.match(window):
            raise TaskError(path, f"window {window!r} must be 'HH:MM-HH:MM'")
        try:
            parse_window(window)
        except TaskError as e:
            raise TaskError(path, e.reason)
    show = d.get("show", "all")
    if show not in SHOWS:
        raise TaskError(path, f"show {show!r} must be one of: {', '.join(SHOWS)}")

    bundle_link = _bundle_link(path, d["link"]) if "link" in d else None

    return Task(id=task_id, sources=(), criteria="", schedule=schedule, model="",
                renderer=str(d["renderer"]), channel=str(d["channel"]),
                urgency="digest", heading=str(d["heading"]), window=window,
                path=str(path), kind="bundle", members=tuple(members),
                show=show, bundle_link=bundle_link)


def _bundle_link(path, v) -> tuple:
    """A bundle's one standing link: `{text, url}`, nothing else. It rides
    along whenever the message is sent and is never a reason to send one."""
    if not isinstance(v, dict) or set(v) != {"text", "url"}:
        raise TaskError(path, "link must have exactly text and url")
    text, url = v["text"], v["url"]
    if (not isinstance(text, str) or not text.strip() or len(text) > 60
            or re.search(r"[\r\n]", text)):
        raise TaskError(path, "link text must be a non-empty single line of "
                              "at most 60 characters")
    if (not isinstance(url, str) or not url.startswith("https://")
            or len(url) == len("https://") or re.search(r"\s", url)):
        raise TaskError(path, f"link url {url!r} must be an https:// url")
    return (text, url)


def _bundles(tasks) -> list:
    """Bundles by id: the order that decides which claims a shared member."""
    return sorted((t for t in tasks if getattr(t, "kind", "task") == "bundle"),
                  key=lambda t: t.id)


def bundle_members(bundle, tasks) -> tuple[list, list]:
    """The member tasks a bundle runs, in its order, and the problems
    that kept any listed id out: (members, [(member id, reason), ...]).

    One bad member must not take the morning message down with it (R9, R35),
    so a problem excludes that member and is reported, never raised. A member
    claimed by two bundles stays with the first by id, so it can never be
    delivered twice."""
    by_id = {t.id: t for t in tasks}
    claimed = {}
    for b in _bundles(tasks):
        for m in b.members:
            claimed.setdefault(m, b.id)
    members, problems = [], []
    for mid in bundle.members:
        t = by_id.get(mid)
        if t is None:
            problems.append((mid, "task file missing or did not load"))
        elif t.kind == "bundle":
            problems.append((mid, "is a bundle; bundles do not nest"))
        elif t.urgency == "urgent":
            problems.append((mid, "is urgent; urgent is never bundled"))
        elif t.schedule != BUNDLED:
            problems.append((mid, f"has its own schedule; set `schedule: {BUNDLED}`"))
        elif claimed.get(mid) != bundle.id:
            problems.append((mid, f"already in bundle {claimed.get(mid)}"))
        elif (t.renderer, t.channel) != (bundle.renderer, bundle.channel):
            problems.append((mid, "renderer or channel differs from the bundle's"))
        else:
            members.append(t)
    return members, problems


def bundle_errors(tasks) -> list:
    """Cross-file problems as TaskErrors, for load_all (R9: loud, isolated).
    A bundled task no bundle lists would otherwise never run, silently."""
    errors = []
    listed = set()
    for b in _bundles(tasks):
        listed |= set(b.members)
        _, problems = bundle_members(b, tasks)
        errors += [TaskError(b.path, f"member {mid} {why}") for mid, why in problems]
    errors += [TaskError(t.path, f"`schedule: {BUNDLED}` but no bundle lists "
                                 f"{t.id}, so it never runs")
               for t in tasks if t.schedule == BUNDLED and t.id not in listed]
    return errors


def bundle_of(tasks) -> dict:
    """member id -> the bundle that runs it (the first by id, as above)."""
    out = {}
    for b in _bundles(tasks):
        for m in b.members:
            out.setdefault(m, b)
    return out


def _parse_media(path, raw, sources, model) -> str:
    """`media: <directory>` (R88), expanded like other paths ($VAR and ~).
    Absent means the task never sends a picture. It is refused unless every
    source is one that may attach a picture and no model reads the items:
    a model's text must never be able to choose a file."""
    if raw is None:
        return ""
    if not isinstance(raw, str) or not raw.strip():
        raise TaskError(path, "media must be a directory path")
    expanded = os.path.expanduser(os.path.expandvars(raw.strip()))
    if not os.path.isabs(expanded) or "$" in expanded:
        raise TaskError(path, f"media {raw!r} must be an absolute directory "
                              "(after $VAR and ~ expansion)")
    if not all(getattr(SOURCE_TYPES[s.type], "MEDIA_SOURCE", False) for s in sources):
        raise TaskError(path, "media is only for a task whose sources are all "
                              "shell-items")
    if model != VERBATIM_MODEL:
        raise TaskError(path, f"media needs `model: {VERBATIM_MODEL}`: an item "
                              "that went through a model never carries a picture")
    return expanded


def _parse_actions(path, raw) -> tuple:
    """Optional; absent or empty means no buttons, exactly as before."""
    from .actions import ACTION_ID_RE, LABEL_MAX, MAX_ACTIONS
    if raw is None or raw == []:
        return ()
    if not isinstance(raw, list):
        raise TaskError(path, "actions must be a list of {id, label}")
    if len(raw) > MAX_ACTIONS:
        raise TaskError(path, f"at most {MAX_ACTIONS} actions per task")
    out, seen = [], set()
    for a in raw:
        if not isinstance(a, dict) or set(a) != {"id", "label"}:
            raise TaskError(path, "each action needs exactly `id` and `label`")
        aid, label = a["id"], a["label"]
        if not isinstance(aid, str) or not ACTION_ID_RE.fullmatch(aid):
            raise TaskError(path, f"action id {aid!r} must match {ACTION_ID_RE.pattern}")
        if aid in seen:
            raise TaskError(path, f"duplicate action id {aid!r}")
        if (not isinstance(label, str) or not label.strip() or len(label) > LABEL_MAX
                or not label.isprintable()):
            raise TaskError(path, f"action label {label!r} must be 1-{LABEL_MAX} "
                                  "printable characters")
        seen.add(aid)
        out.append(Action(aid, label.strip()))
    return tuple(out)


def load_all(directory) -> tuple[list[Task], list[TaskError]]:
    """R9: a malformed task fails loudly AND in isolation. Returns the tasks
    that loaded and the errors for those that did not — never raises, never
    lets one bad file stop the others."""
    tasks, errors = [], []
    paths = sorted(set(Path(directory).glob("*.yaml")) | set(Path(directory).glob("*.yml")))
    for path in paths:
        try:
            tasks.append(load_task(path))
        except TaskError as e:
            errors.append(e)
        except Exception as e:  # noqa: BLE001 - any surprise still isolates
            errors.append(TaskError(path, f"unexpected error: {e}"))
    errors += bundle_errors(tasks)
    return tasks, errors


def _parse_sources(path, source, task_id) -> tuple:
    """`source:` accepts a single mapping or a list of them.

    A single unnamed source keeps `source.id == task_id`. That is not cosmetic:
    the store already holds state under the bare task id for existing tasks,
    and changing the key would look exactly like a brand new source — first
    run, fresh watermark, ten items re-reported.
    """
    entries = source if isinstance(source, list) else [source]
    if not entries:
        raise TaskError(path, "source list is empty")

    out, seen = [], set()
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            raise TaskError(path, "each source must be a mapping")
        unknown = set(e) - {"type", "url", "id", "run"}
        if unknown:
            raise TaskError(path, f"unknown source key(s): {sorted(unknown)}")
        if e.get("type") not in SOURCE_TYPES:
            raise TaskError(path, f"source.type {e.get('type')!r} is not supported")

        # `url` and `run` are the two mutually exclusive ways to address a
        # source, and accepting both would leave `locator` silently picking a
        # winner. A shell check with a url is a copy-paste error, not a config.
        url, command, inbox = e.get("url"), "", ""
        # `shell` and `shell-items` are addressed by a command, not a url.
        is_command = getattr(SOURCE_TYPES[e["type"]], "COMMAND_SOURCE", False)
        impl = SOURCE_TYPES[e["type"]]
        if getattr(impl, "INBOX_SOURCE", False):
            # Addressed by a bare directory name, and that name is the
            # `id`. It becomes a path under the inbox, so it is checked here
            # at load, before anything can build a path from it (and again in
            # the source, which is the one that touches the disk).
            if url is not None or "run" in e:
                raise TaskError(path, "an inbox source takes `id`, not `url` or `run`")
            inbox = e.get("id")
            if not impl.valid_name(inbox):
                raise TaskError(path, f"inbox source needs an `id` matching "
                                      f"{impl.NAME_RE.pattern}, got {inbox!r}")
            url = ""
        elif is_command:
            if url is not None:
                raise TaskError(path, f"a {e['type']} source takes `run`, not `url`")
            command = e.get("run")
            if not isinstance(command, str) or not command.strip():
                raise TaskError(path, f"{e['type']} source needs a non-empty `run`")
            command, url = command.strip(), ""
        else:
            if "run" in e:
                raise TaskError(path, f"`run` is for check sources, not {e['type']!r}")
            if not isinstance(url, str) or not re.match(r"^https?://", url):
                raise TaskError(path, f"source.url {url!r} is not http(s)")

        sid = e.get("id")
        if sid is None:
            # A shell check has no url to slug, so an unnamed one in a list has
            # nothing stable to key state on. Naming it is the cheap fix, and
            # demanding the name is better than inventing `check-2`, which
            # reorders into a different check the day one is deleted.
            if len(entries) > 1 and is_command:
                raise TaskError(path, f"a {e['type']} source in a list needs an `id`")
            sid = task_id if len(entries) == 1 else f"{task_id}/{_slug(url)}"
        elif len(entries) > 1 or sid != task_id:
            sid = sid if sid.startswith(f"{task_id}") else f"{task_id}/{sid}"
        if not ID_RE.match(sid.split("/")[-1]):
            raise TaskError(path, f"source id {sid!r} is not filename-safe")
        if sid in seen:
            raise TaskError(path, f"duplicate source id {sid!r}")
        seen.add(sid)
        out.append(Source(sid, e["type"], url, command, inbox))
    return tuple(out)


def _slug(url: str) -> str:
    """A readable, stable key from a URL. Reddit's /r/<name>/.rss and a blog's
    /atom.xml both need to produce something a human can recognise in a broken
    source report."""
    parts = [p for p in re.split(r"[/.]", url.split("://", 1)[-1])
             if p and p not in ("www", "rss", "xml", "atom", "feed", "com",
                                "org", "net", "io", "en", "docs")]
    return re.sub(r"[^a-z0-9._-]", "-", "-".join(parts[-2:]).lower()) or "src"


def parse_schedule(s: str) -> dict:
    m = SCHEDULE_EVERY_RE.match(s)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        seconds = n * 60 if unit == "m" else n * 3600
        return {"kind": "every", "seconds": seconds}
    m = SCHEDULE_DAILY_RE.match(s)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2))
        if hour > 23 or minute > 59:
            raise TaskError("<schedule>", f"invalid time in schedule: {s!r}")
        return {"kind": "daily", "hour": hour, "minute": minute}
    raise TaskError("<schedule>", f"unrecognised schedule: {s!r}")


def parse_window(s: str) -> tuple[int, int]:
    """"HH:MM-HH:MM" as minutes past midnight. A start later than the end means
    the window wraps midnight (22:00-06:00), which is a legitimate thing to
    want and would otherwise parse as a window that is never open."""
    m = WINDOW_RE.match(s or "")
    if not m:
        raise TaskError("<window>", f"unrecognised window: {s!r}")
    sh, sm, eh, em = (int(g) for g in m.groups())
    if sh > 23 or eh > 23 or sm > 59 or em > 59:
        raise TaskError("<window>", f"invalid time in window: {s!r}")
    start, end = sh * 60 + sm, eh * 60 + em
    if start == end:
        raise TaskError("<window>", f"window {s!r} is zero-length")
    return start, end


def in_window(window: str | None, now: float, tz_offset_hours=None) -> bool:
    """No window declared means always open — the existing tasks must keep
    behaving exactly as they did."""
    if not window:
        return True
    start, end = parse_window(window)
    struct = (time.localtime(now) if tz_offset_hours is None
              else time.gmtime(now + tz_offset_hours * 3600))
    minute = struct.tm_hour * 60 + struct.tm_min
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end       # wraps midnight


def is_due(schedule: str, last_run: int | None, now: float, tz_offset_hours=None,
           window: str | None = None) -> bool:
    """A new task (last_run is None) is due on its next tick — waiting for a
    second tick before ever firing would make a freshly added task look dead.

    The window is checked FIRST, and it gates running rather than sending. A
    task held outside its window never fetches, never pays a model and never
    records a run, so it simply becomes due again the moment the window opens.
    Suppressing at the delivery seam instead would have spent the money at
    03:00 to produce a digest nobody could be shown.

    This deliberately does not touch the health alerter (R25/R42b): the host being
    broken still interrupts at any hour. Only content digests keep hours.
    """
    if schedule == BUNDLED:
        return False            # Its bundle runs it, never the dispatcher

    if not in_window(window, now, tz_offset_hours):
        return False

    if last_run is None:
        return True

    parsed = parse_schedule(schedule)
    if parsed["kind"] == "every":
        return now - last_run >= parsed["seconds"]

    # "daily at HH:MM": fire if last_run predates the most recent occurrence.
    # Anchoring to the *most recent* occurrence — rather than requiring an
    # exact-minute match — is what makes a late tick (07:03 for a 07:00
    # schedule) still fire instead of silently skipping the whole day.
    return last_run < _daily_occurrence(parsed, now, tz_offset_hours)


def _daily_occurrence(parsed, now, tz_offset_hours=None) -> float:
    """The most recent wall-clock HH:MM at or before `now`."""
    if tz_offset_hours is None:
        now_struct = time.localtime(now)
    else:
        now_struct = time.gmtime(now + tz_offset_hours * 3600)

    occurrence = _combine(now_struct, parsed["hour"], parsed["minute"], tz_offset_hours)
    if occurrence > now:
        occurrence -= 86400  # today's time hasn't happened yet; use yesterday's
    return occurrence


def cycle_start(schedule: str, now: float, tz_offset_hours=None) -> float:
    """When the current schedule cycle began. Dispatch uses it to decide
    whether a stuck unit already belongs to this cycle: "daily at
    07:30" starts at the latest 07:30, "every 6h" is a sliding window of one
    interval. Shares is_due's occurrence logic so the two cannot disagree
    about where a day starts."""
    parsed = parse_schedule(schedule)
    if parsed["kind"] == "every":
        return now - parsed["seconds"]
    return _daily_occurrence(parsed, now, tz_offset_hours)


def _combine(struct, hour, minute, tz_offset_hours):
    """Rebuilds a timestamp for `struct`'s calendar date at HH:MM, in the same
    clock (local or the tz_offset test seam) that `now` was read in."""
    if tz_offset_hours is None:
        return time.mktime((struct.tm_year, struct.tm_mon, struct.tm_mday,
                             hour, minute, 0, 0, 0, -1))
    # Test seam: treat tz_offset_hours as a fixed UTC offset so the daily
    # logic is verifiable without depending on the machine's timezone or DST.
    import calendar
    ts = calendar.timegm((struct.tm_year, struct.tm_mon, struct.tm_mday,
                          hour, minute, 0, 0, 0, -1))
    return ts - tz_offset_hours * 3600

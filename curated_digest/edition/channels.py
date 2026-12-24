"""Edition configuration, and the writers that turn a channel into a card.

  <config home>/edition/edition.yaml       title, channels (tile order), and
                                           optional theme, site_dir, limits,
                                           and the answers keys
  <config home>/edition/channels/<id>.yaml id, title, writer, optional
                                           max_screens (1..6), accent, lead, inline, return

R9 in spirit: a broken channel file is reported against that file and the
other channels still load. Unknown keys are errors, not ignored, so a typo
in a limit cannot silently leave the default in force.
"""
import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .. import config, runner
from ..task import ID_RE
from .errors import EditionConfigError, WriterError  # noqa: F401  (re-exported)
from .model_writer import ModelWriter

DEFAULT_THEME = Path(__file__).resolve().parent / "theme" / "default"
DEFAULT_MAX_SCREENS = 3
RETURN_SCREENS = 2   # A return channel: the Home panel and the catch-up page
MAX_SCREENS_CEILING = 6
# Channel identity colours, a fixed named palette (hex values live in the
# theme). The first eight are assigned by channel order when a channel declares
# none; `grey` is only ever declared.
ACCENTS = ("blue", "teal", "green", "olive", "orange", "brown", "purple",
           "magenta", "grey")
ACCENT_CYCLE = 8
LEGACY_ACCENT_RE = re.compile(r"accent-([1-8])")
# The answers keys. A base is a path on the site's own host or an absolute
# http(s) url; neither may carry a query, fragment, quote or space.
ANSWERS_PATH_RE = re.compile(r"/[A-Za-z0-9._~/-]+")
ANSWERS_URL_RE = re.compile(r"https?://[^\s?#\"'<>]+")
BACK_URL_RE = re.compile(r"[A-Za-z0-9._~/-]*")
LOGIN_MAX = 200
DEFAULT_TTL_HOURS = 36
MAX_TTL_HOURS = 24 * 30
DEFAULT_LIMITS = {"max_blocks_per_screen": 12, "max_chars_per_screen": 1400}
# A writer that prints forever is killed, not buffered (as in sources/shell).
# 256 KB of card text plus the base64 of the most pictures a card may carry (card.PICTURES_B64_MAX).
MAX_CARD_BYTES = 256_000 + 1_400_000

# R32: a writer is a command that may read the open web, so its environment is
# built up from nothing. Same keep-list as the shell source, plus the instance
# path variables the runner forwards so a relocated instance still resolves.
ENV_ALLOW = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "TZ")


def _env() -> dict:
    env = {k: os.environ[k] for k in ENV_ALLOW if k in os.environ}
    env.update({k: v for k, v in os.environ.items() if k in runner.INSTANCE_PATHS})
    env.setdefault("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin")
    return env


class ShellWriter:
    """Runs a command, no shell; stdout is the card."""
    required, optional = {"command"}, {"timeout"}

    @staticmethod
    def check(spec, path):
        cmd = spec["command"]
        if not isinstance(cmd, str):
            raise EditionConfigError(path, "writer.command must be a string")
        try:
            argv = shlex.split(cmd)
        except ValueError as e:
            raise EditionConfigError(path, f"writer.command: {e}") from e
        if not argv:
            raise EditionConfigError(path, "writer.command is empty")
        t = spec.get("timeout", 60)
        if isinstance(t, bool) or not isinstance(t, int) or not 1 <= t <= 600:
            raise EditionConfigError(path, "writer.timeout must be 1..600 seconds")

    @staticmethod
    def run(spec, edition_dir, **_kw) -> str:
        argv = shlex.split(spec["command"])
        timeout = spec.get("timeout", 60)
        try:
            p = subprocess.run(argv, cwd=str(edition_dir), env=_env(),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise WriterError(f"writer timed out after {timeout}s") from e
        except OSError as e:
            raise WriterError(f"writer could not run: {e}") from e
        if p.returncode != 0:
            tail = (p.stderr or b"").decode("utf-8", "replace").strip().splitlines()
            raise WriterError(f"writer exited {p.returncode}: "
                              f"{tail[-1][:200] if tail else 'no output'}")
        if len(p.stdout) > MAX_CARD_BYTES:
            raise WriterError("writer output over the size limit")
        return p.stdout.decode("utf-8", "replace")


class FileWriter:
    """Reads a card from a file: samples and tests."""
    required, optional = {"path"}, set()

    @staticmethod
    def check(spec, path):
        if not isinstance(spec["path"], str) or not spec["path"]:
            raise EditionConfigError(path, "writer.path must be a non-empty string")

    @staticmethod
    def run(spec, edition_dir, **_kw) -> str:
        p = Path(spec["path"]).expanduser()
        p = p if p.is_absolute() else Path(edition_dir) / p
        try:
            if p.stat().st_size > MAX_CARD_BYTES:
                raise WriterError("card file over the size limit")
            return p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            raise WriterError(f"card file unreadable: {e}") from e


# EXTENSION POINT: a writer type is an object with `required`/`optional`
# key sets, `check(spec, path)` raising EditionConfigError, and
# `run(spec, edition_dir, *, channel, limits) -> str` returning card JSON text
# or raising WriterError. The `model` writer keeps R20 (no tools) and
# its output goes through card.validate like any other (R31).
WRITERS = {"shell": ShellWriter, "file": FileWriter}

WRITERS["model"] = ModelWriter


@dataclass(frozen=True)
class Channel:
    id: str
    title: str
    writer: dict
    max_screens: int = DEFAULT_MAX_SCREENS
    accent: str = "blue"
    lead: bool = False  # The tile carries the day's headline (two lines)
    # The card this writer stores is a stand-in that a later step replaces
    # (and clears in edition.json). Until then the freshness line counts it as
    # not OK.
    placeholder: bool = False
    # False keeps the channel out of the end-page "not worth reading" ask
    # (a channel that is itself a question, or one that is never skippable).
    end_feedback: bool = True
    # The channel's first screen is the panel on Home that greets a reader back
    # after missed days, its second the catch-up page. At most one per edition;
    # it is in no list, count or page chain of the day's own edition.
    returns: bool = False
    # A `lead` whose card is one screen of plain paragraphs may be drawn in the front
    # page's lead block in place of its detail line, with no page of its own, when
    # the text fits there (R88). Needs `lead`; opt-in.
    inline: bool = False


@dataclass(frozen=True)
class EditionConfig:
    title: str
    channels: tuple
    edition_dir: Path
    theme: Path = DEFAULT_THEME
    site_dir: Path = field(default=None)
    limits: dict = field(default_factory=lambda: dict(DEFAULT_LIMITS))
    # With answers_url None, asks render as plain text and nothing is
    # minted; allowed_logins None means no identity check (loopback and the
    # operator's proxy are then the only wall).
    answers_url: str | None = None
    back_url: str = "../../"
    allowed_logins: tuple | None = None
    answer_ttl_hours: int = DEFAULT_TTL_HOURS
    allowed_hosts: tuple | None = None
    # `end: {feedback: true}` puts the "anything not worth reading" ask on
    # the end page.
    end_feedback: bool = False
    # The view beacon and its route. On by default, and only ever active
    # when answers_url is set; `views: false` removes both.
    views: bool = True
    # Channel-like ids an operator tool outside the build may mint asks under
    # (`edition answers mint-external`). Empty: the command refuses.
    external_asks: tuple = ()

    @property
    def root(self) -> Path:
        """Where editions are stored (the write stage's output)."""
        return config.state_dir() / "edition"


def _yaml(path):
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise EditionConfigError(path, f"unreadable: {e}") from e
    if not isinstance(data, dict):
        raise EditionConfigError(path, "must be a mapping")
    return data


def _keys(data, path, required, optional=()):
    missing = set(required) - set(data)
    if missing:
        raise EditionConfigError(path, f"missing {sorted(missing)}")
    extra = set(data) - set(required) - set(optional)
    if extra:
        raise EditionConfigError(path, f"unknown keys {sorted(extra)}")


def _text(data, key, path):
    v = data[key]
    if not isinstance(v, str) or not v.strip():
        raise EditionConfigError(path, f"{key} must be a non-empty string")
    return v.strip()


def _answers_keys(d, path) -> dict:
    """Validate the answers keys of edition.yaml."""
    out = {}
    if "answers_url" in d:
        u = d["answers_url"]
        if (not isinstance(u, str) or u in ("", "/")
                or not (ANSWERS_URL_RE.fullmatch(u)
                        or (ANSWERS_PATH_RE.fullmatch(u) and not u.startswith("//")))):
            raise EditionConfigError(
                path, "answers_url must be a path like /morning/a or an http(s) url "
                      "with no query, fragment or quote")
        out["answers_url"] = u.rstrip("/")
    if "back_url" in d:
        u = d["back_url"]
        if not isinstance(u, str) or not (ANSWERS_URL_RE.fullmatch(u)
                                          or BACK_URL_RE.fullmatch(u)):
            raise EditionConfigError(
                path, "back_url must be a relative or absolute path or an http(s) url")
        out["back_url"] = u
    if "allowed_logins" in d:
        v = d["allowed_logins"]
        if (not isinstance(v, list) or not v
                or not all(isinstance(x, str) and x.strip() and len(x) <= LOGIN_MAX
                           and x == x.strip() for x in v)):
            raise EditionConfigError(path, "allowed_logins must be a non-empty list of strings")
        out["allowed_logins"] = tuple(v)
    if "allowed_hosts" in d:
        v = d["allowed_hosts"]
        if (not isinstance(v, list) or not v
                or not all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9.:\[\]-]{1,255}", x)
                           for x in v)):
            raise EditionConfigError(
                path, "allowed_hosts must be a non-empty list of host[:port] strings")
        out["allowed_hosts"] = tuple(x.lower() for x in v)
    if "answer_ttl_hours" in d:
        v = d["answer_ttl_hours"]
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= MAX_TTL_HOURS:
            raise EditionConfigError(path, f"answer_ttl_hours must be 1..{MAX_TTL_HOURS}")
        out["answer_ttl_hours"] = v
    return out


def _views_key(d, path) -> dict:
    """Validate `views` of edition.yaml."""
    if "views" not in d:
        return {}
    if not isinstance(d["views"], bool):
        raise EditionConfigError(path, "views must be true or false")
    return {"views": d["views"]}


EXTERNAL_ID_MAX = 64
RESERVED_PAGE_IDS = ("brief",)   # brief-<n>.html is the In brief page
RESERVED_CHANNEL_IDS = ("_end", "all-good")   # answers.FEEDBACK_CHANNEL, FEEDBACK_ALL_GOOD


def _external_asks_key(d, path, channel_ids) -> dict:
    """Validate `external_asks` of edition.yaml: channel-like ids, none of
    them a channel of this edition, `_end` or `all-good`."""
    if "external_asks" not in d:
        return {}
    v = d["external_asks"]
    if (not isinstance(v, list) or not v
            or not all(isinstance(x, str) and len(x) <= EXTERNAL_ID_MAX
                       and ID_RE.fullmatch(x) for x in v)):
        raise EditionConfigError(
            path, f"external_asks must be a non-empty list of ids ({ID_RE.pattern}, "
                  f"at most {EXTERNAL_ID_MAX} characters)")
    if len(set(v)) != len(v):
        raise EditionConfigError(path, "external_asks lists an id twice")
    for x in v:
        if x in channel_ids or x in RESERVED_CHANNEL_IDS:
            raise EditionConfigError(
                path, f"external_asks id {x!r} collides with a channel id or a reserved id")
    return {"external_asks": tuple(v)}


FEEDBACK_ANSWER_ID_RE = re.compile(r"[a-z][a-z0-9_-]{0,15}")   # actions.ACTION_ID_RE
FEEDBACK_ALL_GOOD = "all-good"


def _end_keys(d, path, has_answers_url) -> dict:
    """Validate `end:` of edition.yaml."""
    if "end" not in d:
        return {}
    e = d["end"]
    if not isinstance(e, dict):
        raise EditionConfigError(path, "end must be a mapping")
    _keys(e, path, (), {"feedback"})
    fb = e.get("feedback", False)
    if not isinstance(fb, bool):
        raise EditionConfigError(path, "end.feedback must be true or false")
    if fb and not has_answers_url:
        raise EditionConfigError(path, "end.feedback needs answers_url")
    return {"end_feedback": fb}


def load_channel(path, position=0) -> Channel:
    path = Path(path)
    d = _yaml(path)
    _keys(d, path, {"id", "title", "writer"},
          {"max_screens", "accent", "lead", "inline", "placeholder", "end_feedback", "return"})
    cid = d["id"]
    if not isinstance(cid, str) or not ID_RE.fullmatch(cid):
        raise EditionConfigError(path, f"id must match {ID_RE.pattern}")
    if cid != path.stem:
        raise EditionConfigError(path, f"id {cid!r} must match the file name")
    if cid in RESERVED_PAGE_IDS:
        raise EditionConfigError(path, f"id {cid!r} is reserved (the In brief page's file name)")
    w = d["writer"]
    if not isinstance(w, dict) or w.get("type") not in WRITERS:
        raise EditionConfigError(path, f"writer.type must be one of {sorted(WRITERS)}")
    returns = d.get("return", False)
    if not isinstance(returns, bool):
        raise EditionConfigError(path, "return must be true or false")
    if returns and w["type"] == "model":   # Its rows come from a deterministic writer only
        raise EditionConfigError(path, "a return channel needs a shell or file writer "
                                       "(a model may not write rows)")
    impl = WRITERS[w["type"]]
    _keys({k: v for k, v in w.items() if k != "type"}, path,
          impl.required, impl.optional)
    impl.check(w, path)
    n = d.get("max_screens", RETURN_SCREENS if returns else DEFAULT_MAX_SCREENS)
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_SCREENS_CEILING:
        raise EditionConfigError(path, f"max_screens must be 1..{MAX_SCREENS_CEILING}")
    if w["type"] == "model" and w.get("max_screens", 1) > n:
        raise EditionConfigError(path, "writer.max_screens exceeds the channel's max_screens")
    accent = d.get("accent", ACCENTS[position % ACCENT_CYCLE])
    legacy = LEGACY_ACCENT_RE.fullmatch(accent) if isinstance(accent, str) else None
    if legacy:  # legacy `accent-N` still loads: the Nth palette colour
        accent = ACCENTS[int(legacy.group(1)) - 1]
    if accent not in ACCENTS:
        raise EditionConfigError(
            path, f"accent must be one of {', '.join(ACCENTS)} (got {accent!r})")
    lead = d.get("lead", False)
    if not isinstance(lead, bool):
        raise EditionConfigError(path, "lead must be true or false")
    inline = d.get("inline", False)
    if not isinstance(inline, bool):
        raise EditionConfigError(path, "inline must be true or false")
    if inline and not lead:
        raise EditionConfigError(path, "inline needs lead: true")
    placeholder = d.get("placeholder", False)
    if not isinstance(placeholder, bool):
        raise EditionConfigError(path, "placeholder must be true or false")
    end_fb = d.get("end_feedback", True)
    if not isinstance(end_fb, bool):
        raise EditionConfigError(path, "end_feedback must be true or false")
    if returns:
        # It is no headline of the day and it has no "not worth reading" button.
        if n > RETURN_SCREENS:
            raise EditionConfigError(path, f"a return channel has at most {RETURN_SCREENS} screens")
        if lead:
            raise EditionConfigError(path, "a return channel cannot be the lead")
        if "end_feedback" in d and end_fb:
            raise EditionConfigError(path, "a return channel has no end feedback")
        end_fb = False
    return Channel(cid, _text(d, "title", path), dict(w), n, accent, lead, placeholder,
                   end_fb, returns, inline)


def load(edition_dir=None):
    """Returns (EditionConfig | None, [EditionConfigError]). The config is
    None only when edition.yaml itself is unusable; a bad channel is dropped
    from `channels` and reported, so the rest of the edition still builds."""
    root = Path(edition_dir or config.edition_dir())
    path = root / "edition.yaml"
    errors = []
    try:
        d = _yaml(path)
        _keys(d, path, {"title", "channels"},
              {"theme", "site_dir", "limits", "answers_url", "back_url",
               "allowed_logins", "answer_ttl_hours", "allowed_hosts", "end",
               "views", "external_asks"})
        title = _text(d, "title", path)
        ids = d["channels"]
        if (not isinstance(ids, list) or not ids
                or not all(isinstance(i, str) and ID_RE.fullmatch(i) for i in ids)):
            raise EditionConfigError(path, "channels must be a non-empty list of ids")
        if len(set(ids)) != len(ids):
            raise EditionConfigError(path, "channels lists an id twice")
        limits = dict(DEFAULT_LIMITS)
        raw = d.get("limits", {})
        if not isinstance(raw, dict):
            raise EditionConfigError(path, "limits must be a mapping")
        _keys(raw, path, (), DEFAULT_LIMITS)
        for k, v in raw.items():
            if isinstance(v, bool) or not isinstance(v, int) or v < 1:
                raise EditionConfigError(path, f"limits.{k} must be a positive integer")
            limits[k] = v
        paths = {}
        for k in ("theme", "site_dir"):
            if k in d:
                if not isinstance(d[k], str) or not d[k]:
                    raise EditionConfigError(path, f"{k} must be a path")
                p = Path(d[k]).expanduser()
                paths[k] = p if p.is_absolute() else root / p
        answers_cfg = _answers_keys(d, path)
        answers_cfg.update(_end_keys(d, path, "answers_url" in answers_cfg))
        answers_cfg.update(_views_key(d, path))
        answers_cfg.update(_external_asks_key(d, path, ids))
    except EditionConfigError as e:
        return None, [e]

    channels = []
    for i, cid in enumerate(ids):
        try:
            channels.append(load_channel(root / "channels" / f"{cid}.yaml", i))
        except EditionConfigError as e:
            errors.append(e)
    if answers_cfg.get("end_feedback"):
        # A channel id is also an answer id, so it must fit that grammar.
        for ch in channels:
            if not ch.end_feedback:      # It has no answer slot, so its id is free
                continue
            if not FEEDBACK_ANSWER_ID_RE.fullmatch(ch.id) or ch.id == FEEDBACK_ALL_GOOD:
                errors.append(EditionConfigError(
                    root / "channels" / f"{ch.id}.yaml",
                    f"id {ch.id!r} cannot be an end.feedback answer id "
                    f"({FEEDBACK_ANSWER_ID_RE.pattern}, not {FEEDBACK_ALL_GOOD!r})"))
    seen_return = None
    for ch in list(channels):    # At most one return channel; the first in edition order wins
        if ch.returns and seen_return:
            channels.remove(ch)
            errors.append(EditionConfigError(
                root / "channels" / f"{ch.id}.yaml",
                f"only one channel may set return (already {seen_return!r})"))
        elif ch.returns:
            seen_return = ch.id
    cfg = EditionConfig(title, tuple(channels), root,
                        paths.get("theme", DEFAULT_THEME),
                        paths.get("site_dir", config.state_dir() / "edition" / "site"),
                        limits, **answers_cfg)
    return cfg, errors

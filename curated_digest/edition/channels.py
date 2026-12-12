"""D47: edition configuration, and the writers that turn a channel into a card.

  <config home>/edition/edition.yaml       title, channels (tile order), and
                                           optional theme, site_dir, limits
  <config home>/edition/channels/<id>.yaml id, title, writer, optional
                                           max_screens (1..6), accent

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

DEFAULT_THEME = Path(__file__).resolve().parent / "theme" / "default"
DEFAULT_MAX_SCREENS = 3
MAX_SCREENS_CEILING = 6
ACCENT_COUNT = 8
ACCENT_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
DEFAULT_LIMITS = {"max_blocks_per_screen": 12, "max_chars_per_screen": 1400}
# A writer that prints forever is killed, not buffered (as in sources/shell).
MAX_CARD_BYTES = 256_000

# R32: a writer is a command that may read the open web, so its environment is
# built up from nothing. Same keep-list as the shell source, plus the instance
# path variables the runner forwards so a relocated instance still resolves.
ENV_ALLOW = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "TZ")


class EditionConfigError(ValueError):
    """A config file that cannot be used. The message names the file."""

    def __init__(self, path, why):
        super().__init__(f"{path}: {why}")
        self.path = path


class WriterError(RuntimeError):
    """A writer could not produce card text. The channel goes stale or
    unavailable (R36); the edition still builds."""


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
    def run(spec, edition_dir) -> str:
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
    def run(spec, edition_dir) -> str:
        p = Path(spec["path"]).expanduser()
        p = p if p.is_absolute() else Path(edition_dir) / p
        try:
            if p.stat().st_size > MAX_CARD_BYTES:
                raise WriterError("card file over the size limit")
            return p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            raise WriterError(f"card file unreadable: {e}") from e


# EXTENSION POINT (D47): a writer type is an object with `required`/`optional`
# key sets, `check(spec, path)` raising EditionConfigError, and
# `run(spec, edition_dir) -> str` returning card JSON text or raising
# WriterError. A model writer registers here later; it must keep R20 (no
# tools) and its output goes through card.validate like any other (R31).
WRITERS = {"shell": ShellWriter, "file": FileWriter}


@dataclass(frozen=True)
class Channel:
    id: str
    title: str
    writer: dict
    max_screens: int = DEFAULT_MAX_SCREENS
    accent: str = "accent-1"


@dataclass(frozen=True)
class EditionConfig:
    title: str
    channels: tuple
    edition_dir: Path
    theme: Path = DEFAULT_THEME
    site_dir: Path = field(default=None)
    limits: dict = field(default_factory=lambda: dict(DEFAULT_LIMITS))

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


def load_channel(path, position=0) -> Channel:
    path = Path(path)
    d = _yaml(path)
    _keys(d, path, {"id", "title", "writer"}, {"max_screens", "accent"})
    cid = d["id"]
    if not isinstance(cid, str) or not ID_RE.fullmatch(cid):
        raise EditionConfigError(path, f"id must match {ID_RE.pattern}")
    if cid != path.stem:
        raise EditionConfigError(path, f"id {cid!r} must match the file name")
    w = d["writer"]
    if not isinstance(w, dict) or w.get("type") not in WRITERS:
        raise EditionConfigError(path, f"writer.type must be one of {sorted(WRITERS)}")
    impl = WRITERS[w["type"]]
    _keys({k: v for k, v in w.items() if k != "type"}, path,
          impl.required, impl.optional)
    impl.check(w, path)
    n = d.get("max_screens", DEFAULT_MAX_SCREENS)
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_SCREENS_CEILING:
        raise EditionConfigError(path, f"max_screens must be 1..{MAX_SCREENS_CEILING}")
    accent = d.get("accent", f"accent-{position % ACCENT_COUNT + 1}")
    if not isinstance(accent, str) or not ACCENT_RE.fullmatch(accent):
        raise EditionConfigError(path, "accent must be a token like accent-1")
    return Channel(cid, _text(d, "title", path), dict(w), n, accent)


def load(edition_dir=None):
    """Returns (EditionConfig | None, [EditionConfigError]). The config is
    None only when edition.yaml itself is unusable; a bad channel is dropped
    from `channels` and reported, so the rest of the edition still builds."""
    root = Path(edition_dir or config.edition_dir())
    path = root / "edition.yaml"
    errors = []
    try:
        d = _yaml(path)
        _keys(d, path, {"title", "channels"}, {"theme", "site_dir", "limits"})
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
    except EditionConfigError as e:
        return None, [e]

    channels = []
    for i, cid in enumerate(ids):
        try:
            channels.append(load_channel(root / "channels" / f"{cid}.yaml", i))
        except EditionConfigError as e:
            errors.append(e)
    cfg = EditionConfig(title, tuple(channels), root,
                        paths.get("theme", DEFAULT_THEME),
                        paths.get("site_dir", config.state_dir() / "edition" / "site"),
                        limits)
    return cfg, errors

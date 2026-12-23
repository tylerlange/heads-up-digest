"""R88: a picture or short silent clip an item may carry.

The path comes from a deterministic check's output (`shell-items`) and is
honoured only when the task opted in with `media: <directory>`. This module is
the whole of the trust decision: the file is resolved, checked and read here,
and what is uploaded is the bytes that were checked, not a path that could
change underneath. Anything that does not pass is a `MediaRejected` with a
short reason; the caller delivers the item as text and logs one line.
"""
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

PHOTO_MAX = 5 * 1024 * 1024
CLIP_MAX = 10 * 1024 * 1024
CAPTION_MAX = 1024               # Telegram's limit on a media caption
MAX_PER_RUN = 10                 # media messages one run sends; the rest wait

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
# extension -> (kind, size limit). `kind` is the Telegram send method's noun.
TYPES = {".jpg": ("photo", PHOTO_MAX), ".jpeg": ("photo", PHOTO_MAX),
         ".png": ("photo", PHOTO_MAX), ".mp4": ("animation", CLIP_MAX)}


class MediaRejected(Exception):
    """The reason is safe to log: it never carries file content."""


@dataclass(frozen=True)
class Loaded:
    kind: str                    # photo | animation
    name: str                    # file name, for logs and the dry run
    data: bytes = field(repr=False)
    content_type: str = ""


def _magic_ok(ext, head) -> bool:
    if ext in (".jpg", ".jpeg"):
        return head[:3] == b"\xff\xd8\xff"
    if ext == ".png":
        return head[:8] == PNG_MAGIC
    return head[4:8] == b"ftyp"          # .mp4


def load(path, root) -> Loaded:
    """The checked file at `path`, which must lie inside directory `root`."""
    if not isinstance(path, str) or not path or "\x00" in path:
        raise MediaRejected("not a usable path")
    if not os.path.isabs(path):
        raise MediaRejected("path is not absolute")
    try:
        real_root = Path(root).resolve(strict=True)
        real = Path(path).resolve(strict=True)
    except (OSError, RuntimeError):
        raise MediaRejected("path or media directory not found") from None
    if real != real_root and real_root not in real.parents:
        raise MediaRejected("path is outside the media directory")
    ext = real.suffix.lower()
    if ext not in TYPES:
        raise MediaRejected(f"unsupported extension {ext or '(none)'}")
    kind, limit = TYPES[ext]
    try:
        # Before open(): opening a FIFO would block the run on a writer.
        if not stat.S_ISREG(real.stat().st_mode):
            raise MediaRejected("not a regular file")
        fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        raise MediaRejected("file could not be opened") from None
    with os.fdopen(fd, "rb") as fh:
        # Where /proc exists, confirm the file actually opened is inside the
        # root (a swap between resolve and open); elsewhere keep the checks above.
        try:
            opened = Path(os.readlink(f"/proc/self/fd/{fh.fileno()}"))
        except OSError:
            opened = None
        if opened is not None and real_root not in opened.parents:
            raise MediaRejected("opened file is outside the media directory")
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise MediaRejected("not a regular file")
        if st.st_size > limit:
            raise MediaRejected(f"larger than {limit // (1024 * 1024)} MB")
        data = fh.read(limit + 1)
    if len(data) > limit:
        raise MediaRejected(f"larger than {limit // (1024 * 1024)} MB")
    if not _magic_ok(ext, data[:12]):
        raise MediaRejected("content does not match its extension")
    ctype = {"photo": "image/png" if ext == ".png" else "image/jpeg",
             "animation": "video/mp4"}[kind]
    return Loaded(kind, real.name, data, ctype)

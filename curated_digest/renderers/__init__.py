"""R3: renderers turn curated items into an artifact. A renderer must not
fetch, judge, or deliver — that separation is what lets the Telegram digest and
a styled print edition be two renderers over the same content rather than two
projects."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class MediaMessage:
    """One item delivered as its own picture or clip message (R88). It is
    confirmed or not on its own, so state advances per message."""
    key: str                    # member task id in a bundle, else ""
    item_id: str
    kind: str                   # photo | animation
    name: str
    data: bytes = field(repr=False)
    content_type: str
    caption: str                # HTML, at most 1024 characters
    buttons: tuple = ()         # rows of (label, callback data)


@dataclass(frozen=True)
class Artifact:
    body: str
    kind: str = "text"          # text | html | pdf
    title: str | None = None
    # The item ids this artifact actually put in front of the reader, in the
    # order it presented them. The caller advances "already reported" state on
    # exactly these — a renderer that caps its tiers has dropped findings the
    # curator kept, and marking those reported loses them for good (R14).
    rendered_ids: tuple[str, ...] = ()
    # Inline buttons, as rows of (label, callback data). Formatting is the
    # renderer's (R28); a channel that cannot show buttons ignores them, and
    # the text still stands on its own.
    buttons: tuple = ()
    # For each row of `buttons`, the index of the body line it belongs to
    # (split on "\n"), so a channel that splits a long message can put each
    # row under its own bullet. Empty: every row goes on the last chunk.
    button_lines: tuple = ()
    # A bundle presents several tasks' items in one message. Each entry is
    # (task id, item ids presented), so the caller advances each member's
    # state on exactly what it showed (R14). Empty for a single task, whose
    # ids are `rendered_ids`.
    sections: tuple = ()
    # Items sent as their own picture messages, after the text. `body` may be
    # empty when these are all there is; the channel then sends no text.
    media: tuple = ()

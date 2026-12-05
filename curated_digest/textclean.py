"""Text that reached us from outside the engine and is about to be shown to a
reader. Shared by curate (D39 verbatim lines) and the inbox source (D46), and
kept free of every other engine import so a source can use it without pulling
in providers or renderers (and without an import cycle through curate)."""
import re

# Characters that must not reach a phone from untrusted text: C0/C1 controls,
# bidi controls (U+202A-202E, U+2066-2069), which can reorder a line so it reads
# as something it is not, and zero-width characters.
STRIP_RE = re.compile(
    "[\x00-\x1f\x7f-\x9f‪-‮⁦-⁩"
    "​-‍⁠﻿]")


def single_line(text, limit=None) -> str:
    """One line, controls removed, capped at `limit` characters with an
    ellipsis. Whitespace is collapsed first (so \\n and \\t become spaces rather
    than vanishing) and again after the strip, because deleting a character
    can leave two spaces."""
    text = " ".join((text or "").split())
    text = " ".join(STRIP_RE.sub("", text).split())
    if limit is not None and len(text) > limit:
        text = text[:limit - 1].rstrip() + "…"
    return text


def multi_line(text, limit) -> str:
    """Like single_line but keeps line breaks, for bodies. Tabs become spaces,
    CR is dropped, every other control is deleted, blank runs collapse."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    lines = [STRIP_RE.sub("", ln).rstrip() for ln in text.split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    return text[:limit].strip()

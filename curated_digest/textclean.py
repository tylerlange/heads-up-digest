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


# R29/R30: the one place an untrusted item is made unable to close its own
# `<untrusted_item>` block. Controls and zero-width characters go first, so a
# tag split by one cannot survive; the tag strip then repeats until nothing
# changes, so nesting like `</untrusted_</untrusted_item>item>` cannot rebuild
# itself; last, any remaining fragment of the tag name is removed outright.
DELIM_RE = re.compile(r"</?untrusted_item\b[^>]*>", re.I)
DELIM_FRAGMENT_RE = re.compile(r"<untrusted_item|</untrusted", re.I)


def strip_delimiters(text) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    text = "\n".join(STRIP_RE.sub("", ln) for ln in text.split("\n"))
    while True:
        new = DELIM_FRAGMENT_RE.sub("", DELIM_RE.sub("", text))
        if new == text:
            return text
        text = new

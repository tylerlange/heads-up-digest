"""Delivery of a rendered site. R4: knows nothing about what produced
the files; it takes {relative path: content} and a directory.

A reader (a browser on the device) never sees a half-written site: the new
tree is built in a sibling directory and swapped in with renames. The marker
file is what lets this replace a directory wholesale, and what stops a
misconfigured `site_dir` from wiping an unrelated one.

Page names come and go with the day's cards, but a bookmark or a page left open
does not: every page name the replaced site had and this one lacks becomes a
small page that opens the front page, and stays one until the name is used again.
"""
import os
import shutil
import tempfile
from pathlib import Path

MARKER = ".edition-site"
# `data-moved` tells a checker of the published pages that this is not one of them.
MOVED = """<!DOCTYPE html>
<html lang="en" data-moved>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="0; url=./">
<title>Opening the latest edition</title>
<style>body{margin:2rem 1.5rem;font:1.25rem/1.45 sans-serif;color:#000;background:#fff}a{display:block;padding:1rem;box-shadow:0 0 0 2px #000;color:#000;font-weight:700;text-align:center;text-decoration:none}</style>
</head>
<body><p>This page is not in the latest edition.</p><p><a href="./">Open the latest edition</a></p></body>
</html>
"""


class PublishError(RuntimeError):
    pass


def _safe(rel: str) -> Path:
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts or not p.parts or rel == MARKER:
        raise PublishError(f"unsafe path in site: {rel!r}")
    return p


def _moved(files: dict, site: Path) -> dict:
    """{page name: MOVED} for the top-level pages of the current site that `files` lacks. A site
    with no front page to open gets none."""
    if "index.html" not in files or not site.is_dir():
        return {}
    return {p.name: MOVED for p in site.glob("*.html") if p.name not in files}


def publish(files: dict, site_dir: Path):
    site = Path(site_dir)
    if site.is_symlink() or (site.exists() and not site.is_dir()):
        raise PublishError(f"{site} is not a directory")
    if site.is_dir() and any(site.iterdir()) and not (site / MARKER).is_file():
        raise PublishError(f"{site} is not empty and has no {MARKER} marker; "
                           "refusing to replace it")
    site.parent.mkdir(parents=True, exist_ok=True)
    new = Path(tempfile.mkdtemp(dir=site.parent, prefix=f".{site.name}.new."))
    old = site.parent / f".{site.name}.old.{os.getpid()}"
    try:
        for rel, text in {**_moved(files, site), **files}.items():
            p = new / _safe(rel)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        (new / MARKER).write_text("written by curated-digest edition\n")
        new.chmod(0o755)                    # mkdtemp is 0700; a web server must read it
        if site.exists():
            os.rename(site, old)
        os.rename(new, site)
    except BaseException:
        shutil.rmtree(new, ignore_errors=True)
        if old.exists() and not site.exists():
            os.rename(old, site)            # put the previous site back
        raise
    shutil.rmtree(old, ignore_errors=True)

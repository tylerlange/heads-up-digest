"""D47: delivery of a rendered site. R4: knows nothing about what produced
the files; it takes {relative path: content} and a directory.

A reader (a browser on the device) never sees a half-written site: the new
tree is built in a sibling directory and swapped in with renames. The marker
file is what lets this replace a directory wholesale, and what stops a
misconfigured `site_dir` from wiping an unrelated one.
"""
import os
import shutil
import tempfile
from pathlib import Path

MARKER = ".edition-site"


class PublishError(RuntimeError):
    pass


def _safe(rel: str) -> Path:
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts or not p.parts or rel == MARKER:
        raise PublishError(f"unsafe path in site: {rel!r}")
    return p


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
        for rel, text in files.items():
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

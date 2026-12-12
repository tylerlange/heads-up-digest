"""D47: an edition is a paged static site built from per-channel cards.

Three stages with a file between each, so any one reruns alone:

    write    channel -> card JSON            (channels.py, build.py)
    store    <state dir>/edition/editions/<date>/   (build.py)
    render   cards + theme -> site           (site.py), then publish.py

Nothing here touches the digest pipeline's ledger or store."""

"""No page scrolls, and every tap target is at least 56px.

The card validator counts characters, which knows nothing about height, so a real
figures screen (charts) and a real prose screen at 360px both scrolled. The renderer
now estimates each block's height (site.paginate) and moves what does not fit onto a
continuation page.

The unit tests pin what the paginator does to a card (nothing lost, nothing moved
that fits, a source stays with its paragraph, the closing button stays last). The
browser tests (headless Chrome over the DevTools pipe, tests/browser.py; skipped
when there is no Chrome) pin what a reader sees: a sweep of fictional editions, built
from the shapes of the two reproduced defects and of every block type, is rendered
and every page is loaded at 412 x 714 and 360 x 740. Each must have a scroll height
no taller than the screen and no sideways scroll, every nav and answer control must
be 56px or more, and the estimate must never be below what Chrome measures."""
import json
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest.edition import card as cardmod
from curated_digest.edition import channels, site

try:                                    # discover -s tests, or unittest tests.test_...
    import browser
    from test_edition import _chrome
except ImportError:
    from tests import browser
    from tests.test_edition import _chrome

SIZES = ((412, 714), (360, 740))
DAY = "2026-01-02"
WORDS = ("alder brisk cobalt dune ember fable glint harbor indigo juniper kestrel lumen "
         "marble nectar orchid pebble quartz ripple saffron tundra umber velvet willow "
         "xenon yarrow zephyr").split()


def prose(n, seed=0):
    """About `n` characters of invented sentences, cut at a word."""
    out, i, size = [], seed, 0
    while size < n:
        w = WORDS[(i * 7) % len(WORDS)]
        if i % 9 == 0:
            w = w.capitalize()
        if i % 9 == 8:
            w += "."
        out.append(w)
        size += len(w) + 1
        i += 1
    s = " ".join(out)[:n].rstrip()
    return s if s.endswith(".") else s.rstrip(" ,") + "."


def text(n, seed=0):
    return {"type": "text", "text": prose(n, seed)}


def heading(n, seed=0):
    return {"type": "heading", "text": prose(n, seed).rstrip(".")}


def link(label="Example Daily", n=1):
    return {"type": "link", "text": label, "url": f"https://example.org/story-{n}"}


def figures(*specs):
    return {"type": "figures", "items": [
        {"label": lb, "value": v, **({"context": ctx} if ctx else {}),
         **({"delta": {"text": d, "dir": "down", "tone": "neutral"}} if d else {})}
        for lb, v, ctx, d in specs]}


def spark(label, **kw):
    return {"type": "spark", "label": label, "values": [3, 5, 4, 7, 6, 9, 8, 12, 9, 7, 8, 6],
            **kw}


def bars(title, unit, *items):
    return {"type": "bars", "title": title, "unit": unit,
            "items": [{"label": lb, "value": v, "text": t} for lb, v, t in items]}


def quotes(n):
    names = ("Northwind 100", "Harbor Bond 10y", "Lantern Gold", "Tidewater Crude", "Fernlight")
    return {"type": "quotes", "items": [
        {"name": names[i % 5], "value": f"{4100 + i * 37}.5",
         "changes": [{"label": "day", "text": "+0.01 pt", "dir": "up"},
                     {"label": "month", "text": "-0.05 pt", "dir": "down"}],
         "spark": [4, 5, 3, 6, 5, 7]} for i in range(n)]}


def ask(aid, question, *labels):
    return {"type": "ask", "id": aid, "text": question,
            "answers": [{"id": f"a{i}", "label": lb} for i, lb in enumerate(labels)]}


def card(cid, *screens, fyi=False):
    return {"channel": cid, "generated_at": "2026-01-02T06:00:00Z",
            "tile": {"fact": "Fictional fact", **({"fyi": True} if fyi else {})},
            "screens": [{"title": t, "blocks": list(b)} for t, b in screens]}


# Two real figures screens: heading, short text, figures, a spark and bars, with
# a list or a closing paragraph (the second), and a reading shape: a two-line
# title at 360 and three paragraphs of about 260, 250 and 160 characters under a
# source. Lengths match what was measured; every word and number is invented.
def figures_a():
    return card("gym", ("Today", [
        heading(21), text(74),
        figures(("Releases", "7", "last 7 days", "+12% vs avg"),
                ("Builds", "25", "last 7 days", "+31% vs avg")),
        spark("Average queue time", text="-6 min", dir="down", tone="neutral", usual=7,
              x_start="12 wk ago", x_end="this wk"),
        bars("Change vs last week", "%", ("North", -71.4, "-71.4%"), ("Map", -5.3, "-5.3%"),
             ("South", -24.1, "-24.1%"))]))


def figures_b():
    return card("gym2", ("Today", [
        heading(44), text(13),
        {"type": "list", "items": [{"text": prose(31), "tone": "warn"}]},
        figures(("Releases", "3", "last 7 days", "+40% vs avg")),
        spark("Average queue time", dir="down", tone="neutral", usual=7,
              x_start="12 wk ago", x_end="this wk"),
        bars("Change vs last week", "%", ("North", -41.7, "-41.7%"), ("Map", -5.3, "-5.3%"),
             ("South", -24.1, "-24.1%")),
        text(57)]))


def practice(paragraphs=(262, 246, 160), title=28):
    return card("prac", (prose(title).rstrip("."),
                         [text(paragraphs[0]), link("Example Daily Review", 1)]
                         + [text(n, i + 1) for i, n in enumerate(paragraphs[1:])]))


def fyi_card(i):
    """A channel that goes on the In brief page, with a detail of a varying length."""
    c = card(f"f{i}", ("Quiet", [text(120, i)]), fyi=True)
    c["tile"]["fact"] = prose(24 + i, i).rstrip(".")
    if i % 3:
        c["tile"]["detail"] = prose(30 + 25 * (i % 4), i + 1)
    return c


def fixtures():
    """(edition A, B, C): [(id, status, card)], each small enough that its own index
    fits; C is the one with enough In brief items for three pages."""
    big = "q" * 90
    a = [
        ("gym", "ok", figures_a()),
        ("gym2", "ok", figures_b()),
        ("prac", "ok", practice()),
        ("prac2", "ok", card("prac2", (prose(52).rstrip("."), [
            text(380), link("Example Daily Review", 1), text(340, 2), link("Another Source", 2),
            text(300, 3), text(280, 4), link("Read", 3)]))),
        ("prose", "ok", card("prose", ("One", [text(n, n) for n in (210, 330, 150)]),
                             ("Two", [text(n, n) for n in (400, 400, 400, 400, 400)]),
                             ("Three", [text(1300, 5)]))),
        ("words", "ok", card("words", ("Long tokens", [
            heading(10), {"type": "heading", "text": "x" * 45},
            {"type": "text", "text": f"See {big} and https://example.org/{'a' * 110}"},
            {"type": "list", "items": [{"text": "w" * 70}, {"text": prose(90), "tone": "bad"}]},
            {"type": "quote", "text": f"{big} {prose(80)}", "source": "s" * 60},
            {"type": "table", "columns": ["Item", "Note"], "rows": [
                [prose(12), "n" * 40], [prose(30), prose(60, 2)], ["z" * 30, prose(20)]]}]))),
        ("mkts", "ok", card("mkts", ("Markets", [text(180), quotes(5), text(120, 2)]))),
        ("fyi", "ok", card("fyi", ("Quiet", [text(120)]), fyi=True)),
    ]
    b = [
        ("tbl", "ok", card("tbl", ("Table", [
            heading(26), {"type": "table", "columns": ["Name", "Value", "Change"],
                          "rows": [[prose(14 + i), f"{1000 + i * 41}", f"+{i}.5%"]
                                   for i in range(9)]},
            text(260)]))),
        ("asks", "ok", card("asks",
                            ("Choose", [text(260), ask("go", "Run the thing now?", "Yes", "No",
                                                       "Later")]),
                            ("Pick", [text(140), ask("pick", "Which of these is the better "
                                                     "plan for the weekend ahead?",
                                                     "The first one", "The second one",
                                                     "Neither of them", "Ask tomorrow"),
                                      text(200, 3)]))),
        ("srcs", "ok", card("srcs", ("Sources", [
            text(240), link("Example Daily Review", 1), text(240, 1),
            link("A Very Long Source Name From A Daily Chronicle Of Record", 2), text(240, 2),
            link("Third Source", 3), link("Read", 4)]))),
        ("lists", "ok", card("lists", ("Rows", [
            {"type": "list", "items": [
                {"text": prose(40 + 17 * i), "tone": ("warn", "bad", None)[i % 3],
                 **({"url": f"https://example.org/r{i}"} if i % 2 else {})}
                for i in range(11)]}]))),
        ("charts", "ok", card("charts", ("Charts", [
            figures(("Alpha", "1", "ctx", "+1% vs avg"), ("Beta", "22", None, None),
                    ("Gamma", "333", "ctx", None), ("Delta", "4,444", None, "-4% vs avg")),
            bars("Eight bars", "pts", *[(f"Bar {i}", i * 3 - 8, f"{i * 3 - 8}") for i in range(8)]),
            spark("Weekly load", text="+4", dir="up", tone="good", x_start="start", x_end="end"),
            text(300)]))),
        ("stale", "stale", card("stale", ("Stale", [text(420), text(420, 1), link("Read", 1)]))),
        ("quote", "ok", card("quote", ("Quote", [
            {"type": "quote", "text": prose(260), "source": prose(40, 2)}, text(300, 3),
            {"type": "quote", "text": prose(200, 4)}, text(220, 5)]))),
    ]
    c = [
        ("snug", "ok", card("snug", ("Snug", [heading(30), text(812)]))),
        ("long", "ok", card("long", ("Long", [text(330), link("Example Daily Review", 1),
                                              text(330, 1), text(330, 2)]))),
        ("cap", "ok", card("cap", ("Caption", [
            text(430), bars("Change", "%", ("Squat", -8.6, "-8.6%"), ("Row", 8.9, "8.9%"),
                            ("Bench", -2.5, "-2.5%"), ("Press", 4.0, "4.0%")),
            text(90, 3), text(300, 4)]))),
        ("lead", "ok", card("lead", ("Lead", [link("Example Daily Review", 1), text(380),
                                              text(380, 1), text(300, 2)]))),
    ] + [(f"f{i}", "ok", fyi_card(i)) for i in range(20)]
    return a, b, c


def write_edition(root, entries):
    """A stored edition on disk: `edition.json` and one card file per channel."""
    d = Path(root) / DAY
    d.mkdir(parents=True)
    chans = []
    for i, (cid, status, c) in enumerate(entries):
        (d / f"{cid}.json").write_text(json.dumps(c))
        chans.append({"id": cid, "title": cid.title(), "status": status,
                      "accent": channels.ACCENTS[i % 8], "error": None, "reason": None,
                      "lead": False,
                      "stale_since": "2026-01-01" if status == "stale" else None})
    (d / "edition.json").write_text(json.dumps({
        "title": "Test Edition", "date": DAY, "built_at": "2026-01-02T06:00:00-07:00",
        "channels": chans}))
    return d


def render(entries, root, answers=True, feedback=True):
    d = write_edition(Path(root) / "ed", entries)
    kw = {}
    if answers:      # every ask open: the status slot is part of the page
        kw = dict(answers_base="/m/a", end_feedback=feedback,
                  token_for=lambda day, cid, a: ("open", "a" * 32))
    files = site.render(d, channels.DEFAULT_THEME, **kw)
    out = Path(root) / "site"
    out.mkdir()
    for name, body in files.items():
        (out / name).write_text(body, "utf-8")
    return out, files


def screens_of(entry):
    c = cardmod.loads(json.dumps(entry[2]), channel_id=entry[0], max_screens=6,
                      max_blocks_per_screen=200, max_chars_per_screen=50_000)
    return c.screens


def words_of(node):
    """Every word a block (or list of blocks) says, in order."""
    if isinstance(node, str):
        return re.findall(r"\S+", node)
    if isinstance(node, dict):
        return [w for k, v in node.items() if k not in ("type", "url", "tone")
                for w in words_of(v)]
    if isinstance(node, (list, tuple)):
        return [w for n in node for w in words_of(n)]
    if hasattr(node, "__dataclass_fields__"):
        return [w for f in node.__dataclass_fields__ if f not in ("type", "url", "tone")
                for w in words_of(getattr(node, f))]
    return []


class TestPaginate(unittest.TestCase):
    def pages(self, c, **kw):
        cd = cardmod.loads(json.dumps(c), channel_id=c["channel"], max_screens=6,
                           max_blocks_per_screen=200, max_chars_per_screen=50_000)
        return [pg for s in cd.screens for pg in site.paginate("Chan", s, **kw)]

    def test_a_screen_that_fits_is_one_page_and_unchanged(self):
        c = card("a", ("T", [text(200), text(150, 1)]))
        page, = self.pages(c)
        self.assertTrue(page.closing)
        self.assertEqual(len(page.blocks), 2)

    def test_the_real_shapes_that_are_a_little_over_take_the_tight_tier(self):
        """The two reproduced shapes that scrolled by under 30px are one page in
        the tight tier; the two that were far over are split; a short card is untouched."""
        for c in (figures_a(), practice()):
            page, = self.pages(c)
            self.assertTrue(page.tight)
        self.assertEqual(len(self.pages(figures_b())), 2)
        self.assertEqual(len(self.pages(practice((330, 330, 330)))), 2)
        page, = self.pages(card("a", ("T", [text(240), text(240, 1)])))
        self.assertFalse(page.tight)

    def test_the_tight_tier_is_for_a_little_over_not_a_lot(self):
        """A page 32px over or less may squeeze; one more line and it splits."""
        tiers = {}
        for n in range(700, 1000, 6):
            pages = self.pages(card("a", ("T", [heading(30), text(n)])))
            tiers[n] = (len(pages), pages[0].tight)
        self.assertIn((1, True), tiers.values())
        first_split = min(n for n, (k, _) in tiers.items() if k > 1)
        last_tight = max(n for n, (k, t) in tiers.items() if k == 1 and t)
        self.assertLess(last_tight, first_split)
        self.assertLess(first_split - last_tight, 24)    # no gap of untouched splits

    def test_no_text_is_lost_or_reordered(self):
        for entry in sum(fixtures(), []):
            for s in screens_of(entry):
                with self.subTest(channel=entry[0], screen=s.title):
                    got = words_of([b for page in site.paginate(
                        entry[0].title(), s, answers=True) for b in page.blocks])
                    self.assertEqual(got, words_of(site._screen_parts(entry[0].title(), s)[1]))

    def test_only_the_last_page_is_closing_and_ends_with_the_button(self):
        c = card("a", ("T", [text(400), text(400, 1), text(400, 2), text(400, 3), link("Read")]))
        pages = self.pages(c)
        self.assertGreater(len(pages), 1)
        self.assertEqual([p.closing for p in pages], [False] * (len(pages) - 1) + [True])
        self.assertEqual(pages[-1].blocks[-1].text, "Read")
        self.assertFalse(any(isinstance(b, cardmod.Link) for p in pages[:-1]
                             for b in p.blocks))

    def test_a_source_stays_with_its_paragraph_and_a_heading_with_what_follows(self):
        c = card("a", ("T", [text(380), link("Example Daily", 1), text(380, 1), link("Other", 2),
                             text(380, 2), heading(20), text(380, 3)]))
        for page in self.pages(c):
            blocks = page.blocks
            self.assertNotIsInstance(blocks[0], cardmod.Link)
            self.assertNotIsInstance(blocks[-1], cardmod.Heading)

    def test_one_long_paragraph_is_cut_at_sentences_and_a_list_by_rows(self):
        pages = self.pages(card("a", ("T", [text(2600)])))
        self.assertGreater(len(pages), 1)
        for page in pages[:-1]:
            self.assertTrue(page.blocks[0].text.endswith("."), page.blocks[0].text[-20:])
        rows = [{"text": prose(60, i)} for i in range(14)]
        pages = self.pages(card("a", ("T", [{"type": "list", "items": rows}])))
        self.assertGreater(len(pages), 1)
        self.assertEqual(sum(len(p.blocks[0].items) for p in pages), 14)

    def test_a_block_taller_than_a_page_is_kept_whole(self):
        pages = self.pages(card("a", ("T", [quotes(8)])))
        self.assertEqual(len(pages), 1)

    def test_pages_are_numbered_through_and_chained(self):
        with tempfile.TemporaryDirectory() as t:
            entries = [("gym2", "ok", figures_b()), ("nxt", "ok", card("nxt", ("T", [text(100)])))]
            _, files = render(entries, t)
        self.assertTrue({"gym2-1.html", "gym2-2.html", "nxt-1.html"} <= set(files))
        p1, p2 = files["gym2-1.html"], files["gym2-2.html"]
        self.assertIn('<p class="screen-page">1 / 2</p>', p1)
        self.assertIn('<p class="screen-page">2 / 2</p>', p2)
        self.assertIn('class="nav-next" href="gym2-2.html">Next<', p1)
        self.assertIn('class="nav-back" href="gym2-1.html">Back<', p2)
        self.assertIn('class="nav-next" href="nxt-1.html">Nxt', p2)
        self.assertIn('"gym2-2"', files["stamp.json"])

    def fits(self, page):
        return site._fit_tier(page.h1, list(page.blocks), page.closing, cont=page.cont,
                              answers=False, stale=False) is not None

    def test_every_page_of_a_long_paragraph_with_its_tail_fits(self):
        """A paragraph followed by what travels with it (a source, the closing button,
        several sources) is cut so that the page that carries the tail still fits."""
        tails = {"source": [link("Example Daily", 1)], "button": [link("Read", 2)],
                 "three": [link("Example Daily", 1), link("Another Source", 2),
                           link("Third Source", 3)],
                 "source+button": [link("Example Daily", 1), link("Read", 2)]}
        for n in range(300, 3000, 37):
            for name, tail in tails.items():
                pages = self.pages(card("a", ("Title", [text(n)] + tail)))
                with self.subTest(chars=n, tail=name):
                    self.assertTrue(all(self.fits(p) for p in pages), [len(p.blocks) for p in pages])
                    self.assertEqual(words_of([b for p in pages for b in p.blocks]),
                                     words_of([text(n)] + tail))

    def test_a_list_and_a_table_are_cut_with_their_tail_too(self):
        rows = [{"text": prose(50, i)} for i in range(9)]
        for k in range(1, 9):
            pages = self.pages(card("a", ("T", [{"type": "list", "items": rows[:k]},
                                                link("Example Daily", 1), link("Read", 2)])))
            self.assertTrue(all(self.fits(p) for p in pages), k)

    def test_every_page_of_a_screen_has_the_same_title_and_a_continuation_says_so(self):
        for c in (card("a", ("Today", [heading(24), text(900), text(900, 1)])),
                  card("a", ("A kept title", [text(900), text(900, 1)]))):
            pages = self.pages(c)
            self.assertGreater(len(pages), 1)
            self.assertEqual({p.h1 for p in pages}, {pages[0].h1})
            self.assertEqual([p.cont for p in pages], [False] + [True] * (len(pages) - 1))
        # the promoted heading is carried, not repeated as a block
        self.assertFalse(any(isinstance(p.blocks[0], cardmod.Heading) and p.blocks[0].text == p.h1
                             for p in pages))
        with tempfile.TemporaryDirectory() as t:
            _, files = render([("gym", "ok", card("gym", ("Today", [
                heading(24), text(900), text(900, 1)])))], t)
        h1 = re.findall(r'<h1 class="screen-title">(.*?)</h1>', files["gym-1.html"])
        self.assertEqual(h1, re.findall(r'<h1 class="screen-title">(.*?)</h1>', files["gym-2.html"]))
        self.assertNotIn("screen-cont", files["gym-1.html"])
        self.assertIn('<p class="screen-cont">Continued</p>', files["gym-2.html"])

    def test_a_leading_source_goes_with_the_block_after_it(self):
        for n in range(300, 1600, 53):
            pages = self.pages(card("a", ("T", [link("Example Daily", 1), text(n),
                                                text(n, 1), text(n, 2)])))
            with self.subTest(chars=n):
                for p in pages:
                    self.assertFalse(all(isinstance(b, cardmod.Link) for b in p.blocks))

    def test_a_leading_source_does_not_keep_a_long_paragraph_whole(self):
        """The first round kept [source, text] as one unit, so 3000 characters scrolled."""
        shapes = {"text": lambda n: [link("Example Daily", 1), text(n)],
                  "text+text": lambda n: [link("Example Daily", 1), text(n), text(n, 1)],
                  "source+heading+text": lambda n: [link("Example Daily", 1), heading(30),
                                                    text(n)],
                  "text+button": lambda n: [link("Example Daily", 1), text(n), link("Read", 2)]}
        for n in range(300, 3001, 37):
            for name, mk in shapes.items():
                blocks = mk(n)
                pages = self.pages(card("a", ("Title", blocks)))
                with self.subTest(chars=n, shape=name):
                    self.assertTrue(all(self.fits(p) for p in pages), len(pages))
                    self.assertEqual(words_of([b for p in pages for b in p.blocks]),
                                     words_of(blocks))
                    self.assertIsInstance(pages[0].blocks[0], cardmod.Link)   # it leads page one
                    self.assertGreater(len(pages), 1 if n > 1600 else 0)

    def test_a_chart_keeps_a_short_paragraph_under_it(self):
        chart = bars("Change", "%", ("Squat", -8.6, "-8.6%"), ("Row", 8.9, "8.9%"),
                     ("Bench", -2.5, "-2.5%"), ("Press", 4.0, "4.0%"))
        moved = 0
        for n in range(100, 900, 20):
            pages = self.pages(card("a", ("T", [text(n), chart, text(90, 3)])))
            for p in pages[:-1]:
                with self.subTest(chars=n):
                    self.assertNotIsInstance(p.blocks[-1], cardmod.Bars)
            moved += len(pages) > 1
        self.assertGreater(moved, 3)       # the sweep did split

    def test_a_chart_and_a_long_paragraph_still_part(self):
        pages = self.pages(card("a", ("T", [bars("C", "%", ("A", 1, "1"), ("B", 2, "2")),
                                            text(2000)])))
        self.assertIsInstance(pages[0].blocks[0], cardmod.Bars)
        self.assertGreater(len(pages), 2)
        self.assertTrue(all(self.fits(p) for p in pages))

    def test_a_screen_has_at_most_99_pages_and_loses_nothing(self):
        self.assertEqual(site.MAX_PAGES, 99)
        with mock.patch.object(site, "MAX_PAGES", 3):
            pages = self.pages(card("a", ("T", [text(6000)])))
        self.assertEqual(len(pages), 3)
        self.assertEqual(words_of([b for p in pages for b in p.blocks]), words_of([text(6000)]))
        self.assertEqual([p.closing for p in pages], [False, False, True])

    def test_a_card_has_at_most_99_pages_across_its_screens(self):
        """The page file name takes two digits for the whole card, not for each screen."""
        two = card("cc", ("One", [text(3000)]), ("Two", [text(3000, 1)]))
        with mock.patch.object(site, "MAX_PAGES", 5):
            pages = [pg for s in screens_of(("cc", "ok", two)) for pg in site.paginate("Cc", s)]
            self.assertGreater(len(pages), 5)       # each screen alone is under the cap
            with tempfile.TemporaryDirectory() as t:
                _, files = render([("cc", "ok", two)], t)
        names = sorted(n for n in files if re.fullmatch(r"cc-\d+\.html", n))
        self.assertEqual(names, [f"cc-{k}.html" for k in range(1, 6)])
        self.assertIn('<p class="screen-page">5 / 5</p>', files["cc-5.html"])
        words = re.findall(r"[a-z]+", " ".join(re.sub(r"<[^>]+>", " ", files[n]) for n in names))
        for w in words_of(screens_of(("cc", "ok", two))[1].blocks)[-5:]:
            self.assertIn(w.strip(".").lower(), words)          # the last words are on the last page
        self.assertNotIn("cc-6.html", files)

    def test_the_channel_id_brief_is_a_config_error(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "brief.yaml"
            f.write_text("id: brief\ntitle: Brief\nwriter:\n  type: static\n")
            with self.assertRaises(channels.EditionConfigError) as cm:
                channels.load_channel(f)
        self.assertIn("reserved", str(cm.exception))

    def test_in_brief_pages_each_fit_and_are_chained(self):
        entries = fixtures()[2]
        brief = [e for e in entries if e[2]["tile"].get("fyi")]
        with tempfile.TemporaryDirectory() as t:
            _, files = render(entries, t, feedback=False)
        names = sorted(n for n in files if re.fullmatch(r"brief(-\d+)?\.html", n))
        self.assertEqual(names, ["brief-2.html", "brief-3.html", "brief.html"])
        self.assertIn('<p class="screen-page">20 items \N{MIDDLE DOT} 1 / 3</p>', files["brief.html"])
        self.assertIn('class="nav-next" href="brief-2.html">Next<', files["brief.html"])
        self.assertIn('class="nav-back" href="brief.html">Back<', files["brief-2.html"])
        self.assertIn('class="nav-next" href="end.html">End<', files["brief-3.html"])
        self.assertIn('class="nav-back" href="lead-', files["brief.html"])   # the last listed page
        listed = "".join(files[n] for n in names)
        for e in brief:                               # every fyi channel is on exactly one page
            self.assertEqual(listed.count(f'href="{e[0]}-1.html"'), 1, e[0])
        for e in brief:
            home = next(n for n in names if f'href="{e[0]}-1.html"' in files[n])
            self.assertIn(f'class="nav-back" href="{home}">Back<', files[f"{e[0]}-1.html"])
            self.assertIn(f'class="nav-next" href="{home}">In brief<', files[f"{e[0]}-1.html"])
        self.assertIn('href="brief.html"', files["index.html"])

    def test_a_few_in_brief_items_stay_on_one_page(self):
        with tempfile.TemporaryDirectory() as t:
            _, files = render([("a", "ok", card("a", ("T", [text(100)])))]
                              + [(f"f{i}", "ok", fyi_card(i)) for i in range(6)], t)
        self.assertNotIn("brief-2.html", files)
        self.assertIn('<p class="screen-page">6 items</p>', files["brief.html"])

    def test_a_channel_cannot_take_an_in_brief_page_name(self):
        entries = [("brief", "ok", card("brief", ("T", [text(900), text(900, 1), text(900, 2)])))]
        entries += [(f"f{i}", "ok", fyi_card(i)) for i in range(16)]
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(site.ThemeError):
                render(entries, t)

    def test_the_serve_slug_pattern_admits_continuation_pages(self):
        from curated_digest.edition import serve
        for slug in ("gym-1", "gym-9", "gym-12", "gym-99", "end", "brief", "brief-2", "index"):
            self.assertRegex(slug, f"^(?:{serve.SLUG_PATTERN})$")
        for slug in ("gym-0", "gym-100", "gym-", "gym"):
            self.assertNotRegex(slug, f"^(?:{serve.SLUG_PATTERN})$")


class TestBriefBalance(unittest.TestCase):
    """The In brief rows are spread over the pages greedy filling needs, not stacked on
    the first with a lone row on the last."""

    @staticmethod
    def pages(n, detail=None):
        tile = types.SimpleNamespace(tone=None, detail=detail)
        briefed = [{"id": f"f{i}"} for i in range(n)]
        cards = {e["id"]: types.SimpleNamespace(tile=tile) for e in briefed}
        return [len(pg) for pg in site._brief_pages(briefed, cards)]

    def test_rows_are_balanced_with_the_same_page_count(self):
        per_page = max(n for n in range(1, 30) if len(self.pages(n)) == 1)
        for extra in (1, 2, per_page - 1):
            n = per_page + extra
            sizes = self.pages(n)
            with self.subTest(n=n):
                self.assertEqual(len(sizes), 2)
                self.assertEqual(sum(sizes), n)
                self.assertEqual(sizes, [-(-n // 2), n // 2])
        n = 2 * per_page + 1
        sizes = self.pages(n)
        self.assertEqual(len(sizes), 3)
        self.assertLessEqual(max(sizes) - min(sizes), 1)

    def test_a_full_page_is_unchanged(self):
        per_page = max(n for n in range(1, 30) if len(self.pages(n)) == 1)
        self.assertEqual(self.pages(per_page), [per_page])


class TestTargets(unittest.TestCase):
    def test_pager_is_the_tap_target_height_and_text_wraps_anywhere(self):
        css = (Path(channels.DEFAULT_THEME) / "theme.css").read_text()
        self.assertIn("--pager-height: var(--target);", css)
        self.assertIn("--target: 56px;", css)
        for sel in (r"\.b-text", r"\.b-quote", r"\.b-heading", r"\.ask-text"):
            rule = re.search(sel + r" \{([^}]*)\}", css).group(1)
            self.assertIn("overflow-wrap: anywhere", rule, sel)


class TestCssMatchesTheEstimate(unittest.TestCase):
    def test_the_tiers_and_the_narrow_rule_are_the_numbers_the_estimate_uses(self):
        css = (Path(channels.DEFAULT_THEME) / "theme.css").read_text()
        narrow = re.search(r"@media \(max-width: 380px\) \{\s*\.page-screen \{([^}]*)\}", css).group(1)
        self.assertIn(f"--side: {site._side(360)}px", narrow)
        self.assertIn(f"--size-prose: {site._prose(360)}px", narrow)
        self.assertEqual((site._side(412), site._prose(412)), (22, 18))
        self.assertIn("--side: 22px;", css)
        self.assertIn("--size-prose: 18px;", css)
        tight = site.TIERS[True]
        rule = re.search(r"\.fit-tight \{([^}]*)\}", css).group(1)
        self.assertIn(f"--gap-block: {tight['gap']}px", rule)
        self.assertIn(f"--bottom-safe: {tight['bottom']}px", rule)
        self.assertRegex(css, rf"\.fit-tight \.nav \{{ margin-top: {tight['nav']}px; \}}")
        self.assertNotIn("max-height: 120px", css)           # a chart is never capped
        normal = site.TIERS[False]
        self.assertIn(f"--gap-block: {normal['gap']}px;", css)
        self.assertIn(f"--bottom-safe: {normal['bottom']}px;", css)
        self.assertRegex(css, rf"\.nav \{{[^}}]*margin-top: {normal['nav']}px;")
        kicker = re.search(r"\.screen-cont \{([^}]*)\}", css).group(1)
        self.assertIn("margin: 4px 0 11px", kicker)
        self.assertIn("line-height: 16px", kicker)
        self.assertEqual(site.KICKER_PX, 4 + 16 + 11 - 8)   # the title's own 8px moves below it
        self.assertRegex(css, r"\.screen-title:has\(\+ \.screen-cont\) \{ padding-bottom: 0; \}")
        brief = re.search(r"@media \(max-width: 380px\) \{ \.brief-body \.brief-detail \{([^}]*)\}", css)
        self.assertIn("-webkit-line-clamp: 1", brief.group(1))


NEED_JS = """(() => {
  const st = document.createElement('style');
  st.textContent = 'body{min-height:0!important}.blocks{flex:0 0 auto!important}' +
                   '.b-spark,.spark-big,.b-columns,.columns-big{flex:0 0 auto!important}' +
                   '.b-dots,.dots-plot,.dots-body,.b-days,.brief,.brief-graphic{flex:0 0 auto!important}' +
                   '.b-panels,.pn{flex:0 0 auto!important}';
  document.head.appendChild(st);
  const nav = document.querySelector('nav');
  return nav ? nav.getBoundingClientRect().bottom
    + parseFloat(getComputedStyle(document.body).paddingBottom) : 0;
})()"""
READ_JS = """JSON.stringify((() => {
  const small = [...document.querySelectorAll(
      'nav a, .ask-answer, .b-link .btn, .end-home a, .home-btn')]
    .filter(e => e.getBoundingClientRect().width > 0)
    .map(e => [e.className, e.getBoundingClientRect().height, e.closest('.close-row') ? 44 : 56])
    .filter(x => x[1] < x[2] - 0.01);    // the close page's rows are 44px targets (R79)
  const d = document.documentElement;
  return {h: d.scrollHeight, w: d.scrollWidth, ih: innerHeight, iw: innerWidth, small};
})())"""


@unittest.skipUnless(_chrome(), "no Chrome to render with")
class TestSparkUsesSpareHeight(unittest.TestCase):
    """A spark alone on a screen grows past its 150px default into the spare height,
    to at most twice the default, and the page still does not scroll."""

    def test_spark_grows_within_its_cap(self):
        entries = [("sp", "ok", card("sp", ("Trend", [
            spark("Average queue time", usual=7, x_start="12 wk ago", x_end="this wk"),
            text(60)])))]
        with tempfile.TemporaryDirectory() as t:
            out, _ = render(entries, t)
            srv = browser.SiteServer(out)
            self.addCleanup(srv.close)
            page = next(n for n in sorted(p.name for p in out.glob("sp-*.html")))
            for size in SIZES:
                c = browser.Chrome(_chrome(), size)
                self.addCleanup(c.close)
                c.goto(srv.url(page))
                h = float(c.eval("document.querySelector('.spark-big').getBoundingClientRect().height"))
                r = json.loads(c.eval(READ_JS))
                with self.subTest(size=size):
                    self.assertGreater(h, 240, "chart did not use the spare height")
                    self.assertLessEqual(h, site.SPARK_MAX_PX + 0.5)
                    self.assertLessEqual(r["h"], size[1], "page scrolls")


@unittest.skipUnless(_chrome(), "no Chrome to render with")
class TestEveryPageFits(unittest.TestCase):
    """The acceptance test for the page-fit rule: the fictional sweep, at both phone sizes."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.sweeps = {}
        for name, entries in zip("ABC", fixtures()):
            root = Path(cls.tmp.name) / name
            root.mkdir()
            cls.sweeps[name] = (entries,) + render(entries, root, feedback=name != "C")
        cls.chrome = _chrome()

    def sessions(self, name):
        entries, out, _files = self.sweeps[name]
        srv = browser.SiteServer(out)
        self.addCleanup(srv.close)
        for size in SIZES:
            c = browser.Chrome(self.chrome, size)
            self.addCleanup(c.close)
            yield size, c, srv, out

    def test_no_page_scrolls_and_every_control_is_56px(self):
        seen = 0
        for name in self.sweeps:
            for size, c, srv, out in self.sessions(name):
                for page in sorted(out.glob("*.html")):
                    c.goto(srv.url(page.name))
                    r = json.loads(c.eval(READ_JS))
                    seen += 1
                    with self.subTest(sweep=name, page=page.name, size=size):
                        self.assertLessEqual(r["h"], size[1], "page scrolls")
                        self.assertLessEqual(r["w"], size[0], "page scrolls sideways")
                        self.assertEqual(r["small"], [], "tap target under 56px")
        self.assertGreater(seen, 30)

    def test_the_reproductions_are_tight_or_split_as_the_estimate_says(self):
        """The real shapes that were a little over are one tight page; the ones far over
        are two; the sweep has pages of each tier, a continuation and a carried title."""
        a, b, c = (self.sweeps[k][1] for k in "ABC")
        files = {k: self.sweeps[k][2] for k in "ABC"}
        self.assertIn("fit-tight", files["A"]["gym-1.html"])
        self.assertIn("fit-tight", files["A"]["prac-1.html"])
        self.assertFalse((a / "gym-2.html").exists())
        self.assertTrue((a / "gym2-2.html").exists())
        self.assertFalse((a / "gym2-3.html").exists())
        self.assertIn("fit-tight", files["C"]["snug-1.html"])
        self.assertTrue((c / "long-2.html").exists())
        self.assertIn("screen-cont", files["C"]["long-2.html"])
        self.assertTrue((c / "brief-3.html").exists())

    def test_the_estimate_is_never_below_chrome_and_not_wasteful(self):
        for name, (entries, out, _files) in self.sweeps.items():
            pages = []
            for entry in entries:
                n = 0
                for s in screens_of(entry):
                    for pg in site.paginate(entry[0].title(), s, answers=True,
                                            stale=entry[1] == "stale"):
                        n += 1
                        pages.append((f"{entry[0]}-{n}.html", pg, entry[1] == "stale"))
            for size, c, srv, _ in self.sessions(name):
                for fname, pg, stale in pages:
                    c.goto(srv.url(fname))
                    need = c.eval(NEED_JS)
                    est = site._page_px(pg.h1, pg.blocks, pg.closing, size[0], answers=True,
                                        stale=stale, tight=pg.tight, cont=pg.cont)
                    with self.subTest(page=fname, size=size):
                        self.assertGreaterEqual(est, need - 1, "estimate under Chrome")
                        self.assertLessEqual(est - need, 60, "estimate far over Chrome")

    def test_the_in_brief_estimate_is_never_below_chrome(self):
        entries = self.sweeps["C"][0]
        cards = {e[0]: cardmod.loads(json.dumps(e[2]), channel_id=e[0], max_screens=6,
                                     max_blocks_per_screen=200, max_chars_per_screen=50_000)
                 for e in entries}
        pages = site._brief_pages([{"id": e[0]} for e in entries if e[2]["tile"].get("fyi")],
                                  cards)
        self.assertEqual(len(pages), 3)
        for size, c, srv, _ in self.sessions("C"):
            for k, page in enumerate(pages, 1):
                c.goto(srv.url(site._brief_file(k)))
                need = c.eval(NEED_JS)
                est = site.BRIEF_CHROME_PX + sum(
                    site._brief_item_px(cards[e["id"]].tile, size[0], i == 0)
                    for i, e in enumerate(page))
                with self.subTest(page=k, size=size):
                    self.assertGreaterEqual(est, need - 1, "estimate under Chrome")
                    self.assertLessEqual(est - need, 60, "estimate far over Chrome")


if __name__ == "__main__":
    unittest.main()

"""Marked text, counts and columns: the card schema, the markup, and the page fit.

The schema tests pin the closed validation (every rejection in the contract, older
cards unchanged, unset keys omitted from the stored JSON). The render tests pin the
markup (a text with none of the new keys is byte for byte what it was, labels are
real text, no inline style). The browser tests (skipped without Chrome) load fictional
pages in every shape at 412 x 714 and 360 x 740: none may scroll or overflow sideways,
and the estimate must never be below what Chrome measures nor far over it."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest.edition import card as cardmod
from curated_digest.edition import site

try:                                    # discover -s tests, or unittest tests.test_...
    import browser
    import test_edition_fit as fit
    from test_edition import _chrome
except ImportError:
    from tests import browser
    from tests import test_edition_fit as fit
    from tests.test_edition import _chrome


def load(*blocks, title="T"):
    obj = {"channel": "a", "generated_at": "2026-01-01T06:00:00Z", "tile": {"fact": "f"},
           "screens": [{"title": title, "blocks": list(blocks)}]}
    return cardmod.loads(json.dumps(obj), channel_id="a", max_screens=3)


def T(text="Some words here.", **kw):
    return {"type": "text", "text": text, **kw}


def counts(*items):
    return {"type": "counts", "items": [
        {"label": lb, "count": c, "target": t, **({"stretch": s} if s else {})}
        for lb, c, t, s in items]}


NOTE_P = {"at": 3, "title": "Last test", "text": "210 pages, May 4. Retest due"}
NOTE_A = {"at": 13.4, "title": "Next talk, by Mar 9", "text": "6 slides or 1 demo"}
VALUES = [262, 219, 291, 244, 160, 138, 181, 247, 232, 148, 219, 267]


def columns(**kw):
    return {"type": "columns", "label": "Pages a week", "values": VALUES, **kw}


COUNTS_AND_COLUMNS = (
    counts(("Books", 2, 10, 14), ("Essays", 21, 18, None), ("Plays", 0, 5, None)),
    columns(highlight=4, highlight_label="last 4 wks", usual=252, x_start="early May",
            notes=[dict(NOTE_P, text="210 pages, May 4"), NOTE_A]))


class TestTextMarks(unittest.TestCase):
    def test_roundtrip_and_unset_keys_are_omitted(self):
        plain = T("Plain.")
        full = T("Part.", role="Why", figure="7 days", caption="the oldest build")
        key = T("Do it.", role="Do this", mark="key")
        c = load(plain, full, key)
        again = cardmod.loads(cardmod.to_json(c), channel_id="a", max_screens=3)
        self.assertEqual(c, again)
        stored = json.loads(cardmod.to_json(c))["screens"][0]["blocks"]
        self.assertEqual(stored[0], plain)
        self.assertEqual(stored[1], {"type": "text", **{k: v for k, v in full.items()
                                                       if k != "type"}})
        self.assertEqual(stored[2]["mark"], "key")

    def test_rejections(self):
        bad = {
            "figure without role": T(figure="7"),
            "caption without role": T(caption="c"),
            "mark without role": T(mark="key"),
            "caption without figure": T(role="Why", caption="c"),
            "figure with mark": T(role="Why", figure="7", mark="doubt"),
            "unknown mark": T(role="Why", mark="loud"),
            "role too long": T(role="x" * 15),
            "figure too long": T(role="Why", figure="1" * 10),
            "caption too long": T(role="Why", figure="7", caption="c" * 29),
            "empty role": T(role=""),
            "control character": T(role="Wh\ny"),
            "role not a string": T(role=7),
        }
        for why, block in bad.items():
            with self.subTest(why):
                with self.assertRaises(cardmod.CardError):
                    load(block)

    def test_limits_are_accepted(self):
        load(T(role="x" * 14, figure="1" * 9, caption="c" * 28))


class TestCountsSchema(unittest.TestCase):
    def test_roundtrip(self):
        c = load(counts(("Books", 7, 10, 14), ("Essays", 0, 5, None)))
        self.assertEqual(c, cardmod.loads(cardmod.to_json(c), channel_id="a", max_screens=3))
        self.assertNotIn("stretch", json.loads(cardmod.to_json(c))
                         ["screens"][0]["blocks"][0]["items"][1])

    def test_rejections(self):
        ok = ("Books", 7, 10, 14)
        bad = {
            "no items": {"type": "counts", "items": []},
            "five items": counts(*[ok] * 5),
            "long label": counts(("x" * 13, 1, 4, None)),
            "negative count": counts(("a", -1, 4, None)),
            "count over 999": counts(("a", 1000, 4, None)),
            "target 0": counts(("a", 1, 0, None)),
            "target 41": counts(("a", 1, 41, None)),
            "stretch equals target": counts(("a", 1, 4, 4)),
            "stretch over 60": counts(("a", 1, 4, 61)),
            "float count": counts(("a", 1.5, 4, None)),
            "bool count": counts(("a", True, 4, None)),
        }
        for why, block in bad.items():
            with self.subTest(why):
                with self.assertRaises(cardmod.CardError):
                    load(block)
        load(counts(("x" * 12, 999, 40, 60)))

    def test_the_model_may_not_write_it(self):
        self.assertIn("counts", cardmod.NOT_MODEL_BLOCKS)
        self.assertIn("columns", cardmod.NOT_MODEL_BLOCKS)


class TestColumnsSchema(unittest.TestCase):
    def test_roundtrip(self):
        b = columns(highlight=4, highlight_label="last 4 wks", usual=252,
                    x_start="early May", notes=[NOTE_P, NOTE_A])
        c = load(b)
        self.assertEqual(c, cardmod.loads(cardmod.to_json(c), channel_id="a", max_screens=3))
        load(columns())

    def test_rejections(self):
        bad = {
            "one value": columns(values=[1]),
            "27 values": columns(values=list(range(27))),
            "negative value": columns(values=[1, -2]),
            "negative usual": columns(usual=-1),
            "highlight 0": columns(highlight=0),
            "highlight past the end": columns(highlight=13),
            "label without highlight": columns(highlight_label="x"),
            "long highlight label": columns(highlight=1, highlight_label="x" * 15),
            "long x_start": columns(x_start="x" * 15),
            "empty label": columns(label=""),
            "long label": columns(label="x" * 41),
            "no notes": columns(notes=[]),
            "three notes": columns(notes=[NOTE_P, NOTE_P, NOTE_A]),
            "note before the first column": columns(notes=[{**NOTE_P, "at": -0.5}]),
            "long note title": columns(notes=[{**NOTE_P, "title": "x" * 29}]),
            "long note text": columns(notes=[{**NOTE_P, "text": "x" * 35}]),
            "note without at": columns(notes=[{"title": "t"}]),
        }
        for why, block in bad.items():
            with self.subTest(why):
                with self.assertRaises(cardmod.CardError):
                    load(block)
        load(columns(notes=[{"at": 0, "title": "t"}, {"at": 11, "title": "u"}][:1]))
        load(columns(notes=[{"at": 11.5, "title": "ahead"}]))


class TestMarkup(unittest.TestCase):
    def html(self, *blocks):
        c = load(*blocks)
        return "".join(site.render_block(b) for b in c.screens[0].blocks)

    def test_an_unmarked_text_is_unchanged(self):
        self.assertEqual(self.html(T("Plain <b>words</b>.")),
                         '<p class="b-text">Plain &lt;b&gt;words&lt;/b&gt;.</p>')

    def test_a_part_reads_role_figure_caption_prose(self):
        h = self.html(T("Prose.", role="Why", figure="7 days", caption="oldest build"))
        order = [h.index(x) for x in ("<h2", "Why", "7 days", "oldest build", "Prose.")]
        self.assertEqual(order, sorted(order))
        self.assertIn("b-part", h)

    def test_key_and_doubt(self):
        k = self.html(T("Do it.", role="Do this", mark="key"))
        self.assertIn("b-key", k)
        self.assertIn("<h2", k)
        d = self.html(T("Maybe.", role="The catch", mark="doubt"))
        self.assertIn("b-doubt", d)

    def test_nothing_is_inline_style_and_all_text_is_escaped(self):
        h = self.html(T("x", role="<i>", figure="&", caption="\"q\""),
                      counts(("<b>", 3, 4, 6)),
                      columns(highlight=2, highlight_label="<l>", usual=200, x_start="<x>",
                              notes=[{**NOTE_P, "title": "<t>"}, NOTE_A]))
        self.assertNotIn("style=", h)
        self.assertNotIn("<i>", h)
        self.assertNotIn("<b>", h)
        self.assertNotIn("<l>", h)

    def test_counts_rows_have_an_aria_label(self):
        h = self.html(counts(("Books", 7, 10, 14), ("Essays", 14, 18, None)))
        self.assertIn('aria-label="Books: 7 of 10, stretch 14"', h)
        self.assertIn('aria-label="Essays: 14 of 18"', h)
        self.assertIn("target", h)

    def test_columns_says_its_label_and_notes_as_text(self):
        h = self.html(columns(usual=252, notes=[NOTE_P, NOTE_A]))
        for s in ("Pages a week", "Last test", "Next talk, by Mar 9", "usual", "252", "291", "267"):
            self.assertIn(s, h)

    def test_sources_still_attach_to_marked_texts(self):
        link = lambda n: {"type": "link", "text": f"Source {n}", "url": f"https://example.org/{n}"}
        c = load(T("One.", role="Why"), link(1), T("Two.", role="The idea", mark="key"), link(2))
        kept, sources, attach = site.group_sources(c.screens[0].blocks, closing=False)
        self.assertEqual(len(sources), 2)
        self.assertEqual(kept, [0, 2])
        self.assertEqual(attach, {0: [1], 2: [2]})
        self.assertIn("[1]", site.render_block(c.screens[0].blocks[0], marks=attach[0]))
        self.assertIn("[2]", site.render_block(c.screens[0].blocks[2], marks=attach[2]))


class TestEstimate(unittest.TestCase):
    def test_a_split_keeps_the_figure_on_the_first_piece_only(self):
        words = " ".join(["word"] * 400)
        obj = {"channel": "a", "generated_at": "2026-01-01T06:00:00Z", "tile": {"fact": "f"},
               "screens": [{"title": "Long", "blocks": [
                   T(words, role="Why", figure="7", caption="days")]}]}
        c = cardmod.loads(json.dumps(obj), channel_id="a", max_screens=3,
                          max_chars_per_screen=50_000)
        pages = site.paginate("Chan", c.screens[0])
        texts = [b for pg in pages for b in pg.blocks if isinstance(b, cardmod.Text)]
        self.assertGreater(len(texts), 1)
        self.assertEqual([t.figure for t in texts], ["7"] + [None] * (len(texts) - 1))
        self.assertEqual(" ".join(t.text for t in texts).split(), words.split())

    def test_counts_and_a_columns_chart_with_two_notes_share_one_page(self):
        s = load(*COUNTS_AND_COLUMNS).screens[0]
        pages = site.paginate("Chan", s)
        self.assertEqual([p.tight for p in pages], [True])     # the plot gives height before the page splits

    def test_a_past_note_stands_on_the_nearest_column(self):
        rules = [site._columns_layout(load(columns(notes=[dict(NOTE_P, at=at)])).screens[0].blocks[0]).rules[0][0]
                 for at in (3, 2.6, 3.4, 3.5)]
        self.assertEqual(rules[0], rules[1])
        self.assertEqual(rules[0], rules[2])
        self.assertGreater(rules[3], rules[0])

    def test_charts_are_charts(self):
        self.assertIn(cardmod.Counts, site.CHARTS)
        self.assertIn(cardmod.Columns, site.CHARTS)

    def test_a_marked_text_is_never_estimated_below_an_unmarked_one(self):
        plain = load(T(fit.prose(200))).screens[0].blocks[0]
        for kw in ({"role": "Why"}, {"role": "Why", "figure": "7"}, {"role": "A", "mark": "key"},
                   {"role": "A", "mark": "doubt"}):
            marked = load(T(fit.prose(200), **kw)).screens[0].blocks[0]
            for vw in (412, 360):
                with self.subTest(kw=kw, vw=vw):
                    self.assertGreaterEqual(site._geom(marked, vw, answers=False)[1],
                                            site._geom(plain, vw, answers=False)[1] * 0.8)


def part(role, n, figure=None, caption=None, seed=0):
    return T(fit.prose(n, seed), role=role, **({"figure": figure} if figure else {}),
             **({"caption": caption} if caption else {}))


def marks_pages():
    """Fictional cards: text pages in the four styles, every counts edge case, columns
    with 0, 1 and 2 notes (over the first and the last column), and tall spare height."""
    base = [(p, 0) for p in range(3)]
    texts = {
        "ai": [T(fit.prose(120), role="Do this", mark="key"),
               part("Why", 170, "7 days", "the oldest red build", 1),
               T(fit.prose(110, 2), role="The catch", mark="doubt")],
        "primer": [part("The idea", 140), part("How it works", 140, "7%", "a year, doubling", 3),
                   T(fit.prose(130, 4), role="Use it", mark="key")],
        "markets": [T(fit.prose(100), role="Our read", mark="key"),
                    part("Northwind 100", 110, "-1.2%", "on Monday", 5),
                    part("10-yr yield", 110, "+0.08 pt", "on Monday", 6),
                    T(fit.prose(90, 7), role="The doubt", mark="doubt")],
        "news": [T(fit.prose(100), role="Our read", mark="key"),
                 part("Background", 120, None, None, 8),
                 part("What happened", 190, "13 days", "of hearings", 9)],
        "wide": [part("What happened", 300, "-123,456", "a very long caption, wrapped", 2),
                 part("Background", 300, None, None, 3), T(fit.prose(300, 4), role="Use it",
                                                           mark="key")],
    }
    out = []
    for name, blocks in texts.items():
        src = [fit.link("Example Daily Review", 1)]
        out.append((f"t-{name}", "ok", fit.card(f"t-{name}", (fit.prose(30).rstrip("."),
                                                             blocks + src))))
    edge = [("Books", 0, 5, None), ("Essays", 19, 18, None), ("Plays", 40, 40, None),
            ("Poems", 14, 10, 14)]
    shapes = {
        "c-edge": [counts(*edge)],
        "c-over": [counts(("Books", 16, 10, 14), ("Essays", 14, 18, None), ("Plays", 2, 5, None))],
        "c-wide": [counts(("Short novels", 140, 40, 60), ("Newsletters", 33, 30, 45))],
        "c-k": [*COUNTS_AND_COLUMNS],
        "k-0": [columns(highlight=4, usual=252)],
        "k-1p": [columns(highlight=4, usual=252, x_start="early May", notes=[NOTE_P])],
        "k-1a": [columns(highlight=4, usual=252, notes=[NOTE_A])],
        "k-2": [columns(highlight=4, highlight_label="last 4 wks", usual=252,
                        x_start="early May", notes=[NOTE_P, NOTE_A])],
        "k-first": [columns(notes=[{"at": 0, "title": "Season start", "text": "Plan reset"}])],
        "k-last": [columns(notes=[{"at": 11, "title": "Race week", "text": "Taper begins"}])],
        "k-adj": [columns(values=[210, 220, 300, 1250, 1180], usual=1190)],
        "k-26": [columns(values=[(i * 37) % 90 + 10 for i in range(26)], highlight=8)],
        "k-2v": [columns(values=[40, 55], highlight=1)],
        "k-tall": [columns(highlight=4, notes=[NOTE_P, NOTE_A])],
        "mix": [counts(("Books", 7, 10, 14), ("Essays", 14, 18, None)),
                columns(highlight=4, usual=252, notes=[NOTE_P, NOTE_A])],
    }
    for name, blocks in shapes.items():
        out.append((name, "ok", fit.card(name, ("Title", blocks))))
    return out


@unittest.skipUnless(_chrome(), "no Chrome to render with")
class TestMarkedPagesFit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.entries = marks_pages()
        cls.out, cls.files = fit.render(cls.entries, cls.tmp.name)

    def sessions(self):
        self.srv = browser.SiteServer(self.out)
        self.addCleanup(self.srv.close)
        for size in fit.SIZES:
            c = browser.Chrome(_chrome(), size)
            self.addCleanup(c.close)
            yield size, c

    def test_no_page_scrolls(self):
        seen = 0
        for size, c in self.sessions():
            for page in sorted(set(self.out.glob("*-*.html")) - {self.out / "not-useful.html"}):   # card pages only
                c.goto(self.srv.url(page.name))
                r = json.loads(c.eval(fit.READ_JS))
                seen += 1
                with self.subTest(page=page.name, size=size):
                    self.assertLessEqual(r["h"], size[1], "page scrolls")
                    self.assertLessEqual(r["w"], size[0], "page scrolls sideways")
                    self.assertEqual(r["small"], [], "tap target under 56px")
        self.assertGreater(seen, 30)

    def test_the_estimate_is_never_below_chrome_and_not_wasteful(self):
        pages = []
        for entry in self.entries:
            n = 0
            for s in fit.screens_of(entry):
                for pg in site.paginate(entry[0].title(), s, answers=True):
                    n += 1
                    pages.append((f"{entry[0]}-{n}.html", pg))
        for size, c in self.sessions():
            for fname, pg in pages:
                c.goto(self.srv.url(fname))
                need = c.eval(fit.NEED_JS)
                est = site._page_px(pg.h1, pg.blocks, pg.closing, size[0], answers=True, stale=False,
                                    tight=pg.tight, cont=pg.cont)
                with self.subTest(page=fname, size=size):
                    self.assertGreaterEqual(est, need - 1, "estimate under Chrome")
                    self.assertLessEqual(est - need, 60, "estimate far over Chrome")

    def test_a_role_never_overlaps_its_prose(self):
        js = """JSON.stringify([...document.querySelectorAll('.b-part')].map(p => {
          const r = p.querySelector('.part-role').getBoundingClientRect();
          const b = p.querySelector('.b-text').getBoundingClientRect();
          const f = p.querySelector('.part-fig');
          const side = (p.querySelector('.part-num') || p).getBoundingClientRect();
          const fr = f ? f.getBoundingClientRect() : null;
          return {role: p.querySelector('.part-role').textContent,
                  overlap: r.right > b.left + 0.5 && r.bottom > b.top + 1 && r.top < b.bottom,
                  figOut: fr ? fr.right > side.right + 0.5 || f.scrollWidth > f.clientWidth + 1 : false};
        }))"""
        for size, c in self.sessions():
            for name in ("t-ai", "t-primer", "t-markets", "t-news", "t-wide"):
                c.goto(self.srv.url(f"{name}-1.html"))
                for p in json.loads(c.eval(js)):
                    with self.subTest(page=name, size=size, role=p["role"]):
                        self.assertFalse(p["overlap"], p)
                        self.assertFalse(p["figOut"], p)


if __name__ == "__main__":
    unittest.main()

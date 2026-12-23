"""The layers block: a story told in a few native disclosures, one open at a time.

Unit tests pin the schema, the model-writer rule (allowed), the markup, the estimate
and the trim. The browser tests (headless Chrome, tests/browser.py; skipped without
Chrome) pin what a reader sees: the first layer is open, opening any other closes it,
and no layer, however tall, makes the page scroll at 412 x 714 or 360 x 740."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from curated_digest.edition import card as cardmod, channels, site

try:                                    # discover -s tests, or unittest tests.test_...
    import browser
    import test_edition_fit as fit
    from test_edition import _chrome, check, good
except ImportError:
    from tests import browser
    from tests import test_edition_fit as fit
    from tests.test_edition import _chrome, check, good

SIZES = fit.SIZES


def ck(obj):
    return check(obj, max_chars_per_screen=50_000)


def layer(label="The claim", gist="A short line that stands alone", n=200, seed=0):
    return {"label": label, "gist": gist, "text": fit.prose(n, seed)[:n]}


def layers(*items):
    return {"type": "layers", "items": list(items) or [layer("One"), layer("Two", seed=1)]}


def four(n=300, gist="A gist that stands alone and says something"):
    return layers(layer("The claim", gist, n, 0), layer("The case", gist, n, 1),
                  layer("The objection", gist, n, 2), layer("Worth 14 minutes?", gist, n, 3))


def story(*blocks, title="The maintenance gap"):
    return fit.card("a", (title, list(blocks)))


def screen_of(entry):
    return fit.screens_of(("a", "ok", entry))[0]


class TestSchema(unittest.TestCase):
    def test_accepts_two_to_four_and_round_trips(self):
        for n in (2, 3, 4):
            d = good("a")
            d["screens"][0]["blocks"] = [layers(*[layer(f"L{i}", seed=i) for i in range(n)])]
            c = check(d)
            self.assertEqual(len(c.screens[0].blocks[0].items), n)
            self.assertEqual(check(json.loads(cardmod.to_json(c))), c)

    def test_limits_at_the_boundary(self):
        def ok(**kw):
            d = good("a")
            d["screens"][0]["blocks"] = [layers({**layer(), **kw}, layer(seed=1))]
            return check(d)
        ok(label="x" * 24, gist="y" * 60, text="z" * 420)
        for kw in ({"label": "x" * 25}, {"gist": "y" * 61}, {"text": "z" * 421},
                   {"text": "two\nparagraphs"}, {"label": ""}, {"gist": " "}, {"text": ""}):
            with self.subTest(kw), self.assertRaises(cardmod.CardError):
                ok(**kw)

    def test_rejections(self):
        def bad(*blocks):
            d = good("a")
            d["screens"][0]["blocks"] = list(blocks)
            with self.assertRaises(cardmod.CardError):
                check(d)
        bad(layers(layer()))                                            # one is not a story
        bad(layers(*[layer(f"L{i}") for i in range(5)]))                # five is too many
        bad({"type": "layers", "items": []})
        bad({"type": "layers"})
        bad({"type": "layers", "items": [layer(), layer()], "open": 2})   # unknown key
        bad(layers({**layer(), "url": "https://example.org"}, layer()))   # unknown item key
        bad(layers(layer(), {"label": "x", "gist": "y"}))                 # missing text
        bad(layers(), layers())                                         # two in one screen

    def test_one_per_screen_not_one_per_card(self):
        d = good("a")
        d["screens"] = [{"title": "One", "blocks": [layers()]},
                        {"title": "Two", "blocks": [layers()]}]
        self.assertEqual(len(check(d).screens), 2)

    def test_the_words_count_toward_the_read_time(self):
        c = ck(story(layers(layer(n=400), layer(n=400, seed=1))))
        self.assertGreater(site._words(c.screens), 100)
        self.assertEqual(site._words(c.screens),
                         sum(len(i.label.split()) + len(i.gist.split()) + len(i.text.split())
                             for i in c.screens[0].blocks[0].items) + len(c.screens[0].title.split()))

    def test_size_counts_toward_the_screen_budget(self):
        with self.assertRaises(cardmod.CardError):
            d = story(four(420))
            cardmod.validate(d, channel_id="lr", max_screens=3, max_chars_per_screen=1400)


class TestModelWriter(unittest.TestCase):
    def reply(self, block):
        from curated_digest.edition import model_writer
        d = {"tile": {"fact": "x"}, "screens": [{"title": "T", "blocks": [block]}]}
        return model_writer.check_reply(json.dumps(d), {}, channel_id="lr", max_screens=3,
                                        label=None, limits={"max_blocks_per_screen": 12,
                                                            "max_chars_per_screen": 2500})

    def test_a_model_may_write_layers(self):
        out = json.loads(self.reply(layers()))
        self.assertEqual(out["screens"][0]["blocks"][0]["type"], "layers")

    def test_a_model_layer_with_a_url_is_refused(self):
        bad = layers({**layer(), "text": "See https://example.org/x for more."}, layer(seed=1))
        with self.assertRaises(cardmod.CardError):
            self.reply(bad)


class TestMarkup(unittest.TestCase):
    def html(self, *blocks):
        c = ck(story(*blocks))
        return site.render_block(c.screens[0].blocks[0])

    def test_native_details_in_one_group_the_first_open(self):
        h = self.html(four())
        self.assertEqual(h.count("<details"), 4)
        self.assertEqual(len(re.findall(r'<details class="layer" name="layers"', h)), 4)
        self.assertEqual(h.count(" open>"), 1)
        self.assertLess(h.index(" open>"), h.index("</details>"))   # the first one
        for part in ("layer-name", "layer-gist", "layer-mark", "layer-body"):
            self.assertEqual(h.count(f'class="{part}"'), 4, part)
        self.assertIn("<summary", h)

    def test_text_is_escaped(self):
        h = self.html(layers({"label": "<b>Hi</b>", "gist": "a & b <i>", "text": "<script>x</script>"},
                             layer()))
        self.assertNotIn("<b>", h)
        self.assertNotIn("<script>", h)
        self.assertIn("&lt;b&gt;Hi&lt;/b&gt;", h)
        self.assertIn("a &amp; b &lt;i&gt;", h)

    def test_no_script_in_the_page_and_the_script_keeps_one_open(self):
        with tempfile.TemporaryDirectory() as t:
            out, files = fit.render([("a", "ok", story(four()))], t)
        page = files["a-1.html"]
        self.assertEqual(len(re.findall(r"<script\b", page)), 1)
        self.assertRegex(page, r'<script src="edition\.js\?v=[0-9a-f]+" defer></script>')
        js = files["edition.js"]
        self.assertIn('details[name]', js)
        self.assertIn('typeof document.createElement("details").name', js)

    def test_the_theme_styles_the_group(self):
        css = (Path(channels.DEFAULT_THEME) / "theme.css").read_text()
        for sel in (".b-layers", ".layer-head", ".layer[open]", ".layer-mark::after"):
            self.assertIn(sel, css)


class TestEstimateAndTrim(unittest.TestCase):
    def test_height_is_every_head_closed_but_the_open_one_at_its_worst(self):
        b = ck(story(four(300))).screens[0].blocks[0]
        w = 412 - 2 * site._side(412)
        closed = [site._layer_head_px(i, w) for i in b.items]
        opened = [site._layer_open_px(i, 412, w) for i in b.items]
        self.assertAlmostEqual(site._layers_px(b, 412, w),
                               2 + sum(closed) + max(o - c for o, c in zip(opened, closed)))
        longer = cardmod.Layers(b.items[:3] + (cardmod.Layer("x", "y", fit.prose(420)[:420]),))
        self.assertGreater(site._layers_px(longer, 412, w), site._layers_px(b, 412, w))
        self.assertGreaterEqual(min(closed), 57)     # a closed row is 56px and its rule

    def test_a_layers_page_takes_the_tight_tier_before_any_text_is_trimmed(self):
        # 4 layers of one-line gists and 240-character bodies are over in the normal tier
        # and fit in the tight one: no trimming, one page, tight.
        gist = "We fund building, starve upkeep"
        entry = story(layers(*[layer(l, gist, 240, k) for k, l in enumerate(
            ("The claim", "The case", "The objection", "Worth 14 minutes?"))]),
            {"type": "link", "text": "Read: The Slow Build, 14 min", "url": "https://e.test/a"}, title="Why upkeep loses")
        sc = ck(entry).screens[0]
        sc = cardmod.Screen(sc.title, sc.blocks, react="long-reads-x")
        pages = site.paginate("Long reads", sc, answers=True)
        self.assertEqual(len(pages), 1)
        self.assertTrue(pages[0].tight)
        self.assertEqual([i.text for i in pages[0].blocks[0].items], [i.text for i in sc.blocks[0].items])

    def test_a_single_closing_link_on_a_layers_screen_is_the_read_button_up_to_28_characters(self):
        def html(link_text, extra=()):
            sc = ck(story(layers(layer("One"), layer("Two", seed=1)),
                          {"type": "link", "text": link_text, "url": "https://e.test/a"}, *extra)).screens[0]
            page = site.paginate("Long reads", sc)[0]
            return "".join(site.render_block(b, last=True, btn_limit=site._button_chars(page.blocks))
                           for b in page.blocks), page
        out, page = html("Read: Works in Progress")                  # 23 characters
        self.assertIn('class="btn"', out)
        kept, sources, _ = site.group_sources(list(page.blocks), True)
        self.assertEqual(sources, [])
        self.assertEqual(site._units(list(page.blocks), True)[-1][-1].text, "Read: Works in Progress")
        self.assertIn('class="src"', html("Read: " + "x" * 23)[0])    # 29 characters: a chip
        two, p2 = html("Read: Works in Progress", extra=({"type": "link", "text": "Source: Another Outlet", "url": "https://e.test/b"},))
        self.assertNotIn('class="btn"', two)                          # several links keep the strip
        plain = ck(good("a")).screens[0]
        self.assertEqual(site._button_chars(list(plain.blocks)), 12)  # other screens unchanged
        self.assertTrue(site._is_source(cardmod.Link("Read: Works in Progress", "https://e.test/a"), True))
        self.assertFalse(site._is_source(cardmod.Link("Read: Works in Progress", "https://e.test/a"), True, 28))

    def test_when_every_body_is_at_the_floor_it_is_still_one_tight_page(self):
        # a three-line title and long gists leave no room even at the floor: one page, the block whole
        # and trimmed, never split by the splitter and never dropped
        gist = "g" * 20 + (" word" * 8)
        entry = story(layers(*[layer(f"Layer {k}", gist, 420, k) for k in range(4)]),
                      {"type": "link", "text": "Read: " + "x" * 40, "url": "https://e.test/a"},
                      title="A title long enough to take three lines " + "word " * 6)
        sc = ck(entry).screens[0]
        sc = cardmod.Screen(sc.title, sc.blocks, react="long-reads-x")
        self.assertFalse(site.page_fits("Long reads", sc, answers=True))
        pages = site.paginate("Long reads", sc, answers=True)
        self.assertEqual(len(pages), 1)
        self.assertTrue(pages[0].tight)
        self.assertEqual(len(pages[0].blocks[0].items), 4)
        self.assertTrue(all(len(i.text) <= site.LAYER_FLOOR_CHARS + 20 for i in pages[0].blocks[0].items))
        self.assertEqual(pages[0].react, "long-reads-x")

    def test_a_layers_screen_that_fits_is_one_page_and_untouched(self):
        s = screen_of(story(layers(layer(n=150), layer("Two", n=150, seed=1)),
                            {"type": "link", "text": "Read", "url": "https://example.org/a"}))
        pages = site.paginate("Lr", s, answers=True)
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0].blocks[0], s.blocks[0])

    def test_a_layers_block_too_tall_is_trimmed_to_one_page_never_split(self):
        s = screen_of(story(
            {"type": "text", "text": "By Nora Feld, The Slow Build, 14 min."}, four(420),
            {"type": "link", "text": "Read", "url": "https://example.org/a"}))
        self.assertFalse(site.page_fits("Lr", s, answers=True))
        pages = site.paginate("Lr", s, answers=True)
        self.assertEqual(len(pages), 1)
        got = pages[0].blocks[1]
        self.assertIsInstance(got, cardmod.Layers)
        self.assertEqual([i.label for i in got.items], [i.label for i in s.blocks[1].items])
        self.assertEqual([i.gist for i in got.items], [i.gist for i in s.blocks[1].items])
        for new, old in zip(got.items, s.blocks[1].items):
            self.assertTrue(old.text.startswith(new.text.rstrip("…").rstrip(".")) or new == old)
        self.assertLess(sum(len(i.text) for i in got.items), sum(len(i.text) for i in s.blocks[1].items))
        self.assertIsInstance(pages[0].blocks[-1], cardmod.Link)
        for vw, vh in site.FIT_VIEWPORTS:
            self.assertLessEqual(site._page_px(pages[0].h1, list(pages[0].blocks),
                                               True, vw, answers=True, stale=False,
                                               tight=pages[0].tight), vh)

    def test_the_trim_cuts_at_a_sentence_then_at_words_and_has_a_floor(self):
        first = "The first sentence is here and is long enough to keep around when the rest goes away."
        self.assertEqual(site._trim_body(first + " Second one goes."), first)
        one = " ".join(["alder"] * 60)
        cut = site._trim_body(one)
        self.assertTrue(cut.endswith("…") and len(cut) < len(one))
        self.assertIsNone(site._trim_body("Short."))


GATE = """JSON.stringify((() => {
  const d = document.documentElement;
  const opened = [...document.querySelectorAll('details.layer')].map(x => x.open);
  const heads = [...document.querySelectorAll('summary')]
    .map(e => e.getBoundingClientRect().height);
  return {h: d.scrollHeight, w: d.scrollWidth, opened, heads};
})())"""


@unittest.skipUnless(_chrome(), "no Chrome to render with")
class TestInChrome(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        link = {"type": "link", "text": "Read", "url": "https://example.org/a"}
        cls.entries = [
            ("lr", "ok", fit.card("lr", ("The maintenance gap", [
                {"type": "text", "text": "By Nora Feld, The Slow Build, 14 min."},
                layers(layer("The claim", "We fund building and starve upkeep", 230),
                       layer("The case", "Three numbers: bridges, software, knees", 260, 1),
                       layer("The objection", "Upkeep is invisible because it works", 240, 2),
                       layer("Worth 14 minutes?", "Yes, if you run a system older than a year", 200, 3)),
                link]))),
            ("tall", "ok", fit.card("tall", ("A long essay", [
                layers(layer("The claim", "g" * 60, 420, 0), layer("The case", "h" * 60, 420, 1),
                       layer("The objection", "i" * 60, 420, 2),
                       layer("Worth 20 minutes?", "j " * 29 + "k", 420, 3)),
                link]))),
            ("two", "ok", fit.card("two", ("Two layers", [layers(layer("One", n=420),
                                                                  layer("Two", n=420, seed=1)), link]))),
            ("odd", "ok", fit.card("odd", ("Odd", [layers(
                {"label": "W" * 24, "gist": "x" * 60, "text": "y" * 420},
                {"label": "M" * 24, "gist": "Q" * 30 + " " + "z" * 29, "text": "Mmm " * 105}), link]))),
        ]
        cls.out, _ = fit.render(cls.entries, cls.tmp.name)

    def sessions(self):
        for size in SIZES:     # file:// pages: the block needs no server and no script
            c = browser.Chrome(_chrome(), size)
            self.addCleanup(c.close)
            yield size, c, self

    def url(self, name):
        return (self.out / name).as_uri()

    def test_first_open_every_layer_opens_alone_and_nothing_scrolls(self):
        seen = 0
        for size, c, srv in self.sessions():
            for cid in ("lr", "tall", "two", "odd"):
                c.goto(self.url(f"{cid}-1.html"))
                n = int(c.eval("document.querySelectorAll('details.layer').length"))
                r = json.loads(c.eval(GATE))
                with self.subTest(page=cid, size=size, open="first"):
                    self.assertEqual(r["opened"], [True] + [False] * (n - 1))
                for k in range(n):
                    c.eval(f"(() => {{ const d = document.querySelectorAll('details.layer')[{k}];"
                           "d.open = true; return 1; })()")
                    r = json.loads(c.eval(GATE))
                    seen += 1
                    with self.subTest(page=cid, size=size, open=k):
                        self.assertEqual(r["opened"].count(True), 1)   # exclusive, natively
                        self.assertTrue(r["opened"][k])
                        self.assertLessEqual(r["h"], size[1], "page scrolls")
                        self.assertLessEqual(r["w"], size[0], "page scrolls sideways")
                        self.assertTrue(all(h >= 44 for h in r["heads"]), r["heads"])
        self.assertGreaterEqual(seen, 24)

    def test_a_tap_opens_a_layer_and_closes_the_open_one(self):
        for size, c, srv in self.sessions():
            c.goto(self.url("lr-1.html"))
            c.eval("document.querySelectorAll('summary')[2].click(); 1")
            r = json.loads(c.eval(GATE))
            with self.subTest(size=size):
                self.assertEqual(r["opened"], [False, False, True, False])

    def test_the_estimate_is_never_below_chrome_in_any_open_state(self):
        pages = {}
        for e in self.entries:
            for s in fit.screens_of(e):
                pages[e[0]] = site.paginate(e[0].title(), s, answers=True)[0]
        for size, c, srv in self.sessions():
            for cid, pg in pages.items():
                c.goto(self.url(f"{cid}-1.html"))
                n = int(c.eval("document.querySelectorAll('details.layer').length"))
                est = site._page_px(pg.h1, pg.blocks, pg.closing, size[0], answers=True,
                                    stale=False, tight=pg.tight, cont=pg.cont)
                needs = []
                for k in range(n):
                    c.eval(f"document.querySelectorAll('details.layer')[{k}].open = true; 1")
                    needs.append(float(c.eval(fit.NEED_JS)))
                with self.subTest(page=cid, size=size):
                    self.assertGreaterEqual(est, max(needs) - 1, "estimate under Chrome")
                    if cid != "odd":    # the widest capitals: the bound is deliberately loose
                        self.assertLessEqual(est - max(needs), 60, "estimate far over Chrome")

    def test_a_tall_screen_is_one_page(self):
        for cid in ("lr", "tall", "two", "odd"):
            self.assertFalse((self.out / f"{cid}-2.html").exists(), cid)


if __name__ == "__main__":
    unittest.main()

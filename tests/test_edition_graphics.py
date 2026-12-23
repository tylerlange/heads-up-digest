"""dots, sets and days: the card schema, the markup, the layout rules and the page fit.

Schema tests pin the closed validation of the contract (every bound, unknown keys refused,
stored form round-trips). Render tests pin the markup (real text, aria-label with the values,
no script, all text escaped) and the rules worked out in Python (axis, ticks, spreads, where a
note stands, which In brief items draw their days). Browser tests (skipped without Chrome) load
fictional pages at 412 x 714 and 360 x 740: none scrolls, the estimate is never below Chrome."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest.edition import card as cardmod
from curated_digest.edition import channels, site

try:
    import browser
    import test_edition_fit as fit
    from gfx_fixtures import *
    from test_edition import _chrome
except ImportError:
    from tests import browser
    from tests import test_edition_fit as fit
    from tests.gfx_fixtures import *
    from tests.test_edition import _chrome


def load(*blocks):
    obj = {"channel": "a", "generated_at": "2026-01-01T06:00:00Z", "tile": {"fact": "f"},
           "screens": [{"title": "T", "blocks": list(blocks)}]}
    return cardmod.loads(json.dumps(obj), channel_id="a", max_screens=3)


def html(*blocks):
    return "".join(site.render_block(b) for b in load(*blocks).screens[0].blocks)


def block(*blocks):
    return load(*blocks).screens[0].blocks[0]


class TestSchema(unittest.TestCase):
    def test_roundtrip(self):
        c = load(RIDE, LIFT_DONE, ACCESSORIES, days(*WEEK, mark=FREEZE))
        self.assertEqual(c, cardmod.loads(cardmod.to_json(c), channel_id="a", max_screens=3))

    def test_the_model_may_not_write_them(self):
        for k in ("dots", "sets", "days"):
            self.assertIn(k, cardmod.NOT_MODEL_BLOCKS)

    def test_dots_rejections(self):
        r = row("Sep", 1, 2)
        bad = {
            "no rows and no sets": dots(rows=[]),
            "seven rows": dots(rows=[r] * 7),
            "empty values": dots(rows=[row("a")]),
            "13 values": dots(rows=[row("a", *range(13))]),
            "negative value": dots(rows=[row("a", -1)]),
            "long row label": dots(rows=[row("x" * 7, 1)]),
            "long title": dots("x" * 45, rows=[r]),
            "empty title": dots("", rows=[r]),
            "long unit": dots(unit="xxxxx", rows=[r]),
            "long sub": dots(rows=[r], sub="x" * 61),
            "long note": dots(rows=[r], note="x" * 61),
            "note newline": dots(rows=[r], note="a\nb"),
            "bad shape": dots(rows=[r], shape="star"),
            "unknown key": dots(rows=[r], colour="red"),
            "now row out of range": dots(rows=[r], now={"row": 1, "value": 1, "text": "t"}),
            "now value not in row": dots(rows=[r], now={"row": 0, "value": 3, "text": "t"}),
            "now long text": dots(rows=[r], now={"row": 0, "value": 1, "text": "x" * 11}),
            "five sets": dots(sets=[{"label": "", "value": 1, "count": 1, "text": "t"}] * 5),
            "set count 0": dots(sets=[{"label": "", "value": 1, "count": 0, "text": "t"}]),
            "set count 9": dots(sets=[{"label": "", "value": 1, "count": 9, "text": "t"}]),
            "set long text": dots(sets=[{"label": "", "value": 1, "count": 1, "text": "x" * 29}]),
            "set long label": dots(sets=[{"label": "x" * 7, "value": 1, "count": 1, "text": "t"}]),
            "set done not bool": dots(sets=[{"label": "", "value": 1, "count": 1, "text": "t",
                                             "done": 1}]),
            "set unknown key": dots(sets=[{"label": "", "value": 1, "count": 1, "text": "t",
                                           "x": 1}]),
            "bool value": dots(rows=[row("a", True)]),
        }
        for why, b in bad.items():
            with self.subTest(why):
                with self.assertRaises(cardmod.CardError):
                    load(b)

    def test_dots_limits_are_accepted(self):
        load(dots("x" * 44, "xxxx", [row("x" * 6, *range(12))] * 6, sub="x" * 60, note="x" * 60,
                  shape="square", now={"row": 0, "value": 11, "text": "x" * 10}))
        load(dots(sets=[{"label": "", "value": 5, "count": 8, "text": "x" * 28, "done": True}] * 4))

    def test_sets_rejections(self):
        ok = ("a", 1, "t")
        bad = {"none": sets_block(), "six": sets_block(*[ok] * 6),
               "long label": sets_block(("x" * 25, 1, "t")), "empty label": sets_block(("", 1, "t")),
               "count 0": sets_block(("a", 0, "t")), "count 9": sets_block(("a", 9, "t")),
               "long text": sets_block(("a", 1, "x" * 13)), "empty text": sets_block(("a", 1, ""))}
        for why, b in bad.items():
            with self.subTest(why):
                with self.assertRaises(cardmod.CardError):
                    load(b)
        load(sets_block(("x" * 24, 8, "x" * 12), *[ok] * 4))

    def test_days_rejections(self):
        d3 = [day("a", 1), day("b", 2), day("c", 3)]
        bad = {
            "two days": days(*d3[:2]), "eight days": days(*(d3 * 3)[:8]),
            "high too big": days(*d3[:2], day("c", 151)), "high too small": days(*d3[:2], day("c", -100)),
            "float high": days(*d3[:2], {"label": "c", "high": 1.5, "sky": "rain"}),
            "low above high": days(*d3[:2], day("c", 1, 2)),
            "low too small": days(*d3[:2], day("c", 1, -100)),
            "chance 101": days(*d3[:2], day("c", 1, chance=101)),
            "chance -1": days(*d3[:2], day("c", 1, chance=-1)),
            "bad sky": days(*d3[:2], day("c", 1, sky="hail")),
            "long label": days(*d3[:2], day("x" * 7, 1)),
            "mark float": days(*d3, mark={"value": 1.5, "text": "t"}),
            "mark long text": days(*d3, mark={"value": 1, "text": "x" * 15}),
            "mark unknown key": days(*d3, mark={"value": 1, "text": "t", "x": 1}),
            "unknown key": {**days(*d3), "colour": "x"},
        }
        for why, b in bad.items():
            with self.subTest(why):
                with self.assertRaises(cardmod.CardError):
                    load(b)

    def test_days_accept_nulls_and_every_sky(self):
        skies = ("sunny", "mostly-sunny", "partly-sunny", "cloudy", "rain", "snow", "storms",
                 "fog", "ice")
        items = [{"label": s[:6], "high": -99 + i, "low": None, "chance": None, "sky": s}
                 for i, s in enumerate(skies[:7])]
        load({"type": "days", "items": items, "mark": {"value": 150, "text": "x" * 14}})
        load({"type": "days", "items": [dict(items[0], sky=s) for s in skies] [:3]})


class TestDotsLayout(unittest.TestCase):
    def test_axis_is_never_from_zero_and_has_round_ticks(self):
        lay = site._dots_layout(block(RIDE))
        self.assertGreater(lay.lo, 80)
        steps = {round(b - a, 6) for a, b in zip(lay.ticks, lay.ticks[1:])}
        self.assertEqual(len(steps), 1)
        self.assertTrue(all(lay.lo <= t <= lay.hi for t in lay.ticks))
        self.assertGreaterEqual(len(lay.ticks), 2)

    def test_values_almost_equal_never_repeat_a_tick_label(self):
        for pair in ((150, 150.0000001), (1.0, 1.00001), (0.001, 0.002), (10, 10.1)):
            lay = site._dots_layout(block(dots(rows=[row("a", *pair)])))
            labels = [site._label_num(t) for t in lay.ticks]
            self.assertEqual(len(labels), len(set(labels)), (pair, labels))
            self.assertGreaterEqual(len(labels), 1)

    def test_one_value_and_all_equal_values_have_a_range(self):
        for rows in ([row("a", 100)], [row("a", 100, 100, 100), row("b", 100)]):
            lay = site._dots_layout(block(dots(rows=rows)))
            self.assertLess(lay.lo, 100)
            self.assertGreater(lay.hi, 100)
            self.assertGreaterEqual(len(lay.ticks), 1)
            html(dots(rows=rows))

    def test_a_small_value_does_not_go_below_zero(self):
        lay = site._dots_layout(block(dots(rows=[row("a", 0, 1)])))
        self.assertEqual(lay.lo, 0)

    def test_coinciding_marks_are_spread_sideways_by_the_least_that_stops_overlap(self):
        cl = site._dots_cluster
        self.assertEqual(cl([10.0], None), [0.0])
        self.assertEqual(cl([10.0, 100.0], None), [0.0, 0.0])
        m = site.DOTS_MARK + site.DOTS_MARK_STROKE
        for n in (2, 3, 4):
            xs = [100.0] * n
            dx = cl(xs, None, 300)
            pos = [x + d for x, d in zip(xs, dx)]
            self.assertEqual(pos, sorted(pos))                         # order kept
            self.assertAlmostEqual(sum(dx), 0, places=6)                # centred on the true place
            gaps = [b - a for a, b in zip(pos, pos[1:])]
            self.assertTrue(all(m <= g <= m + 2 for g in gaps), gaps)   # the least that clears
        withnow = cl([100.0] * 3, 1, 300)
        self.assertEqual(withnow[1], 0.0)                                # the now mark never moves
        near = cl([100.0, 104.0, 108.0, 112.0, 160.0], None, 300)        # a chain, then a loner
        self.assertEqual(near[4], 0.0)
        edge = cl([4.0] * 4, None, 300)
        self.assertGreaterEqual(4.0 + edge[0], m / 2)                    # kept inside the plot
        far = cl([280.0] * 4, None, 300)
        self.assertLessEqual(280.0 + far[3], 300 - m / 2)

    def test_a_mark_with_its_outline_fits_a_tight_row(self):
        self.assertLessEqual(site.DOTS_NOW + site.DOTS_NOW_STROKE, site.DOTS_RH[True])
        self.assertLess(site.DOTS_MARK, site.DOTS_NOW)

    def test_six_full_rows_of_twelve(self):
        rows = [row(f"R{i}", *[100 + (i * 7 + k * 5) % 40 for k in range(12)]) for i in range(6)]
        h = html(dots(rows=rows))
        self.assertEqual(h.count('class="dots-row"'), 6)
        self.assertEqual(h.count("<circle"), 72)

    def test_a_note_stands_in_a_free_corner_or_under_the_plot(self):
        free = dots(rows=[row("a", 10, 12), row("b", 11), row("c", 10), row("d", 90)], note="Short note")
        self.assertEqual(site._dots_layout(block(free)).note[0], "in")
        packed = dots(rows=[row("a", *range(0, 120, 10))] * 3, note="A longer note that cannot sit anywhere")
        self.assertEqual(site._dots_layout(block(packed)).note, ("below",))
        self.assertRegex(html(packed), r'<p class="dots-note">[^<]*</p></div></section>')  # under the axis

    def test_a_note_never_covers_a_mark(self):
        rows = [row("a", 10, 12), row("b", 11), row("c", 10), row("d", 90)]
        b = block(dots(rows=rows, note="Short note"))
        lay = site._dots_layout(b)
        _, side, r0, lines = lay.note
        w = max(site._tw(t, 16) for t in lines)
        x0, x1 = (lay.wn - 6 - w, lay.wn - 6) if side == "r" else (6, 6 + w)
        k = -(-(len(lines) * site.DOTS_LINE_PX + 6) // site.DOTS_RH[True])
        for ri in range(r0, r0 + k):
            for v in rows[ri]["values"]:
                x = site._dots_x(lay.lo, lay.hi, v) * lay.wn / 100
                self.assertFalse(x0 - 6 < x < x1 + 6, (ri, v))

    def test_sets_only(self):
        b = dots(title="Next sets", sets=[{"label": "Next", "value": 95, "count": 3, "text": "5 reps"}])
        h = html(b)
        self.assertNotIn("dots-rows", h)
        self.assertIn("dots-srow", h)
        self.assertEqual(h.count('class="dots-sb'), 3)

    def test_a_set_text_that_fits_neither_side_wraps(self):
        b = block(dots(rows=[row("a", 0, 100)], sets=[
            {"label": "", "value": 50, "count": 1, "text": "x" * 8 + " " + "y" * 8 + " " + "z" * 9}]))
        self.assertGreater(len(site._dots_layout(b).sets[0][2]), 1)
        self.assertGreater(site._dots_set_px(b, 0), site.DOTS_SROW_MIN)

    def test_done_sets_take_the_accent_and_open_ones_do_not(self):
        h = html(LIFT_DONE)
        self.assertEqual(h.count("dots-done"), 4)
        self.assertEqual(html(LIFT_NEXT).count("dots-done"), 0)

    def test_the_now_mark_is_bigger_and_the_shape_follows(self):
        h = html(RIDE)
        self.assertEqual(h.count("dots-now"), 1)
        self.assertEqual(h.count("<circle"), 11)
        self.assertIn("<rect", html(LIFT_NEXT))
        self.assertNotIn("<circle", html(LIFT_NEXT))
        self.assertGreater(site.DOTS_NOW, site.DOTS_MARK)

    def test_estimate_has_a_compact_height_below_the_comfortable_one(self):
        b = block(RIDE)
        self.assertLess(site._dots_px(b, 412, True), site._dots_px(b, 412, False))


class TestMarkup(unittest.TestCase):
    def test_aria_labels_carry_the_values(self):
        h = html(RIDE)
        self.assertRegex(h, r'role="img" aria-label="[^"]*Aug: 152, 148[^"]*now 157, 157 m/m')
        h = html(days(*WEEK, mark=FREEZE))
        self.assertIn("Today: cloudy, high 18, low 4", h)
        self.assertIn("Fri: mostly sunny, high 44, low 29", h)
        self.assertIn("32F freezing: 32", h)
        self.assertIn('aria-label="Goblet squat: 4 blocks, 8-10', html(ACCESSORIES))

    def test_text_is_escaped_and_nothing_scripts(self):
        evil = "<img src=x onerror=alert(1)>"
        h = html(dots(evil[:44], "<b>", [row("<i>", 1, 2)], sub=evil[:60], note=evil[:60],
                      now={"row": 0, "value": 2, "text": "<u>"},
                      sets=[{"label": "<s>", "value": 1, "count": 1, "text": evil[:28]}]),
                 sets_block((evil[:24], 2, "<p>")),
                 days(day("<i>", 1, 0), day("b", 2), day("c", 3), mark={"value": 1, "text": evil[:14]}))
        self.assertNotIn("<img", h)
        self.assertNotIn("<i>", h)
        self.assertNotIn("<script", h.lower())
        self.assertNotIn("onerror=alert(1)>", h)
        self.assertIn("&lt;img", h)

    def test_chance_shows_only_from_twenty_and_a_column_only_when_one_does(self):
        self.assertIn("65%", html(days(*SNOW)))
        dry = html(days(day("a", 5, 1, 19), day("b", 6, 2, 0), day("c", 7, 3, 5)))
        self.assertNotIn("%</em>", dry)
        self.assertNotIn("days-wet", dry)
        self.assertIn("days-wet", html(days(*SNOW)))

    def test_the_mark_line_is_drawn_only_inside_the_range(self):
        inside = html(days(day("a", 40, 20), day("b", 45, 25), day("c", 50, 30), mark=FREEZE))
        self.assertEqual(inside.count('class="days-fz"'), 3)
        self.assertIn("days-kt", inside)
        for items in ([day("a", 80, 60), day("b", 85, 62), day("c", 90, 65)],     # all above
                      [day("a", 20, 5), day("b", 25, 8), day("c", 30, 10)]):      # all below
            h = html(days(*items, mark=FREEZE))
            with self.subTest(items[0]):
                self.assertNotIn("days-fz", h)
                self.assertNotIn("days-kt", h)
        above = html(days(day("a", 80, 60), day("b", 85, 62), day("c", 90, 65), mark=FREEZE))
        self.assertIn("days-a", above)
        self.assertNotIn("days-w", above)           # summer: every bar the accent
        below = html(days(day("a", 20, 5), day("b", 25, 8), day("c", 30, 10), mark=FREEZE))
        self.assertIn("days-w", below)
        self.assertNotIn("days-a", below)

    def test_a_bar_is_white_under_the_mark_and_accent_over_it(self):
        h = html(days(day("a", 50, 20), day("b", 45, 25), day("c", 50, 36), mark=FREEZE))
        self.assertEqual(h.count("days-w"), 2)       # the third day is all above 32
        self.assertEqual(h.count("days-a"), 3)

    def test_negative_temperatures_and_null_lows(self):
        h = html(days(day("a", -5, -20), day("b", 3, None), day("c", 10, -2), mark={"value": 0, "text": "0F"}))
        self.assertIn(">-20<", h)
        self.assertEqual(h.count("days-pin"), 1)
        self.assertIn("days-fz", h)
        nulls = html(days(*[day(d, 40 + i, None) for i, d in enumerate("abc")]))
        self.assertEqual(nulls.count("days-pin"), 3)
        same = html(days(*[day(d, 40, None) for d in "abc"]))     # no range at all
        self.assertEqual(same.count("days-pin"), 3)

    def test_three_and_seven_days(self):
        self.assertEqual(html(days(*WEEK[:3])).count('class="days-row"'), 3)
        self.assertEqual(html(days(*WEEK)).count('class="days-row"'), 7)

    def test_every_sky_has_a_glyph(self):
        for sky in cardmod.DAYS_SKY:
            self.assertIn(sky, site.SKY_GLYPHS)
            self.assertEqual(site._sky_svg(sky, 36).count("<svg"), 1)

    def test_sets_block_layouts(self):
        wide = html(ACCESSORIES)
        self.assertIn("sets-wide", wide)
        self.assertEqual(wide.count("<rect"), 10)
        tight = html(sets_block(("x" * 24, 8, "y" * 12), ("a", 1, "b")))
        self.assertNotIn("sets-wide", tight)
        self.assertIn("sets-it", tight)

    def test_the_stylesheet_names_every_class_the_markup_uses(self):
        css = (Path(channels.DEFAULT_THEME) / "theme.css").read_text()
        h = html(RIDE, LIFT_DONE, LIFT_NEXT, ACCESSORIES, days(*SNOW, mark=FREEZE))
        for cls in set(re.findall(r'class="([^"]+)"', h)) | set(re.findall(r'<(?:tspan|text) class="([^"]+)"', h)):
            for c in cls.split():
                with self.subTest(c):
                    self.assertIn(c, css)


def card_of(cid, *blocks, title="Screen", fyi=False):
    return fit.card(cid, (title, list(blocks)), fyi=fyi)


def wx(cid="wx", week=WEEK):
    c = card_of(cid, days(*week, mark=FREEZE), fyi=True)
    c["tile"]["detail"] = "High and night low"
    return c


def brief_entries(n, week=SNOW):
    return [("wx", "ok", wx("wx", week))] + [(f"f{i}", "ok", fit.fyi_card(i)) for i in range(1, n)]


class TestBrief(unittest.TestCase):
    def cards(self, entries):
        return {e[0]: cardmod.loads(json.dumps(e[2]), channel_id=e[0], max_screens=6,
                                    max_blocks_per_screen=200, max_chars_per_screen=50_000)
                for e in entries}

    def graphics(self, n, **kw):
        entries = brief_entries(n, **kw)
        cards = self.cards(entries)
        pages = site._brief_pages([{"id": e[0]} for e in entries], cards)
        return [site._brief_graphics(pg, cards) for pg in pages]

    def test_one_two_four_and_eight_items(self):
        self.assertEqual(self.graphics(1), [{"wx": "full"}])
        self.assertEqual(self.graphics(2), [{"wx": "full"}])
        self.assertEqual(self.graphics(4), [{"wx": "compact"}])
        self.assertEqual(self.graphics(8), [{}])           # does not fit: the plain item

    def test_only_a_one_screen_card_with_one_days_block_qualifies(self):
        two = fit.card("wx", ("A", [days(*WEEK)]), ("B", [fit.text(60)]), fyi=True)
        twice = card_of("wx", days(*WEEK), days(*SNOW), fyi=True)
        none = card_of("wx", fit.text(60), fyi=True)
        for c in (two, twice, none):
            cards = self.cards([("wx", "ok", c)])
            self.assertIsNone(site._days_of(cards["wx"]))
        self.assertIsNotNone(site._days_of(self.cards([("wx", "ok", wx())])["wx"]))

    def test_the_page_draws_the_graphic_under_its_item_and_links_the_item(self):
        entries = brief_entries(2)
        with tempfile.TemporaryDirectory() as t:
            out, files = fit.render(entries, t, answers=False)
        page = files["brief.html"]
        self.assertLess(page.index("brief-item"), page.index("brief-graphic"))
        self.assertLess(page.index("brief-graphic"), page.index('href="f1-1.html"'))
        self.assertIn('href="wx-1.html"', page)
        self.assertNotIn("brief-graphic", fit.render(brief_entries(8), tempfile.mkdtemp(), answers=False)[1]["brief.html"])


def pages_fixture():
    """Fictional pages in every shape: the three fitness-like ones, edges and In brief."""
    out = [
        ("ride", card_of("ride", RIDE, BIKE, LIFT_NEXT, ACCESSORIES, title="Tuesday")),
        ("lift", card_of("lift", LIFT_DONE, BIKE, LIFT_NEXT, ACCESSORIES, title="Day 1")),
        ("gap", card_of("gap", dict(BIKE, rows=[row("Dec", 100, 100, 94)], note="3 earlier rides"),
                        LIFT_NEXT, ACCESSORIES, title="Today")),
        ("ties", card_of("ties", dots(rows=[row("Two", 100, 100), row("Three", 100, 100, 100),
                                             row("Four", 100, 100, 100, 100), row("Mix", 100, 100, 130)],
                                      now={"row": 1, "value": 100, "text": "100"}, shape="square"),
                         dots(rows=[row("Two", 5, 5), row("Three", 5, 5, 5), row("Four", 5, 5, 5, 5)]))),
        ("one", card_of("one", dots(rows=[row("a", 100)]))),
        ("equal", card_of("equal", dots(rows=[row("a", 100, 100, 100), row("b", 100)],
                                        now={"row": 1, "value": 100, "text": "100 W"}))),
        ("setsonly", card_of("setsonly", dots(sets=[
            {"label": "Next", "value": 95, "count": 3, "text": "5 reps, then 3 more"}]), ACCESSORIES)),
        ("full6", card_of("full6", dots(rows=[row(f"R{i}", *[100 + (i * 7 + k * 5) % 40
                                                            for k in range(12)]) for i in range(6)],
                                        shape="square", note="Six periods"))),
        ("edge", card_of("edge", dots(rows=[row("a", 1e5, 2e5)], now={"row": 0, "value": 2e5, "text": "200k"}),
                         sets_block(("x" * 24, 8, "y" * 12), ("a", 1, "b")))),
        ("wk", card_of("wk", days(*WEEK, mark=FREEZE), fit.text(120))),
        ("snow", card_of("snow", days(*SNOW, mark=FREEZE))),
        ("cold", card_of("cold", days(day("Mon", 20, 5, sky="ice"), day("Tue", 25, 8, sky="fog"),
                                      day("Wed", 30, 10, sky="snow"), mark=FREEZE))),
        ("neg", card_of("neg", days(day("Mon", -5, -20, sky="snow"), day("Tue", 3, None),
                                    day("Wed", 10, -2, 90, "rain"), mark={"value": 0, "text": "0F"}))),
        ("nolow", card_of("nolow", days(*[day(d, 40 + i, None) for i, d in enumerate("abcdefg")]))),
    ]
    return [(cid, "ok", c) for cid, c in out]


@unittest.skipUnless(_chrome(), "no Chrome to render with")
class TestGraphicsFit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.sets = {"pages": pages_fixture(),
                    **{f"brief{n}": brief_entries(n) for n in (1, 2, 4, 8)}}
        cls.out = {}
        for k, entries in cls.sets.items():
            root = Path(cls.tmp.name) / k
            root.mkdir()
            cls.out[k] = fit.render(entries, root)

    def sessions(self, key):
        srv = browser.SiteServer(self.out[key][0])
        self.addCleanup(srv.close)
        for size in fit.SIZES:
            c = browser.Chrome(_chrome(), size)
            self.addCleanup(c.close)
            yield size, c, srv

    def test_the_fitness_pages_are_one_page_each(self):
        out = self.out["pages"][0]
        for name in ("ride", "lift", "gap"):
            self.assertTrue((out / f"{name}-1.html").exists())
            self.assertFalse((out / f"{name}-2.html").exists(), name)

    def test_no_page_scrolls_and_every_control_is_56px(self):
        seen = 0
        for key in self.out:
            for size, c, srv in self.sessions(key):
                for page in sorted(self.out[key][0].glob("*.html")):
                    c.goto(srv.url(page.name))
                    r = json.loads(c.eval(fit.READ_JS))
                    seen += 1
                    with self.subTest(set=key, page=page.name, size=size):
                        self.assertLessEqual(r["h"], size[1], "page scrolls")
                        self.assertLessEqual(r["w"], size[0], "page scrolls sideways")
                        self.assertEqual(r["small"], [], "tap target under 56px")
        self.assertGreater(seen, 40)

    def test_the_estimate_is_never_below_chrome_and_not_wasteful(self):
        entries = self.sets["pages"]
        pages = []
        for entry in entries:
            n = 0
            for s in fit.screens_of(entry):
                for pg in site.paginate(entry[0].title(), s, answers=True):
                    n += 1
                    pages.append((f"{entry[0]}-{n}.html", pg))
        for size, c, srv in self.sessions("pages"):
            for fname, pg in pages:
                c.goto(srv.url(fname))
                need = c.eval(fit.NEED_JS)
                est = site._page_px(pg.h1, pg.blocks, pg.closing, size[0], answers=True,
                                    stale=False, tight=pg.tight, cont=pg.cont)
                with self.subTest(page=fname, size=size):
                    self.assertGreaterEqual(est, need - 1, "estimate under Chrome")
                    self.assertLessEqual(est - need, 60, "estimate far over Chrome")

    def test_the_in_brief_estimate_is_never_below_chrome(self):
        for n in (1, 2, 4):
            entries = self.sets[f"brief{n}"]
            cards = TestBrief().cards(entries)
            items = [{"id": e[0]} for e in entries]
            forms = site._brief_graphics(items, cards)
            for size, c, srv in self.sessions(f"brief{n}"):
                c.goto(srv.url("brief.html"))
                need = c.eval(fit.NEED_JS)
                est = site.BRIEF_CHROME_PX + sum(
                    site._brief_item_px(cards[e["id"]].tile.detail, size[0], i == 0)
                    for i, e in enumerate(items)) + sum(
                    site._days_px(site._days_of(cards[i]), f) for i, f in forms.items())
                with self.subTest(items=n, size=size):
                    self.assertGreaterEqual(est, need - 1, "estimate under Chrome")
                    self.assertLessEqual(est - need, 60, "estimate far over Chrome")

    def test_one_item_takes_the_spare_height(self):
        for size, c, srv in self.sessions("brief1"):
            c.goto(srv.url("brief.html"))
            h = float(c.eval("document.querySelector('.b-days').getBoundingClientRect().height"))
            with self.subTest(size=size):
                self.assertGreater(h, site._days_px(site._days_of(
                    TestBrief().cards(self.sets["brief1"])["wx"]), "full") + 40)

    def test_equal_marks_stay_in_their_row_and_do_not_overlap_at_every_row_height(self):
        js = """JSON.stringify((height => {
          const bad = [], r = e => e.getBoundingClientRect();
          for (const row of document.querySelectorAll('.dots-row')) {
            row.style.cssText = 'flex:none!important;height:' + height + 'px!important;max-height:none!important';
          }
          for (const row of document.querySelectorAll('.dots-row')) {
            const rr = r(row), ms = [...row.querySelectorAll('.dots-m')].map(r);
            for (const m of ms) if (m.top < rr.top - 0.5 || m.bottom > rr.bottom + 0.5) bad.push(['out', m.top - rr.top, m.bottom - rr.bottom]);
            for (let i = 0; i < ms.length; i++) for (let j = i + 1; j < ms.length; j++)
              if (ms[i].left < ms[j].right - 0.01 && ms[j].left < ms[i].right - 0.01) bad.push(['overlap', i, j]);
          }
          return bad;
        })(%d))"""
        for size, c, srv in self.sessions("pages"):
            c.goto(srv.url("ties-1.html"))
            for height in (14, 18):
                with self.subTest(size=size, row=height):
                    self.assertEqual(json.loads(c.eval(js % height)), [])

    def test_the_mark_line_breaks_round_a_number_it_would_touch(self):
        near = html(days(day("a", 30, 10), day("b", 33, 20), day("c", 50, 40), mark=FREEZE))
        self.assertIn('y2="-15"', near)                 # the day ending at 33 breaks its line
        self.assertEqual(near.count('y2="-15"'), 1 + near.count('y1="15"') - 1)
        self.assertNotIn("gfx-mask", near)

    def test_text_boxes_do_not_overlap_each_other_or_the_marks(self):
        js = """JSON.stringify((() => {
          const r = e => e.getBoundingClientRect();
          const bad = [];
          for (const blk of document.querySelectorAll('.b-dots, .b-days')) {
            const texts = [...blk.querySelectorAll('text, tspan')].filter(t => t.tagName == 'text'
                && t.textContent.trim() && !t.classList.contains('dots-tl'))
              .map(t => [t.textContent.trim(), r(t)]);
            for (let i = 0; i < texts.length; i++) for (let j = i + 1; j < texts.length; j++) {
              const a = texts[i][1], b = texts[j][1];
              if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1)
                bad.push([texts[i][0], texts[j][0]]);
            }
            for (const m of blk.querySelectorAll('.dots-m')) for (const [t, a] of texts) {
              const b = r(m);
              if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1)
                bad.push([t, 'mark']);
            }
          }
          return bad;
        })())"""
        for size, c, srv in self.sessions("pages"):
            for name in ("ride", "lift", "gap", "wk", "snow", "neg", "equal"):
                c.goto(srv.url(f"{name}-1.html"))
                with self.subTest(page=name, size=size):
                    self.assertEqual(json.loads(c.eval(js)), [])


if __name__ == "__main__":
    unittest.main()

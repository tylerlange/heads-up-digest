"""panels and hills: pictures in a card, the schema, the markup, the layout rules and the page fit.

Schema tests pin the closed validation (a picture is the base64 of a PNG, checked byte by byte;
unknown keys, paths and urls refused; the whole card rejected on one violation). Render tests pin
the markup (the picture is a data: URI built from validated bytes, every string escaped, an alt
on every picture, no script) and the hill geometry worked out in Python. Browser tests (skipped
without Chrome) load fictional pages at 412 x 714 and 360 x 740: none scrolls, a picture never
covers the text beside it, the estimate is never below Chrome. Every picture is drawn by
sample.picture; every name and number is invented."""
import base64
import json
import re
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest.edition import card as cardmod
from curated_digest.edition import channels, model_writer, sample, site

try:
    import browser
    import test_edition_fit as fit
    from test_edition import _chrome
except ImportError:
    from tests import browser
    from tests import test_edition_fit as fit
    from tests.test_edition import _chrome

PIC = sample.picture()


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(width=40, height=40, pad=0):
    """A valid PNG of a flat colour; `pad` bytes of an ancillary chunk make it heavier."""
    raw = b"".join(b"\x00" + b"\x80\x80\x80" * width for _ in range(height))
    body = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + (chunk(b"tEXt", b"k\x00" + b"x" * pad) if pad else b"")
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return body


def b64(data):
    return base64.b64encode(data).decode("ascii")


def panel(**kw):
    return {"picture": PIC, "alt": "A walker", "ground": "sky", "figure": "45",
            "caption": "min, hard", "lines": ["Pine Ridge", "loop"], **kw}


def panels(*items):
    return {"type": "panels", "items": list(items) or [panel()]}


def pts(*pairs):
    return [{"date": d, "value": v} for d, v in pairs]


def hill(**kw):
    return {"label": "Pace", "figure": "20", "figure_text": "s to go", "goal": 165,
            "points": pts(("2025-07-31", 114), ("2025-09-10", 128), ("2025-12-21", 145)),
            "picture": PIC, "alt": "A walker looking out", **kw}


def hills(*items):
    return {"type": "hills", "items": list(items) or [hill()]}


def card_obj(*screens):
    return {"channel": "a", "generated_at": "2026-01-01T06:00:00Z", "tile": {"fact": "f"},
            "screens": [{"title": "T", "blocks": list(b)} for b in screens]}


def load(*blocks):
    return cardmod.loads(json.dumps(card_obj(blocks)), channel_id="a", max_screens=3)


def block(b):
    return load(b).screens[0].blocks[0]


def html(b):
    return site.render_block(block(b))


class TestPicture(unittest.TestCase):
    def reject(self, picture, **kw):
        with self.assertRaises(cardmod.CardError):
            load(panels(panel(picture=picture)))

    def test_a_png_is_accepted_at_the_edges(self):
        for w, h in ((16, 16), (1400, 16), (16, 1400), (60, 80)):
            with self.subTest((w, h)):
                p = block(panels(panel(picture=b64(png(w, h))))).items[0].picture
                self.assertEqual((p.width, p.height), (w, h))

    def test_sizes_outside_16_to_1400_are_rejected(self):
        for w, h in ((15, 40), (40, 15), (1401, 40), (40, 1401), (1, 1)):
            with self.subTest((w, h)):
                self.reject(b64(png(w, h)))

    def test_not_a_png_is_rejected(self):
        good = png()
        cases = {
            "not base64": "not base64!!",
            "whitespace": PIC[:20] + "\n" + PIC[20:],
            "url safe alphabet": PIC.replace("+", "-").replace("/", "_") + "-" if "+" in PIC else PIC + "*",
            "unpadded": b64(good).rstrip("="),
            "empty": "",
            "text": b64(b"hello world, this is not a png at all, not at all, not at all."),
            "jpeg": b64(b"\xff\xd8\xff\xe0" + b"\0" * 80),
            "truncated": b64(good[:-12]),
            "no iend": b64(good[:-1] + b"\x00"),
            "bad ihdr crc": b64(good[:29] + b"\0\0\0\0" + good[33:]),
            "svg": b64(b"<svg xmlns='http://www.w3.org/2000/svg'/>"),
            "a path": "/etc/passwd",
            "a url": "https://example.com/a.png",
            "a data uri": "data:image/png;base64," + PIC,
            "a number": 12,
            "null": None,
            "a list": [PIC],
        }
        for why, value in cases.items():
            with self.subTest(why):
                self.reject(value)

    def test_the_chunks_are_walked_to_iend(self):
        head = png()[:33]
        iend = chunk(b"IEND", b"")
        raw = b"".join(b"\x00" + b"\x80\x80\x80" * 40 for _ in range(40))
        idat = chunk(b"IDAT", zlib.compress(raw))
        block(panels(panel(picture=b64(head + idat + iend))))
        block(panels(panel(picture=b64(head + chunk(b"tEXt", b"k\0v") + idat + iend))))
        cases = {
            "no IDAT": head + iend,
            "garbage between chunks": head + b"garbage!" + idat + iend,
            "garbage before IEND": head + idat + b"\x01\x02\x03" + iend,
            "data after IEND": head + idat + iend + b"\x00",
            "a second PNG after IEND": head + idat + iend + png(),
            "a damaged chunk": head + idat[:-1] + b"\x00" + iend,
            "a chunk longer than the file": head + struct.pack(">I", 10**6) + b"IDAT" + b"x" * 20 + iend,
            "no IEND": head + idat,
        }
        for why, data in cases.items():
            with self.subTest(why):
                self.reject(b64(data))

    def test_one_picture_over_200_kb_is_rejected_and_just_under_is_accepted(self):
        under = png(pad=190 * 1024)
        self.assertLessEqual(len(under), 200 * 1024)
        block(panels(panel(picture=b64(under))))
        self.reject(b64(png(pad=200 * 1024 + 1)))

    def test_the_card_total_is_capped_at_1_mb(self):
        heavy = b64(png(pad=190 * 1024))
        screens = [[panels(panel(picture=heavy), panel(picture=heavy))] for _ in range(2)]
        cardmod.loads(json.dumps(card_obj(*screens)), channel_id="a", max_screens=6)   # 760 KB
        screens = [[panels(panel(picture=heavy), panel(picture=heavy))] for _ in range(3)]
        with self.assertRaises(cardmod.CardError) as cm:
            cardmod.loads(json.dumps(card_obj(*screens)), channel_id="a", max_screens=6)   # 1140 KB
        self.assertIn("pictures total", str(cm.exception))

    def test_a_writer_may_send_a_card_of_that_size(self):
        self.assertGreater(channels.MAX_CARD_BYTES, 256_000 + cardmod.PICTURES_B64_MAX)

    def test_alt_is_required_plain_text_and_short(self):
        for why, alt in (("empty", ""), ("blank", "  "), ("control", "a\x00b"), ("long", "x" * 141),
                         ("number", 4), ("null", None)):
            with self.subTest(why):
                with self.assertRaises(cardmod.CardError):
                    load(panels(panel(alt=alt)))
        item = panel()
        del item["alt"]
        with self.assertRaises(cardmod.CardError):
            load(panels(item))
        load(panels(panel(alt="x" * 140)))


class TestPolicy(unittest.TestCase):
    def test_the_page_policy_allows_data_images(self):
        """The pictures are data: URIs; the meta policy must not forbid images (no default-src,
        no img-src), or a data: source must be listed."""
        directives = {d.split()[0]: d.split()[1:] for d in site.CSP.split(";") if d.strip()}
        self.assertNotIn("default-src", directives)
        self.assertTrue("img-src" not in directives or "data:" in directives["img-src"])
        files = fit.render([("strip", "ok", fit.card("strip", ("T", [panels()])))],
                           tempfile.mkdtemp(), answers=False)[1]
        self.assertIn(f'content="{site.CSP}"', files["strip-1.html"])
        self.assertIn("data:image/png;base64,", files["strip-1.html"])


class TestPanelsSchema(unittest.TestCase):
    def test_a_valid_strip_round_trips(self):
        c = load(panels(panel(), panel(ground="sand", figure=None, caption=None, lines=[])))
        self.assertEqual(c, cardmod.loads(cardmod.to_json(c), channel_id="a", max_screens=3))
        wire = json.loads(cardmod.to_json(c))["screens"][0]["blocks"][0]["items"][0]
        self.assertEqual((wire["picture"], wire["alt"]), (PIC, "A walker"))   # the wire form, not a dict

    def test_limits_are_accepted(self):
        load(panels(panel(figure="12345", caption="x" * 20, lines=["y" * 24] * 3), panel()))
        load(panels(panel(figure=None, caption=None, lines=[])))

    def test_rejections(self):
        bad = {
            "no items": {"type": "panels", "items": []},
            "three panels": panels(panel(), panel(), panel()),
            "bad ground": panels(panel(ground="night")),
            "no ground": panels({k: v for k, v in panel().items() if k != "ground"}),
            "no picture": panels({k: v for k, v in panel().items() if k != "picture"}),
            "long figure": panels(panel(figure="123456")),
            "empty figure": panels(panel(figure="")),
            "long caption": panels(panel(caption="x" * 21)),
            "four lines": panels(panel(lines=list("abcd"))),
            "long line": panels(panel(lines=["x" * 25])),
            "empty line": panels(panel(lines=[""])),
            "lines not a list": panels(panel(lines="abc")),
            "control character": panels(panel(caption="a\x07b")),
            "newline in a line": panels(panel(lines=["a\nb"])),
            "a url key": panels(panel(url="https://example.com/a.png")),
            "a path key": panels(panel(path="/tmp/a.png")),
            "src key": panels(panel(src="a.png")),
            "block key": {"type": "panels", "items": [panel()], "title": "t"},
        }
        for why, b in bad.items():
            with self.subTest(why):
                with self.assertRaises(cardmod.CardError):
                    load(b)


class TestHillsSchema(unittest.TestCase):
    def test_a_valid_hills_block_round_trips(self):
        bare = {"label": "Reach", "goal": 5, "points": pts(("2025-01-01", 1), ("2025-02-01", 2))}
        c = load(hills(hill(), bare))
        self.assertEqual(c, cardmod.loads(cardmod.to_json(c), channel_id="a", max_screens=3))

    def test_limits_are_accepted(self):
        forty = pts(*[(f"2025-{1 + i // 28:02d}-{1 + i % 28:02d}", i) for i in range(40)])
        load(hills(hill(label="x" * 12, figure="12345", figure_text="x" * 8, points=forty,
                        goal=-3.5), hill(), hill()))

    def test_rejections(self):
        two = pts(("2025-01-01", 1), ("2025-02-01", 2))
        no = lambda k: {a: b for a, b in hill().items() if a != k}   # noqa: E731
        bad = {
            "no rows": {"type": "hills", "items": []},
            "four rows": hills(hill(), hill(), hill(), hill()),
            "one point": hill(points=two[:1]),
            "41 points": hill(points=pts(*[("2025-01-01", i) for i in range(41)])),
            "dates descending": hill(points=pts(("2025-02-01", 1), ("2025-01-01", 2))),
            "last not after first": hill(points=pts(("2025-02-01", 1), ("2025-02-01", 2))),
            "bad date": hill(points=pts(("2025-01-01", 1), ("1 Feb 2025", 2))),
            "string value": hill(points=pts(("2025-01-01", 1), ("2025-02-01", "2"))),
            "bool value": hill(points=pts(("2025-01-01", 1), ("2025-02-01", True))),
            "inf value": hill(points=pts(("2025-01-01", 1), ("2025-02-01", 1e999))),
            "no goal": no("goal"),
            "goal a string": hill(goal="165"),
            "goal nan": hill(goal=float("nan")),
            "no label": no("label"),
            "long label": hill(label="x" * 13),
            "long figure": hill(figure="123456"),
            "long figure text": hill(figure_text="x" * 9),
            "figure text without figure": {k: v for k, v in hill().items() if k != "figure"},
            "picture without alt": no("alt"),
            "alt without picture": no("picture"),
            "alt too long": hill(alt="x" * 141),
            "picture not a png": hill(picture="aGVsbG8="),
            "a url key": hill(url="https://example.com/a.png"),
            "unknown point key": hill(points=[dict(two[0], x=1), two[1]]),
        }
        for why, h in bad.items():
            with self.subTest(why):
                with self.assertRaises(cardmod.CardError):
                    load(hills(h) if "type" not in h else h)


class TestNotFromAModel(unittest.TestCase):
    def reply(self, b):
        return json.dumps({"tile": {"fact": "f"}, "screens": [{"title": "T", "blocks": [b]}]})

    def test_both_blocks_are_deterministic_writer_only(self):
        self.assertIn("panels", cardmod.NOT_MODEL_BLOCKS)
        self.assertIn("hills", cardmod.NOT_MODEL_BLOCKS)
        for kind, b in (("panels", panels()), ("hills", hills())):
            with self.subTest(kind):
                with self.assertRaises(cardmod.CardError) as cm:
                    model_writer.check_reply(self.reply(b), {}, channel_id="a", max_screens=3,
                                             label=None, limits={})
                self.assertIn(f"{kind} blocks are not allowed", str(cm.exception))

    def test_the_prompt_tells_the_model_not_to(self):
        self.assertIn("panels or hills", Path(model_writer.__file__).read_text())


class TestPanelsMarkup(unittest.TestCase):
    def test_the_picture_is_a_data_uri_with_its_alt_and_nothing_is_fetched(self):
        h = html(panels(panel(), panel(ground="sand", alt="Resting")))
        self.assertIn(f'src="data:image/png;base64,{PIC}"', h)
        self.assertIn('alt="A walker"', h)
        self.assertIn('alt="Resting"', h)
        self.assertIn('role="group"', h)
        self.assertIn("pn-sky", h)
        self.assertIn("pn-sand", h)
        self.assertNotIn("<script", h)
        self.assertNotIn("http", h)

    def test_the_text_is_real_text_and_escaped(self):
        h = html(panels(panel(alt='"><script>alert(1)</script>', figure="<b>", caption="a&b",
                              lines=["<i>x</i>", "'q'"])))
        self.assertNotIn("<script", h)
        self.assertNotIn("<b>", h)
        self.assertNotIn("<i>", h)
        self.assertIn("&quot;&gt;&lt;script&gt;", h)
        self.assertIn("&lt;b&gt;", h)
        self.assertIn("a&amp;b", h)
        self.assertIn("&lt;i&gt;x&lt;/i&gt;", h)
        self.assertEqual(h.count("<img"), 1)

    def test_the_figure_class_follows_its_width(self):
        wide = site._fig_steps("1111")
        self.assertGreater(site._fig_steps("12345"), site._fig_steps("12"))
        self.assertGreater(site._fig_steps("WWWWW"), site._fig_steps("11111"))
        self.assertIn(f"pn-e{wide}", html(panels(panel(figure="1111"))))
        self.assertLessEqual(site._fig_steps("WWWWW"), site.PANEL_EM_STEPS)

    def test_the_figure_shrinks_on_a_narrow_phone_and_for_more_characters(self):
        self.assertEqual(site._panel_fig_px("45", 412), 82)
        self.assertLess(site._panel_fig_px("456", 360), 82)
        self.assertLess(site._panel_fig_px("12:30", 412), site._panel_fig_px("45", 412))
        self.assertGreaterEqual(site._panel_fig_px("WWWWW", 360), site.PANEL_FIG_MIN_PX)

    def test_every_figure_class_has_a_css_rule(self):
        css = (Path(channels.DEFAULT_THEME) / "theme.css").read_text()
        for n in range(1, site.PANEL_EM_STEPS + 1):
            m = re.search(rf"\.pn-e{n} \{{ --em: ([0-9.]+); \}}", css)
            self.assertTrue(m, n)
            self.assertEqual(float(m.group(1)), n / 4)


class TestHillGeometry(unittest.TestCase):
    def geom(self, **kw):
        return site._hill_geom(block(hills(hill(**kw))).items[0])

    def test_time_runs_left_to_right_and_ends_at_62_percent(self):
        g = self.geom()
        self.assertEqual(g.xs[0], 0)
        self.assertAlmostEqual(g.xs[-1], 62.0)
        self.assertEqual(list(g.xs), sorted(g.xs))
        # 2025-07-31 to 2025-12-21 is 143 days; 2025-09-10 is 41 days in
        self.assertAlmostEqual(g.xs[1], 62.0 * 41 / 143)

    def test_the_value_goes_up(self):
        bare = {k: v for k, v in hill().items() if k not in ("picture", "alt")}
        g = site._hill_geom(block(hills(bare)).items[0])
        self.assertGreater(g.ys[0], g.ys[1])      # a bigger y is lower on the page
        self.assertGreater(g.ys[1], g.ys[2])
        self.assertTrue(all(0 <= y <= 100 for y in g.ys))
        self.assertFalse(g.reached)
        self.assertLess(g.goal_y, g.ys[-1])       # the flag is above the last point
        self.assertAlmostEqual(g.goal_y, 0)       # the goal is the top of the scale

    def test_the_lowest_value_keeps_room_for_the_first_label(self):
        g = self.geom()
        self.assertLess(max(g.ys), 80)

    def test_a_series_that_starts_high_and_falls_stays_inside_the_plot(self):
        g = self.geom(points=pts(("2025-09-22", 180), ("2025-10-30", 180), ("2025-12-18", 145)),
                      goal=180)
        self.assertLess(g.ys[0], g.ys[-1])
        self.assertTrue(all(0 <= y <= 100 for y in g.ys))
        self.assertFalse(g.reached)

    def test_a_flat_series_is_finite_and_inside_the_plot(self):
        g = self.geom(points=pts(("2025-01-01", 100), ("2025-02-01", 100)), goal=100)
        self.assertTrue(g.reached)
        self.assertTrue(all(0 <= y <= 100 for y in g.ys))
        g = self.geom(points=pts(("2025-01-01", 0), ("2025-02-01", 0)), goal=10)
        self.assertTrue(all(0 <= y <= 100 for y in g.ys + (g.goal_y,)))

    def test_a_last_value_at_or_above_the_goal_draws_no_dashed_line_and_the_flag_at_the_point(self):
        for goal in (145, 100):
            with self.subTest(goal):
                g = self.geom(goal=goal)
                self.assertTrue(g.reached)
                self.assertEqual(g.goal_y, g.ys[-1])
                h = html(hills(hill(goal=goal)))
                self.assertNotIn("hl-dash", h)
        self.assertIn("hl-dash", html(hills(hill())))

    def test_a_peak_above_the_goal_keeps_the_goal_inside(self):
        g = self.geom(points=pts(("2025-01-01", 100), ("2025-02-01", 200), ("2025-03-01", 120)),
                      goal=150)
        self.assertFalse(g.reached)
        self.assertTrue(0 <= g.goal_y <= 100)
        self.assertLess(g.ys[1], g.goal_y)

    def test_negative_and_huge_values_stay_finite(self):
        for pairs, goal in (((("2025-01-01", -50), ("2025-02-01", -20)), -5),
                            ((("2025-01-01", 1e11), ("2025-02-01", 9e11)), 1e12)):
            g = self.geom(points=pts(*pairs), goal=goal)
            self.assertTrue(all(0 <= y <= 100 for y in g.ys + (g.goal_y,)))

    def test_the_picture_never_gets_taller_than_the_room_or_100px(self):
        h = block(hills(hill())).items[0]
        g = site._hill_geom(h)
        w, ht = site._hill_pic_size(h, g, 90)
        self.assertLessEqual(ht, 100)
        self.assertLessEqual(w, 90.01)
        self.assertGreaterEqual(ht, site.HILL_PIC_MIN_H)


class TestHillsMarkup(unittest.TestCase):
    def test_the_row_states_its_values_and_the_alt_in_the_label(self):
        h = html(hills(hill()))
        self.assertIn('role="img"', h)
        label = h.split('aria-label="')[1].split('"')[0]
        for s in ("Pace: 20 s to go", "114 on Jul 31", "145 on Dec 21", "goal 165", "A walker looking out"):
            self.assertIn(s, label)
        self.assertIn(f'href="data:image/png;base64,{PIC}"', h)
        self.assertNotIn("<script", h)

    def test_first_and_last_value_and_date_are_printed_and_the_goal_on_the_flag(self):
        h = html(hills(hill()))
        for s in (">114<", ">145<", ">Jul 31<", ">Dec 21<", ">165<"):
            self.assertIn(s, h)

    def test_a_row_without_a_picture_has_no_image(self):
        h = html(hills({k: v for k, v in hill().items() if k not in ("picture", "alt")}))
        self.assertNotIn("<image", h)

    def test_the_year_shows_only_when_the_dates_differ_in_year(self):
        h = html(hills(hill(points=pts(("2024-12-01", 1), ("2025-02-01", 2)), goal=3)))
        self.assertIn(">Dec 1 2024<", h)
        self.assertIn(">Feb 1 2025<", h)

    def test_text_is_escaped(self):
        h = html(hills(hill(label="<b>x</b>", figure="<i>", figure_text="&amp;", alt='"><svg onload=1>')))
        self.assertNotIn("<b>", h)
        self.assertNotIn("<svg onload", h)
        self.assertNotIn("<i>", h)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", h)
        self.assertIn("&amp;amp;", h)

    def test_the_large_goal_is_set_smaller_on_the_flag(self):
        self.assertIn('font-size="16"', html(hills(hill(goal=165))))
        self.assertIn('font-size="12"', html(hills(hill(goal=123456.5, points=pts(
            ("2025-01-01", 1), ("2025-02-01", 2))))))

    def test_text_is_at_least_12px_in_the_theme(self):
        css = (Path(channels.DEFAULT_THEME) / "theme.css").read_text()
        start = css.index("/* Panels and hills")
        end = css.index("/* In brief: an item's days block")
        sizes = [int(float(m)) for m in re.findall(r"font-size: (\d+(?:\.\d+)?)px", css[start:end])]
        self.assertTrue(sizes and min(sizes) >= 12, sizes)
        for s in ("animation", "transition", "gradient"):
            self.assertNotIn(s, css[start:end])


def screen(title, *blocks):
    return cardmod.Screen(title, tuple(block(b) for b in blocks))


STRIP_TEXT = {"type": "text", "text": "Yesterday: 20 min, 119 W"}


class TestFit(unittest.TestCase):
    def test_the_h1_two_panels_a_line_of_text_and_the_nav_are_one_page(self):
        s = screen("Legs first. Then press.", panels(panel(), panel(ground="sand")), STRIP_TEXT)
        self.assertTrue(site.page_fits("Fitness", s))
        self.assertEqual(len(site.paginate("Fitness", s)), 1)

    def test_one_panel_and_text_fit_and_so_do_wide_figures_and_three_lines(self):
        self.assertTrue(site.page_fits("Fitness", screen("T", panels(), STRIP_TEXT)))
        full = panel(figure="WWWWW", caption="x" * 20, lines=["Charlotte Weidenbach"] * 3)
        self.assertTrue(site.page_fits("Fitness", screen("T", panels(full), STRIP_TEXT)))

    def test_three_rows_the_h1_and_the_nav_fit_both_phones(self):
        s = screen("Three hills left. Good.", hills(hill(), hill(), hill()))
        for vw, vh in site.FIT_VIEWPORTS:
            with self.subTest(vw):
                tight = site._fit_tier("T", list(s.blocks), True, answers=False, stale=False)
                self.assertIsNotNone(tight)
                self.assertLessEqual(site._page_px("T", list(s.blocks), True, vw, answers=False,
                                                   stale=False, tight=bool(tight)), vh)
        self.assertEqual(len(site.paginate("Fitness", s)), 1)

    def test_more_than_fits_is_split_not_squeezed(self):
        s = screen("T", panels(panel(), panel()), panels(panel(), panel()))
        self.assertFalse(site.page_fits("Fitness", s))
        self.assertEqual(len(site.paginate("Fitness", s)), 2)

    def test_the_estimate_knows_the_height(self):
        b2 = block(panels(panel(), panel()))
        b1 = block(panels(panel()))
        self.assertAlmostEqual(site._panels_px(b2, 412), 2 * site.PANEL_MIN_PX + site.PANEL_GAP_PX)
        self.assertEqual(site._panels_px(b1, 412), site.PANEL_MIN_PX)
        self.assertLess(site._panels_px(b2, 412, True), site._panels_px(b2, 412))
        self.assertEqual(site._hills_px(block(hills(hill())), False), 216)
        self.assertEqual(site._hills_px(block(hills(hill(), hill(), hill())), True), 3 * 158 + 2 * 4)

    def test_a_panel_taller_than_its_cap_says_so(self):
        tall = panel(figure="WWWWW", caption="x" * 20, lines=["w" * 24] * 3)
        self.assertTrue(site._panel_grows(block(panels(tall)).items[0]))
        self.assertIn("pn-grow", html(panels(tall)))
        self.assertNotIn("pn-grow", html(panels(panel())))


class TestCssMatchesTheEstimate(unittest.TestCase):
    def test_the_numbers_the_estimate_uses_are_in_the_theme(self):
        css = (Path(channels.DEFAULT_THEME) / "theme.css").read_text()
        self.assertIn(f"--pn-min: {site.PANEL_MIN_PX}px", css)
        self.assertIn(f"--pn-min: {site.PANEL_MIN_TIGHT_PX}px", css)
        self.assertIn(f"max-height: {site.PANEL_MAX_PX}px", css)
        self.assertIn(f"max-height: {site.PANEL_MAX_ONE_PX}px", css)
        for tight, rows in site.HILL_ROW_PX.items():
            for n, px in rows.items():
                rule = f".fit-tight .hl-n{n} {{ --hl-h: {px}px; }}" if tight else f".hl-n{n} {{ --hl-h: {px}px; }}"
                if tight and px == site.HILL_ROW_PX[False][n]:
                    continue
                self.assertIn(rule, css)
        self.assertIn(f"top: {site.HILL_TOP_PX}px; bottom: {site.HILL_DATES_PX}px", css)


def pages():
    """Fictional pages: the strip with one and two panels, three hills, one, and the edges."""
    big = panel(figure="12:30", caption="x" * 20, lines=["Charlotte Weidenbach", "Pine Ridge", "z" * 24])
    flat = hill(label="Flat", points=pts(("2025-09-01", 100), ("2025-12-01", 100)), goal=100)
    past = hill(label="Past", points=pts(("2025-09-01", 80), ("2025-12-01", 100)), goal=95)
    low = hill(label="Low", points=pts(("2025-09-22", 180), ("2025-10-30", 180), ("2025-12-18", 145)),
               goal=180, picture=sample.picture(80, 60))
    wide = hill(label="Longlabel12", figure="1,234", figure_text="kg to go", goal=1500,
                points=pts(("2024-09-01", 900), ("2025-12-01", 1000)), picture=sample.picture(90, 40))
    return [
        ("strip2", "ok", fit.card("strip2", ("Legs first. Then press.",
                                              [panels(panel(), panel(ground="sand")), STRIP_TEXT]))),
        ("strip1", "ok", fit.card("strip1", ("Legs first.", [panels(panel()), STRIP_TEXT]))),
        ("bigtext", "ok", fit.card("bigtext", ("Crowded", [panels(big), STRIP_TEXT]))),
        ("hills3", "ok", fit.card("hills3", ("Three hills left. Good.", [hills(hill(), low, wide)]))),
        ("hills2", "ok", fit.card("hills2", ("Two", [hills(flat, past)]))),
        ("hills1", "ok", fit.card("hills1", ("One", [hills(hill())]))),
        ("edge", "ok", fit.card("edge", ("Edges", [hills(flat, past, wide)]))),
    ]


GEOM_JS = """JSON.stringify((() => {
  const box = e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
  const hit = (a, b) => a[0] < b[2] - 0.5 && b[0] < a[2] - 0.5 && a[1] < b[3] - 0.5 && b[1] < a[3] - 0.5;
  const ink = b => [b[0], b[1] + 4, b[2], b[3] - 4];   // a text box is its line box: the glyphs are inside it
  const bad = [];
  const panels = [...document.querySelectorAll('.pn')].map(p => {
    const img = box(p.querySelector('.pn-img')), p0 = box(p), t = p.querySelector('.pn-txt');
    for (const e of t.querySelectorAll('p, span')) if (hit(img, box(e))) bad.push(['panel text under picture', e.className]);
    for (const e of t.querySelectorAll('p')) if (box(e)[2] > p0[2] + 0.5 || box(e)[0] < p0[0]) bad.push(['panel text outside', e.className]);
    if (img[2] > p0[0] + (p0[2] - p0[0]) * 0.62 + 4) bad.push(['picture past 62%']);
    if (box(t)[3] > p0[3] + 0.5) bad.push(['text taller than panel']);
    return p0[3] - p0[1];
  });
  const rows = [...document.querySelectorAll('.hl')].map(r => {
    const t = box(r.querySelector('.hl-t')), im = r.querySelector('image');
    const flag = box(r.querySelector('.hl-flag')), plot = box(r.querySelector('.hl-plot'));
    if (im) {
      const i = box(im);
      if (hit(i, t)) bad.push(['picture over the figure', r.getAttribute('aria-label')]);
      if (hit(i, flag)) bad.push(['picture over the flag', r.getAttribute('aria-label')]);
      for (const v of r.querySelectorAll('.hl-v, .hl-d, .hl-ft-t')) if (hit(i, ink(box(v)))) bad.push(['picture over a label', v.textContent]);
      if (i[1] < box(r)[1] - 0.5) bad.push(['picture above its row']);
    }
    for (const v of r.querySelectorAll('.hl-v, .hl-d')) {
      const b = box(v); if (b[0] < plot[0] - 3 || b[2] > plot[2] + 3) bad.push(['label outside', v.textContent]);
    }
    if (hit(t, flag)) bad.push(['flag over the figure']);
    return box(r)[3] - box(r)[1];
  });
  const d = document.documentElement;
  return {h: d.scrollHeight, w: d.scrollWidth, panels, rows, bad};
})())"""


@unittest.skipUnless(_chrome(), "no Chrome to render with")
class TestInChrome(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.entries = pages()
        cls.out, cls.files = fit.render(cls.entries, cls.tmp.name, answers=False)

    def sessions(self):
        srv = browser.SiteServer(self.out)
        self.addCleanup(srv.close)
        for size in fit.SIZES + ((390, 844),):
            c = browser.Chrome(_chrome(), size)
            self.addCleanup(c.close)
            yield size, c, srv

    def test_every_page_is_one_page_and_nothing_overlaps(self):
        for size, c, srv in self.sessions():
            for cid, _, _ in self.entries:
                with self.subTest(page=cid, size=size):
                    self.assertTrue((self.out / f"{cid}-1.html").exists())
                    c.goto(srv.url(f"{cid}-1.html"))
                    r = json.loads(c.eval(GEOM_JS))
                    self.assertLessEqual(r["h"], size[1], "page scrolls")
                    self.assertLessEqual(r["w"], size[0], "page scrolls sideways")
                    self.assertEqual(r["bad"], [])

    def test_panels_share_the_height_and_a_lone_panel_is_not_stretched(self):
        for size, c, srv in self.sessions():
            c.goto(srv.url("strip2-1.html"))
            pair = json.loads(c.eval(GEOM_JS))["panels"]
            c.goto(srv.url("strip1-1.html"))
            one = json.loads(c.eval(GEOM_JS))["panels"]
            with self.subTest(size=size):
                self.assertEqual(len(pair), 2)
                self.assertAlmostEqual(pair[0], pair[1], delta=1)
                self.assertGreaterEqual(pair[0], site.PANEL_MIN_TIGHT_PX)
                self.assertLessEqual(pair[0], site.PANEL_MAX_PX + 0.5)
                self.assertGreaterEqual(one[0], pair[0] - 1)
                self.assertLessEqual(one[0], site.PANEL_MAX_ONE_PX + 0.5)

    def test_the_estimate_is_never_below_chrome_and_not_wasteful(self):
        for size, c, srv in self.sessions():
            if size == (390, 844):
                continue
            for entry in self.entries:
                s = fit.screens_of(entry)[0]
                pg = site.paginate(entry[0].title(), s, answers=False)[0]
                c.goto(srv.url(f"{entry[0]}-1.html"))
                need = c.eval(fit.NEED_JS)
                est = site._page_px(pg.h1, pg.blocks, pg.closing, size[0], answers=False,
                                    stale=False, tight=pg.tight, cont=pg.cont)
                with self.subTest(page=entry[0], size=size):
                    self.assertGreaterEqual(est, need - 1, "estimate under Chrome")
                    self.assertLessEqual(est - need, 60, "estimate far over Chrome")


if __name__ == "__main__":
    unittest.main()

"""dots, sets and days: the card schema, the markup, the layout rules and the page fit.

Schema tests pin the closed validation of the contract (every bound, unknown keys refused,
stored form round-trips). Render tests pin the markup (real text, aria-label with the values,
no script, all text escaped) and the rules worked out in Python (axis, ticks, spreads, where a
note stands, which In brief items draw their days). Browser tests (skipped without Chrome) load
fictional pages at 412 x 714 and 360 x 740: none scrolls, the estimate is never below Chrome."""
import json
import random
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
        two = pts(("2026-10-01", 1), ("2026-10-02", 2))
        one_set = {"label": "", "value": 1, "count": 1, "text": "t"}
        bad = {
            "no points": dots(points=[]),
            "one point": dots(points=two[:1]),
            "73 points": dots(points=pts(*[("2026-10-01", i) for i in range(73)])),
            "old rows": {"type": "dots", "title": "t", "unit": "W",
                         "rows": [{"label": "a", "values": [1, 2]}]},
            "rows and points": dots(points=two, rows=[]),
            "negative value": dots(points=pts(("2026-10-01", 1), ("2026-10-02", -1))),
            "bool value": dots(points=pts(("2026-10-01", 1), ("2026-10-02", True))),
            "string value": dots(points=pts(("2026-10-01", 1), ("2026-10-02", "2"))),
            "missing value": dots(points=[{"date": "2026-10-01"}, two[1]]),
            "missing date": dots(points=[{"value": 1}, two[1]]),
            "point unknown key": dots(points=[dict(two[0], x=1), two[1]]),
            "date not iso": dots(points=pts(("2026-10-01", 1), ("10/02/2026", 2))),
            "date short": dots(points=pts(("2026-10-01", 1), ("2026-1-2", 2))),
            "date compact": dots(points=pts(("2026-10-01", 1), ("20261002", 2))),
            "date with time": dots(points=pts(("2026-10-01", 1), ("2026-10-02T06:00", 2))),
            "date not real": dots(points=pts(("2026-10-01", 1), ("2026-02-30", 2))),
            "date a number": dots(points=pts(("2026-10-01", 1), (20261002, 2))),
            "dates descending": dots(points=pts(("2026-10-02", 1), ("2026-10-01", 2))),
            "end before last": dots(points=two, end="2026-10-01"),
            "end not a date": dots(points=two, end="soon"),
            "long title": dots("x" * 45, points=two),
            "empty title": dots("", points=two),
            "long unit": dots(unit="xxxxx", points=two),
            "empty unit": dots(unit="", points=two),
            "long sub": dots(points=two, sub="x" * 61),
            "long note": dots(points=two, note="x" * 61),
            "note newline": dots(points=two, note="a\nb"),
            "bad shape": dots(points=two, shape="star"),
            "unknown key": dots(points=two, colour="red"),
            "now old shape": dots(points=two, now={"row": 0, "value": 2, "text": "t"}),
            "now long text": dots(points=two, now={"text": "x" * 11}),
            "now empty text": dots(points=two, now={"text": ""}),
            "now not an object": dots(points=two, now="t"),
            "now with sets": dots(points=two, now={"text": "t"}, sets=[one_set]),
            "five sets": dots(points=two, sets=[one_set] * 5),
            "set count 0": dots(points=two, sets=[dict(one_set, count=0)]),
            "set count 9": dots(points=two, sets=[dict(one_set, count=9)]),
            "set long text": dots(points=two, sets=[dict(one_set, text="x" * 29)]),
            "set long label": dots(points=two, sets=[dict(one_set, label="x" * 7)]),
            "set done not bool": dots(points=two, sets=[dict(one_set, done=1)]),
            "set unknown key": dots(points=two, sets=[dict(one_set, x=1)]),
        }
        for why, b in bad.items():
            with self.subTest(why):
                with self.assertRaises(cardmod.CardError):
                    load(b)

    def test_dots_limits_are_accepted(self):
        days72 = [(f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}", i) for i in range(72)]
        load(dots("x" * 44, "xxxx", pts(*days72), sub="x" * 60, note="x" * 60, shape="square",
                  end="2026-12-31", now={"text": "x" * 10}))
        load(dots(points=pts(("2026-10-01", 0), ("2026-10-01", 0)), end="2026-10-01"))   # one date
        one_set = {"label": "x" * 6, "value": 5, "count": 8, "text": "x" * 28, "done": True}
        load(dots(points=pts(("2026-10-01", 1), ("2026-10-02", 2)), sets=[one_set] * 4))

    def test_the_stored_form_keeps_points_and_end(self):
        c = load(RIDE, BIKE)
        back = cardmod.loads(cardmod.to_json(c), channel_id="a", max_screens=3)
        self.assertEqual(back.screens[0].blocks[1].end, "2026-10-21")
        self.assertEqual(len(back.screens[0].blocks[0].points), 9)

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


def series(*values, start="2026-10-01", every=3, **kw):
    """A dots block of `values`, one every `every` days from `start`."""
    from datetime import date, timedelta
    d0 = date.fromisoformat(start)
    return dots(points=pts(*[((d0 + timedelta(days=every * i)).isoformat(), v)
                             for i, v in enumerate(values)]), **kw)


SET = {"label": "", "value": 5, "count": 1, "text": "t"}


class TestDotsLayout(unittest.TestCase):
    def test_time_runs_left_to_right_and_the_value_goes_up(self):
        for name, b in (("ride", RIDE), ("bike", BIKE), ("lift", LIFT_DONE), ("next", LIFT_NEXT)):
            blk = block(b)
            lay = site._dots_layout(blk)
            pts_ = blk.points
            with self.subTest(name):
                for i in range(len(pts_)):
                    for j in range(i + 1, len(pts_)):
                        self.assertLessEqual(lay.xpct[i], lay.xpct[j])          # later: right (or level)
                        if pts_[j].date > pts_[i].date:
                            self.assertLess(lay.xpct[i], lay.xpct[j])
                        if pts_[i].value > pts_[j].value:                       # larger: higher up
                            self.assertLess(lay.ypct[i], lay.ypct[j])
                        elif pts_[i].value < pts_[j].value:
                            self.assertGreater(lay.ypct[i], lay.ypct[j])

    def test_x_is_proportional_to_the_date_and_end_sets_the_right_edge(self):
        lay = site._dots_layout(block(series(1, 2, 3, every=10)))
        self.assertEqual([round(x, 6) for x in lay.xpct], [0, 50, 100])
        late = site._dots_layout(block(series(1, 2, 3, every=10, end="2026-11-10")))
        self.assertEqual([round(x, 6) for x in late.xpct], [0, 25, 50])
        self.assertEqual(site._dots_layout(block(series(5, 5, every=0))).xpct, (50.0, 50.0))   # one date

    def test_axis_has_round_ticks_far_apart_and_the_unit_on_the_top_one(self):
        for b in (RIDE, BIKE, LIFT_DONE, LIFT_NEXT, series(0, 1), series(0, 100000, 50000)):
            blk = block(b)
            lay = site._dots_layout(blk)
            with self.subTest(blk.title):
                vals = [t for t, _ in lay.ticks]
                self.assertGreaterEqual(vals[0], 0)                  # ticks never go below zero
                self.assertGreaterEqual(len(vals), 2)
                self.assertLessEqual(len(vals), site.DOTS_TICKS_MAX)
                self.assertTrue(all(lay.lo <= t <= lay.hi for t in vals))
                self.assertEqual(vals, sorted(vals))
                steps = {round(y - x, 6) for x, y in zip(vals, vals[1:])}
                self.assertEqual(len(steps), 1)
                self.assertLessEqual(vals[0], min(p.value for p in blk.points))   # the ticks enclose the data
                self.assertGreaterEqual(vals[-1], max(p.value for p in blk.points))
                for x, y in zip(vals, vals[1:]):
                    self.assertGreaterEqual((y - x) / (lay.hi - lay.lo) * lay.hc, site.DOTS_TICK_GAP)
                self.assertTrue(lay.ticks[-1][1].endswith(f" {blk.unit}"))
                self.assertFalse(any(tx.endswith(blk.unit) for _, tx in lay.ticks[:-1]))
                for p in blk.points:                        # every value is inside the range
                    self.assertTrue(lay.lo <= p.value <= lay.hi)
                self.assertLessEqual(max(tx and site._tw(tx, 14, True) for _, tx in lay.ticks) + 4, lay.lw)

    def test_ticks_enclose_the_data_evenly_and_round(self):
        tk = site._dots_ticks
        for lo, hi, want in ((91, 129, (90, 110, 130)), (100, 108, (100, 104, 108)),
                             (85, 120, (80, 100, 120)), (70, 96, (70, 85, 100))):
            self.assertEqual(tk(lo, hi, 36), want, (lo, hi))
        t = tk(135, 180, 36)
        self.assertGreaterEqual(len(t), 3)
        self.assertGreaterEqual((180 - 135) / (t[-1] - t[0]), 0.75)
        two = tk(70, 96, 22)                                   # no room for 3 ticks 18px apart
        self.assertEqual(len(two), 2)
        rnd = random.Random(7)
        for _ in range(400):
            lo = rnd.choice([0, rnd.randint(0, 300), rnd.uniform(0, 300)])
            ints = rnd.random() < 0.6
            hi = lo + (rnd.randint(4, 200) if ints else rnd.uniform(0.05, 150))
            lo, hi = (int(lo), int(hi)) if ints else (lo, hi)
            usable = rnd.choice([22, 34, 42, 60])
            t = tk(lo, hi, usable)
            with self.subTest(lo=lo, hi=hi, usable=usable):
                self.assertTrue(2 <= len(t) <= 4)
                self.assertLessEqual(t[0], lo + 1e-9)
                self.assertGreaterEqual(t[-1], hi - 1e-9)
                self.assertGreaterEqual(t[0], 0)
                steps = [round(y - x, 6) for x, y in zip(t, t[1:])]
                self.assertEqual(len(set(steps)), 1)
                if ints and hi - lo >= 4:
                    self.assertTrue(all(float(x).is_integer() for x in t), t)

    def test_a_small_span_is_not_exaggerated_without_sets(self):
        t = [x for x, _ in site._dots_layout(block(series(100, 108))).ticks]
        self.assertEqual(t, [90, 100, 110])
        for vals in ((100, 108), (50, 51), (1000, 1010)):
            t = [x for x, _ in site._dots_layout(block(series(*vals))).ticks]
            self.assertGreaterEqual((t[-1] - t[0]), 0.2 * max(vals) * 0.9 - 1e-9, vals)
        with_sets = [x for x, _ in site._dots_layout(block(series(100, 108, sets=[dict(SET, value=104)]))).ticks]
        self.assertLess(with_sets[-1] - with_sets[0], 20)      # sets keep the plain choice
        self.assertEqual([x for x, _ in site._dots_layout(block(series(91, 129))).ticks], [90, 110, 130])

    def test_set_texts_centre_on_their_blocks_and_move_only_when_needed(self):
        far = site._dots_layout(block(dots(points=pts(("2026-10-01", 0), ("2026-10-09", 100)), sets=[
            dict(SET, value=20), dict(SET, value=80)])))
        self.assertTrue(all(abs(ln.ty - ln.dy) < 1e-6 and ln.dy == 0 for ln in far.lines))
        near = site._dots_layout(block(dots(points=pts(("2026-10-01", 80), ("2026-10-09", 120)), sets=[
            dict(SET, value=100), dict(SET, value=110)])))
        a, b2 = sorted(near.lines, key=lambda ln: -ln.ypct)             # lower value first
        self.assertEqual(a.dy, 0)
        self.assertAlmostEqual(a.ty, -b2.ty, places=6)                 # the push is split evenly
        self.assertLessEqual(near.hc, 96)
        gap = abs((a.ypct - b2.ypct) / 100 * near.hc + a.ty - b2.ty)
        self.assertAlmostEqual(gap, 22 + site.DOTS_SET_GAP, places=6)   # and is the least that clears

    def test_a_flat_series_has_ticks_either_side(self):
        for v in (100, 0, 3.5):
            t = [x for x, _ in site._dots_layout(block(series(v, v, v))).ticks]
            self.assertGreaterEqual(len(t), 2)
            self.assertLess(t[0], v + 1e-9)
            self.assertGreater(t[-1], v - 1e-9)
            self.assertGreaterEqual(t[0], 0)
            self.assertTrue(t[0] < v < t[-1] or v == 0 and t[-1] > 0)

    def test_values_almost_equal_never_repeat_a_tick_label(self):
        for pair in ((150, 150.0000001), (1.0, 1.00001), (0.001, 0.002), (10, 10.1)):
            lay = site._dots_layout(block(series(*pair)))
            labels = [tx for _, tx in lay.ticks]
            self.assertEqual(len(labels), len(set(labels)), (pair, labels))
            self.assertGreaterEqual(len(labels), 1)

    def test_one_value_and_all_equal_values_have_a_range(self):
        for vals in ((100, 100), (100, 100, 100, 100)):
            lay = site._dots_layout(block(series(*vals)))
            self.assertLess(lay.lo, 100)
            self.assertGreater(lay.hi, 100)
            self.assertGreaterEqual(len(lay.ticks), 1)

    def test_a_small_value_does_not_go_below_zero(self):
        self.assertEqual(site._dots_layout(block(series(0, 1))).ticks[0][0], 0)
        self.assertGreaterEqual(site._dots_layout(block(series(3, 4, 3.5))).ticks[0][0], 0)

    def test_set_values_are_part_of_the_range(self):
        lay = site._dots_layout(block(series(10, 12, sets=[dict(SET, value=90)])))
        self.assertGreaterEqual(lay.hi, 90)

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

    def test_only_marks_on_one_date_at_one_height_are_set_side_by_side(self):
        nudge = site._dots_nudge
        d = "2026-10-01"
        self.assertEqual(nudge([100.0, 102.0], [10.0, 14.0], [d, d], None, 300), [0.0, 0.0])    # not the same height
        self.assertEqual(nudge([100.0, 102.0], [10.0, 10.0], ["a", "b"], None, 300), [0.0, 0.0])  # not the same date
        self.assertEqual(nudge([100.0, 140.0], [10.0, 10.0], [d, d], None, 300), [0.0, 0.0])    # clear already
        dx = nudge([100.0, 100.0], [10.0, 10.5], [d, d], None, 300)                           # same date, within 1px
        self.assertGreaterEqual(dx[1] - dx[0], site.DOTS_MARK + site.DOTS_MARK_STROKE)
        now = nudge([100.0, 100.0, 100.0], [10.0, 10.0, 10.0], [d] * 3, 2, 300)
        self.assertEqual(now[2], 0.0)                                                          # now stays put
        self.assertLess(now[0], now[1])

    def test_a_spread_never_passes_a_mark_of_another_date(self):
        d, e = "2026-10-01", "2026-10-02"
        xs, ys, dates = [100.0, 100.0, 100.0, 104.0], [10.0] * 4, [d, d, d, e]
        dx = site._dots_nudge(xs, ys, dates, None, 300)
        pos = [x + o for x, o in zip(xs, dx)]
        self.assertTrue(all(p < pos[3] for p in pos[:3]), pos)            # the older stay left of the newer
        pos2 = [x + o for x, o in zip([100.0] * 3 + [96.0], site._dots_nudge([100.0] * 3 + [96.0], ys, [e] * 3 + [d], None, 300))]
        self.assertTrue(all(p > pos2[3] for p in pos2[:3]), pos2)
        lay = site._dots_layout(block(LIFT_NEXT))                        # in the layout too, in time order
        for i in range(len(lay.xpct) - 1):
            for j in range(i + 1, len(lay.xpct)):
                if lay.xpct[i] < lay.xpct[j] - 1e-9:
                    self.assertLess(i, j)

    def test_marks_are_drawn_oldest_first(self):
        h = html(RIDE)
        xs = [float(x) for x in re.findall(r'<svg x="([\d.]+)%" y="[\d.]+%"><circle', h)]
        self.assertEqual(xs, sorted(xs))
        self.assertIn("dots-now", h[h.rindex("<circle") - 10:h.rindex("<circle") + 60])   # the newest, on top

    def test_equal_points_are_spread_and_keep_their_order(self):
        for n in (2, 3, 6):
            blk = block(dots(points=pts(*[("2026-10-01", 5)] * 2, *[("2026-10-09", 5)] * n)))
            lay = site._dots_layout(blk)
            xs = [site.DOTS_INSET + x * (lay.hw - 2 * site.DOTS_INSET) / 100 + d for x, d in zip(lay.xpct, lay.nudge)]
            with self.subTest(n=n):
                self.assertEqual(xs, sorted(xs))
                for a, b in zip(xs, xs[1:]):
                    self.assertGreaterEqual(b - a, site.DOTS_MARK + site.DOTS_MARK_STROKE - 1e-6)
                self.assertTrue(all(site.DOTS_MARK / 2 <= x <= lay.hw - site.DOTS_MARK / 2 for x in xs))

    def test_a_mark_with_its_outline_fits_the_inset(self):
        self.assertLessEqual((site.DOTS_NOW + site.DOTS_NOW_STROKE) / 2, site.DOTS_INSET)
        self.assertLess(site.DOTS_MARK, site.DOTS_NOW)

    def test_months_are_centred_clamped_and_never_touch(self):
        for name, b in (("ride", RIDE), ("bike", BIKE), ("lift", LIFT_DONE), ("next", LIFT_NEXT),
                        ("long", series(*range(30), every=11)), ("short", series(1, 2, 3, every=9))):
            lay = site._dots_layout(block(b))
            hin = lay.hw - 2 * site.DOTS_INSET
            spans = []
            for text, pct, dx in lay.months:
                half = site._tw(text, 14, True) / 2
                c = site.DOTS_INSET + pct * hin / 100 + dx
                spans.append((c - half, c + half))
                with self.subTest(name, label=text):
                    self.assertGreaterEqual(c - half, -1e-6)                # inside the plot
                    self.assertLessEqual(c + half, lay.hw + 1e-6)
            spans.sort()
            for (_, r), (l, _) in zip(spans, spans[1:]):
                self.assertGreaterEqual(l - r, site.DOTS_LABEL_GAP - 1e-6, name)

    def test_month_labels_name_the_months_in_view_and_ticks_stand_on_the_boundaries(self):
        lay = site._dots_layout(block(RIDE))
        self.assertEqual([t for t, _, _ in lay.months], ["Aug", "Sep", "Oct", "Nov"])
        t0, t1 = site._dots_ord("2026-08-06"), site._dots_ord("2026-11-19")
        want = [(site._dots_ord(d) - t0) / (t1 - t0) * 100 for d in ("2026-09-01", "2026-10-01", "2026-11-01")]
        self.assertEqual([round(x, 6) for x in lay.month_ticks], [round(x, 6) for x in want])
        narrow = site._dots_layout(block(series(*range(40), every=7, sets=[SET])))     # labels dropped, ticks kept
        self.assertGreater(len(narrow.month_ticks), len(narrow.months))

    def test_month_labels_use_an_even_step_back_from_the_newest(self):
        every = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        for start, end, step in (("2026-01-01", "2026-12-31", None), ("2025-01-05", "2026-12-20", None)):
            lay = site._dots_layout(block(dots(points=pts((start, 1), (end, 2)), sets=[SET] * 4)))
            names = [t for t, _, _ in lay.months]
            idx = [every.index(n) for n in names]
            gaps = {(b - a) % 12 for a, b in zip(idx, idx[1:])}
            self.assertEqual(len(gaps), 1, names)                       # an even step
            self.assertEqual(names[-1], every[(site._date.fromisoformat(end).month - 1)])   # from the newest

    def test_with_under_two_months_the_two_ends_are_dated(self):
        lay = site._dots_layout(block(dots(points=pts(("2026-12-03", 1), ("2026-12-20", 2)))))
        self.assertEqual([t for t, _, _ in lay.months], ["Dec 3", "Dec 20"])
        one = site._dots_layout(block(dots(points=pts(("2026-12-03", 1), ("2026-12-03", 2)))))
        self.assertEqual([t for t, _, _ in one.months], ["Dec 3"])
        ended = site._dots_layout(block(dots(points=pts(("2026-12-03", 1), ("2026-12-10", 2)), end="2026-12-24")))
        self.assertEqual([t for t, _, _ in ended.months], ["Dec 3", "Dec 24"])
        self.assertEqual(site._dots_layout(block(RIDE)).months[0][0], "Aug")   # a long series keeps months

    def test_a_crowded_axis_skips_the_older_label(self):
        lay = site._dots_layout(block(series(*range(40), every=3, sets=[dict(SET, value=5, count=8,
                                                                            text="x" * 28)])))
        names = [t for t, _, _ in lay.months]
        self.assertGreaterEqual(len(names), 2)
        self.assertEqual(len(names), len(set(names)))

    def test_sets_only_the_set_lines_take_a_right_column(self):
        self.assertEqual(site._dots_layout(block(BIKE)).rw, 0)
        self.assertGreater(site._dots_layout(block(RIDE)).rw, 0)             # the now text
        lay = site._dots_layout(block(LIFT_DONE))
        self.assertGreater(lay.rw, 0)
        self.assertEqual(len(lay.lines), 1)

    def test_set_lines_stay_inside_the_plot_and_apart_at_the_compact_height(self):
        many = dots(points=pts(("2026-10-01", 50), ("2026-10-20", 60)), sets=[
            {"label": "A", "value": 50, "count": 3, "text": "first"},
            {"label": "", "value": 50.5, "count": 8, "text": "second", "done": True},
            {"label": "B", "value": 51, "count": 2, "text": "x" * 8 + " " + "y" * 8 + " " + "z" * 9},
            {"label": "", "value": 60, "count": 1, "text": "top"}])
        for b in (many, LIFT_NEXT, LIFT_DONE):
            blk = block(b)
            lay = site._dots_layout(blk)
            centres = [(ln.ypct * lay.hc / 100 + ln.ty, ln.h) for ln in lay.lines]
            with self.subTest(blk.title):
                for c, h in centres:
                    self.assertGreaterEqual(c - h / 2, -1e-6)
                    self.assertLessEqual(c + h / 2, lay.hc + 1e-6)
                centres.sort()
                for (c1, h1), (c2, h2) in zip(centres, centres[1:]):
                    self.assertGreaterEqual(c2 - c1, (h1 + h2) / 2 - 1e-6)
        lay = site._dots_layout(block(many))
        self.assertGreaterEqual(lay.hc, sum(ln.h for ln in lay.lines))           # the plot grows for the lines

    def test_a_push_is_the_least_and_keeps_the_order(self):
        sp = site._dots_spread
        self.assertEqual(sp([20.0], [19.0], 0, 100), [20.0])
        self.assertEqual(sp([30.0, 70.0], [19.0, 19.0], 0, 100), [30.0, 70.0])      # apart already
        cs = [50.0, 52.0, 51.0]
        out = sp(cs, [19.0] * 3, 0, 200, 2)
        ys = [out[i] for i in sorted(range(3), key=lambda i: (cs[i], i))]
        self.assertEqual(ys, sorted(ys))                                             # order kept
        self.assertAlmostEqual(ys[1] - ys[0], 21)                                    # 19 and a 2px gap
        self.assertAlmostEqual(ys[2] - ys[1], 21)
        self.assertAlmostEqual(sum(out) / 3, sum(cs) / 3, places=6)                  # centred on the true place
        top = sp([1.0, 2.0], [19.0, 19.0], 0, 100, 2)
        self.assertAlmostEqual(min(top) - 9.5, 0)                                    # held inside the plot
        bottom = sp([99.0, 100.0], [19.0, 19.0], 0, 100, 2)
        self.assertAlmostEqual(max(bottom) + 9.5, 100)

    def test_a_set_column_over_64_percent_wraps_its_text(self):
        long = "x" * 8 + " " + "y" * 8 + " " + "z" * 9
        wrapped = site._dots_layout(block(series(1, 9, sets=[dict(SET, text=long, count=3)])))
        self.assertGreater(len(wrapped.lines[0].text), 1)
        self.assertLessEqual(wrapped.rw, 0.64 * (site.DOTS_W - wrapped.lw) + 1)
        short = site._dots_layout(block(series(1, 9, sets=[dict(SET, text="2 reps")])))
        self.assertEqual(len(short.lines[0].text), 1)
        self.assertLessEqual(short.rw, 0.64 * (site.DOTS_W - short.lw))

    def test_set_blocks_are_10px_and_6px_past_four(self):
        lay = site._dots_layout(block(series(1, 9, sets=[dict(SET, count=4), dict(SET, value=6, count=5)])))
        self.assertEqual([ln.bw for ln in lay.lines], [10, 6])

    def test_plot_heights(self):
        for b, normal, tight in ((RIDE, 92, 58), (LIFT_NEXT, 116, 84), (LIFT_DONE, 116, 84)):
            lay = site._dots_layout(block(b))
            self.assertEqual(lay.hn, normal)
            self.assertTrue(tight <= lay.hc <= (96 if b.get('sets') else tight), (lay.hc, tight))
        self.assertGreater(site._dots_layout(block(series(1, 2, sets=[SET] * 4, **{}))).hc, 84)

    def test_six_marks_of_a_long_series(self):
        h = html(series(*[100 + (7 * k) % 40 for k in range(72)], every=2))
        self.assertEqual(h.count("<circle"), 72)

    def test_sets_only_markup_has_the_blocks(self):
        h = html(dots(title="Next sets", points=pts(("2026-10-01", 90), ("2026-10-20", 95)),
                      sets=[{"label": "Next", "value": 95, "count": 3, "text": "5 reps"}]))
        self.assertEqual(h.count('class="dots-sb'), 3)
        self.assertIn("dots-vs", h)
        self.assertNotIn("dots-vs", html(RIDE))

    def test_done_sets_take_the_accent_and_open_ones_do_not(self):
        h = html(LIFT_DONE)
        self.assertEqual(h.count("dots-done"), 4)
        self.assertEqual(html(LIFT_NEXT).count("dots-done"), 0)

    def test_the_now_mark_is_bigger_and_the_shape_follows(self):
        h = html(RIDE)
        self.assertEqual(h.count("dots-now"), 1)
        self.assertEqual(h.count("<circle"), 9)
        self.assertEqual(h.count("dots-ref"), 1)                       # the dashed line at the now value
        self.assertEqual(html(BIKE).count("dots-ref"), 0)
        self.assertIn("<rect", html(LIFT_NEXT))
        self.assertNotIn("<circle", html(LIFT_NEXT))
        self.assertGreater(site.DOTS_NOW, site.DOTS_MARK)

    def test_the_dashed_line_is_drawn_under_the_marks(self):
        h = html(RIDE)
        self.assertLess(h.index("dots-ref"), h.index('<circle class="dots-m'))

    def test_a_note_stands_under_the_axis(self):
        h = html(BIKE)
        self.assertRegex(h, r'</div><p class="dots-note">[^<]*</p></div></section>')
        self.assertNotIn("dots-note", html(RIDE))

    def test_estimate_has_a_compact_height_below_the_comfortable_one(self):
        b = block(RIDE)
        self.assertLess(site._dots_px(b, 412, True), site._dots_px(b, 412, False))


class TestMarkup(unittest.TestCase):
    def test_aria_labels_carry_the_values(self):
        h = html(RIDE)
        self.assertRegex(h, r'role="img" aria-label="[^"]*Rowing, 12 min piece \(m/m\)\. Aug 6: 152, Aug 20: 148, '
                            r'Sep 3: 155[^"]*Nov 19: 157\. now 157, 157 m/m"')
        self.assertIn("3rd best", h)
        sets = html(LIFT_DONE)
        self.assertRegex(sets, r'aria-label="[^"]*Nov: 4 blocks at 56, done, 56 kg, 5 steps a set')
        self.assertIn("Heaviest set on 4 days", html(LIFT_NEXT))
        self.assertRegex(html(LIFT_NEXT), r'aria-label="[^"]*Heaviest set on 4 days, 2 to 4 reps each"')
        h = html(days(*WEEK, mark=FREEZE))
        self.assertIn("Today: cloudy, high 18, low 4", h)
        self.assertIn("Fri: mostly sunny, high 44, low 29", h)
        self.assertIn("32F freezing: 32", h)
        self.assertIn('aria-label="Goblet squat: 4 blocks, 8-10', html(ACCESSORIES))

    def test_text_is_escaped_and_nothing_scripts(self):
        evil = "<img src=x onerror=alert(1)>"
        h = html(dots(evil[:44], "<b>", pts(("2026-10-01", 1), ("2026-10-09", 2)), sub=evil[:60],
                      note=evil[:60], now={"text": "<u>"}),
                 dots(evil[:44], "<b>", pts(("2026-10-01", 1), ("2026-10-09", 2)),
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

    def test_the_page_draws_the_graphic_under_its_item_and_does_not_link_it(self):
        """A card that is only that graphic has no page of its own when the page draws it (R89)."""
        entries = brief_entries(2)
        with tempfile.TemporaryDirectory() as t:
            out, files = fit.render(entries, t, answers=False)
        page = files["brief.html"]
        self.assertLess(page.index("brief-item"), page.index("brief-graphic"))
        self.assertLess(page.index("brief-graphic"), page.index('href="f1-1.html"'))
        self.assertNotIn('href="wx-1.html"', page)
        self.assertIn('<div class="brief-item tile-blue">', page)
        self.assertNotIn("wx-1.html", files)
        # drawn nowhere (eight items do not fit it): the plain item that links to its page
        files = fit.render(brief_entries(8), tempfile.mkdtemp(), answers=False)[1]
        self.assertNotIn("brief-graphic", files["brief.html"])
        self.assertIn('href="wx-1.html"', files["brief.html"])
        self.assertIn("wx-1.html", files)


CROWD = dots("Warm-up ladder", "kg", pts(("2026-10-01", 50), ("2026-10-20", 60)), sets=[
    {"label": "A", "value": 50, "count": 3, "text": "first"},
    {"label": "", "value": 50.5, "count": 8, "text": "second", "done": True},
    {"label": "B", "value": 51, "count": 2, "text": "x" * 8 + " " + "y" * 8 + " " + "z" * 9},
    {"label": "", "value": 60, "count": 1, "text": "top"}])
TIES = dots("Ties", "W", pts(*[("2026-10-01", 100)] * 3, *[("2026-10-05", 100)] * 4,
                            *[("2026-10-09", 100)] * 3, ("2026-10-09", 130)),
            now={"text": "130"}, shape="square")
FULL72 = series(*[100 + (7 * k) % 40 for k in range(72)], every=2, note="Seventy-two marks")
GAP = dict(BIKE, points=pts(("2026-12-03", 100), ("2026-12-03", 100), ("2026-12-20", 94)),
           note="3 earlier rides", end="2026-12-24")
# Faults seen with a real-shaped page: a tick near the top reaching the subtitle, a now text and
# set lines off their value, boundary ticks through narrow month labels.
FIT_NOW = dots("Steady ride", "W", pts(("2026-08-29", 72), ("2026-09-02", 66), ("2026-12-20", 96)),
               sub="Highest of 3 since Aug 29", now={"text": "96 W"})
FIT_SETS = dots("Overhead press", "lb", pts(
    ("2026-06-10", 120), ("2026-06-24", 115), ("2026-07-08", 120), ("2026-07-22", 120),
    ("2026-08-12", 115), ("2026-09-02", 120), ("2026-09-16", 120), ("2026-12-06", 115)),
    sub="Grey: past heaviest sets, white: planned", shape="square", sets=[
        {"label": "", "value": 95, "count": 1, "text": "95 lb, 3-4 reps"},
        {"label": "", "value": 85, "count": 3, "text": "85 lb, 5-6 reps"}])
# the dots blocks of each page of pages_fixture, in order (the browser tests read them back)
DOTS_PAGES = {"ride": [RIDE, BIKE, LIFT_NEXT], "lift": [LIFT_DONE, BIKE, LIFT_NEXT],
              "gap": [GAP, LIFT_NEXT], "ties": [TIES, FIT_NOW],
              "equal": [series(100, 100, 100, 100, now={"text": "100 W"})],
              "setsonly": [FIT_SETS],
              "full72": [FULL72], "crowd": [CROWD],
              "edge": [dots(points=pts(("2026-10-01", 1e5), ("2026-11-01", 2e5)), now={"text": "200k"})]}


def pages_fixture():
    """Fictional pages in every shape: the three fitness-like ones, edges and In brief."""
    out = [
        ("ride", card_of("ride", RIDE, BIKE, LIFT_NEXT, ACCESSORIES, title="Tuesday")),
        ("lift", card_of("lift", LIFT_DONE, BIKE, LIFT_NEXT, ACCESSORIES, title="Day 1")),
        ("gap", card_of("gap", GAP, LIFT_NEXT, ACCESSORIES, title="Today")),
        ("ties", card_of("ties", *DOTS_PAGES["ties"])),
        ("equal", card_of("equal", *DOTS_PAGES["equal"])),
        ("setsonly", card_of("setsonly", *DOTS_PAGES["setsonly"], ACCESSORIES)),
        ("full72", card_of("full72", FULL72)),
        ("crowd", card_of("crowd", CROWD)),
        ("edge", card_of("edge", *DOTS_PAGES["edge"], sets_block(("x" * 24, 8, "y" * 12), ("a", 1, "b")))),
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

    MARKS_JS = """JSON.stringify([...document.querySelectorAll('.b-dots')].map(blk => {
      const r = e => e.getBoundingClientRect(), body = r(blk.querySelector('.dots-body'));
      const hist = r(blk.querySelector('.dots-body .dots-hist'));
      return {body: [body.top, body.bottom, body.height], hist: [hist.left, hist.right],
        marks: [...blk.querySelectorAll('.dots-m')].map(m => { const b = r(m);
          return [(b.left + b.right) / 2, (b.top + b.bottom) / 2, b.width]; })};
    }))"""

    def read_pages(self, names, js):
        for size, c, srv in self.sessions("pages"):
            for name in names:
                c.goto(srv.url(f"{name}-1.html"))
                yield name, size, json.loads(c.eval(js))

    def test_in_the_browser_time_runs_left_to_right_and_the_value_goes_up(self):
        quiet = ("ride", "lift", "gap", "equal", "setsonly", "full72", "edge")
        for name, size, got in self.read_pages(quiet, self.MARKS_JS):
            for blk, drawn in zip(DOTS_PAGES[name], got):
                points = block(blk).points
                marks = drawn["marks"]
                with self.subTest(page=name, size=size, title=blk["title"]):
                    self.assertEqual(len(marks), len(points))
                    for i in range(len(points)):
                        for j in range(i + 1, len(points)):
                            self.assertLessEqual(marks[i][0], marks[j][0] + 0.01)          # later: right
                            if points[j].date > points[i].date:
                                self.assertLess(marks[i][0], marks[j][0])
                            if points[i].value > points[j].value:                          # larger: higher
                                self.assertLess(marks[i][1], marks[j][1])
                            elif points[i].value < points[j].value:
                                self.assertGreater(marks[i][1], marks[j][1])
                    left, right = drawn["hist"]
                    top, bottom, _ = drawn["body"]
                    for x, y, _ in marks:
                        self.assertTrue(left <= x <= right and top <= y <= bottom)         # inside the plot

    def test_coincident_marks_are_all_visible_and_never_overlap(self):
        seen = 0
        for name, size, got in self.read_pages(("ties", "ride", "lift", "gap"), self.MARKS_JS):
            for blk, drawn in zip(DOTS_PAGES[name], got):
                marks, points = drawn["marks"], block(blk).points
                with self.subTest(page=name, size=size):
                    for i in range(len(marks)):
                        for j in range(i + 1, len(marks)):
                            (x1, y1, w1), (x2, y2, w2) = marks[i], marks[j]
                            if points[i].date == points[j].date and abs(y1 - y2) <= 1:
                                seen += 1
                                self.assertGreaterEqual(abs(x1 - x2), (w1 + w2) / 2 - 0.01, (i, j))

    def test_the_plot_takes_spare_height_between_its_smallest_and_largest(self):
        for name, size, got in self.read_pages(("setsonly", "equal", "crowd", "full72"), self.MARKS_JS):
            for blk, drawn in zip(DOTS_PAGES[name], got):
                lay = site._dots_layout(block(blk))
                with self.subTest(page=name, size=size):
                    h = drawn["body"][2]
                    self.assertGreaterEqual(h, lay.hc - 0.5)
                    self.assertLessEqual(h, (190 if blk.get("sets") else 150) + 0.5)
        for size, c, srv in self.sessions("pages"):
            c.goto(srv.url("equal-1.html"))
            with self.subTest(size=size):
                self.assertGreater(json.loads(c.eval(self.MARKS_JS))[0]["body"][2], 100)   # one block: it grows

    def test_tick_labels_are_few_and_far_apart_and_the_months_stay_inside(self):
        js = """JSON.stringify([...document.querySelectorAll('.b-dots')].map(blk => {
          const r = e => e.getBoundingClientRect();
          const ys = [...blk.querySelectorAll('.dots-yl text')].map(t => (r(t).top + r(t).bottom) / 2);
          const h = r(blk.querySelector('.dots-xrow .dots-hist'));
          return {ys, months: [...blk.querySelectorAll('.dots-xrow text')].map(t => [r(t).left, r(t).right]),
                  hist: [h.left, h.right]};
        }))"""
        for name, size, got in self.read_pages(tuple(DOTS_PAGES), js):
            for drawn in got:
                with self.subTest(page=name, size=size):
                    ys = sorted(drawn["ys"])
                    self.assertLessEqual(len(ys), 4)
                    for a, b in zip(ys, ys[1:]):
                        self.assertGreaterEqual(b - a, 18 - 0.5)
                    self.assertGreaterEqual(len(drawn["months"]), 1)
                    for l, r in drawn["months"]:
                        self.assertGreaterEqual(l, drawn["hist"][0] - 0.5)
                        self.assertLessEqual(r, drawn["hist"][1] + 0.5)

    def test_the_mark_line_breaks_round_a_number_it_would_touch(self):
        near = html(days(day("a", 30, 10), day("b", 33, 20), day("c", 50, 40), mark=FREEZE))
        self.assertIn('y2="-15"', near)                 # the day ending at 33 breaks its line
        self.assertEqual(near.count('y2="-15"'), 1 + near.count('y1="15"') - 1)
        self.assertNotIn("gfx-mask", near)

    def test_text_and_blocks_never_overlap_each_other_or_the_marks(self):
        js = """JSON.stringify((() => {
          const r = e => e.getBoundingClientRect();
          const bad = [], hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1
                                      && a.top < b.bottom - 1 && b.top < a.bottom - 1;
          for (const blk of document.querySelectorAll('.b-dots, .b-days')) {
            const texts = [...blk.querySelectorAll('text')].filter(t => t.textContent.trim())
              .map(t => [t.textContent.trim(), r(t)]);
            for (let i = 0; i < texts.length; i++) for (let j = i + 1; j < texts.length; j++)
              if (hit(texts[i][1], texts[j][1])) bad.push([texts[i][0], texts[j][0]]);
            const shapes = [...blk.querySelectorAll('.dots-m, .dots-sb')].map(m => ['mark', r(m)]);
            for (const [k, m] of shapes) for (const [t, a] of texts) if (hit(m, a)) bad.push([t, k]);
            const sbs = [...blk.querySelectorAll('.dots-sb')].map(r);
            for (let i = 0; i < sbs.length; i++) for (let j = i + 1; j < sbs.length; j++)
              if (hit(sbs[i], sbs[j])) bad.push(['block', 'block']);
          }
          return bad;
        })())"""
        for name, size, got in self.read_pages(
                ("ride", "lift", "gap", "setsonly", "crowd", "edge", "equal", "full72", "wk", "snow", "neg"), js):
            with self.subTest(page=name, size=size):
                self.assertEqual(got, [])

    def test_the_now_text_and_the_set_lines_stay_inside_the_plot_at_their_value(self):
        js = """JSON.stringify([...document.querySelectorAll('.b-dots')].map(blk => {
          const r = e => e.getBoundingClientRect(), body = r(blk.querySelector('.dots-body'));
          const side = blk.querySelector('.dots-side');
          if (!side) return null;
          const s = r(side);
          return {body: [body.top, body.bottom], side: [s.left, s.right],
                  texts: [...side.querySelectorAll('text')].map(t => [r(t).top, r(t).bottom, r(t).left, r(t).right]),
                  hist: r(blk.querySelector('.dots-body .dots-hist')).right};
        }))"""
        for name, size, got in self.read_pages(("ride", "lift", "setsonly", "crowd", "edge"), js):
            for drawn in got:
                if not drawn:
                    continue
                with self.subTest(page=name, size=size):
                    self.assertGreaterEqual(len(drawn["texts"]), 1)
                    for top, bottom, left, right in drawn["texts"]:
                        self.assertGreaterEqual(top, drawn["body"][0] - 1)
                        self.assertLessEqual(bottom, drawn["body"][1] + 1)
                        self.assertGreaterEqual(left, drawn["hist"] - 0.5)       # right of every mark
                        self.assertLessEqual(right, drawn["side"][1] + 0.5)

    def test_nothing_leaves_the_plot_box_and_a_tick_never_reaches_the_subtitle(self):
        js = """JSON.stringify([...document.querySelectorAll('.b-dots')].map(blk => {
          const r = e => e.getBoundingClientRect(), body = r(blk.querySelector('.dots-body'));
          const head = blk.querySelector('.dots-sub') || blk.querySelector('.dots-title');
          const items = [...blk.querySelectorAll('.dots-yl text, .dots-side text, .dots-m, .dots-sb')].map(e => r(e));
          return {body: [body.top, body.bottom], head: r(head).bottom,
                  ticks: [...blk.querySelectorAll('.dots-yl text')].map(e => r(e).top),
                  items: items.map(b => [b.top, b.bottom])};
        }))"""
        for name, size, got in self.read_pages(tuple(DOTS_PAGES), js):
            for drawn in got:
                with self.subTest(page=name, size=size):
                    for top, bottom in drawn["items"]:
                        self.assertGreaterEqual(top, drawn["body"][0] - 0.5)
                        self.assertLessEqual(bottom, drawn["body"][1] + 0.5)
                    for top in drawn["ticks"]:
                        self.assertGreaterEqual(top, drawn["head"])

    def test_set_blocks_stand_at_their_value_and_the_now_text_at_its_mark(self):
        js = """JSON.stringify([...document.querySelectorAll('.b-dots')].map(blk => {
          const r = e => e.getBoundingClientRect(), body = r(blk.querySelector('.dots-body'));
          const mid = b => (b.top + b.bottom) / 2;
          const now = blk.querySelector('.dots-now'), nt = blk.querySelector('.dots-side text');
          return {top: body.top, h: body.height,
                  blocks: [...blk.querySelectorAll('.dots-side > svg')].filter(g => g.querySelector('.dots-sb')).map(g => mid(r(g.querySelector('.dots-sb')))),
                  now: now ? [mid(r(now)), mid(r(nt))] : null};
        }))"""
        seen = 0
        for name, size, got in self.read_pages(tuple(DOTS_PAGES), js):
            for blk, drawn in zip(DOTS_PAGES[name], got):
                lay = site._dots_layout(block(blk))
                with self.subTest(page=name, size=size):
                    if blk.get("sets") and all(ln.dy == 0 for ln in lay.lines):
                        self.assertEqual(len(drawn["blocks"]), len(lay.lines))
                        for y, ln in zip(drawn["blocks"], lay.lines):
                            seen += 1
                            self.assertAlmostEqual(y, drawn["top"] + ln.ypct / 100 * drawn["h"], delta=1)
                    if blk.get("now"):
                        seen += 1
                        self.assertAlmostEqual(drawn["now"][0], drawn["now"][1], delta=1.5)
        self.assertGreater(seen, 10)

    def test_every_month_has_a_short_tick_and_the_labels_stand_below_it(self):
        js = """JSON.stringify([...document.querySelectorAll('.b-dots')].map(blk => {
          const r = e => e.getBoundingClientRect(), row = r(blk.querySelector('.dots-xrow'));
          return {ticks: [...blk.querySelectorAll('.dots-mt')].map(e => [r(e).top - row.top, r(e).bottom - row.top]),
                  base: [...blk.querySelectorAll('.dots-xrow text')].map(e => +e.getAttribute('y')),
                  row: row.height};
        }))"""
        for name, size, got in self.read_pages(tuple(DOTS_PAGES), js):
            for blk, drawn in zip(DOTS_PAGES[name], got):
                lay = site._dots_layout(block(blk))
                with self.subTest(page=name, size=size):
                    self.assertEqual(len(drawn["ticks"]), len(lay.month_ticks))
                    for top, bottom in drawn["ticks"]:
                        self.assertLessEqual(bottom - top, 4.5)                       # short
                        for base in drawn["base"]:
                            self.assertGreaterEqual(base - 11, bottom)                # the label's ink is below
                    for base in drawn["base"]:
                        self.assertLessEqual(base + 3, drawn["row"])                  # and inside the row

    def test_the_now_text_stands_at_the_height_of_its_mark(self):
        js = """JSON.stringify((() => { const r = e => e.getBoundingClientRect();
          const blk = document.querySelector('.b-dots'), m = r(blk.querySelector('.dots-now'));
          const t = r(blk.querySelector('.dots-side text')), body = r(blk.querySelector('.dots-body'));
          return [(m.top + m.bottom) / 2, (t.top + t.bottom) / 2, body.top, body.bottom]; })())"""
        for size, c, srv in self.sessions("pages"):
            c.goto(srv.url("equal-1.html"))
            mark, text, top, bottom = json.loads(c.eval(js))
            with self.subTest(size=size):
                self.assertAlmostEqual(mark, text, delta=1.5)


if __name__ == "__main__":
    unittest.main()

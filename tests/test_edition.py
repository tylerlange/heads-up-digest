"""D47: cards, themes, the write/store/render stages and delivery.

The things worth pinning: a card is untrusted (R31) and nothing from one can
reach a page as markup (R29); a broken channel is visible, never quiet (R36);
rendering runs no writer (R3); a bad site_dir cannot be wiped (publish)."""
import contextlib
import html
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest import cli, config
from curated_digest.edition import build, card, channels, publish, sample, site

EVIL = '<script>alert("x")</script> "q" & \'s\''


def good(cid="a", screens=2, **over):
    d = {"channel": cid, "generated_at": "2026-01-01T06:00:00Z",
         "tile": {"fact": "one fact", "detail": "more"},
         "screens": [{"title": f"S{i}", "blocks": [{"type": "text", "text": "hi"}]}
                     for i in range(1, screens + 1)]}
    d.update(over)
    return d


def one(*blocks, cid="a", title="t"):
    """A card with a single screen holding `blocks`."""
    d = good(cid)
    d["screens"] = [{"title": title, "blocks": list(blocks)}]
    return d


def check(obj, **kw):
    kw.setdefault("channel_id", "a")
    kw.setdefault("max_screens", 3)
    return card.validate(obj, **kw)


class TestCard(unittest.TestCase):
    def test_accepts_every_block_type(self):
        for cid in sample.CARDS:
            c = card.loads(sample.card_json(cid), channel_id=cid, max_screens=3)
            again = card.loads(card.to_json(c), channel_id=cid, max_screens=3)
            self.assertEqual(c, again)

    def test_rejections(self):
        blocks = one
        bad = {
            "wrong type": "nope",
            "unknown key": good(extra=1),
            "channel mismatch": good(cid="b"),
            "zero screens": good(screens=0),
            "too many screens": good(screens=4),
            "empty title": one({"type": "text", "text": "x"}, title=" "),
            "empty fact": good(tile={"fact": ""}),
            "bad timestamp": good(generated_at="yesterday"),
            "unknown block": blocks({"type": "html", "text": "<b>"}),
            "unknown block key": blocks({"type": "text", "text": "x", "style": "b"}),
            "javascript url": blocks({"type": "link", "text": "x", "url": "javascript:alert(1)"}),
            "list url": blocks({"type": "list", "items": [{"text": "x", "url": "ftp://h/"}]}),
            "control char": blocks({"type": "text", "text": "a\x1bb"}),
            "bidi char": blocks({"type": "heading", "text": "a‮b"}),
            "ragged table": blocks({"type": "table", "columns": ["a", "b"], "rows": [["1"]]}),
            "figure without value": blocks({"type": "figures", "items": [{"label": "x"}]}),
            "list item int": blocks({"type": "list", "items": [3]}),
            "too many blocks": blocks(*[{"type": "text", "text": "x"}] * 13),
            "too many chars": blocks({"type": "text", "text": "x" * 1401}),
        }
        for name, obj in bad.items():
            with self.subTest(name), self.assertRaises(card.CardError):
                check(obj)

    def test_tone_is_a_closed_set_and_becomes_a_class(self):
        d = one({"type": "figures", "items": [
                    {"label": "l", "value": "v", "tone": "good"}]},
                {"type": "list", "items": [{"text": "x", "tone": "warn"}, "plain"]})
        d["tile"]["tone"] = "bad"
        c = card.validate(d, channel_id="a", max_screens=3)
        self.assertEqual(c.tile.tone, "bad")
        html = "".join(site.render_block(b) for b in c.screens[0].blocks)
        self.assertIn('class="fig tone-good"', html)
        self.assertIn('<li class="tone-warn">', html)
        self.assertIn('<li><span class="row">plain</span></li>', html)
        # R31: a tone is never free text that could reach a class attribute.
        for where in ("tile", "figure", "list"):
            bad = one({"type": "figures", "items": [{"label": "l", "value": "v"}]},
                      {"type": "list", "items": [{"text": "x"}]})
            target = {"tile": bad["tile"],
                      "figure": bad["screens"][0]["blocks"][0]["items"][0],
                      "list": bad["screens"][0]["blocks"][1]["items"][0]}[where]
            target["tone"] = 'x" onclick="y'
            with self.assertRaises(card.CardError, msg=where):
                card.validate(bad, channel_id="a", max_screens=3)

    def test_limits_are_parameters(self):
        c = one({"type": "text", "text": "x" * 50})
        with self.assertRaises(card.CardError):
            check(c, max_chars_per_screen=20)
        check(c, max_chars_per_screen=200)

    def test_loads_wraps_json_errors(self):
        with self.assertRaises(card.CardError):
            card.loads("{not json", channel_id="a", max_screens=1)

    def test_to_json_is_stable(self):
        c = check(good())
        self.assertEqual(card.to_json(c), card.to_json(check(good())))
        self.assertTrue(card.to_json(c).startswith("{\n  "))


def sit(cid="a", reason="No events today", **over):
    """D63: a sit-out card."""
    d = {"channel": cid, "generated_at": "2026-01-01T06:00:00Z", "sit_out": reason}
    d.update(over)
    return d


BUILD_AT = datetime(2026, 1, 2, 5, 30)    # the fixed `now` several build tests pass


def fresh_sit(cid="a", reason="No events today", now=None):
    """D63: a sit-out stamped as written for the build running at `now`
    (default: the real clock, which is what build.build uses without `now`)."""
    at = now or datetime.now(timezone.utc)
    return sit(cid, reason, generated_at=at.isoformat(timespec="seconds"))


class TestSitOutCard(unittest.TestCase):
    def test_valid_sit_out_loads_as_a_sit_out(self):
        c = check(sit())
        self.assertEqual(c, card.SitOut("a", "2026-01-01T06:00:00Z", "No events today"))
        self.assertNotIsInstance(c, card.Card)
        self.assertIsInstance(check(good()), card.Card)

    def test_round_trip_and_stored_shape(self):
        text = card.to_json(check(sit()))
        self.assertEqual(json.loads(text), sit())
        again = card.loads(text, channel_id="a", max_screens=3)
        self.assertEqual(again, check(sit()))
        self.assertEqual(card.to_json(again), text)

    def test_rejections(self):
        bad = {
            "with tile": sit(tile={"fact": "x"}),
            "with screens": sit(screens=good()["screens"]),
            "with both": {**good(), "sit_out": "quiet"},
            "empty reason": sit(reason=""),
            "blank reason": sit(reason="  "),
            "overlong reason": sit(reason="x" * (card.TILE_LINE_MAX + 1)),
            "multi-line reason": sit(reason="one\ntwo"),
            "control char": sit(reason="a\x1bb"),
            "reason not a string": sit(reason=3),
            "null reason": sit(reason=None),
            "wrong channel": sit(cid="b"),
            "bad timestamp": sit(generated_at="yesterday"),
            "missing timestamp": {"channel": "a", "sit_out": "quiet"},
            "unknown key": sit(extra=1),
        }
        for name, obj in bad.items():
            with self.subTest(name), self.assertRaises(card.CardError):
                check(obj)
        check(sit(reason="x" * card.TILE_LINE_MAX))      # the limit itself is fine

    def test_reason_is_data_not_markup(self):
        """The reason is untrusted text: control characters are rejected, anything
        else is data (the build log prints it as JSON; no page shows it)."""
        self.assertEqual(check(sit(reason=EVIL)).reason, EVIL)


def site_css() -> str:
    return (Path(site.__file__).parent / "theme" / "default" / "theme.css").read_text("utf-8")


class TestCharts(unittest.TestCase):
    """D53: quotes, bars and spark."""

    Q = {"type": "quotes", "items": [
        {"name": "Northwind Index", "value": "705.29",
         "changes": [{"label": "day", "text": "+0.3%", "dir": "up"},
                     {"label": "month", "text": "-7.2%", "dir": "down"}],
         "spark": [1, 2, 3, 2.5]},
        {"name": "Plain", "value": "1"}]}
    B = {"type": "bars", "title": "T", "unit": "%", "baseline": 0, "items": [
        {"label": "a", "value": 3, "text": "+3%", "tone": "good"},
        {"label": "b", "value": -2}]}
    S = {"type": "spark", "label": "Volume", "text": "-6%", "dir": "down",
         "values": [1, 3, 2, 5]}

    def html(self, *blocks):
        c = check(one(*blocks))
        return "".join(site.render_block(b) for b in c.screens[0].blocks)

    def test_accept_and_roundtrip(self):
        c = check(one(self.Q, self.B, self.S))
        self.assertEqual(c, card.loads(card.to_json(c), channel_id="a", max_screens=3))

    def test_rejections(self):
        def q(**over):
            item = {"name": "n", "value": "1", "spark": [1, 2]}
            item.update(over)
            return {"type": "quotes", "items": [item]}
        ch = {"label": "day", "text": "+1%", "dir": "up"}
        bad = {
            "quotes nan": q(spark=[1, float("nan")]),
            "quotes inf": q(spark=[1, float("inf")]),
            "quotes string number": q(spark=[1, "2"]),
            "quotes bool number": q(spark=[1, True]),
            "quotes one point": q(spark=[1]),
            "quotes 61 points": q(spark=list(range(61))),
            "quotes bad dir": q(changes=[dict(ch, dir="sideways")]),
            "quotes 3 changes": q(changes=[ch, ch, ch]),
            "quotes change extra key": q(changes=[dict(ch, style="x")]),
            "quotes item extra key": q(color="red"),
            "quotes block extra key": dict(q(), title="x"),
            "quotes empty": {"type": "quotes", "items": []},
            "quotes 9 rows": {"type": "quotes", "items": [q()["items"][0]] * 9},
            "quotes number value": q(value=5),
            "bars nan": {"type": "bars", "items": [{"label": "a", "value": float("nan")}]},
            "bars string value": {"type": "bars", "items": [{"label": "a", "value": "3"}]},
            "bars 9 items": {"type": "bars", "items": [{"label": "a", "value": 1}] * 9},
            "bars empty": {"type": "bars", "items": []},
            "bars bad tone": {"type": "bars", "items": [{"label": "a", "value": 1, "tone": "x\" y"}]},
            "bars extra key": {"type": "bars", "items": [{"label": "a", "value": 1}], "x": 1},
            "bars item extra key": {"type": "bars", "items": [{"label": "a", "value": 1, "x": 1}]},
            "bars bad baseline": {"type": "bars", "items": [{"label": "a", "value": 1}], "baseline": "0"},
            "bars huge": {"type": "bars", "items": [{"label": "a", "value": 1e300}]},
            "spark huge int": {"type": "spark", "label": "l", "values": [1, 10**400]},
            "bars huge int": {"type": "bars", "items": [{"label": "a", "value": 10**400}]},
            "bars huge baseline": {"type": "bars", "items": [{"label": "a", "value": 1}],
                                   "baseline": 10**400},
            "spark 61 points": {"type": "spark", "label": "l", "values": list(range(61))},
            "spark one point": {"type": "spark", "label": "l", "values": [1]},
            "spark bad dir": {"type": "spark", "label": "l", "values": [1, 2], "dir": "UP"},
            "spark extra key": {"type": "spark", "label": "l", "values": [1, 2], "x": 1},
            "spark no label": {"type": "spark", "values": [1, 2]},
            "figure bad delta dir": {"type": "figures", "items": [
                {"label": "l", "value": "v", "delta": {"text": "t", "dir": "x"}}]},
            "figure delta extra": {"type": "figures", "items": [
                {"label": "l", "value": "v", "delta": {"text": "t", "dir": "up", "x": 1}}]},
        }
        for name, block in bad.items():
            with self.subTest(name), self.assertRaises(card.CardError):
                check(one(block))

    def test_nan_in_json_text_is_rejected(self):
        text = json.dumps(one({"type": "spark", "label": "l", "values": [1, 2]}))
        with self.assertRaises(card.CardError):
            card.loads(text.replace("[1, 2]", "[1, NaN]"), channel_id="a", max_screens=3)

    def test_quotes_render(self):
        h = self.html(self.Q)
        self.assertEqual(h.count("<svg"), 1)  # the row without a spark has none
        self.assertEqual(re.search(r'points="([^"]+)"', h).group(1).count(",") , 4)
        self.assertIn("\u25b2", h)
        self.assertIn("\u25bc", h)
        self.assertIn('class="chip ct-neutral dir-up"', h)
        self.assertIn('role="img"', h)
        self.assertIn("q-nospark", h)

    def test_sparkline_dir_class_follows_its_own_series(self):
        # D53: a falling series is dir-down even when the day change is up.
        def svg_cls(values, d="up"):
            h = self.html({"type": "quotes", "items": [{"name": "n", "value": "1",
                "changes": [{"label": "d", "text": "+1%", "dir": d}], "spark": values}]})
            return re.search(r'<svg class="([^"]+)"', h).group(1)
        self.assertIn("dir-down", svg_cls([3, 2, 1]))
        self.assertIn("dir-up", svg_cls([1, 2, 3], "down"))
        self.assertIn("dir-flat", svg_cls([2, 5, 2]))
        h = self.html({"type": "spark", "label": "l", "values": [3, 1]})
        self.assertIn("dir-down", h)

    def test_compact_quotes_from_four_rows(self):
        row = {"name": "n", "value": "1"}
        self.assertIn("q-compact", self.html({"type": "quotes", "items": [row] * 4}))
        self.assertNotIn("q-compact", self.html({"type": "quotes", "items": [row] * 3}))

    def test_direction_is_stated_not_parsed(self):
        h = self.html({"type": "quotes", "items": [
            {"name": "n", "value": "1", "changes": [
                {"label": "d", "text": "-5%", "dir": "up"}]}]})
        self.assertIn('class="chip ct-neutral dir-up"', h)
        self.assertNotIn("dir-down", h)

    def test_bars_render(self):
        h = self.html(self.B)
        self.assertEqual(h.count("<svg"), 3)       # two bars and the closing axis row (D62)
        self.assertEqual(h.count('preserveAspectRatio="none"'), 2)   # fixed row height, sideways stretch only
        self.assertIn("bar-neg", h)
        self.assertIn("bar-zero", h)
        self.assertIn("bar-base", h)
        self.assertIn("tone-good", h)
        pos = self.html({"type": "bars", "items": [{"label": "a", "value": 1}]})
        self.assertIn("bar-zero", pos)             # D62: the zero line is always drawn
        self.assertNotIn("bar-neg", pos)

    def test_bar_values_are_text_cells_beside_the_chart(self):
        """D62: a value is a cell of its own, never SVG text at the bar end, so it
        cannot collide with a bar; every bar rect has the same height."""
        h = self.html(self.B)
        self.assertEqual(re.findall(r'<span class="bar-value"[^>]*>([^<]*)</span>', h),
                         ["+3%", "-2 %", ""])
        bars = re.search(r'<ul class="bar-list">.*?</ul>', h, re.S).group(0)
        self.assertNotIn("<text", bars.split("bar-axis")[0])
        self.assertEqual(len(set(re.findall(r'class="bar-rect[^"]*" x="[^"]+" y="(\d+)" width="[^"]+" height="(\d+)"', h))), 1)
        self.assertIn('<p class="chart-title">T <span class="chart-unit">(%)</span></p>', h)
        self.assertIn(">0</text>", h)              # the zero line is named
        only_unit = self.html({"type": "bars", "unit": "kg", "items": [{"label": "a", "value": 1}]})
        self.assertIn("In kg", only_unit)

    def test_spark_render(self):
        h = self.html(self.S)
        self.assertEqual(re.search(r'points="([^"]+)"', h).group(1).count(","), 4)
        self.assertIn("spark-dot", h)
        flat = self.html({"type": "spark", "label": "l", "values": [2, 2, 2]})
        self.assertIn("points=", flat)

    def test_spark_has_axis_labels_last_point_and_usual_line(self):
        """D62: low and high are labelled at the axis ends (no separate row), the
        last point is labelled, `usual` is a dashed line labelled "usual"."""
        h = self.html(dict(self.S, usual=2.5))
        self.assertNotIn("spark-range", h)
        self.assertNotIn("Low ", h)
        ticks = re.findall(r'<text class="spark-tick"[^>]*>([^<]*)</text>', h)
        self.assertEqual(ticks, ["5", "1"])                      # high at the top, low at the bottom
        self.assertRegex(h, r'<text class="spark-last"[^>]*>5</text>')
        self.assertRegex(h, r'<line class="spark-usual"')
        self.assertRegex(h, r'<text class="spark-note"[^>]*>usual 2.5</text>')   # the value is printed on the line
        self.assertIn('x="100%"', re.search(r'<text class="spark-note"[^>]*>', h).group(0))   # pinned at the right end
        self.assertIn("usual 2.5", h)                            # in the aria-label
        self.assertEqual(h.count('class="spark-axis"'), 4)       # axis, baseline, two ticks
        plain = self.html(self.S)
        self.assertNotIn("spark-usual", plain)
        # The scale includes `usual`, so a reference line outside the data stays on the chart.
        wide = self.html(dict(self.S, usual=10))
        self.assertEqual(re.findall(r'<text class="spark-tick"[^>]*>([^<]*)</text>', wide), ["10", "1"])
        flat = self.html({"type": "spark", "label": "l", "values": [2, 2, 2]})
        self.assertEqual(flat.count("spark-tick"), 1)
        # D62: the height belongs to the theme (it grows into spare screen height),
        # so no svg carries a fixed height attribute; the plot stretches, text is outside it.
        self.assertNotRegex(plain, r'<svg class="spark-(strip|plot|over)[^>]* height=')
        self.assertIn('preserveAspectRatio="none"', plain)
        css = re.sub(r"/\*.*?\*/", "", site_css(), flags=re.S)
        rule = re.search(r"\.spark-big \{([^}]*)\}", css).group(1)
        self.assertIn("min-height: 96px", rule)
        self.assertIn("max-height: 240px", rule)
        self.assertRegex(css, r"\.b-spark \{ flex: 1 1 auto;")
        plot = re.search(r'<svg class="spark-plot".*?</svg>', plain, re.S).group(0)
        self.assertNotIn("<text", plot)
        self.assertNotIn("spark-x", plain)                      # no x labels unless given

    def test_usual_label_sits_on_the_side_the_series_is_farther_from(self):
        """D62: at the right end of the dashed line, below it when the series runs
        above the line there, above it when the series runs below."""
        def dy(values, usual):
            h = self.html({"type": "spark", "label": "l", "values": values, "usual": usual})
            return int(re.search(r'<text class="spark-note"[^>]* dy="(-?\d+)"', h).group(1))
        self.assertEqual(dy([1, 2, 3, 9, 9, 9], 5), 19)     # ends above the line: label below it
        self.assertEqual(dy([9, 9, 9, 3, 2, 1], 5), -6)     # ends below the line: label above it

    def test_spark_x_labels_render_only_when_given(self):
        h = self.html(dict(self.S, x_start="12 wk ago", x_end="this wk"))
        self.assertRegex(h, r'<text class="spark-x" x="0" y="17">12 wk ago</text>')
        self.assertRegex(h, r'<text class="spark-x" x="100%" y="17" text-anchor="end">this wk</text>')
        self.assertIn('<svg class="spark-xrow" height="22"', h)
        self.assertIn("12 wk ago to this wk", h)
        for bad in ({"x_start": 5}, {"x_end": "x" * 15}, {"x_start": ""}):
            with self.assertRaises(card.CardError):
                check(one(dict(self.S, **bad)))

    def test_chart_tone_is_separate_from_direction(self):
        """D62: colour is `tone` (good, bad, neutral), default neutral; the arrow
        stays on `dir`. A card that sets only dir renders neutral, never red."""
        h = self.html(
            {"type": "figures", "items": [{"label": "l", "value": "v",
                                           "delta": {"text": "-6%", "dir": "down"}}]},
            {"type": "figures", "items": [{"label": "l", "value": "v",
                                           "delta": {"text": "-1", "dir": "down", "tone": "bad"}}]},
            {"type": "spark", "label": "l", "values": [3, 1], "dir": "down", "text": "-6%"},
            {"type": "spark", "label": "l", "values": [3, 1], "dir": "down", "text": "-6%", "tone": "good"},
            {"type": "quotes", "items": [{"name": "n", "value": "1", "spark": [3, 1], "tone": "bad",
                                          "changes": [{"label": "d", "text": "-1%", "dir": "down", "tone": "good"},
                                                      {"label": "m", "text": "-2%", "dir": "down"}]}]})
        self.assertEqual(re.findall(r'class="chip (ct-\w+) dir-down"', h),
                         ["ct-neutral", "ct-bad", "ct-neutral", "ct-good", "ct-good", "ct-neutral"])
        self.assertEqual(re.findall(r'<(?:svg|div) class="spark (?:spark-big |q-spark )?(ct-\w+) ', h),
                         ["ct-neutral", "ct-good", "ct-bad"])
        self.assertEqual(h.count("\u25bc"), 6)                       # the arrow still follows dir
        only_dir = self.html({"type": "quotes", "items": [{"name": "n", "value": "1", "spark": [3, 1],
                              "changes": [{"label": "d", "text": "-1%", "dir": "down"}]}]})
        self.assertNotIn("ct-bad", only_dir)
        self.assertNotIn("ct-good", only_dir)
        c = check(one({"type": "spark", "label": "l", "values": [1, 2], "dir": "down"}))
        self.assertEqual(c.screens[0].blocks[0].tone, "neutral")
        css = re.sub(r"/\*.*?\*/", "", site_css(), flags=re.S)
        self.assertRegex(css, r"\.ct-bad \{ --ct: var\(--num-bad\)")
        self.assertRegex(css, r"\.ct-neutral \{ --ct: var\(--num-neutral\)")
        self.assertNotIn("--dir", css)
        self.assertIn("--num-neutral: var(--ink)", css)

    def test_bar_tone_accepts_neutral_and_rejects_unknown(self):
        h = self.html({"type": "bars", "items": [{"label": "a", "value": 1, "tone": "neutral"}]})
        self.assertIn("bar-rect tone-neutral", h)
        with self.assertRaises(card.CardError):
            check(one({"type": "bars", "items": [{"label": "a", "value": 1, "tone": "red"}]}))

    def test_tone_and_usual_are_validated(self):
        for name, block in {
            "spark bad tone": {"type": "spark", "label": "l", "values": [1, 2], "tone": "red"},
            "spark warn tone": {"type": "spark", "label": "l", "values": [1, 2], "tone": "warn"},
            "spark usual string": {"type": "spark", "label": "l", "values": [1, 2], "usual": "5"},
            "spark usual nan": {"type": "spark", "label": "l", "values": [1, 2], "usual": float("nan")},
            "delta bad tone": {"type": "figures", "items": [
                {"label": "l", "value": "v", "delta": {"text": "t", "dir": "up", "tone": "x\" y"}}]},
            "change bad tone": {"type": "quotes", "items": [{"name": "n", "value": "1", "changes": [
                {"label": "d", "text": "t", "dir": "up", "tone": "red"}]}]},
            "quotes item bad tone": {"type": "quotes", "items": [{"name": "n", "value": "1", "tone": "red"}]},
        }.items():
            with self.subTest(name), self.assertRaises(card.CardError):
                check(one(block))

    def test_svg_is_safe(self):
        blocks = [
            {"type": "quotes", "items": [{"name": EVIL, "value": EVIL, "spark": [1, 2],
                                          "changes": [{"label": EVIL, "text": EVIL, "dir": "up"}]}]},
            {"type": "bars", "title": EVIL, "unit": EVIL, "items": [{"label": EVIL, "value": 1, "text": EVIL}]},
            {"type": "spark", "label": EVIL, "text": EVIL, "values": [1, 2]}]
        # Length limits apply to evil text too, so use the longest allowed slice.
        blocks[0]["items"][0].update(name=EVIL[:40], value=EVIL[:20])
        blocks[0]["items"][0]["changes"][0].update(label=EVIL[:12], text=EVIL[:16])
        blocks[1]["items"][0].update(label=EVIL[:40], text=EVIL[:16])
        blocks[1].update(unit=EVIL[:12])
        blocks[2].update(label=EVIL[:40], text=EVIL[:20])
        h = self.html(*blocks)
        self.assertNotIn("<script", h.lower())
        self.assertNotIn("foreignObject", h)
        self.assertNotIn(" style=", h)
        self.assertNotIn("href=", h)
        self.assertIn("&lt;script&gt;", h)
        self.assertIn("&quot;", h)

    def test_numbers_are_formatted_by_the_renderer(self):
        h = self.html({"type": "spark", "label": "l", "values": [0.1 + 0.2, 1 / 3, 2]})
        for pt in re.search(r'points="([^"]+)"', h).group(1).split():
            for part in pt.split(","):
                self.assertLessEqual(len(part.partition(".")[2]), 2, pt)

    def test_old_figures_still_render(self):
        h = self.html({"type": "figures", "items": [
            {"label": "l", "value": "v", "context": "c", "tone": "good"}]})
        self.assertIn('class="fig tone-good"', h)
        self.assertNotIn("fig-delta", h)
        h = self.html({"type": "figures", "items": [
            {"label": "l", "value": "v", "delta": {"text": "+1", "dir": "up"}}]})
        self.assertIn("fig-delta", h)
        self.assertIn("\u25b2", h)

    def test_sample_has_charts_and_stays_in_budget(self):
        kinds = {b["type"] for sc in sample.CARDS["numbers"]["screens"] for b in sc["blocks"]}
        self.assertTrue({"quotes", "bars", "spark"} <= kinds)


class TestSourceChips(unittest.TestCase):
    """D54: source links collect into one Sources strip."""

    def screen(self, *blocks):
        c = check(one(*blocks))
        sc = c.screens[0]
        # the same call the renderer makes
        kept, sources, attach = site.group_sources(list(sc.blocks))
        return kept, sources, attach

    def page(self, *blocks):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "edition.json").write_text(json.dumps({
                "title": "T", "date": "2026-01-01", "built_at": "2026-01-01T06:00:00",
                "channels": [{"id": "a", "title": "A", "accent": "blue", "status": "ok",
                              "error": None, "stale_since": None}]}))
            (d / "a.json").write_text(json.dumps(one(*blocks)))
            return site.render(d, Path(site.__file__).parent / "theme" / "default")["a-1.html"]

    T1 = {"type": "text", "text": "First paragraph."}
    T2 = {"type": "text", "text": "Second paragraph."}

    def L(self, text, n):
        return {"type": "link", "text": text, "url": f"https://example.com/{n}"}

    def test_grouping_order_numbers_and_strip_position(self):
        h = self.page(self.T1, self.L("Source: NPR", 1), self.T2,
                      self.L("source:BBC", 2), {"type": "text", "text": "Tail."})
        self.assertEqual(h.count('class="b-sources"'), 1)
        self.assertLess(h.index("Tail."), h.index('class="b-sources"'))
        self.assertLess(h.index('<span class="src-n">1</span> NPR'),
                        h.index('<span class="src-n">2</span> BBC'))
        self.assertIn('First paragraph.<sup class="src-mark">[1]</sup>', h)
        self.assertIn('Second paragraph.<sup class="src-mark">[2]</sup>', h)
        self.assertNotIn("Source:", h)
        self.assertNotIn('class="src"', h)

    def test_single_source_has_no_numbers(self):
        h = self.page(self.T1, self.L("Source: NPR", 1), self.T2)
        self.assertIn(">NPR</a>", h)
        self.assertNotIn("src-n", h)
        self.assertNotIn("src-mark", h)

    def test_duplicate_hrefs_merge(self):
        h = self.page(self.T1, self.L("NPR", 1), self.T2, self.L("NPR again", 1),
                      self.L("Other", 2), {"type": "text", "text": "Tail."})
        self.assertEqual(h.count('class="src-chip"'), 2)
        self.assertIn('First paragraph.<sup class="src-mark">[1]</sup>', h)
        self.assertIn('Second paragraph.<sup class="src-mark">[1]</sup>', h)

    def test_closing_short_button_stays_a_button_above_it_the_strip(self):
        h = self.page(self.T1, self.L("Source: NPR", 1), self.L("Read", 9))
        self.assertIn('class="btn"', h)
        self.assertLess(h.index('class="b-sources"'), h.index('class="btn"'))
        self.assertEqual(h.count("src-chip"), 1)

    def test_list_row_links_unaffected(self):
        h = self.page({"type": "list", "items": [{"text": "x", "url": "https://example.com/1"}]})
        self.assertIn('class="row"', h)
        self.assertNotIn("b-sources", h)

    def test_hostile_label_is_escaped(self):
        h = self.page(self.T1, {"type": "link", "text": EVIL[:40], "url": "https://example.com/1"})
        self.assertNotIn("<script", h.lower())
        self.assertIn("&lt;script&gt;", h)

    def test_strip_prefix_only_when_leading(self):
        self.assertEqual(site._chip_label("Source: NPR"), "NPR")
        self.assertEqual(site._chip_label("SOURCE:  BBC"), "BBC")
        self.assertEqual(site._chip_label("Open source: docs"), "Open source: docs")
        self.assertEqual(site._chip_label("Source:"), "Source:")


class EditionCase(unittest.TestCase):
    """A scratch config home and state dir; env restored afterwards."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = Path(self.tmp.name)
        self.edir, self.state = t / "edition", t / "state"
        env = unittest.mock.patch.dict(os.environ, {
            "CURATED_DIGEST_EDITION_DIR": str(self.edir),
            "CURATED_DIGEST_STATE_DIR": str(self.state)})
        env.start()
        self.addCleanup(env.stop)

    def channel(self, cid, writer, **extra):
        import yaml
        (self.edir / "channels").mkdir(parents=True, exist_ok=True)
        d = {"id": cid, "title": cid.title(), "writer": writer, **extra}
        (self.edir / "channels" / f"{cid}.yaml").write_text(yaml.safe_dump(d))

    def edition(self, ids, **extra):
        import yaml
        self.edir.mkdir(parents=True, exist_ok=True)
        (self.edir / "edition.yaml").write_text(
            yaml.safe_dump({"title": "Test Edition", "channels": ids, **extra}))

    def file_channel(self, cid, obj=None, **extra):
        path = self.edir / f"{cid}.card.json"
        path.write_text(json.dumps(obj or good(cid)))
        self.channel(cid, {"type": "file", "path": path.name}, **extra)
        return path

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["edition", *argv])
        return rc, out.getvalue(), err.getvalue()

    def site_files(self, day):
        cfg, _ = channels.load()
        return site.render(build.editions_root(cfg) / day, channels.DEFAULT_THEME)


class TestConfig(EditionCase):
    def test_broken_channel_does_not_stop_others(self):
        self.edition(["a", "b", "c"])
        self.file_channel("a")
        (self.edir / "channels" / "b.yaml").write_text("id: b\ntitle: B\nwriter: {type: nope}\n")
        self.file_channel("c")
        cfg, errors = channels.load()
        self.assertEqual([c.id for c in cfg.channels], ["a", "c"])
        self.assertEqual(len(errors), 1)
        self.assertIn("b.yaml", str(errors[0]))

    def test_load_errors(self):
        self.edition(["a"])
        cases = {
            "id mismatch": {"id": "zzz", "title": "A", "writer": {"type": "file", "path": "x"}},
            "bad id": {"id": "A B", "title": "A", "writer": {"type": "file", "path": "x"}},
            "unknown key": {"id": "a", "title": "A", "writer": {"type": "file", "path": "x"}, "zz": 1},
            "unknown writer key": {"id": "a", "title": "A", "writer": {"type": "file", "path": "x", "q": 1}},
            "unknown writer": {"id": "a", "title": "A", "writer": {"type": "model"}},
            "max_screens 7": {"id": "a", "title": "A", "writer": {"type": "file", "path": "x"}, "max_screens": 7},
            "bad accent": {"id": "a", "title": "A", "writer": {"type": "file", "path": "x"}, "accent": "accent-9"},
            "unknown accent": {"id": "a", "title": "A", "writer": {"type": "file", "path": "x"}, "accent": "chartreuse"},
            "bad timeout": {"id": "a", "title": "A", "writer": {"type": "shell", "command": "x", "timeout": 0}},
        }
        import yaml
        for name, d in cases.items():
            with self.subTest(name):
                (self.edir / "channels").mkdir(parents=True, exist_ok=True)
                (self.edir / "channels" / "a.yaml").write_text(yaml.safe_dump(d))
                cfg, errors = channels.load()
                self.assertEqual(len(errors), 1)

    def test_accent_declared_default_by_position_and_rejected(self):
        self.edition(["a", "b", "c"])
        self.file_channel("a")
        self.file_channel("b", accent="grey")
        self.file_channel("c")
        cfg, _ = channels.load()
        # Declared wins; otherwise the palette colour for the channel's position.
        self.assertEqual([c.accent for c in cfg.channels], ["blue", "grey", "green"])
        cfg2, _ = channels.load()
        self.assertEqual([c.accent for c in cfg2.channels], [c.accent for c in cfg.channels])
        self.assertEqual(len(channels.ACCENTS), 9)
        import yaml
        (self.edir / "channels" / "a.yaml").write_text(yaml.safe_dump(
            {"id": "a", "title": "A", "writer": {"type": "file", "path": "x"},
             "accent": "chartreuse"}))
        cfg3, errors = channels.load()
        self.assertEqual(len(errors), 1)
        self.assertIn("accent must be one of blue", str(errors[0]))

    def test_legacy_accent_tokens_load_as_palette_names(self):
        self.edition(["a", "b"])
        self.file_channel("a", accent="accent-3")
        self.file_channel("b", accent="accent-8")
        cfg, errors = channels.load()
        self.assertEqual(errors, [])
        self.assertEqual([c.accent for c in cfg.channels], ["green", "magenta"])

    def test_long_date_is_locale_independent(self):
        self.assertEqual(site._long_date("2026-12-12"), "Saturday 12 December")
        self.assertEqual(site._long_date("2026-01-05"), "Monday 5 January")

    def test_link_block_is_compact_unless_short_and_last(self):
        c = card.validate(one({"type": "link", "text": "Source: thermostat log",
                               "url": "https://h.example/a"}), channel_id="a", max_screens=3)
        b = c.screens[0].blocks[0]
        self.assertIn('class="src"', site.render_block(b))
        short = card.validate(one({"type": "link", "text": "Read", "url": "https://h.example/a"}),
                              channel_id="a", max_screens=3).screens[0].blocks[0]
        self.assertIn('class="btn"', site.render_block(short, last=True))
        self.assertIn('class="src"', site.render_block(short, last=False))

    def test_lead_flag_and_tile_count_class(self):
        # D53: `lead` is a validated boolean; the home list carries tiles-n-<count>.
        self.edition(["a", "b"])
        self.file_channel("a", lead=True)
        self.file_channel("b")
        cfg, errors = channels.load()
        self.assertEqual(errors, [])
        self.assertEqual([c.lead for c in cfg.channels], [True, False])
        build.build("2026-01-02")
        idx = self.site_files("2026-01-02")["index.html"]
        self.assertIn('<a class="lead tile-blue" href="a-1.html">', idx)   # D64
        self.assertIn('<a class="row tile-teal" href="b-1.html">', idx)
        self.assertIn('<main class="tiles tiles-n-2">', idx)
        self.file_channel("a", lead="yes")
        cfg, errors = channels.load()
        self.assertEqual(len(errors), 1)
        self.assertIn("lead must be true or false", str(errors[0]))

    def test_accent_is_a_class_on_tile_and_body_and_legacy_tokens_map(self):
        self.edition(["a", "b"])
        self.file_channel("a", accent="purple")
        self.file_channel("b")
        build.build("2026-01-02")
        files = self.site_files("2026-01-02")
        self.assertIn('class="row tile-purple"', files["index.html"])
        self.assertIn('class="row tile-teal"', files["index.html"])
        self.assertIn("<body class=\"page-screen accent-purple\">", files["a-1.html"])
        self.assertEqual(site._accent({"accent": "accent-3"}), "green")
        self.assertEqual(site._accent({"accent": 'x" onclick="y'}), "blue")

    def test_edition_yaml_unknown_key_is_fatal(self):
        self.edition(["a"], bogus=1)
        cfg, errors = channels.load()
        self.assertIsNone(cfg)
        self.assertEqual(len(errors), 1)

    def test_defaults(self):
        self.edition(["a", "b"])
        self.file_channel("a")
        self.file_channel("b")
        cfg, errors = channels.load()
        self.assertEqual([c.accent for c in cfg.channels], ["blue", "teal"])
        self.assertEqual(cfg.channels[0].max_screens, 3)
        self.assertEqual(cfg.site_dir, self.state / "edition" / "site")
        self.assertEqual(cfg.theme, channels.DEFAULT_THEME)


class TestBuild(EditionCase):
    def test_ok_edition_stores_cards_and_manifest(self):
        self.edition(["a", "b"])
        self.file_channel("a")
        self.file_channel("b")
        s = build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 30))
        self.assertEqual((s["ok"], s["stale"], s["unavailable"], s["errors"]),
                         (["a", "b"], [], [], {}))
        day = self.state / "edition" / "editions" / "2026-01-02"
        self.assertTrue((day / "a.json").is_file())
        m = json.loads((day / "edition.json").read_text())
        self.assertEqual(m["date"], "2026-01-02")
        self.assertEqual([c["status"] for c in m["channels"]], ["ok", "ok"])
        self.assertTrue(m["built_at"].startswith("2026-01-02T05:30"))

    def test_failing_writer_is_stale_then_unavailable(self):
        self.edition(["a", "b"])
        path = self.file_channel("a")
        self.file_channel("b")
        build.build("2026-01-01")
        path.write_text("{broken")                           # a now fails
        s = build.build("2026-01-02")
        self.assertEqual((s["ok"], s["stale"]), (["b"], ["a"]))
        self.assertIn("a", s["errors"])
        m = json.loads((self.state / "edition/editions/2026-01-02/edition.json").read_text())
        a = m["channels"][0]
        self.assertEqual((a["status"], a["stale_since"]), ("stale", "2026-01-01"))
        self.assertTrue(a["error"])
        # Still failing the next day: it keeps the original date.
        build.build("2026-01-03")
        m = json.loads((self.state / "edition/editions/2026-01-03/edition.json").read_text())
        self.assertEqual(m["channels"][0]["stale_since"], "2026-01-01")
        # A channel that never worked is unavailable, and others still build.
        self.edition(["a", "b", "n"])
        self.channel("n", {"type": "file", "path": "missing.json"})
        s = build.build("2026-01-04")
        self.assertEqual(s["unavailable"], ["n"])
        self.assertEqual(s["ok"], ["b"])

    def test_stale_and_unavailable_are_visible_on_the_page(self):
        self.edition(["a", "n"])
        path = self.file_channel("a")
        self.channel("n", {"type": "file", "path": "missing.json"})
        build.build("2026-01-01")
        path.unlink()
        build.build("2026-01-02")
        files = self.site_files("2026-01-02")
        self.assertIn("Not updated since 2026-01-01", files["index.html"])
        self.assertIn("Unavailable", files["index.html"])
        self.assertIn("Not updated since 2026-01-01", files["a-1.html"])
        self.assertNotIn("n-1.html", files)
        self.assertNotIn('href="n-1.html"', files["index.html"])

    def test_invalid_card_is_rejected_not_stored(self):
        self.edition(["a"])
        self.file_channel("a", good("a", screens=4))         # over max_screens 3
        s = build.build("2026-01-01")
        self.assertEqual(s["unavailable"], ["a"])
        self.assertFalse((self.state / "edition/editions/2026-01-01/a.json").exists())

    def sit_out_edition(self, ids=("a", "b"), out=("a",), reason="No events today"):
        self.edition(list(ids))
        paths = {}
        for cid in ids:
            paths[cid] = self.file_channel(cid, fresh_sit(cid, reason) if cid in out else good(cid))
        return paths

    def test_sit_out_is_its_own_status_with_a_reason(self):
        """D63: explicit and validated, not a failure."""
        self.sit_out_edition()
        s = build.build("2026-01-02")
        self.assertEqual((s["ok"], s["sat_out"], s["stale"], s["unavailable"], s["errors"]),
                         (["b"], ["a"], [], [], {}))
        self.assertEqual(s["sat_out_reasons"], {"a": "No events today"})
        day = self.state / "edition/editions/2026-01-02"
        m = json.loads((day / "edition.json").read_text())
        a = m["channels"][0]
        self.assertEqual((a["status"], a["reason"], a["error"]), ("sat_out", "No events today", None))
        self.assertNotIn("reason", m["channels"][1])
        # The decision is stored as the channel's card, so a re-render reads it.
        stored = json.loads((day / "a.json").read_text())
        self.assertEqual(set(stored), {"channel", "generated_at", "sit_out"})
        self.assertEqual((stored["channel"], stored["sit_out"]), ("a", "No events today"))

    def test_a_stale_or_future_sit_out_is_a_failure_not_a_quiet_day(self):
        """R36: a writer stuck on an old sit-out card must not look like a quiet
        day. The stamp must be from this build (26h back, 10 min ahead)."""
        now = datetime(2026, 1, 2, 5, 30, tzinfo=timezone.utc)
        self.edition(["a"])
        path = self.file_channel("a", good("a"))
        build.build("2026-01-01", now=now - timedelta(days=1))          # a real card
        for label, delta, ok in (("26h old", timedelta(hours=-26), True),
                                 ("over 26h old", timedelta(hours=-26, minutes=-1), False),
                                 ("10 min ahead", timedelta(minutes=10), True),
                                 ("over 10 min ahead", timedelta(minutes=11), False),
                                 ("days old", timedelta(days=-30), False)):
            with self.subTest(label):
                path.write_text(json.dumps(fresh_sit("a", now=now + delta)))
                s = build.build("2026-01-02", now=now)
                if ok:
                    self.assertEqual((s["sat_out"], s["stale"]), (["a"], []))
                else:
                    self.assertEqual((s["sat_out"], s["stale"]), ([], ["a"]))
                    self.assertIn("not from this build", s["errors"]["a"])
                    m = json.loads((self.state / "edition/editions/2026-01-02/edition.json").read_text())
                    self.assertEqual(m["channels"][0]["status"], "stale")
                    self.assertNotIn("reason", m["channels"][0])
                    stored = json.loads((self.state / "edition/editions/2026-01-02/a.json").read_text())
                    self.assertIn("tile", stored)           # yesterday's real card

    def test_a_stale_sit_out_with_no_earlier_card_is_unavailable(self):
        self.edition(["a"])
        self.file_channel("a", sit("a"))                    # stamped 2026-01-01
        s = build.build("2026-01-02", now=datetime(2026, 1, 3, 12, 0))
        self.assertEqual((s["unavailable"], s["sat_out"]), (["a"], []))

    def test_sit_out_freshness_treats_naive_stamps_as_utc(self):
        self.edition(["a"])
        self.file_channel("a", sit("a", generated_at="2026-01-02T05:00:00"))
        s = build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 30, tzinfo=timezone.utc))
        self.assertEqual(s["sat_out"], ["a"])

    def test_sit_out_wins_over_a_placeholder(self):
        self.edition(["a"])
        self.file_channel("a", fresh_sit("a"), placeholder=True)
        build.build("2026-01-02")
        a = json.loads((self.state / "edition/editions/2026-01-02/edition.json").read_text())["channels"][0]
        self.assertEqual(a["status"], "sat_out")
        self.assertNotIn("placeholder", a)

    def test_a_failure_after_a_sit_out_falls_back_to_the_last_real_card(self):
        paths = self.sit_out_edition(out=())
        build.build("2026-01-01")                                    # real card
        paths["a"].write_text(json.dumps(fresh_sit("a")))
        s = build.build("2026-01-02")                                # sat out
        self.assertEqual(s["sat_out"], ["a"])
        paths["a"].write_text("{broken")
        s = build.build("2026-01-03")                                # failing
        self.assertEqual(s["stale"], ["a"])
        m = json.loads((self.state / "edition/editions/2026-01-03/edition.json").read_text())
        self.assertEqual((m["channels"][0]["status"], m["channels"][0]["stale_since"]),
                         ("stale", "2026-01-01"))
        stored = json.loads((self.state / "edition/editions/2026-01-03/a.json").read_text())
        self.assertIn("tile", stored)
        self.assertNotIn("sit_out", stored)

    def test_a_failure_with_only_sit_outs_before_it_is_unavailable(self):
        paths = self.sit_out_edition()
        build.build("2026-01-01")
        paths["a"].write_text("{broken")
        s = build.build("2026-01-02")
        self.assertEqual((s["unavailable"], s["stale"]), (["a"], []))

    def test_shell_writer(self):
        self.edition(["a"])
        script = self.edir / "w.py"
        script.write_text("import json,sys\nprint(json.dumps(%r))\n" % good("a"))
        self.channel("a", {"type": "shell", "command": f"{sys.executable} {script}"})
        self.assertEqual(build.build("2026-01-01")["ok"], ["a"])

    def test_shell_writer_failures(self):
        self.edition(["a"])
        for name, cmd, timeout in (
                ("exit", f"{sys.executable} -c 'import sys; sys.exit(3)'", 60),
                ("missing", "/nonexistent/binary", 60),
                ("timeout", f"{sys.executable} -c 'import time; time.sleep(5)'", 1),
                ("not json", f"{sys.executable} -c 'print(1)'", 60)):
            with self.subTest(name):
                self.channel("a", {"type": "shell", "command": cmd, "timeout": timeout})
                s = build.build("2026-01-01")
                self.assertEqual(s["unavailable"], ["a"])

    def test_shell_writer_environment_is_scrubbed(self):
        self.edition(["a"])
        script = self.edir / "env.py"
        script.write_text(
            "import json, os\n"
            f"c = {good('a')!r}\n"
            "c['tile']['fact'] = os.environ.get('MY_API_SECRET', 'absent') + '|' + "
            "os.environ.get('CURATED_DIGEST_EDITION_DIR', 'unset')\n"
            "print(json.dumps(c))\n")
        self.channel("a", {"type": "shell", "command": f"{sys.executable} {script}"})
        with unittest.mock.patch.dict(os.environ, {"MY_API_SECRET": "hunter2"}):
            build.build("2026-01-01")
        c = json.loads((self.state / "edition/editions/2026-01-01/a.json").read_text())
        self.assertEqual(c["tile"]["fact"], f"absent|{self.edir}")


class TestSite(EditionCase):
    def make(self, ids=("a", "b"), screens=(2, 1)):
        self.edition(list(ids))
        for cid, n in zip(ids, screens):
            self.file_channel(cid, good(cid, screens=n))
        build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 30))
        return self.site_files("2026-01-02")

    def test_index(self):
        files = self.make()
        idx = files["index.html"]
        self.assertIn("Built Fri 05:30 \u00b7 2 of 2 cards OK", idx)
        self.assertIn("2026-01-02", idx)
        self.assertLess(idx.index("a-1.html"), idx.index("b-1.html"))
        self.assertRegex(idx, r'<a class="row tile-blue" href="a-1.html">')
        self.assertIn('name="viewport"', idx)
        self.assertEqual(set(files), {"index.html", "a-1.html", "a-2.html", "b-1.html",
                                      "end.html", "theme.css", "manifest.webmanifest",
                                      "icon.svg"})

    def test_nav_chain_is_complete(self):
        files = self.make()
        chain = ["a-1.html", "a-2.html", "b-1.html"]
        nav = {}
        for name in chain:
            body = files[name]
            m = re.search(r'<nav class="(nav[^"]*)">(?:<a class="nav-back" href="([^"]+)">Back</a>)?'
                          r'<a class="nav-home" href="index.html">Home</a>'
                          r'<a class="nav-next" href="([^"]+)">([^<]*)</a></nav>', body)
            self.assertIsNotNone(m, name)
            nav[name] = (m.group(2), m.group(3), m.group(4), m.group(1))
            # The page count is in the header band only.
            self.assertEqual(body.count("nav-pos"), 0)
            self.assertEqual(len(re.findall(r">\d / \d<", body)), 1)
        # First screens: no Back (it would duplicate Home), two-button bar.
        self.assertEqual(nav["a-1.html"], (None, "a-2.html", "Next", "nav nav-2"))
        self.assertEqual(nav["a-2.html"], ("a-1.html", "b-1.html", "B \u203a", "nav"))
        self.assertEqual(nav["b-1.html"], (None, "end.html", "End", "nav nav-2"))
        self.assertIn('<p class="screen-page">2 / 2</p>', files["a-2.html"])
        # Walk home -> end following only Next links.
        seen = []
        here = re.search(r'<a class="row [^"]*" href="([^"]+)"', files["index.html"]).group(1)
        while here != "end.html":
            seen.append(here)
            here = nav[here][1]
        self.assertEqual(seen, chain)
        self.assertIn("End of edition", files["end.html"])
        self.assertIn('href="index.html"', files["end.html"])

    def test_next_skips_unavailable_channel(self):
        self.edition(["a", "n", "b"])
        self.file_channel("a", good("a", screens=1))
        self.channel("n", {"type": "file", "path": "missing.json"})
        self.file_channel("b", good("b", screens=1))
        build.build("2026-01-02")
        files = self.site_files("2026-01-02")
        self.assertIn('href="b-1.html">B \u203a', files["a-1.html"])

    def test_escaping_and_no_raw_script(self):
        text = {"type": "text", "text": EVIL}
        evil = {
            "channel": "a", "generated_at": "2026-01-01T06:00:00Z",
            "tile": {"fact": EVIL, "detail": EVIL},
            "screens": [{"title": EVIL, "blocks": [
                {"type": "heading", "text": EVIL}, text,
                {"type": "list", "items": [EVIL, {"text": EVIL, "url": 'https://x.test/?q="><script>'}]},
                {"type": "figures", "items": [{"label": EVIL, "value": EVIL, "context": EVIL}]},
                {"type": "table", "columns": [EVIL], "rows": [[EVIL]]},
                {"type": "quote", "text": EVIL, "source": EVIL},
                {"type": "link", "text": EVIL, "url": 'https://x.test/"onmouseover="x'},
            ]}]}
        self.edition(["a"])
        self.file_channel("a", evil)
        self.assertEqual(build.build("2026-01-01")["ok"], ["a"])
        files = self.site_files("2026-01-01")
        for name, body in files.items():
            if name.endswith(".html"):
                with self.subTest(name):
                    self.assertNotIn("<script", body.lower())
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;", files["a-1.html"])
        self.assertNotIn('"onmouseover="', files["a-1.html"])

    def test_javascript_url_never_reaches_a_page(self):
        self.edition(["a"])
        bad = one({"type": "link", "text": "x", "url": "javascript:alert(1)"})
        self.file_channel("a", bad)
        self.assertEqual(build.build("2026-01-01")["unavailable"], ["a"])
        # A hand-edited stored card is re-checked by the renderer too.
        item = unittest.mock.Mock(text="x", url="javascript:alert(1)")
        self.assertEqual(site._row(item), '<span class="row">x</span>')
        link = card.Link(text="x", url="javascript:alert(1)")
        self.assertEqual(site.render_block(link),
                         '<p class="b-link"><span class="btn">x</span></p>')

    def test_render_with_other_theme_runs_no_writer(self):
        self.make()
        theme = Path(self.tmp.name) / "theme"
        theme.mkdir()
        (theme / "home.html").write_text("ALT-HOME $title $tiles")
        (theme / "screen.html").write_text("ALT-SCREEN $screen $blocks $nav")
        (theme / "end.html").write_text("ALT-END $date")
        (theme / "theme.css").write_text("/* alt */")
        out = Path(self.tmp.name) / "out"
        with unittest.mock.patch.object(channels.ShellWriter, "run") as shell, \
                unittest.mock.patch.object(channels.FileWriter, "run") as filew:
            rc, stdout, _ = self.run_cli("render", "--theme", str(theme), "--out", str(out))
        self.assertEqual(rc, 0)
        shell.assert_not_called()
        filew.assert_not_called()
        self.assertTrue((out / "index.html").read_text().startswith("ALT-HOME"))
        self.assertIn("ALT-SCREEN", (out / "a-1.html").read_text())
        self.assertEqual((out / "theme.css").read_text(), "/* alt */")

    def test_theme_with_unknown_placeholder_fails_cleanly(self):
        self.make()
        theme = Path(self.tmp.name) / "theme"
        theme.mkdir()
        for n in site.SKELETONS:
            (theme / n).write_text("$nope")
        (theme / "theme.css").write_text("")
        rc, _, err = self.run_cli("render", "--theme", str(theme),
                                  "--out", str(Path(self.tmp.name) / "o"))
        self.assertEqual(rc, 2)
        self.assertIn("home.html", err)

    def test_default_theme_is_self_contained(self):
        files = self.make()
        for name, body in files.items():
            # The SVG namespace uri is an identifier, not a request.
            body = body.replace('xmlns="http://www.w3.org/2000/svg"', "")
            self.assertNotRegex(body, r"(?i)https?://|@import|url\(")
            self.assertNotIn("<script", body.lower())
        css = re.sub(r"/\*.*?\*/", "", files["theme.css"], flags=re.S)
        for banned in ("transition", "animation", "gradient", "shadow", ":hover"):
            self.assertNotIn(banned, css)


    # D50 and the device rules of the default theme (a 412px portrait colour
    # paper-like display).
    def test_manifest_and_head_on_every_page(self):
        files = self.make()
        m = json.loads(files["manifest.webmanifest"])
        self.assertEqual(m["name"], "Test Edition")
        self.assertEqual(m["display"], "standalone")
        self.assertEqual(m["start_url"], "index.html")
        self.assertFalse(m["start_url"].startswith(("/", "http")))
        self.assertIn(m["icons"][0]["src"], files)
        self.assertTrue(files["icon.svg"].startswith("<svg"))
        for name, body in files.items():
            if name.endswith(".html"):
                with self.subTest(name):
                    self.assertIn('<link rel="manifest" href="manifest.webmanifest">', body)
                    self.assertRegex(body, r'<meta name="theme-color" content="#[0-9a-f]{6}">')

    def test_manifest_title_is_json_not_markup(self):
        self.edition(["a"])
        (self.edir / "edition.yaml").write_text(
            'title: "Evil \\" <script>x</script>"\nchannels: [a]\n')
        self.file_channel("a", good("a", screens=1))
        build.build("2026-01-02")
        files = self.site_files("2026-01-02")
        self.assertEqual(json.loads(files["manifest.webmanifest"])["name"],
                         'Evil " <script>x</script>')
        self.assertNotIn("<script>x", files["index.html"])

    def test_ask_answers_are_one_row_list(self):
        for n in (1, 2, 4):
            answers = [{"id": f"a{i}", "label": f"Answer {i}"} for i in range(n)]
            c = card.loads(json.dumps(one({"type": "ask", "id": "q", "text": "Q?",
                                           "answers": answers})),
                           channel_id="a", max_screens=3)
            out = site.render_block(c.screens[0].blocks[0], answers_base="/a",
                                    state=("open", "0" * 32))
            with self.subTest(n=n):
                self.assertIn(f'<ul class="ask-answers ask-n-{n}">', out)
                self.assertEqual(out.count('<li><a class="ask-answer'), n)

    # D52: theme v3.
    def test_linked_list_row_is_one_anchor_around_the_whole_row(self):
        c = card.validate(one({"type": "list", "items": [
            {"text": "A long headline that wraps <b>twice</b>", "url": "https://h.example/x"},
            {"text": "no link"}]}), channel_id="a", max_screens=3)
        out = site.render_block(c.screens[0].blocks[0])
        self.assertIn('<li><a class="row" href="https://h.example/x" '
                      'rel="noopener noreferrer">A long headline that wraps '
                      '&lt;b&gt;twice&lt;/b&gt;</a></li>', out)
        self.assertEqual(out.count("<a "), 1)
        self.assertNotIn("<b>", out)

    def test_duplicate_first_heading_is_dropped(self):
        for head, shown in (("  s1 ", False), ("Other", True)):
            d = one({"type": "heading", "text": head}, {"type": "text", "text": "body"},
                    title="S1")
            self.edition(["a"])
            self.file_channel("a", d)
            build.build("2026-01-02")
            page = self.site_files("2026-01-02")["a-1.html"]
            with self.subTest(head=head):
                self.assertEqual("b-heading" in page, shown)
                self.assertIn("body", page)

    def _page(self, *blocks, title="S1"):
        self.edition(["a"])
        self.file_channel("a", one(*blocks, title=title))
        build.build("2026-01-02")
        return self.site_files("2026-01-02")["a-1.html"]

    def test_screen_title_repeating_channel_is_dropped(self):
        text = {"type": "text", "text": "body"}
        for title in ("A", " a ", "A today", "A Today", "Today"):
            with self.subTest(title=title):
                page = self._page(text, title=title)
                # No heading to promote: the one h1 falls back to the channel title.
                self.assertEqual(page.count("<h1"), 1)
                self.assertIn('<h1 class="screen-title">A</h1>', page)
        # Not redundant: kept as the one h1.
        self.assertIn('<h1 class="screen-title">Weekly</h1>', self._page(text, title="Weekly"))
        self.assertIn("<h1", self._page(text, title="A tomorrow"))

    def test_leading_heading_is_promoted_when_title_dropped(self):
        page = self._page({"type": "heading", "text": "The conclusion"},
                          {"type": "text", "text": "body"}, title="A today")
        self.assertIn('<h1 class="screen-title">The conclusion</h1>', page)
        self.assertNotIn("b-heading", page)
        # A later heading stays a sub-heading.
        page = self._page({"type": "text", "text": "x"},
                          {"type": "heading", "text": "Later"}, title="A")
        self.assertIn('<h2 class="b-heading">Later</h2>', page)
        self.assertIn('<h1 class="screen-title">A</h1>', page)

    def test_list_next_to_ask_is_neutral_and_uniform_tone_is_dropped(self):
        ask = {"type": "ask", "id": "q", "text": "Q?",
               "answers": [{"id": "y", "label": "Yes"}]}
        lst = {"type": "list", "items": [{"text": "x", "tone": "warn"}, {"text": "y"}]}
        self.assertNotIn("tone-", self._page(lst, ask))
        self.assertIn("tone-warn", self._page(lst))
        same = {"type": "list", "items": [{"text": "x", "tone": "good"},
                                          {"text": "y", "tone": "good"}]}
        self.assertNotIn("tone-", self._page(same))

    def test_info_row_has_no_stamp_and_warn_keeps_one(self):
        self.edition(["a", "b", "c"])
        for cid, tone in (("a", "info"), ("b", "warn"), ("c", None)):
            d = good(cid, screens=1)
            if tone:
                d["tile"]["tone"] = tone
            self.file_channel(cid, d)
        build.build("2026-01-02")
        files = self.site_files("2026-01-02")
        idx = files["index.html"]
        self.assertNotIn("tone-info", idx)
        # D64: the index shows name and fact only; the detail line is the lead's.
        self.assertNotIn("tile-detail", idx)
        self.assertNotIn("more", idx)
        self.assertEqual(idx.count("tone-warn"), 1)
        self.assertRegex(idx, r'<a class="row tile-blue" href="a-1.html">')
        self.assertIn('<a class="row tile-teal tone-warn" href="b-1.html">', idx)
        css = re.sub(r"/\*.*?\*/", "", files["theme.css"], flags=re.S)
        self.assertNotIn('content: "i"', css)
        self.assertIn('.tone-warn .row-name::before, .lead.tone-warn .lead-tag::before { content: "!"; }', css)

    def test_stylesheet_url_carries_content_hash(self):
        """D62: every page links theme.css?v=<hash of the css>, so a cached older
        stylesheet is never paired with new pages."""
        import hashlib
        files = self.make()
        v = hashlib.sha256(files["theme.css"].encode()).hexdigest()[:10]
        for name, page in files.items():
            if name.endswith(".html"):
                self.assertIn(f'href="theme.css?v={v}"', page, name)
                self.assertNotIn('href="theme.css"', page, name)

    def test_attention_is_a_stamp_not_a_fill_or_a_border(self):
        """D64: attention is a white stamp with black ink beside the name, and
        nothing else: no block or row fill, no thick black border."""
        css = re.sub(r"/\*.*?\*/", "", self.make()["theme.css"], flags=re.S)
        for tone in ("good", "warn", "bad"):
            self.assertNotIn(f"--tone-{tone}", css)
            for m in re.finditer(r"([^}]*tone-%s[^{}]*)\{([^}]*)\}" % tone, css):
                if "::before" not in m.group(1) and re.search(r"\.(row|lead)\b", m.group(1)):
                    self.assertNotIn("background", m.group(2))
                    self.assertNotIn("border", m.group(2))
        stamp = re.search(r"\.tone-good \.row-name::before[^{]*\{([^}]*)\}", css).group(1)
        for want in ("background: var(--paper)", "color: var(--ink)", "padding: 1px 4px", "line-height: 1", "font-weight: 900"):
            self.assertIn(want, stamp)
        self.assertNotIn("--attention-border", css)

    def fresh(self, day="2026-01-02"):
        """The freshness line of the stored edition, as the page shows it."""
        idx = self.site_files(day)["index.html"]
        m = re.search(r'<p class="(freshness[^"]*)">([^<]*)</p>', idx)
        return m.group(1), m.group(2)

    def test_sat_out_channel_leaves_no_trace_on_the_edition(self):
        """D63: no tile, no pages, no end-page chip, no prev/next link, and it
        is not counted as broken or in the denominator."""
        self.edition(["a", "s", "b"], answers_url="/m/a", end={"feedback": True})
        self.file_channel("a", good("a", screens=1))
        self.file_channel("s", fresh_sit("s", now=BUILD_AT))
        self.file_channel("b", good("b", screens=1))
        build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 30))
        cfg, _ = channels.load()
        files = site.render(build.editions_root(cfg) / "2026-01-02", channels.DEFAULT_THEME,
                            answers_base="/m/a", end_feedback=True,
                            token_for=lambda d, c, ask: ("open", "0" * 32))
        idx = files["index.html"]
        self.assertEqual(set(files), {"index.html", "a-1.html", "b-1.html", "end.html",
                                      "theme.css", "manifest.webmanifest", "icon.svg"})
        self.assertNotIn("s-1.html", idx)
        self.assertNotIn(">S<", idx)
        self.assertIn("2 of 2 cards OK", idx)
        self.assertNotIn("not up to date", idx)
        self.assertIn('<main class="tiles tiles-n-2">', idx)
        self.assertIn('href="b-1.html">B \u203a', files["a-1.html"])
        self.assertNotIn("s-1.html", files["b-1.html"])
        self.assertNotRegex(files["end.html"], r"/0{32}/s\b")
        self.assertRegex(files["end.html"], r"/0{32}/b\b")

    def test_sat_out_is_not_a_broken_card(self):
        self.edition(["a", "b"])
        self.file_channel("a", fresh_sit("a", now=BUILD_AT))
        self.file_channel("b")
        build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 30))
        self.assertEqual(self.fresh(), ("freshness", "Built Fri 05:30 \u00b7 1 of 1 cards OK"))
        self.assertFalse(site._not_ok({"status": "sat_out", "placeholder": True}))
        self.assertTrue(site._not_ok({"status": "stale"}))

    def test_a_real_failure_is_counted_beside_a_sit_out(self):
        self.edition(["a", "s", "b"])
        self.file_channel("a")
        self.file_channel("s", fresh_sit("s", now=BUILD_AT))
        self.channel("b", {"type": "file", "path": "missing.json"})
        build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 30))
        self.assertEqual(self.fresh()[1], "B failed \u00b7 built Fri 05:30")
        cfg, _ = channels.load()
        manifest = json.loads((build.editions_root(cfg) / "2026-01-02/edition.json").read_text())
        manifest["channels"] = [e for e in manifest["channels"] if e["status"] != "ok"]
        self.assertEqual(site.freshness(manifest)[1], False)
        # The older status paragraph counts against the channels on the edition (2).
        raw = (build.editions_root(cfg) / "2026-01-02/edition.json")
        theme = Path(self.tmp.name) / "theme"
        shutil.copytree(channels.DEFAULT_THEME, theme)
        home = (theme / "home.html").read_text().replace("$freshness", "$freshness$status")
        (theme / "home.html").write_text(home)
        self.assertIn("1 of 2 channels not up to date",
                      site.render(raw.parent, theme)["index.html"])

    def test_lead_channel_may_sit_out(self):
        self.edition(["a", "b"])
        self.file_channel("a", fresh_sit("a"), lead=True)
        self.file_channel("b")
        build.build("2026-01-02")
        idx = self.site_files("2026-01-02")["index.html"]
        self.assertNotIn('class="lead', idx)   # D64: no lead block, the index lists the rest
        self.assertIn('<a class="row tile-teal" href="b-1.html">', idx)
        self.assertIn("tiles-n-1", idx)

    def test_all_channels_sitting_out_still_renders(self):
        self.edition(["a", "b"])
        self.file_channel("a", fresh_sit("a", now=BUILD_AT))
        self.file_channel("b", fresh_sit("b", now=BUILD_AT))
        build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 30))
        files = self.site_files("2026-01-02")
        self.assertEqual(set(files), {"index.html", "end.html", "theme.css",
                                      "manifest.webmanifest", "icon.svg"})
        idx = files["index.html"]
        self.assertNotIn('class="row', idx)
        self.assertNotIn('class="lead', idx)
        self.assertIn("tiles-n-0", idx)
        self.assertIn("Built Fri 05:30", idx)
        self.assertNotIn("0 of 0", idx)

    def test_sat_out_manifest_needs_its_card(self):
        """R36: the manifest alone cannot hide a channel; the stored card must be
        a sit-out with the same reason, or the channel shows as unavailable."""
        for label, change in (("deleted", lambda p: p.unlink()),
                              ("a real card", lambda p: p.write_text(json.dumps(good("a")))),
                              ("another reason", lambda p: p.write_text(
                                  json.dumps(fresh_sit("a", "Different", now=BUILD_AT)))),
                              ("garbage", lambda p: p.write_text("{broken"))):
            with self.subTest(label):
                self.edition(["a", "b"])
                self.file_channel("a", fresh_sit("a", now=BUILD_AT))
                self.file_channel("b")
                build.build("2026-01-02", now=BUILD_AT)
                cfg, _ = channels.load()
                day = build.editions_root(cfg) / "2026-01-02"
                self.assertNotIn("Unavailable", self.site_files("2026-01-02")["index.html"])
                change(day / "a.json")
                files = site.render(day, channels.DEFAULT_THEME)
                self.assertIn("Unavailable", files["index.html"])
                self.assertIn("A failed", files["index.html"])
                self.assertNotIn("a-1.html", files)

    def test_a_card_that_says_sit_out_under_an_ok_manifest_is_unavailable(self):
        """R36: the manifest and the card must agree; a mismatch never looks quiet."""
        self.edition(["a", "b"])
        self.file_channel("a")
        self.file_channel("b")
        build.build("2026-01-02")
        cfg, _ = channels.load()
        day = build.editions_root(cfg) / "2026-01-02"
        (day / "a.json").write_text(json.dumps(fresh_sit("a")))
        files = site.render(day, channels.DEFAULT_THEME)
        self.assertIn("Unavailable", files["index.html"])
        self.assertNotIn("a-1.html", files)

    def test_freshness_line_all_ok(self):
        self.make()
        cls, text = self.fresh()
        self.assertEqual((cls, text), ("freshness", "Built Fri 05:30 \u00b7 2 of 2 cards OK"))

    def test_freshness_names_a_failed_card_in_the_warn_style(self):
        self.edition(["a", "b"])
        path = self.file_channel("a")
        self.file_channel("b")
        build.build("2026-01-01", now=datetime(2026, 1, 1, 5, 30))
        path.write_text("{broken")
        build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 30))
        self.assertEqual(self.fresh(), ("freshness freshness-warn", "A failed \u00b7 built Fri 05:30"))

    def test_freshness_counts_an_unavailable_card(self):
        self.edition(["a", "b"])
        self.file_channel("a", good("a"))
        self.channel("b", {"type": "file", "path": "missing.json"})
        build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 30))
        self.assertEqual(self.fresh(), ("freshness freshness-warn", "B failed \u00b7 built Fri 05:30"))

    def test_freshness_counts_a_placeholder_until_it_is_cleared(self):
        """D56: a channel flagged `placeholder` is not OK until a later step
        clears the flag in edition.json."""
        self.edition(["a", "b"])
        self.file_channel("a")
        self.file_channel("b", placeholder=True)
        build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 30))
        self.assertEqual(self.fresh()[1], "B failed \u00b7 built Fri 05:30")
        mf = self.state / "edition/editions/2026-01-02/edition.json"
        m = json.loads(mf.read_text())
        self.assertTrue(m["channels"][1]["placeholder"])
        self.assertNotIn("placeholder", m["channels"][0])
        del m["channels"][1]["placeholder"]
        mf.write_text(json.dumps(m))
        self.assertEqual(self.fresh(), ("freshness", "Built Fri 05:30 \u00b7 2 of 2 cards OK"))

    def test_placeholder_must_be_a_boolean(self):
        self.edition(["a"])
        self.file_channel("a", placeholder="yes")
        self.assertEqual(self.run_cli("check")[0], 1)

    def test_freshness_line_stays_short_and_is_escaped(self):
        def m(*bad, built="2026-01-03T05:16:00+00:00"):
            chans = [{"id": f"c{i}", "title": t, "status": "stale" if t in bad else "ok"}
                     for i, t in enumerate(["Briefing", "Desk", "House & gear", "Long reads",
                                            "Markets", "Fitness"])]
            return {"channels": chans, "built_at": built}
        # One failure is named, two or more are counted; the build time always stays.
        self.assertEqual(site.freshness(m("Desk")), ("Desk failed \u00b7 built Sat 05:16", False))
        self.assertEqual(site.freshness(m("Desk", "Fitness")),
                         ("2 cards failed \u00b7 built Sat 05:16", False))
        self.assertEqual(site.freshness(m("House & gear", "Long reads", "Markets"))[0],
                         "3 cards failed \u00b7 built Sat 05:16")
        # A name too long for one line is counted instead.
        long = m("Desk")
        long["channels"][1]["title"] = "A very long channel title"
        self.assertEqual(site.freshness(long)[0], "1 card failed \u00b7 built Sat 05:16")
        for bad in (["Briefing"], ["House & gear"], ["Desk", "Fitness"]):
            self.assertLessEqual(len("! " + site.freshness(m(*bad))[0]), site.FRESH_MAX_CHARS)
        # No build stamp: just the count. Day names are fixed English.
        self.assertEqual(site.freshness(m(built=None)), ("6 of 6 cards OK", True))
        self.assertEqual(site.freshness(m("Desk", built=None)), ("Desk failed", False))
        self.assertEqual(site.freshness(m())[0], "Built Sat 05:16 \u00b7 6 of 6 cards OK")
        evil = {"channels": [{"id": "x", "title": "<b>&", "status": "stale"}]}
        self.assertNotIn("<b>", self.page_home(evil))

    def page_home(self, manifest):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            manifest = {"title": "T", "date": "2026-01-01", "built_at": "2026-01-01T06:00:00",
                        **manifest}
            manifest["channels"] = [{"accent": "blue", "error": None, "stale_since": "2026-01-01",
                                     **c} for c in manifest["channels"]]
            (d / "edition.json").write_text(json.dumps(manifest))
            for c in manifest["channels"]:
                (d / f"{c['id']}.json").write_text(json.dumps(good(c["id"])))
            return site.render(d, channels.DEFAULT_THEME)["index.html"]

    def test_freshness_replaces_the_old_status_box_on_the_default_home(self):
        idx = self.page_home({"channels": [{"id": "a", "title": "A", "status": "stale"}]})
        self.assertIn("A failed \u00b7 built Thu 06:00", idx)
        self.assertNotIn("not up to date", idx)

    def test_tab_title_drops_a_repeated_segment(self):
        """D62: a screen titled like its channel gives "Desk - Morning edition",
        not "Desk - Desk - Morning edition"."""
        self.assertEqual(site._doc_title("Desk", "Desk", "Morning edition"), "Desk - Morning edition")
        self.assertEqual(site._doc_title(" desk", "Desk ", "Desk"), " desk")
        self.assertEqual(site._doc_title("Today", "Desk", "Morning edition"),
                         "Today - Desk - Morning edition")
        self.edition(["desk"])
        d = one({"type": "text", "text": "x"}, cid="desk", title="Desk")
        self.file_channel("desk", d, title="Desk")
        build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 30))
        page = self.site_files("2026-01-02")["desk-1.html"]
        self.assertIn("<title>Desk - Test Edition</title>", page)
        self.assertNotIn("Desk - Desk", page)

    def test_masthead_is_two_rows_date_then_freshness(self):
        """D62: the date and the freshness line are separate rows of one grid, so
        they cannot share a line or overlap on a 360px phone."""
        idx = self.make()["index.html"]
        self.assertRegex(idx, r'<header class="masthead">\s*<h1><time class="date"[^>]*>[^<]*</time></h1>'
                              r'\s*<p class="freshness">[^<]*</p>\s*</header>')
        css = re.sub(r"/\*.*?\*/", "", self.make()["theme.css"], flags=re.S)
        self.assertRegex(css, r"\.masthead \{[^}]*display: grid")
        self.assertRegex(css, r"\.masthead h1 \{[^}]*grid-row: 1")
        self.assertRegex(css, r"\.freshness \{[^}]*justify-self: start")

    def test_home_shows_long_date_and_keeps_iso_datetime(self):
        idx = self.make()["index.html"]
        self.assertIn('<time class="date" datetime="2026-01-02">Friday 2 January</time>', idx)
        self.assertEqual(site._long_date("not a date"), "not a date")

    def test_table_numeric_columns_are_marked(self):
        c = card.validate(one({"type": "table", "columns": ["Name", "Price", "Day"],
                               "rows": [["S&P", "705.29", "+0.3%"], ["Oil", "61.10", "-1.2%"]]}),
                          channel_id="a", max_screens=3)
        out = site.render_block(c.screens[0].blocks[0])
        self.assertIn('<th class="num">Price</th>', out)
        self.assertIn('<td class="num">+0.3%</td>', out)
        self.assertIn("<td>S&amp;P</td>", out)
        self.assertNotIn('<th class="num">Name', out)

    def test_toned_answer_and_list_row_render_classes(self):
        c = card.loads(json.dumps(one({"type": "ask", "id": "q", "text": "Q?", "answers": [
            {"id": "y", "label": "Yes", "tone": "good"}, {"id": "n", "label": "No"}]})),
            channel_id="a", max_screens=3)
        out = site.render_block(c.screens[0].blocks[0], answers_base="/a", state=("open", "0" * 32))
        self.assertIn('class="ask-answer tone-good"', out)

    def test_link_block_is_a_button_row(self):
        c = card.validate(one({"type": "link", "text": "Read", "url": "https://h.example/a"}),
                          channel_id="a", max_screens=3)
        out = site.render_block(c.screens[0].blocks[0])
        self.assertEqual(out, '<p class="b-link"><a class="btn" href="https://h.example/a" '
                              'rel="noopener noreferrer">Read</a></p>')

    def test_theme_css_device_rules(self):
        css = re.sub(r"/\*.*?\*/", "", self.make()["theme.css"], flags=re.S)
        # D55: nothing under 16px, in any rule or variable.
        for px in re.findall(r"font-size:\s*(\d+)px", css):
            self.assertGreaterEqual(int(px), 16)
        for name, px in re.findall(r"(--size-[a-z]+):\s*(\d+)px", css):
            self.assertGreaterEqual(int(px), 16, name)
        self.assertIn("--bottom-safe: 24px", css)
        self.assertIn("--side: 22px", css)
        self.assertRegex(css, r"--target:\s*(5[6-9]|[6-9]\d)px")
        self.assertIn("color: var(--ink)", css)
        self.assertIn("--ink: #000;", css)
        for grey in re.findall(r"color:\s*#([0-9a-fA-F]{3,6})", css):
            self.assertIn(grey.lower(), ("000", "000000"))

    def test_a_long_source_label_wraps_inside_its_chip(self):
        # A "Read: Author, Outlet, about 16 min" label overflowed the screen by 49px when
        # chips were nowrap (D55): the chip must wrap and never exceed its row.
        css = re.sub(r"/\*.*?\*/", "", self.make()["theme.css"], flags=re.S)
        chip = re.search(r"^\.src-chip \{(.*?)\}", css, flags=re.S | re.M).group(1)
        self.assertNotIn("nowrap", chip)
        self.assertIn("max-width: 100%", chip)

    def test_a_long_first_chip_stays_on_the_label_line(self):
        # The label never shrinks; the first chip may (its text wraps), so it is not
        # pushed below the label. Layout itself is checked in Chrome by the instance.
        label = "Read: A. Very Long Author Name, The Quarterly Review of Things, about 16 min"
        h = site.render_sources([card.Link(label, "https://h.example/a")])
        self.assertTrue(h.startswith('<div class="b-sources"><span class="src-label">Sources</span><a class="src-chip"'))
        css = re.sub(r"/\*.*?\*/", "", self.make()["theme.css"], flags=re.S)
        self.assertRegex(css, r"\.src-label \{[^}]*flex:\s*none")
        self.assertRegex(css, r"\.src-label \+ \.src-chip \{[^}]*max-width:\s*calc\(100% - \d+px\)")
        self.assertRegex(css, r"\.b-sources \{[^}]*gap:\s*8px 8px")

    def test_theme_css_dense_type_scale(self):
        # D55: dense reading text driven by custom properties an instance can tune.
        css = re.sub(r"/\*.*?\*/", "", self.make()["theme.css"], flags=re.S)
        var = lambda n: re.search(rf"{re.escape(n)}:\s*([\d.]+)(px)?;", css).group(1)
        self.assertTrue(17 <= float(var("--size-prose")) <= 18)
        self.assertTrue(1.3 <= float(var("--leading-prose")) <= 1.4)
        self.assertTrue(24 <= float(var("--size-title")) <= 26)
        self.assertLessEqual(float(var("--leading-title")), 1.2)
        self.assertTrue(18 <= float(var("--size-heading")) <= 20)
        self.assertTrue(10 <= float(var("--gap-block")) <= 12)
        self.assertLessEqual(float(var("--band-height")), 36)
        self.assertGreaterEqual(float(var("--pager-height")), 48)
        self.assertGreaterEqual(float(var("--chip-height")), 44)   # D54's value; a secondary target
        self.assertEqual(float(var("--size-chip")), float(var("--size-small")))
        self.assertGreaterEqual(float(var("--side")), 18)
        for name in ("--size-prose", "--leading-prose", "--size-title", "--size-heading", "--gap-block",
                     "--pager-height", "--band-height", "--chip-height", "--size-chip", "--leading-title"):
            self.assertIn(f"var({name})", css, name)  # used, not just declared


def _chrome():
    import shutil
    for c in (os.environ.get("CHROME"), "/opt/google/chrome/chrome",
              shutil.which("google-chrome"), shutil.which("chromium")):
        if c and os.access(c, os.X_OK):
            return c
    return None


def _content_bottom(png: bytes) -> int:
    """The last image row that is not near-white in a PNG screenshot (8-bit,
    non-interlaced, as Chrome writes it). Stdlib only."""
    import struct
    import zlib
    pos, idat, ihdr = 8, b"", None
    while pos < len(png):
        n, kind = struct.unpack(">I4s", png[pos:pos + 8])
        body = png[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    w, h, depth, ctype, _, _, interlace = ihdr
    assert depth == 8 and interlace == 0 and ctype in (2, 6), ihdr
    bpp = 3 if ctype == 2 else 4
    raw, stride, prev, last = zlib.decompress(idat), w * bpp, bytearray(w * bpp), 0
    for y in range(h):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b, c = prev[i], (prev[i - bpp] if i >= bpp else 0)
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        if any(line[x * bpp] < 245 for x in range(0, w, 2)):
            last = y
        prev = line
    return last


class TestHomeFit(EditionCase):
    """D56: 11 tiles (three attention tiles, a two-line lead) fit 412 x 714
    without scrolling, and the end page with ten answers does too."""
    NAMES = ["Briefing", "Today", "Desk", "AI", "News", "Markets", "Fitness",
             "House and gear", "Radar", "Night", "Long reads"]

    def build_eleven(self):
        ids = [n.lower().replace(" and ", "-").replace(" ", "-") for n in self.NAMES]
        self.edition(ids, answers_url="/m/a", end={"feedback": True})
        for cid, name in zip(ids, self.NAMES):
            tile = {"fact": f"{name} fact line goes here", }
            if name in ("Briefing", "Desk", "Fitness"):
                tile = {"fact": "Astra brings 3x usage; Belgian PM resigns over budget"
                        if name == "Briefing" else f"{name} needs a look today",
                        "detail": "2 need you", "tone": "warn"}
            self.file_channel(cid, good(cid, tile=tile), title=name,
                              **({"lead": True} if name == "Briefing" else {}))
        build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 16))
        cfg, _ = channels.load()
        return site.render(build.editions_root(cfg) / "2026-01-02", channels.DEFAULT_THEME,
                           answers_base="/m/a", end_feedback=True,
                           token_for=lambda day, cid, ask: ("open", "a" * 32))

    def test_index_facts_may_wrap_to_two_lines(self):
        css = self.build_eleven()["theme.css"]
        rule = re.search(r"\.row-body \.row-fact \{([^}]*)\}", css).group(1)
        self.assertIn("-webkit-line-clamp: 2", rule)
        self.assertNotIn("nowrap", rule)
        self.assertNotIn("tiles-n-", css)

    def test_freshness_style_rules(self):
        css = self.build_eleven()["theme.css"]
        rule = re.search(r"\.freshness \{([^}]*)\}", css).group(1)
        self.assertIn("font-size: var(--size-small)", rule)    # D62: 16px, its own row
        self.assertIn("grid-row: 2", rule)
        self.assertIn("font-weight: 400", rule)
        warn = re.search(r"\.freshness-warn \{([^}]*)\}", css).group(1)
        self.assertIn("2px dashed var(--ink)", warn)
        self.assertNotIn("background", warn)                    # white, not the attention border
        self.assertNotIn("masthead-title", self.build_eleven()["index.html"])

    def shot(self, name, html):
        import subprocess
        chrome = _chrome()
        if not chrome:
            self.skipTest("no Chrome to render with")
        d = Path(self.tmp.name) / "fit"
        d.mkdir(exist_ok=True)
        for n, text in self.build_eleven().items():
            (d / n).write_text(text)
        png = d / f"{name}.png"
        subprocess.run([chrome, "--headless", "--no-sandbox", "--hide-scrollbars",
                        "--window-size=412,714", f"--screenshot={png}",
                        (d / html).as_uri()], capture_output=True, timeout=60)
        return _content_bottom(png.read_bytes())

    def test_end_page_with_ten_answers_fits(self):
        self.assertIn("ask-grid", self.build_eleven()["end.html"])
        self.assertLessEqual(self.shot("end11", "end.html"), 714 - 24)


class TestPhoneFit(EditionCase):
    """D62: charts have a fixed rendered height, so a chart-heavy screen keeps its
    footer on the screen at both phone sizes; ten tiles show attention details.
    Skipped when no Chrome is installed."""
    SIZES = ((412, 714), (360, 740))

    def render_to(self, name, ids, files):
        d = Path(self.tmp.name) / name
        d.mkdir(exist_ok=True)
        for n, text in files.items():
            (d / n).write_text(text)
        return d

    def bottom(self, d, page, size):
        import subprocess
        chrome = _chrome()
        if not chrome:
            self.skipTest("no Chrome to render with")
        png = d / f"{page}-{size[0]}.png"
        subprocess.run([chrome, "--headless", "--no-sandbox", "--hide-scrollbars",
                        f"--window-size={size[0]},{size[1]}", f"--screenshot={png}",
                        (d / page).as_uri()], capture_output=True, timeout=60)
        return _content_bottom(png.read_bytes())

    def test_chart_heavy_screen_fits(self):
        card = good("fit", screens=1)
        card["screens"] = [{"title": "This week", "blocks": [
            {"type": "figures", "items": [
                {"label": "Sessions", "value": "4", "delta": {"text": "+1 vs usual", "dir": "up", "tone": "good"}},
                {"label": "Volume, kg", "value": "18.2k", "delta": {"text": "-6% vs usual", "dir": "down"}}]},
            {"type": "bars", "title": "Change vs last week", "unit": "%", "items": [
                {"label": "Squat", "value": 8, "text": "+8%", "tone": "good"},
                {"label": "Bench", "value": 2.5, "text": "+2.5%"},
                {"label": "Row", "value": -4, "text": "-4%"},
                {"label": "Press", "value": -9.5, "text": "-9.5%", "tone": "bad"}]},
            {"type": "spark", "label": "Resting heart rate", "text": "-6 bpm", "dir": "down",
             "tone": "good", "usual": 240, "x_start": "12 wk ago", "x_end": "this wk",
             "values": [75, 120, 180, 300, 460, 380, 250, 200, 140, 90, 120, 180]}]}]
        self.edition(["fit", "other"])
        self.file_channel("fit", card, title="Fitness")
        self.file_channel("other", good("other"), title="Other")
        build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 16))
        cfg, _ = channels.load()
        files = site.render(build.editions_root(cfg) / "2026-01-02", channels.DEFAULT_THEME)
        d = self.render_to("chartfit", None, files)
        for size in self.SIZES:
            with self.subTest(size=size):
                self.assertLessEqual(self.bottom(d, "fit-1.html", size), size[1] - 24)

    def test_quotes_panel_screen_fits(self):
        """D62: a screen that is only a five-row quotes panel fits 360 x 740 and
        412 x 714."""
        rows = [{"name": n, "value": v,
                 "changes": [{"label": "day", "text": "+0.4%", "dir": "up"},
                             {"label": "month", "text": "-2.1%", "dir": "down"}],
                 "spark": [4, 5, 3, 6, 5, 7]}
                for n, v in (("Northwind 100", "4,120.55"), ("Harbor Bond 10y", "3.82%"),
                             ("Lantern Gold", "1,984"), ("Tidewater Crude", "71.40"),
                             ("Fernlight Coin", "9,310"))]
        card = good("mk", screens=1)
        card["screens"] = [{"title": "Markets", "blocks": [{"type": "quotes", "items": rows}]}]
        self.edition(["mk"])
        self.file_channel("mk", card, title="Markets")
        build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 16))
        cfg, _ = channels.load()
        files = site.render(build.editions_root(cfg) / "2026-01-02", channels.DEFAULT_THEME)
        self.assertIn("(max-width: 380px)", files["theme.css"])
        d = self.render_to("quotes", None, files)
        for size in self.SIZES:
            with self.subTest(size=size):
                self.assertLessEqual(self.bottom(d, "mk-1.html", size), size[1] - 24)


class TestFrontPage(EditionCase):
    """D64: the home page is a lead block plus an index of the other channels."""

    def words(self, n, cid="a", per_screen=200):
        """A card of about n words over several screens (a screen is capped at 1400 characters)."""
        d = good(cid, screens=0)
        left, i = n, 0
        while left > 0:
            i += 1
            k = min(per_screen, left)
            d["screens"].append({"title": f"S{i}", "blocks": [{"type": "text", "text": " ".join(["word"] * k)}]})
            left -= k
        return d

    def front(self, specs, now=None):
        """specs: (id, card dict, extra channel keys). Returns the site files."""
        self.edition([cid for cid, _, _ in specs])
        for cid, card_, extra in specs:
            self.file_channel(cid, card_, title=cid.title(), **extra)
        build.build("2026-01-02", now=now or datetime(2026, 1, 2, 5, 30))
        return self.site_files("2026-01-02")

    def test_read_minutes_from_words_rounded_up_min_one(self):
        def stub(n, detail=None):
            body = cardmod_text(" ".join(["word"] * n))
            return card.Card("a", "2026-01-01T06:00:00Z", card.Tile("f", detail),
                             (card.Screen("", (body,)),))
        cardmod_text = card.Text
        for n, want in ((0, 1), (1, 1), (230, 1), (231, 2), (460, 2), (461, 3)):
            self.assertEqual(site.read_minutes(stub(n)), want, n)
        # structural fields (type, url, tone, dir) are not words; every text field is
        c = check(one({"type": "list", "items": [{"text": "one two", "url": "https://example.com/a",
                                                  "tone": "warn"}]},
                      {"type": "figures", "items": [{"label": "L abel", "value": "3", "context": "x y"}]},
                      title="Screen title"))
        self.assertEqual(site._words(c.screens), 2 + 2 + 1 + 2 + 2)
        self.assertEqual(site._words(None), 0)

    def test_declared_read_time_wins(self):
        c = card.Card("a", "2026-01-01T06:00:00Z", card.Tile("f", "16 min read"),
                      (card.Screen("", (card.Text("a b c"),)),))
        self.assertEqual(site.read_minutes(c), 16)
        c2 = card.Card("a", "2026-01-01T06:00:00Z", card.Tile("f", "2 picks"),
                       (card.Screen("", (card.Text("a b c"),)),))
        self.assertEqual(site.read_minutes(c2), 1)

    def test_lead_block_and_index_rows(self):
        warn = good("b", screens=1)
        warn["tile"] = {"fact": "One call to make", "detail": "Keep the import?", "tone": "warn"}
        lead = self.words(600, "a")
        lead["tile"] = {"fact": "Judge pauses Prop 134", "detail": "Five families sued", "tone": "warn"}
        long_ = self.words(10, "c")
        long_["tile"]["detail"] = "16 min read"
        idx = self.front([("a", lead, {"lead": True}), ("b", warn, {}), ("c", long_, {})])["index.html"]
        self.assertIn('<a class="lead tile-blue tone-warn" href="a-1.html">'
                      '<span class="lead-tag">A · 3 min</span>'
                      '<span class="lead-fact">Judge pauses Prop 134</span>'
                      '<span class="lead-detail">Five families sued</span></a>', idx)
        self.assertEqual(idx.count('class="lead '), 1)
        self.assertLess(idx.index("lead-tag"), idx.index('class="index"'))
        # The lead is not repeated in the index; the others keep edition order.
        index = idx[idx.index('class="index"'):]
        self.assertNotIn("a-1.html", index)
        self.assertLess(index.index("b-1.html"), index.index("c-1.html"))
        self.assertIn('<span class="row-name">B</span><span class="row-fact">One call to make</span>', index)
        self.assertNotIn(">1 m<", index)                              # a 1-minute row shows none
        self.assertIn('<span class="row-min">16 m</span>', index)     # declared
        self.assertEqual(index.count('class="row-min"'), 1)
        self.assertIn("row tile-teal tone-warn", index)
        self.assertNotIn("Keep the import?", index)                 # detail is the lead's
        self.assertEqual(index.count('class="row-bar"'), 2)

    def test_minutes_show_only_from_three(self):
        lo, hi = self.words(400, "a"), self.words(500, "b")   # 2 and 3 minutes
        self.assertEqual(site.read_minutes(check(lo, channel_id="a", max_screens=6)), 2)
        self.assertEqual(site.read_minutes(check(hi, channel_id="b", max_screens=6)), 3)
        idx = self.front([("a", lo, {"lead": True}), ("b", hi, {}), ("c", self.words(100, "c"), {})])["index.html"]
        self.assertIn('<span class="lead-tag">A</span>', idx)          # 2 min: no minutes on the tag
        self.assertEqual(idx.count('class="row-min"'), 1)
        self.assertIn('<span class="row-min">3 m</span>', idx)
        self.assertTrue(idx.rstrip().endswith("</html>"))
        self.assertNotRegex(idx, r'c-1.html[^>]*>(?:(?!</a>).)*row-min')   # the 1-minute row has no cell
        idx = self.front([("a", self.words(500, "a"), {"lead": True}), ("b", good("b"), {})])["index.html"]
        self.assertIn('<span class="lead-tag">A \u00b7 3 min</span>', idx)

    def test_compact_class_applies_above_the_threshold_only(self):
        """D65: eight index rows keep the roomy index; nine switch to compact."""
        self.assertEqual(site.COMPACT_INDEX_ABOVE, 8)
        for n, compact in ((1, False), (8, False), (9, True), (12, True)):
            chans = [("lead", good("lead"), {"lead": True})] + [(f"c{i}", good(f"c{i}"), {}) for i in range(n)]
            idx = self.front(chans)["index.html"]
            self.assertEqual(idx.count('<a class="row '), n)
            self.assertEqual('class="index index--compact"' in idx, compact, n)
            self.assertEqual(idx.count('class="index'), 1)
            self.assertEqual(idx.count('class="lead '), 1)
        # No lead block: the rows alone count.
        idx = self.front([(f"c{i}", good(f"c{i}"), {}) for i in range(9)])["index.html"]
        self.assertIn('class="index index--compact"', idx)

    def test_no_lead_flag_means_no_lead_block(self):
        idx = self.front([("a", good("a"), {}), ("b", good("b"), {})])["index.html"]
        self.assertNotIn('class="lead', idx)
        self.assertEqual(idx.count('<a class="row '), 2)

    def test_unavailable_lead_has_no_block_and_stays_in_the_index(self):
        self.edition(["a", "b"])
        self.channel("a", {"type": "file", "path": "missing.json"}, lead=True)
        self.file_channel("b")
        build.build("2026-01-02")
        idx = self.site_files("2026-01-02")["index.html"]
        self.assertNotIn('class="lead', idx)
        self.assertIn('<div class="row tile-blue row-unavailable">', idx)
        self.assertIn('<span class="row-note">Unavailable</span>', idx)
        self.assertIn('<a class="row tile-teal" href="b-1.html">', idx)
        self.assertNotIn("a-1.html", idx)

    def test_stale_channel_keeps_its_note_in_the_row_and_the_lead(self):
        self.edition(["a", "b"])
        pa = self.file_channel("a", lead=True)
        pb = self.file_channel("b")
        build.build("2026-01-01")
        pa.unlink()
        pb.unlink()
        build.build("2026-01-02")
        idx = self.site_files("2026-01-02")["index.html"]
        self.assertIn('<span class="lead-note">Not updated since 2026-01-01</span>', idx)
        self.assertIn('<span class="row-note">Not updated since 2026-01-01</span>', idx)

    def test_attention_is_a_stamp_class_and_info_is_not(self):
        cards = []
        for cid, tone in (("a", "good"), ("b", "bad"), ("c", "info"), ("d", None)):
            d = good(cid, screens=1)
            if tone:
                d["tile"]["tone"] = tone
            cards.append((cid, d, {}))
        idx = self.front(cards)["index.html"]
        self.assertIn("row tile-blue tone-good", idx)
        self.assertIn("row tile-teal tone-bad", idx)
        self.assertEqual(idx.count("tone-"), 2)
        css = self.site_files("2026-01-02")["theme.css"]
        self.assertIn('.tone-bad .row-name::before, .lead.tone-bad .lead-tag::before { content: "\\00d7"; }', css)
        self.assertIn('.tone-good .row-name::before, .lead.tone-good .lead-tag::before { content: "+"; }', css)

    def test_card_text_is_escaped_on_the_front_page(self):
        d = good("a")
        d["tile"] = {"fact": EVIL, "detail": EVIL}
        e = good("b")
        e["tile"] = {"fact": EVIL}
        idx = self.front([("a", d, {"lead": True}), ("b", e, {})])["index.html"]
        self.assertNotIn("<script>", idx)
        self.assertEqual(idx.count("&lt;script&gt;"), 3)

    def test_channel_title_and_stale_since_are_escaped(self):
        self.edition(["a", "b"])
        pa = self.file_channel("a", lead=True)
        pb = self.file_channel("b")
        build.build("2026-01-01")
        pa.unlink()
        pb.unlink()
        build.build("2026-01-02")
        cfg, _ = channels.load()
        mp = build.editions_root(cfg) / "2026-01-02" / "edition.json"
        m = json.loads(mp.read_text())
        for ch in m["channels"]:
            ch["title"], ch["stale_since"] = EVIL, EVIL
        mp.write_text(json.dumps(m))
        idx = self.site_files("2026-01-02")["index.html"]
        self.assertNotIn("<script>", idx)
        # lead tag, lead note, row name, row note
        self.assertEqual(idx.count("&lt;script&gt;"), 4)

    def test_lead_without_a_detail_is_an_ordinary_row_and_nobody_is_promoted(self):
        bare = good("a")
        bare["tile"] = {"fact": "Headline with no dek"}
        idx = self.front([("b", good("b"), {}), ("a", bare, {"lead": True}), ("c", good("c"), {})])["index.html"]
        self.assertNotIn('class="lead', idx)
        rows = re.findall(r'<a class="row [^"]*" href="([^"]+)"', idx)
        self.assertEqual(rows, ["b-1.html", "a-1.html", "c-1.html"])      # edition order kept

    def test_sat_out_lead_promotes_nobody(self):
        idx = self.front([("a", fresh_sit("a", now=BUILD_AT), {"lead": True}),
                          ("b", good("b"), {}), ("c", good("c"), {})], now=BUILD_AT)["index.html"]
        self.assertNotIn('class="lead', idx)
        self.assertNotIn("a-1.html", idx)
        self.assertEqual(re.findall(r'<a class="row [^"]*" href="([^"]+)"', idx), ["b-1.html", "c-1.html"])

    def test_first_lead_with_a_detail_wins_and_a_second_flagged_channel_is_a_row(self):
        idx = self.front([("a", good("a"), {"lead": True}), ("b", good("b"), {"lead": True})])["index.html"]
        self.assertEqual(idx.count('<a class="lead '), 1)
        self.assertIn('<a class="lead tile-blue" href="a-1.html">', idx)
        self.assertIn('<a class="row tile-teal" href="b-1.html">', idx)

    def test_a_read_time_alone_is_no_dek(self):
        # the tag already carries the minutes, so "16 min read" alone is no dek: the
        # channel is an ordinary row, not a lead (a lead needs a dek)
        d = good("a")
        d["tile"] = {"fact": "Two long pieces", "detail": "16 min read"}
        idx = self.front([("a", d, {"lead": True}), ("b", good("b"), {})])["index.html"]
        self.assertNotIn('<a class="lead ', idx)
        self.assertIn('<a class="row tile-blue" href="a-1.html">', idx)

    def test_a_dek_that_mentions_a_read_time_keeps_its_content(self):
        d = good("a")
        d["tile"] = {"fact": "Two long pieces", "detail": "Five families sued; 16 min read"}
        idx = self.front([("a", d, {"lead": True})])["index.html"]
        self.assertIn('<span class="lead-detail">Five families sued; 16 min read</span>', idx)

    def test_row_fact_loses_the_channels_own_name(self):
        for title, fact, want in (("Desk", "Desk not prepared", "Not prepared"),
                                  ("Desk", "DESK: 1 call to make", "1 call to make"),
                                  ("House & gear", "house & gear: filter due", "Filter due"),
                                  ("Desk", "Deskwork piles up", "Deskwork piles up"),   # not a whole word
                                  ("Desk", "Desk", "Desk"),                              # never empty
                                  ("Desk", "Desk:", "Desk:"),
                                  ("Desk", "Desk - not ready", "Desk - not ready"),     # no leading punctuation
                                  ("Desk", "Desk & more", "Desk & more"),
                                  ("News", "Arapahoe upzones", "Arapahoe upzones")):
            self.assertEqual(site._row_fact(title, fact), want, (title, fact))
        d = good("a")
        d["tile"] = {"fact": "A is not prepared"}
        idx = self.front([("a", d, {}), ("b", good("b"), {})])["index.html"]
        self.assertIn('<span class="row-fact">Is not prepared</span>', idx)

    def test_css_rules_for_the_front_page(self):
        css = re.sub(r"/\*.*?\*/", "", self.front([("a", good("a"), {"lead": True})])["theme.css"], flags=re.S)
        rule = lambda sel: re.search(r"(?m)^%s \{([^}]*)\}" % re.escape(sel), css).group(1)
        self.assertIn("border: 3px solid var(--accent)", rule(".lead"))
        self.assertIn("font-size: 26px", rule(".lead .lead-fact"))
        self.assertIn("font-weight: 700", rule(".lead .lead-fact"))
        self.assertIn("font-size: 17px", rule(".lead-detail"))
        row = rule(".row")
        self.assertIn("grid-template-columns: 8px minmax(0, 1fr) auto", row)
        self.assertIn("min-height: var(--target)", row)
        self.assertIn("border-top: var(--rule)", rule(".row + .row"))
        self.assertIn("background: var(--accent)", rule(".row-bar"))
        self.assertIn("font-weight: 600", rule(".row-body .row-fact"))
        self.assertIn("white-space: nowrap", rule(".row-min"))
        self.assertIn("border-bottom: var(--rule)", rule(".index"))     # closes the last row
        self.assertIn("--target: 56px", css)
        stamp = re.search(r"(?s)\.tone-good \.row-name::before[^{]*\{([^}]*)\}", css).group(1)
        self.assertIn("line-height: 1", stamp)
        self.assertNotIn(".tile {", css)


# A script appended to a copy of the home page inside a framed page of an exact
# width (headless Chrome will not open a window under 500px): it measures the
# page and posts the result to the harness, which writes it to the DOM.
_MEASURE_JS = """<script>
(function(){
var d=document, de=d.documentElement, W=de.clientWidth, over=[], rows=[], bottom=0;
d.querySelectorAll("body *").forEach(function(el){
  var b=el.getBoundingClientRect();
  if(b.width>0 && (b.right>W+0.5 || b.left<-0.5)) over.push(el.className||el.tagName);
});
d.querySelectorAll(".row").forEach(function(el){
  var q=function(s){var x=el.querySelector(s);return x?x.getBoundingClientRect():null};
  var m=q(".row-min"), n=q(".row-name"), f=q(".row-fact");
  rows.push({h:el.getBoundingClientRect().height, min:m&&m.height, minw:m&&m.width,
             name:n&&n.height, fact:f&&f.height});
});
var ix=d.querySelector(".index"); if(ix) bottom=ix.getBoundingClientRect().bottom;
var lead=d.querySelector(".lead"), tag=d.querySelector(".lead-tag"), lf=d.querySelector(".lead-fact");
parent.postMessage(JSON.stringify({iw:innerWidth, sw:de.scrollWidth, sh:de.scrollHeight, over:over, rows:rows, bottom:bottom,
  lead:lead&&lead.getBoundingClientRect().height, tag:tag&&tag.getBoundingClientRect().height,
  leadfact:lf&&lf.getBoundingClientRect().height}),"*");
})();
</script>"""


class TestFrontFit(EditionCase):
    """D64: the front page fits 360, 412 and 480 px wide: nothing wider than the
    screen, no label wrapped letter by letter, rows 56px or more up to eight index
    rows, and (D65) one-line compact rows past eight so up to twelve need no scrolling
    at 412 x 714. Skipped when no Chrome is installed."""
    NAMES = ["Briefing", "Today", "Desk", "AI", "News", "Markets", "Fitness",
             "House and gear", "Long reads", "Night", "Radar", "Garden", "Mail"]
    WIDTHS = ((360, 740), (412, 714), (480, 800))

    SHORT = "All quiet here today"
    LONG = ("A long fact that needs two lines at phone width and then runs on past them "
            "so the clamp has something to cut, in full sentences")

    def build(self, count, lead=True, fact=None):
        names = self.NAMES[:count]
        ids = [n.lower().replace(" and ", "-").replace(" ", "-") for n in names]
        self.edition(ids)
        for cid, name in zip(ids, names):
            tile = {"fact": fact or self.SHORT}
            if name == "Briefing":
                tile = {"fact": "Judge pauses Prop 134 over a long question", "detail": "Five families sued the state",
                        "tone": "warn"}
            elif name in ("Desk", "Fitness"):
                tile["tone"] = "warn"
            elif name == "Night":
                tile["tone"] = "good"
            card_ = good(cid, tile=tile, screens=1)
            if name == "Long reads":
                card_["tile"]["detail"] = "16 min read"
            self.file_channel(cid, card_, title=name, **({"lead": True} if lead and name == "Briefing" else {}))
        build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 16))
        cfg, _ = channels.load()
        return site.render(build.editions_root(cfg) / "2026-01-02", channels.DEFAULT_THEME)

    def measure(self, files, size):
        import subprocess
        import urllib.parse
        chrome = _chrome()
        if not chrome:
            self.skipTest("no Chrome to render with")
        d = Path(self.tmp.name) / f"front-{size[0]}"
        d.mkdir(exist_ok=True)
        for n, text in files.items():
            (d / n).write_text(text)
        (d / "probe.html").write_text(files["index.html"].replace("</body>", _MEASURE_JS + "</body>"))
        (d / "harness.html").write_text(
            f'<html><body style="margin:0"><iframe src="probe.html" width="{size[0]}" height="{size[1]}" '
            'style="border:0"></iframe><script>addEventListener("message",function(e){'
            'document.body.setAttribute("data-m",e.data)})</script></body></html>')
        out = subprocess.run([chrome, "--headless", "--no-sandbox", "--hide-scrollbars", "--dump-dom",
                              "--window-size=600,900", "--virtual-time-budget=3000",
                              (d / "harness.html").as_uri()],
                             capture_output=True, text=True, timeout=90).stdout
        m = re.search(r'data-m="([^"]*)"', out)
        self.assertIsNotNone(m, "the page did not report its measurements")
        return json.loads(html.unescape(m.group(1)))

    def check_layout(self, files, size, rows, lead=True, compact=False):
        r = self.measure(files, size)
        self.assertEqual(r["iw"], size[0])
        self.assertLessEqual(r["sw"], size[0], "horizontal overflow")
        self.assertEqual(r["over"], [], "elements past the screen edge")
        self.assertEqual(len(r["rows"]), rows)
        for row in r["rows"]:
            self.assertGreaterEqual(row["h"], 30 if compact else 56)
            if compact:
                self.assertLessEqual(row["h"], 40, "compact row over one line")
                self.assertLessEqual(row["fact"], 21, "compact fact over one line")   # 17px x 1.2
            if row["min"] is not None:                                     # long rows only
                self.assertLessEqual(row["min"], 24, "minutes wrapped")    # one 16px line
                self.assertGreaterEqual(row["minw"], 24)
            self.assertLessEqual(row["name"], 24, "channel name wrapped")
            self.assertLessEqual(row["fact"], 21 if compact else 45, "fact over its line limit")
        if lead:
            self.assertLessEqual(r["tag"], 24, "lead tag wrapped")
            self.assertLessEqual(r["leadfact"], 3 * 26 * 1.12 + 2, "lead headline over three lines")
        else:
            self.assertIsNone(r["lead"])
        return r

    def test_nine_channels_fit_every_width_without_scrolling(self):
        files = self.build(9)
        for size in self.WIDTHS:
            with self.subTest(size=size):
                r = self.check_layout(files, size, 8)
                self.assertLessEqual(r["bottom"], size[1] - 24)

    def test_eleven_channels_do_not_overflow_sideways(self):
        files = self.build(11)
        for size in self.WIDTHS:
            with self.subTest(size=size):
                self.check_layout(files, size, 10, compact=True)

    def test_compact_index_fits_up_to_twelve_rows_without_scrolling(self):
        """D65: 9 to 12 index rows (a lead plus 10 to 13 channels) fit 412 x 714;
        the page does not scroll and no row wraps."""
        for count in (10, 11, 12, 13):
            files = self.build(count)
            self.assertIn('class="index index--compact"', files["index.html"])
            with self.subTest(index_rows=count - 1):
                r = self.check_layout(files, (412, 714), count - 1, compact=True)
                self.assertLessEqual(r["bottom"], 714 - 24)
                # A short frame makes scrollHeight the content height (a taller one floors it).
                self.assertLessEqual(self.measure(files, (412, 300))["sh"], 714, "page scrolls")

    def test_compact_long_facts_stay_on_one_line(self):
        files = self.build(13, fact=self.LONG)
        for size in self.WIDTHS:
            with self.subTest(size=size):
                self.check_layout(files, size, 12, compact=True)

    def test_five_and_eight_rows_keep_the_roomy_layout(self):
        for count in (6, 9):
            files = self.build(count)
            self.assertIn('class="index"', files["index.html"])
            with self.subTest(index_rows=count - 1):
                r = self.check_layout(files, (412, 714), count - 1)
                self.assertTrue(all(row["h"] >= 56 for row in r["rows"]))

    def test_two_line_facts_keep_rows_inside_the_screen_width(self):
        files = self.build(9, fact=self.LONG)
        self.assertIn(self.LONG[:20], files["index.html"])
        for size in self.WIDTHS:
            with self.subTest(size=size):
                r = self.check_layout(files, size, 8)    # rows 56px or more, facts at most two lines
                self.assertTrue(any(row["fact"] > 30 for row in r["rows"]), "a long fact should take two lines")

    def test_index_only_page_without_a_lead_fits(self):
        files = self.build(2, lead=False)
        self.assertNotIn('class="lead', files["index.html"])
        for size in self.WIDTHS:
            with self.subTest(size=size):
                self.check_layout(files, size, 2, lead=False)

    def test_one_lead_and_one_row_fit(self):
        files = self.build(2)
        for size in self.WIDTHS:
            with self.subTest(size=size):
                self.check_layout(files, size, 1)


class TestPublish(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.site = Path(self.tmp.name) / "site"

    def test_publish_replaces_and_removes_old_files(self):
        publish.publish({"index.html": "1", "old.html": "x"}, self.site)
        publish.publish({"index.html": "2"}, self.site)
        self.assertEqual((self.site / "index.html").read_text(), "2")
        self.assertFalse((self.site / "old.html").exists())
        self.assertTrue((self.site / publish.MARKER).is_file())
        self.assertEqual([p.name for p in self.site.parent.iterdir()], ["site"])

    def test_refuses_unmarked_non_empty_dir(self):
        self.site.mkdir()
        (self.site / "precious.txt").write_text("keep")
        with self.assertRaises(publish.PublishError):
            publish.publish({"index.html": "1"}, self.site)
        self.assertEqual((self.site / "precious.txt").read_text(), "keep")

    def test_accepts_empty_existing_dir(self):
        self.site.mkdir()
        publish.publish({"index.html": "1"}, self.site)
        self.assertTrue((self.site / "index.html").is_file())

    def test_failed_publish_leaves_previous_site(self):
        publish.publish({"index.html": "good"}, self.site)
        with self.assertRaises(publish.PublishError):
            publish.publish({"index.html": "new", "../escape": "x"}, self.site)
        self.assertEqual((self.site / "index.html").read_text(), "good")
        self.assertEqual([p.name for p in self.site.parent.iterdir()], ["site"])


class TestCli(EditionCase):
    def test_init_then_build_then_check(self):
        rc, out, _ = self.run_cli("init")
        self.assertEqual(rc, 0)
        self.assertIn("created", out)
        before = (self.edir / "edition.yaml").read_text()
        (self.edir / "edition.yaml").write_text(before + "# mine\n")
        rc, out, _ = self.run_cli("init")
        self.assertIn("exists", out)
        self.assertIn("# mine", (self.edir / "edition.yaml").read_text())
        self.assertEqual(self.run_cli("check")[0], 0)
        rc, out, _ = self.run_cli("build", "--date", "2026-01-05")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["ok"], ["almanac", "reading", "numbers"])
        site_dir = self.state / "edition" / "site"
        self.assertTrue((site_dir / "index.html").is_file())
        self.assertTrue((site_dir / "almanac-2.html").is_file())
        self.assertTrue((site_dir / "end.html").is_file())

    def test_exit_codes(self):
        self.assertEqual(self.run_cli("build")[0], 2)         # no edition.yaml
        self.assertEqual(self.run_cli("check")[0], 1)
        self.edition(["a", "n"])
        self.file_channel("a")
        self.channel("n", {"type": "file", "path": "missing.json"})
        rc, out, _ = self.run_cli("build", "--date", "2026-01-05")
        self.assertEqual(rc, 1)                               # published, but not clean
        self.assertEqual(json.loads(out)["unavailable"], ["n"])
        self.assertTrue((self.state / "edition/site/index.html").is_file())
        self.assertEqual(self.run_cli("build", "--date", "nope")[0], 2)

    def test_sat_out_is_success_and_logged_with_its_reason(self):
        self.edition(["a", "b"])
        self.file_channel("a", fresh_sit("a", "Nothing on the calendar"))
        self.file_channel("b")
        rc, out, err = self.run_cli("build", "--date", "2026-01-05")
        self.assertEqual(rc, 0)
        summary = json.loads(out)
        self.assertEqual((summary["sat_out"], summary["ok"]), (["a"], ["b"]))
        self.assertEqual(summary["sat_out_reasons"], {"a": "Nothing on the calendar"})
        site_dir = self.state / "edition/site"
        self.assertTrue((site_dir / "b-1.html").is_file())
        self.assertFalse((site_dir / "a-1.html").exists())
        # A stale channel beside a sit-out exits 1 as well.
        self.channel("b", {"type": "file", "path": "missing.json"})
        rc, out, _ = self.run_cli("build", "--date", "2026-01-06")
        self.assertEqual((rc, json.loads(out)["stale"], json.loads(out)["sat_out"]), (1, ["b"], ["a"]))
        # A re-render reads the same decision from the stored card.
        self.assertEqual(self.run_cli("render", "--date", "2026-01-05")[0], 0)
        self.assertFalse((site_dir / "a-1.html").exists())

    def test_config_error_blocks_build(self):
        self.edition(["a", "b"])
        self.file_channel("a")
        rc, _, err = self.run_cli("build")
        self.assertEqual(rc, 2)
        self.assertIn("b.yaml", err)

    def test_no_publish(self):
        self.edition(["a"])
        self.file_channel("a")
        rc, _, _ = self.run_cli("build", "--date", "2026-01-05", "--no-publish")
        self.assertEqual(rc, 0)
        self.assertFalse((self.state / "edition/site").exists())
        self.assertTrue((self.state / "edition/editions/2026-01-05/a.json").is_file())

    def test_render_without_editions_is_an_error(self):
        self.edition(["a"])
        self.file_channel("a")
        self.assertEqual(self.run_cli("render")[0], 2)

    def test_site_dir_refuses_foreign_directory(self):
        foreign = Path(self.tmp.name) / "foreign"
        foreign.mkdir()
        (foreign / "x.txt").write_text("keep")
        self.edition(["a"], site_dir=str(foreign))
        self.file_channel("a")
        rc, _, err = self.run_cli("build", "--date", "2026-01-05")
        self.assertEqual(rc, 2)
        self.assertEqual((foreign / "x.txt").read_text(), "keep")

    def test_runner_forwards_edition_dir(self):
        from curated_digest import runner
        self.assertIn("CURATED_DIGEST_EDITION_DIR", runner.INSTANCE_PATHS)


if __name__ == "__main__":
    unittest.main()

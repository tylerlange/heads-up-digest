"""The return channel: a panel on Home and a catch-up page, for a reader who skipped days.

A channel with `return: true` is two screens. The first is the panel on Home (headline,
an optional line, a `rows` block); the second is the catch-up page. Home holds the day's
front page and the panel in one file, and CSS `:target` swaps them with no script. The
channel is in no list, count or chain of the day's edition, a sat-out one leaves no trace,
and a stale one never hides the day.

The unit tests pin the contract (card, config, build, markup); the browser tests pin what a
reader sees at 412 x 714 and 360 x 740 (skipped when there is no Chrome)."""
import json
import re
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from curated_digest.edition import build, channels, model_writer, site
from curated_digest.edition import card as cardmod

try:
    import browser
    from test_edition import EVIL, EditionCase, _chrome, good
    from test_edition_fit import READ_JS, SIZES, card, prose, text, write_edition
except ImportError:
    from tests import browser
    from tests.test_edition import EVIL, EditionCase, _chrome, good
    from tests.test_edition_fit import READ_JS, SIZES, card, prose, text, write_edition


def rows(*items):
    return {"type": "rows", "items": [
        {"label": lb, "text": tx, **({"tag": tg} if tg else {}), **({"tone": tn} if tn else {})}
        for lb, tx, tg, tn in items]}


def ret_card(cid="back", headline="Two things still stand.", line="Today starts after this.",
             panel=None, catch=True):
    panel = panel or rows(("Desk", "A call is still waiting", "Open", "strong"),
                          ("Built", "2 changes kept by default", "Kept", None),
                          ("Markets", "Index fell 4% over the gap", None, "quiet"))
    first = ([{"type": "text", "text": line}] if line else []) + [panel]
    screens = [(headline, first)]
    if catch:
        screens.append(("Catch-up", [
            rows(("Fri 18 Dec", "Yield jumped after the auction", "Over", "quiet"),
                 ("Sat 19 Dec", "A long read waits in the queue", "Kept", None)),
            {"type": "ask", "id": "stay-2026-01-02", "text": "Two checks stay unless undone.",
             "answers": [{"id": "fine", "label": "Fine"}, {"id": "undo", "label": "Undo both"}]}]))
    return card(cid, *screens)


def front(cid, n=0, **kw):
    return card(cid, (f"Front {cid}", [text(200, n)]), **kw)


def entries(*extra, ret=None, status="ok"):
    """[(id, status, card)] for the day: three ordinary channels and the return channel."""
    out = [("a", "ok", front("a")), ("b", "ok", front("b", 1)), ("c", "ok", front("c", 2))]
    out += list(extra)
    if ret is not False:
        out.append(("back", status, ret or ret_card()))
    return out


def render_ret(ents, root, **kw):
    """Render with the return entry flagged in the manifest, as the build stores it."""
    d = write_edition(Path(root) / "ed", ents)
    m = json.loads((d / "edition.json").read_text())
    for e in m["channels"]:
        if e["id"] == "back":
            e["return"] = True
            e["end_feedback"] = False
            if e["status"] == "sat_out":
                e["reason"] = json.loads((d / "back.json").read_text())["sit_out"]
    (d / "edition.json").write_text(json.dumps(m))
    kw.setdefault("answers_base", "/m/a")
    kw.setdefault("token_for", lambda day, cid, a: ("open", "a" * 32))
    files = site.render(d, channels.DEFAULT_THEME, views=True, **kw)
    out = Path(root) / "site"
    out.mkdir()
    for name, body in files.items():
        (out / name).write_text(body, "utf-8")
    return out, files


def n_rows(html):
    """How many `rows` lines a page draws."""
    return len(re.findall(r'<(?:div|a) class="rw[ "]', html))


def check(obj):
    return cardmod.validate(obj, channel_id="a", max_screens=3)


class TestRowsBlock(unittest.TestCase):
    def one(self, block):
        d = good("a")
        d["screens"] = [{"title": "t", "blocks": [block]}]
        return d

    def test_a_rows_block_round_trips(self):
        c = check(self.one(rows(("Desk", "Waiting", "Open", "strong"), ("Fit", "Same", None, None))))
        self.assertEqual(c, cardmod.loads(cardmod.to_json(c), channel_id="a", max_screens=3))
        items = c.screens[0].blocks[0].items
        self.assertEqual((items[0].tag, items[0].tone, items[1].tag, items[1].tone),
                         ("Open", "strong", None, None))

    def test_rows_limits_are_exact(self):
        ok = {"label": "x" * 24, "text": "y" * 90, "tag": "z" * 12, "tone": "quiet"}
        check(self.one({"type": "rows", "items": [ok] * 6}))
        bad = {
            "none": [], "seven": [ok] * 7,
            "label 25": [{**ok, "label": "x" * 25}], "text 91": [{**ok, "text": "y" * 91}],
            "tag 13": [{**ok, "tag": "z" * 13}], "tone": [{**ok, "tone": "loud"}],
            "key": [{**ok, "url": "https://example.org/"}], "empty text": [{**ok, "text": " "}],
            "control": [{**ok, "text": "a\x1bb"}], "not a list": "x",
            "no label": [{"text": "t"}],
        }
        for name, items in bad.items():
            with self.subTest(name), self.assertRaises(cardmod.CardError):
                check(self.one({"type": "rows", "items": items}))

    def test_a_model_may_not_write_rows(self):
        self.assertIn("rows", cardmod.NOT_MODEL_BLOCKS)
        reply = json.dumps({"tile": {"fact": "f"}, "screens": [
            {"title": "t", "blocks": [rows(("a", "b", None, None))]}]})
        with self.assertRaises(cardmod.CardError) as cm:
            model_writer.check_reply(reply, {}, channel_id="a", max_screens=2, label=None,
                                     limits=channels.DEFAULT_LIMITS)
        self.assertIn("rows blocks are not allowed", str(cm.exception))

    def test_rows_text_is_escaped_and_the_tone_is_a_closed_set(self):
        c = check(self.one(rows(("L", EVIL, EVIL[:12], "strong"))))
        html = site.render_block(c.screens[0].blocks[0])
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn('class="rw rw-strong"', html)
        self.assertNotIn("<a ", html)                       # display only


class TestRowsCues(unittest.TestCase):
    """A row may carry a palette `accent` (a bar) and a `trend` (a sparkline in the tag's place);
    a block may be `dated` (day over date in a left column)."""

    def one(self, block):
        d = good("a")
        d["screens"] = [{"title": "t", "blocks": [block]}]
        return d

    def block(self, **kw):
        item = {"label": "Sat 19 Dec", "text": "Yield rose", "tag": "Over", **kw.pop("item", {})}
        return self.one({"type": "rows", "items": [item], **kw})

    def test_accent_trend_and_dated_round_trip_and_render(self):
        c = check(self.block(item={"accent": "orange", "trend": [1, 2, 3]}, dated=True))
        self.assertEqual(c, cardmod.loads(cardmod.to_json(c), channel_id="a", max_screens=3))
        html = site.render_block(c.screens[0].blocks[0])
        self.assertIn("rw-acc tile-orange", html)
        self.assertIn('class="rw-bar"', html)
        self.assertIn('<svg class="spark rw-spark"', html)
        self.assertNotIn("rw-tag", html)                       # the sparkline replaces the tag
        self.assertIn('<span class="rw-day">Sat</span><span class="rw-num">19 Dec</span>', html)
        self.assertNotIn("rw-label", html)

    def test_plain_rows_are_unchanged(self):
        html = site.render_block(check(self.block()).screens[0].blocks[0])
        self.assertIn("rw-label", html)
        self.assertNotIn("rw-acc", html)
        self.assertIn("rw-tag", html)

    def test_bad_cues_are_refused(self):
        for name, kw in {"colour": {"item": {"accent": "red"}}, "trend 1": {"item": {"trend": [1]}},
                         "trend text": {"item": {"trend": [1, "x"]}}, "dated": {"dated": "yes"}}.items():
            with self.subTest(name), self.assertRaises(cardmod.CardError):
                check(self.block(**kw))

    def test_the_height_estimate_counts_the_bar_the_date_column_and_the_sparkline(self):
        def px(n, dated=False, **item):
            it = check(self.block(item={"text": " ".join(["word"] * n), **item})).screens[0].blocks[0].items
            return site._rows_px(it, 320, dated)
        for name, kw in {"bar": {"accent": "blue"}}.items():
            with self.subTest(name):
                self.assertTrue(all(px(n, **kw) >= px(n) for n in range(1, 18)))
                self.assertTrue(any(px(n, **kw) > px(n) for n in range(1, 18)))
        # a dated line has no label line but a narrower sentence: it differs, and a long one wraps more
        self.assertNotEqual([px(n, dated=True) for n in range(1, 18)], [px(n) for n in range(1, 18)])


class TestRowLinks(unittest.TestCase):
    """A row's `goto` (a channel id) makes the whole row one link to that channel's first page; the
    tag has a full line only then. A page that is not in today's edition leaves a plain row, dashed tag."""

    def render(self, goto_a="a", goto_none="gone"):
        panel = {"type": "rows", "items": [
            {"label": "Open", "text": "Go to a", "tag": "Open", "tone": "strong", "goto": goto_a},
            {"label": "Gone", "text": "No page", "tag": "Open", "tone": "strong", "goto": goto_none},
            {"label": "Plain", "text": "Nothing", "tag": "Over"},
            {"label": "Back", "text": "The catch-up page", "tag": "Kept", "goto": "back"}]}
        c = card("back", ("Headline", [{"type": "text", "text": "Line."}, panel]),
                 ("Day by day", [rows(("Fri 18 Dec", "Text", "Over", None))]))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        _out, files = render_ret(entries(ret=c), tmp.name)
        return files["index.html"]

    def test_a_row_with_a_page_is_one_link_and_the_others_are_plain(self):
        html = self.render()
        self.assertEqual(re.findall(r'<a class="rw rw-strong" href="([^"]+)"', html), ["a-1.html"])
        self.assertIn('<a class="rw" href="back-1.html">', html)
        self.assertEqual(len(re.findall(r'<div class="rw[ "]', html)), 2)       # no page today, no goto
        self.assertIn("a.rw .rw-tag", (channels.DEFAULT_THEME / "theme.css").read_text())

    def test_goto_is_a_channel_id_and_never_a_url(self):
        for bad in ("https://example.org/", "A", "a b", "../x", "x" * 33):
            with self.subTest(bad), self.assertRaises(cardmod.CardError):
                check(self.one_rows({"label": "L", "text": "t", "goto": bad}))

    def one_rows(self, item):
        d = good("a")
        d["screens"] = [{"title": "t", "blocks": [{"type": "rows", "items": [item]}]}]
        return d

    def test_the_catch_up_next_button_says_todays_when_it_fits(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        _out, files = render_ret(entries(), tmp.name)
        self.assertIn("Today\u2019s A \u203a</a>", files["back-1.html"])
        self.assertLessEqual(site._tw("Today\u2019s Briefing \u203a", 18, True), site.RET_NEXT_PX)


class TestBoxedAsk(unittest.TestCase):
    def ask(self, lines):
        d = good("a")
        d["screens"] = [{"title": "t", "blocks": [{
            "type": "ask", "id": "stay-1", "text": "Keep both?", "heading": "Kept by default", "lines": lines,
            "answers": [{"id": "fine", "label": "Fine"}, {"id": "undo", "label": "Undo both"}]}]}]
        return site.render_block(check(d).screens[0].blocks[0], answers_base="/m/a",
                                 state=("open", "a" * 32))

    def test_heading_lines_and_question_sit_in_one_box(self):
        html = self.ask(["One item", "Another item"])
        self.assertTrue(html.startswith('<section class="b-ask b-ask-box"><h2'))
        self.assertLess(html.index("ask-heading"), html.index("ask-lines"))
        self.assertLess(html.index("ask-lines"), html.index("ask-text"))
        self.assertLess(html.index("ask-text"), html.index("ask-answers"))
        self.assertNotIn("ask-lines-one", html)

    def test_one_line_has_no_bullet(self):
        self.assertIn("ask-lines-one", self.ask(["Only item"]))

    def test_limits_and_escaping(self):
        for lines in (["x" * 91], ["a"] * 9):
            with self.subTest(len(lines)), self.assertRaises(cardmod.CardError):
                self.ask(lines)
        self.assertIn("&lt;script&gt;", self.ask([EVIL[:90]]))

    def test_the_fit_reserves_the_status_slot_an_answered_box_grows_by(self):
        d = good("a")
        d["screens"] = [{"title": "t", "blocks": [{
            "type": "ask", "id": "stay-1", "text": "Keep it?", "heading": "Kept", "lines": ["One item"],
            "answers": [{"id": "fine", "label": "Fine"}, {"id": "undo", "label": "Undo"}]}]}]
        b = check(d).screens[0].blocks[0]
        shut, live = (site._geom(b, 412, answers=a)[1] for a in (False, True))
        self.assertEqual(live - shut, 22)

    def test_a_plain_ask_survives_a_store_and_reload(self):
        d = good("a")
        d["screens"] = [{"title": "t", "blocks": [{
            "type": "ask", "id": "stay-1", "text": "Keep it?",
            "answers": [{"id": "fine", "label": "Fine"}, {"id": "undo", "label": "Undo"}]}]}]
        stored = json.loads(cardmod.to_json(check(d)))
        self.assertNotIn("lines", stored["screens"][0]["blocks"][0])
        check(stored)


class TestReturnCardShape(unittest.TestCase):
    def loaded(self, c):
        return cardmod.validate(c, channel_id="back", max_screens=3)

    def test_the_two_screens_are_accepted(self):
        cardmod.check_return(self.loaded(ret_card()))
        cardmod.check_return(self.loaded(ret_card(catch=False)))
        cardmod.check_return(self.loaded(ret_card(line=None)))

    def test_other_shapes_are_refused(self):
        bad = {
            "three screens": ret_card(),
            "no rows": card("back", ("T", [text(30)])),
            "text last": card("back", ("T", [rows(("a", "b", None, None)), text(30)])),
            "extra block": card("back", ("T", [text(30), rows(("a", "b", None, None)), text(30)])),
        }
        bad["three screens"]["screens"].append({"title": "x", "blocks": [
            {"type": "text", "text": "y"}]})
        bad["react"] = ret_card()
        bad["react"]["screens"][1]["react"] = {"id": "r1"}
        for name, c in bad.items():
            with self.subTest(name), self.assertRaises(cardmod.CardError):
                cardmod.check_return(self.loaded(c))


class TestReturnConfig(EditionCase):
    def ret(self, cid="back", **extra):
        self.channel(cid, {"type": "file", "path": f"{cid}.json"}, **{"return": True, **extra})

    def test_the_key_loads_and_defaults_to_two_screens_and_no_feedback(self):
        self.edition(["a", "back"], answers_url="/m/a", end={"feedback": True})
        self.file_channel("a")
        self.ret()
        cfg, errors = channels.load()
        self.assertEqual(errors, [])
        back = next(c for c in cfg.channels if c.id == "back")
        self.assertEqual((back.returns, back.max_screens, back.end_feedback), (True, 2, False))
        self.assertFalse(next(c for c in cfg.channels if c.id == "a").returns)

    def test_refusals(self):
        cases = {
            "not a bool": {"return": "yes"},
            "three screens": {"max_screens": 3},
            "lead": {"lead": True},
            "end feedback": {"end_feedback": True},
        }
        for name, extra in cases.items():
            self.edition(["back"])
            with self.subTest(name):
                self.channel("back", {"type": "file", "path": "x.json"}, **{"return": True, **extra})
                _, errors = channels.load()
                self.assertEqual(len(errors), 1, name)

    def test_a_model_writer_cannot_be_the_return_channel(self):
        self.edition(["back"])
        self.channel("back", {"type": "model", "model": "p:m", "sources": [
            {"type": "rss", "url": "https://example.org/f.xml"}], "prompt": "p.md"},
            **{"return": True})
        _, errors = channels.load()
        self.assertTrue(any("model" in str(e) for e in errors))

    def test_at_most_one_return_channel(self):
        self.edition(["a", "b"])
        self.ret("a")
        self.ret("b")
        cfg, errors = channels.load()
        self.assertEqual([c.id for c in cfg.channels], ["a"])
        self.assertEqual(len(errors), 1)
        self.assertIn("only one channel", str(errors[0]))


class TestReturnBuild(EditionCase):
    def setup_edition(self, card_obj, **extra):
        self.edition(["a", "back"])
        self.file_channel("a")
        path = self.edir / "back.card.json"
        path.write_text(json.dumps(card_obj))
        self.channel("back", {"type": "file", "path": path.name}, **{"return": True, **extra})
        return path

    def test_the_manifest_entry_carries_return_and_no_feedback(self):
        self.setup_edition(ret_card())
        s = build.build("2026-01-02", now=datetime(2026, 1, 2, 5, 30))
        self.assertEqual(s["ok"], ["a", "back"])
        m = json.loads((self.state / "edition/editions/2026-01-02/edition.json").read_text())
        a, back = m["channels"]
        self.assertNotIn("return", a)
        self.assertIs(back["return"], True)
        self.assertIs(back["end_feedback"], False)

    def test_a_card_of_the_wrong_shape_is_a_failure_not_a_quiet_day(self):
        self.setup_edition(card("back", ("T", [text(40)])))
        s = build.build("2026-01-02")
        self.assertEqual(s["unavailable"], ["back"])
        self.assertFalse((self.state / "edition/editions/2026-01-02/back.json").exists())

    def test_a_sit_out_is_allowed(self):
        self.setup_edition({"channel": "back", "generated_at": "2026-01-02T05:00:00Z",
                            "sit_out": "Nothing to come back to"})
        s = build.build("2026-01-02", now=datetime(2026, 1, 2, 6, 0))
        self.assertEqual(s["sat_out"], ["back"])


class TestReturnSite(unittest.TestCase):
    def render(self, ents, **kw):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        return render_ret(ents, t.name, **kw)[1]

    def test_home_holds_the_front_and_the_panel(self):
        files = self.render(entries())
        home = files["index.html"]
        self.assertIn('<div id="today" class="front">', home)
        self.assertIn("has-return", home)
        self.assertLess(home.index('id="today"'), home.index('class="return '))   # ~ needs it first
        self.assertIn('href="#today"', home)
        self.assertIn('href="back-1.html"', home)
        self.assertIn("Two things still stand.", home)
        self.assertIn("Today starts after this.", home)
        self.assertIn("A call is still waiting", home)
        # today's index is inside the front, and it does not list the return channel
        front_html = home[home.index('id="today"'):home.index('class="return ')]
        for cid in "abc":
            self.assertIn(f'href="{cid}-1.html"', front_html)
        self.assertNotIn("back-1.html", front_html)

    def test_the_panel_css_is_target_driven_with_no_script(self):
        css = (Path(channels.DEFAULT_THEME) / "theme.css").read_text()
        self.assertIn(".tiles.has-return > .front:target ~ .return { display: none; }", css)
        self.assertIn(".tiles.has-return > .front { display: none; }", css)
        self.assertNotIn("<script", self.render(entries())["index.html"].split("<body")[1])

    def test_the_return_channel_is_in_no_list_count_or_chain(self):
        files = self.render(entries(("f", "ok", front("f", 3, fyi=True))))
        home = files["index.html"]
        self.assertIn("4 of 4 cards OK", home)                   # a, b, c, f: not back
        self.assertNotIn('class="row tile-', home.split('class="return ')[1])
        self.assertNotIn("back-1.html", files["brief.html"])
        end = files["end.html"]
        self.assertNotIn("not-worth-it", end)
        for page in ("a-1.html", "b-1.html", "c-1.html", "f-1.html", "brief.html"):
            self.assertNotIn("back-1.html", files[page], page)
        self.assertIn('class="nav-next" href="b-1.html">', files["a-1.html"])
        self.assertIn('class="nav-next" href="brief.html">', files["c-1.html"])

    def test_the_minutes_are_todays_and_the_catch_up_pages_own(self):
        long = card("a", ("T", [text(1300), text(1300, 1)]))
        files = self.render([("a", "ok", long), ("back", "ok", ret_card())])
        want = site.read_minutes(cardmod.loads(json.dumps(long), channel_id="a", max_screens=3,
                                               max_blocks_per_screen=200,
                                               max_chars_per_screen=50_000))
        self.assertGreater(want, 1)
        self.assertIn(f"about {want} min", files["index.html"])
        self.assertIn("one page · 1 min", files["index.html"])
        # the return channel's own words are not in today's minutes
        again = self.render([("a", "ok", long), ("back", "ok", ret_card(
            line="word " * 600))])
        self.assertIn(f"about {want} min", again["index.html"])

    def test_the_catch_up_page_is_the_second_screen_and_goes_on_to_today(self):
        files = self.render(entries())
        page = files["back-1.html"]
        self.assertIn("Fri 18 Dec", page)
        self.assertIn("Two checks stay unless undone.", page)
        self.assertIn('class="b-rows"', page)
        self.assertNotIn("Two things still stand", page)          # the panel's own screen
        self.assertIn('class="nav-next" href="a-1.html">Today\u2019s A \u203a', page)
        self.assertIn("1 / 1", page)
        self.assertNotIn('class="nav-back"', page)
        self.assertNotIn("back-2.html", files)

    def test_every_other_link_to_home_is_todays(self):
        files = self.render(entries(("f", "ok", front("f", 3, fyi=True))))
        for name, body in files.items():
            if not name.endswith(".html") or name == "index.html":
                continue
            self.assertNotIn('href="index.html"', body, name)
        self.assertIn('class="nav-home" href="index.html#today">Home', files["a-1.html"])
        self.assertIn('class="nav-home" href="index.html#today">Home', files["back-1.html"])
        self.assertIn('href="index.html#today"', files["end.html"])
        self.assertIn('class="nav-home" href="index.html#today">', files["brief.html"])

    def test_a_single_screen_card_has_no_catch_up(self):
        files = self.render(entries(ret=ret_card(catch=False)))
        self.assertNotIn("back-1.html", files)
        self.assertNotIn("Catch up first", files["index.html"])
        self.assertIn("return-one", files["index.html"])
        self.assertIn('href="#today"', files["index.html"])

    def test_a_sat_out_return_channel_leaves_no_trace(self):
        sat = {"channel": "back", "generated_at": "2026-01-02T05:00:00Z", "sit_out": "Nothing"}
        files = self.render(entries(ret=sat, status="sat_out"))
        plain = self.render(entries(ret=False))
        self.assertEqual(files["index.html"], plain["index.html"])
        self.assertEqual(sorted(files), sorted(plain))
        for name, body in files.items():
            if name.endswith(".html"):
                self.assertNotIn("#today", body, name)
                self.assertNotRegex(body, r"\bback-\d", name)
                self.assertNotIn("return", re.sub(r"page-[a-z]+", "", body.split("<body")[1]), name)

    def test_a_stale_or_unavailable_return_channel_never_hides_the_day(self):
        plain = self.render(entries(ret=False))
        for status in ("stale", "unavailable"):
            with self.subTest(status):
                files = self.render(entries(status=status))
                home = files["index.html"]
                self.assertNotIn("has-return", home)
                self.assertNotIn("#today", home)
                self.assertNotIn('class="return', home)
                for cid in "abc":
                    self.assertIn(f'href="{cid}-1.html"', home)
                self.assertNotIn("back-1.html", files)
                self.assertEqual(sorted(files), sorted(plain))
                # not counted as a failed card either: it is in no list of the day
                self.assertEqual(re.search(r"Built[^<]*", home).group(0),
                                 re.search(r"Built[^<]*", plain["index.html"]).group(0))

    def test_a_return_card_of_the_wrong_shape_in_storage_is_ignored(self):
        bad = card("back", ("T", [text(40)]))
        files = self.render(entries(ret=bad))
        self.assertNotIn("has-return", files["index.html"])
        self.assertNotIn("back-1.html", files)

    def test_no_panel_when_there_is_no_day_to_go_on_to(self):
        files = self.render([("back", "ok", ret_card())])
        self.assertNotIn("has-return", files["index.html"])

    def test_views_use_the_ordinary_slugs(self):
        files = self.render(entries())
        self.assertIn("/v/2026-01-02/back-1", files["back-1.html"])
        self.assertIn("/v/2026-01-02/index", files["index.html"])
        from curated_digest.edition import serve
        self.assertRegex("back-1", f"^(?:{serve.SLUG_PATTERN})$")

    def test_the_ask_on_the_catch_up_page_is_a_live_form(self):
        files = self.render(entries())
        self.assertIn('action="/m/a/' + "a" * 32 + '/fine"', files["back-1.html"])
        self.assertIn(">Undo both<", files["back-1.html"])

    def test_rows_that_do_not_fit_the_panel_lose_the_last_ones_first(self):
        long = rows(*[(f"Row {i}", prose(88, i), "Open", "strong") for i in range(6)])
        files = self.render(entries(ret=ret_card(panel=long)))
        home = files["index.html"]
        shown = n_rows(home)
        self.assertTrue(0 < shown < 6, shown)
        for i in range(shown):
            self.assertIn(f"Row {i}<", home)
        self.assertNotIn(f"Row {shown}<", home)
        self.assertIn("Two things still stand.", home)

    def test_a_few_short_rows_are_all_shown(self):
        files = self.render(entries())
        self.assertEqual(n_rows(files["index.html"]), 3)

    def test_card_text_is_escaped_on_both_screens(self):
        c = ret_card(headline=EVIL, line=EVIL, panel=rows((EVIL[:18], EVIL[:90], EVIL[:12], None)))
        c["screens"][1]["blocks"][0] = rows((EVIL[:18], EVIL[:90], None, "strong"))
        files = self.render(entries(ret=c))
        for name in ("index.html", "back-1.html"):
            self.assertNotIn("<script>alert", files[name], name)
            self.assertIn("&lt;script&gt;", files[name], name)

    def test_the_catch_up_rows_are_cut_onto_a_second_page_before_they_scroll(self):
        c = ret_card()
        c["screens"][1]["blocks"][0] = rows(*[(f"Fri {i} Dec", prose(88, i), "Kept", None)
                                             for i in range(6)])
        files = self.render(entries(ret=c))
        self.assertIn("back-2.html", files)
        self.assertIn('class="nav-next" href="back-2.html">Next', files["back-1.html"])
        self.assertIn('class="nav-next" href="a-1.html">', files["back-2.html"])
        self.assertEqual(sum(n_rows(files[n]) for n in ("back-1.html", "back-2.html")), 6)


class _Files:
    """The rendered site read straight from disk: these pages need no server."""

    def __init__(self, out):
        self.out = Path(out)

    def url(self, name=""):
        return f"file://{self.out}/{name or 'index.html'}"


@unittest.skipUnless(_chrome(), "no Chrome to render with")
class TestReturnInTheBrowser(unittest.TestCase):
    def serve(self, ents, **kw):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out, files = render_ret(ents, tmp.name, **kw)
        return _Files(out), files

    def sessions(self):
        for size in SIZES:
            c = browser.Chrome(_chrome(), size)
            self.addCleanup(c.close)
            yield size, c

    STATE_JS = """JSON.stringify((() => {
      const vis = s => { const e = document.querySelector(s);
        return !!e && getComputedStyle(e).display !== 'none' && e.getBoundingClientRect().height > 0; };
      const d = document.documentElement;
      return {panel: vis('.return'), front: vis('.front'), h: d.scrollHeight, w: d.scrollWidth,
              hash: location.hash};
    })())"""

    def state(self, c):
        return json.loads(c.eval(self.STATE_JS))

    def test_no_hash_shows_the_panel_and_today_shows_the_front_with_no_script(self):
        srv, _ = self.serve(entries())
        for size, c in self.sessions():
            c.page("Emulation.setScriptExecutionDisabled", {"value": True})
            c.goto(srv.url("index.html"))
            s = self.state(c)
            with self.subTest(size=size, view="panel"):
                self.assertEqual((s["panel"], s["front"]), (True, False))
                self.assertLessEqual(s["h"], size[1])
                self.assertLessEqual(s["w"], size[0])
            c.goto(srv.url("index.html#today"))
            s = self.state(c)
            with self.subTest(size=size, view="today"):
                self.assertEqual((s["panel"], s["front"]), (False, True))
                self.assertLessEqual(s["h"], size[1])

    def test_the_two_buttons_lead_where_they_say(self):
        srv, _ = self.serve(entries())
        for size, c in self.sessions():
            c.goto(srv.url("index.html"))
            c.loaded_after(lambda: c.eval("document.querySelector('.return-go:not(.return-primary)').click()"))
            self.assertTrue(c.eval("location.pathname").endswith("/back-1.html"))
            c.loaded_after(lambda: c.eval("document.querySelector('.nav-next').click()"))
            self.assertTrue(c.eval("location.pathname").endswith("/a-1.html"))
            c.loaded_after(lambda: c.eval("document.querySelector('.nav-home').click()"))
            s = self.state(c)
            self.assertEqual((s["panel"], s["front"], s["hash"]), (False, True, "#today"))

    def test_just_today_swaps_the_states_in_place(self):
        srv, _ = self.serve(entries())
        for size, c in self.sessions():
            c.goto(srv.url("index.html"))
            c.eval("document.querySelector('.return-primary').click()")
            self.assertTrue(c.wait_for(lambda: self.state(c)["front"]))
            self.assertEqual(self.state(c)["panel"], False)

    def test_taps_are_at_least_44px(self):
        srv, _ = self.serve(entries())
        for size, c in self.sessions():
            c.goto(srv.url("index.html"))
            h = float(c.eval("Math.min(...[...document.querySelectorAll('.return-go')]"
                             ".map(e => e.getBoundingClientRect().height))"))
            self.assertGreaterEqual(h, 44)

    def test_the_fullest_panel_and_the_estimate(self):
        """Six rows of 90 characters, a long headline and line: the panel drops rows rather
        than scroll, at both sizes, and the estimate is never under what Chrome draws."""
        loud = rows(*[(f"Label {i} label", prose(88, i), "Tag tag tag", "strong")
                      for i in range(6)])
        shapes = {
            "full": ret_card(headline=prose(88).rstrip("."), line=prose(100, 2), panel=loud),
            "short": ret_card(),
            "one row": ret_card(panel=rows(("Desk", "Waiting", "Open", None))),
            "no line": ret_card(line=None, panel=loud),
        }
        for name, c in shapes.items():
            srv, files = self.serve(entries(ret=c))
            kept = n_rows(files["index.html"])
            items = cardmod.loads(json.dumps(c), channel_id="back", max_screens=3).screens[0]
            for size, ch in self.sessions():
                ch.goto(srv.url("index.html"))
                s = self.state(ch)
                need = float(ch.eval(
                    "document.querySelector('.return-choice').getBoundingClientRect().bottom"
                    " + parseFloat(getComputedStyle(document.body).paddingBottom)"))
                est = site._return_panel_px(
                    size[0], True, items.title,
                    next((b.text for b in items.blocks if isinstance(b, cardmod.Text)
                          and 'class="return-dek"' in files["index.html"]), None),
                    next(b for b in items.blocks if isinstance(b, cardmod.Rows)).items[:kept],
                    True)
                with self.subTest(shape=name, size=size):
                    self.assertLessEqual(s["h"], size[1], "Home scrolls")
                    self.assertGreaterEqual(est, need - 1, "estimate under Chrome")
                    self.assertLessEqual(est - need, 40, "estimate far over Chrome")

    def test_a_failed_card_makes_the_freshness_line_taller_and_the_panel_still_fits(self):
        loud = rows(*[(f"Label {i}", prose(60, i), "Open", None) for i in range(6)])
        ents = entries(("bad", "stale", front("bad", 4)), ret=ret_card(panel=loud))
        srv, _ = self.serve(ents)
        for size, c in self.sessions():
            c.goto(srv.url("index.html"))
            self.assertLessEqual(self.state(c)["h"], size[1])
            self.assertIn("freshness-warn", c.eval("document.querySelector('.freshness').className"))

    def test_the_catch_up_page_fits_and_the_rows_never_overflow_sideways(self):
        c = ret_card()
        c["screens"][1]["blocks"][0] = rows(*[
            (f"Fri {i} Dec", prose(70, i), "Over" if i % 2 else "Kept", None) for i in range(4)]
            + [("And 3 earlier", "x" * 40, None, "quiet")])
        srv, files = self.serve(entries(ret=c))
        names = [n for n in sorted(files) if re.fullmatch(r"back-\d+\.html", n)]
        for size, ch in self.sessions():
            for n in names:
                ch.goto(srv.url(n))
                r = json.loads(ch.eval(READ_JS))
                with self.subTest(page=n, size=size):
                    self.assertLessEqual(r["h"], size[1], "page scrolls")
                    self.assertLessEqual(r["w"], size[0])
                    self.assertEqual(r["small"], [])

    def test_the_cues_fit_both_pages_at_both_sizes(self):
        c = ret_card()
        c["screens"][0]["blocks"][-1] = {"type": "rows", "items": [
            {"label": "Markets", "text": "Index up 4.5% since 17 Dec", "tag": "Noted", "tone": "quiet",
             "accent": "orange", "trend": [1, 3, 2, 5]},
            {"label": "Desk", "text": prose(70, 1)[:90], "tag": "Open", "tone": "strong", "accent": "teal"}]}
        c["screens"][1]["blocks"][0] = {"type": "rows", "dated": True, "items": [
            {"label": f"Fri {i} Dec", "text": prose(70, i)[:90], "tag": "Over", "tone": "quiet",
             "accent": "blue"} for i in range(1, 5)]}
        srv, files = self.serve(entries(ret=c))
        names = ["index.html"] + [n for n in sorted(files) if re.fullmatch(r"back-\d+\.html", n)]
        for size, ch in self.sessions():
            for n in names:
                ch.goto(srv.url(n))
                r = json.loads(ch.eval(READ_JS))
                with self.subTest(page=n, size=size):
                    self.assertLessEqual(r["h"], size[1], "page scrolls")
                    self.assertLessEqual(r["w"], size[0])
                    self.assertEqual(r["small"], [])


if __name__ == "__main__":
    unittest.main()

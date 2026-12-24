"""Pages that are full, and pages that are not (R88 to R91).

A lead whose card is one screen of plain paragraphs may be drawn on the front page with no
page of its own (`inline`); a forecast the In brief page already draws in full has no page of
its own either; and the rows of a compact quotes panel grow into the spare height of a page that
would otherwise be 40% blank. The unit tests pin the contract and every place that assumed a
channel has a page; the browser tests pin what a reader sees at 412 x 714 and 360 x 740
(skipped when there is no Chrome). No page may link to a page that is not in the site."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest.edition import build, channels, publish, site
from curated_digest.edition import card as cardmod

try:
    import browser
    import test_edition_fit as fit
    from test_edition import EditionCase, _chrome, good
    from test_edition_graphics import SNOW, WEEK, FREEZE, days, wx
    from test_edition_return import entries as ret_entries, render_ret
except ImportError:
    from tests import browser
    from tests import test_edition_fit as fit
    from tests.test_edition import EditionCase, _chrome, good
    from tests.test_edition_graphics import SNOW, WEEK, FREEZE, days, wx
    from tests.test_edition_return import entries as ret_entries, render_ret

SIZES = fit.SIZES
EXTERNAL = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//)", re.I)


def dead_links(files) -> list:
    """(page, href) of every link in the built site that leads to a page that is not in it."""
    out = []
    for name, body in files.items():
        if not name.endswith(".html"):
            continue
        for href in re.findall(r'<a\b[^>]*?\shref="([^"]*)"', body):
            if not href or EXTERNAL.match(href):
                continue
            target = href.split("#")[0].split("?")[0]
            if target in ("", "./"):
                continue
            if target not in files:
                out.append((name, href))
    return out


def lead_card(cid="lead", paras=(180, 120), title="A short headline for today", fact="Fictional fact"):
    c = fit.card(cid, (title, [fit.text(n, i) for i, n in enumerate(paras)]))
    c["tile"]["fact"] = fact
    return c


def plain(i, fact=None):
    c = fit.card(f"c{i}", ("T", [fit.text(60, i)]))   # the card of channel c<i>
    c["tile"]["fact"] = fact or fit.prose(20 + 9 * i, i).rstrip(".")
    return c


def site_of(ents, root, flags=None, **kw):
    """Render a stored edition; `flags` is {channel id: extra manifest keys} (lead, inline)."""
    d = fit.write_edition(Path(root) / "ed", ents)
    m = json.loads((d / "edition.json").read_text())
    for e in m["channels"]:
        e.update((flags or {}).get(e["id"], {}))
    (d / "edition.json").write_text(json.dumps(m))
    files = site.render(d, channels.DEFAULT_THEME, **kw)
    out = Path(root) / "site"
    out.mkdir()
    for name, body in files.items():
        (out / name).write_text(body, "utf-8")
    return out, files


LEAD = {"lead": {"lead": True, "inline": True}}


def inline_ents(n=3, **kw):
    return [("lead", "ok", lead_card(**kw))] + [(f"c{i}", "ok", plain(i)) for i in range(n)]


class TestChannelKey(EditionCase):
    def test_inline_is_a_validated_boolean_that_needs_lead(self):
        self.edition(["a"])
        self.file_channel("a", lead=True, inline=True)
        cfg, errors = channels.load()
        self.assertEqual(errors, [])
        self.assertTrue(cfg.channels[0].inline)
        for bad, why in (({"lead": True, "inline": "yes"}, "inline must be true or false"),
                         ({"inline": True}, "inline needs lead: true"),
                         ({"lead": False, "inline": True}, "inline needs lead: true")):
            with self.subTest(bad):
                self.file_channel("a", **bad)
                cfg, errors = channels.load()
                self.assertEqual(len(errors), 1)
                self.assertIn(why, str(errors[0]))
        self.file_channel("a", lead=True)
        self.assertFalse(channels.load()[0].channels[0].inline)

    def test_the_manifest_carries_inline_the_way_it_carries_lead(self):
        self.edition(["a", "b"])
        self.file_channel("a", lead=True, inline=True)
        self.file_channel("b", lead=True)
        build.build("2026-01-02")
        cfg, _ = channels.load()
        m = json.loads((build.editions_root(cfg) / "2026-01-02" / "edition.json").read_text())
        a, b = m["channels"]
        self.assertEqual((a.get("lead"), a.get("inline")), (True, True))
        self.assertEqual((b.get("lead"), b.get("inline")), (True, None))


class TestInlineLead(unittest.TestCase):
    def render(self, ents, flags=LEAD, **kw):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        return site_of(ents, t.name, flags, **kw)[1]

    def test_the_text_is_in_the_block_and_the_channel_has_no_page(self):
        files = self.render(inline_ents())
        idx = files["index.html"]
        block = re.search(r'<div class="lead tile-\w+ lead--inline">.*?</div>', idx, re.S).group(0)
        self.assertIn('<span class="lead-tag">Lead</span>', block)
        self.assertEqual(block.count('<p class="lead-text">'), 2)
        self.assertNotIn("lead-detail", block)
        self.assertNotIn("<a ", block)
        self.assertNotIn('<a class="lead', idx)
        self.assertNotIn("lead-1.html", "".join(files.values()))
        self.assertNotIn("lead-1", files["stamp.json"])
        self.assertEqual(idx.count('class="row '), 3)                 # the index is the others

    def test_the_screen_title_is_the_headline_when_it_fits_two_lines_else_the_fact(self):
        idx = self.render(inline_ents())["index.html"]
        self.assertIn('<span class="lead-fact">A short headline for today</span>', idx)
        idx = self.render(inline_ents(title=fit.prose(58).rstrip(".")))["index.html"]
        self.assertIn('<span class="lead-fact">Fictional fact</span>', idx)
        idx = self.render(inline_ents(title="Today"))["index.html"]       # a generic title says nothing
        self.assertIn('<span class="lead-fact">Fictional fact</span>', idx)
        idx = self.render(inline_ents(title="Lead"))["index.html"]        # the channel's own name too
        self.assertIn('<span class="lead-fact">Fictional fact</span>', idx)

    def test_without_the_opt_in_or_when_the_card_is_more_than_paragraphs_nothing_changes(self):
        link = fit.link("Example Daily", 1)
        shapes = {
            "not opted in": (inline_ents(), {"lead": {"lead": True}}),
            "a link": ([("lead", "ok", fit.card("lead", ("T", [fit.text(100), link])))] + inline_ents()[1:], LEAD),
            "an ask": ([("lead", "ok", fit.card("lead", ("T", [fit.text(100), fit.ask("go", "Go?", "Yes", "No")])))]
                       + inline_ents()[1:], LEAD),
            "two screens": ([("lead", "ok", fit.card("lead", ("A", [fit.text(60)]), ("B", [fit.text(60, 1)])))]
                            + inline_ents()[1:], LEAD),
            "a heading": ([("lead", "ok", fit.card("lead", ("T", [fit.heading(20), fit.text(60)])))]
                          + inline_ents()[1:], LEAD),
            "a marked paragraph": ([("lead", "ok", fit.card("lead", ("T", [{**fit.text(60), "role": "Why"}])))]
                                   + inline_ents()[1:], LEAD),
            "stale": ([("lead", "stale", lead_card())] + inline_ents()[1:], LEAD),
        }
        for name, (ents, flags) in shapes.items():
            with self.subTest(name):
                files = self.render(ents, flags)
                self.assertNotIn("lead--inline", files["index.html"])
                self.assertIn("lead-1.html", files)

    def test_a_card_with_a_detail_keeps_its_block_and_page_when_the_text_does_not_fit(self):
        long = lead_card(paras=(400, 400, 400, 400))
        long["tile"]["detail"] = "Fictional detail line"
        files = self.render([("lead", "ok", long)] + inline_ents()[1:])
        idx = files["index.html"]
        self.assertIn('<a class="lead tile-blue" href="lead-1.html">', idx)
        self.assertIn("Fictional detail line", idx)
        self.assertIn("lead-1.html", files)
        # no detail and no fit: not a lead at all, an ordinary row, as before
        bare = lead_card(paras=(400, 400, 400, 400))
        files = self.render([("lead", "ok", bare)] + inline_ents()[1:])
        self.assertNotIn('class="lead ', files["index.html"])
        self.assertIn('<a class="row tile-blue" href="lead-1.html">', files["index.html"])

    def test_the_compact_index_is_tried_when_the_normal_one_does_not_leave_room(self):
        """The same lead: roomy with a few rows, compact when the rows would not leave room."""
        seen = {}
        for n in range(1, 9):
            idx = self.render(inline_ents(n, paras=(260, 220)))["index.html"]
            seen[n] = ("lead--inline" in idx, "index--compact" in idx)
        self.assertEqual(seen[1], (True, False))
        self.assertIn((True, True), seen.values())            # some count needed the compact index
        self.assertIn((False, False), seen.values())           # and past that it does not fit
        order = [seen[n] for n in sorted(seen)]
        self.assertEqual(order, sorted(order, key=lambda s: (not s[0], s[1])))

    def test_pager_labels_and_the_in_brief_back_skip_a_channel_with_no_page(self):
        ents = inline_ents(2) + [("f1", "ok", fit.fyi_card(1))]
        files = self.render(ents)
        self.assertNotIn("lead-1.html", files)
        self.assertNotIn('class="nav-back"', files["c0-1.html"])           # the first page: no Back
        self.assertIn('class="nav-next" href="c1-1.html">C1', files["c0-1.html"])
        self.assertIn('class="nav-next" href="brief.html">In brief<', files["c1-1.html"])
        self.assertIn('class="nav-back" href="c1-1.html">Back<', files["brief.html"])
        self.assertEqual(dead_links(files), [])
        files = self.render([("lead", "ok", lead_card()), ("f1", "ok", fit.fyi_card(1))])
        self.assertIn('class="nav-back" href="index.html">Back<', files["brief.html"])   # nothing before it
        self.assertEqual(dead_links(files), [])
        files = self.render([("lead", "ok", lead_card())])
        self.assertEqual({n for n in files if n.endswith(".html")}, {"index.html", "end.html"})
        self.assertEqual(dead_links(files), [])

    def test_the_old_page_becomes_a_moved_redirect_to_the_front_page(self):
        with tempfile.TemporaryDirectory() as t:
            site_dir = Path(t) / "site"
            before = self.render(inline_ents(2), {})
            self.assertIn("lead-1.html", before)
            publish.publish(before, site_dir)
            after = self.render(inline_ents(2))
            publish.publish(after, site_dir)
            moved = (site_dir / "lead-1.html").read_text()
            self.assertIn("data-moved", moved)
            self.assertIn('url=./', moved)
            self.assertNotIn("data-moved", (site_dir / "index.html").read_text())

    def test_close_page_leaves_it_out_of_no_open_recorded_but_not_useful_still_lists_it(self):
        ents = inline_ents(2)
        kw = dict(answers_base="/m/a", end_feedback=True, views=True,
                  token_for=lambda day, cid, a: ("open", "a" * 32))
        files = self.render(ents, **kw)
        end = files["end.html"]
        cands = re.findall(r'<li data-channel="([^"]+)"', end)
        self.assertEqual(cands, ["c0", "c1"])
        useful = files["not-useful.html"]
        self.assertIn("Lead", useful)                      # the toggle for the channel is still there
        plain_files = self.render(ents, {}, **kw)
        self.assertEqual(re.findall(r'<li data-channel="([^"]+)"', plain_files["end.html"]),
                         ["lead", "c0", "c1"])
        self.assertEqual(dead_links(files), [])

    def test_the_return_panel_and_catch_up_page_have_no_dead_links(self):
        ents = ret_entries()
        ents[0] = ("a", "ok", lead_card("a"))
        with tempfile.TemporaryDirectory() as t:
            out, files = render_ret(ents, t)
        # the return rows' `goto` for the lead (not wired here) and the chain do not break
        self.assertEqual(dead_links(files), [])
        with tempfile.TemporaryDirectory() as t:
            d = fit.write_edition(Path(t) / "ed", ents)
            m = json.loads((d / "edition.json").read_text())
            for e in m["channels"]:
                if e["id"] == "a":
                    e.update({"lead": True, "inline": True})
                if e["id"] == "back":
                    e["return"], e["end_feedback"] = True, False
            (d / "edition.json").write_text(json.dumps(m))
            files = site.render(d, channels.DEFAULT_THEME)
        self.assertIn("lead--inline", files["index.html"])
        self.assertNotIn("a-1.html", files)
        self.assertEqual(dead_links(files), [])
        # the catch-up page goes on to the first page that exists
        self.assertIn('class="nav-next" href="b-1.html">', files["back-1.html"])

    def test_a_return_row_that_names_the_lead_goes_to_the_front_page(self):
        ents = ret_entries()
        ents[0] = ("a", "ok", lead_card("a"))
        panel = {"type": "rows", "items": [{"label": "Lead", "text": "Waiting", "goto": "a"},
                                           {"label": "B", "text": "Also", "goto": "b"}]}
        ents[-1] = ("back", "ok", fit.card("back", ("Two things still stand.", [panel]),
                                           ("Catch-up", [panel])))
        with tempfile.TemporaryDirectory() as t:
            d = fit.write_edition(Path(t) / "ed", ents)
            m = json.loads((d / "edition.json").read_text())
            for e in m["channels"]:
                if e["id"] == "a":
                    e.update({"lead": True, "inline": True})
                if e["id"] == "back":
                    e["return"], e["end_feedback"] = True, False
            (d / "edition.json").write_text(json.dumps(m))
            files = site.render(d, channels.DEFAULT_THEME)
        self.assertIn('href="index.html#today"', files["back-1.html"])
        self.assertIn('href="b-1.html"', files["back-1.html"])
        self.assertEqual(dead_links(files), [])


class TestBriefGraphicDrawnOnce(unittest.TestCase):
    def render(self, ents, **kw):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        return site_of(ents, t.name, **kw)[1]

    def test_a_card_of_only_the_days_block_has_no_page_when_the_page_draws_it(self):
        ents = [("c0", "ok", plain(0)), ("wx", "ok", wx())] + [(f"f{i}", "ok", fit.fyi_card(i)) for i in (1, 2)]
        files = self.render(ents)
        brief = files["brief.html"]
        self.assertIn("brief-graphic", brief)
        self.assertIn('<div class="brief-item tile-teal">', brief)
        self.assertNotIn("wx-1.html", "".join(files.values()))
        self.assertEqual(dead_links(files), [])
        self.assertIn('class="nav-next" href="brief.html">In brief<', files["c0-1.html"])

    def test_compact_form_also_drops_the_page_and_a_not_drawn_item_keeps_it(self):
        four = [("wx", "ok", wx())] + [(f"f{i}", "ok", fit.fyi_card(i)) for i in (1, 2, 3)]
        files = self.render(four)
        self.assertIn("days-compact", files["brief.html"])
        self.assertNotIn("wx-1.html", files)
        many = [("wx", "ok", wx())] + [(f"f{i}", "ok", fit.fyi_card(i)) for i in range(1, 8)]
        files = self.render(many)
        self.assertNotIn("brief-graphic", files["brief.html"])        # not drawn: as today
        self.assertIn('href="wx-1.html"', files["brief.html"])
        self.assertIn("wx-1.html", files)
        self.assertEqual(dead_links(files), [])

    def test_a_card_with_more_than_the_graphic_keeps_its_page(self):
        extra = fit.card("wx", ("Forecast", [days(*SNOW, mark=FREEZE), fit.text(60)]), fyi=True)
        files = self.render([("wx", "ok", extra), ("f1", "ok", fit.fyi_card(1))])
        self.assertIn("brief-graphic", files["brief.html"])
        self.assertIn('href="wx-1.html"', files["brief.html"])
        self.assertIn("wx-1.html", files)
        self.assertEqual(dead_links(files), [])

    def test_the_end_page_and_the_not_opened_row_still_work(self):
        ents = [("c0", "ok", plain(0)), ("wx", "ok", wx()), ("f1", "ok", fit.fyi_card(1))]
        kw = dict(answers_base="/m/a", end_feedback=True, views=True,
                  token_for=lambda day, cid, a: ("open", "a" * 32))
        files = self.render(ents, **kw)
        self.assertEqual(re.findall(r'<li data-channel="([^"]+)"', files["end.html"]), ["c0"])
        self.assertIn("Wx", files["not-useful.html"])
        self.assertEqual(dead_links(files), [])


def short(blocks=None, title="Garden pump offline", fact="Garden pump offline",
          detail="Check the outdoor outlet", tone="warn", **kw):
    c = fit.card("pump", (title, blocks or [{"type": "text", "text": "Check the outdoor outlet."}]), fyi=True)
    c["tile"].update(fact=fact, detail=detail, tone=tone)
    c["screens"][0].update(kw)
    return c


class TestItemSaysAllOfTheCard(unittest.TestCase):
    """R91: a page that would only repeat its In brief item is not built."""

    def render(self, card):
        with tempfile.TemporaryDirectory() as t:
            return site_of([("c0", "ok", plain(0)), ("pump", "ok", card)], t)[1]

    def test_no_page_when_the_item_says_it_all(self):
        rows = [{"type": "list", "items": [{"text": "Check the outdoor outlet", "tone": "warn"}]}]
        for card in (short(), short(rows)):
            files = self.render(card)
            self.assertNotIn("pump-1.html", "".join(files.values()))
            self.assertRegex(files["brief.html"], r'<div class="brief-item tile-[a-z]+ tone-warn">')
            self.assertEqual(dead_links(files), [])

    def test_a_stamped_item_comes_first_and_the_front_page_row_says_it(self):
        quiet = [(f"f{i}", "ok", fit.fyi_card(i)) for i in (1, 2)]
        with tempfile.TemporaryDirectory() as t:
            files = site_of([("c0", "ok", plain(0))] + quiet + [("pump", "ok", short())], t)[1]
        self.assertRegex(files["index.html"], r'class="row tile-grey tone-warn row-brief".*?row-fact">Garden pump offline<')
        names = re.findall(r'brief-fact">([^<]*)', files["brief.html"])
        self.assertEqual(names[0], "Garden pump offline")
        with tempfile.TemporaryDirectory() as t:
            files = site_of([("c0", "ok", plain(0))] + quiet, t)[1]
        self.assertIn('class="row tile-grey row-brief"', files["index.html"])

    def test_a_calm_item_has_no_stamp(self):
        self.assertNotIn("tone-", self.render(short(tone="info"))["brief.html"].split('class="brief"')[1])

    def test_anything_more_keeps_the_page(self):
        line = {"type": "text", "text": "Check the outdoor outlet."}
        long = "Check the outdoor outlet behind the shed and then the timer in the garage cupboard"
        for name, card in {
            "another line": short([line, {"type": "text", "text": "It ran until Tuesday."}]),
            "a title of its own": short(title="The pump by the shed"),
            "a role": short([{**line, "role": "Needs a look"}]),
            "a link": short([{"type": "list", "items": [{"text": "Check the outdoor outlet", "url": "https://example.org/"}]}]),
            "a detail the item cuts": short([{"type": "text", "text": long}], detail=long),
        }.items():
            with self.subTest(name):
                files = self.render(card)
                self.assertIn('href="pump-1.html"', files["brief.html"])
                self.assertIn("pump-1.html", files)
                self.assertEqual(dead_links(files), [])


class TestEveryLinkResolves(unittest.TestCase):
    """No dead link in a built site: the whole fictional sweep of the fit tests, and the shapes
    this change adds."""

    def test_the_fit_sweep_has_no_dead_link(self):
        for name, entries in zip("ABC", fit.fixtures()):
            with tempfile.TemporaryDirectory() as t:
                files = fit.render(entries, t, feedback=name != "C")[1]
            with self.subTest(sweep=name):
                self.assertGreater(len(files), 10)
                self.assertEqual(dead_links(files), [])

    def test_every_shape_with_no_page_has_none(self):
        quiet = [("f1", "ok", fit.fyi_card(1))]
        scenes = {
            "inline lead": inline_ents(3) + quiet,
            "inline lead alone": [("lead", "ok", lead_card())],
            "inline lead and a forecast": inline_ents(2) + [("wx", "ok", wx())] + quiet,
            "forecast alone": [("wx", "ok", wx())],
            "forecast and others": [("c0", "ok", plain(0)), ("wx", "ok", wx())] + quiet,
        }
        for name, ents in scenes.items():
            for answers in (False, True):
                with self.subTest(scene=name, answers=answers), tempfile.TemporaryDirectory() as t:
                    kw = dict(answers_base="/m/a", end_feedback=True, views=True,
                              token_for=lambda day, cid, a: ("open", "a" * 32)) if answers else {}
                    files = site_of(ents, t, LEAD, **kw)[1]
                    self.assertEqual(dead_links(files), [])

    def test_the_checker_finds_a_dead_link(self):
        self.assertEqual(dead_links({"index.html": '<a href="x-1.html">x</a>'}), [("index.html", "x-1.html")])
        self.assertEqual(dead_links({"index.html": '<a href="x-1.html#a">x</a><a href="https://e.org/">e</a>',
                                     "x-1.html": ""}), [])


class TestStretchedSpark(unittest.TestCase):
    def test_a_quotes_spark_is_stretched_and_the_other_sparks_are_not(self):
        svg = site._spark_svg([1, 3, 2, 5], 120, 48, 6, "spark q-spark", "Name", stretch=True)
        self.assertIn('preserveAspectRatio="none"', svg)
        self.assertNotIn("<circle", svg)
        self.assertEqual(svg.count('<polyline class="spark-pip'), 2)
        flat = site._spark_svg([1, 3, 2, 5], 72, 26, 3, "spark row-spark", None, dot=3.5, decor=True)
        self.assertNotIn("preserveAspectRatio", flat)
        self.assertIn("<circle", flat)
        card = fit.card("q", ("Q", [fit.quotes(5)]))
        c = cardmod.loads(json.dumps(card), channel_id="q", max_screens=3,
                          max_blocks_per_screen=50, max_chars_per_screen=5000)
        html = site.render_block(c.screens[0].blocks[0])
        self.assertEqual(html.count('preserveAspectRatio="none"'), 5)

    def test_the_stylesheet_keeps_the_stroke_and_the_mark_round(self):
        css = (Path(channels.DEFAULT_THEME) / "theme.css").read_text()
        self.assertRegex(css, r"\.q-spark \.spark-line \{[^}]*vector-effect: non-scaling-stroke")
        self.assertRegex(css, r"\.q-spark \.spark-pip[^{]*\{[^}]*stroke-linecap: round[^}]*non-scaling-stroke")

    def test_a_bare_panel_is_marked_so_its_rows_grow_less(self):
        bare = fit.quotes(5)
        for i in bare["items"]:
            i["changes"] = []
        self.assertIn("q-bare", site._quotes(cardmod.loads(json.dumps(
            fit.card("q", ("Q", [bare]))), channel_id="q", max_screens=3, max_blocks_per_screen=50,
            max_chars_per_screen=5000).screens[0].blocks[0]))


NEED_FRONT = """(() => { const st = document.createElement('style');
  st.textContent = 'body{min-height:0!important}.tiles{flex:none!important}'; document.head.appendChild(st);
  const t = document.querySelector('.tiles');
  return t.getBoundingClientRect().bottom + parseFloat(getComputedStyle(document.body).paddingBottom); })()"""


@unittest.skipUnless(_chrome(), "no Chrome to render with")
class TestInlineLeadFitsInChrome(unittest.TestCase):
    def test_the_front_page_never_scrolls_and_the_estimate_is_never_below_chrome(self):
        seen = {"inline": 0, "other": 0}
        for rows in (1, 4, 8, 9, 12):
            for paras in ((100,), (180, 120), (400,), (150, 150, 150)):
                with tempfile.TemporaryDirectory() as t:
                    ents = inline_ents(rows, paras=paras)
                    ents[1] = ("c0", "ok", dict(plain(0), tile={"fact": "A fact", "tone": "warn"}))
                    out, files = site_of(ents, t, LEAD)
                    idx = files["index.html"]
                    inline = "lead--inline" in idx
                    seen["inline" if inline else "other"] += 1
                    srv = browser.SiteServer(out)
                    self.addCleanup(srv.close)
                    manifest, cards = site._load(Path(t) / "ed" / fit.DAY)
                    plan = site._front_plan(manifest["channels"], cards, True)
                    for size in SIZES:
                        c = browser.Chrome(_chrome(), size)
                        self.addCleanup(c.close)
                        c.goto(srv.url("index.html"))
                        r = json.loads(c.eval(fit.READ_JS))
                        need = float(c.eval(NEED_FRONT))
                        with self.subTest(rows=rows, paras=paras, size=size, inline=inline):
                            self.assertLessEqual(r["h"], size[1], "front page scrolls")
                            self.assertLessEqual(r["w"], size[0])
                            if inline:
                                e = manifest["channels"][0]
                                lead = site._lead_inline_px(size[0], e, cards["lead"], *plan.inline)
                                est = site._front_px(size[0], True, lead, plan.others, "", plan.compact, cards)
                                self.assertGreaterEqual(est, need - 1, "estimate under Chrome")
                                self.assertLessEqual(est - need, 30, "estimate far over Chrome")
        self.assertGreater(seen["inline"], 8)
        self.assertGreater(seen["other"], 2)           # and the sweep does include leads that do not fit

    def test_the_lead_looks_like_the_lead_block_and_is_not_a_link(self):
        with tempfile.TemporaryDirectory() as t:
            out, _ = site_of(inline_ents(3), t, LEAD)
            srv = browser.SiteServer(out)
            self.addCleanup(srv.close)
            c = browser.Chrome(_chrome(), SIZES[0])
            self.addCleanup(c.close)
            c.goto(srv.url("index.html"))
            got = json.loads(c.eval("""JSON.stringify((() => { const e = document.querySelector('.lead');
              const s = getComputedStyle(e); return {tag: e.tagName, border: s.borderTopWidth, link: !!e.querySelector('a'),
              text: [...e.querySelectorAll('.lead-text')].map(p => parseFloat(getComputedStyle(p).fontSize))}; })())"""))
        self.assertEqual((got["tag"], got["border"], got["link"]), ("DIV", "3px", False))
        self.assertTrue(got["text"] and all(x >= 16 for x in got["text"]))


@unittest.skipUnless(_chrome(), "no Chrome to render with")
class TestBriefPageFits(unittest.TestCase):
    def test_the_brief_page_with_an_unlinked_forecast_fits_both_sizes(self):
        for n in (1, 2, 4):
            ents = [("wx", "ok", wx())] + [(f"f{i}", "ok", fit.fyi_card(i)) for i in range(1, n)]
            with tempfile.TemporaryDirectory() as t:
                out, files = site_of(ents, t)
                srv = browser.SiteServer(out)
                self.addCleanup(srv.close)
                for size in SIZES:
                    c = browser.Chrome(_chrome(), size)
                    self.addCleanup(c.close)
                    c.goto(srv.url("brief.html"))
                    r = json.loads(c.eval(fit.READ_JS))
                    with self.subTest(items=n, size=size):
                        self.assertLessEqual(r["h"], size[1])
                        self.assertEqual(r["small"], [])


    def test_a_stamped_item_is_estimated_high_and_shows_its_text_uncut(self):
        ents = [("wx", "ok", wx())]
        for i in range(3):
            c = short(fact=f"Garden pump {i} is offline", title=f"Garden pump {i} is offline")
            c["channel"] = f"p{i}"
            ents.append((f"p{i}", "ok", c))
        with tempfile.TemporaryDirectory() as t:
            out, files = site_of(ents, t)
            self.assertNotIn("p1-1.html", files)
            _, cards = site._load(Path(t) / "ed" / fit.DAY)
            srv = browser.SiteServer(out)
            self.addCleanup(srv.close)
            for size in SIZES:
                c = browser.Chrome(_chrome(), size)
                self.addCleanup(c.close)
                c.goto(srv.url("brief.html"))
                got = json.loads(c.eval("""JSON.stringify({h: document.documentElement.scrollHeight,
                  items: [...document.querySelectorAll('.brief-item.tone-warn')].map(e => e.getBoundingClientRect().height),
                  cut: [...document.querySelectorAll('.brief-body > *')].filter(e => e.scrollWidth > e.clientWidth
                        || e.scrollHeight > e.clientHeight + 1).map(e => e.textContent),
                  stamp: getComputedStyle(document.querySelector('.tone-warn .brief-name'), '::before').content})"""))
                with self.subTest(size=size):
                    self.assertLessEqual(got["h"], size[1])
                    self.assertEqual(got["cut"], [])
                    self.assertEqual(got["stamp"], '"!"')
                    for h in got["items"]:
                        est = site._brief_item_px(cards["p0"].tile, size[0], False)
                        self.assertGreaterEqual(est, h - 0.2)
                        self.assertLessEqual(est - h, 6)


def mk_quotes_page(n, before=0, after=0, chips=True):
    q = fit.quotes(n)
    if not chips:
        for i in q["items"]:
            i["changes"] = []
    blocks = ([fit.text(before)] if before else []) + [q] + ([fit.text(after, 2)] if after else [])
    return fit.card("mk", ("Markets", blocks))


ROWS_JS = """JSON.stringify({h: document.documentElement.scrollHeight,
  rows: [...document.querySelectorAll('.q')].map(e => e.getBoundingClientRect().height),
  panel: document.querySelector('.b-quotes').getBoundingClientRect().height,
  spark: [...document.querySelectorAll('.q-spark')].map(e => e.getBoundingClientRect().height),
  after: [...document.querySelectorAll('.b-quotes ~ *')].map(e => e.getBoundingClientRect().height),
  gap: (() => { const n = document.querySelector('nav').getBoundingClientRect().top;
                return n - document.querySelector('.b-quotes').getBoundingClientRect().bottom; })(),
  spare: (() => { const n = document.querySelector('nav').getBoundingClientRect().top, b = document.querySelector('.blocks');
                return n - b.lastElementChild.getBoundingClientRect().bottom - parseFloat(getComputedStyle(b.lastElementChild).marginBottom); })()})"""
FLAT = ("document.head.appendChild(Object.assign(document.createElement('style'),"
        "{textContent: '.blocks:has(.q-compact){display:block!important}.q{flex:none!important}'}))")


@unittest.skipUnless(_chrome(), "no Chrome to render with")
class TestQuotesFillThePage(unittest.TestCase):
    def measure(self, c, srv, flat=False):
        c.goto(srv.url("mk-1.html"))
        if flat:
            c.eval(FLAT)
        return json.loads(c.eval(ROWS_JS))

    def site(self, card):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        out, files = fit.render([("mk", "ok", card)], t.name, answers=False)
        srv = browser.SiteServer(out)
        self.addCleanup(srv.close)
        return srv, files

    def chrome(self, size):
        c = browser.Chrome(_chrome(), size)
        self.addCleanup(c.close)
        return c

    def test_rows_grow_into_spare_height_up_to_about_twice(self):
        for n in (4, 5, 8):
            for chips in (True, False):
                srv, files = self.site(mk_quotes_page(n, chips=chips))
                if n == 8:
                    continue                         # a page of eight rows has no spare height
                for size in SIZES:
                    c = self.chrome(size)
                    now, nat = self.measure(c, srv), self.measure(c, srv, flat=True)
                    with self.subTest(rows=n, chips=chips, size=size):
                        self.assertLessEqual(now["h"], size[1], "page scrolls")
                        for a, b in zip(now["rows"], nat["rows"]):
                            self.assertGreaterEqual(a, b - 0.5)
                            self.assertLessEqual(a, 2 * b)
                        self.assertGreater(sum(now["rows"]), 1.15 * sum(nat["rows"]), "rows did not grow")
                        self.assertGreater(max(now["spark"]), max(nat["spark"]) + 4, "sparkline did not grow")

    def test_the_cap_binds_when_there_is_a_lot_of_room(self):
        srv, _ = self.site(mk_quotes_page(4))
        for size in SIZES:
            c = self.chrome(size)
            now, nat = self.measure(c, srv), self.measure(c, srv, flat=True)
            with self.subTest(size=size):
                ratio = max(a / b for a, b in zip(now["rows"], nat["rows"]))
                self.assertGreater(ratio, 1.45)
                self.assertLessEqual(ratio, 2)
                self.assertGreater(now["gap"], 20, "no spare height was left over")

    def test_five_rows_are_allowed_as_much_each_as_four(self):
        """The cap counts the rows there are: a panel of five once stopped at the height of four."""
        for size in SIZES:
            c = self.chrome(size)
            with self.subTest(size=size):
                four, five = (self.measure(c, self.site(mk_quotes_page(n))[0]) for n in (4, 5))
                self.assertGreater(sum(five["rows"]), sum(four["rows"]) + 20)

    def test_text_and_links_keep_their_height_and_nothing_moves_the_page_taller(self):
        card = mk_quotes_page(5, before=0, after=200)
        card["screens"][0]["blocks"].append(fit.link("Example Daily Review", 1))
        srv, _ = self.site(card)
        for size in SIZES:
            c = self.chrome(size)
            now, nat = self.measure(c, srv), self.measure(c, srv, flat=True)
            with self.subTest(size=size):
                self.assertEqual([round(x, 1) for x in now["after"]], [round(x, 1) for x in nat["after"]])
                self.assertLessEqual(now["h"], size[1])

    def test_a_full_page_is_unchanged(self):
        """A panel that already fills the page, or overflows it, is as it was: no row grows."""
        for card in (mk_quotes_page(8), fit.card("mk", ("Markets", [fit.text(180), fit.quotes(5), fit.text(120, 2)]))):
            srv, _ = self.site(card)
            for size in SIZES:
                c = self.chrome(size)
                now, nat = self.measure(c, srv), self.measure(c, srv, flat=True)
                with self.subTest(rows=len(now["rows"]), size=size):
                    self.assertLessEqual(now["h"], max(nat["h"], size[1]))
                    self.assertLessEqual(sum(now["rows"]) - sum(nat["rows"]), max(0, nat["spare"]) + 1,
                                         "rows grew by more than the page had to give")

    def test_changes_that_fit_one_line_stay_on_one_line_and_rows_are_equally_tall(self):
        card = mk_quotes_page(5)
        for k, (day, month) in enumerate((("+0.8%", "+1.7%"), ("0.00 pt", "+0.10 pt"), ("-2.0%", "-23.2%"),
                                          ("+1.2%", "-9.7%"), ("+0.8%", "+1.9%"))):
            card["screens"][0]["blocks"][0]["items"][k]["changes"] = [
                {"label": "day", "text": day, "dir": "flat" if day.startswith("0") else "up"},
                {"label": "month", "text": month, "dir": "up"}]
        srv, _ = self.site(card)
        for size in SIZES:
            c = self.chrome(size)
            c.goto(srv.url("mk-1.html"))
            got = json.loads(c.eval("""JSON.stringify({
              chg: [...document.querySelectorAll('.q-changes')].map(e => e.getBoundingClientRect().height),
              rows: [...document.querySelectorAll('.q')].map(e => e.getBoundingClientRect().height)})"""))
            with self.subTest(size=size):
                self.assertLess(max(got["chg"]), 25, "a changes line wrapped")
                self.assertLessEqual(max(got["rows"]) - min(got["rows"]), 1.5)

    def test_a_grown_row_centres_its_two_text_lines_as_one_group(self):
        srv, _ = self.site(mk_quotes_page(4))
        c = self.chrome(SIZES[0])
        c.goto(srv.url("mk-1.html"))
        got = json.loads(c.eval("""JSON.stringify((() => { const q = document.querySelector('.q').getBoundingClientRect(),
          n = document.querySelector('.q-name').getBoundingClientRect(), g = document.querySelector('.q-changes').getBoundingClientRect();
          return {above: n.top - q.top, below: q.bottom - g.bottom, hole: g.top - n.bottom}; })())"""))
        self.assertLess(abs(got["above"] - got["below"]), 6)
        self.assertLess(got["hole"], 12)

    def test_text_that_is_clipped_has_room_for_its_descenders(self):
        """The brief fact and a compact quote's name are clipped (ellipsis); a line under 1.25
        cut the tails of g and y."""
        srv, _ = self.site(mk_quotes_page(4))
        for size in SIZES:
            c = self.chrome(size)
            c.goto(srv.url("mk-1.html"))
            lh = json.loads(c.eval("""JSON.stringify(['.q-name'].map(s => { const e = getComputedStyle(document.querySelector(s));
              return parseFloat(e.lineHeight) / parseFloat(e.fontSize); }))"""))
            self.assertGreaterEqual(lh[0], 1.28)
        css = (Path(channels.DEFAULT_THEME) / "theme.css").read_text()
        self.assertRegex(css, r"\.brief-body \.brief-fact \{[^}]*line-height: 1\.3")

    def test_the_sparkline_stroke_is_not_distorted_when_the_row_grows(self):
        srv, _ = self.site(mk_quotes_page(4))
        for size in SIZES:
            c = self.chrome(size)
            c.goto(srv.url("mk-1.html"))
            got = json.loads(c.eval("""JSON.stringify((() => { const svg = document.querySelector('.q-spark');
              const l = getComputedStyle(svg.querySelector('.spark-line')), r = svg.getBoundingClientRect();
              return {ve: l.vectorEffect, sw: l.strokeWidth, w: r.width, h: r.height, par: svg.getAttribute('preserveAspectRatio'),
                      pip: svg.querySelectorAll('.spark-pip').length, circle: svg.querySelectorAll('circle').length}; })())"""))
            with self.subTest(size=size):
                self.assertEqual((got["ve"], got["par"], got["pip"], got["circle"]), ("non-scaling-stroke", "none", 1, 0))
                self.assertAlmostEqual(float(got["sw"].rstrip("px")), 2.4, places=1)
                self.assertGreater(got["h"], 44)

    def test_a_page_with_a_panel_and_text_still_fits(self):
        ents = [("mk", "ok", fit.card("mk", ("Markets", [fit.text(40), fit.quotes(4)]))),
                ("mk2", "ok", fit.card("mk2", ("Markets", [fit.text(300), fit.quotes(6), fit.text(120, 2)])))]
        with tempfile.TemporaryDirectory() as t:
            out, files = fit.render(ents, t)
            srv = browser.SiteServer(out)
            self.addCleanup(srv.close)
            for size in SIZES:
                c = self.chrome(size)
                for page in sorted(out.glob("mk*-*.html")):
                    c.goto(srv.url(page.name))
                    r = json.loads(c.eval(fit.READ_JS))
                    with self.subTest(page=page.name, size=size):
                        self.assertLessEqual(r["h"], size[1])
                        self.assertEqual(r["small"], [])


if __name__ == "__main__":
    unittest.main()

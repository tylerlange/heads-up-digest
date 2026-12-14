"""D77: per-story reactions. A screen may carry `react`, a story key; the build mints a
"More like this" / "Not for me" pair under ask id `react:<key>` and the page draws one
compact row at the end of the screen (the last page of it, when D74 split it).

Unit tests pin the card schema, the minting, the markup and where the row is drawn.
The browser tests (headless Chrome, tests/browser.py; skipped without Chrome) pin what
the reader sees: a tap records in place against the real answer service, and every
page of the D74 sweep, with a reaction row on every story screen, still fits at both
phone sizes."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest.edition import answers, card as cardmod, channels, site

try:                                    # discover -s tests, or unittest tests.test_...
    import browser
    import test_edition_fit as fit
    from test_edition import _chrome, _no_script, check, good, one
    from test_edition_answers import BASE, DAY, AnswersCase, FakeRun, ask
except ImportError:
    from tests import browser
    from tests import test_edition_fit as fit
    from tests.test_edition import _chrome, _no_script, check, good, one
    from tests.test_edition_answers import BASE, DAY, AnswersCase, FakeRun, ask

TEXT = {"type": "text", "text": "A short story about a lighthouse."}


def story(*screens, cid="a"):
    """A card whose screens are (title, react id or None, blocks)."""
    d = good(cid)
    d["screens"] = [{"title": t, "blocks": list(b), **({"react": {"id": r}} if r is not None else {})}
                    for t, r, b in screens]
    return d


class TestSchema(unittest.TestCase):
    def test_accepts_react_and_round_trips(self):
        c = check(story(("One", "story-1", [TEXT]), ("Two", None, [TEXT])))
        self.assertEqual([s.react for s in c.screens], ["story-1", None])
        stored = json.loads(cardmod.to_json(c))
        self.assertEqual(stored["screens"][0]["react"], {"id": "story-1"})
        self.assertNotIn("react", stored["screens"][1])      # stored only when set
        self.assertEqual(check(stored), c)

    def test_id_boundaries(self):
        for ok in ("a", "0", "a" * 48, "a.b_c-d", "9z"):
            with self.subTest(ok):
                check(story(("One", ok, [TEXT])))

    def test_rejections(self):
        two = [("One", "same", [TEXT]), ("Two", "same", [TEXT])]
        bad = {
            "empty id": story(("One", "", [TEXT])),
            "upper case": story(("One", "Story", [TEXT])),
            "leading dash": story(("One", "-a", [TEXT])),
            "leading dot": story(("One", ".a", [TEXT])),
            "49 characters": story(("One", "a" * 49, [TEXT])),
            "space": story(("One", "a b", [TEXT])),
            "colon": story(("One", "a:b", [TEXT])),
            "newline": story(("One", "ab\n", [TEXT])),
            "not a string": story(("One", 5, [TEXT])),
            "duplicate id": story(*two),
            "react with an ask": story(("One", "s1", [TEXT, ask("q")])),
            "an ask id that is a react id": story(("One", "s1", [TEXT]),
                                                  ("Two", None, [ask("react:s1")])),
        }
        for name, obj in bad.items():
            with self.subTest(name):
                with self.assertRaises(cardmod.CardError):
                    check(obj)
        for name, react in {"extra key": {"id": "s1", "tone": "good"}, "no id": {},
                            "a string": "s1", "null": None, "a list": ["s1"]}.items():
            with self.subTest(name):
                obj = story(("One", None, [TEXT]))
                obj["screens"][0]["react"] = react
                with self.assertRaises(cardmod.CardError):
                    check(obj)

    def test_an_ask_on_another_screen_is_fine(self):
        check(story(("One", "s1", [TEXT]), ("Two", None, [ask("q")])))

    def test_react_does_not_count_as_text_or_words(self):
        with_key = check(story(("One", "a-long-story-key", [TEXT])))
        without = check(story(("One", None, [TEXT])))
        self.assertEqual(site._words(with_key.screens), site._words(without.screens))


class TestModelWriter(unittest.TestCase):
    def test_a_model_reply_with_react_is_refused(self):
        from curated_digest.edition import model_writer
        for react in ({"id": "s1"}, None, "s1"):
            d = {"tile": {"fact": "x"},
                 "screens": [{"title": "T", "blocks": [TEXT], "react": react}]}
            with self.assertRaises(cardmod.CardError) as cm:
                model_writer.check_reply(json.dumps(d), {}, channel_id="a", max_screens=3,
                                         label="a", limits={})
            self.assertIn("react is not allowed", str(cm.exception))


def long_text(n=1900):
    return {"type": "text", "text": fit.prose(n)}


class ReactCase(AnswersCase):
    def setup_react(self, **extra):
        self.setup_edition(story(("Short", "short-1", [TEXT]), ("Plain", None, [TEXT]),
                                 ("Long", "long-1", [long_text()]), cid="a"),
                           limits={"max_chars_per_screen": 4000}, **extra)

    def react_forms(self, name):
        return re.findall(
            rf'<form method="post" action="{BASE}/([0-9a-f]{{32}})/(more|less)" class="ask-form">'
            r'<button class="ask-answer react-answer react-(?:more|less)" type="submit">([^<]+)</button></form>',
            self.page(name))

    def long_pages(self):
        return sorted(p.name for p in (self.state / "edition/site").glob("a-*.html"))


class TestMint(ReactCase):
    def test_build_mints_a_pair_per_react_key(self):
        self.setup_react()
        self.assertEqual(self.build()[0], 0)
        rows = self.db().execute(
            "SELECT * FROM answer_tokens ORDER BY ask_id").fetchall()
        self.assertEqual([(r["date"], r["channel"], r["ask_id"]) for r in rows],
                         [(DAY, "a", "react:long-1"), (DAY, "a", "react:short-1")])
        for r in rows:
            self.assertEqual(json.loads(r["answers"]),
                             [{"id": "more", "label": "More like this", "tone": None},
                              {"id": "less", "label": "Not for me", "tone": None}])
            self.assertEqual(len(r["token"]), 32)

    def test_tokens_are_stable_across_a_rerender_and_a_rebuild(self):
        self.setup_react()
        self.build()
        first = self.react_forms("a-1.html")
        self.assertEqual(len(first), 2)
        self.assertEqual(self.run_cli("render")[0], 0)
        self.assertEqual(self.react_forms("a-1.html"), first)
        self.build()
        self.assertEqual(self.react_forms("a-1.html"), first)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0], 2)

    def test_nothing_is_minted_or_drawn_without_answers_url(self):
        self.setup_edition(story(("Short", "short-1", [TEXT])), url=None)
        self.build()
        page = self.page()
        self.assertNotIn("b-react", page)
        self.assertNotIn("<form", page)
        self.assertNotIn("More like this", page)
        self.assertFalse((self.state / "edition/answers.db").exists())

    def test_the_handler_gets_the_react_ask_id(self):
        self.setup_edition(story(("Short", "short-1", [TEXT])))
        self.build()
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)
        tok, ans, _ = self.react_forms("a-1.html")[1]       # "less"
        self.assertEqual(ans, "less")
        self.assertEqual(self.req(srv, "POST", self.url(tok, "less"))[0], 200)
        self.assertEqual([c[0] for c in run.calls],
                         [["/bin/handler", "edition:a", "less", "react:short-1"]])
        rc, out, _ = self.run_cli("answers", "list", "--json")
        rows = json.loads(out)
        self.assertEqual([(r["channel"], r["ask_id"], r["answer"]) for r in rows],
                         [("a", "react:short-1", "less")])

    def test_a_second_tap_is_one_answer_and_the_rebuilt_page_shows_it(self):
        self.setup_edition(story(("Short", "short-1", [TEXT])))
        self.build()
        srv = self.serve(argv=None)
        (t1, _, _), (t2, _, _) = self.react_forms("a-1.html")
        self.req(srv, "POST", self.url(t1, "more"))
        self.build()
        page = self.page()
        self.assertNotIn("<form", page)
        self.assertIn("✓ More like this", page)
        self.assertRegex(page, r'ask-answer-off">Not for me</span>')
        self.assertNotIn("ask-slot", page)


class TestRender(ReactCase):
    def test_the_row_is_on_the_react_screens_only(self):
        self.setup_react()
        self.build()
        pages = self.long_pages()
        self.assertGreater(len(pages), 3)             # the long screen split
        with_row = [n for n in pages if "b-react" in self.page(n)]
        self.assertEqual(len(with_row), 2)
        self.assertEqual(with_row[0], "a-1.html")
        short = self.page("a-1.html")
        self.assertEqual(len(re.findall(r"<form ", short)), 2)
        self.assertIn('<section class="b-react">', short)
        self.assertEqual([lab for _, _, lab in self.react_forms("a-1.html")],
                         ["More like this", "Not for me"])
        self.assertNotIn("Recommended", short)
        self.assertNotIn("More like this?", short)    # the stored question is never drawn

    def test_a_split_screen_has_the_row_on_its_last_page_only(self):
        self.setup_react()
        self.build()
        pages = self.long_pages()
        long_pages = [n for n in self.long_pages()
                      if '<h1 class="screen-title">Long</h1>' in self.page(n)]
        self.assertGreaterEqual(len(long_pages), 2)
        rows = ["b-react" in self.page(n) for n in long_pages]
        self.assertEqual(rows, [False] * (len(long_pages) - 1) + [True])
        last = self.page(long_pages[-1])
        main = last[last.index("<main"):last.index("</main>")]
        self.assertTrue(main.rstrip().endswith("</section>"))        # the last thing in the content
        self.assertLess(last.index("b-react"), last.index("<nav"))   # above the pager

    def test_no_row_on_front_end_or_in_brief(self):
        self.setup_edition(story(("Short", "short-1", [TEXT])))
        c = story(("Quiet", "q-1", [TEXT]), cid="b")
        c["tile"]["fyi"] = True
        self.edition(["a", "b"], answers_url=BASE, end={"feedback": True})
        self.file_channel("a", story(("Short", "short-1", [TEXT])))
        self.file_channel("b", c)
        self.assertEqual(self.build()[0], 0)
        for name in ("index.html", "brief.html", "end.html"):
            with self.subTest(name):
                self.assertTrue((self.state / "edition/site" / name).exists())
                self.assertNotIn("b-react", self.page(name))
                self.assertNotIn("react-answer", self.page(name))
        self.assertIn("b-react", self.page("a-1.html"))

    def test_markup_has_no_script_and_no_handlers(self):
        self.setup_react()
        self.build()
        for name in self.long_pages():
            page = self.page(name)
            self.assertNotIn("<script", _no_script(page), name)
            self.assertNotRegex(page, r"(?i)\son[a-z]+=")
            self.assertRegex(page, r"script-src 'self'")
        self.assertIn("react-answer", self.page("a-1.html"))

    def test_a_stale_or_unopened_reaction_draws_nothing(self):
        d = answers.react_ask("s1")
        self.assertEqual(site._react("s1", BASE, None), "")
        self.assertEqual(site._react("s1", None, ("open", "a" * 32)), "")
        self.assertEqual(site._react("s1", BASE, ("open", "not-a-token")), "")
        self.assertEqual(d.id, "react:s1")


class TestFit(unittest.TestCase):
    def test_a_page_that_fit_and_gains_the_row_is_split(self):
        # Find the text length at which the screen is one page without the row and two with it.
        flip = None
        for n in range(300, 1500, 7):
            blocks = [fit.text(n)]
            base = cardmod.Screen("T", tuple(cardmod.Text(b["text"]) for b in blocks))
            withrow = base.__class__("T", base.blocks, "s1")
            a = site.paginate("Chan", base, answers=True)
            b = site.paginate("Chan", withrow, answers=True)
            if len(a) == 1 and len(b) > 1:
                flip = (a, b)
                break
        self.assertIsNotNone(flip, "no length where the row forces a split")
        a, b = flip
        self.assertEqual([p.react for p in b], [None] * (len(b) - 1) + ["s1"])
        self.assertTrue(all(p.react is None for p in a))
        self.assertTrue(all(isinstance(x, cardmod.Text) for p in b for x in p.blocks))

    def test_a_react_screen_with_no_blocks_is_one_page_with_the_row(self):
        for s in (cardmod.Screen("T", (), "s1"),
                  cardmod.Screen("T", (cardmod.Heading("T"),), "s1")):    # heading promoted to h1
            pages = site.paginate("Chan", s, answers=True)
            self.assertEqual([p.react for p in pages], ["s1"])
            self.assertEqual([p.closing for p in pages], [True])

    def test_a_screen_of_three_or_more_pages_has_the_row_on_the_last_only(self):
        s = cardmod.Screen("T", tuple(cardmod.Text(fit.prose(900, i)) for i in range(6)), "s1")
        pages = site.paginate("Chan", s, answers=True)
        self.assertGreaterEqual(len(pages), 3)
        self.assertEqual([p.react for p in pages], [None] * (len(pages) - 1) + ["s1"])

    def test_the_row_cost_is_one_constant_the_instance_reads(self):
        self.assertEqual(site.REACT_ROW_PX, 82)
        self.assertEqual(site.REACT_ROW_PX, site.REACT_ABOVE_PX + site.REACT_BUTTON_PX
                         + site.REACT_BELOW_PX[False])

    def test_no_answers_url_no_row_no_split(self):
        s = cardmod.Screen("T", (cardmod.Text(fit.prose(700)),), "s1")
        pages = site.paginate("Chan", s, answers=False)
        self.assertEqual([p.react for p in pages], [None] * len(pages))

    def test_the_row_travels_with_the_closing_button(self):
        s = cardmod.Screen("T", (cardmod.Text(fit.prose(1400)),
                                 cardmod.Link("Read", "https://example.org/x")), "s1")
        pages = site.paginate("Chan", s, answers=True)
        self.assertGreater(len(pages), 1)
        self.assertEqual(pages[-1].react, "s1")
        self.assertIsInstance(pages[-1].blocks[-1], cardmod.Link)
        self.assertTrue(pages[-1].closing)


def reacting(entries):
    """The fit sweep's editions with a reaction on every screen that has no ask."""
    out = []
    for cid, status, c in entries:
        c = json.loads(json.dumps(c))
        for i, s in enumerate(c["screens"]):
            if not any(b.get("type") == "ask" for b in s["blocks"]):
                s["react"] = {"id": f"story-{i + 1}"}
        out.append((cid, status, c))
    return out


@unittest.skipUnless(_chrome(), "no Chrome to render with")
class TestInBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.sweeps = {}
        for name, entries in zip("ABC", fit.fixtures()):
            root = Path(cls.tmp.name) / name
            root.mkdir()
            entries = reacting(entries)
            cls.sweeps[name] = (entries,) + fit.render(entries, root, feedback=name != "C")
        cls.chrome = _chrome()

    def test_every_page_of_the_sweep_fits_with_the_row(self):
        rows = seen = 0
        for name, (entries, out, files) in self.sweeps.items():
            srv = browser.SiteServer(out)
            self.addCleanup(srv.close)
            for size in fit.SIZES:
                c = browser.Chrome(self.chrome, size)
                self.addCleanup(c.close)
                for page in sorted(out.glob("*.html")):
                    c.goto(srv.url(page.name))
                    r = json.loads(c.eval(fit.READ_JS))
                    row = c.eval("""(() => { const r = document.querySelector('.b-react');
                      if (!r) return null; const b = r.querySelector('.ask-answers').getBoundingClientRect();
                      const prev = r.previousElementSibling;
                      const above = prev ? r.getBoundingClientRect().top - prev.getBoundingClientRect().bottom : null;
                      const t = [...r.querySelectorAll('.ask-answer')].map(
                        e => e.getBoundingClientRect());
                      const n = document.querySelector('nav').getBoundingClientRect();
                      return JSON.stringify({h: b.height, left: b.left, right: b.right,
                        bottom: b.bottom, nav: n.top, above: above, t: t.map(x => [x.height, x.left, x.right]),
                        w: innerWidth}); })()""")
                    seen += 1
                    with self.subTest(sweep=name, page=page.name, size=size):
                        self.assertLessEqual(r["h"], size[1], "page scrolls")
                        self.assertLessEqual(r["w"], size[0], "page scrolls sideways")
                        self.assertEqual(r["small"], [], "tap target under 56px")
                        if row:
                            rows += 1
                            m = json.loads(row)
                            self.assertAlmostEqual(m["h"], site.REACT_BUTTON_PX, delta=0.5)
                            self.assertGreaterEqual(m["nav"] - m["bottom"], 24 - 0.5,
                                                    "row under 24px from the pager")   # D78: the mis-tap guard
                            if m["above"] is not None:
                                self.assertGreaterEqual(m["above"], 12 - 0.5)
                            for h, left, right in m["t"]:
                                self.assertGreaterEqual(h, 56)
                                self.assertGreaterEqual(left, 16)
                                self.assertLessEqual(right, m["w"] - 16)
        self.assertGreater(seen, 100)
        self.assertGreater(rows, 20)
        for name, (entries, out, files) in self.sweeps.items():   # one row per reacting screen
            n = sum(1 for _, status, c in entries for s in c["screens"]
                    if "react" in s and status != "stale")   # a stale card's asks are never open
            got = sum(files[k].count('<section class="b-react">') for k in files
                      if k.endswith(".html"))
            self.assertEqual(got, n, name)

    def test_the_estimate_is_never_below_chrome_with_the_row(self):
        for name, (entries, out, files) in self.sweeps.items():
            pages = []
            for entry in entries:
                n = 0
                for s in fit.screens_of(entry):
                    for pg in site.paginate(entry[0].title(), s, answers=True,
                                            stale=entry[1] == "stale"):
                        n += 1
                        if pg.react:
                            pages.append((f"{entry[0]}-{n}.html", pg, entry[1] == "stale"))
            self.assertTrue(pages, name)
            srv = browser.SiteServer(out)
            self.addCleanup(srv.close)
            for size in fit.SIZES:
                c = browser.Chrome(self.chrome, size)
                self.addCleanup(c.close)
                for fname, pg, stale in pages:
                    c.goto(srv.url(fname))
                    need = c.eval(fit.NEED_JS)
                    blocks = tuple(pg.blocks) + (site._ReactRow(pg.react),)
                    est = site._page_px(pg.h1, blocks, pg.closing, size[0], answers=True,
                                        stale=stale, tight=pg.tight, cont=pg.cont)
                    with self.subTest(page=fname, size=size):
                        self.assertGreaterEqual(est, need - 1, "estimate under Chrome")
                        self.assertLessEqual(est - need, 60, "estimate far over Chrome")


@unittest.skipUnless(_chrome(), "no Chrome to render with")
class TestTapInPlace(ReactCase):
    """The real answer service behind one origin, as D71's tests have it."""

    def open_page(self, size, name="a-1.html"):
        self.setup_react()
        self.assertEqual(self.build()[0], 0)
        svc = self.serve(argv=None)
        front = browser.SiteServer(self.state / "edition/site", svc.server_address[1])
        self.addCleanup(front.close)
        c = browser.Chrome(_chrome(), size)
        self.addCleanup(c.close)
        c.goto(front.url(name))
        return c, front

    def tap_in_place(self, size):
        c, front = self.open_page(size)
        # D78: on a short story the row follows the last block, 12px under it
        gap = c.eval("(() => { const r = document.querySelector('.b-react');"
                     " return r.getBoundingClientRect().top"
                     " - r.previousElementSibling.getBoundingClientRect().bottom; })()")
        self.assertAlmostEqual(gap, 12, delta=0.5)
        before = json.loads(c.eval(fit.READ_JS))
        self.assertLessEqual(before["h"], size[1])
        c.eval("window.__stay = 1; window.__path = location.pathname")
        c.eval("document.querySelector('.react-answer').click()")
        chosen = ("document.querySelector('.react-answer.ask-answer-chosen') "
                  "&& document.querySelector('.react-answer.ask-answer-chosen').textContent")
        self.assertTrue(c.wait_for(lambda: c.eval(chosen)), "no chosen state")
        self.assertEqual(c.eval(chosen), "✓ More like this")
        self.assertEqual(c.eval("window.__stay"), 1, "the page navigated")
        self.assertEqual(c.eval("location.pathname"), c.eval("window.__path"))
        self.assertEqual(c.eval("document.querySelectorAll('.b-react .ask-slot').length"), 0)
        self.assertEqual(c.eval("document.querySelectorAll('.b-react form').length"), 0)
        self.assertEqual(c.eval(
            "document.querySelector('.react-answer.ask-answer-off').textContent"),
            "Not for me")
        if size[0] < 400:    # the chosen label keeps 8px inside its pill on each side
            gap = json.loads(c.eval("""(() => { const e = document.querySelector('.react-answer.ask-answer-chosen');
              const r = document.createRange(); r.selectNodeContents(e);
              const t = r.getBoundingClientRect(), b = e.getBoundingClientRect();
              return JSON.stringify([t.left - b.left, b.right - t.right]); })()"""))
            self.assertGreaterEqual(min(gap), 8 - 0.5, gap)
        after = json.loads(c.eval(fit.READ_JS))
        self.assertEqual(after["h"], before["h"])
        self.assertLessEqual(after["h"], size[1])
        self.assertEqual(after["small"], [])
        rc, out, _ = self.run_cli("answers", "list", "--json")
        self.assertEqual([(r["ask_id"], r["answer"]) for r in json.loads(out)][-1],
                         ("react:short-1", "more"))

    def test_a_tap_records_in_place_at_412(self):
        self.tap_in_place(fit.SIZES[0])

    def test_a_tap_records_in_place_at_360(self):
        self.tap_in_place(fit.SIZES[1])

    def test_a_failed_record_shows_not_recorded_and_stays_open(self):
        c, front = self.open_page((412, 714))
        before = json.loads(c.eval(
            "JSON.stringify([...document.querySelectorAll('.react-answer')].map(e=>{const r=e.getBoundingClientRect();return [r.width,r.height]}))"))
        # Spend the token behind the page's back so the service answers "already"... instead
        # point the form at a token the service does not know: a 404 is not the service's JSON.
        c.eval("document.querySelectorAll('.react-answer')[0].closest('form').action = "
               "document.querySelector('.react-answer').closest('form').action.replace(/[0-9a-f]{32}/, '0'.repeat(32))")
        c.eval("document.querySelectorAll('.react-answer')[0].click()")
        self.assertTrue(c.wait_for(lambda: c.eval(
            "document.querySelector('.react-answer').textContent") == "Not recorded"))
        self.assertEqual(c.eval("document.querySelectorAll('.b-react form').length"), 2)  # still open
        after = json.loads(c.eval(
            "JSON.stringify([...document.querySelectorAll('.react-answer')].map(e=>{const r=e.getBoundingClientRect();return [r.width,r.height]}))"))
        self.assertEqual(before, after)     # the same box
        # the next tap puts the label back and retries (still the unknown token: not recorded again)
        c.eval("document.querySelectorAll('.react-answer')[0].click()")
        self.assertTrue(c.wait_for(lambda: c.eval(
            "document.querySelector('.react-answer').textContent") == "Not recorded"))
        self.assertEqual(c.eval("document.querySelector('.react-answer').getAttribute('data-label')"),
                         "More like this")

    def test_a_failure_on_one_button_then_a_success_on_the_other_leaves_no_stale_label(self):
        """Fail A ("Not recorded"), tap B and succeed: A must close as "Not recorded"'s
        original label, never as the failure text."""
        c, front = self.open_page((412, 714))
        c.eval("window.__fetch = window.fetch; window.fetch = function (u, o) {"
               "  if (o && o.method === 'POST' && !window.__failed) {"
               "    window.__failed = 1; return Promise.reject(new Error('offline')); }"
               "  return window.__fetch.apply(this, arguments); }")
        c.eval("document.querySelectorAll('.react-answer')[0].click()")
        self.assertTrue(c.wait_for(lambda: c.eval(
            "document.querySelector('.react-answer').textContent") == "Not recorded"))
        c.eval("document.querySelectorAll('.react-answer')[1].click()")
        self.assertTrue(c.wait_for(lambda: c.eval(
            "!!document.querySelector('.react-answer.ask-answer-chosen')")))
        texts = c.eval("JSON.stringify([...document.querySelectorAll('.react-answer')]"
                       ".map(e => [e.tagName, e.className.includes('ask-answer-chosen'), e.textContent]))")
        self.assertEqual(json.loads(texts), [["SPAN", False, "More like this"],
                                             ["SPAN", True, "\u2713\u00a0Not for me"]])

    def test_a_reload_restores_the_answer(self):
        c, front = self.open_page((412, 714))
        c.eval("document.querySelectorAll('.react-answer')[1].click()")
        self.assertTrue(c.wait_for(lambda: c.eval("!!document.querySelector('.ask-answer-chosen')")))
        c.goto(front.url("a-1.html"))
        self.assertTrue(c.wait_for(lambda: c.eval(
            "!!document.querySelector('.react-answer.ask-answer-chosen')")))
        self.assertEqual(c.eval("document.querySelector('.react-answer.ask-answer-chosen').textContent"),
                         "✓ Not for me")

    def test_the_answer_service_is_what_records_with_script_off(self):
        # Without script the form posts to the service (D68): same URL, same token.
        self.setup_edition(story(("Short", "short-1", [TEXT])))
        self.build()
        srv = self.serve(argv=None)
        tok, ans, _ = self.react_forms("a-1.html")[0]
        status, _, body = self.req(srv, "POST", self.url(tok, ans))
        self.assertEqual(status, 200)
        self.assertIn("More like this", body)


if __name__ == "__main__":
    unittest.main()

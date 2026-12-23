"""The close page: the last page of an edition lists the asks still loose as one-tap
rows, what the reader's taps set in motion, the channels never opened, and a link to
"Not useful today", which holds the old end-page block unchanged.

The things worth pinning: a row's buttons are the ask's own forms (same token, same
action as on its own page); the title never says "Closed" while the states are unknown;
`recap` and `then` come from deterministic code only; the page fits 412 x 714 and
360 x 740 whatever the content; the page works without script. Browser tests drive the
page's own script against a stand-in for the answer service (file pages, no network)."""
import base64
import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from curated_digest.edition import answers, card, channels, model_writer, site

try:                                    # discover -s tests, or unittest tests.test_...
    import browser
    import test_edition_fit as fit
    from test_edition import _chrome, check, good, one
    from test_edition_answers import BASE, DAY, AnswersCase, FakeRun, LO, login
    from test_edition_views import ViewsCase
except ImportError:
    from tests import browser
    from tests import test_edition_fit as fit
    from tests.test_edition import _chrome, check, good, one
    from tests.test_edition_answers import BASE, DAY, AnswersCase, FakeRun, LO, login
    from tests.test_edition_views import ViewsCase

SIZES = fit.SIZES
EDITION_DAY = fit.DAY


def tok(n) -> str:
    return f"{n:032x}"


def qa(aid, text="Ship the parser change?", labels=("Yes", "No"), recap="Ship the parser change?",
       thens=None, switch=False):
    """An ask block: answers a0, a1, ...; `thens` maps an answer index to a `then`."""
    b = {"type": "ask", "id": aid, "text": text,
         "answers": [{"id": f"a{i}", "label": lb} for i, lb in enumerate(labels)]}
    if recap:
        b["recap"] = recap
    for i, then in (thens or {}).items():
        b["answers"][i]["then"] = then
    if switch:
        b["switch"] = True
    return b


def chan(cid, *blocks, react=None, react_then=None, fyi=False):
    """(channel id, status, card dict): one screen, a line of text, then the blocks."""
    screen = {"title": "Today", "blocks": [fit.text(1)] + list(blocks)}
    if react:
        screen["react"] = {"id": react, **({"then": react_then} if react_then else {})}
    c = {"channel": cid, "generated_at": "2026-01-02T06:00:00Z",
         "tile": {"fact": "Fictional fact", **({"fyi": True} if fyi else {})},
         "screens": [screen]}
    return (cid, "ok", c)


def build_site(entries, *, states=None, views=True, feedback=True, answers_base="/m/a",
               titles=None, extra=None):
    """Render stored entries; `states(cid, ask)` is the token lookup (default: every ask
    open with a token of its own). Returns (files, directory of written files)."""
    root = Path(tempfile.mkdtemp())
    d = fit.write_edition(root / "ed", entries)
    if titles or extra:
        m = json.loads((d / "edition.json").read_text())
        for e in m["channels"]:
            e["title"] = (titles or {}).get(e["id"], e["title"])
            e.update((extra or {}).get(e["id"], {}))
        (d / "edition.json").write_text(json.dumps(m))
    seq = {}

    def default(cid, a):
        key = (cid, a.id)
        seq.setdefault(key, tok(len(seq) + 1))
        return ("open", seq[key])
    lookup = (lambda day, cid, a: (states or default)(cid, a)) if answers_base else None
    files = site.render(d, channels.DEFAULT_THEME, answers_base=answers_base, token_for=lookup,
                        end_feedback=feedback, views=views)
    out = root / "site"
    out.mkdir()
    for n, body in files.items():
        (out / n).write_text(body, "utf-8")
    return files, out


def rows_of(html):
    return re.findall(r'<li class="close-row[^"]*"[^>]*>', html)


class TestFields(unittest.TestCase):
    def test_recap_and_then_round_trip(self):
        then = {"when": "tonight", "text": "Goes in the log."}
        c = check(one(qa("q", thens={0: then}), cid="a"))
        a = c.screens[0].blocks[0]
        self.assertEqual(a.recap, "Ship the parser change?")
        self.assertEqual((a.answers[0].then.when, a.answers[0].then.text), ("tonight", "Goes in the log."))
        self.assertIsNone(a.answers[1].then)
        self.assertEqual(c, card.loads(card.to_json(c), channel_id="a", max_screens=3))

    def test_recap_is_optional_and_a_card_without_it_is_unchanged(self):
        c = check(one(qa("q", recap=None), cid="a"))
        self.assertIsNone(c.screens[0].blocks[0].recap)
        self.assertNotIn("recap", card.to_json(c))

    def test_rejections(self):
        ok = {"when": "today", "text": "x"}
        bad = {
            "recap over sixty": one(qa("q", recap="x" * 61)),
            "empty recap": one({**qa("q"), "recap": ""}),
            "multiline recap": one(qa("q", recap="a\nb")),
            "recap not text": one({**qa("q"), "recap": 5}),
            "then over ninety": one(qa("q", thens={0: {"when": "today", "text": "x" * 91}})),
            "then when unknown": one(qa("q", thens={0: {"when": "next week", "text": "x"}})),
            "then without text": one(qa("q", thens={0: {"when": "today"}})),
            "then extra key": one(qa("q", thens={0: {**ok, "tone": "good"}})),
            "then not an object": one(qa("q", thens={0: "later"})),
            "react then unknown answer": one({**qa("q")}, cid="a"),
        }
        bad["react then unknown answer"]["screens"][0]["react"] = {"id": "r", "then": {"maybe": ok}}
        for name, obj in bad.items():
            with self.subTest(name), self.assertRaises(card.CardError):
                check(obj)
        b = good("a")
        b["screens"][0]["react"] = {"id": "r", "then": {"more": ok, "less": ok}}
        screen = check(b).screens[0]
        self.assertEqual(screen.react, "r")
        self.assertEqual(screen.react_then["more"], ok)

    def test_the_longest_values_are_accepted(self):
        check(one(qa("q", recap="x" * 60, thens={0: {"when": "tomorrow", "text": "y" * 90}}), cid="a"))

    def test_an_external_ask_cannot_carry_them(self):
        raw = {"ask_id": "q", "question": "Q?", "answers": [{"id": "a", "label": "A"}]}
        self.assertIsNone(card.external_ask(raw).recap)
        with self.assertRaises(card.CardError):
            card.external_ask({**raw, "recap": "R"})
        with self.assertRaises(card.CardError):
            card.external_ask({**raw, "answers": [{"id": "a", "label": "A", "then": {"when": "today", "text": "x"}}]})

    def test_the_model_writer_refuses_them(self):
        blocks = ({"type": "text", "text": "x", "recap": "A question?"},
                  {"type": "text", "text": "x", "then": {"when": "today", "text": "y"}},
                  {"type": "list", "items": [{"label": "a", "then": {"when": "today", "text": "y"}}]},
                  qa("q"))
        for obj in blocks:
            reply = {"tile": {"fact": "F"}, "screens": [{"title": "S", "blocks": [obj]}]}
            with self.subTest(obj["type"], keys=sorted(obj)):
                with self.assertRaises(card.CardError) as cm:
                    model_writer.check_reply(json.dumps(reply), {}, channel_id="a", max_screens=3,
                                             label=None, limits={})
                if obj["type"] != "ask":      # an ask is refused whatever it carries
                    self.assertIn("recap and then are not allowed", str(cm.exception))

    def test_read_minutes_ignore_recap_and_then(self):
        plain = check(one(qa("q", recap=None), cid="a"))
        full = check(one(qa("q", thens={0: {"when": "today", "text": "word " * 12}}), cid="a"))
        self.assertEqual(site.read_minutes(plain), site.read_minutes(full))


class TestCloseRows(unittest.TestCase):
    def three(self):
        return [chan("desk", qa("call", labels=("Yes", "No", "Later"), recap="Ship the change?")),
                chan("pick", qa("pick", labels=("A", "B"), recap="Which layout?")),
                chan("news", qa("n", labels=("Yes", "No"), recap=None))]

    def test_a_row_posts_to_the_same_token_as_its_own_page(self):
        files, _ = build_site(self.three())
        end, own = files["end.html"], files["desk-1.html"]
        want = re.findall(r'action="(/m/a/[0-9a-f]{32}/a\d)"', own)
        self.assertEqual(len(want), 3)
        row = re.search(r'<li class="close-row tile-\w+ cb-3" data-state="open"[^>]*>.*?</ul></li>', end, re.S).group(0)
        self.assertEqual(re.findall(r'action="(/m/a/[0-9a-f]{32}/a\d)"', row), want)
        self.assertIn("<b>Desk</b><span>Ship the change?</span>", row)

    def test_an_ask_without_a_recap_is_an_open_link(self):
        files, _ = build_site(self.three())
        m = re.search(r'<li class="close-row [^"]*close-link"[^>]*><a class="close-a" href="([^"]+)">(.*?)</a><ul class="close-labels" hidden>.*?</ul></li>',
                      files["end.html"], re.S)
        self.assertEqual(m.group(1), "news-1.html")
        self.assertIn("Open ›", m.group(2))
        self.assertIn("<b>News</b><span>Today</span>", m.group(2))
        self.assertEqual(files["end.html"].count("<form"), 5)    # the other two rows' buttons only

    def test_four_answers_or_labels_that_do_not_fit_are_links_too(self):
        entries = [chan("a", qa("q", labels=("A", "B", "C", "D"))),
                   chan("b", qa("q", labels=("Remind me later", "Skip it for now"))),
                   chan("c", qa("q", labels=("Yes", "No")))]
        files, _ = build_site(entries)
        self.assertEqual(len(re.findall(r'class="close-row [^"]*close-link', files["end.html"])), 2)
        self.assertEqual(files["end.html"].count("<form"), 2)

    def test_stale_unavailable_and_placeholder_channels_have_no_row(self):
        entries = [chan("a", qa("q")), chan("b", qa("q")), chan("c", qa("q"))]
        entries[1] = ("b", "stale", entries[1][2])
        files, _ = build_site(entries)
        self.assertEqual([r for r in re.findall(r"<b>(\w+)</b><span>", files["end.html"])
                          if r not in ("Not opened",)], ["A", "C"])

    def test_at_most_four_rows_then_and_n_more_to_the_first_left_out(self):
        entries = [chan(f"c{i}", qa("q")) for i in range(1, 8)]
        files, _ = build_site(entries)
        end = files["end.html"]
        self.assertLessEqual(len(re.findall(r'<li class="close-row', end)), 4)
        m = re.search(r'<a class="close-more" href="([^"]+)" data-tokens="([^"]*)">and (\d+) more', end)
        shown = len(re.findall(r'<li class="close-row', end))
        self.assertEqual(int(m.group(3)), 7 - shown)
        self.assertEqual(m.group(1), f"c{shown + 1}-1.html")
        self.assertEqual(len(m.group(2).split()), 7 - shown)

    def test_open_asks_are_kept_over_answered_ones(self):
        entries = [chan(f"c{i}", qa("q")) for i in range(1, 7)]
        done = {"c1", "c2"}
        files, _ = build_site(entries, states=lambda cid, a: ("answered", "Yes") if cid in done
                              else ("open", tok(sum(map(ord, cid + a.id)))))
        end = files["end.html"]
        self.assertEqual(re.findall(r'<li class="close-row[^>]*data-state="(\w+)"', end),
                         ["open"] * 4)
        self.assertNotIn("close-more", end)      # the two left out are answered: nothing is left open
        files, _ = build_site(entries + [chan("c9", qa("q"))], states=lambda cid, a: ("answered", "Yes")
                              if cid in done else ("open", tok(sum(map(ord, cid + a.id)))))
        self.assertIn("and 1 more", files["end.html"])

    def test_an_answered_row_shows_the_chosen_label_and_no_form(self):
        files, _ = build_site([chan("a", qa("q", labels=("Yes", "No", "Later")))],
                              states=lambda cid, a: ("answered", "No"))
        end = files["end.html"]
        self.assertIn('data-state="answered"', end)
        self.assertIn('ask-answer-chosen">✓ No</span>', end)
        self.assertNotIn("<form", end)
        self.assertNotIn("Later", end)

    def test_a_switchable_row_stays_changeable_as_on_its_page(self):
        files, _ = build_site([chan("a", qa("q", labels=("Keep", "Undo"), switch=True))],
                              states=lambda cid, a: ("switchable", tok(9), "a0"))
        end = files["end.html"]
        self.assertIn("b-switch", end)
        self.assertEqual(len(re.findall(r'<form ', end)), 2)
        self.assertIn('aria-pressed="true">✓ Keep', end)
        self.assertIn('aria-pressed="false">Undo', end)
        own = files["a-1.html"]
        self.assertEqual(re.findall(r'action="([^"]+)"', own)[:2],
                         re.findall(r'action="([^"]+)"', end)[:2])

    def test_a_token_that_is_not_a_token_makes_no_row(self):
        files, _ = build_site([chan("a", qa("q"))], states=lambda cid, a: ("open", "short"))
        self.assertEqual(rows_of(files["end.html"]), [])

    def test_card_text_is_escaped(self):
        files, _ = build_site([chan("a", qa("q", recap="<b>x</b> & y"))],
                              titles={"a": "<i>A</i>"})
        end = files["end.html"]
        self.assertIn("&lt;b&gt;x&lt;/b&gt; &amp; y", end)
        self.assertIn("&lt;i&gt;A&lt;/i&gt;", end)
        self.assertNotIn("<i>A", end)


class TestCloseTitleAndNav(unittest.TestCase):
    def test_the_title_is_neutral_while_states_are_unknown(self):
        files, _ = build_site([chan("a", qa("q"))])
        self.assertIn('<h1 class="screen-title close-title">Before you go</h1>', files["end.html"])
        self.assertNotIn("Closed", files["end.html"])
        files, _ = build_site([chan("a", qa("q"))], states=lambda cid, a: ("answered", "Yes"))
        self.assertNotIn("Closed", files["end.html"])    # answered when built is still not known now

    def test_no_asks_the_page_still_reads_well(self):
        files, _ = build_site([chan("a"), chan("b")])
        end = files["end.html"]
        self.assertIn("No questions today.", end)
        self.assertIn("Put it down.", end)
        self.assertNotIn("close-rows", end)
        self.assertIn('href="not-useful.html">Not useful today ›</a>', end)
        self.assertIn('class="nav-last" href="index.html">Home</a>', end)

    def test_nav_is_not_useful_then_home_and_never_next(self):
        files, _ = build_site([chan("a", qa("q"))])
        self.assertRegex(files["end.html"], r'<nav class="nav nav-close nav-split"><a class="nav-side" href="not-useful.html">'
                                            r'Not useful today ›</a><a class="nav-last" href="index.html">Home</a></nav>')
        self.assertNotIn("nav-next", files["end.html"])

    def test_without_answers_it_is_the_plain_end_of_edition(self):
        files, _ = build_site([chan("a", qa("q"))], answers_base=None, feedback=False)
        end = files["end.html"]
        self.assertIn(">End of edition</h1>", end)
        self.assertNotIn("not-useful", end)
        self.assertNotIn("<form", end)
        self.assertNotRegex(end, r"[0-9a-f]{32}")
        self.assertNotIn("not-useful.html", files)
        self.assertIn('<nav class="nav nav-1"><a class="nav-last" href="index.html">Home</a></nav>', end)

    def test_feedback_off_has_no_not_useful_page_or_link(self):
        files, _ = build_site([chan("a", qa("q"))], feedback=False)
        self.assertNotIn("not-useful.html", files)
        self.assertNotIn("Not useful", files["end.html"])
        self.assertNotIn("data-unopened", files["end.html"])

    def test_the_band_names_the_page_and_carries_the_date(self):
        files, _ = build_site([chan("a", qa("q"))])
        self.assertIn('<p class="screen-channel">Close</p>', files["end.html"])
        self.assertIn('<p class="screen-page"><time datetime="2026-01-02">Fri 2 Jan</time></p>', files["end.html"])
        self.assertIn('class="page-screen page-close accent-grey"', files["end.html"])


class TestQuietAndTitles(unittest.TestCase):
    def test_a_quiet_line_waits_hidden_for_the_script_and_the_theme_never_cuts_a_name(self):
        files, _ = build_site([chan("a", qa("q"))])
        self.assertIn('<p class="close-quiet" hidden>Put it down.</p>', files["end.html"])    # no row can change
        sw, _ = build_site([chan("a", qa("q", labels=("Keep", "Undo"), switch=True))])
        self.assertIn('<span class="close-quiet-sub" hidden> Rows with two buttons can still be changed '
                      'until tonight.</span>', sw["end.html"])
        css = files["theme.css"]
        rule = re.search(r"\.close-lab b \{([^}]*)\}", css).group(1)
        self.assertNotIn("ellipsis", rule)
        self.assertNotIn("nowrap", rule)

    def test_the_not_useful_page_has_a_normal_title_and_a_readable_date(self):
        files, _ = build_site([chan("a", qa("q"))])
        page = files["not-useful.html"]
        self.assertIn('<h1 class="screen-title">Not useful today</h1>', page)
        self.assertIn('<p class="screen-page">Fri 2 Jan</p>', page)

    def test_when_words_sit_in_a_left_column(self):
        css = build_site([chan("a", qa("q"))])[0]["theme.css"]
        self.assertRegex(css, r"\.then-group \{[^}]*grid-template-columns: 84px")


class TestOneRowPerPage(unittest.TestCase):
    def test_two_asks_that_only_make_sense_on_their_page_are_one_open_row(self):
        files, _ = build_site([chan("a", qa("p1", recap=None), qa("p2", text="Why?", recap=None))])
        end = files["end.html"]
        self.assertEqual(end.count('<li class="close-row'), 1)
        self.assertEqual(end.count("close-link"), 1)
        self.assertIn("<span>Today</span>", end)       # the page's own title


class TestNotUsefulPage(unittest.TestCase):
    def test_the_feedback_block_moves_whole_to_its_own_page(self):
        files, _ = build_site([chan("a", qa("q")), chan("b", qa("q"))])
        page, end = files["not-useful.html"], files["end.html"]
        self.assertIn('<section class="b-ask b-feedback">', page)
        self.assertIn("Tap each one.", page)
        self.assertIn("Tap again to undo.", page)
        self.assertEqual(len(re.findall(r'class="ask-form"', page)), 2)
        self.assertNotIn("b-feedback", end)
        self.assertNotIn("Tap each one", end)
        self.assertIn('<a class="nav-back" href="end.html">Back</a>', page)
        self.assertIn('href="index.html">Home</a>', page)
        self.assertIn('data-page="not-useful"', page)

    def test_the_toggles_are_the_existing_ones(self):
        files, _ = build_site([chan("a", qa("q"))])
        self.assertRegex(files["not-useful.html"],
                         r'action="/m/a/[0-9a-f]{32}/a"[^>]*><button class="ask-answer" type="submit" '
                         r'aria-pressed="false">A</button>')

    def test_the_slug_is_accepted_by_the_service(self):
        from curated_digest.edition import serve
        for slug in ("not-useful", "end", "a-1"):
            self.assertRegex(slug, f"^(?:{serve.SLUG_PATTERN})$")
        self.assertNotRegex("not-useful-x", f"^(?:{serve.SLUG_PATTERN})$")


class TestThenBox(unittest.TestCase):
    T1 = {"when": "today", "text": "Goes in the decision log."}
    T2 = {"when": "tomorrow", "text": "Back at the top of the list."}

    def entries(self):
        return [chan("desk", qa("call", labels=("Yes", "No", "Later"),
                                thens={0: self.T1, 2: self.T2})),
                chan("news", react="r1",
                     react_then={"more": {"when": "tonight", "text": "One more piece on it."}})]

    def test_lines_are_grouped_and_hidden_until_their_answer_is_given(self):
        files, _ = build_site(self.entries())
        box = re.search(r'<section class="close-then".*?</section>', files["end.html"], re.S).group(0)
        self.assertIn(" hidden>", box.split(">")[0] + ">")
        self.assertIn("What your taps set in motion", box)
        self.assertEqual(re.findall(r'data-when="(\w+)"', box), ["today", "tonight", "tomorrow"])
        self.assertEqual(len(re.findall(r'<li data-token="[0-9a-f]{32}" data-answer="\w+" hidden>', box)), 3)
        self.assertIn("Goes in the decision log.", box)

    def test_an_answered_ask_shows_only_its_own_line(self):
        files, _ = build_site(self.entries(), states=lambda cid, a: ("answered", "Later") if cid == "desk"
                              else ("open", tok(7)))
        box = re.search(r'<section class="close-then".*?</section>', files["end.html"], re.S).group(0)
        self.assertNotIn("Goes in the decision log.", box)
        self.assertRegex(box, r'<li>Back at the top of the list\.</li>')
        self.assertNotRegex(box.split(">")[0], r"hidden")

    def test_every_title_is_one_line_on_both_phones(self):
        for vw in (412, 360):
            self.assertEqual(site._close_title_lines(vw), 1)

    def test_no_line_at_all_means_no_box(self):
        files, _ = build_site([chan("a", qa("q"))])
        self.assertNotIn("close-then", files["end.html"])

    def test_an_unanswered_reaction_is_not_a_loose_end(self):
        files, _ = build_site([chan("news", react="r1", react_then={"more": self.T1})])
        self.assertNotIn('<li class="close-row', files["end.html"])
        self.assertIn("No questions today.", files["end.html"])


class TestNotOpenedCandidates(unittest.TestCase):
    def test_candidates_are_listed_healthy_channels_with_an_open_toggle(self):
        entries = [chan("a", qa("q")), chan("b"), chan("c", fyi=True), chan("d")]
        entries[3] = ("d", "stale", entries[3][2])
        files, _ = build_site(entries)
        cands = re.findall(r'<li data-channel="(\w+)" data-token="([0-9a-f]{32})" data-answer="(\w+)"', files["end.html"])
        self.assertEqual([c[0] for c in cands], ["a", "b"])
        self.assertTrue(all(c[0] == c[2] for c in cands))
        # the same tokens as the toggles on the Not useful page
        page = files["not-useful.html"]
        for cid, token, ans in cands:
            self.assertIn(f'action="/m/a/{token}/{ans}"', page)
        self.assertIn("data-unopened hidden", files["end.html"])
        self.assertIn("Less of these", files["end.html"])
        self.assertNotIn("Keep", files["end.html"])

    def test_a_channel_already_flagged_is_not_a_candidate(self):
        def states(cid, a):
            return ("marked", tok(5)) if a.id.startswith("not-worth-it:") else ("open", tok(6))
        files, _ = build_site([chan("a", qa("q"))], states=states)
        self.assertNotIn("data-unopened", files["end.html"])

    def test_nothing_without_the_view_beacon(self):
        files, _ = build_site([chan("a", qa("q"))], views=False)
        self.assertNotIn("data-unopened", files["end.html"])


# -- the page's script, against a stand-in for the answer service -----------------------

FAKE_SERVICE = r"""
(function () {
  var S = window.__svc = {answered: {}, opened: [], first: null, now: null, posts: [], gets: [],
                          statesDown: false, openedDown: false, failTokens: {}, failNth: -1, nth: 0};
  var real = window.fetch;
  function settled(value) { return new Promise(function (done) { done(value); }); }
  function res(obj, ok) {
    return settled({ok: ok !== false, status: ok === false ? 500 : 200,
                            json: function () { return settled(obj); }});
  }
  window.fetch = function (url, opts) {
    var method = (opts && opts.method) || "GET";
    var path = new URL(url, document.baseURI).pathname;
    var m;
    if (method === "GET" && (m = /\/s\/([0-9a-f\/]+)$/.exec(path))) {
      S.gets.push(m[1].split("/"));
      if (S.statesDown) return Promise.reject(new Error("down"));
      if (S.nth++ === S.failNth) return res({}, false);
      var toks = m[1].split("/");
      if (toks.length > 16) return res({}, false);
      var out = {};
      toks.forEach(function (t) { if (S.answered[t]) out[t] = S.answered[t]; });
      return res({answered: out});
    }
    if (method === "GET" && (m = /\/o\/(\d{4}-\d\d-\d\d)$/.exec(path))) {
      S.gets.push(["o"]);
      if (S.openedDown) return res({}, false);
      return res({date: m[1], opened: S.opened, first: S.first, now: S.now});
    }
    if (method === "POST" && (m = /\/([0-9a-f]{32})\/([a-z0-9_-]+)(\/mark)?$/.exec(path))) {
      S.posts.push(m[3] ? [m[1], m[2], "mark"] : [m[1], m[2]]);
      if (S.http500 && S.http500[m[1]]) return res({}, false);
      if (S.failTokens[m[1]]) return res({result: "failed"});
      if (S.closedTokens && S.closedTokens[m[1]]) return res({result: "closed", answer: m[2]});
      var had = S.answered[m[1]];
      if (had && !m[3] && S.toggles) { delete S.answered[m[1]]; return res({result: "cleared", answer: m[2]}); }
      if (had && !S.switchable) return res({result: "already", answer: had.answer});
      S.answered[m[1]] = {answer: m[2], state: "done"};
      return res({result: "recorded", answer: m[2]});
    }
    return real.apply(this, arguments);
  };
})();
"""


def settle_js(expr, c, timeout=6.0):
    return c.wait_for(lambda: c.eval(expr), timeout=timeout)


class CloseBrowser(unittest.TestCase):
    """Pages are files; the script's requests go to FAKE_SERVICE."""

    def setUp(self):
        exe = _chrome()
        if not exe:
            self.skipTest("no Chrome to render with")
        self.exe = exe
        self.chromes = []
        self.addCleanup(lambda: [c.close() for c in self.chromes])

    def open(self, out, name="end.html", size=SIZES[0], svc=None, wait=True):
        c = browser.Chrome(self.exe, size)
        self.chromes.append(c)
        c.page("Page.addScriptToEvaluateOnNewDocument", {"source": (
            FAKE_SERVICE + "Object.assign(window.__svc, %s);" % json.dumps(svc or {}))})
        c.goto((Path(out) / name).as_uri())
        return c

    def title(self, c):
        return c.eval("document.querySelector('.close-title').textContent")

    def shot(self, c, path):
        data = c.page("Page.captureScreenshot", {"format": "png"})["data"]
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(base64.b64decode(data))

    def overflow(self, c):
        return c.eval("(function(){var d=document.documentElement;"
                      "return [d.scrollHeight - innerHeight, d.scrollWidth - innerWidth];})()")


def many(n, **kw):
    return [chan(f"c{i:02d}", qa("q", **kw)) for i in range(1, n + 1)]


class TestCloseScript(CloseBrowser):
    def test_the_title_counts_what_is_left_once_the_states_are_known(self):
        _, out = build_site(many(3))
        c = self.open(out)
        self.assertTrue(settle_js("document.querySelector('.close-title').textContent === '3 left to answer'", c),
                        self.title(c))

    def test_every_answered_says_closed(self):
        _, out = build_site(many(2))
        toks = re.findall(r'data-token="([0-9a-f]{32})"', (out / "end.html").read_text())
        svc = {"answered": {t: {"answer": "a0", "state": "done"} for t in set(toks)}}
        c = self.open(out, svc=svc)
        self.assertTrue(settle_js("document.querySelector('.close-title').textContent === 'Closed. All answered.'", c),
                        self.title(c))
        self.assertEqual(c.eval("document.querySelectorAll('.close-row[data-state=open]').length"), 0)
        self.assertEqual(c.eval("document.querySelectorAll('.close-row .ask-answer-chosen').length"), 2)

    def test_a_failed_state_fetch_never_says_closed(self):
        _, out = build_site(many(2))
        c = self.open(out, svc={"statesDown": True})
        c.wait_for(lambda: c.eval("window.__svc.gets.length > 0"))
        self.assertEqual(self.title(c), "Before you go")
        self.assertEqual(c.eval("document.querySelectorAll('.close-row[data-state=open]').length"), 2)

    def test_with_no_questions_the_script_leaves_the_title_alone(self):
        _, out = build_site([chan("news", react="r1", react_then={"more": {"when": "tomorrow", "text": "More."}})])
        c = self.open(out)
        c.wait_for(lambda: c.eval("window.__svc.gets.length > 0"))
        time.sleep(0.3)
        self.assertEqual(self.title(c), "No questions today.")

    def test_a_tap_records_in_place_settles_the_row_and_updates_the_title(self):
        _, out = build_site(many(2, labels=("Yes", "No", "Later")))
        c = self.open(out)
        self.assertTrue(settle_js("document.querySelector('.close-title').textContent === '2 left to answer'", c))
        c.eval("document.querySelector('.close-row button[type=submit]').click()")
        self.assertTrue(settle_js("document.querySelector('.close-title').textContent === '1 left to answer'", c),
                        self.title(c))
        self.assertEqual(c.eval("window.__svc.posts.length"), 1)
        self.assertEqual(c.eval("location.pathname.slice(-8)"), "end.html")   # no navigation
        first = c.eval("document.querySelector('.close-row').textContent")
        self.assertIn("✓ Yes", first)
        self.assertNotIn("Later", first)

    def test_a_failed_tap_flashes_and_the_row_stays_open(self):
        _, out = build_site(many(1))
        c = self.open(out)
        token = c.eval("document.querySelector('.close-row').getAttribute('data-token')")
        c.eval("window.__svc.failTokens[%s] = true" % json.dumps(token))
        c.eval("document.querySelector('.close-row button').click()")
        self.assertTrue(settle_js("!!document.querySelector('.close-row .close-status')", c))
        self.assertEqual(c.eval("document.querySelector('.close-row button').textContent"), "Yes")   # keeps its label
        self.assertEqual(c.eval("document.querySelector('.close-row').getAttribute('data-state')"), "open")

    def test_more_than_sixteen_tokens_are_batched(self):
        _, out = build_site(many(20))
        c = self.open(out)
        self.assertTrue(settle_js("document.querySelector('.close-title').textContent === '20 left to answer'", c),
                        self.title(c))
        sizes = c.eval("window.__svc.gets.filter(function(g){return g[0] !== 'o';}).map(function(g){return g.length;})")
        self.assertEqual(sorted(sizes), [8, 16, 16])     # the 20 asks and the 20 channel toggles
        self.assertTrue(c.eval("!document.querySelector('.close-more').hidden"))
        self.assertIn("and 16 more", c.eval("document.querySelector('.close-more').textContent"))

    def test_lines_show_when_their_answer_is_given_and_not_before(self):
        entries = [chan("desk", qa("call", labels=("Yes", "No", "Later"),
                                   thens={0: TestThenBox.T1, 2: TestThenBox.T2}))]
        _, out = build_site(entries)
        c = self.open(out)
        self.assertTrue(settle_js("document.querySelector('.close-title').textContent === '1 left to answer'", c))
        self.assertTrue(c.eval("document.querySelector('.close-then').hidden"))
        c.eval("document.querySelectorAll('.close-row button')[2].click()")
        self.assertTrue(settle_js("!document.querySelector('.close-then').hidden", c))
        shown = c.eval("Array.from(document.querySelectorAll('.close-then li')).filter(function(l){return !l.hidden;})"
                       ".map(function(l){return l.textContent;})")
        self.assertEqual(shown, ["Back at the top of the list."])
        self.assertEqual(c.eval("Array.from(document.querySelectorAll('.then-group')).filter(function(g){return !g.hidden;})"
                                ".map(function(g){return g.getAttribute('data-when');})"), ["tomorrow"])

    def test_a_reaction_that_was_given_sets_its_line_going(self):
        entries = [chan("news", react="r1",
                        react_then={"more": {"when": "tonight", "text": "One more piece on it."}})]
        files, out = build_site(entries)
        token = re.search(r'data-token="([0-9a-f]{32})" data-answer="more"', files["end.html"]).group(1)
        c = self.open(out, svc={"answered": {token: {"answer": "more", "state": "done"}}})
        self.assertTrue(settle_js("!document.querySelector('.close-then').hidden", c))
        self.assertIn("One more piece on it.", c.eval("document.querySelector('.close-then').textContent"))

    def test_not_opened_row_names_the_channels_and_less_of_these_uses_the_toggles(self):
        files, out = build_site([chan("a", qa("q"), fit.text(1)), chan("b"), chan("c")],
                                titles={"a": "Alpha", "b": "Beta", "c": "Gamma"})
        cands = dict((cid, t) for cid, t in re.findall(r'data-channel="(\w+)" data-token="([0-9a-f]{32})"', files["end.html"]))
        c = self.open(out, svc={"opened": ["index", "a-1", "end"], "first": 1000, "now": 1100})
        self.assertTrue(settle_js("!document.querySelector('[data-unopened]').hidden", c))
        self.assertEqual(c.eval("document.querySelector('.close-names').textContent"), "Beta, Gamma")
        c.eval("document.querySelector('.close-less').click()")
        self.assertTrue(settle_js("window.__svc.posts.length === 2", c))
        self.assertEqual(sorted(c.eval("window.__svc.posts")),
                         sorted([[cands["b"], "b", "mark"], [cands["c"], "c", "mark"]]))
        self.assertTrue(settle_js("!!document.querySelector('[data-unopened] .ask-answer-chosen')", c))
        self.assertIn("Less of all 2", c.eval("document.querySelector('[data-unopened] .ask-answer-chosen').textContent"))

    def test_less_of_these_is_not_offered_until_every_state_is_known(self):
        _, out = build_site([chan("a", qa("q"), fit.text(1)), chan("b"), chan("c")])
        c = self.open(out, svc={"statesDown": True, "opened": ["index", "a-1", "end"], "first": 1000, "now": 1100})
        c.wait_for(lambda: c.eval("window.__svc.gets.some(function(g){return g[0]==='o';})"))
        c.wait_for(lambda: c.eval("window.__svc.gets.length >= 2"))
        self.assertTrue(c.eval("document.querySelector('[data-unopened]').hidden"))
        self.assertEqual(self.title(c), "Before you go")
        self.assertEqual(c.eval("window.__svc.posts.length"), 0)

    def test_a_flag_set_elsewhere_after_load_is_never_cleared_by_less_of_these(self):
        files, out = build_site([chan("a", qa("q"), fit.text(1)), chan("b"), chan("c")],
                                titles={"a": "Alpha", "b": "Beta", "c": "Gamma"})
        cands = dict((cid, t) for cid, t in re.findall(r'data-channel="(\w+)" data-token="([0-9a-f]{32})"', files["end.html"]))
        c = self.open(out, svc={"toggles": True, "opened": ["index", "a-1", "end"], "first": 1000, "now": 1100})
        self.assertTrue(settle_js("!document.querySelector('[data-unopened]').hidden", c))
        c.eval("window.__svc.answered[%s] = {answer: 'b', state: 'done'}" % json.dumps(cands["b"]))   # another tab
        c.eval("document.querySelector('.close-less').click()")
        self.assertTrue(settle_js("window.__svc.posts.length === 2", c))
        self.assertTrue(c.eval("window.__svc.posts.every(function(p){return p[2] === 'mark';})"))
        self.assertTrue(c.eval("!!window.__svc.answered[%s]" % json.dumps(cands["b"])))     # still flagged
        self.assertTrue(c.eval("!!window.__svc.answered[%s]" % json.dumps(cands["c"])))     # and c now is

    def test_a_failed_batch_does_not_stop_the_others_and_keeps_the_title_neutral(self):
        _, out = build_site(many(20))
        toks = re.findall(r'<li class="close-row [^"]*"[^>]*data-token="([0-9a-f]{32})"', (Path(out) / "end.html").read_text())
        c = self.open(out, svc={"failNth": 1, "answered": {toks[0]: {"answer": "a0", "state": "done"}}})
        c.wait_for(lambda: c.eval("window.__svc.gets.length >= 2"))
        self.assertTrue(settle_js("document.querySelector('.close-row').getAttribute('data-state') === 'answered'", c))
        self.assertEqual(self.title(c), "Before you go")

    def test_not_opened_is_omitted_when_the_fetch_fails_or_nothing_was_read(self):
        _, out = build_site([chan("a", qa("q")), chan("b")])
        for svc in ({"openedDown": True}, {"opened": ["index", "end"], "first": 1, "now": 2},
                    {"opened": ["index", "a-1", "b-1"], "first": 1, "now": 2}):
            with self.subTest(svc):
                c = self.open(out, svc=svc)
                self.assertTrue(settle_js("document.querySelector('.close-title').textContent !== 'Before you go'", c))
                c.wait_for(lambda: c.eval("window.__svc.gets.some(function(g){return g[0]==='o';})"))
                self.assertTrue(c.eval("document.querySelector('[data-unopened]').hidden"))

    def test_read_minutes_only_between_one_and_sixty(self):
        _, out = build_site([chan("a", qa("q"))])
        for secs, want in ((300, "Read in 5 minutes"), (60, "Read in 1 minute"), (20, "Fri 2 Jan"),
                           (3600, "Read in 60 minutes"), (5400, "Fri 2 Jan")):
            with self.subTest(secs=secs):
                c = self.open(out, svc={"opened": ["a-1"], "first": 5000, "now": 5000 + secs})
                c.wait_for(lambda: c.eval("window.__svc.gets.some(function(g){return g[0]==='o';})"))
                c.wait_for(lambda: c.eval("document.querySelector('.close-title').textContent !== 'Before you go'"))
                self.assertEqual(c.eval("document.querySelector('.screen-page').textContent"), want)


class TestCloseFit(CloseBrowser):
    """The page measured, not estimated: no scroll at either size, in the static state and
    after the script has filled everything in, with the longest text the schema allows."""
    RECAP = "Ship the parser change before the new year? (long)"[:60]

    def worst(self, n_rows, thens=True):
        def then90(when):
            return {"when": when, "text": ("Goes in the decision log next week " * 3)[:90]}
        entries = []
        for i in range(n_rows):
            entries.append(chan(f"c{i:02d}", qa("q", labels=("Yes", "No", "Later"), recap=self.RECAP,
                                                thens={0: then90("today"), 1: then90("tonight"), 2: then90("tomorrow")}
                                                if thens else None)))
        for i in range(4):     # reactions: lines that come from answered reactions
            entries.append(chan(f"r{i}", react=f"r{i}",
                                react_then={"more": then90(("today", "tonight", "tomorrow")[i % 3]),
                                            "less": then90("tomorrow")}))
        return entries, None

    def setUp(self):
        super().setUp()
        self.boxes = []

    def check_both(self, out, svc, tag):
        for size in SIZES:
            with self.subTest(tag=tag, size=size):
                c = self.open(out, size=size, svc=svc)
                c.wait_for(lambda: c.eval("document.querySelector('.close-title').textContent !== 'Before you go'"
                                          if (svc and svc.get('answered') is not None) else "true"), timeout=4)
                c.wait_for(lambda: c.eval("window.__svc.gets.length >= 1"), timeout=3)
                import time
                time.sleep(0.4)
                over = self.overflow(c)
                self.assertLessEqual(over[0], 0, f"{tag} {size} scrolls by {over[0]}px")
                self.assertLessEqual(over[1], 0)
                box = c.eval("(function(){var b=document.querySelector('.close-then');"
                             "return b ? [+b.getAttribute('data-cap'), Array.from(b.querySelectorAll('li'))"
                             ".filter(function(l){return !l.hidden;}).length] : null;})()")
                self.boxes.append((tag, size, box))
                tall = c.eval("Array.from(document.querySelectorAll('.ask-answer, .close-more, .nav a, .close-go'))"
                              ".filter(function(e){return e.offsetParent;}).map(function(e){return e.getBoundingClientRect().height;})"
                              ".filter(function(h){return h < 44;}).length")
                self.assertEqual(tall, 0, "a tap target is under 44px")

    def test_worst_case_open_rows_and_unopened_row(self):
        for n in (1, 2, 4, 6):
            entries, _ = self.worst(n)
            files, out = build_site(entries, titles={e[0]: "Long reads and more wide names" for e in entries})
            self.check_both(out, {"opened": ["index", "c00-1"], "first": 1, "now": 400}, f"rows={n}")

    def test_worst_case_with_every_reaction_answered(self):
        entries, _ = self.worst(4)
        files, out = build_site(entries, titles={e[0]: "Long reads and more wide names" for e in entries})
        toks = re.findall(r'data-token="([0-9a-f]{32})" data-answer="(more|less)"', files["end.html"])
        answered = {t: {"answer": a, "state": "done"} for t, a in toks}
        self.check_both(out, {"answered": answered, "opened": ["index", "c00-1"], "first": 1, "now": 400}, "reactions")
        for tag, size, box in self.boxes:       # the estimate is never more than what is drawn
            self.assertIsNotNone(box)
            self.assertGreaterEqual(box[1], box[0], (tag, size))

    def test_a_realistic_page_shows_its_lines_and_still_fits(self):
        """Two open rows with ordinary recaps, three answered reactions with ordinary lines,
        and the unopened row: the box must have room for lines."""
        def line(when):
            return {"when": when, "text": "Comes back as a follow-up item next time"}
        entries = [chan(f"c{i}", qa("q", labels=("Yes", "No"), recap="Ship the change?")) for i in range(2)]
        entries += [chan(f"r{i}", react=f"r{i}", react_then={"more": line(w)})
                    for i, w in enumerate(("today", "tonight", "tomorrow"))]
        files, out = build_site(entries)
        toks = re.findall(r'data-token="([0-9a-f]{32})" data-answer="more"', files["end.html"])
        self.assertEqual(len(toks), 3)
        svc = {"answered": {t: {"answer": "more", "state": "done"} for t in toks},
               "opened": ["index", "c0-1"], "first": 1, "now": 400}
        for size in SIZES:
            with self.subTest(size=size):
                c = self.open(out, size=size, svc=svc)
                self.assertTrue(settle_js("!document.querySelector('.close-then').hidden", c))
                self.assertTrue(settle_js("!document.querySelector('[data-unopened]').hidden", c))
                lines = c.eval("Array.from(document.querySelectorAll('.close-then li')).filter(function(l){return !l.hidden;}).length")
                self.assertGreaterEqual(lines, 3)
                self.assertLessEqual(self.overflow(c)[0], 0)

    def desk_like(self):
        def then(when, text):
            return {"when": when, "text": text}
        entries = [
            chan("desk", qa("call", text="Your call?", labels=("Yes", "No", "Later"), recap="Allow weekend listings",
                            thens={0: then("today", "Yes logged: allow weekend listings."),
                                   1: then("today", "No logged: allow weekend listings."),
                                   2: then("today", "Later: allow weekend listings. Not asked for 7 days.")})),
            chan("built", qa("keep", text="Keep it? Undo applies tonight.", labels=("Keep", "Undo"),
                             recap="Retry failed sensor syncs", switch=True,
                             thens={1: then("tonight", "Undo if checks pass: retry failed sensor syncs.")})),
            chan("picks", qa("p", text="Which is better?", labels=("Harbor", "Ridge", "Neither"), recap=None),
                 qa("w", text="Why?", labels=("Sharper", "Calmer"), recap=None)),
            chan("notes", qa("n", text="Archive it?", labels=("Now", "Later"), recap="Archive the old notes folder?")),
            chan("news", react="rn", react_then={"more": then("tomorrow", "Deeper on Council approves the zoning rewrite may follow in Long reads.")}),
            chan("ai", react="ra", react_then={"more": then("tomorrow", "Deeper on A smaller model beats the larger baseline may follow in Long reads.")}),
        ]
        titles = {"desk": "Desk", "built": "Built overnight", "picks": "Picks", "notes": "Notes", "news": "News", "ai": "AI"}
        files, out = build_site(entries, titles=titles)
        return files, out

    def test_the_set_in_motion_box_shows_when_some_or_all_is_answered_at_both_sizes(self):
        files, out = self.desk_like()
        end = files["end.html"]
        row_toks = dict((b, t) for t, b in re.findall(
            r'<li class="close-row[^"]*"[^>]*data-token="([0-9a-f]{32})"[^>]*><div class="close-lab"><b>([^<]+)</b>', end))
        link_tok = re.search(r'close-link"[^>]*data-token="([0-9a-f]{32})"', end).group(1)
        more = re.findall(r'data-token="([0-9a-f]{32})" data-answer="more"', end)
        done = lambda a: {"answer": a, "state": "done"}
        some = {row_toks["Desk"]: done("a0"), row_toks["Built overnight"]: done("a1")}
        every = {**some, link_tok: done("a0"), **{t: done("more") for t in more}}
        for t in re.findall(r'data-tokens="([^"]+)"', end):
            every.update({x: done("a0") for x in t.split()})
        every.update({row_toks[k]: done("a0") for k in row_toks if k != "Built overnight"})
        for tag, answered in (("some", some), ("all", every)):
            for size in SIZES:
                with self.subTest(tag=tag, size=size):
                    c = self.open(out, size=size, svc={"answered": answered, "opened": ["index", "desk-1"],
                                                       "first": 1, "now": 400})
                    self.assertTrue(settle_js("!document.querySelector('.close-then').hidden", c))
                    self.assertTrue(settle_js("document.querySelector('.close-title').textContent !== 'Before you go'", c))
                    shown = c.eval("Array.from(document.querySelectorAll('.close-then li')).filter(function(l){return !l.hidden;}).length")
                    self.assertGreaterEqual(shown, 1)
                    if tag == "all":     # the tonight line is among the lines drawn
                        texts = c.eval("Array.from(document.querySelectorAll('.close-then li')).filter("
                                       "function(l){return !l.hidden;}).map(function(l){return l.textContent;})")
                        self.assertGreaterEqual(len(texts), 2, texts)
                        self.assertIn("Undo if checks pass: retry failed sensor syncs.", texts)
                    self.assertLessEqual(self.overflow(c)[0], 0)
                    clipped = c.eval("Array.from(document.querySelectorAll('.close-row .ask-answer'))"
                                     ".filter(function(e){return e.scrollWidth > e.clientWidth + 1;}).length")
                    self.assertEqual(clipped, 0, "an answer's label is cut")

    def test_a_link_row_answered_names_the_answer_or_says_done(self):
        files, out = self.desk_like()
        tok = re.search(r'close-link"[^>]*data-token="([0-9a-f]{32})"', files["end.html"]).group(1)
        for ans, want in (("a0", "\u2713 Harbor"), ("zzz", "\u2713 Done")):
            c = self.open(out, svc={"answered": {tok: {"answer": ans, "state": "done"}}})
            self.assertTrue(settle_js("!!document.querySelector('.close-link .ask-answer-chosen')", c))
            self.assertEqual(c.eval("document.querySelector('.close-link .ask-answer-chosen').textContent").replace("\u00a0", " "), want)

    def test_all_answered_and_no_asks(self):
        entries, _ = self.worst(4)
        files, out = build_site(entries)
        toks = set(re.findall(r'data-token="([0-9a-f]{32})"', files["end.html"]))
        self.check_both(out, {"answered": {t: {"answer": "a0", "state": "done"} for t in toks}}, "all answered")
        files, out = build_site([chan("a"), chan("b")])
        self.check_both(out, None, "no asks")

    def test_the_static_page_fits_without_script(self):
        entries, _ = self.worst(6)
        files, out = build_site(entries)
        for size in SIZES:
            with self.subTest(size=size):
                c = browser.Chrome(self.exe, size)
                self.chromes.append(c)
                c.page("Emulation.setScriptExecutionDisabled", {"value": True})
                c.goto((out / "end.html").as_uri())
                self.assertLessEqual(self.overflow(c)[0], 0)

    def test_the_not_useful_page_fits_with_twelve_channels(self):
        entries = [chan(f"c{i:02d}", qa("q")) for i in range(12)]
        files, out = build_site(entries)
        for size in SIZES:
            with self.subTest(size=size):
                c = self.open(out, name="not-useful.html", size=size)
                self.assertLessEqual(self.overflow(c)[0], 0)


# -- the answer service ---------------------------------------------------------------

class TestChangeSentence(CloseBrowser):
    """"Rows with two buttons can still be changed until tonight." only while a row really has
    two or more live buttons."""
    SENTENCE = "Rows with two buttons can still be changed until tonight."

    def entry(self):
        return [chan("a", qa("q", labels=("Keep", "Undo"), switch=True))]

    def test_static_an_answered_closed_switch_ask_has_no_sentence_and_a_live_one_has(self):
        closed, _ = build_site(self.entry(), states=lambda cid, a: ("answered", "Undo"))
        self.assertNotIn("data-switch", closed["end.html"])
        self.assertNotIn("close-quiet-sub", closed["end.html"])
        live, _ = build_site(self.entry(), states=lambda cid, a: ("switchable", tok(9), "a0"))
        self.assertIn("data-switch", live["end.html"])
        self.assertIn(self.SENTENCE, live["end.html"])

    def test_after_the_state_refresh_a_row_with_no_buttons_left_loses_it(self):
        _, out = build_site(self.entry())
        t = re.search(r'data-token="([0-9a-f]{32})"', (Path(out) / "end.html").read_text()).group(1)
        c = self.open(out, svc={"answered": {t: {"answer": "a0", "state": "done"}}})
        self.assertTrue(settle_js("document.querySelector('.close-title').textContent !== 'Before you go'", c))
        self.assertFalse(c.eval("document.querySelector('.close-quiet-sub').hidden"))   # live: shown
        c = self.open(out, svc={"answered": {t: {"answer": "a0", "state": "started"}}})
        self.assertTrue(settle_js("document.querySelector('.close-title').textContent !== 'Before you go'", c))
        self.assertTrue(c.eval("document.querySelector('.close-quiet-sub').hidden"))
        self.assertFalse(c.eval("document.querySelector('.close-row').hasAttribute('data-switch')"))

    def test_a_closed_reply_on_tap_removes_it(self):
        _, out = build_site(self.entry())
        t = re.search(r'data-token="([0-9a-f]{32})"', (Path(out) / "end.html").read_text()).group(1)
        c = self.open(out, svc={"answered": {t: {"answer": "a0", "state": "done"}}, "closedTokens": {t: True}})
        self.assertTrue(settle_js("document.querySelector('.close-title').textContent !== 'Before you go'", c))
        self.assertFalse(c.eval("document.querySelector('.close-quiet-sub').hidden"))
        c.eval("document.querySelectorAll('.close-row form button')[1].click()")
        self.assertTrue(settle_js("document.querySelector('.close-quiet-sub').hidden", c))
        self.assertFalse(c.eval("document.querySelector('.close-row').hasAttribute('data-switch')"))


class TestNotOpenedNames(CloseBrowser):
    def names(self, titles, size):
        entries = [chan("a", qa("q"), fit.text(1))] + [chan(f"x{i}") for i in range(len(titles))]
        _, out = build_site(entries, titles={"a": "Alpha", **{f"x{i}": t for i, t in enumerate(titles)}})
        c = self.open(out, size=size, svc={"opened": ["index", "a-1", "end"], "first": 1000, "now": 1100})
        self.assertTrue(settle_js("!document.querySelector('[data-unopened]').hidden", c))
        return c, c.eval("document.querySelector('.close-names').textContent")

    def test_the_full_list_is_written_whenever_two_lines_hold_it(self):
        short = ["AI", "Primer", "Markets", "Fitness"]
        for size in SIZES:
            with self.subTest(size=size, n=4):
                c, text = self.names(short, size)
                self.assertEqual(text, "AI, Primer, Markets, Fitness")

    def test_a_list_cut_for_length_was_really_too_long_and_never_says_and_1_more(self):
        nine = ["AI", "Primer", "Markets", "Fitness", "Long reads", "Weather", "Sports", "Garden", "Travel"]
        for size in SIZES:
            with self.subTest(size=size, n=9):
                c, text = self.names(nine, size)
                self.assertNotIn("and 1 more", text)
                self.assertTrue(c.eval("document.querySelector('.close-names').scrollHeight"
                                       " <= document.querySelector('.close-names').clientHeight + 1"))
                if text != ", ".join(nine):       # cut: the whole list really does not fit
                    self.assertTrue(c.eval(
                        "(function(){var n=document.querySelector('.close-names');n.textContent=%s;"
                        "return n.scrollHeight > n.clientHeight + 1;})()" % json.dumps(", ".join(nine))))
                    self.assertRegex(text, r"and \d+ more$|^\d+ channels$")


class TestFailureFitsTheRow(CloseBrowser):
    """A failed tap says so in one short line under the row's name; every button keeps its
    own label (no label is wider than its button), the row stays live and the line clears."""

    def clipped(self, c):
        return c.eval("Array.from(document.querySelectorAll('.close-row .ask-answer'))"
                      ".filter(function(e){return e.scrollWidth > e.clientWidth + 1;}).length")

    def test_a_failed_tap_on_a_two_button_switch_row_at_both_sizes(self):
        _, out = build_site([chan("a", qa("q", labels=("Keep", "Undo"), switch=True))])
        t = re.search(r'data-token="([0-9a-f]{32})"', (Path(out) / "end.html").read_text()).group(1)
        for size in SIZES:
            for mode in ("http500", "failTokens"):
                with self.subTest(size=size, mode=mode):
                    c = self.open(out, size=size, svc={mode: {t: True}})
                    before = c.eval("document.documentElement.scrollHeight")
                    c.eval("document.querySelectorAll('.close-row form button')[1].click()")
                    self.assertTrue(settle_js("!!document.querySelector('.close-status')", c))
                    self.assertEqual(c.eval("document.querySelector('.close-status').textContent"),
                                     "Not recorded. Try again.")
                    self.assertEqual(c.eval("Array.from(document.querySelectorAll('.close-rows .ask-answer'))"
                                            ".map(function(e){return e.textContent;}).join('|')"), "Keep|Undo")
                    self.assertEqual(self.clipped(c), 0)
                    self.assertLessEqual(self.overflow(c)[0], 0)
                    self.assertLessEqual(c.eval("document.documentElement.scrollHeight"), max(before, c.eval("innerHeight")))
                    # still live: a second tap goes out, and on success the line clears
                    c.eval("window.__svc.http500 = {}; window.__svc.failTokens = {};"
                           "document.querySelectorAll('.close-row form button')[1].click()")
                    self.assertTrue(settle_js("!document.querySelector('.close-status')", c))
                    self.assertTrue(c.eval("window.__svc.posts.length === 2"))

    def test_a_failed_open_row_and_less_of_all_n(self):
        files, out = build_site([chan("a", qa("q", labels=("Yes", "No", "Later")), fit.text(1)), chan("b"), chan("c")])
        toks = re.findall(r'data-token="([0-9a-f]{32})"', files["end.html"])
        for size in SIZES:
            with self.subTest(size=size):
                c = self.open(out, size=size, svc={"http500": {toks[0]: True}, "opened": ["index", "a-1", "end"],
                                                   "first": 1000, "now": 1100})
                self.assertTrue(settle_js("!document.querySelector('[data-unopened]').hidden", c))
                c.eval("document.querySelector('.close-row form button').click()")
                self.assertTrue(settle_js("!!document.querySelector('.close-row .close-status')", c))
                self.assertEqual(self.clipped(c), 0)
                # Less of all N: one candidate fails
                cand = c.eval("Array.from(document.querySelectorAll('.close-cands li')).map(function(l){return l.getAttribute('data-token');})")
                c.eval("window.__svc.failTokens = {%s: true}" % json.dumps(cand[1]))
                c.eval("document.querySelector('.close-less').click()")
                self.assertTrue(settle_js("!!document.querySelector('[data-unopened].close-failed')", c))
                self.assertEqual(c.eval("document.querySelector('.close-less').textContent"), "Less of all 2")
                self.assertEqual(self.clipped(c), 0)
                self.assertLessEqual(self.overflow(c)[0], 0)
                c.eval("window.__svc.failTokens = {}; document.querySelector('.close-less').click()")
                self.assertTrue(settle_js("!!document.querySelector('[data-unopened] .ask-answer-chosen')", c))
                self.assertFalse(c.eval("!!document.querySelector('[data-unopened] .close-status')"))


class TestOpenedRoute(ViewsCase):
    def setUp(self):
        super().setUp()
        self.edition(["a", "b"], answers_url=BASE)
        self.file_channel("a", good("a", screens=2))
        self.file_channel("b", good("b"))
        self.assertEqual(self.build()[0], 0)

    def get(self, srv, day=DAY, headers=None, method="GET"):
        return self.req(srv, method, f"{BASE}/o/{day}", headers)

    def test_it_lists_what_the_caller_opened_and_when_the_first_view_was(self):
        srv, t = self.clocked()
        for slug, at in (("a-1", 0), ("b-1", 40), ("a-1", 30)):
            t[0] = 1_800_000_000 + at
            self.assertEqual(self.req(srv, "GET", f"{BASE}/v/{DAY}/{slug}")[0], 204)
        t[0] = 1_800_000_300
        status, hdrs, body = self.get(srv)
        self.assertEqual(status, 200)
        doc = json.loads(body)
        self.assertEqual(doc, {"date": DAY, "opened": ["a-1", "b-1"], "first": 1_800_000_000,
                               "now": 1_800_000_300})
        self.assertEqual(hdrs["Cache-Control"], "no-store")

    def test_a_day_with_no_views_is_empty(self):
        srv, _ = self.clocked()
        doc = json.loads(self.get(srv)[2])
        self.assertEqual((doc["opened"], doc["first"]), ([], None))

    def test_it_is_read_only(self):
        srv, _ = self.clocked()
        self.req(srv, "GET", f"{BASE}/v/{DAY}/a-1")
        before = self.db().execute("SELECT COUNT(*) FROM views").fetchone()[0]
        self.get(srv)
        self.get(srv)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM views").fetchone()[0], before)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_log").fetchone()[0], 0)

    def test_post_is_405_and_a_bad_date_is_404(self):
        srv, _ = self.clocked()
        self.assertEqual(self.get(srv, method="POST")[0], 405)
        for day in ("2026-13-01", "2026-02-31", "x"):
            self.assertEqual(self.get(srv, day=day)[0], 404, day)
        self.assertEqual(self.req(srv, "GET", f"{BASE}/o/{DAY}/x")[0], 404)

    def test_only_the_callers_own_views(self):
        srv, _ = self.clocked()
        a, b = {"Tailscale-User-Login": login("one")}, {"Tailscale-User-Login": login("two")}
        self.req(srv, "GET", f"{BASE}/v/{DAY}/a-1", a)
        self.req(srv, "GET", f"{BASE}/v/{DAY}/b-1", b)
        self.assertEqual(json.loads(self.get(srv, headers=a)[2])["opened"], ["a-1"])
        self.assertEqual(json.loads(self.get(srv, headers=b)[2])["opened"], ["b-1"])

    def test_the_route_is_gone_without_views(self):
        self.edition(["a", "b"], answers_url=BASE, views=False)
        srv = self.serve(argv=["/bin/handler"], runner=FakeRun())
        self.assertEqual(self.get(srv)[0], 404)

    def test_not_useful_is_a_page_slug_the_beacon_accepts(self):
        srv, _ = self.clocked()
        self.assertEqual(self.req(srv, "GET", f"{BASE}/v/{DAY}/not-useful")[0], 204)
        self.assertEqual(self.req(srv, "POST", f"{BASE}/d/{DAY}/not-useful/7")[0], 204)
        self.assertEqual(json.loads(self.get(srv)[2])["opened"], ["not-useful"])


class TestATapFromTheClosePageRecordsLikeOneFromItsOwnPage(AnswersCase):
    """The row's form is the ask's own form: this drives the real service with each."""

    def test_same_token_same_record(self):
        self.edition(["a", "b"], answers_url=BASE)
        for cid in ("a", "b"):
            self.file_channel(cid, one({**qa("q", labels=("Yes", "No")), "answers": [
                {"id": "yes", "label": "Yes"}, {"id": "no", "label": "No"}]}, cid=cid))
        self.assertEqual(self.build()[0], 0)
        end = self.page("end.html")
        rows = re.findall(r'<li class="close-row[^>]*>.*?</ul></li>', end, re.S)
        self.assertEqual(len(rows), 2)
        close_forms = {}
        for cid, row in zip(("a", "b"), rows):
            close_forms[cid] = dict((ans, tok_) for tok_, ans in re.findall(
                rf'action="{BASE}/([0-9a-f]{{32}})/(\w+)"', row))
        own = {cid: dict((ans, t) for t, ans in re.findall(
            rf'action="{BASE}/([0-9a-f]{{32}})/(\w+)"', self.page(f"{cid}-1.html"))) for cid in ("a", "b")}
        self.assertEqual(close_forms, own)
        srv = self.serve(argv=["/bin/handler"], runner=FakeRun())
        host = f"{LO}:{srv.server_address[1]}"
        hdr = {"Host": host, "Sec-Fetch-Site": "same-origin", "Origin": f"http://{host}",
               "Accept": "application/json", "Content-Length": "0"}
        s1, _, b1 = self.req(srv, "POST", f"{BASE}/{close_forms['a']['yes']}/yes", hdr, body=b"")
        s2, _, b2 = self.req(srv, "POST", f"{BASE}/{own['b']['yes']}/yes", hdr, body=b"")
        self.assertEqual((s1, json.loads(b1)["result"]), (200, "recorded"))
        self.assertEqual((s2, json.loads(b2)["result"]), (200, "recorded"))
        rows_logged = [(r["channel"], r["answer"], r["outcome"]) for r in answers.listing(channels.load()[0], DAY)]
        self.assertEqual(sorted(rows_logged), [("a", "yes", "done"), ("b", "yes", "done")])
        # and the state route (what the close page reads) reports both the same way
        status, _, body = self.req(srv, "GET", f"{BASE}/s/{close_forms['a']['yes']}/{own['b']['yes']}")
        got = json.loads(body)["answered"]
        self.assertEqual({k: v["answer"] for k, v in got.items()},
                         {close_forms["a"]["yes"]: "yes", own["b"]["yes"]: "yes"})


if __name__ == "__main__":
    unittest.main()

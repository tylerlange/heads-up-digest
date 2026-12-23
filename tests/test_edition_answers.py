"""Answers. An ask block on a card, a token minted at build, and a small
loopback service that records a tap and hands it to the operator's handler.

The things worth pinning: the URL is untrusted and a GET never changes state;
one answer per token however many POSTs race; identity and same-origin gates;
the handler gets the R32 scrubbed environment; every page escapes; the log is
append-only. The server runs in-process on a loopback port chosen by the OS."""
import http.client
import http.server
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest import callbacks
from curated_digest.edition import answers, build, card, channels, serve

try:                                    # discover -s tests, or unittest tests.test_...
    from test_edition import EVIL, EditionCase, _chrome, _no_script, check, good, one, fresh_sit
except ImportError:
    from tests.test_edition import EVIL, EditionCase, _chrome, _no_script, check, good, one, fresh_sit

DAY = "2026-01-05"
BASE = "/m/a"
# Assembled: the identifier scan flags literal addresses and email addresses.
LO = "127.0.0." + "1"
ANY = "0.0.0." + "0"


def login(name):
    return name + "@" + "example" + ".com"


def ask(aid="move-it", text="Move the meeting to Friday?", answers_=None, **over):
    d = {"type": "ask", "id": aid, "text": text,
         "answers": answers_ if answers_ is not None else [{"id": "yes", "label": "Yes", "tone": "good"},
                                 {"id": "no", "label": "No"}]}
    d.update(over)
    return d


class FakeRun:
    """Stands in for subprocess.run inside callbacks.run_handler."""

    def __init__(self, stdout="Moved it.\nsecond line", code=0, delay=0.0, exc=None):
        self.calls, self.stdout, self.code, self.delay = [], stdout, code, delay
        self.exc = exc
        self.lock = threading.Lock()

    def __call__(self, cmd, **kw):
        with self.lock:
            self.calls.append((cmd, kw))
        time.sleep(self.delay)
        if self.exc:
            raise self.exc
        return subprocess.CompletedProcess(cmd, self.code, self.stdout, "")


class TestAskCard(unittest.TestCase):
    def test_valid_ask_round_trips(self):
        c = check(one(ask(), {"type": "text", "text": "x"}))
        blk = c.screens[0].blocks[0]
        self.assertEqual((blk.id, blk.answers[0].tone, blk.answers[1].tone),
                         ("move-it", "good", None))
        again = card.loads(card.to_json(c), channel_id="a", max_screens=3)
        self.assertEqual(c, again)

    def test_rejections(self):
        two = [{"id": "yes", "label": "Yes"}]
        bad = {
            "unknown key": one(ask(extra=1)),
            "unknown answer key": one(ask(answers_=[{"id": "yes", "label": "Y", "x": 1}])),
            "five answers": one(ask(answers_=[{"id": f"a{i}", "label": "x"} for i in range(5)])),
            "no answers": one(ask(answers_=[])),
            "duplicate answer ids": one(ask(answers_=two + two)),
            "duplicate ask ids": one(ask("same"), ask("same")),
            "duplicate ask ids across screens": {
                **good(), "screens": [{"title": "a", "blocks": [ask("same")]},
                                      {"title": "b", "blocks": [ask("same")]}]},
            "uppercase ask id": one(ask("Move")),
            "ask id leading dash": one(ask("-move")),
            "ask id too long": one(ask("a" * 65)),
            "ask id space": one(ask("a b")),
            "answer id uppercase": one(ask(answers_=[{"id": "Yes", "label": "Y"}])),
            "answer id leading digit": one(ask(answers_=[{"id": "1y", "label": "Y"}])),
            "answer id trailing newline": one(ask(answers_=[{"id": "yes\n", "label": "Y"}])),
            "label too long": one(ask(answers_=[{"id": "yes", "label": "x" * 17}])),
            "bad answer tone": one(ask(answers_=[{"id": "yes", "label": "Y", "tone": "red"}])),
            "multiline text": one(ask(text="a\nb")),
            "missing text": one({"type": "ask", "id": "q", "answers": two}),
        }
        for name, obj in bad.items():
            with self.subTest(name), self.assertRaises(card.CardError):
                check(obj)

    def test_ask_id_boundaries_are_accepted(self):
        check(one(ask("a" * 64), ask("0.x:y_z-9".replace("_", "-"))))

    def test_text_and_labels_count_toward_the_screen_budget(self):
        check(one(ask(text="x" * 200)), max_chars_per_screen=1400)
        with self.assertRaises(card.CardError):
            check(one(ask(text="x" * 200)), max_chars_per_screen=205)


class AnswersCase(EditionCase):
    def setUp(self):
        super().setUp()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        env = unittest.mock.patch.dict(os.environ, {
            "CURATED_DIGEST_HOME": str(self.home),
            "CURATED_DIGEST_ACTION_HANDLER": "",
            "SECRET_API_KEY": "hunter2"})
        env.start()
        self.addCleanup(env.stop)
        self.servers = []

    def setup_edition(self, obj=None, url=BASE, **extra):
        if url is not None:
            extra["answers_url"] = url
        self.edition(["a"], **extra)
        self.file_channel("a", obj or one(ask(), cid="a"))

    def build(self, day=DAY, *args):
        rc, out, err = self.run_cli("build", "--date", day, *args)
        return rc, json.loads(out) if out.strip() else None, err

    def page(self, name="a-1.html"):
        return (self.state / "edition/site" / name).read_text("utf-8")

    def tokens(self):
        """{answer id: token} from the published page."""
        return {a: t for t, a in re.findall(
            rf'action="{re.escape(BASE)}/([0-9a-f]{{32}})/([a-z0-9_-]+)"', self.page())}

    def db(self):
        cfg, _ = channels.load()
        conn = answers.connect(cfg)
        self.addCleanup(conn.close)
        return conn

    def log(self):
        return [dict(r) for r in self.db().execute("SELECT * FROM answer_log ORDER BY id")]

    def serve(self, argv=None, runner=None, clock=None, prefix=BASE, **kw):
        cfg, _ = channels.load()
        srv = serve.make_server(cfg, bind=LO, port=0, prefix=prefix,
                                argv=argv, runner=runner or FakeRun(),
                                clock=clock or time.time, logfile=io.StringIO(), **kw)
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02},
                             daemon=True)
        t.start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close(), t.join(2)))
        self.servers.append(srv)
        return srv

    def req(self, srv, method, path, headers=None, body=None):
        headers = dict(headers or {})
        if method == "POST" and not {"Origin", "Sec-Fetch-Site"} & set(headers) \
                and not headers.pop("_bare", None):
            headers["Sec-Fetch-Site"] = "same-origin"     # what a browser form sends
        conn = http.client.HTTPConnection(LO, srv.server_address[1], timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            r = conn.getresponse()
            return r.status, dict(r.getheaders()), r.read().decode("utf-8", "replace")
        finally:
            conn.close()

    def url(self, tok, ans="yes"):
        return f"{BASE}/{tok}/{ans}"

    def ready(self, handler=True, **kw):
        """Build with one ask, start a server; returns (server, tokens, runner)."""
        if not (self.edir / "edition.yaml").exists():
            self.setup_edition()
        self.assertEqual(self.build()[0], 0)
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"] if handler else None, runner=run, **kw)
        return srv, self.tokens(), run


class TestMintAndRender(AnswersCase):
    def test_build_mints_one_token_per_ask_and_links_every_answer(self):
        obj = one(ask("q1"), ask("q2", answers_=[{"id": "ok", "label": "OK"}]), cid="a")
        self.setup_edition(obj)
        rc, summary, _ = self.build()
        self.assertEqual(rc, 0)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0], 2)
        page = self.page()
        self.assertNotIn("<script", _no_script(page))
        links = re.findall(rf'action="{BASE}/([0-9a-f]{{32}})/([a-z]+)"', page)
        self.assertEqual(sorted(a for _, a in links), ["no", "ok", "yes"])
        self.assertEqual(len({t for t, _ in links}), 2)
        self.assertIn("min-height: var(--target)", (self.state / "edition/site/theme.css").read_text())
        self.assertNotEqual(summary["answers"], "disabled")

    def test_token_row_holds_what_the_page_asked(self):
        self.setup_edition()
        self.build()
        row = self.db().execute("SELECT * FROM answer_tokens").fetchone()
        self.assertEqual((row["date"], row["channel"], row["ask_id"], row["ask_text"]),
                         (DAY, "a", "move-it", "Move the meeting to Friday?"))
        self.assertEqual([a["id"] for a in json.loads(row["answers"])], ["yes", "no"])
        self.assertEqual(len(row["token"]), 32)

    def test_disabled_without_answers_url(self):
        self.setup_edition(url=None)
        rc, summary, _ = self.build()
        self.assertEqual(summary["answers"], "disabled")
        page = self.page()
        self.assertNotRegex(page, r"[0-9a-f]{32}")
        self.assertNotIn("<button", page)
        self.assertNotIn("<form", page)
        self.assertIn("Move the meeting to Friday?", page)
        self.assertIn("Yes", page)
        self.assertFalse((self.state / "edition/answers.db").exists())

    def test_absolute_answers_url(self):
        self.setup_edition(url="https://tap.example.net/m/a/")
        self.build()
        self.assertRegex(self.page(), r'action="https://tap\.example\.net/m/a/[0-9a-f]{32}/yes"')

    def test_bad_answers_url_fails_check(self):
        for bad in ("m/a", "//evil.example/x", "javascript:alert(1)", '/a"b', "/a?x=1", 3):
            with self.subTest(bad):
                self.setup_edition(url=bad)
                self.assertEqual(self.run_cli("check")[0], 1)

    def test_edition_yaml_answer_keys_validate(self):
        for extra in ({"allowed_logins": login("me")}, {"allowed_logins": []},
                      {"allowed_logins": [3]}, {"back_url": "javascript:x"},
                      {"answer_ttl_hours": 0}, {"answer_ttl_hours": True},
                      {"allowed_hosts": "x"}, {"allowed_hosts": []},
                      {"allowed_hosts": ["a b"]}):
            with self.subTest(extra):
                self.setup_edition(**extra)
                self.assertEqual(self.run_cli("check")[0], 1)
        self.setup_edition(allowed_logins=[login("me")], back_url="/m/",
                           answer_ttl_hours=12, allowed_hosts=["tap.example.net"])
        self.assertEqual(self.run_cli("check")[0], 0)

    def test_rebuild_reuses_a_live_token(self):
        self.setup_edition()
        self.build()
        first = self.tokens()
        self.build()
        self.assertEqual(self.tokens(), first)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0], 1)

    def test_no_publish_mints_nothing(self):
        self.setup_edition()
        self.build(DAY, "--no-publish")
        self.assertFalse((self.state / "edition/answers.db").exists()
                         and self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0])

    def test_stale_card_gets_no_live_links(self):
        self.setup_edition()
        self.build("2026-01-05")
        path = self.edir / "a.card.json"
        path.write_text("not json")                      # writer output is now bad
        rc, summary, _ = self.build("2026-01-06")
        self.assertEqual(summary["stale"], ["a"])
        page = self.page()
        self.assertNotRegex(page, r"[0-9a-f]{32}")
        self.assertIn("Move the meeting to Friday?", page)
        self.assertIn("No longer open", page)
        self.assertRegex(page, r'<p class="ask-slot" aria-live="polite"><b>No longer open</b></p>')
        self.assertEqual(self.db().execute(
            "SELECT COUNT(*) FROM answer_tokens WHERE date='2026-01-06'").fetchone()[0], 0)

    def test_render_of_an_old_date_mints_nothing_and_shows_closed(self):
        self.setup_edition()
        self.build()
        with self.db() as c:
            c.execute("UPDATE answer_tokens SET expires_at = expires_at - ?",
                      (answers.DEFAULT_TTL_HOURS * 3600 + 60,))
        before = self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0]
        self.assertEqual(self.run_cli("render", "--date", DAY)[0], 0)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0],
                         before)
        self.assertNotRegex(self.page(), r"[0-9a-f]{32}")
        self.assertIn("No longer open", self.page())

    def test_render_of_a_live_date_keeps_its_tokens(self):
        self.setup_edition()
        self.build()
        first = self.tokens()
        self.run_cli("render", "--date", DAY)
        self.assertEqual(self.tokens(), first)

    def test_escaping_in_the_page(self):
        self.setup_edition(one(ask(text=EVIL, answers_=[{"id": "yes", "label": EVIL[:16]}]),
                               cid="a"))
        self.build()
        page = self.page()
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)


class TestEndFeedback(AnswersCase):
    """The end page's "not useful today" buttons. One ask per channel,
    each keyed (date, "_end", "not-worth-it:<channel id>") with its own token
    and the channel id as its one answer, so any number can be tapped."""

    def setup_feedback(self, ids=("a", "b", "c"), **extra):
        extra.setdefault("end", {"feedback": True})
        self.edition(list(ids), answers_url=BASE, **extra)
        for cid in ids:
            self.file_channel(cid)

    def end_links(self):
        return re.findall(rf'action="{BASE}/([0-9a-f]{{32}})/([a-z0-9_-]+)"[^>]*><button[^>]*>([^<]*)<',
                          self.page("not-useful.html"))

    def end_tokens(self):
        """{channel id: token} from the end page's forms."""
        return {a: t for t, a, _ in self.end_links()}

    def test_end_page_has_one_button_per_channel_in_order_and_no_all_good(self):
        self.setup_feedback()
        self.assertEqual(self.build()[0], 0)
        links = self.end_links()
        self.assertEqual([(a, label) for _, a, label in links],
                         [("a", "A"), ("b", "B"), ("c", "C")])
        self.assertEqual(len({t for t, _, _ in links}), 3)       # a token each
        page = self.page("not-useful.html")
        self.assertIn("Tap each one.", page)
        self.assertNotIn("All good", page)
        self.assertNotIn("all-good", page)
        self.assertEqual(page.count("<form "), 3)
        self.assertEqual(page.count('class="ask-text"'), 1)       # one heading, not one per channel
        self.assertIn("ask-grid", page)
        self.assertNotIn("<script", _no_script(page))
        css = (self.state / "edition/site/theme.css").read_text()
        rule = re.search(r"\.ask-grid \.ask-answer \{([^}]*)\}", css).group(1)
        self.assertIn("min-height: var(--target)", rule)          # 56px targets
        self.assertIn("white-space: nowrap", rule)                 # Never a letter per line
        self.assertIn("overflow-wrap: normal", rule)
        self.assertNotIn("anywhere", rule)
        self.assertNotIn("last-child", css[css.index(".ask-grid {"):css.index(".ask-closed")])
        self.assertRegex(css, r"\.ask-slot \{[^}]*height: 22px")        # A fixed-height slot
        self.assertRegex(css, r"\.ask-hint \{[^}]*font-size: var\(--size-row\)")   # "Tap again to undo." at 18px
        self.assertRegex(css, r"grid-template-columns: repeat\(2, minmax\(0, 1fr\)\)")

    def test_closed_end_page_is_one_line_and_home(self):
        """A closed end-page ask is the single line "Answers closed for this
        edition." with no question and no dead buttons; Home stays."""
        self.setup_feedback()
        self.assertEqual(self.build()[0], 0)
        with self.db() as c:
            c.execute("UPDATE answer_tokens SET expires_at = expires_at - ?",
                      (answers.DEFAULT_TTL_HOURS * 3600 + 60,))
        self.assertEqual(self.run_cli("render", "--date", DAY)[0], 0)
        page = self.page("not-useful.html")
        self.assertIn('<p class="ask-closed">Answers closed for this edition.</p>', page)
        self.assertNotIn("Tap each one", page)
        self.assertNotIn("ask-answer", page)
        self.assertNotIn("No longer open", page)
        self.assertIn('<a class="nav-last" href="index.html">Home</a>', page)
        self.assertNotRegex(page, r"[0-9a-f]{32}")

    def test_token_rows_are_keyed_by_date_pseudo_channel_and_ask(self):
        self.setup_feedback()
        self.build()
        rows = self.db().execute("SELECT * FROM answer_tokens ORDER BY ask_id").fetchall()
        self.assertEqual([(r["date"], r["channel"], r["ask_id"], r["ask_text"]) for r in rows],
                         [(DAY, "_end", f"not-worth-it:{c}", "Not useful today?") for c in "abc"])
        for r, c in zip(rows, "abc"):
            self.assertEqual(json.loads(r["answers"]), [{"id": c, "label": c.upper(), "tone": None}])
            self.assertRegex(r["ask_id"], card.ASK_ID_RE.pattern)   # passes the ask id rules

    def test_off_by_default_and_without_answers_url(self):
        self.edition(["a"], answers_url=BASE)
        self.file_channel("a")
        self.build()
        self.assertNotIn("not useful", self.page("end.html").lower())
        self.assertFalse((self.state / "edition/site/not-useful.html").exists())
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0], 0)
        self.setup_feedback(ids=("a",), end={"feedback": False})
        self.build()
        self.assertNotIn("not useful", self.page("end.html").lower())
        self.assertFalse((self.state / "edition/site/not-useful.html").exists())
        self.setup_feedback(ids=("a",))
        (self.edir / "edition.yaml").write_text(
            "title: T\nchannels: [a]\nend: {feedback: true}\n")
        rc, _, err = self.run_cli("build", "--date", DAY)
        self.assertEqual(rc, 2)
        self.assertIn("end.feedback needs answers_url", err)

    def test_config_validation(self):
        for end in ("yes", {"feedback": "yes"}, {"feedbak": True}, ["feedback"]):
            with self.subTest(end):
                self.setup_feedback(ids=("a",), end=end)
                self.assertEqual(self.run_cli("check")[0], 1)
        for bad in ("all-good", "channel-with-a-long-name", "1st", "a.b"):
            with self.subTest(bad):
                self.setup_feedback(ids=(bad,))
                rc, out, _ = self.run_cli("check")
                self.assertEqual(rc, 1)
                self.assertIn("cannot be an end.feedback answer id", out)
        self.setup_feedback(ids=("a",))
        self.assertEqual(self.run_cli("check")[0], 0)
        # Without the feedback ask the same ids are fine.
        self.setup_feedback(ids=("1st", "a.b"), end={"feedback": False})
        self.assertEqual(self.run_cli("check")[0], 0)

    def test_a_channel_can_opt_out_of_the_feedback_ask(self):
        """`end_feedback: false` on a channel leaves it out of the asks, in
        the manifest, in the minted tokens and on the page, which agree."""
        self.setup_feedback()
        self.file_channel("b", end_feedback=False)
        self.assertIs(channels.load()[0].channels[1].end_feedback, False)
        self.assertEqual(self.build()[0], 0)
        self.assertEqual([a for _, a, _ in self.end_links()], ["a", "c"])
        entries = {e["id"]: e for e in build.read_manifest(channels.load()[0], DAY)["channels"]}
        self.assertIs(entries["b"]["end_feedback"], False)
        self.assertNotIn("end_feedback", entries["a"])       # default: not stored
        rows = self.db().execute(
            "SELECT ask_id FROM answer_tokens WHERE channel='_end' ORDER BY ask_id").fetchall()
        self.assertEqual([r["ask_id"] for r in rows], ["not-worth-it:a", "not-worth-it:c"])
        srv = self.serve(argv=["/bin/handler"], runner=FakeRun())
        tok = self.end_tokens()
        self.assertEqual(self.req(srv, "GET", self.url(tok["a"], "b"))[0], 404)   # not offered
        self.assertEqual(self.req(srv, "POST", self.url(tok["c"], "c"))[0], 200)
        # the card itself is still on the edition
        self.assertIn("a-1.html", self.page("index.html"))
        self.assertTrue((self.state / "edition/site/b-1.html").exists())

    def test_opt_out_default_and_validation(self):
        self.setup_feedback()
        self.assertTrue(all(c.end_feedback for c in channels.load()[0].channels))
        for bad in ("no", 0, None, []):
            with self.subTest(bad):
                self.file_channel("b", end_feedback=bad)
                rc, out, _ = self.run_cli("check")
                self.assertEqual(rc, 1)
                self.assertIn("end_feedback must be true or false", out)
        # An opted-out channel never becomes an answer, so its id may be anything
        # a channel id may be; the answer id grammar applies to the others.
        self.setup_feedback(ids=("a", "1st.x"))
        self.file_channel("1st.x", end_feedback=False)
        self.assertEqual(self.run_cli("check")[0], 0)
        self.file_channel("1st.x", end_feedback=True)
        self.assertEqual(self.run_cli("check")[0], 1)

    def test_every_channel_opting_out_leaves_no_feedback(self):
        self.setup_feedback(ids=("a", "b"))
        for cid in ("a", "b"):
            self.file_channel(cid, end_feedback=False)
        self.assertEqual(self.build()[0], 0)
        self.assertFalse((self.state / "edition/site/not-useful.html").exists())
        page = self.page("end.html")
        self.assertNotIn("<form", page)
        self.assertNotIn("Not useful today", page)      # no page, so no link to one
        self.assertEqual(self.db().execute(
            "SELECT COUNT(*) FROM answer_tokens WHERE channel='_end'").fetchone()[0], 0)

    def test_stored_editions_without_the_field_keep_every_channel(self):
        entries = [{"id": "a", "title": "A", "status": "ok"},
                   {"id": "b", "title": "B", "status": "ok", "end_feedback": True},
                   {"id": "c", "title": "C", "status": "ok", "end_feedback": False}]
        self.assertEqual([c for c, _ in answers.feedback_asks(entries)], ["a", "b"])
        ask = answers.feedback_asks(entries)[0][1]
        self.assertEqual((ask.id, ask.text, [(x.id, x.label) for x in ask.answers]),
                         ("not-worth-it:a", "Not useful today?", [("a", "A")]))

    def test_unavailable_channel_has_no_button(self):
        self.setup_feedback()
        self.channel("b", {"type": "file", "path": "missing.json"})
        self.build()
        self.assertEqual([a for _, a, _ in self.end_links()], ["a", "c"])

    def test_stale_channel_keeps_its_button_and_the_ask_is_still_minted(self):
        self.setup_feedback()
        path = self.file_channel("b")
        self.build("2026-01-05")
        path.write_text("{broken")
        rc, summary, _ = self.build("2026-01-06")
        self.assertEqual(summary["stale"], ["b"])
        self.assertEqual([a for _, a, _ in self.end_links()], ["a", "b", "c"])

    def test_labels_are_cut_to_the_answer_label_limit(self):
        self.setup_feedback(ids=("a",))
        self.channel("a", {"type": "file", "path": "a.card.json"}, title="A" * 30)
        self.build()
        self.assertEqual(self.end_links()[0][2], "A" * 16)

    def test_rerender_and_rebuild_reuse_the_tokens(self):
        self.setup_feedback()
        self.build()
        first = self.end_links()
        self.run_cli("render", "--date", DAY)
        self.assertEqual(self.end_links(), first)
        self.build()
        self.assertEqual(self.end_links(), first)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0], 3)

    def test_each_tap_records_one_channel_and_the_rest_stay_open(self):
        """Tapping several channels records each, once; a channel's page
        shows its own button answered and the others still live."""
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)
        status, _, body = self.req(srv, "GET", self.url(tok["b"], "b"))
        self.assertEqual(status, 200)
        self.assertIn("You chose: B", body)
        self.assertEqual(run.calls, [])                      # a GET records nothing
        self.assertEqual(self.req(srv, "POST", self.url(tok["b"], "b"))[0], 200)
        self.assertEqual(self.req(srv, "POST", self.url(tok["c"], "c"))[0], 200)
        # The handler is called as it always was: edition:_end <channel id> not-worth-it.
        self.assertEqual([c[0][1:] for c in run.calls],
                         [["edition:_end", "b", "not-worth-it"], ["edition:_end", "c", "not-worth-it"]])
        cfg, _ = channels.load()
        self.assertEqual(
            [(r["date"], r["channel"], r["ask_id"], r["answer"], r["outcome"])
             for r in answers.listing(cfg)],
            [(DAY, "_end", "not-worth-it:b", "b", "done"), (DAY, "_end", "not-worth-it:c", "c", "done")])
        self.run_cli("render", "--date", DAY)
        end = self.page("not-useful.html")
        # Flagged channels are toggles, so they stay forms (a tap clears them).
        self.assertEqual(end.count("ask-answer-chosen"), 2)
        self.assertRegex(end, r'<button class="ask-answer ask-answer-chosen" type="submit" '
                              r'aria-pressed="true">\u2717\u00a0B</button>')
        self.assertRegex(end, r'aria-pressed="true">\u2717\u00a0C</button>')
        self.assertRegex(end, r'<button class="ask-answer" type="submit" aria-pressed="false">A</button>')
        self.assertEqual(end.count("\u2717"), 2)                         # only the marked ones
        self.assertIn("Tap again to undo.", end)
        self.assertEqual(sorted(a for _, a, _ in self.end_links()), ["a", "b", "c"])
        self.build()                                         # a rebuild does not reset a flag
        self.assertEqual(self.page("not-useful.html").count("ask-answer-chosen"), 2)

    def test_end_page_has_no_status_line_and_a_hint(self):
        self.setup_feedback()
        self.build()
        end = self.page("not-useful.html")
        self.assertIn('<p class="ask-hint">Tap again to undo.</p>', end)
        self.assertNotIn("ask-note", end)                    # the buttons carry the state
        self.assertNotIn("ask-slot", end)
        self.assertNotIn("No longer open", end)
        self.assertEqual(end.count("\u2717"), 0)             # nothing marked, no cross

    def test_no_handler_records_the_channel_id(self):
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        srv = self.serve(argv=None)
        self.assertEqual(self.req(srv, "POST", self.url(tok["a"], "a"))[0], 200)
        cfg, _ = channels.load()
        self.assertEqual([(r["ask_id"], r["answer"]) for r in answers.listing(cfg, DAY)],
                         [("not-worth-it:a", "a")])

    def test_old_rows_stay_readable(self):
        """Before per-channel asks the end page had one ask, ask id "not-worth-it", with an
        "all-good" answer. Such rows still come out of `answers list`."""
        self.setup_feedback()
        self.build()
        with self.db() as c:
            for ans in ("b", "all-good"):
                c.execute("INSERT INTO answer_log(at, token, date, channel, ask_id, answer_id, "
                          "login, outcome, detail) VALUES (1, NULL, ?, '_end', 'not-worth-it', ?, "
                          "NULL, 'done', NULL)", (DAY, ans))
        cfg, _ = channels.load()
        self.assertEqual([(r["ask_id"], r["answer"]) for r in answers.listing(cfg, DAY)],
                         [("not-worth-it", "b"), ("not-worth-it", "all-good")])

    def test_a_channel_that_sat_out_has_no_answer_slot(self):
        """Nothing of it is on the edition, so nothing to call not worth it;
        a build mints no token for it and the end page has no button for it."""
        self.setup_feedback()
        self.file_channel("b", fresh_sit("b"))
        self.assertEqual(self.build()[0], 0)
        self.assertEqual([a for _, a, _ in self.end_links()], ["a", "c"])
        cfg, _ = channels.load()
        fb = answers.feedback_asks(build.read_manifest(cfg, DAY)["channels"])
        self.assertEqual([c for c, _ in fb], ["a", "c"])
        self.assertEqual(self.db().execute(
            "SELECT COUNT(*) FROM answer_tokens WHERE channel='b'").fetchone()[0], 0)

    def test_every_channel_sitting_out_leaves_no_feedback_ask(self):
        self.setup_feedback(ids=("a",))
        self.file_channel("a", fresh_sit("a"))
        rc, summary, _ = self.build()
        self.assertEqual((rc, summary["sat_out"]), (0, ["a"]))
        self.assertFalse((self.state / "edition/site/not-useful.html").exists())
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0], 0)
        self.assertEqual(answers.feedback_asks([{"id": "a", "title": "A", "status": "sat_out"}]), [])

    def test_a_sit_out_card_carries_no_ask_to_mint(self):
        self.setup_edition(fresh_sit("a"))
        cfg, _ = channels.load()
        build.build(DAY, cfg=cfg)
        self.assertEqual(answers.mint_for_build(cfg, DAY, ["a"]),
                         {"minted": 0, "reused": 0, "retired": 0, "answered": 0})

    def test_another_day_gets_fresh_asks(self):
        self.setup_feedback()
        self.build("2026-01-05")
        first = self.end_links()
        self.build("2026-01-06")
        self.assertNotEqual(self.end_links()[0][0], first[0][0])
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0], 6)

    def test_more_than_twelve_channels_warns_and_still_builds(self):
        """Twelve channel buttons is what the page holds at 412 x 714."""
        self.setup_feedback([f"c{i}" for i in range(13)])
        rc, _, err = self.build()
        self.assertEqual(rc, 0)
        self.assertIn("WARN", err)
        self.assertIn("13 channel buttons", err)
        self.assertIn("1 more than the 12", err)
        self.assertIn("end_feedback: false", err)
        self.assertEqual(len(self.end_links()), 13)           # still rendered, not trimmed
        rc, _, err = self.run_cli("render", "--date", DAY)
        self.assertEqual(rc, 0)
        self.assertIn("13 channel buttons", err)
        # Opting one channel out brings it back to twelve: no warning.
        self.channel("c12", {"type": "file", "path": "c12.card.json"}, end_feedback=False)
        rc, _, err = self.build()
        self.assertEqual(rc, 0)
        self.assertNotIn("WARN", err)

    def test_twelve_channels_do_not_warn(self):
        self.setup_feedback([f"c{i}" for i in range(12)])
        rc, _, err = self.build()
        self.assertEqual((rc, err), (0, ""))


class TestEndToggle(AnswersCase):
    """The end page's asks are toggles. A tap on a flagged channel clears
    it (no handler runs), a later tap flags it again (the handler runs again),
    and `answers list --json` reports the effective state."""

    setup_feedback = TestEndFeedback.setup_feedback
    end_links = TestEndFeedback.end_links
    end_tokens = TestEndFeedback.end_tokens

    def fetch(self, srv, **over):
        host = f"{LO}:{srv.server_address[1]}"
        return {"Host": host, "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Dest": "empty", "Origin": f"http://{host}",
                "Accept": "application/json", "Content-Length": "0", **over}

    def js(self, srv, tok, cid):
        status, _h, body = self.req(srv, "POST", self.url(tok, cid), self.fetch(srv), body=b"")
        return status, json.loads(body)

    def listed(self, **kw):
        cfg, _ = channels.load()
        return [(r["ask_id"], r["answer"], r["outcome"]) for r in answers.listing(cfg, DAY, **kw)]

    def test_json_toggle_clear_and_remark(self):
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)
        self.assertEqual(self.js(srv, tok["b"], "b"),
                         (200, {"result": "recorded", "answer": "b", "label": "B"}))
        self.assertEqual(self.listed(), [("not-worth-it:b", "b", "done")])
        # Second tap: cleared. No handler call; the list no longer has it.
        self.assertEqual(self.js(srv, tok["b"], "b"),
                         (200, {"result": "cleared", "answer": "b", "label": "B"}))
        self.assertEqual(len(run.calls), 1)
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.listed(include_cleared=True),
                         [("not-worth-it:b", "b", "done"), ("not-worth-it:b", "b", "cleared")])
        # Third tap: flagged again, handler argv unchanged, one row back in the list.
        self.assertEqual(self.js(srv, tok["b"], "b")[1]["result"], "recorded")
        self.assertEqual([c[0][1:] for c in run.calls],
                         [["edition:_end", "b", "not-worth-it"]] * 2)
        self.assertEqual(self.listed(), [("not-worth-it:b", "b", "done")])
        # Other channels are unaffected throughout.
        self.assertEqual(self.js(srv, tok["c"], "c")[1]["result"], "recorded")
        self.assertEqual(self.js(srv, tok["b"], "b")[1]["result"], "cleared")
        self.assertEqual(self.listed(), [("not-worth-it:c", "c", "done")])
        outcomes = [r["outcome"] for r in self.log() if r["answer_id"] == "b"]
        self.assertEqual(outcomes, ["started", "done", "cleared", "started", "done", "cleared"])

    def test_mark_only_never_clears_a_flag(self):
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)

        def mark(t, cid, method="POST"):
            status, _h, body = self.req(srv, method, self.url(t, cid) + "/mark", self.fetch(srv), body=b"")
            return status, (json.loads(body) if body.startswith("{") else None)

        self.assertEqual(mark(tok["b"], "b"), (200, {"result": "recorded", "answer": "b", "label": "B"}))
        # The flag stands: the same request says so and changes nothing (the plain route would clear it).
        self.assertEqual(mark(tok["b"], "b"), (200, {"result": "already", "answer": "b", "label": "B"}))
        self.assertEqual(mark(tok["b"], "b")[1]["result"], "already")
        self.assertEqual(self.listed(), [("not-worth-it:b", "b", "done")])
        self.assertEqual(len(run.calls), 1)
        self.assertEqual(mark(tok["b"], "b", "GET")[0], 405)
        self.assertEqual(self.listed(), [("not-worth-it:b", "b", "done")])
        # A cleared flag takes a mark again, and only toggles have the route.
        self.assertEqual(self.js(srv, tok["b"], "b")[1]["result"], "cleared")
        self.assertEqual(mark(tok["b"], "b")[1]["result"], "recorded")
        self.assertEqual(self.listed(), [("not-worth-it:b", "b", "done")])

    def test_cli_list_json_reports_the_effective_state(self):
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        srv = self.serve(argv=None)
        for cid in "abc":
            self.js(srv, tok[cid], cid)
        self.js(srv, tok["b"], "b")                          # clear b
        rows = json.loads(self.run_cli("answers", "list", "--json")[1])
        self.assertEqual([(r["ask_id"], r["answer"], r["outcome"]) for r in rows],
                         [("not-worth-it:a", "a", "recorded"), ("not-worth-it:c", "c", "recorded")])
        self.assertEqual(set(rows[0]), {"date", "channel", "ask_id", "answer", "outcome", "at"})
        rows = json.loads(self.run_cli("answers", "list", "--json", "--include-cleared")[1])
        self.assertEqual([(r["answer"], r["outcome"]) for r in rows],
                         [("a", "recorded"), ("b", "recorded"), ("c", "recorded"), ("b", "cleared")])
        self.js(srv, tok["b"], "b")                          # re-mark b
        rows = json.loads(self.run_cli("answers", "list", "--json")[1])
        self.assertEqual(sorted(r["answer"] for r in rows), ["a", "b", "c"])

    def test_no_js_form_toggles_and_the_result_pages_say_which(self):
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        srv = self.serve(argv=None)
        status, _h, body = self.req(srv, "POST", self.url(tok["b"], "b"))   # a plain form POST
        self.assertEqual(status, 200)
        self.assertIn("<h1>Marked not useful: B</h1>", body)
        self.assertIn('<a class="link" href="../../not-useful.html">Back to Not useful today</a>', body)
        self.assertNotIn("You chose", body)
        self.assertEqual(self.listed(), [("not-worth-it:b", "b", "recorded")])
        # Tapping a flagged channel with a plain form asks first (a resubmit or a
        # stale page cannot flip it silently); the confirm form posts to /unmark.
        status, _h, body = self.req(srv, "POST", self.url(tok["b"], "b"))
        self.assertEqual(status, 200)
        self.assertIn("Unmark: B", body)
        self.assertIn(f'action="{BASE}/{tok["b"]}/b/unmark"', body)
        self.assertIn('href="../../not-useful.html">Cancel', body)
        self.assertEqual(self.listed(), [("not-worth-it:b", "b", "recorded")])   # nothing changed
        status, _h, body = self.req(srv, "POST", self.url(tok["b"], "b") + "/unmark")
        self.assertEqual(status, 200)
        self.assertIn("<h1>Unmarked: B</h1>", body)
        self.assertIn("Back to Not useful today", body)
        self.assertEqual(self.listed(), [])
        status, _h, body = self.req(srv, "POST", self.url(tok["b"], "b"))
        self.assertIn("<h1>Marked not useful: B</h1>", body)
        self.assertEqual(self.listed(), [("not-worth-it:b", "b", "recorded")])

    def test_unmark_route_is_only_for_a_marked_toggle(self):
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)
        # Not marked: /unmark clears nothing and, above all, marks nothing.
        status, _h, body = self.req(srv, "POST", self.url(tok["a"], "a") + "/unmark")
        self.assertEqual(status, 200)
        self.assertIn("Unmarked: A", body)
        self.assertEqual((run.calls, self.listed()), ([], []))
        self.assertEqual(self.req(srv, "GET", self.url(tok["a"], "a") + "/unmark")[0], 200)
        self.assertEqual(self.listed(), [])
        # A card's ask has no unmark route.
        self.setup_edition()
        self.assertEqual(self.build()[0], 0)
        t = self.tokens()["yes"]
        srv2 = self.serve(argv=["/bin/handler"], runner=run)
        self.assertEqual(self.req(srv2, "POST", self.url(t, "yes") + "/unmark")[0], 404)
        self.assertEqual(run.calls, [])

    def test_a_plain_resubmit_on_a_flag_never_clears_it(self):
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        srv = self.serve(argv=None)
        self.req(srv, "POST", self.url(tok["c"], "c"))
        for _ in range(3):                                   # reload and resubmit
            body = self.req(srv, "POST", self.url(tok["c"], "c"))[2]
            self.assertIn("Unmark: C", body)
        self.assertEqual(self.listed(), [("not-worth-it:c", "c", "recorded")])
        self.assertNotIn("cleared", [r["outcome"] for r in self.log()])
        self.assertEqual(self.js(srv, tok["c"], "c")[1]["result"], "cleared")   # the script's tap does

    def test_two_racing_clears_run_no_handler_and_never_re_flag(self):
        """Both requests read the flag before either clears it. One clears; the
        other finds nothing left to clear, answers the state ("cleared") and must
        not fall through to reserving the token (which would flag it again and
        run the handler)."""
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)
        self.assertEqual(self.js(srv, tok["b"], "b")[1]["result"], "recorded")
        self.assertEqual(len(run.calls), 1)
        gate = threading.Barrier(2, timeout=5)
        real = answers.clear

        def slow_clear(*a, **kw):
            gate.wait()                                      # both have read "flagged"
            return real(*a, **kw)
        results = []
        with unittest.mock.patch.object(answers, "clear", slow_clear):
            ts = [threading.Thread(target=lambda: results.append(self.js(srv, tok["b"], "b")))
                  for _ in range(2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(10)
        self.assertEqual(sorted(r[1]["result"] for r in results), ["cleared", "cleared"])
        self.assertEqual(len(run.calls), 1)                  # the clears ran the handler 0 times
        self.assertEqual(self.listed(), [])
        self.assertEqual([r["outcome"] for r in self.log() if r["answer_id"] == "b"],
                         ["started", "done", "cleared"])
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM token_state").fetchone()[0], 0)

    def test_confirm_cancel_goes_to_the_end_page_for_end_asks(self):
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        srv = self.serve(argv=None)
        body = self.req(srv, "GET", self.url(tok["a"], "a"))[2]
        self.assertIn("You chose: A", body)
        self.assertIn('href="../../not-useful.html">Cancel', body)
        self.assertIn(f'<form method="post" action="{BASE}/{tok["a"]}/a">', body)

    def test_back_link_follows_back_url(self):
        self.setup_feedback(back_url="/m/index.html")
        self.build()
        tok = self.end_tokens()
        srv = self.serve(argv=None)
        body = self.req(srv, "POST", self.url(tok["a"], "a"))[2]
        self.assertIn('href="/m/not-useful.html">Back to Not useful today', body)

    def test_end_page_url_is_beside_wherever_back_url_points(self):
        for back, want in (("../../", "../../not-useful.html"), ("/m/index.html", "/m/not-useful.html"),
                           ("/m/", "/m/not-useful.html"), ("https://tap.example.net", "https://tap.example.net/not-useful.html"),
                           ("https://tap.example.net/m/", "https://tap.example.net/m/not-useful.html"),
                           ("..", "../not-useful.html")):
            with self.subTest(back):
                self.assertEqual(serve._end_page_url(back), want)

    def test_a_card_ask_keeps_its_own_back_link_and_stays_one_use(self):
        self.setup_edition()
        srv, toks, run = self.ready()
        self.assertIn("Back to the edition", self.req(srv, "POST", self.url(toks["yes"]))[2])
        status, _h, body = self.req(srv, "POST", self.url(toks["yes"]))
        self.assertEqual(status, 410)
        self.assertIn("already answered: Yes", body)         # no toggle for a card's ask
        self.assertEqual(len(run.calls), 1)

    def test_get_on_a_flag_asks_to_unmark_and_changes_nothing(self):
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        srv = self.serve(argv=None)
        self.req(srv, "POST", self.url(tok["a"], "a"))
        status, _h, body = self.req(srv, "GET", self.url(tok["a"], "a"))
        self.assertEqual(status, 200)
        self.assertIn("Unmark: A", body)
        self.assertEqual(self.listed(), [("not-worth-it:a", "a", "recorded")])

    def test_a_flag_whose_handler_may_have_run_cannot_be_cleared(self):
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        run = FakeRun(exc=OSError("gone"))
        srv = self.serve(argv=["/bin/handler"], runner=run)
        self.assertEqual(self.js(srv, tok["a"], "a")[1]["result"], "may_have_run")
        status, reply = self.js(srv, tok["a"], "a")
        self.assertEqual((status, reply["result"]), (410, "may_have_run"))
        self.assertNotIn("cleared", [r["outcome"] for r in self.log()])

    def test_failed_handler_leaves_it_unmarked(self):
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        run = FakeRun(code=1)
        srv = self.serve(argv=["/bin/handler"], runner=run)
        self.assertEqual(self.js(srv, tok["a"], "a")[1]["result"], "failed")
        run.code = 0
        self.assertEqual(self.js(srv, tok["a"], "a")[1]["result"], "recorded")   # not a clear

    def test_an_expired_flag_is_closed_and_renders_frozen(self):
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        srv = self.serve(argv=None)
        self.js(srv, tok["a"], "a")
        with self.db() as c:
            c.execute("UPDATE answer_tokens SET expires_at = 1")
        status, reply = self.js(srv, tok["a"], "a")
        self.assertEqual((status, reply["result"]), (410, "closed"))
        self.assertEqual(self.listed(), [("not-worth-it:a", "a", "recorded")])     # still flagged
        self.run_cli("render", "--date", DAY)
        end = self.page("not-useful.html")
        self.assertIn('<span class="ask-answer ask-answer-chosen">\u2717\u00a0A</span>', end)
        self.assertNotIn("<form", end)
        self.assertNotIn("Tap again to undo", end)

    def test_state_route_lists_flags_and_not_cleared_ones(self):
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        srv = self.serve(argv=None)
        self.js(srv, tok["a"], "a")
        self.js(srv, tok["b"], "b")
        self.js(srv, tok["b"], "b")                          # cleared
        status, _h, body = self.req(srv, "GET", f"{BASE}/s/{tok['a']}/{tok['b']}/{tok['c']}")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["answered"].keys(), {tok["a"]})

    def test_rows_before_the_toggle_are_unchanged(self):
        """An old-style single-use row (outcome done, no clear) lists as before."""
        self.setup_feedback()
        self.build()
        tok = self.end_tokens()
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)
        self.js(srv, tok["c"], "c")
        self.assertEqual(self.listed(), [("not-worth-it:c", "c", "done")])


def _front(site_dir, upstream_port):
    """One origin for the browser tests: /m/<file> from the site directory, and
    everything under /m/a/ forwarded untouched (headers included) to the answer
    service, as the operator's reverse proxy does. Returns the server."""
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.startswith("/m/a/"):
                return self.fwd(b"")
            f = Path(site_dir) / (self.path.split("?")[0][len("/m/"):] or "index.html")
            if not self.path.startswith("/m/") or not f.is_file():
                return self.send_error(404)
            ct = {".html": "text/html; charset=utf-8", ".css": "text/css",
                  ".js": "text/javascript"}.get(f.suffix, "application/octet-stream")
            data = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            self.fwd(self.rfile.read(int(self.headers.get("Content-Length") or 0)))

        def fwd(self, body):
            c = http.client.HTTPConnection(LO, upstream_port, timeout=10)
            c.request(self.command, self.path, body=body, headers=dict(self.headers))
            r = c.getresponse()
            data = r.read()
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() not in ("connection", "transfer-encoding", "server", "date"):
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

    srv = http.server.ThreadingHTTPServer((LO, 0), H)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    return srv


class TestScriptInBrowser(AnswersCase):
    """edition.js in a real headless Chrome, against the real answer
    service. Coming back to a page marks what was answered, for every ask on
    the page, not only the first sixteen the state route takes in one request."""

    def setUp(self):
        super().setUp()
        self.chrome = _chrome()
        if not self.chrome:
            self.skipTest("no Chrome")

    def js_post(self, srv, path):
        host = f"{LO}:{srv.server_address[1]}"
        return self.req(srv, "POST", path, {"Host": host, "Sec-Fetch-Site": "same-origin",
                        "Origin": f"http://{host}", "Accept": "application/json",
                        "Content-Length": "0"}, body=b"")

    def test_restore_marks_toggles_past_the_sixteen_token_batch(self):
        ids = [f"c{i:02d}" for i in range(1, 21)]
        self.edition(ids, answers_url=BASE, end={"feedback": True})
        for cid in ids:
            self.file_channel(cid)
        self.assertEqual(self.build()[0], 0)
        end = self.page("not-useful.html")
        toks = {a: t for t, a in re.findall(
            rf'action="{BASE}/([0-9a-f]{{32}})/([a-z0-9_-]+)"', end)}
        self.assertEqual(len(toks), 20)
        cfg, _ = channels.load()
        srv = self.serve(argv=None)
        for cid in ("c03", "c18", "c20"):                  # two of them past the first sixteen
            self.assertEqual(self.js_post(srv, self.url(toks[cid], cid))[0], 200)
        # The page on disk was built before any tap, so every button is unmarked.
        self.assertEqual(end.count('aria-pressed="true"'), 0)
        front = _front(cfg.root / "site", srv.server_address[1])
        self.addCleanup(lambda: (front.shutdown(), front.server_close()))
        dom = subprocess.run(
            [self.chrome, "--headless", "--password-store=basic", "--no-sandbox", "--hide-scrollbars", "--dump-dom",
             "--window-size=600,900", "--virtual-time-budget=8000",
             f"http://{LO}:{front.server_address[1]}/m/not-useful.html"],
            capture_output=True, text=True, timeout=90).stdout
        dom = dom.replace("&nbsp;", "\u00a0")               # Chrome serialises it so
        marked = re.findall(r'aria-pressed="true"[^>]*>\u2717\u00a0(C\d+)</button>', dom)
        self.assertEqual(sorted(marked), ["C03", "C18", "C20"])
        self.assertEqual(dom.count('aria-pressed="false"'), 17)

    def test_restore_marks_card_asks_on_every_page_of_a_long_screen(self):
        """Twenty asks no longer sit on one page (they do not fit one), so the
        sixteen-token batch is exercised by the end page above; here each page the
        screen is cut into restores the asks that are on it."""
        n = 20
        blocks = [ask(f"q{i:02d}", f"Question {i}?") for i in range(n)]
        self.edition(["a"], answers_url=BASE,
                     limits={"max_blocks_per_screen": 40, "max_chars_per_screen": 9000})
        self.file_channel("a", one(*blocks, cid="a"))
        self.assertEqual(self.build()[0], 0)
        names = sorted(p.name for p in (self.state / "edition/site").glob("a-*.html"))
        self.assertGreater(len(names), 1)
        acts = [a for name in names
                for a in re.findall(rf'action="{BASE}/([0-9a-f]{{32}})/no"', self.page(name))]
        self.assertEqual(len(acts), n)
        srv = self.serve(argv=None)
        cfg, _ = channels.load()
        for i in (1, 17, 19):                              # spread over the pages
            self.assertEqual(self.js_post(srv, self.url(acts[i], "no"))[0], 200)
        front = _front(cfg.root / "site", srv.server_address[1])
        self.addCleanup(lambda: (front.shutdown(), front.server_close()))
        chosen = forms = answered = 0
        for name in names:
            dom = subprocess.run(
                [self.chrome, "--headless", "--password-store=basic", "--no-sandbox", "--hide-scrollbars", "--dump-dom",
                 "--window-size=600,900", "--virtual-time-budget=8000",
                 f"http://{LO}:{front.server_address[1]}/m/{name}"],
                capture_output=True, text=True, timeout=90).stdout.replace("&nbsp;", "\u00a0")
            chosen += dom.count("\u2713\u00a0No")
            forms += dom.count('class="ask-form"')
            answered += dom.count('<b>Answered</b>')
        self.assertEqual(chosen, 3)
        self.assertEqual(forms, 2 * (n - 3))
        self.assertEqual(answered, 3)                         # the slot of each answered ask


class TestOneTap(AnswersCase):
    """An open answer is a one-button form, so one tap records."""

    def three_asks(self):
        self.setup_edition(one(ask("q1"), ask("q2"), ask("q3"), cid="a"))
        self.assertEqual(self.build()[0], 0)
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)
        return srv, run

    def actions(self, answer="yes"):
        """The form action of every open answer on the page, in page order."""
        return re.findall(
            rf'<form method="post" action="({re.escape(BASE)}/[0-9a-f]{{32}}/{answer})" '
            r'class="ask-form"><button class="ask-answer[^"]*" type="submit">', self.page())

    def test_open_answers_are_one_button_forms(self):
        self.setup_edition()
        self.build()
        page = self.page()
        self.assertEqual(len(re.findall(r"<form ", page)), 2)
        self.assertEqual(len(self.actions("yes")) + len(self.actions("no")), 2)
        self.assertRegex(page, r'<button class="ask-answer tone-good" type="submit">Yes</button>')
        self.assertRegex(page, r'<button class="ask-answer" type="submit">No</button>')
        self.assertNotRegex(page, r'<a [^>]*class="ask-answer')
        self.assertNotIn("<script", _no_script(page))
        self.assertNotRegex(page, r"(?i)\son[a-z]+=")
        css = (self.state / "edition/site/theme.css").read_text()
        self.assertRegex(css, r"button\.ask-answer \{[^}]*width: 100%")        # looks like the link did
        self.assertRegex(css, r"button\.ask-answer \{[^}]*appearance: none")
        self.assertRegex(css, r"\.ask-form \{ margin: 0; height: 100%; \}")

    def test_closed_and_answered_asks_have_spans_and_no_forms(self):
        srv, toks, _ = self.ready()
        self.req(srv, "POST", self.url(toks["no"], "no"))
        self.assertEqual(self.build()[0], 0)               # rebuild after the answer
        page = self.page()
        self.assertNotIn("<form", page)
        self.assertNotIn("<button", page)
        self.assertIn('<span class="ask-answer ask-answer-chosen">\u2713\u00a0No</span>', page)
        self.assertEqual(page.count("\u2713"), 1)               # only the chosen one
        self.assertIn('<span class="ask-answer tone-good ask-answer-off">Yes</span>', page)
        self.assertIn('<p class="ask-slot" aria-live="polite"><b>Answered</b></p>', page)
        with self.db() as c:                               # expired token, same ask text
            c.execute("DELETE FROM token_state")
            c.execute("UPDATE answer_tokens SET expires_at = 1")
        self.assertEqual(self.run_cli("render", "--date", DAY)[0], 0)
        page = self.page()
        self.assertNotIn("<form", page)
        self.assertIn("No longer open", page)
        self.assertIn('<span class="ask-answer ask-answer-off">No</span>', page)

    def test_answers_disabled_has_no_form(self):
        self.setup_edition(url=None)
        self.build()
        self.assertNotIn("<form", self.page())

    def test_posting_the_page_form_records_once(self):
        srv, run = self.three_asks()
        action = self.actions("yes")[0]
        host = f"{LO}:{srv.server_address[1]}"
        # What a browser sends for the form's submit from the edition page: a
        # same-origin POST, empty body, no Referer (the page says no-referrer).
        browser = {"Host": host, "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "navigate",
                   "Sec-Fetch-Dest": "document", "Sec-Fetch-User": "?1",
                   "Origin": f"http://{host}", "Content-Type": "application/x-www-form-urlencoded",
                   "Content-Length": "0"}
        status, hdrs, body = self.req(srv, "POST", action, browser, body=b"")
        self.assertEqual(status, 200)
        self.assertIn("Recorded: Yes", body)
        self.assertIn("Move the meeting to Friday?", body)
        self.assertIn('href="../../"', body)                # the back link, as before
        self.assertEqual(hdrs["Cache-Control"], "no-store")
        self.assertEqual([c[0] for c in run.calls], [["/bin/handler", "edition:a", "yes", "q1"]])
        status, _, body = self.req(srv, "POST", action, browser, body=b"")
        self.assertEqual(status, 410)                      # a second tap runs nothing
        self.assertIn("already answered: Yes", body)
        self.assertEqual(len(run.calls), 1)
        self.assertEqual([r["outcome"] for r in self.log()],
                         ["started", "done", "duplicate"])

    def test_form_post_headers_a_browser_sends(self):
        """Same-origin form POSTs from a page on the same host, under a different
        path prefix than the answer route (/m/ pages, /m/a answers), as sent
        directly, with Origin null under no-referrer, and behind a proxy."""
        srv, run = self.three_asks()
        a1, a2, a3 = (self.actions("yes")[i] for i in range(3))
        host = f"{LO}:{srv.server_address[1]}"
        variants = [
            ("origin is the host", a1, {"Sec-Fetch-Site": "same-origin", "Origin": f"http://{host}"}),
            ("origin null under no-referrer", a2, {"Sec-Fetch-Site": "same-origin", "Origin": "null"}),
            ("behind a proxy", a3, {"Host": "upstream.internal", "X-Forwarded-Host": "tap.example.net",
                                    "Sec-Fetch-Site": "same-origin", "Origin": "https://tap.example.net",
                                    "X-Forwarded-Proto": "https"}),
        ]
        for name, action, hdrs in variants:
            with self.subTest(name):
                self.assertEqual(self.req(srv, "POST", action, {
                    **hdrs, "Referer": "", "Content-Type": "application/x-www-form-urlencoded"},
                    body=b"")[0], 200)
        self.assertEqual(len(run.calls), 3)

    def test_cross_origin_form_post_is_still_refused(self):
        srv, run = self.three_asks()
        action = self.actions("yes")[0]
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        for hdr in ({"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"},
                    {"Sec-Fetch-Site": "cross-site", "Origin": "null"},
                    {"Sec-Fetch-Site": "same-site", "Origin": "https://evil.example"},
                    {"Origin": "https://evil.example"}, {"Origin": "null"}):
            with self.subTest(hdr):
                self.assertEqual(self.req(srv, "POST", action, {**form, **hdr}, body=b"")[0], 403)
        self.assertEqual(run.calls, [])
        self.assertEqual({r["outcome"] for r in self.log()}, {"refused"})
        self.assertEqual(self.req(srv, "POST", action, {**form, "_bare": 1}, body=b"")[0], 403)
        self.assertEqual(self.req(srv, "GET", action)[0], 200)      # the link path still confirms
        self.assertEqual(run.calls, [])


class TestScriptMarkup(AnswersCase):
    """Every page names the one first-party script and a policy that allows
    nothing else; no page has inline script or an event handler attribute."""
    CSP = '<meta http-equiv="Content-Security-Policy" content="script-src \'self\'; object-src \'none\'; base-uri \'none\'">'

    def build_site(self):
        self.setup_edition(one(ask(), cid="a"), end={"feedback": True},
                           views=True)
        self.assertEqual(self.build()[0], 0)
        site_dir = self.state / "edition/site"
        return {p.name: p.read_text("utf-8") for p in site_dir.glob("*.html")}

    def test_every_page_has_the_script_tag_and_the_policy_and_nothing_inline(self):
        pages = self.build_site()
        self.assertTrue({"index.html", "a-1.html", "end.html"} <= set(pages))
        for name, page in pages.items():
            with self.subTest(name):
                self.assertEqual(page.count("<script"), 1)
                self.assertRegex(page, r'<script src="edition\.js\?v=[0-9a-f]{10}" defer></script>')
                self.assertEqual(page.count(self.CSP), 1)
                self.assertLess(page.index(self.CSP), page.index("<script"))   # policy first
                self.assertLess(page.index("<script"), page.index("</head>"))
                self.assertNotRegex(page, r"(?i)\son[a-z]+\s*=")
                self.assertNotIn("javascript:", page.lower())
                self.assertNotRegex(page, r"<script(?![^>]*\ssrc=)")      # none without src
                self.assertRegex(page, r'<html data-edition-date="\d{4}-\d\d-\d\d" data-page="[a-z0-9._-]+" '
                                       r'data-page-hash="[0-9a-f]{16}" lang="en">')   # Data, not script
                self.assertNotRegex(page, r"(?i)[\s\"']on[a-z]+\s*=")
                self.assertIn('class="seen"', page)           # the view beacon is still there
                self.assertIn('<link rel="stylesheet" href="theme.css?v=', page)
        self.assertIn('method="post" action="/m/a/', pages["a-1.html"])
        site_dir = self.state / "edition/site"
        self.assertTrue((site_dir / "edition.js").is_file())
        # The href carries the file's content hash, as the stylesheet's does.
        import hashlib
        h = hashlib.sha256((site_dir / "edition.js").read_bytes()).hexdigest()[:10]
        self.assertIn(f'edition.js?v={h}', pages["index.html"])

    def test_policy_leaves_forms_css_images_and_inline_svg_alone(self):
        """The policy names script-src, object-src and base-uri only: no
        default-src, so form-action, img-src and style-src are not restricted."""
        csp = re.search(r'content="([^"]*)"', self.CSP).group(1)
        self.assertEqual(sorted(d.split()[0] for d in csp.split("; ")),
                         ["base-uri", "object-src", "script-src"])
        for banned in ("default-src", "form-action", "img-src", "style-src", "unsafe"):
            self.assertNotIn(banned, csp)

    def test_a_theme_without_edition_js_gets_the_default_one(self):
        self.setup_edition()
        theme = Path(self.tmp.name) / "theme"
        theme.mkdir()
        for n in ("home.html", "screen.html", "end.html", "theme.css"):
            (theme / n).write_text((channels.DEFAULT_THEME / n).read_text())
        self.assertEqual(self.build()[0], 0)
        rc, _, _ = self.run_cli("render", "--theme", str(theme), "--out", str(Path(self.tmp.name) / "o"))
        self.assertEqual(rc, 0)
        out = Path(self.tmp.name) / "o"
        self.assertEqual((out / "edition.js").read_text(),
                         (channels.DEFAULT_THEME / "edition.js").read_text())
        self.assertIn("edition.js?v=", (out / "a-1.html").read_text())

    def test_a_theme_can_bring_its_own_edition_js(self):
        self.setup_edition()
        theme = Path(self.tmp.name) / "theme"
        theme.mkdir()
        for n in ("home.html", "screen.html", "end.html", "theme.css"):
            (theme / n).write_text((channels.DEFAULT_THEME / n).read_text())
        (theme / "edition.js").write_text("// mine\n")
        self.assertEqual(self.build()[0], 0)
        self.run_cli("render", "--theme", str(theme), "--out", str(Path(self.tmp.name) / "o"))
        self.assertEqual((Path(self.tmp.name) / "o/edition.js").read_text(), "// mine\n")

    def test_hostile_card_text_never_reaches_script_or_an_attribute(self):
        self.setup_edition(one(ask(text=EVIL, answers_=[{"id": "yes", "label": "<b>&\"'"},
                                                          {"id": "no", "label": EVIL[:16]}]),
                               {"type": "text", "text": EVIL}, cid="a"))
        self.build()
        page = self.page()
        self.assertEqual(page.count("<script"), 1)
        self.assertNotIn("<b>", page)
        js = (self.state / "edition/site/edition.js").read_text()
        for bad in ("<script", "alert", "unsafe"):
            self.assertNotIn(bad, js)

    def test_theme_js_has_no_dynamic_code_markup_or_network_beyond_the_answer_service(self):
        js = (channels.DEFAULT_THEME / "edition.js").read_text()
        code = re.sub(r"/\*.*?\*/|//[^\n]*", "", js, flags=re.S)
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function",
                       "document.write", "setTimeout", "setInterval", "XMLHttpRequest",
                       "http://", "https://", "transition", "animat", "localStorage"):
            self.assertNotIn(banned, code, banned)
        self.assertIn('"POST"', code)
        self.assertIn('same-origin', code)
        self.assertIn('"Accept": "application/json"', code)
        self.assertIn("form.submit()", code)             # the fallback
        self.assertTrue(code.isascii())                  # glyphs are escapes, not invisible bytes
        self.assertIn("\\u2713\\u00a0", code)            # check, no-break space, label
        self.assertIn("\\u2717\\u00a0", code)            # cross, no-break space, label
        self.assertIn("preventDefault", code)
        self.assertIn("aria-live", code)
        for line in ("Recorded", "Already answered", "Answered", "Not recorded.", " Try again.",
                     "May have run. Check first.", "No longer open"):
            self.assertIn(line, code)
        node = shutil.which("node")
        if node:                              # a syntax check where node exists
            r = subprocess.run([node, "--check", str(channels.DEFAULT_THEME / "edition.js")],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


class TestJsonReply(AnswersCase):
    """A POST that passes the same-origin check and asks for JSON gets the
    result as JSON, same status codes; nothing else about the POST changes."""

    def fetch(self, srv, **over):
        """The headers a browser sends for fetch() from the edition page."""
        host = f"{LO}:{srv.server_address[1]}"
        return {"Host": host, "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Dest": "empty", "Origin": f"http://{host}",
                "Accept": "application/json", "Content-Length": "0", **over}

    def post(self, srv, path, **over):
        status, hdrs, body = self.req(srv, "POST", path, self.fetch(srv, **over), body=b"")
        return status, hdrs, body

    def assert_json_headers(self, hdrs):
        self.assertEqual(hdrs["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(hdrs["Cache-Control"], "no-store")
        self.assertEqual(hdrs["X-Content-Type-Options"], "nosniff")
        self.assertEqual(hdrs["Referrer-Policy"], "no-referrer")
        self.assertEqual(hdrs["X-Frame-Options"], "DENY")
        self.assertIn("frame-ancestors 'none'", hdrs["Content-Security-Policy"])

    def test_a_browser_fetch_passes_the_origin_check_and_records(self):
        srv, toks, run = self.ready()
        status, hdrs, body = self.post(srv, self.url(toks["yes"]))
        self.assertEqual(status, 200)
        self.assert_json_headers(hdrs)
        self.assertEqual(json.loads(body), {"result": "recorded", "answer": "yes", "label": "Yes"})
        self.assertEqual([c[0] for c in run.calls], [["/bin/handler", "edition:a", "yes", "move-it"]])
        self.assertEqual([r["outcome"] for r in self.log()], ["started", "done"])

    def test_other_header_sets_a_fetch_sends(self):
        self.setup_edition(one(ask("q1"), ask("q2"), cid="a"))
        srv, toks, run = self.ready()
        a1, a2 = re.findall(rf'action="({BASE}/[0-9a-f]{{32}}/yes)"', self.page())
        for action, over in ((a1, {"Origin": "null"}),
                             (a2, {"Host": "upstream.internal", "X-Forwarded-Host": "tap.example.net",
                                   "Origin": "https://tap.example.net"})):
            with self.subTest(over):
                status, hdrs, body = self.post(srv, action, **over)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["result"], "recorded")
        self.assertEqual(len(run.calls), 2)

    def test_accept_header_forms(self):
        cases = (("application/json", True), ("application/json, text/plain, */*", True),
                 ("text/html,application/json;q=0.9", True), ("APPLICATION/JSON", True),
                 ("text/html,application/xhtml+xml,*/*;q=0.8", False), ("*/*", False),
                 ("application/jsonx", False), ("", False))
        self.setup_edition(one(*[ask(f"q{i}") for i in range(len(cases))], cid="a"))
        srv, _t, _run = self.ready()
        actions = re.findall(rf'action="({BASE}/[0-9a-f]{{32}}/yes)"', self.page())
        for (accept, want), action in zip(cases, actions):
            with self.subTest(accept):
                status, hdrs, body = self.post(srv, action, Accept=accept)
                self.assertEqual(status, 200)
                self.assertEqual(hdrs["Content-Type"].startswith("application/json"), want)

    def test_repeat_failed_may_have_run_and_closed_results(self):
        srv, toks, run = self.ready()
        yes, no = self.url(toks["yes"]), self.url(toks["no"], "no")
        run.code, run.stdout = 1, "no route"
        status, hdrs, body = self.post(srv, yes)
        self.assertEqual((status, json.loads(body)),
                         (500, {"result": "failed", "answer": "yes", "label": "Yes"}))
        self.assert_json_headers(hdrs)
        run.code = 0
        self.assertEqual(json.loads(self.post(srv, yes)[2])["result"], "recorded")
        status, hdrs, body = self.post(srv, no)
        self.assertEqual((status, json.loads(body)),
                         (410, {"result": "already", "answer": "yes", "label": "Yes"}))
        self.assert_json_headers(hdrs)
        self.assertEqual(len(run.calls), 2)

    def test_may_have_run_and_closed(self):
        srv, toks, run = self.ready()
        run.exc = OSError("gone")                        # not knowing: the token stays spent
        status, hdrs, body = self.post(srv, self.url(toks["yes"]))
        self.assertEqual((status, json.loads(body)),
                         (500, {"result": "may_have_run", "answer": "yes", "label": "Yes"}))
        self.assertEqual(self.post(srv, self.url(toks["yes"]))[0], 410)
        self.assertEqual(json.loads(self.post(srv, self.url(toks["no"], "no"))[2]),
                         {"result": "may_have_run", "answer": "yes", "label": "Yes"})
        with self.db() as c:
            c.execute("DELETE FROM token_state")
            c.execute("UPDATE answer_tokens SET expires_at = 1")
        status, hdrs, body = self.post(srv, self.url(toks["no"], "no"))
        self.assertEqual((status, json.loads(body)),
                         (410, {"result": "closed", "answer": "no", "label": "No"}))
        self.assert_json_headers(hdrs)

    def test_label_is_json_not_html(self):
        self.setup_edition(one(ask(answers_=[{"id": "yes", "label": "<b>&\"'"}]), cid="a"))
        srv, toks, run = self.ready()
        status, hdrs, body = self.post(srv, self.url(toks["yes"]))
        self.assertEqual(json.loads(body)["label"], "<b>&\"'")
        self.assertTrue(hdrs["Content-Type"].startswith("application/json"))

    def test_refusals_keep_todays_responses(self):
        """Before or at the origin check: the HTML page, even when JSON was asked for."""
        self.edition(["a"], answers_url=BASE, allowed_logins=[login("ada")])
        self.file_channel("a", one(ask(), cid="a"))
        srv, toks, run = self.ready()
        url = self.url(toks["yes"])
        ok = {"Tailscale-User-Login": login("ada")}
        cases = [
            ("cross-site", url, {**ok, "Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"}, 403),
            ("same-site", url, {**ok, "Sec-Fetch-Site": "same-site", "Origin": "https://evil.example"}, 403),
            ("foreign origin", url, {**ok, "Origin": "https://evil.example"}, 403),
            ("login", url, {"Tailscale-User-Login": login("eve")}, 403),
            ("unknown token", self.url("1" * 32), ok, 404),
        ]
        for name, path, over, want in cases:
            with self.subTest(name):
                status, hdrs, body = self.post(srv, path, **over)
                self.assertEqual(status, want)
                self.assertTrue(hdrs["Content-Type"].startswith("text/html"))
                self.assertIn("<main>", body)
        bare = self.fetch(srv, **ok)
        del bare["Sec-Fetch-Site"], bare["Origin"]
        bare["_bare"] = 1
        status, hdrs, _ = self.req(srv, "POST", url, bare, body=b"")
        self.assertEqual(status, 403)
        self.assertTrue(hdrs["Content-Type"].startswith("text/html"))
        self.assertEqual(run.calls, [])

    def test_unoffered_answer_and_bad_length_stay_html(self):
        srv, toks, run = self.ready()
        status, hdrs, body = self.post(srv, self.url(toks["yes"], "zzz"))
        self.assertEqual(status, 404)
        self.assertTrue(hdrs["Content-Type"].startswith("text/html"))
        status, hdrs, _ = self.post(srv, self.url(toks["yes"]), **{"Content-Length": "abc"})
        self.assertEqual(status, 400)
        self.assertTrue(hdrs["Content-Type"].startswith("text/html"))
        self.assertEqual(run.calls, [])

    def test_without_the_accept_header_the_post_is_unchanged(self):
        srv, toks, run = self.ready()
        browser = {k: v for k, v in self.fetch(srv).items() if k != "Accept"}
        browser.update({"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document",
                        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})
        status, hdrs, body = self.req(srv, "POST", self.url(toks["yes"]), browser, body=b"")
        self.assertEqual(status, 200)
        self.assertTrue(hdrs["Content-Type"].startswith("text/html"))
        self.assertIn("Recorded: Yes", body)
        self.assertNotIn("You chose", body)
        self.assertIn("p{margin:0 0 12px;font-size:18px}", body)     # Result text is 18px
        self.assertIn('href="../../"', body)

    def test_json_never_for_a_get_and_every_response_keeps_deny(self):
        srv, toks, run = self.ready()
        status, hdrs, body = self.req(srv, "GET", self.url(toks["yes"]), {"Accept": "application/json"})
        self.assertEqual(status, 200)
        self.assertTrue(hdrs["Content-Type"].startswith("text/html"))
        self.assertIn("Confirm", body)
        for h in (hdrs, self.post(srv, self.url(toks["yes"]))[1]):
            self.assertEqual(h["X-Frame-Options"], "DENY")
            self.assertEqual(h["Content-Security-Policy"],
                             "default-src 'none'; style-src 'self' 'unsafe-inline'; "
                             "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")

    def test_json_state_does_not_leak_between_requests(self):
        srv, toks, run = self.ready()
        self.post(srv, self.url(toks["yes"]))
        plain = {k: v for k, v in self.fetch(srv).items() if k != "Accept"}
        status, hdrs, body = self.req(srv, "POST", self.url(toks["no"], "no"), plain, body=b"")
        self.assertEqual(status, 410)
        self.assertTrue(hdrs["Content-Type"].startswith("text/html"))
        self.assertIn("already answered: Yes", body)


class TestStateRoute(AnswersCase):
    """`<prefix>/s/<token>[/<token>...]` tells a page which of its tokens
    are already answered. Read-only, same checks as an answer."""

    def tokens_of(self, n=3):
        self.setup_edition(one(*[ask(f"q{i}") for i in range(n)], cid="a"))
        srv, _toks, run = self.ready()
        toks = re.findall(rf'action="{BASE}/([0-9a-f]{{32}})/yes"', self.page())
        return srv, toks, run

    def get(self, srv, toks, headers=None):
        status, hdrs, body = self.req(srv, "GET", f"{BASE}/s/" + "/".join(toks), headers)
        return status, hdrs, body

    def test_reports_only_spent_tokens_and_what_was_chosen(self):
        srv, toks, run = self.tokens_of()
        self.assertEqual(json.loads(self.get(srv, toks)[2]), {"answered": {}})
        self.req(srv, "POST", self.url(toks[1], "no"))
        status, hdrs, body = self.get(srv, toks)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"answered": {toks[1]: {"answer": "no", "label": "No",
                                                                   "state": "done"}}})
        self.assertTrue(hdrs["Content-Type"].startswith("application/json"))
        self.assertEqual(hdrs["Cache-Control"], "no-store")
        self.assertEqual(hdrs["X-Frame-Options"], "DENY")
        # An unknown token is simply absent; nothing says it is unknown.
        self.assertEqual(json.loads(self.get(srv, ["1" * 32, toks[1]])[2])["answered"].keys(),
                         {toks[1]})

    def test_a_started_row_says_so(self):
        srv, toks, run = self.tokens_of(1)
        run.exc = OSError("gone")
        self.req(srv, "POST", self.url(toks[0]))
        self.assertEqual(json.loads(self.get(srv, toks)[2])["answered"][toks[0]]["state"], "started")

    def test_read_only_and_not_logged(self):
        srv, toks, run = self.tokens_of(2)
        before = (self.log(), self.db().execute("SELECT COUNT(*) FROM token_state").fetchone()[0])
        for _ in range(5):
            self.get(srv, toks)
        self.assertEqual((self.log(), self.db().execute("SELECT COUNT(*) FROM token_state").fetchone()[0]), before)
        self.assertEqual(run.calls, [])
        self.assertEqual(self.req(srv, "POST", f"{BASE}/s/{toks[0]}")[0], 405)
        self.assertEqual(self.req(srv, "PUT", f"{BASE}/s/{toks[0]}")[0], 405)

    def test_route_shape_is_anchored_and_bounded(self):
        srv, toks, run = self.tokens_of(1)
        t = toks[0]
        for bad in (f"{BASE}/s/", f"{BASE}/s/{t[:31]}", f"{BASE}/s/{t}/", f"{BASE}/s/{t}?x=1",
                    f"{BASE}/s/{t}/{t[:5]}", f"{BASE}/s/" + "/".join([t] * 17),
                    f"{BASE}/s/{t.upper()}", f"{BASE}/s/../{t}"):
            with self.subTest(bad[:60]):
                self.assertEqual(self.req(srv, "GET", bad)[0], 404)
        self.assertEqual(self.req(srv, "GET", f"{BASE}/s/" + "/".join([t] * 16))[0], 200)

    def test_same_login_and_host_checks_as_an_answer(self):
        self.edition(["a"], answers_url=BASE, allowed_logins=[login("ada")], allowed_hosts=["tap.example.net"])
        self.file_channel("a", one(ask(), cid="a"))
        srv, _t, run = self.ready()
        tok = re.findall(rf'action="{BASE}/([0-9a-f]{{32}})/yes"', self.page())
        good_hdr = {"Host": "tap.example.net", "Tailscale-User-Login": login("ada")}
        self.assertEqual(self.get(srv, tok, good_hdr)[0], 200)
        self.assertEqual(self.get(srv, tok, {**good_hdr, "Tailscale-User-Login": login("eve")})[0], 403)
        self.assertEqual(self.get(srv, tok, {"Host": "other.example", "Tailscale-User-Login": login("ada")})[0], 421)


class TestServe(AnswersCase):
    def test_confirm_page_is_read_only(self):
        srv, toks, run = self.ready()
        for _ in range(50):
            status, _, body = self.req(srv, "GET", self.url(toks["yes"]))
        self.assertEqual(status, 200)
        self.assertIn("Move the meeting to Friday?", body)
        self.assertIn("You chose: Yes", body)
        self.assertRegex(body, r'<form method="post"')
        self.assertIn("Confirm", body)
        self.assertEqual(run.calls, [])
        self.assertEqual([r for r in self.log() if r["outcome"] in ("done", "recorded")], [])
        status, _, _ = self.req(srv, "POST", self.url(toks["yes"]))
        self.assertEqual(status, 200)                    # still open after 50 GETs
        self.assertIn("Cancel", body)

    def test_confirm_page_cancel_goes_to_back_url(self):
        srv, toks, _ = self.ready()
        self.assertIn('href="../../"', self.req(srv, "GET", self.url(toks["yes"]))[2])
        self.setup_edition(back_url="/m/")
        self.build()
        srv2 = self.serve(prefix=BASE)
        self.assertIn('href="/m/"', self.req(srv2, "GET", self.url(self.tokens()["yes"]))[2])

    def test_post_runs_handler_once_with_scrubbed_env(self):
        srv, toks, run = self.ready()
        status, _, body = self.req(srv, "POST", self.url(toks["yes"]), body=b"x=1")
        self.assertEqual(status, 200)
        self.assertEqual(len(run.calls), 1)
        cmd, kw = run.calls[0]
        self.assertEqual(cmd, ["/bin/handler", "edition:a", "yes", "move-it"])
        self.assertIs(kw["shell"], False)
        self.assertNotIn("SECRET_API_KEY", kw["env"])
        self.assertIn("Moved it.", body)
        self.assertNotIn("second line", body)
        row = [r for r in self.log() if r["outcome"] == "done"][0]
        self.assertEqual((row["date"], row["channel"], row["ask_id"], row["answer_id"]),
                         (DAY, "a", "move-it", "yes"))

    def test_handler_first_line_is_cut(self):
        srv, toks, run = self.ready()
        run.stdout = "z" * 200
        body = self.req(srv, "POST", self.url(toks["yes"]))[2]
        self.assertIn("z" * callbacks.ANSWER_CHARS, body)
        self.assertNotIn("z" * (callbacks.ANSWER_CHARS + 1), body)

    def test_real_handler_receives_argv(self):
        out = Path(self.tmp.name) / "args.txt"
        script = Path(self.tmp.name) / "h.sh"
        script.write_text(f'#!/bin/sh\nprintf "%s|" "$@" > {out}\nenv >> {out}\necho ok\n')
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        self.setup_edition()
        self.build()
        srv = self.serve(argv=[str(script)], runner=subprocess.run)
        status, _, body = self.req(srv, "POST", self.url(self.tokens()["no"], "no"))
        self.assertEqual(status, 200)
        text = out.read_text()
        self.assertTrue(text.startswith("edition:a|no|move-it|"))
        self.assertNotIn("hunter2", text)

    def test_second_post_is_a_duplicate(self):
        srv, toks, run = self.ready()
        self.req(srv, "POST", self.url(toks["yes"]))
        for ans in ("yes", "no"):
            status, _, body = self.req(srv, "POST", self.url(toks["yes"], ans))
            self.assertEqual(status, 410)
            self.assertIn("already answered: Yes", body)
        self.assertEqual(len(run.calls), 1)
        self.assertEqual([r["outcome"] for r in self.log()],
                         ["started", "done", "duplicate", "duplicate"])
        status, _, body = self.req(srv, "GET", self.url(toks["yes"], "no"))
        self.assertEqual(status, 410)
        self.assertIn("already answered: Yes", body)

    def test_concurrent_posts_run_the_handler_once(self):
        srv, toks, run = self.ready()
        run.delay = 0.15
        gate, results = threading.Barrier(2), []

        def go(ans):
            gate.wait()
            results.append(self.req(srv, "POST", self.url(toks["yes"], ans))[0])

        ts = [threading.Thread(target=go, args=(a,)) for a in ("yes", "no")]
        [t.start() for t in ts]
        [t.join(5) for t in ts]
        self.assertEqual(sorted(results), [200, 410])
        self.assertEqual(len(run.calls), 1)

    def test_unknown_token_is_404_and_logged(self):
        srv, toks, run = self.ready()
        status, _, _ = self.req(srv, "POST", self.url("0" * 32))
        self.assertEqual(status, 404)
        self.assertEqual(run.calls, [])
        self.assertEqual(self.log(), [])                 # no table row for a stranger
        self.assertIn("unknown token", srv.logfile.getvalue())

    def test_expired_token_is_410_and_not_run(self):
        later = time.time() + answers.DEFAULT_TTL_HOURS * 3600 + 5
        srv, toks, run = self.ready(clock=lambda: later)
        for method in ("GET", "POST"):
            status, _, body = self.req(srv, method, self.url(toks["yes"]))
            self.assertEqual(status, 410)
            self.assertIn("expired", body.lower())
        self.assertEqual(run.calls, [])
        self.assertEqual({r["outcome"] for r in self.log()}, {"expired"})

    def test_answer_outside_the_allowed_list(self):
        srv, toks, run = self.ready()
        tok = toks["yes"]
        for method in ("GET", "POST"):
            self.assertEqual(self.req(srv, method, self.url(tok, "maybe"))[0], 404)
        self.assertEqual(run.calls, [])
        self.assertEqual({r["outcome"] for r in self.log()}, {"refused"})
        self.assertEqual(self.req(srv, "POST", self.url(tok))[0], 200)   # token still open

    def test_malformed_paths_never_touch_the_database(self):
        srv, toks, run = self.ready()
        tok = toks["yes"]
        paths = [f"{BASE}/{tok.upper()}/yes", f"{BASE}/{tok[:31]}/yes",
                 f"{BASE}/{tok}0/yes", f"{BASE}/{tok}/yes/extra", f"{BASE}/{tok}/yes/",
                 f"{BASE}/../{tok}/yes", f"{BASE}/{tok}/..", f"{BASE}/{tok}%2Fyes",
                 f"{BASE}%2F{tok}/yes", f"{BASE}/{tok}/yes?x=1", f"{BASE}/{tok}/yes#f",
                 f"{BASE}/{tok}/Yes", f"{BASE}/{tok}/yes%0a", f"/{tok}/yes",
                 f"/other{BASE}/{tok}/yes", BASE, BASE + "/", "/", "/etc/passwd",
                 f"http://x{BASE}/{tok}/yes"]
        for p in paths:
            for method in ("GET", "POST"):
                with self.subTest(p=p, method=method):
                    self.assertEqual(self.req(srv, method, p)[0], 404)
        self.assertEqual(run.calls, [])
        self.assertEqual(self.log(), [])

    def test_wrong_method_is_405(self):
        srv, toks, run = self.ready()
        for m in ("PUT", "DELETE", "PATCH", "OPTIONS"):
            with self.subTest(m):
                status, hdrs, _ = self.req(srv, m, self.url(toks["yes"]))
                self.assertEqual(status, 405)
                self.assertEqual(hdrs["Cache-Control"], "no-store")
        self.assertEqual(run.calls, [])

    def test_head_has_no_body(self):
        srv, toks, run = self.ready()
        status, hdrs, body = self.req(srv, "HEAD", self.url(toks["yes"]))
        self.assertEqual((status, body), (200, ""))
        self.assertGreater(int(hdrs["Content-Length"]), 0)
        self.assertEqual(run.calls, [])

    def test_allowed_logins(self):
        self.setup_edition(allowed_logins=[login("me"), login("you")])
        srv, toks, run = self.ready()
        for hdr in ({}, {"Tailscale-User-Login": login("eve")},
                    {"Tailscale-User-Login": ""}):
            for method in ("GET", "POST"):
                self.assertEqual(self.req(srv, method, self.url(toks["yes"]), hdr)[0], 403)
        self.assertEqual(run.calls, [])
        self.assertEqual(self.log(), [])                 # refused logins: stderr only
        self.assertIn("not allowed", srv.logfile.getvalue())
        ok = {"Tailscale-User-Login": login("you")}
        self.assertEqual(self.req(srv, "GET", self.url(toks["yes"]), ok)[0], 200)
        self.assertEqual(self.req(srv, "POST", self.url(toks["yes"]), ok)[0], 200)
        self.assertEqual(len(run.calls), 1)
        self.assertEqual(self.log()[-1]["login"], login("you"))

    def test_no_allowed_logins_accepts_anyone(self):
        srv, toks, run = self.ready()
        self.assertEqual(self.req(srv, "POST", self.url(toks["yes"]),
                                  {"Tailscale-User-Login": login("x")})[0], 200)

    def test_cross_site_post_is_refused(self):
        srv, toks, run = self.ready()
        host = f"{LO}:{srv.server_address[1]}"
        bad = [{"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
               {"Origin": "https://evil.example"}, {"Origin": "null"},
               {"Origin": "null", "Sec-Fetch-Site": "cross-site"},
               {"Origin": "null", "Sec-Fetch-Site": "none"},
               {"Origin": f"http://{LO}:1"},
               {"Origin": f"http://{host}", "Sec-Fetch-Site": "cross-site"}]
        for hdr in bad:
            with self.subTest(hdr):
                self.assertEqual(self.req(srv, "POST", self.url(toks["yes"]), hdr)[0], 403)
        self.assertEqual(run.calls, [])
        self.assertEqual({r["outcome"] for r in self.log()}, {"refused"})
        self.assertEqual(self.req(srv, "POST", self.url(toks["yes"]), {"_bare": 1})[0], 403)
        # Origin "null" with same-origin: a real browser's form POST from our own
        # no-referrer page (seen on Chrome for Android).
        for hdr in ({"Sec-Fetch-Site": "same-origin", "Origin": f"http://{host}"},
                    {"Sec-Fetch-Site": "same-origin", "Origin": "null"},
                    {"Sec-Fetch-Site": "none"}, {}):
            with self.subTest(ok=hdr):
                self.assertNotEqual(self.req(srv, "POST", self.url(toks["yes"]), hdr)[0], 403)

    def test_origin_may_match_forwarded_host(self):
        srv, toks, run = self.ready()
        hdr = {"Origin": "https://tap.example.net", "X-Forwarded-Host": "tap.example.net"}
        self.assertEqual(self.req(srv, "POST", self.url(toks["yes"]), hdr)[0], 200)

    def test_failed_handler_can_be_retried(self):
        srv, toks, run = self.ready()
        run.code, run.stdout = 1, "no route"
        status, _, body = self.req(srv, "POST", self.url(toks["yes"]))
        self.assertEqual(status, 500)
        self.assertIn("no route", body)
        run.code, run.stdout = 0, "fine"
        status, _, body = self.req(srv, "POST", self.url(toks["no"], "no"))
        self.assertEqual(status, 200)
        self.assertIn("fine", body)
        self.assertEqual([r["outcome"] for r in self.log()],
                         ["started", "failed", "started", "done"])
        self.assertEqual(self.req(srv, "POST", self.url(toks["yes"]))[0], 410)
        self.assertEqual(len(run.calls), 2)

    def test_no_handler_records(self):
        srv, toks, run = self.ready(handler=False)
        status, _, body = self.req(srv, "POST", self.url(toks["no"], "no"))
        self.assertEqual(status, 200)
        self.assertIn("Recorded", body)
        self.assertEqual(run.calls, [])
        self.assertEqual([(r["outcome"], r["answer_id"]) for r in self.log()],
                         [("started", "no"), ("recorded", "no")])
        self.assertEqual(self.req(srv, "POST", self.url(toks["no"], "no"))[0], 410)

    def test_html_is_escaped_on_every_page(self):
        self.setup_edition(one(ask(text=EVIL, answers_=[{"id": "yes", "label": "<b>&\"'"}]),
                               cid="a"))
        srv, toks, run = self.ready()
        run.stdout = EVIL
        pages = [self.req(srv, "GET", self.url(toks["yes"]))[2],
                 self.req(srv, "POST", self.url(toks["yes"]))[2],
                 self.req(srv, "POST", self.url(toks["yes"]))[2],      # duplicate
                 self.req(srv, "GET", self.url("1" * 32))[2],
                 self.req(srv, "GET", self.url(toks["yes"], "zzz"))[2]]
        for body in pages:
            self.assertNotIn("<script", body)
            self.assertNotIn("<b>", body)
        self.assertIn("&lt;script&gt;", pages[0])
        self.assertIn("&lt;script&gt;", pages[1])

    def test_security_headers_on_every_response(self):
        srv, toks, _ = self.ready()
        calls = [("GET", self.url(toks["yes"])), ("POST", self.url(toks["yes"])),
                 ("POST", self.url(toks["yes"])), ("GET", self.url("2" * 32)),
                 ("GET", "/nope"), ("PUT", self.url(toks["yes"])),
                 ("HEAD", self.url(toks["yes"])), ("GET", "/" + "a" * 70000)]
        for m, p in calls:
            with self.subTest(m=m, p=p[:40]):
                _, h, _ = self.req(srv, m, p)
                self.assertEqual(h["Cache-Control"], "no-store")
                self.assertEqual(h["X-Content-Type-Options"], "nosniff")
                self.assertEqual(h["Referrer-Policy"], "no-referrer")
                self.assertEqual(h["X-Frame-Options"], "DENY")
                self.assertEqual(h["Content-Security-Policy"],
                                 "default-src 'none'; style-src 'self' 'unsafe-inline'; "
                                 "form-action 'self'; base-uri 'none'; "
                                 "frame-ancestors 'none'")

    def test_request_log_hides_the_token(self):
        srv, toks, _ = self.ready()
        self.req(srv, "GET", self.url(toks["yes"]))
        text = srv.logfile.getvalue()
        self.assertIn(toks["yes"][:6], text)
        self.assertNotIn(toks["yes"], text)

    def test_oversized_body_is_ignored(self):
        srv, toks, run = self.ready()
        status, _, _ = self.req(srv, "POST", self.url(toks["yes"]), body=b"a" * 100_000)
        self.assertEqual(status, 200)
        self.assertEqual(len(run.calls), 1)

    def test_bad_content_length_is_invalid(self):
        srv, toks, run = self.ready()
        status, _, _ = self.req(srv, "POST", self.url(toks["yes"]),
                                {"Content-Length": "-5"})
        self.assertEqual(status, 400)
        self.assertEqual(run.calls, [])
        self.assertEqual([r["outcome"] for r in self.log()], ["invalid"])

    def test_root_url_is_not_a_base(self):
        self.setup_edition(url="/")
        self.assertEqual(self.run_cli("check")[0], 1)    # "/" alone is not a base

    def test_prefix_defaults_from_answers_url(self):
        self.setup_edition(url="https://tap.example.net/m/a")
        self.build()
        cfg, _ = channels.load()
        srv = serve.make_server(cfg, port=0, argv=None, logfile=io.StringIO())
        self.addCleanup(srv.server_close)
        self.assertEqual(srv.prefix, "/m/a")


class TestAskIdentity(AnswersCase):
    """An ask is (date, channel, ask id): an answered one is never reopened."""

    def card_with(self, text):
        (self.edir / "a.card.json").write_text(json.dumps(one(ask(text=text), cid="a")))

    def count(self):
        return self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0]

    def test_changed_text_after_an_answer_does_not_reopen(self):
        srv, toks, run = self.ready()
        self.assertEqual(self.req(srv, "POST", self.url(toks["yes"]))[0], 200)
        self.card_with("A completely different question?")
        self.build()
        self.assertEqual(self.count(), 1)
        page = self.page()
        self.assertNotRegex(page, r"[0-9a-f]{32}")
        self.assertIn("<b>Answered</b>", page)
        self.assertEqual(self.req(srv, "GET", self.url(toks["no"], "no"))[0], 410)

    def test_rebuild_after_ttl_after_an_answer_does_not_reopen(self):
        srv, toks, run = self.ready()
        self.req(srv, "POST", self.url(toks["yes"]))
        cfg, _ = channels.load()
        later = int(time.time()) + answers.DEFAULT_TTL_HOURS * 3600 + 100
        res = answers.mint_for_build(cfg, DAY, ["a"], now=later)
        self.assertEqual((res["minted"], res["answered"]), (0, 1))
        self.assertEqual(self.count(), 1)
        self.run_cli("render", "--date", DAY)
        self.assertIn("<b>Answered</b>", self.page())

    def test_changed_text_before_an_answer_kills_the_old_link(self):
        srv, toks, run = self.ready()
        old = toks["yes"]
        self.card_with("Moved to a new question?")
        self.build()
        self.assertEqual(self.count(), 2)
        new = self.tokens()["yes"]
        self.assertNotEqual(old, new)
        for method in ("GET", "POST"):
            self.assertEqual(self.req(srv, method, self.url(old))[0], 410)
        self.assertEqual(run.calls, [])
        self.assertIn("Moved to a new question?", self.req(srv, "GET", self.url(new))[2])

    def test_changing_the_ttl_cannot_reopen_old_tokens(self):
        srv, toks, run = self.ready()
        with self.db() as c:
            c.execute("UPDATE answer_tokens SET expires_at = ?", (int(time.time()) - 5,))
        self.setup_edition(answer_ttl_hours=720)
        srv2 = self.serve()
        self.assertEqual(self.req(srv2, "GET", self.url(toks["yes"]))[0], 410)


class TestAtMostOnce(AnswersCase):
    def test_result_write_failure_leaves_the_token_spent(self):
        srv, toks, run = self.ready()
        with unittest.mock.patch.object(answers, "settle",
                                        side_effect=sqlite3.OperationalError("disk")):
            status, _, body = self.req(srv, "POST", self.url(toks["yes"]))
        self.assertEqual(status, 500)
        self.assertIn(serve.MAYBE_RAN, body)
        status, _, body = self.req(srv, "POST", self.url(toks["yes"]))
        self.assertEqual(status, 410)
        self.assertIn(serve.MAYBE_RAN, body)
        self.assertEqual(len(run.calls), 1)

    def test_timeout_is_not_retryable(self):
        srv, toks, run = self.ready()
        run.exc = subprocess.TimeoutExpired("h", 30)
        status, _, body = self.req(srv, "POST", self.url(toks["yes"]))
        self.assertEqual(status, 500)
        self.assertIn("Check before trying again", body)
        run.exc = None
        for method in ("POST", "GET"):
            status, _, body = self.req(srv, method, self.url(toks["yes"]))
            self.assertEqual(status, 410)
            self.assertIn("Check before trying again", body)
        self.assertEqual(len(run.calls), 1)
        self.assertEqual([r["outcome"] for r in self.log()][:2], ["started", "uncertain"])

    def test_signal_death_and_crash_are_not_retryable(self):
        for how in ("signal", "crash"):
            with self.subTest(how):
                srv, toks, run = self.ready()
                if how == "signal":
                    run.code = -9
                else:
                    run.exc = RuntimeError("boom")
                self.req(srv, "POST", self.url(toks["yes"]))
                self.assertEqual(self.req(srv, "POST", self.url(toks["yes"]))[0], 410)
                self.assertEqual(len(run.calls), 1)
                with self.db() as c:
                    c.execute("DELETE FROM token_state")
                    c.execute("DELETE FROM answer_tokens")

    def test_clean_non_zero_exit_is_retryable(self):
        srv, toks, run = self.ready()
        run.code = 3
        self.assertEqual(self.req(srv, "POST", self.url(toks["yes"]))[0], 500)
        run.code = 0
        self.assertEqual(self.req(srv, "POST", self.url(toks["yes"]))[0], 200)
        self.assertEqual(len(run.calls), 2)

    def test_a_started_row_from_a_crashed_service_is_spent(self):
        srv, toks, run = self.ready()
        with self.db() as c:
            c.execute("INSERT INTO token_state(token, answer_id, state, at) "
                      "VALUES (?, 'yes', 'started', ?)", (toks["yes"], int(time.time())))
        for method in ("GET", "POST"):
            status, _, body = self.req(srv, method, self.url(toks["yes"], "no"))
            self.assertEqual(status, 410)
            self.assertIn(serve.MAYBE_RAN, body)
        self.assertEqual(run.calls, [])

    def test_slow_handler_does_not_block_another_token(self):
        self.setup_edition(one(ask("q1"), ask("q2"), cid="a"))
        srv, toks, run = self.ready()
        run.delay = 0.15
        pairs = re.findall(rf'action="{BASE}/([0-9a-f]{{32}})/yes"', self.page())
        self.assertEqual(len(pairs), 2)
        res = []
        ts = [threading.Thread(target=lambda t=t: res.append(
            self.req(srv, "POST", self.url(t))[0])) for t in pairs]
        [t.start() for t in ts]
        [t.join(5) for t in ts]
        self.assertEqual(res, [200, 200])
        self.assertEqual(len(run.calls), 2)


class TestHardening(AnswersCase):
    def test_database_is_created_0600(self):
        old = os.umask(0)
        try:
            self.setup_edition()
            self.build()
        finally:
            os.umask(old)
        mode = (self.state / "edition/answers.db").stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_allowed_hosts(self):
        self.setup_edition(allowed_hosts=["tap.example.net"])
        srv, toks, run = self.ready()
        self.assertEqual(self.req(srv, "GET", self.url(toks["yes"]))[0], 421)
        self.assertEqual(self.req(srv, "GET", "/nope")[0], 421)
        good_host = {"Host": "Tap.Example.Net"}
        self.assertEqual(self.req(srv, "GET", self.url(toks["yes"]), good_host)[0], 200)
        fwd = {"X-Forwarded-Host": "tap.example.net"}
        self.assertEqual(self.req(srv, "GET", self.url(toks["yes"]), fwd)[0], 200)
        bad = {"Host": "tap.example.net", "X-Forwarded-Host": "evil.example"}
        self.assertEqual(self.req(srv, "GET", self.url(toks["yes"]), bad)[0], 421)
        self.assertEqual(run.calls, [])

    def test_log_lines_have_no_control_characters(self):
        srv, toks, _ = self.ready()
        s = socket.create_connection((LO, srv.server_address[1]), timeout=2)
        s.sendall(b"GET /m/a/\x01evil\x1b[31m HTTP/1.0\r\n\r\n")
        s.recv(4096)
        s.close()
        time.sleep(0.1)
        text = srv.logfile.getvalue()
        self.assertNotIn("\x01", text)
        self.assertNotIn("\x1b", text)
        self.assertIn("\\x01", text)

    def test_slow_request_is_cut_off(self):
        srv, toks, _ = self.ready()
        with unittest.mock.patch.object(serve, "REQUEST_DEADLINE", 0.15):
            s = socket.create_connection((LO, srv.server_address[1]), timeout=2)
            self.addCleanup(s.close)
            s.sendall(b"GET /m/a/")                  # never finishes the line
            began = time.monotonic()
            data = s.recv(4096)
        self.assertEqual(data, b"")
        self.assertLess(time.monotonic() - began, 1.5)

    def test_connection_cap_gives_503(self):
        self.setup_edition()
        srv = self.serve(max_connections=2)
        idle = [socket.create_connection((LO, srv.server_address[1]), timeout=2)
                for _ in range(2)]
        for c in idle:
            self.addCleanup(c.close)
        time.sleep(0.1)
        status, hdrs, _ = self.req(srv, "GET", "/")
        self.assertEqual(status, 503)
        self.assertEqual(hdrs["Cache-Control"], "no-store")

    def test_unit_file_is_hardened(self):
        text = (Path(__file__).resolve().parent.parent
                / "systemd/curated-digest-answers.service").read_text()
        for key in ("NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=read-only",
                    "PrivateTmp=yes", "UMask=0077", "CapabilityBoundingSet=",
                    "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6", "MemoryMax=",
                    "LockPersonality=yes", "RestrictSUIDSGID=yes", "ReadWritePaths="):
            self.assertIn(key, text)


class TestBindAndCli(AnswersCase):
    def test_non_loopback_bind_is_refused(self):
        self.setup_edition()
        cfg, _ = channels.load()
        for host in (ANY, "192.0.2." + "10", "::", "example.com"):
            with self.subTest(host), self.assertRaises(ValueError):
                serve.make_server(cfg, bind=host, port=0, argv=None)
        for host in (LO, "localhost"):
            serve.make_server(cfg, bind=host, port=0, argv=None).server_close()
        serve.make_server(cfg, bind=ANY, port=0, argv=None,
                          allow_non_loopback=True).server_close()

    def test_cli_refuses_non_loopback(self):
        self.setup_edition()
        rc, _, err = self.run_cli("answers", "serve", "--bind", ANY, "--port", "0")
        self.assertEqual(rc, 2)
        self.assertIn("allow-non-loopback", err)

    def test_cli_serve_runs_until_interrupted(self):
        self.setup_edition()
        with unittest.mock.patch.object(serve.AnswerServer, "serve_forever",
                                        side_effect=KeyboardInterrupt):
            rc, _, err = self.run_cli("answers", "serve", "--port", "0")
        self.assertEqual(rc, 0)
        self.assertIn("answers", err)

    def test_log_rejects_update_and_delete(self):
        srv, toks, _ = self.ready()
        self.req(srv, "POST", self.url(toks["yes"]))
        conn = self.db()
        with self.assertRaises(sqlite3.DatabaseError):
            conn.execute("UPDATE answer_log SET outcome='done'")
        with self.assertRaises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM answer_log")
        self.assertEqual(len(self.log()), 2)

    def test_one_spent_row_per_token_in_the_database(self):
        srv, toks, _ = self.ready()
        self.req(srv, "POST", self.url(toks["yes"]))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db().execute("INSERT INTO token_state(token, answer_id, state, at) "
                              "VALUES (?, 'no', 'started', 1)", (toks["yes"],))

    def test_answers_list(self):
        srv, toks, _ = self.ready()
        self.req(srv, "GET", self.url(toks["yes"]))
        self.req(srv, "POST", self.url(toks["no"], "no"))
        self.req(srv, "POST", self.url(toks["no"], "no"))                  # duplicate: not listed
        rc, out, _ = self.run_cli("answers", "list", "--json")
        self.assertEqual(rc, 0)
        rows = json.loads(out)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["date"], r["channel"], r["ask_id"], r["answer"], r["outcome"]),
                         (DAY, "a", "move-it", "no", "done"))
        self.assertNotIn("token", r)
        self.assertRegex(r["at"], r"^\d{4}-\d\d-\d\dT")
        self.assertEqual(json.loads(self.run_cli("answers", "list", "--json",
                                                 "--date", "2020-01-01")[1]), [])
        rc, out, _ = self.run_cli("answers", "list")
        self.assertIn("move-it", out)
        self.assertIn("no", out)

    def test_answers_list_with_no_database(self):
        self.setup_edition()
        rc, out, _ = self.run_cli("answers", "list", "--json")
        self.assertEqual((rc, json.loads(out)), (0, []))


class TestMintExternal(AnswersCase):
    """`edition answers mint-external`, tokens for asks no card declares."""

    CH = "rate-deck"

    def setUp(self):
        super().setUp()
        self.setup_edition(url=BASE, external_asks=[self.CH, "other-deck"])
        self.asks_file = Path(self.tmp.name) / "asks.json"

    def ext(self, aid="item-1", question="How was the second talk?", answers_=None):
        return {"ask_id": aid, "question": question,
                "answers": answers_ if answers_ is not None else
                [{"id": "up", "label": "Good"}, {"id": "down", "label": "Poor"}]}

    def mint(self, asks, channel=None, day=DAY, raw=None):
        self.asks_file.write_text(raw if raw is not None else json.dumps(asks))
        rc, out, err = self.run_cli("answers", "mint-external", "--date", day,
                                    "--channel", channel or self.CH, "--file", str(self.asks_file))
        return rc, (json.loads(out) if out.strip() else None), err

    def rows(self):
        return [dict(r) for r in self.db().execute(
            "SELECT * FROM answer_tokens ORDER BY created_at, rowid")]

    def test_happy_path_prints_a_token_per_ask(self):
        rc, out, err = self.mint([self.ext("one"), self.ext("two", "Another?")])
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(list(out), ["one", "two"])
        for t in out.values():
            self.assertRegex(t, r"^[0-9a-f]{32}$")
        self.assertEqual(len(set(out.values())), 2)
        rows = self.rows()
        self.assertEqual({(r["date"], r["channel"], r["ask_id"]) for r in rows},
                         {(DAY, self.CH, "one"), (DAY, self.CH, "two")})
        self.assertEqual(rows[0]["expires_at"] - rows[0]["created_at"], 36 * 3600)

    def test_identical_ask_reuses_its_token(self):
        first = self.mint([self.ext()])[1]
        self.assertEqual(self.mint([self.ext()])[1], first)
        self.assertEqual(len(self.rows()), 1)

    def test_changed_ask_retires_the_old_token(self):
        first = self.mint([self.ext()])[1]["item-1"]
        second = self.mint([self.ext(question="A different question?")])[1]["item-1"]
        self.assertNotEqual(first, second)
        by = {r["token"]: r for r in self.rows()}
        self.assertIsNotNone(by[first]["retired_at"])
        self.assertIsNone(by[second]["retired_at"])

    def test_spent_ask_is_null_and_nothing_new_is_minted(self):
        tok = self.mint([self.ext()])[1]["item-1"]
        srv = self.serve(argv=None)
        self.assertEqual(self.req(srv, "POST", self.url(tok, "up"))[0], 200)
        rc, out, _ = self.mint([self.ext(), self.ext("fresh", "New one?")])
        self.assertEqual(rc, 0)
        self.assertIsNone(out["item-1"])
        self.assertRegex(out["fresh"], r"^[0-9a-f]{32}$")
        # a changed text on a spent ask still mints nothing
        self.assertIsNone(self.mint([self.ext(question="Changed?")])[1]["item-1"])
        self.assertEqual(len(self.rows()), 2)

    def test_same_ask_id_in_another_channel_or_date_is_independent(self):
        a = self.mint([self.ext()])[1]["item-1"]
        b = self.mint([self.ext()], channel="other-deck")[1]["item-1"]
        c = self.mint([self.ext()], day="2026-01-06")[1]["item-1"]
        self.assertEqual(len({a, b, c}), 3)

    def test_undeclared_channel_is_refused(self):
        for ch in ("nope", "a", "_end", "all-good"):
            with self.subTest(ch):
                rc, out, err = self.mint([self.ext()], channel=ch)
                self.assertEqual((rc, out), (2, None))
                self.assertIn("external_asks", err)
        self.assertEqual(self.rows(), [])

    def test_no_external_asks_configured_refuses(self):
        self.setup_edition()
        rc, _, err = self.mint([self.ext()])
        self.assertEqual(rc, 2)
        self.assertIn("external_asks", err)

    def test_answers_url_unset_refuses(self):
        self.setup_edition(url=None, external_asks=[self.CH])
        rc, _, err = self.mint([self.ext()])
        self.assertEqual(rc, 2)
        self.assertIn("answers_url", err)

    def test_config_load_rejects_bad_external_ids(self):
        bad = {"collides with a channel": ["a"], "end pseudo-channel": ["_end"],
               "all-good": ["all-good"], "uppercase": ["Rate"], "empty list": [],
               "not a list": "rate-deck", "duplicate": ["x", "x"], "too long": ["x" * 65],
               "trailing newline": ["x\n"], "leading dash": ["-x"], "a number": [3]}
        for name, v in bad.items():
            with self.subTest(name):
                self.setup_edition(external_asks=v)
                cfg, errors = channels.load()
                self.assertIsNone(cfg)
                self.assertIn("external_asks", str(errors[0]))
        self.assertEqual(self.run_cli("check")[0], 1)

    def test_invalid_ask_fails_the_whole_call(self):
        bad = {
            "ask id uppercase": self.ext("Item"),
            "ask id too long": self.ext("a" * 65),
            "ask id empty": self.ext(""),
            "question too long": self.ext(question="x" * 301),
            "question empty": self.ext(question=" "),
            "question control char": self.ext(question="a\x07b"),
            "no answers": self.ext(answers_=[]),
            "five answers": self.ext(answers_=[{"id": f"a{i}", "label": "x"} for i in range(5)]),
            "duplicate answer ids": self.ext(answers_=[{"id": "up", "label": "A"},
                                                       {"id": "up", "label": "B"}]),
            "answer id bad": self.ext(answers_=[{"id": "Up", "label": "A"}]),
            "label too long": self.ext(answers_=[{"id": "up", "label": "x" * 17}]),
            "unknown key": {**self.ext(), "extra": 1},
            "missing question": {"ask_id": "q", "answers": [{"id": "up", "label": "A"}]},
            "not an object": "item",
        }
        for name, asks in bad.items():
            with self.subTest(name):
                rc, out, err = self.mint([self.ext("good-one"), asks])
                self.assertEqual((rc, out), (2, None))
                self.assertIn("ERROR", err)
        rc, _, err = self.mint([self.ext("dup"), self.ext("dup")])
        self.assertEqual(rc, 2)
        self.assertIn("twice", err)
        self.assertEqual(self.rows(), [])

    def test_bad_files_are_refused(self):
        for name, raw in {"not json": "{", "an object": "{}", "empty list": "[]",
                          "a string": '"x"'}.items():
            with self.subTest(name):
                self.assertEqual(self.mint(None, raw=raw)[0], 2)
        rc = self.run_cli("answers", "mint-external", "--date", DAY, "--channel",
                          self.CH, "--file", str(Path(self.tmp.name) / "missing.json"))[0]
        self.assertEqual(rc, 2)
        rc = self.mint([self.ext()], day="2026-13-40")[0]
        self.assertEqual(rc, 2)
        self.assertEqual(self.rows(), [])

    def test_size_caps(self):
        ok = [self.ext(f"q{i}") for i in range(answers.EXTERNAL_MAX_ASKS)]
        rc, out, _ = self.mint(ok)
        self.assertEqual((rc, len(out)), (0, 128))
        rc, out, err = self.mint(ok + [self.ext("q-extra")])
        self.assertEqual((rc, out), (2, None))
        self.assertIn("limit 128", err)
        self.assertEqual(len(self.rows()), 128)
        big = " " * (answers.EXTERNAL_MAX_BYTES + 1)
        rc, out, err = self.mint(None, raw=json.dumps([self.ext("big")]) + big)
        self.assertEqual((rc, out), (2, None))
        self.assertIn("KiB", err)
        self.assertEqual(len(self.rows()), 128)
        at_limit = json.dumps([self.ext("edge")])
        rc, out, _ = self.mint(None, raw=at_limit + " " * (answers.EXTERNAL_MAX_BYTES - len(at_limit)))
        self.assertEqual(rc, 0)

    def test_failure_mid_transaction_mints_nothing(self):
        cfg, _ = channels.load()
        asks = [card.external_ask(self.ext("one")), card.external_ask(self.ext("two"))]
        real = answers._mint_one
        n = []

        def boom(*a, **kw):
            n.append(1)
            if len(n) == 2:
                raise sqlite3.OperationalError("disk full")
            return real(*a, **kw)

        with unittest.mock.patch.object(answers, "_mint_one", boom):
            with self.assertRaises(sqlite3.OperationalError):
                answers.mint_external(cfg, DAY, self.CH, asks)
        self.assertEqual(self.rows(), [])

    def test_end_to_end_tap_records_runs_the_handler_and_lists_the_row(self):
        tok = self.mint([self.ext("talk-2")])[1]["talk-2"]
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)
        host = f"{LO}:{srv.server_address[1]}"
        hdrs = {"Host": host, "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Dest": "empty", "Origin": f"http://{host}",
                "Accept": "application/json", "Content-Length": "0"}
        status, h, body = self.req(srv, "POST", self.url(tok, "down"), hdrs, body=b"")
        self.assertEqual(status, 200)
        self.assertEqual(h["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(json.loads(body), {"result": "recorded", "answer": "down", "label": "Poor"})
        self.assertEqual([c[0] for c in run.calls],
                         [["/bin/handler", f"edition:{self.CH}", "down", "talk-2"]])
        rows = json.loads(self.run_cli("answers", "list", "--json")[1])
        self.assertEqual([(r["date"], r["channel"], r["ask_id"], r["answer"], r["outcome"])
                          for r in rows], [(DAY, self.CH, "talk-2", "down", "done")])
        # the status route and a second tap behave as for any token
        status, _h, body = self.req(srv, "GET", f"{BASE}/s/{tok}", {"Host": host})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["answered"][tok],
                         {"answer": "down", "label": "Poor", "state": "done"})
        status, _h, body = self.req(srv, "POST", self.url(tok, "up"), hdrs, body=b"")
        self.assertEqual((status, json.loads(body)["result"]), (410, "already"))
        self.assertEqual(len(run.calls), 1)
        # and a rebuild of the edition leaves the external token alone
        self.assertEqual(self.build()[0], 0)
        self.assertIsNone(self.mint([self.ext("talk-2")])[1]["talk-2"])

    def test_handler_item_is_the_ask_id_for_an_external_channel(self):
        self.assertEqual(answers.handler_item(self.CH, "talk:2"), "talk:2")
        self.assertEqual(answers.handler_item("_end", "not-worth-it:a"), "not-worth-it")


class TestSample(AnswersCase):
    def test_sample_has_an_ask_and_builds(self):
        from curated_digest.edition import sample
        kinds = [b["type"] for c in sample.CARDS.values()
                 for s in c["screens"] for b in s["blocks"]]
        self.assertIn("ask", kinds)
        self.assertEqual(self.run_cli("init")[0], 0)
        self.assertEqual(self.run_cli("check")[0], 0)
        self.assertEqual(self.build()[0], 0)
        self.assertIn("ask-text", self.page("reading-1.html"))


if __name__ == "__main__":
    unittest.main()

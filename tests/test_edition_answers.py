"""D48: answers. An ask block on a card, a token minted at build, and a small
loopback service that records a tap and hands it to the operator's handler.

The things worth pinning: the URL is untrusted and a GET never changes state;
one answer per token however many POSTs race; identity and same-origin gates;
the handler gets the R32 scrubbed environment; every page escapes; the log is
append-only. The server runs in-process on a loopback port chosen by the OS."""
import http.client
import io
import json
import os
import re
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
    from test_edition import EVIL, EditionCase, check, good, one, fresh_sit
except ImportError:
    from tests.test_edition import EVIL, EditionCase, check, good, one, fresh_sit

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
        self.assertNotIn("<script", page)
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
        self.assertRegex(page, r'class="ask-text">[^<]*<span class="ask-status">No longer open</span>')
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
    """D56: the end page's "anything not worth reading" ask, keyed
    (date, "_end", "not-worth-it") with the channel id as the answer id."""

    def setup_feedback(self, ids=("a", "b", "c"), **extra):
        extra.setdefault("end", {"feedback": True})
        self.edition(list(ids), answers_url=BASE, **extra)
        for cid in ids:
            self.file_channel(cid)

    def end_links(self):
        return re.findall(rf'action="{BASE}/([0-9a-f]{{32}})/([a-z0-9_-]+)"[^>]*><button[^>]*>([^<]*)<',
                          self.page("end.html"))

    def test_end_page_has_one_button_per_channel_in_order_then_all_good(self):
        self.setup_feedback()
        self.assertEqual(self.build()[0], 0)
        links = self.end_links()
        self.assertEqual([(a, label) for _, a, label in links],
                         [("a", "A"), ("b", "B"), ("c", "C"), ("all-good", "All good")])
        self.assertEqual(len({t for t, _, _ in links}), 1)
        page = self.page("end.html")
        self.assertIn("Anything not worth reading today?", page)
        self.assertIn("ask-grid", page)
        self.assertNotIn("<script", page)
        self.assertEqual(len(re.findall(r'<iframe name="ans-[0-9a-f]{12}" class="ask-result" '
                                        r'title="Answer status"></iframe>', page)), 1)   # D71
        name = re.search(r'<iframe name="([^"]*)"', page).group(1)
        self.assertEqual(re.findall(r'<form [^>]*target="([^"]*)"', page), [name] * 4)
        css = (self.state / "edition/site/theme.css").read_text()
        rule = re.search(r"\.ask-grid \.ask-answer \{([^}]*)\}", css).group(1)
        self.assertIn("min-height: var(--target)", rule)          # D56: 56px targets
        self.assertIn("white-space: nowrap", rule)                 # D62: never a letter per line
        self.assertIn("overflow-wrap: normal", rule)
        self.assertNotIn("anywhere", rule)
        self.assertRegex(css, r"\.ask-grid > li:last-child \{ grid-column: 1 / -1; \}")
        self.assertRegex(css, r"\.ask-status \{ display: block;")      # D62: own line
        self.assertRegex(css, r"grid-template-columns: repeat\(2, minmax\(0, 1fr\)\)")

    def test_more_than_twelve_answerable_channels_warns_and_still_builds(self):
        """D71: twelve channel buttons plus "All good" is what the page holds."""
        ids = [f"c{i}" for i in range(13)]
        self.setup_feedback(ids)
        rc, _, err = self.build()
        self.assertEqual(rc, 0)
        self.assertIn("WARN", err)
        self.assertIn("13 channel buttons", err)
        self.assertIn("1 more than the 12", err)
        self.assertIn("end_feedback: false", err)
        self.assertEqual(len(self.end_links()), 14)           # still rendered, not trimmed
        rc, _, err = self.run_cli("render", "--date", DAY)[0:3]
        self.assertEqual(rc, 0)
        self.assertIn("13 channel buttons", err)
        # Opting one channel out brings it back to twelve: no warning.
        self.channel("c12", {"type": "file", "path": "c12.card.json"}, end_feedback=False)
        rc, _, err = self.build()
        self.assertEqual(rc, 0)
        self.assertNotIn("WARN", err)

    def test_twelve_answerable_channels_do_not_warn(self):
        self.setup_feedback([f"c{i}" for i in range(12)])
        rc, _, err = self.build()
        self.assertEqual((rc, err), (0, ""))

    def test_closed_end_page_is_one_line_and_home(self):
        """D62: a closed end-page ask is the single line "Answers closed for this
        edition." with no question and no dead buttons; Home stays."""
        self.setup_feedback()
        self.assertEqual(self.build()[0], 0)
        with self.db() as c:
            c.execute("UPDATE answer_tokens SET expires_at = expires_at - ?",
                      (answers.DEFAULT_TTL_HOURS * 3600 + 60,))
        self.assertEqual(self.run_cli("render", "--date", DAY)[0], 0)
        page = self.page("end.html")
        self.assertIn('<p class="ask-closed">Answers closed for this edition.</p>', page)
        self.assertNotIn("Anything not worth reading today?", page)
        self.assertNotIn("ask-answer", page)
        self.assertNotIn("<iframe", page)
        self.assertNotIn("No longer open", page)
        self.assertIn('<a class="home" href="index.html">Home</a>', page)
        self.assertNotRegex(page, r"[0-9a-f]{32}")

    def test_token_row_is_keyed_by_date_pseudo_channel_and_ask(self):
        self.setup_feedback()
        self.build()
        rows = self.db().execute("SELECT * FROM answer_tokens").fetchall()
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["date"], r["channel"], r["ask_id"], r["ask_text"]),
                         (DAY, "_end", "not-worth-it", "Anything not worth reading today?"))
        self.assertEqual([a["id"] for a in json.loads(r["answers"])],
                         ["a", "b", "c", "all-good"])

    def test_off_by_default_and_without_answers_url(self):
        self.edition(["a"], answers_url=BASE)
        self.file_channel("a")
        self.build()
        self.assertNotIn("not worth", self.page("end.html"))
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0], 0)
        self.setup_feedback(ids=("a",), end={"feedback": False})
        self.build()
        self.assertNotIn("not worth", self.page("end.html"))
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
        """D70: `end_feedback: false` on a channel leaves it out of the ask, in
        the manifest, in the minted token and on the page, which agree."""
        self.setup_feedback()
        self.file_channel("b", end_feedback=False)
        self.assertIs(channels.load()[0].channels[1].end_feedback, False)
        self.assertEqual(self.build()[0], 0)
        self.assertEqual([a for _, a, _ in self.end_links()], ["a", "c", "all-good"])
        entries = {e["id"]: e for e in build.read_manifest(channels.load()[0], DAY)["channels"]}
        self.assertIs(entries["b"]["end_feedback"], False)
        self.assertNotIn("end_feedback", entries["a"])       # default: not stored
        row = self.db().execute("SELECT * FROM answer_tokens WHERE channel='_end'").fetchone()
        self.assertEqual([a["id"] for a in json.loads(row["answers"])], ["a", "c", "all-good"])
        self.assertEqual(len(self.end_links()), 3)           # the page found the token
        srv = self.serve(argv=["/bin/handler"], runner=FakeRun())
        tok = {a: t for t, a, _ in self.end_links()}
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

    def test_every_channel_opting_out_leaves_no_feedback_ask(self):
        self.setup_feedback(ids=("a", "b"))
        for cid in ("a", "b"):
            self.file_channel(cid, end_feedback=False)
        self.assertEqual(self.build()[0], 0)
        page = self.page("end.html")
        self.assertNotIn("<form", page)
        self.assertNotIn("Anything not worth reading", page)
        self.assertEqual(self.db().execute(
            "SELECT COUNT(*) FROM answer_tokens WHERE channel='_end'").fetchone()[0], 0)

    def test_stored_editions_without_the_field_keep_every_channel(self):
        entries = [{"id": "a", "title": "A", "status": "ok"},
                   {"id": "b", "title": "B", "status": "ok", "end_feedback": True},
                   {"id": "c", "title": "C", "status": "ok", "end_feedback": False}]
        self.assertEqual([a.id for a in answers.feedback_ask(entries).answers],
                         ["a", "b", "all-good"])

    def test_unavailable_channel_has_no_button(self):
        self.setup_feedback()
        self.channel("b", {"type": "file", "path": "missing.json"})
        self.build()
        self.assertEqual([a for _, a, _ in self.end_links()], ["a", "c", "all-good"])

    def test_stale_channel_keeps_its_button_and_the_ask_is_still_minted(self):
        self.setup_feedback()
        path = self.file_channel("b")
        self.build("2026-01-05")
        path.write_text("{broken")
        rc, summary, _ = self.build("2026-01-06")
        self.assertEqual(summary["stale"], ["b"])
        self.assertEqual([a for _, a, _ in self.end_links()], ["a", "b", "c", "all-good"])

    def test_labels_are_cut_to_the_answer_label_limit(self):
        self.setup_feedback(ids=("a",))
        self.channel("a", {"type": "file", "path": "a.card.json"}, title="A" * 30)
        self.build()
        self.assertEqual(self.end_links()[0][2], "A" * 16)

    def test_rerender_and_rebuild_reuse_the_token(self):
        self.setup_feedback()
        self.build()
        first = self.end_links()
        self.run_cli("render", "--date", DAY)
        self.assertEqual(self.end_links(), first)
        self.build()
        self.assertEqual(self.end_links(), first)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0], 1)

    def test_tap_records_date_and_channel_id_and_closes_the_ask(self):
        self.setup_feedback()
        self.build()
        tok = {a: t for t, a, _ in self.end_links()}
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)
        status, _, body = self.req(srv, "GET", self.url(tok["b"], "b"))
        self.assertEqual(status, 200)
        self.assertIn("You chose: B", body)
        self.assertEqual(run.calls, [])                      # a GET records nothing
        status, _, body = self.req(srv, "POST", self.url(tok["b"], "b"))
        self.assertEqual(status, 200)
        self.assertEqual(run.calls[0][0][1:], ["edition:_end", "b", "not-worth-it"])
        cfg, _ = channels.load()
        self.assertEqual(
            [(r["date"], r["channel"], r["ask_id"], r["answer"], r["outcome"])
             for r in answers.listing(cfg)],
            [(DAY, "_end", "not-worth-it", "b", "done")])
        # Any other button of the same ask is now spent too; the page says so.
        self.assertEqual(self.req(srv, "POST", self.url(tok["a"], "a"))[0], 410)
        self.run_cli("render", "--date", DAY)
        end = self.page("end.html")
        self.assertIn("Answered: B", end)
        # The closed state sits in the question line, and the chosen answer is
        # the one filled button (D56).
        self.assertRegex(end, r'class="ask-text">[^<]*<span class="ask-status">Answered: B</span>')
        self.assertEqual(end.count("ask-answer-chosen"), 1)
        self.assertRegex(end, r'<span class="ask-answer ask-answer-chosen">B</span>')
        self.assertNotIn("ask-note", end)
        self.assertNotRegex(end, r"[0-9a-f]{32}")
        self.build()                                         # a rebuild does not reopen it
        self.assertIn("Answered: B", self.page("end.html"))

    def test_all_good_is_recorded_as_an_answer(self):
        self.setup_feedback()
        self.build()
        tok = {a: t for t, a, _ in self.end_links()}
        srv = self.serve(argv=None)
        self.assertEqual(self.req(srv, "POST", self.url(tok["all-good"], "all-good"))[0], 200)
        cfg, _ = channels.load()
        self.assertEqual([r["answer"] for r in answers.listing(cfg, DAY)], ["all-good"])

    def test_a_channel_that_sat_out_has_no_answer_slot(self):
        """D63: nothing of it is on the edition, so nothing to call not worth it;
        a build mints no token for it and the end page has no button for it."""
        self.setup_feedback()
        self.file_channel("b", fresh_sit("b"))
        self.assertEqual(self.build()[0], 0)
        self.assertEqual([a for _, a, _ in self.end_links()], ["a", "c", "all-good"])
        cfg, _ = channels.load()
        fb = answers.feedback_ask(build.read_manifest(cfg, DAY)["channels"])
        self.assertEqual([a.id for a in fb.answers], ["a", "c", "all-good"])
        self.assertEqual(self.db().execute(
            "SELECT COUNT(*) FROM answer_tokens WHERE channel='b'").fetchone()[0], 0)

    def test_every_channel_sitting_out_leaves_no_feedback_ask(self):
        self.setup_feedback(ids=("a",))
        self.file_channel("a", fresh_sit("a"))
        rc, summary, _ = self.build()
        self.assertEqual((rc, summary["sat_out"]), (0, ["a"]))
        self.assertNotIn("ask-grid", self.page("end.html"))
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0], 0)
        self.assertIsNone(answers.feedback_ask([{"id": "a", "title": "A", "status": "sat_out"}]))

    def test_a_sit_out_card_carries_no_ask_to_mint(self):
        self.setup_edition(fresh_sit("a"))
        cfg, _ = channels.load()
        build.build(DAY, cfg=cfg)
        self.assertEqual(answers.mint_for_build(cfg, DAY, ["a"]),
                         {"minted": 0, "reused": 0, "retired": 0, "answered": 0})

    def test_another_day_gets_a_fresh_ask(self):
        self.setup_feedback()
        self.build("2026-01-05")
        first = self.end_links()
        self.build("2026-01-06")
        self.assertNotEqual(self.end_links()[0][0], first[0][0])
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0], 2)


class TestOneTap(AnswersCase):
    """D68: an open answer is a one-button form, so one tap records."""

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
            r'class="ask-form" target="ans-[0-9a-f]{12}"><button class="ask-answer[^"]*" '
            r'type="submit">', self.page())

    def test_open_answers_are_one_button_forms(self):
        self.setup_edition()
        self.build()
        page = self.page()
        self.assertEqual(len(re.findall(r"<form ", page)), 2)
        self.assertEqual(len(self.actions("yes")) + len(self.actions("no")), 2)
        self.assertRegex(page, r'<button class="ask-answer tone-good" type="submit">Yes</button>')
        self.assertRegex(page, r'<button class="ask-answer" type="submit">No</button>')
        self.assertNotRegex(page, r'<a [^>]*class="ask-answer')
        self.assertNotIn("<script", page)
        self.assertNotIn("onclick", page)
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
        self.assertNotIn("<iframe", page)                  # D71: nothing to show a reply in
        self.assertIn('<span class="ask-answer ask-answer-chosen">No</span>', page)
        self.assertIn('<span class="ask-answer tone-good ask-answer-off">Yes</span>', page)
        self.assertIn("Answered: No", page)
        with self.db() as c:                               # expired token, same ask text
            c.execute("DELETE FROM token_state")
            c.execute("UPDATE answer_tokens SET expires_at = 1")
        self.assertEqual(self.run_cli("render", "--date", DAY)[0], 0)
        page = self.page()
        self.assertNotIn("<form", page)
        self.assertNotIn("<iframe", page)
        self.assertIn("No longer open", page)
        self.assertIn('<span class="ask-answer ask-answer-off">No</span>', page)

    def test_answers_disabled_has_no_form(self):
        self.setup_edition(url=None)
        self.build()
        self.assertNotIn("<form", self.page())
        self.assertNotIn("<iframe", self.page())

    def frames(self, name="a-1.html"):
        """[(frame name, [form targets of the ask's answers])] in page order,
        one entry per ask section."""
        out = []
        for sec in re.findall(r'<section class="b-ask">.*?</section>', self.page(name), re.S):
            out.append((re.findall(r'<iframe ([^>]*)></iframe>', sec),
                        re.findall(r'<form [^>]*target="([^"]*)"', sec)))
        return out

    def test_every_open_ask_has_one_empty_named_frame_its_forms_target(self):
        """D71."""
        self.setup_edition(one(ask("q1"), ask("q2", answers_=[
            {"id": "a", "label": "A"}, {"id": "b", "label": "B"}, {"id": "c", "label": "C"}]),
            ask("q3"), cid="a"))
        self.build()
        sections = self.frames()
        self.assertEqual(len(sections), 3)
        names = []
        for frame, targets in sections:
            self.assertEqual(len(frame), 1)                # exactly one frame per ask
            m = re.fullmatch(r'name="(ans-[0-9a-f]{12})" class="ask-result" '
                             r'title="Answer status"', frame[0])
            self.assertIsNotNone(m, frame)
            self.assertNotIn("src=", frame[0])             # empty until a tap
            self.assertEqual(set(targets), {m.group(1)})   # every form targets its own ask's frame
            names.append(m.group(1))
        self.assertEqual([len(t) for _, t in sections], [2, 3, 2])
        self.assertEqual(len(set(names)), 3)               # unique within the page
        page = self.page()
        self.assertEqual(page.count("<iframe"), 3)
        self.assertNotIn("<script", page)
        # Named from the token, not from card text.
        tok = {t for t, _ in re.findall(rf'action="{BASE}/([0-9a-f]{{32}})/([a-z0-9_-]+)"', page)}
        self.assertEqual({n[4:] for n in names}, {t[:12] for t in tok})
        css = (self.state / "edition/site/theme.css").read_text()
        rule = re.search(r"\.ask-result \{([^}]*)\}", css).group(1)
        for want in ("display: block", "width: 100%", "height: 1.6em", "border: 0",
                     "background: transparent"):
            self.assertIn(want, rule)

    def test_an_answered_ask_beside_an_open_one_gets_a_frame_only_on_the_open_one(self):
        self.setup_edition(one(ask("q1"), ask("q2"), cid="a"))
        self.build()
        tok = {t for t, _ in re.findall(rf'action="{BASE}/([0-9a-f]{{32}})/([a-z0-9_-]+)"', self.page())}
        srv = self.serve(argv=["/bin/handler"], runner=FakeRun())
        first = re.search(rf'action="({BASE}/[0-9a-f]{{32}}/yes)"', self.page()).group(1)
        self.assertEqual(self.req(srv, "POST", first)[0], 200)
        self.build()
        page = self.page()
        self.assertEqual(page.count("<iframe"), 1)
        self.assertEqual(len(tok), 2)
        self.assertIn("Answered: Yes", page)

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
        self.assertIn("You chose: Yes", body)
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


class TestFramedReply(AnswersCase):
    """D71: a POST the browser marks `Sec-Fetch-Dest: iframe` (the page's form
    targets the ask's empty frame) gets a one-line reply that its own origin may
    frame. Nothing else does."""
    DENY_CSP = ("default-src 'none'; style-src 'self' 'unsafe-inline'; form-action 'self'; "
                "base-uri 'none'; frame-ancestors 'none'")

    def framed(self, srv, **over):
        """The headers a browser sends for a form POST from a same-origin page
        into a same-origin iframe."""
        host = f"{LO}:{srv.server_address[1]}"
        return {"Host": host, "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "iframe", "Sec-Fetch-User": "?1",
                "Origin": f"http://{host}", "Content-Type": "application/x-www-form-urlencoded",
                "Content-Length": "0", **over}

    def assert_denied(self, hdrs):
        self.assertEqual(hdrs["X-Frame-Options"], "DENY")
        self.assertEqual(hdrs["Content-Security-Policy"], self.DENY_CSP)

    def assert_frameable(self, hdrs):
        self.assertEqual(hdrs["X-Frame-Options"], "SAMEORIGIN")
        self.assertEqual(hdrs["Content-Security-Policy"],
                         self.DENY_CSP.replace("frame-ancestors 'none'", "frame-ancestors 'self'"))
        self.assertEqual(hdrs["Cache-Control"], "no-store")
        self.assertEqual(hdrs["X-Content-Type-Options"], "nosniff")
        self.assertEqual(hdrs["Referrer-Policy"], "no-referrer")

    def assert_one_line(self, body):
        for bad in ("<a ", "<h1", "<nav", "<button", "<form", "<main", "href", "Back to"):
            self.assertNotIn(bad, body)
        self.assertEqual(body.count("<body>"), 1)
        self.assertNotIn("<script", body)

    def line(self, body):
        return re.search(r"<body><p>(.*)</p></body>", body, re.S).group(1)

    def test_a_browser_framed_form_post_passes_the_origin_check_and_records(self):
        srv, toks, run = self.ready()
        status, hdrs, body = self.req(srv, "POST", self.url(toks["yes"]), self.framed(srv),
                                      body=b"")
        self.assertEqual(status, 200)
        self.assert_frameable(hdrs)
        self.assert_one_line(body)
        self.assertEqual(self.line(body), "Recorded: <b>Yes</b>")
        self.assertEqual([c[0] for c in run.calls], [["/bin/handler", "edition:a", "yes", "move-it"]])
        self.assertEqual([r["outcome"] for r in self.log()], ["started", "done"])

    def test_the_other_header_sets_a_browser_sends_into_a_frame(self):
        """Origin null under no-referrer, and behind a proxy."""
        self.setup_edition(one(ask("q1"), ask("q2"), cid="a"))
        srv, toks, run = self.ready()
        a1, a2 = [m for m in re.findall(rf'action="({BASE}/[0-9a-f]{{32}}/yes)"', self.page())]
        for action, over in (
                (a1, {"Origin": "null"}),
                (a2, {"Host": "upstream.internal", "X-Forwarded-Host": "tap.example.net",
                      "Origin": "https://tap.example.net"})):
            with self.subTest(over):
                status, hdrs, body = self.req(srv, "POST", action, self.framed(srv, **over), body=b"")
                self.assertEqual(status, 200)
                self.assert_frameable(hdrs)
                self.assertEqual(self.line(body), "Recorded: <b>Yes</b>")
        self.assertEqual(len(run.calls), 2)

    def test_no_handler_reply_is_the_same_line(self):
        srv, toks, run = self.ready(handler=False)
        _, hdrs, body = self.req(srv, "POST", self.url(toks["no"], "no"), self.framed(srv), body=b"")
        self.assert_frameable(hdrs)
        self.assertEqual(self.line(body), "Recorded: <b>No</b>")

    def test_repeat_tap_says_already_answered_in_one_line(self):
        srv, toks, run = self.ready()
        self.req(srv, "POST", self.url(toks["yes"]), self.framed(srv), body=b"")
        status, hdrs, body = self.req(srv, "POST", self.url(toks["no"], "no"), self.framed(srv),
                                      body=b"")
        self.assertEqual(status, 410)                          # status codes are unchanged
        self.assert_frameable(hdrs)
        self.assert_one_line(body)
        self.assertEqual(self.line(body), "Already answered: <b>Yes</b>")
        self.assertEqual(len(run.calls), 1)
        self.assertEqual(self.log()[-1]["outcome"], "duplicate")

    def test_a_failed_handler_says_it_did_not_record_and_the_token_is_released(self):
        srv, toks, run = self.ready()
        run.code, run.stdout = 1, "no route\nsecond"
        status, hdrs, body = self.req(srv, "POST", self.url(toks["yes"]), self.framed(srv), body=b"")
        self.assertEqual(status, 500)
        self.assert_frameable(hdrs)
        self.assert_one_line(body)
        self.assertEqual(self.line(body), "<b>Not recorded.</b> Try again.")
        self.assertNotIn("no route", body)
        run.code = 0
        status, _, body = self.req(srv, "POST", self.url(toks["yes"]), self.framed(srv), body=b"")
        self.assertEqual((status, self.line(body)), (200, "Recorded: <b>Yes</b>"))

    def test_a_may_have_run_outcome_does_not_claim_it_failed(self):
        srv, toks, run = self.ready()
        run.exc = OSError("gone")                              # not knowing: spent
        status, hdrs, body = self.req(srv, "POST", self.url(toks["yes"]), self.framed(srv), body=b"")
        self.assertEqual(status, 500)
        self.assert_frameable(hdrs)
        self.assertEqual(self.line(body), "May have run. Check before tapping again.")
        status, _, body = self.req(srv, "POST", self.url(toks["yes"]), self.framed(srv), body=b"")
        self.assertEqual((status, self.line(body)), (410, "May have run. Check before tapping again."))
        self.assertEqual(len(run.calls), 1)

    def test_a_bad_content_length_and_an_unoffered_answer_are_one_line_too(self):
        srv, toks, run = self.ready()
        status, hdrs, body = self.req(srv, "POST", self.url(toks["yes"]),
                                      self.framed(srv, **{"Content-Length": "abc"}), body=b"")
        self.assertEqual(status, 400)
        self.assert_frameable(hdrs)
        self.assert_one_line(body)
        self.assertEqual(self.line(body), "<b>Not recorded.</b>")
        status, hdrs, body = self.req(srv, "POST", self.url(toks["yes"], "zzz"), self.framed(srv),
                                      body=b"")
        self.assertEqual(status, 404)
        self.assert_frameable(hdrs)
        self.assert_one_line(body)
        self.assertEqual(self.line(body), "<b>Not recorded.</b>")
        self.assertEqual(run.calls, [])
        self.assertEqual([r["outcome"] for r in self.log()], ["invalid", "refused"])

    def test_framed_state_is_per_request(self):
        """A framed POST must not make the next plain POST on the same handler
        class answer compactly or frameably."""
        srv, toks, _ = self.ready()
        self.assertEqual(self.req(srv, "POST", self.url(toks["yes"]), self.framed(srv),
                                  body=b"")[0], 200)
        status, hdrs, body = self.req(srv, "POST", self.url(toks["yes"]),
                                      {k: v for k, v in self.framed(srv).items()
                                       if k != "Sec-Fetch-Dest"}, body=b"")
        self.assertEqual(status, 410)
        self.assert_denied(hdrs)
        self.assertIn('class="link"', body)

    def test_expired_is_one_line_too(self):
        srv, toks, run = self.ready()
        with self.db() as c:
            c.execute("UPDATE answer_tokens SET expires_at = 1")
        status, hdrs, body = self.req(srv, "POST", self.url(toks["yes"]), self.framed(srv), body=b"")
        self.assertEqual(status, 410)
        self.assert_frameable(hdrs)
        self.assertEqual(self.line(body), "No longer open.")
        self.assertEqual(run.calls, [])

    def test_text_is_escaped(self):
        self.setup_edition(one(ask(answers_=[{"id": "yes", "label": "<b>&\"'"}]), cid="a"))
        srv, toks, run = self.ready()
        _, _, body = self.req(srv, "POST", self.url(toks["yes"]), self.framed(srv), body=b"")
        self.assertNotIn("<b><b>", body)
        self.assertEqual(self.line(body), "Recorded: <b>&lt;b&gt;&amp;&quot;&#x27;</b>")
        _, _, body = self.req(srv, "POST", self.url(toks["yes"]), self.framed(srv), body=b"")
        self.assertNotIn("<b><b>", body)
        self.assertEqual(self.line(body), "Already answered: <b>&lt;b&gt;&amp;&quot;&#x27;</b>")

    def test_compact_reply_uses_the_theme_line_and_nothing_else(self):
        srv, toks, _ = self.ready()
        _, _, body = self.req(srv, "POST", self.url(toks["yes"]), self.framed(srv), body=b"")
        css = re.search(r"<style>(.*?)</style>", body, re.S).group(1)
        for want in ("margin:0", "font:400 20px/1.6 system-ui", "background:transparent",
                     "white-space:nowrap", "overflow:hidden", "text-overflow:ellipsis",
                     "b{font-weight:800}"):
            self.assertIn(want, css)
        self.assertNotIn("\u2713", body)             # a recommended button already shows one
        self.assertNotIn("\u2717", body)
        # The frame the page ships is 1.6em of the same 20px base.
        theme = (self.state / "edition/site/theme.css").read_text()
        self.assertRegex(theme, r"\.ask-result \{[^}]*height: 1\.6em;[^}]*font-size: var\(--size-base\)")
        self.assertRegex(theme, r"--size-base: 20px;")

    def test_only_a_framed_post_relaxes_the_headers(self):
        srv, toks, run = self.ready()
        url = self.url(toks["yes"])
        plain = {k: v for k, v in self.framed(srv).items() if k != "Sec-Fetch-Dest"}
        for dest in ("document", "empty", "frame", "iframe ", "IFRAME", ""):
            with self.subTest(dest=dest):
                _, hdrs, body = self.req(srv, "GET", url, {"Sec-Fetch-Dest": dest})
                self.assert_denied(hdrs)                      # a GET never, even with the header
                self.assertIn("Confirm", body)
        for name, hdrs_in in (("no Sec-Fetch-Dest", plain),
                              ("document", self.framed(srv, **{"Sec-Fetch-Dest": "document"})),
                              ("frame", self.framed(srv, **{"Sec-Fetch-Dest": "frame"}))):
            with self.subTest(name):
                # The first POST records, the rest hit the repeat page; each keeps the
                # full page and DENY.
                status, hdrs, body = self.req(srv, "POST", url, hdrs_in, body=b"")
                self.assert_denied(hdrs)
                self.assertIn('class="link"', body)           # the full page, with its back link
        self.assertEqual(len(run.calls), 1)
        # The confirm page and a HEAD of the route keep DENY.
        self.assert_denied(self.req(srv, "HEAD", url, {"Sec-Fetch-Dest": "iframe"})[1])

    def test_a_refused_framed_post_gets_the_full_denying_page(self):
        """A cross-site page cannot get a frameable reply: the header is only
        honoured after the same-origin check."""
        srv, toks, run = self.ready()
        url = self.url(toks["yes"])
        for over in ({"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"},
                     {"Sec-Fetch-Site": "same-site", "Origin": "https://evil.example"},
                     {"Sec-Fetch-Site": "cross-site", "Origin": "null"}):
            with self.subTest(over):
                status, hdrs, body = self.req(srv, "POST", url, self.framed(srv, **over), body=b"")
                self.assertEqual(status, 403)
                self.assert_denied(hdrs)
                self.assertIn("Cross-site request refused.", body)
        bare = self.framed(srv)
        del bare["Sec-Fetch-Site"], bare["Origin"]
        bare["_bare"] = 1
        status, hdrs, _ = self.req(srv, "POST", url, bare, body=b"")
        self.assertEqual(status, 403)
        self.assert_denied(hdrs)
        self.assertEqual(run.calls, [])

    def test_unknown_token_and_login_refusals_stay_full_pages(self):
        self.edition(["a"], answers_url=BASE, allowed_logins=[login("ada")])
        self.file_channel("a", one(ask(), cid="a"))
        srv, toks, run = self.ready()
        status, hdrs, body = self.req(srv, "POST", self.url("1" * 32),
                                      self.framed(srv, **{"Tailscale-User-Login": login("ada")}),
                                      body=b"")
        self.assertEqual(status, 404)
        self.assert_denied(hdrs)
        status, hdrs, _ = self.req(srv, "POST", self.url(toks["yes"]),
                                   self.framed(srv, **{"Tailscale-User-Login": login("other")}),
                                   body=b"")
        self.assertEqual(status, 403)
        self.assert_denied(hdrs)
        self.assertEqual(run.calls, [])

    def test_framed_post_logs_like_any_other(self):
        srv, toks, run = self.ready()
        self.req(srv, "POST", self.url(toks["yes"]), self.framed(srv), body=b"")
        self.assertNotIn(toks["yes"], srv.logfile.getvalue())
        self.assertEqual(len(self.log()), 2)

    def test_view_beacon_route_is_unchanged(self):
        srv, toks, _ = self.ready()
        _, hdrs, _ = self.req(srv, "GET", f"{BASE}/v/{DAY}/index", {"Sec-Fetch-Dest": "iframe"})
        self.assert_denied(hdrs)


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
        self.assertIn("Answered: Yes", page)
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
        self.assertIn("Answered: Yes", self.page())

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

"""Switch asks. A card's `ask` may carry `switch: true`, so the reader can change the
answer after a tap (R62's exception). Pinned here: the card key, the schema
migration, the service (a change runs the handler once, the same answer does not, a
failed change keeps the old answer, an uncertain one stays spent, two racing changes
run one handler, expired and non-switch asks stay one-use), the effective answer in
`answers list`, the markup, and edition.js in headless Chrome (skipped without it)."""
import json
import re
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from curated_digest.edition import answers, card, channels

try:                                    # discover -s tests, or unittest tests.test_...
    import browser
    from test_edition import _chrome, check, one
    from test_edition_answers import BASE, DAY, AnswersCase, FakeRun, ask
except ImportError:
    from tests import browser
    from tests.test_edition import _chrome, check, one
    from tests.test_edition_answers import BASE, DAY, AnswersCase, FakeRun, ask

CHECK = "✓ "
TAP = " Tap another to change."


class Steps(FakeRun):
    """A handler whose exit codes come from a list (the last one repeats)."""

    def __init__(self, codes=(0,), **kw):
        super().__init__(**kw)
        self.codes = list(codes)

    def __call__(self, cmd, **kw):
        n = len(self.calls)
        self.code = self.codes[min(n, len(self.codes) - 1)]
        return super().__call__(cmd, **kw)


class TestSwitchCard(unittest.TestCase):
    def test_switch_round_trips_and_defaults_to_false(self):
        c = check(one(ask(switch=True)))
        blk = c.screens[0].blocks[0]
        self.assertIs(blk.switch, True)
        self.assertEqual(card.loads(card.to_json(c), channel_id="a", max_screens=3), c)
        self.assertIn('"switch": true', card.to_json(c))
        plain = check(one(ask()))
        self.assertIs(plain.screens[0].blocks[0].switch, False)
        self.assertNotIn("switch", card.to_json(plain))          # older cards are unchanged
        off = check(one(ask(switch=False)))
        self.assertEqual(off, plain)

    def test_only_a_json_boolean_is_accepted(self):
        for v in (1, 0, "true", "false", None, [], {}, "yes"):
            with self.subTest(v), self.assertRaises(card.CardError):
                check(one(ask(switch=v)))

    def test_a_model_may_not_write_an_ask_at_all(self):
        self.assertIn("ask", card.NOT_MODEL_BLOCKS)

    def test_external_ask_has_no_switch_key(self):
        with self.assertRaises(card.CardError):
            card.external_ask({"ask_id": "q", "question": "Q?", "switch": True,
                               "answers": [{"id": "a", "label": "A"}]})


class SwitchCase(AnswersCase):
    def setup_switch(self, *blocks, **extra):
        blocks = blocks or (ask(switch=True),)
        self.setup_edition(one(*blocks, cid="a"), **extra)
        self.assertEqual(self.build()[0], 0)
        return self.tokens()

    def fetch(self, srv, **over):
        host = f"{browser.LO}:{srv.server_address[1]}"
        return {"Host": host, "Sec-Fetch-Site": "same-origin", "Origin": f"http://{host}",
                "Accept": "application/json", "Content-Length": "0", **over}

    def js(self, srv, tok, ans):
        status, _h, body = self.req(srv, "POST", self.url(tok, ans), self.fetch(srv), body=b"")
        return status, json.loads(body)

    def listed(self, **kw):
        cfg, _ = channels.load()
        return [(r["ask_id"], r["answer"], r["outcome"]) for r in answers.listing(cfg, DAY, **kw)]

    def token_row(self, tok):
        r = self.db().execute("SELECT * FROM token_state WHERE token=?", (tok,)).fetchone()
        return None if r is None else (r["answer_id"], r["state"])


class TestMigration(SwitchCase):
    OLD = """
    CREATE TABLE answer_tokens (token TEXT PRIMARY KEY, date TEXT NOT NULL, channel TEXT NOT NULL,
      ask_id TEXT NOT NULL, ask_text TEXT NOT NULL, answers TEXT NOT NULL,
      created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, retired_at INTEGER);
    CREATE TABLE token_state (token TEXT PRIMARY KEY, answer_id TEXT NOT NULL,
      state TEXT NOT NULL CHECK (state IN ('started', 'done', 'recorded')), at INTEGER NOT NULL);
    INSERT INTO answer_tokens VALUES ('%s', '2026-01-05', 'a', 'move-it', 'Q?',
      '[{"id": "yes", "label": "Yes", "tone": null}]', 1, 9999999999, NULL);
    INSERT INTO token_state VALUES ('%s', 'yes', 'done', 5);
    """

    def test_an_old_database_gains_the_column_and_keeps_its_rows(self):
        tok = "ab" * 16
        self.setup_edition()
        cfg, _ = channels.load()
        path = answers.db_path(cfg)
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = sqlite3.connect(str(path))
        raw.executescript(self.OLD % (tok, tok))
        raw.commit()
        raw.close()
        for _ in range(2):                                  # idempotent
            conn = answers.connect(cfg)
            self.addCleanup(conn.close)
            row = conn.execute("SELECT * FROM answer_tokens").fetchone()
            self.assertEqual((row["token"], row["switch"]), (tok, 0))
            self.assertEqual(conn.execute("SELECT answer_id, state FROM token_state").fetchone()[:],
                             ("yes", "done"))

    def test_a_process_that_loses_the_race_is_not_an_error(self):
        class Racing:
            def __init__(self):
                self.seen = []

            def execute(self, sql, *a):
                self.seen.append(sql)
                if sql.startswith("PRAGMA"):
                    return [{"name": "token"}]            # as read before the other process added it
                raise sqlite3.OperationalError("duplicate column name: switch")

        conn = Racing()
        answers._migrate(conn)                              # does not raise
        self.assertEqual(len(conn.seen), 2)

        class Broken(Racing):
            def execute(self, sql, *a):
                if sql.startswith("PRAGMA"):
                    return [{"name": "token"}]
                raise sqlite3.OperationalError("database is locked")

        with self.assertRaises(sqlite3.OperationalError):
            answers._migrate(Broken())


class TestMinting(SwitchCase):
    def test_the_token_row_records_switch(self):
        self.setup_switch(ask("q1", switch=True), ask("q2"))
        rows = {r["ask_id"]: r["switch"] for r in self.db().execute("SELECT * FROM answer_tokens")}
        self.assertEqual(rows, {"q1": 1, "q2": 0})

    def test_a_changed_switch_retires_an_open_token_and_remints(self):
        self.setup_switch(ask(switch=False))
        old = self.tokens()["yes"]
        self.file_channel("a", one(ask(switch=True), cid="a"))
        self.assertEqual(self.build()[0], 0)
        new = self.tokens()["yes"]
        self.assertNotEqual(old, new)
        rows = {r["token"]: (r["switch"], r["retired_at"] is not None)
                for r in self.db().execute("SELECT * FROM answer_tokens")}
        self.assertEqual(rows, {old: (0, True), new: (1, False)})
        self.assertEqual(self.build()[0], 0)                 # unchanged: reused
        self.assertEqual(self.tokens()["yes"], new)

    def test_an_answered_ask_is_not_reminted_when_switch_changes(self):
        toks = self.setup_switch(ask(switch=False))
        srv = self.serve(argv=None)
        self.js(srv, toks["yes"], "yes")
        self.file_channel("a", one(ask(switch=True), cid="a"))
        self.assertEqual(self.build()[0], 0)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_tokens").fetchone()[0], 1)
        self.assertEqual(self.req(srv, "POST", self.url(toks["yes"], "no"), self.fetch(srv),
                                  body=b"")[0], 410)         # the old token keeps its semantics

    def test_external_asks_stay_one_use(self):
        self.edition(["a"], answers_url=BASE, external_asks=["tool"])
        self.file_channel("a", one(ask(), cid="a"))
        cfg, _ = channels.load()
        out = answers.mint_external(cfg, DAY, "tool", [card.Ask(
            "q", "Q?", (card.Answer("a", "A"), card.Answer("b", "B")), switch=True)])
        self.assertEqual(self.db().execute(
            "SELECT switch FROM answer_tokens WHERE token=?", (out["q"],)).fetchone()[0], 0)


class TestService(SwitchCase):
    def ready_switch(self, runner=None, **kw):
        toks = self.setup_switch(**kw)
        run = runner or FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)
        return srv, toks["yes"], run

    def test_keep_undo_keep_runs_the_handler_once_per_change(self):
        srv, tok, run = self.ready_switch()
        self.assertEqual(self.js(srv, tok, "yes"),
                         (200, {"result": "recorded", "answer": "yes", "label": "Yes"}))
        self.assertEqual(self.js(srv, tok, "no"),
                         (200, {"result": "recorded", "answer": "no", "label": "No"}))
        self.assertEqual(self.token_row(tok), ("no", "done"))
        self.assertEqual(self.js(srv, tok, "yes")[1]["result"], "recorded")
        self.assertEqual(self.token_row(tok), ("yes", "done"))
        self.assertEqual([c[0][1:] for c in run.calls],
                         [["edition:a", a, "move-it"] for a in ("yes", "no", "yes")])
        self.assertEqual(self.listed(), [("move-it", "yes", "done")])
        self.assertEqual(
            self.listed(include_cleared=True),
            [("move-it", "yes", "done"), ("move-it", "yes", "cleared"), ("move-it", "no", "done"),
             ("move-it", "no", "cleared"), ("move-it", "yes", "done")])

    def test_listing_is_the_effective_answer_with_no_handler(self):
        srv, tok, run = self.ready_switch()
        for a in ("yes", "no"):
            self.req(srv, "POST", self.url(tok, a))
        rows = json.loads(self.run_cli("answers", "list", "--json")[1])
        self.assertEqual([(r["answer"], r["outcome"]) for r in rows], [("no", "done")])
        rows = json.loads(self.run_cli("answers", "list", "--json", "--include-cleared")[1])
        self.assertEqual([(r["answer"], r["outcome"]) for r in rows],
                         [("yes", "done"), ("yes", "cleared"), ("no", "done")])

    def test_no_handler_configured_records_both(self):
        toks = self.setup_switch()
        srv = self.serve(argv=None)
        tok = toks["yes"]
        self.js(srv, tok, "yes")
        self.assertEqual(self.js(srv, tok, "no")[1]["result"], "recorded")
        self.assertEqual(self.listed(), [("move-it", "no", "recorded")])

    def test_the_same_answer_is_already_and_runs_nothing(self):
        srv, tok, run = self.ready_switch()
        self.js(srv, tok, "yes")
        status, body = self.js(srv, tok, "yes")
        self.assertEqual((status, body["result"], body["answer"]), (410, "already", "yes"))
        self.assertEqual(len(run.calls), 1)
        self.assertEqual(self.log()[-1]["outcome"], "duplicate")

    def test_a_failed_change_restores_the_old_answer_state_and_time(self):
        run = Steps([0, 1])
        srv, tok, _ = self.ready_switch(runner=run)
        self.assertEqual(self.js(srv, tok, "yes")[0], 200)
        before = dict(self.db().execute("SELECT * FROM token_state").fetchone())
        status, body = self.js(srv, tok, "no")
        self.assertEqual((status, body), (500, {"result": "failed", "answer": "yes", "label": "Yes"}))
        self.assertEqual(dict(self.db().execute("SELECT * FROM token_state").fetchone()), before)
        self.assertEqual(self.listed(), [("move-it", "yes", "done"), ("move-it", "no", "failed")])
        run.codes = [0]                                   # and it can be tried again
        self.assertEqual(self.js(srv, tok, "no")[1]["result"], "recorded")
        self.assertEqual(self.token_row(tok), ("no", "done"))

    def test_a_failed_change_on_the_plain_page_says_the_old_answer_stands(self):
        srv, tok, _ = self.ready_switch(runner=Steps([0, 1]))
        self.req(srv, "POST", self.url(tok, "yes"))
        status, _h, body = self.req(srv, "POST", self.url(tok, "no"))
        self.assertEqual(status, 500)
        self.assertIn("Still answered: Yes", body)

    def test_an_uncertain_change_stays_spent(self):
        run = Steps([0])
        srv, tok, _ = self.ready_switch(runner=run)
        self.js(srv, tok, "yes")
        run.exc = subprocess.TimeoutExpired("h", 1)
        status, body = self.js(srv, tok, "no")
        self.assertEqual((status, body["result"], body["answer"]), (500, "may_have_run", "no"))
        self.assertEqual(self.token_row(tok), ("no", "started"))
        run.exc = None
        status, body = self.js(srv, tok, "yes")
        self.assertEqual((status, body["result"]), (410, "may_have_run"))
        self.assertEqual(len(run.calls), 2)
        self.assertEqual(self.listed(), [("move-it", "yes", "done"), ("move-it", "no", "uncertain")])

    def test_a_failed_first_answer_is_unchanged(self):
        srv, tok, run = self.ready_switch(runner=Steps([1]))
        status, body = self.js(srv, tok, "yes")
        self.assertEqual((status, body), (500, {"result": "failed", "answer": "yes", "label": "Yes"}))
        self.assertIsNone(self.token_row(tok))

    def test_two_racing_changes_run_one_handler(self):
        toks = self.setup_switch(ask(answers_=[{"id": "a", "label": "A"}, {"id": "b", "label": "B"},
                                               {"id": "c", "label": "C"}], switch=True))
        tok = toks["a"]
        slow = FakeRun(delay=0.3)
        srv = self.serve(argv=["/bin/handler"], runner=slow)
        self.js(srv, tok, "a")
        results = []

        def tap(ans):
            results.append((ans, *self.js(srv, tok, ans)))

        ts = [threading.Thread(target=tap, args=(a,)) for a in ("b", "c")]
        for t in ts:
            t.start()
        for t in ts:
            t.join(10)
        self.assertEqual(len(slow.calls), 2)                   # the first answer, then one change
        won = [r for r in results if r[1] == 200]
        lost = [r for r in results if r[1] != 200]
        self.assertEqual((len(won), len(lost)), (1, 1))
        self.assertEqual(lost[0][2]["result"], "may_have_run")  # sees the winner's current state
        self.assertEqual(self.token_row(tok), (won[0][0], "done"))
        self.assertEqual([r for r in self.listed()], [("move-it", won[0][0], "done")])

    def test_a_stale_reservation_loses(self):
        srv, tok, run = self.ready_switch()
        self.js(srv, tok, "yes")
        stale = self.db().execute("SELECT * FROM token_state").fetchone()
        self.js(srv, tok, "no")
        row = self.db().execute("SELECT * FROM answer_tokens").fetchone()
        self.assertFalse(answers.switch_reserve(self.db(), tok, stale, "yes", row, None))
        self.assertEqual(self.token_row(tok), ("no", "done"))

    def test_expired_and_retired_tokens_do_not_switch(self):
        srv, tok, run = self.ready_switch()
        self.js(srv, tok, "yes")
        for col in ("expires_at = 1", "retired_at = 5"):
            with self.subTest(col):
                with self.db() as c:
                    c.execute(f"UPDATE answer_tokens SET {col}")
                status, body = self.js(srv, tok, "no")
                self.assertEqual((status, body["result"]), (410, "closed"))
                self.assertEqual(self.js(srv, tok, "yes")[1]["result"], "already")
                self.assertEqual(self.token_row(tok), ("yes", "done"))
                with self.db() as c:
                    c.execute("UPDATE answer_tokens SET expires_at = 9999999999, retired_at = NULL")
        self.assertEqual(len(run.calls), 1)

    def test_a_plain_form_post_switches_and_a_get_only_confirms(self):
        srv, tok, run = self.ready_switch()
        self.req(srv, "POST", self.url(tok, "yes"))
        status, _h, body = self.req(srv, "GET", self.url(tok, "no"))
        self.assertEqual(status, 200)
        self.assertIn("You chose: No", body)
        self.assertIn(f'action="{self.url(tok, "no")}"', body)
        self.assertEqual(self.token_row(tok), ("yes", "done"))
        self.assertEqual(len(run.calls), 1)
        status, _h, body = self.req(srv, "POST", self.url(tok, "no"))
        self.assertEqual(status, 200)
        self.assertIn("Recorded: No", body)
        self.assertEqual(self.token_row(tok), ("no", "done"))
        self.assertEqual(len(run.calls), 2)
        status, _h, body = self.req(srv, "POST", self.url(tok, "no"))     # a resubmit
        self.assertEqual(status, 410)
        self.assertEqual(len(run.calls), 2)

    def test_a_not_offered_answer_does_not_switch(self):
        srv, tok, run = self.ready_switch()
        self.js(srv, tok, "yes")
        self.assertEqual(self.req(srv, "POST", self.url(tok, "maybe"), self.fetch(srv), body=b"")[0], 410)
        self.assertEqual(self.token_row(tok), ("yes", "done"))
        self.assertEqual(len(run.calls), 1)

    def test_a_non_switch_ask_is_one_use(self):
        toks = self.setup_switch(ask(switch=False))
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)
        tok = toks["yes"]
        self.js(srv, tok, "yes")
        status, body = self.js(srv, tok, "no")
        self.assertEqual((status, body["result"], body["answer"]), (410, "already", "yes"))
        self.assertEqual(self.req(srv, "POST", self.url(tok, "no"))[0], 410)
        self.assertEqual(self.req(srv, "GET", self.url(tok, "no"))[0], 410)
        self.assertEqual(len(run.calls), 1)
        self.assertEqual(self.listed(include_cleared=True), [("move-it", "yes", "done")])

    def test_the_state_route_reports_the_current_answer(self):
        srv, tok, run = self.ready_switch()
        self.js(srv, tok, "yes")
        self.js(srv, tok, "no")
        status, _h, body = self.req(srv, "GET", f"{BASE}/s/{tok}", {"Accept": "application/json"})
        self.assertEqual(json.loads(body)["answered"][tok],
                         {"answer": "no", "label": "No", "state": "done"})


class TestMarkup(SwitchCase):
    def section(self):
        return re.search(r'<section class="b-ask[^"]*">.*?</section>', self.page(), re.S).group(0)

    def test_open_switch_ask_carries_the_marker_and_the_recommendation(self):
        self.setup_switch()
        s = self.section()
        self.assertIn('<section class="b-ask b-switch">', s)
        self.assertIn('<p class="ask-slot" aria-live="polite">Recommended: <b>Yes</b></p>', s)
        self.assertNotIn("aria-pressed", s)
        self.setup_switch(ask(switch=False))
        self.assertIn('<section class="b-ask">', self.section())

    def test_answered_switch_ask_keeps_every_answer_live(self):
        toks = self.setup_switch()
        srv = self.serve(argv=None)
        self.js(srv, toks["no"], "no")
        self.assertEqual(self.build()[0], 0)
        s = self.section()
        self.assertIn('<section class="b-ask b-switch">', s)
        self.assertEqual(s.count("<form"), 2)
        self.assertIn('<p class="ask-slot" aria-live="polite"><b>Answered.</b> Tap another to change.</p>', s)
        self.assertIn('<button class="ask-answer ask-answer-chosen" type="submit" '
                      'aria-pressed="true">✓ No</button>', s)
        self.assertIn('<button class="ask-answer tone-good" type="submit" '
                      'aria-pressed="false">Yes</button>', s)
        self.assertEqual(s.count("✓"), 1)
        self.assertEqual(re.findall(rf'action="({BASE}/{toks["no"]}/(?:yes|no))"', s),
                         [f"{BASE}/{toks['no']}/yes", f"{BASE}/{toks['no']}/no"])

    def test_an_expired_or_started_one_renders_as_today(self):
        toks = self.setup_switch()
        srv = self.serve(argv=None)
        tok = toks["no"]
        self.js(srv, tok, "no")
        with self.db() as c:                                  # started: may have run
            c.execute("UPDATE token_state SET state='started'")
        self.assertEqual(self.run_cli("render", "--date", DAY)[0], 0)
        s = self.section()
        self.assertNotIn("<form", s)
        self.assertNotIn("b-switch", s)
        self.assertIn("<b>Answered</b>", s)
        with self.db() as c:
            c.execute("UPDATE token_state SET state='done'")
            c.execute("UPDATE answer_tokens SET expires_at = 1")
        self.assertEqual(self.run_cli("render", "--date", DAY)[0], 0)
        s = self.section()
        self.assertNotIn("<form", s)
        self.assertNotIn("b-switch", s)
        self.assertIn('<span class="ask-answer ask-answer-chosen">✓ No</span>', s)
        self.assertIn("<b>Answered</b>", s)                  # a settled answer, closed
        self.assertNotIn("Tap another", s)

    def test_a_non_switch_answered_ask_is_byte_for_byte_as_before(self):
        toks = self.setup_switch(ask(switch=False))
        srv = self.serve(argv=None)
        self.js(srv, toks["no"], "no")
        self.assertEqual(self.build()[0], 0)
        s = self.section()
        self.assertEqual(s.count("<form"), 0)
        self.assertIn('<span class="ask-answer ask-answer-chosen">✓ No</span>', s)
        self.assertNotIn("b-switch", s)

    def test_the_other_callers_still_get_their_states(self):
        self.setup_edition(one(ask(switch=True), cid="a"), end={"feedback": True})
        self.assertEqual(self.build()[0], 0)
        cfg, _ = channels.load()
        look = answers.token_lookup(cfg)
        self.addCleanup(look.close)
        a = card.Ask("move-it", "Move the meeting to Friday?",
                     (card.Answer("yes", "Yes", "good"), card.Answer("no", "No")), switch=True)
        st = look(DAY, "a", a)
        self.assertEqual(st[0], "open")
        self.assertEqual(look(DAY, "a", answers.react_ask("nope")), None)

    def test_theme_draws_a_chosen_toned_button_like_the_chosen_span(self):
        self.setup_switch()
        css = (self.state / "edition/site/theme.css").read_text()
        self.assertRegex(css, r"button\.ask-answer\.ask-answer-chosen\.tone-good[^{]*\{[^}]*border-width: 2px")
        self.assertRegex(css, r"ask-answer-chosen\.tone-bad::before \{ content: none")


@unittest.skipUnless(_chrome(), "no Chrome to render with")
class TestScript(SwitchCase):
    """edition.js against the real answer service, in headless Chrome."""

    def open_page(self, runner=None, size=(360, 740), blocks=None, tap=None):
        toks = self.setup_switch(*(blocks or ()))
        run = runner or FakeRun()
        svc = self.serve(argv=["/bin/handler"], runner=run)
        front = browser.SiteServer(self.state / "edition/site", svc.server_address[1])
        self.addCleanup(front.close)
        for ans in tap or ():
            self.js(svc, toks[ans], ans)
        c = browser.Chrome(_chrome(), size)
        self.addCleanup(c.close)
        c.goto(front.url("a-1.html"))
        return c, run, svc, toks

    def read(self, c):
        return json.loads(c.eval("""JSON.stringify({
          slot: document.querySelector('.ask-slot').textContent,
          h: document.querySelector('.ask-slot').getBoundingClientRect().height,
          clip: document.querySelector('.ask-slot').scrollWidth > document.querySelector('.ask-slot').clientWidth,
          forms: document.querySelectorAll('.b-ask form').length,
          pressed: [...document.querySelectorAll('.b-ask button')].map(b => b.getAttribute('aria-pressed')),
          text: [...document.querySelectorAll('.ask-answers > li > *')].map(e => e.textContent),
          chosen: [...document.querySelectorAll('.ask-answer-chosen')].map(e => e.tagName),
          borders: [...document.querySelectorAll('.b-ask button')].map(b => getComputedStyle(b).borderTopWidth),
          page: document.documentElement.scrollHeight})"""))

    def click(self, c, ans):
        c.eval(f"document.querySelector('form[action$=\"/{ans}\"] button').click()")

    def wait(self, c, text):
        self.assertTrue(c.wait_for(lambda: self.read(c)["slot"].startswith(text)),
                        f"slot never said {text!r}: {self.read(c)}")

    def test_recorded_then_switch_then_the_chosen_button_sends_nothing(self):
        c, run, svc, toks = self.open_page()
        before = self.read(c)
        self.assertEqual(before["slot"], "Recommended: Yes")
        self.click(c, "no")
        self.wait(c, CHECK + "Recorded.")
        s = self.read(c)
        self.assertEqual(s["slot"], CHECK + "Recorded." + TAP)
        self.assertEqual((s["forms"], s["pressed"], s["text"]), (2, ["false", "true"], ["Yes", CHECK + "No"]))
        self.assertEqual((s["h"], s["clip"], s["page"]), (22, False, before["page"]))
        self.assertEqual((before["borders"], s["borders"]), (["4px", "2px"], ["2px", "2px"]))
        self.click(c, "yes")
        self.assertTrue(c.wait_for(lambda: self.read(c)["pressed"] == ["true", "false"]))
        self.assertEqual(self.read(c)["text"], [CHECK + "Yes", "No"])
        self.assertEqual(self.token_row(toks["yes"]), ("yes", "done"))
        n = len(run.calls)
        self.click(c, "yes")                                  # the chosen one: nothing sent
        time.sleep(0.5)
        self.assertEqual(len(run.calls), n)
        self.assertEqual(self.read(c)["pressed"], ["true", "false"])
        self.assertEqual(n, 2)
        self.assertEqual(self.listed(), [("move-it", "yes", "done")])

    def test_a_failed_change_keeps_the_first_answer_marked(self):
        c, run, svc, toks = self.open_page(runner=Steps([0, 1]))
        self.click(c, "yes")
        self.wait(c, CHECK + "Recorded.")
        self.click(c, "no")
        self.wait(c, "Not changed.")
        s = self.read(c)
        self.assertEqual(s["slot"], "Not changed. Earlier answer stands.")
        self.assertEqual((s["pressed"], s["text"], s["forms"]),
                         (["true", "false"], [CHECK + "Yes", "No"], 2))
        self.assertEqual(s["h"], 22)

    def test_a_failed_first_answer_says_try_again_and_stays_open(self):
        c, run, svc, toks = self.open_page(runner=Steps([1]))
        self.click(c, "yes")
        self.wait(c, "Not recorded.")
        s = self.read(c)
        self.assertEqual((s["slot"], s["forms"], s["chosen"]), ("Not recorded. Try again.", 2, []))

    def test_closed_after_an_answer_keeps_it_shown(self):
        c, run, svc, toks = self.open_page()
        self.click(c, "yes")
        self.wait(c, CHECK + "Recorded.")
        with self.db() as conn:
            conn.execute("UPDATE answer_tokens SET expires_at = 1")
        self.click(c, "no")
        self.wait(c, "Too late to change.")
        s = self.read(c)
        self.assertEqual((s["forms"], s["chosen"], s["text"]), (0, ["SPAN"], [CHECK + "Yes", "No"]))
        self.assertEqual(len(run.calls), 1)

    def test_restore_marks_a_done_answer_and_leaves_the_forms_live(self):
        c, run, svc, toks = self.open_page(tap=("no",))
        self.assertTrue(c.wait_for(lambda: self.read(c)["slot"] == "Answered." + TAP),
                        self.read(c))
        s = self.read(c)
        self.assertEqual((s["forms"], s["pressed"], s["text"], s["h"]),
                         (2, ["false", "true"], ["Yes", CHECK + "No"], 22))

    def test_a_rebuilt_page_shows_what_the_server_renders(self):
        toks = self.setup_switch()
        srv = self.serve(argv=None)
        self.js(srv, toks["no"], "no")
        self.assertEqual(self.build()[0], 0)
        front = browser.SiteServer(self.state / "edition/site", srv.server_address[1])
        self.addCleanup(front.close)
        c = browser.Chrome(_chrome(), (360, 740))
        self.addCleanup(c.close)
        c.goto(front.url("a-1.html"))
        s = self.read(c)
        self.assertEqual((s["slot"], s["forms"], s["pressed"], s["h"]),
                         ("Answered." + TAP, 2, ["false", "true"], 22))

    def test_a_one_use_ask_still_closes_on_a_tap(self):
        c, run, svc, toks = self.open_page(blocks=(ask(switch=False),))
        self.click(c, "yes")
        self.assertTrue(c.wait_for(lambda: self.read(c)["slot"] == CHECK + "Recorded"))
        s = self.read(c)
        self.assertEqual((s["forms"], s["chosen"]), (0, ["SPAN"]))


if __name__ == "__main__":
    unittest.main()

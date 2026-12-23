"""Pages that turn quickly, notice a newer build, and report reading time.

Three enhancements in edition.js, each optional (every page works with script
off) and each with a server or file side:

  - turning: prefetch of the pager's links and a swipe, nothing server-side
  - freshness: `stamp.json` beside the pages, and each page's own date, name
    and hash as data attributes on its `<html>` tag
  - dwell: the leaving beacon, `POST <answers_url>/d/<date>/<slug>/<seconds>`,
    a `dwell` table and `edition dwell list --json`

The unit tests pin the files and the route. The browser tests (headless Chrome
over the DevTools pipe, tests/browser.py; skipped when there is no Chrome) pin
what a reader sees: the next page comes from cache, a swipe turns it, a newer
stamp shows one line, a changed hash reloads once, a failed check does nothing,
the leaving beacon lands as a row, and with script off nothing changes."""
import hashlib
import json
import re
import sqlite3
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest.edition import answers, channels, site

try:                                    # discover -s tests, or unittest tests.test_...
    import browser
    from test_edition import _chrome, good, one
    from test_edition_answers import BASE, DAY, AnswersCase, FakeRun, ask, login
    from test_edition_views import ViewsCase
except ImportError:
    from tests import browser
    from tests.test_edition import _chrome, good, one
    from tests.test_edition_answers import BASE, DAY, AnswersCase, FakeRun, ask, login
    from tests.test_edition_views import ViewsCase

DWELL = f"{BASE}/d/{DAY}"
SAME = {"Sec-Fetch-Site": "same-origin"}        # what a browser's beacon sends


class StampCase(AnswersCase):
    def site_dir(self):
        return self.state / "edition/site"

    def built(self, **extra):
        """A three-screen channel, answers and the beacon on; returns {name: text}."""
        self.edition(["a"], answers_url=BASE, **extra)
        self.file_channel("a", good("a", screens=3))
        self.assertEqual(self.build()[0], 0)
        return {p.name: p.read_text("utf-8") for p in self.site_dir().glob("*.html")}


class TestStamp(StampCase):
    def test_stamp_lists_every_page_with_the_hash_the_page_carries(self):
        pages = self.built(end={"feedback": True})
        stamp = json.loads((self.site_dir() / "stamp.json").read_text("utf-8"))
        self.assertEqual(set(stamp), {"date", "pages"})
        self.assertEqual(stamp["date"], DAY)
        self.assertEqual(set(stamp["pages"]),
                         {n[:-len(".html")] for n in pages})
        self.assertEqual(set(stamp["pages"]), {"index", "a-1", "a-2", "a-3", "end", "not-useful"})
        for name, page in pages.items():
            slug = name[:-len(".html")]
            with self.subTest(name):
                m = re.search(r'<html data-edition-date="([^"]*)" data-page="([^"]*)" '
                              r'data-page-hash="([0-9a-f]{16})" lang="en">', page)
                self.assertTrue(m, page[:200])
                self.assertEqual((m[1], m[2], m[3]), (DAY, slug, stamp["pages"][slug]))
                # the hash is of the page without those attributes
                bare = page.replace(
                    f'<html data-edition-date="{DAY}" data-page="{slug}" '
                    f'data-page-hash="{m[3]}"', "<html", 1)
                self.assertEqual(hashlib.sha256(bare.encode()).hexdigest()[:16], m[3])
        self.assertTrue((self.site_dir() / "stamp.json").read_text().endswith("}\n"))

    def test_the_hash_moves_with_the_content_and_only_then(self):
        self.built()
        first = json.loads((self.site_dir() / "stamp.json").read_text())["pages"]
        self.assertEqual(self.build()[0], 0)                  # nothing changed
        again = json.loads((self.site_dir() / "stamp.json").read_text())["pages"]
        self.assertEqual({k: v for k, v in again.items() if k != "index"},   # index says when it was built
                         {k: v for k, v in first.items() if k != "index"})
        cfg, _ = channels.load()
        from curated_digest.edition import build
        d = build.editions_root(cfg) / DAY
        a = site.render(d, cfg.theme)
        b = site.render(d, cfg.theme)
        self.assertEqual(a["stamp.json"], b["stamp.json"])    # a render is deterministic
        card = json.loads((self.edir / "a.card.json").read_text())
        card["screens"][1]["blocks"][0]["text"] = "changed after the build"
        (self.edir / "a.card.json").write_text(json.dumps(card))
        self.assertEqual(self.build()[0], 0)
        now = json.loads((self.site_dir() / "stamp.json").read_text())["pages"]
        self.assertNotEqual(now["a-2"], first["a-2"])
        self.assertEqual((now["a-1"], now["a-3"]), (first["a-1"], first["a-3"]))

    def test_html_without_an_html_tag_is_left_alone_and_not_listed(self):
        page, digest = site._with_stamp("<p>fragment</p>", DAY, "x")
        self.assertEqual((page, digest), ("<p>fragment</p>", None))

    def test_the_stamp_carries_no_card_text(self):
        evil = '</script><img src=x onerror=alert(1)>"\''
        self.edition(["a"], answers_url=BASE)
        self.file_channel("a", one({"type": "text", "text": evil}, cid="a", title=evil))
        self.assertEqual(self.build()[0], 0)
        raw = (self.site_dir() / "stamp.json").read_text()
        self.assertNotIn("onerror", raw)
        self.assertEqual(set(json.loads(raw)["pages"]), {"index", "a-1", "end"})
        for name in ("index.html", "a-1.html", "end.html"):
            html_tag = re.search(r"<html[^>]*>", self.page(name))[0]
            self.assertNotIn("onerror", html_tag)
            self.assertNotRegex(html_tag, r"(?i)\son[a-z]+\s*=")

    def test_pages_still_have_no_inline_script_or_handlers(self):
        """The answer-script test checks the same on its fixture; this one runs it over the
        pages of a full build (home, screens, brief, end) with the stamp on."""
        b = good("b")
        b["tile"] = {"fact": "Quiet", "fyi": True}
        self.edition(["a", "b"], answers_url=BASE, end={"feedback": True})
        self.file_channel("a", one(ask(), cid="a"))
        self.file_channel("b", b)
        self.assertEqual(self.build()[0], 0)
        names = sorted(p.name for p in self.site_dir().glob("*.html"))
        self.assertIn("brief.html", names)
        for name in names:
            page = self.page(name)
            with self.subTest(name):
                self.assertEqual(page.count("<script"), 1)
                self.assertNotRegex(page, r"<script(?![^>]*\ssrc=)")
                self.assertNotRegex(page, r"(?i)[\s\"']on[a-z]+\s*=")
                self.assertNotIn("javascript:", page.lower())
                self.assertIn("script-src 'self'", page)
        self.assertEqual(self.page("index.html").count("data-page-hash="), 1)


class TestScriptSource(unittest.TestCase):
    """What the script file must and must not contain (answer-script rules, kept for reading time)."""

    def code(self):
        js = (channels.DEFAULT_THEME / "edition.js").read_text()
        return re.sub(r"/\*.*?\*/|//[^\n]*", "", js, flags=re.S)

    def test_no_forbidden_constructs(self):
        code = self.code()
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function",
                       "document.write", "setTimeout", "setInterval", "requestAnimationFrame",
                       "XMLHttpRequest", "http://", "https://", "transition", "animat",
                       "localStorage", "scrollTo", "scrollBy",
                       "WebSocket", "EventSource"):
            self.assertNotIn(banned, code, banned)
        self.assertTrue(code.isascii())

    def test_touch_listeners_are_passive_and_never_cancel_a_gesture(self):
        code = self.code()
        for ev in ("touchstart", "touchend", "touchcancel"):
            self.assertRegex(code, rf'"{ev}",[\s\S]*?\{{ passive: true \}}')
        # the one preventDefault is the answer form's submit
        self.assertEqual(code.count("preventDefault"), 1)
        self.assertRegex(code, r"function onSubmit[\s\S]*?preventDefault")

    def test_the_numbers_the_brief_asked_for(self):
        code = self.code()
        self.assertIn("SWIPE_EDGE = 40", code)
        self.assertIn("SWIPE_MIN = 60", code)
        self.assertIn("DWELL_MAX = 600", code)
        self.assertIn('cache: "no-store"', code)
        self.assertIn("sessionStorage", code)
        self.assertIn("sendBeacon", code)
        self.assertIn("Today's edition is ready", code)

    def test_navigation_only_happens_from_a_swipe_or_the_one_reload(self):
        code = self.code()
        self.assertEqual(code.count("location.assign("), 2)   # the swipe, and the answer script's toPage
        self.assertEqual(code.count("location.reload("), 1)
        self.assertNotIn("location.href =", code)
        self.assertNotIn("location.replace", code)


class DwellCase(ViewsCase):
    def ready_dwell(self, **extra):
        self.edition(["a"], answers_url=BASE, **extra)
        self.file_channel("a", one(ask(), cid="a"))
        self.assertEqual(self.build()[0], 0)
        return self.clocked()

    def dwell_rows(self):
        return [dict(r) for r in self.db().execute("SELECT * FROM dwell ORDER BY id")]


class TestDwellRoute(DwellCase):
    def test_a_beacon_post_records_one_row_and_answers_204(self):
        srv, t = self.ready_dwell()
        hdr = {**SAME, "Tailscale-User-Login": login("me"), "Content-Length": "0"}
        status, hdrs, body = self.req(srv, "POST", f"{DWELL}/a-1/42", hdr)
        self.assertEqual((status, body), (204, ""))
        self.assertEqual(hdrs["Cache-Control"], "no-store")
        self.assertEqual(hdrs["X-Content-Type-Options"], "nosniff")
        self.assertNotIn("Content-Length", hdrs)
        self.assertEqual(self.dwell_rows(), [
            {"id": 1, "at": t[0], "login": login("me"), "date": DAY, "slug": "a-1", "seconds": 42}])

    def test_the_browser_header_sets_are_accepted(self):
        """A beacon from a page of this origin: Sec-Fetch-Site same-origin, an
        Origin that is the host, the forwarded host, or null (no-referrer)."""
        srv, t = self.ready_dwell()
        host = f"{browser.LO}:{srv.server_address[1]}"
        sets = [SAME, {"Origin": f"http://{host}", "Host": host},
                {"Origin": "https://tap.example.net", "X-Forwarded-Host": "tap.example.net"},
                {"Origin": "null", **SAME}, {"Sec-Fetch-Site": "none"}]
        for i, hdr in enumerate(sets):
            with self.subTest(hdr):
                t[0] += 60
                self.assertEqual(self.req(srv, "POST", f"{DWELL}/a-1/{i}", hdr)[0], 204)
        self.assertEqual([r["seconds"] for r in self.dwell_rows()], [0, 1, 2, 3, 4])

    def test_every_page_name_and_the_whole_range_is_accepted(self):
        srv, t = self.ready_dwell()
        for slug, secs in (("index", 0), ("end", 1), ("brief", 4), ("a-1", 5), ("a-6", 599),
                           ("my.chan_2-3", 600)):
            with self.subTest(slug):
                t[0] += 60
                self.assertEqual(self.req(srv, "POST", f"{DWELL}/{slug}/{secs}", SAME)[0], 204)
        self.assertEqual([(r["slug"], r["seconds"]) for r in self.dwell_rows()],
                         [("index", 0), ("end", 1), ("brief", 4), ("a-1", 5), ("a-6", 599),
                          ("my.chan_2-3", 600)])                  # under 5 s is kept

    def test_anything_else_is_404_before_the_database(self):
        srv, _ = self.ready_dwell()
        bad = [f"{DWELL}/a-1/601", f"{DWELL}/a-1/1000", f"{DWELL}/a-1/-1", f"{DWELL}/a-1/007",
               f"{DWELL}/a-1/00", f"{DWELL}/a-1/1.5", f"{DWELL}/a-1/1e2", f"{DWELL}/a-1/abc",
               f"{DWELL}/a-1/", f"{DWELL}/a-1", f"{DWELL}/a-1/5/", f"{DWELL}/a-1/5?x=1",
               f"{DWELL}/a-1/%35", f"{DWELL}/a-1/9999999999999999999999",
               f"{DWELL}/index.html/5", f"{DWELL}/a-0/5", f"{DWELL}/a-100/5", f"{DWELL}/A-1/5",
               f"{DWELL}/x/5", f"{DWELL}/..%2fa-1/5", f"{DWELL}/a-1%0a/5",
               f"{BASE}/d/2026-02-31/index/5", f"{BASE}/d/2026-1-5/index/5",
               f"{BASE}/d//index/5", f"{BASE}/e/{DAY}/index/5", f"/d/{DAY}/index/5",
               f"{BASE}/x/d/{DAY}/index/5"]
        with unittest.mock.patch.object(answers, "connect",
                                        side_effect=AssertionError("db touched")):
            for path in bad:
                with self.subTest(path):
                    self.assertEqual(self.req(srv, "POST", path, SAME)[0], 404)
        self.assertEqual(self.dwell_rows(), [])

    def test_only_post_records(self):
        srv, _ = self.ready_dwell()
        with unittest.mock.patch.object(answers, "connect",
                                        side_effect=AssertionError("db touched")):
            for method in ("GET", "HEAD"):
                with self.subTest(method):
                    self.assertEqual(self.req(srv, method, f"{DWELL}/a-1/5", SAME)[0], 405)
        self.assertEqual(self.dwell_rows(), [])

    def test_same_origin_is_required_like_an_answer_post(self):
        srv, _ = self.ready_dwell()
        refused = [{"_bare": True},                                  # neither header
                   {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
                   {"Origin": "https://evil.example"}, {"Origin": "null"},
                   {"Origin": "https://evil.example", **SAME},
                   {"Origin": "null", "Sec-Fetch-Site": "cross-site"}]
        with unittest.mock.patch.object(answers, "connect",
                                        side_effect=AssertionError("db touched")):
            for hdr in refused:
                with self.subTest(hdr):
                    self.assertEqual(self.req(srv, "POST", f"{DWELL}/a-1/5", hdr)[0], 403)
        self.assertEqual(self.dwell_rows(), [])
        self.assertIn("cross-origin dwell", srv.logfile.getvalue())

    def test_login_is_enforced_like_answers(self):
        srv, _ = self.ready_dwell(allowed_logins=[login("me")])
        with unittest.mock.patch.object(answers, "connect",
                                        side_effect=AssertionError("db touched")):
            for hdr in ({}, {"Tailscale-User-Login": login("eve")}, {"Tailscale-User-Login": ""}):
                with self.subTest(hdr):
                    self.assertEqual(self.req(srv, "POST", f"{DWELL}/index/5",
                                              {**SAME, **hdr})[0], 403)
        self.assertEqual(self.req(srv, "POST", f"{DWELL}/index/5",
                                  {**SAME, "Tailscale-User-Login": login("me")})[0], 204)
        self.assertEqual([r["login"] for r in self.dwell_rows()], [login("me")])

    def test_host_is_enforced_like_answers(self):
        srv, _ = self.ready_dwell(allowed_hosts=["tap.example.net"])
        with unittest.mock.patch.object(answers, "connect",
                                        side_effect=AssertionError("db touched")):
            self.assertEqual(self.req(srv, "POST", f"{DWELL}/index/5",
                                      {**SAME, "Host": "evil.example"})[0], 421)
        self.assertEqual(self.req(srv, "POST", f"{DWELL}/index/5",
                                  {**SAME, "X-Forwarded-Host": "tap.example.net"})[0], 204)

    def test_a_login_is_stripped_of_control_characters(self):
        srv, _ = self.ready_dwell()
        self.req(srv, "POST", f"{DWELL}/index/5",
                 {**SAME, "Tailscale-User-Login": "reader\x1b[31mone"})
        self.assertEqual(self.dwell_rows()[0]["login"], "reader[31mone")
        self.req(srv, "POST", f"{DWELL}/end/5", SAME)
        self.assertIsNone(self.dwell_rows()[1]["login"])

    def test_dedupe_of_an_identical_beacon_within_ten_seconds(self):
        srv, t = self.ready_dwell()
        hdr = {**SAME, "Tailscale-User-Login": login("me")}
        for _ in range(25):                                   # a beacon sent again and again
            self.assertEqual(self.req(srv, "POST", f"{DWELL}/a-1/30", hdr)[0], 204)
        self.assertEqual(len(self.dwell_rows()), 1)
        t[0] += answers.DWELL_DEDUPE_SECONDS - 1
        self.req(srv, "POST", f"{DWELL}/a-1/30", hdr)
        self.assertEqual(len(self.dwell_rows()), 1)
        # a different time on the page, page, login or date is a different row
        self.req(srv, "POST", f"{DWELL}/a-1/31", hdr)
        self.req(srv, "POST", f"{DWELL}/a-2/30", hdr)
        self.req(srv, "POST", f"{DWELL}/a-1/30", {**SAME, "Tailscale-User-Login": login("you")})
        self.req(srv, "POST", f"{BASE}/d/2026-01-04/a-1/30", hdr)
        self.assertEqual(len(self.dwell_rows()), 5)
        t[0] += 2                                             # more than 10 s since the first
        self.req(srv, "POST", f"{DWELL}/a-1/30", hdr)
        self.assertEqual(len(self.dwell_rows()), 6)

    def test_flood_cap_stops_growth_and_still_answers_204(self):
        srv, t = self.ready_dwell()
        with unittest.mock.patch.object(answers, "DWELLS_PER_HOUR_MAX", 3):
            for i in range(8):
                t[0] += answers.DWELL_DEDUPE_SECONDS + 1
                self.assertEqual(self.req(srv, "POST", f"{DWELL}/a-1/{i}", SAME)[0], 204)
            self.assertEqual(len(self.dwell_rows()), 3)
            t[0] += 3600
            self.req(srv, "POST", f"{DWELL}/a-1/9", SAME)
            self.assertEqual(len(self.dwell_rows()), 4)

    def test_it_never_runs_a_handler_or_touches_a_token_or_a_view(self):
        self.edition(["a"], answers_url=BASE)
        self.file_channel("a", one(ask(), cid="a"))
        self.build()
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)
        toks = self.tokens()
        before = [tuple(r) for r in self.db().execute("SELECT * FROM answer_tokens")]
        for slug in ("index", "a-1", "end"):
            self.req(srv, "POST", f"{DWELL}/{slug}/9", SAME)
        self.assertEqual(run.calls, [])
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM token_state").fetchone()[0], 0)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_log").fetchone()[0], 0)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM views").fetchone()[0], 0)
        self.assertEqual([tuple(r) for r in self.db().execute("SELECT * FROM answer_tokens")],
                         before)
        self.assertEqual(self.req(srv, "POST", self.url(toks["yes"]))[0], 200)   # still answerable
        self.assertEqual(len(run.calls), 1)

    def test_the_view_route_and_the_answer_route_are_untouched(self):
        srv, _ = self.ready_dwell()
        self.assertEqual(self.req(srv, "GET", f"{BASE}/v/{DAY}/a-1")[0], 204)
        self.assertEqual(self.req(srv, "POST", f"{BASE}/v/{DAY}/a-1")[0], 405)
        self.assertEqual(self.req(srv, "GET", f"{BASE}/{'0' * 32}/yes")[0], 404)

    def test_views_false_removes_the_route_and_the_beacon(self):
        srv, _ = self.ready_dwell(views=False, allowed_logins=[login("me")])
        self.assertEqual(self.req(srv, "POST", f"{DWELL}/index/5",
                                  {**SAME, "Tailscale-User-Login": login("me")})[0], 404)
        self.assertEqual(self.dwell_rows(), [])
        self.assertIsNone(srv.dwell_re)
        self.assertNotIn('class="seen"', self.page("a-1.html"))   # so the script has nothing to read

    def test_the_table_is_append_only_and_bounded(self):
        srv, _ = self.ready_dwell()
        self.req(srv, "POST", f"{DWELL}/index/5", SAME)
        db = self.db()
        with self.assertRaises(sqlite3.DatabaseError):
            db.execute("UPDATE dwell SET seconds=1")
        with self.assertRaises(sqlite3.DatabaseError):
            db.execute("DELETE FROM dwell")
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("INSERT INTO dwell(at, login, date, slug, seconds) VALUES (1,NULL,'d','s',601)")

    def test_record_dwell_refuses_what_the_route_would(self):
        self.setup_edition()
        conn = self.db()
        for bad in (-1, 601, 1.5, "5", True, None):
            with self.subTest(bad):
                self.assertFalse(answers.record_dwell(conn, login=None, date=DAY, slug="a-1",
                                                      seconds=bad))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM dwell").fetchone()[0], 0)

    def test_an_old_database_gains_the_table(self):
        self.setup_edition()
        self.build()
        with self.db() as c:
            c.execute("DROP TRIGGER dwell_no_delete")
            c.execute("DROP TABLE dwell")
        self.assertEqual(self.db().execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name='dwell'").fetchone()[0], 1)


class TestDwellCli(DwellCase):
    def test_list_json_rows_oldest_first(self):
        srv, t = self.ready_dwell()
        for slug, secs in (("index", 3), ("a-1", 70)):
            t[0] += 60
            self.req(srv, "POST", f"{DWELL}/{slug}/{secs}",
                     {**SAME, "Tailscale-User-Login": login("me")})
        rc, out, _ = self.run_cli("dwell", "list", "--json")
        self.assertEqual(rc, 0)
        rows = json.loads(out)
        self.assertEqual([(r["date"], r["page"], r["login"], r["seconds"]) for r in rows],
                         [(DAY, "index", login("me"), 3), (DAY, "a-1", login("me"), 70)])
        self.assertEqual(set(rows[0]), {"date", "page", "login", "at", "seconds"})
        self.assertRegex(rows[0]["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        rc, out, _ = self.run_cli("dwell", "list")
        self.assertIn("a-1", out)
        self.assertIn("70s", out)

    def test_views_list_rows_gain_nothing(self):
        srv, _ = self.ready_dwell()
        self.req(srv, "GET", f"{BASE}/v/{DAY}/a-1")
        self.req(srv, "POST", f"{DWELL}/a-1/5", SAME)
        rows = json.loads(self.run_cli("views", "list", "--json")[1])
        self.assertEqual(set(rows[0]), {"date", "page", "login", "at"})

    def test_days_window(self):
        self.ready_dwell()
        cfg, _ = channels.load()
        now = int(time.time())
        for age, slug in ((40, "a-1"), (10, "a-2"), (1, "a-3")):
            with self.db() as c:
                c.execute("INSERT INTO dwell(at, login, date, slug, seconds) VALUES (?,?,?,?,?)",
                          (now - age * 86400, None, DAY, slug, 9))
        pages = lambda days: [r["page"] for r in answers.dwell_listing(cfg, days, now=now)]
        self.assertEqual(pages(None), ["a-1", "a-2", "a-3"])
        self.assertEqual(pages(30), ["a-2", "a-3"])
        self.assertEqual(pages(2), ["a-3"])
        for bad in (0, -1, True, "7"):
            with self.assertRaises(ValueError):
                answers.dwell_listing(cfg, bad)
        self.assertEqual(self.run_cli("dwell", "list", "--json", "--days", "0")[0], 2)
        rc, out, _ = self.run_cli("dwell", "list", "--json", "--days", "5")
        self.assertEqual((rc, [r["page"] for r in json.loads(out)]), (0, ["a-3"]))

    def test_no_database_lists_nothing(self):
        self.setup_edition()
        rc, out, _ = self.run_cli("dwell", "list", "--json")
        self.assertEqual((rc, json.loads(out)), (0, []))
        self.assertFalse((self.state / "edition/answers.db").exists())


class BrowserCase(StampCase):
    """A built three-screen edition behind one origin (static pages plus the
    real answer service), and a headless Chrome pointed at it."""

    def setUp(self):
        super().setUp()
        exe = _chrome()
        if not exe:
            self.skipTest("no Chrome")
        self.make_edition()
        self.svc = self.serve(argv=None)
        # A short max-age on the pages, as reading time asks of the static host: without any
        # freshness header a browser revalidates a prefetched page (see
        # test_a_host_without_a_freshness_header_costs_one_revalidation).
        self.front = browser.SiteServer(self.site_dir(), self.svc.server_address[1],
                                        cache_control="max-age=300")
        self.addCleanup(self.front.close)
        # Chrome's constructor tears down its own process and profile if it fails part way.
        self.chrome = browser.Chrome(exe)
        self.addCleanup(self.chrome.close)

    def make_edition(self):
        self.built()

    def here(self):
        return self.chrome.eval("location.pathname")

    def write_stamp(self, date=DAY, **hashes):
        cur = json.loads((self.site_dir() / "stamp.json").read_text())
        cur["date"] = date
        cur["pages"].update(hashes)
        (self.site_dir() / "stamp.json").write_text(json.dumps(cur))


class TestTurning(BrowserCase):
    def test_the_next_page_comes_from_cache(self):
        c, f = self.chrome, self.front
        c.goto(f.url("a-1.html"))
        self.assertTrue(c.wait_for(lambda: f.count("a-2.html") >= 1), "no prefetch of Next")
        self.assertEqual(f.count("a-2.html"), 1)
        self.assertEqual(f.count("a-1.html"), 1)
        c.loaded_after(lambda: c.eval("document.querySelector('.nav-next').click()"))
        self.assertEqual(self.here(), "/m/a-2.html")
        self.assertIn("S2", c.eval("document.querySelector('.screen-title').textContent"))
        self.assertEqual(f.count("a-2.html"), 1, "the turn went to the network")
        # and the page prefetches its own neighbours: Back is the first page, Next the third
        self.assertTrue(c.wait_for(lambda: f.count("a-3.html") >= 1), "no prefetch of the next")

    def test_a_swipe_turns_the_page_from_cache_in_both_directions(self):
        c, f = self.chrome, self.front
        c.goto(f.url("a-1.html"))
        self.assertTrue(c.wait_for(lambda: f.count("a-2.html") >= 1))
        c.loaded_after(lambda: c.swipe(300, 300, 120, 310))          # left: forward
        self.assertEqual(self.here(), "/m/a-2.html")
        self.assertEqual(f.count("a-2.html"), 1, "the swipe went to the network")
        self.assertTrue(c.wait_for(lambda: f.count("a-3.html") >= 1))
        c.loaded_after(lambda: c.swipe(120, 300, 300, 290))          # right: back
        self.assertEqual(self.here(), "/m/a-1.html")
        self.assertEqual(f.count("a-1.html"), 1, "Back was fetched again")

    def test_a_host_without_a_freshness_header_costs_one_revalidation(self):
        """The limit of prefetch, pinned: with no Cache-Control and no Expires the
        turn costs at most one conditional request answered 304 with no body, never a
        second full download. (Some Chrome builds reuse a fresh prefetch for a few
        minutes without asking, so zero requests is allowed too.)"""
        bare = browser.SiteServer(self.site_dir(), self.svc.server_address[1])
        self.addCleanup(bare.close)
        c = self.chrome
        c.goto(bare.url("a-1.html"))
        self.assertTrue(c.wait_for(lambda: bare.count("a-2.html") >= 1))
        c.loaded_after(lambda: c.eval("document.querySelector('.nav-next').click()"))
        self.assertIn([s for m, p, s in bare.log if p == "/m/a-2.html"], ([200], [200, 304]))

    def swipes_that_stay(self, start):
        c = self.chrome
        c.goto(self.front.url(start))
        self.assertTrue(c.wait_for(lambda: self.front.count("a-2.html") >= 1
                                   or "a-1.html" not in start))
        for name, args in (
                ("starts within 40px of the left edge", (30, 300, 200, 300)),
                ("starts within 40px of the right edge", (390, 300, 200, 300)),
                ("too short", (300, 300, 250, 300)),
                ("mostly vertical", (300, 200, 180, 500)),
                ("diagonal, under 2:1", (300, 300, 180, 400)),
                ("vertical scroll", (200, 600, 200, 200))):
            with self.subTest(name):
                c.swipe(*args)
                time.sleep(0.3)
                self.assertEqual(self.here(), "/m/" + start)

    def test_gestures_that_must_not_turn_the_page(self):
        self.swipes_that_stay("a-2.html")

    def test_no_back_on_the_first_page_and_no_next_after_the_pager_ends(self):
        c, f = self.chrome, self.front
        c.goto(f.url("a-1.html"))
        c.swipe(120, 300, 300, 300)                                  # right: there is no Back
        time.sleep(0.3)
        self.assertEqual(self.here(), "/m/a-1.html")
        c.goto(f.url("index.html"))                                  # no pager on the front page
        c.swipe(300, 300, 120, 300)
        time.sleep(0.3)
        self.assertEqual(self.here(), "/m/index.html")
        self.assertEqual(c.eval("document.querySelectorAll('link[rel=prefetch]').length"), 0)
        self.assertEqual(f.count("a-3.html"), 0, "the front page prefetched a screen")

    def test_a_second_finger_cancels_the_gesture(self):
        c = self.chrome
        c.goto(self.front.url("a-1.html"))
        page = c.page
        page("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [
            {"x": 300, "y": 300, "id": 1}]})
        page("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [
            {"x": 300, "y": 300, "id": 1}, {"x": 320, "y": 300, "id": 2}]})
        page("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [
            {"x": 100, "y": 300, "id": 1}, {"x": 120, "y": 300, "id": 2}]})
        page("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        time.sleep(0.3)
        self.assertEqual(self.here(), "/m/a-1.html")

    def test_vertical_scroll_is_not_cancelled(self):
        c = self.chrome
        c.goto(self.front.url("a-1.html"))
        c.eval("""(function () {
            sessionStorage.cancelled = 0;      // Outlives the page: the second swipe turns it
            ['touchstart', 'touchmove', 'touchend'].forEach(function (n) {
              document.addEventListener(n, function (e) { if (e.defaultPrevented) sessionStorage.cancelled++; });
            });
        })()""")
        c.swipe(200, 600, 200, 200)
        c.swipe(300, 300, 120, 300)
        self.assertEqual(c.eval("sessionStorage.cancelled"), "0")

    def test_script_off_the_links_still_turn_and_nothing_is_prefetched(self):
        c, f = self.chrome, self.front
        c.page("Emulation.setScriptExecutionDisabled", {"value": True})
        c.goto(f.url("a-1.html"))
        time.sleep(0.8)
        self.assertEqual(f.count("a-2.html"), 0)
        self.assertEqual(f.count("stamp.json"), 0)
        c.swipe(300, 300, 120, 300)
        time.sleep(0.3)
        self.assertEqual(self.here(), "/m/a-1.html")                 # no script, no swipe
        self.assertEqual(c.eval("document.querySelectorAll('link[rel=prefetch]').length"), 0)
        self.assertEqual(c.eval("document.querySelectorAll('.edition-ready').length"), 0)
        c.loaded_after(lambda: c.page("Runtime.evaluate", {
            "expression": "document.querySelector('.nav-next').click()"}))
        self.assertEqual(self.here(), "/m/a-2.html")
        self.assertEqual(f.count("a-2.html"), 1)
        self.assertEqual(f.count("dwell"), 0)
        self.assertFalse([1 for m, p, _ in f.log if "/d/" in p])


class TestFreshness(BrowserCase):
    def line(self):
        return self.chrome.eval("""(function () {
            var p = document.querySelector('.edition-ready');
            return p ? {text: p.textContent, href: p.querySelector('a').href,
                        count: document.querySelectorAll('.edition-ready').length,
                        first: document.body.firstElementChild === p} : null;
        })()""")

    def test_a_current_stamp_shows_nothing_and_reloads_nothing(self):
        c, f = self.chrome, self.front
        c.goto(f.url("a-1.html"))
        self.assertTrue(c.wait_for(lambda: f.count("stamp.json") >= 1), "no stamp request")
        time.sleep(0.5)
        self.assertIsNone(self.line())
        self.assertEqual(f.count("a-1.html"), 1)

    def test_a_newer_date_shows_one_line_linking_the_index_and_stays_put(self):
        self.write_stamp(date="2026-01-06")
        c, f = self.chrome, self.front
        c.goto(f.url("a-1.html"))
        line = c.wait_for(self.line)
        self.assertEqual(line, {"text": "Today's edition is ready \u203a",
                                "href": f.url("index.html?d=2026-01-06"), "count": 1,
                                "first": True})
        time.sleep(0.4)
        self.assertEqual(self.here(), "/m/a-1.html")                 # no auto-navigation
        self.assertEqual(f.count("a-1.html"), 1)
        # checking again (the tab comes back) does not add a second line
        c.eval("document.dispatchEvent(new Event('visibilitychange'))")
        self.assertTrue(c.wait_for(lambda: f.count("stamp.json") >= 2))
        time.sleep(0.3)
        self.assertEqual(self.line()["count"], 1)

    def test_the_line_is_a_56px_target_out_of_the_flow_and_clear_of_the_corner(self):
        self.write_stamp(date="2026-01-06")
        c = self.chrome
        c.goto(self.front.url("a-1.html"))
        before = c.eval("document.documentElement.scrollHeight")
        self.assertTrue(c.wait_for(self.line))
        box = c.eval("""(function () {
            var p = document.querySelector('.edition-ready'), a = p.querySelector('a');
            var r = a.getBoundingClientRect(), cs = getComputedStyle(a);
            return {h: r.height, x: r.left, y: r.top, right: r.right, vw: innerWidth,
                    sh: document.documentElement.scrollHeight, sw: document.documentElement.scrollWidth,
                    pos: getComputedStyle(p).position, disp: getComputedStyle(p).display,
                    line: cs.lineHeight, anim: cs.transitionDuration,
                    band: getComputedStyle(document.querySelector('.screen-head')).visibility,
                    stale: document.documentElement.classList.contains('edition-stale')};
        })()""")
        self.assertEqual(box["pos"], "absolute")
        self.assertEqual(box["sh"], before)                          # nothing moved or grew
        self.assertGreaterEqual(box["h"], 56)
        self.assertEqual((box["x"], box["y"]), (22, 0))              # inside the side margin
        self.assertLessEqual(box["right"], box["vw"] - 58)           # the top-right corner stays white
        self.assertEqual(box["sw"], box["vw"])
        self.assertEqual(box["line"], "36px")                        # text centred in the 36px fill
        self.assertEqual(box["band"], "hidden")                      # the band it covers is not drawn twice
        self.assertEqual(box["anim"], "0s")

    def test_following_the_line_lands_on_the_new_index_with_no_line_and_no_reload(self):
        """The stamp has moved on and so have the pages (a new build). The link's
        query keeps a cached index out of the way, and the stamp logic copes with it."""
        c, f = self.chrome, self.front
        self.write_stamp(date="2026-01-06")
        c.goto(f.url("a-1.html"))                                    # a page of the old build
        self.assertTrue(c.wait_for(self.line))
        for page in self.site_dir().glob("*.html"):                  # then the new build lands
            page.write_text(page.read_text().replace(f'data-edition-date="{DAY}"',
                                                     'data-edition-date="2026-01-06"'))
        before = f.count("stamp.json")
        c.loaded_after(lambda: c.eval("document.querySelector('.edition-ready a').click()"))
        self.assertEqual(c.eval("location.pathname + location.search"), "/m/index.html?d=2026-01-06")
        self.assertTrue(c.wait_for(lambda: f.count("stamp.json") > before))
        time.sleep(0.5)
        self.assertIsNone(self.line())
        self.assertEqual(c.eval("document.documentElement.classList.contains('edition-stale')"), False)
        self.assertEqual(sum(1 for m, p, _ in f.log if p.startswith("/m/index.html?d=")), 1)   # no reload

    def test_the_line_works_on_every_kind_of_page(self):
        self.write_stamp(date="2026-01-06")
        for name in ("index.html", "a-2.html", "end.html"):
            with self.subTest(name):
                self.chrome.goto(self.front.url(name))
                self.assertTrue(self.chrome.wait_for(self.line))

    def test_an_older_stamp_date_does_nothing(self):
        self.write_stamp(date="2026-01-04")
        c, f = self.chrome, self.front
        c.goto(f.url("a-1.html"))
        self.assertTrue(c.wait_for(lambda: f.count("stamp.json") >= 1))
        time.sleep(0.4)
        self.assertIsNone(self.line())
        self.assertEqual(f.count("a-1.html"), 1)

    def test_same_date_other_hash_reloads_this_page_once(self):
        self.write_stamp(**{"a-1": "0123456789abcdef"})
        c, f = self.chrome, self.front
        c.goto(f.url("a-1.html"))
        self.assertTrue(c.wait_for(lambda: f.count("a-1.html") >= 2), "no reload")
        time.sleep(1.2)                                      # long enough for a loop to show
        self.assertEqual(f.count("a-1.html"), 2, "reloaded more than once")
        self.assertEqual(self.here(), "/m/a-1.html")
        self.assertEqual(c.eval("sessionStorage.getItem('edition-reload:0123456789abcdef')"), "1")
        # coming back to the page does not reload it again for the same hash
        c.eval("document.dispatchEvent(new Event('visibilitychange'))")
        self.assertTrue(c.wait_for(lambda: f.count("stamp.json") >= 3))
        time.sleep(0.4)
        self.assertEqual(f.count("a-1.html"), 2)

    def test_a_new_hash_after_the_reload_reloads_again_once(self):
        self.write_stamp(**{"a-1": "0123456789abcdef"})
        c, f = self.chrome, self.front
        c.goto(f.url("a-1.html"))
        self.assertTrue(c.wait_for(lambda: f.count("a-1.html") >= 2))
        self.write_stamp(**{"a-1": "fedcba9876543210"})
        c.eval("document.dispatchEvent(new Event('visibilitychange'))")
        self.assertTrue(c.wait_for(lambda: f.count("a-1.html") >= 3))
        time.sleep(0.8)
        self.assertEqual(f.count("a-1.html"), 3)

    def test_another_pages_hash_is_not_this_pages_business(self):
        self.write_stamp(**{"a-2": "0123456789abcdef"})
        c, f = self.chrome, self.front
        c.goto(f.url("a-1.html"))
        self.assertTrue(c.wait_for(lambda: f.count("stamp.json") >= 1))
        time.sleep(0.5)
        self.assertEqual(f.count("a-1.html"), 1)

    def test_a_failed_or_odd_stamp_does_nothing(self):
        c, f = self.chrome, self.front
        stamp = self.site_dir() / "stamp.json"
        for name, body in (("missing", None), ("not json", "<html>"), ("empty", ""),
                           ("array", "[]"), ("no date", '{"pages": {}}'),
                           ("bad date", '{"date": "tomorrow", "pages": {}}'),
                           ("bad pages", f'{{"date": "{DAY}", "pages": 5}}'),
                           ("bad hash", f'{{"date": "{DAY}", "pages": {{"a-1": "<b>"}}}}'),
                           ("proto", f'{{"date": "{DAY}", "pages": {{"__proto__": "0123456789abcdef"}}}}')):
            with self.subTest(name):
                stamp.unlink(missing_ok=True)
                if body is not None:
                    stamp.write_text(body)
                before = f.count("stamp.json")
                c.goto(f.url("a-1.html"))
                self.assertTrue(c.wait_for(lambda: f.count("stamp.json") > before))
                time.sleep(0.3)
                self.assertIsNone(self.line())
                self.assertEqual(self.here(), "/m/a-1.html")
                self.assertEqual(c.eval("performance.getEntriesByType('navigation')[0].type"),
                                 "navigate")

    def test_it_asks_on_load_on_a_restored_page_and_when_the_tab_returns(self):
        c, f = self.chrome, self.front
        c.goto(f.url("a-1.html"))
        self.assertTrue(c.wait_for(lambda: f.count("stamp.json") >= 1))
        c.eval("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: false}))")
        time.sleep(0.3)
        self.assertEqual(f.count("stamp.json"), 1)                   # a plain pageshow is not a return
        c.eval("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
        self.assertTrue(c.wait_for(lambda: f.count("stamp.json") >= 2))

        def returned():                # again until asked: one that lands while a reply is in flight is dropped
            c.eval("document.dispatchEvent(new Event('visibilitychange'))")
            return f.count("stamp.json") >= 3
        self.assertTrue(c.wait_for(returned, step=0.2))

    def test_a_return_while_a_check_is_in_flight_asks_again(self):
        """Two returns in one tick: the second finds the first check still
        unanswered and must not be dropped, or a build that landed between
        them goes unseen until the next return."""
        c, f = self.chrome, self.front
        c.goto(f.url("a-1.html"))
        self.assertTrue(c.wait_for(lambda: f.count("stamp.json") >= 1))
        c.eval("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}));"
               "document.dispatchEvent(new Event('visibilitychange'))")
        self.assertTrue(c.wait_for(lambda: f.count("stamp.json") >= 3))

    def test_the_stamp_is_fetched_without_the_cache(self):
        c, f = self.chrome, self.front
        c.goto(f.url("a-1.html"))
        self.assertTrue(c.wait_for(lambda: f.count("stamp.json") >= 1))
        for _ in range(2):
            c.eval("document.dispatchEvent(new Event('visibilitychange'))")
            time.sleep(0.3)
        self.assertGreaterEqual(f.count("stamp.json"), 3)            # each reached the server, though the host says max-age=300
        self.assertFalse([1 for m, p, s in f.log if p.endswith("stamp.json") and s == 304])

    def test_a_stamp_on_another_origin_is_never_asked(self):
        """The script resolves stamp.json against the page and refuses another
        origin; a <base> cannot move it because the policy forbids <base>."""
        c = self.chrome
        c.goto(self.front.url("a-1.html"))
        self.assertIn("base-uri 'none'", c.eval(
            "document.querySelector('meta[http-equiv=Content-Security-Policy]').content"))


WORDS = ("lantern harbor quiet orchard copper meadow signal paper window river "
         "granite ember thistle compass velvet anchor mosaic willow cobalt saddle").split()


def paragraph(n):
    return " ".join(WORDS[i % len(WORDS)] + ("," if i % 11 == 10 else "") for i in range(n)) + "."


class TestLineFit(BrowserCase):
    """The freshness line is out of the flow, so a page built to fit the
    screen still fits with it, at both phone sizes, with its pager in view. The
    pages are a sweep of text lengths in steps of about half a line, so some sit
    within a line of the limit at each size (the in-flow version of the line failed
    this); the front page, In brief and end pages are measured too."""
    SIZES = ((412, 714), (360, 740))
    CHANNELS = 7

    def make_edition(self):
        ids = [f"c{i}" for i in range(self.CHANNELS)] + ["notes"]
        self.edition(ids, answers_url=BASE, end={"feedback": True},
                     limits={"max_chars_per_screen": 20000})
        for j in range(self.CHANNELS):
            self.file_channel(f"c{j}", {
                "channel": f"c{j}", "generated_at": "2026-01-01T06:00:00Z",
                "tile": {"fact": f"Fact {j}", "detail": "more"},
                "screens": [{"title": f"Part {k}", "blocks": [
                    {"type": "text", "text": paragraph(40 + 3 * (6 * j + k))}]}
                    for k in range(1, 7)]}, max_screens=6)
        self.file_channel("notes", good("notes", tile={"fact": "Quiet", "fyi": True}))
        self.assertEqual(self.build()[0], 0)

    MEASURE = """(function () {
        var nav = document.querySelector('.nav, .end-home a'), main = document.querySelector('.blocks');
        var r = nav ? nav.getBoundingClientRect() : null;
        var ready = document.querySelector('.edition-ready');
        var covered = [];
        if (ready) {
          var f = ready.querySelector('a').getBoundingClientRect(), fill = {l: f.left, r: f.right, t: 0, b: 36};
          document.querySelectorAll('body *').forEach(function (el) {
            if (ready.contains(el) || getComputedStyle(el).visibility === 'hidden') return;
            var own = Array.prototype.some.call(el.childNodes, function (n) {
              return n.nodeType === 3 && n.textContent.trim();
            });
            var r = el.getBoundingClientRect();
            if (own && r.width > 2 && r.height > 2 && r.left < fill.r && r.right > fill.l && r.top < fill.b && r.bottom > fill.t)
              covered.push(el.className || el.tagName);
          });
        }
        return {fits: document.documentElement.scrollHeight <= innerHeight, covered: covered,
                sh: document.documentElement.scrollHeight, vh: innerHeight,
                navTop: r && r.top, navBottom: r && r.bottom,
                slack: r && main ? r.top - main.getBoundingClientRect().bottom : null,
                line: !!ready};
    })()"""

    def sweep(self, names):
        c, out = self.chrome, {}
        for name in names:
            c.goto(self.front.url(name))
            m = c.wait_for(lambda: c.eval(self.MEASURE))
            out[name] = m
        return out

    def test_every_page_that_fits_still_fits_with_its_pager_in_view(self):
        names = sorted(p.name for p in self.site_dir().glob("*.html"))
        self.assertGreater(len(names), 40)
        for size in self.SIZES:
            with self.subTest(size=size):
                self.chrome.resize(*size)
                self.write_stamp()
                plain = self.sweep(names)
                self.assertFalse([n for n, m in plain.items() if m["line"]])
                fitting = {n for n, m in plain.items() if m["fits"]}
                self.assertGreater(len(fitting), 25)                 # pages up to the limit, which the page-fit rule now enforces
                self.assertEqual(len(fitting), len(names))           # What would not fit is split
                tight = [m["slack"] for n, m in plain.items()
                         if n in fitting and m["slack"] is not None]
                self.assertLessEqual(min(tight), 14)                 # some page is within a line of it
                self.write_stamp(date="2026-01-06")                  # one day ahead
                lined = self.sweep(names)
                for n, m in lined.items():                           # also the pages that do not fit
                    self.assertEqual(m["covered"], [], f"{n} {size}: text under the line")
                for n in sorted(fitting):
                    before, after = plain[n], lined[n]
                    self.assertTrue(after["line"], n)
                    self.assertEqual(after["covered"], [], f"{n}: text under the line")
                    self.assertTrue(after["fits"], f"{n} {size}: {after}")
                    self.assertEqual(after["sh"], before["sh"], n)
                    if before["navBottom"] is not None:              # the pager did not move, and is in view
                        self.assertEqual(after["navTop"], before["navTop"], n)
                        self.assertLessEqual(after["navBottom"], after["vh"], n)


class TestDwellInBrowser(BrowserCase):
    def rows(self):
        return answers.dwell_listing(channels.load()[0])

    def test_leaving_a_page_sends_one_beacon_with_the_visible_seconds(self):
        c, f = self.chrome, self.front
        c.goto(f.url("a-1.html"))
        self.assertTrue(c.wait_for(lambda: f.count("a-2.html") >= 1))
        time.sleep(1.6)
        c.loaded_after(lambda: c.eval("document.querySelector('.nav-next').click()"))
        rows = c.wait_for(self.rows)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["date"], rows[0]["page"]), (DAY, "a-1"))
        self.assertIn(rows[0]["seconds"], (2, 3))                    # about 1.6 s plus the load
        posts = [(m, p) for m, p, _ in f.log if "/d/" in p]
        self.assertEqual(posts, [("POST", f"{BASE}/d/{DAY}/a-1/{rows[0]['seconds']}")])
        # the beacon carried no body and no query
        hdr = next(h for m, p, h in f.seen_headers if "/d/" in p)
        self.assertEqual(hdr.get("Content-Length", "0"), "0")
        # the page just reached starts its own count
        time.sleep(0.5)
        c.loaded_after(lambda: c.eval("document.querySelector('.nav-home').click()"))
        rows = c.wait_for(lambda: len(self.rows()) >= 2 and self.rows())
        self.assertEqual([r["page"] for r in rows], ["a-1", "a-2"])
        self.assertLess(rows[1]["seconds"], 5)

    def test_a_quick_look_is_recorded_as_a_short_row(self):
        c = self.chrome
        c.goto(self.front.url("a-2.html"))
        c.loaded_after(lambda: c.eval("document.querySelector('.nav-next').click()"))
        rows = c.wait_for(self.rows)
        self.assertEqual(rows[0]["page"], "a-2")
        self.assertLess(rows[0]["seconds"], 5)

    def test_a_hidden_tab_ends_the_stretch_and_a_shown_one_starts_another(self):
        c = self.chrome
        c.goto(self.front.url("a-1.html"))
        c.eval("""(function () {
            Object.defineProperty(document, 'visibilityState', {configurable: true, get: function () { return window.__vis; }});
            window.__vis = 'hidden'; document.dispatchEvent(new Event('visibilitychange'));
        })()""")
        rows = c.wait_for(self.rows)
        self.assertEqual([r["page"] for r in rows], ["a-1"])
        c.eval("window.__vis = 'visible'; document.dispatchEvent(new Event('visibilitychange'))")
        time.sleep(1.1)
        c.eval("window.__vis = 'hidden'; document.dispatchEvent(new Event('visibilitychange'))")
        rows = c.wait_for(lambda: len(self.rows()) >= 2 and self.rows())
        self.assertEqual([r["page"] for r in rows], ["a-1", "a-1"])
        self.assertEqual(rows[1]["seconds"], 1)
        # a pagehide straight after a hide sends nothing more: one beacon a stretch
        c.eval("window.dispatchEvent(new Event('pagehide'))")
        time.sleep(0.5)
        self.assertEqual(len(self.rows()), 2)

    def test_the_stretch_is_capped_at_600_seconds(self):
        c = self.chrome
        c.goto(self.front.url("a-3.html"))
        c.eval("""(function () {
            var real = performance.now.bind(performance), skew = 0;
            performance.now = function () { return real() + skew; };
            window.__skip = function (ms) { skew += ms; };
        })()""")
        c.eval("window.__skip(7200 * 1000)")
        c.loaded_after(lambda: c.eval("document.querySelector('.nav-back').click()"))
        rows = c.wait_for(self.rows)
        self.assertEqual(rows[0]["seconds"], 600)

    def test_a_site_without_the_view_beacon_reports_nothing(self):
        for p in self.site_dir().glob("*.html"):                       # as built with views: false
            p.write_text(re.sub(r'<img class="seen"[^>]*>\n', "", p.read_text()))
        c = self.chrome
        c.goto(self.front.url("a-1.html"))
        c.loaded_after(lambda: c.eval("document.querySelector('.nav-next').click()"))
        time.sleep(0.6)
        self.assertEqual(self.rows(), [])
        self.assertFalse([1 for m, p, _ in self.front.log if "/d/" in p])

    def test_a_beacon_for_another_origin_is_not_sent(self):
        for p in self.site_dir().glob("*.html"):
            p.write_text(p.read_text().replace(f'src="{BASE}/v/', 'src="https://tap.example.net/m/a/v/'))
        c = self.chrome
        c.goto(self.front.url("a-1.html"))
        c.loaded_after(lambda: c.eval("document.querySelector('.nav-next').click()"))
        time.sleep(0.6)
        self.assertEqual(self.rows(), [])
        self.assertFalse([1 for m, p, _ in self.front.log if "/d/" in p])


if __name__ == "__main__":
    unittest.main()

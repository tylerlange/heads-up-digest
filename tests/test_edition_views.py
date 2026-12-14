"""D69: the reading signal. Every rendered edition page carries a 1x1 beacon
image when answers are on; the answer service turns a GET of it into one
append-only row, deduped and capped, answering 204.

The things worth pinning: the route is anchored and strict (404 before the
database), same host and login gates as answers, a reload storm cannot grow
the table, the route does nothing else (no handler, no token), `views: false`
removes both the beacon and the route, and the CLI is the only read surface."""
import json
import re
import sqlite3
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest.edition import answers, channels, serve

try:                                    # discover -s tests, or unittest tests.test_...
    from test_edition import good, one
    from test_edition_answers import BASE, DAY, AnswersCase, FakeRun, ask, login
except ImportError:
    from tests.test_edition import good, one
    from tests.test_edition_answers import BASE, DAY, AnswersCase, FakeRun, ask, login

VIEW = f"{BASE}/v/{DAY}"


class ViewsCase(AnswersCase):
    def view_rows(self):
        return [dict(r) for r in self.db().execute("SELECT * FROM views ORDER BY id")]

    def clocked(self, **kw):
        """A server whose clock the test moves; returns (server, clock list)."""
        t = [1_800_000_000]
        return self.serve(argv=["/bin/handler"], runner=FakeRun(), clock=lambda: t[0],
                          **kw), t


class TestBeacon(ViewsCase):
    def beacons(self, name):
        return re.findall(r'<img class="seen" [^>]*>', self.page(name))

    def test_every_page_has_one_beacon_naming_itself(self):
        self.edition(["a", "b"], answers_url=BASE)
        self.file_channel("a", good("a", screens=2))
        b = good("b")
        b["tile"] = {"fact": "Quiet", "fyi": True}
        self.file_channel("b", b)
        self.assertEqual(self.build()[0], 0)
        site = self.state / "edition/site"
        pages = sorted(p.name for p in site.glob("*.html"))
        self.assertEqual(pages, ["a-1.html", "a-2.html", "b-1.html", "b-2.html",
                                 "brief.html", "end.html", "index.html"])
        for name in pages:
            with self.subTest(name):
                slug = name[:-len(".html")]
                self.assertEqual(self.beacons(name), [
                    f'<img class="seen" src="{VIEW}/{slug}" alt="" width="1" height="1" '
                    'aria-hidden="true">'])
                self.assertTrue(self.page(name).rstrip().endswith("</body>\n</html>"))
                # last in the body: nothing visible follows it
                self.assertRegex(self.page(name), r'<img class="seen"[^>]*>\n</body>')
        css = (site / "theme.css").read_text()
        self.assertRegex(css, r"\.seen \{ position: absolute; width: 1px; height: 1px;")

    def test_absolute_answers_url_and_escaping(self):
        self.edition(["a"], answers_url="https://tap.example.net/m/a/")
        self.file_channel("a", good("a"))
        self.build()
        self.assertIn(f'src="https://tap.example.net/m/a/v/{DAY}/index"', self.page("index.html"))

    def test_no_beacon_without_answers_url(self):
        self.edition(["a"])
        self.file_channel("a", good("a"))
        self.build()
        for p in (self.state / "edition/site").glob("*.html"):
            self.assertNotIn('class="seen"', p.read_text("utf-8"))

    def test_views_false_removes_the_beacon(self):
        self.edition(["a"], answers_url=BASE, views=False)
        self.file_channel("a", one(ask(), cid="a"))
        self.build()
        for p in (self.state / "edition/site").glob("*.html"):
            self.assertNotIn('class="seen"', p.read_text("utf-8"))
        self.assertIn(f'action="{BASE}/', self.page("a-1.html"))   # answers stay on

    def test_config_validation(self):
        for bad in ("no", 0, None, []):
            with self.subTest(bad):
                self.edition(["a"], answers_url=BASE, views=bad)
                self.file_channel("a", good("a"))
                self.assertEqual(self.run_cli("check")[0], 1)
                cfg, errs = channels.load()
                self.assertIsNone(cfg)
                self.assertIn("views must be true or false", str(errs[0]))
        self.edition(["a"], answers_url=BASE)
        self.file_channel("a", good("a"))
        self.assertIs(channels.load()[0].views, True)
        self.edition(["a"], answers_url=BASE, views=False)
        self.file_channel("a", good("a"))
        self.assertIs(channels.load()[0].views, False)

    def test_render_without_the_flag_adds_nothing(self):
        from curated_digest.edition import build, site
        self.edition(["a"], answers_url=BASE)
        self.file_channel("a", good("a"))
        self.build()
        cfg, _ = channels.load()
        files = site.render(build.editions_root(cfg) / DAY, cfg.theme, answers_base=BASE)
        self.assertNotIn('class="seen"', files["index.html"])


class TestViewRoute(ViewsCase):
    def ready_views(self, **extra):
        self.edition(["a"], answers_url=BASE, **extra)
        self.file_channel("a", one(ask(), cid="a"))
        self.assertEqual(self.build()[0], 0)
        return self.clocked()

    def test_a_get_records_one_row_and_answers_204(self):
        srv, t = self.ready_views()
        hdr = {"Tailscale-User-Login": login("me")}
        status, hdrs, body = self.req(srv, "GET", f"{VIEW}/a-1", hdr)
        self.assertEqual((status, body), (204, ""))
        self.assertEqual(hdrs["Cache-Control"], "no-store")
        self.assertNotIn("Content-Length", hdrs)
        self.assertEqual(hdrs["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.view_rows(), [
            {"id": 1, "at": t[0], "login": login("me"), "date": DAY, "slug": "a-1"}])

    def test_no_identity_enforced_records_a_null_login(self):
        srv, _ = self.ready_views()
        self.assertEqual(self.req(srv, "GET", f"{VIEW}/index")[0], 204)
        self.assertIsNone(self.view_rows()[0]["login"])
        self.assertEqual(self.req(srv, "GET", f"{VIEW}/end",
                                  headers={"Tailscale-User-Login": "reader\x1b[31mone"})[0], 204)
        self.assertEqual(self.view_rows()[1]["login"], "reader[31mone")   # no control characters

    def test_page_names_are_accepted(self):
        srv, t = self.ready_views()
        for slug in ("index", "end", "brief", "a-1", "a-6", "my.chan_2-3"):
            with self.subTest(slug):
                t[0] += 60
                self.assertEqual(self.req(srv, "GET", f"{VIEW}/{slug}")[0], 204)
        self.assertEqual([r["slug"] for r in self.view_rows()],
                         ["index", "end", "brief", "a-1", "a-6", "my.chan_2-3"])

    def test_anything_else_is_404_before_the_database(self):
        srv, _ = self.ready_views()
        before = self.db().execute("SELECT COUNT(*) FROM views").fetchone()[0]
        bad = [f"{VIEW}/index.html", f"{VIEW}/a-0", f"{VIEW}/a-100", f"{VIEW}/a-1/", f"{VIEW}/",
               f"{VIEW}/A-1", f"{VIEW}/x", f"{VIEW}/a-1?x=1", f"{VIEW}/..%2fa-1",
               f"{VIEW}/a-1%0a", f"{VIEW}/{'a' * 70}-1", f"{BASE}/v/2026-02-31/index",
               f"{BASE}/v/2026-1-5/index", f"{BASE}/v/26-01-05/index", f"{BASE}/v//index",
               f"{BASE}/v/{DAY}", f"{BASE}/w/{DAY}/index", f"/v/{DAY}/index",
               f"{BASE}/x/v/{DAY}/index"]
        with unittest.mock.patch.object(answers, "connect",
                                        side_effect=AssertionError("db touched")):
            for path in bad:
                with self.subTest(path):
                    self.assertEqual(self.req(srv, "GET", path)[0], 404)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM views").fetchone()[0], before)

    def test_post_is_405_and_head_records_nothing(self):
        srv, _ = self.ready_views()
        self.assertEqual(self.req(srv, "POST", f"{VIEW}/index")[0], 405)
        status, hdrs, body = self.req(srv, "HEAD", f"{VIEW}/index")
        self.assertEqual((status, body), (204, ""))
        self.assertEqual(self.view_rows(), [])

    def test_dedupe_within_ten_seconds(self):
        srv, t = self.ready_views()
        hdr = {"Tailscale-User-Login": login("me")}
        for _ in range(25):                                   # a reload storm
            self.assertEqual(self.req(srv, "GET", f"{VIEW}/a-1", hdr)[0], 204)
        self.assertEqual(len(self.view_rows()), 1)
        t[0] += answers.VIEW_DEDUPE_SECONDS - 1
        self.req(srv, "GET", f"{VIEW}/a-1", hdr)
        self.assertEqual(len(self.view_rows()), 1)
        # a different page, login or date is a different view
        self.req(srv, "GET", f"{VIEW}/a-2", hdr)
        self.req(srv, "GET", f"{VIEW}/a-1", {"Tailscale-User-Login": login("you")})
        self.req(srv, "GET", f"{BASE}/v/2026-01-04/a-1", hdr)
        self.assertEqual(len(self.view_rows()), 4)
        t[0] += 2                                             # now more than 10s since the first
        self.req(srv, "GET", f"{VIEW}/a-1", hdr)
        self.assertEqual(len(self.view_rows()), 5)

    def test_flood_cap_stops_growth_and_still_answers_204(self):
        srv, t = self.ready_views()
        with unittest.mock.patch.object(answers, "VIEWS_PER_HOUR_MAX", 3):
            for i in range(8):
                t[0] += answers.VIEW_DEDUPE_SECONDS + 1
                self.assertEqual(self.req(srv, "GET", f"{VIEW}/a-1")[0], 204)
            self.assertEqual(len(self.view_rows()), 3)
            t[0] += 3600
            self.req(srv, "GET", f"{VIEW}/a-1")
            self.assertEqual(len(self.view_rows()), 4)

    def test_login_is_enforced_like_answers(self):
        srv, _ = self.ready_views(allowed_logins=[login("me")])
        for hdr in ({}, {"Tailscale-User-Login": login("eve")}, {"Tailscale-User-Login": ""}):
            with self.subTest(hdr):
                self.assertEqual(self.req(srv, "GET", f"{VIEW}/index", hdr)[0], 403)
        self.assertEqual(self.view_rows(), [])
        self.assertIn("not allowed", srv.logfile.getvalue())
        self.assertEqual(self.req(srv, "GET", f"{VIEW}/index",
                                  {"Tailscale-User-Login": login("me")})[0], 204)
        self.assertEqual([r["login"] for r in self.view_rows()], [login("me")])

    def test_host_is_enforced_like_answers(self):
        srv, _ = self.ready_views(allowed_hosts=["tap.example.net"])
        self.assertEqual(self.req(srv, "GET", f"{VIEW}/index", {"Host": "evil.example"})[0], 421)
        self.assertEqual(self.view_rows(), [])
        self.assertEqual(self.req(srv, "GET", f"{VIEW}/index",
                                  {"X-Forwarded-Host": "tap.example.net"})[0], 204)

    def test_disabled_config_removes_the_route(self):
        srv, _ = self.ready_views(views=False, allowed_logins=[login("me")])
        hdr = {"Tailscale-User-Login": login("me")}
        self.assertEqual(self.req(srv, "GET", f"{VIEW}/index", hdr)[0], 404)
        self.assertEqual(self.view_rows(), [])
        self.assertIsNone(srv.view_re)

    def test_it_never_runs_a_handler_or_touches_a_token(self):
        self.edition(["a"], answers_url=BASE)
        self.file_channel("a", one(ask(), cid="a"))
        self.build()
        run = FakeRun()
        srv = self.serve(argv=["/bin/handler"], runner=run)
        toks = self.tokens()
        tokens_before = [tuple(r) for r in self.db().execute("SELECT * FROM answer_tokens")]
        for slug in ("index", "a-1", "end"):
            self.req(srv, "GET", f"{VIEW}/{slug}")
        self.assertEqual(run.calls, [])
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM token_state").fetchone()[0], 0)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM answer_log").fetchone()[0], 0)
        self.assertEqual([tuple(r) for r in self.db().execute("SELECT * FROM answer_tokens")],
                         tokens_before)
        self.assertEqual(self.req(srv, "POST", self.url(toks["yes"]))[0], 200)   # still answerable
        self.assertEqual(len(run.calls), 1)

    def test_the_table_is_append_only(self):
        srv, _ = self.ready_views()
        self.req(srv, "GET", f"{VIEW}/index")
        db = self.db()
        with self.assertRaises(sqlite3.DatabaseError):
            db.execute("UPDATE views SET slug='x'")
        with self.assertRaises(sqlite3.DatabaseError):
            db.execute("DELETE FROM views")

    def test_an_old_database_gains_the_table(self):
        """Migration is CREATE IF NOT EXISTS in the schema, as for every table."""
        self.setup_edition()
        self.build()
        with self.db() as c:
            c.execute("DROP TRIGGER views_no_delete")
            c.execute("DROP TABLE views")
        self.assertEqual(self.db().execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name='views'").fetchone()[0], 1)


class TestViewsCli(ViewsCase):
    def test_list_json_mirrors_answers_list(self):
        srv, t = self.clocked_ready()
        for slug in ("index", "a-1"):
            t[0] += 60
            self.req(srv, "GET", f"{VIEW}/{slug}", {"Tailscale-User-Login": login("me")})
        rc, out, _ = self.run_cli("views", "list", "--json")
        self.assertEqual(rc, 0)
        rows = json.loads(out)
        self.assertEqual([(r["date"], r["page"], r["login"]) for r in rows],
                         [(DAY, "index", login("me")), (DAY, "a-1", login("me"))])
        self.assertRegex(rows[0]["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        self.assertEqual(set(rows[0]), {"date", "page", "login", "at"})
        rc, out, _ = self.run_cli("views", "list")
        self.assertIn("a-1", out)
        self.assertIn(login("me"), out)

    def clocked_ready(self):
        self.setup_edition()
        self.assertEqual(self.build()[0], 0)
        return self.clocked()

    def test_days_window(self):
        srv, t = self.clocked_ready()
        cfg, _ = channels.load()
        now = int(time.time())
        for age, slug in ((40, "a-1"), (10, "a-2"), (1, "a-3")):
            with self.db() as c:
                c.execute("INSERT INTO views(at, login, date, slug) VALUES (?,?,?,?)",
                          (now - age * 86400, None, DAY, slug))
        pages = lambda days: [r["page"] for r in answers.views_listing(cfg, days, now=now)]
        self.assertEqual(pages(None), ["a-1", "a-2", "a-3"])
        self.assertEqual(pages(30), ["a-2", "a-3"])
        self.assertEqual(pages(2), ["a-3"])
        for bad in (0, -1, True, "7"):
            with self.assertRaises(ValueError):
                answers.views_listing(cfg, bad)
        self.assertEqual(self.run_cli("views", "list", "--json", "--days", "0")[0], 2)
        rc, out, _ = self.run_cli("views", "list", "--json", "--days", "5")
        self.assertEqual((rc, [r["page"] for r in json.loads(out)]), (0, ["a-3"]))

    def test_no_database_lists_nothing(self):
        self.setup_edition()
        rc, out, _ = self.run_cli("views", "list", "--json")
        self.assertEqual((rc, json.loads(out)), (0, []))
        self.assertFalse((self.state / "edition/answers.db").exists())


if __name__ == "__main__":
    unittest.main()

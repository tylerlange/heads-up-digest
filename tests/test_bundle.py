"""A bundle delivers several tasks as one message.

What these pin: the schema refuses what a bundle cannot mean (urgent, a
member with its own schedule, a field a member owns); sections come needs-you
first and empty members add nothing; every member empty sends nothing; button
numbers run across the whole message and each still resolves to its own
member task and item; one failed send advances nobody; a broken member is a
line, not a gap; a provider wall holds one member, not the message; and a
long message puts each keyboard row on the chunk holding its bullet.
"""
import io
import json
import os
import sqlite3
import subprocess
import sys
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest import actions, callbacks, cli, dispatch, store  # noqa: E402
from curated_digest import task as taskmod  # noqa: E402
from curated_digest.channels import telegram as channel  # noqa: E402
from curated_digest.curate import Judgment  # noqa: E402
from curated_digest.providers import ProviderError, RateLimited  # noqa: E402
from curated_digest.renderers import Artifact  # noqa: E402
from curated_digest.renderers import telegram as renderer  # noqa: E402
from curated_digest.sources import inbox  # noqa: E402
from curated_digest.task import TaskError, load_all, load_task  # noqa: E402

MEMBER = """\
id: {id}
source: {source}
criteria: {criteria}
schedule: {schedule}
model: fake:judge
renderer: telegram
channel: telegram
urgency: {urgency}
heading: "{heading} · {{date}}"
{extra}"""

BUNDLE = """\
id: {id}
kind: bundle
members: [{members}]
schedule: daily at 06:30
window: "06:00-22:00"
renderer: telegram
channel: telegram
urgency: digest
heading: "Morning · {{date}}"
{extra}"""


_N = [0]


def items_cmd(*pairs):
    """A shell-items check that reports these (id, title) findings. The output
    is a file in the task home (the check's working directory)."""
    _N[0] += 1
    name = f"out{_N[0]}.jsonl"
    Path(os.environ["CURATED_DIGEST_HOME"], name).write_text("".join(
        json.dumps({"id": i, "title": t, "url": f"https://example.com/{i}"}) + "\n"
        for i, t in pairs))
    return f"{{type: shell-items, run: 'cat {name}; exit 1'}}"


QUIET = "{type: shell, run: 'exit 0'}"
BROKEN = "{type: shell, run: 'echo boom >&2; exit 2'}"


def fake_curate(items, criteria, model):
    """The criteria string steers the fake: `fyi`, `boom`, `wall`, else act."""
    if criteria == "boom":
        raise ProviderError("provider said <script>no</script>")
    if criteria == "wall":
        raise RateLimited("quota", "provider_quota", 4_000_000_000)
    if criteria == "notier":      # the model omitted `tier`; parse_judgments' guess
        js = [Judgment(i.id, True, "fyi", "", line=i.title, tier_defaulted=True)
              for i in items]
        return js, js, 0.0
    js = [Judgment(i.id, True,
                   "fyi" if criteria == "fyi" or (criteria == "mixed"
                                                  and not i.title.startswith("ACT"))
                   else "act", "", line=i.title) for i in items]
    return js, js, 0.0


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "tasks").mkdir()
        env = unittest.mock.patch.dict(os.environ, {
            "CURATED_DIGEST_HOME": str(self.root),
            "CURATED_DIGEST_TASKS_DIR": str(self.root / "tasks"),
            "CURATED_DIGEST_STATE_DIR": str(self.root / "state")})
        env.start()
        self.addCleanup(env.stop)
        cur = unittest.mock.patch.object(dispatch, "curate", side_effect=fake_curate)
        cur.start()
        self.addCleanup(cur.stop)
        self.c = sqlite3.connect(":memory:", isolation_level=None)
        self.c.row_factory = sqlite3.Row
        store.ensure_schema(self.c)
        self.sent = []

    def member(self, tid, source=QUIET, criteria="act", schedule="bundled",
               urgency="digest", heading=None, extra="", first_run=False):
        (self.root / "tasks" / f"{tid}.yaml").write_text(MEMBER.format(
            id=tid, source=source, criteria=criteria, schedule=schedule,
            urgency=urgency, heading=heading or tid.title(), extra=extra))
        if not first_run:
            # Past R15's first-run watermark, so every finding is new.
            self.c.execute("INSERT OR IGNORE INTO task_state(task_id, initialized_at) "
                           "VALUES (?, 0)", (tid,))

    def bundle(self, members, tid="morning", extra=""):
        (self.root / "tasks" / f"{tid}.yaml").write_text(
            BUNDLE.format(id=tid, members=", ".join(members), extra=extra))

    def load(self):
        return load_all(self.root / "tasks")

    def run_bundle(self, tid="morning", send=True, dry_run=False):
        tasks, _ = self.load()
        b = next(t for t in tasks if t.id == tid)
        members, problems = taskmod.bundle_members(b, tasks)

        def fake_send(art):
            self.sent.append(art)
            if isinstance(send, Exception):
                raise send
            return send
        with unittest.mock.patch.object(channel, "send", side_effect=fake_send):
            return dispatch.run_bundle(self.c, b, members, problems=problems,
                                       dry_run=dry_run)

    def reported(self, tid):
        return {r["item_id"] for r in self.c.execute(
            "SELECT item_id FROM reported WHERE task_id=? AND reason='delivered'", (tid,))}


class Schema(Fixture):
    def test_a_bundle_loads_with_its_members_in_order(self):
        self.member("jobs")
        self.member("health")
        self.bundle(["health", "jobs"])
        tasks, errors = self.load()
        self.assertEqual(errors, [])
        b = next(t for t in tasks if t.id == "morning")
        self.assertEqual((b.kind, b.members, b.sources), ("bundle", ("health", "jobs"), ()))
        members, problems = taskmod.bundle_members(b, tasks)
        self.assertEqual([m.id for m in members], ["health", "jobs"])
        self.assertEqual(problems, [])

    def test_a_bundle_refuses_fields_its_members_own(self):
        for extra in ("model: fake:x", "criteria: c", 'actions: [{id: up, label: x}]',
                      "source: {type: shell, run: 'exit 0'}"):
            self.bundle(["a"], extra=extra)
            with self.assertRaises(TaskError, msg=extra):
                load_task(self.root / "tasks" / "morning.yaml")

    def test_a_bundle_is_never_urgent(self):
        (self.root / "tasks" / "morning.yaml").write_text(
            BUNDLE.format(id="morning", members="a", extra="").replace(
                "urgency: digest", "urgency: urgent"))
        with self.assertRaisesRegex(TaskError, "urgent is never bundled"):
            load_task(self.root / "tasks" / "morning.yaml")

    def test_an_urgent_task_cannot_say_bundled(self):
        self.member("pager", urgency="urgent")
        with self.assertRaisesRegex(TaskError, "urgent task is never bundled"):
            load_task(self.root / "tasks" / "pager.yaml")

    def test_a_bundled_task_has_no_window_of_its_own(self):
        self.member("jobs", extra='window: "07:00-22:00"')
        with self.assertRaisesRegex(TaskError, "no window"):
            load_task(self.root / "tasks" / "jobs.yaml")

    def test_duplicate_members_and_self_reference_are_refused(self):
        for members in (["a", "a"], ["morning"], []):
            self.bundle(members)
            with self.assertRaises(TaskError, msg=members):
                load_task(self.root / "tasks" / "morning.yaml")

    def test_a_bundled_member_is_never_due_on_its_own(self):
        self.assertFalse(taskmod.is_due("bundled", None, 1e9))

    def test_an_orphaned_member_is_a_loud_error_not_a_silent_skip(self):
        self.member("jobs")
        tasks, errors = self.load()
        self.assertEqual([t.id for t in tasks], ["jobs"])
        self.assertEqual(len(errors), 1)
        self.assertIn("no bundle lists jobs", str(errors[0]))

    def test_a_member_with_its_own_schedule_is_excluded_and_reported(self):
        """Otherwise it would deliver twice: alone at its time and bundled."""
        self.member("jobs", schedule="daily at 07:00")
        self.member("news")
        self.bundle(["jobs", "news"])
        tasks, errors = self.load()
        b = next(t for t in tasks if t.id == "morning")
        members, problems = taskmod.bundle_members(b, tasks)
        self.assertEqual([m.id for m in members], ["news"])
        self.assertEqual([p[0] for p in problems], ["jobs"])
        self.assertTrue(any("own schedule" in str(e) for e in errors))

    def test_a_member_claimed_by_two_bundles_runs_in_the_first_only(self):
        self.member("jobs")
        self.bundle(["jobs"], tid="a-first")
        self.bundle(["jobs"], tid="b-second")
        tasks, errors = self.load()
        by_id = {t.id: t for t in tasks}
        self.assertEqual(len(taskmod.bundle_members(by_id["a-first"], tasks)[0]), 1)
        self.assertEqual(taskmod.bundle_members(by_id["b-second"], tasks)[0], [])
        self.assertTrue(any("already in bundle a-first" in str(e) for e in errors))


class UrgentIsNeverBundled(Fixture):
    def test_an_urgent_task_listed_as_a_member_is_left_out_and_said(self):
        self.member("pager", source=items_cmd(("disk", "disk 98%")),
                    schedule="every 10m", urgency="urgent")
        self.member("news", source=items_cmd(("n1", "News one")))
        self.bundle(["pager", "news"])
        res = self.run_bundle()
        body = self.sent[0].body
        self.assertNotIn("disk 98%", body)
        self.assertIn("pager — is urgent; urgent is never bundled", body)
        self.assertEqual(set(res["members"]), {"news"})

    def test_dispatch_queues_the_bundle_and_the_urgent_task_but_no_member(self):
        self.member("pager", schedule="every 10m", urgency="urgent")
        self.member("news")
        self.bundle(["news"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli.main(["dispatch"])
        submitted = {s["task"] for s in json.loads(buf.getvalue())["submitted"]}
        self.assertIn("pager", submitted)
        self.assertNotIn("news", submitted)
        # The bundle's own window gates it like any task.
        due_now = taskmod.in_window('06:00-22:00', __import__("time").time())
        self.assertEqual("morning" in submitted, due_now)


class Rendering(Fixture):
    def test_needs_you_sections_lead_then_fyi_in_member_order(self):
        self.member("news", source=items_cmd(("n1", "News one")), criteria="fyi")
        self.member("health", source=items_cmd(("h1", "Disk at 91%")))
        self.member("quiet")
        self.member("jobs", source=items_cmd(("j1", "Globex: Staff Engineer"),
                                             ("j2", "Initech: Program Lead")))
        self.bundle(["news", "health", "quiet", "jobs"])
        self.run_bundle()
        (art,) = self.sent
        lines = art.body.split("\n")
        self.assertTrue(lines[0].startswith("<b>3 need you · 1 FYI</b> · Morning · "))
        heads = [ln for ln in lines if ln.startswith("<b>") and ln is not lines[0]]
        self.assertEqual(heads, ["<b>Health</b>", "<b>Jobs</b>", "<b>News</b>"])
        # R26: a member with nothing new adds nothing, not a "nothing today".
        self.assertNotIn("Quiet", art.body)
        self.assertNotIn("·", "".join(heads))       # the date stays on line 1

    def test_every_member_empty_sends_nothing(self):
        self.member("a")
        self.member("b", source="{type: rss, url: https://example.com/feed.xml}")
        self.bundle(["a", "b"])
        unchanged = unittest.mock.patch("curated_digest.sources.rss.fetch",
                                        return_value=(None, {}))     # a 304
        unchanged.start()
        self.addCleanup(unchanged.stop)
        res = self.run_bundle()
        self.assertEqual(res["outcome"], "silent")
        self.assertEqual(self.sent, [])

    def test_section_title_drops_the_date(self):
        for heading, want in (("Jobs · {date}", "Jobs"), ("Host URGENT · {date} {time}",
                              "Host URGENT"), ("{date}", "{date}"), ("Plain", "Plain")):
            self.assertEqual(renderer.section_title(heading), want)

    def test_a_member_link_becomes_its_heading_link(self):
        self.member("radar", source=items_cmd(("r1", "Role")),
                    extra="link: https://example.com/radar/")
        self.bundle(["radar"])
        self.run_bundle()
        self.assertIn('<b><a href="https://example.com/radar/">Radar</a></b>',
                      self.sent[0].body)


class Buttons(Fixture):
    UPDOWN = 'actions: [{id: up, label: "U"}, {id: down, label: "D"}]'
    MERGE = 'actions: [{id: merge, label: "Merge"}]'

    def setUp(self):
        super().setUp()
        self.member("health", source=items_cmd(("h1", "Disk at 91%")))
        self.member("builds", source=items_cmd(("b-1:built", "Build one"),
                                               ("b-2:failed", "Build two")),
                    extra=self.MERGE)
        self.member("radar", source=items_cmd(("Globex:7", "Globex: Staff Engineer")),
                    extra=self.UPDOWN)
        self.bundle(["health", "builds", "radar"])

    def test_numbers_run_across_the_whole_message(self):
        self.run_bundle()
        (art,) = self.sent
        numbered = [ln.split(".")[0] for ln in art.body.split("\n") if ln[:1].isdigit()]
        self.assertEqual(numbered, ["1", "2", "3"])
        self.assertIn("• <a href=\"https://example.com/h1\">Disk", art.body)  # unnumbered
        self.assertEqual([[label for label, _ in row] for row in art.buttons],
                         [["1 Merge"], ["2 Merge"], ["3 U", "3 D"]])

    def test_each_token_maps_to_its_member_and_item(self):
        self.run_bundle()
        (art,) = self.sent
        # In the order the bullets are numbered (newest first within a member).
        shown = [ln.split('href="https://example.com/')[1].split('"')[0]
                 for ln in art.body.split("\n") if ln[:1].isdigit()]
        want = [("builds", shown[0]), ("builds", shown[1]), ("radar", "Globex:7")]
        self.assertEqual(sorted(shown[:2]), ["b-1:built", "b-2:failed"])
        got = []
        for row in art.buttons:
            code, _, tok = actions.parse_callback(row[0][1])
            hit = actions.lookup_token(self.c, tok, code)
            got.append((hit["task_id"], hit["item_id"]))
        self.assertEqual(got, want)

    def test_a_tap_reaches_the_handler_with_the_member_task_unchanged(self):
        self.run_bundle()
        data = self.sent[0].buttons[2][1][1]           # "3 D": radar, down
        tasks, _ = self.load()
        runs = []

        def runner(argv, **kw):
            runs.append(argv)
            return subprocess.CompletedProcess(argv, 0, "ok\n", "")
        p = callbacks._Poller(self.c, lambda *a: True, {t.id: t for t in tasks},
                              "1", None, ["handler"], runner, lambda: 0)
        with unittest.mock.patch.object(actions, "_now", return_value=0):
            p.handle({"update_id": 1, "callback_query": {
                "id": "q", "from": {"id": 9}, "data": data,
                "message": {"chat": {"id": 1}}}})
        self.assertEqual(runs, [["handler", "radar", "down", "Globex:7"]])


class State(Fixture):
    def setUp(self):
        super().setUp()
        self.member("health", source=items_cmd(("h1", "Disk at 91%")))
        self.member("news", source=items_cmd(("n1", "News one")), criteria="fyi")
        self.bundle(["health", "news"])

    def test_a_confirmed_send_advances_each_member_on_what_it_showed(self):
        res = self.run_bundle()
        self.assertTrue(res["delivered"])
        self.assertEqual(self.reported("health"), {"h1"})
        self.assertEqual(self.reported("news"), {"n1"})
        rows = store.deliveries(self.c, task_id="morning")
        self.assertEqual([r["kind"] for r in rows], ["bundle"])
        # The next morning has nothing new to say.
        self.sent.clear()
        self.assertEqual(self.run_bundle()["outcome"], "silent")

    def test_a_send_that_returns_false_advances_nobody(self):
        res = self.run_bundle(send=False)
        self.assertEqual(res["outcome"], "delivery_failed")
        self.assertEqual(self.reported("health") | self.reported("news"), set())
        self.assertEqual(store.deliveries(self.c), [])

    def test_a_send_that_raises_advances_nobody(self):
        with self.assertRaises(channel.DeliveryError):
            self.run_bundle(send=channel.DeliveryError("telegram 502"))
        self.assertEqual(self.reported("health") | self.reported("news"), set())
        # Still there for the retry.
        self.sent.clear()
        self.assertTrue(self.run_bundle()["delivered"])
        self.assertEqual(self.reported("health"), {"h1"})

    def test_a_dry_run_writes_nothing(self):
        res = self.run_bundle(dry_run=True)
        self.assertEqual(res["outcome"], "dry_run")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.reported("health"), set())
        self.assertEqual(self.c.execute("SELECT COUNT(*) n FROM items").fetchone()["n"], 0)


class ShowAct(Fixture):
    """`show: act` drops FYI findings and settles them as withheld."""

    def setUp(self):
        super().setUp()
        self.member("health", source=items_cmd(("h1", "Disk at 91%")))
        self.member("news", source=items_cmd(("n1", "News one")), criteria="fyi")

    def reasons(self, tid):
        return {r["item_id"]: r["reason"] for r in self.c.execute(
            "SELECT item_id, reason FROM reported WHERE task_id=?", (tid,))}

    def test_default_is_all_and_a_bad_value_is_a_config_error(self):
        self.bundle(["health", "news"])
        tasks, errors = self.load()
        self.assertEqual(next(t for t in tasks if t.id == "morning").show, "all")
        self.bundle(["health", "news"], extra="show: act")
        tasks, errors = self.load()
        self.assertEqual(next(t for t in tasks if t.id == "morning").show, "act")
        for bad in ("fyi", "ACT", "true", "[act]"):
            self.bundle(["health", "news"], extra=f"show: {bad}")
            tasks, errors = self.load()
            self.assertTrue(any("show" in e.reason for e in errors), bad)

    def test_check_command_reports_it(self):
        self.bundle(["health", "news"], extra="show: nope")
        _, errors = self.load()
        (err,) = [e for e in errors if "show" in e.reason]
        self.assertIn("must be one of: all, act", err.reason)

    def test_only_act_findings_render_and_the_verdict_never_says_fyi(self):
        self.member("jobs", source=items_cmd(("a", "ACT Globex"), ("b", "Initech")),
                    criteria="mixed")
        self.bundle(["health", "news", "jobs"], extra="show: act")
        res = self.run_bundle()
        (art,) = self.sent
        self.assertTrue(art.body.startswith("<b>2 need you</b> · Morning"))
        self.assertIn("Disk at 91%", art.body)
        self.assertIn("ACT Globex", art.body)
        for text in ("News one", "Initech", "FYI", "<b>News</b>"):
            self.assertNotIn(text, art.body)
        self.assertEqual(self.reported("health"), {"h1"})
        self.assertEqual(self.reported("jobs"), {"a"})
        self.assertEqual(self.reasons("news"), {"n1": "withheld"})
        self.assertEqual(self.reasons("jobs"), {"a": "delivered", "b": "withheld"})
        self.assertEqual(res["withheld"], 2)

    def test_all_fyi_sends_nothing_and_records_the_withheld_items(self):
        self.bundle(["news"], extra="show: act")
        res = self.run_bundle()
        self.assertEqual(res["outcome"], "silent")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.reasons("news"), {"n1": "withheld"})
        # No pile-up: the next run has nothing, and show: all does not revive it.
        self.assertEqual(self.run_bundle()["outcome"], "silent")
        self.bundle(["news"])
        self.assertEqual(self.run_bundle()["outcome"], "silent")
        self.assertEqual(self.sent, [])

    def test_a_failed_send_records_nothing(self):
        self.bundle(["health", "news"], extra="show: act")
        self.assertEqual(self.run_bundle(send=False)["outcome"], "delivery_failed")
        self.assertEqual(self.reasons("news") | self.reasons("health"), {})
        with self.assertRaises(channel.DeliveryError):
            self.run_bundle(send=channel.DeliveryError("telegram 502"))
        self.assertEqual(self.reasons("news") | self.reasons("health"), {})
        self.sent.clear()
        self.run_bundle()                    # the retry settles both
        self.assertEqual(self.reasons("news"), {"n1": "withheld"})
        self.assertEqual(self.reported("health"), {"h1"})

    def test_a_dry_run_writes_nothing_even_when_silent(self):
        self.bundle(["news"], extra="show: act")
        self.assertEqual(self.run_bundle(dry_run=True)["outcome"], "silent")
        self.assertEqual(self.reasons("news"), {})
        self.bundle(["health", "news"], extra="show: act")
        self.assertEqual(self.run_bundle(dry_run=True)["outcome"], "dry_run")
        self.assertEqual(self.reasons("news") | self.reasons("health"), {})

    def test_a_broken_member_line_is_still_shown(self):
        self.member("disk", source=BROKEN)
        self.bundle(["disk", "news"], extra="show: act")
        self.run_bundle()
        (art,) = self.sent
        self.assertTrue(art.body.startswith("<b>1 not working</b>"))
        self.assertIn("⚠ source not working", art.body)
        self.assertNotIn("News one", art.body)
        self.assertEqual(self.reasons("news"), {"n1": "withheld"})

    def test_buttons_number_only_what_is_shown(self):
        act = '[{id: up, label: "+"}]'
        self.member("news", source=items_cmd(("n1", "News one")), criteria="fyi",
                    extra=f"actions: {act}")
        self.member("health", source=items_cmd(("h1", "Disk at 91%")),
                    extra=f"actions: {act}")
        self.bundle(["news", "health"], extra="show: act")
        self.run_bundle()
        (art,) = self.sent
        self.assertIn("1. ", art.body)
        self.assertEqual(len(art.buttons), 1)
        self.assertEqual(art.buttons[0][0][0], "1 +")


class ShowActFailOpen(ShowAct):
    """A notification is never withheld on a guess."""
    def inbox(self, tid, criteria):
        d = self.root / "state" / "inbox" / "alerts"
        d.mkdir(parents=True, exist_ok=True)
        (d / "door.json").write_text(json.dumps({"title": "Door left open"}))
        self.member(tid, source="{type: inbox, id: alerts}", criteria=criteria)
        self.bundle([tid, "news"], extra="show: act")

    def test_an_inbox_item_is_shown_even_when_the_model_says_fyi(self):
        self.inbox("alerts", "fyi")
        self.run_bundle()
        self.assertIn("Door left open", self.sent[0].body)
        self.assertEqual(self.reasons("alerts"), {k: "delivered"
                         for k in self.reasons("alerts")})
        self.assertEqual(len(self.reasons("alerts")), 1)

    def test_a_missing_tier_is_treated_as_act_not_withheld(self):
        self.member("jobs", source=items_cmd(("j", "Globex opening")), criteria="notier")
        self.bundle(["jobs", "news"], extra="show: act")
        self.run_bundle()
        self.assertIn("Globex opening", self.sent[0].body)
        self.assertEqual(self.reasons("jobs"), {"j": "delivered"})

    def test_parse_judgments_flags_a_defaulted_tier(self):
        from curated_digest.curate import parse_judgments
        js = parse_judgments('{"id": "a", "keep": true, "line": "x"}\n'
                             '{"id": "b", "keep": true, "tier": "fyi", "line": "y"}',
                             {"a", "b"})
        self.assertEqual([(j.tier, j.tier_defaulted) for j in js],
                         [("fyi", True), ("fyi", False)])

    def test_an_act_item_held_back_by_the_cap_is_not_recorded_and_returns(self):
        pairs = [(f"x{n}", f"Item {n}") for n in range(renderer.MAX_ACT + 1)]
        self.member("many", source=items_cmd(*pairs))
        self.bundle(["many"], extra="show: act")
        res = self.run_bundle()
        self.assertEqual(len(self.reasons("many")), renderer.MAX_ACT)
        self.assertEqual(res["withheld"], 0)
        self.sent.clear()
        self.run_bundle()
        self.assertEqual(len(self.reasons("many")), renderer.MAX_ACT + 1)
        self.assertEqual(set(self.reasons("many").values()), {"delivered"})

    def test_show_all_result_has_no_withheld_key(self):
        self.bundle(["health", "news"])
        self.assertNotIn("withheld", self.run_bundle())


class BrokenMembers(Fixture):
    def test_a_broken_source_is_a_line_under_its_member(self):
        self.member("health", source=f"[{{id: disk, type: shell, run: 'echo boom >&2; exit 2'}},"
                                     f" {{id: units, type: shell, run: 'exit 0'}}]")
        self.member("news", source=items_cmd(("n1", "News one")), criteria="fyi")
        self.bundle(["health", "news"])
        self.run_bundle()
        body = self.sent[0].body
        self.assertIn("<b>Health</b>\n⚠ disk not working (1 failed fetch)", body)
        self.assertTrue(body.startswith("<b>1 FYI · 1 not working</b>"))
        # Shown once, under the member, not again in the closing block.
        self.assertEqual(body.count("health/disk"), 0)

    def test_a_member_whose_only_source_fails_is_still_shown(self):
        self.member("health", source=BROKEN)
        self.bundle(["health"])
        self.run_bundle()
        self.assertIn("⚠ source not working (1 failed fetch)", self.sent[0].body)

    def test_a_model_error_is_a_line_and_never_leaks_its_text(self):
        self.member("ha", source=items_cmd(("x", "Entity gone")), criteria="boom")
        self.member("news", source=items_cmd(("n1", "News one")))
        self.bundle(["ha", "news"])
        res = self.run_bundle()
        body = self.sent[0].body
        self.assertIn("<b>Ha</b>\n⚠ not run: model error", body)
        self.assertNotIn("script", body)
        self.assertEqual(res["members"]["ha"]["outcome"], "error")
        self.assertEqual(self.reported("ha"), set())      # waits, not lost
        self.assertEqual(self.reported("news"), {"n1"})

    def test_a_member_that_did_not_load_is_named(self):
        (self.root / "tasks" / "typo.yaml").write_text("id: typo\ncritera: x\n")
        self.member("news", source=items_cmd(("n1", "News one")))
        self.bundle(["typo", "news"])
        self.run_bundle()
        self.assertIn("Not working\n• typo — task file missing or did not load",
                      self.sent[0].body)


class ProviderWall(Fixture):
    def test_a_walled_member_is_held_and_the_rest_still_go_out(self):
        self.member("jobs", source=items_cmd(("j1", "Globex: Staff Engineer")), criteria="wall")
        self.member("health", source=items_cmd(("h1", "Disk at 91%")))
        self.bundle(["jobs", "health"])
        with self.assertRaises(RateLimited) as cm:
            self.run_bundle()
        self.assertEqual(cm.exception.kind, "provider_quota")
        self.assertNotIn("Jobs", self.sent[0].body)
        self.assertEqual(self.reported("health"), {"h1"})
        self.assertEqual(self.reported("jobs"), set())

    def test_through_the_cli_it_yields_to_the_harness(self):
        self.member("jobs", source=items_cmd(("j1", "Globex: Staff Engineer")), criteria="wall")
        self.bundle(["jobs"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(["task", "run", "morning", "--dry-run"])
        self.assertEqual(code, 75)
        self.assertEqual(json.loads(buf.getvalue())["outcome"], "rate_limited")


class Cli(Fixture):
    def test_dry_run_prints_the_message_and_its_keyboard(self):
        self.member("radar", source=items_cmd(("Globex:7", "Globex: Staff Engineer")),
                    extra='actions: [{id: up, label: "U"}]')
        self.bundle(["radar"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(["task", "run", "morning", "--dry-run"])
        out = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("1. <a href=", out)
        self.assertIn("[1 U]", out)
        self.assertNotIn("|up|", out)                  # callback data stays private

    def test_task_list_names_the_bundle_that_runs_a_member(self):
        self.member("news")
        self.bundle(["news"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli.main(["task", "list"])
        self.assertRegex(buf.getvalue(), r"news\s+bundled\s+fake:judge\s+in morning")
        self.assertRegex(buf.getvalue(), r"morning\s+daily at 06:30\s+bundle of 1")

    def test_a_real_run_records_the_bundle_and_its_members_as_run(self):
        self.member("news", source=items_cmd(("n1", "News one")))
        self.bundle(["news"])
        tg = unittest.mock.patch.object(channel, "send", return_value=True)
        tg.start()
        self.addCleanup(tg.stop)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["task", "run", "morning"]), 0)
        from curated_digest import ledger
        with ledger.connect() as c:
            self.assertIsNotNone(store.last_run(c, "morning"))
            self.assertIsNotNone(store.last_run(c, "news"))

    def test_health_reads_a_members_interval_from_its_bundle(self):
        from curated_digest import health, ledger
        self.member("news", first_run=True)
        self.bundle(["news"])
        tasks, _ = self.load()
        with ledger.connect() as c:
            store.ensure_schema(c)
            c.execute("INSERT INTO task_state(task_id, initialized_at, last_run_at) "
                      "VALUES ('news', 0, ?)", (store.now() - 2 * 86400,))
            # Two days quiet is inside 3x the bundle's daily interval (R37).
            self.assertEqual(health.check(c, tasks)["stale_tasks"], [])
            c.execute("UPDATE task_state SET last_run_at=? WHERE task_id='news'",
                      (store.now() - 4 * 86400,))
            self.assertEqual(health.check(c, tasks)["stale_tasks"], ["news"])


class Chunking(unittest.TestCase):
    def test_each_row_rides_on_the_chunk_holding_its_bullet(self):
        filler = ["x" * 200] * 25                      # ~5000 chars: two chunks
        body = "\n".join(["head", "1. first"] + filler + ["2. second"])
        art = Artifact(body, kind="html",
                       buttons=((("1 U", "a"),), (("2 U", "b"),)),
                       button_lines=(1, len(filler) + 2))
        sent = []

        def fake_post(token, chat, text, timeout, parse_mode=None, reply_markup=None):
            sent.append((text, reply_markup))
        with unittest.mock.patch.object(channel, "_cfg", return_value=("T", "C")), \
                unittest.mock.patch.object(channel, "_post", side_effect=fake_post):
            self.assertTrue(channel.send(art))
        self.assertEqual(len(sent), 2)
        (t1, m1), (t2, m2) = sent
        self.assertIn("1. first", t1)
        self.assertIn("2. second", t2)
        self.assertEqual(m1["inline_keyboard"][0][0]["callback_data"], "a")
        self.assertEqual(m2["inline_keyboard"][0][0]["callback_data"], "b")
        self.assertEqual(len(m1["inline_keyboard"]) + len(m2["inline_keyboard"]), 2)

    def test_a_long_bundle_anchors_rows_to_their_bullets(self):
        js, by_id = [], {}
        for k in range(4):
            iid = f"i{k}"
            js.append(Judgment(iid, True, "act", "", line=f"Item {k} " + "y" * 140))
            by_id[iid] = type("It", (), {"title": f"T{k}", "url": "", "source_id": "s"})()
        sections = [renderer.Section(key=f"m{n}", title=f"M{n}", judgments=tuple(js),
                                     items_by_id=by_id,
                                     actions=(taskmod.Action("up", "U"),),
                                     button=lambda iid, aid, n=n: f"{n}:{iid}")
                    for n in range(8)]
        art = renderer.render_bundle(sections, heading="Morning")
        spans = channel._spans(art.body)
        self.assertGreater(len(spans), 1)
        lines = art.body.split("\n")
        for row, at in zip(art.buttons, art.button_lines):
            num = row[0][0].split()[0]
            self.assertTrue(lines[at].startswith(f"{num}. "))
        per = channel._rows_per_chunk(spans, art.buttons, art.button_lines)
        for (text, _), rows in zip(spans, per):
            for row in rows:
                self.assertIn(f"\n{row[0][0].split()[0]}. ", "\n" + text)


class InboxTier(Fixture):
    """An inbox note declares itself `fyi`; a `show: act` bundle withholds
    it and settles it; nothing else about an inbox note changes."""

    def note(self, key, title, **extra):
        d = self.root / "state" / "inbox" / "notes"
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{key}.json"
        p.write_text(json.dumps({"title": title, **extra}))
        return p

    def setUp(self):
        super().setUp()
        self.member("health", source=items_cmd(("h1", "Disk at 91%")))
        self.member("notes", source="{type: inbox, id: notes}", criteria="act")
        self.bundle(["health", "notes"], extra="show: act")

    def reasons(self, tid="notes"):
        return {r["item_id"]: r["reason"] for r in self.c.execute(
            "SELECT item_id, reason FROM reported WHERE task_id=?", (tid,))}

    def test_default_tier_is_act_and_shown(self):
        self.note("door", "Door left open")
        self.run_bundle()
        self.assertIn("Door left open", self.sent[0].body)
        self.assertEqual(set(self.reasons().values()), {"delivered"})

    def test_an_fyi_note_is_withheld_and_settled_after_the_send(self):
        self.note("door", "Door left open")
        self.note("weekly", "Weekly report ready", tier="fyi")
        res = self.run_bundle()
        body = self.sent[0].body
        self.assertIn("Door left open", body)
        self.assertNotIn("Weekly report", body)
        self.assertEqual(sorted(self.reasons().values()), ["delivered", "withheld_declared"])
        self.assertEqual(res["withheld"], 1)
        # Not re-sent, and the file is still there for the edition.
        self.assertTrue((self.root / "state/inbox/notes/weekly.json").exists())
        self.sent.clear()
        self.assertEqual(self.run_bundle()["outcome"], "silent")

    def test_only_fyi_notes_send_nothing_and_are_settled(self):
        self.member("health", source=QUIET)
        self.note("weekly", "Weekly report ready", tier="fyi")
        self.assertEqual(self.run_bundle()["outcome"], "silent")
        self.assertEqual(self.sent, [])
        self.assertEqual(list(self.reasons().values()), ["withheld_declared"])

    def test_nothing_is_settled_when_the_send_fails_or_on_a_dry_run(self):
        self.note("weekly", "Weekly report ready", tier="fyi")
        self.assertEqual(self.run_bundle(dry_run=True)["outcome"], "dry_run")
        self.assertEqual(self.reasons(), {})
        self.assertEqual(self.run_bundle(send=False)["outcome"], "delivery_failed")
        self.assertEqual(self.reasons(), {})
        self.sent.clear()
        self.run_bundle()                       # the retry settles it
        self.assertEqual(list(self.reasons().values()), ["withheld_declared"])

    def test_show_all_still_sends_an_fyi_note(self):
        self.bundle(["health", "notes"])
        self.note("weekly", "Weekly report ready", tier="fyi")
        self.run_bundle()
        self.assertIn("Weekly report", self.sent[0].body)
        self.assertEqual(self.reasons(), {k: "delivered" for k in self.reasons()})

    def test_a_bad_tier_value_is_act(self):
        for bad in ("FYI", "low", True, ["fyi"], None):
            self.note("odd", "Odd note", tier=bad)
            raw, _ = inbox.fetch("notes")
            (it,) = inbox.parse(raw, "notes")
            self.assertEqual(it.tier, "act", bad)

    def test_a_note_that_escalates_to_act_is_shown_even_if_withheld_before(self):
        self.note("hvac", "Thermostat unavailable", tier="fyi")
        self.run_bundle()
        self.assertEqual(list(self.reasons().values()), ["withheld_declared"])
        self.sent.clear()
        self.note("hvac", "Thermostat unavailable")      # same title, now act
        self.run_bundle()
        self.assertIn("Thermostat unavailable", self.sent[0].body)
        self.assertEqual(list(self.reasons().values()), ["delivered"])

    def test_a_note_that_drops_to_fyi_after_delivery_is_not_resent(self):
        self.note("hvac", "Thermostat unavailable")
        self.run_bundle()
        self.sent.clear()
        self.note("hvac", "Thermostat unavailable", tier="fyi")
        self.run_bundle()
        self.assertEqual(self.sent, [])
        self.assertEqual(list(self.reasons().values()), ["delivered"])

    def test_a_recurrence_after_resolving_is_withheld_again_not_lost(self):
        p = self.note("weekly", "Weekly report ready", tier="fyi")
        self.run_bundle()
        p.unlink()
        self.run_bundle()                                # resolved: forgotten
        self.assertEqual(self.reasons(), {})
        self.sent.clear()
        self.note("weekly", "Weekly report ready", tier="fyi")
        self.run_bundle()
        self.assertEqual(self.sent, [])
        self.assertEqual(list(self.reasons().values()), ["withheld_declared"])


    def test_a_model_fyi_stays_settled_when_the_item_is_ingested_again(self):
        """Withheld rows are not tier-declared notes: only a declared note is re-offered."""
        self.member("news", source=items_cmd(("n1", "News one")), criteria="fyi")
        self.bundle(["health", "news"], extra="show: act")
        self.run_bundle()
        self.run_bundle()
        self.assertEqual(self.reasons("news"), {"n1": "withheld"})
        self.assertEqual(len(self.sent), 1)


class PublishedIsOnsetForStates(Fixture):
    """A state source's `published` is an onset, not a recency."""

    def test_an_old_onset_does_not_age_a_standing_fault_out(self):
        old = "2026-01-01"
        path = Path(os.environ["CURATED_DIGEST_HOME"], "old.jsonl")
        path.write_text(json.dumps({"id": "f1", "title": "Pump failing",
                                    "published": old}) + "\n")
        self.member("pumps", source="{type: shell-items, run: 'cat old.jsonl; exit 1'}",
                    extra="prefilter: {max_age_days: 30}")
        self.bundle(["pumps"])
        self.run_bundle()
        self.assertIn("Pump failing", self.sent[0].body)
        self.assertEqual(self.reported("pumps"), {"f1"})

    def test_state_sources_order_by_fetch_not_onset(self):
        from curated_digest.sources.base import Item
        items = [Item("old", "s", "", "t", "b", 1_000_000_000, 100),
                 Item("new", "s", "", "t", "b", 1_900_000_000, 90)]
        store.ingest(self.c, items)
        store.record_run(self.c, "x")
        first = lambda **kw: [r["item_id"] for r in
                              store.candidates(self.c, "x", ["s"], **kw)]
        self.assertEqual(first(), ["new", "old"])               # a feed: by date
        self.assertEqual(first(by_fetch=("s",)), ["old", "new"])  # a state: by fetch

    def test_a_feed_item_is_still_aged_out(self):
        from curated_digest.curate import prefilter
        from curated_digest.sources.base import Item
        it = Item("a", "feed", "", "t", "b", 1_000_000_000, 1_900_000_000)
        self.assertEqual(prefilter([it], max_age_days=30, now=1_900_000_000), [])
        self.assertEqual(prefilter([it], max_age_days=30, now=1_900_000_000,
                                   state_sources=frozenset({"feed"})), [it])


class StandingLink(Fixture):
    LINK = 'link: {text: "Daily page", url: "https://example.com/daily/"}'

    def test_link_renders_under_the_verdict_and_anchors_hold(self):
        self.member("health", source=items_cmd(("h1", "Disk at 91%")),
                    extra='actions: [{id: up, label: "U"}]')
        self.bundle(["health"], extra=self.LINK)
        self.run_bundle()
        (art,) = self.sent
        lines = art.body.split("\n")
        self.assertTrue(lines[0].startswith("<b>"), lines[0])
        self.assertEqual(lines[1], '<a href="https://example.com/daily/">Daily page</a> →')
        for row, at in zip(art.buttons, art.button_lines):
            self.assertTrue(lines[at][:1].isdigit(), lines[at])

    def test_link_never_makes_a_message(self):
        self.member("a")
        self.member("b")
        self.bundle(["a", "b"], extra=self.LINK)
        res = self.run_bundle()
        self.assertEqual(res["outcome"], "silent")
        self.assertEqual(self.sent, [])

    def test_link_is_validated(self):
        bad = ['link: https://example.com/', 'link: {text: x}',
               'link: {text: x, url: "https://e.com/", more: 1}',
               'link: {text: "", url: "https://e.com/"}',
               'link: {text: "' + "a" * 61 + '", url: "https://e.com/"}',
               'link: {text: "a\\nb", url: "https://e.com/"}',
               'link: {text: x, url: "http://e.com/"}',
               'link: {text: x, url: "https://"}',
               'link: {text: x, url: "https://e.com/a b"}']
        for extra in bad:
            self.bundle(["a"], extra=extra)
            with self.assertRaises(TaskError, msg=extra):
                load_task(self.root / "tasks" / "morning.yaml")

    def test_a_good_link_loads_and_a_bundle_without_one_has_none(self):
        self.bundle(["a"], extra=self.LINK)
        t = load_task(self.root / "tasks" / "morning.yaml")
        self.assertEqual(t.bundle_link, ("Daily page", "https://example.com/daily/"))
        self.assertIsNone(t.link)
        self.bundle(["a"])
        self.assertIsNone(load_task(self.root / "tasks" / "morning.yaml").bundle_link)


if __name__ == "__main__":
    unittest.main()

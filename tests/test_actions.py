"""D43/D44: inline buttons on the way out, and checks that report several
findings. The poller (the way back in) is in test_callbacks.py.

What these pin: a task's `actions` are validated strictly; each presented item
gets its own numbered row; callback data fits 64 bytes and carries only an
opaque token; tokens map back to the engine's own ids and expire; the keyboard
rides on the last chunk; a dry run mints nothing; and a multi-finding check
yields one item per finding with its own id, or is broken.
"""
import json
import os
import sqlite3
import sys
import unittest
import unittest.mock
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest import actions, store  # noqa: E402
from curated_digest.channels import telegram as channel  # noqa: E402
from curated_digest.curate import Judgment  # noqa: E402
from curated_digest.renderers import Artifact, telegram as renderer  # noqa: E402
from curated_digest.sources import shell_items  # noqa: E402
from curated_digest.sources.base import SourceError  # noqa: E402
from curated_digest.task import Action, TaskError, load_task  # noqa: E402

TASK = """\
id: {id}
source: {{type: rss, url: https://example.com/feed.xml}}
criteria: c
schedule: daily at 07:00
model: verbatim:title
renderer: telegram
channel: telegram
urgency: digest
heading: "H"
{extra}"""

UPDOWN = (Action("up", "👍"), Action("down", "👎"))


def conn():
    c = sqlite3.connect(":memory:", isolation_level=None)
    c.row_factory = sqlite3.Row
    store.ensure_schema(c)
    return c


@dataclass(frozen=True)
class It:
    id: str
    title: str
    url: str = "https://example.com/x"
    source_id: str = "globex-jobs"


class TaskSchema(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def load(self, extra, tid="globex-jobs"):
        p = Path(self.tmp.name) / f"{tid}.yaml"
        p.write_text(TASK.format(id=tid, extra=extra))
        return load_task(p)

    def test_actions_are_optional_and_default_to_none(self):
        self.assertEqual(self.load("").actions, ())

    def test_actions_load_in_order(self):
        t = self.load('actions: [{id: up, label: "👍"}, {id: down, label: "👎"}]')
        self.assertEqual(t.actions, UPDOWN)

    def test_bad_actions_are_task_errors(self):
        for bad in ('actions: {id: up, label: x}',
                    'actions: [{id: Up, label: x}]',
                    'actions: [{id: "up\\n", label: x}]',
                    'actions: [{id: "up|down", label: x}]',
                    'actions: [{id: up}]',
                    'actions: [{id: up, label: x, run: "rm -rf"}]',
                    'actions: [{id: up, label: ""}]',
                    'actions: [{id: up, label: "seventeen chars!!"}]',
                    'actions: [{id: up, label: x}, {id: up, label: y}]',
                    'actions: [{id: a, label: x}, {id: b, label: x}, {id: c, label: x},'
                    ' {id: d, label: x}, {id: e, label: x}]'):
            with self.subTest(bad=bad), self.assertRaises(TaskError):
                self.load(bad)

    def test_shell_items_takes_run_like_shell(self):
        p = Path(self.tmp.name) / "builds.yaml"
        p.write_text(TASK.format(id="builds", extra="").replace(
            "{type: rss, url: https://example.com/feed.xml}",
            "{type: shell-items, id: builds, run: 'checks/builds.sh'}"))
        t = load_task(p)
        self.assertEqual((t.sources[0].type, t.sources[0].locator),
                         ("shell-items", "checks/builds.sh"))
        p.write_text(TASK.format(id="builds", extra="").replace(
            "{type: rss, url: https://example.com/feed.xml}",
            "{type: shell-items, url: https://example.com/x}"))
        with self.assertRaises(TaskError):
            load_task(p)


class CallbackProtocol(unittest.TestCase):
    def test_callback_data_fits_64_bytes_for_any_task_id(self):
        data = actions.callback_data("t" * 200, "a" * 16, "0123abcd")
        self.assertLessEqual(len(data.encode()), 64)
        self.assertEqual(actions.parse_callback(data),
                         (actions.task_code("t" * 200), "a" * 16, "0123abcd"))

    def test_anything_off_format_is_refused(self):
        for bad in (None, 7, "", "abc", "abcdef|up|0123abc", "abcdef|up|0123abcg",
                    "ABCDEF|up|0123abcd", "abcdef|up|0123abcd|x", "abcdef|Up|0123abcd",
                    "abcdef|up|0123abcd\n", "abcdef|up;rm|0123abcd", "x" * 65):
            with self.subTest(bad=bad):
                self.assertIsNone(actions.parse_callback(bad))


class Tokens(unittest.TestCase):
    def setUp(self):
        self.c = conn()

    def test_a_token_maps_back_to_the_engines_ids(self):
        tok = actions.mint_token(self.c, "globex-jobs", "globex-jobs/board", "Globex:42",
                                 "Staff Engineer", now=1000)
        self.assertRegex(tok, r"^[0-9a-f]{8}$")
        row = actions.lookup_token(self.c, tok, actions.task_code("globex-jobs"), now=1001)
        self.assertEqual((row["task_id"], row["item_id"], row["title"]),
                         ("globex-jobs", "Globex:42", "Staff Engineer"))

    def test_tokens_expire_after_14_days(self):
        tok = actions.mint_token(self.c, "t", "s", "i", "x", now=0)
        code = actions.task_code("t")
        self.assertIsNotNone(actions.lookup_token(self.c, tok, code, now=14 * 86400))
        self.assertIsNone(actions.lookup_token(self.c, tok, code, now=14 * 86400 + 1))

    def test_a_task_code_that_disagrees_with_the_row_is_unknown(self):
        tok = actions.mint_token(self.c, "t", "s", "i", "x", now=0)
        self.assertIsNone(actions.lookup_token(self.c, tok, actions.task_code("other"), now=1))
        self.assertIsNone(actions.lookup_token(self.c, "deadbeef", actions.task_code("t"), now=1))

    def test_a_collision_draws_again(self):
        actions.mint_token(self.c, "t", "s", "i", "x", now=0)
        first = self.c.execute("SELECT token FROM action_tokens").fetchone()["token"]
        with unittest.mock.patch("secrets.token_hex", side_effect=[first, "0000abcd"]):
            self.assertEqual(actions.mint_token(self.c, "t", "s", "j", "y", now=0), "0000abcd")

    def test_old_rows_are_pruned_long_after_they_expire(self):
        actions.mint_token(self.c, "t", "s", "i", "x", now=0)
        actions.mint_token(self.c, "t", "s", "j", "y", now=actions.TOKEN_KEEP + 1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) n FROM action_tokens").fetchone()["n"], 1)

    def test_the_actions_log_is_append_only(self):
        actions.record(self.c, "done", token="0123abcd", action_id="up", now=5)
        with self.assertRaises(sqlite3.DatabaseError):
            self.c.execute("UPDATE actions SET outcome='failed'")
        with self.assertRaises(sqlite3.DatabaseError):
            self.c.execute("DELETE FROM actions")

    def test_already_done_is_per_token_and_action_within_24h(self):
        actions.record(self.c, "done", token="0123abcd", action_id="up", now=100)
        actions.record(self.c, "failed", token="0123abcd", action_id="down", now=100)
        self.assertTrue(actions.already_done(self.c, "0123abcd", "up", now=100 + 86400))
        self.assertFalse(actions.already_done(self.c, "0123abcd", "up", now=100 + 86401))
        self.assertFalse(actions.already_done(self.c, "0123abcd", "down", now=101))
        self.assertFalse(actions.already_done(self.c, "ffffffff", "up", now=101))


def button(iid, aid):
    return f"cb:{iid}:{aid}"


class Keyboard(unittest.TestCase):
    def render(self, n, **kw):
        js = [Judgment(f"i{k}", True, "act", "w", line=f"Line {k}") for k in range(n)]
        by_id = {j.item_id: It(j.item_id, f"T{j.item_id}") for j in js}
        return renderer.render(js, by_id, heading="H", **kw)

    def test_no_actions_means_no_buttons_and_unchanged_bullets(self):
        plain = self.render(3)
        self.assertEqual(plain.buttons, ())
        self.assertEqual(self.render(3, actions=(), button=button).body, plain.body)

    def test_each_item_gets_a_numbered_row(self):
        art = self.render(3, actions=UPDOWN, button=button)
        self.assertEqual(art.buttons, (
            (("1 👍", "cb:i0:up"), ("1 👎", "cb:i0:down")),
            (("2 👍", "cb:i1:up"), ("2 👎", "cb:i1:down")),
            (("3 👍", "cb:i2:up"), ("3 👎", "cb:i2:down"))))
        lines = [ln for ln in art.body.split("\n") if ln[:1].isdigit()]
        self.assertEqual([ln.split(".")[0] for ln in lines], ["1", "2", "3"])
        self.assertNotIn("•", art.body)

    def test_a_single_item_needs_no_number(self):
        art = self.render(1, actions=UPDOWN, button=button)
        self.assertEqual(art.buttons, ((("👍", "cb:i0:up"), ("👎", "cb:i0:down")),))
        self.assertIn("• ", art.body)

    def test_only_presented_items_get_buttons(self):
        """Tiers are capped (R27). A held-back item has no bullet, so it must
        not have a button either."""
        art = self.render(renderer.MAX_ACT + 3, actions=UPDOWN, button=button)
        self.assertEqual(len(art.buttons), renderer.MAX_ACT)
        self.assertEqual([r[0][1].split(":")[1] for r in art.buttons], list(art.rendered_ids))

    def test_markup_goes_on_the_last_chunk_only(self):
        body = "\n".join(f"line {i} " + "x" * 200 for i in range(40))
        art = Artifact(body, kind="html", buttons=((("1 👍", "abcdef|up|0123abcd"),),))
        sent = []

        def fake_post(token, chat, text, timeout, parse_mode=None, reply_markup=None):
            sent.append(reply_markup)
        with unittest.mock.patch.object(channel, "_cfg", return_value=("T", "C")), \
                unittest.mock.patch.object(channel, "_post", side_effect=fake_post):
            self.assertTrue(channel.send(art))
        self.assertGreater(len(sent), 1)
        self.assertTrue(all(m is None for m in sent[:-1]))
        self.assertEqual(sent[-1], {"inline_keyboard": [[
            {"text": "1 👍", "callback_data": "abcdef|up|0123abcd"}]]})

    def test_reply_markup_is_sent_as_json(self):
        art = Artifact("hi", kind="html", buttons=((("👍", "abcdef|up|0123abcd"),),))
        resp = unittest.mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b'{"ok": true}'
        with unittest.mock.patch.object(channel, "_cfg", return_value=("T", "C")), \
                unittest.mock.patch("urllib.request.urlopen", return_value=resp) as up:
            channel.send(art)
        import urllib.parse
        fields = urllib.parse.parse_qs(up.call_args[0][0].data.decode())
        self.assertEqual(json.loads(fields["reply_markup"][0])["inline_keyboard"][0][0]
                         ["callback_data"], "abcdef|up|0123abcd")


class DispatchMintsTokens(unittest.TestCase):
    """End to end through run_task with a fixture check and the channel mocked."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        env = unittest.mock.patch.dict(os.environ, {
            "CURATED_DIGEST_STATE_DIR": str(root / "state"),
            "CURATED_DIGEST_HOME": str(root)})
        env.start()
        self.addCleanup(env.stop)
        out = root / "out.jsonl"
        out.write_text(
            json.dumps({"id": "Globex:7", "title": "Globex: Staff Engineer",
                        "url": "https://example.com/7"}) + "\n"
            + json.dumps({"id": "Initech:9", "title": "Initech: Program Lead"}) + "\n")
        (root / "jobs.yaml").write_text(TASK.format(id="jobs", extra=(
            'actions: [{id: up, label: "👍"}, {id: down, label: "👎"}]\n')).replace(
            "{type: rss, url: https://example.com/feed.xml}",
            "{type: shell-items, id: jobs, run: 'cat out.jsonl; exit 1'}"))
        from curated_digest import dispatch, ledger, task
        self.dispatch, self.task = dispatch, task
        self.t = task.load_task(root / "jobs.yaml")
        ctx = ledger.connect()
        self.c = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        store.ensure_schema(self.c)
        self.c.execute("INSERT INTO task_state(task_id, initialized_at) VALUES ('jobs', 0)")

    def test_a_delivered_digest_carries_buttons_backed_by_tokens(self):
        sent = []
        with unittest.mock.patch.object(channel, "send",
                                        side_effect=lambda a: sent.append(a) or True):
            res = self.dispatch.run_task(self.c, self.t)
        self.assertTrue(res["delivered"])
        (art,) = sent
        self.assertEqual(len(art.buttons), 2)
        rows = {r["item_id"]: r for r in self.c.execute("SELECT * FROM action_tokens")}
        self.assertEqual(set(rows), {"Globex:7", "Initech:9"})
        for row_buttons in art.buttons:
            code, aid, tok = actions.parse_callback(row_buttons[0][1])
            self.assertEqual(aid, "up")
            hit = actions.lookup_token(self.c, tok, code)
            self.assertEqual(hit["task_id"], "jobs")
        # Nothing about the item travels in the button except the token.
        self.assertFalse(any("Globex" in d or "Initech" in d
                             for row in art.buttons for _, d in row))

    def test_a_dry_run_mints_nothing(self):
        res = self.dispatch.run_task(self.c, self.t, dry_run=True)
        self.assertEqual(res["outcome"], "dry_run")
        self.assertEqual(self.c.execute("SELECT COUNT(*) n FROM action_tokens").fetchone()["n"], 0)


class ShellItems(unittest.TestCase):
    def parse(self, out, rc=1):
        return shell_items.parse(json.dumps({"rc": rc, "out": out}).encode(), "s")

    def test_each_line_is_its_own_item_with_its_own_id(self):
        items = self.parse('{"id": "Globex:7", "title": "Globex  Staff\\tEngineer", '
                           '"body": "b", "url": "https://example.com/7"}\n'
                           '{"id": "nightly-fix", "title": "Fix the flaky test"}\n')
        self.assertEqual([(i.id, i.title, i.url) for i in items],
                         [("Globex:7", "Globex Staff Engineer", "https://example.com/7"),
                          ("nightly-fix", "Fix the flaky test", "")])
        self.assertEqual(items[1].body, "Fix the flaky test")

    def test_healthy_is_silent(self):
        self.assertEqual(self.parse("", rc=0), [])

    def test_malformed_output_is_a_broken_check(self):
        for bad in ("", "not json", "[1]", '{"title": "no id"}', '{"id": "x"}',
                    '{"id": "-rf", "title": "t"}', '{"id": " x", "title": "t"}',
                    '{"id": "a\\u202eb", "title": "t"}', '{"id": "a\\nb", "title": "t"}',
                    '{"id": "x", "title": "t"}\n{"id": "x", "title": "u"}',
                    '{"id": "x", "title": "t", "url": 5}',
                    "\n".join(json.dumps({"id": f"i{n}", "title": "t"}) for n in range(51))):
            with self.subTest(bad=bad[:40]), self.assertRaises(SourceError):
                self.parse(bad)

    def test_findings_are_states(self):
        self.assertTrue(shell_items.FINDINGS_ARE_CURRENT)


class ShellItemsPublished(unittest.TestCase):
    """D58: an optional, strictly validated ISO `published` becomes published_at."""
    NOW = 1_797_000_000          # 2026-12-11T13:20:00Z

    def pub(self, value, **extra):
        obj = {"id": "x", "title": "t", **({} if value is ... else {"published": value}),
               **extra}
        raw = json.dumps({"rc": 1, "out": json.dumps(obj)}).encode()
        (item,) = shell_items.parse(raw, "s", fetched_at=self.NOW)
        return item.published_at

    def test_absent_is_none(self):
        self.assertIsNone(self.pub(...))

    def test_valid_forms_become_utc_epoch(self):
        for v, want in (("2026-12-10", 1_796_860_800),
                        ("2026-12-10T08:30:00Z", 1_796_891_400),
                        ("2026-12-10T08:30:00", 1_796_891_400),
                        ("2026-12-10 08:30", 1_796_891_400),
                        ("2026-12-10T01:30:00-07:00", 1_796_891_400),
                        ("2026-12-10T08:30:00.250Z", 1_796_891_400)):
            with self.subTest(v=v):
                self.assertEqual(self.pub(v), want)

    def test_malformed_is_dropped_and_the_item_survives(self):
        for v in ("", "yesterday", "20261210", "2026-W50-2", "2026-13-01",
                  "2026-02-30", "2026-12-10T25:00", "2026-12-10T08:30:00+0700",
                  "2026-12-10T08:30:00 UTC", " 2026-12-10", "1999-12-31",
                  "2027-01-01", 1_796_860_800, 2026.5, True, None, [], {}):
            with self.subTest(v=v):
                self.assertIsNone(self.pub(v))

    def test_it_reaches_the_curation_prompt_and_the_edition_writer(self):
        from curated_digest import curate
        from curated_digest.edition import model_writer
        raw = json.dumps({"rc": 1, "out": json.dumps(
            {"id": "x", "title": "t", "published": "2026-12-08"})}).encode()
        (item,) = shell_items.parse(raw, "s", fetched_at=self.NOW)
        self.assertIn("published: 1796688000", curate.build_prompt([item], "c"))
        prompt, _ = model_writer.build_items([item])
        self.assertIn("published: 2026-12-08", prompt)


if __name__ == "__main__":
    unittest.main()

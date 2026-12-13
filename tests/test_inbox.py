"""D46: the inbox source and `notify`.

What matters here: a file is a state (written opens, deleted resolves, D37), a
broken file is visible without taking the rest down (R36), a producer cannot
reach outside its directory or escalate itself, and nothing a producer writes
is obeyed.
"""
import io
import json
import os
import sqlite3
import stat
import subprocess
import sys
import time
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest import cli, dispatch, health, ledger, store  # noqa: E402
from curated_digest.channels import telegram as channel  # noqa: E402
from curated_digest.sources import SOURCE_TYPES, inbox  # noqa: E402
from curated_digest.sources.base import SourceError  # noqa: E402
from curated_digest.task import Source, TaskError, load_all, load_task  # noqa: E402

TASK = """\
id: {id}
source: {{type: inbox, id: {name}}}
criteria: anything
schedule: every 30m
model: verbatim:title
renderer: telegram
channel: telegram
urgency: digest
heading: "Alerts"
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = unittest.mock.patch.dict(os.environ, {
            "CURATED_DIGEST_HOME": str(self.root),
            "CURATED_DIGEST_STATE_DIR": str(self.root / "state"),
            "CURATED_DIGEST_INBOX_DIR": str(self.root / "inbox")})
        env.start()
        self.addCleanup(env.stop)
        self.inbox = self.root / "inbox"

    def put(self, name, key, doc, *, age=60):
        d = self.inbox / name
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{key}.json"
        p.write_text(doc if isinstance(doc, str) else json.dumps(doc))
        t = time.time() - age
        os.utime(p, (t, t))
        return p

    def read(self, name="alerts"):
        raw, _ = inbox.fetch(name)
        return inbox.parse(raw, f"t/{name}", fetched_at=int(time.time()))


class Notify(Base):
    def run_cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(["notify", *argv])
        return code, json.loads(buf.getvalue())

    def test_writes_the_state_file_with_private_permissions(self):
        code, res = self.run_cli("alerts", "disk-full", "--title", "Disk is full",
                                 "--body", "92% used", "--link", "https://example.com/d")
        self.assertEqual((code, res["ok"]), (0, True))
        p = self.inbox / "alerts" / "disk-full.json"
        self.assertEqual(json.loads(p.read_text()),
                         {"title": "Disk is full", "body": "92% used",
                          "link": "https://example.com/d"})
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.inbox / "alerts").stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.inbox.stat().st_mode), 0o700)

    def test_the_write_is_a_rename_from_a_hidden_temp_in_the_same_dir(self):
        seen = []
        real = os.replace

        def spy(src, dst):
            seen.append((Path(src).name, Path(dst).name, Path(src).parent == Path(dst).parent))
            return real(src, dst)
        with unittest.mock.patch("os.replace", side_effect=spy):
            self.run_cli("alerts", "k", "--title", "T")
        (src, dst, same_dir), = seen
        self.assertEqual(dst, "k.json")
        self.assertTrue(src.startswith(".k.json.") and src.endswith(".tmp"))
        self.assertTrue(same_dir)
        self.assertEqual([p.name for p in (self.inbox / "alerts").iterdir()], ["k.json"])

    def test_tier_fyi_is_written_and_act_is_left_out(self):
        self.run_cli("alerts", "a", "--title", "T", "--tier", "fyi")
        self.run_cli("alerts", "b", "--title", "T", "--tier", "act")
        self.run_cli("alerts", "c", "--title", "T")
        docs = {k: json.loads((self.inbox / "alerts" / f"{k}.json").read_text())
                for k in "abc"}
        self.assertEqual(docs["a"]["tier"], "fyi")
        self.assertNotIn("tier", docs["b"])
        self.assertNotIn("tier", docs["c"])

    def test_a_bad_tier_is_refused(self):
        with self.assertRaises(SystemExit), unittest.mock.patch("sys.stderr"):
            self.run_cli("alerts", "a", "--title", "T", "--tier", "urgent")
        with self.assertRaises(inbox.NotifyError):
            inbox.write_entry("alerts", "a", title="T", tier="urgent")

    def test_the_same_key_updates_in_place(self):
        self.run_cli("alerts", "k", "--title", "one")
        self.run_cli("alerts", "k", "--title", "two")
        doc = json.loads((self.inbox / "alerts" / "k.json").read_text())
        self.assertEqual(doc["title"], "two")

    def test_resolve_deletes_and_is_idempotent(self):
        self.run_cli("alerts", "k", "--title", "T")
        code, res = self.run_cli("alerts", "k", "--resolve")
        self.assertEqual((code, res["removed"]), (0, True))
        self.assertFalse((self.inbox / "alerts" / "k.json").exists())
        code, res = self.run_cli("alerts", "k", "--resolve")
        self.assertEqual((code, res["ok"], res["removed"]), (0, True, False))

    def test_ttl_becomes_an_absolute_expiry(self):
        before = int(time.time())
        self.run_cli("alerts", "k", "--title", "T", "--ttl", "600")
        exp = json.loads((self.inbox / "alerts" / "k.json").read_text())["expires"]
        self.assertTrue(before + 600 <= exp <= int(time.time()) + 600)

    def test_names_that_could_escape_or_hide_are_refused_with_exit_2(self):
        for source, key in [("alerts", "../x"), ("alerts", "a/b"), ("alerts", "Upper"),
                            ("../alerts", "k"), ("a/b", "k"), ("alerts", ".hidden"),
                            ("alerts", "a.b"), ("Alerts", "k"), ("alerts", "x" * 42)]:
            with self.subTest(source=source, key=key):
                code, res = self.run_cli(source, key, "--title", "T")
                self.assertEqual((code, res["ok"]), (2, False))
        self.assertFalse(self.inbox.exists())

    def test_bad_input_is_refused_not_written(self):
        for argv in (["--title", "  "], [], ["--title", "T", "--link", "javascript:x"],
                     ["--title", "T", "--ttl", "0"],
                     ["--title", "T", "--body", "\U0001F600" * 2000, "--link", "https://e.com/" + "a" * 400]):
            with self.subTest(argv=argv):
                code, res = self.run_cli("alerts", "k", *argv)
                self.assertEqual((code, res["ok"]), (2, False))
        self.assertFalse((self.inbox / "alerts" / "k.json").exists())

    def test_notify_needs_no_credentials_and_loads_no_provider_or_channel(self):
        code = ("import sys; from curated_digest.cli import main; "
                "r = main(['notify', 'alerts', 'k', '--title', 'T']); "
                "bad = [m for m in sys.modules if m.startswith("
                "('curated_digest.providers', 'curated_digest.channels'))]; "
                "print(bad); sys.exit(r)")
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("TELEGRAM", "GEMINI", "ANTHROPIC"))}
        env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
        p = subprocess.run([sys.executable, "-c", code], env=env,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("[]", p.stdout.splitlines()[-1])


class Reading(Base):
    def test_an_open_entry_becomes_an_item(self):
        self.put("alerts", "disk", {"title": "Disk is full", "body": "92%",
                                    "link": "https://example.com/x"})
        (it,) = self.read()
        self.assertEqual((it.title, it.body, it.url, it.source_id),
                         ("Disk is full", "92%", "https://example.com/x", "t/alerts"))

    def test_tier_defaults_to_act_and_only_exact_fyi_lowers_it(self):
        self.put("alerts", "plain", {"title": "Plain"})
        self.put("alerts", "low", {"title": "Low", "tier": "fyi"})
        self.put("alerts", "odd", {"title": "Odd", "tier": "Fyi"})
        self.put("alerts", "num", {"title": "Num", "tier": 1})
        self.assertEqual({i.title: i.tier for i in self.read()},
                         {"Plain": "act", "Low": "fyi", "Odd": "act", "Num": "act"})

    def test_an_unreadable_entry_is_act_whatever_it_claimed(self):
        self.put("alerts", "bad", '{"tier": "fyi", "title": ')
        (it,) = self.read()
        self.assertEqual(it.tier, "act")

    def test_dotfiles_tmp_and_non_json_are_ignored(self):
        d = self.inbox / "alerts"
        self.put("alerts", "real", {"title": "Real"})
        for n in (".hidden.json", ".real.json.123.tmp", "real.json.tmp", "notes.txt"):
            (d / n).write_text(json.dumps({"title": "Nope"}))
        self.assertEqual([i.title for i in self.read()], ["Real"])

    def test_resolved_state_is_absent(self):
        self.put("alerts", "k", {"title": "T", "state": "resolved"})
        self.assertEqual(self.read(), [])

    def test_a_past_expiry_is_absent_and_a_future_one_is_not(self):
        now = int(time.time())
        self.put("alerts", "old", {"title": "Old", "expires": now - 5})
        self.put("alerts", "new", {"title": "New", "expires": now + 500})
        self.assertEqual([i.title for i in self.read()], ["New"])

    def test_non_http_links_are_dropped_and_the_item_survives(self):
        for i, link in enumerate(("javascript:alert(1)", "file:///etc/passwd",
                                  "ftp://example.com/x", "https://exa mple.com", 5)):
            self.put("alerts", f"k{i}", {"title": f"T{i}", "link": link})
        items = self.read()
        self.assertEqual(len(items), 5)
        self.assertEqual({i.url for i in items}, {""})

    def test_unknown_fields_and_an_urgency_field_change_nothing(self):
        self.put("alerts", "k", {"title": "T", "urgency": "urgent", "extra": 1})
        (it,) = self.read()
        self.assertFalse(hasattr(it, "urgency"))

    def test_text_is_sanitised_and_capped(self):
        self.put("alerts", "k", {
            "title": "Line one\nline‮two​\x07 " + "x" * 400,
            "body": "a\x00b‮\r\nc\n\n\n\nd" + "y" * 5000})
        (it,) = self.read()
        self.assertNotIn("\n", it.title)
        self.assertLessEqual(len(it.title), inbox.TITLE_CHARS)
        for bad in ("‮", "​", "\x07", "\x00", "\r"):
            self.assertNotIn(bad, it.title + it.body)
        self.assertLessEqual(len(it.body), inbox.BODY_CHARS)
        self.assertIn("ab\nc\n\nd", it.body)

    def test_a_symlink_is_not_followed(self):
        outside = self.root / "outside.json"
        outside.write_text(json.dumps({"title": "Secret"}))
        (self.inbox / "alerts").mkdir(parents=True)
        (self.inbox / "alerts" / "k.json").symlink_to(outside)
        self.assertEqual(self.read(), [])

    def test_identity_is_source_key_and_title(self):
        self.put("alerts", "k", {"title": "T", "body": "one"})
        (a,) = self.read()
        self.put("alerts", "k", {"title": "T", "body": "two"})
        (b,) = self.read()
        self.put("alerts", "k", {"title": "T changed"})
        (c,) = self.read()
        self.put("alerts", "k2", {"title": "T changed"})
        d = [i for i in self.read() if i.title == "T changed"]
        self.assertEqual(a.id, b.id)
        self.assertNotEqual(a.id, c.id)
        self.assertEqual(len({i.id for i in d}), 2)


class BrokenAndQuiet(Base):
    def test_a_missing_directory_is_quiet_not_broken(self):
        self.assertEqual(self.read("never-written"), [])

    def test_an_old_unreadable_file_is_a_visible_item_and_the_rest_still_load(self):
        self.put("alerts", "good", {"title": "Fine"})
        self.put("alerts", "bad", "{not json", age=60)
        self.put("alerts", "list", "[1,2]", age=60)
        self.put("alerts", "huge", json.dumps({"title": "x" * 9000}), age=60)
        self.put("alerts", "notitle", {"body": "b"}, age=60)
        titles = sorted(i.title for i in self.read())
        self.assertEqual(titles, ["Fine"] + sorted(
            f"inbox: unreadable entry {k}" for k in ("bad", "huge", "list", "notitle")))

    def test_a_fresh_partial_file_is_skipped_silently(self):
        self.put("alerts", "good", {"title": "Fine"})
        self.put("alerts", "partial", '{"title": "Hal', age=1)
        self.put("alerts", "partial-big", "x" * 9000, age=1)
        self.assertEqual([i.title for i in self.read()], ["Fine"])

    def test_flooding_raises_a_source_error(self):
        for i in range(inbox.MAX_ENTRIES + 1):
            self.put("alerts", f"k{i}", {"title": f"T{i}"})
        with self.assertRaises(SourceError) as cm:
            inbox.fetch("alerts")
        self.assertEqual(cm.exception.reason, f"inbox flooding: {inbox.MAX_ENTRIES + 1} entries")

    def test_exactly_the_limit_is_fine(self):
        for i in range(inbox.MAX_ENTRIES):
            self.put("alerts", f"k{i}", {"title": f"T{i}"})
        self.assertEqual(len(self.read()), inbox.MAX_ENTRIES)

    def test_fetch_refuses_a_name_that_is_a_path(self):
        for bad in ("../x", "a/b", "A", "", ".x"):
            with self.assertRaises(SourceError):
                inbox.fetch(bad)

    def test_flooding_is_recorded_as_a_failed_source(self):
        """R36 end to end: the dispatcher records it, so broken-source
        reporting (and health) sees it."""
        for i in range(inbox.MAX_ENTRIES + 1):
            self.put("alerts", f"k{i}", {"title": f"T{i}"})
        c = _conn()
        out = {"new": 0}
        src = Source("t", "inbox", "", "", "alerts")
        self.assertEqual(dispatch._fetch_source(c, src, out), "failed")
        self.assertEqual(store.source_state(c, "t")["consecutive_failures"], 1)


def _conn():
    c = sqlite3.connect(":memory:", isolation_level=None)
    c.row_factory = sqlite3.Row
    store.ensure_schema(c)
    return c


class TaskLoading(Base):
    def load(self, name):
        d = self.root / "tasks"
        d.mkdir(exist_ok=True)
        p = d / "t.yaml"
        p.write_text(TASK.format(id="t", name=name))
        return load_task(p)

    def test_a_valid_inbox_source_locates_by_name(self):
        t = self.load("alerts")
        (s,) = t.sources
        self.assertEqual((s.type, s.locator), ("inbox", "alerts"))

    def test_bad_names_are_refused_at_load(self):
        for name in ("'../x'", "'a/b'", "Upper", "'.hidden'", "'a.b'", "''"):
            with self.subTest(name=name), self.assertRaises(TaskError):
                self.load(name)

    def test_an_inbox_source_without_an_id_or_with_a_url_is_refused(self):
        d = self.root / "tasks"
        d.mkdir(exist_ok=True)
        for src in ("{type: inbox}", "{type: inbox, id: a, url: 'https://example.com/'}",
                    "{type: inbox, id: a, run: 'true'}"):
            (d / "t.yaml").write_text(TASK.format(id="t", name="a").replace(
                "{type: inbox, id: a}", src))
            with self.subTest(src=src), self.assertRaises(TaskError):
                load_task(d / "t.yaml")

    def test_the_registry_knows_inbox_and_it_is_a_current_state_source(self):
        self.assertIs(SOURCE_TYPES["inbox"], inbox)
        self.assertTrue(inbox.FINDINGS_ARE_CURRENT)


class EndToEnd(Base):
    def setUp(self):
        super().setUp()
        (self.root / "tasks").mkdir()
        (self.root / "tasks" / "alerts.yaml").write_text(TASK.format(id="alerts", name="alerts"))
        self.task = load_task(self.root / "tasks" / "alerts.yaml")
        self.c = _conn()
        # Past R15's first-run watermark so every finding is new.
        self.c.execute("INSERT INTO task_state(task_id, initialized_at) VALUES ('alerts', 0)")
        self.sent = []

    def run_once(self):
        def fake_send(art):
            self.sent.append(art)
            return True
        with unittest.mock.patch.object(channel, "send", side_effect=fake_send):
            return dispatch.run_task(self.c, self.task)

    def test_reported_once_silent_after_and_again_on_recurrence(self):
        p = self.put("alerts", "disk", {"title": "Disk is full", "body": "92%"})
        r1 = self.run_once()
        self.assertEqual((r1["outcome"], r1["reported"]), ("ok", 1))
        self.assertIn("Disk is full", self.sent[0].body)

        r2 = self.run_once()
        self.assertEqual((r2["outcome"], r2["reported"]), ("ok", 0))
        self.assertEqual(len(self.sent), 1)

        p.unlink()                           # resolved: the producer deletes it
        self.run_once()
        self.assertEqual(len(self.sent), 1)

        self.put("alerts", "disk", {"title": "Disk is full"})   # it comes back
        r4 = self.run_once()
        self.assertEqual((r4["outcome"], r4["reported"]), ("ok", 1))
        self.assertEqual(len(self.sent), 2)

    def test_a_changed_title_alerts_again(self):
        self.put("alerts", "disk", {"title": "Disk is 90% full"})
        self.run_once()
        self.put("alerts", "disk", {"title": "Disk is 95% full"})
        self.assertEqual(self.run_once()["reported"], 1)

    def test_resolved_state_also_re_arms_the_alert(self):
        self.put("alerts", "disk", {"title": "Disk is full"})
        self.run_once()
        self.put("alerts", "disk", {"title": "Disk is full", "state": "resolved"})
        self.run_once()
        self.put("alerts", "disk", {"title": "Disk is full"})
        self.assertEqual(self.run_once()["reported"], 1)

    def test_a_missing_directory_runs_clean_and_silent(self):
        r = self.run_once()
        self.assertEqual((r["outcome"], r["sources"]), ("ok", {"alerts": "ok"}))
        self.assertEqual(self.sent, [])


class Orphans(Base):
    class S:
        def __init__(self, id, type, locator):
            self.id, self.type, self.locator = id, type, locator

    class T:
        def __init__(self, sources):
            self.id, self.schedule, self.sources = "t", "every 1h", tuple(sources)

    def report(self, tasks):
        with ledger.connect() as c:
            return health.check(c, tasks)

    def test_a_directory_with_entries_and_no_reader_is_a_condition(self):
        self.put("stray", "k", {"title": "T"})
        rep = self.report([self.T([self.S("t", "inbox", "alerts")])])
        self.assertEqual(rep["inbox_orphans"], ["stray"])
        self.assertIn(("inbox-orphan:stray", "stray: inbox entries but no task reads them"),
                      health.conditions(rep))
        self.assertFalse(health.is_healthy(rep))

    def test_read_empty_and_dot_only_directories_are_not_orphans(self):
        self.put("read", "k", {"title": "T"})
        (self.inbox / "empty").mkdir()
        (self.inbox / "tmp-only").mkdir()
        (self.inbox / "tmp-only" / ".k.json.1.tmp").write_text("{}")
        rep = self.report([self.T([self.S("t", "inbox", "read")])])
        self.assertEqual(rep["inbox_orphans"], [])
        self.assertTrue(health.is_healthy(rep))

    def test_no_inbox_dir_at_all_is_fine(self):
        self.assertEqual(self.report([])["inbox_orphans"], [])

    def test_a_non_inbox_source_with_the_same_name_does_not_count_as_a_reader(self):
        self.put("alerts", "k", {"title": "T"})
        rep = self.report([self.T([self.S("t", "shell", "alerts")])])
        self.assertEqual(rep["inbox_orphans"], ["alerts"])


if __name__ == "__main__":
    unittest.main()

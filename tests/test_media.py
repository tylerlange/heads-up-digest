"""R88: a shell-items item may carry a picture or a short silent clip.

What these pin: the path is trusted only from a task that opted in with
`media:` and runs no model, and only inside that directory (symlinks and `..`
included), with the right magic bytes and size; anything else is text and one
log line; pictures leave the combined message and go out right after it, with
the item's buttons; and R14 holds per message: an item advances only once its
own message is confirmed, a failed upload falls back to text once, and a run
never re-sends what was already confirmed.
"""
import io
import json
import os
import sqlite3
import sys
import unittest
import unittest.mock
import urllib.error
from contextlib import redirect_stderr
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest import actions, callbacks, dispatch, media, store  # noqa: E402
from curated_digest import task as taskmod  # noqa: E402
from curated_digest.channels import telegram as channel  # noqa: E402
from curated_digest.renderers import telegram as renderer  # noqa: E402
from curated_digest.sources import shell_items  # noqa: E402
from curated_digest.task import TaskError, load_all, load_task  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 64
PNG = media.PNG_MAGIC + b"\0" * 64
MP4 = b"\0\0\0\x18ftypisom" + b"\0" * 64

MEMBER = """\
id: {id}
source: {{type: shell-items, run: 'cat {out}; exit 1'}}
criteria: unused
schedule: {schedule}
model: {model}
renderer: telegram
channel: telegram
urgency: digest
heading: "{id} · {{date}}"
{extra}actions:
  - {{id: go, label: Confirm}}
  - {{id: stop, label: Dismiss}}
"""
BUNDLE = """\
id: morning
kind: bundle
members: [{members}]
schedule: daily at 06:30
renderer: telegram
channel: telegram
urgency: digest
heading: "Morning · {{date}}"
"""


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        (self.root / "tasks").mkdir()
        self.pics = self.root / "pics"
        self.pics.mkdir()
        env = unittest.mock.patch.dict(os.environ, {
            "CURATED_DIGEST_HOME": str(self.root),
            "CURATED_DIGEST_TASKS_DIR": str(self.root / "tasks"),
            "CURATED_DIGEST_STATE_DIR": str(self.root / "state"),
            "MEDIA_ROOT": str(self.pics)})
        env.start()
        self.addCleanup(env.stop)
        self.c = sqlite3.connect(":memory:", isolation_level=None)
        self.c.row_factory = sqlite3.Row
        store.ensure_schema(self.c)
        self.texts, self.medias = [], []
        self.media_result = True       # True, False, or an exception to raise
        self.text_result = True

    def pic(self, name="a.jpg", data=JPEG):
        p = self.pics / name
        p.write_bytes(data)
        return str(p)

    def write_items(self, name, *lines):
        (self.root / name).write_text("".join(json.dumps(x) + "\n" for x in lines))

    def member(self, tid, *lines, model="verbatim:title", schedule="bundled",
               media_dir="$MEDIA_ROOT"):
        self.write_items(f"{tid}.jsonl", *lines)
        extra = f"media: {media_dir}\n" if media_dir else ""
        (self.root / "tasks" / f"{tid}.yaml").write_text(MEMBER.format(
            id=tid, out=f"{tid}.jsonl", schedule=schedule, model=model, extra=extra))
        self.c.execute("INSERT OR IGNORE INTO task_state(task_id, initialized_at) "
                       "VALUES (?, 0)", (tid,))

    def bundle(self, *members):
        (self.root / "tasks" / "morning.yaml").write_text(
            BUNDLE.format(members=", ".join(members)))

    def fake_send(self, art, *a, **kw):
        self.texts.append(art)
        if isinstance(self.text_result, Exception):
            raise self.text_result
        if callable(self.text_result):
            return self.text_result(art)
        return self.text_result

    def fake_send_media(self, msg, *a, **kw):
        self.medias.append(msg)
        r = self.media_result
        if callable(r):
            r = r(msg)
        if isinstance(r, Exception):
            raise r
        return r

    def patched(self):
        a = unittest.mock.patch.object(channel, "send", side_effect=self.fake_send)
        b = unittest.mock.patch.object(channel, "send_media",
                                       side_effect=self.fake_send_media)
        a.start()
        b.start()
        self.addCleanup(a.stop)
        self.addCleanup(b.stop)

    def run_bundle(self, dry_run=False):
        self.patched()
        tasks, errors = load_all(self.root / "tasks")
        self.assertEqual(errors, [])
        b = next(t for t in tasks if t.id == "morning")
        members, problems = taskmod.bundle_members(b, tasks)
        with redirect_stderr(io.StringIO()) as err:
            res = dispatch.run_bundle(self.c, b, members, problems=problems,
                                      dry_run=dry_run)
        self.stderr = err.getvalue()
        return res

    def run_single(self, tid, dry_run=False):
        self.patched()
        t = load_task(self.root / "tasks" / f"{tid}.yaml")
        with redirect_stderr(io.StringIO()) as err:
            res = dispatch.run_task(self.c, t, dry_run=dry_run)
        self.stderr = err.getvalue()
        return res

    def reported(self, tid):
        return {r["item_id"] for r in self.c.execute(
            "SELECT item_id FROM reported WHERE task_id=? AND reason='delivered'", (tid,))}


class Loading(Fixture):
    def load(self, path, root=None):
        return media.load(path, str(root or self.pics))

    def test_the_three_types_load_with_their_send_kind(self):
        self.assertEqual(self.load(self.pic("a.jpg", JPEG)).kind, "photo")
        self.assertEqual(self.load(self.pic("b.JPEG", JPEG)).kind, "photo")
        self.assertEqual(self.load(self.pic("c.png", PNG)).kind, "photo")
        clip = self.load(self.pic("d.mp4", MP4))
        self.assertEqual((clip.kind, clip.name, clip.content_type),
                         ("animation", "d.mp4", "video/mp4"))

    def test_a_symlink_out_of_the_directory_is_refused(self):
        outside = self.root / "secret.jpg"
        outside.write_bytes(JPEG)
        link = self.pics / "link.jpg"
        link.symlink_to(outside)
        with self.assertRaisesRegex(media.MediaRejected, "outside"):
            self.load(str(link))

    def test_a_symlink_inside_the_directory_is_fine(self):
        real = self.pic("real.jpg")
        link = self.pics / "link.jpg"
        link.symlink_to(real)
        self.assertEqual(self.load(str(link)).name, "real.jpg")

    def test_dotdot_out_of_the_directory_is_refused(self):
        (self.root / "other.jpg").write_bytes(JPEG)
        with self.assertRaisesRegex(media.MediaRejected, "outside"):
            self.load(f"{self.pics}/../other.jpg")

    def test_a_directory_symlinked_out_is_refused(self):
        (self.root / "elsewhere").mkdir()
        (self.root / "elsewhere" / "x.jpg").write_bytes(JPEG)
        (self.pics / "d").symlink_to(self.root / "elsewhere")
        with self.assertRaisesRegex(media.MediaRejected, "outside"):
            self.load(str(self.pics / "d" / "x.jpg"))

    def test_a_relative_path_a_missing_file_and_a_directory_are_refused(self):
        for bad in ("a.jpg", str(self.pics / "nope.jpg"), "", "x\0.jpg"):
            with self.assertRaises(media.MediaRejected, msg=bad):
                self.load(bad)
        (self.pics / "dir.jpg").mkdir()
        with self.assertRaisesRegex(media.MediaRejected, "regular"):
            self.load(str(self.pics / "dir.jpg"))

    def test_a_fifo_is_refused_without_blocking(self):
        os.mkfifo(self.pics / "pipe.jpg")
        with self.assertRaisesRegex(media.MediaRejected, "regular"):
            self.load(str(self.pics / "pipe.jpg"))

    def test_wrong_magic_and_wrong_extension_are_refused(self):
        with self.assertRaisesRegex(media.MediaRejected, "does not match"):
            self.load(self.pic("a.jpg", PNG))
        with self.assertRaisesRegex(media.MediaRejected, "does not match"):
            self.load(self.pic("b.png", b"<html>not a picture</html>"))
        with self.assertRaisesRegex(media.MediaRejected, "does not match"):
            self.load(self.pic("c.mp4", JPEG))
        with self.assertRaisesRegex(media.MediaRejected, "extension"):
            self.load(self.pic("d.gif", b"GIF89a" + b"\0" * 32))

    def test_a_file_swapped_for_one_outside_after_resolving_is_refused(self):
        outside = self.root / "o.jpg"
        outside.write_bytes(JPEG)
        real_open = os.open

        def swapped(path, flags, *a, **kw):
            return real_open(outside, flags, *a, **kw)
        p = self.pic("a.jpg")
        with unittest.mock.patch.object(media.os, "open", swapped):
            if not os.path.exists("/proc/self/fd"):
                self.skipTest("no /proc")
            with self.assertRaisesRegex(media.MediaRejected, "opened file is outside"):
                self.load(p)

    def test_size_limits_are_per_kind(self):
        big = JPEG + b"\0" * media.PHOTO_MAX
        with self.assertRaisesRegex(media.MediaRejected, "larger than 5 MB"):
            self.load(self.pic("big.jpg", big))
        self.assertEqual(self.load(self.pic("max.jpg", JPEG.ljust(media.PHOTO_MAX, b"\0"))).kind,
                         "photo")
        # A clip may exceed the photo limit but not its own.
        self.assertEqual(self.load(self.pic("ok.mp4", MP4.ljust(media.PHOTO_MAX + 1, b"\0"))).kind,
                         "animation")
        with self.assertRaisesRegex(media.MediaRejected, "larger than 10 MB"):
            self.load(self.pic("big.mp4", MP4.ljust(media.CLIP_MAX + 1, b"\0")))


class Schema(Fixture):
    def test_media_is_expanded_like_other_paths(self):
        self.member("a", media_dir="$MEDIA_ROOT")
        self.assertEqual(load_task(self.root / "tasks" / "a.yaml").media, str(self.pics))
        self.member("b", media_dir="~/pics")
        self.assertEqual(load_task(self.root / "tasks" / "b.yaml").media,
                         os.path.expanduser("~/pics"))

    def test_unset_variable_or_relative_directory_is_refused(self):
        for bad in ("$NOPE_NOT_SET/x", "pics"):
            self.member("a", media_dir=bad)
            with self.assertRaisesRegex(TaskError, "absolute directory"):
                load_task(self.root / "tasks" / "a.yaml")

    def test_a_task_that_runs_a_model_cannot_opt_in(self):
        self.member("a", model="fake:judge")
        with self.assertRaisesRegex(TaskError, "never carries a picture"):
            load_task(self.root / "tasks" / "a.yaml")

    def test_an_open_web_source_cannot_opt_in(self):
        self.member("a")
        p = self.root / "tasks" / "a.yaml"
        p.write_text(p.read_text().replace(
            "{type: shell-items, run: 'cat a.jsonl; exit 1'}",
            "{type: rss, url: 'https://example.com/feed.xml'}"))
        with self.assertRaisesRegex(TaskError, "all shell-items"):
            load_task(p)

    def test_a_bundle_does_not_take_media(self):
        self.bundle("a")
        p = self.root / "tasks" / "morning.yaml"
        p.write_text(p.read_text() + "media: /tmp\n")
        with self.assertRaisesRegex(TaskError, "not allowed on a bundle"):
            load_task(p)

    def test_no_media_key_means_no_pictures(self):
        self.member("a", media_dir="")
        self.assertEqual(load_task(self.root / "tasks" / "a.yaml").media, "")


class Source(unittest.TestCase):
    def parse(self, line):
        return shell_items.parse(json.dumps({"rc": 1, "out": json.dumps(line)}), "s")

    def test_media_is_carried_and_defaults_empty(self):
        (it,) = self.parse({"id": "a", "title": "t", "media": " /x/a.jpg "})
        self.assertEqual(it.media, "/x/a.jpg")
        (it,) = self.parse({"id": "a", "title": "t"})
        self.assertEqual(it.media, "")

    def test_a_non_string_media_is_a_broken_check(self):
        from curated_digest.sources.base import SourceError
        with self.assertRaises(SourceError):
            self.parse({"id": "a", "title": "t", "media": 5})

    def test_the_path_is_stored_and_survives_the_store(self):
        c = sqlite3.connect(":memory:")
        c.row_factory = sqlite3.Row
        store.ensure_schema(c)
        items = self.parse({"id": "a", "title": "t", "media": "/x/a.jpg"})
        store.ingest(c, items)
        self.assertEqual(c.execute("SELECT media FROM items").fetchone()[0], "/x/a.jpg")


class Rendering(unittest.TestCase):
    def test_caption_is_bold_title_then_escaped_body(self):
        it = SimpleNamespace(title="A <b> & C", body="line <i>1</i>", url="")
        self.assertEqual(renderer.caption(it),
                         "<b>A &lt;b&gt; &amp; C</b>\nline &lt;i&gt;1&lt;/i&gt;")

    def test_a_body_that_repeats_the_title_is_not_doubled(self):
        it = SimpleNamespace(title="Same", body="Same", url="https://example.com/x")
        self.assertEqual(renderer.caption(it),
                         '<b><a href="https://example.com/x">Same</a></b>')


class Single(Fixture):
    def test_a_picture_item_is_its_own_message_with_its_buttons(self):
        path = self.pic()
        self.member("pics", {"id": "p1", "title": "Weekly <chart>", "body": "Up 3 %",
                             "media": path}, schedule="every 1h")
        res = self.run_single("pics")
        self.assertEqual(self.texts, [])                 # nothing else: no text message
        (m,) = self.medias
        self.assertEqual((m.kind, m.name, m.item_id), ("photo", "a.jpg", "p1"))
        self.assertEqual(m.caption, "<b>Weekly &lt;chart&gt;</b>\nUp 3 %")
        self.assertEqual([lab for row in m.buttons for lab, _ in row], ["Confirm", "Dismiss"])
        self.assertTrue(res["delivered"])
        self.assertEqual(self.reported("pics"), {"p1"})
        # The tap on it resolves through the same token table as any other.
        for _, data in m.buttons[0]:
            code, aid, tok = data.split("|")
            row = actions.lookup_token(self.c, tok, code)
            self.assertEqual((row["task_id"], row["item_id"]), ("pics", "p1"))

    def test_without_the_task_opting_in_the_item_is_text(self):
        self.member("pics", {"id": "p1", "title": "T", "media": self.pic()},
                    schedule="every 1h", media_dir="")
        self.run_single("pics")
        self.assertEqual(self.medias, [])
        self.assertEqual(len(self.texts), 1)
        self.assertIn("T", self.texts[0].body)

    def test_a_rejected_file_is_text_with_one_log_line(self):
        self.member("pics", {"id": "p1", "title": "T", "media": str(self.root / "x.jpg")},
                    schedule="every 1h")
        (self.root / "x.jpg").write_bytes(JPEG)           # outside the directory
        res = self.run_single("pics")
        self.assertEqual(self.medias, [])
        self.assertEqual(len(self.texts), 1)
        self.assertEqual(self.stderr.count("media ignored for p1"), 1)
        self.assertEqual(len(res["media_ignored"]), 1)
        self.assertEqual(self.reported("pics"), {"p1"})

    def test_a_long_caption_stays_in_the_text(self):
        self.member("pics", {"id": "p1", "title": "T", "body": "x" * 1100,
                             "media": self.pic()}, schedule="every 1h")
        self.run_single("pics")
        self.assertEqual(self.medias, [])
        self.assertEqual(len(self.texts), 1)

    def test_a_task_that_runs_a_model_ignores_media_even_if_forced(self):
        """The loader refuses the file; this is the second wall, at run time."""
        self.member("pics", {"id": "p1", "title": "T", "media": self.pic()},
                    schedule="every 1h")
        t = load_task(self.root / "tasks" / "pics.yaml")
        import dataclasses
        t = dataclasses.replace(t, model="fake:judge")
        self.assertIsNone(dispatch._media_resolver(t, {}, {}))

    def test_dry_run_prints_the_caption_and_the_picture_name_and_uploads_nothing(self):
        self.member("pics", {"id": "p1", "title": "Chart", "body": "b", "media": self.pic()},
                    schedule="every 1h")
        res = self.run_single("pics", dry_run=True)
        self.assertEqual((self.texts, self.medias), ([], []))
        self.assertIn("[picture: a.jpg]\n<b>Chart</b>\nb\n[Confirm]  [Dismiss]", res["artifact"])
        self.assertEqual(self.reported("pics"), set())    # R46

    def test_failed_upload_falls_back_to_text_once_with_the_same_buttons(self):
        self.member("pics", {"id": "p1", "title": "Chart", "media": self.pic()},
                    schedule="every 1h")
        self.media_result = channel.DeliveryError("telegram 400: bad photo")
        res = self.run_single("pics")
        (m,), (t,) = self.medias, self.texts
        self.assertEqual((t.body, t.kind, t.buttons), (m.caption, "html", m.buttons))
        self.assertTrue(res["delivered"])
        self.assertEqual(self.reported("pics"), {"p1"})

    def test_exhausted_retries_also_fall_back(self):
        self.member("pics", {"id": "p1", "title": "Chart", "media": self.pic()},
                    schedule="every 1h")
        self.media_result = False
        self.run_single("pics")
        self.assertEqual(len(self.texts), 1)
        self.assertEqual(self.reported("pics"), {"p1"})

    def test_when_the_fallback_fails_too_the_item_is_retried_next_run(self):
        self.member("pics", {"id": "p1", "title": "Chart", "media": self.pic()},
                    schedule="every 1h")
        self.media_result = channel.DeliveryError("telegram 400")
        self.text_result = channel.DeliveryError("telegram 500")
        res = self.run_single("pics")
        self.assertEqual(res["outcome"], "delivery_failed")
        self.assertFalse(res["delivered"])
        self.assertEqual(self.reported("pics"), set())
        # Next run, Telegram is back: the item goes out, once.
        self.media_result, self.text_result = True, True
        self.medias.clear()
        self.run_single("pics")
        self.assertEqual(len(self.medias), 1)
        self.assertEqual(self.reported("pics"), {"p1"})
        self.medias.clear()
        self.run_single("pics")
        self.assertEqual(self.medias, [])


class Bundled(Fixture):
    def two_members(self, *, with_text=True):
        self.member("coach", {"id": "gap", "title": "Away May 3?", "body": "Lots of walking",
                              "media": self.pic("g.png", PNG)})
        if with_text:
            self.member("news", {"id": "n1", "title": "Plain finding"})
        self.bundle("coach", *(["news"] if with_text else []))

    def test_pictures_leave_the_text_and_follow_it(self):
        self.two_members()
        order = []
        self.text_result = lambda art: order.append("text") or True
        self.media_result = lambda msg: order.append("media") or True
        res = self.run_bundle()
        (t,) = self.texts
        self.assertIn("Plain finding", t.body)
        self.assertNotIn("Away May 3?", t.body)
        self.assertEqual(order, ["text", "media"])
        self.assertEqual(t.sections, (("news", ("n1",)),))
        # The verdict still counts the picture item: it needs the reader too.
        self.assertIn("2 need you", t.body)
        self.assertEqual(self.reported("news"), {"n1"})
        self.assertEqual(self.reported("coach"), {"gap"})
        self.assertEqual(res["reported"], 2)
        self.assertEqual(res["members"]["coach"]["reported"], 1)
        # A lone item's buttons are plain, not numbered.
        self.assertEqual([lab for row in self.medias[0].buttons for lab, _ in row],
                         ["Confirm", "Dismiss"])
        self.assertEqual(self.medias[0].key, "coach")

    def test_a_media_only_bundle_sends_no_empty_text(self):
        self.two_members(with_text=False)
        res = self.run_bundle()
        self.assertEqual(self.texts, [])
        self.assertEqual(len(self.medias), 1)
        self.assertTrue(res["delivered"])
        self.assertEqual(self.reported("coach"), {"gap"})

    def test_the_text_failing_advances_nobody_and_sends_no_picture(self):
        self.two_members()
        self.text_result = False
        res = self.run_bundle()
        self.assertEqual(self.medias, [])
        self.assertEqual((self.reported("news"), self.reported("coach")), (set(), set()))
        self.assertEqual(res["outcome"], "delivery_failed")

    def test_a_failed_picture_leaves_only_itself_undelivered(self):
        """The text and the first picture sent (newest first: g2) are confirmed
        and stay confirmed; g1 fails twice and is all the next run sends."""
        self.member("coach",
                    {"id": "g1", "title": "One", "media": self.pic("1.jpg")},
                    {"id": "g2", "title": "Two", "media": self.pic("2.jpg")})
        self.member("news", {"id": "n1", "title": "Plain"})
        self.bundle("coach", "news")
        self.media_result = lambda m: (True if m.item_id == "g2"
                                       else channel.DeliveryError("telegram 400"))

        def text(art):                      # the text fallback of g1 fails too
            return not art.body.startswith("<b>One")
        self.text_result = text
        res = self.run_bundle()
        self.assertEqual(res["outcome"], "delivery_failed")
        self.assertEqual(self.reported("news"), {"n1"})
        self.assertEqual(self.reported("coach"), {"g2"})
        self.assertEqual(res["members"]["coach"]["reported"], 1)
        # Retry: only g1 is left, and nothing already confirmed is re-sent.
        self.texts.clear()
        self.medias.clear()
        self.media_result = self.text_result = True
        res = self.run_bundle()
        self.assertEqual([m.item_id for m in self.medias], ["g1"])
        self.assertEqual(self.texts, [])
        self.assertEqual(self.reported("coach"), {"g1", "g2"})
        self.assertEqual(res["outcome"], "ok")

    def test_at_most_ten_pictures_per_run_and_the_rest_wait(self):
        # A section shows at most 4 act items, so spread 12 over three members.
        for m in "abc":
            self.member(m, *[{"id": f"{m}{i}", "title": f"T{i}",
                              "media": self.pic(f"{m}{i}.jpg")} for i in range(4)])
        self.bundle("a", "b", "c")
        res = self.run_bundle()
        self.assertEqual(len(self.medias), 10)
        self.assertEqual(res["media_deferred"], 2)
        self.assertEqual(sum(len(self.reported(m)) for m in "abc"), 10)
        self.assertEqual(res["outcome"], "ok")
        self.medias.clear()
        self.run_bundle()
        self.assertEqual(len(self.medias), 2)
        self.assertEqual(sum(len(self.reported(m)) for m in "abc"), 12)

    def test_a_long_caption_item_stays_in_the_bundle_text(self):
        self.member("coach", {"id": "gap", "title": "Long", "body": "y" * 1100,
                              "media": self.pic()})
        self.bundle("coach")
        self.run_bundle()
        self.assertEqual(self.medias, [])
        (t,) = self.texts
        self.assertIn("Long", t.body)

    def test_a_bad_file_in_a_bundle_is_text_and_logged(self):
        self.member("coach", {"id": "gap", "title": "Odd", "media": self.pic("a.jpg", PNG)})
        self.bundle("coach")
        res = self.run_bundle()
        self.assertEqual(self.medias, [])
        self.assertIn("Odd", self.texts[0].body)
        self.assertEqual(self.stderr.count("media ignored"), 1)
        self.assertEqual(len(res["members"]["coach"]["media_ignored"]), 1)

    def test_dry_run_shows_the_picture_and_writes_nothing(self):
        self.two_members()
        res = self.run_bundle(dry_run=True)
        self.assertEqual((self.texts, self.medias), ([], []))
        self.assertIn("Plain finding", res["artifact"])
        self.assertIn("[picture: g.png]\n<b>Away May 3?</b>\nLots of walking", res["artifact"])
        self.assertEqual((self.reported("news"), self.reported("coach")), (set(), set()))


class Upload(unittest.TestCase):
    def msg(self):
        return renderer.MediaMessage("", "p1", "photo", 'we"ird name.jpg', JPEG,
                                     "image/jpeg", "<b>Cap</b>",
                                     ((("Confirm", "aaaaaa|go|bbbbbbbb"),),))

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = Path(self.tmp.name) / "t.env"
        env.write_text("TELEGRAM_BOT_TOKEN=123:SECRETTOKEN\nTELEGRAM_CHAT_ID=42\n")
        for p in (unittest.mock.patch.object(channel, "ENV_FILE", env),
                  unittest.mock.patch.dict(os.environ, {}, clear=False)):
            p.start()
            self.addCleanup(p.stop)
        for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
            os.environ.pop(k, None)
        self.reqs = []

    def urlopen(self, *responses):
        it = iter(responses)

        def fake(req, timeout=None):
            self.reqs.append(req)
            r = next(it)
            if isinstance(r, Exception):
                raise r
            return io.BytesIO(json.dumps(r).encode())
        return unittest.mock.patch.object(channel.urllib.request, "urlopen", fake)

    def http(self, code):
        return urllib.error.HTTPError("https://api.telegram.org/bot123:SECRETTOKEN/x",
                                      code, "err", {}, io.BytesIO(b'{"ok":false}'))

    def test_a_photo_is_a_multipart_sendphoto_with_caption_and_markup(self):
        with self.urlopen({"ok": True}):
            self.assertTrue(channel.send_media(self.msg()))
        (req,) = self.reqs
        self.assertTrue(req.full_url.endswith("/sendPhoto"))
        ctype = req.get_header("Content-type")
        self.assertTrue(ctype.startswith("multipart/form-data; boundary="))
        boundary = ctype.split("boundary=")[1].encode()
        body = req.data
        self.assertEqual(body.count(b"--" + boundary), 6)   # 4 fields + file + end
        for needle in (b'name="chat_id"\r\n\r\n42', b'name="parse_mode"\r\n\r\nHTML',
                       b'name="caption"\r\n\r\n<b>Cap</b>', b'"callback_data": "aaaaaa|go|bbbbbbbb"',
                       b'name="photo"; filename="we_ird_name.jpg"',
                       b"Content-Type: image/jpeg\r\n\r\n" + JPEG + b"\r\n--"):
            self.assertIn(needle, body)
        self.assertTrue(body.endswith(b"--" + boundary + b"--\r\n"))

    def test_a_clip_is_sendanimation(self):
        m = renderer.MediaMessage("", "p", "animation", "c.mp4", MP4, "video/mp4", "c")
        with self.urlopen({"ok": True}):
            channel.send_media(m)
        self.assertTrue(self.reqs[0].full_url.endswith("/sendAnimation"))
        self.assertIn(b'name="animation"; filename="c.mp4"', self.reqs[0].data)

    def test_a_4xx_is_refused_at_once_and_the_token_is_not_in_the_error(self):
        with self.urlopen(self.http(400), {"ok": True}):
            with self.assertRaises(channel.DeliveryError) as cm:
                channel.send_media(self.msg())
        self.assertEqual(len(self.reqs), 1)
        self.assertNotIn("SECRETTOKEN", str(cm.exception))

    def test_a_5xx_is_retried_and_then_succeeds(self):
        sleeps = []
        with self.urlopen(self.http(502), urllib.error.URLError("down"), {"ok": True}):
            self.assertTrue(channel.send_media(self.msg(), sleep=sleeps.append))
        self.assertEqual((len(self.reqs), sleeps), (3, [1, 2]))

    def test_exhausted_retries_raise_without_the_token(self):
        with self.urlopen(*[self.http(500)] * 3):
            with self.assertRaises(channel.DeliveryError) as cm:
                channel.send_media(self.msg(), sleep=lambda s: None)
        self.assertEqual(len(self.reqs), 3)
        self.assertNotIn("SECRETTOKEN", str(cm.exception))

    def test_ok_false_is_a_refusal(self):
        with self.urlopen({"ok": False, "description": "no"}):
            with self.assertRaises(channel.DeliveryError):
                channel.send_media(self.msg())

    def test_text_sending_still_retries_the_same_way(self):
        art = SimpleNamespace(kind="text", body="hi", buttons=())
        sleeps = []
        with self.urlopen(self.http(500), {"ok": True}):
            self.assertTrue(channel.send(art, sleep=sleeps.append))
        self.assertEqual(sleeps, [1])


class Tap(unittest.TestCase):
    def test_a_tap_on_a_picture_message_is_handled_like_any_other(self):
        """Taps are answered with answerCallbackQuery and never edit the
        message, so a photo needs nothing different; the handler sees ids from
        the token table whatever kind of message carried the button."""
        c = sqlite3.connect(":memory:", isolation_level=None)
        c.row_factory = sqlite3.Row
        store.ensure_schema(c)
        from curated_digest.task import Action
        tok = actions.mint_token(c, "pics", "pics", "p1", "Chart")
        data = f"{actions.task_code('pics')}|go|{tok}"
        update = {"update_id": 1, "callback_query": {
            "id": "q1", "from": {"id": 7}, "data": data,
            "message": {"message_id": 9, "chat": {"id": 5}, "photo": [{"file_id": "f"}],
                        "caption": "Chart"}}}
        calls = []

        def api(method, fields, timeout):
            calls.append(method)
            return [update] if method == "getUpdates" and calls.count("getUpdates") == 1 else []
        ran = []
        runner = lambda argv, **kw: (ran.append(argv) or  # noqa: E731
                                     SimpleNamespace(returncode=0, stdout="Saved\n", stderr=""))
        with unittest.mock.patch.dict(os.environ, {
                "CURATED_DIGEST_ACTION_HANDLER": "/bin/handler",
                "TELEGRAM_BOT_TOKEN": "1:x", "TELEGRAM_CHAT_ID": "5",
                "TELEGRAM_ALLOWED_USER_ID": "7"}):
            t = [0.0]

            def clock():
                t[0] += 20
                return t[0]
            res = callbacks.poll(c, api=api, tasks={"pics": SimpleNamespace(
                id="pics", actions=(Action("go", "Confirm"),))}, budget=50,
                runner=runner, clock=clock)
        self.assertEqual(res["taps"], ["done"])
        self.assertEqual(ran[0][-3:], ["pics", "go", "p1"])
        self.assertEqual([m for m in calls if m != "getUpdates"], ["answerCallbackQuery"])


if __name__ == "__main__":
    unittest.main()

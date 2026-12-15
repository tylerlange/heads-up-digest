"""The poller, the only inbound path. Every Telegram call is a fake.

The properties that keep the no-bidirectional-chat threat model: only callback queries are asked
for; only the configured chat (and user, when set) is heard; callback data is
validated and resolved through the engine's own table; the handler gets ids
from that table as argv, with a scrubbed environment and a timeout; a repeat
tap does not run it twice; every tap is logged; the offset survives runs.
"""
import json
import os
import sqlite3
import subprocess
import sys
import unittest
import unittest.mock
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest import actions, callbacks, store  # noqa: E402
from curated_digest.channels import telegram as _tg  # noqa: E402,F401
from curated_digest.channels.telegram import DeliveryError  # noqa: E402
from curated_digest.task import Action  # noqa: E402

CHAT, OWNER_ID, STRANGER = "1001", "2002", "3003"
TASKS = {"jobs": SimpleNamespace(id="jobs", actions=(Action("up", "👍"), Action("down", "👎")))}


class FakeApi:
    """Returns scripted getUpdates batches, then empty ones; records calls."""

    def __init__(self, *batches, fail=None):
        self.batches = list(batches)
        self.calls = []
        self.fail = fail

    def __call__(self, method, fields, timeout):
        self.calls.append((method, dict(fields), timeout))
        if method == "getUpdates":
            if self.fail:
                raise DeliveryError(self.fail)
            return self.batches.pop(0) if self.batches else []
        return True

    def answers(self):
        return [f["text"] for m, f, _ in self.calls if m == "answerCallbackQuery"]

    def polls(self):
        return [f for m, f, _ in self.calls if m == "getUpdates"]


class Clock:
    """Each getUpdates 'takes' 20s of fake time."""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def tap(update_id, data, *, sender=OWNER_ID, chat=CHAT, cq_id="q"):
    return {"update_id": update_id, "callback_query": {
        "id": f"{cq_id}{update_id}", "from": {"id": int(sender)}, "data": data,
        "message": {"message_id": 1, "chat": {"id": int(chat)}}}}


class Poller(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.env = {"CURATED_DIGEST_HOME": str(root),
                    "CURATED_DIGEST_STATE_DIR": str(root / "state"),
                    "CURATED_DIGEST_TELEGRAM_ENV": str(root / "telegram.env"),
                    "CURATED_DIGEST_ACTION_HANDLER": "bin/handler --flag",
                    "SECRET_THING": "must-not-leak"}
        (root / "telegram.env").write_text(
            f"TELEGRAM_BOT_TOKEN=000:fake\nTELEGRAM_CHAT_ID={CHAT}\n"
            f"TELEGRAM_ALLOWED_USER_ID={OWNER_ID}\n")
        p = unittest.mock.patch.dict(os.environ, self.env)
        p.start()
        self.addCleanup(p.stop)
        # ENV_FILE is resolved at import; point it at the fixture, never at a
        # real credential file.
        from curated_digest.channels import telegram
        f = unittest.mock.patch.object(telegram, "ENV_FILE", root / "telegram.env")
        f.start()
        self.addCleanup(f.stop)
        for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_ALLOWED_USER_ID"):
            os.environ.pop(k, None)
        self.root = root
        self.c = sqlite3.connect(":memory:", isolation_level=None)
        self.c.row_factory = sqlite3.Row
        store.ensure_schema(self.c)
        self.tok = actions.mint_token(self.c, "jobs", "jobs", "Globex:7", "Globex: Staff Engineer")
        self.code = actions.task_code("jobs")
        self.runs = []

    def runner(self, rc=0, out="Saved 👍 Globex\n", exc=None):
        def run(argv, **kw):
            self.runs.append((argv, kw))
            if exc:
                raise exc
            return subprocess.CompletedProcess(argv, rc, out, "")
        return run

    def poll(self, api, runner=None, budget=50, tasks=TASKS):
        clock = Clock()
        real = api.__call__

        def timed(method, fields, timeout):
            if method == "getUpdates":
                clock.t += 20
            return real(method, fields, timeout)
        return callbacks.poll(self.c, api=timed, tasks=tasks, budget=budget,
                              runner=runner or self.runner(), clock=clock)

    def data(self, action="up", tok=None):
        return f"{self.code}|{action}|{tok or self.tok}"

    def log(self):
        return [dict(r) for r in self.c.execute("SELECT * FROM actions ORDER BY id")]

    # --- what is asked for --------------------------------------------------

    def test_asks_for_callback_queries_only_and_stays_inside_the_budget(self):
        api = FakeApi()
        res = self.poll(api)
        polls = api.polls()
        self.assertGreaterEqual(len(polls), 2)
        for f in polls:
            self.assertEqual(json.loads(f["allowed_updates"]), ["callback_query"])
            # No single call can outlive the run's budget, which sits under the
            # one-minute timer.
            self.assertLessEqual(f["timeout"] + callbacks.HTTP_GRACE, 50)
        self.assertNotIn("error", res)

    def test_an_instant_empty_answer_is_not_a_busy_loop(self):
        """Seen in an end-to-end run: a fake API that answered at once made
        700k calls in 12 seconds. Empty answers are paced and capped."""
        api, clock, naps = FakeApi(), Clock(), []

        def nap(s):
            naps.append(s)
            clock.t += s
        callbacks.poll(self.c, api=api, tasks=TASKS, budget=50, runner=self.runner(),
                       clock=clock, sleep=nap)
        self.assertLessEqual(len(api.polls()), callbacks.MAX_CALLS)
        self.assertTrue(naps and all(n >= callbacks.MIN_CALL_SECONDS for n in naps))

    def test_calls_are_capped_per_run(self):
        api = FakeApi()
        callbacks.poll(self.c, api=api, tasks=TASKS, budget=10 ** 6, runner=self.runner(),
                       clock=Clock(), sleep=lambda s: None)
        self.assertEqual(len(api.polls()), callbacks.MAX_CALLS)

    def test_offset_is_persisted_and_used_on_the_next_run(self):
        api = FakeApi([tap(41, self.data())])
        self.poll(api)
        self.assertEqual(api.polls()[1]["offset"], 42)
        api2 = FakeApi()
        self.poll(api2)
        self.assertEqual(api2.polls()[0]["offset"], 42)

    def test_offset_advances_before_the_handler_runs(self):
        """At most once: a crash inside the handler must not replay the tap."""
        def boom(argv, **kw):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.poll(FakeApi([tap(7, self.data())]), runner=boom)
        self.assertEqual(callbacks._get_offset(self.c), 8)

    def test_a_failed_getupdates_is_an_error_not_silence(self):
        res = self.poll(FakeApi(fail="telegram getUpdates 409: conflict"))
        self.assertIn("409", res["error"])

    # --- who is heard ---------------------------------------------------------

    def test_a_tap_from_the_owner_runs_the_handler_with_ids_from_the_table(self):
        api = FakeApi([tap(1, self.data("up"))])
        res = self.poll(api)
        (argv, kw), = self.runs
        self.assertEqual(argv, [str(self.root / "bin/handler"), "--flag",
                                "jobs", "up", "Globex:7"])
        self.assertIs(kw["shell"], False)
        self.assertEqual(kw["timeout"], callbacks.HANDLER_TIMEOUT)
        self.assertNotIn("SECRET_THING", kw["env"])
        self.assertNotIn("TELEGRAM_BOT_TOKEN", kw["env"])
        self.assertEqual(api.answers(), ["Saved 👍 Globex"])
        self.assertEqual(res["taps"], ["done"])
        (row,) = self.log()
        self.assertEqual((row["outcome"], row["task_id"], row["item_id"], row["action_id"],
                          row["sender"], row["update_id"]),
                         ("done", "jobs", "Globex:7", "up", OWNER_ID, 1))

    def test_another_user_or_chat_is_ignored_and_not_answered(self):
        api = FakeApi([tap(1, self.data(), sender=STRANGER),
                       tap(2, self.data(), chat="999")])
        self.poll(api)
        self.assertEqual(self.runs, [])
        self.assertEqual(api.answers(), [])
        self.assertEqual([r["outcome"] for r in self.log()], ["ignored", "ignored"])

    def test_without_an_allowed_user_the_chat_is_the_allowlist(self):
        (self.root / "telegram.env").write_text(
            f"TELEGRAM_BOT_TOKEN=000:fake\nTELEGRAM_CHAT_ID={CHAT}\n")
        self.poll(FakeApi([tap(1, self.data(), sender=STRANGER)]))
        self.assertEqual(len(self.runs), 1)

    def test_text_messages_are_never_handled(self):
        api = FakeApi([{"update_id": 5, "message": {
            "chat": {"id": int(CHAT)}, "from": {"id": int(OWNER_ID)}, "text": "rm -rf /"}}])
        res = self.poll(api)
        self.assertEqual((self.runs, self.log(), api.answers()), ([], [], []))
        self.assertEqual(res["updates"], 1)
        self.assertEqual(callbacks._get_offset(self.c), 6)

    # --- what a tap can say ---------------------------------------------------

    def test_malformed_or_unknown_or_expired_data_answers_expired(self):
        old = actions.mint_token(self.c, "jobs", "jobs", "Old:1", "t", now=0)
        api = FakeApi([tap(1, "jobs|up|Globex:7"), tap(2, self.data(tok="deadbeef")),
                       tap(3, self.data(tok=old)),
                       tap(4, f"{actions.task_code('other')}|up|{self.tok}")])
        self.poll(api)
        self.assertEqual(self.runs, [])
        self.assertEqual(api.answers(), ["expired"] * 4)
        self.assertEqual([r["outcome"] for r in self.log()],
                         ["invalid", "expired", "expired", "expired"])

    def test_an_action_the_task_no_longer_declares_is_refused(self):
        api = FakeApi([tap(1, self.data("merge"))])
        self.poll(api)
        self.assertEqual(self.runs, [])
        self.assertEqual(api.answers(), ["not available"])
        self.poll(FakeApi([tap(2, self.data("up"))]), tasks={})
        self.assertEqual(self.runs, [])

    def test_a_second_tap_within_24h_does_not_run_the_handler_again(self):
        api = FakeApi([tap(1, self.data("up")), tap(2, self.data("up"))])
        self.poll(api)
        self.assertEqual(len(self.runs), 1)
        self.assertEqual(api.answers(), ["Saved 👍 Globex", "already done"])
        self.assertEqual([r["outcome"] for r in self.log()], ["done", "duplicate"])

    def test_a_different_action_on_the_same_item_still_runs(self):
        self.poll(FakeApi([tap(1, self.data("up")), tap(2, self.data("down"))]))
        self.assertEqual([a[0][-2] for a in self.runs], ["up", "down"])

    def test_a_failed_run_can_be_retried(self):
        api = FakeApi([tap(1, self.data())])
        self.poll(api, runner=self.runner(rc=1, out=""))
        self.assertEqual(api.answers(), ["failed"])
        api2 = FakeApi([tap(2, self.data())])
        self.poll(api2)
        self.assertEqual(api2.answers(), ["Saved 👍 Globex"])

    # --- the handler ----------------------------------------------------------

    def test_answer_is_the_first_stdout_line_cut_to_60(self):
        api = FakeApi([tap(1, self.data())])
        self.poll(api, runner=self.runner(out="\n" + "x" * 100 + "\nsecond\n"))
        self.assertEqual(api.answers(), ["x" * 60])

    def test_a_handler_timeout_is_a_failure(self):
        api = FakeApi([tap(1, self.data())])
        self.poll(api, runner=self.runner(exc=subprocess.TimeoutExpired("h", 30)))
        self.assertEqual(api.answers(), ["timed out"])
        self.assertEqual(self.log()[0]["outcome"], "failed")

    def test_a_missing_handler_is_a_failure_with_a_reason(self):
        api = FakeApi([tap(1, self.data())])
        self.poll(api, runner=self.runner(exc=FileNotFoundError(2, "No such file")))
        self.assertTrue(api.answers()[0].startswith("handler could not run"))

    def test_no_handler_configured_is_refused(self):
        os.environ.pop("CURATED_DIGEST_ACTION_HANDLER")
        api = FakeApi([tap(1, self.data())])
        self.poll(api)
        self.assertEqual((self.runs, api.answers()), ([], ["not configured"]))

    def test_handler_argv_is_split_not_shelled(self):
        argv = callbacks.handler_argv({"CURATED_DIGEST_ACTION_HANDLER":
                                       "/opt/h 'two words'; rm -rf ~"})
        self.assertEqual(argv, ["/opt/h", "two words;", "rm", "-rf", "~"])
        self.assertIsNone(callbacks.handler_argv({}))

    def test_the_real_runner_passes_ids_as_argv(self):
        """With a real subprocess: an item id full of shell syntax arrives as
        one literal argument."""
        script = self.root / "echo-args"
        script.write_text("#!/bin/sh\nprintf '%s|' \"$@\"\n")
        script.chmod(0o755)
        outcome, text = callbacks.run_handler([str(script)], "jobs", "up",
                                              "$(touch pwned); `id` * ;")
        self.assertEqual(outcome, "done")
        self.assertEqual(text, "jobs|up|$(touch pwned); `id` * ;|")
        self.assertFalse((self.root / "pwned").exists())


class Lock(unittest.TestCase):
    def test_a_second_run_while_one_holds_the_lock_exits_busy(self):
        with TemporaryDirectory() as d, \
                unittest.mock.patch.dict(os.environ, {"CURATED_DIGEST_STATE_DIR": d}):
            held = callbacks._lock(Path(d) / "callbacks.lock")
            try:
                self.assertEqual(callbacks.main(), {"action": "callbacks", "busy": True})
            finally:
                held.close()


if __name__ == "__main__":
    unittest.main()

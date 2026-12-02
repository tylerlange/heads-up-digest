"""R8/R46: `curated-digest task run --model provider:model`.

The flag exists so a task can be tried against a different model without
editing its YAML, which means the test that matters is not "argparse accepted
the string" — it is that the string reached the provider and that nothing kept
it afterwards. A flag that parses but silently curates with the file's model
would look identical from the outside.
"""
import io
import json
import os
import shlex
import sys
import time
import unittest
import unittest.mock
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest import cli, task                                   # noqa: E402
from curated_digest.providers import register                          # noqa: E402
from curated_digest.providers.base import Completion, RateLimited      # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"

TASK = """\
id: probe
source: {type: rss, url: https://example.com/feed.xml}
criteria: Anything at all.
schedule: every 30m
model: recorder:cheap
renderer: telegram
channel: telegram
urgency: digest
heading: "Probe"
"""


class RecordingProvider:
    """Records the model it was handed. Registered under its own name so the
    override test cannot pass by accidentally hitting some other adapter."""
    name = "recorder"
    models = []

    def complete(self, prompt, model, *, system=None, max_tokens=2048, timeout=180):
        RecordingProvider.models.append(model)
        return Completion(text="", model=model, cost_usd=0.0)


register("recorder", RecordingProvider)


class WallProvider:
    """Always hits a billing wall, the way a provider adapter reports one."""
    name = "wall"

    def complete(self, prompt, model, *, system=None, max_tokens=2048, timeout=180):
        raise RateLimited("wall: payment required", "billing", 4_000_000_000)


register("wall", WallProvider)


class CliFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        self.tasks_dir = root / "tasks"
        self.tasks_dir.mkdir()
        self.task_file = self.tasks_dir / "probe.yaml"
        self.task_file.write_text(TASK)

        env = unittest.mock.patch.dict(
            "os.environ", {"CURATED_DIGEST_TASKS_DIR": str(self.tasks_dir),
                           "CURATED_DIGEST_STATE_DIR": str(root / "state")})
        env.start()
        self.addCleanup(env.stop)

        # The one seam that would otherwise reach the network. Everything from
        # parse onwards runs for real, so the model spec travels the same path
        # a scheduled run would take it down.
        feed = (FIXTURES / "rss2.xml").read_bytes()
        fetch = unittest.mock.patch("curated_digest.sources.rss.fetch",
                                    return_value=(feed, {}))
        fetch.start()
        self.addCleanup(fetch.stop)

        RecordingProvider.models = []

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(["task", "run", "probe", *args])
        return code, buf.getvalue()


class ModelOverride(CliFixture):
    def test_verbatim_override_runs_without_any_provider(self):
        """D39: `--model verbatim:title` is accepted and never reaches one."""
        code, _ = self._run("--dry-run", "--model", "verbatim:title")
        self.assertEqual(code, 0)
        self.assertEqual(RecordingProvider.models, [])

    def test_unknown_verbatim_override_is_refused(self):
        code, out = self._run("--dry-run", "--model", "verbatim:body")
        self.assertEqual(code, 2)
        self.assertIn("verbatim:title", out)

    def test_without_the_flag_the_file_decides(self):
        """Guards the baseline: if this ever stops being 'cheap', the override
        test below proves nothing."""
        code, _ = self._run("--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(RecordingProvider.models, ["cheap"])

    def test_the_override_reaches_the_provider(self):
        code, _ = self._run("--dry-run", "--model", "recorder:expensive")
        self.assertEqual(code, 0)
        self.assertEqual(RecordingProvider.models, ["expensive"])

    def test_the_override_is_not_persisted(self):
        """It is a way to try a model, not a way to change one. The next run —
        scheduled, with no flag — must be back on the file's model."""
        self._run("--dry-run", "--model", "recorder:expensive")
        self.assertEqual(load_model(self.task_file), "recorder:cheap")

        RecordingProvider.models = []
        self._run("--dry-run")
        self.assertEqual(RecordingProvider.models, ["cheap"])

    def test_a_bare_model_name_is_refused(self):
        """R8: no default to fall back on. Refusing on the command line as well
        as in the schema is what keeps the flag from being the hole in it."""
        code, out = self._run("--dry-run", "--model", "expensive")
        self.assertEqual(code, 2)
        self.assertIn("provider:model", json.loads(out)["error"])
        # Refused before anything was spent, not after.
        self.assertEqual(RecordingProvider.models, [])

    def test_a_half_written_override_is_refused(self):
        for bad in ("recorder:", ":expensive", ":"):
            with self.subTest(bad=bad):
                RecordingProvider.models = []
                code, _ = self._run("--dry-run", "--model", bad)
                self.assertEqual(code, 2)
                self.assertEqual(RecordingProvider.models, [])

    def test_an_unknown_provider_fails_loudly(self):
        """Parsing is not the same as existing. `resolve` refuses the unknown
        provider, and that must surface rather than be swallowed into a
        run that reports success with nothing curated."""
        code, out = self._run("--dry-run", "--model", "nosuch:model")
        self.assertEqual(code, 1)
        self.assertIn("provider_error", out)
        self.assertIn("unknown provider", out)


class RateLimitReachesHarness(CliFixture):
    """D38: RateLimited used to leave `task run` as a traceback, which the
    harness counts as an ordinary failure."""

    def setUp(self):
        super().setUp()
        self.task_file.write_text(TASK.replace("recorder:cheap", "wall:m"))
        self.sidecar = Path(self.tmp.name) / "result.json"
        env = unittest.mock.patch.dict(
            "os.environ", {"CURATED_DIGEST_RESULT": str(self.sidecar)})
        env.start()
        self.addCleanup(env.stop)

    def test_it_writes_the_sidecar_and_exits_tempfail(self):
        code, out = self._run()
        self.assertEqual(code, 75)
        want = {"task": "probe", "outcome": "rate_limited",
                "limit_kind": "billing", "resume_after": 4_000_000_000}
        self.assertEqual(json.loads(self.sidecar.read_text()), want)
        self.assertEqual(json.loads(out), want)

    def test_a_dry_run_is_handled_the_same_and_records_nothing(self):
        from curated_digest import ledger, store
        code, _ = self._run("--dry-run")
        self.assertEqual(code, 75)
        with ledger.connect() as c:
            store.ensure_schema(c)
            self.assertIsNone(store.last_run(c, "probe"))

    def test_without_a_sidecar_the_json_on_stdout_is_still_the_report(self):
        with unittest.mock.patch.dict("os.environ"):
            os.environ.pop("CURATED_DIGEST_RESULT")
            code, out = self._run()
        self.assertEqual(code, 75)
        self.assertEqual(json.loads(out)["outcome"], "rate_limited")
        self.assertFalse(self.sidecar.exists())

    def test_through_the_runner_the_unit_waits_instead_of_failing(self):
        """The real path: the harness launches `task run` as a subprocess with
        its own sidecar. The child registers the stub provider itself, because
        a subprocess cannot inherit this process's mocks."""
        from curated_digest import config, ledger, runner
        child = (
            "import sys, unittest.mock\n"
            f"sys.path.insert(0, {str(Path(cli.__file__).resolve().parent.parent)!r})\n"
            "from curated_digest import cli\n"
            "from curated_digest.providers import register, RateLimited\n"
            "class W:\n"
            "    def complete(self, *a, **k):\n"
            "        raise RateLimited('wall', 'billing', 4_000_000_000)\n"
            "register('wall', W)\n"
            f"feed = open({str(FIXTURES / 'rss2.xml')!r}, 'rb').read()\n"
            "with unittest.mock.patch('curated_digest.sources.rss.fetch',\n"
            "                         return_value=(feed, {})):\n"
            "    sys.exit(cli.main(['task', 'run', 'probe']))\n")
        with unittest.mock.patch.dict(
                "os.environ", {"CURATED_DIGEST_STATE_DIR":
                               str(Path(self.tmp.name) / "state")}):
            with ledger.connect() as c:
                ledger.define_job(
                    c, "task:probe",
                    f"{sys.executable} -c {shlex.quote(child)}", cwd=self.tmp.name)
                rid = ledger.submit(c, "task:probe")
                out = runner.tick(c, config.load())
                u = c.execute("SELECT * FROM units WHERE run_id=?", (rid,)).fetchone()
        self.assertEqual(out["outcome"], "rate_limited")
        self.assertEqual(u["status"], "rate_limited")
        self.assertEqual(u["limit_kind"], "billing")
        self.assertEqual(u["attempts"], 0)
        self.assertEqual(u["resume_after"], 4_000_000_000)


class DispatchFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "tasks").mkdir()
        env = unittest.mock.patch.dict(
            "os.environ", {"CURATED_DIGEST_TASKS_DIR": str(root / "tasks"),
                           "CURATED_DIGEST_STATE_DIR": str(root / "state")})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.tmp.cleanup)
        self.root = root

    def _write(self, schedule):
        (self.root / "tasks" / "probe.yaml").write_text(
            TASK.replace("every 30m", schedule))

    def _dispatch(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli.main(["dispatch"])
        return json.loads(buf.getvalue())["submitted"]


class DispatchStuckGuard(DispatchFixture):
    """D38: last_run is only recorded on success, so a stuck unit left its
    task due on every tick and dispatch resubmitted it forever."""

    def _stuck(self, created_at):
        from curated_digest import ledger
        with ledger.connect() as c:
            ledger.define_job(c, "task:probe", "true")
            rid = ledger.submit(c, "task:probe")
            ledger.mark_stuck(c, "task:probe", rid, "boom")
            c.execute("UPDATE units SET created_at=? WHERE run_id=?",
                      (int(created_at), rid))

    def _occurrence_schedule(self):
        """A daily schedule whose latest occurrence was about a minute ago."""
        t = time.localtime(time.time() - 60)
        return f"daily at {t.tm_hour:02d}:{t.tm_min:02d}"

    def test_a_task_stuck_this_cycle_is_not_resubmitted(self):
        self._write(self._occurrence_schedule())
        self._stuck(time.time())
        self.assertEqual(self._dispatch(), [])

    def test_a_task_stuck_last_cycle_is_resubmitted_at_the_next_occurrence(self):
        sched = self._occurrence_schedule()
        self._write(sched)
        self._stuck(task.cycle_start(sched, time.time()) - 3600)
        self.assertEqual([s["task"] for s in self._dispatch()], ["probe"])

    def test_every_n_hours_waits_one_interval_after_a_stuck_unit(self):
        self._write("every 6h")
        self._stuck(time.time() - 3600)
        self.assertEqual(self._dispatch(), [])

    def test_every_n_hours_resubmits_once_the_interval_has_passed(self):
        self._write("every 6h")
        self._stuck(time.time() - 7 * 3600)
        self.assertEqual([s["task"] for s in self._dispatch()], ["probe"])

    def test_requeue_is_still_the_way_back(self):
        from curated_digest import ledger
        self._write("every 6h")
        self._stuck(time.time() - 3600)
        with ledger.connect() as c:
            self.assertEqual(ledger.requeue(c, "task:probe"), 1)
        self.assertEqual(self._dispatch(), [])      # pending: already queued


class DispatchPriorityAndDrain(DispatchFixture):
    """D40: urgency sets the claim priority, and `run --drain` drains."""

    def _units(self):
        from curated_digest import ledger
        with ledger.connect() as c:
            return {r["job_id"]: r["priority"]
                    for r in c.execute("SELECT job_id, priority FROM units")}

    def test_urgency_maps_to_priority(self):
        for urgency, want in (("digest", 0), ("urgent", 10)):
            with self.subTest(urgency=urgency):
                (self.root / "tasks" / "probe.yaml").write_text(
                    TASK.replace("urgency: digest", f"urgency: {urgency}"))
                self._dispatch()
                self.assertEqual(self._units()["task:probe"], want)
                from curated_digest import ledger
                with ledger.connect() as c:
                    c.execute("DELETE FROM units")

    def test_run_drain_flag_calls_drain_with_the_budget(self):
        buf = io.StringIO()
        with unittest.mock.patch(
                "curated_digest.runner.drain",
                return_value={"action": "drained", "ran": [], "stopped": "idle"}
        ) as d, redirect_stdout(buf):
            cli.main(["run", "--drain", "--budget", "60"])
        d.assert_called_once_with(budget_seconds=60)
        self.assertEqual(json.loads(buf.getvalue())["stopped"], "idle")

    def test_plain_run_is_still_one_tick(self):
        with unittest.mock.patch(
                "curated_digest.runner.tick", return_value={"action": "idle"}
        ) as t, unittest.mock.patch("curated_digest.runner.drain") as d, \
                redirect_stdout(io.StringIO()):
            cli.main(["run"])
        t.assert_called_once()
        d.assert_not_called()

    def test_default_budget_is_420(self):
        with unittest.mock.patch(
                "curated_digest.runner.drain",
                return_value={"action": "drained", "ran": [], "stopped": "idle"}
        ) as d, redirect_stdout(io.StringIO()):
            cli.main(["run", "--drain"])
        d.assert_called_once_with(budget_seconds=420)


def load_model(path) -> str:
    return task.load_task(path).model


if __name__ == "__main__":
    unittest.main()

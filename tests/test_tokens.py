import io
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import agent, cli, gh, ledger, pipeline, usage
from bishop.config import DEFAULT_TIERS, AgentCfg, Config, Limits, Models, load_config
from bishop.pipeline import Factory
from bishop.stages import review, spec
from bishop.state import RunState
from tests.test_config import MAIN, write_config


class LedgerBreakdownTests(unittest.TestCase):
    def test_groups_sums_and_sorts(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            ledger.append(w, {"at": "2000-01-01T00:00:00", "role": "fix", "cost_usd": 1.0})
            ledger.append(w, {
                "at": "2000-01-01T00:00:00", "role": "review", "cost_usd": 2.0, "cache_write_tokens": 3000,
                "cache_read_tokens": 5000, "output_tokens": 700, "turns": 4,
            })
            ledger.append(w, {
                "at": "2000-01-01T00:00:00", "role": "review", "cost_usd": 1.5, "cache_write_tokens": 1000,
                "cache_read_tokens": 1000, "output_tokens": 300, "turns": 2,
            })
            rows = ledger.breakdown(w, "role")
            self.assertEqual([r["key"] for r in rows], ["review", "fix"])
            self.assertEqual(rows[0], {
                "key": "review", "calls": 2, "cost": 3.5, "cache_write": 4000, "cache_read": 6000,
                "output": 1000, "turns": 6,
            })
            self.assertEqual(rows[1]["cache_write"], 0)
            self.assertEqual(rows[1]["turns"], 0)

    def test_cost_by_role_prints_table(self):
        with tempfile.TemporaryDirectory() as d:
            ledger.append(Path(d), {
                "at": "2000-01-01T00:00:00", "role": "review", "cost_usd": 2.0,
                "cache_write_tokens": 3000, "cache_read_tokens": 5000, "output_tokens": 700, "turns": 4,
            })
            out = io.StringIO()
            with redirect_stdout(out):
                cli.cmd_cost(SimpleNamespace(workdir=Path(d)), SimpleNamespace(by="role"))
            lines = out.getvalue().splitlines()
            self.assertEqual(lines[0], "today $0.00  total $2.00")
            for col in ("role", "calls", "cost", "cache write k", "cache read k", "output k", "turns"):
                self.assertIn(col, lines[1])
            self.assertEqual(lines[2].split(), ["review", "1", "$2.00", "3", "5", "1", "4"])


def spec_fixture(rating, **over):
    calls = []
    cfg = SimpleNamespace(models=Models(**over), model_for=lambda c, r: DEFAULT_TIERS[c][r])

    def call(ctx, **kw):
        calls.append(kw)
        if kw["role"] == "rate":
            return SimpleNamespace(data={"complexity": rating, "reason": "why"})
        return SimpleNamespace(data={"decision": "go", "complexity": "medium", "plan_markdown": "p"})

    f = SimpleNamespace(cfg=cfg, call=call, _log=lambda st, msg: None)
    return f, calls


class SpecRatingTests(unittest.TestCase):
    def run_spec(self, f, st=None, override=""):
        with tempfile.TemporaryDirectory() as d:
            ctx = SimpleNamespace(st=st or RunState("o", "r", 1), rd=Path(d), complexity_override=override)
            spec.run(f, ctx)

    def roles(self, calls):
        return [c["role"] for c in calls]

    def test_complex_uses_escalate_model_with_one_spec_call(self):
        f, calls = spec_fixture("complex")
        self.run_spec(f)
        self.assertEqual(self.roles(calls), ["rate", "spec"])
        self.assertEqual(calls[1]["model"], f.cfg.models.plan_escalate)
        self.assertNotIn("spec-escalated", [c["log_name"] for c in calls])

    def test_medium_uses_plan_model(self):
        f, calls = spec_fixture("medium")
        self.run_spec(f)
        self.assertEqual(calls[1]["model"], f.cfg.models.plan)

    def test_override_skips_rate(self):
        f, calls = spec_fixture("simple")
        self.run_spec(f, override="complex")
        self.assertEqual(self.roles(calls), ["spec"])
        self.assertEqual(calls[0]["model"], f.cfg.models.plan_escalate)

    def test_empty_rate_model_skips_rate(self):
        f, calls = spec_fixture("complex", rate="")
        self.run_spec(f)
        self.assertEqual(self.roles(calls), ["spec"])
        self.assertEqual(calls[0]["model"], f.cfg.models.plan)

    def test_rating_is_kept_in_state(self):
        f, calls = spec_fixture("complex")
        st = RunState("o", "r", 1)
        self.run_spec(f, st)
        self.run_spec(f, st)
        self.assertEqual(self.roles(calls), ["rate", "spec", "spec"])
        self.assertEqual(st.rated, "complex")


STREAM = (
    '{"type":"result","structured_output":{"a":1},"total_cost_usd":0.5,"session_id":"sess","num_turns":3,'
    '"duration_ms":2500,"usage":{"input_tokens":1,"output_tokens":2,"cache_read_input_tokens":3,'
    '"cache_creation_input_tokens":4}}\n'
)


def proc(stdout="", rc=0, stderr=""):
    return SimpleNamespace(returncode=rc, stdout=stdout, stderr=stderr)


def agent_cfg():
    cfg = SimpleNamespace(agent=AgentCfg(), limits=Limits(), workdir=None)
    cfg.effort_for = lambda role: Config.effort_for(cfg, role)
    return cfg


class AgentCommandTests(unittest.TestCase):
    def call(self, runs, role="fix", **kw):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(agent.shell, "run", side_effect=runs) as run:
            try:
                result = agent.call(
                    cfg=agent_cfg(), role=role, model="m", prompt="p", schema={}, cwd=Path(d), add_dirs=[],
                    read_only=True, log_path=Path(d) / "l.json", timeout=5, **kw,
                )
            except agent.AgentError as exc:
                return exc, run
            return result, run

    def test_default_command_and_result_fields(self):
        result, run = self.call([proc(STREAM)])
        cmd = run.call_args.args[0]
        self.assertIn("--no-session-persistence", cmd)
        self.assertNotIn("--resume", cmd)
        self.assertEqual(result.tokens, {"input": 1, "output": 2, "cache_read": 3, "cache_write": 4})
        self.assertEqual((result.turns, result.seconds, result.resumed), (3, 2.5, False))

    def test_resume_command(self):
        result, run = self.call([proc(STREAM)], persist=True, resume="abc")
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[cmd.index("--resume") + 1], "abc")
        self.assertNotIn("--no-session-persistence", cmd)
        self.assertTrue(result.resumed)

    def test_failed_resume_runs_once_more_without_resume(self):
        result, run = self.call(
            [proc("", rc=1, stderr="No conversation found with session ID: abc"), proc(STREAM)],
            persist=True, resume="abc",
        )
        self.assertEqual(run.call_count, 2)
        self.assertNotIn("--resume", run.call_args_list[1].args[0])
        self.assertNotIn("--no-session-persistence", run.call_args_list[1].args[0])
        self.assertFalse(result.resumed)

    def test_usage_limit_in_resume_does_not_retry(self):
        text = "You've hit your 5-hour limit · resets 9:40pm"
        exc, run = self.call([proc(text, rc=1)], persist=True, resume="abc")
        self.assertIsInstance(exc, agent.UsageLimit)
        self.assertEqual(run.call_count, 1)

    def test_other_failure_in_resume_does_not_retry(self):
        exc, run = self.call([proc("", rc=1, stderr="boom")], persist=True, resume="abc")
        self.assertIsInstance(exc, agent.AgentError)
        self.assertEqual(run.call_count, 1)

    def test_stage_names_the_system_prompt(self):
        _, run = self.call([proc(STREAM)], role="fix", persist=True, stage="build")
        cmd = run.call_args.args[0]
        self.assertIn("the build stage", cmd[cmd.index("--append-system-prompt") + 1])

    def test_effort_per_role(self):
        for role, effort in (("fix", "medium"), ("spec", "high"), ("sync", "high")):
            _, run = self.call([proc(STREAM)], role=role)
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[cmd.index("--effort") + 1], effort)


class FactorySessionTests(unittest.TestCase):
    def make(self, d, reuse):
        cfg = SimpleNamespace(
            workdir=Path(d), max_parallel=1, trigger_label="bishop", executor="any", max_cost_usd_per_day=0,
            max_consecutive_failures=3, limits=Limits(), projects=[],
            agent=SimpleNamespace(reuse_session=reuse, keep_env=[]), publish_state=False,
        )
        usage.save_snapshot(cfg.workdir, usage.Snapshot(datetime.now().astimezone().isoformat(), []))
        return Factory(cfg, log=lambda m: None)

    def calls(self, d, reuse, models):
        f = self.make(d, reuse)
        ctx = SimpleNamespace(prepared=True, st=RunState("o", "r", 1), rd=Path(d), wt=Path(d))
        seen = []

        def fake(**kw):
            seen.append((kw["persist"], kw["resume"]))
            return agent.AgentResult(data={}, text="", cost_usd=0.1, session_id="s-" + kw["model"], raw={})

        with mock.patch.object(pipeline.prompts, "render", return_value="p"), \
                mock.patch.object(f, "values", return_value={}), mock.patch.object(agent, "call", side_effect=fake):
            for model in models:
                f.call(ctx, role="fix", model=model, prompt="x", schema={}, log_name="l", read_only=False,
                       session="build")
        return seen, ctx.st

    def test_reuse_on(self):
        with tempfile.TemporaryDirectory() as d:
            seen, st = self.calls(d, True, ["a", "a", "b"])
            self.assertEqual(seen, [(True, ""), (True, "s-a"), (True, "")])
            self.assertEqual(st.sessions["build"], {"id": "s-b", "model": "b"})

    def test_reuse_off(self):
        with tempfile.TemporaryDirectory() as d:
            seen, st = self.calls(d, False, ["a", "a"])
            self.assertEqual(seen, [(False, ""), (False, "")])
            self.assertEqual(st.sessions, {})

    def test_ledger_entry_has_fields(self):
        with tempfile.TemporaryDirectory() as d:
            self.calls(d, False, ["a"])
            line = (Path(d) / "ledger.jsonl").read_text()
            for key in ("input_tokens", "cache_write_tokens", "turns", "seconds", "resumed"):
                self.assertIn(key, line)


class ReviewScopeTests(unittest.TestCase):
    def ctx(self, reviewed):
        st = RunState("o", "r", 1)
        st.reviewed = reviewed
        st.models = {"review": "tier"}
        return SimpleNamespace(st=st, writable=lambda: {"r": Path("/wt")}, base_for=lambda r: "main")

    def test_scope_text(self):
        values = {"base": "main", "worktrees": "- /wt"}
        ctx = self.ctx({"r": "abc123"})
        full = review.scope_text(ctx, 1, values)
        self.assertIn("git diff origin/main...HEAD", full)
        self.assertIn("- /wt", full)
        later = review.scope_text(ctx, 2, values)
        self.assertIn("`git -C /wt diff abc123..HEAD`", later)
        self.assertIn("review round 2", later)
        self.assertEqual(review.scope_text(self.ctx({}), 2, values), full)

    def run_round(self, n, rereview):
        ctx = self.ctx({"r": "abc"})
        ctx.st.review_round = n - 1
        calls = []

        def call(c, **kw):
            calls.append(kw)
            return SimpleNamespace(data={"verdict": "approve", "summary": "", "findings": []})

        f = SimpleNamespace(
            cfg=SimpleNamespace(models=Models(rereview=rereview), fix_severities=[], limits=Limits()),
            call=call, values=lambda c: {"base": "main", "worktrees": "- /wt"}, _log=lambda st, m: None,
        )
        with mock.patch.object(review.gitops, "head_sha", return_value="def"), \
                mock.patch.object(review, "changed_files", return_value={}):
            review.run(f, ctx)
        return calls[0], ctx

    def test_models_by_round(self):
        call, ctx = self.run_round(1, "sonnet")
        self.assertEqual(call["model"], "tier")
        self.assertEqual(ctx.st.reviewed, {"r": "def"})
        call, _ = self.run_round(2, "sonnet")
        self.assertEqual(call["model"], "sonnet")
        self.assertIn("git -C /wt diff abc..HEAD", call["extra"]["review_scope"])
        call, _ = self.run_round(2, "")
        self.assertEqual(call["model"], "tier")


class ConfigTests(unittest.TestCase):
    def load(self, extra=""):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        return load_config(write_config(Path(d.name), main=MAIN + extra))

    def test_defaults(self):
        self.assertEqual(DEFAULT_TIERS["complex"]["implement"], "sonnet")
        cfg = self.load()
        self.assertEqual((cfg.models.rate, cfg.models.rereview, cfg.agent.reuse_session), ("haiku", "sonnet", False))

    def test_efforts(self):
        cfg = self.load('\n[agent]\neffort = "max"\n\n[agent.efforts]\nfix = "low"\n')
        self.assertEqual(cfg.effort_for("fix"), "low")
        self.assertEqual(cfg.effort_for("spec"), "high")
        self.assertEqual(cfg.effort_for("sync"), "max")

    def test_invalid_effort(self):
        with self.assertRaisesRegex(ValueError, "agent.efforts: fix must be one of"):
            self.load('\n[agent.efforts]\nfix = "turbo"\n')

    def test_models_and_session_keys(self):
        cfg = self.load('\n[models]\nrate = ""\nrereview = "opus"\n\n[agent]\nreuse_session = true\n')
        self.assertEqual((cfg.models.rate, cfg.models.rereview, cfg.agent.reuse_session), ("", "opus", True))


class WatchProbeTests(unittest.TestCase):
    def run_watch(self, refs, windows=(), age=timedelta(minutes=5)):
        with tempfile.TemporaryDirectory() as d:
            cfg = SimpleNamespace(
                workdir=Path(d), max_parallel=1, trigger_label="bishop", executor="any", max_cost_usd_per_day=0,
                max_consecutive_failures=3, limits=Limits(), projects=[], agent=SimpleNamespace(claude_bin="c"),
            )
            now = datetime(2026, 11, 28, 20, 0).astimezone()
            usage.save_snapshot(cfg.workdir, usage.Snapshot((now - age).isoformat(), windows(now) if callable(windows) else list(windows)))
            f = Factory(cfg, log=lambda m: None)
            f.now = lambda: now
            with mock.patch.object(usage, "probe", return_value=None) as probe, \
                    mock.patch.object(f, "_tagged_refs", return_value=refs) as tagged, \
                    mock.patch.object(f, "_split_limit_waits", side_effect=lambda r: (r, None)), \
                    mock.patch.object(f, "run_many", return_value=[RunState("o", "r", 1, stage="done")]), \
                    mock.patch.object(f, "_retry_by_label"), mock.patch.object(f, "_follow_up"), \
                    mock.patch.object(pipeline.improve, "tick"), \
                    mock.patch.object(gh, "list_labeled", return_value=[]):
                f.watch(300, True)
            return probe, tagged

    def test_idle_pass_skips_probe(self):
        probe, tagged = self.run_watch([])
        probe.assert_not_called()
        self.assertEqual(tagged.call_count, 1)

    def test_idle_pass_with_an_expired_window_probes_once(self):
        probe, _ = self.run_watch([], lambda now: [usage.Window("five_hour", 0.1, int((now - timedelta(hours=1)).timestamp()))], age=timedelta(hours=2))
        self.assertEqual(probe.call_count, 1)

    def test_idle_pass_with_live_windows_skips_probe(self):
        probe, _ = self.run_watch([], lambda now: [usage.Window("five_hour", 0.1, int((now + timedelta(hours=1)).timestamp()))])
        probe.assert_not_called()

    def test_idle_pass_with_an_old_reading_probes_once(self):
        probe, _ = self.run_watch(
            [], lambda now: [usage.Window("five_hour", 0.1, int((now + timedelta(hours=1)).timestamp()))],
            age=timedelta(minutes=31),
        )
        self.assertEqual(probe.call_count, 1)

    def test_idle_pass_with_a_fresh_reading_skips_probe(self):
        probe, _ = self.run_watch(
            [], lambda now: [usage.Window("five_hour", 0.1, int((now + timedelta(hours=1)).timestamp()))],
            age=timedelta(minutes=5),
        )
        probe.assert_not_called()

    def test_pass_with_work_probes_once(self):
        probe, tagged = self.run_watch([("o", "r", 1)], age=timedelta(hours=2))
        self.assertEqual(probe.call_count, 1)
        self.assertEqual(tagged.call_count, 1)


if __name__ == "__main__":
    unittest.main()

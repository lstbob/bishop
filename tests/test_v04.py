import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

from bishop import agent, branching, cli, gates, gh, graph, notify, pipeline, review, state, triage, usage
from bishop.config import Gate, Limits, Notify, Project, e2e_for, e2e_gates, load_config
from bishop.graph import Stop
from bishop.pipeline import Ctx, Factory
from bishop.state import RunState

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 11, 28, 20, 0, tzinfo=ZoneInfo("Europe/Sofia"))


class UsageLimitParseTests(unittest.TestCase):
    def test_regex_five_hour(self):
        m = agent.LIMIT_RE.search("You've hit your 5-hour limit · resets 9:40pm (Europe/Sofia)")
        self.assertEqual((m.group(1), m.group(2), m.group(3)), ("5-hour", "9:40pm", "Europe/Sofia"))

    def test_regex_weekly_curly(self):
        m = agent.LIMIT_RE.search("You’ve hit your weekly limit · resets 3am")
        self.assertEqual((m.group(1), m.group(2), m.group(3)), ("weekly", "3am", None))

    def test_parse_reset_today_tomorrow(self):
        today = agent.parse_reset("9:40pm", "Europe/Sofia", NOW)
        self.assertEqual((today.day, today.hour, today.minute), (28, 21, 40))
        tomorrow = agent.parse_reset("3am", "Europe/Sofia", NOW)
        self.assertEqual((tomorrow.day, tomorrow.hour), (29, 3))
        self.assertEqual(agent.parse_reset("9pm", None, NOW).hour in range(24), True)

    def test_parse_reset_timezone(self):
        got = agent.parse_reset("9pm", "UTC", NOW)
        self.assertEqual(got.utcoffset(), timedelta(0))
        self.assertEqual((got.day, got.hour), (28, 21))

    def test_find_limit_and_fallback(self):
        found = agent.find_usage_limit(["x", "You've hit your 5-hour limit · resets 9:40pm"], 60, NOW)
        self.assertEqual(found.kind, "5-hour")
        rate = agent.find_usage_limit(['{"type":"rate_limit_error"}'], 30, NOW)
        self.assertEqual(rate.reset_at, NOW + timedelta(minutes=30))
        self.assertIsNone(agent.find_usage_limit(["all fine"], 30, NOW))


def factory(workdir, **over):
    cfg = SimpleNamespace(
        workdir=Path(workdir), max_parallel=1, trigger_label="bishop", executor="any",
        max_cost_usd_per_day=0, max_consecutive_failures=3, limits=Limits(),
        notify=over.get("notify", Notify()), projects=[SimpleNamespace(owner="o", repos=["r"])],
        fix_severities=["blocker", "major", "minor"],
    )
    cfg.agent = SimpleNamespace(claude_bin="claude", keep_env=[], reuse_session=False)
    cfg.publish_state = False
    cfg.trusted_labelers = []
    cfg.project_for = lambda owner, repo: cfg.projects[0]
    usage.save_snapshot(cfg.workdir, usage.Snapshot(datetime.now().astimezone().isoformat(), []))
    f = Factory(cfg, log=lambda m: None)
    f.now = lambda: NOW
    return f


class UsageLimitFlowTests(unittest.TestCase):
    def test_call_stops_waiting_with_resume(self):
        with tempfile.TemporaryDirectory() as d:
            f = factory(d)
            ctx = SimpleNamespace(prepared=True, st=RunState("o", "r", 7), rd=Path(d), wt=Path(d), writable=lambda: {})
            limit = agent.UsageLimit(NOW + timedelta(hours=1), "m", "5-hour")
            with mock.patch.object(pipeline.prompts, "render", return_value="p"), \
                    mock.patch.object(f, "values", return_value={}), \
                    mock.patch.object(agent, "call", side_effect=limit):
                with self.assertRaises(Stop) as raised:
                    f.call(ctx, role="spec", model="m", prompt="x", schema={}, log_name="l", read_only=True)
            self.assertEqual(raised.exception.stage, "waiting")
            self.assertIn("usage limit (5-hour); resumes at 21:02", raised.exception.reason)
            self.assertTrue(ctx.st.resume_after.startswith("2026-11-28T21:02"))

    def test_run_issue_returns_while_waiting(self):
        with tempfile.TemporaryDirectory() as d:
            f = factory(d)
            f.cfg.project_for = lambda o, r: SimpleNamespace()
            rd = state.run_dir(Path(d), "o", "r", 1)
            st = RunState("o", "r", 1, stage="waiting")
            st.resume_after = (NOW + timedelta(hours=1)).isoformat()
            state.save(st, rd)
            with mock.patch.object(gh, "get_issue") as get:
                got = f.run_issue("o", "r", 1)
            get.assert_not_called()
            self.assertEqual(got.stage, "waiting")

    def test_circuit_ignores_waiting(self):
        c = pipeline.Circuit(2)
        c.record("a", RunState("o", "r", 1, stage="failed"))
        c.record("b", RunState("o", "r", 2, stage="waiting"))
        self.assertFalse(c.tripped)

    def test_graph_undoes_visit_on_waiting(self):
        def boom(f, ctx):
            raise Stop("waiting", "x")

        g = graph.Graph([graph.Node("a", boom, "script")], [graph.Edge("a", "ok", "END")], "a")
        f = SimpleNamespace(cfg=SimpleNamespace(limits=SimpleNamespace(max_node_visits=3, max_run_minutes=0)))
        with tempfile.TemporaryDirectory() as d:
            ctx = SimpleNamespace(st=RunState("o", "r", 1), rd=Path(d), entered_at=0.0)
            with self.assertRaises(Stop):
                g.run(f, ctx)
            self.assertEqual(ctx.st.visits["a"], 0)

    def test_watch_sleeps_until_reset(self):
        with tempfile.TemporaryDirectory() as d:
            f = factory(d)
            st = RunState("o", "r", 1, stage="waiting")
            st.resume_after = (NOW + timedelta(minutes=30)).isoformat()
            state.save(st, state.run_dir(Path(d), "o", "r", 1))
            with mock.patch.object(gh, "list_labeled", return_value=[(1, "t")]), \
                    mock.patch.object(f, "run_many") as many:
                self.assertTrue(f.watch(300, True))
            many.assert_not_called()

    def test_watch_sleep_length(self):
        with tempfile.TemporaryDirectory() as d:
            f = factory(d)
            st = RunState("o", "r", 1, stage="waiting")
            st.resume_after = (NOW + timedelta(minutes=30)).isoformat()
            state.save(st, state.run_dir(Path(d), "o", "r", 1))
            sleeps = []

            def stop_after(seconds):
                sleeps.append(seconds)
                raise KeyboardInterrupt

            with mock.patch.object(gh, "list_labeled", return_value=[(1, "t")]), \
                    mock.patch.object(pipeline.time, "sleep", side_effect=stop_after):
                f.watch(300, False)
            self.assertEqual(sleeps, [1800.0])

    def test_watch_for_stops_at_deadline(self):
        with tempfile.TemporaryDirectory() as d:
            f = factory(d)
            clock = [NOW]
            f.now = lambda: clock[0]
            sleeps = []

            def advance(seconds):
                sleeps.append(seconds)
                clock[0] += timedelta(seconds=seconds)

            with mock.patch.object(gh, "list_labeled", return_value=[]), \
                    mock.patch.object(f, "_follow_up"), \
                    mock.patch.object(pipeline.improve, "tick"), \
                    mock.patch.object(pipeline.time, "sleep", side_effect=advance):
                self.assertTrue(f.watch(120, False, for_minutes=5))
            self.assertEqual(sleeps, [120, 120])

    def test_watch_for_zero_has_no_deadline(self):
        with tempfile.TemporaryDirectory() as d:
            f = factory(d)
            sleeps = []

            def stop_after(seconds):
                sleeps.append(seconds)
                if len(sleeps) == 3:
                    raise KeyboardInterrupt

            with mock.patch.object(gh, "list_labeled", return_value=[]), \
                    mock.patch.object(f, "_follow_up"), \
                    mock.patch.object(pipeline.improve, "tick"), \
                    mock.patch.object(pipeline.time, "sleep", side_effect=stop_after):
                f.watch(120, False)
            self.assertEqual(sleeps, [120, 120, 120])

    def test_cli_waits_and_reruns(self):
        results = [RunState("o", "r", 1, stage="waiting")]
        results[0].resume_after = (NOW + timedelta(minutes=5)).isoformat()
        done = RunState("o", "r", 1, stage="done")
        fac = SimpleNamespace(now=lambda: NOW, run_many=mock.Mock(return_value=[done]))
        args = SimpleNamespace(no_wait=False, complexity=None, until=None)
        slept = []
        got = cli._wait_for_limits(fac, [("o", "r", 1)], results, args, sleep=slept.append)
        self.assertEqual(got[0].stage, "done")
        self.assertEqual(slept, [300.0])
        args.no_wait = True
        results = [RunState("o", "r", 1, stage="waiting")]
        results[0].resume_after = (NOW + timedelta(minutes=5)).isoformat()
        self.assertEqual(cli._wait_for_limits(fac, [("o", "r", 1)], results, args)[0].stage, "waiting")


def project(**kw):
    return Project(name="p", owner="o", repos=["r"], **kw)


class BranchingTests(unittest.TestCase):
    def plan(self, title, labels=(), has_develop=True, **kw):
        return branching.plan_branch(title, list(labels), 5, "slug", project(**kw), has_develop)

    def test_kinds(self):
        self.assertEqual(
            (self.plan("Add x").name, self.plan("Add x").base, self.plan("Add x").kind),
            ("feature/5-slug", "develop", "feature"),
        )
        bug = self.plan("[Bug] y")
        self.assertEqual((bug.name, bug.base), ("bugfix/5-slug", "develop"))
        self.assertEqual(self.plan("z", ["bug"]).kind, "bugfix")
        hot = self.plan("[Hotfix] y")
        self.assertEqual((hot.name, hot.base, hot.kind), ("hotfix/5-slug", "main", "hotfix"))

    def test_missing_develop(self):
        got = self.plan("Add x", has_develop=False)
        self.assertEqual((got.base, got.warning), ("main", "develop branch missing; using main"))

    def test_trunk(self):
        got = self.plan("Add x", branching="trunk")
        self.assertEqual((got.name, got.base), ("feature/5-slug", "main"))
        self.assertEqual(self.plan("[Bug] x", branching="trunk").base, "main")

    def test_companion_and_read_branch(self):
        self.assertEqual(branching.companion_branch("feature", "identity", 24, "s"), "feature/24-identity-s")
        self.assertEqual(branching.read_branch(project(), True), "develop")
        self.assertEqual(branching.read_branch(project(), False), "main")
        self.assertEqual(branching.read_branch(project(branching="trunk"), True), "main")

    def test_triage_footer_marker(self):
        issue = gh.Issue("o", "r", 7, "T", "x" * 60, [], "u", "OPEN")
        prs = [{"number": 9, "headRefName": "feature/x", "body": "Closes #7\n---\nshipped by bishop",
                "author": {"login": "u"}, "isDraft": False, "isCrossRepository": False, "mergeable": "MERGEABLE"}]
        self.assertEqual(triage.triage(issue, project(), prs, {}, trusted={"u"})[0], "go")
        prs[0]["body"] = "Closes #7"
        self.assertEqual(triage.triage(issue, project(), prs, {}, trusted={"u"})[0], "skipped")

    def test_hotfix_pr_note(self):
        from bishop import prbody
        body = prbody.render_issue_pr_body(
            impl_body="b", number=1, reqs=[], features=[], entries=[], outside=[], companion="",
            e2e_configured=True, footer="foot", hotfix=True,
        )
        self.assertTrue(body.endswith("After the merge, merge main back into develop (git flow hotfix)."))

    def test_ctx_base(self):
        ctx = Ctx(RunState("o", "r", 1), project(), Path("/x"))
        self.assertEqual(ctx.base, "main")
        ctx.st.base = "develop"
        self.assertEqual(ctx.base, "develop")


class E2ETests(unittest.TestCase):
    def proj(self):
        cfg = load_config(ROOT / "cloud" / "config.toml")
        return cfg, cfg.projects[0]

    def test_e2e_for_merge(self):
        _, p = self.proj()
        ui = e2e_for(p, "tsqr-ui")
        self.assertEqual((ui.api, ui.features_dir), ([], "e2e/features"))
        self.assertEqual(ui.env["E2E_UI"], "1")
        self.assertNotIn("BISHOP_DEPLOY_ENV", ui.env)
        self.assertEqual(ui.up, p.e2e.up)
        self.assertEqual(e2e_for(p, "tsqr-domain").enabled, False)

    def test_disabled_has_no_gates(self):
        cfg, p = self.proj()
        names = [g.name for g in cfg.gates_for(p, "tsqr-sdlc", Path("/nonexistent"))]
        self.assertFalse([n for n in names if n.startswith("e2e")])
        self.assertIn("e2e-api", [g.name for g in cfg.gates_for(p, "tsqr-communities")])
        self.assertEqual([g.name for g in cfg.gates_for(p, "tsqr-ui") if g.name.startswith("e2e")], ["e2e-ui"])

    def test_placeholders(self):
        _, p = self.proj()
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "TSQR.Communities.sln").write_text("")
            got = e2e_for(p, "tsqr-communities", Path(d))
            self.assertEqual(got.features_dir, "tests/TSQR.Communities.E2E/Features")
            self.assertIn("tests/TSQR.Communities.E2E", got.hint)
            (Path(d) / "TSQR.Communities.sln").unlink()
            (Path(d) / "Plain.slnx").write_text("")
            self.assertEqual(e2e_for(p, "x", Path(d)).features_dir, "tests/TSQR.Plain.E2E/Features")
        self.assertIn("{sln_name}", e2e_for(p, "x").features_dir)

    def test_repo_placeholder_and_env_var(self):
        from bishop.config import E2ECfg
        cfg = E2ECfg(api=["run {repo}"])
        self.assertEqual(e2e_gates(cfg)[0].run, ["run {repo}"])
        gate = Gate(name="e2e-api", run=["x"], cwd="e2e")
        env = gates.gate_env(gate, project(), Path("/rd"), "r", 1, Path("/wt"))
        self.assertEqual(env["BISHOP_E2E_REPO_ROOT"], "/wt")
        self.assertNotIn("BISHOP_E2E_REPO_ROOT", gates.gate_env(Gate("b", ["x"]), project(), Path("/rd"), "r", 1, Path("/wt")))

    def test_unknown_override_key(self):
        from bishop.config import _parse_e2e
        with self.assertRaisesRegex(ValueError, "project.e2e.repos.x.bogus"):
            _parse_e2e({"repos": {"x": {"bogus": 1}}})

    def test_support_globs_default(self):
        self.assertIn("*.sln", project().test_support_globs)


class SecurityTests(unittest.TestCase):
    def test_graph_has_node(self):
        g = graph.build({n: None for n, _, _ in graph.TOPOLOGY})
        self.assertEqual(g.validate(), [])
        self.assertEqual(g.next_node("review", "ok"), "security_review")
        self.assertEqual(g.next_node("security_review", "findings"), "converge")
        self.assertEqual(g.next_node("security_review", "ok"), "pr")
        self.assertIn("security_review", g.to_mermaid())

    def test_always_actionable(self):
        findings = [{"severity": "major"}, {"severity": "minor"}, {"severity": "nit"}]
        got = review.security_actionable(findings, ["blocker"])
        self.assertEqual([f["severity"] for f in got], ["major"])

    def run_node(self, findings, rounds=0):
        from bishop.stages import security
        f = factory(tempfile.mkdtemp())
        st = RunState("o", "r", 1)
        st.models = {"security": "opus"}
        st.security_round = rounds
        ctx = SimpleNamespace(st=st, writable=lambda: {}, base_for=lambda r: "main")
        data = {"verdict": "x", "summary": "s", "findings": findings}
        f.call = lambda *a, **k: SimpleNamespace(data=data)
        with mock.patch.object(security, "changed_files", return_value={"r": ["a.cs"]}):
            return st, security.run(f, ctx)

    def test_node_findings_and_exhaustion(self):
        major = {"severity": "major", "file": "a.cs", "line": 1, "title": "t", "detail": "d", "fix": "f"}
        st, label = self.run_node([major])
        self.assertEqual((label, st.findings_kind), ("findings", "security"))
        self.assertIn("bishop security review", st.pending_comments[0])
        _, label = self.run_node([{**major, "severity": "major"}], rounds=1)
        self.assertEqual(label, "ok")
        with self.assertRaisesRegex(Stop, "security review"):
            self.run_node([{**major, "severity": "blocker"}], rounds=1)
        _, label = self.run_node([])
        self.assertEqual(label, "ok")

    def test_deps_gate_logic(self):
        gate = Gate(name="deps", run=["x"], when="deps")
        self.assertTrue(gates.gate_applies(gate, set(), False, "none", ["src/App/App.csproj"], "specs"))
        self.assertTrue(gates.gate_applies(gate, set(), False, "none", ["requirements-dev.txt"], "specs"))
        self.assertFalse(gates.gate_applies(gate, set(), False, "none", ["src/a.cs", "README.md"], "specs"))

    def test_pr_body_security_section(self):
        from bishop import prbody
        sec = {"verdict": "approve", "findings": []}
        body = prbody.render_issue_pr_body(
            impl_body="b", number=1, reqs=[], features=[], entries=[], outside=[], companion="",
            e2e_configured=True, footer="foot", security=sec,
        )
        self.assertIn("## Security review", body)

    def test_schema_category(self):
        props = agent.SECURITY_SCHEMA["properties"]["findings"]["items"]["properties"]
        self.assertIn("authz", props["category"]["enum"])
        self.assertNotIn("category", agent.REVIEW_SCHEMA["properties"]["findings"]["items"]["properties"])


class NotifyTests(unittest.TestCase):
    def cfg(self, d, **kw):
        return SimpleNamespace(
            workdir=Path(d),
            notify=Notify(github_repo="lstbob/bishop", workflow="notify.yml", assignee="lstbob", **kw),
        )

    def test_body_and_title(self):
        body = notify.render_body(
            now=NOW, ref="o/r#1", issue_url="https://x/1", prs=["r#2"], why="because", detail="tail",
            run_folder="/rd", cost=1.5, next="do it",
        )
        for needle in ("**When:** 2026-11-28 20:00 EET", "**Where:** o/r#1 · https://x/1 · PRs: r#2",
                       "**Why:** because", "tail", "`/rd`", "$1.50", "**Next step:** do it"):
            self.assertIn(needle, body)
        title = notify.stop_title("o/r#1", "needs_human", "x" * 200)
        self.assertTrue(title.startswith("bishop: o/r#1 needs_human — "))
        self.assertLessEqual(len(title), 120)
        self.assertEqual(notify.next_step("failed", "o/r#1"), "Fix the cause, then run: bishop run o/r#1 --retry")
        self.assertEqual(
            notify.next_step("failed", "o/r#1", cloud=True),
            "Fix the cause, then add the label `bishop:retry` to continue from the last step.",
        )

    def test_gh_args_and_dedup(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = self.cfg(d, detail="full")
            proc = SimpleNamespace(returncode=0, stdout="", stderr="")
            with mock.patch.object(notify.shell, "run", return_value=proc) as run:
                self.assertTrue(notify.send(cfg, "failed", "T", "B" * 70000, now=NOW))
                self.assertFalse(notify.send(cfg, "failed", "T", "B", now=NOW + timedelta(hours=1)))
                self.assertTrue(notify.send(cfg, "failed", "T", "B", now=NOW + timedelta(hours=25)))
            args = run.call_args_list[0].args[0]
            self.assertEqual(args[:6], ["gh", "workflow", "run", "notify.yml", "-R", "lstbob/bishop"])
            self.assertIn("title=T", args)
            self.assertEqual(len(next(a for a in args if a.startswith("body="))), 5 + 60000)
            self.assertIn("assignee=lstbob", args)
            self.assertIn("labels=bishop-alert,failed", args)

    def test_failed_send_is_not_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = self.cfg(d)
            bad = SimpleNamespace(returncode=1, stdout="", stderr="nope")
            good = SimpleNamespace(returncode=0, stdout="", stderr="")
            with mock.patch.object(notify.shell, "run", side_effect=[bad, good]) as run:
                self.assertFalse(notify.send(cfg, "failed", "T", "B", now=NOW))
                self.assertTrue(notify.send(cfg, "failed", "T", "B", now=NOW))
            self.assertEqual(run.call_count, 2)

    def test_body_is_redacted(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = self.cfg(d, detail="full")
            good = SimpleNamespace(returncode=0, stdout="", stderr="")
            with mock.patch.object(notify.shell, "run", return_value=good) as run:
                notify.send(cfg, "failed", "T", "key ghp_" + "a" * 36, now=NOW)
            body = next(a for a in run.call_args.args[0] if a.startswith("body="))
            self.assertNotIn("ghp_", body)

    def test_event_filter_and_no_raise(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = self.cfg(d)
            with mock.patch.object(notify.shell, "run") as run:
                self.assertFalse(notify.send(cfg, "done", "T", "B", now=NOW))
            run.assert_not_called()
            with mock.patch.object(notify.shell, "run", side_effect=OSError("boom")):
                self.assertFalse(notify.send(cfg, "failed", "T2", "B", now=NOW))

    def test_command_hook_env(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = SimpleNamespace(workdir=Path(d), agent=SimpleNamespace(keep_env=[]), notify=Notify(command="cat", detail="full"))
            proc = SimpleNamespace(returncode=0, stdout="", stderr="")
            with mock.patch.object(notify.shell, "run", return_value=proc) as run:
                self.assertTrue(notify.send(cfg, "failed", "Title", "Body", now=NOW))
            kwargs = run.call_args.kwargs
            self.assertEqual(kwargs["input"], "Body")
            self.assertEqual(kwargs["env"]["BISHOP_NOTIFY_TITLE"], "Title")
            self.assertEqual(kwargs["env"]["BISHOP_NOTIFY_BODY"], "Body")

    def test_config_notify(self):
        cfg = load_config(ROOT / "cloud" / "config.toml")
        self.assertEqual((cfg.notify.github_repo, cfg.notify.assignee), ("lstbob/bishop", "lstbob"))

    def test_notify_on_stop(self):
        with tempfile.TemporaryDirectory() as d:
            f = factory(d)
            f.cfg.notify = Notify(command="cat")
            ctx = Ctx(RunState("o", "r", 4), project(), Path(d), spec_only=True)
            ctx.spec_only = False
            with mock.patch.object(gh, "edit_labels"), mock.patch.object(gh, "comment"), \
                    mock.patch.object(pipeline.notify, "send") as send:
                f._handle_stop(ctx, Stop("needs_human", "why"))
            send.assert_not_called()


class TsqrProjectFileTests(unittest.TestCase):
    def test_e2e_does_not_pin_a_deploy_env_file(self):
        import tomllib
        data = tomllib.loads((ROOT / "projects" / "tsqr.toml").read_text())
        e2e = data["project"][0]["e2e"] if isinstance(data["project"], list) else data["project"]["e2e"]
        self.assertNotIn("BISHOP_DEPLOY_ENV", e2e.get("env", {}))
        for name, repo in e2e["repos"].items():
            self.assertNotIn("BISHOP_DEPLOY_ENV", repo.get("env", {}), name)


class LimitsConfigTests(unittest.TestCase):
    def test_new_defaults(self):
        self.assertEqual(Limits().limit_fallback_wait_minutes, 60)
        self.assertEqual(Limits().max_security_rounds, 2)
        self.assertIn("security", load_config(ROOT / "bishop.example.toml").models.tiers["simple"])


class NotifyDetailTests(unittest.TestCase):
    def send(self, **kw):
        with tempfile.TemporaryDirectory() as d:
            cfg = SimpleNamespace(workdir=Path(d), agent=SimpleNamespace(keep_env=[]), notify=Notify(command="cat", **kw))
            proc = SimpleNamespace(returncode=0, stdout="", stderr="")
            with mock.patch.object(notify.shell, "run", return_value=proc) as run:
                notify.send(cfg, "failed", "Title ghp_" + "a" * 36, "Original body", now=NOW, ref="o/r#1")
            return run.call_args.kwargs

    def test_minimal_alert_has_no_original_text(self):
        kwargs = self.send()
        self.assertEqual(kwargs["env"]["BISHOP_NOTIFY_TITLE"], "bishop: failed o/r#1")
        self.assertNotIn("Original body", kwargs["input"])

    def test_full_alert_redacts_the_title(self):
        kwargs = self.send(detail="full")
        self.assertNotIn("ghp_", kwargs["env"]["BISHOP_NOTIFY_TITLE"])
        self.assertIn("Original body", kwargs["input"])


if __name__ == "__main__":
    unittest.main()


class SecurityModelFallbackTests(unittest.TestCase):
    def test_old_state_without_security_model_gets_the_tier_model(self):
        from types import SimpleNamespace
        from bishop.stages import security
        cfg = SimpleNamespace(model_for=lambda complexity, role: f"{complexity}-{role}")
        st = SimpleNamespace(models={"review": "opus"}, complexity="medium")
        self.assertEqual(security._model(SimpleNamespace(cfg=cfg), st), "medium-security")
        self.assertEqual(st.models["security"], "medium-security")

    def test_spec_model_table_covers_every_tier_role(self):
        import inspect
        from bishop.stages import spec
        self.assertIn("sorted(TIER_ROLES)", inspect.getsource(spec))

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import gates, gh, pipeline
from bishop.config import load_config
from bishop.graph import Stop
from bishop.state import RunState
from bishop.stages import ci, converge
from bishop.stages import gates as gate_stage
from tests.test_converge import Harness, entry

ROOT = Path(__file__).resolve().parent.parent
STACK_TAIL = "stack-up: no deploy .env at /x; set BISHOP_DEPLOY_ENV"


class InfraReasonTests(unittest.TestCase):
    def test_matches_infrastructure_lines(self):
        samples = [
            "Cannot connect to the Docker daemon at unix:///var/run/docker.sock",
            "Error response from daemon: toomanyrequests: You have reached your pull rate limit",
            "error NU1301: Unable to load the service index",
            "curl: (6) Could not resolve host: ghcr.io",
            "Response status code does not indicate success: 401 (Unauthorized).",
            "write /var/lib/docker: no space left on device",
        ]
        for line in samples:
            with self.subTest(line=line):
                self.assertEqual(gates.infra_reason("ok\n" + line + "\nend"), line)

    def test_ignores_product_failures(self):
        for text in ["error CS1002: ; expected", "Assert.Equal() Failure", "", None]:
            with self.subTest(text=text):
                self.assertEqual(gates.infra_reason(text), "")

    def test_project_patterns_extend_the_built_in_ones(self):
        self.assertEqual(gates.infra_reason(STACK_TAIL), "")
        self.assertEqual(gates.infra_reason(STACK_TAIL, extra=["^stack-up: "]), STACK_TAIL)

    def test_project_patterns_keep_the_built_in_ones(self):
        line = "Cannot connect to the Docker daemon at x"
        self.assertEqual(gates.infra_reason(line, extra=["^stack-up: "]), line)


class InfraHarness(Harness):
    def __init__(self, tmp, results):
        super().__init__(tmp, results)
        self.ctx.e2e = SimpleNamespace(infra_patterns=[])
        self.agent_calls = 0

    def patches(self):
        def agent(f, c, first, t, fi):
            self.agent_calls += 1
            return {"summary": "s", "next_steps": "n", "commit_subject": "Do it"}

        return super().patches() + [mock.patch.object(converge, "_agent", agent)]


class LoopInfraTests(unittest.TestCase):
    def test_infrastructure_failure_stops_without_fix_call(self):
        with tempfile.TemporaryDirectory() as d:
            h = InfraHarness(d, [entry("e2e-up", "Cannot connect to the Docker daemon at x")])
            with self.assertRaises(Stop) as caught:
                h.run()
        self.assertEqual(caught.exception.stage, "needs_human")
        self.assertIn("infrastructure failure", caught.exception.reason)
        self.assertEqual(h.agent_calls, 1)
        self.assertTrue(h.ctx.st.detail)

    def test_project_pattern_stops_an_e2e_gate(self):
        with tempfile.TemporaryDirectory() as d:
            h = InfraHarness(d, [entry("e2e-up", STACK_TAIL)])
            h.ctx.e2e.infra_patterns = ["^stack-up: "]
            with self.assertRaises(Stop) as caught:
                h.run()
        self.assertEqual(caught.exception.stage, "needs_human")
        self.assertIn("infrastructure failure", caught.exception.reason)
        self.assertEqual(h.agent_calls, 1)

    def test_project_pattern_does_not_apply_to_other_gates(self):
        with tempfile.TemporaryDirectory() as d:
            h = InfraHarness(d, [entry("unit", STACK_TAIL), None])
            h.ctx.e2e.infra_patterns = ["^stack-up: "]
            self.assertEqual(h.run(), "ok")
        self.assertEqual(h.agent_calls, 2)

    def test_product_failure_calls_the_fix_agent(self):
        with tempfile.TemporaryDirectory() as d:
            h = InfraHarness(d, [entry(tail="error CS1002"), None])
            self.assertEqual(h.run(), "ok")
        self.assertEqual(h.agent_calls, 2)


class PrepareEnvCommandTests(unittest.TestCase):
    def run_up(self, tmp, deploy_env, script):
        root = Path(tmp)
        (root / "rt").mkdir()
        if script is not None:
            path = root / "tsqr-deploy" / "e2e" / "ci-prepare.sh"
            path.parent.mkdir(parents=True)
            path.write_text(script)
            path.chmod(0o755)
        cfg = load_config(ROOT / "cloud" / "config.toml")
        cmd = cfg.e2e_for(cfg.projects[0], "tsqr-support").up[0]
        env = {
            **os.environ, "BISHOP_RUN_DIR": tmp, "BISHOP_RUN_ID": "t1",
            "RUNNER_TEMP": str(root / "rt"), "BISHOP_DEPLOY_ENV": deploy_env,
        }
        return subprocess.run(["bash", "-c", cmd], env=env, capture_output=True, text=True)

    def test_existing_env_file_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            existing = Path(d) / "existing.env"
            existing.write_text("A=1")
            done = self.run_up(d, str(existing), None)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stdout, "")

    def test_missing_env_file_is_prepared(self):
        script = '#!/bin/sh\necho "X=1" > "$2"\n'
        with tempfile.TemporaryDirectory() as d:
            done = self.run_up(d, str(Path(d) / "missing.env"), script)
            out = Path(d) / "rt" / "bishop-e2e-t1.env"
            self.assertEqual(done.returncode, 0)
            self.assertEqual(done.stdout, f"BISHOP_ENV BISHOP_DEPLOY_ENV={out}\n")
            self.assertTrue(out.exists())

    def test_failed_prepare_prints_no_env_line(self):
        with tempfile.TemporaryDirectory() as d:
            done = self.run_up(d, str(Path(d) / "missing.env"), "#!/bin/sh\nexit 1\n")
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("BISHOP_ENV", done.stdout)


class StartStackTests(unittest.TestCase):
    def run_stack(self, codes, retries, out="out", prefixes=("BISHOP_", "E2E_")):
        self.logs = []
        f = SimpleNamespace(
            cfg=SimpleNamespace(limits=SimpleNamespace(e2e_up_retries=retries)),
            _log=lambda st, msg: self.logs.append(msg),
            gate_base_env=lambda: {},
        )
        ctx = SimpleNamespace(
            st=RunState("o", "r", 1), rd=Path("/rd"), wt=Path("/wt"), e2e_wt=None, project=None, e2e_repo="",
            e2e=SimpleNamespace(up=["up"], down=[], timeout_sec=5, env_prefixes=list(prefixes)),
        )
        gate = SimpleNamespace(cwd="")
        calls = []

        def fake(cmd, cwd, timeout, env=None, base=None):
            calls.append(cmd)
            return codes[len(calls) - 1], out

        with mock.patch.object(gate_stage, "_ensure_needs"), \
                mock.patch.object(gate_stage, "_env", return_value={}), \
                mock.patch.object(gate_stage.shell, "run_shell", fake):
            self.extra, failure = gate_stage._start_stack(f, ctx, gate)
        return failure, calls

    def test_second_try_passes(self):
        failure, calls = self.run_stack([1, 0], 1)
        self.assertIsNone(failure)
        self.assertEqual(len(calls), 2)

    def test_two_failures(self):
        failure, calls = self.run_stack([1, 1], 1)
        self.assertEqual(failure["retried"], 1)
        self.assertEqual(len(calls), 2)

    def test_no_retry(self):
        failure, calls = self.run_stack([1, 0], 0)
        self.assertEqual(failure["retried"], 0)
        self.assertEqual(len(calls), 1)

    def test_allowed_env_names_reach_the_gates(self):
        out = "BISHOP_ENV TSQR_BASE_URL=http://127.0.0.1:5000\nBISHOP_ENV PATH=/tmp/evil\n"
        failure, _ = self.run_stack([0], 0, out=out, prefixes=("BISHOP_", "E2E_", "TSQR_"))
        self.assertIsNone(failure)
        self.assertEqual(self.extra, {"TSQR_BASE_URL": "http://127.0.0.1:5000"})
        self.assertEqual(len(self.logs), 1)
        self.assertIn("ignored BISHOP_ENV names PATH", self.logs[0])

    def test_no_log_when_every_env_name_is_allowed(self):
        failure, _ = self.run_stack([0], 0, out="BISHOP_ENV BISHOP_DEPLOY_ENV=/x\n")
        self.assertIsNone(failure)
        self.assertEqual(self.extra, {"BISHOP_DEPLOY_ENV": "/x"})
        self.assertEqual(self.logs, [])


class CiRerunTests(unittest.TestCase):
    def setup(self, reruns=0):
        st = RunState("o", "r", 1)
        st.prs = {"r": 4}
        st.ci_reruns = reruns
        ctx = SimpleNamespace(st=st, rd=Path("/rd"), branch_for=lambda repo: "b")
        limits = SimpleNamespace(
            max_ci_rounds=2, max_ci_reruns=1, ci_poll_sec=0, ci_appear_grace_sec=0, ci_timeout_sec=100,
        )
        f = SimpleNamespace(cfg=SimpleNamespace(limits=limits), _log=lambda st, msg: None)
        return f, ctx

    def run_ci(self, reruns, logs, summaries):
        f, ctx = self.setup(reruns)
        with mock.patch.object(ci.gh, "pr_checks", return_value=[]), \
                mock.patch.object(ci.gh, "checks_summary", side_effect=summaries), \
                mock.patch.object(ci.gh, "failed_run_logs", return_value=logs), \
                mock.patch.object(ci.gh, "rerun_failed", return_value=1) as rerun, \
                mock.patch.object(ci.state, "save"), \
                mock.patch.object(ci.time, "sleep"):
            return ci.run(f, ctx), rerun, ctx.st

    def test_infrastructure_failure_reruns(self):
        result, rerun, st = self.run_ci(0, "toomanyrequests: slow down", ["fail", "pass"])
        self.assertEqual(result, "ok")
        self.assertEqual(rerun.call_count, 1)
        self.assertEqual(st.ci_reruns, 1)

    def test_product_failure_does_not_rerun(self):
        result, rerun, _ = self.run_ci(0, "error CS1002", ["fail"])
        self.assertEqual(result, "failed")
        rerun.assert_not_called()

    def run_resumed(self, resumed, completed):
        f, ctx = self.setup(0)
        ctx.st.history.append({"at": resumed, "stage": "pr_open", "note": ci.state.RESUMED_BY_USER})
        checks = [{"bucket": "fail", "completedAt": completed}]
        with mock.patch.object(ci.gh, "pr_checks", return_value=checks), \
                mock.patch.object(ci.gh, "checks_summary", side_effect=["fail", "pass"]), \
                mock.patch.object(ci.gh, "failed_run_logs", return_value="error CS1002"), \
                mock.patch.object(ci.gh, "rerun_failed", return_value=1) as rerun, \
                mock.patch.object(ci.state, "save"), \
                mock.patch.object(ci.time, "sleep"):
            return ci.run(f, ctx), rerun

    def test_failure_older_than_the_resume_reruns(self):
        result, rerun = self.run_resumed("2026-12-02T19:37:13+00:00", "2026-12-01T22:41:00Z")
        self.assertEqual(result, "ok")
        self.assertEqual(rerun.call_count, 1)

    def test_failure_after_the_resume_goes_to_the_fix(self):
        result, rerun = self.run_resumed("2026-12-02T19:37:13+00:00", "2026-12-02T19:45:00Z")
        self.assertEqual(result, "failed")
        rerun.assert_not_called()

    def test_fix_returns_when_ci_does_not_fail(self):
        f, ctx = self.setup(0)
        with mock.patch.object(ci.gh, "pr_checks", return_value=[]), \
                mock.patch.object(ci.gh, "checks_summary", return_value="pending"), \
                mock.patch.object(ci.converge, "loop") as loop:
            self.assertEqual(ci.fix(f, ctx), "ok")
        loop.assert_not_called()
        self.assertEqual(ctx.st.ci_round, 0)

    def test_rerun_budget_used(self):
        result, rerun, _ = self.run_ci(1, "toomanyrequests: slow down", ["fail"])
        self.assertEqual(result, "failed")
        rerun.assert_not_called()


class RerunFailedTests(unittest.TestCase):
    def test_reruns_failed_runs_only(self):
        listing = '[{"databaseId": 7, "conclusion": "failure"}, {"databaseId": 8, "conclusion": "success"}]'
        with mock.patch.object(gh, "_gh", side_effect=[listing, ""]) as call:
            self.assertEqual(gh.rerun_failed("o", "r", "b"), 1)
        self.assertEqual(call.call_count, 2)
        self.assertEqual(call.call_args[0][0], ["run", "rerun", "7", "-R", "o/r", "--failed"])


class StopCommentTests(unittest.TestCase):
    def test_detail_fence_lines_replaced(self):
        fence = "`" * 3
        st = RunState("o", "r", 1)
        st.detail = f"line1\n{fence}\nline3"
        ctx = SimpleNamespace(st=st, rd=Path("/rd"))
        f = pipeline.Factory(SimpleNamespace(workdir=Path("/w")), log=lambda m: None)
        text = f._stop_comment(ctx, "short")
        self.assertIn("Output of the failed step", text)
        self.assertIn("line1\n'''\nline3", text)
        self.assertEqual(text.count(fence), 2)


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import gates, gh, pipeline
from bishop.graph import Stop
from bishop.state import RunState
from bishop.stages import ci, converge
from bishop.stages import gates as gate_stage
from tests.test_converge import Harness, entry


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


class InfraHarness(Harness):
    def __init__(self, tmp, results):
        super().__init__(tmp, results)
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

    def test_product_failure_calls_the_fix_agent(self):
        with tempfile.TemporaryDirectory() as d:
            h = InfraHarness(d, [entry(tail="error CS1002"), None])
            self.assertEqual(h.run(), "ok")
        self.assertEqual(h.agent_calls, 2)


class StartStackTests(unittest.TestCase):
    def run_stack(self, codes, retries):
        f = SimpleNamespace(
            cfg=SimpleNamespace(limits=SimpleNamespace(e2e_up_retries=retries)), _log=lambda st, msg: None,
        )
        ctx = SimpleNamespace(
            st=RunState("o", "r", 1), rd=Path("/rd"), wt=Path("/wt"), e2e_wt=None, project=None, e2e_repo="",
            e2e=SimpleNamespace(up=["up"], down=[], timeout_sec=5),
        )
        gate = SimpleNamespace(cwd="")
        calls = []

        def fake(cmd, cwd, timeout, env=None):
            calls.append(cmd)
            return codes[len(calls) - 1], "out"

        with mock.patch.object(gate_stage, "_ensure_needs"), \
                mock.patch.object(gate_stage, "_env", return_value={}), \
                mock.patch.object(gate_stage.shell, "run_shell", fake):
            _, failure = gate_stage._start_stack(f, ctx, gate)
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

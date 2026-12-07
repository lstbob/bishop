import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop.graph import Stop
from bishop.stages import ci
from bishop.state import RunState


def setup(no_checks_repos):
    st = RunState("o", "r", 1)
    st.prs = {"r": 4}
    project = SimpleNamespace(no_checks_repos=no_checks_repos)
    ctx = SimpleNamespace(st=st, rd=Path("/rd"), branch_for=lambda repo: "b", project=project)
    limits = SimpleNamespace(
        max_ci_rounds=2, max_ci_reruns=1, ci_poll_sec=0, ci_appear_grace_sec=0, ci_timeout_sec=100,
    )
    f = SimpleNamespace(cfg=SimpleNamespace(limits=limits), _log=lambda st, msg: None)
    return f, ctx


class CiNoChecksTests(unittest.TestCase):
    def run_ci(self, no_checks_repos, summaries):
        f, ctx = setup(no_checks_repos)
        with mock.patch.object(ci.gh, "pr_checks", return_value=[]), \
                mock.patch.object(ci.gh, "checks_summary", side_effect=summaries), \
                mock.patch.object(ci.state, "save"), \
                mock.patch.object(ci.time, "sleep"):
            return ci.run(f, ctx)

    def test_unlisted_repo_without_checks_stops_the_run(self):
        with self.assertRaises(Stop) as caught:
            self.run_ci([], ["none", "none"])
        self.assertEqual(caught.exception.stage, "needs_human")
        self.assertIn("no CI checks appeared for the PR in r", caught.exception.reason)
        self.assertIn("no_checks_repos", caught.exception.reason)

    def test_listed_repo_without_checks_passes(self):
        self.assertEqual(self.run_ci(["r"], ["none", "none"]), "ok")

    def test_repo_with_passing_checks_passes(self):
        self.assertEqual(self.run_ci([], ["pass"]), "ok")


if __name__ == "__main__":
    unittest.main()


class CiFixStaleTests(unittest.TestCase):
    def test_failed_checks_older_than_the_resume_do_not_call_the_agent(self):
        f, ctx = setup([])
        ctx.st.advance("pr_open")
        ctx.st.advance("pr_open", ci.state.RESUMED_BY_USER)
        checks = [{"bucket": "fail", "completedAt": "2020-01-01T00:00:00Z", "name": "e2e"}]
        with mock.patch.object(ci.gh, "pr_checks", return_value=checks), \
                mock.patch.object(ci.converge, "loop") as loop:
            self.assertEqual(ci.fix(f, ctx), "ok")
        loop.assert_not_called()
        self.assertEqual(ctx.st.ci_round, 0)

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import gh
from bishop.graph import Stop
from bishop.pipeline import Ctx
from bishop.stages import triage, workspace
from bishop.state import RunState
from tests.test_sync import Env, git
from tests.test_v04 import factory, project


def log_factory():
    logs = []
    return SimpleNamespace(_log=lambda st, m: logs.append(m), cfg=SimpleNamespace()), logs


class BaseMergeAtStartTests(unittest.TestCase):
    def test_a_resumed_run_merges_the_new_base(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            env.feature_commit()
            env.base_commit("c.txt", "base\n")
            ctx = env.ctx(node="review", tests_commit={"r": "old"}, gates=[{"gate": "unit"}])
            f, logs = log_factory()
            with mock.patch.object(workspace.state, "save"):
                workspace.adopt_remote_commits(f, ctx)
            self.assertTrue((env.wt / "c.txt").exists())
            self.assertEqual(ctx.st.gates, [])
            self.assertEqual(ctx.st.tests_commit, {"r": git(env.wt, "rev-parse", "HEAD")})
            self.assertIn("merging origin/develop into r", logs)

    def test_the_sync_node_merges_the_base_itself(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            env.feature_commit()
            env.base_commit("c.txt", "base\n")
            ctx = env.ctx(node="sync", gates=[{"gate": "unit"}])
            f, _ = log_factory()
            workspace.adopt_remote_commits(f, ctx)
            self.assertFalse((env.wt / "c.txt").exists())
            self.assertEqual(ctx.st.gates, [{"gate": "unit"}])

    def test_no_merge_when_the_base_did_not_move(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            env.feature_commit()
            before = git(env.wt, "rev-parse", "HEAD")
            ctx = env.ctx(node="converge", gates=[{"gate": "unit"}])
            f, _ = log_factory()
            workspace.adopt_remote_commits(f, ctx)
            self.assertEqual(git(env.wt, "rev-parse", "HEAD"), before)
            self.assertEqual(ctx.st.gates, [{"gate": "unit"}])


class BlockedOnResumeTests(unittest.TestCase):
    def ctx(self, body):
        return SimpleNamespace(st=RunState("o", "r", 67), issue=SimpleNamespace(body=body))

    def test_an_open_blocker_stops_the_run_as_waiting(self):
        with mock.patch.object(gh, "issue_state", return_value="OPEN"):
            with self.assertRaises(Stop) as caught:
                triage.check_blocked(self.ctx("Blocked by #113\n\nDetails."))
        self.assertEqual((caught.exception.stage, caught.exception.reason), ("waiting", "blocked by #113"))

    def test_a_closed_blocker_lets_the_run_continue(self):
        with mock.patch.object(gh, "issue_state", return_value="CLOSED"):
            triage.check_blocked(self.ctx("Depends on o/x#5\n"))

    def test_a_blocked_stop_keeps_the_trigger_label(self):
        with tempfile.TemporaryDirectory() as d:
            f = factory(d)
            ctx = Ctx(RunState("o", "r", 67), project(), Path(d))
            with mock.patch.object(gh, "edit_labels") as edit, mock.patch.object(gh, "comment"):
                f._handle_stop(ctx, Stop("waiting", "blocked by #113"))
            edit.assert_called_once_with("o", "r", 67, ["bishop"], ["bishop:in-progress"])


if __name__ == "__main__":
    unittest.main()

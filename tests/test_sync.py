import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import gh, gitops
from bishop.config import Limits
from bishop.graph import Stop
from bishop.stages import sync
from bishop.state import RunState


def git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


class Env:
    def __init__(self, tmp):
        root = Path(tmp)
        self.bare = root / "origin.git"
        subprocess.run(["git", "init", "--bare", "-b", "develop", str(self.bare)], check=True, capture_output=True)
        self.other = root / "other"
        subprocess.run(["git", "clone", str(self.bare), str(self.other)], check=True, capture_output=True)
        (self.other / "a.txt").write_text("one\n")
        git(self.other, "add", "-A")
        git(self.other, "commit", "-m", "init")
        git(self.other, "push", "origin", "HEAD:develop")
        self.wt = root / "wt"
        subprocess.run(["git", "clone", str(self.bare), str(self.wt)], check=True, capture_output=True)
        git(self.wt, "checkout", "-b", "feature/1-x")
        self.root = root

    def feature_commit(self, name="b.txt", text="b\n"):
        (self.wt / name).write_text(text)
        git(self.wt, "add", "-A")
        git(self.wt, "commit", "-m", "feature")

    def base_commit(self, name, text):
        (self.other / name).write_text(text)
        git(self.other, "add", "-A")
        git(self.other, "commit", "-m", "base")
        git(self.other, "push", "origin", "HEAD:develop")

    def ctx(self, **state):
        st = RunState("o", "r", 1)
        st.prs = {"r": 5}
        st.models = {"fix": "sonnet"}
        for key, value in state.items():
            setattr(st, key, value)
        return SimpleNamespace(
            st=st, writable=lambda: {"r": self.wt}, base_for=lambda r: "develop",
            branch_for=lambda r: "feature/1-x", rd=self.root, project=SimpleNamespace(
                max_diff_lines=0, review_defaults=True, review_paths=[], test_support_globs=[],
            ),
        )


def factory(call=None):
    return SimpleNamespace(
        cfg=SimpleNamespace(limits=Limits(), commit_trailer="T"), _log=lambda st, m: None, call=call,
    )


class SyncTests(unittest.TestCase):
    def patches(self):
        return [
            mock.patch.object(sync.gate_stage, "gate_pass", return_value=([], None)),
            mock.patch.object(sync.state, "save", lambda st, rd: None),
            mock.patch.object(gitops, "push"),
            mock.patch.object(gh, "comment"),
        ]

    def run_sync(self, f, ctx):
        started = [p.start() for p in self.patches()]
        self.addCleanup(mock.patch.stopall)
        return sync.run(f, ctx), started

    def test_base_already_contained(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            env.feature_commit()
            result, (_, _, push, _) = self.run_sync(factory(), env.ctx())
            self.assertEqual(result, "ok")
            push.assert_not_called()

    def test_clean_merge(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            env.feature_commit()
            env.base_commit("c.txt", "c\n")
            ctx = env.ctx(tests_commit={"r": "old"})
            result, (_, _, push, comment) = self.run_sync(factory(), ctx)
            self.assertEqual(result, "updated")
            push.assert_called_once_with(env.wt, "feature/1-x")
            comment.assert_called_once()
            self.assertEqual(ctx.st.tests_commit["r"], git(env.wt, "rev-parse", "HEAD"))
            self.assertTrue((env.wt / "c.txt").exists())

    def conflict(self, env):
        env.feature_commit("a.txt", "feature\n")
        env.base_commit("a.txt", "base\n")

    def test_conflict_resolved(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            self.conflict(env)

            def call(ctx, **kwargs):
                (env.wt / "a.txt").write_text("both\n")
                return SimpleNamespace(data={"status": "done"})

            f = factory(mock.Mock(side_effect=call))
            result, _ = self.run_sync(f, env.ctx())
            self.assertEqual(result, "updated")
            self.assertEqual((env.wt / "a.txt").read_text(), "both\n")

    def test_conflict_left(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            self.conflict(env)
            f = factory(mock.Mock(return_value=SimpleNamespace(data={"status": "done"})))
            with self.assertRaises(Stop) as caught:
                self.run_sync(f, env.ctx())
            self.assertEqual(caught.exception.stage, "needs_human")
            self.assertIn("a.txt", caught.exception.reason)

    def test_round_limit(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            env.feature_commit()
            env.base_commit("c.txt", "c\n")
            with self.assertRaises(Stop) as caught:
                self.run_sync(factory(), env.ctx(sync_round=3))
            self.assertEqual(caught.exception.stage, "needs_human")


if __name__ == "__main__":
    unittest.main()

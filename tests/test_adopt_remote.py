import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bishop import gitops
from bishop.graph import Stop
from bishop.stages import workspace
from bishop.state import RunState


def git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


def commit(cwd, name, text, message):
    (Path(cwd) / name).write_text(text)
    git(cwd, "add", "-A")
    git(cwd, "commit", "-m", message)


class Env:
    def __init__(self, tmp):
        root = Path(tmp)
        self.bare = root / "origin.git"
        subprocess.run(["git", "init", "--bare", "-b", "feat", str(self.bare)], check=True, capture_output=True)
        self.wt = root / "wt"
        self.person = root / "person"
        subprocess.run(["git", "clone", str(self.bare), str(self.wt)], check=True, capture_output=True)
        git(self.wt, "checkout", "-b", "feat")
        git(self.wt, "config", "user.email", "t@t")
        git(self.wt, "config", "user.name", "t")
        commit(self.wt, "a.txt", "one\n", "start")
        git(self.wt, "push", "-u", "origin", "feat")
        subprocess.run(["git", "clone", "-b", "feat", str(self.bare), str(self.person)], check=True, capture_output=True)

    def person_pushes(self, name="b.txt", text="person\n"):
        commit(self.person, name, text, "fix by a person")
        git(self.person, "push", "origin", "feat")

    def head(self, cwd=None):
        return git(cwd or self.wt, "rev-parse", "HEAD")


class AdoptRemoteTests(unittest.TestCase):
    def test_no_new_remote_commits(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            commit(env.wt, "c.txt", "local\n", "local only")
            self.assertEqual(gitops.adopt_remote(env.wt, "feat"), "none")

    def test_fast_forward_to_the_person_commit(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            env.person_pushes()
            self.assertEqual(gitops.adopt_remote(env.wt, "feat"), "updated")
            self.assertEqual(env.head(), env.head(env.person))

    def test_merge_when_both_sides_have_commits(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            env.person_pushes()
            commit(env.wt, "c.txt", "local\n", "local only")
            self.assertEqual(gitops.adopt_remote(env.wt, "feat"), "updated")
            self.assertTrue((env.wt / "b.txt").exists())
            self.assertTrue((env.wt / "c.txt").exists())

    def test_conflict_aborts_the_merge(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            env.person_pushes("a.txt", "person\n")
            commit(env.wt, "a.txt", "local\n", "local change")
            before = env.head()
            self.assertEqual(gitops.adopt_remote(env.wt, "feat"), "conflict")
            self.assertEqual(env.head(), before)
            self.assertEqual(git(env.wt, "status", "--porcelain"), "")

    def test_missing_remote_branch(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            self.assertEqual(gitops.adopt_remote(env.wt, "no-such-branch"), "none")


class AdoptRemoteCommitsTests(unittest.TestCase):
    def ctx(self, env, d):
        st = RunState("o", "r", 1)
        st.branch = "feat"
        st.gates = [{"gate": "e2e-api", "cmd": "c", "code": 1, "tail": "", "seconds": 1}]
        st.tests_commit = {"r": "old"}
        return SimpleNamespace(
            st=st, rd=Path(d), writable=lambda: {"r": env.wt}, branch_for=lambda repo: "feat",
            base_for=lambda repo: "feat",
        )

    def test_new_commits_clear_the_gates_and_move_the_tests_commit(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            env.person_pushes()
            ctx = self.ctx(env, d)
            logs = []
            workspace.adopt_remote_commits(SimpleNamespace(_log=lambda st, m: logs.append(m)), ctx)
            self.assertEqual(ctx.st.gates, [])
            self.assertEqual(ctx.st.tests_commit, {"r": env.head()})
            self.assertEqual(logs, ["took the new commits from the remote branch into r"])

    def test_no_new_commits_keeps_the_state(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            ctx = self.ctx(env, d)
            workspace.adopt_remote_commits(SimpleNamespace(_log=lambda st, m: None), ctx)
            self.assertEqual(len(ctx.st.gates), 1)
            self.assertEqual(ctx.st.tests_commit, {"r": "old"})

    def test_conflict_stops_for_a_person(self):
        with tempfile.TemporaryDirectory() as d:
            env = Env(d)
            env.person_pushes("a.txt", "person\n")
            commit(env.wt, "a.txt", "local\n", "local change")
            with self.assertRaises(Stop) as caught:
                workspace.adopt_remote_commits(SimpleNamespace(_log=lambda st, m: None), self.ctx(env, d))
        self.assertEqual(caught.exception.reason, "the commits on origin/feat conflict with the run in r")


if __name__ == "__main__":
    unittest.main()

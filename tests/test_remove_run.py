import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bishop import gitops, state
from bishop.state import RunState
from tests.test_limits import make_factory


def git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class RemoveRunTest(unittest.TestCase):
    def test_deletes_the_run_branch_in_the_mirror(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            origin = root / "origin"
            origin.mkdir()
            git("init", "-q", "-b", "develop", cwd=origin)
            git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "base", cwd=origin)
            f = make_factory(root / "work")
            mirror = gitops.mirror_path(f.cfg.workdir, "o", "r")
            mirror.parent.mkdir(parents=True)
            git("clone", "-q", str(origin), str(mirror))
            rd = state.run_dir(f.cfg.workdir, "o", "r", 7)
            gitops.add_worktree(mirror, rd / "r", "feature/7-x", "develop")
            git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "old", cwd=rd / "r")
            st = RunState("o", "r", 7)
            st.branch = "feature/7-x"
            state.save(st, rd)
            project = SimpleNamespace(e2e=SimpleNamespace(repo=""), context_repos=[], repos=["r"])
            f._remove_run("o", "r", 7, project)
            self.assertFalse(rd.exists())
            self.assertEqual(git("branch", "--list", "feature/7-x", cwd=mirror).strip(), "")
            gitops.add_worktree(mirror, rd / "r", "feature/7-x", "develop")
            self.assertEqual(git("log", "--format=%s", "-1", cwd=rd / "r").strip(), "base")


if __name__ == "__main__":
    unittest.main()

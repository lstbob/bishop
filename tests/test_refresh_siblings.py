import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import gitops
from bishop.stages import gates as gate_stage, workspace


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(cwd: Path, message: str) -> None:
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", message, cwd=cwd)


class RefreshSiblingsTest(unittest.TestCase):
    def test_existing_copy_moves_to_the_newest_base(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            origin = root / "origin"
            origin.mkdir()
            git("init", "-q", "-b", "develop", cwd=origin)
            commit(origin, "old")
            workdir = root / "work"
            mirror = gitops.mirror_path(workdir, "o", "s")
            mirror.parent.mkdir(parents=True)
            git("clone", "-q", str(origin), str(mirror), cwd=root)
            rd = root / "run"
            gitops.add_detached(mirror, rd / "s", "develop")
            commit(origin, "new")
            project = SimpleNamespace(
                repos=["r", "s"], branching="gitflow", develop_branch="develop", default_branch="main",
            )
            ctx = SimpleNamespace(st=SimpleNamespace(repo="r", owner="o"), e2e_repo="", rd=rd, project=project)
            f = SimpleNamespace(cfg=SimpleNamespace(workdir=workdir))
            with mock.patch.object(gitops, "sanitize"):
                gate_stage._ensure_needs(f, ctx, SimpleNamespace(needs_repos=["*"]))
            self.assertEqual(git("log", "--format=%s", "-1", cwd=rd / "s"), "new")
            self.assertFalse((rd / "r").exists())


class RefreshContextTest(unittest.TestCase):
    def test_a_resumed_run_moves_its_context_copy_to_the_newest_base(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            origin = root / "origin"
            origin.mkdir()
            git("init", "-q", "-b", "develop", cwd=origin)
            commit(origin, "old")
            workdir = root / "work"
            mirror = gitops.mirror_path(workdir, "o", "deploy")
            mirror.parent.mkdir(parents=True)
            git("clone", "-q", str(origin), str(mirror), cwd=root)
            rd = root / "run"
            gitops.add_detached(mirror, rd / "deploy", "develop")
            commit(origin, "new")
            project = SimpleNamespace(context_repos=["r", "deploy"], develop_branch="develop", branching="gitflow",
                                      default_branch="main", context_files=[])
            ctx = SimpleNamespace(st=SimpleNamespace(repo="r", owner="o"), e2e_repo="", rd=rd, project=project)
            f = SimpleNamespace(cfg=SimpleNamespace(workdir=workdir))
            with mock.patch.object(gitops, "sanitize"):
                workspace.refresh_context(f, ctx)
            self.assertEqual(git("log", "--format=%s", "-1", cwd=rd / "deploy"), "new")
            self.assertFalse((rd / "r").exists())


if __name__ == "__main__":
    unittest.main()

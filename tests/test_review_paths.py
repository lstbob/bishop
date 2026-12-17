import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bishop import mergegate
from bishop.config import Project
from bishop.state import RunState


def git(wt: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(wt), *args], check=True, capture_output=True)


class MergeHeldTest(unittest.TestCase):
    def test_merge_held(self):
        with tempfile.TemporaryDirectory() as d:
            wt = Path(d)
            git(wt, "init", "-q", "-b", "develop")
            git(wt, "config", "user.email", "t@t")
            git(wt, "config", "user.name", "t")
            (wt / "README.md").write_text("x")
            git(wt, "add", "-A")
            git(wt, "commit", "-qm", "base")
            git(wt, "update-ref", "refs/remotes/origin/develop", "HEAD")
            (wt / ".github" / "workflows").mkdir(parents=True)
            (wt / ".github" / "workflows" / "ci.yml").write_text("on: push")
            (wt / "src").mkdir()
            (wt / "src" / "a.py").write_text("x = 1")
            git(wt, "add", "-A")
            git(wt, "commit", "-qm", "change")
            ctx = SimpleNamespace(
                writable=lambda: {"r": wt}, base_for=lambda repo: "develop", st=RunState("o", "r", 1),
                project=Project("p", "o", ["r"], review_defaults=False, review_paths=[".github/**"]),
            )
            self.assertEqual(mergegate.merge_held(ctx), ["r/.github/workflows/ci.yml"])
            ctx.project.review_paths = []
            self.assertEqual(mergegate.merge_held(ctx), [])


if __name__ == "__main__":
    unittest.main()

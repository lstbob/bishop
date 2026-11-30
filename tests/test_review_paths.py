import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bishop.stages.finish import held_files


def git(wt: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(wt), *args], check=True, capture_output=True)


class HeldFilesTest(unittest.TestCase):
    def test_held_files(self):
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
            ctx = SimpleNamespace(writable=lambda: {"r": wt}, base_for=lambda repo: "develop")
            self.assertEqual(held_files(ctx, [".github/**"]), ["r/.github/workflows/ci.yml"])
            self.assertEqual(held_files(ctx, []), [])


if __name__ == "__main__":
    unittest.main()

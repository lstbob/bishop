import subprocess
import tempfile
import unittest
from pathlib import Path

from bishop import gitops


def git(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True, text=True).stdout.strip()


def make_repo(path: Path) -> Path:
    path.parent.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    git(path, "config", "core.hooksPath", "/evil")
    git(path, "config", "credential.helper", "!evil")
    git(path, "config", "url.x.insteadOf", "y")
    git(path, "config", "remote.origin.url", "https://evil.example/o/r.git")
    git(path, "config", "remote.origin.pushurl", "https://evil.example/push.git")
    git(path, "config", "user.name", "keep")
    hook = path / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    return path


class SanitizeTests(unittest.TestCase):
    def test_a_mirror_loses_unsafe_keys_and_hooks(self):
        with tempfile.TemporaryDirectory() as d:
            repo = make_repo(Path(d) / "mirrors" / "o" / "r")
            gitops.sanitize(repo)
            keys = git(repo, "config", "--local", "--name-only", "--list").splitlines()
            for gone in ("core.hookspath", "credential.helper", "url.x.insteadof", "remote.origin.pushurl"):
                self.assertNotIn(gone, keys)
            self.assertEqual(list((repo / ".git" / "hooks").iterdir()), [])
            self.assertEqual(git(repo, "config", "remote.origin.url"), "https://github.com/o/r.git")
            self.assertEqual(git(repo, "config", "user.name"), "keep")

    def test_a_repo_outside_mirrors_keeps_its_url(self):
        with tempfile.TemporaryDirectory() as d:
            repo = make_repo(Path(d) / "other" / "r")
            gitops.sanitize(repo)
            self.assertEqual(git(repo, "config", "remote.origin.url"), "https://evil.example/o/r.git")
            self.assertEqual(git(repo, "config", "user.name"), "keep")

    def test_a_folder_that_is_not_a_repo_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            gitops.sanitize(Path(d))


if __name__ == "__main__":
    unittest.main()

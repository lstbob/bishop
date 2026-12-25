import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import gitops
from bishop.config import load_config, split_context_file
from bishop.graph import Stop
from bishop.stages import workspace

ROOT = Path(__file__).resolve().parent.parent


def git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=cwd, check=True, capture_output=True)


def write_rules(origin: Path, text: str) -> None:
    (origin / "docs").mkdir(exist_ok=True)
    (origin / "docs" / "RULES.md").write_text(text)
    git("add", "-A", cwd=origin)
    git("commit", "-q", "-m", "rules", cwd=origin)


class CopyContextFilesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.origin = self.root / "origin"
        self.origin.mkdir()
        git("init", "-q", "-b", "develop", cwd=self.origin)
        write_rules(self.origin, "old rules")
        self.workdir = self.root / "work"
        mirror = gitops.mirror_path(self.workdir, "o", "sdlc")
        mirror.parent.mkdir(parents=True)
        git("clone", "-q", str(self.origin), str(mirror), cwd=self.root)
        self.rd = self.root / "run"
        self.rd.mkdir()
        patcher = mock.patch.object(gitops, "sanitize")
        patcher.start()
        self.addCleanup(patcher.stop)

    def refresh(self, *files: str, repo: str = "api") -> None:
        project = SimpleNamespace(
            context_repos=["sdlc"], context_files=list(files), branching="gitflow",
            develop_branch="develop", default_branch="main",
        )
        ctx = SimpleNamespace(st=SimpleNamespace(repo=repo, owner="o"), e2e_repo="", rd=self.rd, project=project)
        workspace.refresh_context(SimpleNamespace(cfg=SimpleNamespace(workdir=self.workdir)), ctx)

    def test_a_repo_file_is_copied_and_refreshed(self):
        self.refresh("sdlc:docs/RULES.md")
        self.assertEqual((self.rd / "RULES.md").read_text(), "old rules")
        write_rules(self.origin, "new rules")
        self.refresh("sdlc:docs/RULES.md")
        self.assertEqual((self.rd / "RULES.md").read_text(), "new rules")

    def test_a_run_in_the_context_repo_itself_gets_the_file(self):
        self.refresh("sdlc:docs/RULES.md", repo="sdlc")
        self.assertEqual((self.rd / "RULES.md").read_text(), "old rules")

    def test_a_missing_repo_file_stops_the_run(self):
        for path in ("CLAUDE.md", "docs"):
            with self.subTest(path=path), self.assertRaises(Stop) as caught:
                self.refresh(f"sdlc:{path}")
            self.assertEqual(caught.exception.stage, "needs_human")
            self.assertIn(f"{path} does not exist in sdlc on develop", caught.exception.reason)

    def test_a_local_file_is_copied(self):
        (self.root / "LOCAL.md").write_text("local rules")
        self.refresh(str(self.root / "LOCAL.md"))
        self.assertEqual((self.rd / "LOCAL.md").read_text(), "local rules")

    def test_a_missing_local_file_stops_the_run(self):
        with self.assertRaises(Stop) as caught:
            self.refresh(str(self.root / "gone.md"))
        self.assertEqual(caught.exception.stage, "needs_human")


class ContextFileConfigTest(unittest.TestCase):
    def load(self, entry: str):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "bishop.toml"
            path.write_text(
                '[[project]]\nname = "p"\nowner = "o"\nrepos = ["api"]\n'
                f'context_repos = ["sdlc"]\ncontext_files = ["{entry}"]\n'
            )
            return load_config(path).projects[0].context_files

    def test_a_repo_entry_is_kept(self):
        self.assertEqual(self.load("sdlc:CLAUDE.md"), ["sdlc:CLAUDE.md"])

    def test_bad_repo_entries_are_rejected(self):
        for entry in ("other:CLAUDE.md", "sdlc:../CLAUDE.md", "sdlc:/etc/passwd"):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                self.load(entry)

    def test_tsqr_reads_its_rules_from_a_context_repo(self):
        project = tomllib.loads((ROOT / "projects" / "tsqr.toml").read_text())["project"][0]
        for entry in project["context_files"]:
            self.assertIn(split_context_file(entry)[0], project["context_repos"])


if __name__ == "__main__":
    unittest.main()

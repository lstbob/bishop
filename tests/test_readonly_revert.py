import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import guards, pipeline
from bishop.config import Limits
from bishop.state import RunState


def git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True,
    ).stdout


def init_repo(path: Path) -> Path:
    subprocess.run(["git", "init", "-b", "main", str(path)], check=True, capture_output=True)
    (path / "tracked.txt").write_text("one\n")
    (path / "other.txt").write_text("one\n")
    git(path, "add", "-A")
    git(path, "commit", "-m", "init")
    return path


def result():
    return SimpleNamespace(
        usage=None, cost_usd=0.0, session_id="", tokens={}, turns=1, seconds=0.0, resumed=False,
    )


class ReadOnlyRevertTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.wt = init_repo(root / "wt")
        cfg = SimpleNamespace(
            workdir=root / "work", limits=Limits(), max_cost_usd_per_day=0,
            agent=SimpleNamespace(reuse_session=False, keep_env=[]),
        )
        self.logs = []
        self.f = pipeline.Factory(cfg, log=self.logs.append)
        self.ctx = SimpleNamespace(
            prepared=True, st=RunState("o", "r", 1), rd=root / "rd", wt=self.wt, writable=lambda: {"r": self.wt},
        )

    def call(self, fake, read_only=True):
        with mock.patch.object(pipeline.agent, "call", side_effect=fake), \
                mock.patch.object(pipeline.prompts, "render", return_value="p"), \
                mock.patch.object(pipeline.Factory, "values", return_value={}):
            return self.f.call(
                self.ctx, role="review", model="m", prompt="p", schema={}, log_name="l", read_only=read_only,
            )

    def test_new_changes_of_a_read_only_agent_are_reverted(self):
        def fake(**kw):
            (self.wt / "new.txt").write_text("x\n")
            (self.wt / "tracked.txt").write_text("changed\n")
            return result()

        self.call(fake)
        self.assertFalse((self.wt / "new.txt").exists())
        self.assertEqual((self.wt / "tracked.txt").read_text(), "one\n")
        self.assertEqual(guards.changed_paths(self.wt), [])
        self.assertTrue(any("change by the read-only review agent: new.txt" in m for m in self.logs))

    def test_a_file_that_was_modified_before_the_call_keeps_its_change(self):
        (self.wt / "other.txt").write_text("mine\n")

        def fake(**kw):
            (self.wt / "new.txt").write_text("x\n")
            return result()

        self.call(fake)
        self.assertEqual((self.wt / "other.txt").read_text(), "mine\n")
        self.assertFalse((self.wt / "new.txt").exists())

    def test_a_deleted_file_and_a_second_change_to_a_dirty_file_are_restored(self):
        (self.wt / "other.txt").write_text("mine\n")

        def fake(**kw):
            (self.wt / "tracked.txt").unlink()
            (self.wt / "other.txt").write_text("agent\n")
            (self.wt / "new.txt").write_text("x\n")
            return result()

        self.call(fake)
        self.assertEqual((self.wt / "tracked.txt").read_text(), "one\n")
        self.assertEqual((self.wt / "other.txt").read_text(), "mine\n")
        self.assertFalse((self.wt / "new.txt").exists())

    def test_a_writing_agent_keeps_its_changes(self):
        def fake(**kw):
            (self.wt / "new.txt").write_text("x\n")
            return result()

        self.call(fake, read_only=False)
        self.assertTrue((self.wt / "new.txt").exists())


if __name__ == "__main__":
    unittest.main()

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop.stages import workspace


class PrepareTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.wt = root / "r"
        self.wt.mkdir()
        self.logs = []
        self.f = SimpleNamespace(
            cfg=SimpleNamespace(
                workdir=root / "work", agent=SimpleNamespace(keep_env=[]), limits=SimpleNamespace(verify_timeout_sec=5),
            ),
            _log=lambda st, m: self.logs.append(m),
        )
        self.ctx = SimpleNamespace(
            st=object(), project=SimpleNamespace(prepare=["one", "two"]), prepared=False,
            writable=lambda: {"r": self.wt, "gone": root / "missing"},
        )

    def run_prepare(self, code=0):
        env = {"GH_TOKEN": "gh", "GITHUB_PACKAGES_TOKEN": "pkg", "PATH": os.environ["PATH"]}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(workspace.shell, "run_shell", return_value=(code, "boom")) as run:
            workspace.prepare(self.f, self.ctx)
            workspace.prepare(self.f, self.ctx)
        return run

    def test_each_command_runs_once_per_worktree_with_the_gate_environment(self):
        run = self.run_prepare()
        self.assertEqual([c.args[0] for c in run.call_args_list], ["one", "two"])
        base = run.call_args_list[0].kwargs["base"]
        self.assertEqual(base["GITHUB_PACKAGES_TOKEN"], "pkg")
        self.assertNotIn("GH_TOKEN", base)
        self.assertEqual(run.call_args_list[0].args[1], self.wt)

    def test_a_failure_only_logs(self):
        self.run_prepare(code=1)
        self.assertEqual(len(self.logs), 2)
        self.assertIn("prepare failed in r", self.logs[0])

    def test_no_commands_do_nothing(self):
        self.ctx.project.prepare = []
        with mock.patch.object(workspace.shell, "run_shell") as run:
            workspace.prepare(self.f, self.ctx)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()

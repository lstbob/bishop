import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import gh, state
from bishop.config import Improve, Limits, Notify, load_config
from bishop.pipeline import Factory
from bishop.state import RunState

ROOT = Path(__file__).resolve().parent.parent

MAIN = """
include = ["projects/p.toml"]

[factory]
workdir = "{work}"
{extra}
"""

PROJECT = """
[[project]]
name = "demo"
owner = "acme"
repos = ["api"]
"""


def make_factory(workdir, executor):
    cfg = SimpleNamespace(
        workdir=Path(workdir), max_parallel=2, trigger_label="bishop", executor=executor,
        max_cost_usd_per_day=150.0, max_consecutive_failures=3,
        limits=Limits(), notify=Notify(), improve=Improve(), projects=[SimpleNamespace(owner="o", repos=["r"])],
    )
    cfg.agent = SimpleNamespace(claude_bin="claude")
    return Factory(cfg, log=lambda msg: None)


def labeled(data):
    def list_labeled(owner, repo, label):
        return [(number, "t") for number, labels in data.items() if label in labels]
    return list_labeled


TWO = {1: ["bishop"], 2: ["bishop", "bishop:local"]}


class ConfigTests(unittest.TestCase):
    def load(self, extra):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "projects").mkdir()
            (root / "projects" / "p.toml").write_text(PROJECT)
            (root / "main.toml").write_text(MAIN.format(work=root / "work", extra=extra))
            return load_config(root / "main.toml")

    def test_config_executor_default_is_any(self):
        self.assertEqual(self.load("").executor, "any")

    def test_config_executor_cloud(self):
        self.assertEqual(self.load('executor = "cloud"').executor, "cloud")

    def test_config_executor_rejects_unknown(self):
        with self.assertRaises(ValueError):
            self.load('executor = "mars"')

    def test_cloud_config_file_loads(self):
        cfg = load_config(ROOT / "cloud" / "config.toml")
        self.assertEqual(cfg.executor, "cloud")
        self.assertEqual(cfg.projects[0].owner, "lstbob")


class TaggedRefsTests(unittest.TestCase):
    def refs(self, executor, data, run_state=None):
        with tempfile.TemporaryDirectory() as d:
            f = make_factory(d, executor)
            if run_state is not None:
                state.save(RunState("o", "r", run_state), state.run_dir(Path(d), "o", "r", run_state))
            with mock.patch.object(gh, "list_labeled", side_effect=labeled(data)):
                return f._tagged_refs()

    def test_any_returns_all_labeled(self):
        self.assertEqual(self.refs("any", TWO), [("o", "r", 1), ("o", "r", 2)])

    def test_cloud_skips_local_label(self):
        self.assertEqual(self.refs("cloud", TWO), [("o", "r", 1)])

    def test_local_takes_only_local_label(self):
        self.assertEqual(self.refs("local", TWO), [("o", "r", 2)])

    def test_cloud_skips_in_progress_without_state(self):
        self.assertEqual(self.refs("cloud", {3: ["bishop:in-progress"]}), [])

    def test_cloud_keeps_in_progress_with_state(self):
        self.assertEqual(self.refs("cloud", {3: ["bishop:in-progress"]}, run_state=3), [("o", "r", 3)])


if __name__ == "__main__":
    unittest.main()

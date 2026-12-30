import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bishop import prompts
from bishop.config import load_config
from bishop.gh import Issue
from bishop.pipeline import Ctx
from bishop.state import RunState
from bishop.values import prompt_values

ROOT = Path(__file__).resolve().parent.parent


class PromptValuesTest(unittest.TestCase):
    def test_all_prompts_render_with_real_values(self):
        cfg = load_config(ROOT / "cloud" / "config.toml")
        project = cfg.projects[0]
        with tempfile.TemporaryDirectory() as d:
            st = RunState("lstbob", "tsqr-communities", 5)
            st.plan = {
                "requirements": [{"id": "REQ-1", "text": "The API shall a.", "pattern": "ubiquitous"}],
                "features": [{"path": "a.feature", "content": "Feature: F\n"}],
                "test_strategy": "behaviour_change", "tests_to_add": ["t"], "files": ["f"], "acceptance": ["a"],
            }
            issue = Issue("lstbob", "tsqr-communities", 5, "Title", "Body", [], "u", "OPEN")
            ctx = Ctx(st, project, Path(d), issue)
            values = prompt_values(SimpleNamespace(cfg=cfg), ctx)
            for name in ("spec", "tests", "implement", "converge", "review", "security"):
                text = prompts.render(name, **values)
                self.assertNotIn("{{", text)
            self.assertNotIn("tsqr-e2e", values["worktrees"])
            self.assertNotIn("- e2e", values["verify_commands"])


class E2EConfigTest(unittest.TestCase):
    def test_gates_synthesised(self):
        cfg = load_config(ROOT / "cloud" / "config.toml")
        project = cfg.projects[0]
        names = [g.name for g in cfg.gates_for(project, "tsqr-communities")]
        self.assertEqual(names, ["format", "build", "unit", "integration", "deps", "e2e-api"])
        e2e = cfg.gates_for(project, "tsqr-communities")[-1]
        self.assertEqual((e2e.when, e2e.cwd, e2e.timeout_sec), ("api", "e2e", 3000))
        self.assertEqual(project.spec.dir, "specs")
        self.assertEqual(project.e2e.repo, "")
        self.assertEqual(project.branching, "gitflow")
        self.assertEqual(cfg.model_for("simple", "tests"), "haiku")


if __name__ == "__main__":
    unittest.main()

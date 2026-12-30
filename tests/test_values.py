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
        cfg = load_config(ROOT / "tests" / "fixtures" / "e2e" / "config.toml")
        project = cfg.projects[0]
        with tempfile.TemporaryDirectory() as d:
            st = RunState("acme", "shop-orders", 5)
            st.plan = {
                "requirements": [{"id": "REQ-1", "text": "The API shall a.", "pattern": "ubiquitous"}],
                "features": [{"path": "a.feature", "content": "Feature: F\n"}],
                "test_strategy": "behaviour_change", "tests_to_add": ["t"], "files": ["f"], "acceptance": ["a"],
            }
            issue = Issue("acme", "shop-orders", 5, "Title", "Body", [], "u", "OPEN")
            ctx = Ctx(st, project, Path(d), issue)
            values = prompt_values(SimpleNamespace(cfg=cfg), ctx)
            for name in ("spec", "tests", "implement", "converge", "review", "security"):
                text = prompts.render(name, **values)
                self.assertNotIn("{{", text)
            self.assertNotIn("shop-docs", values["worktrees"])
            self.assertNotIn("- e2e", values["verify_commands"])


if __name__ == "__main__":
    unittest.main()

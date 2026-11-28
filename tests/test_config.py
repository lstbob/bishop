import tempfile
import unittest
from pathlib import Path

from bship.config import load_config

ROOT = Path(__file__).resolve().parent.parent

MAIN = """
include = ["projects/p.toml"]

[factory]
workdir = "{work}"
"""

PROJECT = """
[[project]]
name = "demo"
owner = "acme"
repos = ["api", "ui"]
context_files = ["CLAUDE.md"]

[project.verify]
default = ["make test"]

[project.verify.repos]
"ui" = ["npm run build"]

[project.board]
number = 7
"""


def write_config(tmp: Path, main: str = MAIN, project: str = PROJECT) -> Path:
    (tmp / "projects").mkdir(exist_ok=True)
    (tmp / "projects" / "p.toml").write_text(project)
    cfg = tmp / "bship.toml"
    cfg.write_text(main.format(work=tmp / "work"))
    return cfg


class ConfigTest(unittest.TestCase):
    def test_load_defaults_and_lookup(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = load_config(write_config(Path(d)))
            self.assertEqual(cfg.models.plan, "sonnet")
            self.assertEqual(cfg.model_for("medium", "review"), "opus")
            self.assertEqual(cfg.max_parallel, 2)
            self.assertEqual(cfg.trigger_label, "bship")
            project = cfg.project_for("acme", "ui")
            self.assertEqual(cfg.verify_commands(project, "ui"), ["npm run build"])
            self.assertEqual(cfg.verify_commands(project, "api"), ["make test"])
            self.assertEqual(project.board.number, 7)
            expected = str(Path(d).resolve() / "projects" / "CLAUDE.md")
            self.assertEqual(project.context_files, [expected])
            with self.assertRaises(KeyError):
                cfg.project_for("acme", "other")

    def test_model_for_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = load_config(write_config(Path(d)))
            self.assertEqual(cfg.models.plan, "sonnet")
            self.assertEqual(cfg.models.plan_escalate, "opus")
            self.assertEqual(cfg.model_for("simple", "implement"), "haiku")
            self.assertEqual(cfg.model_for("complex", "review"), "opus")
            self.assertEqual(cfg.model_for("bogus", "implement"), "sonnet")

    def test_tier_override_merge(self):
        with tempfile.TemporaryDirectory() as d:
            main = MAIN + '\n[models]\nplan = "haiku"\n\n[models.tiers.simple]\nimplement = "sonnet"\n'
            cfg = load_config(write_config(Path(d), main=main))
            self.assertEqual(cfg.models.plan, "haiku")
            self.assertEqual(cfg.model_for("simple", "implement"), "sonnet")
            self.assertEqual(cfg.model_for("simple", "fix"), "haiku")
            self.assertEqual(cfg.model_for("complex", "fix"), "opus")

    def test_unknown_tier_key(self):
        with tempfile.TemporaryDirectory() as d:
            main = MAIN + '\n[models.tiers.simple]\nbogus = "x"\n'
            with self.assertRaisesRegex(ValueError, "unknown config key models.tiers.simple.bogus"):
                load_config(write_config(Path(d), main=main))

    def test_unknown_key(self):
        with tempfile.TemporaryDirectory() as d:
            main = MAIN + "\n[limits]\nbogus = 1\n"
            with self.assertRaisesRegex(ValueError, "unknown config key limits.bogus"):
                load_config(write_config(Path(d), main=main))

    def test_unknown_project_key(self):
        with tempfile.TemporaryDirectory() as d:
            project = PROJECT.replace('owner = "acme"', 'owner = "acme"\nbogus = 1')
            with self.assertRaisesRegex(ValueError, "unknown config key project.bogus"):
                load_config(write_config(Path(d), project=project))

    def test_no_projects(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "bship.toml"
            cfg.write_text("[factory]\nmax_parallel = 1\n")
            with self.assertRaisesRegex(ValueError, "no \\[\\[project\\]\\]"):
                load_config(cfg)

    def test_example_config(self):
        cfg = load_config(ROOT / "bship.example.toml")
        project = cfg.project_for("lstbob", "tsqr-ui")
        self.assertEqual(len(project.repos), 14)
        self.assertEqual(project.board.number, 4)


if __name__ == "__main__":
    unittest.main()

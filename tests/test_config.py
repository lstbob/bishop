import tempfile
import unittest
from pathlib import Path

from bishop.config import E2ECfg, TestProof, load_config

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

[[project.gate]]
name = "build"
run = ["make build"]
exclude_repos = ["ui"]

[[project.gate]]
name = "build"
run = ["npm run build"]
repos = ["ui"]

[[project.gate]]
name = "unit"
run = ["make test"]
exclude_repos = ["ui"]
timeout_sec = 60
env = { X = "{repo}" }

[project.test_proof]
mode = "warn"

[project.board]
number = 7
"""


def write_config(tmp: Path, main: str = MAIN, project: str = PROJECT) -> Path:
    (tmp / "projects").mkdir(exist_ok=True)
    (tmp / "projects" / "p.toml").write_text(project)
    cfg = tmp / "bishop.toml"
    cfg.write_text(main.format(work=tmp / "work"))
    return cfg


class ConfigTest(unittest.TestCase):
    def test_load_defaults_and_lookup(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = load_config(write_config(Path(d)))
            self.assertEqual(cfg.models.plan, "sonnet")
            self.assertEqual(cfg.model_for("medium", "review"), "opus")
            self.assertEqual(cfg.max_parallel, 2)
            self.assertEqual(cfg.trigger_label, "bishop")
            project = cfg.project_for("acme", "ui")
            ui = cfg.gates_for(project, "ui")
            api = cfg.gates_for(project, "api")
            self.assertEqual([(g.name, g.run) for g in ui], [("build", ["npm run build"])])
            self.assertEqual([g.name for g in api], ["build", "unit"])
            self.assertEqual(api[1].timeout_sec, 60)
            self.assertEqual(api[1].env, {"X": "{repo}"})
            self.assertEqual(project.test_proof.mode, "warn")
            self.assertEqual(project.test_proof.gate, "unit")
            self.assertEqual(project.project_dir, Path(d).resolve() / "projects")
            self.assertEqual(project.board.number, 7)
            expected = str(Path(d).resolve() / "projects" / "CLAUDE.md")
            self.assertEqual(project.context_files, [expected])
            with self.assertRaises(KeyError):
                cfg.project_for("acme", "other")

    def test_publish_state_flag(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(load_config(write_config(Path(d))).publish_state)
        with tempfile.TemporaryDirectory() as d:
            main = MAIN + "publish_state = true\n"
            self.assertTrue(load_config(write_config(Path(d), main=main)).publish_state)

    def test_no_checks_repos(self):
        with tempfile.TemporaryDirectory() as d:
            project = PROJECT.replace('repos = ["api", "ui"]', 'repos = ["api", "ui"]\nno_checks_repos = ["ui"]')
            cfg = load_config(write_config(Path(d), project=project))
            self.assertEqual(cfg.project_for("acme", "ui").no_checks_repos, ["ui"])
            cfg = load_config(write_config(Path(d)))
            self.assertEqual(cfg.project_for("acme", "ui").no_checks_repos, [])

    def test_prepare_commands(self):
        with tempfile.TemporaryDirectory() as d:
            project = PROJECT.replace('repos = ["api", "ui"]', 'repos = ["api", "ui"]\nprepare = ["dotnet restore"]')
            cfg = load_config(write_config(Path(d), project=project))
            self.assertEqual(cfg.project_for("acme", "ui").prepare, ["dotnet restore"])
            cfg = load_config(write_config(Path(d)))
            self.assertEqual(cfg.project_for("acme", "ui").prepare, [])

    def test_agent_keep_env(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(load_config(write_config(Path(d))).agent.keep_env, [])
        with tempfile.TemporaryDirectory() as d:
            main = MAIN + '\n[agent]\nkeep_env = ["GH_TOKEN", "NUGET_TOKEN"]\n'
            cfg = load_config(write_config(Path(d), main=main))
            self.assertEqual(cfg.agent.keep_env, ["GH_TOKEN", "NUGET_TOKEN"])

    def test_review_paths(self):
        with tempfile.TemporaryDirectory() as d:
            project = PROJECT.replace('repos = ["api", "ui"]', 'repos = ["api", "ui"]\nreview_paths = [".github/**"]')
            cfg = load_config(write_config(Path(d), project=project))
            self.assertEqual(cfg.project_for("acme", "ui").review_paths, [".github/**"])
            cfg = load_config(write_config(Path(d)))
            self.assertEqual(cfg.project_for("acme", "ui").review_paths, [])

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
            self.assertEqual(cfg.model_for("complex", "fix"), "sonnet")

    def test_max_parallel_must_be_1_to_3(self):
        with tempfile.TemporaryDirectory() as d:
            main = MAIN.replace("[factory]", "[factory]\nmax_parallel = 4")
            with self.assertRaisesRegex(ValueError, "max_parallel must be 1, 2 or 3"):
                load_config(write_config(Path(d), main=main))

    def test_usage_warn_above_pause_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            main = MAIN + "\n[limits]\nusage_warn_at = 0.8\nusage_pause_at = 0.7\n"
            with self.assertRaisesRegex(ValueError, "usage_warn_at and usage_pause_at"):
                load_config(write_config(Path(d), main=main))

    def test_usage_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = load_config(write_config(Path(d)))
            self.assertEqual((cfg.limits.usage_warn_at, cfg.limits.usage_pause_at), (0.60, 0.70))
            self.assertIn("usage_pause", cfg.notify.on)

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

    def test_unknown_gate_key(self):
        with tempfile.TemporaryDirectory() as d:
            project = PROJECT.replace('timeout_sec = 60', 'timeout_sec = 60\nbogus = 1')
            with self.assertRaisesRegex(ValueError, "unknown config key project.gate.bogus"):
                load_config(write_config(Path(d), project=project))

    def test_limit_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = load_config(write_config(Path(d)))
            self.assertEqual(cfg.limits.max_budget_usd, 8.0)
            self.assertEqual(cfg.limits.max_run_minutes, 180)
            self.assertEqual(cfg.max_cost_usd_per_day, 150.0)
            self.assertEqual(cfg.max_consecutive_failures, 3)

    def test_factory_limit_keys(self):
        with tempfile.TemporaryDirectory() as d:
            main = MAIN + "max_cost_usd_per_day = 10\nmax_consecutive_failures = 0\n"
            cfg = load_config(write_config(Path(d), main=main))
            self.assertEqual((cfg.max_cost_usd_per_day, cfg.max_consecutive_failures), (10.0, 0))

    def test_test_proof_defaults(self):
        proof = TestProof()
        self.assertEqual((proof.mode, proof.gate), ("require", "unit"))
        self.assertIn("**/*Tests.cs", proof.test_globs)
        self.assertIn("src/**", proof.code_globs)

    def test_no_projects(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "bishop.toml"
            cfg.write_text("[factory]\nmax_parallel = 1\n")
            with self.assertRaisesRegex(ValueError, "no \\[\\[project\\]\\]"):
                load_config(cfg)

    def test_example_config(self):
        cfg = load_config(ROOT / "bishop.example.toml")
        self.assertEqual([(p.name, p.repos) for p in cfg.projects], [("greeter", ["greeter"])])

    def test_tsqr_config(self):
        cfg = load_config(ROOT / "cloud" / "config.toml")
        project = cfg.project_for("lstbob", "tsqr-ui")
        self.assertEqual(len(project.repos), 15)
        self.assertEqual(project.board.number, 4)

    def test_tsqr_e2e_prepares_the_env_file(self):
        cfg = load_config(ROOT / "cloud" / "config.toml")
        e2e = cfg.e2e_for(cfg.projects[0], "tsqr-support")
        self.assertEqual(len(e2e.up), 2)
        self.assertIn("ci-prepare.sh", e2e.up[0])
        self.assertIn("RUNNER_TEMP", e2e.up[0])
        self.assertTrue(e2e.up[1].endswith('stack-up.sh"'))
        self.assertEqual(e2e.infra_patterns, ["^stack-up: ", "^ci-prepare: "])

    def test_invalid_infra_pattern(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "projects").mkdir()
            (root / "bishop.toml").write_text(MAIN.format(work=d))
            (root / "projects" / "p.toml").write_text(PROJECT + '\n[project.e2e]\ninfra_patterns = ["("]\n')
            with self.assertRaisesRegex(ValueError, "e2e.infra_patterns: invalid pattern"):
                load_config(root / "bishop.toml")

    def test_e2e_env_prefixes_default(self):
        self.assertEqual(E2ECfg().env_prefixes, ["BISHOP_", "E2E_"])

    def test_tsqr_e2e_accepts_tsqr_env_names(self):
        cfg = load_config(ROOT / "cloud" / "config.toml")
        for repo in ("tsqr-autheo", "tsqr-ui", "tsqr-deploy"):
            with self.subTest(repo=repo):
                self.assertEqual(cfg.e2e_for(cfg.projects[0], repo).env_prefixes, ["BISHOP_", "E2E_", "TSQR_"])

    def test_invalid_env_prefix(self):
        bodies = [
            '\n[project.e2e]\nenv_prefixes = ["tsqr_"]\n',
            '\n[project.e2e]\nenv_prefixes = ["PATH"]\n',
            '\n[project.e2e]\nenv_prefixes = [""]\n',
            '\n[project.e2e.repos."x"]\nenv_prefixes = ["_X_"]\n',
        ]
        for body in bodies:
            with self.subTest(body=body), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                (root / "projects").mkdir()
                (root / "bishop.toml").write_text(MAIN.format(work=d))
                (root / "projects" / "p.toml").write_text(PROJECT + body)
                with self.assertRaisesRegex(ValueError, "e2e.env_prefixes: invalid prefix"):
                    load_config(root / "bishop.toml")


class NotifyDetailTest(unittest.TestCase):
    def test_unknown_detail_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            main = MAIN + '\n[notify]\ndetail = "loud"\n'
            with self.assertRaisesRegex(ValueError, "unknown config value notify.detail"):
                load_config(write_config(Path(d), main=main))


if __name__ == "__main__":
    unittest.main()

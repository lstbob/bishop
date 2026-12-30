import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from bishop.graph import TOPOLOGY

ROOT = Path(__file__).resolve().parent.parent
CONFIG = '''include = ["greeter.toml"]

[factory]
workdir = "work"
auto_merge = true
auto_release = true

[limits]
ci_poll_sec = 0
'''
ISSUE = {
    "number": 1, "title": "Greet a guest without a name", "labels": ["bishop"], "state": "OPEN",
    "body": "`greet()` in `src/greet.js` must use a default name when the guest has no name.",
    "url": "https://github.com/acme/greeter/issues/1",
}


class SampleProjectTest(unittest.TestCase):
    """Runs the real command on examples/greeter; only `gh` and `claude` are stubs."""

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.dir = Path(tmp.name)
        cls.bare = cls.dir / "remote" / "acme" / "greeter.git"
        cls.env = {
            "PATH": f"{ROOT / 'tests' / 'stubs'}:{os.environ['PATH']}",
            "HOME": str(cls.dir), "STUB_DIR": str(cls.dir), "PYTHONPATH": str(ROOT),
            "GIT_CONFIG_GLOBAL": str(cls.dir / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
        }
        (cls.dir / "gitconfig").write_text(
            "[user]\n\tname = Sample\n\temail = sample@example.invalid\n[init]\n\tdefaultBranch = main\n"
            f'[url "file://{cls.dir}/remote/"]\n\tinsteadOf = https://github.com/\n'
        )
        cls.make_remote()
        (cls.dir / "github.json").write_text(json.dumps(
            {"issue": ISSUE, "prs": {}, "comments": [], "develop_moved": False}))
        (cls.dir / "config.toml").write_text(CONFIG.replace('"work"', f'"{cls.dir / "work"}"'))
        cls.init = cls.bishop("init", "acme/greeter", "--write", str(cls.dir / "greeter.toml"))
        cls.run_result = cls.bishop("--config", str(cls.dir / "config.toml"), "run", "acme/greeter#1")
        cls.github = json.loads((cls.dir / "github.json").read_text())

    @classmethod
    def sh(cls, *cmd, cwd=None):
        return subprocess.run(cmd, cwd=cwd or cls.bare, env=cls.env, capture_output=True, text=True, timeout=120)

    @classmethod
    def bishop(cls, *args):
        return cls.sh(sys.executable, "-m", "bishop", *args, cwd=cls.dir)

    @classmethod
    def make_remote(cls):
        seed = cls.dir / "seed"
        shutil.copytree(ROOT / "examples" / "greeter", seed, ignore=shutil.ignore_patterns("node_modules"))
        cls.bare.parent.mkdir(parents=True)
        for cmd in (
            ["git", "init", "-q"], ["git", "add", "-A"], ["git", "commit", "-q", "-m", "Start"],
            ["git", "branch", "develop"], ["git", "clone", "-q", "--bare", ".", str(cls.bare)],
        ):
            cls.sh(*cmd, cwd=seed).check_returncode()

    def show(self, ref):
        return self.sh("git", "show", ref).stdout

    def state(self):
        return json.loads(next((self.dir / "work").rglob("state.json")).read_text())

    def test_init_writes_the_example_configuration(self):
        self.assertEqual(self.init.returncode, 0, self.init.stderr)
        self.assertEqual(
            (self.dir / "greeter.toml").read_text(), (ROOT / "examples" / "greeter.toml").read_text())

    def test_the_run_goes_through_every_node(self):
        self.assertEqual(self.run_result.returncode, 0, self.run_result.stdout + self.run_result.stderr)
        steps = [(e["node"], e["label"]) for e in self.state()["history"] if "node" in e]
        self.assertEqual({node for node, _ in steps}, {name for name, _, _ in TOPOLOGY})
        for step in (("review", "findings"), ("ci", "failed"), ("sync", "updated")):
            self.assertIn(step, steps)
        self.assertEqual(self.state()["red_check"]["status"], "pass")

    def test_the_change_is_released(self):
        self.assertEqual(self.github["issue"]["state"], "CLOSED")
        self.assertEqual(self.github["issue"]["labels"], ["bishop:merged"])
        self.assertEqual({pr["state"] for pr in self.github["prs"].values()}, {"MERGED"})
        self.assertIn("FALLBACK", self.show("v0.1.0:src/greet.js"))
        self.assertTrue(self.show("v0.1.0:src/fallback.test.js"))
        heads = [self.sh("git", "rev-parse", ref).stdout for ref in ("v0.1.0^{commit}", "main")]
        self.assertEqual(heads[0], heads[1])
        merged = self.sh("git", "merge-base", "--is-ancestor", "main", "develop")
        self.assertEqual(merged.returncode, 0)

    def test_the_prompts_do_not_name_another_project(self):
        prompts = (self.dir / "prompts.txt").read_text()
        self.assertIn("=== security", prompts)
        self.assertIsNone(re.search(r"(?i)tsqr|townsquare", prompts))


if __name__ == "__main__":
    unittest.main()

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bishop import env

BASE = {
    "PATH": "/bin",
    "GH_TOKEN": "gh-secret",
    "GITHUB_TOKEN": "gh-secret-2",
    "ACTIONS_RUNTIME_TOKEN": "runner-secret",
    "CLAUDE_CODE_OAUTH_TOKEN": "claude-secret",
    "GITHUB_PACKAGES_TOKEN": "pkg-secret",
}


class EnvTests(unittest.TestCase):
    def test_agent_env_drops_github_and_packages_and_keeps_claude(self):
        with mock.patch.dict(os.environ, BASE, clear=True):
            got = env.agent_env([], None)
        self.assertNotIn("GH_TOKEN", got)
        self.assertNotIn("GITHUB_TOKEN", got)
        self.assertNotIn("ACTIONS_RUNTIME_TOKEN", got)
        self.assertEqual(got["CLAUDE_CODE_OAUTH_TOKEN"], "claude-secret")
        self.assertNotIn("GITHUB_PACKAGES_TOKEN", got)
        self.assertEqual(got["PATH"], "/bin")

    def test_gate_env_drops_claude_too_and_keeps_packages(self):
        with mock.patch.dict(os.environ, BASE, clear=True):
            got = env.gate_env([], None)
        self.assertNotIn("GH_TOKEN", got)
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", got)
        self.assertEqual(got["GITHUB_PACKAGES_TOKEN"], "pkg-secret")

    def test_keep_list_keeps_a_name(self):
        with mock.patch.dict(os.environ, BASE, clear=True):
            self.assertEqual(env.gate_env(["GH_TOKEN"], None)["GH_TOKEN"], "gh-secret")
            self.assertEqual(env.agent_env(["GITHUB_TOKEN"], None)["GITHUB_TOKEN"], "gh-secret-2")

    def test_gh_config_dir_points_into_the_workdir(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, BASE, clear=True):
            got = env.agent_env([], Path(tmp))
            self.assertEqual(got["GH_CONFIG_DIR"], str(Path(tmp) / "gh-empty"))
            self.assertTrue((Path(tmp) / "gh-empty").is_dir())

    def test_gh_config_dir_in_keep_list_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {**BASE, "GH_CONFIG_DIR": "/mine"}, clear=True):
            got = env.gate_env(["GH_CONFIG_DIR"], Path(tmp))
            self.assertEqual(got["GH_CONFIG_DIR"], "/mine")
            self.assertFalse((Path(tmp) / "gh-empty").exists())

    def test_extra_wins(self):
        with mock.patch.dict(os.environ, BASE, clear=True):
            self.assertEqual(env.agent_env([], None, {"PATH": "/x", "BISHOP_ROLE": "fix"})["PATH"], "/x")
            self.assertEqual(env.gate_env([], None, {"GH_TOKEN": "mine"})["GH_TOKEN"], "mine")

    def test_agent_env_keeps_packages_token_when_listed(self):
        with mock.patch.dict(os.environ, BASE, clear=True):
            self.assertEqual(env.agent_env(["GITHUB_PACKAGES_TOKEN"], None)["GITHUB_PACKAGES_TOKEN"], "pkg-secret")

    def test_both_envs_isolate_git(self):
        with mock.patch.dict(os.environ, {**BASE, "SSH_AUTH_SOCK": "/s"}, clear=True):
            for got in (env.agent_env([], None), env.gate_env([], None)):
                self.assertEqual(got["GIT_CONFIG_GLOBAL"], os.devnull)
                self.assertNotIn("SSH_AUTH_SOCK", got)
                keys = [got[f"GIT_CONFIG_KEY_{i}"] for i in range(int(got["GIT_CONFIG_COUNT"]))]
                self.assertIn("core.hooksPath", keys)

    def test_harden_git_appends_and_does_not_repeat(self):
        environ = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "a.b", "GIT_CONFIG_VALUE_0": "c"}
        env.harden_git(environ)
        self.assertEqual(environ["GIT_CONFIG_COUNT"], "3")
        self.assertEqual(environ["GIT_CONFIG_KEY_1"], "core.hooksPath")
        env.harden_git(environ)
        self.assertEqual(environ["GIT_CONFIG_COUNT"], "3")


if __name__ == "__main__":
    unittest.main()

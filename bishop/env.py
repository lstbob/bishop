"""Environment for child processes that run agent or project code."""
from __future__ import annotations

import os
from pathlib import Path

GITHUB_SECRETS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
RUNNER_SECRETS = ("ACTIONS_RUNTIME_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_TOKEN", "ACTIONS_CACHE_URL", "ACTIONS_RESULTS_URL")
CLAUDE_SECRETS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
PACKAGE_SECRETS = ("GITHUB_PACKAGES_TOKEN",)
ALL_SECRETS = GITHUB_SECRETS + RUNNER_SECRETS + CLAUDE_SECRETS + PACKAGE_SECRETS


def _scrub(drop: tuple[str, ...], keep: list[str], workdir: Path | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in drop or k in keep}
    if workdir is not None and "GH_CONFIG_DIR" not in keep:
        empty = workdir / "gh-empty"
        empty.mkdir(parents=True, exist_ok=True)
        env["GH_CONFIG_DIR"] = str(empty)
    return env


def agent_env(keep: list[str], workdir: Path | None, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = _scrub(GITHUB_SECRETS + RUNNER_SECRETS, keep, workdir)
    env.update(extra or {})
    return env


def gate_env(keep: list[str], workdir: Path | None, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = _scrub(GITHUB_SECRETS + RUNNER_SECRETS + CLAUDE_SECRETS, keep, workdir)
    env.update(extra or {})
    return env

"""Rendering for `bishop init`."""
from __future__ import annotations

import json

from bishop import detect

E2E_BLOCK = '''[project.e2e]
repo = ""                         # "" = the e2e suite is in the issue repository; else a repo of this project
features_dir = "e2e/features"     # relative to the e2e repo root
hint = "Gherkin features; step definitions are next to them."   # shown to agents
needs_repos = []                  # extra detached worktrees the stack needs ("*" = all project repos)
up = []                           # commands that start the system under test
down = []                         # always run after the e2e gates, even on failure
api = []                          # runs the @api scenarios
ui = []                           # runs the @ui scenarios
timeout_sec = 2400
env = {}'''


def render_project_toml(name: str, owner: str, repos: list[str], stacks: list[str]) -> str:
    quoted = ", ".join(f'"{r}"' for r in repos)
    commented = "\n".join(f"# {line}" if line else "#" for line in E2E_BLOCK.splitlines())
    return "\n".join([
        f"# detected: {', '.join(stacks) if stacks else 'none'}",
        "[[project]]",
        f'name = "{name}"',
        f'owner = "{owner}"',
        f"repos = [{quoted}]",
        'gates = "auto"',
        "",
        "[project.spec]",
        'dir = "specs"',
        "commit = true",
        "approve = false",
        "",
        "[project.test_proof]",
        f"test_globs = {json.dumps(detect.test_globs(stacks))}",
        "",
        commented,
        "",
    ])

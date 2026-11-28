"""Gate environment and command execution."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from bship import shell
from bship.config import Gate, Project


def run_id(repo: str, number: int) -> str:
    return re.sub(r"[^a-z0-9-]", "-", f"{repo}-{number}".lower())


def gate_env(gate: Gate, project: Project, rd: Path, repo: str, number: int, wt: Path) -> dict[str, str]:
    rid = run_id(repo, number)
    values = {
        "run_dir": str(rd),
        "repo": repo,
        "worktree": str(wt),
        "run_id": rid,
        "project_dir": str(project.project_dir),
    }
    env = {
        "BSHIP_RUN_DIR": values["run_dir"],
        "BSHIP_REPO": repo,
        "BSHIP_WORKTREE": values["worktree"],
        "BSHIP_RUN_ID": rid,
        "BSHIP_PROJECT_DIR": values["project_dir"],
    }
    for key, raw in gate.env.items():
        for name, value in values.items():
            raw = raw.replace("{" + name + "}", value)
        env[key] = os.path.expanduser(raw)
    return env


def glob_exists(wt: Path, pattern: str) -> bool:
    return next(wt.glob(pattern), None) is not None


def run_commands(gate: Gate, wt: Path, env: dict[str, str], log=None) -> list[dict]:
    """Run the gate commands in order; stop after the first failure."""
    entries: list[dict] = []
    for cmd in gate.run:
        if log:
            log(f"gate {gate.name}: {cmd[:60]}")
        start = time.time()
        code, out = shell.run_shell(cmd, wt, gate.timeout_sec, env=env)
        entries.append({
            "gate": gate.name,
            "cmd": cmd,
            "code": code,
            "tail": shell.tail(out, 150),
            "seconds": round(time.time() - start, 1),
        })
        if code != 0:
            break
    return entries
